"""Durable idempotency (rules W1-W7, docs/05_CONTRACTS.md) on Postgres, same behaviour as the in-memory reference
in contracts/idempotency.py. A DynamoDB swap (conditional put, TTL) is a Module 12 item.

How a write runs:
  1. begin(): in its own short transaction, claim the key as `in_flight` (INSERT ... ON CONFLICT DO NOTHING).
     Another request with the same key sees the row: same body and done -> replay; still in flight -> 409
     IDEMPOTENCY_IN_FLIGHT; different body -> 409 IDEMPOTENCY_CONFLICT.
  2. the handler runs in ONE transaction together with the UPDATE that marks the key `done` and stores the
     response, so a committed change always has its receipt: a crash after commit replays, never repeats.
  3. any exception rolls the handler back and deletes the in-flight row, so a retry re-executes (W7).
An in-flight row older than IN_FLIGHT_DEAD_AFTER_S belongs to a crashed process and is taken over."""
from __future__ import annotations

import json
import os
from datetime import timedelta
from typing import Any, Callable

import psycopg

from contracts.common import ErrorCode
from contracts.idempotency import IdempotencyError, body_hash
from db import pool

TTL = timedelta(days=30)


def dead_after_s() -> float:
    return float(os.getenv("IDEMPOTENCY_IN_FLIGHT_DEAD_AFTER_S", "120"))


class PostgresIdempotencyStore:
    def __init__(self, dsn: str):
        self.dsn = dsn

    def _begin(self, user_id: str, operation: str, key: str, digest: str) -> dict | None:
        """Claim the key. Returns None (caller must run the handler) or the stored response (replay)."""
        with pool.connect(self.dsn) as conn, conn.transaction():
            conn.execute(
                "DELETE FROM idempotency_keys WHERE user_id = %s AND operation = %s AND key = %s "
                "AND first_seen_at < now() - %s::interval", (user_id, operation, key, TTL))      # expired: forget it
            inserted = conn.execute(
                "INSERT INTO idempotency_keys (user_id, operation, key, body_hash, state) "
                "VALUES (%s, %s, %s, %s, 'in_flight') ON CONFLICT DO NOTHING RETURNING 1",
                (user_id, operation, key, digest)).fetchone()
            if inserted:
                return None
            row = conn.execute(
                "SELECT body_hash, state, response, extract(epoch FROM now() - first_seen_at) "
                "FROM idempotency_keys WHERE user_id = %s AND operation = %s AND key = %s FOR UPDATE",
                (user_id, operation, key)).fetchone()
            if row is None:                         # deleted between the two statements: ask the caller to retry
                raise IdempotencyError(ErrorCode.IDEMPOTENCY_IN_FLIGHT)
            stored_hash, state, response, age = row
            if stored_hash != digest:
                raise IdempotencyError(ErrorCode.IDEMPOTENCY_CONFLICT)                           # W4
            if state == "done":
                return response                                                                   # W3
            if age > dead_after_s():                # the first request died: take the key over
                conn.execute("UPDATE idempotency_keys SET first_seen_at = now() WHERE user_id = %s AND operation = %s "
                             "AND key = %s", (user_id, operation, key))
                return None
            raise IdempotencyError(ErrorCode.IDEMPOTENCY_IN_FLIGHT)                               # W5

    def _release(self, user_id: str, operation: str, key: str) -> None:
        with pool.connect(self.dsn) as conn:
            conn.execute("DELETE FROM idempotency_keys WHERE user_id = %s AND operation = %s AND key = %s "
                         "AND state = 'in_flight'", (user_id, operation, key))

    def execute(self, *, user_id: str, operation: str, key: str | None, body: dict[str, Any],
                handler: Callable[[psycopg.Connection], dict[str, Any]]) -> tuple[dict[str, Any], bool]:
        """Returns (response, replayed). `handler(conn)` runs inside the transaction that also stores the receipt;
        it must be JSON-serialisable in its return value."""
        if not key:
            raise IdempotencyError(ErrorCode.VALIDATION)                                          # W1
        digest = body_hash(body)
        stored = self._begin(user_id, operation, key, digest)
        if stored is not None:
            return stored, True
        try:
            with pool.connect(self.dsn) as conn, conn.transaction():
                response = handler(conn)
                conn.execute(
                    "UPDATE idempotency_keys SET state = 'done', response = %s WHERE user_id = %s AND operation = %s "
                    "AND key = %s", (json.dumps(response, default=str), user_id, operation, key))
        except BaseException:
            self._release(user_id, operation, key)                                                # W7
            raise
        return response, False
