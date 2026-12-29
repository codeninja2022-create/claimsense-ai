"""D-020: code-checkable fraud facts, the FLAG floor they set, citation repairs and the Coverage line table."""
from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from claim_agents.coverage import LINE_TABLE
from claim_agents.coverage_line import COMPREHENSIVE_TOKENS
from claim_agents.decision_drafter import mock_draft, outcome_floor, repair_draft_citations, validate_draft, with_required_fraud_judgment
from claim_agents.runstats import take_repairs
from contracts.decision import Citation, Outcome
from contracts.records import DocumentType
from dossier.fraud_facts import code_fraud_facts, document_fraud_facts, repeat_claims_fact
from tests.test_decision_drafter import chain, judgment, redraft


def _claim(**kw):
    return SimpleNamespace(incident_date=date(2024, 2, 26), vehicle_vin="9GL00000000000052", **kw)


POLICY = SimpleNamespace(vehicle_vin="9GL00000000000052", holder_first="Rosa", holder_last="Alvarez")


def _texts(kind: DocumentType, *lines: str):
    doc = SimpleNamespace(document_id="DOC-1", document_type=kind)
    text = SimpleNamespace(document_id="DOC-1", text=SimpleNamespace(pages=tuple(lines)))
    return (doc,), (text,)


def facts(kind, *lines):
    docs, texts = _texts(kind, *lines)
    return document_fraud_facts(_claim(), POLICY, docs, texts)


# ---- the five checks, positive ----
def test_estimate_dated_before_the_incident():
    assert facts(DocumentType.REPAIR_ESTIMATE, "This estimate is dated 2024-02-16.")[0].startswith("ESTIMATE_DATE_BEFORE_INCIDENT")


def test_vin_on_a_document_that_differs_from_the_policy_vin():
    out = facts(DocumentType.REPAIR_ESTIMATE, "Vehicle identification number on this estimate: 9GL00000000000000.")
    assert out and out[0].startswith("VIN_MISMATCH") and "9GL00000000000000" in out[0]


def test_photos_captured_before_the_incident():
    assert facts(DocumentType.DAMAGE_PHOTOS, "Photo metadata: images captured on 2024-02-12.")[0].startswith("PHOTO_DATE_BEFORE_INCIDENT")


def test_estimate_prepared_for_someone_other_than_the_policyholder():
    out = facts(DocumentType.REPAIR_ESTIMATE, "Estimate prepared for J. Alvarez.")        # right surname, wrong first initial
    assert out and out[0].startswith("CLAIMANT_NAME_MISMATCH") and "'J. Alvarez'" in out[0]
    assert facts(DocumentType.REPAIR_ESTIMATE, "Estimate prepared for Dana Whitfield.")     # a different person


def test_third_claim_in_twelve_months():
    assert repeat_claims_fact(2)[0].startswith("REPEAT_CLAIMS_12MO")


# ---- negatives and edges ----
@pytest.mark.parametrize("kind, line", [
    (DocumentType.REPAIR_ESTIMATE, "This estimate is dated 2024-02-26."),            # same day as the incident
    (DocumentType.REPAIR_ESTIMATE, "This estimate is dated 2024-03-01."),            # after is normal
    (DocumentType.DAMAGE_PHOTOS, "Photo metadata: images captured on 2024-02-27."),
    (DocumentType.REPAIR_ESTIMATE, "Vehicle identification number on this estimate: 9gl00000000000052."),   # case-insensitive match
    (DocumentType.REPAIR_ESTIMATE, "Estimate prepared for Rosa Alvarez."),
    (DocumentType.REPAIR_ESTIMATE, "Estimate prepared for R. Alvarez."),            # Rosa Alvarez: the initial matches
])
def test_clean_documents_raise_nothing(kind, line):
    assert facts(kind, line) == ()


def test_a_photo_date_in_an_estimate_or_an_estimate_date_in_photos_is_not_checked():
    assert facts(DocumentType.DAMAGE_PHOTOS, "This estimate is dated 2024-01-01.") == ()
    assert facts(DocumentType.REPAIR_ESTIMATE, "Photo metadata: images captured on 2024-01-01.") == ()


def test_a_malformed_date_or_missing_text_does_not_crash():
    assert facts(DocumentType.REPAIR_ESTIMATE, "This estimate is dated 2024-13-45.") == ()
    docs = (SimpleNamespace(document_id="DOC-1", document_type=DocumentType.REPAIR_ESTIMATE),)
    assert document_fraud_facts(_claim(), POLICY, docs, (SimpleNamespace(document_id="DOC-1", text=None),)) == ()


def test_fewer_than_two_prior_claims_is_not_a_repeat():
    assert repeat_claims_fact(0) == repeat_claims_fact(1) == ()


def test_only_the_code_prefixes_count():
    assert code_fraud_facts(("MEDICAL_REPORT on file but injuries_reported=No", "VIN_MISMATCH: x")) == ("VIN_MISMATCH: x",)


# ---- the floor ----
def _with_contradiction(claim_id, text):
    dossier, coverage, risk, reader = chain(claim_id)
    facts_ = dossier.facts.model_copy(update={"structured_contradictions": dossier.facts.structured_contradictions + (text,)})
    return dossier.model_copy(update={"facts": facts_}), coverage, risk, reader


def test_a_code_fraud_fact_sets_a_flag_floor_on_an_otherwise_clean_claim():
    dossier, coverage, risk, reader = chain("CLM-2024-2311")
    assert outcome_floor(dossier, coverage, risk, reader).outcome is not Outcome.FLAG
    dossier, coverage, risk, reader = _with_contradiction("CLM-2024-2311", "VIN_MISMATCH: DOC-1 shows VIN X, the policy VIN is Y")
    floor = outcome_floor(dossier, coverage, risk, reader)
    assert floor.outcome is Outcome.FLAG and "Code found: VIN_MISMATCH" in floor.reasons[0]
    draft = mock_draft(dossier, coverage, risk, reader)
    assert draft.outcome is Outcome.FLAG and any(j.topic == "fraud" for j in draft.judgments)
    validate_draft(draft, dossier, coverage, risk, reader)


def test_out_of_term_deny_still_outranks_a_code_fraud_fact():
    dossier, coverage, risk, reader = _with_contradiction("CLM-2024-2822", "ESTIMATE_DATE_BEFORE_INCIDENT: x")
    assert outcome_floor(dossier, coverage, risk, reader).outcome is Outcome.DENY


def test_the_model_cannot_approve_below_a_code_fraud_floor():
    dossier, coverage, risk, reader = _with_contradiction("CLM-2024-2311", "PHOTO_DATE_BEFORE_INCIDENT: x")
    draft = mock_draft(dossier, coverage, risk, reader)
    with pytest.raises(ValueError, match="code floor is FLAG"):
        validate_draft(redraft(draft, outcome="APPROVE", route_target=None, coverage_line=coverage.coverage_line), dossier, coverage, risk, reader)


def test_the_fraud_judgment_is_added_by_code_for_a_code_fraud_fact():
    dossier, coverage, risk, reader = _with_contradiction("CLM-2024-2311", "VIN_MISMATCH: x")
    draft = mock_draft(dossier, coverage, risk, reader)
    without = redraft(draft, judgments=[j.model_dump() for j in draft.judgments if j.topic != "fraud"])
    assert any(j.topic == "fraud" for j in with_required_fraud_judgment(without, dossier, risk, reader).judgments)


# ---- citation repair in the Drafter ----
def _draft_with(citation, claim_id="CLM-2024-2311"):
    dossier, coverage, risk, reader = chain(claim_id)
    draft = mock_draft(dossier, coverage, risk, reader)
    extra = judgment("documents", citation)
    return dossier, coverage, risk, reader, draft.model_copy(update={"judgments": (*draft.judgments, extra)})


def test_a_fact_filed_as_a_claim_field_is_moved_and_counted():
    take_repairs()
    dossier, coverage, risk, reader, draft = _draft_with(Citation(source="claim_field", ref="in_force_on_incident_date"))
    fixed = repair_draft_citations(draft, dossier, coverage, record=True)
    assert (fixed.judgments[-1].citations[0].source) == "computed_fact"
    assert [r["kind"] for r in take_repairs()] == ["source_moved"]
    validate_draft(draft, dossier, coverage, risk, reader)        # validation repairs too, without counting
    assert take_repairs() == []


def test_a_clause_id_filed_as_a_field_becomes_a_clause_citation_with_coveragess_own_quote():
    dossier, coverage, risk, reader = chain("CLM-2024-2311")
    clause = next(c for c in coverage.citations if c.source == "clause")
    _, _, _, _, draft = _draft_with(Citation(source="claim_field", ref=clause.ref))
    fixed = repair_draft_citations(draft, dossier, coverage)
    cite = fixed.judgments[-1].citations[0]
    assert (cite.source, cite.ref, cite.quote) == ("clause", clause.ref, clause.quote)


def test_an_unknown_ref_is_dropped_only_when_a_valid_citation_remains():
    take_repairs()
    dossier, coverage, risk, reader = chain("CLM-2024-2311")
    draft = mock_draft(dossier, coverage, risk, reader)
    good = Citation(source="computed_fact", ref="in_force_on_incident_date")
    bad = Citation(source="claim_field", ref="made_up_field")
    both = draft.model_copy(update={"judgments": (*draft.judgments, judgment("documents", good, bad))})
    fixed = repair_draft_citations(both, dossier, coverage, record=True)
    assert fixed.judgments[-1].citations == (good,) and [r["kind"] for r in take_repairs()] == ["citation_dropped"]
    only_bad = draft.model_copy(update={"judgments": (*draft.judgments, judgment("documents", bad))})
    with pytest.raises(ValueError, match="unknown or legacy"):
        validate_draft(only_bad, dossier, coverage, risk, reader)


def test_a_document_quote_that_is_not_exact_is_never_repaired():
    dossier, coverage, risk, reader = chain("CLM-2024-2311")
    doc = str(dossier.documents.documents[0].document_id)
    draft = mock_draft(dossier, coverage, risk, reader)
    bad = draft.model_copy(update={"judgments": (*draft.judgments, judgment("documents", Citation(source="document", ref=doc, quote="not in the text at all")))})
    with pytest.raises(ValueError, match="not an exact substring"):
        validate_draft(bad, dossier, coverage, risk, reader)


# ---- Risk repair counting ----
def test_risk_repairs_are_counted_only_when_recorded():
    from claim_agents.risk import mock_risk, repair_risk_citations
    from contracts.risk import RiskCitation
    from tests.test_file_reader import fake_dossier

    take_repairs()
    dossier = fake_dossier("CLM-2024-2968")
    risk = mock_risk(dossier)
    real = risk.fraud.citations[0]
    slipped = risk.model_copy(update={"fraud": risk.fraud.model_copy(update={"citations": (
        real, RiskCitation(source="claim_field", ref="made_up_field"), RiskCitation(source="claim_field", ref="exceeds_total_loss_threshold"))})})
    repair_risk_citations(slipped, dossier)
    assert take_repairs() == []
    fixed = repair_risk_citations(slipped, dossier, record=True)
    assert {r["kind"] for r in take_repairs()} == {"citation_dropped", "source_moved"}
    assert [c.ref for c in fixed.fraud.citations] == [real.ref, "exceeds_total_loss_threshold"]


# ---- Coverage prompt table stays in step with the code mapping ----
def test_the_line_table_names_every_comprehensive_term_the_code_uses():
    table = LINE_TABLE.lower()
    for token in COMPREHENSIVE_TOKENS:
        assert token in table, token
    assert "none" in table and "collision" in table
