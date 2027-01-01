"""Asynchronous recommendation runs. A run takes up to 120 s, so POST /claims/{id}/recommendation answers 202 with
a run id at once and the client polls GET /runs/{id}. The pipeline runs with the user's READ token; when it
finishes, the API (never the pipeline) saves the draft through MCP with a separate DECIDE token.

State here is per process (status while running). Durable facts live in workflow_runs / agent_outputs, and the
saved draft in `recommendations`; a restart loses only the live progress, and the sweep + resume cover the run."""
from __future__ import annotations

import asyncio
import logging
import os
import uuid
from datetime import date

import psycopg

from auth.obo import OboError
from contracts.common import ErrorCode
from db.migrate import database_dsn
from mcp_server.errors import McpError

logger = logging.getLogger(__name__)
RUNS: dict[str, dict] = {}                      # run_id -> {claim_id, user_id, status, recommendation_id, error}
ACTIVE = ("queued", "running")


def max_concurrent() -> int:
    return int(os.getenv("MAX_CONCURRENT_RUNS", "4"))


def active_runs() -> list[dict]:
    return [r for r in RUNS.values() if r["status"] in ACTIVE]


def active_for_claim(claim_id: str) -> dict | None:
    return next((r for r in active_runs() if r["claim_id"] == claim_id), None)


def register(claim_id: str, user_id: str) -> dict:
    record = {"run_id": str(uuid.uuid4()), "claim_id": claim_id, "user_id": user_id, "status": "queued",
              "recommendation_id": None, "error": None}
    RUNS[record["run_id"]] = record
    return record


def steps_for(run_id: str) -> list[dict]:
    try:
        with psycopg.connect(database_dsn()) as conn:
            rows = conn.execute("SELECT step, status FROM agent_outputs WHERE run_id = %s ORDER BY step",
                                (run_id,)).fetchall()
    except psycopg.Error:
        return []
    return [{"step": s, "status": st} for s, st in rows]


def stored_run(run_id: str) -> dict | None:
    """After a restart: what the database still knows about a run."""
    try:
        with psycopg.connect(database_dsn()) as conn:
            row = conn.execute("SELECT claim_id, status, triggered_by FROM workflow_runs WHERE run_id = %s",
                               (run_id,)).fetchone()
    except (psycopg.Error, ValueError):
        return None
    if row is None:
        return None
    status = {"running": "running", "succeeded": "succeeded", "fallback": "fallback"}.get(row[1], "error")
    return {"run_id": run_id, "claim_id": row[0], "user_id": row[2], "status": status, "recommendation_id": None,
            "error": None if status != "error" else row[1]}


def _save(principal, claim_id: str, result) -> str | None:
    """Save the finished draft through MCP with the Decide token. One retry if the claim version moved."""
    reader, writer = principal.client(), principal.write_client()
    for attempt in (0, 1):
        version = reader.call("get_recommendation", claim_id=claim_id)["claim_version"]
        try:
            saved = writer.call("submit_recommendation", claim_id=claim_id,
                                idempotency_key=f"run-{result.run_id}", expected_claim_version=version,
                                recommendation=result.recommendation.model_dump(mode="json"))
            return saved["recommendation_id"]
        except McpError as exc:
            if exc.code is ErrorCode.VERSION_CONFLICT and attempt == 0:
                continue
            raise
    return None


async def execute(principal, record: dict, as_of: date, mode: str) -> None:
    """The background job. Never raises: a failure is recorded on the run and logged by class only."""
    from claim_agents import orchestrator

    record["status"] = "running"
    try:
        if mode == "mock":              # load tests only: hold the run open like a model call, so the 429 cap is reachable
            await asyncio.sleep(float(os.getenv("MOCK_RUN_DELAY_SECONDS", "0")))
        result = await orchestrator.run_claim(
            record["claim_id"], as_of, user_id=principal.user_id, mode=mode, user_token=principal.mcp_token,
            request_id=principal.request_id, run_id=record["run_id"])
        if result.run_id:                        # a takeover of a stuck run keeps that run's id
            record["pipeline_run_id"] = result.run_id
        if result.status == "error":
            error = result.error or ""
            record.update(status="error", error="refused" if "REFUSED" in error else
                          "busy" if "RunBusy" in error else f"pipeline_failed: {error.split(':')[0][:60]}")
            return
        record["recommendation_id"] = await asyncio.to_thread(_save, principal, record["claim_id"], result)
        record["status"] = result.status                         # succeeded | fallback
    except OboError as exc:                                      # the Decide token could not be obtained: say so
        logger.error("run %s: Decide on-behalf-of failed: %s", record["run_id"], exc.reason)
        record.update(status="error", error=f"decide_exchange_failed: {exc.reason}"[:120])
    except McpError as exc:
        logger.error("run %s: saving the draft failed: %s %s", record["run_id"], exc.code.value, exc.reason)
        record.update(status="error", error=f"save_failed: {exc.code.value}"[:120])
    except Exception as exc:                                     # class only: provider text can hold ids and URLs
        logger.error("run %s failed: %s", record["run_id"], type(exc).__name__)
        record.update(status="error", error=f"unexpected: {type(exc).__name__}"[:120])
