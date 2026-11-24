"""Evidence and conservative cash flow for Portals resale research."""

from dataclasses import dataclass
from decimal import Decimal, DecimalException
from statistics import median as sample_median

from .purchase import Cashflow, cashflow, money

ZERO = Decimal(0)
DAY_SECONDS = 86400


@dataclass(frozen=True)
class ResaleEvidence:
    evidence: str
    price: Decimal | None = None
    historical_floor: Decimal | None = None
    seller_fee: Decimal | None = None
    risk_reserve: Decimal | None = None
    cashflow: Cashflow | None = None
    sample: int = 0
    linked_sales: int = 0
    median_seconds: float | None = None
    low_seconds: float | None = None
    high_seconds: float | None = None
    can_check_competition: bool = False
    reason: str = ""


def independent_matches(window):
    if window is None:
        return 0
    return window.distinct_exact if window.distinct_exact is not None else window.exact


def _evidence(week, size, linked, now):
    if "PRICE_OUTLIER" in week.flags:
        return "RESEARCH_SAMPLE"
    if week.coverage == "COVERED_REPLAY":
        return "COVERED_HISTORY"
    recent = week.newest_exact_at is not None and 0 <= now - week.newest_exact_at <= 2 * DAY_SECONDS
    if size >= 14 and linked >= 4 and week.sale_days >= 4 and recent:
        return "ROBUST_SAMPLE"
    return "RESEARCH_SAMPLE"


def _timing(week, gross):
    if week.priced_durations is None:
        return (
            week.linked_sales,
            week.median_listed_seconds,
            week.listed_low_seconds,
            week.listed_high_seconds,
        )
    durations = sorted(seconds for price, seconds in week.priced_durations if price >= gross)
    count = len(durations)
    if count < 3:
        return count, sample_median(durations) if durations else None, None, None
    return (
        count,
        sample_median(durations),
        durations[(count - 1) // 4],
        durations[3 * (count - 1) // 4],
    )


def estimate_resale(windows, ask_price, rate, *, now, floor=None):
    week = next((window for window in windows if window.days == 7), None)
    baseline = week.conservative_exit if week else None
    if not money(baseline, positive=True):
        reason = "RESALE_TOO_FEW_EXACT" if week and week.observed else "SALES_UNAVAILABLE"
        return ResaleEvidence("UNAVAILABLE", reason=reason)
    if not money(rate) or rate >= 1:
        return ResaleEvidence("UNAVAILABLE", reason="seller_rate_unverified")
    if floor is not None and not money(floor, positive=True):
        return ResaleEvidence("UNAVAILABLE", reason="resale_competition_unverified")
    size = independent_matches(week)
    guards = [
        window.conservative_exit
        for window in windows
        if window.days > 7
        and independent_matches(window) >= 5
        and money(window.conservative_exit, positive=True)
    ]
    reference = min([baseline, *guards])
    gross = reference if floor is None else min(floor, reference)
    linked, duration, low, high = _timing(week, gross)
    evidence = _evidence(week, size, linked, now)
    median = week.independent_median if money(week.independent_median) else week.median
    try:
        gap = (median - baseline) / 2 if money(median) else ZERO
        reserve_rate = Decimal("0.03") if evidence == "COVERED_HISTORY" else Decimal("0.07")
        reserve = max(gross * reserve_rate, gap)
        fee = gross * rate
        flow = cashflow(ask_price, gross, ZERO, fee, reserve)
    except DecimalException:
        return ResaleEvidence("UNAVAILABLE", reason="invalid_arithmetic")
    if flow is None:
        return ResaleEvidence("UNAVAILABLE", reason="invalid_arithmetic")
    supported = (
        evidence != "RESEARCH_SAMPLE"
        and linked >= 2
        and size >= 3
        and duration is not None
        and duration >= 0
    )
    return ResaleEvidence(
        evidence,
        gross,
        baseline,
        fee,
        reserve,
        flow,
        size,
        linked,
        duration,
        low,
        high,
        supported,
    )
