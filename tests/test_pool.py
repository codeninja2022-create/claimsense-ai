"""db/pool.py, the MCP server's connection pool: reuse, a dropped connection, a full pool, a database that is down."""
from __future__ import annotations

import os
import time
from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest
from psycopg_pool import PoolTimeout

from db import pool
from db.roles import role_dsn
from mcp_server.gateway import Gateway

OWNER = os.environ["DATABASE_URL"]
DOWN = "postgresql://nobody:x@127.0.0.1:1/claimsense_test?connect_timeout=1"
AUDIT = "SELECT count(*) FROM audit_events WHERE request_id = %s"


@pytest.fixture(autouse=True)
def pooled():
    pool.enable(min_size=1, max_size=2, timeout=1.0)
    yield
    pool.disable()


def pid(dsn: str = OWNER) -> int:
    with pool.connect(dsn) as conn:
        return conn.execute("SELECT pg_backend_pid()").fetchone()[0]


def test_one_connection_is_reused():
    pool.disable()
    pool.enable(min_size=1, max_size=1)
    assert len({pid() for _ in range(10)}) == 1


def test_off_by_default_opens_a_new_connection_each_time():
    pool.disable()
    assert pid() != pid() and not pool._pools


def test_each_role_gets_its_own_pool():
    with pool.connect(OWNER) as a, pool.connect(role_dsn("mcp")) as b:
        users = [c.execute("SELECT current_user").fetchone()[0] for c in (a, b)]
    assert users[1] == "claimsense_mcp" and users[0] != users[1]


def test_a_dropped_connection_is_replaced_before_it_is_lent():
    pool.disable()
    pool.enable(min_size=1, max_size=1)
    old = pid()
    with psycopg.connect(OWNER) as admin:
        admin.execute("SELECT pg_terminate_backend(%s)", (old,))
    time.sleep(0.2)
    assert pid() != old


def test_a_full_pool_fails_after_the_timeout_and_recovers():
    with pool.connect(OWNER), pool.connect(OWNER):
        started = time.perf_counter()
        with pytest.raises(PoolTimeout) as caught:
            pid()
        assert 0.9 < time.perf_counter() - started < 3
    assert isinstance(caught.value, psycopg.OperationalError)      # what callers already catch and mark retryable
    assert pid()


def test_more_callers_than_connections_all_get_served():
    with ThreadPoolExecutor(10) as threads:
        pids = list(threads.map(lambda _: pid(), range(40)))
    assert len(pids) == 40 and len(set(pids)) <= 2


def test_an_error_rolls_back_and_the_connection_is_clean_again():
    pool.disable()
    pool.enable(min_size=1, max_size=1)
    with pool.connect(OWNER) as conn:
        conn.execute("CREATE TEMP TABLE pool_check (n int)")
    with pytest.raises(ZeroDivisionError):
        with pool.connect(OWNER) as conn:
            conn.execute("INSERT INTO pool_check VALUES (1)")
            1 / 0
    with pool.connect(OWNER) as conn:
        assert conn.execute("SELECT count(*) FROM pool_check").fetchone()[0] == 0


def test_leaving_the_block_commits():
    pool.disable()
    pool.enable(min_size=1, max_size=1)
    with pool.connect(OWNER) as conn:
        conn.execute("CREATE TEMP TABLE pool_commit (n int)")
        conn.execute("INSERT INTO pool_commit VALUES (1)")
    with pool.connect(OWNER) as conn:
        conn.rollback()
        assert conn.execute("SELECT count(*) FROM pool_commit").fetchone()[0] == 1


def test_database_down_raises_within_the_timeout():
    started = time.perf_counter()
    with pytest.raises(PoolTimeout):
        with pool.connect(DOWN):
            pass
    assert time.perf_counter() - started < 3


# ---------------- through the governed door ----------------
def headers(user: str = "alice") -> dict:
    return {"authorization": "Bearer t", "x-claimsense-user": user,
            "x-request-id": "7b6f3c1e-0000-4000-8000-000000000001"}


def test_gateway_reads_and_audits_through_the_pool():
    gateway = Gateway(dsn=role_dsn("mcp"), token="t", app_env="local")
    with psycopg.connect(OWNER) as conn:
        before = conn.execute(AUDIT, (headers()["x-request-id"],)).fetchone()[0]
    assert gateway.whoami(headers())["ok"]
    assert gateway.whoami(headers("nobody"))["error"]["code"] == "UNAUTHENTICATED"
    with psycopg.connect(OWNER) as conn:                          # both rows are committed, visible to another session
        assert conn.execute(AUDIT, (headers()["x-request-id"],)).fetchone()[0] == before + 2
    assert role_dsn("mcp") in pool._pools


def test_gateway_fails_closed_when_the_database_is_down():
    gateway = Gateway(dsn=DOWN, token="t", app_env="local")
    for call in (lambda: gateway.whoami(headers()), lambda: gateway.get_claim(headers(), "CLM-2024-1800")):
        with pytest.raises(psycopg.OperationalError):             # app.run() turns this into UPSTREAM_UNAVAILABLE
            call()


def test_a_caller_gets_a_retryable_error_not_a_hang_when_the_database_is_down():
    from contracts.common import ErrorCode
    from mcp_server.client import McpClient
    from mcp_server.errors import McpError
    from tests.mcp_fixture import start_server

    url, server, thread = start_server(Gateway(dsn=DOWN, token="t", app_env="local"))
    try:
        with pytest.raises(McpError) as caught:
            McpClient("alice", url=url, token="t", retries=0).call("get_claim", claim_id="CLM-2024-1800")
    finally:
        server.should_exit = True
        thread.join(timeout=5)
    assert caught.value.code is ErrorCode.UPSTREAM_UNAVAILABLE and caught.value.retryable
