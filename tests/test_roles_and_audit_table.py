from __future__ import annotations

import os
import uuid
from pathlib import Path

import psycopg
import pytest

from db.roles import role_dsn

OWNER = os.environ["DATABASE_URL"]


def exec_as(dsn, sql, *args):
    with psycopg.connect(dsn, autocommit=True) as conn:
        cur = conn.execute(sql, args)
        return cur.fetchall() if cur.description else None


def audit_insert(dsn):
    return exec_as(
        dsn,
        "INSERT INTO audit_events (event_id, request_id, user_id, action, resource, decision, reason) "
        "VALUES (%s, %s, 'alice', 'cms.get_claim', 'claim/CLM-2024-0001', 'granted', 'AZ-02')",
        uuid.uuid4(), uuid.uuid4())


def test_migration_sets_no_passwords():
    sql = Path("db/migrations/0006_roles_and_audit.sql").read_text(encoding="utf-8")
    import re

    assert not re.search(r"PASSWORD\s+('|=)", sql, re.IGNORECASE)  # no `PASSWORD '...'` in any statement


def test_app_role_cannot_read_client_tables_or_read_or_change_audit():
    app = role_dsn("app")
    assert exec_as(app, "SELECT count(*) FROM workflow_runs") is not None
    for statement in ("SELECT 1 FROM claims", "SELECT 1 FROM policies", "SELECT 1 FROM documents",
                      "SELECT 1 FROM policy_clauses", "SELECT 1 FROM audit_events",
                      "UPDATE audit_events SET reason = 'x'", "DELETE FROM audit_events"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            exec_as(app, statement)
    audit_insert(app)          # Module 7: the API writes its own audit rows, INSERT only


def test_mcp_role_reads_client_tables_but_cannot_write_them_or_touch_workflow_tables():
    mcp = role_dsn("mcp")
    assert exec_as(mcp, "SELECT count(*) FROM claims") is not None
    for statement in ("UPDATE claims SET repair_estimate_usd = repair_estimate_usd", "DELETE FROM documents",
                      "INSERT INTO users (user_id, roles, licensed) VALUES ('mallory', '{adjuster}', true)",
                      "SELECT 1 FROM workflow_runs", "SELECT 1 FROM agent_outputs"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            exec_as(mcp, statement)


def test_audit_is_append_only_for_everyone():
    audit_insert(role_dsn("mcp"))
    for dsn in (role_dsn("mcp"), OWNER):
        for statement in ("UPDATE audit_events SET reason = 'x'", "DELETE FROM audit_events", "TRUNCATE audit_events"):
            with pytest.raises((psycopg.errors.InsufficientPrivilege, psycopg.errors.RaiseException)):
                exec_as(dsn, statement)
