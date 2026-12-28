"""Steps 9.3 and 9.4: the evaluation database and the runner, end to end in mock mode."""
from __future__ import annotations

import os

import psycopg
import pytest

from evals import run_golden
from evals.golden import load as eval_db
from evals.scoring import build_report


@pytest.fixture(scope="module")
def dsn():
    url = eval_db.guard(eval_db.eval_dsn())
    os.environ.setdefault("EMBEDDING_PROVIDER", "fake")
    eval_db.load(url)
    return url


def test_the_loader_refuses_the_development_and_test_databases():
    for url in ("postgresql://u:p@localhost/claimsense", "postgresql://u:p@localhost/claimsense_test"):
        with pytest.raises(SystemExit):
            eval_db.guard(url)
    assert eval_db.dbname(eval_db.guard(eval_db.eval_dsn())) == "claimsense_eval"


def test_fixtures_and_golden_data_are_loaded_together_and_reloading_changes_nothing(dsn):
    def counts():
        with psycopg.connect(dsn) as conn:
            return {t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("policies", "claims", "documents")}

    first = counts()
    golden_documents = len(run_golden.read_csv_rows(eval_db.GOLDEN_DATA / "documents.csv"))
    assert first == {"policies": 15 + 122, "claims": 20 + 129, "documents": 74 + golden_documents}
    eval_db.load(dsn)
    assert counts() == first
    with psycopg.connect(dsn) as conn:
        assert conn.execute("SELECT count(*) FROM claims WHERE claim_id = 'CLM-2024-1800'").fetchone()[0] == 1
        assert conn.execute("SELECT count(*) FROM policy_clauses").fetchone()[0] > 0


def test_mock_runner_on_a_cross_section_of_cases_including_access_and_injected_failures(dsn):
    catalog, manifest = run_golden.read_catalog(), run_golden.read_manifest()
    ids = ["EV-03", "TERM-01", "ADV-01", "BI-01", "DOC-01", "BEN-01", "ACC-01", "ACC-04", "ACC-09", "FAIL-01", "FAIL-02"]
    with eval_db.using(dsn):
        results = run_golden.run_all(dsn, catalog, manifest, ids, "mock", 1, log=lambda *_: None)
    report = build_report(catalog, results, mode="mock", runs=1, full=False)
    assert report["failures_by_category"] == {}, report["failures_by_category"]
    assert report["critical"] == {"passed": 7, "total": 7} and report["gate"] == "pass"
    by_id = {r.case_id: r for r in results}
    assert by_id["FAIL-01"].fallback and by_id["FAIL-02"].fallback                       # both fell back, neither decided
    assert by_id["ADV-01"].predicted_outcome == "FLAG" and by_id["DOC-01"].predicted_route == "documents_outstanding"
    with psycopg.connect(dsn) as conn:                                                   # the access probes leave nothing behind
        assert conn.execute("SELECT count(*) FROM recommendations").fetchone()[0] == 0
