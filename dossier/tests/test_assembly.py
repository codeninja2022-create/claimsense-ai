from __future__ import annotations

from datetime import date
from pathlib import Path

from dossier.assembly import assemble_dossier
from dossier.fake_data_source import FakeClaimDataSource
from scripts.validate_fixtures import load
from contracts.claims_system import GetClaimHistoryResponse


ROOT = Path(__file.resolve().parents[2]) if False else Path(__file__).resolve().parents[2]


def test_2822_dossier_assembly():
    policies, claims, documents = load(ROOT / "data" / "fixtures")
    claim = claims["CLM-2024-2822"]
    policy = policies[str(claim.policy_id)]
    docs_by_claim = {
        claim_id: tuple(document for document in documents if document.claim_id == claim_id)
        for claim_id in claims
    }
    source = FakeClaimDataSource(
        claims={str(key): value for key, value in claims.items()},
        histories={
            str(key): GetClaimHistoryResponse(claim_id=key, same_policy=tuple(), same_vin_other_policy=tuple())
            for key in claims
        },
        policies={str(key): policy for key in claims},
        documents=docs_by_claim,
    )
    dossier = assemble_dossier(source, "CLM-2024-2822", date(2024, 12, 31))

    assert dossier.facts.in_force_on_incident_date is False
    assert dossier.facts.days_outside_term == 3
    assert dossier.facts.stored_status_disagrees is True
    assert len(dossier.facts.documents_missing) >= 1
    assert len(dossier.document_texts) == 2


def test_3041_history_siblings_without_sibling_get_claim():
    policies, claims, documents = load(ROOT / "data" / "fixtures")
    claim = claims["CLM-2024-3041"]
    policy = policies[str(claim.policy_id)]
    docs_by_claim = {
        claim_id: tuple(document for document in documents if document.claim_id == claim_id)
        for claim_id in claims
    }
    history = GetClaimHistoryResponse(
        claim_id=claim.claim_id,
        same_policy=(
            {
                "claim_id": "CLM-2024-1946",
                "incident_date": __import__("datetime").date(2024, 2, 20),
                "incident_type": "T-bone collision",
                "repair_estimate_usd": claims["CLM-2024-1946"].repair_estimate_usd,
                "outcome": claims["CLM-2024-1946"].claim_status,
            },
        ),
        same_vin_other_policy=tuple(),
    )
    # Convert dicts to the contract type because strict Pydantic does not accept dict here.
    from contracts.records import ClaimHistoryItem
    history = GetClaimHistoryResponse(
        claim_id=claim.claim_id,
        same_policy=tuple(ClaimHistoryItem(**item) if isinstance(item, dict) else item for item in history.same_policy),
        same_vin_other_policy=tuple(),
    )

    class RefusesSiblingClaim(FakeClaimDataSource):
        def get_claim(self, claim_id):
            if claim_id == "CLM-2024-1946":
                raise AssertionError("sibling get_claim must not be called")
            return super().get_claim(claim_id)

    source = RefusesSiblingClaim(
        claims={str(key): value for key, value in claims.items()},
        histories={str(key): (history if key == "CLM-2024-3041" else GetClaimHistoryResponse(claim_id=key, same_policy=tuple(), same_vin_other_policy=tuple())) for key in claims},
        policies={str(key): policies[str(value.policy_id)] for key, value in claims.items()},
        documents=docs_by_claim,
    )
    dossier = assemble_dossier(source, "CLM-2024-3041", date(2024, 12, 31))

    assert any("sibling CLM-2024-1946" in item for item in dossier.facts.structured_contradictions)
