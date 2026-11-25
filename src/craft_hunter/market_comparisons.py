"""Independent price distributions for explicitly matched market cohorts."""

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
from statistics import median

from .market_history import DAY, DISPLAY_SALE_DAYS
from .purchase import money
from .valuation import classify_number

WINDOWS = (7, 14, 30)
MIN_GIFTS = {"A": 3, "B": 5, "C": 8, "D": 14}


@dataclass(frozen=True)
class ComparisonWindow:
    level: str
    days: int
    sales: int
    gifts: int
    sale_days: int
    mean: Decimal | None
    median: Decimal | None
    conservative: Decimal | None
    median_low: Decimal | None
    median_high: Decimal | None
    price_low: Decimal | None
    price_high: Decimal | None
    same_symbol_gifts: int
    same_number_gifts: int
    sale_mean: Decimal | None = None

    @property
    def supported(self):
        return self.gifts >= MIN_GIFTS[self.level] and self.sale_days >= 2


def _group_keys(traits, number):
    model, backdrop, symbol = (traits.get(key) for key in ("model", "backdrop", "symbol"))
    return {
        "A": ("A", model, backdrop, symbol, number)
        if model and backdrop and symbol and number != "UNKNOWN"
        else None,
        "B": ("B", model, backdrop) if model and backdrop else None,
        "C": ("C", model) if model else None,
        "D": ("D",),
    }


@lru_cache(maxsize=256)
def _median_interval_rank(size):
    # Equal tails for an exact two-sided 90% order-statistic interval.
    total, tail, term = 1 << size, 1, 1
    rank = 0
    while rank < size // 2 and 20 * tail <= total:
        rank += 1
        term = term * (size - rank + 1) // rank
        tail += term
    return rank


def _summarize(level, days, rows, symbol, number):
    representatives = {}
    for stamp, amount, _, _, gift in rows:
        key = (amount, -stamp)
        if gift not in representatives or key < representatives[gift]:
            representatives[gift] = key
    prices = sorted(price for price, _ in representatives.values())
    count = len(prices)
    rank = _median_interval_rank(count)
    sale_days = {int(-stamp // DAY) for _, stamp in representatives.values()}
    return ComparisonWindow(
        level,
        days,
        len(rows),
        count,
        len(sale_days),
        sum(prices) / count if count else None,
        median(prices) if count else None,
        prices[(count - 1) // 4] if count >= 3 else None,
        prices[rank - 1] if rank and len(sale_days) >= 3 else None,
        prices[-rank] if rank and len(sale_days) >= 3 else None,
        prices[(count - 1) // 10] if count >= 10 else None,
        prices[9 * (count - 1) // 10] if count >= 10 else None,
        len({row[4] for row in rows if symbol and row[2] == symbol}),
        len({row[4] for row in rows if number != "UNKNOWN" and row[3] == number}),
        sum(row[1] for row in rows) / len(rows)
        if rows and level == "A" and days in DISPLAY_SALE_DAYS
        else None,
    )


class ComparisonIndex:
    """One market, collection and currency from the verified sale store."""

    def __init__(self, history, *, now):
        self.now = now
        self.groups = defaultdict(list)
        for stamp, price, traits, _, number, gift in history:
            if not gift or not now - 30 * DAY <= stamp <= now or not money(price, positive=True):
                continue
            number_class = classify_number(number, now=now).pattern_class
            row = stamp, price, traits.get("symbol"), number_class, gift
            for group in _group_keys(traits, number_class).values():
                if group is not None:
                    self.groups[group].append(row)

    def profile(self, quote, *, days=WINDOWS, excluding_gift=None):
        traits = dict(quote.attributes)
        number = classify_number(quote.gift_number, now=self.now).pattern_class
        return tuple(
            _summarize(
                level,
                days_back,
                [
                    row
                    for row in self.groups.get(key, ())
                    if row[0] >= self.now - days_back * DAY and row[4] != excluding_gift
                ],
                traits.get("symbol"),
                number,
            )
            for level, key in _group_keys(traits, number).items()
            for days_back in days
        )

    def best(self, quote, *, excluding_gift=None):
        return best_comparison(self.profile(quote, days=(7,), excluding_gift=excluding_gift))


def best_comparison(windows):
    return next((row for row in windows if row.days == 7 and row.supported), None)


def hierarchical_floor(windows):
    """Cap the selected lower quartile by the next supported broader cohort."""
    supported = [row for row in windows if row.days == 7 and row.supported]
    if not supported:
        return None
    return min(row.conservative for row in supported[:2])
