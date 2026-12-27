"""MCP verifies Entra on-behalf-of tokens in resolve_identity (offline: local RSA key)."""
from __future__ import annotations

import os
from pathlib import Path

import psycopg
import pytest

from api.claimsense_api.ingest import ingest_all
from contracts.common import ErrorCode
from mcp_server.client import McpClient
from mcp_server.errors import McpError
from tests.jwt_fixture import CONFIG, make_token, obo_token, user_token
from tests.mcp_fixture import TOKEN, mcp_token_url, set_test_oids  # noqa: F401  (fixture)

ROOT = Path(__file__).resolve().parents[1]
DATABASE_URL = os.environ["DATABASE_URL"]
ALICES_CLAIM = "CLM-2024-1800"


def setup_module():
    ingest_all(DATABASE_URL, ROOT / "data" / "fixtures", ROOT / "data" / "supplementary")
    set_test_oids(DATABASE_URL)


def call(url, token, tool, **args):
    return McpClient(None, url=url, user_token=token, retries=0, timeout=10).call(tool, **args)


def refused_with(url, token, tool, code, **args):
    with pytest.raises(McpError) as err:
        call(url, token, tool, **args)
    assert err.value.code is code


def audit(sql, *args):
    with psycopg.connect(DATABASE_URL) as conn:
        return conn.execute(sql, args).fetchall()


def test_a_valid_delegated_token_is_accepted_and_the_audit_row_names_the_acting_app(mcp_token_url):
    assert call(mcp_token_url, obo_token("alice"), "whoami") == {
        "user_id": "alice", "roles": ["adjuster"], "licensed": True}
    assert call(mcp_token_url, obo_token("alice"), "check_claim_access", claim_id=ALICES_CLAIM) == {"allowed": True}
    claim = call(mcp_token_url, obo_token("alice"), "get_claim", claim_id=ALICES_CLAIM)
    assert claim["claim_id"] == ALICES_CLAIM
    rows = audit("SELECT actor, source, decision FROM audit_events WHERE user_id = 'alice' AND action = 'cms.get_claim' "
                 "ORDER BY occurred_at DESC LIMIT 1")
    assert rows == [(CONFIG.api_client_id, "mcp", "granted")]


def test_same_role_other_adjuster_is_refused_and_audited(mcp_token_url):
    refused_with(mcp_token_url, obo_token("bob"), "check_claim_access", ErrorCode.REFUSED, claim_id=ALICES_CLAIM)
    refused_with(mcp_token_url, obo_token("bob"), "get_claim", ErrorCode.REFUSED, claim_id=ALICES_CLAIM)
    assert audit("SELECT decision FROM audit_events WHERE user_id = 'bob' AND resource = %s "
                 "AND action = 'cms.get_claim' ORDER BY occurred_at DESC LIMIT 1", f"claim/{ALICES_CLAIM}") == [("denied",)]
    assert audit("SELECT count(*) FROM audit_events WHERE user_id = 'bob' AND decision = 'granted' "
                 "AND resource = %s", f"claim/{ALICES_CLAIM}") == [(0,)]


@pytest.mark.parametrize("label,token", [
    ("the user's API-audience token (wrong audience)", lambda: user_token("alice")),
    ("acting application is not the API", lambda: make_token(aud=CONFIG.mcp_client_id, scp="Read", azp="web-client")),
    ("no azp at all", lambda: make_token(aud=CONFIG.mcp_client_id, scp="Read")),
    ("scope missing", lambda: make_token(aud=CONFIG.mcp_client_id, scp="other", azp=CONFIG.api_client_id)),
    ("expired", lambda: obo_token("alice", expires_in=-3600)),
    ("no recognised role", lambda: obo_token("alice", roles=["Wizard"])),
    ("role drift: token says senior, table says adjuster", lambda: obo_token("alice", roles=["senior_adjuster"])),
    ("oid unknown to us", lambda: obo_token("alice", oid="00000000-0000-0000-0000-00000000dead")),
    ("garbage", lambda: "not.a.token"),
])
def test_bad_tokens_are_unauthenticated(mcp_token_url, label, token):
    refused_with(mcp_token_url, token(), "whoami", ErrorCode.UNAUTHENTICATED)


def test_local_service_token_is_refused_outside_local_mode(mcp_token_url):
    client = McpClient("alice", url=mcp_token_url, token=TOKEN, retries=0, timeout=10)   # APP_ENV=prod on this server
    with pytest.raises(McpError) as err:
        client.call("whoami")
    assert err.value.code is ErrorCode.UNAUTHENTICATED


def test_roles_senior_reads_any_claim_siu_and_auditor_do_not(mcp_token_url):
    assert call(mcp_token_url, obo_token("sam"), "check_claim_access", claim_id=ALICES_CLAIM) == {"allowed": True}
    for user in ("siu_sue", "audrey"):
        assert call(mcp_token_url, obo_token(user), "whoami")["user_id"] == user       # identity works for every role
        refused_with(mcp_token_url, obo_token(user), "check_claim_access", ErrorCode.REFUSED, claim_id=ALICES_CLAIM)


def test_refused_and_unknown_claim_look_identical_to_the_caller(mcp_token_url):
    with pytest.raises(McpError) as other:
        call(mcp_token_url, obo_token("bob"), "check_claim_access", claim_id=ALICES_CLAIM)
    with pytest.raises(McpError) as missing:
        call(mcp_token_url, obo_token("bob"), "check_claim_access", claim_id="CLM-2024-9999")
    assert other.value.code is missing.value.code is ErrorCode.REFUSED
    assert other.value.retryable == missing.value.retryable
