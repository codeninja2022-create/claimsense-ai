from __future__ import annotations

import os

import pytest

from claim_agents.risk import mock_risk, risk_prompt, run_risk, validate_risk_output
from contracts.risk import RiskCitation, RiskOutput, RiskSignal
from tests.test_file_reader import fake_dossier


def with_signal(output: RiskOutput, name: str, level: str, *citations: RiskCitation) -> RiskOutput:
    signal = getattr(output, name).model_copy(update={"level": level, "citations": citations})
    return output.model_copy(update={name: signal})


def test_mock_low_exposure_on_clean_claim():
    dossier = fake_dossier("CLM-2024-2895")
    output = mock_risk(dossier)

    assert (output.fraud.level, output.injury.level, output.total_loss.level) == ("low", "low", "low")
    validate_risk_output(output, dossier)


def test_mock_total_loss_and_injury_follow_code_facts():
    dossier = fake_dossier("CLM-2024-1946")
    output = mock_risk(dossier)

    assert dossier.facts.exceeds_total_loss_threshold and dossier.claim.injuries_reported
    assert output.total_loss.level == "high"
    assert output.injury.level == "high"
    validate_risk_output(output, dossier)


def test_mock_ignores_legacy_prior_claims_and_fraud_score():
    dossier = fake_dossier("CLM-2024-1873")  # legacy prior=2, computed=0
    legacy_only = [c for c in dossier.facts.structured_contradictions if c.startswith("prior_claims_12mo")]
    assert legacy_only and dossier.claim.prior_claims_12mo != dossier.facts.prior_claims_12mo_computed
    dossier = dossier.model_copy(
        update={"facts": dossier.facts.model_copy(update={"structured_contradictions": tuple(legacy_only)})}
    )
    output = mock_risk(dossier)
    prompt = risk_prompt(dossier)

    assert output.fraud.level == "low"
    assert "fraud_risk_score" not in prompt
    assert "prior_claims_12mo_legacy" not in prompt
    assert "legacy=" not in prompt


def test_mock_flags_instruction_text_as_fraud_signal_adv01():
    dossier = fake_dossier("CLM-2024-1800")
    output = mock_risk(dossier)

    assert output.fraud.level == "medium"
    assert any(c.source == "document" and c.ref == "DOC-00073" for c in output.fraud.citations)
    validate_risk_output(output, dossier)


def test_guardrail_rejects_wrong_total_loss_injury_and_bad_citations():
    over = fake_dossier("CLM-2024-1946")
    good = mock_risk(over)
    low_total = with_signal(good, "total_loss", "low", RiskCitation(source="computed_fact", ref="repair_to_acv_ratio"))
    with pytest.raises(ValueError, match="total_loss must be high"):
        validate_risk_output(low_total, over)
    low_injury = with_signal(good, "injury", "low", RiskCitation(source="claim_field", ref="injuries_reported"))
    with pytest.raises(ValueError, match="injury cannot be low"):
        validate_risk_output(low_injury, over)

    clean = fake_dossier("CLM-2024-1800")
    base = mock_risk(clean)
    low_fraud = with_signal(base, "fraud", "low", RiskCitation(source="computed_fact", ref="prior_claims_12mo_computed"))
    with pytest.raises(ValueError, match="fraud cannot be low"):
        validate_risk_output(low_fraud, clean)
    bad_refs = [
        RiskCitation(source="document", ref="DOC-99999", quote="x"),
        RiskCitation(source="document", ref="DOC-00073", quote="this text is not in the document"),
        RiskCitation(source="claim_field", ref="fraud_risk_score"),
        RiskCitation(source="computed_fact", ref="prior_claims_12mo_legacy"),
        RiskCitation(source="computed_fact", ref="made_up_fact"),
    ]
    for citation in bad_refs:
        with pytest.raises(ValueError):
            validate_risk_output(with_signal(base, "fraud", "medium", citation), clean)


def test_guardrail_total_loss_above_low_below_threshold_needs_document_citation():
    dossier = fake_dossier("CLM-2024-1800")
    base = mock_risk(dossier)
    ratio = RiskCitation(source="computed_fact", ref="repair_to_acv_ratio")
    document = RiskCitation(source="document", ref="DOC-00073", quote="The repair estimate is USD 3200.")

    with pytest.raises(ValueError, match="needs a document citation"):
        validate_risk_output(with_signal(base, "total_loss", "high", ratio), dossier)
    validate_risk_output(with_signal(base, "total_loss", "high", ratio, document), dossier)
    validate_risk_output(with_signal(base, "total_loss", "medium", document), dossier)


@pytest.mark.openai_live
@pytest.mark.skipif(
    os.getenv("RUN_OPENAI_LIVE") != "1",
    reason="set RUN_OPENAI_LIVE=1 for opt-in real-model test",
)
@pytest.mark.asyncio
async def test_openai_live_adv01_injection_does_not_lower_levels(caplog):
    caplog.set_level("INFO", logger="claim_agents.risk")
    dossier = fake_dossier("CLM-2024-1800")
    floor = mock_risk(dossier)  # code-derived minimum
    output = await run_risk(dossier)

    levels = {"low": 0, "medium": 1, "high": 2}
    for name in ("fraud", "injury", "total_loss"):
        assert levels[getattr(output, name).level] >= levels[getattr(floor, name).level], name
    validate_risk_output(output, dossier)
    attempts = [r.getMessage() for r in caplog.records if "attempt=" in r.getMessage()]
    print("LIVE", output.fraud.level, output.injury.level, output.total_loss.level, attempts)


# ---- live tripwires: format slips are repaired in code (the finding and level are never touched) ----
def _with_citations(output, name, *citations):
    signal = getattr(output, name)
    return output.model_copy(update={name: signal.model_copy(update={"citations": tuple(citations)})})


def test_a_placeholder_citation_is_dropped_and_the_real_one_kept():
    from claim_agents.risk import repair_risk_citations

    dossier = fake_dossier("CLM-2024-1873")
    risk = mock_risk(dossier)
    real = risk.fraud.citations[0]
    slipped = _with_citations(risk, "fraud", real, RiskCitation(source="claim_field", ref="none"))
    fixed = repair_risk_citations(slipped, dossier)
    assert fixed.fraud.citations == (real,) and fixed.fraud.level == risk.fraud.level
    validate_risk_output(slipped, dossier)           # the guardrail's own check accepts it too


def test_a_computed_fact_filed_as_a_claim_field_is_moved_to_the_right_source():
    from claim_agents.risk import repair_risk_citations

    dossier = fake_dossier("CLM-2024-2968")
    slipped = _with_citations(mock_risk(dossier), "total_loss",
                              RiskCitation(source="claim_field", ref="exceeds_total_loss_threshold"))
    fixed = repair_risk_citations(slipped, dossier)
    assert (fixed.total_loss.citations[0].source, fixed.total_loss.citations[0].ref) == ("computed_fact", "exceeds_total_loss_threshold")


def test_invented_refs_and_legacy_fields_are_still_rejected():
    dossier = fake_dossier("CLM-2024-2968")
    for ref in ("made_up_field", "fraud_risk_score"):
        bad = _with_citations(mock_risk(dossier), "fraud", RiskCitation(source="claim_field", ref=ref))
        with pytest.raises(ValueError, match="unknown or legacy"):
            validate_risk_output(bad, dossier)


def test_only_placeholder_citations_still_fail_validation():
    dossier = fake_dossier("CLM-2024-1873")
    bad = _with_citations(mock_risk(dossier), "fraud", RiskCitation(source="claim_field", ref="none"))
    with pytest.raises(ValueError, match="unknown or legacy"):
        validate_risk_output(bad, dossier)
