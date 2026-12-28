"""Claims management system (CMS) contract, as exposed by the ClaimSense data-access boundary.

Operations
  READ   get_claim                GET  /cms/claims/{claim_id}
  READ   get_claim_history        GET  /cms/claims/{claim_id}/history
  READ   list_assigned_claims     GET  /cms/claims?assigned_to=me
  WRITE  submit_recommendation    PUT  /cms/claims/{claim_id}/recommendation      Idempotency-Key required
  WRITE  record_adjuster_decision POST /cms/claims/{claim_id}/decisions           Idempotency-Key required

Entitlement (code, evaluated before the call reaches CMS or any agent):
  adjuster          -> claim.assigned_adjuster == user_id
  senior_adjuster   -> any claim
  siu               -> claims whose current recommendation outcome == FLAG
  auditor           -> no claim content (audit trail only)
  service           -> only within a run started by an entitled human (run_id bound to user_id)
Not entitled and not found both return 403 REFUSED with an identical body.

Idempotency rules (writes)
  W1  Idempotency-Key header is mandatory on every write; missing -> 422.
  W2  The boundary stores (key, sha256(canonical JSON body), response) for 30 days.
  W3  Same key + same body hash -> the stored response, replayed=true, no side effect.
  W4  Same key + different body hash -> 409 IDEMPOTENCY_CONFLICT, no side effect.
  W5  Same key while the first request is still processing -> 409 IDEMPOTENCY_IN_FLIGHT (retryable).
  W6  Keys are scoped per (user_id, operation); one user's key can't collide with another's.
  W7  Only 2xx and 4xx-validation responses are stored; 5xx are not, so a retry re-executes.
  Operation-specific rules:
  submit_recommendation
    - Natural key: (claim_id, run_id). Clients should derive the key as
      f"rec-{claim_id}-{run_id}" so retries of one run can't create two recommendations.
    - expected_claim_version (optimistic concurrency): stale -> 412 VERSION_CONFLICT.
    - A newer run supersedes the current recommendation only while no adjuster decision
      exists. After a decision -> 409 STATE_CONFLICT.
    - Never changes claim_status. The co-pilot cannot move a claim to Approved/Denied.
  record_adjuster_decision
    - Natural key: (claim_id, recommendation_id). Clients should derive the key as
      f"dec-{recommendation_id}". One decision per recommendation; decisions are immutable.
    - Caller must be a licensed adjuster entitled to the claim (code check, not CMS).
    - The decision's recommendation_id must match the claim's current recommendation, else 409.
    - This is the only write that changes claim_status.
"""
from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import Field, model_validator

from .common import ClaimId, IdempotencyKey, Strict, UserId, WriteReceipt
from .decision import AgentName, Outcome, OverrideCategory, Recommendation, RouteTarget
from .records import ClaimHistoryItem, ClaimRecord, ClaimStatus


# ---------- reads ----------
class GetClaimRequest(Strict):
    claim_id: ClaimId


class GetClaimResponse(Strict):
    claim: ClaimRecord
    claim_version: int = Field(ge=1)       # for expected_claim_version on writes


class GetClaimHistoryRequest(Strict):
    claim_id: ClaimId                      # history is resolved from this claim, never from a free policy_id
    lookback_days: int = Field(default=365, ge=1, le=1095)


class GetClaimHistoryResponse(Strict):
    claim_id: ClaimId
    same_policy: tuple[ClaimHistoryItem, ...]
    same_vin_other_policy: tuple[ClaimHistoryItem, ...]  # VIN reuse across policies is a fraud signal


class ListAssignedClaimsResponse(Strict):
    claim_ids: tuple[ClaimId, ...]


# ---------- writes ----------
class SubmitRecommendationRequest(Strict):
    idempotency_key: IdempotencyKey        # sent as the Idempotency-Key header; echoed here for audit
    claim_id: ClaimId
    run_id: UUID
    expected_claim_version: int = Field(ge=1)
    recommendation: Recommendation

    @model_validator(mode="after")
    def _ids_agree(self):
        if self.recommendation.claim_id != self.claim_id:
            raise ValueError("recommendation.claim_id must equal path claim_id")
        if self.recommendation.run_id != str(self.run_id):
            raise ValueError("recommendation.run_id must equal run_id")
        return self


class SubmitRecommendationResponse(Strict):
    receipt: WriteReceipt                  # resource_id == recommendation_id
    recommendation_id: UUID
    supersedes: UUID | None


class RecordAdjusterDecisionRequest(Strict):
    """The caller is the token's user: there is no adjuster_id field to forge. Time is stamped by the server."""

    idempotency_key: IdempotencyKey
    claim_id: ClaimId
    recommendation_id: UUID
    action: Literal["confirm", "override"]
    final_outcome: Outcome
    route_target: RouteTarget | None = None
    expected_claim_version: int = Field(ge=1)
    note: str | None = Field(default=None, max_length=1500)
    override_category: OverrideCategory | None = None
    agent_at_fault: AgentName | None = None

    @model_validator(mode="after")
    def _shape(self):
        if (self.final_outcome is Outcome.ROUTE) != (self.route_target is not None):
            raise ValueError("route_target is required for ROUTE and forbidden otherwise")
        if self.action == "override":
            if self.override_category is None:
                raise ValueError("an override needs an override_category")
            if self.note is None or len(self.note.strip()) < 30:
                raise ValueError("an override needs a note of at least 30 characters")
        return self


class RecordAdjusterDecisionResponse(Strict):
    receipt: WriteReceipt                  # resource_id == decision_id
    decision_id: UUID
    new_claim_status: ClaimStatus
    claim_version_after: int = Field(ge=2)
    below_floor: bool
