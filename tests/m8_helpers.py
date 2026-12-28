"""Test helpers for Module 8 tables. Decisions are immutable, so a test reset has to switch the triggers off as the
owner (the one thing nothing in the application can do)."""
from __future__ import annotations

import os

import psycopg


def reset_m8_tables() -> None:
    with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True) as conn:
        conn.execute("ALTER TABLE adjuster_decisions DISABLE TRIGGER USER")
        try:
            conn.execute("DELETE FROM adjuster_decisions")
        finally:
            conn.execute("ALTER TABLE adjuster_decisions ENABLE TRIGGER USER")
        conn.execute("DELETE FROM document_requests")
        conn.execute("DELETE FROM idempotency_keys")
        conn.execute("UPDATE recommendations SET supersedes = NULL")
        conn.execute("DELETE FROM recommendations")
