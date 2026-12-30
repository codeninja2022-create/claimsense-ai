"""Shared types for every ClaimSense contract.

Rules that apply to all three client systems:
- Every request carries a RequestContext. The boundary service, not the caller, resolves
  user_id and roles from the verified JWT; callers cannot assert their own roles.
- Money is Decimal in USD with 2 dp. Money is produced and changed only by code.
- Dates are ISO dates (no time zone ambiguity for policy terms: a term covers
  policy_start <= incident_date <= policy_end, both inclusive, evaluated in code).
- A refusal (unauthenticated / not entitled / not found) carries no claim data, and the
  body is the same whether or not the record exists, so the response can't be used to
  probe which IDs exist.
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from enum import Enum
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

ClaimId = Annotated[str, StringConstraints(pattern=r"^CLM-\d{4}-\d{4}$")]
PolicyId = Annotated[str, StringConstraints(pattern=r"^POL-[A-Z]{3}-\d{5}$")]
DocumentId = Annotated[str, StringConstraints(pattern=r"^DOC-\d{5}$")]
ClauseId = Annotated[str, StringConstraints(pattern=r"^CLS-[A-Z]{3}-\d{3}$")]
Vin = Annotated[str, StringConstraints(pattern=r"^[A-HJ-NPR-Z0-9]{17}$")]
UserId = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_.-]{1,63}$")]
Money = Annotated[Decimal, Field(max_digits=12, decimal_places=2, ge=0)]
# Idempotency keys are client-generated, opaque, 16-128 url-safe chars (UUIDv7 recommended).
IdempotencyKey = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{16,128}$")]


class Strict(BaseModel):
    """Base for every contract: unknown fields are rejected, instances are immutable."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class Role(str, Enum):
    ADJUSTER = "adjuster"            # licensed adjuster; sees claims assigned to them
    SENIOR_ADJUSTER = "senior_adjuster"  # sees all claims in their team
    SIU = "siu"                      # special investigations; sees FLAG-routed claims
    AUDITOR = "auditor"              # read-only, audit trail only, no claim content
    SERVICE = "service"              # the ClaimSense pipeline's own workload identity


class RequestContext(Strict):
    request_id: UUID                 # one per inbound HTTP call; propagated to every hop
    run_id: UUID | None = None       # one per pipeline run (a first pass on one claim)
    user_id: UserId                  # human on whose behalf the call is made
    roles: tuple[Role, ...]
    licensed: bool                   # adjuster licence flag from the identity provider
    issued_at: datetime


class ErrorCode(str, Enum):
    UNAUTHENTICATED = "UNAUTHENTICATED"          # 401: missing/invalid/expired token
    REFUSED = "REFUSED"                          # 403: not entitled OR record does not exist
    VALIDATION = "VALIDATION"                    # 422: request failed the contract
    IDEMPOTENCY_CONFLICT = "IDEMPOTENCY_CONFLICT"  # 409: key reused with a different payload
    IDEMPOTENCY_IN_FLIGHT = "IDEMPOTENCY_IN_FLIGHT"  # 409: same key still processing; retry later
    VERSION_CONFLICT = "VERSION_CONFLICT"        # 412: expected_version is stale
    STATE_CONFLICT = "STATE_CONFLICT"            # 409: write not allowed in current state
    METHOD_NOT_ALLOWED = "METHOD_NOT_ALLOWED"    # 405: write attempted on a read-only system
    UPSTREAM_UNAVAILABLE = "UPSTREAM_UNAVAILABLE"  # 503: client system down; safe to retry


class ErrorEnvelope(Strict):
    code: ErrorCode
    message: str = Field(max_length=200)  # never echoes claim content
    request_id: UUID
    retryable: bool


class Provenance(str, Enum):
    """Stamped on every value the co-pilot returns, so code and model output can be told apart."""

    CODE = "code"                    # computed by deterministic code from system records
    MODEL = "model"                  # judgment from an agent, with citations
    DETERMINISTIC_FALLBACK = "deterministic_fallback"  # model unavailable/invalid; code-only ROUTE
    # (generated_by=code is the same situation when the code floor is a DENY, FLAG or specific ROUTE desk; D-021)
    SYSTEM_RECORD = "system_record"  # copied verbatim from a client system


class WriteReceipt(Strict):
    """Returned by every write on every system. A replay returns the original receipt."""

    idempotency_key: IdempotencyKey
    resource_id: str
    resource_version: int = Field(ge=1)
    replayed: bool                   # True when this is a stored response to a retried request
    first_seen_at: datetime
    status: Literal["created", "updated", "unchanged"]
