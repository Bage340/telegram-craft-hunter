from decimal import Decimal

from craft_hunter.markets import MarketSnapshot, Quote
from craft_hunter.paper_live import evaluate_snapshots
from craft_hunter.paper_pipeline import PaperStore


def test_live_shape_does_not_match_unrelated_high_bid_or_queue_fake_profit(tmp_path):
    ask = Quote(
        "portals",
        "c",
        "ask",
        Decimal("11"),
        "GRAM",
        100,
        telegram_reference="Gift-1",
        raw_attributes='[{"type":"model","value":"A"},{"type":"backdrop","value":"Grey"}]',
    )
    bid = Quote(
        "portals",
        "c",
        "bid",
        Decimal("444"),
        "GRAM",
        100,
        scope="trait",
        raw_attributes='{"models":["B"],"backdrops":["Black"],"symbols":[]}',
    )
    snapshots = {
        "ask": MarketSnapshot("portals", "ok", (ask,)),
        "bid": MarketSnapshot("portals", "ok", (bid,)),
        "trade": MarketSnapshot("portals", "empty"),
    }
    with PaperStore(tmp_path / "paper.sqlite3") as store:
        first = evaluate_snapshots(snapshots, [], store, now=100)
        second = evaluate_snapshots(snapshots, [], store, now=100)
        assert first["candidates"] == 1 and first["accepted"] == 0
        assert first["matched_bids"] == 0 and first["inserted"] == 1
        assert second["inserted"] == 0 and not store.pending()
        assert "missing_bid" in first["reasons"]


def test_stale_cached_market_does_not_generate_candidates(tmp_path):
    with PaperStore(tmp_path / "paper.sqlite3") as store:
        result = evaluate_snapshots(
            {"ask": MarketSnapshot("portals", "ok", stale=True)}, [], store, now=100
        )
        assert result["candidates"] == 0 and result["accepted"] == 0
