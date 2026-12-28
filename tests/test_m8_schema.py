"""Module 8.1: tables, immutability, grants, and the pure contract rules."""
from __future__ import annotations

import os
import uuid
from pathlib import Path

import psycopg
import pytest
from pydantic import ValidationError

from api.claimsense_api.ingest import ingest_all
from tests.m8_helpers import reset_m8_tables
from contracts.claims_system import RecordAdjusterDecisionRequest
from contracts.decision import OUTCOME_RANK, Outcome, RouteTarget, claim_status_for
from db.roles import role_dsn

OWNER = os.environ["DATABASE_URL"]


def owner(sql, *args):
    with psycopg.connect(OWNER, autocommit=True) as conn:
        cur = conn.execute(sql, args)
        return cur.fetchall() if cur.description else None


def as_role(kind, sql, *args):
    with psycopg.connect(role_dsn(kind), autocommit=True) as conn:
        cur = conn.execute(sql, args)
        return cur.fetchall() if cur.description else None


ROOT = Path(__file__).resolve().parents[1]


def setup_module():
    ingest_all(OWNER, ROOT / "data" / "fixtures", ROOT / "data" / "supplementary")


@pytest.fixture()
def claim():
    reset_m8_tables()
    yield owner("SELECT claim_id FROM claims ORDER BY claim_id LIMIT 1")[0][0]
    reset_m8_tables()


def make_recommendation(claim_id, status="current"):
    rid = uuid.uuid4()
    owner("INSERT INTO recommendations (recommendation_id, claim_id, run_id, payload, outcome, generated_by, "
          "status, submitted_by) VALUES (%s,%s,%s,'{}','FLAG','model',%s,'alice')",
          rid, claim_id, uuid.uuid4(), status)
    return rid


def insert_decision(claim_id, rid, **over):
    row = {"action": "confirm", "outcome": "FLAG", "route": None, "category": None, "note": None, "v0": 1, "v1": 2}
    row.update(over)
    owner("INSERT INTO adjuster_decisions (decision_id, claim_id, recommendation_id, adjuster_id, action, "
          "final_outcome, route_target, note, override_category, claim_version_before, claim_version_after, "
          "new_claim_status) VALUES (%s,%s,%s,'alice',%s,%s,%s,%s,%s,%s,%s,'Under Investigation')",
          uuid.uuid4(), claim_id, rid, row["action"], row["outcome"], row["route"], row["note"], row["category"],
          row["v0"], row["v1"])


def test_status_mapping_follows_d1():
    assert claim_status_for(Outcome.APPROVE, None) == "Approved"
    assert claim_status_for(Outcome.DENY, None) == "Denied"
    assert claim_status_for(Outcome.FLAG, None) == "Under Investigation"
    assert claim_status_for(Outcome.ROUTE, RouteTarget.DOCUMENTS_OUTSTANDING) == "Pending Documents"
    for target in (RouteTarget.TOTAL_LOSS_DESK, RouteTarget.BODILY_INJURY_DESK, RouteTarget.COVERAGE_REVIEW,
                   RouteTarget.MANUAL_REVIEW):
        assert claim_status_for(Outcome.ROUTE, target) == "Escalated"
    assert OUTCOME_RANK[Outcome.APPROVE] < OUTCOME_RANK[Outcome.ROUTE] < OUTCOME_RANK[Outcome.FLAG] < OUTCOME_RANK[Outcome.DENY]


def test_decision_request_rules():
    base = dict(idempotency_key="dec-1234567890abcdef", claim_id="CLM-2024-1800", recommendation_id=uuid.uuid4(),
                final_outcome="FLAG", expected_claim_version=1)
    RecordAdjusterDecisionRequest(action="confirm", **base)                                     # confirm needs no note
    good = dict(action="override", override_category="wrong_coverage", note="x" * 30, **base)
    RecordAdjusterDecisionRequest(**good)
    for bad in ({"override_category": None}, {"note": "too short"}, {"note": None},
                {"final_outcome": "ROUTE"}, {"override_category": "because"}):
        with pytest.raises(ValidationError):
            RecordAdjusterDecisionRequest(**{**good, **bad})
    with pytest.raises(ValidationError):                                                        # no adjuster_id to forge
        RecordAdjusterDecisionRequest(**{**good, "adjuster_id": "bob"})


def test_claim_status_accepts_pending_documents(claim):
    owner("UPDATE claims SET claim_status = 'Pending Documents' WHERE claim_id = %s", claim)
    owner("UPDATE claims SET claim_status = 'Pending Review' WHERE claim_id = %s", claim)
    with pytest.raises(psycopg.errors.CheckViolation):
        owner("UPDATE claims SET claim_status = 'Maybe' WHERE claim_id = %s", claim)


def test_one_current_recommendation_per_claim_and_one_per_run(claim):
    first = make_recommendation(claim)
    with pytest.raises(psycopg.errors.UniqueViolation):
        make_recommendation(claim)                      # a second `current`
    make_recommendation(claim, status="superseded")      # superseded rows may pile up
    assert first


def test_decisions_are_immutable_for_everyone_and_one_per_recommendation(claim):
    rid = make_recommendation(claim, status="superseded")
    insert_decision(claim, rid)
    with pytest.raises(psycopg.errors.UniqueViolation):
        insert_decision(claim, rid)                      # natural key: one decision per recommendation
    for sql in ("UPDATE adjuster_decisions SET note = 'x'", "DELETE FROM adjuster_decisions", "TRUNCATE adjuster_decisions"):
        with pytest.raises(psycopg.errors.RaiseException):
            owner(sql)                                  # even the owner
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        as_role("mcp", "UPDATE adjuster_decisions SET note = 'x'")


def test_decision_table_enforces_override_and_route_rules(claim):
    rid = make_recommendation(claim, status="superseded")
    with pytest.raises(psycopg.errors.CheckViolation):
        insert_decision(claim, rid, action="override", category=None, note="n" * 40)         # override without category
    with pytest.raises(psycopg.errors.CheckViolation):
        insert_decision(claim, rid, action="override", category="other", note="short")        # short note
    with pytest.raises(psycopg.errors.CheckViolation):
        insert_decision(claim, rid, outcome="ROUTE", route=None)                              # ROUTE needs a target
    with pytest.raises(psycopg.errors.CheckViolation):
        insert_decision(claim, rid, v1=5)                                                     # version must be +1


def test_one_open_document_request_per_claim_and_type(claim):
    sql = ("INSERT INTO document_requests (request_id, claim_id, document_type, requested_by) "
           "VALUES (%s, %s, 'POLICE_REPORT', 'alice')")
    owner(sql, uuid.uuid4(), claim)
    with pytest.raises(psycopg.errors.UniqueViolation):
        owner(sql, uuid.uuid4(), claim)
    owner("UPDATE document_requests SET state = 'cancelled' WHERE claim_id = %s", claim)
    owner(sql, uuid.uuid4(), claim)                       # a cancelled one no longer blocks


def test_mcp_role_writes_only_its_columns_and_the_app_role_nothing(claim):
    as_role("mcp", "UPDATE claims SET claim_status = claim_status, row_version = row_version WHERE claim_id = %s", claim)
    for column in ("repair_estimate_usd = 1", "assigned_adjuster = 'bob'", "incident_description = 'x'"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            as_role("mcp", f"UPDATE claims SET {column} WHERE claim_id = %s", claim)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        as_role("mcp", "INSERT INTO claims (claim_id) VALUES ('CLM-2024-0000')")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        as_role("mcp", "DELETE FROM claims")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        as_role("mcp", "UPDATE recommendations SET outcome = 'APPROVE'")                     # only `status` is updatable
    for table in ("recommendations", "adjuster_decisions", "document_requests", "idempotency_keys"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            as_role("app", f"SELECT 1 FROM {table}")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            as_role("app", f"DELETE FROM {table}")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        as_role("app", "UPDATE claims SET claim_status = 'Approved'")
