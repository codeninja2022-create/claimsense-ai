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

    assert dossier.in_force_on_incident_date is False
    assert dossier.days_outside_term == 3
    assert dossier.stored_status_disagrees is True
    assert len(dossier.documents_missing) >= 1
