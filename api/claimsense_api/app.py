from __future__ import annotations

import os
from typing import Annotated

import psycopg
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse

from db.migrate import database_dsn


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


app = FastAPI(title="ClaimSense")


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
    return result
