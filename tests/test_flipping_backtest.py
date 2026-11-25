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


def test_calibration_separates_cold_sources_and_timestamp_ties_in_holdout():
    base = 100 * DAY

    def row(index, day, collection="col"):
        return (
            "portals",
            collection,
            "GRAM",
            base + day * DAY,
            base + day * DAY,
            Decimal(10),
            {"model": "M", "backdrop": "Black", "symbol": "S"},
            "NATIVE_ID",
            6259,
            f"gift-{index}",
        )

    rows = [row(index, index // 2) for index in range(50)]
    rows += [row(50, 24, "new")]
    result = replay(reversed(rows))
    report = result["calibration"]
    scopes = report["splits"]
    assert report["holdout_start"] % DAY == 0
    assert sum(scope["labels"] for scope in scopes.values()) == 51
    assert scopes["cold_start"]["labels"] == 15
    assert scopes["development"]["latest_source_at"] < scopes["holdout"]["earliest_source_at"]
    assert scopes["holdout"]["levels"]["A"]["forecasts"] > 0
    assert scopes["holdout"]["levels"]["A"]["selected_forecasts"] > 0
    assert scopes["holdout"]["levels"]["B"]["selected_forecasts"] == 0
    assert report["market_flip_review"]["B"]["status"] == "UNSUPPORTED"
    assert report["market_flip_review"]["C"]["status"] == "UNSUPPORTED"
    assert report["market_flip_review"]["D"]["status"] == "DIAGNOSTIC_ONLY"
    assert report["point_in_time_certified"] is False
    assert report["market_flip_review"]["B"]["signals_enabled"] is False


def test_receipt_at_forecast_time_is_not_an_earlier_comparable():
    base = 100 * DAY
    traits = {"model": "M", "backdrop": "Black", "symbol": "S"}
    rows = [
        (
            "portals",
            "col",
            "GRAM",
            base - offset * DAY,
            received,
            Decimal(10),
            traits,
            "NATIVE_ID",
            6259,
            f"gift-{offset}",
        )
        for offset, received in ((3, base - 3 * DAY), (2, base - 2 * DAY), (1, base))
    ]
    rows.append(
        ("portals", "col", "GRAM", base, base, Decimal(10), traits, "NATIVE_ID", 6259, "target")
    )
    assert replay(rows)["models"] == {}
    assert replay(rows, receipt_cutoff=False)["models"]["A"]["forecasts"] == 1


def test_numerically_supported_holdout_still_requires_as_of_evidence_and_review():
    rows = [
        (
            "portals",
            f"collection-{collection}",
            "GRAM",
            day * DAY,
            day * DAY,
            Decimal(10),
            {"model": "M", "backdrop": "Black", "symbol": f"symbol-{day}-{index}"},
            "NATIVE_ID",
            6259,
            f"gift-{day}-{index}",
        )
        for day in range(100, 172)
        for collection in range(3)
        for index in range(2)
    ]
    calibration = replay(rows)["calibration"]
    review = calibration["market_flip_review"]
    assert review["B"]["status"] == "DIAGNOSTIC_ONLY"
    certified = replay(rows, frozen=True)["calibration"]
    assert certified["point_in_time_certified"] is True
    assert certified["market_flip_review"]["B"]["status"] == "NUMERIC_REVIEW_ONLY"
    assert review["B"]["signals_enabled"] is False
    assert review["C"]["status"] == "UNSUPPORTED"  # B was selected on the overlapping sales.
    selected = calibration["splits"]["holdout"]["levels"]["B"]["selected"]
    assert selected["empirical_price_bands"] == selected["forecasts"]
    assert selected["conservative_above_realized"] == 0
    assert selected["price_band_coverage_lower95_pct"] > 90
    event_time = replay(rows, receipt_cutoff=False)["calibration"]
    assert event_time["market_flip_review"]["B"]["status"] == "DIAGNOSTIC_ONLY"
