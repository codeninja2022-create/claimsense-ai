"""The co-pilot's output: computed facts (code) + judgments (model) + the recommendation.

Every leaf the adjuster sees carries a Provenance, which satisfies the brief's attribution
criterion: model judgment is distinguishable from deterministic computation in every response.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from enum import Enum
from typing import Literal

from pydantic import Field, model_validator

from .common import ClaimId, ClauseId, DocumentId, Money, Provenance, Strict
from .records import DocumentType


class Outcome(str, Enum):
    APPROVE = "APPROVE"   # in force, a coverage clause responds, no referral or specialist trigger
    FLAG = "FLAG"         # refer to SIU: the narrative or documents are inconsistent
    ROUTE = "ROUTE"       # send to a specialist desk (total loss, bodily injury, missing evidence)
    DENY = "DENY"         # policy does not respond (out of term, line not carried, exclusion)


class RouteTarget(str, Enum):
    TOTAL_LOSS_DESK = "total_loss_desk"
    BODILY_INJURY_DESK = "bodily_injury_desk"
    LIABILITY_DESK = "liability_desk"
    COVERAGE_REVIEW = "coverage_review"      # Coverage's line is "none" or disagrees with the code mapping
    DOCUMENTS_OUTSTANDING = "documents_outstanding"
    MANUAL_REVIEW = "manual_review"          # the only target the deterministic fallback may use


class OverrideCategory(str, Enum):
    MISSED_FRAUD_SIGNAL = "missed_fraud_signal"
    WRONG_COVERAGE = "wrong_coverage"
    DOCUMENTS_INSUFFICIENT = "documents_insufficient"
    OTHER = "other"


class AgentName(str, Enum):
    FILE_READER = "file_reader"
    COVERAGE = "coverage"
    RISK = "risk"
    DRAFTER = "drafter"
    NONE = "none"


# Strictness rank used for "below the floor": a final outcome ranked lower than the code floor is flagged.
OUTCOME_RANK = {Outcome.APPROVE: 0, Outcome.ROUTE: 1, Outcome.FLAG: 2, Outcome.DENY: 3}


def claim_status_for(outcome: "Outcome", route_target: "RouteTarget | None") -> str:
    """The only mapping from a human's final outcome to claim_status (D1)."""
    if outcome is Outcome.APPROVE:
        return "Approved"
    if outcome is Outcome.DENY:
        return "Denied"
    if outcome is Outcome.FLAG:
        return "Under Investigation"
    return "Pending Documents" if route_target is RouteTarget.DOCUMENTS_OUTSTANDING else "Escalated"


# ---------- Computed by code (the dossier) ----------
class ComputedFacts(Strict):
    provenance: Literal[Provenance.CODE] = Provenance.CODE
    as_of: date
    in_force_on_incident_date: bool         # policy_start <= incident_date <= policy_end
    days_outside_term: int                  # 0 when in force; >0 days before start / after end
    stored_status_disagrees: bool           # policy_status label contradicts computed in_force
    collision_carried: bool
    comprehensive_carried: bool
    collision_deductible_usd: Money | None
    comprehensive_deductible_usd: Money | None
    vehicle_acv_usd: Money
    repair_estimate_usd: Money
    repair_to_acv_ratio: Decimal = Field(max_digits=6, decimal_places=4)
    total_loss_threshold: Decimal = Field(max_digits=4, decimal_places=3)  # config, default 0.750
    exceeds_total_loss_threshold: bool
    prior_claims_12mo_computed: int         # from claim history, replaces the legacy field
    prior_claims_12mo_legacy: int
    sibling_claims: tuple[ClaimId, ...]     # same policy or VIN, within 12 months
    documents_expected: tuple[DocumentType, ...]
    documents_missing: tuple[DocumentType, ...]
    documents_ocr_pending: tuple[DocumentId, ...]
    structured_contradictions: tuple[str, ...]  # e.g. "MEDICAL_REPORT present but injuries_reported=false"


# ---------- Model judgment ----------
class Citation(Strict):
    source: Literal["clause", "document", "claim_field", "computed_fact"]
    ref: str                                # clause_id / document_id / field name
    quote: str | None = Field(default=None, max_length=300)  # must be a verbatim substring of the source

    @model_validator(mode="after")
    def _quote_required_for_text_sources(self):
        if self.source in ("clause", "document") and not self.quote:
            raise ValueError("clause and document citations must quote the text relied on")
        return self


class Judgment(Strict):
    provenance: Literal[Provenance.MODEL] = Provenance.MODEL
    topic: Literal["coverage", "fraud", "total_loss", "injury", "documents", "narrative_consistency"]
    finding: str = Field(max_length=600)
    confidence: Literal["low", "medium", "high"]
    citations: tuple[Citation, ...] = Field(min_length=1)   # a judgment without evidence is invalid


class DraftDecision(Strict):
    """What the Decision Drafter agent returns (strict structured output). It contains NO money
    fields: payout is computed afterwards by code, so a model cannot state an amount."""

    claim_id: ClaimId
    outcome: Outcome
    route_target: RouteTarget | None = None
    coverage_line: Literal["collision", "comprehensive"] | None = None  # required for APPROVE; code checks it is carried (R2)
    responding_clauses: tuple[ClauseId, ...]   # must be a subset of clauses retrieved in this run
    judgments: tuple[Judgment, ...] = Field(min_length=1)
    reasoning: str = Field(min_length=40, max_length=2500)

    @model_validator(mode="after")
    def _route_target_iff_route(self):
        if (self.outcome is Outcome.ROUTE) != (self.route_target is not None):
            raise ValueError("route_target is required for ROUTE and forbidden otherwise")
        if self.outcome is Outcome.APPROVE and (self.coverage_line is None or not self.responding_clauses):
            raise ValueError("APPROVE requires coverage_line and at least one responding clause")
        return self


class PartialOutput(Strict):
    """A saved agent output from a fallback run. Shown labelled 'partial: fallback run, not a decision'."""

    step: Literal["file_reader", "coverage", "risk", "drafter"]
    status: Literal["ok", "failed"]
    output: dict | None = None               # the agent's validated output when status == ok
    error_class: str | None = None           # class name only: no provider text, URLs or ids


# ---------- Final, validated recommendation (what gets written to the claims system) ----------
class PayoutComputation(Strict):
    provenance: Literal[Provenance.CODE] = Provenance.CODE
    basis: Literal["repair", "acv_total_loss", "none"]
    gross_usd: Money                         # min(repair_estimate, ACV) or 0
    deductible_usd: Money
    net_usd: Money                           # max(gross - deductible, 0)


class Recommendation(Strict):
    claim_id: ClaimId
    run_id: str
    generated_by: Literal[Provenance.MODEL, Provenance.DETERMINISTIC_FALLBACK, Provenance.CODE]
    outcome: Outcome
    route_target: RouteTarget | None
    coverage_line: Literal["collision", "comprehensive"] | None
    facts: ComputedFacts
    judgments: tuple[Judgment, ...]          # empty only when generated_by == fallback
    responding_clauses: tuple[ClauseId, ...]
    reasoning: str
    payout: PayoutComputation | None         # set by code only for APPROVE
    validator_notes: tuple[str, ...]         # constraint rules that fired, e.g. "R1: APPROVE blocked, out of term"
    # Who produced each decision field: code (equals the code floor / arithmetic), model (judgment or
    # an escalation above the floor) or deterministic_fallback. Keys: outcome, route_target, coverage_line,
    # responding_clauses, judgments, reasoning, payout, facts.
    field_provenance: dict[str, Provenance] = Field(default_factory=dict)
    requires_adjuster_confirmation: Literal[True] = True   # never false: no auto-decision path exists
    # The code floor this recommendation was checked against (set by code); "below the floor" decisions compare to it.
    floor_outcome: Outcome | None = None
    floor_route_target: RouteTarget | None = None
    partial_outputs: tuple[PartialOutput, ...] = ()        # only on a fallback recommendation

    @model_validator(mode="after")
    def _partial_outputs_only_on_fallback(self):
        if self.partial_outputs and self.generated_by is Provenance.MODEL:
            raise ValueError("partial_outputs belong to fallback recommendations only")
        return self

    @model_validator(mode="after")
    def _fallback_is_route_only(self):
        if self.generated_by is Provenance.DETERMINISTIC_FALLBACK:
            if self.outcome is not Outcome.ROUTE or self.route_target is not RouteTarget.MANUAL_REVIEW:
                raise ValueError("deterministic fallback may only ROUTE to manual_review")
            if self.judgments:
                raise ValueError("fallback output carries no model judgments")
        if self.generated_by is Provenance.CODE:      # D-021: the code floor, returned when the agents are unavailable
            if self.outcome is Outcome.APPROVE or self.route_target is RouteTarget.MANUAL_REVIEW:
                raise ValueError("a code-only recommendation is a DENY, FLAG or a specific ROUTE desk, never APPROVE")
            if self.judgments:
                raise ValueError("a code-only recommendation carries no model judgments")
        return self

    @model_validator(mode="after")
    def _payout_only_on_approve(self):
        if (self.payout is not None) != (self.outcome is Outcome.APPROVE):
            raise ValueError("payout is computed for APPROVE only")
        return self
