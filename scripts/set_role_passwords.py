"""Set the passwords of the database roles created by migration 0006.

Run by `make up` (the compose `setup` service) and by hand in other environments; later the
values come from Secrets Manager. Reads MCP_DB_PASSWORD and APP_DB_PASSWORD; refuses to run
without them, so no password is ever baked into a migration or the repo."""
from __future__ import annotations

import os
import sys

import psycopg
from psycopg import sql

from db.migrate import database_dsn
from db.roles import ROLES


def set_passwords(dsn: str | None = None) -> None:
    missing = [env for _, env, _ in ROLES.values() if not os.getenv(env)]
    if missing:
        raise SystemExit(f"missing environment variable(s): {', '.join(missing)}")
    with psycopg.connect(dsn or os.getenv("DATABASE_URL") or database_dsn(), autocommit=True) as conn:
        for role, env, _ in ROLES.values():
            conn.execute(sql.SQL("ALTER ROLE {} PASSWORD {}").format(sql.Identifier(role), sql.Literal(os.environ[env])))


if __name__ == "__main__":
    set_passwords()
    print("role passwords set", file=sys.stderr)
