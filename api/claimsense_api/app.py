from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware



logger = logging.getLogger(__name__)
APP_ENV = os.getenv("APP_ENV", "local")


def dev_user(
    request: Request,
    x_dev_user: Annotated[str | None, Header(alias="X-Dev-User")] = None,
) -> str:
    env = os.getenv("APP_ENV", "local")
    if not x_dev_user:
        raise HTTPException(status_code=401, detail="Authentication required")
    if env != "local":
        raise HTTPException(status_code=401, detail="Authentication required")
    if not request.url.hostname or request.url.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise HTTPException(status_code=401, detail="Authentication required")
    return x_dev_user


def refused() -> JSONResponse:
    return JSONResponse(status_code=403, content={"detail": "Claim access refused"})


async def run_startup_sweep() -> None:
    """Mark runs whose heartbeat went stale (a crashed or restarted process) abandoned. Never blocks startup."""
    try:
        from claim_agents.orchestrator import sweep_stuck_runs

        swept = await sweep_stuck_runs()
        if swept:
            logger.info("startup sweep marked %d stuck run(s) abandoned", len(swept))
    except Exception:
        logger.exception("startup sweep failed")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    task = asyncio.create_task(run_startup_sweep()) if os.getenv("SWEEP_STUCK_ON_STARTUP", "1") == "1" else None
    yield
    if task is not None and not task.done():
        task.cancel()


app = FastAPI(title="ClaimSense", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://[::1]:5173",
    ],
    allow_credentials=False,
    allow_methods=["GET", "OPTIONS"],
    allow_headers=["*"],
)


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    if exc.status_code == 401:
        return JSONResponse(status_code=401, content={"detail": "Authentication required"})
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})


def mcp_client(user_id: str):
    from mcp_server.client import McpClient

    return McpClient(user_id)


def governed(user_id: str, tool: str, **args):
    """Every data read goes through the governed MCP server; this API holds no client-data credentials."""
    from contracts.common import ErrorCode
    from mcp_server.errors import McpError

    try:
        return mcp_client(user_id).call(tool, **args)
    except McpError as exc:
        if exc.code is ErrorCode.UNAUTHENTICATED:
            raise HTTPException(status_code=401, detail="Authentication required") from exc
        if exc.code is ErrorCode.UPSTREAM_UNAVAILABLE:
            raise HTTPException(status_code=503, detail="Service temporarily unavailable") from exc
        return refused()          # REFUSED and VALIDATION share one body: IDs cannot be probed


@app.get("/claims")
def list_claims(user_id: Annotated[str, Depends(dev_user)]):
    return governed(user_id, "list_assigned_claims")


@app.get("/claims/{claim_id}")
def get_claim(claim_id: str, user_id: Annotated[str, Depends(dev_user)]):
    return governed(user_id, "get_claim_view", claim_id=claim_id)
