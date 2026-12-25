from __future__ import annotations

import os

import psycopg
import pytest

from rag.postgres_corpus import ingest_postgres_corpus
from rag.search import hybrid_search


DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://claimsense:claimsense@localhost:5432/claimsense",
)


def test_hybrid_search_rejects_provider_model_mismatch(monkeypatch):
    monkeypatch.setenv("EMBEDDING_PROVIDER", "fake")
    ingest_postgres_corpus(DATABASE_URL)
    monkeypatch.setenv("EMBEDDING_PROVIDER", "openai")

    with pytest.raises(RuntimeError, match="Embedding provider/model mismatch"):
        hybrid_search("collision", "TXA-PAP-01", "2023-01", dsn=DATABASE_URL)
