from decimal import Decimal
from uuid import UUID

from craft_hunter.flipping_stage6_diagnostics import Sale
from craft_hunter.flipping_stage7_models import evaluate, forecasts
from craft_hunter.market_history import DAY
from craft_hunter.markets import Quote

NOW = 40 * DAY
TRAITS = {"model": "Bear", "backdrop": "Blue", "symbol": "Moon"}
GIFT = str(UUID(int=42))


def sale(gift, days, *, price=5, received=None, traits=TRAITS):
    stamp = NOW - days * DAY
    return Sale(
        "portals",
        "c",
        "GRAM",
        stamp,
        received if received is not None else stamp + 1,
        Decimal(price),
        traits,
        "NATIVE_ID",
        1297,
        gift,
    )


def ask(gift=GIFT, stamp=NOW):
    return Quote(
        "portals",
        "c",
        "ask",
        Decimal(4),
        "GRAM",
        stamp,
        native_id=gift,
        attributes=tuple(TRAITS.items()),
        gift_number=1297,
        self_owned=False,
        unlocked=True,
        single_gift=True,
        fiat_in_progress=False,
    )


def test_window_uses_independent_gifts_and_excludes_late_receipts_and_target():
    rows = [
        sale("a", 1),
        sale("a", 2),
        sale("b", 4),
        sale("c", 8),
        sale("delayed", 1, received=NOW),
        sale("future", -1),
        sale(GIFT, 2),
    ]
    result = forecasts(rows, ask())
    assert result == {
        "MODEL_30": (Decimal(5), Decimal(5)),
        "MODEL_BACKDROP_SHRINK_30": (Decimal(5), Decimal(5)),
    }


def test_evaluation_counts_only_observed_linked_proxy_outcomes():
    second_gift = str(UUID(int=43))
    rows = [
        sale("a", 6),
        sale("b", 4),
        sale("c", 2),
        sale(GIFT, -0.5, price=4),
        sale(second_gift, -0.5, price=5, received=NOW + 3 * DAY),
    ]
    report = evaluate(rows, [ask(), ask(second_gift)], as_of=NOW + 2 * DAY)
    proxy = report["gross_ask_proxy_24h"]
    assert proxy["matured_asks"] == 2
    assert proxy["linked_sales"] == 1
    assert proxy["models"]["MODEL_7"] == {
        "unknown": 1,
        "false_positive": 1,
        "true_positive": 0,
    }


def test_proxy_rejects_outcome_with_same_id_but_unmatched_traits():
    rows = [
        sale("a", 6),
        sale("b", 4),
        sale("c", 2),
        sale(GIFT, -0.5)._replace(number=3197),
    ]
    proxy = evaluate(rows, [ask()], as_of=NOW + 2 * DAY)["gross_ask_proxy_24h"]
    assert proxy["linked_sales"] == 0
    assert proxy["models"]["MODEL_7"]["unknown"] == 1
