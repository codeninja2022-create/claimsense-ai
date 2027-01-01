"""One-off database tasks for a deployed stack (the `setup` image). Reads DATABASE_URL (the admin role).

    python -m scripts.cloud_setup migrate   # every deploy: migrations and database role passwords
    python -m scripts.cloud_setup load      # once: migrate, then fixtures and the policy corpus
    python -m scripts.cloud_setup oids      # update the users' Entra object ids only

Fixtures are loaded only into an empty database: ingest overwrites claim_status, so a second load would undo
adjuster decisions. ENTRA_OIDS_CSV (from Secrets Manager) holds `user_id,oid` lines; without it no Entra login works."""
from __future__ import annotations

import argparse
import csv
import io
import os
import shutil
import sys
import tempfile
from pathlib import Path

import psycopg

from api.claimsense_api.ingest import ingest_all
from db.migrate import database_dsn, migrate
from rag.postgres_corpus import ingest_postgres_corpus
from scripts.set_role_passwords import set_passwords

DATA = Path(__file__).resolve().parents[1] / "data"


def oids_from_env() -> dict[str, str]:
    text = os.getenv("ENTRA_OIDS_CSV", "").strip()
    rows = csv.DictReader(io.StringIO(text)) if text else []
    found = {r["user_id"].strip(): (r.get("oid") or "").strip() for r in rows}
    return {user: oid for user, oid in found.items() if user and oid}


def prepare(dsn: str) -> None:
    migrate()                       # reads DATABASE_URL, the same database as dsn
    set_passwords(dsn)


def load(dsn: str, data: Path = DATA) -> dict[str, int]:
    prepare(dsn)
    with psycopg.connect(dsn) as conn:
        claims = conn.execute("SELECT count(*) FROM claims").fetchone()[0]
    counts: dict[str, int] = {}
    if claims:
        print(f"{claims} claims already loaded: fixtures NOT reloaded (that would undo decisions)", file=sys.stderr)
    else:
        with tempfile.TemporaryDirectory() as tmp:
            supplementary = Path(tmp)
            for name in ("users.csv", "policy_forms.csv", "policy_form_map.csv"):
                shutil.copy(data / "supplementary" / name, supplementary / name)
            oids = oids_from_env()
            if oids:
                lines = ["user_id,oid", *(f"{user},{oid}" for user, oid in oids.items())]
                (supplementary / "entra_oids.local.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
            else:
                print("ENTRA_OIDS_CSV is empty: no Entra login will work until `oids` is run", file=sys.stderr)
            counts = ingest_all(dsn, data / "fixtures", supplementary)
    counts["clauses"] = ingest_postgres_corpus(dsn)          # safe to repeat: replaces the clause table
    return counts


def update_oids(dsn: str) -> int:
    oids = oids_from_env()
    if not oids:
        raise SystemExit("ENTRA_OIDS_CSV is empty: nothing to update")
    with psycopg.connect(dsn) as conn:
        for user, oid in oids.items():
            if conn.execute("UPDATE users SET idp_oid = %s WHERE user_id = %s", (oid, user)).rowcount != 1:
                raise SystemExit(f"unknown user {user!r}: nothing changed")      # the transaction rolls back
    return len(oids)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("task", choices=("migrate", "load", "oids"))
    task = parser.parse_args().task
    dsn = os.getenv("DATABASE_URL") or database_dsn()
    if task == "migrate":
        prepare(dsn)
        print("migrated; role passwords set")
    elif task == "load":
        print("loaded:", load(dsn))
    else:
        print(f"updated {update_oids(dsn)} user id(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
