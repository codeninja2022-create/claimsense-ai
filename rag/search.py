from __future__ import annotations

import os
from pathlib import Path

import psycopg

from db.migrate import database_dsn
from rag.embeddings import deterministic_embedding, vector_literal


def hybrid_search(
    query: str,
    policy_form: str,
    edition: str,
    k: int = 6,
    dsn: str | None = None,
) -> list[dict[str, object]]:
    query_vector = vector_literal(deterministic_embedding(query))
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
                SELECT p.clause_id, p.title, p.text, fused.score
                FROM fused JOIN policy_clauses p USING (clause_id)
                ORDER BY fused.score DESC, p.clause_id
                LIMIT %s
                """,
                (query, policy_form, edition, query, query_vector, policy_form, edition, k),
            )
            rows = cur.fetchall()
    return [
        {"clause_id": row[0], "title": row[1], "text": row[2], "score": float(row[3])}
        for row in rows
    ]
