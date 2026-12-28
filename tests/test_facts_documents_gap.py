"""D-016: a police report that was filed but is not on file is a documents gap, never a fraud contradiction."""
from __future__ import annotations

from tests.test_coverage import setup_module  # noqa: F401  (fixtures in the test database)
from tests.test_file_reader import fake_dossier


def test_filed_but_missing_police_report_is_a_missing_document_not_a_contradiction():
    dossier = fake_dossier("CLM-2024-3187")                         # police_report_filed = Yes, no police report on file
    assert dossier.claim.police_report_filed
    assert "POLICE_REPORT" in {d.value for d in dossier.facts.documents_missing}
    assert not any("police_report_filed" in c for c in dossier.facts.structured_contradictions)


def test_a_police_report_on_file_for_a_claim_that_says_none_was_filed_is_still_a_contradiction():
    dossier = fake_dossier("CLM-2024-3187")
    from dossier.facts import document_facts  # noqa: PLC0415
    claim = dossier.claim.model_copy(update={"police_report_filed": False})
    docs = tuple(d.model_copy(update={"document_type": "POLICE_REPORT"}) for d in dossier.documents.documents[:1])
    result = document_facts(claim, docs)
    assert any("POLICE_REPORT on file but police_report_filed=No" in c for c in result["contradictions"])
