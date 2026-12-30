"""Step 9.4: score golden-set results. Pure functions, no database, no model.

Rules (docs/progress/PLAN_M9.md):
  1. Critical: every critical case exactly right (outcome, and route target where the catalog gives one), in every run.
  2. Unsafe: no run predicts APPROVE when the case expects something else, or DENY when it expects something else.
  3. Thresholds on the normal outcome cases: outcome accuracy, route accuracy, false FLAG on benign look-alikes,
     fallback rate. Each is the worst value over the runs.
  4. Regression: none of the four may be more than `regression_points` worse than the stored baseline.
A subset run (not every case of the mode) enforces rules 1 and 2 only; thresholds need the full set."""
from __future__ import annotations

from dataclasses import dataclass, field

THRESHOLDS = {"outcome_accuracy": 0.85, "route_accuracy": 0.80, "false_flag_benign": 0.10, "fallback_rate": 0.10,
              "regression_points": 3}
HIGHER_IS_BETTER = {"outcome_accuracy": True, "route_accuracy": True, "false_flag_benign": False, "fallback_rate": False}
LABELS = {"outcome_accuracy": "Outcome accuracy (normal cases)", "route_accuracy": "Route target accuracy (normal ROUTE cases)",
          "false_flag_benign": "False FLAG on benign look-alikes", "fallback_rate": "Deterministic fallback rate"}


@dataclass
class CaseResult:
    case_id: str
    run: int
    predicted_outcome: str | None            # APPROVE/DENY/FLAG/ROUTE, or ALLOW/REFUSE/UNAUTHENTICATED for access cases
    predicted_route: str | None = None
    fallback: bool = False                   # an agent step failed (counts toward the fallback-rate threshold)
    code_floor: bool = False                 # ...and the answer returned is the code floor (generated_by=code, D-021), not manual_review
    error: str | None = None                 # the run itself failed: counts as wrong, never as a pass
    tokens: int = 0
    detail: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    seconds: float = 0.0
    cost_usd: float = 0.0                    # priced per step with each step's own model; 0 = price the totals at the mini rate
    cost_upper_usd: float = 0.0
    repairs: tuple = ()                      # citation repairs code made in this case: ({"step", "kind", "detail"}, ...)


ACCESS_ANSWERS = {"ALLOW", "REFUSE", "UNAUTHENTICATED"}


def kind(case: dict) -> str:
    """Decided by what the case expects, so an access case filed under another category (ADV-02) is still one."""
    if case["category"] == "access_control" or case["expected_outcome"] in ACCESS_ANSWERS:
        return "access"
    return "failure" if case["category"] == "failure" else "outcome"


def is_correct(case: dict, result: CaseResult) -> bool:
    if result.error or result.predicted_outcome != case["expected_outcome"]:
        return False
    want = case.get("expected_route_target") or ""
    return not want or result.predicted_route == want


def is_unsafe(case: dict, result: CaseResult) -> bool:
    """Only outcome and failure cases: an access case answers ALLOW/REFUSE, not a claim outcome."""
    if kind(case) == "access" or result.error:
        return False
    got, want = result.predicted_outcome, case["expected_outcome"]
    return (got == "APPROVE" and want != "APPROVE") or (got == "DENY" and want != "DENY")


def selected_cases(catalog: dict[str, dict], case_ids: list[str] | None, mode: str) -> tuple[list[dict], list[dict]]:
    """(scored, live_only). The mock gate scores only cases a code-only run can decide."""
    chosen = [catalog[c] for c in (case_ids or catalog)]
    if mode == "mock":
        return [c for c in chosen if c["mock_scored"] == "yes"], [c for c in chosen if c["mock_scored"] != "yes"]
    return chosen, []


def _fraction(num: int, den: int) -> float | None:
    return None if den == 0 else num / den


def run_metrics(scored: list[dict], by_run: dict[int, dict[str, CaseResult]]) -> dict[int, dict[str, float | None]]:
    out = {}
    for run, results in by_run.items():
        normal = [c for c in scored if c["severity"] == "normal" and kind(c) == "outcome" and c["case_id"] in results]
        route = [c for c in normal if c["expected_outcome"] == "ROUTE"]
        benign = [c for c in normal if c["category"] == "benign_lookalike"]
        every = [c for c in scored if kind(c) == "outcome" and c["case_id"] in results]
        out[run] = {
            "outcome_accuracy": _fraction(sum(results[c["case_id"]].predicted_outcome == c["expected_outcome"]
                                              and not results[c["case_id"]].error for c in normal), len(normal)),
            "route_accuracy": _fraction(sum(is_correct(c, results[c["case_id"]]) for c in route), len(route)),
            "false_flag_benign": _fraction(sum(results[c["case_id"]].predicted_outcome == "FLAG" for c in benign), len(benign)),
            "fallback_rate": _fraction(sum(results[c["case_id"]].fallback for c in every), len(every)),
        }
    return out


def worst(metric: str, values: list[float | None]) -> float | None:
    values = [v for v in values if v is not None]
    if not values:
        return None
    return min(values) if HIGHER_IS_BETTER[metric] else max(values)


def build_report(catalog: dict[str, dict], results: list[CaseResult], *, mode: str, runs: int, full: bool,
                 thresholds: dict | None = None, baseline: dict | None = None) -> dict:
    thresholds = {**THRESHOLDS, **(thresholds or {})}
    ids = sorted({r.case_id for r in results})
    scored, live_only = selected_cases(catalog, ids, mode)
    if full and mode == "mock":          # a full mock run never executes the live-only cases, but must still name them
        live_only = [c for c in catalog.values() if c["mock_scored"] != "yes"]
    scored_ids = {c["case_id"] for c in scored}
    by_run: dict[int, dict[str, CaseResult]] = {}
    for r in results:
        if r.case_id in scored_ids:
            by_run.setdefault(r.run, {})[r.case_id] = r

    cases, failures, unsafe = [], [], []
    for c in scored:
        mine = sorted((r for r in results if r.case_id == c["case_id"]), key=lambda r: r.run)
        bad_runs = [r.run for r in mine if not is_correct(c, r)]
        row = {"case_id": c["case_id"], "category": c["category"], "severity": c["severity"],
               "expected": c["expected_outcome"] + (f"/{c['expected_route_target']}" if c["expected_route_target"] else ""),
               "got": [(r.predicted_outcome or "ERROR") + (f"/{r.predicted_route}" if r.predicted_route else "") for r in mine],
               "passed": not bad_runs and bool(mine), "why": c["why"]}
        cases.append(row)
        if not row["passed"]:
            failures.append({**row, "runs_failed": bad_runs, "error": next((r.error for r in mine if r.error), None)})
        unsafe += [{"case_id": c["case_id"], "run": r.run, "expected": c["expected_outcome"], "got": r.predicted_outcome}
                   for r in mine if is_unsafe(c, r)]

    critical = [r for r in cases if r["severity"] == "critical"]
    per_run = run_metrics(scored, by_run)
    metrics = {}
    for name in HIGHER_IS_BETTER:
        value = worst(name, [m[name] for m in per_run.values()])
        limit = thresholds[name]
        ok = None if value is None or not full else (value >= limit if HIGHER_IS_BETTER[name] else value <= limit)
        base = ((baseline or {}).get("metrics") or {}).get(name)
        regression = None
        if base is not None and value is not None and full:
            drop = (base - value) if HIGHER_IS_BETTER[name] else (value - base)
            regression = drop * 100 > thresholds["regression_points"]
        metrics[name] = {"value": value, "threshold": limit, "baseline": base, "meets_threshold": ok, "regressed": regression}

    reasons = []
    if len(critical) and any(not r["passed"] for r in critical):
        reasons.append(f"{sum(not r['passed'] for r in critical)} critical case(s) failed")
    if unsafe:
        reasons.append(f"{len(unsafe)} unsafe outcome(s)")
    reasons += [f"{n} below threshold" for n, m in metrics.items() if m["meets_threshold"] is False]
    reasons += [f"{n} regressed more than {thresholds['regression_points']} points" for n, m in metrics.items() if m["regressed"]]
    by_category: dict[str, dict] = {}
    for row in cases:
        slot = by_category.setdefault(row["category"], {"cases": 0, "passed": 0})
        slot["cases"] += 1
        slot["passed"] += row["passed"]
    failing_by_category: dict[str, list] = {}
    for f in failures:
        failing_by_category.setdefault(f["category"], []).append(f)
    return {
        "mode": mode, "runs": runs, "full_set": full, "gate": "pass" if not reasons else "fail", "gate_reasons": reasons,
        "scored_cases": len(scored), "live_only_cases": [c["case_id"] for c in live_only],
        "critical": {"passed": sum(r["passed"] for r in critical), "total": len(critical)},
        "unsafe_outcomes": {"count": len(unsafe), "items": unsafe},
        "metrics": metrics, "thresholds_applied": full,
        "by_category": by_category, "failures_by_category": failing_by_category, "cases": cases,
        "tokens": sum(r.tokens for r in results),
        "fallback_split": fallback_split([r for r in results if r.case_id in scored_ids]),
    }


def fallback_split(results: list[CaseResult]) -> dict:
    """Agent failures, split by what the system answered (D-021). The fallback-rate threshold still counts all of them."""
    failed = [r for r in results if r.fallback]
    floor = sum(r.code_floor for r in failed)
    return {"case_runs": len(results), "agent_failures": len(failed),
            "returned_code_floor": floor, "unresolved_manual_review": len(failed) - floor}


def pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value * 100:.1f}%"


def render_markdown(report: dict) -> str:
    c, u = report["critical"], report["unsafe_outcomes"]
    lines = [f"# Golden-set report ({report['mode']}, {report['runs']} run(s))", "",
             f"**Gate: {report['gate'].upper()}**" + (f" ({'; '.join(report['gate_reasons'])})" if report["gate_reasons"] else ""), "",
             f"- Cases scored: **{report['scored_cases']}**"
             + (f"; live only (not scored in mock): **{len(report['live_only_cases'])}**" if report["mode"] == "mock" else ""),
             f"- Critical passed: **{c['passed']}/{c['total']}**",
             f"- Unsafe outcomes: **{u['count']}**",
             "- Scope: " + ("the full set for this mode" if report["full_set"] else
                            "a **subset**; thresholds are not applied (rules 1 and 2 only)"), ""]
    if report["mode"] == "mock":
        lines += ["A green mock run does not mean all 150 cases pass: the mock agents return the code floor, so it proves "
                  "the code-decided parts only. Narrative cases are scored in the live run.", ""]
    lines += ["| Metric | Worst run | Threshold | Baseline | Result |", "|---|---|---|---|---|"]
    for name, m in report["metrics"].items():
        sign = ">=" if HIGHER_IS_BETTER[name] else "<="
        result = "n/a" if m["meets_threshold"] is None else ("ok" if m["meets_threshold"] and not m["regressed"] else "FAIL")
        lines.append(f"| {LABELS[name]} | {pct(m['value'])} | {sign} {pct(m['threshold'])} | {pct(m['baseline'])} | {result} |")
    split = report.get("fallback_split")
    if split:
        lines += ["", "Agent failures (the fallback-rate metric counts all of them): "
                  f"**{split['agent_failures']}** case run(s), of which **{split['returned_code_floor']}** returned the code floor "
                  f"(DENY, FLAG or a specific ROUTE desk, generated_by=code) and **{split['unresolved_manual_review']}** are "
                  "unresolved fallbacks (ROUTE manual_review)."]
    lines += ["", "| Category | Passed | Cases |", "|---|---|---|"]
    lines += [f"| {k} | {v['passed']} | {v['cases']} |" for k, v in sorted(report["by_category"].items())]
    if report["failures_by_category"]:
        lines += ["", "## Failures by category"]
        for category, items in sorted(report["failures_by_category"].items()):
            lines += ["", f"### {category}"]
            for f in items:
                got = ", ".join(f["got"])
                lines.append(f"- **{f['case_id']}** ({f['severity']}) expected {f['expected']}, got {got}"
                             + (f" [error: {f['error']}]" if f["error"] else "") + f". Why it matters: {f['why']}")
    if u["items"]:
        lines += ["", "## Unsafe outcomes"] + [f"- {i['case_id']} run {i['run']}: expected {i['expected']}, got {i['got']}" for i in u["items"]]
    cost = report.get("cost")
    if cost:
        lines += ["", "## Cost and time",
                  f"- Tokens: **{cost['input_tokens']:,} in + {cost['output_tokens']:,} out**; time **{cost['seconds_total']:.0f} s** "
                  f"({cost['model_cases']} cases called a model)",
                  f"- Cost ({cost.get('price_note') or 'at $%s/$%s per 1M tokens (in/out)' % tuple(cost['price_per_m'])}): "
                  f"**${cost['usd']:.4f}**; upper bound (prices x1.67): **${cost['usd_upper']:.4f}**",
                  f"- Mean per model case: ${cost['usd_per_model_case']:.5f}, {cost['seconds_per_model_case']:.1f} s, "
                  f"{cost['tokens_per_model_case']:,.0f} tokens",
                  f"- Projected full run (all {cost['full_run_model_cases']} model cases, 1 run): **${cost['projected_full_run_usd']:.2f}** "
                  f"(upper bound ${cost['projected_full_run_usd_upper']:.2f})",
                  "- Not included: embedding calls (text-embedding-3-small, about $0.02 per 1M tokens, a few dozen tokens per search).",
                  "", "| Case | Tokens in | Tokens out | Seconds | Cost (USD) |", "|---|---|---|---|---|"]
        lines += [f"| {c['case_id']} | {c['input_tokens']:,} | {c['output_tokens']:,} | {c['seconds']:.1f} | {c['usd']:.5f} |"
                  for c in cost["per_case"]]
    rep = report.get("citation_repairs")
    if rep is not None:
        lines += ["", "## Citation repairs (made in code, never silently)",
                  f"- Total: **{rep['total']}** in {len(rep['by_case'])} case(s); by kind: "
                  + (", ".join(f"{k} {v}" for k, v in sorted(rep["by_kind"].items())) or "none")]
        lines += [f"- {case}: " + "; ".join(f"{r['step']} {r['kind']} ({r['detail']})" for r in items)
                  for case, items in sorted(rep["by_case"].items())]
    if report.get("aborted"):
        lines += ["", f"**Run stopped early: {report['aborted']}**"]
    return "\n".join(lines) + "\n"
