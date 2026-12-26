"""Deterministic loss-type to coverage-line mapping. Used by the Coverage mock and by the
Decision Drafter's floor, so a model-chosen line can be checked against code."""
from __future__ import annotations

COMPREHENSIVE_TOKENS = (
    "hail", "flood", "theft", "carjack", "animal", "deer", "fire",
    "vandal", "keyed", "storm", "falling", "branch",
)


def code_coverage_line(claim) -> str:
    text = f"{claim.incident_type} {claim.incident_description}".lower()
    if any(token in text for token in COMPREHENSIVE_TOKENS):
        return "comprehensive"
    return "collision"
