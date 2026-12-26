"""Tiny helper: lets an agent runner report attempts and tokens to the orchestrator."""
from __future__ import annotations


def note(stats: dict | None, attempt: int | None, result=None) -> None:
    if stats is None:
        return
    if attempt is not None:
        stats["attempts"] = attempt
    if result is not None:
        usage = getattr(getattr(result, "context_wrapper", None), "usage", None)
        stats["tokens"] = stats.get("tokens", 0) + int(getattr(usage, "total_tokens", 0) or 0)
