"""PostgresIdempotencyStore: the six reference behaviours (tests/test_idempotency.py) plus races and crashes."""
from __future__ import annotations

import os
import threading
import time
import uuid

import psycopg
import pytest

from contracts.common import ErrorCode
from contracts.idempotency import IdempotencyError
from db.roles import role_dsn
from mcp_server.idempotency import PostgresIdempotencyStore
from tests.m8_helpers import reset_m8_tables

OWNER = os.environ["DATABASE_URL"]


@pytest.fixture()
def store():
    reset_m8_tables()
    yield PostgresIdempotencyStore(role_dsn("mcp"))          # the real, narrow role
    reset_m8_tables()


def counter():
    calls = []

    def handler(conn):
        calls.append(1)
        return {"n": len(calls)}
    return calls, handler


def run(store, handler, user="alice", op="record_decision", key="key-aaaaaaaaaaaaaaaa", body=None):
    return store.execute(user_id=user, operation=op, key=key, body=body or {"a": 1}, handler=handler)


def code_of(exc):
    return exc.value.code


def test_replay_returns_the_first_response_without_running_again(store):
    calls, handler = counter()
    first = run(store, handler)
    second = run(store, handler)
    assert first == ({"n": 1}, False) and second == ({"n": 1}, True) and len(calls) == 1


def test_same_key_different_body_is_a_conflict(store):
    calls, handler = counter()
    run(store, handler)
    with pytest.raises(IdempotencyError) as exc:
        run(store, handler, body={"a": 2})
    assert code_of(exc) is ErrorCode.IDEMPOTENCY_CONFLICT and len(calls) == 1


def test_missing_key_is_a_validation_error(store):
    with pytest.raises(IdempotencyError) as exc:
        store.execute(user_id="alice", operation="op", key=None, body={}, handler=lambda c: {})
    assert code_of(exc) is ErrorCode.VALIDATION


def test_keys_are_scoped_per_user_and_operation(store):
    calls, handler = counter()
    run(store, handler)
    run(store, handler, user="bob")
    run(store, handler, op="submit_recommendation")
    assert len(calls) == 3


def test_a_failed_handler_is_not_stored_and_its_writes_roll_back(store):
    def failing(conn):
        conn.execute("INSERT INTO document_requests (request_id, claim_id, document_type, requested_by) "
                     "SELECT %s, claim_id, 'POLICE_REPORT', 'alice' FROM claims LIMIT 1", (uuid.uuid4(),))
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        run(store, failing)
    assert psycopg.connect(OWNER).execute("SELECT count(*) FROM document_requests").fetchone() == (0,)   # rolled back
    calls, handler = counter()
    assert run(store, handler) == ({"n": 1}, False)          # a retry with the same key executes


def test_entries_expire_after_thirty_days(store):
    calls, handler = counter()
    run(store, handler)
    psycopg.connect(OWNER, autocommit=True).execute("UPDATE idempotency_keys SET first_seen_at = now() - interval '31 days'")
    assert run(store, handler) == ({"n": 2}, False)


def test_two_threads_with_one_key_execute_the_handler_once(store):
    calls = []
    results = []

    def slow(conn):
        calls.append(1)
        time.sleep(0.6)
        return {"done": True}

    def worker():
        try:
            results.append(run(store, slow))
        except IdempotencyError as exc:
            results.append(exc.code)

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(calls) == 1
    assert ({"done": True}, False) in results
    assert any(r == ErrorCode.IDEMPOTENCY_IN_FLIGHT or r == ({"done": True}, True) for r in results)
    # after the first finished, a third request replays
    assert run(store, slow) == ({"done": True}, True)


def test_a_dead_in_flight_row_is_taken_over(store, monkeypatch):
    # a crashed process left the key in flight
    psycopg.connect(OWNER, autocommit=True).execute(
        "INSERT INTO idempotency_keys (user_id, operation, key, body_hash, state, first_seen_at) "
        "VALUES ('alice', 'record_decision', 'key-aaaaaaaaaaaaaaaa', %s, 'in_flight', now())",
        (__import__("contracts.idempotency", fromlist=["body_hash"]).body_hash({"a": 1}),))
    calls, handler = counter()
    with pytest.raises(IdempotencyError) as exc:
        run(store, handler)                                  # still fresh: another request is "working"
    assert code_of(exc) is ErrorCode.IDEMPOTENCY_IN_FLIGHT
    monkeypatch.setenv("IDEMPOTENCY_IN_FLIGHT_DEAD_AFTER_S", "0")
    time.sleep(0.05)
    assert run(store, handler) == ({"n": 1}, False)          # past the dead-after time: retaken
