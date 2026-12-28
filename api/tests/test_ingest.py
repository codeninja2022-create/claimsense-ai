from __future__ import annotations

import os
import shutil
from pathlib import Path

import psycopg
import pytest

from api.claimsense_api.ingest import IngestionError, ingest_all


ROOT = Path(__file__).resolve().parents[2]
DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://claimsense:claimsense@localhost:5432/claimsense",
)


@pytest.fixture()
def clean_database():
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


def test_ingests_fixture_counts_and_claim_2822(clean_database):
    counts = ingest_all(
        DATABASE_URL,
        ROOT / "data" / "fixtures",
        ROOT / "data" / "supplementary",
    )

    assert counts == {"policies": 15, "claims": 20, "documents": 74}
    with psycopg.connect(DATABASE_URL) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT policy_status, policy_start, policy_end, form_id, edition FROM policies JOIN policy_forms USING (form_id, edition) WHERE policy_id = 'POL-TXA-89582'")
            policy = cur.fetchone()
            cur.execute("SELECT claim_status, incident_date, assigned_adjuster FROM claims WHERE claim_id = 'CLM-2024-2822'")
            claim = cur.fetchone()
            cur.execute("SELECT count(*) FROM documents WHERE claim_id = 'CLM-2024-2822'")
            document_count = cur.fetchone()[0]
            cur.execute("SELECT count(*) FROM policies")
            policy_count = cur.fetchone()[0]

    assert policy == ("Active", __import__("datetime").date(2023, 1, 28), __import__("datetime").date(2024, 1, 28), "TXA-PAP-01", "2023-01")
    assert claim == ("Approved", __import__("datetime").date(2024, 1, 31), "david")
    assert document_count == 2
    assert policy_count == 15


def test_rerun_has_stable_entity_counts(clean_database):
    fixtures = ROOT / "data" / "fixtures"
    supplementary = ROOT / "data" / "supplementary"
    ingest_all(DATABASE_URL, fixtures, supplementary)
    ingest_all(DATABASE_URL, fixtures, supplementary)

    with psycopg.connect(DATABASE_URL) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM policies")
            policies = cur.fetchone()[0]
            cur.execute("SELECT count(*) FROM claims")
            claims = cur.fetchone()[0]
            cur.execute("SELECT count(*) FROM documents")
            documents = cur.fetchone()[0]
            cur.execute("SELECT count(*) FROM ingestion_runs")
            runs = cur.fetchone()[0]

    assert (policies, claims, documents) == (15, 20, 74)
    assert runs == 2


def test_bad_row_rolls_back_complete_ingestion(clean_database, tmp_path):
    fixtures = tmp_path / "fixtures"
    shutil.copytree(ROOT / "data" / "fixtures", fixtures)
    claims_path = fixtures / "claimsense_claims.csv"
    text = claims_path.read_text(encoding="utf-8")
    text = text.replace("CLM-2024-2822,POL-TXA-89582,", "CLM-2024-2822,POL-TXA-99999,", 1)
    claims_path.write_text(text, encoding="utf-8")

    with pytest.raises(IngestionError):
        ingest_all(DATABASE_URL, fixtures, ROOT / "data" / "supplementary")

    with psycopg.connect(DATABASE_URL) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM policies")
            policies = cur.fetchone()[0]
            cur.execute("SELECT count(*) FROM claims")
            claims = cur.fetchone()[0]

    assert (policies, claims) == (0, 0)
