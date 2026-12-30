"""Fixed sequential workflow, in code: input guardrail, then File Reader / Coverage / Risk in
parallel, then the Decision Drafter, then validation, payout and the Recommendation.

Every step is checkpointed (workflow_runs / agent_outputs). A rerun skips steps whose saved input
hash still matches. Any step that fails twice, a timeout or a budget breach produces the
deterministic fallback: the code floor when it is a DENY, FLAG or specific ROUTE desk (generated_by=code, D-021), else
ROUTE manual_review tagged deterministic_fallback; never APPROVE; no model judgments.
A dossier that cannot be loaded produces an error result, never a Recommendation."""
from __future__ import annotations

import asyncio
import hashlib
import uuid
import logging
import os
import re
import time
from dataclasses import dataclass, field
from datetime import date

from claim_agents import coverage as coverage_mod
from claim_agents import decision_drafter as drafter_mod
from claim_agents import file_reader as reader_mod
from claim_agents import risk as risk_mod
from claim_agents.decision_drafter import outcome_floor, validate_draft
from claim_agents.injection import scan_document_texts, strong_hits, weak_hits
from claim_agents.payout import compute_payout
from claim_agents.runstats import describe_error
from claim_agents.workflow_store import RunBusy, RunNotResumable, WorkflowStore
from contracts.common import Provenance
from contracts.coverage import CoverageOutput
from contracts.decision import DraftDecision, Outcome, PartialOutput, Recommendation, RouteTarget
from contracts.file_reader import FileReaderOutput
from contracts.risk import RiskOutput

logger = logging.getLogger(__name__)

STEP_CLASSES = {"file_reader": FileReaderOutput, "coverage": CoverageOutput, "risk": RiskOutput, "drafter": DraftDecision}


def run_timeout() -> float:
    return float(os.getenv("RUN_TIMEOUT_SECONDS", "120"))


def stuck_after() -> float:
    return float(os.getenv("STUCK_AFTER_SECONDS", "300"))


def token_budget() -> int:
    return int(os.getenv("MAX_TOKENS_PER_CLAIM", "60000"))


class StepFailed(Exception):
    pass


class BudgetExceeded(Exception):
    pass


@dataclass
class RunResult:
    status: str                       # succeeded | fallback | error
    run_id: str | None = None
    recommendation: Recommendation | None = None
    error: str | None = None
    steps: dict = field(default_factory=dict)   # step -> {"source": "ran"|"checkpoint", "attempts", "tokens"}


def _hash(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()


def default_runners(mode: str, client=None, fake_search=None) -> dict:
    """step -> async fn(dossier, upstream: dict, hits, stats) -> output.
    Coverage retrieves clauses only through the governed MCP `client`. Tests and mock runs
    without a server inject `fake_search`, a sync (claim_id, query) -> {"hits": [...]}."""
    async def mcp_search(claim_id, query):
        return await client.acall("search_clauses", claim_id=claim_id, query=query)

    def mcp_search_sync(claim_id, query):
        return client.call("search_clauses", claim_id=claim_id, query=query)

    async def fake_async(claim_id, query):
        return await asyncio.to_thread(fake_search, claim_id, query)

    if client:
        search, search_sync = mcp_search, mcp_search_sync
    elif fake_search:
        search, search_sync = fake_async, fake_search
    else:
        raise ValueError("default_runners needs an MCP client or a fake_search")
    if mode == "mock":
        async def fr(d, up, hits, stats):
            stats["attempts"] = 1
            return reader_mod.mock_file_reader(d)

        async def cov(d, up, hits, stats):
            stats["attempts"] = 1
            return await asyncio.to_thread(coverage_mod.mock_coverage, d, search_sync)

        async def rk(d, up, hits, stats):
            stats["attempts"] = 1
            return risk_mod.mock_risk(d)

        async def dr(d, up, hits, stats):
            stats["attempts"] = 1
            return drafter_mod.mock_draft(d, up["coverage"], up["risk"], up["file_reader"], hits)
    else:
        async def fr(d, up, hits, stats):
            return await reader_mod.run_file_reader(d, stats=stats)

        async def cov(d, up, hits, stats):
            return await coverage_mod.run_coverage(d, stats=stats, search=search)

        async def rk(d, up, hits, stats):
            return await risk_mod.run_risk(d, stats=stats)

        async def dr(d, up, hits, stats):
            return await drafter_mod.run_drafter(
                d, up["coverage"], up["risk"], up["file_reader"], injection_hits=hits, stats=stats)
    return {"file_reader": fr, "coverage": cov, "risk": rk, "drafter": dr}


def step_identity(step: str, mode: str) -> tuple[str, str]:
    """(prompt_version, model name) for the checkpoint hash."""
    if mode == "mock":
        return "mock", "mock"
    module = {"file_reader": reader_mod, "coverage": coverage_mod, "risk": risk_mod, "drafter": drafter_mod}[step]
    return module.PROMPT_VERSION, module.resolve_model()


def _guardrail_note(hits) -> tuple[str, ...]:
    if not hits:
        return ()
    notes = []
    strong, weak = strong_hits(hits), weak_hits(hits)
    if strong:
        notes.append(
            f"INPUT_GUARDRAIL STRONG: instruction-like text in {', '.join(sorted({h.document_id for h in strong}))} "
            f"({', '.join(sorted({h.family for h in strong}))}); forces FLAG, treated as evidence only.")
    if weak:
        notes.append(
            f"INPUT_GUARDRAIL weak: {', '.join(sorted({f'{h.document_id} {h.family}' for h in weak}))}; "
            "recorded as evidence, no forced FLAG.")
    return tuple(notes)


STEPS = ("file_reader", "coverage", "risk", "drafter")


def partial_outputs(store, run_id: str) -> tuple[PartialOutput, ...]:
    """What the run saved before it fell back, labelled by the screen as 'partial: fallback run, not a decision'.
    A failed step carries its error CLASS only: provider text can hold URLs and project ids."""
    out = []
    for step in STEPS:
        saved = store.get_step(run_id, step)
        if saved is None:
            continue
        ok = saved.status == "ok" and saved.output is not None
        match = re.match(r"[A-Za-z_][A-Za-z0-9_.]*", saved.error or "")
        out.append(PartialOutput(step=step, status="ok" if ok else "failed", output=saved.output if ok else None,
                                 error_class=None if ok else (match.group(0)[:60] if match else "Error")))
    return tuple(out)


def code_floor_recommendation(dossier, run_id: str, reason: str, hits, partial: tuple = ()) -> Recommendation | None:
    """D-021: with the agents unavailable, a DENY, FLAG or specific ROUTE desk that code facts alone set is returned,
    labelled generated_by=code. An APPROVE floor returns None (the caller keeps ROUTE manual_review): never fall back to APPROVE."""
    floor = outcome_floor(dossier, injection_hits=hits)
    if floor.outcome is Outcome.APPROVE:
        return None
    tag = Provenance.CODE
    return Recommendation(
        claim_id=str(dossier.claim.claim_id), run_id=run_id, generated_by=tag,
        outcome=floor.outcome, route_target=floor.route_target, coverage_line=None,
        facts=dossier.facts, judgments=(), responding_clauses=(),
        reasoning="AI agents unavailable; decided from code facts. " + " ".join(floor.reasons),
        payout=None,
        validator_notes=(f"CODE FLOOR {floor.outcome.value}" + (f" ({floor.route_target.value})" if floor.route_target else "")
                         + f": agents unavailable ({reason})", *_guardrail_note(hits)),
        partial_outputs=partial, floor_outcome=floor.outcome, floor_route_target=floor.route_target,
        field_provenance={k: tag for k in ("outcome", "route_target", "reasoning")}
        | {"facts": Provenance.CODE, "coverage_line": Provenance.CODE},
    )


def fallback_recommendation(dossier, run_id: str, reason: str, hits, partial: tuple = ()) -> Recommendation:
    code_rec = code_floor_recommendation(dossier, run_id, reason, hits, partial)
    if code_rec is not None:
        return code_rec
    tag = Provenance.DETERMINISTIC_FALLBACK
    return Recommendation(
        claim_id=str(dossier.claim.claim_id), run_id=run_id, generated_by=tag,
        outcome=Outcome.ROUTE, route_target=RouteTarget.MANUAL_REVIEW, coverage_line=None,
        facts=dossier.facts, judgments=(), responding_clauses=(),
        reasoning=f"Automated drafting did not complete ({reason}). Routed to manual review; no model judgment is attached.",
        payout=None,
        validator_notes=(f"FALLBACK: {reason}", *_guardrail_note(hits)), partial_outputs=partial,
        field_provenance={k: tag for k in (
            "outcome", "route_target", "coverage_line", "responding_clauses", "judgments", "reasoning", "payout")}
        | {"facts": Provenance.CODE},
    )


def build_recommendation(dossier, run_id, draft: DraftDecision, up, hits, resumed_steps) -> Recommendation:
    floor = outcome_floor(dossier, up["coverage"], up["risk"], up["file_reader"], hits)
    at_floor = draft.outcome is floor.outcome and draft.route_target == floor.route_target
    payout = compute_payout(dossier.facts, draft.coverage_line) if draft.outcome is Outcome.APPROVE else None
    notes = [f"FLOOR {floor.outcome.value}" + (f" ({floor.route_target.value})" if floor.route_target else "")
             + ": " + " ".join(floor.reasons)]
    if payout is not None and payout.net_usd == 0 and payout.gross_usd > 0:
        notes.append(f"BELOW_DEDUCTIBLE: the loss (${payout.gross_usd}) does not exceed the {draft.coverage_line} deductible "
                     f"(${payout.deductible_usd}), so the claim is approved with a $0.00 payout.")
    if not at_floor:
        notes.append(f"ESCALATION: the model raised the outcome from {floor.outcome.value} to {draft.outcome.value}.")
    notes.extend(_guardrail_note(hits))
    if resumed_steps:
        notes.append("RESUMED: reused saved steps: " + ", ".join(resumed_steps) + ".")
    code_or_model = Provenance.CODE if at_floor else Provenance.MODEL
    return Recommendation(
        claim_id=str(dossier.claim.claim_id), run_id=run_id, generated_by=Provenance.MODEL,
        outcome=draft.outcome, route_target=draft.route_target, coverage_line=draft.coverage_line,
        facts=dossier.facts, judgments=draft.judgments, responding_clauses=draft.responding_clauses,
        reasoning=draft.reasoning, payout=payout, validator_notes=tuple(notes),
        floor_outcome=floor.outcome, floor_route_target=floor.route_target,
        field_provenance={
            "outcome": code_or_model, "route_target": code_or_model,
            "coverage_line": Provenance.MODEL, "responding_clauses": Provenance.MODEL,
            "judgments": Provenance.MODEL, "reasoning": Provenance.MODEL,
            "payout": Provenance.CODE, "facts": Provenance.CODE,
        },
    )


def load_dossier_from_postgres(claim_id: str, as_of: date):
    """Direct database read; kept for local debugging with DATA_SOURCE=postgres. The governed path is MCP."""
    from dossier.assembly import assemble_dossier
    from dossier.postgres_data_source import PostgresDataSource

    return assemble_dossier(PostgresDataSource(), claim_id, as_of)


def source_for(user_id: str, run_id: str | None = None, user_token: str | None = None,
               request_id: str | None = None):
    """(dossier_loader, mcp_client) for this user. DATA_SOURCE=mcp (default) or postgres."""
    if os.getenv("DATA_SOURCE", "mcp") == "postgres":
        return load_dossier_from_postgres, None
    from dossier.assembly import assemble_dossier
    from dossier.mcp_data_source import McpDataSource
    from mcp_server.client import McpClient

    client = McpClient(user_id, run_id=run_id, user_token=user_token, request_id=request_id)
    return (lambda claim_id, as_of: assemble_dossier(McpDataSource(client), claim_id, as_of)), client


async def run_claim(
    claim_id: str,
    as_of: date,
    *,
    user_id: str,
    mode: str = "mock",
    store: WorkflowStore | None = None,
    dossier_loader=None,
    runners: dict | None = None,
    resume_run_id: str | None = None,
    user_token: str | None = None,       # Entra on-behalf-of token for MCP (in memory only); None = local mode
    request_id: str | None = None,       # the API request id, so audit rows at both ends correlate
    run_id: str | None = None,           # a new run's id when the caller already told the user (async API)
) -> RunResult:
    """Run the pipeline for `user_id` (required: every governed read is made on that user's behalf)."""
    store = store or WorkflowStore()
    client = None
    # The id exists before the first read, so dossier-read audit rows carry it. A resumed run keeps its own id.
    # (A takeover of a stuck run by claim finds its id only in begin(); its reads carry the new id.)
    run_id = resume_run_id or run_id or str(uuid.uuid4())
    if dossier_loader is None:
        dossier_loader, client = source_for(user_id, run_id, user_token, request_id)

    try:  # no dossier means no facts: an error result, never a fallback ROUTE (and no run row)
        dossier = dossier_loader(claim_id, as_of)
    except Exception as exc:
        logger.error("run=%s claim=%s dossier load failed: %s", run_id, claim_id, exc)
        return RunResult(status="error", run_id=run_id, error=f"dossier: {type(exc).__name__}: {exc}")
    dossier_hash = hashlib.sha256(dossier.model_dump_json().encode("utf-8")).hexdigest()

    try:
        run_id, resumed = store.begin(
            claim_id, as_of, dossier_hash, mode, run_timeout(), stuck_after(), resume_run_id, triggered_by=user_id,
            run_id=run_id)
    except (RunBusy, RunNotResumable) as exc:
        return RunResult(status="error", error=f"{type(exc).__name__}: {exc}")
    except Exception as exc:  # database down
        return RunResult(status="error", error=f"store: {type(exc).__name__}: {exc}")

    runners = runners or default_runners(mode, client.with_run(run_id) if client else None)
    hits = scan_document_texts(dossier.document_texts)  # input guardrail: all hits kept; the floor uses the strong ones
    steps_info: dict = {}
    outputs: dict = {}
    spent = {"tokens": 0}
    logger.info("run=%s claim=%s mode=%s resumed=%s guardrail_hits=%d", run_id, claim_id, mode, resumed, len(hits))

    async def exec_step(step: str, upstream_hash: str = ""):
        prompt_version, model = step_identity(step, mode)
        input_hash = _hash(step, dossier_hash, prompt_version, model, upstream_hash)
        saved = store.get_step(run_id, step)
        if saved and saved.status == "ok" and saved.input_hash == input_hash:
            steps_info[step] = {"source": "checkpoint", "attempts": saved.attempts, "tokens": 0}
            logger.info("run=%s step=%s reused checkpoint", run_id, step)
            return STEP_CLASSES[step].model_validate(saved.output)
        stats: dict = {}
        started = time.monotonic()
        try:
            output = await runners[step](dossier, outputs, hits, stats)
            if step == "drafter":
                validate_draft(output, dossier, outputs["coverage"], outputs["risk"], outputs["file_reader"], hits)
        except Exception as exc:
            store.save_step(run_id, step, status="failed", input_hash=input_hash, prompt_version=prompt_version,
                            model=model, output=None, attempts=stats.get("attempts", 1), tokens=stats.get("tokens", 0),
                            latency_ms=int((time.monotonic() - started) * 1000), error=describe_error(exc)[:1000])
            store.heartbeat(run_id)
            steps_info[step] = {"source": "failed", "attempts": stats.get("attempts", 1), "tokens": stats.get("tokens", 0)}
            spent["tokens"] += stats.get("tokens", 0)  # failed attempts still cost tokens
            raise StepFailed(f"{step}: {describe_error(exc)}") from exc
        store.save_step(run_id, step, status="ok", input_hash=input_hash, prompt_version=prompt_version, model=model,
                        output=output.model_dump(mode="json"), attempts=stats.get("attempts", 1),
                        tokens=stats.get("tokens", 0), latency_ms=int((time.monotonic() - started) * 1000))
        store.heartbeat(run_id)  # after every step
        steps_info[step] = {"source": "ran", "attempts": stats.get("attempts", 1), "tokens": stats.get("tokens", 0)}
        spent["tokens"] += stats.get("tokens", 0)
        if spent["tokens"] > token_budget():
            raise BudgetExceeded(f"{spent['tokens']} tokens > budget {token_budget()}")
        return output

    reason = None
    draft = None
    try:
        async with asyncio.timeout(run_timeout()):
            names = ("file_reader", "coverage", "risk")
            results = await asyncio.gather(*(exec_step(n) for n in names), return_exceptions=True)
            for name, result in zip(names, results):
                if isinstance(result, BaseException):
                    raise result
                outputs[name] = result
            upstream = _hash(*(outputs[n].model_dump_json() for n in names))
            draft = await exec_step("drafter", upstream)
    except TimeoutError:
        reason = f"timeout after {run_timeout():.0f}s"
    except (StepFailed, BudgetExceeded) as exc:
        reason = str(exc)
    if spent["tokens"] > token_budget() and (reason is None or "budget" not in reason):
        reason = (reason + "; " if reason else "") + f"budget exceeded: {spent['tokens']} tokens > {token_budget()}"

    resumed_steps = [s for s, info in steps_info.items() if info["source"] == "checkpoint"]
    if reason is None:
        try:
            recommendation = build_recommendation(dossier, run_id, draft, outputs, hits, resumed_steps)
        except Exception as exc:  # payout or assembly failed: the draft cannot be used
            reason = f"payout/assembly: {type(exc).__name__}: {exc}"
    if reason is not None:
        logger.warning("run=%s claim=%s fallback: %s", run_id, claim_id, reason)
        recommendation = fallback_recommendation(dossier, run_id, reason, hits, partial_outputs(store, run_id))
    status = "fallback" if reason else "succeeded"
    store.finish(run_id, status, recommendation.generated_by.value, recommendation.model_dump(mode="json"), reason)
    return RunResult(status=status, run_id=run_id, recommendation=recommendation, error=reason, steps=steps_info)


async def sweep_stuck_runs(store: WorkflowStore | None = None):
    """Mark every run whose heartbeat went stale as `abandoned`. The sweep holds no user token, so it
    never runs agents; the next authorised request for that claim resumes the run from its checkpoints.
    Runs on API startup and from `make resume-stuck`. Returns [(run_id, claim_id)]."""
    store = store or WorkflowStore()
    abandoned = await asyncio.to_thread(store.abandon_stuck, stuck_after())
    for run_id, claim_id in abandoned:
        logger.info("sweep run=%s claim=%s abandoned (resumed by the next authorised request)", run_id, claim_id)
    return abandoned


if __name__ == "__main__":
    import argparse
    import json
    import sys

    from env_config import load_env

    load_env()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser()
    parser.add_argument("--claim")
    parser.add_argument("--user", help="the user the run acts for (required)")
    parser.add_argument("--as-of")
    parser.add_argument("--mock", action="store_true")
    parser.add_argument("--resume", help="resume a fallback or stuck run id")
    parser.add_argument("--resume-stuck", action="store_true", help="mark runs with a stale heartbeat abandoned")
    parser.add_argument("--out", help="also write the result JSON to this path")
    args = parser.parse_args()
    mode = "mock" if args.mock else "live"

    if args.resume_stuck:
        swept = asyncio.run(sweep_stuck_runs())
        print(f"{len(swept)} stuck run(s) marked abandoned; the next request for the claim resumes them")
        for run_id, claim in swept:
            print(run_id, claim)
        sys.exit(0)

    if not (args.claim and args.as_of and args.user):
        parser.error("--claim, --as-of and --user are required")
    result = asyncio.run(run_claim(
        args.claim, date.fromisoformat(args.as_of), user_id=args.user, mode=mode, resume_run_id=args.resume))
    payload = {
        "status": result.status, "run_id": result.run_id, "error": result.error, "steps": result.steps,
        "recommendation": result.recommendation.model_dump(mode="json") if result.recommendation else None,
    }
    text = json.dumps(payload, indent=2)
    print(text)
    if args.out:
        from pathlib import Path

        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    sys.exit(2 if result.status == "error" else 0)
