"""Module 8.3: the Decide scope. Reads need Read, writes need Decide; scope is necessary, never sufficient."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path

import psycopg
import pytest

from api.claimsense_api.ingest import ingest_all
from auth.entra import EntraVerifier
from contracts.common import ErrorCode
from db.roles import role_dsn
from mcp_server.app import build_server
from mcp_server.gateway import TOOL_SCOPES, Gateway
from tests.jwt_fixture import CONFIG, obo_token, resolver
from tests.mcp_fixture import set_test_oids

ROOT = Path(__file__).resolve().parents[1]
DATABASE_URL = os.environ["DATABASE_URL"]
READ_TOKEN, WRITE_TOKEN = "read-service-token", "write-service-token"
ALICES = "CLM-2024-1800"


def setup_module():
    ingest_all(DATABASE_URL, ROOT / "data" / "fixtures", ROOT / "data" / "supplementary")
    set_test_oids(DATABASE_URL)


@pytest.fixture()
def gw():
    return Gateway(dsn=role_dsn("mcp"), token=READ_TOKEN, write_token=WRITE_TOKEN, app_env="local",
                   verifier=EntraVerifier(CONFIG, CONFIG.mcp_client_id, resolver))


def local(token, user="alice"):
    return {"authorization": f"Bearer {token}", "x-claimsense-user": user}


def bearer(token):
    return {"authorization": f"Bearer {token}"}


def write_probe(gw, headers, claim=ALICES):
    """A stand-in write: goes through the same gate every real write tool uses."""
    return gw.call(headers, "cms.probe_write", claim, lambda i: {"wrote": True}, scope="decide")


def audit_reasons(user, action):
    with psycopg.connect(DATABASE_URL) as conn:
        return [r for (r,) in conn.execute("SELECT reason FROM audit_events WHERE user_id = %s AND action = %s "
                                           "ORDER BY occurred_at DESC LIMIT 3", (user, action)).fetchall()]


def test_every_registered_tool_has_a_scope_and_writes_are_decide():
    registered = {t.name for t in asyncio.run(build_server(Gateway(dsn=role_dsn("mcp"), app_env="local")).list_tools())}
    assert registered == set(TOOL_SCOPES), registered ^ set(TOOL_SCOPES)
    assert {t for t, s in TOOL_SCOPES.items() if s == "decide"} <= {
        "submit_recommendation", "record_adjuster_decision", "request_documents"}


def test_local_mode_read_token_cannot_write_and_write_token_cannot_read(gw):
    refused = write_probe(gw, local(READ_TOKEN))
    assert refused["ok"] is False and refused["error"]["code"] == "REFUSED"
    assert audit_reasons("alice", "cms.probe_write")[0] == "AZ-05 scope"
    assert write_probe(gw, local(WRITE_TOKEN)) == {"ok": True, "data": {"wrote": True}}
    cannot_read = gw.get_claim(local(WRITE_TOKEN), ALICES)
    assert cannot_read["ok"] is False and cannot_read["error"]["code"] == "REFUSED"
    assert gw.get_claim(local(READ_TOKEN), ALICES)["ok"] is True


def test_entra_read_token_cannot_write_and_decide_token_cannot_read(gw):
    read, decide = obo_token("alice", scp="Read"), obo_token("alice", scp="Decide")
    assert write_probe(gw, bearer(read))["error"]["code"] == "REFUSED"
    assert write_probe(gw, bearer(decide)) == {"ok": True, "data": {"wrote": True}}
    assert gw.get_claim(bearer(decide), ALICES)["error"]["code"] == "REFUSED"
    assert gw.whoami(bearer(decide))["error"]["code"] == "REFUSED"        # identity is a read
    assert gw.whoami(bearer(read))["ok"] is True
    both = obo_token("alice", scp="Read Decide")
    assert write_probe(gw, bearer(both))["ok"] is True and gw.get_claim(bearer(both), ALICES)["ok"] is True


def test_scope_is_necessary_not_sufficient(gw):
    # bob has the Decide scope but is not assigned alice's claim: still refused, and the refusal is the same shape
    refused = write_probe(gw, bearer(obo_token("bob", scp="Decide")))
    assert refused["ok"] is False and refused["error"]["code"] == "REFUSED"
    assert audit_reasons("bob", "cms.probe_write")[0] == "AZ-02 not assigned"


def test_a_token_with_no_known_scope_is_unauthenticated(gw):
    assert gw.whoami(bearer(obo_token("alice", scp="other")))["error"]["code"] == "UNAUTHENTICATED"


def test_write_scope_name_comes_from_config_and_is_case_insensitive(gw):
    assert CONFIG.mcp_write_scope_name == "Decide"
    assert write_probe(gw, bearer(obo_token("alice", scp="decide")))["ok"] is True


def test_the_pipeline_client_is_read_only_and_the_write_client_is_separate(monkeypatch):
    from api.claimsense_api.auth import Principal
    from claim_agents.orchestrator import source_for

    monkeypatch.setenv("MCP_SERVICE_TOKEN", READ_TOKEN)
    monkeypatch.setenv("MCP_WRITE_TOKEN", WRITE_TOKEN)
    _, pipeline_client = source_for("alice", "run-1", None, None)
    assert pipeline_client.write is False and pipeline_client._headers()["Authorization"] == f"Bearer {READ_TOKEN}"
    writer = Principal("alice", (), "req").write_client()                  # local mode
    assert writer.write is True and writer._headers()["Authorization"] == f"Bearer {WRITE_TOKEN}"
    for client in (pipeline_client, writer):
        assert "token" not in repr(client).lower().replace("user_token", "")
