from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from typing import Annotated

import psycopg
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware

from db.migrate import database_dsn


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


def get_connection():
    with psycopg.connect(os.getenv("DATABASE_URL", database_dsn())) as conn:
        yield conn


async def run_startup_sweep() -> None:
    """Resume runs whose heartbeat went stale (a crashed or restarted process). Never blocks startup."""
    try:
        from claim_agents.orchestrator import sweep_stuck_runs

        swept = await sweep_stuck_runs()
        if swept:
            logger.info("startup sweep resumed %d stuck run(s)", len(swept))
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


@app.get("/claims")
def list_claims(
    user_id: Annotated[str, Depends(dev_user)],
    conn=Depends(get_connection),
):
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT claim_id, policy_id, incident_date, incident_type,
                   claim_status, assigned_adjuster
            FROM claims
            WHERE assigned_adjuster = %s
            ORDER BY incident_date DESC, claim_id
            """,
            (user_id,),
        )
        rows = cur.fetchall()
    return [
        {
            "claim_id": row[0],
            "policy_id": row[1],
            "incident_date": row[2].isoformat(),
            "incident_type": row[3],
            "claim_status": row[4],
            "assigned_adjuster": row[5],
        }
        for row in rows
    ]


@app.get("/claims/{claim_id}")
def get_claim(
    claim_id: str,
    user_id: Annotated[str, Depends(dev_user)],
    conn=Depends(get_connection),
):
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT claim_id, policy_id, vehicle_vin, vehicle_year, vehicle_make,
                   vehicle_model, vehicle_acv_usd, incident_date, incident_type,
                   incident_description, damage_description, repair_estimate_usd,
                   injuries_reported, police_report_filed, assigned_adjuster,
                   prior_claims_12mo, fraud_risk_score, claim_status, created_at
            FROM claims
            WHERE claim_id = %s
            """,
            (claim_id,),
        )
        row = cur.fetchone()

    if row is None or row[14] != user_id:
        return refused()

    policy_id = row[1]
    vehicle_vin = row[2]
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT policy_id, holder_first, holder_last, vin, form_id, edition,
                   vehicle_acv_usd, coverage_type, collision_coverage,
                   comprehensive_coverage, collision_deductible_usd,
                   comprehensive_deductible_usd, liability_limit, medpay_limit_usd,
                   policy_status, policy_start, policy_end
            FROM policies
            WHERE policy_id = %s
            """,
            (policy_id,),
        )
        policy_row = cur.fetchone()
        cur.execute(
            """
            SELECT vin, vehicle_year, vehicle_make, vehicle_model, vehicle_acv_usd
            FROM vehicles
            WHERE vin = %s
            """,
            (vehicle_vin,),
        )
        vehicle_row = cur.fetchone()
        cur.execute(
            """
            SELECT document_id, document_type, description, upload_date, page_count,
                   ocr_status, uploaded_by, storage_key, content_sha256
            FROM documents
            WHERE claim_id = %s
            ORDER BY document_id
            """,
            (claim_id,),
        )
        document_rows = cur.fetchall()

    cur_columns = [
        "claim_id",
        "policy_id",
        "vehicle_vin",
        "vehicle_year",
        "vehicle_make",
        "vehicle_model",
        "vehicle_acv_usd",
        "incident_date",
        "incident_type",
        "incident_description",
        "damage_description",
        "repair_estimate_usd",
        "injuries_reported",
        "police_report_filed",
        "assigned_adjuster",
        "prior_claims_12mo",
        "fraud_risk_score",
        "claim_status",
        "created_at",
    ]
    result = dict(zip(cur_columns, row))
    for field in ("vehicle_acv_usd", "repair_estimate_usd"):
        if result[field] is not None:
            result[field] = str(result[field])
    result["fraud_risk_score"] = str(result["fraud_risk_score"])
    for field in ("incident_date",):
        result[field] = result[field].isoformat()
    result["created_at"] = result["created_at"].isoformat()

    policy_columns = [
        "policy_id",
        "holder_first",
        "holder_last",
        "vin",
        "form_id",
        "edition",
        "vehicle_acv_usd",
        "coverage_type",
        "collision_coverage",
        "comprehensive_coverage",
        "collision_deductible_usd",
        "comprehensive_deductible_usd",
        "liability_limit",
        "medpay_limit_usd",
        "policy_status",
        "policy_start",
        "policy_end",
    ]
    policy = dict(zip(policy_columns, policy_row))
    for field in (
        "vehicle_acv_usd",
        "collision_deductible_usd",
        "comprehensive_deductible_usd",
        "medpay_limit_usd",
    ):
        if policy[field] is not None:
            policy[field] = str(policy[field])
    for field in ("policy_start", "policy_end"):
        policy[field] = policy[field].isoformat()

    vehicle_columns = ["vin", "vehicle_year", "vehicle_make", "vehicle_model", "vehicle_acv_usd"]
    vehicle = dict(zip(vehicle_columns, vehicle_row))
    vehicle["vehicle_acv_usd"] = str(vehicle["vehicle_acv_usd"])

    document_columns = [
        "document_id",
        "document_type",
        "description",
        "upload_date",
        "page_count",
        "ocr_status",
        "uploaded_by",
        "storage_key",
        "content_sha256",
    ]
    documents = []
    for document_row in document_rows:
        document = dict(zip(document_columns, document_row))
        document["upload_date"] = document["upload_date"].isoformat()
        documents.append(document)

    return {"claim": result, "policy": policy, "vehicle": vehicle, "documents": documents}
