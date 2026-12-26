from __future__ import annotations

from typing import Literal

from pydantic import Field

from contracts.common import Strict


class CoverageCitation(Strict):
    source: Literal["clause", "claim_field", "computed_fact"]
    ref: str
    quote: str | None = Field(default=None, max_length=1000)


class CoverageFinding(Strict):
    coverage_line: Literal["collision", "comprehensive", "liability", "medpay", "none"]
    status: Literal["applies", "does_not_apply", "uncertain"]
    finding: str = Field(min_length=1, max_length=1200)
    citations: tuple[CoverageCitation, ...] = Field(min_length=1)


class CoverageOutput(Strict):
    provenance: Literal["model"] = "model"
    claim_id: str
    findings: tuple[CoverageFinding, ...] = Field(min_length=1)
    retrieved_ids: tuple[str, ...] = Field(default_factory=tuple)
