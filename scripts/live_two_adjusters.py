"""Live two-user access test against the real Entra tenant.

    python scripts/live_two_adjusters.py [--claim CLM-2024-1800] [--as-of 2024-12-31] [--mock]

Needs: .env with the ENTRA_* values, Postgres up and migrated, `data/supplementary/entra_oids.local.csv` ingested.
You sign in twice by device code (alice, then bob). The script then runs the real MCP server and the real API in
this process (APP_ENV=prod: no dev header, no local service token), with real signature checks against the tenant
keys and a real on-behalf-of exchange, and:

  1. POST /claims/<claim>/recommendation as alice   -> expect 200 with a recommendation
  2. the same as bob (same role, not assigned)       -> expect 403
  3. bob on a claim that does not exist              -> expect the same 403 body
  4. no token                                        -> expect 401

It writes evidence/module7/two_adjusters_live.json: statuses, bodies, audit rows grouped by request id, and the
proof that bob's request started no run and made no model call. No token, secret or object id is written.
Default mode is live (the agents call the model; cents, up to about two minutes). --mock runs the same pipeline
without a model, in which case the "no model call" proof is trivial and the evidence says so.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import socket
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402
import msal  # noqa: E402
import psycopg  # noqa: E402
import uvicorn  # noqa: E402

from env_config import load_env  # noqa: E402

REQUIRED = ("ENTRA_TENANT_ID", "ENTRA_WEB_CLIENT_ID", "ENTRA_API_CLIENT_ID", "ENTRA_API_CLIENT_SECRET",
            "ENTRA_MCP_CLIENT_ID")
MISSING_CLAIM = "CLM-2024-9999"


def step(msg: str) -> None:
    print(f"[live] {msg}", flush=True)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def serve(app, port: int | None = None) -> tuple[uvicorn.Server, threading.Thread, int]:
    port = port or free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.1)
    return server, thread, port


def payload(token: str) -> dict:
    body = token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))


def sign_in(user: str, authority: str, client_id: str, scope: str, expected_oid: str) -> str:
    app = msal.PublicClientApplication(client_id, authority=authority)
    flow = app.initiate_device_flow(scopes=[scope])
    if "user_code" not in flow:
        sys.exit(f"[live] device flow failed: {flow.get('error')}: {flow.get('error_description')}")
    print(f"\n[live] SIGN IN AS {user.upper()} (use a private window so you do not reuse the other user):", flush=True)
    print(f"[live] {flow['message']}", flush=True)
    result = app.acquire_token_by_device_flow(flow)
    if "access_token" not in result:
        sys.exit(f"[live] sign-in failed: {result.get('error')}: {result.get('error_description')}")
    if payload(result["access_token"]).get("oid", "").lower() != expected_oid.lower():
        sys.exit(f"[live] you signed in as someone other than {user} (oid does not match our users table). Stopping.")
    step(f"{user} signed in (token held in memory only)")
    return result["access_token"]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--claim", default="CLM-2024-1800", help="a claim assigned to alice")
    ap.add_argument("--as-of", default="2024-12-31")
    ap.add_argument("--mock", action="store_true", help="run the pipeline without calling a model")
    ap.add_argument("--out", default=str(ROOT / "evidence" / "module7" / "two_adjusters_live.json"))
    args = ap.parse_args()

    load_env()
    missing = [n for n in REQUIRED if not os.getenv(n)]
    if missing:
        sys.exit(f"[live] missing in .env: {', '.join(missing)}")
    # Real posture: dev header and local service token are off. Dev-only DB role passwords match docker-compose.
    os.environ.update({"APP_ENV": "prod", "SWEEP_STUCK_ON_STARTUP": "0", "MCP_RETRIES": "1", "MCP_TIMEOUT_SECONDS": "30",
                       "RECOMMENDATION_MODE": "mock" if args.mock else "live"})
    os.environ.setdefault("MCP_DB_PASSWORD", "claimsense_mcp_dev")
    os.environ.setdefault("APP_DB_PASSWORD", "claimsense_app_dev")

    from api.claimsense_api.app import app as api_app
    from auth.entra import EntraConfig
    from claim_agents import orchestrator
    from db.migrate import database_dsn
    from db.roles import role_dsn
    from mcp_server.app import build_server
    from mcp_server.gateway import Gateway

    dsn = database_dsn()
    with psycopg.connect(dsn) as conn:
        oids = dict(conn.execute("SELECT user_id, idp_oid FROM users WHERE user_id IN ('alice', 'bob')").fetchall())
        owner = conn.execute("SELECT assigned_adjuster FROM claims WHERE claim_id = %s", (args.claim,)).fetchone()
    if not all(oids.get(u) for u in ("alice", "bob")):
        sys.exit("[live] alice or bob has no idp_oid: fill entra_oids.local.csv and run `python -m api.claimsense_api.ingest`")
    if owner is None or owner[0] != "alice":
        sys.exit(f"[live] {args.claim} must be assigned to alice (it is assigned to {owner[0] if owner else 'nobody'})")

    config = EntraConfig.from_env()
    api_scope = os.getenv("ENTRA_API_SCOPE") or f"api://{config.api_client_id}/{config.api_scope_name}"
    tokens = {u: sign_in(u, config.authority, config.web_client_id, api_scope, oids[u]) for u in ("alice", "bob")}

    # the real MCP server (real token verification) and the real API, in this process
    mcp_port = free_port()
    mcp_server, mcp_thread, _ = serve(
        build_server(Gateway(dsn=role_dsn("mcp")), port=mcp_port).streamable_http_app(), mcp_port)
    os.environ["MCP_URL"] = f"http://127.0.0.1:{mcp_port}/mcp"
    api_server, api_thread, api_port = serve(api_app)
    base = f"http://127.0.0.1:{api_port}"

    runs_started: list[str] = []
    real_run = orchestrator.run_claim

    async def counting(*a, **kw):
        runs_started.append(kw.get("user_id"))
        return await real_run(*a, **kw)

    orchestrator.run_claim = counting
    with psycopg.connect(dsn) as conn:
        started = conn.execute("SELECT now()").fetchone()[0]
    url = "/claims/{}/recommendation?as_of=" + args.as_of
    calls = {}
    try:
        with httpx.Client(base_url=base, timeout=240) as http:
            for label, claim, token in (("alice", args.claim, tokens["alice"]), ("bob", args.claim, tokens["bob"]),
                                        ("bob_unknown_claim", MISSING_CLAIM, tokens["bob"]),
                                        ("no_token", args.claim, None)):
                step(f"POST as {label} ...")
                headers = {"Authorization": f"Bearer {token}"} if token else {}
                resp = http.post(url.format(claim), headers=headers)
                calls[label] = resp
                step(f"  -> HTTP {resp.status_code}")
    finally:
        orchestrator.run_claim = real_run
        api_server.should_exit = mcp_server.should_exit = True
        api_thread.join(timeout=5)
        mcp_thread.join(timeout=5)

    # ---- evidence ----
    with psycopg.connect(dsn) as conn:
        rows = conn.execute(
            "SELECT request_id, source, user_id, action, resource, decision, reason, actor, run_id "
            "FROM audit_events WHERE occurred_at >= %s AND user_id IN ('alice', 'bob', 'anonymous') "
            "ORDER BY occurred_at", (started,)).fetchall()
        bob_runs = conn.execute("SELECT count(*) FROM workflow_runs WHERE triggered_by = 'bob' AND started_at >= %s",
                                (started,)).fetchone()[0]
        bob_steps = conn.execute(
            "SELECT count(*) FROM agent_outputs a JOIN workflow_runs w USING (run_id) "
            "WHERE w.triggered_by = 'bob' AND w.started_at >= %s", (started,)).fetchone()[0]
        alice_run = (calls["alice"].json().get("run_id") if calls["alice"].status_code == 200 else None)
        alice_tokens = conn.execute("SELECT coalesce(sum(tokens), 0), count(*) FROM agent_outputs WHERE run_id = %s",
                                    (alice_run,)).fetchone() if alice_run else (0, 0)
        bob_granted_reads = conn.execute(
            "SELECT count(*) FROM audit_events WHERE occurred_at >= %s AND user_id = 'bob' AND decision = 'granted' "
            "AND action <> 'iam.whoami'", (started,)).fetchone()[0]

    by_request: dict[str, list[dict]] = {}
    for rid, source, user, action, resource, decision, reason, actor, run_id in rows:
        by_request.setdefault(str(rid), []).append({
            "source": source, "user": user, "action": action, "resource": resource, "decision": decision,
            "reason": reason, "acting_app": "claimsense-api" if actor == config.api_client_id else actor,
            "run_id": str(run_id) if run_id else None})

    def request_for(label: str, user: str, resource_claim: str | None) -> dict:
        wanted = {"alice": ("api.recommend",), "bob": ("api.recommend",), "bob_unknown_claim": ("api.recommend",),
                  "no_token": ("api.authenticate",)}[label]
        for rid, items in by_request.items():
            for item in items:
                if (item["source"] == "api" and item["action"] in wanted and item["user"] == user
                        and (resource_claim is None or item["resource"] == f"claim/{resource_claim}")):
                    return {"request_id": rid, "audit_rows": items}
        return {"request_id": None, "audit_rows": []}

    def response(label: str) -> dict:
        resp = calls[label]
        body = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
        if resp.status_code == 200:
            rec = body["recommendation"]
            body = {"run_id": body["run_id"], "status": body["status"], "outcome": rec["outcome"],
                    "route_target": rec.get("route_target"), "coverage_line": rec["coverage_line"],
                    "generated_by": rec["generated_by"], "responding_clauses": [c for c in rec["responding_clauses"]]}
        return {"http_status": resp.status_code, "body": body}

    evidence = {
        "note": "Live run against the real Entra tenant: real device-code tokens, real signature checks against the "
                "tenant keys, a real on-behalf-of exchange, real MCP server and API (APP_ENV=prod). No tokens, "
                "secrets or object ids are recorded.",
        "mode": "mock (no model)" if args.mock else "live (model calls)",
        "claim": args.claim, "request": f"POST /claims/{{claim}}/recommendation?as_of={args.as_of}",
        "alice": {**response("alice"), **request_for("alice", "alice", args.claim)},
        "bob": {**response("bob"), **request_for("bob", "bob", args.claim)},
        "bob_unknown_claim": {**response("bob_unknown_claim"), **request_for("bob_unknown_claim", "bob", MISSING_CLAIM)},
        "no_token": {**response("no_token"), **request_for("no_token", "anonymous", None)},
        "bob_403_identical_to_unknown_claim": calls["bob"].status_code == calls["bob_unknown_claim"].status_code == 403
                                              and calls["bob"].json() == calls["bob_unknown_claim"].json(),
        "proof_bob_started_nothing": {
            "run_claim_calls_by_user": runs_started,
            "workflow_runs_started_for_bob": bob_runs,
            "agent_step_checkpoints_for_bob": bob_steps,
            "granted_mcp_reads_for_bob": bob_granted_reads,
            "model_calls_for_bob": 0 if bob_steps == 0 and "bob" not in runs_started else "unknown",
            "alice_run_agent_steps_and_tokens": {"steps": alice_tokens[1], "tokens": int(alice_tokens[0])},
            "model_proof_note": "no run and no agent step were created for bob, so no agent (and no model) ran for him"
                                + (" (this run used --mock, so no model ran for anyone)" if args.mock else
                                   "; alice's run did call the model (tokens above)"),
        },
    }
    text = json.dumps(evidence, indent=2) + "\n"
    leaked = [t for t in tokens.values() if t in text] + (["eyJ"] if "eyJ" in text else [])
    leaked += [o for o in oids.values() if o and o.lower() in text.lower()]
    if leaked:
        sys.exit("[live] REFUSING to write evidence: it contains a token or object id")
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(text, encoding="utf-8")
    step(f"wrote {args.out}")
    ok = (calls["alice"].status_code == 200 and calls["bob"].status_code == 403
          and evidence["bob_403_identical_to_unknown_claim"] and calls["no_token"].status_code == 401
          and runs_started == ["alice"] and bob_runs == 0 and bob_steps == 0 and bob_granted_reads == 0)
    step("RESULT: " + ("PASS (alice 200, bob 403 identical to unknown claim, bob started nothing)" if ok
                       else "NOT AS EXPECTED, read the evidence file"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
