from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from claim_agents.coverage import mock_coverage, validate_coverage_citations
from contracts.coverage import CoverageOutput
from dossier.assembly import assemble_dossier
from dossier.fake_data_source import FakeClaimDataSource
from scripts.validate_fixtures import load
from contracts.claims_system import GetClaimHistoryResponse


ROOT = Path(__file__).resolve().parents[1]


def dossier(claim_id: str):
    policies, claims, documents = load(ROOT / "data" / "fixtures")
    claim = claims[claim_id]
    docs_by_claim = {
        key: tuple(document for document in documents if document.claim_id == key)
        for key in claims
    }
    source = FakeClaimDataSource(
        claims={str(key): value for key, value in claims.items()},
        histories={str(key): GetClaimHistoryResponse(claim_id=key, same_policy=tuple(), same_vin_other_policy=tuple()) for key in claims},
        policies={str(key): policies[str(value.policy_id)] for key, value in claims.items()},
        documents=docs_by_claim,
    )
    return assemble_dossier(source, claim_id, date(2024, 12, 31))


def retrieval(clause_id: str, text: str, edition: str = "2023-01"):
    hit = {
        "clause_id": clause_id,
        "edition": edition,
        "section": "Part D",
        "kind": "insuring_agreement",
        "title": "Coverage",
        "text": text,
        "score": 1.0,
        "coverage_lines": ["collision"],
    }
    return {"hits": (hit,), "retrieved_ids": (clause_id,)}


def test_mock_schema_and_no_outcome_fields():
    output = mock_coverage(dossier("CLM-2024-2822"), retrieval("CLS-COL-002", "Collision coverage text"))

    assert isinstance(output, CoverageOutput)
    assert not hasattr(output, "outcome")
    assert not hasattr(output, "payout")


@pytest.mark.parametrize("claim_id", ["CLM-2024-2019", "CLM-2024-2238", "CLM-2024-3114"])
def test_liability_only_physical_lines_do_not_apply(claim_id):
    output = mock_coverage(dossier(claim_id), retrieval("CLS-COL-002", "Collision coverage text"))

    assert output.findings[0].coverage_line == "none"
    assert output.findings[0].status == "does_not_apply"


def test_foreign_clause_citation_rejected():
    d = dossier("CLM-2024-2822")
    output = CoverageOutput(
        claim_id="CLM-2024-2822",
        findings=(
            {
                "coverage_line": "collision",
                "status": "applies",
                "finding": "test",
                "citations": (
                    {"source": "clause", "ref": "CLS-COL-002", "quote": "2022 collision text"},
                ),
            },
        ),
        retrieved_ids=("CLS-COL-002",),
    )
    foreign = retrieval("CLS-COL-001", "2022 collision text", "2022-01")

    with pytest.raises(ValueError):
        validate_coverage_citations(output, d, foreign)


def test_unknown_claim_claim_bound_search():
    from rag.search import search_clauses

    with pytest.raises(LookupError):
        search_clauses("CLM-2024-9999", "collision")
