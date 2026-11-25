"""Offline calibration for the fixed seven-day comparison rule."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal
from math import sqrt
from statistics import median

from .market_comparisons import ComparisonWindow
from .market_history import DAY

LEVELS = ("A", "B", "C", "D")
SPLITS = ("cold_start", "development", "holdout")
REVIEW_CRITERIA = {
    "forecasts": 100,
    "sale_days": 7,
    "collections": 3,
    "empirical_price_bands": 100,
    "max_median_absolute_pct_error": 20,
    "max_floor_overshoot_upper95_pct": 30,
    "min_price_band_coverage_lower95_pct": 70,
}


def _wilson_bound(successes, count, *, upper):
    if not count:
        return None
    z = 1.6448536269514722  # One-sided 95% nominal bound for a binomial proportion.
    fraction = successes / count
    center = fraction + z**2 / (2 * count)
    radius = z * sqrt(fraction * (1 - fraction) / count + z**2 / (4 * count**2))
    bound = (center + (radius if upper else -radius)) / (1 + z**2 / count)
    return 100 * min(1.0, max(0.0, bound))


def metrics(rows):
    count = len(rows)
    errors = [abs(point / actual - 1) * 100 for point, _, actual, _, _ in rows]
    median_over = sum(point > actual for point, _, actual, _, _ in rows)
    floor_over = sum(floor > actual for _, floor, actual, _, _ in rows)
    bands = [low <= actual <= high for _, _, actual, low, high in rows if low is not None]
    return {
        "forecasts": count,
        "median_absolute_pct_error": round(float(median(errors)), 2) if count else None,
        "mean_absolute_pct_error": round(float(sum(errors) / count), 2) if count else None,
        "median_above_realized_pct": round(100 * median_over / count, 2) if count else None,
        "conservative_above_realized": floor_over,
        "conservative_above_realized_pct": round(100 * floor_over / count, 2) if count else None,
        "floor_overshoot_upper95_pct": _wilson_bound(floor_over, count, upper=True),
        "empirical_price_bands": len(bands),
        "realized_within_band_pct": round(100 * sum(bands) / len(bands), 2) if bands else None,
        "price_band_coverage_lower95_pct": _wilson_bound(sum(bands), len(bands), upper=False),
    }


@dataclass(frozen=True)
class _Forecast:
    collection: str
    sold: float
    window: ComparisonWindow
    actual: Decimal
    selected_floor: Decimal | None


def _forecast_metrics(forecasts, *, selected=False):
    rows = [
        (
            f.window.median,
            f.selected_floor if selected else f.window.conservative,
            f.actual,
            f.window.price_low,
            f.window.price_high,
        )
        for f in forecasts
    ]
    return {
        **metrics(rows),
        "sale_days": len({int(f.sold // DAY) for f in forecasts}),
        "collections": len({f.collection for f in forecasts}),
    }


def _sample_band(size):
    for ceiling, label in ((4, "3-4"), (7, "5-7"), (13, "8-13"), (29, "14-29")):
        if size <= ceiling:
            return label
    return "30+"


def _review_reasons(stat):
    reasons = [
        "too_few_" + key
        for key in ("forecasts", "sale_days", "collections", "empirical_price_bands")
        if stat[key] < REVIEW_CRITERIA[key]
    ]
    if reasons:
        return reasons
    if stat["median_absolute_pct_error"] > REVIEW_CRITERIA["max_median_absolute_pct_error"]:
        reasons.append("median_error_too_high")
    if stat["floor_overshoot_upper95_pct"] > REVIEW_CRITERIA["max_floor_overshoot_upper95_pct"]:
        reasons.append("conservative_overshoot_too_high")
    if (
        stat["price_band_coverage_lower95_pct"]
        < REVIEW_CRITERIA["min_price_band_coverage_lower95_pct"]
    ):
        reasons.append("empirical_band_coverage_too_low")
    return reasons


class Calibration:
    def __init__(self, rows, *, receipt_cutoff, frozen=False):
        self.receipt_cutoff = receipt_cutoff
        self.frozen = frozen and receipt_cutoff
        self.first_source = {}
        self.labels = defaultdict(list)
        self.predictions = defaultdict(list)
        warm_targets = []
        seen = set()
        for market, collection, currency, sold, *_, gift in rows:
            group = market, collection, currency
            first = self.first_source.setdefault(group, sold)
            identity = group, gift
            if identity in seen:
                continue
            seen.add(identity)
            if sold >= first + 7 * DAY:
                warm_targets.append(sold)
        # A timestamp tie stays entirely on the later side of the boundary.
        self.holdout_start = warm_targets[7 * len(warm_targets) // 10] if warm_targets else None

    def record(self, group, sold, price, windows, primary, floor):
        if sold < self.first_source[group] + 7 * DAY:
            split = "cold_start"
        elif sold < self.holdout_start:
            split = "development"
        else:
            split = "holdout"
        self.labels[split].append((group[1], sold))
        for window in windows:
            if window.supported:
                prediction = _Forecast(
                    group[1], sold, window, price, floor if window is primary else None
                )
                self.predictions[split, window.level].append(prediction)

    def _level(self, split, level):
        forecasts = self.predictions[split, level]
        selected = [f for f in forecasts if f.selected_floor is not None]
        samples = defaultdict(list)
        for forecast in forecasts:
            samples[_sample_band(forecast.window.gifts)].append(forecast)
        collection_counts = Counter(f.collection for f in forecasts)
        return {
            **_forecast_metrics(forecasts),
            "selected_forecasts": len(selected),
            "selected": _forecast_metrics(selected, selected=True),
            "by_comparison_gifts": {key: _forecast_metrics(rows) for key, rows in samples.items()},
            "forecasts_by_collection": dict(sorted(collection_counts.items())),
        }

    def _review(self, level, splits):
        reasons = {
            name: _review_reasons(splits[name]["levels"][level]["selected"])
            for name in ("development", "holdout")
        }
        status = "UNSUPPORTED"
        if not self.receipt_cutoff or level == "D":
            status = "DIAGNOSTIC_ONLY"
        elif not any(reasons.values()):
            status = "NUMERIC_REVIEW_ONLY" if self.frozen else "DIAGNOSTIC_ONLY"
        return {"status": status, "signals_enabled": False, "reasons_by_split": reasons}

    def report(self):
        splits = {}
        for name in SPLITS:
            labels = self.labels[name]
            dates = [sold for _, sold in labels]
            splits[name] = {
                "labels": len(labels),
                "earliest_source_at": min(dates, default=None),
                "latest_source_at": max(dates, default=None),
                "labels_by_collection": dict(sorted(Counter(c for c, _ in labels).items())),
                "levels": {level: self._level(name, level) for level in LEVELS},
            }
        limits = [
            "realized_sales_only_no_active_listing_or_unsold_outcomes",
            "wilson_bounds_are_nominal_given_correlated_market_outcomes",
        ]
        if not self.frozen:
            limits.append("legacy_fields_may_have_been_revised_after_original_receipt")
        return {
            "comparison_window_days": 7,
            "holdout_start": self.holdout_start,
            "point_in_time_certified": self.frozen,
            "evidence_limits": limits,
            "review_criteria": REVIEW_CRITERIA,
            "splits": splits,
            "market_flip_review": {level: self._review(level, splits) for level in ("B", "C", "D")},
        }
