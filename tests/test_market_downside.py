from decimal import Decimal
from types import SimpleNamespace

from craft_hunter.flipping_valuation import historical_downside
from craft_hunter.purchase import cashflow


def test_downside_uses_exact_empirical_price_and_current_costs():
    rate = Decimal("0.02")
    entry, expected, low, reserve = map(Decimal, ("10", "15", "8", "0.7"))
    assessment = SimpleNamespace(
        ask=SimpleNamespace(price=entry),
        resale=SimpleNamespace(
            forecast=SimpleNamespace(risk_reserve=reserve),
            cashflow=cashflow(entry, expected, Decimal(0), expected * rate, reserve),
            exit_price=expected,
        ),
        comparisons=(SimpleNamespace(level="A", days=7, supported=True, price_low=low),),
        seller_rate=rate,
    )
    flow = historical_downside(assessment)
    assert flow.profit == Decimal("-2.86")
    assessment.comparisons[0].level = "B"
    assert historical_downside(assessment) is None
    assessment.comparisons[0].level = "A"
    assessment.seller_rate = None
    assert historical_downside(assessment) is None
