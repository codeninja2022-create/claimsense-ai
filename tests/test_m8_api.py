"""Module 8.7: async recommendation run, review routes, and write routes with the Decide token (offline)."""
from __future__ import annotations

import os
import uuid
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient

from api.claimsense_api import runs as runs_mod
from api.claimsense_api.app import app
from api.claimsense_api.auth import ApiAuth, api_auth
from api.claimsense_api.ingest import ingest_all
from auth.entra import EntraVerifier
from tests.jwt_fixture import CONFIG, resolver, user_token
from tests.m8_helpers import reset_m8_tables
from tests.mcp_fixture import mcp_token_url, set_test_oids  # noqa: F401  (fixture)
from tests.test_api_auth import bearer, db, fake_exchange

ROOT = Path(__file__).resolve().parents[1]
DATABASE_URL = os.environ["DATABASE_URL"]
CLAIM = "CLM-2024-1800"                  # alice's
URL = f"/claims/{CLAIM}/recommendation?as_of=2024-12-31"


def setup_module():
    ingest_all(DATABASE_URL, ROOT / "data" / "fixtures", ROOT / "data" / "supplementary")
    set_test_oids(DATABASE_URL)


@pytest.fixture()
def api(monkeypatch, mcp_token_url):
    monkeypatch.setenv("APP_ENV", "prod")
    monkeypatch.setenv("MCP_URL", mcp_token_url)
    monkeypatch.setenv("MCP_RETRIES", "0")
    reset_m8_tables()
    db("DELETE FROM agent_outputs")
    db("DELETE FROM workflow_runs")
    db("UPDATE claims SET claim_status = 'Pending Review', row_version = 1 WHERE claim_id = %s", CLAIM)
    runs_mod.RUNS.clear()
    entra = ApiAuth(CONFIG, EntraVerifier(CONFIG, CONFIG.api_client_id, resolver), fake_exchange)
    app.dependency_overrides[api_auth] = lambda: entra
    with TestClient(app, base_url="http://localhost") as client:
        yield client
    app.dependency_overrides.clear()


def key():
    return "k" + uuid.uuid4().hex


def draft(api, user="alice"):
    r = api.post(URL, headers=bearer(user_token(user)))
    assert r.status_code == 202
    return r


def test_post_returns_202_with_location_and_the_run_finishes_with_a_saved_draft(api):
    r = draft(api)
    run_id = r.json()["run_id"]
    assert r.headers["Location"] == f"/runs/{run_id}"
    run = api.get(f"/runs/{run_id}", headers=bearer(user_token("alice"))).json()
    assert run["status"] == "succeeded" and run["recommendation_id"] and run["error"] is None
    assert {s["step"] for s in run["steps"]} == {"file_reader", "coverage", "risk", "drafter"}
    assert db("SELECT claim_status FROM claims WHERE claim_id = %s", CLAIM) == [("Pending Review",)]   # still a draft
    queue = api.get("/review-queue", headers=bearer(user_token("alice"))).json()
    assert [q["claim_id"] for q in queue] == [CLAIM]


def test_a_run_is_visible_only_to_the_entitled_and_unknown_looks_the_same(api):
    run_id = draft(api).json()["run_id"]
    bob = api.get(f"/runs/{run_id}", headers=bearer(user_token("bob")))
    unknown = api.get(f"/runs/{uuid.uuid4()}", headers=bearer(user_token("bob")))
    assert bob.status_code == 403 and unknown.status_code == 403 and bob.json() == unknown.json()
    assert api.get("/runs/not-a-uuid", headers=bearer(user_token("alice"))).status_code == 403
    assert api.get(f"/runs/{run_id}").status_code == 401


def test_too_many_concurrent_runs_is_429_and_starts_nothing(api, monkeypatch):
    monkeypatch.setenv("MAX_CONCURRENT_RUNS", "1")
    runs_mod.RUNS["busy"] = {"run_id": "busy", "claim_id": "CLM-2024-2895", "user_id": "david", "status": "running",
                             "recommendation_id": None, "error": None}
    r = api.post(URL, headers=bearer(user_token("alice")))
    assert r.status_code == 429 and r.headers["Retry-After"] and db("SELECT count(*) FROM workflow_runs") == [(0,)]


def test_siu_cannot_start_a_run_even_on_a_flag_claim(api):
    db("INSERT INTO recommendations (recommendation_id, claim_id, run_id, payload, outcome, generated_by, submitted_by) "
       "VALUES (gen_random_uuid(), %s, gen_random_uuid(), '{}', 'FLAG', 'model', 'alice')", CLAIM)
    assert api.post(URL, headers=bearer(user_token("siu_sue"))).status_code == 403
    assert api.get("/siu/claims", headers=bearer(user_token("siu_sue"))).json()[0]["claim_id"] == CLAIM
    assert api.get(f"/claims/{CLAIM}/recommendation", headers=bearer(user_token("siu_sue"))).status_code == 200


def decision_body(rec, **kw):
    return {"recommendation_id": rec["recommendation"]["recommendation_id"], "action": "confirm",
            "final_outcome": rec["recommendation"]["payload"]["outcome"],
            "route_target": rec["recommendation"]["payload"]["route_target"],
            "expected_claim_version": rec["claim_version"], **kw}


def test_confirm_through_the_api_changes_status_with_the_deciders_own_token(api):
    draft(api)
    alice = bearer(user_token("alice"))
    rec = api.get(f"/claims/{CLAIM}/recommendation", headers=alice).json()
    body = decision_body(rec)
    assert api.post(f"/claims/{CLAIM}/decision", json=body).status_code == 401
    assert api.post(f"/claims/{CLAIM}/decision", json=body, headers=alice).status_code == 422     # no Idempotency-Key
    k = key()
    ok = api.post(f"/claims/{CLAIM}/decision", json=body, headers={**alice, "Idempotency-Key": k})
    assert ok.status_code == 200, ok.text
    again = api.post(f"/claims/{CLAIM}/decision", json=body, headers={**alice, "Idempotency-Key": k})
    assert again.json()["decision_id"] == ok.json()["decision_id"] and again.json()["receipt"]["replayed"] is True
    row = db("SELECT claim_status, row_version FROM claims WHERE claim_id = %s", CLAIM)[0]
    assert row[1] == 2 and row[0] == ok.json()["new_claim_status"]
    history = api.get(f"/claims/{CLAIM}/history", headers=alice).json()
    assert [h["adjuster_id"] for h in history] == ["alice"]
    # a second decision with a new key: conflict; stale version: 412
    other = api.post(f"/claims/{CLAIM}/decision", json=body, headers={**alice, "Idempotency-Key": key()})
    assert other.status_code in (409, 412)


def test_body_cannot_name_an_adjuster_and_bob_is_refused(api):
    draft(api)
    alice, bob = bearer(user_token("alice")), bearer(user_token("bob"))
    rec = api.get(f"/claims/{CLAIM}/recommendation", headers=alice).json()
    forged = {**decision_body(rec), "adjuster_id": "sam"}
    assert api.post(f"/claims/{CLAIM}/decision", json=forged, headers={**alice, "Idempotency-Key": key()}).status_code == 422
    denied = api.post(f"/claims/{CLAIM}/decision", json=decision_body(rec), headers={**bob, "Idempotency-Key": key()})
    unknown = api.post("/claims/CLM-2024-9999/decision", json=decision_body(rec), headers={**bob, "Idempotency-Key": key()})
    assert denied.status_code == 403 and denied.json() == unknown.json()
    assert db("SELECT count(*) FROM adjuster_decisions") == [(0,)]


def test_override_without_a_reason_is_422_and_stale_version_is_412(api):
    draft(api)
    alice = bearer(user_token("alice"))
    rec = api.get(f"/claims/{CLAIM}/recommendation", headers=alice).json()
    bad = decision_body(rec, action="override", final_outcome="DENY", route_target=None)
    assert api.post(f"/claims/{CLAIM}/decision", json=bad, headers={**alice, "Idempotency-Key": key()}).status_code == 422
    stale = decision_body(rec, expected_claim_version=9)
    assert api.post(f"/claims/{CLAIM}/decision", json=stale, headers={**alice, "Idempotency-Key": key()}).status_code == 412
    assert db("SELECT claim_status FROM claims WHERE claim_id = %s", CLAIM) == [("Pending Review",)]


def test_the_pipeline_token_alone_cannot_write(api):
    """The Read token (what run_claim holds) is refused by every write tool."""
    from mcp_server.client import McpClient
    from tests.jwt_fixture import obo_token
    from tests.test_api_auth import OIDS
    reader = McpClient("alice", user_token=obo_token("alice", oid=OIDS["alice"], scp="Read"))
    from mcp_server.errors import McpError
    with pytest.raises(McpError) as exc:
        reader.call("request_documents", claim_id=CLAIM, idempotency_key=key(), document_types=["POLICE_REPORT"])
    assert exc.value.code.value == "REFUSED"


def test_a_failed_decide_exchange_is_reported_with_its_reason_not_as_unavailable(api, monkeypatch):
    """The run succeeds on the Read token; getting the Decide token fails. The run says exactly that."""
    from auth.obo import OboError

    def exchange(user_tok, scope="read"):
        if scope == "decide":
            raise OboError("invalid_grant AADSTS65001")
        return fake_exchange(user_tok, scope)

    entra = ApiAuth(CONFIG, EntraVerifier(CONFIG, CONFIG.api_client_id, resolver), exchange)
    app.dependency_overrides[api_auth] = lambda: entra
    r = api.post(URL, headers=bearer(user_token("alice")))
    run = api.get(r.headers["Location"], headers=bearer(user_token("alice"))).json()
    assert run["status"] == "error" and run["error"] == "decide_exchange_failed: invalid_grant AADSTS65001"
    assert run["recommendation_id"] is None and db("SELECT count(*) FROM recommendations") == [(0,)]
    assert db("SELECT count(*) FROM adjuster_decisions") == [(0,)]
