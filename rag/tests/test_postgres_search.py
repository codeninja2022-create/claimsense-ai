from __future__ import annotations

import os

import psycopg

from rag.embeddings import deterministic_embedding
from rag.postgres_corpus import ingest_postgres_corpus
from rag.search import hybrid_search


DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://claimsense:claimsense@localhost:5432/claimsense",
)


def test_embeddings_are_deterministic_and_normalized():
    first = deterministic_embedding("policy period collision")
    second = deterministic_embedding("policy period collision")

    assert first == second
    assert len(first) == 1536
    assert abs(sum(value * value for value in first) - 1.0) < 1e-6


def test_postgres_corpus_ingests_30_bound_clauses():
    assert ingest_postgres_corpus(DATABASE_URL) == 30
    with psycopg.connect(DATABASE_URL) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM policy_clauses")
            assert cur.fetchone()[0] == 30
            cur.execute("""
                SELECT count(*) FROM policy_clauses
                WHERE policy_form = 'TXA-PAP-01' AND edition = '2022-01'
            """)
            assert cur.fetchone()[0] == 15


def test_2530_2022_binding_returns_2022_period_clause():
    results = hybrid_search(
        "policy period outside term",
        "TXA-PAP-01",
        "2022-01",
        k=6,
        dsn=DATABASE_URL,
    )

    assert "CLS-PER-001" in {row["clause_id"] for row in results}


def test_search_does_not_leak_2023_clauses():
    results = hybrid_search("collision", "TXA-PAP-01", "2022-01", k=15, dsn=DATABASE_URL)

    assert results
    with psycopg.connect(DATABASE_URL) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT clause_id, edition FROM policy_clauses WHERE clause_id = ANY(%s)",
                ([row["clause_id"] for row in results],),
            )
            rows = cur.fetchall()
    assert all(edition == "2022-01" for _, edition in rows)
