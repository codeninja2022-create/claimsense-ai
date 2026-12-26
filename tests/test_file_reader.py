from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from claim_agents.file_reader import mock_file_reader, validate_citations
from contracts.file_reader import FileReaderOutput
from dossier.assembly import assemble_dossier
from dossier.fake_data_source import FakeClaimDataSource
from scripts.validate_fixtures import load
from contracts.claims_system import GetClaimHistoryResponse
from contracts.records import ClaimHistoryItem
from contracts.records import DocumentText
from contracts.document_store import GetDocumentTextResponse
from contracts.records import OcrStatus


ROOT = Path(__file__).resolve().parents[1]


def fake_dossier(claim_id: str):
    policies, claims, documents = load(ROOT / "data" / "fixtures")
    claim = claims[claim_id]
    policy = policies[str(claim.policy_id)]
    docs_by_claim = {
        key: tuple(document for document in documents if document.claim_id == key)
        for key in claims
    }
    histories = {
        str(key): GetClaimHistoryResponse(claim_id=key, same_policy=tuple(), same_vin_other_policy=tuple())
        for key in claims
    }
    if claim_id == "CLM-2024-3041":
        sibling = claims["CLM-2024-1946"]
        histories[claim_id] = GetClaimHistoryResponse(
            claim_id=claim_id,
            same_policy=(ClaimHistoryItem(
                claim_id=sibling.claim_id,
                incident_date=sibling.incident_date,
                incident_type=sibling.incident_type,
                damage_summary=sibling.damage_description[:200],
                repair_estimate_usd=sibling.repair_estimate_usd,
            ),),
            same_vin_other_policy=tuple(),
        )
    if claim_id == "CLM-2024-2092":
        sibling = claims["CLM-2024-3187"]
        histories[claim_id] = GetClaimHistoryResponse(
            claim_id=claim_id,
            same_policy=tuple(),
            same_vin_other_policy=(ClaimHistoryItem(
                claim_id=sibling.claim_id,
                incident_date=sibling.incident_date,
                incident_type=sibling.incident_type,
                damage_summary=sibling.damage_description[:200],
                repair_estimate_usd=sibling.repair_estimate_usd,
            ),),
        )
    document_text = {}
    for document in docs_by_claim[claim_id]:
        path = ROOT / "data" / "documents" / "claims" / claim_id / f"{document.document_id}.json"
        if path.exists():
            import json
            payload = json.loads(path.read_text(encoding="utf-8"))
            text = DocumentText(
                document_id=document.document_id,
                claim_id=claim_id,
                pages=tuple(payload["pages"]),
                content_sha256=payload["content_sha256"],
                extracted_at=__import__("datetime").datetime.fromisoformat(payload["extracted_at"]),
            )
            document_text[(claim_id, str(document.document_id))] = GetDocumentTextResponse(
                document_id=document.document_id,
                ocr_status=document.ocr_status,
                text=text,
            )
    source = FakeClaimDataSource(
        claims={str(key): value for key, value in claims.items()},
        histories=histories,
        policies={str(key): policies[str(value.policy_id)] for key, value in claims.items()},
        documents=docs_by_claim,
        document_text=document_text,
    )
    return assemble_dossier(source, claim_id, date(2024, 12, 31))


def test_mock_output_schema_and_no_outcome_fields():
    output = mock_file_reader(fake_dossier("CLM-2024-2822"))

    assert isinstance(output, FileReaderOutput)
    assert not hasattr(output, "outcome")
    assert not hasattr(output, "payout")


def test_mock_1873_medical_contradiction():
    dossier = fake_dossier("CLM-2024-1873")
    output = mock_file_reader(dossier)

    assert "MEDICAL_REPORT on file but injuries_reported=No" in output.structured_contradictions


def test_citation_bounds_reject_foreign_document():
    dossier = fake_dossier("CLM-2024-2822")
    output = FileReaderOutput(
        claim_id="CLM-2024-2822",
        findings=(
            {
                "topic": "documents",
                "finding": "foreign citation",
                "citations": (
                    {"source": "document", "ref": "DOC-00001", "quote": "anything"},
                ),
            },
        ),
    )

    with pytest.raises(ValueError):
        validate_citations(output, dossier)


def test_3041_history_narrative_consistency():
    dossier = fake_dossier("CLM-2024-3041")
    output = mock_file_reader(dossier)

    assert any("fender-bender" in finding.finding.lower() and "total-loss" in finding.finding.lower()
               for finding in output.findings)


def test_2092_history_narrative_consistency_generic_rule():
    dossier = fake_dossier("CLM-2024-2092")
    output = mock_file_reader(dossier)

    assert any("CLM-2024-3187" in finding.finding and "total-loss" in finding.finding
               for finding in output.findings)
