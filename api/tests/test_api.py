from __future__ import annotations

import os
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient

from api.claimsense_api.app import app
from api.claimsense_api.ingest import ingest_all
from tests.mcp_fixture import TOKEN, mcp_url  # noqa: F401  (fixture)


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
                cur.execute("ALTER TABLE adjuster_decisions DISABLE TRIGGER USER")  # immutable table: tests may reset it
                cur.execute("""
                    TRUNCATE TABLE
                        documents, claims, policies, policy_forms, users, vehicles, ingestion_runs
                    RESTART IDENTITY CASCADE
                """)
                cur.execute("ALTER TABLE adjuster_decisions ENABLE TRIGGER USER")
    ingest_all(DATABASE_URL, ROOT / "data" / "fixtures", ROOT / "data" / "supplementary")
    yield
    with psycopg.connect(DATABASE_URL) as conn:
        with conn.transaction():
            with conn.cursor() as cur:
                cur.execute("ALTER TABLE adjuster_decisions DISABLE TRIGGER USER")  # immutable table: tests may reset it
                cur.execute("""
                    TRUNCATE TABLE
                        documents, claims, policies, policy_forms, users, vehicles, ingestion_runs
                    RESTART IDENTITY CASCADE
                """)
                cur.execute("ALTER TABLE adjuster_decisions ENABLE TRIGGER USER")


@pytest.fixture()
def client(monkeypatch, ingested_database, mcp_url):
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("MCP_URL", mcp_url)
    monkeypatch.setenv("MCP_SERVICE_TOKEN", TOKEN)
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
    detail = response.json()
    assert detail["claim"]["claim_id"] == "CLM-2024-2822"
    assert detail["policy"]["policy_id"] == "POL-TXA-89582"
    assert detail["policy"]["policy_start"] == "2023-01-28"
    assert detail["policy"]["policy_end"] == "2024-01-28"
    assert detail["policy"]["form_id"] == "TXA-PAP-01"
    assert detail["policy"]["edition"] == "2023-01"
    assert len(detail["documents"]) == 2
    assert all(set(document) <= {
        "document_id", "document_type", "description", "upload_date", "page_count",
        "ocr_status", "uploaded_by", "storage_key", "content_sha256",
    } for document in detail["documents"])


def test_2822_legacy_values_and_metadata_only(client):
    response = client.get("/claims/CLM-2024-2822", headers={"X-Dev-User": "david"})
    detail = response.json()

    assert detail["claim"]["claim_status"] == "Approved"
    assert detail["policy"]["policy_status"] == "Active"
    assert "out_of_term" not in detail
    assert all("content" not in document for document in detail["documents"])
    assert all("text" not in document for document in detail["documents"])
