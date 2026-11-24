import asyncio
import time

import pytest

from craft_hunter import flipping_worker as module
from craft_hunter import runtime_status
from craft_hunter.instance import InstanceBusy, InstanceLock
from craft_hunter.purchase import PurchaseCoordinator
from craft_hunter.storage import Store


def test_cached_cycle_does_not_refresh_success_and_survives_restart(tmp_path, monkeypatch):
    responses = iter(
        (
            {"status": "READ_ONLY", "calls": []},
            {
                "status": "READ_ONLY",
                "reason": "network_error",
                "calls": [{"side": "ask", "status": "ok"}],
            },
            {"status": "READ_ONLY", "calls": []},
        )
    )

    async def scan(*args, **kwargs):
        return {"portals": next(responses)}

    monkeypatch.setattr(module, "run", scan)
    db = tmp_path / "db"
    with Store(db) as store, PurchaseCoordinator(tmp_path / "paper") as paper:
        worker = module.FlippingWorker(store, tmp_path / "markets", paper)
        assert worker.update(1, "enabled")
        asyncio.run(worker.cycle(("portals",)))
        assert store.get_state("flipping_last_success") is None
        asyncio.run(worker.cycle(("portals",)))
        last_success = store.get_state("flipping_last_success")
        assert last_success > 0

    with Store(db) as store, PurchaseCoordinator(tmp_path / "paper") as paper:
        worker = module.FlippingWorker(store, tmp_path / "markets", paper)
        assert worker.settings()[1]["enabled"]
        asyncio.run(worker.cycle(("portals",)))
        monitor = runtime_status.flipping_summary(store.get_state, now=time.time())
        assert monitor["sources"]["portals"]["last_live_read_at"] == last_success
        assert monitor["counters"] == {"started": 3, "no_live_reads": 2, "completed": 1}
        assert monitor["resources"]["wall_seconds"] >= 0
        assert monitor["resources"]["cpu_seconds"] >= 0
        assert monitor["resources"]["peak_working_set_bytes"] > 0


def test_busy_scanner_does_not_dispatch_and_recovers_after_transient_failure(tmp_path, monkeypatch):
    attempts = []

    async def scan(*args, **kwargs):
        attempts.append(True)
        if len(attempts) == 1:
            raise OSError
        return {"portals": {"status": "READ_ONLY", "calls": [{"side": "ask", "status": "ok"}]}}

    monkeypatch.setattr(module, "run", scan)
    with Store(tmp_path / "db") as store, PurchaseCoordinator(tmp_path / "paper") as paper:
        worker = module.FlippingWorker(store, tmp_path / "markets", paper)
        assert worker.update(1, "enabled")
        with InstanceLock(worker.folder / "v15-scanner.lock"):
            asyncio.run(worker.cycle(("portals",)))
        assert attempts == []
        assert store.get_state("flipping_health")["status"] == "SCANNER_BUSY"
        asyncio.run(worker.cycle(("portals",)))
        failed = store.get_state("flipping_monitor")
        assert failed["retry_at"] > time.time()
        assert "OSError" in worker.panel()[0]
        asyncio.run(worker.cycle(("portals",)))
        recovered = store.get_state("flipping_monitor")
        assert recovered["retry_at"] == 0
        assert recovered["counters"] == {"busy": 1, "started": 2, "failed": 1, "completed": 1}


def test_listener_shutdown_retains_lock_and_disables_dispatch_until_reader_drains(
    tmp_path, monkeypatch
):
    async def exercise(store, paper):
        entered, release = asyncio.Event(), asyncio.Event()
        can_read = []
        can_publish = []

        async def scan(*args, keep_scanning, **kwargs):
            can_read.append(keep_scanning)
            entered.set()
            await release.wait()
            return {}

        class Publisher:
            def __init__(self, guard):
                can_publish.append(guard)

            async def send(self, *args):
                raise AssertionError("No signal expected")

        monkeypatch.setattr(module, "run", scan)
        worker = module.FlippingWorker(store, tmp_path / "markets", paper)
        worker.publisher = Publisher
        assert worker.update(1, "enabled")
        listening = asyncio.create_task(worker.serve(lambda: 30))
        await entered.wait()
        assert can_read[0]() and can_publish[0]()
        listening.cancel()
        try:
            await asyncio.sleep(0)
            assert not can_read[0]() and not can_publish[0]()
            with pytest.raises(InstanceBusy):
                with InstanceLock(worker.folder / "v15-scanner.lock"):
                    pass
        finally:
            release.set()
            await asyncio.gather(listening, return_exceptions=True)
        assert store.get_state("flipping_health")["status"] == "STOPPED"
        assert store.get_state("flipping_monitor")["counters"]["interrupted"] == 1
        assert worker.settings()[1]["enabled"]
        with InstanceLock(worker.folder / "v15-scanner.lock"):
            pass

    with Store(tmp_path / "db") as store, PurchaseCoordinator(tmp_path / "paper") as paper:
        asyncio.run(exercise(store, paper))


def test_listener_restart_honors_retry_and_recovers_abandoned_checkpoint(tmp_path, monkeypatch):
    async def exercise(store, paper):
        worker = module.FlippingWorker(store, tmp_path / "markets", paper)
        assert worker.update(1, "enabled")
        backoff, checked = asyncio.Event(), asyncio.Event()
        checkpoint = worker._checkpoint

        def observed(*, counter=None, **fields):
            checkpoint(counter=counter, **fields)
            if counter == "backoff_skips":
                backoff.set()
            if counter == "completed":
                checked.set()

        async def scan(*args, **kwargs):
            assert backoff.is_set()
            return {"portals": {"calls": [{"side": "catalog", "status": "ok"}]}}

        worker._checkpoint = observed
        monkeypatch.setattr(module, "run", scan)
        store.set_state(
            "flipping_monitor",
            {"retry_at": time.time() + 300, "in_flight_since": time.time() - 600},
        )
        listener = asyncio.create_task(worker.serve(lambda: 30))
        try:
            await asyncio.wait_for(backoff.wait(), 1)
            assert not checked.is_set()
            worker._checkpoint(retry_at=0)
            worker.changed.set()
            await asyncio.wait_for(checked.wait(), 1)
        finally:
            listener.cancel()
            await asyncio.gather(listener, return_exceptions=True)
        monitor = store.get_state("flipping_monitor")
        assert monitor["counters"]["restart_interruptions"] == 1
        assert monitor["in_flight_since"] is None

    with Store(tmp_path / "db") as store, PurchaseCoordinator(tmp_path / "paper") as paper:
        asyncio.run(exercise(store, paper))


def test_stalled_read_stops_future_calls_and_keeps_heartbeat_during_drain(tmp_path, monkeypatch):
    monkeypatch.setattr(module, "HEARTBEAT_SECONDS", 0.005)
    monkeypatch.setattr(module, "STALL_SECONDS", 0)

    async def exercise(store, paper):
        release, stalled = asyncio.Event(), asyncio.Event()
        worker = module.FlippingWorker(store, tmp_path / "markets", paper)
        assert worker.update(1, "enabled")
        update = worker._health

        def observed(status, **extra):
            update(status, **extra)
            if status == "SCANNER_STALLED":
                stalled.set()

        async def scan(*args, keep_scanning, **kwargs):
            assert keep_scanning()
            await release.wait()
            assert not keep_scanning()
            return {}

        worker._health = observed
        monkeypatch.setattr(module, "run", scan)
        cycle = asyncio.create_task(worker.cycle(("portals",)))
        try:
            await asyncio.wait_for(stalled.wait(), 1)
            status = runtime_status.flipping_summary(store.get_state, now=time.time())
            assert status["status"] == "SCANNER_STALLED"
            assert status["active_cycle_age_seconds"] is not None
            assert 0 <= status["heartbeat_age_seconds"] < 1
        finally:
            release.set()
            await cycle
        assert store.get_state("flipping_monitor")["counters"]["failed"] == 1

    with Store(tmp_path / "db") as store, PurchaseCoordinator(tmp_path / "paper") as paper:
        asyncio.run(exercise(store, paper))


def test_paused_worker_displays_prior_stalled_attempt_as_inactive():
    stored = {
        "flipping_health": {"status": "PAUSED"},
        "flipping_monitor": {"heartbeat_at": 990, "in_flight_since": 400},
    }
    status = runtime_status.flipping_summary(stored.get, now=1_000)
    assert status["status"] == "PAUSED"
    assert status["active_cycle_age_seconds"] is None


def test_replay_and_public_feeds_are_not_live_market_reads(tmp_path, monkeypatch):
    async def scan(*args, **kwargs):
        return {
            "tonnel": {"status": "HISTORY_ONLY", "reason": "page_budget", "pages": 2},
            "mrkt": {
                "status": "ACCESS_BLOCKED",
                "public_posts": {"status": "REPORTED_SALES_ONLY", "current_quotes": 0},
            },
        }

    monkeypatch.setattr(module, "run", scan)
    with Store(tmp_path / "db") as store, PurchaseCoordinator(tmp_path / "paper") as paper:
        worker = module.FlippingWorker(store, tmp_path / "markets", paper)
        assert worker.update(1, "enabled")
        asyncio.run(worker.cycle(("tonnel", "mrkt")))
        monitor = runtime_status.flipping_summary(store.get_state, now=time.time())
        assert monitor["last_live_cycle_at"] is None
        assert monitor["sources"]["tonnel"]["last_history_read_at"] > 0
        assert monitor["sources"]["mrkt"]["public_feed_status"] == "REPORTED_SALES_ONLY"
        assert all("last_live_read_at" not in source for source in monitor["sources"].values())


def test_telegram_panel_shows_delivery_and_first_blocking_reason():
    summary = {
        "available_collections": 1,
        "checked_collections": 1,
        "tracked_listings": 2,
        "fresh_listings": 2,
        "valuation": {
            "funnel": {
                "MARKET FLIP": {
                    "total": {
                        "stages": {"delivery": {"passed": 1, "rejected": 0, "not_attempted": 1}},
                        "reasons": {"RESALE_TOO_FEW_EXACT": 10, "nonpositive_net": 1},
                    },
                },
            },
        },
    }
    panel = "\n".join(module._portals_summary(summary))
    assert "доставлено 1" in panel and "без отправки 1" in panel
    assert "RESALE_TOO_FEW_EXACT 10" in panel


def test_transient_failure_opening_lock_reports_retry_and_can_recover(tmp_path, monkeypatch):
    class UnavailableLock:
        def __init__(self, path):
            pass

        def __enter__(self):
            raise OSError("fixture lock unavailable")

        def __exit__(self, *_):
            pass

    async def scan(*args, **kwargs):
        return {"portals": {"status": "READ_ONLY", "calls": [{"side": "ask", "status": "ok"}]}}

    monkeypatch.setattr(module, "run", scan)
    with Store(tmp_path / "db") as store, PurchaseCoordinator(tmp_path / "paper") as paper:
        worker = module.FlippingWorker(store, tmp_path / "markets", paper)
        assert worker.update(1, "enabled")
        monkeypatch.setattr(module, "InstanceLock", UnavailableLock)
        asyncio.run(worker.cycle(("portals",)))
        state = store.get_state(module.MONITOR_KEY)
        assert state["counters"] == {"failed": 1}
        assert state["retry_at"] > time.time()
        assert store.get_state("flipping_health")["reason"] == "OSError"

        monkeypatch.setattr(module, "InstanceLock", InstanceLock)
        asyncio.run(worker.cycle(("portals",)))
        assert store.get_state("flipping_health")["status"] == "PAPER_ACTIVE"
        assert store.get_state(module.MONITOR_KEY)["retry_at"] == 0
