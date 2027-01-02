"""The API's audit row through the pool: reuse, a dropped connection, a full pool, a database that is down.
It must stay fail-closed: no row, no request."""
from __future__ import annotations

import os
import uuid

import psycopg
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from api.claimsense_api import auth
from api.claimsense_api.app import app
from db import pool

OWNER = os.environ["DATABASE_URL"]
DOWN = "postgresql://nobody:x@127.0.0.1:1/claimsense_test?connect_timeout=1"


@pytest.fixture(autouse=True)
def pooled():
    pool.enable(min_size=1, max_size=1, timeout=1.0)
    yield
    pool.disable()


def write() -> str:
    request_id = str(uuid.uuid4())
    auth.audit(request_id, "alice", ["adjuster"], "api.get_claim", "claim/CLM-2024-1800", "granted", "test")
    return request_id


def rows(request_id: str) -> int:
    with psycopg.connect(OWNER) as conn:          # another session: the row is committed
        return conn.execute("SELECT count(*) FROM audit_events WHERE request_id = %s", (request_id,)).fetchone()[0]


def pid() -> int:
    with pool.connect(auth.database_dsn()) as conn:
        return conn.execute("SELECT pg_backend_pid()").fetchone()[0]


def test_audit_rows_reuse_one_connection():
    before = pid()
    assert all(rows(write()) == 1 for _ in range(5))
    assert pid() == before


def test_a_dropped_connection_is_replaced_and_the_row_is_still_written():
    old = pid()
    with psycopg.connect(OWNER) as admin:
        admin.execute("SELECT pg_terminate_backend(%s)", (old,))
    assert rows(write()) == 1 and pid() != old


def test_a_full_pool_refuses_the_request_and_writes_nothing():
    request_id = str(uuid.uuid4())
    with pool.connect(auth.database_dsn()):
        with pytest.raises(HTTPException) as caught:
            auth.audit(request_id, "alice", [], "api.get_claim", "claim/CLM-2024-1800", "granted", "test")
    assert caught.value.status_code == 503 and rows(request_id) == 0
    assert rows(write()) == 1                      # and recovers once a connection is free


def test_database_down_refuses_the_request(monkeypatch):
    monkeypatch.setattr(auth, "database_dsn", lambda: DOWN)
    with pytest.raises(HTTPException) as caught:
        write()
    assert caught.value.status_code == 503


def test_the_api_switches_the_pool_on_at_startup_and_off_at_shutdown():
    pool.disable()
    with TestClient(app):
        assert pool._settings is not None
        write()
        assert pool._pools
    assert pool._settings is None and not pool._pools
