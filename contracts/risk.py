from __future__ import annotations

from typing import Literal

from pydantic import Field

from contracts.common import Strict


class RiskCitation(Strict):
    source: Literal["document", "claim_field", "computed_fact"]
    ref: str
    quote: str | None = Field(default=None, max_length=1000)


class RiskSignal(Strict):
    level: Literal["low", "medium", "high"]
    finding: str = Field(min_length=1, max_length=600)
    citations: tuple[RiskCitation, ...] = Field(min_length=1)


class RiskOutput(Strict):
    """Exposure levels only: no outcome, route target or money field exists."""

    provenance: Literal["model"] = "model"
    claim_id: str
    fraud: RiskSignal
    injury: RiskSignal
    total_loss: RiskSignal
