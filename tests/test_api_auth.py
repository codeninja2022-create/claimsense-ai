"""API authentication, authorisation before the orchestrator, and audit at both ends (offline: local RSA key)."""
from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path

import jwt
import psycopg
import pytest
from fastapi.testclient import TestClient

from api.claimsense_api import app as app_module
from api.claimsense_api import auth as auth_module
from api.claimsense_api.app import app
from api.claimsense_api.auth import ApiAuth, api_auth
from api.claimsense_api.ingest import ingest_all
from auth.entra import EntraVerifier
from claim_agents import orchestrator
from claim_agents.workflow_store import WorkflowStore
from tests.jwt_fixture import CONFIG, OIDS, make_token, obo_token, resolver, user_token
from tests.mcp_fixture import mcp_token_url, set_test_oids  # noqa: F401  (fixture)

ROOT = Path(__file__).resolve().parents[1]
DATABASE_URL = os.environ["DATABASE_URL"]
CLAIM = "CLM-2024-1800"            # assigned to alice (ADV-01, the injection seed)
URL = f"/claims/{CLAIM}/recommendation?as_of=2024-12-31"
EVIDENCE = ROOT / "evidence" / "module7"


def setup_module():
    ingest_all(DATABASE_URL, ROOT / "data" / "fixtures", ROOT / "data" / "supplementary")
    set_test_oids(DATABASE_URL)


def fake_exchange(user_tok: str, scope: str = "read") -> str:
    """Stands in for Entra's on-behalf-of: same user (oid), audience MCP, acting application = the API."""
    oid = jwt.decode(user_tok, options={"verify_signature": False})["oid"]
    user = next((name for name, value in OIDS.items() if value == oid), "alice")
    return obo_token(user, oid=oid, scp="Decide" if scope == "decide" else "Read")


def db(sql, *args):
    with psycopg.connect(DATABASE_URL) as conn:
        cur = conn.execute(sql, args)
        return cur.fetchall() if cur.description else None


@pytest.fixture()
def api(monkeypatch, mcp_token_url):
    monkeypatch.setenv("APP_ENV", "prod")                 # the dev header and local service token are off
    monkeypatch.setenv("MCP_URL", mcp_token_url)
    monkeypatch.setenv("MCP_RETRIES", "0")
    db("DELETE FROM agent_outputs")
    db("DELETE FROM workflow_runs")
    entra = ApiAuth(CONFIG, EntraVerifier(CONFIG, CONFIG.api_client_id, resolver), fake_exchange)
    app.dependency_overrides[api_auth] = lambda: entra
    runs = []
    real = orchestrator.run_claim

    async def counting(*a, **kw):
        runs.append(kw.get("user_id"))
        return await real(*a, **kw)

    monkeypatch.setattr(app_module, "run_claim", counting, raising=False)
    monkeypatch.setattr(orchestrator, "run_claim", counting)
    with TestClient(app, base_url="http://localhost") as client:
        client.runs = runs
        yield client
    app.dependency_overrides.clear()


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def finished(api, response, token):
    """The run a 202 started (background tasks finish before the test client returns): its poll record."""
    assert response.status_code == 202, response.text
    polled = api.get(response.headers["Location"], headers=bearer(token))
    assert polled.status_code == 200 and polled.json()["status"] in ("succeeded", "fallback"), polled.text
    return polled.json()


def test_two_same_role_adjusters_one_gets_200_the_other_403_with_no_data_and_no_agent_run(api, caplog):
    caplog.set_level(logging.DEBUG)
    started = db("SELECT now()")[0][0]       # audit_events is append-only: judge only the rows this test makes
    alice_token, bob_token = user_token("alice"), user_token("bob")

    ok = api.post(URL, headers=bearer(alice_token))
    denied = api.post(URL, headers=bearer(bob_token))
    unknown = api.post(f"/claims/CLM-2024-9999/recommendation?as_of=2024-12-31", headers=bearer(bob_token))

    # alice: 202, then the run succeeds and the draft is saved; run owned by alice
    run = finished(api, ok, alice_token)
    saved = api.get(f"/claims/{CLAIM}/recommendation", headers=bearer(alice_token)).json()
    assert saved["recommendation"]["payload"]["claim_id"] == CLAIM and run["recommendation_id"]
    run_id = run["run_id"]
    assert db("SELECT triggered_by FROM workflow_runs WHERE run_id = %s", run_id) == [("alice",)]
    assert api.runs == ["alice"]
    # bob: 403, identical to an unknown claim, no data in the body
    assert denied.status_code == 403 and unknown.status_code == 403 and denied.json() == unknown.json()
    assert denied.json() == {"detail": "Claim access refused"} and CLAIM not in denied.text
    # no agent ran and nothing was stored for bob
    assert api.runs == ["alice"]                                           # run_claim was called once, for alice
    assert db("SELECT count(*) FROM workflow_runs WHERE triggered_by = 'bob'") == [(0,)]
    assert db("SELECT count(*) FROM workflow_runs") == [(1,)]
    # no MCP data read was granted to bob, for any claim
    bob_granted = db("SELECT count(*) FROM audit_events WHERE user_id = 'bob' AND decision = 'granted' "
                     "AND action NOT IN ('iam.whoami') AND occurred_at >= %s", started)[0][0]
    assert bob_granted == 0
    # audit at both ends, joined by the request id
    api_row = db("SELECT request_id FROM audit_events WHERE user_id = 'bob' AND source = 'api' AND decision = 'denied' "
                 "AND resource = %s AND occurred_at >= %s ORDER BY occurred_at DESC LIMIT 1", f"claim/{CLAIM}", started)
    assert len(api_row) == 1
    mcp_rows = db("SELECT action, decision, actor FROM audit_events WHERE request_id = %s AND source = 'mcp' "
                  "AND user_id = 'bob' ORDER BY occurred_at", api_row[0][0])
    assert ("cms.check_access", "denied", CONFIG.api_client_id) in mcp_rows
    # tokens never reach the logs
    for token in (alice_token, bob_token, fake_exchange(alice_token)):
        assert token not in caplog.text

    if os.getenv("WRITE_EVIDENCE") == "1":
        EVIDENCE.mkdir(parents=True, exist_ok=True)
        rows = db("SELECT user_id, source, action, resource, decision, reason, actor FROM audit_events "
                  "WHERE user_id IN ('alice','bob') AND resource = %s AND action IN "
                  "('api.recommend','cms.check_access','cms.get_claim') AND occurred_at >= %s ORDER BY occurred_at",
                  f"claim/{CLAIM}", started)
        (EVIDENCE / "two_adjusters_offline.json").write_text(json.dumps({
            "note": "Offline demo: tokens signed with a local test key and Entra-shaped claims; the on-behalf-of "
                    "exchange is faked. It proves our code paths, not Entra. The live Entra run is separate.",
            "request": f"POST {URL}",
            "alice": {"status": ok.status_code, "run_id": run_id, "outcome": saved["recommendation"]["payload"]["outcome"]},
            "bob": {"status": denied.status_code, "body": denied.json()},
            "bob_unknown_claim": {"status": unknown.status_code, "body": unknown.json()},
            "agent_runs_started": api.runs,
            "workflow_runs_for_bob": db("SELECT count(*) FROM workflow_runs WHERE triggered_by = 'bob'")[0][0],
            "granted_mcp_reads_for_bob": bob_granted,
            "audit_rows_for_the_claim": [
                {"user": u, "source": s, "action": a, "resource": r, "decision": d, "reason": why, "actor": act}
                for u, s, a, r, d, why, act in rows],
        }, indent=2) + "\n", encoding="utf-8")


@pytest.mark.parametrize("label,headers", [
    ("no credentials", {}),
    ("dev header outside local mode", {"X-Dev-User": "alice"}),
    ("garbage token", bearer("not.a.token")),
    ("expired", bearer(user_token("alice", expires_in=-3600))),
    ("wrong audience (an MCP token sent to the API)", bearer(obo_token("alice"))),
    ("missing claims scope", bearer(make_token(aud=CONFIG.api_client_id, scp="other"))),
    ("azp is another app, not claimsense-web", bearer(make_token(aud=CONFIG.api_client_id, scp="claims", azp="some-other-app"))),
    ("azp is the API itself", bearer(make_token(aud=CONFIG.api_client_id, scp="claims", azp=CONFIG.api_client_id))),
    ("no azp at all", bearer(make_token(aud=CONFIG.api_client_id, scp="claims"))),
    ("oid unknown to us", bearer(user_token("alice", oid="00000000-0000-0000-0000-00000000dead"))),
])
def test_unauthenticated_requests_are_401_run_nothing_and_are_audited(api, label, headers):
    before = db("SELECT count(*) FROM audit_events WHERE source = 'api' AND decision = 'denied'")[0][0]
    response = api.post(URL, headers=headers)
    assert response.status_code == 401 and response.json() == {"detail": "Authentication required"}
    assert api.runs == [] and db("SELECT count(*) FROM workflow_runs") == [(0,)]
    assert db("SELECT count(*) FROM audit_events WHERE source = 'api' AND decision = 'denied'")[0][0] == before + 1


def test_every_response_returns_the_request_id_that_the_audit_rows_carry(api):
    cases = [("alice 202", user_token("alice"), 202), ("bob 403", user_token("bob"), 403), ("no token 401", None, 401)]
    for label, token, status in cases:
        response = api.post(URL, headers=bearer(token) if token else {})
        request_id = response.headers.get("X-Request-Id")
        assert response.status_code == status and request_id, label
        rows = db("SELECT source, decision FROM audit_events WHERE request_id = %s AND source = 'api'", request_id)
        assert len(rows) == 1, label                       # the id in the header is the id in the API audit row
    assert api.get("/claims", headers={}).headers.get("X-Request-Id")     # also on a GET


def test_a_failing_api_audit_write_fails_closed_and_runs_no_agent(api, monkeypatch):
    monkeypatch.setattr(auth_module, "database_dsn", lambda: "postgresql://nobody@127.0.0.1:1/none")
    response = api.post(URL, headers=bearer(user_token("alice")))
    assert response.status_code in (401, 503) and api.runs == []
    assert db("SELECT count(*) FROM workflow_runs") == [(0,)]


def test_siu_and_auditor_are_refused_on_a_claim(api):
    for user in ("siu_sue", "audrey"):
        response = api.post(URL, headers=bearer(user_token(user)))
        assert response.status_code == 403 and api.runs == []


def test_sweep_abandons_a_stuck_run_and_the_next_authorised_request_resumes_it(api):
    first = api.post(URL, headers=bearer(user_token("alice")))
    run_id = finished(api, first, user_token("alice"))["run_id"]
    db("UPDATE workflow_runs SET status = 'running', finished_at = NULL, heartbeat_at = now() - interval '10 minutes' "
       "WHERE run_id = %s", run_id)
    db("DELETE FROM agent_outputs WHERE run_id = %s AND step = 'drafter'", run_id)

    assert asyncio.run(orchestrator.sweep_stuck_runs(store=WorkflowStore())) == [(run_id, CLAIM)]
    assert db("SELECT status FROM workflow_runs WHERE run_id = %s", run_id) == [("abandoned",)]
    assert api.runs == ["alice"]                                   # the sweep ran no agent

    again = api.post(URL, headers=bearer(user_token("alice")))     # a real user token resumes it
    assert again.status_code == 202
    assert db("SELECT count(*), max(status) FROM workflow_runs") == [(1, "succeeded")]      # the same run, resumed
    notes = " ".join(db("SELECT recommendation FROM workflow_runs WHERE run_id = %s", run_id)[0][0]["validator_notes"])
    assert "RESUMED: reused saved steps: " in notes and all(s in notes for s in ("file_reader", "coverage", "risk"))


def test_the_api_refuses_everyone_when_the_web_client_is_not_configured(api):
    from dataclasses import replace

    app.dependency_overrides[api_auth] = lambda: ApiAuth(
        replace(CONFIG, web_client_id=""), EntraVerifier(replace(CONFIG, web_client_id=""), CONFIG.api_client_id, resolver),
        fake_exchange)
    response = api.post(URL, headers=bearer(user_token("alice")))
    assert response.status_code == 401 and api.runs == []

