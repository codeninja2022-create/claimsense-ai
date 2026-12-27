from __future__ import annotations

import asyncio
import logging
import os
import uuid
from contextlib import asynccontextmanager
from typing import Annotated

from datetime import date

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware

from api.claimsense_api.auth import Principal, audit, current_principal, resource_for



logger = logging.getLogger(__name__)
APP_ENV = os.getenv("APP_ENV", "local")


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
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
    expose_headers=["X-Request-Id"],
)


@app.middleware("http")
async def request_id_header(request: Request, call_next):
    """One id per request: the audit rows at the API and at MCP carry it, and every response (200, 401, 403,
    503) returns it in X-Request-Id so a caller can quote it."""
    request.state.request_id = str(uuid.uuid4())
    response = await call_next(request)
    response.headers["X-Request-Id"] = request.state.request_id
    return response


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    if exc.status_code == 401:
        return JSONResponse(status_code=401, content={"detail": "Authentication required"})
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})


def governed(principal: Principal, tool: str, **args):
    """Every data read goes through the governed MCP server; this API holds no client-data credentials."""
    from contracts.common import ErrorCode
    from mcp_server.errors import McpError

    try:
        return principal.client().call(tool, **args)
    except McpError as exc:
        if exc.code is ErrorCode.UNAUTHENTICATED:
            raise HTTPException(status_code=401, detail="Authentication required") from exc
        if exc.code is ErrorCode.UPSTREAM_UNAVAILABLE:
            raise HTTPException(status_code=503, detail="Service temporarily unavailable") from exc
        return refused()          # REFUSED and VALIDATION share one body: IDs cannot be probed


def audited_read(principal: Principal, request: Request, action: str, tool: str, **args):
    """Read through MCP, then write the API's own audit row (granted or denied)."""
    result = governed(principal, tool, **args)
    decision = "denied" if isinstance(result, JSONResponse) else "granted"
    audit(principal.request_id, principal.user_id, principal.roles, action, resource_for(request), decision,
          "MCP refused" if decision == "denied" else "MCP allowed")
    return result


@app.get("/claims")
def list_claims(request: Request, principal: Annotated[Principal, Depends(current_principal)]):
    return audited_read(principal, request, "api.list_claims", "list_assigned_claims")


@app.get("/claims/{claim_id}")
def get_claim(claim_id: str, request: Request, principal: Annotated[Principal, Depends(current_principal)]):
    return audited_read(principal, request, "api.get_claim", "get_claim_view", claim_id=claim_id)


@app.post("/claims/{claim_id}/recommendation")
async def recommend(claim_id: str, as_of: date, request: Request,
                    principal: Annotated[Principal, Depends(current_principal)]):
    """Draft a recommendation for one claim. The order is the point:
    1. the user is verified (dependency), 2. MCP says whether this user may touch this claim,
    3. only then does the orchestrator start. A refusal runs no agent and returns no data."""
    from claim_agents.orchestrator import run_claim

    resource, action = resource_for(request), "api.recommend"
    allowed = await asyncio.to_thread(governed, principal, "check_claim_access", claim_id=claim_id)
    if isinstance(allowed, JSONResponse):                       # refused or unknown claim: same 403, nothing started
        audit(principal.request_id, principal.user_id, principal.roles, action, resource, "denied", "AZ-02 not entitled")
        return allowed
    audit(principal.request_id, principal.user_id, principal.roles, action, resource, "granted", "entitled; run starts")
    result = await run_claim(
        claim_id, as_of, user_id=principal.user_id, mode=os.getenv("RECOMMENDATION_MODE", "mock"),
        user_token=principal.mcp_token, request_id=principal.request_id)
    if result.status == "error":
        error = result.error or ""
        if "REFUSED" in error:
            return refused()
        if "UNAUTHENTICATED" in error:
            raise HTTPException(status_code=401, detail="Authentication required")
        if "RunBusy" in error:
            raise HTTPException(status_code=409, detail="A run for this claim is already in progress")
        raise HTTPException(status_code=503, detail="Service temporarily unavailable")
    return {"status": result.status, "run_id": result.run_id,
            "recommendation": result.recommendation.model_dump(mode="json")}
