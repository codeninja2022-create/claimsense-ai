"""Start the real MCP server (streamable HTTP, uvicorn) on a free port for tests."""
from __future__ import annotations

import socket
import threading
import time

import pytest
import uvicorn

from db.roles import role_dsn
from mcp_server.app import build_server
from mcp_server.gateway import Gateway

TOKEN = "test-service-token"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session")
def mcp_url():
    port = _free_port()
    gateway = Gateway(dsn=role_dsn("mcp"), token=TOKEN, app_env="local")
    app = build_server(gateway, port=port).streamable_http_app()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.1)
    yield f"http://127.0.0.1:{port}/mcp"
    server.should_exit = True
    thread.join(timeout=5)


def start_server(gateway):
    port = _free_port()
    app = build_server(gateway, port=port).streamable_http_app()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.1)
    return f"http://127.0.0.1:{port}/mcp", server, thread


@pytest.fixture(scope="session")
def mcp_token_url():
    """An MCP server that verifies Entra-shaped tokens (local RSA key) and refuses the local service token."""
    from auth.entra import EntraVerifier
    from tests.jwt_fixture import CONFIG, resolver

    verifier = EntraVerifier(CONFIG, CONFIG.mcp_client_id, resolver)
    gateway = Gateway(dsn=role_dsn("mcp"), token=TOKEN, app_env="prod", verifier=verifier)
    url, server, thread = start_server(gateway)
    yield url
    server.should_exit = True
    thread.join(timeout=5)


def set_test_oids(dsn: str) -> None:
    """Give the seeded users the fake object ids the test tokens carry (owner connection)."""
    import psycopg
    from tests.jwt_fixture import OIDS

    with psycopg.connect(dsn) as conn:
        for user_id, oid in OIDS.items():
            conn.execute("UPDATE users SET idp_oid = %s WHERE user_id = %s", (oid, user_id))
