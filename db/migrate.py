from __future__ import annotations

import hashlib
import os
from pathlib import Path

import psycopg


ROOT = Path(__file__).resolve().parent
MIGRATIONS = ROOT / "migrations"


def database_dsn() -> str:
    return os.getenv(
        "DATABASE_URL",
        "postgresql://claimsense:claimsense@localhost:5432/claimsense",
    )


def migrate() -> list[str]:
    applied_names: list[str] = []
    with psycopg.connect(database_dsn()) as conn:
        with conn.transaction():
            with conn.cursor() as cur:
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS schema_migrations (
                        filename text PRIMARY KEY,
                        checksum varchar(64) NOT NULL,
                        applied_at timestamptz NOT NULL DEFAULT now()
                    )
                """)

        for path in sorted(MIGRATIONS.glob("*.sql")):
            sql = path.read_text(encoding="utf-8")
            checksum = hashlib.sha256(sql.encode("utf-8")).hexdigest()
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT checksum FROM schema_migrations WHERE filename = %s",
                        (path.name,),
                    )
                    row = cur.fetchone()
                    if row:
                        if row[0] != checksum:
                            raise RuntimeError(f"Migration checksum mismatch: {path.name}")
                        continue

            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute(sql)
                    cur.execute(
                        """
                        INSERT INTO schema_migrations(filename, checksum)
                        VALUES (%s, %s)
                        """,
                        (path.name, checksum),
                    )
            applied_names.append(path.name)
    return applied_names


if __name__ == "__main__":
    print("Applied migrations:", ", ".join(migrate()) or "none")
