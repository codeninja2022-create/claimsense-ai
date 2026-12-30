"""Audit record: one per inbound call, granted or denied (Milestone 4 acceptance).

Written by the authorisation layer BEFORE the response is returned, so a refused call is
recorded even though no agent runs. Append-only store; event_id is the idempotency key
(a retried write with the same event_id is a no-op, a different body is an alarmed conflict).
"""
from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import Field

from .common import Role, Strict, UserId


class AuditEvent(Strict):
    event_id: UUID                        # UUIDv7, generated once per call; idempotency key
    request_id: UUID
    run_id: UUID | None
    occurred_at: datetime
    user_id: UserId | Literal["anonymous"]
    roles: tuple[Role, ...]
    action: str = Field(pattern=r"^[a-z_]+\.[a-z_]+$")  # e.g. "claim.first_pass", "cms.submit_recommendation"
    resource: str = Field(max_length=120)                # e.g. "claim/CLM-2024-1873"
    decision: Literal["granted", "denied"]
    reason: str = Field(max_length=120)                  # rule id, e.g. "AZ-02 not assigned"
    outcome: Literal["APPROVE", "FLAG", "ROUTE", "DENY"] | None = None
    generated_by: Literal["model", "deterministic_fallback", "code"] | None = None
    latency_ms: int | None = Field(default=None, ge=0)
    # never contains claim narrative, document text or holder names
