from __future__ import annotations

from datetime import date
from decimal import Decimal

from contracts.decision import ComputedFacts
from dossier.data_source import ClaimDataSource
from dossier.facts import TOTAL_LOSS_THRESHOLD, computed_facts
from dossier.fraud_facts import document_fraud_facts, repeat_claims_fact
from dossier.models import Dossier, DossierVehicle
from dossier.document_rules import expected_documents


def assemble_dossier(
    source: ClaimDataSource,
    claim_id: str,
    as_of: date,
) -> Dossier:
    claim = source.get_claim(claim_id)
    policy_response = source.get_policy_for_claim(claim_id)
    policy = policy_response.policy
    history = source.get_claim_history(claim_id)
    documents = source.list_documents(claim_id).documents
    facts = computed_facts(claim, policy, history, documents, as_of)

    from contracts.records import DocumentType
    missing_types = tuple(DocumentType(value) for value in facts["missing"])
    pending_ids = tuple(facts["pending"])
    siblings = tuple(facts["siblings"])

    facts_model = ComputedFacts(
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
        documents_expected=expected_documents(claim),
        documents_missing=missing_types,
        documents_ocr_pending=pending_ids,
        structured_contradictions=tuple(facts["contradictions"]) + repeat_claims_fact(int(facts["prior_computed"])),
    )
    document_texts = tuple(
        source.get_document_text(claim_id, str(document.document_id))
        for document in documents
    )
    # Dates, VINs and names in the documents are checked in code (D-020); they join the other structured contradictions.
    facts_model = facts_model.model_copy(update={"structured_contradictions": facts_model.structured_contradictions
                                                 + document_fraud_facts(claim, policy, documents, document_texts)})
    vehicle = DossierVehicle(
        vin=claim.vehicle_vin,
        vehicle_year=claim.vehicle_year,
        vehicle_make=claim.vehicle_make,
        vehicle_model=claim.vehicle_model,
        vehicle_acv_usd=claim.vehicle_acv_usd,
    )
    return Dossier(
        claim=claim,
        policy=policy_response,
        vehicle=vehicle,
        history=history,
        documents=source.list_documents(claim_id),
        document_texts=document_texts,
        facts=facts_model,
    )
