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
