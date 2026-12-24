from __future__ import annotations

import json
from pathlib import Path

import pytest
import csv
from pydantic import ValidationError

from rag.corpus import CorpusClause, clauses_for_policy, load_corpus
from rag.ingest_corpus import ingest_corpus


ROOT = Path(__file__).resolve().parents[2]
CORPUS = ROOT / "data" / "policy_corpus"


def test_corpus_loads_and_2822_mapping_exists():
    clauses = load_corpus(CORPUS)

    assert len(clauses) == 30
    assert any(
        clause.clause_id == "CLS-PER-002"
        and clause.policy_form == "TXA-PAP-01"
        and clause.edition == "2023-01"
        for clause in clauses
    )


def test_ingestion_is_deterministic(tmp_path):
    output = tmp_path / "corpus.json"
    first = ingest_corpus(CORPUS, output)
    payload = output.read_text(encoding="utf-8")
    second = ingest_corpus(CORPUS, output)

    assert first == second
    assert json.loads(payload)


def test_duplicate_clause_id_rejected(tmp_path):
    source = tmp_path / "duplicate.jsonl"
    clause = (CORPUS / "TXA-PAP-01-2023-01.jsonl").read_text().splitlines()[0]
    source.write_text(clause + "\n" + clause + "\n", encoding="utf-8")

    with pytest.raises(ValueError, match="Duplicate clause_id"):
        load_corpus(tmp_path)


def test_invalid_effective_range_rejected():
    base = {
        "clause_id": "CLS-PER-003",
        "policy_form": "TXA-PAP-01",
        "edition": "2023-01",
        "section": "Policy Period",
        "title": "Invalid range",
        "kind": "condition",
        "coverage_lines": ["all"],
        "text": "x" * 40,
        "issued_from": "2024-01-02",
        "issued_to": "2024-01-02",
    }

    with pytest.raises(ValidationError):
        CorpusClause.model_validate(base)


def test_2530_2022_edition_retrieves_period_clause_despite_2024_loss():
    with (ROOT / "data" / "fixtures" / "claimsense_claims.csv").open(newline="", encoding="utf-8") as handle:
        claim = next(row for row in csv.DictReader(handle) if row["claim_id"] == "CLM-2024-2530")
    with (ROOT / "data" / "supplementary" / "policy_form_map.csv").open(newline="", encoding="utf-8") as handle:
        mapping = next(row for row in csv.DictReader(handle) if row["policy_id"] == claim["policy_id"])

    assert claim["incident_date"] == "2024-03-01"
    assert claim["policy_id"] == "POL-TXA-89130"
    assert mapping["edition"] == "2022-01"
    clauses = load_corpus(CORPUS)
    bound = clauses_for_policy(clauses, mapping["form_id"], mapping["edition"])

    assert "CLS-PER-001" in {clause.clause_id for clause in bound}
    assert all(clause.edition == "2022-01" for clause in bound)
