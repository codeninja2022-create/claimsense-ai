"""D-021 (code floor when agents are unavailable) and D-022 (confident not-carried DENY): unit tests, no database."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from claim_agents.coverage_line import confident_line
from claim_agents.decision_drafter import outcome_floor
from claim_agents.orchestrator import code_floor_recommendation, fallback_recommendation
from contracts.common import Provenance
from contracts.decision import Outcome, Recommendation, RouteTarget
from tests.test_decision_drafter import chain


def claim(incident_type, description, damage=""):
    return SimpleNamespace(incident_type=incident_type, incident_description=description, damage_description=damage)


# The golden CARR (DENY) and AMB (coverage_review) incident wording.
CONFIDENT = [
    ("Hail damage", "Hailstorm damaged the roof and hood of the car parked outside.", "comprehensive"),
    ("Flood damage", "Car parked in a low area was flooded during a flash flood.", "comprehensive"),
    ("Theft recovery", "Car was stolen from the street overnight and recovered by police two days later.", "comprehensive"),
    ("Vandalism", "Car was vandalized while parked outside overnight.", "comprehensive"),
    ("Garage fire", "Fire started in a garage where the car was parked and damaged the car.", "comprehensive"),
    ("Rear-end collision", "Rear-ended by another driver while stopped at a light.", "collision"),
    ("Backing accident", "Backed into a concrete pillar in a parking garage.", "collision"),
]
AMBIGUOUS = [
    ("Animal strike", "Swerved to avoid a deer and hit a utility pole."),
    ("Storm damage", "A tree fell on the car while driving through a storm."),
    ("Flood damage", "Drove into a flooded underpass and struck the curb."),
    ("Unknown object strike", "An unknown object struck the windshield on the highway."),
    ("Theft recovery", "The stolen car was crashed by the thief before recovery."),
    ("Vandalism", "A vandal pushed the car into a pole."),
    ("Road debris damage", "Road debris, not a pothole, caused a tire blowout."),
    ("Wind damage", "The car was hit by a shopping cart carried by the wind."),
]


@pytest.mark.parametrize("label, text, line", CONFIDENT)
def test_unambiguous_type_without_a_second_cause_is_confident(label, text, line):
    assert confident_line(claim(label, text)) == line


@pytest.mark.parametrize("label, text", AMBIGUOUS)
def test_second_cause_wording_or_unlisted_types_are_not_confident(label, text):
    assert confident_line(claim(label, text)) is None


def test_edge_cases_are_not_confident():
    assert confident_line(claim("Single-vehicle accident", "Drifted into a median barrier.")) is None   # no line named
    assert confident_line(claim("Hail and collision", "Hail then a crash.")) is None                     # both lines named
    assert confident_line(claim("Rear-end collision", "Rear-ended; the car then caught fire.")) is None   # narrative points at the other line
    assert confident_line(claim("Hail damage", "Hail dented the hood.", "Windshield struck by a branch")) is None   # second cause in the damage text


def not_carried_hail():
    dossier, coverage, risk, reader = chain("CLM-2024-2019")   # hail, comprehensive not carried
    return dossier, coverage, risk, reader


def test_code_only_floor_denies_a_confident_line_not_carried_without_any_agent():
    dossier, *_ = not_carried_hail()
    floor = outcome_floor(dossier)
    assert floor.outcome is Outcome.DENY and "comprehensive" in floor.reasons[0]


def test_code_only_floor_will_not_deny_an_ambiguous_line_it_sends_to_coverage_review():
    dossier, *_ = not_carried_hail()
    vague = dossier.model_copy(update={"claim": dossier.claim.model_copy(update={
        "incident_type": "Animal strike", "incident_description": "Swerved to avoid a deer and hit a utility pole."})})
    floor = outcome_floor(vague)
    assert (floor.outcome, floor.route_target) == (Outcome.ROUTE, RouteTarget.COVERAGE_REVIEW)


def test_with_coverage_present_a_vague_line_not_carried_still_routes_to_coverage_review():
    dossier, coverage, risk, reader = not_carried_hail()
    vague = dossier.model_copy(update={"claim": dossier.claim.model_copy(update={
        "incident_type": "Storm damage", "incident_description": "A tree fell on the car."})})
    coverage = coverage.model_copy(update={"coverage_line": "collision"})
    assert outcome_floor(vague, coverage, risk, reader).route_target is RouteTarget.COVERAGE_REVIEW


def test_code_floor_recommendation_is_labelled_code_and_never_approve():
    dossier, *_ = not_carried_hail()
    rec = code_floor_recommendation(dossier, "run-1", "coverage: boom", ())
    assert rec.generated_by is Provenance.CODE and rec.outcome is Outcome.DENY and rec.payout is None and rec.judgments == ()
    assert rec.reasoning.startswith("AI agents unavailable; decided from code facts.")
    Recommendation.model_validate(rec.model_dump(mode="json"))     # round-trips through the contract

    ok, *_ = chain("CLM-2024-2895")                                # APPROVE floor
    assert code_floor_recommendation(ok, "run-2", "boom", ()) is None
    fb = fallback_recommendation(ok, "run-2", "boom", ())
    assert fb.generated_by is Provenance.DETERMINISTIC_FALLBACK and fb.route_target is RouteTarget.MANUAL_REVIEW


def test_contract_refuses_a_code_recommendation_that_approves_or_carries_judgments():
    dossier, *_ = not_carried_hail()
    rec = code_floor_recommendation(dossier, "run-1", "boom", ())
    data = rec.model_dump(mode="json")
    with pytest.raises(ValueError, match="never APPROVE"):
        Recommendation.model_validate({**data, "outcome": "APPROVE", "route_target": None, "payout": None})
    with pytest.raises(ValueError, match="never APPROVE"):
        Recommendation.model_validate({**data, "outcome": "ROUTE", "route_target": "manual_review"})
