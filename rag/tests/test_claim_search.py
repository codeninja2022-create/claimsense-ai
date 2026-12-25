from __future__ import annotations

import os
from pathlib import Path

import pytest

from api.claimsense_api.ingest import ingest_all
from rag.postgres_corpus import ingest_postgres_corpus
from rag.search import search_clauses


DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://claimsense:claimsense@localhost:5432/claimsense",
)
ROOT = Path(__file__).resolve().parents[2]


def setup_module():
    ingest_all(DATABASE_URL, ROOT / "data" / "fixtures", ROOT / "data" / "supplementary")
    ingest_postgres_corpus(DATABASE_URL)


def test_2822_search_is_locked_to_2023():
    result = search_clauses("CLM-2024-2822", "collision pothole", k=6, dsn=DATABASE_URL)

    assert result["retrieved_ids"]
    assert all(hit["edition"] == "2023-01" for hit in result["hits"])
    assert set(result["retrieved_ids"]) == {
        hit["clause_id"] for hit in result["hits"]
    }


def test_2530_search_is_locked_to_2022_and_returns_period_clause():
    result = search_clauses("CLM-2024-2530", "policy period outside term", k=6, dsn=DATABASE_URL)

    assert all(hit["edition"] == "2022-01" for hit in result["hits"])
    assert "CLS-PER-001" in result["retrieved_ids"]


def test_unknown_claim_is_refused():
    with pytest.raises(LookupError):
        search_clauses("CLM-2024-9999", "collision", k=6, dsn=DATABASE_URL)
