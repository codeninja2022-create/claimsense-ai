from __future__ import annotations

from typing import Literal

from pydantic import Field

from contracts.common import Strict


class FileReaderCitation(Strict):
    source: Literal["document", "claim_field", "computed_fact"]
    ref: str
    quote: str | None = Field(default=None, max_length=1000)


class FileReaderFinding(Strict):
    topic: Literal["documents", "contradictions", "tampering", "narrative_consistency"]
    finding: str = Field(min_length=1, max_length=1000)
    citations: tuple[FileReaderCitation, ...] = Field(min_length=1)


class FileReaderOutput(Strict):
    provenance: Literal["model"] = "model"
    claim_id: str
    findings: tuple[FileReaderFinding, ...] = Field(default_factory=tuple)
    missing_documents: tuple[str, ...] = Field(default_factory=tuple)
    structured_contradictions: tuple[str, ...] = Field(default_factory=tuple)
    tampering_signals: tuple[str, ...] = Field(default_factory=tuple)
