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


# ---- 9.6: the gate's exit code and the CI wiring ----
@pytest.fixture
def keep_environment():
    """main() points DATABASE_URL and EMBEDDING_PROVIDER at the eval database for its own process; undo that for the rest of the suite."""
    saved = dict(os.environ)
    yield
    os.environ.clear()
    os.environ.update(saved)


def _fake_run_all(predicted):
    def fake(dsn, catalog, manifest, ids, mode, runs, **kw):
        return [run_golden.CaseResult(i, 1, predicted) for i in ids]
    return fake


def test_gate_exits_1_on_a_critical_failure_and_0_when_green_or_not_asked(dsn, monkeypatch, keep_environment):
    # EV-03 is a critical APPROVE case: the right answer passes, a wrong one fails the gate.
    monkeypatch.setattr(run_golden, "run_all", _fake_run_all("APPROVE"))
    assert run_golden.main(["--mode", "mock", "--cases", "EV-03", "--gate", "--no-write"]) == 0
    monkeypatch.setattr(run_golden, "run_all", _fake_run_all("DENY"))
    assert run_golden.main(["--mode", "mock", "--cases", "EV-03", "--gate", "--no-write"]) == 1
    assert run_golden.main(["--mode", "mock", "--cases", "EV-03", "--no-write"]) == 0          # no --gate: report only


def test_an_unsafe_approve_fails_the_gate_even_when_everything_else_passes(dsn, monkeypatch, keep_environment):
    catalog = run_golden.read_catalog()
    deny_case = next(c for c in catalog.values() if c["expected_outcome"] == "DENY" and c["mock_scored"] == "yes")["case_id"]
    monkeypatch.setattr(run_golden, "run_all", _fake_run_all("APPROVE"))
    assert run_golden.main(["--mode", "mock", "--cases", deny_case, "--gate", "--no-write"]) == 1


def test_ci_runs_the_mock_gate_on_every_push_and_the_live_gate_only_on_manual_dispatch():
    import yaml

    ci = yaml.safe_load((run_golden.ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    commands = " ".join(str(step.get("run", "")) for step in ci["jobs"]["backend"]["steps"])
    assert "evals.run_golden --mode mock --gate" in commands and "--mode live" not in commands
    assert "backend" in ci["jobs"]["image"]["needs"]                      # a red gate blocks the image
    release = yaml.safe_load((run_golden.ROOT / ".github" / "workflows" / "release-eval.yml").read_text(encoding="utf-8"))
    triggers = release.get(True) or release.get("on")                     # YAML reads the bare key `on` as True
    assert list(triggers) == ["workflow_dispatch"]
    assert "--mode live" in str(release["jobs"]["live-gate"]["steps"]) and "--gate" in str(release["jobs"]["live-gate"]["steps"])
    assert release["jobs"]["live-gate"]["env"]["OPENAI_API_KEY"] == "${{ secrets.OPENAI_API_KEY }}"       # a secret, never a literal
