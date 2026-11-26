import json
from dataclasses import replace
from decimal import Decimal

import pytest

from craft_hunter.markets import HttpResponse, MarketSnapshot, Quote
from craft_hunter.swift_probe import SwiftArchive, SwiftReader, SwiftTrial


def test_global_trial_cap_and_cooldown_survive_restart(tmp_path):
    now = [1000.0]
    calls = []

    def send(route, query, body, token):
        calls.append(route)
        return HttpResponse(429 if len(calls) == 1 else 200, {}, {"Retry-After": "75"})

    trial = SwiftTrial("trial-fixture-key-123", 2, 2000)
    with SwiftArchive(tmp_path / "markets.sqlite3") as archive:
        archive.bind(trial)
        first = SwiftReader(trial, archive, send=send, clock=lambda: now[0])
        assert first("listings", {}, {"market": ["mrkt"]}).status == 429
    with SwiftArchive(tmp_path / "markets.sqlite3") as archive:
        second = SwiftReader(trial, archive, send=send, clock=lambda: now[0])
        now[0] += 74
        assert second("mrkt_bids", {}, {}).status == 429
        now[0] += 1
        assert second("mrkt_bids", {}, {}).status == 200
        now[0] += 2
        assert second("detail", {}, {"provider": "mrkt"}).status == 402
    assert calls == ["listings", "mrkt_bids"]


def test_archive_rejects_source_switch_and_keeps_partial_cursor(tmp_path):
    from craft_hunter.flipping_sources import Page

    quote = Quote(
        "mrkt",
        "Artisan Brick",
        "ask",
        Decimal("1.23"),
        "TON",
        1000,
        native_id="abc",
        source="swift_gifts_partner",
    )
    path = tmp_path / "markets.sqlite3"
    with SwiftArchive(path) as archive:
        assert archive.record(
            ("mrkt", "Artisan Brick", "ask", ""),
            Page(MarketSnapshot("mrkt", "ok", (quote,)), "1", False),
        ) == {"new": 1, "repriced": 0}
    with SwiftArchive(path) as archive:
        scope = ("mrkt", "Artisan Brick", "ask", "")
        assert archive.cursor(scope) == "1"
        assert archive.record(scope, Page(MarketSnapshot("mrkt", "partial"), None, False)) == {
            "new": 0,
            "repriced": 0,
        }
        assert archive.cursor(scope) == "1"
        with pytest.raises(ValueError, match="scope"):
            archive.record(
                scope,
                Page(MarketSnapshot("mrkt", "ok", (replace(quote, market="tonnel"),)), "2", False),
            )
        assert archive.cursor(scope) == "1"
        assert archive.record(
            scope,
            Page(
                MarketSnapshot(
                    "mrkt", "ok", (replace(quote, observed_at=1001, price=Decimal("1.12")),)
                ),
                None,
                True,
            ),
        ) == {"new": 0, "repriced": 1}
        assert archive.cursor(scope) is None
        raw = archive.db.execute("SELECT payload FROM partner_quotes").fetchone()[0]
        assert json.loads(raw)["price"] == "1.12"


@pytest.mark.parametrize("status", [401, 402, 403])
def test_denied_trial_halts_without_waiting_out_auth_error(tmp_path, status):
    now = [1000.0]
    calls = []

    def send(route, query, body, token):
        calls.append(route)
        return HttpResponse(status, None)

    trial = SwiftTrial("trial-fixture-key-123", 5, 5000, ("listings",))
    with SwiftArchive(tmp_path / "markets.sqlite3") as archive:
        archive.bind(trial)
        reader = SwiftReader(trial, archive, send=send, clock=lambda: now[0])
        assert reader("detail", {}, {}).status == 403
        assert reader("listings", {}, {"market": ["mrkt"]}).status == status
        now[0] += 1000
        assert reader("listings", {}, {"market": ["mrkt"]}).status == status
        assert archive.used() == 1
    assert calls == ["listings"]


def test_missing_or_mismatched_trial_ledger_cannot_reset_budget(tmp_path):
    path = tmp_path / "markets.sqlite3"
    old = SwiftTrial("trial-fixture-key-123", 5, 5000)
    new = SwiftTrial("trial-fixture-key-123", 5, 5000)
    with SwiftArchive(path) as archive:
        archive.bind(old)
        with pytest.raises(ValueError, match="trial_ledger_unverified"):
            SwiftReader(new, archive)
        with archive.db:
            archive.db.execute("DELETE FROM partner_gate")
    with SwiftArchive(path) as archive:
        with pytest.raises(ValueError, match="trial_quota_ledger_unverified"):
            SwiftReader(old, archive)


def test_transport_route_parameter_allowlist_has_no_payment_fields():
    from craft_hunter.swift_probe import _post

    with pytest.raises(ValueError, match="unapproved_request_fields"):
        _post("detail", {}, {"provider": "mrkt", "id": "abc", "receiver": 123}, "fixture")


def test_market_permission_preserves_quota_and_retry_respects_trial_interval(tmp_path):
    now = [1000.0]
    calls = []

    def send(route, query, body, token):
        calls.append(route)
        return HttpResponse(429 if len(calls) == 1 else 200, {}, {"Retry-After": "30"})

    trial = SwiftTrial("trial-fixture-key-123", 5, 5000, minimum_interval=90, markets=("mrkt",))
    with SwiftArchive(tmp_path / "markets.sqlite3") as archive:
        archive.bind(trial)
        reader = SwiftReader(trial, archive, send=send, clock=lambda: now[0])
        assert reader("listings", {}, {"market": ["tonnel"]}).status == 403
        assert reader("detail", {}, {"provider": "tonnel"}).status == 403
        assert reader("tonnel_history", {}, {}).status == 403
        assert archive.used() == 0 and not calls
        assert reader("listings", {}, {"market": ["mrkt"]}).status == 429
        now[0] += 89
        assert reader("listings", {}, {"market": ["mrkt"]}).status == 429
        assert archive.used() == 1
        now[0] += 1
        assert reader("listings", {}, {"market": ["mrkt"]}).status == 200
    assert calls == ["listings", "listings"]
