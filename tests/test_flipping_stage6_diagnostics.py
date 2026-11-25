import sqlite3
from decimal import Decimal

from craft_hunter.flipping_listing_outcomes import FrozenSale, PriceEpisode, horizon_outcomes
from craft_hunter.flipping_stage6_diagnostics import Sale, cohort_support, diagnostics, read_only
from craft_hunter.market_history import SaleStore
from craft_hunter.markets import Quote
from craft_hunter.portals_catalog import ListingStore

DAY = 86400


def receipt(gift, sold, amount=5, *, received=None, collection="c", currency="GRAM"):
    return FrozenSale(gift, collection, currency, sold, received or sold + 1, Decimal(amount))


def episode(gift, first=10, last=15, amount=5):
    return PriceEpisode(gift, "c", "GRAM", 1, first, last, Decimal(amount))


def test_horizon_requires_sale_receipt_and_never_labels_missing_as_removed():
    episodes = [
        episode("sold"),
        episode("other_price"),
        episode("missing"),
        episode("seen", last=35),
        episode("late_receipt"),
        episode("wrong_currency"),
        episode("ambiguous", last=35),
    ]
    sales = [
        receipt("sold", 25),
        receipt("other_price", 25, 6),
        receipt("late_receipt", 25, received=51),
        receipt("wrong_currency", 25, currency="TON"),
        receipt("ambiguous", 25),
    ]
    outcome = horizon_outcomes(episodes, sales, as_of=50, horizons=(20,))["20"]
    assert outcome["confirmed_sale_at_ask"] == 1
    assert outcome["confirmed_sale_other_price"] == 1
    assert outcome["seen_at_or_after_horizon"] == 1
    assert outcome["episode_identity_ambiguous"] == 1
    assert outcome["outcome_unknown"] == 3
    assert outcome["immature"] == 0


def test_horizon_uses_first_episode_per_gift_and_ignores_future_sightings():
    episodes = [
        episode("repriced", first=22, last=30, amount=3),
        episode("repriced", first=10, last=60),
        episode("immature", first=45, last=47),
    ]
    sales = [receipt("repriced", 13, 4), receipt("repriced", 17)]
    outcome = horizon_outcomes(episodes, sales, as_of=50, horizons=(20,))["20"]
    assert outcome["episodes"] == 2
    assert outcome["immature"] == 1
    assert outcome["confirmed_sale_at_ask"] == 0
    assert outcome["confirmed_sale_other_price"] == 1
    assert outcome["seen_at_or_after_horizon"] == 0

    outcome = horizon_outcomes(episodes, [], as_of=50, horizons=(20,))["20"]
    assert outcome["outcome_unknown"] == 1


def test_horizon_rejects_conflicting_sale_prices_and_does_not_call_a_sold_gift_unsold():
    episodes = [
        episode("collision"),
        episode("sold_later", last=31),
        episode("seen_after_sale", last=44),
    ]
    sales = [
        receipt("collision", 25),
        receipt("collision", 25, 7),
        receipt("sold_later", 40),
        receipt("seen_after_sale", 40),
    ]
    outcome = horizon_outcomes(episodes, sales, as_of=50, horizons=(20,))["20"]
    assert outcome["episode_identity_ambiguous"] == 2
    assert outcome["seen_at_or_after_horizon"] == 1


def sale(gift, sold, received, *, model="Bear", backdrop="Blue", number=1297, currency="GRAM"):
    return Sale(
        "portals",
        "c",
        currency,
        sold,
        received,
        Decimal(5),
        {"model": model, "backdrop": backdrop, "symbol": "Moon"},
        "NATIVE_ID",
        number,
        gift,
    )


def test_cohort_support_counts_canonical_matching_and_enforces_point_in_time():
    time = 90 * DAY
    ask = Quote(
        "portals",
        "c",
        "ask",
        Decimal(3),
        "GRAM",
        time,
        native_id="ask",
        gift_number=1297,
        attributes=(("model", "Bear"), ("backdrop", "Blue"), ("symbol", "Moon")),
    )
    sales = [
        sale("ask", time - 4, time - 1),  # Own gift is excluded.
        sale("first", time - DAY, time - 1),
        sale("first", time - DAY + 3, time - 1),  # Same gift is counted once.
        sale("normalizable", time - DAY, time - 3, model=" BEAR "),
        sale("number_filter", time - DAY, time - 3, number=1),
        sale("late_receipt", time - DAY, time),
        sale("same_source_time", time, time),
        sale("wrong_currency", time - DAY, time - 3, currency="TON"),
        sale("outside_week", time - 20 * DAY, time - 19 * DAY),
    ]
    result = cohort_support((ask,), sales)
    assert result["7"]["A"]["max_gifts"] == 1
    assert result["7"]["A_normalized"]["max_gifts"] == 2
    assert result["7"]["model_backdrop_symbol"]["max_gifts"] == 2
    assert result["30"]["A"]["max_gifts"] == 2


def test_read_only_opens_existing_database_without_creating_or_writing(tmp_path):
    path = tmp_path / "archive.sqlite3"
    sqlite3.connect(path).close()
    contents = path.read_bytes()
    with read_only(path) as connection:
        try:
            connection.execute("CREATE TABLE rejected_write(id INTEGER)")
        except sqlite3.OperationalError as error:
            assert "readonly" in str(error)
        else:
            raise AssertionError("writable connection")
    assert path.read_bytes() == contents


def test_diagnostics_runs_against_project_schema_with_no_history(tmp_path):
    sales = tmp_path / "sales.sqlite3"
    listings = tmp_path / "listings.sqlite3"
    with SaleStore(sales), ListingStore(listings) as store, store.db:
        store.db.execute("DROP TABLE listing_exact_presence")
    report = diagnostics(sales, listings, as_of=20 * DAY)
    assert report["as_of"] == 20 * DAY
    assert report["inventory"]["listing_rows"] == 0
    assert report["listing_exact_presence"] == {"available": False}
    assert report["chronological_prices"]["frozen"]["labels"] == 0
    assert report["listing_outcomes"]["900"]["outcome_unknown"] == 0


def test_historical_cutoff_excludes_quotes_overwritten_by_later_observations(tmp_path):
    sales = tmp_path / "sales.sqlite3"
    listings = tmp_path / "listings.sqlite3"
    collection = "10000000-0000-4000-8000-000000000001"
    identity = "10000000-0000-4000-8000-000000000002"
    with SaleStore(sales), ListingStore(listings) as store, store.db:
        store._record(
            Quote("portals", collection, "ask", Decimal(3), "GRAM", 10, native_id=identity)
        )
        store._record(
            Quote("portals", collection, "ask", Decimal(4), "GRAM", 40, native_id=identity)
        )

    report = diagnostics(sales, listings, as_of=30)
    assert report["inventory"]["listing_rows"] == 0
    assert report["inventory"]["listing_quotes_superseded_after_cutoff"] == 1


def test_last_exact_status_reports_unlinked_absence_separately(tmp_path):
    sales = tmp_path / "sales.sqlite3"
    listings = tmp_path / "listings.sqlite3"
    collection = "10000000-0000-4000-8000-000000000001"
    linked = "10000000-0000-4000-8000-000000000002"
    unlinked = "10000000-0000-4000-8000-000000000003"

    with SaleStore(sales) as store, store.db:
        store.db.execute(
            "INSERT INTO sales_frozen_receipts VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                "portals",
                "event",
                "NATIVE_ID",
                collection,
                "GRAM",
                linked,
                20,
                21,
                "3",
                "{}",
                1000,
                1,
            ),
        )
    with ListingStore(listings) as store:
        with store.db:
            store._record(
                Quote("portals", collection, "ask", Decimal(3), "GRAM", 10, native_id=linked)
            )
        store.mark_exact_presence(linked, collection, "not_listed", 30)
        store.mark_exact_presence(unlinked, collection, "not_listed", 40)

    report = diagnostics(sales, listings)
    assert report["as_of"] == 40
    presence = report["listing_exact_presence"]
    assert presence["latest_by_status"]["not_listed"] == {"count": 2, "most_recent_at": 40}
    assert presence["not_listed_without_linked_frozen_sale"] == 1
    assert report["listing_outcomes"]["900"]["confirmed_sale_at_ask"] == 0
