from dataclasses import replace
from decimal import Decimal
from uuid import UUID

from craft_hunter.market_ask_context import ModelAsks
from craft_hunter.markets import Quote

NOW = 100_000.0
COL = str(UUID(int=1))


def ask(index, price, **options):
    quote = Quote(
        "portals",
        COL,
        "ask",
        Decimal(price),
        "GRAM",
        NOW,
        native_id=str(UUID(int=index + 2)),
        single_gift=True,
        unlocked=True,
        self_owned=False,
        fiat_in_progress=False,
        attributes=(("model", "A"),),
    )
    return replace(quote, **options)


def test_model_context_counts_fresh_distinct_asks_and_excludes_self():
    current = ask(0, "8")
    first = ask(1, "10")
    index = ModelAsks(
        [
            current,
            first,
            first,
            ask(2, "12"),
            ask(3, "15"),
            ask(4, "1", observed_at=NOW - 121),
            ask(5, "1", currency="TON"),
            ask(6, "1", unlocked=False),
            ask(7, "1", attributes=(("model", "B"),)),
            ask(8, "1", observed_at=NOW + 1),
            ask(9, "1", collection_id=str(UUID(int=111))),
        ],
        collection=COL,
        now=NOW,
    )
    result = index.context_for(current)
    assert (result.floor, result.median, result.lots, result.discount) == (
        Decimal(10),
        Decimal(12),
        3,
        Decimal("0.2"),
    )
    assert result.discounted
    assert index.context_for(ask(10, "0.1", single_gift=False)) is None


def test_cheapest_peer_caps_discount_and_sparse_context_remains_unknown():
    current = ask(0, "8")
    others = [ask(1, "7.99"), ask(2, "20"), ask(3, "1000")]
    index = ModelAsks(others, collection=COL, now=NOW)
    result = index.context_for(current)
    assert result.floor == Decimal("7.99")
    assert not result.discounted
    assert ModelAsks(others[:2], collection=COL, now=NOW).context_for(current) is None


def test_observed_floor_buckets_and_exact_absence_remain_local(tmp_path):
    from craft_hunter.portals_catalog import ListingStore

    with ListingStore(tmp_path / "listings") as store:
        quotes = [ask(i, 8 + i) for i in range(4)]
        for quote in quotes:
            store.record_priority_detail(quote)
        book = store.model_asks(COL, NOW)
        assert book.context_for(quotes[0]).lots == 3
        store.record_model_floors(book)
        store.record_model_floors(book)
        assert store.past_model_floor(COL, "A", NOW + 3600) == (Decimal(8), NOW, 4)
        assert store.past_model_floor(COL, "A", NOW + 3599) is None

        store.mark_exact_presence(quotes[1].native_id, COL, "not_listed", NOW + 1)
        assert store.model_asks(COL, NOW + 1).context_for(quotes[0]) is None
        store.record_priority_detail(replace(quotes[1], observed_at=NOW + 2))
        assert store.model_asks(COL, NOW + 2).context_for(quotes[0]).lots == 3


def test_manual_watch_persists_and_uses_the_existing_priority_queue(tmp_path):
    from craft_hunter.portals_catalog import OWNER_WATCH_INTERVAL, Collection, ListingStore

    path = tmp_path / "listings"
    quote = ask(0, 8)
    with ListingStore(path) as store:
        store.refresh((Collection(COL, "Fixture", None, False),), NOW)
        store.record_priority_detail(quote)
        assert store.set_owner_watch(quote.native_id, True, NOW)
        assert store.queue_owner_review(NOW)
        assert not store.queue_owner_review(NOW + 1)

    with ListingStore(path) as store:
        assert store.owner_watch(NOW + 5) == (quote,)
        assert store.claim_priority(NOW + 5, set(), lambda _: False).listing == quote.native_id
        higher = replace(quote, observed_at=NOW + 7, price=Decimal(5))
        assert store.record_priority_detail(higher) == "price_drop"
        assert store.claim_priority(NOW + 100, set(), lambda _: False).listing == quote.native_id
        assert store.set_owner_watch(quote.native_id, False, NOW + 110)
        assert store.claim_priority(NOW + 220, set(), lambda _: False) is None
        assert not store.queue_owner_review(NOW + OWNER_WATCH_INTERVAL + 10)
