from __future__ import annotations

from decimal import Decimal

from pydantic import Field

from contracts.claims_system import GetClaimHistoryResponse
from contracts.common import Strict
from contracts.decision import ComputedFacts
from contracts.document_store import GetDocumentTextResponse, ListDocumentsResponse
from contracts.policy_system import GetPolicyForClaimResponse
from contracts.records import ClaimRecord, PolicyRecord


class DossierVehicle(Strict):
    vin: str
    vehicle_year: int = Field(ge=1990, le=2030)
    vehicle_make: str
    vehicle_model: str
    vehicle_acv_usd: Decimal


class Dossier(Strict):
    claim: ClaimRecord
    policy: GetPolicyForClaimResponse
    vehicle: DossierVehicle
    history: GetClaimHistoryResponse
    documents: ListDocumentsResponse
    document_texts: tuple[GetDocumentTextResponse, ...]
    facts: ComputedFacts
