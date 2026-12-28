"""Module 8.5: record_adjuster_decision, the only door through which claim_status changes."""
from __future__ import annotations

import copy
import os
import uuid
from pathlib import Path

import psycopg
import pytest

from api.claimsense_api.ingest import ingest_all
from db.roles import role_dsn
from mcp_server.gateway import Gateway
from tests.m8_helpers import reset_m8_tables
from tests.mcp_fixture import TOKEN, mcp_url  # noqa: F401  (fixture)
from tests.test_m8_recommendations import AS_OF, CLAIM, READ, WRITE, hdr, key, make_rec, version  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
DATABASE_URL = os.environ["DATABASE_URL"]
_BASE: dict = {}


def setup_module():
    os.environ["EMBEDDING_PROVIDER"] = "fake"
    ingest_all(DATABASE_URL, ROOT / "data" / "fixtures", ROOT / "data" / "supplementary")


@pytest.fixture(scope="module", autouse=True)
def base_recommendation(mcp_url):  # noqa: F811
    """One real mock-mode run through the MCP door; every test works on copies with fresh run ids."""
    saved_env = {k: os.environ.get(k) for k in ("DATA_SOURCE", "MCP_URL", "MCP_SERVICE_TOKEN")}
    os.environ.update(DATA_SOURCE="mcp", MCP_URL=mcp_url, MCP_SERVICE_TOKEN=TOKEN)
    reset_m8_tables()
    with psycopg.connect(DATABASE_URL) as conn:
        conn.execute("DELETE FROM agent_outputs")
        conn.execute("DELETE FROM workflow_runs")
    _BASE.update(make_rec())
    for k, v in saved_env.items():
        os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
    yield


@pytest.fixture(autouse=True)
def clean():
    reset_m8_tables()
    with psycopg.connect(DATABASE_URL) as conn:
        conn.execute("UPDATE claims SET claim_status = 'Pending Review', row_version = 1 WHERE claim_id = %s", (CLAIM,))


@pytest.fixture()
def gw():
    return Gateway(dsn=role_dsn("mcp"), token=READ, write_token=WRITE, app_env="local")


def variant(**changes) -> dict:
    """A recommendation for CLAIM with a fresh run id; the real mock run is made once and reused."""
    rec = copy.deepcopy(_BASE)
    rec["run_id"] = str(uuid.uuid4())
    rec.update(changes)
    return rec


def saved(gw, rec=None, user="david") -> str:
    out = gw.submit_recommendation(hdr(user), CLAIM, key(), version(), rec or variant())
    assert out["ok"], out
    return out["data"]["recommendation_id"]


def decide(gw, rid, action="confirm", outcome="APPROVE", route=None, user="david", v=None, k=None, token=WRITE, **kw):
    return gw.record_adjuster_decision(hdr(user, token), CLAIM, k or key(), rid, action, outcome, route,
                                       v or version(), kw.get("note"), kw.get("category"), kw.get("agent"))


def status():
    with psycopg.connect(DATABASE_URL) as conn:
        return conn.execute("SELECT claim_status, row_version FROM claims WHERE claim_id = %s", (CLAIM,)).fetchone()


def count(table):
    with psycopg.connect(DATABASE_URL) as conn:
        return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


NOTE = "Photos show prior damage that the estimate ignores, so I am changing this."


def test_recommending_alone_never_changes_claim_status(gw):
    saved(gw)
    assert status() == ("Pending Review", 1)


def test_confirm_approve_sets_status_bumps_version_and_keeps_code_payout(gw):
    rec = variant()
    assert rec["outcome"] == "APPROVE"
    out = decide(gw, saved(gw, rec))
    assert out["ok"], out
    data = out["data"]
    assert (data["new_claim_status"], data["claim_version_after"], data["below_floor"]) == ("Approved", 2, False)
    assert status() == ("Approved", 2)
    with psycopg.connect(DATABASE_URL) as conn:
        adj, net = conn.execute("SELECT adjuster_id, payout->>'net_usd' FROM adjuster_decisions").fetchone()
        audit = conn.execute("SELECT outcome, below_floor FROM audit_events WHERE action = 'cms.record_decision' "
                             "AND decision = 'granted' ORDER BY occurred_at DESC LIMIT 1").fetchone()
    assert adj == "david" and float(net) == float(rec["payout"]["net_usd"])
    assert audit == ("APPROVE", False)


def test_override_to_deny_requires_category_and_a_long_note(gw):
    rid = saved(gw)
    assert decide(gw, rid, "override", "DENY")["error"]["code"] == "VALIDATION"
    assert decide(gw, rid, "override", "DENY", note="too short", category="other")["error"]["code"] == "VALIDATION"
    assert status() == ("Pending Review", 1) and count("adjuster_decisions") == 0
    ok = decide(gw, rid, "override", "DENY", note=NOTE, category="missed_fraud_signal", agent="risk")
    assert ok["ok"] and ok["data"]["new_claim_status"] == "Denied" and status() == ("Denied", 2)


def test_override_below_the_floor_is_flagged_everywhere(gw):
    flag = variant(outcome="FLAG", route_target=None, payout=None, floor_outcome="FLAG", floor_route_target=None)
    rid = saved(gw, flag)
    out = decide(gw, rid, "override", "APPROVE", note=NOTE, category="other")
    assert out["ok"] and out["data"]["below_floor"] is True
    with psycopg.connect(DATABASE_URL) as conn:
        assert conn.execute("SELECT below_floor FROM adjuster_decisions").fetchone() == (True,)
        assert conn.execute("SELECT below_floor FROM audit_events WHERE action = 'cms.record_decision' "
                            "AND decision = 'granted' ORDER BY occurred_at DESC LIMIT 1").fetchone() == (True,)


def test_override_to_approve_recomputes_the_payout_in_code(gw):
    flag = variant(outcome="FLAG", route_target=None, payout=None, floor_outcome="FLAG", floor_route_target=None)
    out = decide(gw, saved(gw, flag), "override", "APPROVE", note=NOTE, category="other")
    assert out["ok"]
    with psycopg.connect(DATABASE_URL) as conn:
        payout = conn.execute("SELECT payout FROM adjuster_decisions").fetchone()[0]
    assert payout and set(payout) >= {"gross_usd", "deductible_usd", "net_usd"}


def test_route_documents_outstanding_maps_to_pending_documents(gw):
    rec = variant(outcome="ROUTE", route_target="documents_outstanding", payout=None, floor_outcome="ROUTE",
                  floor_route_target="documents_outstanding")
    out = decide(gw, saved(gw, rec), "confirm", "ROUTE", "documents_outstanding")
    assert out["data"]["new_claim_status"] == "Pending Documents" and status()[0] == "Pending Documents"


def test_other_route_maps_to_escalated(gw):
    rec = variant(outcome="ROUTE", route_target="coverage_review", payout=None, floor_outcome="ROUTE",
                  floor_route_target="coverage_review")
    assert decide(gw, saved(gw, rec), "confirm", "ROUTE", "coverage_review")["data"]["new_claim_status"] == "Escalated"


def test_confirm_must_equal_the_recommendation(gw):
    rid = saved(gw)
    assert decide(gw, rid, "confirm", "DENY")["error"]["code"] == "VALIDATION"
    assert status() == ("Pending Review", 1)


def test_a_fallback_recommendation_cannot_be_confirmed_only_overridden(gw):
    fb = variant(generated_by="deterministic_fallback", outcome="ROUTE", route_target="manual_review", payout=None,
                 judgments=[], responding_clauses=[], floor_outcome="ROUTE", floor_route_target="manual_review")
    rid = saved(gw, fb)
    assert decide(gw, rid, "confirm", "ROUTE", "manual_review")["error"]["code"] == "STATE_CONFLICT"
    assert decide(gw, rid, "override", "ROUTE", "coverage_review", note=NOTE, category="other")["ok"]


def test_a_second_decision_on_the_same_recommendation_is_refused(gw):
    rid = saved(gw)
    assert decide(gw, rid)["ok"]
    again = decide(gw, rid, v=2)
    assert again["error"]["code"] == "STATE_CONFLICT"
    assert count("adjuster_decisions") == 1


def test_same_key_replays_without_a_second_change(gw):
    rid = saved(gw)
    k = key()
    first = decide(gw, rid, k=k, v=1)
    again = decide(gw, rid, k=k, v=1)
    assert again["data"]["receipt"]["replayed"] is True and again["data"]["decision_id"] == first["data"]["decision_id"]
    assert status() == ("Approved", 2) and count("adjuster_decisions") == 1


def test_stale_version_is_refused_and_changes_nothing(gw):
    rid = saved(gw)
    out = decide(gw, rid, v=7)
    assert out["error"]["code"] == "VERSION_CONFLICT" and status() == ("Pending Review", 1)
    assert count("adjuster_decisions") == 0


def test_two_adjusters_racing_exactly_one_wins(gw):
    """sam (senior) and david both decide from version 1: one commits, the other is told the claim changed."""
    rid = saved(gw)
    first = decide(gw, rid, user="sam")
    second = decide(gw, rid, "override", "DENY", user="david", v=1, note=NOTE, category="other")
    assert first["ok"] and not second["ok"]
    assert second["error"]["code"] in ("VERSION_CONFLICT", "STATE_CONFLICT")
    assert status() == ("Approved", 2) and count("adjuster_decisions") == 1


@pytest.mark.parametrize("user,token", [("david", READ), ("alice", WRITE), ("siu_sue", WRITE), ("audrey", WRITE)])
def test_refused_callers_change_nothing(gw, user, token):
    rid = saved(gw)
    assert decide(gw, rid, user=user, token=token)["error"]["code"] == "REFUSED"
    assert status() == ("Pending Review", 1) and count("adjuster_decisions") == 0


def test_unlicensed_adjuster_cannot_decide(gw):
    rid = saved(gw)
    with psycopg.connect(DATABASE_URL) as conn:
        conn.execute("UPDATE users SET licensed = false WHERE user_id = 'david'")
    try:
        out = decide(gw, rid)
    finally:
        with psycopg.connect(DATABASE_URL) as conn:
            conn.execute("UPDATE users SET licensed = true WHERE user_id = 'david'")
    assert out["error"]["code"] == "REFUSED" and status() == ("Pending Review", 1)


def test_a_superseded_recommendation_cannot_be_decided(gw):
    old = saved(gw)
    saved(gw)
    assert decide(gw, old)["error"]["code"] == "STATE_CONFLICT"


def test_unknown_recommendation_is_refused(gw):
    saved(gw)
    assert decide(gw, str(uuid.uuid4()))["error"]["code"] == "REFUSED"


def test_decisions_are_immutable_even_for_the_mcp_role(gw):
    assert decide(gw, saved(gw))["ok"]
    with psycopg.connect(role_dsn("mcp")) as conn:
        for sql in ("UPDATE adjuster_decisions SET note = 'x'", "DELETE FROM adjuster_decisions"):
            with pytest.raises(psycopg.Error):
                conn.execute(sql)
            conn.rollback()


def test_history_lists_the_decision_and_is_entitlement_checked(gw):
    assert decide(gw, saved(gw))["ok"]
    rows = gw.get_decision_history(hdr("david", READ), CLAIM)["data"]
    assert [r["final_outcome"] for r in rows] == ["APPROVE"] and rows[0]["adjuster_id"] == "david"
    assert gw.get_decision_history(hdr("alice", READ), CLAIM)["error"]["code"] == "REFUSED"


# ---------------- 8.6 request_documents ----------------
def with_missing(*types):
    rec = variant(outcome="ROUTE", route_target="documents_outstanding", payout=None, floor_outcome="ROUTE",
                  floor_route_target="documents_outstanding")
    rec["facts"]["documents_missing"] = list(types)
    return rec


def ask(gw, types, user="david", k=None, token=WRITE):
    return gw.request_documents(hdr(user, token), CLAIM, k or key(), types)


def test_request_documents_drafts_only_what_code_lists_as_missing(gw):
    saved(gw, with_missing("POLICE_REPORT", "REPAIR_ESTIMATE"))
    out = ask(gw, ["POLICE_REPORT"])
    assert out["ok"] and out["data"]["requests"][0]["state"] == "draft" and out["data"]["receipt"]["status"] == "created"
    assert status() == ("Pending Review", 1)               # a request never changes claim_status


def test_a_type_not_listed_as_missing_is_refused(gw):
    saved(gw, with_missing("POLICE_REPORT"))
    assert ask(gw, ["REPAIR_ESTIMATE"])["error"]["code"] == "STATE_CONFLICT" and count("document_requests") == 0


def test_one_open_request_per_type_a_new_key_returns_the_existing(gw):
    saved(gw, with_missing("POLICE_REPORT"))
    first = ask(gw, ["POLICE_REPORT"])
    again = ask(gw, ["POLICE_REPORT"])
    assert again["data"]["receipt"]["status"] == "unchanged"
    assert again["data"]["requests"][0]["request_id"] == first["data"]["requests"][0]["request_id"]
    assert count("document_requests") == 1


def test_same_key_replays(gw):
    saved(gw, with_missing("POLICE_REPORT"))
    k = key()
    ask(gw, ["POLICE_REPORT"], k=k)
    assert ask(gw, ["POLICE_REPORT"], k=k)["data"]["receipt"]["replayed"] is True and count("document_requests") == 1


def test_no_current_recommendation_and_bad_input(gw):
    assert ask(gw, ["POLICE_REPORT"])["error"]["code"] == "STATE_CONFLICT"
    saved(gw, with_missing("POLICE_REPORT"))
    assert ask(gw, [])["error"]["code"] == "VALIDATION"
    assert ask(gw, ["POLICE_REPORT", "POLICE_REPORT"])["error"]["code"] == "VALIDATION"
    assert ask(gw, "POLICE_REPORT")["error"]["code"] == "VALIDATION"


@pytest.mark.parametrize("user,token", [("david", READ), ("alice", WRITE), ("siu_sue", WRITE), ("audrey", WRITE)])
def test_document_requests_are_refused_for_the_wrong_caller(gw, user, token):
    saved(gw, with_missing("POLICE_REPORT"))
    assert ask(gw, ["POLICE_REPORT"], user=user, token=token)["error"]["code"] == "REFUSED"
    assert count("document_requests") == 0


def test_list_document_requests(gw):
    saved(gw, with_missing("POLICE_REPORT"))
    ask(gw, ["POLICE_REPORT"])
    rows = gw.list_document_requests(hdr("david", READ), CLAIM)["data"]
    assert [(r["document_type"], r["state"]) for r in rows] == [("POLICE_REPORT", "draft")]
    assert gw.list_document_requests(hdr("alice", READ), CLAIM)["error"]["code"] == "REFUSED"
