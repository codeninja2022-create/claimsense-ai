from __future__ import annotations

import asyncio
import logging
import os
import time
import uuid
from contextlib import asynccontextmanager
from typing import Annotated

from datetime import date

from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware

from api.claimsense_api import runs as runs_mod
from db import pool
from api.claimsense_api.auth import Principal, audit, current_principal, resource_for, step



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
    pool.enable()              # audit rows reuse database connections (db/pool.py)
    task = asyncio.create_task(run_startup_sweep()) if os.getenv("SWEEP_STUCK_ON_STARTUP", "1") == "1" else None
    try:
        yield
        if task is not None and not task.done():
            task.cancel()
    finally:
        pool.disable()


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
    503) returns it in X-Request-Id so a caller can quote it. A successful read also says where its time went
    (Server-Timing); refusals do not, so their timing details stay inside."""
    request.state.request_id = str(uuid.uuid4())
    request.state.timings = []
    started = time.perf_counter()
    response = await call_next(request)
    response.headers["X-Request-Id"] = request.state.request_id
    if request.state.timings and response.status_code < 400:
        steps = [*request.state.timings, ("total", (time.perf_counter() - started) * 1000)]
        response.headers["Server-Timing"] = ", ".join(f"{name};dur={ms:.1f}" for name, ms in steps)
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
    with step(request, "tool"):
        result = governed(principal, tool, **args)
    decision = "denied" if isinstance(result, JSONResponse) else "granted"
    with step(request, "audit"):
        audit(principal.request_id, principal.user_id, principal.roles, action, resource_for(request), decision,
              "MCP refused" if decision == "denied" else "MCP allowed")
    return result


@app.get("/healthz")
def healthz():
    """Load balancer check: the process is up and serving. No auth, no audit row, no database: a database blip must
    not make ECS kill every task."""
    return {"status": "ok"}


@app.get("/me")
def me(principal: Annotated[Principal, Depends(current_principal)]):
    """Who the token says the caller is (roles come from MCP's whoami, not from the browser). Lets the UI hide
    buttons a role cannot use; the server still enforces every rule."""
    return {"user_id": principal.user_id, "roles": list(principal.roles)}


@app.get("/claims")
def list_claims(request: Request, principal: Annotated[Principal, Depends(current_principal)]):
    return audited_read(principal, request, "api.list_claims", "list_assigned_claims")


@app.get("/claims/{claim_id}")
def get_claim(claim_id: str, request: Request, principal: Annotated[Principal, Depends(current_principal)]):
    return audited_read(principal, request, "api.get_claim", "get_claim_view", claim_id=claim_id)


@app.post("/claims/{claim_id}/recommendation", status_code=202)
async def recommend(claim_id: str, as_of: date, request: Request, background: BackgroundTasks,
                    principal: Annotated[Principal, Depends(current_principal)]):
    """Start a draft for one claim; answers 202 + run id and the client polls GET /runs/{id}. The order is the point:
    1. the user is verified (dependency), 2. MCP says whether this user may RUN this claim (SIU and auditors may not),
    3. only then does the orchestrator start. A refusal runs no agent and returns no data."""
    resource, action = resource_for(request), "api.recommend"
    allowed = await asyncio.to_thread(governed, principal, "check_claim_access", claim_id=claim_id, purpose="run")
    if isinstance(allowed, JSONResponse):                       # refused or unknown claim: same 403, nothing started
        audit(principal.request_id, principal.user_id, principal.roles, action, resource, "denied", "AZ-02 not entitled")
        return allowed
    existing = runs_mod.active_for_claim(claim_id)
    if existing is None and len(runs_mod.active_runs()) >= runs_mod.max_concurrent():
        audit(principal.request_id, principal.user_id, principal.roles, action, resource, "denied", "capacity: 429")
        return JSONResponse(status_code=429, headers={"Retry-After": "30"},
                            content={"detail": "Too many recommendations are running; retry shortly"})
    audit(principal.request_id, principal.user_id, principal.roles, action, resource, "granted", "entitled; run starts")
    if existing is None:
        existing = runs_mod.register(claim_id, principal.user_id)
        background.add_task(runs_mod.execute, principal, existing, as_of, os.getenv("RECOMMENDATION_MODE", "mock"))
    return JSONResponse(status_code=202, headers={"Location": f"/runs/{existing['run_id']}"},
                        content={"run_id": existing["run_id"], "status": existing["status"]})


@app.get("/runs/{run_id}")
async def get_run(run_id: str, request: Request, principal: Annotated[Principal, Depends(current_principal)]):
    """Progress of one run. Unknown run and not-your-claim give the same 403."""
    record = runs_mod.RUNS.get(run_id) or await asyncio.to_thread(runs_mod.stored_run, run_id)
    if record is None:
        return refused()
    allowed = await asyncio.to_thread(governed, principal, "check_claim_access", claim_id=record["claim_id"])
    if isinstance(allowed, JSONResponse):
        return allowed
    pipeline_id = record.get("pipeline_run_id", run_id)
    return {"run_id": run_id, "claim_id": record["claim_id"], "status": record["status"],
            "steps": await asyncio.to_thread(runs_mod.steps_for, pipeline_id),
            "recommendation_id": record["recommendation_id"], "error": record["error"]}


# ---------------- review: queue, current draft, history ----------------
@app.get("/review-queue")
def review_queue(request: Request, principal: Annotated[Principal, Depends(current_principal)]):
    return audited_read(principal, request, "api.review_queue", "list_review_queue")


@app.get("/claims/{claim_id}/recommendation")
def current_recommendation(claim_id: str, request: Request, principal: Annotated[Principal, Depends(current_principal)]):
    return audited_read(principal, request, "api.get_recommendation", "get_recommendation", claim_id=claim_id)


@app.get("/claims/{claim_id}/history")
def decision_history(claim_id: str, request: Request, principal: Annotated[Principal, Depends(current_principal)]):
    return audited_read(principal, request, "api.get_history", "get_decision_history", claim_id=claim_id)


@app.get("/claims/{claim_id}/document-requests")
def document_requests(claim_id: str, request: Request, principal: Annotated[Principal, Depends(current_principal)]):
    return audited_read(principal, request, "api.list_document_requests", "list_document_requests", claim_id=claim_id)


@app.get("/siu/claims")
def siu_claims(request: Request, principal: Annotated[Principal, Depends(current_principal)]):
    return audited_read(principal, request, "api.siu_claims", "list_flagged_claims")


# ---------------- writes (Decide token, separate from the pipeline's) ----------------
WRITE_STATUS = {"UNAUTHENTICATED": 401, "VALIDATION": 422, "STATE_CONFLICT": 409, "IDEMPOTENCY_CONFLICT": 409,
                "IDEMPOTENCY_IN_FLIGHT": 409, "VERSION_CONFLICT": 412, "UPSTREAM_UNAVAILABLE": 503}


def governed_write(principal: Principal, request: Request, audit_action: str, tool: str, **args):
    from mcp_server.errors import MESSAGES, McpError

    try:
        data = principal.write_client().call(tool, **args)
    except McpError as exc:
        status = 403 if exc.code.value == "REFUSED" else WRITE_STATUS.get(exc.code.value, 503)
        audit(principal.request_id, principal.user_id, principal.roles, audit_action, resource_for(request), "denied",
              f"MCP {exc.code.value}")
        if status == 403:
            return refused()
        return JSONResponse(status_code=status, content={"detail": MESSAGES.get(exc.code, "Error")},
                            headers={"Retry-After": "2"} if exc.retryable else None)
    audit(principal.request_id, principal.user_id, principal.roles, audit_action, resource_for(request), "granted",
          "MCP wrote")
    return data


class DecisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    recommendation_id: str
    action: str
    final_outcome: str
    route_target: str | None = None
    expected_claim_version: int = Field(ge=1)
    note: str | None = Field(default=None, max_length=1500)
    override_category: str | None = None
    agent_at_fault: str | None = None


class DocumentRequestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document_types: list[str] = Field(min_length=1, max_length=10)


def required_key(key: str | None) -> str:
    if not key:
        raise HTTPException(status_code=422, detail="Idempotency-Key header is required")
    return key


@app.post("/claims/{claim_id}/decision")
def record_decision(claim_id: str, body: DecisionBody, request: Request,
                    principal: Annotated[Principal, Depends(current_principal)],
                    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None):
    """Confirm or override the current draft. The adjuster is the token's user: the body cannot name one."""
    return governed_write(principal, request, "api.record_decision", "record_adjuster_decision", claim_id=claim_id,
                          idempotency_key=required_key(idempotency_key), **body.model_dump())


@app.post("/claims/{claim_id}/document-requests", status_code=201)
def request_documents(claim_id: str, body: DocumentRequestBody, request: Request,
                      principal: Annotated[Principal, Depends(current_principal)],
                      idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None):
    return governed_write(principal, request, "api.request_documents", "request_documents", claim_id=claim_id,
                          idempotency_key=required_key(idempotency_key), document_types=body.document_types)
