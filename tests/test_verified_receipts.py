from dataclasses import replace
from decimal import Decimal

from craft_hunter import market_history
from craft_hunter.flipping_backtest import load_history
from craft_hunter.market_history import SaleStore
from craft_hunter.markets import Quote


def test_first_verified_receipt_keeps_verification_time_and_frozen_fields(tmp_path, monkeypatch):
    path = tmp_path / "history"
    provisional = Quote(
        "portals",
        "c",
        "trade",
        Decimal(5),
        "GRAM",
        10.0,
        native_id="gift",
        status="completed",
        source_at=5.0,
        event_id="sale",
        attributes=(("model", "Unknown"),),
    )
    verified = replace(
        provisional,
        observed_at=30.0,
        unit_price_verified=True,
        attributes=(("model", "Original"),),
    )
    later = replace(
        verified,
        observed_at=40.0,
        gift_number=8,
        attributes=(("model", "Revised"),),
    )
    with SaleStore(path) as store:
        store.record("portals", "c", (provisional,), cursor=None)
        assert load_history(path, 50, frozen=True) == []
        monkeypatch.setattr(market_history, "time", lambda: 35.0)
        store.record("portals", "c", (verified,), cursor=None)
        monkeypatch.setattr(market_history, "time", lambda: 41.0)
        store.record("portals", "c", (later,), cursor=None)
    [(market, collection, _, sold, receipt, price, traits, _, number, gift)] = load_history(
        path, 50, frozen=True
    )
    assert (market, collection, sold, receipt) == ("portals", "c", 5.0, 35.0)
    assert (price, traits, number, gift) == (Decimal(5), {"model": "Original"}, None, "gift")
    assert load_history(path, 50)[0][4] == 10.0
