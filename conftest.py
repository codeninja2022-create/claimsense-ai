"""Tests never touch the development database.

DATABASE_URL is pointed at TEST_DATABASE_URL (default: the dev server, database
`claimsense_test`) before any test module is imported. The database is created and migrated
on first use. The suite refuses to run if the test URL names the same database as the dev URL
or if the database name does not contain "test", because several tests TRUNCATE tables.
"""
from __future__ import annotations

import os

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from env_config import load_env

load_env()

DEV_URL = os.environ.get("DATABASE_URL") or "postgresql://claimsense:claimsense@localhost:5432/claimsense"


def _test_url() -> str:
    explicit = os.environ.get("TEST_DATABASE_URL")
    if explicit:
        return explicit
    info = conninfo_to_dict(DEV_URL)
    info["dbname"] = f"{info.get('dbname', 'claimsense')}_test"
    return make_conninfo(**info)


def _dbname(url: str) -> str:
    return conninfo_to_dict(url).get("dbname", "")


def _ensure_database(url: str) -> None:
    name = _dbname(url)
    admin = make_conninfo(url, dbname="postgres")
    with psycopg.connect(admin, autocommit=True) as conn:
        if not conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone():
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))


TEST_URL = _test_url()
if "test" not in _dbname(TEST_URL) or _dbname(TEST_URL) == _dbname(DEV_URL):
    raise RuntimeError(
        f"Refusing to run: test database {_dbname(TEST_URL)!r} must contain 'test' and differ from the "
        f"dev database {_dbname(DEV_URL)!r}. Set TEST_DATABASE_URL."
    )
_ensure_database(TEST_URL)
os.environ["DATABASE_URL"] = TEST_URL
# The API would otherwise resume stuck runs left in the test database whenever a test starts it.
os.environ.setdefault("SWEEP_STUCK_ON_STARTUP", "0")

from db.migrate import migrate  # noqa: E402  (reads DATABASE_URL at call time)

migrate()

os.environ.setdefault("MCP_DB_PASSWORD", "claimsense_mcp_dev")
os.environ.setdefault("APP_DB_PASSWORD", "claimsense_app_dev")
from scripts.set_role_passwords import set_passwords  # noqa: E402

set_passwords()
