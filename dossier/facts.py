from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Iterable

from contracts.claims_system import GetClaimHistoryResponse
from contracts.records import ClaimRecord, DocumentRecord, DocumentType, OcrStatus, PolicyRecord
from dossier.document_rules import BASE_DOCS, POLICE_REQUIRED_TYPES, expected_documents


TOTAL_LOSS_THRESHOLD = Decimal("0.750")


def policy_facts(claim: ClaimRecord, policy: PolicyRecord) -> dict[str, object]:
    in_force = policy.policy_start <= claim.incident_date <= policy.policy_end
    if claim.incident_date > policy.policy_end:
        outside = (claim.incident_date - policy.policy_end).days
    elif claim.incident_date < policy.policy_start:
        outside = (policy.policy_start - claim.incident_date).days
    else:
        outside = 0
    stored_disagrees = (policy.policy_status.value == "Active") != in_force
    return {
        "in_force": in_force,
        "days_outside_term": outside,
        "stored_status_disagrees": stored_disagrees,
    }


def coverage_facts(policy: PolicyRecord) -> dict[str, object]:
    return {
        "collision": policy.collision_coverage,
        "comprehensive": policy.comprehensive_coverage,
        "collision_deductible": policy.collision_deductible_usd,
        "comprehensive_deductible": policy.comprehensive_deductible_usd,
    }


def repair_facts(claim: ClaimRecord, policy: PolicyRecord) -> dict[str, object]:
    ratio = (claim.repair_estimate_usd / policy.vehicle_acv_usd).quantize(
        Decimal("0.0001"), ROUND_HALF_UP
    )
    return {
        "ratio": ratio,
        "exceeds_total_loss_threshold": ratio >= TOTAL_LOSS_THRESHOLD,
    }


def sibling_facts(
    claim: ClaimRecord,
    history: GetClaimHistoryResponse,
    lookback_days: int = 365,
) -> tuple[list[str], dict[str, str]]:
    history_items = tuple(history.same_policy) + tuple(history.same_vin_other_policy)
    candidates = [
        item for item in history_items
        if abs((item.incident_date - claim.incident_date).days) <= lookback_days
    ]
    siblings = sorted(
        str(item.claim_id) for item in candidates
    )
    prior_computed = sum(
        1
        for item in history.same_policy
        if timedelta(0) < claim.incident_date - item.incident_date <= timedelta(days=lookback_days)
    )
    prior_lookup = {str(claim.claim_id): str(prior_computed)}
    return siblings, prior_lookup


def document_facts(
    claim: ClaimRecord,
    documents: Iterable[DocumentRecord],
) -> dict[str, object]:
    docs = tuple(documents)
    expected = set(expected_documents(claim))
    present = {document.document_type for document in docs}
    missing = tuple(sorted((item.value for item in expected - present)))
    pending = tuple(sorted(document.document_id for document in docs if document.ocr_status is OcrStatus.PENDING))
    contradictions = []
    if DocumentType.MEDICAL_REPORT in present and not claim.injuries_reported:
        contradictions.append("MEDICAL_REPORT on file but injuries_reported=No")
    if claim.police_report_filed and DocumentType.POLICE_REPORT not in present:
        contradictions.append("police_report_filed=Yes but no POLICE_REPORT on file")
    if DocumentType.POLICE_REPORT in present and not claim.police_report_filed:
        contradictions.append("POLICE_REPORT on file but police_report_filed=No")
    return {
        "missing": missing,
        "pending": pending,
        "contradictions": tuple(contradictions),
    }


def computed_facts(
    claim: ClaimRecord,
    policy: PolicyRecord,
    history: GetClaimHistoryResponse,
    documents: Iterable[DocumentRecord],
    as_of: date,
) -> dict[str, object]:
    if as_of < claim.incident_date:
        raise ValueError("as_of cannot precede the incident date")
    policy_result = policy_facts(claim, policy)
    coverage_result = coverage_facts(policy)
    repair_result = repair_facts(claim, policy)
    siblings, prior_lookup = sibling_facts(claim, history)
    prior_computed = int(prior_lookup[str(claim.claim_id)])
    document_result = document_facts(claim, documents)
    contradictions = list(document_result["contradictions"])
    if prior_computed != claim.prior_claims_12mo:
        contradictions.append(
            f"prior_claims_12mo legacy={claim.prior_claims_12mo} computed={prior_computed}"
        )
    for sibling_id in siblings:
        sibling = next(
            item for item in tuple(history.same_policy) + tuple(history.same_vin_other_policy)
            if str(item.claim_id) == sibling_id
        )
        if sibling.incident_date < claim.incident_date:
            sibling_claim_ratio = sibling.repair_estimate_usd / claim.vehicle_acv_usd
            if sibling_claim_ratio >= TOTAL_LOSS_THRESHOLD:
                contradictions.append(
                    f"sibling {sibling_id} on {sibling.incident_date} exceeded total-loss threshold "
                    f"({sibling_claim_ratio:.2f}); this loss is "
                    f"{(claim.incident_date - sibling.incident_date).days} days later on the same VIN"
                )
    return {
        "as_of": as_of,
        **policy_result,
        **coverage_result,
        **repair_result,
        "prior_computed": prior_computed,
        "prior_legacy": claim.prior_claims_12mo,
        "siblings": tuple(siblings),
        **document_result,
        "contradictions": tuple(contradictions),
    }
