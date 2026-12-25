from __future__ import annotations

import os

import psycopg

from db.migrate import database_dsn
from rag.embeddings import EmbeddingProvider, vector_literal


def hybrid_search(
    query: str,
    policy_form: str,
    edition: str,
    k: int = 6,
    dsn: str | None = None,
) -> list[dict[str, object]]:
    provider = EmbeddingProvider()
    with psycopg.connect(dsn or os.getenv("DATABASE_URL", database_dsn())) as meta_conn:
        with meta_conn.cursor() as cur:
            cur.execute(
                "SELECT provider, model FROM embedding_meta WHERE singleton = true"
            )
            meta = cur.fetchone()
    current_model = provider.model if provider.provider == "openai" else "deterministic-fake"
    if meta is None or (meta[0], meta[1]) != (provider.provider, current_model):
        raise RuntimeError(
            f"Embedding provider/model mismatch: corpus={meta}, current=({provider.provider}, {current_model})"
        )
    query_vector = vector_literal(provider.embed(query))
    with psycopg.connect(dsn or os.getenv("DATABASE_URL", database_dsn())) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                WITH full_text AS (
                    SELECT clause_id, row_number() OVER (
                        ORDER BY ts_rank_cd(search_text, plainto_tsquery('english', %s)) DESC, clause_id
                    ) AS rank
                    FROM policy_clauses
                    WHERE policy_form = %s AND edition = %s
                      AND search_text @@ plainto_tsquery('english', %s)
                ),
                vector AS (
                    SELECT clause_id, row_number() OVER (
                        ORDER BY embedding <=> %s::vector
                    ) AS rank
                    FROM policy_clauses
                    WHERE policy_form = %s AND edition = %s
                ),
                fused AS (
                    SELECT clause_id, coalesce(1.0 / (60 + f.rank), 0)
                        + coalesce(1.0 / (60 + v.rank), 0) AS score
                    FROM full_text f
                    FULL OUTER JOIN vector v USING (clause_id)
                )
                SELECT p.clause_id, p.edition, p.section, p.kind, p.title, p.text, fused.score
                FROM fused JOIN policy_clauses p USING (clause_id)
                ORDER BY fused.score DESC, p.clause_id
                LIMIT %s
                """,
                (query, policy_form, edition, query, query_vector, policy_form, edition, k),
            )
            rows = cur.fetchall()
    return [
        {
            "clause_id": row[0],
            "edition": row[1],
            "section": row[2],
            "kind": row[3],
            "title": row[4],
            "text": row[5],
            "score": float(row[6]),
        }
        for row in rows
    ]


def search_clauses(
    claim_id: str,
    query: str,
    k: int = 6,
    dsn: str | None = None,
) -> dict[str, object]:
    connection_dsn = dsn or os.getenv("DATABASE_URL", database_dsn())
    with psycopg.connect(connection_dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT p.form_id, p.edition
                FROM claims c
                JOIN policies p ON p.policy_id = c.policy_id
                WHERE c.claim_id = %s
                """,
                (claim_id,),
            )
            policy = cur.fetchone()
    if policy is None:
        raise LookupError(claim_id)

    policy_form, edition = policy
    hits = hybrid_search(query, policy_form, edition, k=k, dsn=connection_dsn)
    return {
        "hits": [
            {
                "clause_id": hit["clause_id"],
                "edition": hit["edition"],
                "section": hit["section"],
                "kind": hit["kind"],
                "title": hit["title"],
                "text": hit["text"],
                "score": hit["score"],
            }
            for hit in hits
        ],
        "retrieved_ids": tuple(hit["clause_id"] for hit in hits),
    }
