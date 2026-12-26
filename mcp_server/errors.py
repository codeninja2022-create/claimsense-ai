from __future__ import annotations

from contracts.common import ErrorCode

MESSAGES = {
    ErrorCode.UNAUTHENTICATED: "Authentication required",
    ErrorCode.REFUSED: "Claim access refused",          # identical for "not yours" and "does not exist"
    ErrorCode.VALIDATION: "Request failed validation",
    ErrorCode.UPSTREAM_UNAVAILABLE: "Upstream unavailable; safe to retry",
    ErrorCode.METHOD_NOT_ALLOWED: "Operation not allowed",
}


class McpError(Exception):
    """A governed-door failure. `code` is the contract ErrorCode; the message never echoes content."""

    def __init__(self, code: ErrorCode, retryable: bool = False, reason: str = ""):
        self.code = code
        self.retryable = retryable
        self.reason = reason          # internal (audit) detail; never sent to the caller
        super().__init__(f"{code.value}: {MESSAGES.get(code, '')}")
