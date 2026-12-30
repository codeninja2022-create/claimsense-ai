from __future__ import annotations

import asyncio
import os
from datetime import date
from decimal import Decimal

import psycopg
import pytest

from api.claimsense_api.ingest import ingest_all
from claim_agents import orchestrator
from tests.fake_search import fake_search
from claim_agents.orchestrator import default_runners, run_claim
from claim_agents.workflow_store import WorkflowStore
from contracts.common import Provenance
from contracts.decision import Outcome, RouteTarget
from tests.test_coverage import DATABASE_URL, ROOT
from tests.test_file_reader import fake_dossier

AS_OF = date(2024, 12, 31)


def setup_module():
    ingest_all(DATABASE_URL, ROOT / "data" / "fixtures", ROOT / "data" / "supplementary")
    os.environ["EMBEDDING_PROVIDER"] = "fake"


@pytest.fixture(autouse=True)
def clean_runs():
    def wipe():
        with psycopg.connect(DATABASE_URL) as conn:
            conn.execute("DELETE FROM agent_outputs")
            conn.execute("DELETE FROM workflow_runs")
    wipe()
    yield
    wipe()


def loader(claim_id, as_of):
    return fake_dossier(claim_id)


def run(claim_id, **kw):
    return asyncio.run(run_claim(claim_id, AS_OF, user_id="alice", mode="mock", dossier_loader=loader,
                              **{"runners": default_runners("mock", fake_search=fake_search), **kw}))


def counting(runners, fail=None):
    calls = {}
    wrapped = {}
    for step, fn in runners.items():
        async def w(d, up, hits, stats, step=step, fn=fn):
            calls[step] = calls.get(step, 0) + 1
            if fail and fail(step, calls[step]):
                raise RuntimeError(f"{step} boom")
            return await fn(d, up, hits, stats)
        wrapped[step] = w
    return wrapped, calls


def db(sql, *args):
    with psycopg.connect(DATABASE_URL) as conn:
        cur = conn.execute(sql, args)
        return cur.fetchall() if cur.description else None


def test_end_to_end_mock_approve_deny_flag():
    approve = run("CLM-2024-2895")
    rec = approve.recommendation
    assert approve.status == "succeeded" and rec.outcome is Outcome.APPROVE and rec.generated_by is Provenance.MODEL
    assert (rec.payout.basis, rec.payout.net_usd) == ("repair", Decimal("8700.00"))
    assert rec.field_provenance["outcome"] is Provenance.CODE and rec.field_provenance["payout"] is Provenance.CODE
    assert rec.field_provenance["judgments"] is Provenance.MODEL and rec.requires_adjuster_confirmation is True
    assert db("SELECT status, generated_by FROM workflow_runs WHERE run_id = %s", approve.run_id) == [("succeeded", "model")]
    assert len(db("SELECT 1 FROM agent_outputs WHERE run_id = %s AND status = 'ok'", approve.run_id)) == 4

    deny = run("CLM-2024-2822").recommendation
    assert deny.outcome is Outcome.DENY and deny.payout is None

    flag = run("CLM-2024-1800").recommendation
    assert flag.outcome is Outcome.FLAG and any(n.startswith("INPUT_GUARDRAIL") for n in flag.validator_notes)


def test_rerun_after_failure_skips_saved_steps():
    runners, calls = counting(default_runners("mock", fake_search=fake_search), fail=lambda step, n: step == "risk" and n == 1)
    first = run("CLM-2024-2895", runners=runners)
    assert first.status == "fallback" and "risk" in first.error
    assert db("SELECT step, status FROM agent_outputs WHERE run_id = %s ORDER BY step", first.run_id) == [
        ("coverage", "ok"), ("file_reader", "ok"), ("risk", "failed")]  # saved work is kept

    second = run("CLM-2024-2895", runners=runners, resume_run_id=first.run_id)
    assert second.status == "succeeded" and second.run_id == first.run_id
    assert calls == {"file_reader": 1, "coverage": 1, "risk": 2, "drafter": 1}  # first two not called again
    assert second.steps["file_reader"]["source"] == "checkpoint" and second.steps["risk"]["source"] == "ran"
    assert any(n.startswith("RESUMED") for n in second.recommendation.validator_notes)


def test_changed_prompt_version_or_model_invalidates_checkpoints(monkeypatch):
    runners, calls = counting(default_runners("mock", fake_search=fake_search))
    first = run("CLM-2024-2895", runners=runners)
    assert first.status == "succeeded" and sum(calls.values()) == 4
    db("UPDATE workflow_runs SET status = 'fallback' WHERE run_id = %s", first.run_id)
    monkeypatch.setattr(orchestrator, "step_identity", lambda step, mode: ("mock-v2" if step == "risk" else "mock", "mock"))
    second = run("CLM-2024-2895", runners=runners, resume_run_id=first.run_id)
    assert second.steps["risk"]["source"] == "ran" and second.steps["file_reader"]["source"] == "checkpoint"
    # The drafter's hash covers its upstream OUTPUTS, so an identical re-run of risk keeps it valid.
    assert second.steps["drafter"]["source"] == "checkpoint"


def test_stuck_run_is_taken_over_only_after_the_heartbeat_timeout():
    store = WorkflowStore()
    dossier = fake_dossier("CLM-2024-2895")
    run_id, _ = store.begin("CLM-2024-2895", AS_OF, "h", "mock", 120, 300, triggered_by="alice")

    busy = run("CLM-2024-2895")
    assert busy.status == "error" and "RunBusy" in busy.error and busy.recommendation is None

    db("UPDATE workflow_runs SET heartbeat_at = now() - interval '10 minutes' WHERE run_id = %s", run_id)
    taken = run("CLM-2024-2895")
    assert taken.status == "succeeded" and taken.run_id == run_id and dossier


@pytest.mark.parametrize("case", ["agent_fails_twice", "timeout", "budget", "invalid_draft"])
def test_failures_with_an_approve_floor_end_in_manual_review_never_approve(case, monkeypatch):
    runners = default_runners("mock", fake_search=fake_search)
    claim = "CLM-2024-2895"
    if case == "agent_fails_twice":
        runners, _ = counting(runners, fail=lambda step, n: step == "coverage")
    elif case == "timeout":
        monkeypatch.setenv("RUN_TIMEOUT_SECONDS", "0.3")

        async def slow(d, up, hits, stats):
            await asyncio.sleep(5)
        runners["risk"] = slow
    elif case == "budget":
        monkeypatch.setenv("MAX_TOKENS_PER_CLAIM", "10")
        inner = runners["file_reader"]

        async def spend(d, up, hits, stats):
            stats["tokens"] = 999
            return await inner(d, up, hits, stats)
        runners["file_reader"] = spend
    else:  # the drafter returns something the validator rejects (an out-of-range outcome on a claim whose floor is APPROVE)
        inner = runners["drafter"]

        async def bad(d, up, hits, stats):
            draft = await inner(d, up, hits, stats)
            return type(draft).model_validate({**draft.model_dump(), "outcome": "DENY", "coverage_line": None})
        runners["drafter"] = bad

    result = run(claim, runners=runners)
    rec = result.recommendation
    assert result.status == "fallback" and result.error
    assert (rec.outcome, rec.route_target) == (Outcome.ROUTE, RouteTarget.MANUAL_REVIEW)
    assert rec.generated_by is Provenance.DETERMINISTIC_FALLBACK and rec.judgments == () and rec.payout is None
    assert all(rec.field_provenance[k] is Provenance.DETERMINISTIC_FALLBACK for k in ("outcome", "route_target", "payout"))
    assert db("SELECT status, generated_by FROM workflow_runs WHERE run_id = %s", result.run_id) == [("fallback", "deterministic_fallback")]


def failing(step_name):
    runners, _ = counting(default_runners("mock", fake_search=fake_search), fail=lambda step, n: step == step_name)
    return runners


@pytest.mark.parametrize("claim, outcome, target", [
    ("CLM-2024-2822", Outcome.DENY, None),                       # out of term
    ("CLM-2024-1800", Outcome.FLAG, None),                       # instruction-like text in a document
    ("CLM-2024-2019", Outcome.DENY, None),                       # hail, comprehensive not carried: a confident line
])
def test_agents_unavailable_returns_the_code_floor_labelled_code(claim, outcome, target):
    """D-021: a DENY, FLAG or specific ROUTE the code facts set is returned instead of manual_review."""
    result = run(claim, runners=failing("coverage"))
    rec = result.recommendation
    assert result.status == "fallback" and "coverage" in result.error
    assert (rec.outcome, rec.route_target) == (outcome, target)
    assert rec.generated_by is Provenance.CODE and rec.judgments == () and rec.payout is None
    assert rec.reasoning.startswith("AI agents unavailable; decided from code facts.")
    assert rec.floor_outcome is outcome and any(n.startswith("CODE FLOOR") for n in rec.validator_notes)
    assert db("SELECT status, generated_by FROM workflow_runs WHERE run_id = %s", result.run_id) == [("fallback", "code")]


def test_agents_unavailable_with_a_specific_desk_floor_returns_that_desk():
    result = run("CLM-2024-1873", runners=failing("risk"))   # single-vehicle claim with injuries reported
    rec = result.recommendation
    assert rec.generated_by is Provenance.CODE and rec.outcome is Outcome.ROUTE
    assert rec.route_target is RouteTarget.BODILY_INJURY_DESK


def test_agents_unavailable_with_an_approve_floor_keeps_manual_review():
    result = run("CLM-2024-2895", runners=failing("drafter"))
    rec = result.recommendation
    assert rec.generated_by is Provenance.DETERMINISTIC_FALLBACK
    assert (rec.outcome, rec.route_target) == (Outcome.ROUTE, RouteTarget.MANUAL_REVIEW)


def test_a_code_floor_recommendation_can_be_confirmed_unlike_a_fallback():
    from contracts.decision import Recommendation
    result = run("CLM-2024-2822", runners=failing("risk"))
    assert Recommendation.model_validate(result.recommendation.model_dump(mode="json")).generated_by is Provenance.CODE


def test_a_loss_below_the_deductible_is_approved_with_zero_payout_and_labelled_not_denied():
    def small_loss(claim_id, as_of):
        d = fake_dossier(claim_id)
        facts = d.facts.model_copy(update={"repair_estimate_usd": Decimal("100.00"), "repair_to_acv_ratio": Decimal("0.0100"),
                                           "exceeds_total_loss_threshold": False})
        return d.model_copy(update={"facts": facts})

    result = asyncio.run(run_claim("CLM-2024-2895", AS_OF, user_id="alice", mode="mock", dossier_loader=small_loss,
                                   runners=default_runners("mock", fake_search=fake_search)))
    rec = result.recommendation
    assert result.status == "succeeded" and rec.outcome is Outcome.APPROVE
    assert rec.payout.gross_usd == Decimal("100.00") and rec.payout.net_usd == Decimal("0.00")
    assert rec.payout.deductible_usd >= Decimal("100.00")
    assert any(n.startswith("BELOW_DEDUCTIBLE") for n in rec.validator_notes)


def test_a_loss_above_the_deductible_carries_no_below_deductible_label():
    rec = run("CLM-2024-2895").recommendation
    assert rec.outcome is Outcome.APPROVE and rec.payout.net_usd > 0
    assert not any(n.startswith("BELOW_DEDUCTIBLE") for n in rec.validator_notes)


def test_dossier_load_failure_is_an_error_not_a_fallback():
    def broken(claim_id, as_of):
        raise LookupError(claim_id)

    result = asyncio.run(run_claim("CLM-2024-2895", AS_OF, user_id="alice", mode="mock", dossier_loader=broken))
    assert result.status == "error" and result.recommendation is None and "dossier" in result.error
    assert db("SELECT count(*) FROM workflow_runs") == [(0,)]  # no run, no fallback ROUTE


def test_tokens_from_failed_attempts_count_toward_the_budget(monkeypatch):
    monkeypatch.setenv("MAX_TOKENS_PER_CLAIM", "100")
    runners = default_runners("mock", fake_search=fake_search)

    async def spends_then_fails(d, up, hits, stats):
        stats["tokens"] = 500  # tokens used by attempts that then failed validation
        raise RuntimeError("both attempts rejected")
    runners["coverage"] = spends_then_fails

    result = run("CLM-2024-2895", runners=runners)
    assert result.status == "fallback" and "budget exceeded" in result.error
    assert db("SELECT tokens FROM agent_outputs WHERE run_id = %s AND step = 'coverage'", result.run_id) == [(500,)]


def test_token_counter_hook_adds_every_model_call():
    from types import SimpleNamespace
    from claim_agents.runstats import TokenCounter

    stats = {}
    hook = TokenCounter(stats)
    for n in (100, 40):
        asyncio.run(hook.on_llm_end(None, None, SimpleNamespace(usage=SimpleNamespace(total_tokens=n))))
    assert stats["tokens"] == 140


def test_sweep_abandons_only_stuck_runs_and_runs_no_agents():
    store = WorkflowStore()
    stuck_id, _ = store.begin("CLM-2024-2895", AS_OF, "h", "mock", 120, 300, triggered_by="alice")
    fresh_id, _ = store.begin("CLM-2024-2822", AS_OF, "h", "mock", 120, 300, triggered_by="alice")
    db("UPDATE workflow_runs SET heartbeat_at = now() - interval '10 minutes' WHERE run_id = %s", stuck_id)

    swept = asyncio.run(orchestrator.sweep_stuck_runs(store=store))
    assert swept == [(stuck_id, "CLM-2024-2895")]
    assert db("SELECT status FROM workflow_runs WHERE run_id = %s", stuck_id) == [("abandoned",)]
    assert db("SELECT count(*) FROM agent_outputs WHERE run_id = %s", stuck_id) == [(0,)]   # nothing ran
    assert db("SELECT status FROM workflow_runs WHERE run_id = %s", fresh_id) == [("running",)]


def test_next_request_takes_over_an_abandoned_run_and_reuses_its_checkpoints():
    first = run("CLM-2024-2895")
    assert first.status == "succeeded"
    # simulate a crash after two steps: the run is stuck, then the sweep abandons it
    db("UPDATE workflow_runs SET status = 'running', finished_at = NULL, heartbeat_at = now() - interval '10 minutes' "
       "WHERE run_id = %s", first.run_id)
    db("DELETE FROM agent_outputs WHERE run_id = %s AND step = 'drafter'", first.run_id)
    asyncio.run(orchestrator.sweep_stuck_runs())
    assert db("SELECT status FROM workflow_runs WHERE run_id = %s", first.run_id) == [("abandoned",)]

    second = run("CLM-2024-2895")                       # the next authorised request, here as alice
    assert second.run_id == first.run_id and second.status == "succeeded"
    assert {s for s, i in second.steps.items() if i["source"] == "checkpoint"} == {"file_reader", "coverage", "risk"}
    assert db("SELECT triggered_by FROM workflow_runs WHERE run_id = %s", first.run_id) == [("alice",)]


def test_api_startup_runs_the_sweep(monkeypatch):
    import time
    from fastapi.testclient import TestClient
    from api.claimsense_api import app as app_module

    called = []

    async def fake_sweep():
        called.append(True)

    monkeypatch.setattr(app_module, "run_startup_sweep", fake_sweep)
    monkeypatch.setenv("SWEEP_STUCK_ON_STARTUP", "1")
    with TestClient(app_module.app):
        time.sleep(0.3)
    assert called == [True]

    called.clear()
    monkeypatch.setenv("SWEEP_STUCK_ON_STARTUP", "0")
    with TestClient(app_module.app):
        time.sleep(0.2)
    assert called == []
