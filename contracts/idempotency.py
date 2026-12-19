"""Reference implementation of write rules W1-W7 (claims_system.py) for the boundary service.

In-memory here; in AWS the same logic runs against a DynamoDB table keyed on
(scope, idempotency_key) with a conditional put (attribute_not_exists) and a 30-day TTL.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from .common import ErrorCode

TTL = timedelta(days=30)


class IdempotencyError(Exception):
    def __init__(self, code: ErrorCode):
        super().__init__(code.value)
        self.code = code


def body_hash(body: dict[str, Any]) -> str:
    """Canonical JSON: sorted keys, no whitespace, so field order can't change the hash."""
    canon = json.dumps(body, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canon.encode()).hexdigest()


@dataclass
class _Entry:
    body_hash: str
    state: str                    # "in_flight" | "done"
    response: dict[str, Any] | None
    first_seen_at: datetime


@dataclass
class IdempotencyStore:
    _rows: dict[tuple[str, str, str], _Entry] = field(default_factory=dict)

    def execute(
        self,
        *,
        user_id: str,
        operation: str,
        key: str | None,
        body: dict[str, Any],
        handler: Callable[[], dict[str, Any]],
        now: datetime | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """Returns (response, replayed)."""
        if not key:
            raise IdempotencyError(ErrorCode.VALIDATION)                     # W1
        now = now or datetime.now(timezone.utc)
        scope = (user_id, operation, key)                                    # W6
        h = body_hash(body)
        row = self._rows.get(scope)
        if row and now - row.first_seen_at > TTL:
            row = None                                                       # W2 expiry
        if row:
            if row.body_hash != h:
                raise IdempotencyError(ErrorCode.IDEMPOTENCY_CONFLICT)       # W4
            if row.state == "in_flight":
                raise IdempotencyError(ErrorCode.IDEMPOTENCY_IN_FLIGHT)      # W5
            return row.response, True                                        # W3
        self._rows[scope] = _Entry(h, "in_flight", None, now)
        try:
            response = handler()
        except Exception:
            del self._rows[scope]                                            # W7: 5xx not stored
            raise
        self._rows[scope] = _Entry(h, "done", response, now)
        return response, False
