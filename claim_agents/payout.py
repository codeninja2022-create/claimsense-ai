"""Payout arithmetic: code only, Decimal only, APPROVE only. A model never states an amount."""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

from contracts.decision import PayoutComputation

CENT = Decimal("0.01")


def compute_payout(facts, coverage_line: str) -> PayoutComputation:
    """Gross is the repair estimate capped at ACV, or the ACV when the loss is a total loss.
    Net is the gross minus the line's deductible, never below zero."""
    deductible = {
        "collision": facts.collision_deductible_usd,
        "comprehensive": facts.comprehensive_deductible_usd,
    }.get(coverage_line)
    if deductible is None:
        raise ValueError(f"no deductible on file for the {coverage_line} line")
    acv, repair = facts.vehicle_acv_usd, facts.repair_estimate_usd
    if facts.exceeds_total_loss_threshold:
        basis, gross = "acv_total_loss", acv
    else:
        basis, gross = "repair", min(repair, acv)
    gross = gross.quantize(CENT, ROUND_HALF_UP)
    deductible = deductible.quantize(CENT, ROUND_HALF_UP)
    return PayoutComputation(
        basis=basis,
        gross_usd=gross,
        deductible_usd=deductible,
        net_usd=max(gross - deductible, Decimal("0.00")).quantize(CENT, ROUND_HALF_UP),
    )
