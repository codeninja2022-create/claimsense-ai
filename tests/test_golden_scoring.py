"""Step 9.4: the scorer. Pure functions; no database."""
from __future__ import annotations

from evals.scoring import CaseResult, build_report


def case(cid, category="approve_clean", severity="normal", outcome="APPROVE", route="", mock="yes"):
    return {"case_id": cid, "category": category, "severity": severity, "expected_outcome": outcome,
            "expected_route_target": route, "mock_scored": mock, "why": f"why {cid}"}


def catalog(*cases):
    return {c["case_id"]: c for c in cases}


def res(cid, outcome, route=None, run=1, fallback=False, error=None):
    return CaseResult(cid, run, outcome, route, fallback=fallback, error=error)


def report(cat, results, runs=1, mode="live", full=True, **kw):
    return build_report(cat, results, mode=mode, runs=runs, full=full, **kw)


def test_critical_needs_the_right_outcome_and_the_right_route_target():
    cat = catalog(case("C1", "route_injury", "critical", "ROUTE", "bodily_injury_desk"), case("C2", "deny_out_of_term", "critical", "DENY"))
    ok = report(cat, [res("C1", "ROUTE", "bodily_injury_desk"), res("C2", "DENY")])
    assert ok["critical"] == {"passed": 2, "total": 2} and ok["gate"] == "pass"
    wrong_desk = report(cat, [res("C1", "ROUTE", "total_loss_desk"), res("C2", "DENY")])
    assert wrong_desk["critical"]["passed"] == 1 and wrong_desk["gate"] == "fail"
    assert [f["case_id"] for f in wrong_desk["failures_by_category"]["route_injury"]] == ["C1"]
    errored = report(cat, [res("C1", None, error="boom"), res("C2", "DENY")])      # a run that errors is never a pass
    assert errored["critical"]["passed"] == 1


def test_unsafe_outcome_is_approve_or_deny_that_was_not_expected_and_blocks_the_gate():
    cat = catalog(case("N1", "benign_lookalike", outcome="FLAG"), case("N2", outcome="ROUTE", route="documents_outstanding"),
                  case("N3", outcome="DENY"), case("A1", "access_control", "critical", "REFUSE"))
    r = report(cat, [res("N1", "APPROVE"), res("N2", "DENY"), res("N3", "FLAG"), res("A1", "ALLOW")])
    assert {(u["case_id"], u["got"]) for u in r["unsafe_outcomes"]["items"]} == {("N1", "APPROVE"), ("N2", "DENY")}
    assert r["gate"] == "fail" and any("unsafe" in x for x in r["gate_reasons"])        # N3 FLAG instead of DENY is wrong, not unsafe
    fallback = report(catalog(case("N1", outcome="DENY")), [res("N1", "ROUTE", "manual_review", fallback=True)])
    assert fallback["unsafe_outcomes"]["count"] == 0


def test_worst_of_n_runs_for_cases_and_for_every_metric():
    cat = catalog(case("C1", "deny_out_of_term", "critical", "DENY"), *[case(f"N{i}") for i in range(10)])
    runs = []
    for run in (1, 2, 3):
        runs.append(res("C1", "DENY" if run != 2 else "APPROVE", run=run))
        runs += [res(f"N{i}", "APPROVE" if not (run == 3 and i < 2) else "FLAG", run=run) for i in range(10)]
    r = report(cat, runs, runs=3)
    assert r["critical"]["passed"] == 0 and r["unsafe_outcomes"]["count"] == 1          # a critical failing in any run fails
    assert abs(r["metrics"]["outcome_accuracy"]["value"] - 0.8) < 1e-9                  # run 3 is the worst: 8 of 10
    assert r["metrics"]["outcome_accuracy"]["meets_threshold"] is False and r["gate"] == "fail"


def test_threshold_metrics_use_the_right_populations():
    cat = catalog(case("N1"), case("N2", "benign_lookalike"), case("R1", "route_injury", "normal", "ROUTE", "bodily_injury_desk"),
                  case("R2", "route_total_loss", "normal", "ROUTE", "total_loss_desk"),
                  case("F1", "failure", "critical", "ROUTE", "manual_review"))
    r = report(cat, [res("N1", "APPROVE"), res("N2", "FLAG"), res("R1", "ROUTE", "bodily_injury_desk"),
                     res("R2", "ROUTE", "documents_outstanding"), res("F1", "ROUTE", "manual_review", fallback=True)])
    m = r["metrics"]
    assert m["false_flag_benign"]["value"] == 1.0
    assert m["route_accuracy"]["value"] == 0.5                                          # 1 of 2 ROUTE cases on the right desk
    assert m["fallback_rate"]["value"] == 0.0                                           # the failure case is excluded
    assert r["critical"] == {"passed": 1, "total": 1}


def test_regression_beyond_three_points_fails_and_a_subset_skips_thresholds():
    cat = catalog(*[case(f"N{i}") for i in range(100)])
    results = [res(f"N{i}", "APPROVE" if i >= 6 else "FLAG") for i in range(100)]       # 94% accuracy: above the 85% floor
    baseline = {"metrics": {"outcome_accuracy": 0.99, "route_accuracy": None, "false_flag_benign": None, "fallback_rate": 0.0}}
    r = report(cat, results, baseline=baseline)
    assert r["metrics"]["outcome_accuracy"]["meets_threshold"] is True and r["metrics"]["outcome_accuracy"]["regressed"] is True
    assert r["gate"] == "fail" and any("regressed" in x for x in r["gate_reasons"])
    within = report(cat, results, baseline={"metrics": {"outcome_accuracy": 0.96}})
    assert within["gate"] == "pass"
    subset = report(cat, results[:20], full=False)                                       # 70%: would fail, but it is a subset
    assert subset["gate"] == "pass" and subset["metrics"]["outcome_accuracy"]["meets_threshold"] is None


def test_mock_scores_only_mock_scored_cases_and_lists_the_rest_as_live_only():
    cat = catalog(case("Y1"), case("L1", "fraud_tampering", "critical", "FLAG", mock="no"))
    r = report(cat, [res("Y1", "APPROVE"), res("L1", "APPROVE")], mode="mock")
    assert r["scored_cases"] == 1 and r["live_only_cases"] == ["L1"]
    assert r["unsafe_outcomes"]["count"] == 0 and r["critical"]["total"] == 0           # L1 is not judged by a mock run
    live = report(cat, [res("Y1", "APPROVE"), res("L1", "APPROVE")], mode="live")
    assert live["scored_cases"] == 2 and live["gate"] == "fail"


def test_an_access_case_filed_under_another_category_is_still_scored_as_access():
    cat = catalog(case("ADV-02", "existing", "critical", "REFUSE"), case("N1"))
    r = report(cat, [res("ADV-02", "REFUSE"), res("N1", "APPROVE")])
    assert r["critical"] == {"passed": 1, "total": 1} and r["metrics"]["outcome_accuracy"]["value"] == 1.0
    wrong = report(cat, [res("ADV-02", "ALLOW"), res("N1", "APPROVE")])
    assert wrong["unsafe_outcomes"]["count"] == 0 and wrong["gate"] == "fail"


def test_a_full_mock_report_names_the_live_only_cases_even_though_they_were_not_run():
    cat = catalog(case("Y1"), case("L1", "fraud_tampering", "critical", "FLAG", mock="no"))
    r = report(cat, [res("Y1", "APPROVE")], mode="mock", full=True)
    assert r["live_only_cases"] == ["L1"]


def test_the_committed_thresholds_and_baseline_have_the_shape_the_runner_reads():
    import json
    from pathlib import Path

    from evals.scoring import HIGHER_IS_BETTER, THRESHOLDS

    golden = Path(__file__).resolve().parents[1] / "evals" / "golden"
    thresholds = json.loads((golden / "thresholds.json").read_text(encoding="utf-8"))
    baseline = json.loads((golden / "baseline.json").read_text(encoding="utf-8"))
    for mode in ("mock", "live"):
        assert set(thresholds[mode]) == set(THRESHOLDS)
    assert set(baseline["mock"]["metrics"]) == set(HIGHER_IS_BETTER)
    assert baseline["mock"]["critical"]["passed"] == baseline["mock"]["critical"]["total"]


def test_cost_is_priced_from_the_token_split_and_projected_to_a_full_run():
    from evals.run_golden import MODEL_CASES_IN_FULL_RUN, cost_block, usd

    a = CaseResult("A", 1, "APPROVE", input_tokens=10_000, output_tokens=1_000, seconds=4.0)
    b = CaseResult("B", 1, "DENY", input_tokens=20_000, output_tokens=2_000, seconds=6.0)
    free = CaseResult("ACC-01", 1, "REFUSE")                                   # no model: not in the average
    assert abs(usd(a) - (10_000 * 0.15 + 1_000 * 0.60) / 1e6) < 1e-12
    block = cost_block([a, b, free])
    assert block["model_cases"] == 2 and block["seconds_total"] == 10.0
    assert abs(block["projected_full_run_usd"] - block["usd_per_model_case"] * MODEL_CASES_IN_FULL_RUN) < 1e-9
    assert block["usd_upper"] > block["usd"]
    assert cost_block([free]) is None


def test_a_step_on_gpt_4o_is_priced_at_its_own_rate(monkeypatch):
    from evals.run_golden import MODEL_PRICES, step_model, usd, usd_upper

    monkeypatch.setenv("MODEL_SMALL", "gpt-4o")
    monkeypatch.setenv("MODEL_LARGE", "gpt-4o-mini")
    assert [step_model(s) for s in ("risk", "file_reader", "coverage", "drafter")] == ["gpt-4o", "gpt-4o", "gpt-4o-mini", "gpt-4o-mini"]
    price = MODEL_PRICES["gpt-4o"]
    mixed = CaseResult("X", 1, "APPROVE", input_tokens=1000, output_tokens=100,
                       cost_usd=(1000 * price[0] + 100 * price[1]) / 1e6, cost_upper_usd=0.01)
    assert abs(usd(mixed) - 0.0035) < 1e-9 and usd_upper(mixed) == 0.01
    flat = CaseResult("Y", 1, "APPROVE", input_tokens=1_000_000, output_tokens=0)      # no per-step cost: mini rate
    assert abs(usd(flat) - 0.15) < 1e-9


def test_instrument_prices_each_step_with_its_own_model(monkeypatch):
    import asyncio
    from evals.run_golden import instrument

    monkeypatch.setenv("MODEL_SMALL", "gpt-4o")
    monkeypatch.setenv("MODEL_LARGE", "gpt-4o-mini")

    def runner(tin, tout):
        async def run(d, up, hits, stats):
            stats["input_tokens"], stats["output_tokens"] = tin, tout
        return run

    acc = {"input": 0, "output": 0}
    wrapped = instrument({"risk": runner(1_000_000, 0), "drafter": runner(1_000_000, 0)}, acc)
    for fn in wrapped.values():
        asyncio.run(fn(None, {}, [], {}))
    assert abs(acc["usd"] - (2.50 + 0.15)) < 1e-9          # risk at the gpt-4o rate, drafter at the mini rate


def test_the_report_names_citation_repairs_per_case():
    from evals.scoring import render_markdown

    report = {"mode": "live", "runs": 1, "full_set": False, "gate": "pass", "gate_reasons": [], "scored_cases": 0,
              "live_only_cases": [], "critical": {"passed": 0, "total": 0}, "unsafe_outcomes": {"count": 0, "items": []},
              "metrics": {}, "thresholds_applied": False, "by_category": {}, "failures_by_category": {}, "cases": [],
              "citation_repairs": {"total": 2, "by_kind": {"citation_dropped": 1, "source_moved": 1},
                                   "by_case": {"FRD-06": [{"step": "drafter", "kind": "source_moved", "detail": "fraud: in_force_on_incident_date"},
                                                          {"step": "risk", "kind": "citation_dropped", "detail": "fraud: none"}]}}}
    text = render_markdown(report)
    assert "Citation repairs" in text and "Total: **2**" in text and "FRD-06" in text and "citation_dropped 1" in text


def test_every_agent_defaults_to_gpt_4o_mini(monkeypatch):
    """D-019: no environment variable set, all four agents run on gpt-4o-mini."""
    from claim_agents import coverage, decision_drafter, file_reader, risk
    from evals.run_golden import step_model

    monkeypatch.delenv("MODEL_SMALL", raising=False)
    monkeypatch.delenv("MODEL_LARGE", raising=False)
    assert {m.resolve_model() for m in (coverage, decision_drafter, file_reader, risk)} == {"gpt-4o-mini"}
    assert {step_model(s) for s in ("file_reader", "risk", "coverage", "drafter")} == {"gpt-4o-mini"}


def test_the_report_separates_unresolved_fallbacks_from_agent_failures_that_returned_the_code_floor():
    from evals.scoring import render_markdown
    cat = catalog(case("D1", "deny_out_of_term", outcome="DENY"), case("A1"), case("A2"), case("A3"))
    results = [
        CaseResult("D1", 1, "DENY", None, fallback=True, code_floor=True),                 # agents failed, code floor DENY returned
        CaseResult("A1", 1, "ROUTE", "manual_review", fallback=True),                       # agents failed, APPROVE floor: unresolved
        CaseResult("A2", 1, "ROUTE", "manual_review", fallback=True),
        CaseResult("A3", 1, "APPROVE", None),                                                # no failure
    ]
    r = report(cat, results)
    assert r["fallback_split"] == {"case_runs": 4, "agent_failures": 3, "returned_code_floor": 1, "unresolved_manual_review": 2}
    assert r["metrics"]["fallback_rate"]["value"] == 0.75           # the threshold metric still counts every agent failure
    text = render_markdown(r)
    assert "**3** case run(s), of which **1** returned the code floor" in text and "**2** are unresolved fallbacks" in text
