from craft_hunter.market_history import SaleStore


def test_replay_rotation_prefers_yield_within_age_bucket_without_starving_other_scopes(tmp_path):
    with SaleStore(tmp_path / "sales") as sales:
        for collection, seen in (("quiet", 8101), ("active", 8105), ("older", 8100 - 1)):
            sales.record("portals", collection, (), cursor="16", chain={"head_keys": ["x"]})
            sales.record_backfill_attempt(collection, seen)
        sales.record_history_yield("active", 9)
        sales.record_history_yield("active", 3)
        sales.record_history_yield("quiet", 1)
        assert sales.pending_portals_chains() == [("older",), ("active",), ("quiet",)]
        assert sales.history_yields() == {
            "active": {"pages": 2, "new_independent": 12, "per_page": 6.0},
            "quiet": {"pages": 1, "new_independent": 1, "per_page": 1.0},
        }


def test_recent_nonterminal_focused_cursor_is_discoverable_after_restart(tmp_path):
    path = tmp_path / "sales"
    traits = {"models": "A", "backdrops": "B"}
    now = 100_000_000
    with SaleStore(path) as sales:
        assert sales.reserve_focused_read("c", traits, now)
        sales.record_focused_progress(
            "c", traits, offset=16, tail=("last",), added=4, status="continued"
        )

    with SaleStore(path) as sales:
        assert sales.pending_focused_reads(now + 1799) == []
        assert sales.pending_focused_reads(now + 1800) == [
            ("c", traits, (16, ("last",), 4.0, "continued"))
        ]
        assert sales.pending_focused_reads(now + 86400) == []
