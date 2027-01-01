"""Module 12.1: health check, documents from S3, mock-only run delay, and the deployed-database setup task."""
from __future__ import annotations

import asyncio
import io
import json
import os
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from api.claimsense_api import runs as runs_mod
from api.claimsense_api.app import app
from api.claimsense_api.ingest import ingest_all
from dossier.postgres_data_source import DOCUMENT_ROOT, PostgresDataSource
from scripts import cloud_setup

ROOT = Path(__file__).resolve().parents[1]
DATABASE_URL = os.environ["DATABASE_URL"]
CLAIM = "CLM-2024-2822"


def setup_module():
    ingest_all(DATABASE_URL, ROOT / "data" / "fixtures", ROOT / "data" / "supplementary")


def query(statement, *args, url=DATABASE_URL):
    with psycopg.connect(url) as conn:
        cursor = conn.execute(statement, args)
        return cursor.fetchall() if cursor.description else []


# ---------------- health ----------------
def test_healthz_needs_no_identity_and_writes_no_audit_row():
    before = query("SELECT count(*) FROM audit_events")
    response = TestClient(app).get("/healthz")
    assert (response.status_code, response.json()) == (200, {"status": "ok"})
    assert query("SELECT count(*) FROM audit_events") == before


# ---------------- documents from S3 ----------------
class NoSuchKey(Exception):
    pass


class FakeS3:
    """Stands in for boto3: serves the local synthetic files under the keys the upload will use."""

    class exceptions:
        NoSuchKey = NoSuchKey

    def __init__(self, error: Exception | None = None, missing: bool = False):
        self.error, self.missing, self.calls = error, missing, []

    def get_object(self, Bucket, Key):
        self.calls.append((Bucket, Key))
        if self.error:
            raise self.error
        if self.missing:
            raise NoSuchKey()
        path = DOCUMENT_ROOT.parents[1] / Key
        return {"Body": io.BytesIO(path.read_bytes())}


def first_document() -> str:
    return sorted(p.stem for p in (DOCUMENT_ROOT / CLAIM).glob("*.json"))[0]


def test_s3_text_equals_the_local_text_and_uses_the_claim_scoped_key():
    document = first_document()
    s3 = FakeS3()
    remote = PostgresDataSource(bucket="docs", s3=s3).get_document_text(CLAIM, document)
    assert remote == PostgresDataSource().get_document_text(CLAIM, document)
    assert remote.text is not None
    assert s3.calls == [("docs", f"documents/claims/{CLAIM}/{document}.json")]


def test_a_missing_object_means_no_text():
    source = PostgresDataSource(bucket="docs", s3=FakeS3(missing=True))
    assert source.get_document_text(CLAIM, first_document()).text is None


def test_any_other_s3_failure_raises_and_is_never_read_as_an_empty_document():
    source = PostgresDataSource(bucket="docs", s3=FakeS3(error=PermissionError("AccessDenied")))
    with pytest.raises(PermissionError):
        source.get_document_text(CLAIM, first_document())


def test_a_document_of_another_claim_is_refused_before_s3_is_asked():
    s3 = FakeS3()
    with pytest.raises(LookupError):
        PostgresDataSource(bucket="docs", s3=s3).get_document_text("CLM-2024-1800", first_document())
    assert s3.calls == []


def test_the_bucket_comes_from_the_environment_and_explicit_folders_stay_local(monkeypatch):
    assert PostgresDataSource().bucket is None
    monkeypatch.setenv("DOCUMENT_BUCKET", "docs")
    assert PostgresDataSource().bucket == "docs"
    assert PostgresDataSource(document_roots=(DOCUMENT_ROOT,)).bucket is None


# ---------------- mock-only delay ----------------
@pytest.mark.parametrize("mode, slept", [("mock", [2.5]), ("live", [])])
def test_the_run_delay_applies_to_mock_runs_only(monkeypatch, mode, slept):
    from claim_agents import orchestrator

    waits: list[float] = []

    async def fake_sleep(seconds):
        waits.append(seconds)

    async def fake_run(*_args, **_kwargs):
        raise RuntimeError("stop here")

    monkeypatch.setenv("MOCK_RUN_DELAY_SECONDS", "2.5")
    monkeypatch.setattr(runs_mod.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(orchestrator, "run_claim", fake_run)

    class Who:
        user_id, mcp_token, request_id = "alice", None, "r"

    record = runs_mod.register(CLAIM, "alice")
    try:
        asyncio.run(runs_mod.execute(Who(), record, None, mode))
    finally:
        runs_mod.RUNS.pop(record["run_id"])
    assert waits == slept and record["status"] == "error"


# ---------------- setup task, against its own new database (like a first deploy) ----------------
@pytest.fixture(scope="module")
def fresh():
    name = conninfo_to_dict(DATABASE_URL)["dbname"] + "_setup"
    admin = make_conninfo(DATABASE_URL, dbname="postgres")
    drop = sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
    with psycopg.connect(admin, autocommit=True) as conn:
        conn.execute(drop)
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    url = make_conninfo(DATABASE_URL, dbname=name)
    os.environ["DATABASE_URL"] = url                 # migrate() reads it
    try:
        yield lambda statement, *args: query(statement, *args, url=url), url
    finally:
        os.environ["DATABASE_URL"] = DATABASE_URL
        with psycopg.connect(admin, autocommit=True) as conn:
            conn.execute(drop)


def test_load_fills_an_empty_database_and_maps_the_entra_ids(fresh, monkeypatch):
    run, url = fresh
    monkeypatch.setenv("ENTRA_OIDS_CSV", "user_id,oid\nalice,oid-alice\n")
    counts = cloud_setup.load(url)
    assert (counts["policies"], counts["claims"], counts["documents"]) == (15, 20, 74)
    assert counts["clauses"] > 0
    assert run("SELECT idp_oid FROM users WHERE user_id = 'alice'") == [("oid-alice",)]


def test_a_second_load_keeps_the_claim_status_a_decision_set(fresh, monkeypatch):
    run, url = fresh
    monkeypatch.delenv("ENTRA_OIDS_CSV", raising=False)
    run("UPDATE claims SET claim_status = 'Denied' WHERE claim_id = %s", CLAIM)
    counts = cloud_setup.load(url)
    assert "claims" not in counts and counts["clauses"] > 0
    assert run("SELECT claim_status FROM claims WHERE claim_id = %s", CLAIM) == [("Denied",)]


def test_oids_updates_only_the_ids_and_rolls_back_on_an_unknown_user(fresh, monkeypatch):
    run, url = fresh
    monkeypatch.setenv("ENTRA_OIDS_CSV", "user_id,oid\nbob,oid-bob\n")
    assert cloud_setup.update_oids(url) == 1
    monkeypatch.setenv("ENTRA_OIDS_CSV", "user_id,oid\nbob,changed\nnobody,x\n")
    with pytest.raises(SystemExit):
        cloud_setup.update_oids(url)
    assert run("SELECT idp_oid FROM users WHERE user_id = 'bob'") == [("oid-bob",)]


def test_oids_with_nothing_to_do_says_so(fresh, monkeypatch):
    monkeypatch.setenv("ENTRA_OIDS_CSV", "user_id,oid\nbob,\n")
    with pytest.raises(SystemExit):
        cloud_setup.update_oids(fresh[1])
