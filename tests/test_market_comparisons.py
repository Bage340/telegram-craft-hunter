from decimal import Decimal

from craft_hunter.market_comparisons import ComparisonIndex
from craft_hunter.market_history import DAY
from craft_hunter.markets import Quote

NOW = 100 * DAY
TRAITS = (("model", "M"), ("backdrop", "Black"), ("symbol", "S"))
ASK = Quote("portals", "col", "ask", Decimal(2), "GRAM", NOW, attributes=TRAITS, gift_number=6259)


def sale(gift, price, *, age=1, model="M", backdrop="Black", symbol="S", number=6259):
    return (
        NOW - age * DAY,
        Decimal(price),
        {"model": model, "backdrop": backdrop, "symbol": symbol},
        "NATIVE_ID",
        number,
        gift,
    )


def test_levels_keep_independent_gifts_and_window_boundaries():
    rows = (
        sale("exact", 8),
        sale("exact", 16, age=2),
        sale("symbol", 12, symbol="other"),
        sale("number", 15, number=1),
        sale("background", 20, backdrop="Red"),
        sale("market", 25, model="other"),
        sale("edge", 40, age=7),
        sale("fourteen", 50, age=14),
        sale("thirty", 60, age=30),
        sale("old", 200, age=31),
        sale("future", 1, age=-1),
    )
    windows = ComparisonIndex(rows, now=NOW).profile(ASK)
    week = {window.level: window for window in windows if window.days == 7}
    assert [(week[key].sales, week[key].gifts) for key in "ABCD"] == [
        (3, 2),
        (5, 4),
        (6, 5),
        (7, 6),
    ]
    assert week["A"].median == Decimal(24)
    assert week["B"].same_symbol_gifts == 3
    assert week["B"].same_number_gifts == 3
    assert [row.gifts for row in windows if row.level == "A"] == [2, 3, 4]


def test_weak_mix_remains_diagnostic_and_uncertainty_is_explicit():
    rows = tuple(sale(f"g{n}", 8 + n % 3, age=1 + n % 4, symbol="other") for n in range(10))
    index = ComparisonIndex(rows, now=NOW)
    best = index.best(ASK)
    assert best.level == "B" and best.gifts == 10
    assert best.conservative <= best.median
    assert best.median_low <= best.median <= best.median_high
    assert index.best(ASK, excluding_gift="g0").gifts == 9


def test_watchlist_candidates_are_private_weak_evidence_and_off_by_default(tmp_path):
    from dataclasses import replace
    from uuid import UUID

    from craft_hunter.flipping_market_screen import MarketScreen
    from craft_hunter.flipping_valuation import assess, best_paper_route, make_policy
    from craft_hunter.market_history import SaleStore

    ask = replace(
        ASK,
        native_id=str(UUID(int=700)),
        single_gift=True,
        self_owned=False,
        unlocked=True,
        fiat_in_progress=False,
    )
    rows = tuple(sale(f"gift-{n}", 10, age=1 + n % 3, symbol="other") for n in range(8))
    evidence = ComparisonIndex(rows, now=NOW).profile(ask)
    result = assess(ask, (), Decimal(".02"), (), make_policy(), now=NOW, comparisons=evidence)
    assert best_paper_route(result)[1] is None
    with SaleStore(tmp_path / "sales.sqlite3") as sales:
        disabled = MarketScreen(None, sales)
        assert disabled._decisions(result, None, NOW) == []
        assert disabled.summary()["watchlist"] == {
            "candidates": 1,
            "by_level": {"B": 1},
            "recent": [],
        }
        enabled = MarketScreen(None, sales, watchlist_enabled=True)
        [(market, listing, category, _, payload)] = enabled._decisions(result, None, NOW)
        assert (market, listing, category) == ("portals", ask.native_id, "WATCHLIST")
        assert "Цена ниже квартиля" in enabled.summary()["watchlist"]["recent"][0]["reason"]
        assert "profit" not in payload and "roi" not in payload
