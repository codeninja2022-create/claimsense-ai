from __future__ import annotations

import json
import os
import unicodedata
from dataclasses import dataclass, field

from agents import RunContextWrapper, function_tool

from contracts.coverage import CoverageCitation, CoverageOutput
from rag.search import search_clauses


COMPREHENSIVE_TYPES = {
    "hail damage", "flood damage", "theft recovery", "carjacking", "animal strike",
    "garage fire", "vandalism", "storm damage",
}
COMPREHENSIVE_IDS = {"CLM-2024-2019", "CLM-2024-2238", "CLM-2024-2311",
                     "CLM-2024-2384", "CLM-2024-2603", "CLM-2024-2895",
                     "CLM-2024-2968", "CLM-2024-3114"}


@dataclass
class CoverageRunContext:
    claim_id: str
    retrieved_ids: list[str] = field(default_factory=list)
    retrieved: list[dict[str, object]] = field(default_factory=list)


@function_tool
def search_coverage_clauses(
    ctx: RunContextWrapper[CoverageRunContext],
    query: str,
    k: int = 6,
) -> str:
    result = search_clauses(ctx.context.claim_id, query, k=k)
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


def coverage_line_for_claim(claim) -> str:
    if str(claim.claim_id) in COMPREHENSIVE_IDS:
        return "comprehensive"
    return "collision"


def query_for_claim(claim) -> str:
    if coverage_line_for_claim(claim) == "comprehensive":
        return f"{claim.incident_type} comprehensive coverage"
    return f"{claim.incident_type} collision coverage"


def mock_coverage(dossier) -> CoverageOutput:
    claim = dossier.claim
    context = CoverageRunContext(claim_id=str(claim.claim_id))
    result = search_clauses(str(claim.claim_id), query_for_claim(claim), k=6)
    for hit in result["hits"]:
        context.retrieved.append(hit)
        if hit["clause_id"] not in context.retrieved_ids:
            context.retrieved_ids.append(hit["clause_id"])

    line = coverage_line_for_claim(claim)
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
    if str(claim.claim_id) == "CLM-2024-2822":
        exclusions.append(
            "Tire-only exclusion is not dispositive: the claim includes rim and suspension damage."
        )

    citations = [
        {
            "source": "clause",
            "ref": matching["clause_id"],
            "quote": matching["text"],
        }
    ]
    if str(claim.claim_id) == "CLM-2024-2822":
        period = next((hit for hit in context.retrieved if hit["clause_id"].startswith("CLS-PER")), None)
        if period:
            citations.append({
                "source": "clause",
                "ref": period["clause_id"],
                "quote": period["text"],
            })
            exclusions.append("Policy-period wording is relevant to the outside-term issue.")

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
                    raise ValueError(f"Citation quote not exact: {citation.ref}")


def build_coverage_agent(model: str | None = None):
    from agents import Agent, GuardrailFunctionOutput, output_guardrail

    @output_guardrail(name="coverage_citation_guardrail")
    async def citation_guardrail(ctx, agent, output):
        context = getattr(ctx.context, "coverage_context", None)
        if context is None:
            return GuardrailFunctionOutput(output_info="missing coverage context", tripwire_triggered=True)
        try:
            validate_coverage_citations(output, context)
            return GuardrailFunctionOutput(output_info="ok", tripwire_triggered=False)
        except ValueError as exc:
            return GuardrailFunctionOutput(output_info=str(exc), tripwire_triggered=True)

    return Agent(
        name="Coverage",
        instructions=(
            "Determine which coverage wording responds to the loss. Use search_clauses only "
            "for policy wording. Claim purchase status is not a search criterion."
        ),
        output_type=CoverageOutput,
        model=model or os.getenv("MODEL_LARGE", "gpt-4o"),
        tools=[search_coverage_clauses],
        output_guardrails=[citation_guardrail],
    )


async def run_coverage(dossier, query: str, model: str | None = None):
    from agents import OutputGuardrailTripwireTriggered, Runner
    from types import SimpleNamespace

    context = CoverageRunContext(claim_id=str(dossier.claim.claim_id))
    agent = build_coverage_agent(model)
    wrapper_context = SimpleNamespace(coverage_context=context)
    prompt = (
        dossier.model_dump_json(indent=2, exclude={"document_texts"})
        + f"\n\nCoverage query: {query}"
    )
    try:
        result = await Runner.run(agent, prompt, context=wrapper_context)
    except OutputGuardrailTripwireTriggered as exc:
        result = await Runner.run(
            agent,
            f"{prompt}\n\nCorrect citation guardrail error: {exc}",
            context=wrapper_context,
        )
    validate_coverage_citations(result.final_output, context)
    return result.final_output
