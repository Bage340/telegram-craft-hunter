"""Recorded Portals shapes and constrained single-gift exit calculations."""

from dataclasses import replace
from decimal import Decimal as D

from craft_hunter.flipping_sources import Balance
from craft_hunter.market_history import SaleStore
from craft_hunter.markets import FeeSchedule, PortalsAdapter, Quote
from craft_hunter.portals_exit import match_exit, resolve_seller_rate, revalidate_exit

COLLECTION = "6d216503-7294-4204-aece-ac11534640a4"
GIFT = "01a208ab-d923-704e-a1f5-b1057be97f03"
BID = "01a208ab-d923-704e-a1f5-b1057be97f04"
NOW = 1795451930.0
ATTRIBUTES = '[{"type":"model","value":"Enderman"},{"type":"backdrop","value":"Black"}]'
SCOPE = '{"models":["Enderman"],"backdrops":["Black"],"symbols":[]}'


def _ask():
    return Quote(
        "portals",
        COLLECTION,
        "ask",
        D("9.11"),
        "GRAM",
        NOW,
        self_owned=False,
        unlocked=True,
        single_gift=True,
        fiat_in_progress=False,
        native_id=GIFT,
        raw_attributes=ATTRIBUTES,
    )


def _bid():
    return Quote(
        "portals",
        COLLECTION,
        "bid",
        D("8.89"),
        "GRAM",
        NOW,
        depth=1,
        self_owned=False,
        native_id=BID,
        scope="trait",
        raw_attributes=SCOPE,
        expiry_known=True,
    )


def test_single_purchase_requires_explicit_nonbundle_evidence_and_bundle_preserves_page():
    adapter = PortalsAdapter(None, partner_key="fixture")
    nft = {"id": GIFT, "collection_id": COLLECTION, "bundle_id": None}
    action = {"type": "purchase", "amount": "9.01", "created_at": "2026-11-23T10:00:00Z"}
    result = adapter._parse(
        {
            "actions": [
                action | {"nft": nft, "bundle": None},
                action | {"nft": None, "bundle": {"id": "customer bundle", "listed_price": "45"}},
                action | {"nft": nft},
                action | {"nft": nft | {"bundle_id": 123}, "bundle": None},
                action | {"type": "bundle_purchase", "nft": None, "bundle": None},
            ]
        },
        COLLECTION,
        "trade",
        NOW,
    )
    assert result.rows == 5
    assert result.excluded_bundle_rows == 3
    assert [q.unit_price_verified for q in result.quotes] == [True, False]


def test_replay_upgrades_only_same_sale_with_new_explicit_evidence(tmp_path):
    sale = replace(
        _ask(),
        side="trade",
        status="completed",
        source_at=NOW - 1,
        unit_price_verified=False,
    )
    with SaleStore(tmp_path / "history.sqlite") as store:
        assert store.record("portals", COLLECTION, (sale,), cursor=None) == 1
        fresh = replace(sale, unit_price_verified=True)
        assert store.record("portals", COLLECTION, (fresh,), cursor=None) == 0
        assert store.db.execute(
            "SELECT count(*),sum(unit_verified) FROM completed_sales"
        ).fetchone() == (1, 1)


def test_paper_route_applies_only_exit_commission_and_never_reserves_the_bid():
    rate = resolve_seller_rate(FeeSchedule(seller_rate=D(".02")), False)
    funds = Balance("GRAM", D(0), D(0))
    quote = match_exit(_ask(), (_bid(),), rate, funds, now=NOW)
    assert quote.cashflow.buy_all_in == D("9.11")
    assert quote.cashflow.sell_net == D("8.7122")
    assert quote.cashflow.profit == D("-.3978")
    assert quote.seller_fee == D(".1778")
    assert set(quote.blockers) == {
        "nonpositive_net",
        "insufficient_balance",
        "post_purchase_unverified",
    }


def test_no_assumed_fees_or_match_when_scope_ownership_bundle_or_freshness_unknown():
    ask, bid = _ask(), _bid()
    rate = D(".02")
    for a, b in (
        (replace(ask, single_gift=None), bid),
        (replace(ask, fiat_in_progress=True), bid),
        (replace(ask, observed_at=NOW - 31), bid),
        (ask, replace(bid, self_owned=None)),
        (ask, replace(bid, expiry_known=False)),
        (ask, replace(bid, expires_at=NOW - 1)),
        (ask, replace(bid, depth=0)),
        (ask, replace(bid, raw_attributes='{"models":["Enderman"],"backdrops":["Onyx Black"]}')),
    ):
        assert match_exit(a, (b,), rate, None, now=NOW).cashflow is None
    assert resolve_seller_rate(FeeSchedule(seller_rate=rate), None) is None
    assert resolve_seller_rate(FeeSchedule(seller_rate=rate), True) == D(0)
    assert match_exit(ask, (bid,), None, None, now=NOW).cashflow is None


def test_revalidation_refuses_changed_bid_and_accepts_unchanged_pair_conditionally():
    ask, bid = _ask(), replace(_bid(), price=D("11"))
    funds = Balance("GRAM", D(20), D(0))
    baseline = match_exit(ask, (bid,), D(".02"), funds, now=NOW)
    assert baseline.blockers == ("post_purchase_unverified",)
    after = replace(ask, observed_at=NOW + 2)
    book = (replace(bid, observed_at=NOW + 3),)
    assert revalidate_exit(baseline, after, book, D(".02"), funds, now=NOW + 4).book_rechecked
    changed = (replace(book[0], price=D("10.99")),)
    result = revalidate_exit(baseline, after, changed, D(".02"), funds, now=NOW + 4)
    assert not result.book_rechecked and "bid_changed_or_missing" in result.blockers
