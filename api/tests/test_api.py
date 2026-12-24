from __future__ import annotations

import os
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient

from api.claimsense_api.app import app
from api.claimsense_api.ingest import ingest_all


ROOT = Path(__file__).resolve().parents[2]
DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://claimsense:claimsense@localhost:5432/claimsense",
)


@pytest.fixture()
def ingested_database():
    with psycopg.connect(DATABASE_URL) as conn:
        with conn.transaction():
            with conn.cursor() as cur:
                cur.execute("""
                    TRUNCATE TABLE
                        documents, claims, policies, policy_forms, users, vehicles, ingestion_runs
                    RESTART IDENTITY CASCADE
                """)
    ingest_all(DATABASE_URL, ROOT / "data" / "fixtures", ROOT / "data" / "supplementary")
    yield
    with psycopg.connect(DATABASE_URL) as conn:
        with conn.transaction():
            with conn.cursor() as cur:
                cur.execute("""
                    TRUNCATE TABLE
                        documents, claims, policies, policy_forms, users, vehicles, ingestion_runs
                    RESTART IDENTITY CASCADE
                """)


@pytest.fixture()
def client(monkeypatch, ingested_database):
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("DATABASE_URL", DATABASE_URL)
    with TestClient(app, base_url="http://localhost") as test_client:
        yield test_client


def test_alice_lists_six_claims(client):
    response = client.get("/claims", headers={"X-Dev-User": "alice"})

    assert response.status_code == 200
    assert len(response.json()) == 6
    assert {claim["assigned_adjuster"] for claim in response.json()} == {"alice"}


def test_bob_forbidden_claim_matches_unknown_claim(client):
    forbidden = client.get("/claims/CLM-2024-1800", headers={"X-Dev-User": "bob"})
    unknown = client.get("/claims/CLM-2024-9999", headers={"X-Dev-User": "bob"})

    assert forbidden.status_code == 403
    assert unknown.status_code == 403
    assert forbidden.json() == unknown.json()


def test_no_user_is_unauthorized(client):
    response = client.get("/claims")

    assert response.status_code == 401
    assert response.json() == {"detail": "Authentication required"}


def test_prod_env_rejects_dev_header(client, monkeypatch):
    monkeypatch.setenv("APP_ENV", "prod")
    response = client.get("/claims", headers={"X-Dev-User": "alice"})

    assert response.status_code == 401


def test_claim_detail(client):
    response = client.get("/claims/CLM-2024-2822", headers={"X-Dev-User": "david"})

    assert response.status_code == 200
    assert response.json()["claim_id"] == "CLM-2024-2822"
    assert response.json()["policy_id"] == "POL-TXA-89582"
