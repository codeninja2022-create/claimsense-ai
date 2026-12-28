"""A database failure inside a tool (here: a table that does not exist, as on an unmigrated database) must come
back as the standard JSON error envelope, not as the framework's plain-text error that clients cannot parse.
Found live: get_recommendation against a database without migration 0008 gave JSONDecodeError at the client."""
from __future__ import annotations

import asyncio
import json
import os

import psycopg
import pytest

from api.claimsense_api.ingest import ingest_all
from contracts.common import ErrorCode
from db.roles import role_dsn
from mcp_server.app import build_server
from mcp_server.gateway import Gateway
from tests.test_m8_recommendations import READ, ROOT, WRITE, hdr

DATABASE_URL = os.environ["DATABASE_URL"]


def setup_module():
    ingest_all(DATABASE_URL, ROOT / "data" / "fixtures", ROOT / "data" / "supplementary")


class Unmigrated(Gateway):
    """Reads work; the Module 8 tables are missing."""
    def get_recommendation(self, headers, claim_id):
        def fetch(i):
            with psycopg.connect(self.dsn) as conn:
                conn.execute("SELECT 1 FROM table_that_does_not_exist")
        return self.call(headers, "cms.get_recommendation", claim_id, fetch)


def gateway(cls=Gateway):
    return cls(dsn=role_dsn("mcp"), token=READ, write_token=WRITE, app_env="local")


def test_a_missing_table_is_an_upstream_error_envelope_not_an_exception():
    out = gateway(Unmigrated).get_recommendation(hdr("david", READ), "CLM-2024-2895")
    assert out["ok"] is False and out["error"]["code"] == ErrorCode.UPSTREAM_UNAVAILABLE.value
    assert out["error"]["retryable"] is False                      # not transient: retrying will not create the table
    assert "table_that_does_not_exist" not in json.dumps(out)       # no database detail reaches the caller


def test_the_tool_layer_never_returns_plain_text_even_for_an_unexpected_exception():
    class Exploding(Gateway):
        def get_recommendation(self, headers, claim_id):
            raise RuntimeError("secret detail that must not leak")

    server = build_server(gateway(Exploding))
    # call the registered tool as a client would; the transport-free path is enough to see the returned text
    from mcp.server.fastmcp import Context

    class FakeRequest:
        headers = hdr("david", READ)

    class FakeCtx:
        request_context = type("R", (), {"request": FakeRequest()})()

    result = asyncio.run(server._tool_manager.get_tool("get_recommendation").fn(claim_id="CLM-2024-2895", ctx=FakeCtx()))
    body = json.loads(result)
    assert body["ok"] is False and body["error"]["code"] == "UPSTREAM_UNAVAILABLE" and body["error"]["retryable"] is True
    assert "secret detail" not in result
