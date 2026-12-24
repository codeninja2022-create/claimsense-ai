from __future__ import annotations

from pathlib import Path

import pytest

from dossier.fake_data_source import FakeClaimDataSource
from scripts.validate_fixtures import load


ROOT = Path(__file__).resolve().parents[2]


def fixture_source():
    policies, claims, documents = load(ROOT / "data" / "fixtures")
    histories = {}
    for claim_id, claim in claims.items():
        from contracts.claims_system import GetClaimHistoryResponse
        histories[claim_id] = GetClaimHistoryResponse(
            claim_id=claim_id,
            same_policy=tuple(),
            same_vin_other_policy=tuple(),
        )
    docs_by_claim = {}
    for claim_id in claims:
        docs_by_claim[claim_id] = tuple(document for document in documents if document.claim_id == claim_id)
    policies_by_claim = {
        claim_id: policies[str(claim.policy_id)]
        for claim_id, claim in claims.items()
    }
    return FakeClaimDataSource(
        claims={str(claim_id): claim for claim_id, claim in claims.items()},
        histories=histories,
        policies=policies_by_claim,
        documents=docs_by_claim,
    )


def test_fake_source_2822_claim_policy_and_documents():
    source = fixture_source()

    claim = source.get_claim("CLM-2024-2822")
    policy = source.get_policy_for_claim("CLM-2024-2822").policy
    documents = source.list_documents("CLM-2024-2822").documents

    assert str(claim.policy_id) == "POL-TXA-89582"
    assert str(policy.policy_id) == "POL-TXA-89582"
    assert policy.policy_start.isoformat() == "2023-01-28"
    assert policy.policy_end.isoformat() == "2024-01-28"
    assert len(documents) == 2


def test_fake_source_rejects_unknown_claim_and_cross_claim_document():
    source = fixture_source()

    with pytest.raises(LookupError):
        source.get_claim("CLM-2024-9999")
    with pytest.raises(LookupError):
        source.get_document_text("CLM-2024-2822", "DOC-00001")
