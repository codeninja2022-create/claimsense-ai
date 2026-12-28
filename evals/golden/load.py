"""Step 9.3: load the fixtures and the golden data into a separate database, `claimsense_eval`.

Never the development or the test database: the name must contain "eval", and the loader refuses a name that
matches either. `--reset` drops and recreates it, so a run always starts from known data.

    python -m evals.golden.load            # create if missing, migrate, upsert fixtures + golden, load the corpus
    python -m evals.golden.load --reset    # start from an empty database
"""
from __future__ import annotations

import argparse
import csv
import os
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from api.claimsense_api.ingest import ingest_all
from db.migrate import database_dsn, migrate

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "data" / "fixtures"
SUPPLEMENTARY = ROOT / "data" / "supplementary"
GOLDEN_DATA = Path(__file__).resolve().parent / "data"
GOLDEN_DOCUMENTS = GOLDEN_DATA / "documents" / "claims"
FIXTURE_DOCUMENTS = ROOT / "data" / "documents" / "claims"
DOCUMENT_ROOTS = (FIXTURE_DOCUMENTS, GOLDEN_DOCUMENTS)
EVAL_DB = "claimsense_eval"


def dbname(dsn: str) -> str:
    return conninfo_to_dict(dsn).get("dbname", "")


def eval_dsn() -> str:
    """EVAL_DATABASE_URL, or the development server (same credentials) with database claimsense_eval."""
    explicit = os.getenv("EVAL_DATABASE_URL")
    if explicit:
        return explicit
    return make_conninfo(os.getenv("DEV_DATABASE_URL") or database_dsn(), dbname=EVAL_DB)


def guard(dsn: str) -> str:
    """Refuse anything that could be the development or the test database."""
    name = dbname(dsn)
    if "eval" not in name or "test" in name:
        raise SystemExit(f"refusing: {name!r} is not an evaluation database (its name must contain 'eval', not 'test')")
    for other in (os.getenv("DEV_DATABASE_URL"), "postgresql://x@localhost/claimsense", "postgresql://x@localhost/claimsense_test"):
        if other and dbname(other) == name:
            raise SystemExit(f"refusing: {name!r} is the development or test database")
    return dsn


@contextmanager
def using(dsn: str):
    """Point DATABASE_URL (which migrate and the stores read) at `dsn` for the block."""
    before = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = dsn
    try:
        yield
    finally:
        if before is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = before


def ensure_database(dsn: str, reset: bool = False) -> None:
    name = dbname(dsn)
    with psycopg.connect(make_conninfo(dsn, dbname="postgres"), autocommit=True) as conn:
        exists = conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone()
        if exists and reset:
            conn.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
            exists = None
        if not exists:
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))


def _rows(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        return list(reader.fieldnames or []), list(reader)


def _merge(target: Path, fixture: Path, golden: Path) -> None:
    header, base = _rows(fixture)
    golden_header, extra = _rows(golden)
    if header != golden_header:
        raise ValueError(f"{golden.name}: columns differ from {fixture.name}")
    ids = {r[header[0]] for r in base}
    clash = ids & {r[header[0]] for r in extra}
    if clash:
        raise ValueError(f"{golden.name}: ids collide with the fixtures: {sorted(clash)[:3]}")
    with target.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=header)
        writer.writeheader()
        writer.writerows(base + extra)


def load(dsn: str | None = None, reset: bool = False) -> dict[str, int]:
    dsn = guard(dsn or eval_dsn())
    ensure_database(dsn, reset)
    os.environ.setdefault("EMBEDDING_PROVIDER", "fake")           # the corpus is searched with the same provider
    with using(dsn):
        migrate()
        _allow_partial_lines(dsn)
        with tempfile.TemporaryDirectory() as tmp:
            merged = Path(tmp)
            _merge(merged / "claimsense_policies.csv", FIXTURES / "claimsense_policies.csv", GOLDEN_DATA / "policies.csv")
            _merge(merged / "claimsense_claims.csv", FIXTURES / "claimsense_claims.csv", GOLDEN_DATA / "claims.csv")
            _merge(merged / "claimsense_documents.csv", FIXTURES / "claimsense_documents.csv", GOLDEN_DATA / "documents.csv")
            _merge(merged / "policy_form_map.csv", SUPPLEMENTARY / "policy_form_map.csv", GOLDEN_DATA / "policy_form_map.csv")
            for name in ("users.csv", "policy_forms.csv"):         # no entra_oids.local.csv: the eval DB holds no real ids
                shutil.copy(SUPPLEMENTARY / name, merged / name)
            counts = ingest_all(dsn, merged, merged)
        from rag.postgres_corpus import ingest_postgres_corpus

        counts["clauses"] = ingest_postgres_corpus(dsn)
    missing = [d for d in _golden_document_files() if not d.exists()]
    if missing:
        raise RuntimeError(f"{len(missing)} golden document file(s) missing, first: {missing[0]}")
    return counts


def _allow_partial_lines(dsn: str) -> None:
    """Evaluation database only. The production schema says "Full Coverage" means collision AND comprehensive, so a
    policy with one line cannot be stored; 14 golden cases (CARR, AMB, PRE-08) need exactly that shape, which the
    contract (PolicyRecord) accepts and the code decides from the two flags. See D-015: Dhanya decides whether the
    real schema should allow it or those cases change."""
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute("ALTER TABLE policies DROP CONSTRAINT IF EXISTS policies_full_coverage_check")


def _golden_document_files() -> list[Path]:
    _, docs = _rows(GOLDEN_DATA / "documents.csv")
    return [GOLDEN_DOCUMENTS / d["claim_id"] / f"{d['document_id']}.json" for d in docs]


def main() -> int:
    from env_config import load_env

    load_env()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--reset", action="store_true", help="drop and recreate the evaluation database first")
    args = parser.parse_args()
    dsn = guard(eval_dsn())
    counts = load(dsn, reset=args.reset)
    print(f"loaded into {dbname(dsn)}: " + ", ".join(f"{k}={v}" for k, v in counts.items()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
