from dataclasses import replace
from decimal import Decimal

from craft_hunter.flipping_sources import Page
from craft_hunter.markets import MarketSnapshot, Quote
from craft_hunter.portals_history_chain import (
    check_history_page,
    extend_history,
    refresh_history_head,
)

NOW = 100_000_000


def sale(key, stamp):
    return Quote(
        "portals",
        "collection",
        "trade",
        Decimal("4.50"),
        "GRAM",
        NOW,
        source_at=stamp,
        source_stamp=str(stamp),
        native_id=str(key),
        status="completed",
        unit_price_verified=True,
    )


def page(quotes, cursor):
    return Page(MarketSnapshot("portals", "ok", tuple(quotes), rows=len(quotes)), cursor, False)


def test_verified_overlap_joins_range_and_refuses_a_gap_or_wrong_order():
    rows = [sale(i, NOW - 3600 * (i + 1)) for i in range(60)]
    first = check_history_page(page(rows[:20], "16"), NOW)
    assert first is not None
    seam = extend_history(first, None, NOW)
    assert seam.next_cursor == "16" and seam.head_at == NOW
    second = check_history_page(page(rows[15:35], "32"), NOW + 300)
    verified = extend_history(second, seam, NOW + 300)
    assert verified is not None and abs(verified.oldest - rows[34].source_at) < 0.001
    skipped = check_history_page(page(rows[20:40], "32"), NOW + 300)
    assert extend_history(skipped, seam, NOW + 300) is None
    assert check_history_page(page(rows[20:40][::-1], "32"), NOW + 300) is None
    unknown = [replace(rows[0], unit_price_verified=False), *rows[1:20]]
    assert check_history_page(page(unknown, "16"), NOW) is None


def test_refresh_head_keeps_verified_depth_only_with_observed_overlap():
    rows = [sale(i, NOW - 3600 * (i + 1)) for i in range(60)]
    head = extend_history(check_history_page(page(rows[:20], "16"), NOW), None, NOW)
    deep = extend_history(check_history_page(page(rows[16:36], "32"), NOW), head, NOW)
    newer = NOW + 600
    added = [sale("new1", NOW + 500), sale("new2", NOW + 400)]
    new_head = check_history_page(page(added + rows[:18], "16"), newer)
    rebased = refresh_history_head(new_head, deep, newer)
    assert rebased.head_at == newer and rebased.oldest == deep.oldest
    assert rebased.tail == deep.tail and rebased.next_cursor == "34"
    resumed = extend_history(check_history_page(page(rows[32:52], "50"), newer), rebased, newer)
    assert resumed is not None and resumed.oldest < deep.oldest
    displaced = check_history_page(page(added + rows[5:23], "16"), newer)
    assert refresh_history_head(displaced, deep, newer) is None
