"""Live Module 8 check against the real Entra tenant (and the live model unless --mock).

    docker compose up -d postgres     # the compose service is `postgres` (also: make db-up)
    python -m db.migrate              # applies migrations 0008 and 0009 (make migrate); the script checks this first
    python -m scripts.live_m8 [--claim CLM-2024-1800] [--as-of 2024-12-31] [--mock] [--reset]

You sign in twice by device code (alice, then bob). The script runs the real MCP server and API in this process
(APP_ENV=prod: no dev header, no local service token) with real token checks and real on-behalf-of exchanges for
BOTH scopes (Read for the pipeline, Decide for the writes), then:

  1. alice POST /claims/<claim>/recommendation        -> 202, poll /runs/<id> until it ends, draft saved
  2. bob tries to poll alice's run                      -> 403
  3. bob POST /decision on alice's recommendation       -> 403, nothing changes
  4. alice POST /decision (confirm)                     -> 200, claim_status changes, row_version + 1
  5. alice repeats the same Idempotency-Key             -> same decision id, replayed, still one decision row
  6. alice decides again with a new key                 -> 409/412, still one decision row

It changes claim_status for that claim in YOUR dev database (decisions are immutable). Re-running needs --reset, which
(as the database owner, dev only) deletes this claim's Module 8 rows and restores its status. Evidence goes to
evidence/module8/decision_live.json; no token, secret or object id is written. This replaces live_two_adjusters.py
for the asynchronous API (that script expects the old synchronous 200)."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402
import psycopg  # noqa: E402

from env_config import load_env  # noqa: E402
from scripts.live_two_adjusters import REQUIRED, free_port, serve, sign_in, step  # noqa: E402


class LiveError(Exception):
    pass


def need(resp, label: str, *allowed: int):
    """Stop with one clear line (status and a short body) instead of a KeyError further down."""
    if resp.status_code not in allowed:
        raise LiveError(f"{label}: expected HTTP {'/'.join(map(str, allowed))}, got {resp.status_code}: "
                        f"{resp.text[:200]!r}")
    return resp.json()


def preflight(dsn: str) -> None:
    with psycopg.connect(dsn) as conn:
        missing = [t for t in ("recommendations", "adjuster_decisions", "document_requests", "idempotency_keys")
                   if conn.execute("SELECT to_regclass(%s)", (t,)).fetchone()[0] is None]
        if not conn.execute("SELECT 1 FROM information_schema.columns WHERE table_name = 'audit_events' "
                            "AND column_name = 'below_floor'").fetchone():
            missing.append("audit_events.below_floor")
    if missing:
        sys.exit(f"[live] the database is not migrated for Module 8 (missing: {', '.join(missing)}). "
                 "Run `python -m db.migrate` (or `make migrate`), then run this script again.")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--claim", default="CLM-2024-1800", help="a claim assigned to alice")
    ap.add_argument("--as-of", default="2024-12-31")
    ap.add_argument("--mock", action="store_true")
    ap.add_argument("--reset", action="store_true")
    ap.add_argument("--out", default=str(ROOT / "evidence" / "module8" / "decision_live.json"))
    args = ap.parse_args()

    load_env()
    missing = [n for n in REQUIRED if not os.getenv(n)]
    if missing:
        sys.exit(f"[live] missing in .env: {', '.join(missing)}")
    os.environ.update({"APP_ENV": "prod", "SWEEP_STUCK_ON_STARTUP": "0", "MCP_RETRIES": "1", "MCP_TIMEOUT_SECONDS": "30",
                       "RECOMMENDATION_MODE": "mock" if args.mock else "live"})
    os.environ.setdefault("MCP_DB_PASSWORD", "claimsense_mcp_dev")
    os.environ.setdefault("APP_DB_PASSWORD", "claimsense_app_dev")

    from api.claimsense_api.app import app as api_app
    from auth.entra import EntraConfig
    from db.migrate import database_dsn
    from db.roles import role_dsn
    from mcp_server.app import build_server
    from mcp_server.gateway import Gateway

    dsn = database_dsn()
    preflight(dsn)
    with psycopg.connect(dsn, autocommit=True) as conn:
        if args.reset:
            conn.execute("ALTER TABLE adjuster_decisions DISABLE TRIGGER USER")
            try:
                conn.execute("DELETE FROM adjuster_decisions WHERE claim_id = %s", (args.claim,))
            finally:
                conn.execute("ALTER TABLE adjuster_decisions ENABLE TRIGGER USER")
            conn.execute("DELETE FROM document_requests WHERE claim_id = %s", (args.claim,))
            conn.execute("UPDATE recommendations SET supersedes = NULL WHERE claim_id = %s", (args.claim,))
            conn.execute("DELETE FROM recommendations WHERE claim_id = %s", (args.claim,))
            conn.execute("DELETE FROM idempotency_keys WHERE key LIKE 'live-%' OR key LIKE 'run-%'")
            step("reset this claim's Module 8 rows (status restored below)")
        oids = dict(conn.execute("SELECT user_id, idp_oid FROM users WHERE user_id IN ('alice', 'bob')").fetchall())
        owner = conn.execute("SELECT assigned_adjuster FROM claims WHERE claim_id = %s", (args.claim,)).fetchone()
        if args.reset:
            conn.execute("UPDATE claims SET claim_status = 'Pending Review', row_version = 1 WHERE claim_id = %s", (args.claim,))
        before = conn.execute("SELECT claim_status, row_version FROM claims WHERE claim_id = %s", (args.claim,)).fetchone()
    if not all(oids.get(u) for u in ("alice", "bob")) or owner is None or owner[0] != "alice":
        sys.exit("[live] alice/bob need idp_oid, and the claim must be assigned to alice")

    config = EntraConfig.from_env()
    scope = os.getenv("ENTRA_API_SCOPE") or f"api://{config.api_client_id}/{config.api_scope_name}"
    tokens = {u: sign_in(u, config.authority, config.web_client_id, scope, oids[u]) for u in ("alice", "bob")}

    mcp_port = free_port()
    mcp_server, mcp_thread, _ = serve(build_server(Gateway(dsn=role_dsn("mcp")), port=mcp_port).streamable_http_app(), mcp_port)
    os.environ["MCP_URL"] = f"http://127.0.0.1:{mcp_port}/mcp"
    api_server, api_thread, api_port = serve(api_app)
    with psycopg.connect(dsn) as conn:
        started = conn.execute("SELECT now()").fetchone()[0]

    def bearer(u):
        return {"Authorization": f"Bearer {tokens[u]}"}

    log: dict = {}
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{api_port}", timeout=240) as http:
            step("alice starts a draft ...")
            post = http.post(f"/claims/{args.claim}/recommendation?as_of={args.as_of}", headers=bearer("alice"))
            log["start"] = post.status_code
            run_id = need(post, "start the draft", 202)["run_id"]
            for _ in range(120):
                run = need(http.get(f"/runs/{run_id}", headers=bearer("alice")), "poll the run", 200)
                if run["status"] not in ("queued", "running"):
                    break
                time.sleep(2)
            log["run"] = {"status": run["status"], "steps": run["steps"], "saved": bool(run["recommendation_id"]),
                          "error": run["error"]}
            step(f"  run {run['status']}")
            current = need(http.get(f"/claims/{args.claim}/recommendation", headers=bearer("alice")),
                           "read the saved draft", 200)
            if current.get("recommendation") is None:
                steps = ", ".join(f"{s['step']}={s['status']}" for s in run["steps"]) or "none"
                raise LiveError(f"no draft was saved. run status: {run['status']}; error: {run['error']}; "
                                f"agent steps: {steps}. (decide_exchange_failed = Entra refused the Decide token: check "
                                "the Decide scope and the API app's permission and admin consent; save_failed = the MCP write was refused)")
            payload = current["recommendation"]["payload"]
            log["draft"] = {"outcome": payload["outcome"], "route_target": payload["route_target"],
                            "generated_by": payload["generated_by"], "claim_status": current["claim_status"],
                            "claim_version": current["claim_version"]}
            body = {"recommendation_id": current["recommendation"]["recommendation_id"], "action": "confirm",
                    "final_outcome": payload["outcome"], "route_target": payload["route_target"],
                    "expected_claim_version": current["claim_version"]}
            if payload["generated_by"] == "deterministic_fallback":      # a fallback cannot be confirmed: override it
                body.update(action="override", note="Live check: the automated draft fell back, so I review it by hand.",
                            override_category="other", agent_at_fault="none")
            log["bob_poll_alice_run"] = http.get(f"/runs/{run_id}", headers=bearer("bob")).status_code
            log["bob_decision"] = http.post(f"/claims/{args.claim}/decision", json=body, headers={
                **bearer("bob"), "Idempotency-Key": "live-" + uuid.uuid4().hex}).status_code
            with psycopg.connect(dsn) as conn:
                mid = conn.execute("SELECT claim_status, row_version FROM claims WHERE claim_id = %s", (args.claim,)).fetchone()
            key = "live-" + uuid.uuid4().hex
            step("alice records her decision ...")
            first = http.post(f"/claims/{args.claim}/decision", json=body, headers={**bearer("alice"), "Idempotency-Key": key})
            log["alice_decision"] = first.status_code
            need(first, "alice's decision", 200)
            replay = http.post(f"/claims/{args.claim}/decision", json=body, headers={**bearer("alice"), "Idempotency-Key": key})
            log["alice_replay"] = {"status": replay.status_code, "same_decision": replay.json().get("decision_id") == first.json().get("decision_id"),
                                   "replayed": replay.json().get("receipt", {}).get("replayed")}
            again = http.post(f"/claims/{args.claim}/decision", json=body, headers={**bearer("alice"), "Idempotency-Key": "live-" + uuid.uuid4().hex})
            log["alice_second_decision_status"] = again.status_code
            log["decision_response"] = {k: first.json().get(k) for k in ("new_claim_status", "claim_version_after", "below_floor")}
    except LiveError as exc:
        step(f"STOPPED: {exc}")
        log["stopped"] = str(exc)
        return 1
    finally:
        api_server.should_exit = mcp_server.should_exit = True
        api_thread.join(timeout=5)
        mcp_thread.join(timeout=5)

    with psycopg.connect(dsn) as conn:
        after = conn.execute("SELECT claim_status, row_version FROM claims WHERE claim_id = %s", (args.claim,)).fetchone()
        decisions = conn.execute("SELECT adjuster_id, action, final_outcome, new_claim_status, below_floor "
                                 "FROM adjuster_decisions WHERE claim_id = %s", (args.claim,)).fetchall()
        audit = conn.execute("SELECT source, user_id, action, decision, reason, outcome, below_floor FROM audit_events "
                             "WHERE occurred_at >= %s AND (action LIKE 'cms.%%' OR action LIKE 'api.%%') "
                             "AND action IN ('cms.submit_recommendation','cms.record_decision','api.record_decision') "
                             "ORDER BY occurred_at", (started,)).fetchall()
    evidence = {
        "note": "Live Entra run: real tokens, real on-behalf-of for Read (pipeline) and Decide (writes). No tokens, "
                "secrets or object ids recorded.",
        "mode": "mock (no model)" if args.mock else "live (model calls)", "claim": args.claim,
        "claim_status_before": list(before), "claim_status_after_bob_attempt": list(mid), "claim_status_after": list(after),
        "decision_rows": [dict(zip(("adjuster_id", "action", "final_outcome", "new_claim_status", "below_floor"), r)) for r in decisions],
        "audit_write_rows": [dict(zip(("source", "user", "action", "decision", "reason", "outcome", "below_floor"), r)) for r in audit],
        **log,
    }
    text = json.dumps(evidence, indent=2, default=str) + "\n"
    if any(t in text for t in tokens.values()) or "eyJ" in text or any(o and o.lower() in text.lower() for o in oids.values()):
        sys.exit("[live] REFUSING to write evidence: it contains a token or object id")
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(text, encoding="utf-8")
    step(f"wrote {args.out}")
    ok = (log["start"] == 202 and log["run"]["saved"] and log["bob_poll_alice_run"] == 403 and log["bob_decision"] == 403
          and tuple(mid) == tuple(before) and log["alice_decision"] == 200 and after[1] == before[1] + 1
          and log["alice_replay"]["replayed"] and log["alice_replay"]["same_decision"] and len(decisions) == 1
          and log["alice_second_decision_status"] in (409, 412))
    step("RESULT: " + ("PASS" if ok else "NOT AS EXPECTED, read the evidence file"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
