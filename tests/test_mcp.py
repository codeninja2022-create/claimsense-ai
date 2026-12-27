from __future__ import annotations

import os
from datetime import date

import psycopg
import pytest

from api.claimsense_api.ingest import ingest_all
from contracts.common import ErrorCode
from dossier.assembly import assemble_dossier
from dossier.mcp_data_source import McpDataSource
from dossier.postgres_data_source import PostgresDataSource
from mcp_server.client import McpClient
from mcp_server.errors import McpError
from mcp_server.gateway import Gateway
from tests.mcp_fixture import TOKEN, mcp_url  # noqa: F401  (fixture)
from tests.test_coverage import DATABASE_URL, ROOT

AS_OF = date(2024, 12, 31)
MISSING = "CLM-2024-9999"


def setup_module():
    os.environ["EMBEDDING_PROVIDER"] = "fake"
    ingest_all(DATABASE_URL, ROOT / "data" / "fixtures", ROOT / "data" / "supplementary")


def client(url, user, **kw):
    return McpClient(user, url=url, token=TOKEN, retries=kw.pop("retries", 0), **kw)


def audit_rows(**where):
    clause = " AND ".join(f"{k} = %s" for k in {"source": "mcp", **where})
    where = {"source": "mcp", **where}          # API rows share the table; these tests judge MCP's own
    with psycopg.connect(DATABASE_URL) as conn:
        return conn.execute(f"SELECT user_id, action, resource, decision, reason FROM audit_events WHERE {clause}",
                            tuple(where.values())).fetchall()


@pytest.mark.parametrize("claim_id, user", [("CLM-2024-1800", "alice"), ("CLM-2024-2895", "david")])
def test_mcp_dossier_equals_direct_database_dossier(mcp_url, claim_id, user):
    direct = assemble_dossier(PostgresDataSource(dsn=DATABASE_URL), claim_id, AS_OF)
    via_mcp = assemble_dossier(McpDataSource(client(mcp_url, user)), claim_id, AS_OF)
    assert via_mcp.model_dump(mode="json") == direct.model_dump(mode="json")
    assert any(t.text is not None for t in via_mcp.document_texts)


def test_every_claim_scoped_tool_refuses_a_non_assignee_identically(mcp_url):
    bob = client(mcp_url, "bob")
    calls = [("get_claim", {}), ("get_claim_history", {}), ("get_policy_for_claim", {}), ("list_documents", {}),
             ("get_document_text", {"document_id": "DOC-00001"}), ("get_claim_view", {}),
             ("search_clauses", {"query": "collision coverage"})]
    for tool, extra in calls:
        bodies = []
        for claim_id in ("CLM-2024-1800", MISSING):          # alice's claim, and one that does not exist
            with pytest.raises(McpError) as caught:
                bob.call(tool, claim_id=claim_id, **extra)
            assert caught.value.code is ErrorCode.REFUSED
            bodies.append(str(caught.value))
        assert bodies[0] == bodies[1], tool                    # same refusal: IDs cannot be probed
    alice = client(mcp_url, "alice")
    assert alice.call("get_claim", claim_id="CLM-2024-1800")["claim_id"] == "CLM-2024-1800"
    assert alice.call("search_clauses", claim_id="CLM-2024-1800", query="collision coverage")["hits"]

    denied = audit_rows(user_id="bob", resource="claim/CLM-2024-1800", decision="denied")
    assert {a for _, a, *_ in denied} >= {"cms.get_claim", "pas.search_clauses", "dms.get_document_text"}
    assert all(reason.startswith("AZ-02") for *_, reason in denied)
    assert any(a == "pas.search_clauses" and d == "granted" for _, a, _, d, _ in audit_rows(user_id="alice"))


def test_senior_adjuster_reads_any_claim_but_auditor_and_unknown_user_do_not(mcp_url):
    assert client(mcp_url, "sam").call("get_claim", claim_id="CLM-2024-1800")["claim_id"] == "CLM-2024-1800"
    for user in ("audrey", "siu_sue"):
        with pytest.raises(McpError) as caught:
            client(mcp_url, user).call("get_claim", claim_id="CLM-2024-1800")
        assert caught.value.code is ErrorCode.REFUSED
    with pytest.raises(McpError) as caught:
        client(mcp_url, "mallory").call("get_claim", claim_id="CLM-2024-1800")
    assert caught.value.code is ErrorCode.UNAUTHENTICATED


def test_wrong_token_is_unauthenticated_and_audited_as_anonymous(mcp_url):
    with pytest.raises(McpError) as caught:
        McpClient("alice", url=mcp_url, token="wrong", retries=0).call("get_claim", claim_id="CLM-2024-1800")
    assert caught.value.code is ErrorCode.UNAUTHENTICATED
    assert any(r[3] == "denied" and r[4].startswith("AZ-01") for r in audit_rows(user_id="anonymous"))


def test_history_is_a_minimal_projection_authorised_through_the_parent(mcp_url):
    backend = PostgresDataSource(dsn=DATABASE_URL)
    with_siblings = next(
        (cid for cid in (f"CLM-2024-{n}" for n in (1800, 1873, 1946, 2019, 2092, 2165, 2238, 2311, 2384, 2457,
                                                    2530, 2603, 2676, 2749, 2822, 2895, 2968, 3041, 3114, 3187))
         if backend.get_claim_history(cid).same_policy or backend.get_claim_history(cid).same_vin_other_policy), None)
    assert with_siblings, "fixtures should contain at least one claim with a sibling"
    owner = backend.get_claim(with_siblings).assigned_adjuster
    data = client(mcp_url, str(owner)).call("get_claim_history", claim_id=with_siblings)
    items = data["same_policy"] + data["same_vin_other_policy"]
    assert items and all(set(i) == {"claim_id", "incident_date", "incident_type", "repair_estimate_usd", "outcome"}
                         for i in items)
    assert any(a == "cms.get_claim_history" for _, a, *_ in audit_rows(user_id=str(owner)))


def test_validation_and_unreachable_server(mcp_url):
    with pytest.raises(McpError) as caught:
        client(mcp_url, "alice").call("get_claim", claim_id="not-a-claim")
    assert caught.value.code is ErrorCode.VALIDATION
    with pytest.raises(McpError) as caught:
        client(mcp_url, "alice").call("search_clauses", claim_id="CLM-2024-1800", query="x" * 500)
    assert caught.value.code is ErrorCode.VALIDATION

    down = McpClient("alice", url="http://127.0.0.1:9/mcp", token=TOKEN, timeout=1.0, retries=1)
    with pytest.raises(McpError) as caught:
        down.call("get_claim", claim_id="CLM-2024-1800")
    assert caught.value.code is ErrorCode.UPSTREAM_UNAVAILABLE and caught.value.retryable


def test_audit_failure_fails_closed_and_returns_no_data():
    gateway = Gateway(token=TOKEN, app_env="local")
    fetched = []

    def broken_audit(*args, **kwargs):
        raise McpError(ErrorCode.UPSTREAM_UNAVAILABLE, retryable=True)
    gateway.audit = broken_audit
    headers = {"authorization": f"Bearer {TOKEN}", "x-claimsense-user": "alice"}
    result = gateway.call(headers, "cms.get_claim", "CLM-2024-1800", lambda i: fetched.append(1) or {"x": 1})

    assert result["ok"] is False and result["error"]["code"] == "UPSTREAM_UNAVAILABLE" and result["error"]["retryable"]
    assert fetched == []
