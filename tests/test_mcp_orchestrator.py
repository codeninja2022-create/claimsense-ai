from __future__ import annotations

import asyncio
import os
from datetime import date
from decimal import Decimal

import psycopg
import pytest

from api.claimsense_api.ingest import ingest_all
from claim_agents import orchestrator
from claim_agents.orchestrator import run_claim
from claim_agents.workflow_store import WorkflowStore
from contracts.decision import Outcome
from tests.mcp_fixture import TOKEN, mcp_url  # noqa: F401  (fixture)
from tests.test_coverage import DATABASE_URL, ROOT

AS_OF = date(2024, 12, 31)


def setup_module():
    os.environ["EMBEDDING_PROVIDER"] = "fake"
    ingest_all(DATABASE_URL, ROOT / "data" / "fixtures", ROOT / "data" / "supplementary")


@pytest.fixture(autouse=True)
def through_mcp(mcp_url, monkeypatch):  # noqa: F811
    monkeypatch.setenv("DATA_SOURCE", "mcp")
    monkeypatch.setenv("MCP_URL", mcp_url)
    monkeypatch.setenv("MCP_SERVICE_TOKEN", TOKEN)
    with psycopg.connect(DATABASE_URL) as conn:
        conn.execute("DELETE FROM agent_outputs")
        conn.execute("DELETE FROM workflow_runs")


def db(sql, *args):
    with psycopg.connect(DATABASE_URL) as conn:
        cur = conn.execute(sql, args)
        return cur.fetchall() if cur.description else None


def run(claim_id, user, **kw):
    return asyncio.run(run_claim(claim_id, AS_OF, user_id=user, mode="mock", **kw))


def test_mock_run_through_mcp_audits_every_read_including_coverage_search():
    result = run("CLM-2024-2895", "david")        # assigned to david

    rec = result.recommendation
    assert result.status == "succeeded" and rec.outcome is Outcome.APPROVE and rec.payout.net_usd == Decimal("8700.00")
    assert db("SELECT triggered_by FROM workflow_runs WHERE run_id = %s", result.run_id) == [("david",)]
    actions = {a for (a,) in db("SELECT DISTINCT action FROM audit_events WHERE user_id = 'david' AND resource = 'claim/CLM-2024-2895'")}
    assert {"cms.get_claim", "cms.get_claim_history", "pas.get_policy_for_claim", "dms.list_documents",
            "dms.get_document_text", "pas.search_clauses"} <= actions
    # Coverage's search carries the run id, and was authorised server-side like any claim read.
    assert db("SELECT decision FROM audit_events WHERE action = 'pas.search_clauses' AND run_id = %s", result.run_id) == [("granted",)]


def test_every_dossier_read_audit_row_carries_the_run_id():
    started = db("SELECT now()")[0][0]       # audit_events is append-only: only look at rows from this run
    result = run("CLM-2024-2895", "david")

    rows = db("SELECT action, run_id FROM audit_events WHERE user_id = 'david' "
              "AND resource = 'claim/CLM-2024-2895' AND occurred_at >= %s", started)
    assert rows and all(str(r) == result.run_id for _, r in rows)
    assert any(a == "cms.get_claim" for a, _ in rows)      # the very first read, before the run row existed


def test_a_refused_read_is_an_error_result_with_no_run_and_no_fallback():
    result = run("CLM-2024-1800", "bob")          # alice's claim

    assert result.status == "error" and result.recommendation is None and "REFUSED" in result.error
    assert db("SELECT count(*) FROM workflow_runs") == [(0,)]
    # The refused read is traceable by the id the error result returns, though no run row exists.
    assert db("SELECT decision FROM audit_events WHERE user_id = 'bob' AND action = 'cms.get_claim' AND run_id = %s", result.run_id) == [("denied",)]


def test_server_down_is_an_error_result_not_a_fallback(monkeypatch):
    monkeypatch.setenv("MCP_URL", "http://127.0.0.1:9/mcp")
    monkeypatch.setenv("MCP_TIMEOUT_SECONDS", "1")
    monkeypatch.setenv("MCP_RETRIES", "1")
    result = run("CLM-2024-2895", "david")

    assert result.status == "error" and result.recommendation is None and "UPSTREAM_UNAVAILABLE" in result.error
    assert db("SELECT count(*) FROM workflow_runs") == [(0,)]


def test_sweep_resumes_a_stuck_run_as_the_user_who_triggered_it():
    store = WorkflowStore()
    run_id, _ = store.begin("CLM-2024-2895", AS_OF, "h", "mock", 120, 300, triggered_by="david")
    db("UPDATE workflow_runs SET heartbeat_at = now() - interval '10 minutes' WHERE run_id = %s", run_id)
    orphan, _ = store.begin("CLM-2024-1800", AS_OF, "h", "mock", 120, 300)       # no triggered_by
    db("UPDATE workflow_runs SET heartbeat_at = now() - interval '10 minutes' WHERE run_id = %s", orphan)

    swept = asyncio.run(orchestrator.sweep_stuck_runs(store=store))

    assert [(r, s) for r, _, s, _ in swept] == [(run_id, "succeeded")]            # resumed as david, through MCP
    assert db("SELECT status FROM workflow_runs WHERE run_id = %s", orphan) == [("running",)]  # left for a user
