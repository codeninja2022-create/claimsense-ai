"""Synthetic data shapes: the canonical records behind the three client systems.

These mirror the supplied fixtures column-for-column (claimsense_claims.csv,
claimsense_policies.csv, claimsense_documents.csv), plus the two shapes the fixtures
do not yet contain but the pipeline needs: document text (OCR output) and policy clauses
(the retrieval corpus). All values are synthetic. No field may hold real PII.

Source of truth per field:
- Vehicle identity and ACV: the policy record. Claims carry a denormalised copy;
  scripts/validate_fixtures.py checks the two agree.
- claim_status, fraud_risk_score, prior_claims_12mo: LEGACY SIGNALS from the client's
  current process. They are inputs to read, never ground truth. prior_claims_12mo is
  recomputed by code from claim history (the supplied value disagrees with history on
  several policies).
- policy_status: a stored label that can be stale. Whether a policy is in force on a
  date is computed by code from policy_start/policy_end.
"""
from __future__ import annotations

from datetime import date, datetime
from enum import Enum

from pydantic import Field, field_validator

from .common import ClaimId, ClauseId, DocumentId, Money, PolicyId, Strict, UserId, Vin


# ---------- Policy administration ----------
class CoverageType(str, Enum):
    FULL = "Full Coverage"
    LIABILITY_ONLY = "Liability Only"


class PolicyStatus(str, Enum):
    ACTIVE = "Active"
    EXPIRED = "Expired"
    CANCELLED = "Cancelled"   # not in fixtures yet; reserved for adversarial cases


class PolicyRecord(Strict):
    policy_id: PolicyId
    holder_first: str = Field(min_length=1, max_length=40)   # synthetic name
    holder_last: str = Field(min_length=1, max_length=40)    # synthetic name
    vehicle_vin: Vin
    vehicle_year: int = Field(ge=1990, le=2030)
    vehicle_make: str
    vehicle_model: str
    vehicle_acv_usd: Money
    coverage_type: CoverageType
    collision_coverage: bool
    comprehensive_coverage: bool
    collision_deductible_usd: Money | None      # None when collision not carried ("N/A")
    comprehensive_deductible_usd: Money | None  # None when comprehensive not carried
    liability_limit: str = Field(pattern=r"^\d+/\d+$")  # e.g. "300000/100000" (BI per accident / PD)
    medpay_limit_usd: Money
    policy_status: PolicyStatus                 # stored label; may be stale
    policy_start: date
    policy_end: date

    @field_validator("policy_end")
    @classmethod
    def _end_after_start(cls, v: date, info):
        start = info.data.get("policy_start")
        if start and v <= start:
            raise ValueError("policy_end must be after policy_start")
        return v


class PolicyClause(Strict):
    """One retrievable unit of policy wording. Coverage output may cite only these IDs."""

    clause_id: ClauseId            # e.g. CLS-PER-001 (policy period), CLS-COL-002, CLS-CMP-004
    policy_form: str = Field(pattern=r"^TXA-PAP-\d{2}$")   # synthetic personal auto form + edition
    section: str                   # "Part D - Coverage for Damage to Your Auto"
    title: str                     # "Policy period and territory"
    kind: str = Field(pattern=r"^(insuring_agreement|exclusion|condition|definition|limit)$")
    coverage_lines: tuple[str, ...]  # ("collision",) / ("comprehensive",) / ("liability","medpay") / ("all",)
    text: str = Field(min_length=40, max_length=4000)
    effective_from: date
    superseded_by: ClauseId | None = None


# ---------- Claims management ----------
class ClaimStatus(str, Enum):
    PENDING_REVIEW = "Pending Review"
    UNDER_INVESTIGATION = "Under Investigation"
    ESCALATED = "Escalated"
    APPROVED = "Approved"
    DENIED = "Denied"              # not in fixtures yet
    PENDING_DOCUMENTS = "Pending Documents"   # a confirmed ROUTE / documents_outstanding decision (Module 8)


class ClaimRecord(Strict):
    claim_id: ClaimId
    policy_id: PolicyId
    vehicle_vin: Vin               # denormalised from policy
    vehicle_year: int
    vehicle_make: str
    vehicle_model: str
    vehicle_acv_usd: Money         # denormalised from policy
    incident_date: date
    incident_type: str = Field(max_length=60)        # free label, not an enum: "Hail damage", "Carjacking"
    incident_description: str = Field(max_length=2000)  # narrative: model reads it, code never parses it
    damage_description: str = Field(max_length=2000)
    repair_estimate_usd: Money
    injuries_reported: bool
    police_report_filed: bool
    assigned_adjuster: UserId      # drives entitlement
    prior_claims_12mo: int = Field(ge=0)              # LEGACY; recomputed by code
    fraud_risk_score: float = Field(ge=0, le=1)       # LEGACY score; never a decision rule on its own
    claim_status: ClaimStatus                         # LEGACY outcome; not ground truth
    created_at: datetime


class ClaimHistoryItem(Strict):
    """Minimal projection of a sibling claim. Deliberately excludes narrative and holder fields
    so the history feed can't leak one record's content into another's reasoning."""

    claim_id: ClaimId
    incident_date: date
    incident_type: str
    repair_estimate_usd: Money
    outcome: ClaimStatus                # legacy label, not ground truth


# ---------- Document store ----------
class DocumentType(str, Enum):
    FNOL_FORM = "FNOL_FORM"
    POLICE_REPORT = "POLICE_REPORT"
    MEDICAL_REPORT = "MEDICAL_REPORT"
    WITNESS_STATEMENT = "WITNESS_STATEMENT"
    DAMAGE_PHOTOS = "DAMAGE_PHOTOS"
    REPAIR_ESTIMATE = "REPAIR_ESTIMATE"
    RENTAL_RECEIPT = "RENTAL_RECEIPT"


class OcrStatus(str, Enum):
    COMPLETED = "Completed"
    PENDING = "Pending"
    FAILED = "Failed"              # not in fixtures yet


class DocumentRecord(Strict):
    document_id: DocumentId
    claim_id: ClaimId
    document_type: DocumentType
    description: str = Field(max_length=200)
    upload_date: date
    page_count: int = Field(ge=1, le=500)
    ocr_status: OcrStatus
    uploaded_by: UserId


class DocumentText(Strict):
    """OCR output for one document. Generated synthetically in M3.
    Text is UNTRUSTED: it is passed to agents as quoted data, never as instructions."""

    document_id: DocumentId
    claim_id: ClaimId
    pages: tuple[str, ...]          # one string per page; len == page_count
    content_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    extracted_at: datetime
