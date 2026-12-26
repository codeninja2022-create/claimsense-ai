from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

import pytest

from claim_agents.payout import compute_payout
from tests.test_file_reader import fake_dossier


def facts(**kw):
    base = dict(
        vehicle_acv_usd=Decimal("24500.00"), repair_estimate_usd=Decimal("9200.00"),
        collision_deductible_usd=Decimal("500.00"), comprehensive_deductible_usd=Decimal("250.00"),
        exceeds_total_loss_threshold=False,
    )
    return SimpleNamespace(**{**base, **kw})


def test_repair_minus_deductible_on_real_claim_2895():
    f = fake_dossier("CLM-2024-2895").facts
    payout = compute_payout(f, "comprehensive")
    assert (payout.basis, payout.gross_usd, payout.deductible_usd, payout.net_usd) == (
        "repair", Decimal("9200.00"), Decimal("500.00"), Decimal("8700.00"))


def test_repair_is_capped_at_acv():
    payout = compute_payout(facts(repair_estimate_usd=Decimal("30000.00")), "collision")
    assert payout.gross_usd == Decimal("24500.00") and payout.net_usd == Decimal("24000.00")


def test_total_loss_pays_acv_minus_deductible():
    payout = compute_payout(facts(exceeds_total_loss_threshold=True, repair_estimate_usd=Decimal("20000.00")), "collision")
    assert (payout.basis, payout.gross_usd, payout.net_usd) == ("acv_total_loss", Decimal("24500.00"), Decimal("24000.00"))


def test_deductible_larger_than_gross_gives_zero():
    payout = compute_payout(facts(repair_estimate_usd=Decimal("300.00")), "collision")
    assert payout.net_usd == Decimal("0.00")


def test_uses_the_chosen_lines_deductible_and_rejects_missing_one():
    assert compute_payout(facts(), "comprehensive").deductible_usd == Decimal("250.00")
    with pytest.raises(ValueError, match="no deductible"):
        compute_payout(facts(collision_deductible_usd=None), "collision")


def test_rounding_is_half_up_and_stays_decimal():
    payout = compute_payout(facts(repair_estimate_usd=Decimal("1000.005")), "collision")
    assert payout.gross_usd == Decimal("1000.01") and isinstance(payout.net_usd, Decimal)
