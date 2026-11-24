from dataclasses import replace
from decimal import Decimal

from craft_hunter.market_history import SaleWindow
from craft_hunter.resale_evidence import estimate_resale

D = Decimal
NOW = 1000000.0


def observed():
    return SaleWindow(
        7,
        "PARTIAL",
        24,
        count=24,
        median=D("15"),
        conservative_exit=D("13"),
        exact=22,
        distinct_exact=16,
        linked_sales=5,
        median_listed_seconds=5800,
        independent_median=D("15"),
        sale_days=5,
        newest_exact_at=NOW - 3600,
        listed_low_seconds=4500,
        listed_high_seconds=8200,
    )


def test_partial_resale_uses_fresh_demonstrated_sample_fee_and_risk_reserve():
    base = estimate_resale((observed(),), D("8"), D(".02"), now=NOW)
    assert base.price == D("13") and base.risk_reserve == D("1")
    assert base.can_check_competition and base.evidence == "ROBUST_SAMPLE"
    assert base.cashflow.profit == D("3.74")
    capped = estimate_resale((observed(),), D("8"), D(".02"), now=NOW, floor=D("11"))
    assert capped.price == D("11") and capped.cashflow.profit == D("1.78")
    thin = estimate_resale((replace(observed(), sale_days=1),), D("8"), D(".02"), now=NOW)
    assert thin.cashflow is not None
    assert not thin.can_check_competition
    assert thin.evidence == "RESEARCH_SAMPLE"
