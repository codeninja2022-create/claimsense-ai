"""Client for the governed door: identity headers, a timeout, bounded retries on transient failure.

Used by McpDataSource (dossier reads), the Coverage tool and the API. A sync `call` runs on a
background event loop so it is safe to use from code that is already inside a running loop."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
import uuid

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from contracts.common import ErrorCode
from mcp_server.errors import McpError

logger = logging.getLogger(__name__)


class _LoopThread:
    _loop: asyncio.AbstractEventLoop | None = None
    _lock = threading.Lock()

    @classmethod
    def run(cls, coro, timeout: float):
        with cls._lock:
            if cls._loop is None:
                cls._loop = asyncio.new_event_loop()
                threading.Thread(target=cls._loop.run_forever, daemon=True, name="mcp-client-loop").start()
        return asyncio.run_coroutine_threadsafe(coro, cls._loop).result(timeout)


class McpClient:
    def __init__(self, user_id: str | None, url: str | None = None, token: str | None = None,
                 run_id: str | None = None, timeout: float | None = None, retries: int | None = None,
                 user_token: str | None = None, request_id: str | None = None, write: bool = False):
        # user_token: the Entra on-behalf-of token for MCP. Held in memory only; never logged or stored.
        self.user_id = user_id
        self.user_token = user_token
        self.request_id = request_id
        self.write = write          # local mode only: present MCP_WRITE_TOKEN instead of the read service token
        self.url = url or os.getenv("MCP_URL", "http://127.0.0.1:8100/mcp")
        self.token = token if token is not None else os.getenv("MCP_SERVICE_TOKEN", "")
        self.run_id = run_id
        self.timeout = timeout if timeout is not None else float(os.getenv("MCP_TIMEOUT_SECONDS", "5"))
        self.retries = retries if retries is not None else int(os.getenv("MCP_RETRIES", "2"))

    def with_run(self, run_id: str) -> "McpClient":
        return McpClient(self.user_id, self.url, self.token, run_id, self.timeout, self.retries,
                         self.user_token, self.request_id, self.write)

    def __repr__(self) -> str:
        return f"McpClient(user_id={self.user_id!r}, run_id={self.run_id!r})"      # never the tokens

    def _headers(self) -> dict[str, str]:
        if self.user_token:
            headers = {"Authorization": f"Bearer {self.user_token}"}
        else:   # local mode: service token + user header (the server honours it only when APP_ENV=local)
            token = os.getenv("MCP_WRITE_TOKEN", "") if self.write else self.token
            headers = {"Authorization": f"Bearer {token}", "X-Claimsense-User": self.user_id or ""}
        headers["X-Request-Id"] = self.request_id or str(uuid.uuid4())
        if self.run_id:
            headers["X-Run-Id"] = str(self.run_id)
        return headers

    async def _once(self, tool: str, args: dict) -> dict:
        async with asyncio.timeout(self.timeout):
            async with streamablehttp_client(self.url, headers=self._headers()) as (read, write, _):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    result = await session.call_tool(tool, args)
        return json.loads(result.content[0].text)

    async def acall(self, tool: str, **args):
        last: McpError | None = None
        for attempt in range(self.retries + 1):
            try:
                payload = await self._once(tool, args)
            except Exception as exc:  # connection refused, timeout, task-group errors: transient
                last = McpError(ErrorCode.UPSTREAM_UNAVAILABLE, retryable=True, reason=type(exc).__name__)
                logger.warning("mcp %s attempt %d failed: %s", tool, attempt + 1, type(exc).__name__)
            else:
                if payload.get("ok"):
                    return payload["data"]
                error = payload["error"]
                last = McpError(ErrorCode(error["code"]), retryable=error["retryable"])
                if not last.retryable:
                    raise last
            if attempt < self.retries:
                await asyncio.sleep(0.2 * (attempt + 1))
        raise last

    def call(self, tool: str, **args):
        budget = (self.timeout + 1) * (self.retries + 1) + 1
        return _LoopThread.run(self.acall(tool, **args), budget)
