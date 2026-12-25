from __future__ import annotations

from datetime import date
from pathlib import Path

from contracts.claims_system import GetClaimHistoryResponse
from contracts.records import ClaimHistoryItem
from dossier.facts import computed_facts
from scripts.validate_fixtures import load


ROOT = Path(__file__).resolve().parents[2]


def fixture_inputs():
    policies, claims, documents = load(ROOT / "data" / "fixtures")
    by_claim = {}
    for claim_id in claims:
        by_claim[claim_id] = tuple(document for document in documents if document.claim_id == claim_id)
    return policies, claims, by_claim


def facts(claim_id: str):
    policies, claims, documents = fixture_inputs()
    claim = claims[claim_id]
    policy = policies[str(claim.policy_id)]
    same_policy = []
    same_vin = []
    for sibling in claims.values():
        if sibling.claim_id == claim.claim_id:
            continue
        if abs((sibling.incident_date - claim.incident_date).days) > 365:
            continue
        if sibling.policy_id == claim.policy_id:
            same_policy.append(ClaimHistoryItem(
                claim_id=sibling.claim_id,
                incident_date=sibling.incident_date,
                incident_type=sibling.incident_type,
                damage_summary=sibling.damage_description[:200],
                repair_estimate_usd=sibling.repair_estimate_usd,
            ))
        elif sibling.vehicle_vin == claim.vehicle_vin:
            same_vin.append(ClaimHistoryItem(
                claim_id=sibling.claim_id,
                incident_date=sibling.incident_date,
                incident_type=sibling.incident_type,
                damage_summary=sibling.damage_description[:200],
                repair_estimate_usd=sibling.repair_estimate_usd,
            ))
    history = GetClaimHistoryResponse(
        claim_id=claim.claim_id,
        same_policy=tuple(same_policy),
        same_vin_other_policy=tuple(same_vin),
    )
    return computed_facts(claim, policy, history, documents[claim_id], date(2024, 12, 31))


def test_2530_is_395_days_outside_term():
    result = facts("CLM-2024-2530")
    assert result["days_outside_term"] == 395


def test_liability_only_claims_have_no_physical_coverage():
    for claim_id in ("CLM-2024-2019", "CLM-2024-2238", "CLM-2024-3114"):
        result = facts(claim_id)
        assert result["collision"] is False
        assert result["comprehensive"] is False


def test_1946_repair_to_acv_ratio_exceeds_total_loss_threshold():
    result = facts("CLM-2024-1946")
    assert str(result["ratio"]) == "1.2738"
    assert result["ratio"].quantize(__import__("decimal").Decimal("0.01"), rounding=__import__("decimal").ROUND_HALF_UP) == __import__("decimal").Decimal("1.27")
    assert result["exceeds_total_loss_threshold"] is True


def test_3041_reports_sibling_1946_total_loss_7_days_earlier():
    result = facts("CLM-2024-3041")
    contradictions = " ".join(result["contradictions"])
    assert "sibling CLM-2024-1946" in contradictions
    assert "7 days later" in contradictions


def test_1873_prior_claim_computed_is_one_not_legacy_two():
    result = facts("CLM-2024-1873")
    assert result["prior_computed"] == 1
    assert result["prior_legacy"] == 2


def test_2238_medical_document_contradicts_injuries_no():
    result = facts("CLM-2024-2238")
    assert "MEDICAL_REPORT on file but injuries_reported=No" in result["contradictions"]


def test_2384_missing_police_report():
    result = facts("CLM-2024-2384")
    assert "POLICE_REPORT" in result["missing"]
