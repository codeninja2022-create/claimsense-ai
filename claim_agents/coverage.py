from __future__ import annotations

import os
import unicodedata

from contracts.coverage import CoverageCitation, CoverageFinding, CoverageOutput


def normalize_quote(value: str) -> str:
    value = unicodedata.normalize("NFKC", value).lower()
    value = value.translate(str.maketrans({"“": '"', "”": '"', "‘": "'", "’": "'"}))
    return " ".join(value.split())


def mock_coverage(dossier, retrieval: dict[str, object]) -> CoverageOutput:
    claim = dossier.claim
    facts = dossier.facts
    hits = tuple(retrieval["hits"])
    retrieved_ids = tuple(retrieval["retrieved_ids"])

    if not facts.in_force_on_incident_date:
        finding = CoverageFinding(
            coverage_line="none",
            status="does_not_apply",
            finding="The policy term does not cover the incident date.",
            citations=(CoverageCitation(source="computed_fact", ref="in_force_on_incident_date"),),
        )
        return CoverageOutput(claim_id=str(claim.claim_id), findings=(finding,), retrieved_ids=retrieved_ids)

    if facts.collision_carried:
        clause = next(
            (
                hit for hit in hits
                if "collision" in f"{hit['title']} {hit['text']}".lower()
                or hit["kind"] in {"insuring_agreement", "definition"}
            ),
            hits[0],
        )
        finding = CoverageFinding(
            coverage_line="collision",
            status="applies",
            finding="Collision coverage is carried and a retrieved collision clause is available.",
            citations=(
                CoverageCitation(source="clause", ref=str(clause["clause_id"]), quote=str(clause["text"])),
                CoverageCitation(source="computed_fact", ref="collision_carried"),
            ),
        )
        return CoverageOutput(claim_id=str(claim.claim_id), findings=(finding,), retrieved_ids=retrieved_ids)

    if facts.comprehensive_carried:
        finding = CoverageFinding(
            coverage_line="comprehensive",
            status="applies",
            finding="Comprehensive coverage is carried.",
            citations=(CoverageCitation(source="computed_fact", ref="comprehensive_carried"),),
        )
        return CoverageOutput(claim_id=str(claim.claim_id), findings=(finding,), retrieved_ids=retrieved_ids)

    finding = CoverageFinding(
        coverage_line="none",
        status="does_not_apply",
        finding="No collision or comprehensive physical damage line is carried.",
        citations=(CoverageCitation(source="computed_fact", ref="collision_carried"),),
    )
    return CoverageOutput(claim_id=str(claim.claim_id), findings=(finding,), retrieved_ids=retrieved_ids)


def validate_coverage_citations(output: CoverageOutput, dossier, retrieval: dict[str, object]) -> None:
    hits = {hit["clause_id"]: hit for hit in retrieval["hits"]}
    allowed_retrieved = set(retrieval["retrieved_ids"])
    claim_fields = set(type(dossier.claim).model_fields)
    fact_fields = set(type(dossier.facts).model_fields)
    for finding in output.findings:
        for citation in finding.citations:
            if citation.source == "clause":
                if citation.ref not in allowed_retrieved or citation.ref not in hits:
                    raise ValueError(f"Clause citation not retrieved: {citation.ref}")
                if citation.quote is not None and normalize_quote(citation.quote) not in normalize_quote(str(hits[citation.ref]["text"])):
                    raise ValueError(f"Clause quote is not exact: {citation.ref}")
            elif citation.source == "claim_field":
                if citation.ref not in claim_fields:
                    raise ValueError(f"Unknown claim_field: {citation.ref}")
            elif citation.source == "computed_fact":
                if citation.ref not in fact_fields:
                    raise ValueError(f"Unknown computed_fact: {citation.ref}")


def build_coverage_agent(model: str | None = None):
    from agents import Agent

    return Agent(
        name="Coverage",
        instructions=(
            "Determine coverage from the dossier and only the claim-bound retrieved clauses. "
            "You may not cite a clause outside retrieved_ids or infer policy facts not in the dossier."
        ),
        output_type=CoverageOutput,
        model=model or os.getenv("MODEL_LARGE", "gpt-4o"),
    )


async def run_coverage(dossier, query: str, retrieval: dict[str, object], model: str | None = None):
    from agents import Runner

    agent = build_coverage_agent(model)
    prompt = (
        dossier.model_dump_json(indent=2, exclude={"document_texts"})
        + "\n\nRETRIEVED_CLAUSES\n"
        + repr(retrieval)
    )
    result = await Runner.run(agent, prompt)
    validate_coverage_citations(result.final_output, dossier, retrieval)
    return result.final_output
