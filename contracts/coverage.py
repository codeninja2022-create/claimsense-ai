from __future__ import annotations

from typing import Literal

from pydantic import Field

from contracts.common import Strict


class CoverageCitation(Strict):
    source: Literal["clause", "claim_field", "computed_fact"]
    ref: str
    quote: str | None = Field(default=None, max_length=1000)


class CoverageOutput(Strict):
    provenance: Literal["model"] = "model"
    claim_id: str
    coverage_line: Literal["collision", "comprehensive", "none"]
    responding_clauses: tuple[str, ...] = Field(default_factory=tuple)
    exclusions_considered: tuple[str, ...] = Field(default_factory=tuple)
    reasoning: str = Field(min_length=1, max_length=2000)
    citations: tuple[CoverageCitation, ...] = Field(min_length=1)
