from __future__ import annotations

from contracts.common import ErrorCode

MESSAGES = {
    ErrorCode.UNAUTHENTICATED: "Authentication required",
    ErrorCode.REFUSED: "Claim access refused",          # identical for "not yours" and "does not exist"
    ErrorCode.VALIDATION: "Request failed validation",
    ErrorCode.UPSTREAM_UNAVAILABLE: "Upstream unavailable; safe to retry",
    ErrorCode.METHOD_NOT_ALLOWED: "Operation not allowed",
    ErrorCode.VERSION_CONFLICT: "The claim changed since you read it; reload",
    ErrorCode.STATE_CONFLICT: "Not allowed in the current state",
    ErrorCode.IDEMPOTENCY_CONFLICT: "Idempotency key already used with a different request",
    ErrorCode.IDEMPOTENCY_IN_FLIGHT: "The first request with this key is still running; retry shortly",
}


class McpError(Exception):
    """A governed-door failure. `code` is the contract ErrorCode; the message never echoes content."""

    def __init__(self, code: ErrorCode, retryable: bool = False, reason: str = ""):
        self.code = code
        self.retryable = retryable
        self.reason = reason          # internal (audit) detail; never sent to the caller
        super().__init__(f"{code.value}: {MESSAGES.get(code, '')}")
