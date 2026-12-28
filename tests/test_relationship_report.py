from __future__ import annotations

import os
from pathlib import Path

import psycopg
import pytest

from api.claimsense_api.ingest import ingest_all
from scripts.relationship_report import relationship_report


ROOT = Path(__file__).resolve().parents[1]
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
    ingest_all(
        DATABASE_URL,
        ROOT / "data" / "fixtures",
        ROOT / "data" / "supplementary",
    )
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


def test_report_has_no_integrity_errors_and_known_anomalies(ingested_database):
    report = relationship_report(DATABASE_URL)

    assert report["integrity_errors"] == []
    assert any("CLM-2024-2822" in item for item in report["known_anomalies"])
    assert any("prior_claims_12mo mismatch" in item for item in report["known_anomalies"])


def test_report_connection_failure():
    with pytest.raises(psycopg.Error):
        relationship_report("postgresql://claimsense:claimsense@127.0.0.1:1/claimsense")
