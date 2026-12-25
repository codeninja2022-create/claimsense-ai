from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class CorpusClause(BaseModel):
    model_config = ConfigDict(extra="forbid")

    clause_id: str = Field(pattern=r"^CLS-[A-Z]{3}-\d{3}$")
    policy_form: str = Field(pattern=r"^TXA-PAP-\d{2}$")
    edition: str = Field(min_length=1)
    section: str = Field(min_length=1)
    title: str = Field(min_length=1)
    kind: Literal["insuring_agreement", "exclusion", "condition", "definition", "limit"]
    coverage_lines: tuple[str, ...] = Field(min_length=1)
    text: str = Field(min_length=40, max_length=4000)
    issued_from: date
    issued_to: date | None = None
    superseded_by: str | None = Field(default=None, pattern=r"^CLS-[A-Z]{3}-\d{3}$")

    @model_validator(mode="after")
    def issuance_range(self):
        if self.issued_to is not None and self.issued_to <= self.issued_from:
            raise ValueError("issued_to must be after issued_from")
        return self


def load_corpus(
    directory: Path,
    policy_forms_csv: Path | None = None,
) -> list[CorpusClause]:
    if policy_forms_csv is None:
        policy_forms_csv = Path(__file__).resolve().parents[1] / "data" / "supplementary" / "policy_forms.csv"
    valid_forms = load_policy_forms(policy_forms_csv)
    clauses: list[CorpusClause] = []
    seen: set[str] = set()
    for path in sorted(directory.glob("*.jsonl")):
        for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            try:
                clause = CorpusClause.model_validate_json(line)
            except Exception as exc:
                raise ValueError(f"{path.name}:{line_number}: {exc}") from exc
            if clause.clause_id in seen:
                raise ValueError(f"Duplicate clause_id: {clause.clause_id}")
            if (clause.policy_form, clause.edition) not in valid_forms:
                raise ValueError(
                    f"Unknown policy form/edition: ({clause.policy_form}, {clause.edition})"
                )
            seen.add(clause.clause_id)
            clauses.append(clause)
    return clauses


def load_policy_forms(path: Path) -> set[tuple[str, str]]:
    import csv

    forms: set[tuple[str, str]] = set()
    with path.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            forms.add((row["form_id"], row["edition"]))
    return forms


def clauses_for_policy(
    clauses: list[CorpusClause],
    policy_form: str,
    edition: str,
) -> tuple[CorpusClause, ...]:
    """Bind retrieval to policy form and edition only; incident date is not a corpus filter."""
    return tuple(
        clause
        for clause in clauses
        if clause.policy_form == policy_form and clause.edition == edition
    )
