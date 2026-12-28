"""Module 8.4: saving a recommendation (a draft), the review queue, SIU's flag-only door, partial outputs."""
from __future__ import annotations

import asyncio
import os
import uuid
from datetime import date
from pathlib import Path

import psycopg
import pytest

from api.claimsense_api.ingest import ingest_all
from claim_agents.orchestrator import run_claim
from contracts.common import ErrorCode
from db.roles import role_dsn
from mcp_server.gateway import Gateway
from tests.m8_helpers import reset_m8_tables
from tests.mcp_fixture import TOKEN, mcp_url  # noqa: F401  (fixture)

ROOT = Path(__file__).resolve().parents[1]
DATABASE_URL = os.environ["DATABASE_URL"]
READ, WRITE = "read-service-token", "write-service-token"
CLAIM = "CLM-2024-2895"          # assigned to david
AS_OF = date(2024, 12, 31)


def setup_module():
    os.environ["EMBEDDING_PROVIDER"] = "fake"
    ingest_all(DATABASE_URL, ROOT / "data" / "fixtures", ROOT / "data" / "supplementary")


@pytest.fixture(autouse=True)
def clean(mcp_url, monkeypatch):  # noqa: F811
    monkeypatch.setenv("DATA_SOURCE", "mcp")
    monkeypatch.setenv("MCP_URL", mcp_url)
    monkeypatch.setenv("MCP_SERVICE_TOKEN", TOKEN)
    reset_m8_tables()
    with psycopg.connect(DATABASE_URL) as conn:
        conn.execute("DELETE FROM agent_outputs")
        conn.execute("DELETE FROM workflow_runs")
    with psycopg.connect(DATABASE_URL) as conn:
        conn.execute("UPDATE claims SET claim_status = 'Pending Review' WHERE claim_id = %s", (CLAIM,))


@pytest.fixture()
def gw():
    return Gateway(dsn=role_dsn("mcp"), token=READ, write_token=WRITE, app_env="local")


def hdr(user, token=WRITE):
    return {"authorization": f"Bearer {token}", "x-claimsense-user": user}


def make_rec(claim=CLAIM, user="david"):
    result = asyncio.run(run_claim(claim, AS_OF, user_id=user, mode="mock"))
    return result.recommendation.model_dump(mode="json")


def version(claim=CLAIM):
    with psycopg.connect(DATABASE_URL) as conn:
        return conn.execute("SELECT row_version FROM claims WHERE claim_id = %s", (claim,)).fetchone()[0]


def key():
    return "k" + uuid.uuid4().hex


def submit(gw, rec, user="david", k=None, v=None, claim=CLAIM, token=WRITE):
    return gw.submit_recommendation(hdr(user, token), claim, k or key(), v or version(claim), rec)


def test_submit_saves_a_draft_and_never_touches_claim_status(gw):
    rec = make_rec()
    out = submit(gw, rec)
    assert out["ok"] and out["data"]["receipt"]["status"] == "created"
    with psycopg.connect(DATABASE_URL) as conn:
        assert conn.execute("SELECT claim_status FROM claims WHERE claim_id = %s", (CLAIM,)).fetchone()[0] == "Pending Review"
        assert conn.execute("SELECT count(*) FROM recommendations WHERE status = 'current'").fetchone()[0] == 1
        row = conn.execute("SELECT outcome, below_floor FROM audit_events WHERE action = 'cms.submit_recommendation' "
                           "AND decision = 'granted' ORDER BY occurred_at DESC LIMIT 1").fetchone()
    assert row[0] == rec["outcome"]


def test_same_key_replays_and_same_run_new_key_is_unchanged(gw):
    rec = make_rec()
    k = key()
    first = submit(gw, rec, k=k)
    again = submit(gw, rec, k=k)
    assert again["data"]["receipt"]["replayed"] is True
    assert again["data"]["recommendation_id"] == first["data"]["recommendation_id"]
    other = submit(gw, rec)                          # new key, same (claim, run)
    assert other["data"]["receipt"]["status"] == "unchanged"
    assert other["data"]["recommendation_id"] == first["data"]["recommendation_id"]
    with psycopg.connect(DATABASE_URL) as conn:
        assert conn.execute("SELECT count(*) FROM recommendations").fetchone()[0] == 1


def test_same_key_different_body_is_a_conflict(gw):
    k = key()
    submit(gw, make_rec(), k=k)
    out = submit(gw, make_rec(), k=k)                # a different run id, so a different body
    assert out["error"]["code"] == ErrorCode.IDEMPOTENCY_CONFLICT.value


def test_newer_run_supersedes_while_undecided(gw):
    first = submit(gw, make_rec())["data"]["recommendation_id"]
    second = submit(gw, make_rec())["data"]
    assert second["supersedes"] == first
    with psycopg.connect(DATABASE_URL) as conn:
        assert dict(conn.execute("SELECT recommendation_id::text, status FROM recommendations").fetchall()) == {
            first: "superseded", second["recommendation_id"]: "current"}


def test_stale_claim_version_is_refused_and_saves_nothing(gw):
    out = submit(gw, make_rec(), v=version() + 5)
    assert out["error"]["code"] == ErrorCode.VERSION_CONFLICT.value
    with psycopg.connect(DATABASE_URL) as conn:
        assert conn.execute("SELECT count(*) FROM recommendations").fetchone()[0] == 0


def test_a_decided_recommendation_cannot_be_superseded(gw):
    first = submit(gw, make_rec())["data"]["recommendation_id"]
    with psycopg.connect(DATABASE_URL) as conn:       # owner inserts a decision directly, as 8.5 will via the tool
        conn.execute("INSERT INTO adjuster_decisions (decision_id, claim_id, recommendation_id, adjuster_id, action, "
                     "final_outcome, claim_version_before, claim_version_after, new_claim_status) "
                     "VALUES (gen_random_uuid(), %s, %s, 'david', 'confirm', 'APPROVE', 1, 2, 'Approved')",
                     (CLAIM, first))
    out = submit(gw, make_rec())
    assert out["error"]["code"] == ErrorCode.STATE_CONFLICT.value


@pytest.mark.parametrize("user,token,why", [
    ("david", READ, "read-only token"),
    ("alice", WRITE, "not assigned"),
    ("siu_sue", WRITE, "siu is read only"),
    ("audrey", WRITE, "auditor"),
])
def test_refused_writes_save_nothing(gw, user, token, why):
    out = submit(gw, make_rec(), user=user, token=token)
    assert out["error"]["code"] == ErrorCode.REFUSED.value, why
    with psycopg.connect(DATABASE_URL) as conn:
        assert conn.execute("SELECT count(*) FROM recommendations").fetchone()[0] == 0


def test_unlicensed_adjuster_is_refused(gw):
    with psycopg.connect(DATABASE_URL) as conn:
        conn.execute("UPDATE users SET licensed = false WHERE user_id = 'david'")
    try:
        out = submit(gw, make_rec())
    finally:
        with psycopg.connect(DATABASE_URL) as conn:
            conn.execute("UPDATE users SET licensed = true WHERE user_id = 'david'")
    assert out["error"]["code"] == ErrorCode.REFUSED.value
    with psycopg.connect(DATABASE_URL) as conn:
        assert conn.execute("SELECT count(*) FROM audit_events WHERE reason LIKE 'AZ-06%%'").fetchone()[0] >= 1


def test_missing_key_and_malformed_recommendation_are_validation_errors(gw):
    assert gw.submit_recommendation(hdr("david"), CLAIM, "", version(), make_rec())["error"]["code"] == "VALIDATION"
    assert submit(gw, {"nonsense": 1})["error"]["code"] == "VALIDATION"
    assert submit(gw, make_rec(), claim="bad", v=1)["error"]["code"] == "VALIDATION"


def test_review_queue_lists_own_undecided_recommendations(gw):
    submit(gw, make_rec())
    mine = gw.list_review_queue(hdr("david", READ))["data"]
    assert [r["claim_id"] for r in mine] == [CLAIM] and mine[0]["partial"] is False
    assert gw.list_review_queue(hdr("alice", READ))["data"] == []
    assert [r["claim_id"] for r in gw.list_review_queue(hdr("sam", READ))["data"]] == [CLAIM]
    assert gw.list_review_queue(hdr("siu_sue", READ))["error"]["code"] == "REFUSED"


def test_get_recommendation_returns_current_with_version(gw):
    submit(gw, make_rec())
    data = gw.get_recommendation(hdr("david", READ), CLAIM)["data"]
    assert data["recommendation"]["status"] == "current" and data["decision"] is None
    assert data["claim_version"] == version()
    assert gw.get_recommendation(hdr("alice", READ), CLAIM)["error"]["code"] == "REFUSED"


def test_siu_sees_only_flag_claims_and_can_only_read(gw):
    rec = make_rec()
    rec["outcome"] = "FLAG"
    # a FLAG recommendation, placed by the owner for this test
    with psycopg.connect(DATABASE_URL) as conn:
        conn.execute("INSERT INTO recommendations (recommendation_id, claim_id, run_id, payload, outcome, generated_by, "
                     "submitted_by) VALUES (gen_random_uuid(), %s, gen_random_uuid(), '{}', 'FLAG', 'model', 'david')",
                     (CLAIM,))
    assert gw.check_claim_access(hdr("siu_sue", READ), CLAIM)["ok"]
    assert gw.check_claim_access(hdr("siu_sue", READ), CLAIM, "run")["error"]["code"] == "REFUSED"
    assert gw.check_claim_access(hdr("siu_sue", READ), "CLM-2024-1800")["error"]["code"] == "REFUSED"
    assert gw.check_claim_access(hdr("audrey", READ), CLAIM)["error"]["code"] == "REFUSED"
    assert [c["claim_id"] for c in gw.list_flagged_claims(hdr("siu_sue", READ))["data"]] == [CLAIM]
    assert gw.list_flagged_claims(hdr("david", READ))["error"]["code"] == "REFUSED"
    with psycopg.connect(DATABASE_URL) as conn:
        assert conn.execute("SELECT reason FROM audit_events WHERE user_id = 'siu_sue' AND decision = 'granted' AND action = 'cms.check_access' "
                            "ORDER BY occurred_at DESC LIMIT 1").fetchone()[0] == "AZ-04 siu flag claim"


def test_floor_is_recorded_on_a_model_recommendation():
    rec = make_rec()
    assert rec["floor_outcome"] in ("APPROVE", "ROUTE", "FLAG", "DENY")
    assert rec["partial_outputs"] == []


def test_partial_outputs_label_steps_and_keep_only_the_error_class():
    from types import SimpleNamespace

    from claim_agents.orchestrator import partial_outputs

    saved = {
        "file_reader": SimpleNamespace(status="ok", output={"documents": []}, error=None),
        "coverage": SimpleNamespace(status="failed", output=None,
                                    error="HTTPError: https://secret.example/project-123 said no"),
    }
    store = SimpleNamespace(get_step=lambda run_id, step: saved.get(step))
    parts = partial_outputs(store, "run-1")
    assert [(p.step, p.status) for p in parts] == [("file_reader", "ok"), ("coverage", "failed")]
    assert parts[0].output == {"documents": []} and parts[1].output is None
    assert parts[1].error_class == "HTTPError" and "secret.example" not in parts[1].model_dump_json()
