from __future__ import annotations

import json
import logging
import os
import unicodedata
from dataclasses import dataclass, field

from agents import RunContextWrapper, function_tool

from claim_agents.runstats import TokenCounter, note
from claim_agents.coverage_line import code_coverage_line
from contracts.coverage import CoverageCitation, CoverageOutput
from rag.search import search_clauses

logger = logging.getLogger(__name__)
PROMPT_VERSION = "coverage-3"  # bump when instructions or prompt layout change; part of the checkpoint hash


def resolve_model(model: str | None = None) -> str:
    return model or os.getenv("MODEL_LARGE", "gpt-4o")


@dataclass
class CoverageRunContext:
    claim_id: str
    retrieved_ids: list[str] = field(default_factory=list)
    retrieved: list[dict[str, object]] = field(default_factory=list)
    # async (claim_id, query) -> {"hits": [...]}; None means the in-process retriever (tests, no server)
    search: object = None


@function_tool
async def search_coverage_clauses(
    ctx: RunContextWrapper[CoverageRunContext],
    query: str,
) -> str:
    if ctx.context.search is not None:
        result = await ctx.context.search(ctx.context.claim_id, query)
    else:
        result = search_clauses(ctx.context.claim_id, query, k=6)
    hits = result["hits"]
    ctx.context.retrieved.extend(hits)
    for hit in hits:
        if hit["clause_id"] not in ctx.context.retrieved_ids:
            ctx.context.retrieved_ids.append(hit["clause_id"])
    return json.dumps(hits, ensure_ascii=False)


def normalize_quote(value: str) -> str:
    value = unicodedata.normalize("NFKC", value).lower()
    value = value.translate(str.maketrans({"“": '"', "”": '"', "‘": "'", "’": "'"}))
    return " ".join(value.split())


def query_for_claim(claim) -> str:
    if code_coverage_line(claim) == "comprehensive":
        return f"{claim.incident_type} comprehensive coverage"
    return f"{claim.incident_type} collision coverage"


def mock_coverage(dossier, search=None) -> CoverageOutput:
    """`search` is a sync (claim_id, query) -> {"hits": [...]}; default is the in-process retriever."""
    claim = dossier.claim
    context = CoverageRunContext(claim_id=str(claim.claim_id))
    query = query_for_claim(claim)
    result = search(str(claim.claim_id), query) if search else search_clauses(str(claim.claim_id), query, k=6)
    for hit in result["hits"]:
        context.retrieved.append(hit)
        if hit["clause_id"] not in context.retrieved_ids:
            context.retrieved_ids.append(hit["clause_id"])

    line = code_coverage_line(claim)
    if line == "comprehensive":
        matching = next(
            (hit for hit in context.retrieved if hit["clause_id"].startswith("CLS-CMP")),
            context.retrieved[0],
        )
    elif line == "collision":
        matching = next(
            (hit for hit in context.retrieved if hit["clause_id"].startswith("CLS-COL")),
            context.retrieved[0],
        )
    else:
        matching = context.retrieved[0]

    exclusions = []
    citations = [
        {
            "source": "clause",
            "ref": matching["clause_id"],
            "quote": matching["text"],
        }
    ]
    if "pothole" in f"{claim.incident_type} {claim.incident_description}".lower():
        period = next((hit for hit in context.retrieved if hit["clause_id"].startswith("CLS-PER")), None)
        if period:
            citations.append({
                "source": "clause",
                "ref": period["clause_id"],
                "quote": period["text"],
            })
            exclusions.append("Policy-period wording is relevant to the outside-term issue.")
    damage = claim.damage_description.lower()
    if "tire" in damage and any(part in damage for part in ("rim", "suspension", "control arm", "quarter", "door", "bumper")):
        exclusions.append(
            "Tire-only exclusion is considered but not applicable: damage also includes rim/control arm or suspension damage."
        )

    return CoverageOutput(
        claim_id=str(claim.claim_id),
        coverage_line=line,
        responding_clauses=tuple(c["ref"] for c in citations if c["source"] == "clause"),
        exclusions_considered=tuple(exclusions),
        reasoning=f"{claim.incident_type} is classified as {line} coverage from loss type and retrieved policy wording.",
        citations=tuple(citations),
    )


def validate_coverage_citations(output: CoverageOutput, context: CoverageRunContext) -> None:
    allowed = set(context.retrieved_ids)
    hits = {hit["clause_id"]: hit for hit in context.retrieved}
    for citation in output.citations:
        if citation.source == "clause":
            if citation.ref not in allowed or citation.ref not in hits:
                raise ValueError(f"Cited clause not retrieved: {citation.ref}")
            if citation.quote is not None:
                if normalize_quote(citation.quote) not in normalize_quote(str(hits[citation.ref]["text"])):
                    raise ValueError(
                        f"Citation quote not exact: {citation.ref}. The exact clause text is: {str(hits[citation.ref]['text'])[:400]!r}"
                    )


def build_coverage_agent(model: str | None = None):
    from agents import Agent, GuardrailFunctionOutput, output_guardrail

    @output_guardrail(name="coverage_citation_guardrail")
    async def citation_guardrail(ctx, agent, output):
        context = ctx.context
        if not isinstance(context, CoverageRunContext):
            return GuardrailFunctionOutput(output_info="missing coverage context", tripwire_triggered=True)
        try:
            validate_coverage_citations(output, context)
            return GuardrailFunctionOutput(output_info="ok", tripwire_triggered=False)
        except ValueError as exc:
            return GuardrailFunctionOutput(output_info=str(exc), tripwire_triggered=True)

    return Agent(
        name="Coverage",
        instructions=(
            "Classify the loss from its wording and search policy coverage and exclusion wording "
            "with search_coverage_clauses. Cite clause IDs with quotes copied character for character from the "
            "retrieved clause text. List every clause ID you cite as a coverage-granting or exclusion clause in "
            "responding_clauses; leave it empty only if no retrieved clause responds. Never decide policy "
            "purchase status, payout or outcome."
        ),
        output_type=CoverageOutput,
        model=resolve_model(model),
        tools=[search_coverage_clauses],
        output_guardrails=[citation_guardrail],
    )


async def run_coverage(dossier, model: str | None = None, stats: dict | None = None, search=None):
    from agents import OutputGuardrailTripwireTriggered, Runner

    context = CoverageRunContext(claim_id=str(dossier.claim.claim_id), search=search)
    agent = build_coverage_agent(model)
    prompt = (
        dossier.model_dump_json(indent=2, exclude={"document_texts"})
    )
    logger.info("coverage claim=%s attempt=1", context.claim_id)
    note(stats, 1)
    try:
        result = await Runner.run(agent, prompt, context=context, hooks=TokenCounter(stats))
    except OutputGuardrailTripwireTriggered as exc:
        reason = exc.guardrail_result.output.output_info
        logger.info("coverage claim=%s attempt=2 reason=%s", context.claim_id, reason)
        note(stats, 2)
        allowed = ", ".join(context.retrieved_ids) or "none"
        context = CoverageRunContext(claim_id=str(dossier.claim.claim_id), search=search)
        result = await Runner.run(
            agent,
            f"{prompt}\n\nYour previous answer was rejected: {reason}. "
            f"The clause IDs retrieved earlier were: {allowed}. "
            "Search again with search_coverage_clauses and cite only clause IDs it returns, "
            "with exact quotes.",
            context=context,
            hooks=TokenCounter(stats),
        )
    validate_coverage_citations(result.final_output, context)
    return result.final_output
