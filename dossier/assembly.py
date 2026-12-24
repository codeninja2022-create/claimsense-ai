from __future__ import annotations

from datetime import date
from decimal import Decimal

from contracts.decision import ComputedFacts
from dossier.data_source import ClaimDataSource
from dossier.facts import TOTAL_LOSS_THRESHOLD, computed_facts


def assemble_dossier(
    source: ClaimDataSource,
    claim_id: str,
    as_of: date,
) -> ComputedFacts:
    claim = source.get_claim(claim_id)
    policy_response = source.get_policy_for_claim(claim_id)
    policy = policy_response.policy
    history = source.get_claim_history(claim_id)
    all_history_claims = tuple(history.same_policy) + tuple(history.same_vin_other_policy)

    # The data-source contract returns minimal history, not full ClaimRecord rows.
    # Add the target claim and sibling full records supplied through ClaimRecord values
    # by callers when available is handled below via the source for siblings.
    all_claims = {str(claim.claim_id): claim}
    for item in all_history_claims:
        try:
            sibling = source.get_claim(str(item.claim_id))
            all_claims[str(sibling.claim_id)] = sibling
        except LookupError:
            continue

    documents = source.list_documents(claim_id).documents
    facts = computed_facts(claim, policy, all_claims, documents, as_of)

    from contracts.records import DocumentType
    missing_types = tuple(DocumentType(value) for value in facts["missing"])
    pending_ids = tuple(facts["pending"])
    siblings = tuple(facts["siblings"])

    return ComputedFacts(
        as_of=as_of,
        in_force_on_incident_date=bool(facts["in_force"]),
        days_outside_term=int(facts["days_outside_term"]),
        stored_status_disagrees=bool(facts["stored_status_disagrees"]),
        collision_carried=bool(facts["collision"]),
        comprehensive_carried=bool(facts["comprehensive"]),
        collision_deductible_usd=facts["collision_deductible"],
        comprehensive_deductible_usd=facts["comprehensive_deductible"],
        vehicle_acv_usd=policy.vehicle_acv_usd,
        repair_estimate_usd=claim.repair_estimate_usd,
        repair_to_acv_ratio=Decimal(facts["ratio"]),
        total_loss_threshold=TOTAL_LOSS_THRESHOLD,
        exceeds_total_loss_threshold=bool(facts["exceeds_total_loss_threshold"]),
        prior_claims_12mo_computed=int(facts["prior_computed"]),
        prior_claims_12mo_legacy=int(facts["prior_legacy"]),
        sibling_claims=siblings,
        documents_expected=tuple(
            DocumentType(value)
            for value in (
                "FNOL_FORM",
                "DAMAGE_PHOTOS",
                "REPAIR_ESTIMATE",
                *(["POLICE_REPORT"] if claim.police_report_filed or claim.incident_type in {
                    "Theft recovery", "Carjacking", "Hit and run", "Vandalism"
                } else []),
                *(["MEDICAL_REPORT"] if claim.injuries_reported else []),
            )
        ),
        documents_missing=missing_types,
        documents_ocr_pending=pending_ids,
        structured_contradictions=tuple(facts["contradictions"]),
    )
