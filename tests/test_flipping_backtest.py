from decimal import Decimal

from craft_hunter.flipping_backtest import replay
from craft_hunter.market_history import DAY


def test_walk_forward_excludes_labels_that_arrived_later_and_the_same_gift():
    base = 100 * DAY
    traits = {"model": "M", "backdrop": "Black", "symbol": "S"}

    def row(gift, sold, received):
        return (
            "portals",
            "col",
            "GRAM",
            sold,
            received,
            Decimal(10),
            traits,
            "NATIVE_ID",
            6259,
            gift,
        )

    prefix = [
        row("g1", base - 3 * DAY, base - 3 * DAY),
        row("g2", base - 2 * DAY, base - 2 * DAY),
        row("g3", base - DAY, base + DAY),
    ]
    assert replay(prefix + [row("g4", base, base)])["models"] == {}
    modeled = replay(prefix + [row("g4", base, base)], receipt_cutoff=False)
    assert modeled["models"]["A"]["forecasts"] == 1
    assert modeled["models"]["A"]["median_absolute_pct_error"] == 0
    assert replay(prefix + [row("g1", base, base)], receipt_cutoff=False)["models"] == {}
