"""Connection strings per database role. Passwords come from the environment, never the repo."""
from __future__ import annotations

import os

from psycopg.conninfo import conninfo_to_dict, make_conninfo

from db.migrate import database_dsn

ROLES = {"mcp": ("claimsense_mcp", "MCP_DB_PASSWORD", "MCP_DATABASE_URL"),
         "app": ("claimsense_app", "APP_DB_PASSWORD", "APP_DATABASE_URL")}


def role_dsn(kind: str) -> str:
    """DSN for the MCP server ("mcp") or the application ("app"). An explicit *_DATABASE_URL wins."""
    user, password_env, url_env = ROLES[kind]
    if os.getenv(url_env):
        return os.environ[url_env]
    base = conninfo_to_dict(os.getenv("DATABASE_URL") or database_dsn())
    base["user"] = user
    base["password"] = os.environ[password_env]
    return make_conninfo(**base)
