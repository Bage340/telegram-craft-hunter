"""Check each observed Portals sale page and join anchored offset pages."""

from dataclasses import dataclass
from math import isfinite, nextafter

from .market_history import DAY, sale_identity

OVERLAP = 4
SIZE = 20


@dataclass(frozen=True)
class HistoryPage:
    keys: tuple[str, ...]
    oldest: float
    next_cursor: str | None


@dataclass(frozen=True)
class HistoryChain:
    tail: tuple[str, ...]
    oldest: float
    head_at: float
    next_cursor: str | None


def check_history_page(page, started):
    result = page.snapshot
    rows = result.quotes
    complete = (
        bool(rows)
        and result.rows == len(rows)
        and 1 <= len(rows) <= SIZE
        and not result.excluded_bundle_rows
        and not result.excluded_unknown_sales
        and (page.terminal or len(rows) == SIZE)
    )
    if not complete or any(
        not quote.unit_price_verified
        or quote.source_at is None
        or not isfinite(quote.source_at)
        or not started - 32 * DAY <= quote.source_at <= started
        for quote in rows
    ):
        return None
    dates = [quote.source_at for quote in rows]
    keys = tuple(sale_identity(quote) for quote in rows)
    if len(set(keys)) != len(keys) or dates != sorted(dates, reverse=True):
        return None
    # A full page can end in the middle of several sales with the same timestamp.
    oldest = dates[-1] if page.terminal else nextafter(dates[-1], float("inf"))
    return HistoryPage(keys, oldest, page.next_cursor)


def extend_history(page, earlier, started):
    if earlier is not None:
        tail = earlier.tail
        if len(tail) != OVERLAP or page.oldest >= earlier.oldest:
            return None
        if not any(
            page.keys[i : i + len(tail)] == tail for i in range(len(page.keys) - len(tail) + 1)
        ):
            return None
    return HistoryChain(
        page.keys[-OVERLAP:], page.oldest, earlier.head_at if earlier else started, page.next_cursor
    )
