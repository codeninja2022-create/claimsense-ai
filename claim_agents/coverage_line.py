"""Deterministic loss-type to coverage-line mapping. Used by the Coverage mock and by the
Decision Drafter's floor, so a model-chosen line can be checked against code."""
from __future__ import annotations

import re

COMPREHENSIVE_TOKENS = (
    "hail", "flood", "theft", "carjack", "animal", "deer", "fire",
    "vandal", "keyed", "storm", "falling", "branch",
)


def code_coverage_line(claim) -> str:
    text = f"{claim.incident_type} {claim.incident_description}".lower()
    if any(token in text for token in COMPREHENSIVE_TOKENS):
        return "comprehensive"
    return "collision"


# D-022: a not-carried DENY may stand without Coverage's agreement only when the line is beyond doubt.
# The structured incident type must name one line unambiguously, and the narrative must hold no second cause.
COMPREHENSIVE_TYPES = ("hail", "theft", "stolen", "fire", "flood", "vandal", "animal", "deer")
COLLISION_TYPES = ("collision", "rear-end", "side-swipe", "t-bone", "backing", "pileup")
SECOND_CAUSE = re.compile(
    r"\b(swerv|avoid|veer|hit a|hit the|struck|crash|collid|pole|curb|pillar|guardrail|wall|tree|pushed|slid|rolled into|debris|unknown)")


def confident_line(claim) -> str | None:
    """'comprehensive' or 'collision' when the incident type maps unambiguously and the narrative has no second cause; else None."""
    label = claim.incident_type.lower()
    comp = any(w in label for w in COMPREHENSIVE_TYPES)
    coll = any(w in label for w in COLLISION_TYPES)
    if comp == coll:                      # neither, or both: not unambiguous
        return None
    line = "comprehensive" if comp else "collision"
    if code_coverage_line(claim) != line:  # the narrative points at the other line
        return None
    narrative = f"{claim.incident_description} {claim.damage_description}".lower()
    if line == "comprehensive" and SECOND_CAUSE.search(narrative):
        return None
    return line
