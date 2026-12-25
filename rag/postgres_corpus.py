from __future__ import annotations

import os
from pathlib import Path

import psycopg

from db.migrate import database_dsn
from rag.corpus import load_corpus
from rag.embeddings import EmbeddingProvider, vector_literal


def ingest_postgres_corpus(dsn: str | None = None, corpus_dir: Path | None = None) -> int:
    root = Path(__file__).resolve().parents[1]
    corpus_dir = corpus_dir or root / "data" / "policy_corpus"
    provider = EmbeddingProvider()
    clauses = load_corpus(corpus_dir)
    with psycopg.connect(dsn or os.getenv("DATABASE_URL", database_dsn())) as conn:
        with conn.transaction():
            with conn.cursor() as cur:
                cur.execute("TRUNCATE policy_clauses")
                cur.execute(
                    """
                    UPDATE embedding_meta
                    SET provider = %s, model = %s, dimensions = %s, ingested_at = now()
                    WHERE singleton = true
                    """,
                    (
                        provider.provider,
                        provider.model if provider.provider == "openai" else "deterministic-fake",
                        provider.dimensions,
                    ),
                )
                for clause in clauses:
                    cur.execute(
                        """
                        INSERT INTO policy_clauses (
                            clause_id, policy_form, edition, section, title, kind,
                            coverage_lines, text, issued_from, issued_to, superseded_by,
                            embedding, search_text
                        ) VALUES (
                            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                            %s::vector, to_tsvector('english', %s)
                        )
                        """,
                        (
                            clause.clause_id,
                            clause.policy_form,
                            clause.edition,
                            clause.section,
                            clause.title,
                            clause.kind,
                            list(clause.coverage_lines),
                            clause.text,
                            clause.issued_from,
                            clause.issued_to,
                            clause.superseded_by,
                            vector_literal(provider.embed(clause.text)),
                            f"{clause.title} {clause.section} {clause.text}",
                        ),
                    )
    return len(clauses)


if __name__ == "__main__":
    print({"clauses": ingest_postgres_corpus()})
