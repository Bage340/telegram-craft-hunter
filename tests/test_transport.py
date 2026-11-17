import asyncio

import pytest
from telethon import errors, functions

from craft_hunter.config import Config
from craft_hunter.scheduler import Scanner
from craft_hunter.storage import Store
from craft_hunter.transport import BudgetExhausted, Reader


class Clock:
    def __init__(self):
        self.now = 0.0

    async def sleep(self, seconds):
        self.now += seconds


def test_flood_wait_blocks_every_later_request_and_records_error(tmp_path):
    async def scenario():
        clock = Clock()
        called = []

        async def rpc(request):
            called.append(clock.now)
            if len(called) == 1:
                raise errors.FloodWaitError(request, capture=7)
            return "ok"

        with Store(tmp_path / "db") as db:
            reader = Reader(
                rpc, db, interval=2, budget=4, clock=lambda: clock.now, sleep=clock.sleep
            )
            request = functions.payments.GetUniqueStarGiftRequest("DeskCalendar-1")
            with pytest.raises(errors.FloodWaitError):
                await reader.call(request)
            assert await reader.call(request) == "ok"
            assert called[1] - called[0] >= 7
            assert (
                db.db.execute("SELECT count(*) FROM requests WHERE status='error'").fetchone()[0]
                == 1
            )
            assert db.get_state("flood_until") > 0

    asyncio.run(scenario())


def test_read_budget_and_financial_allowlist(tmp_path):
    async def scenario():
        async def rpc(_):
            return "ok"

        with Store(tmp_path / "db") as db:
            reader = Reader(rpc, db, interval=0, budget=1)
            with pytest.raises(ValueError, match="read-only"):
                await reader.call(functions.payments.CraftStarGiftRequest([]))
            request = functions.payments.GetStarGiftsRequest(0)
            await reader.call(request)
            with pytest.raises(BudgetExhausted):
                await reader.call(request)

    asyncio.run(scenario())


def test_premium_flood_wait_has_same_shared_cooldown(tmp_path):
    async def scenario():
        clock = Clock()
        calls = []

        async def rpc(request):
            calls.append(clock.now)
            if len(calls) == 1:
                raise errors.FloodPremiumWaitError(request, capture=9)
            return "ok"

        with Store(tmp_path / "db") as db:
            reader = Reader(
                rpc, db, interval=2, budget=2, clock=lambda: clock.now, sleep=clock.sleep
            )
            request = functions.payments.GetStarGiftsRequest(0)
            with pytest.raises(errors.FloodPremiumWaitError):
                await reader.call(request)
            await reader.call(request)
            assert calls[1] >= 9

    asyncio.run(scenario())


def test_cancelled_read_remains_in_request_statistics(tmp_path):
    async def scenario():
        async def rpc(_):
            raise asyncio.CancelledError

        with Store(tmp_path / "db") as db:
            reader = Reader(rpc, db)
            with pytest.raises(asyncio.CancelledError):
                await reader.call(functions.payments.GetStarGiftsRequest(0))
            assert db.db.execute("SELECT status FROM requests").fetchone()[0] == "interrupted"

    asyncio.run(scenario())


def test_transient_disconnect_retries_read_but_never_bypasses_interval(tmp_path):
    async def scenario():
        clock = Clock()
        calls = []

        async def rpc(_):
            calls.append(clock.now)
            if len(calls) == 1:
                raise ConnectionError("offline")
            return 4

        with Store(tmp_path / "db") as db:
            reader = Reader(
                rpc, db, interval=2, budget=3, clock=lambda: clock.now, sleep=clock.sleep
            )
            assert await reader.call(functions.payments.GetStarGiftsRequest(0)) == 4
            assert len(calls) == 2
            assert calls[1] >= 2

    asyncio.run(scenario())


def test_scanner_revisits_existing_ids_and_persists_cursor(tmp_path):
    path = tmp_path / "db"
    with Store(path) as db:
        scanner = Scanner(db, [("DeskCalendar", 1, 3)], ["LolPop-8"])
        assert [scanner.next_slug() for _ in range(3)] == ["LolPop-8", "DeskCalendar-1", "LolPop-8"]
    with Store(path) as db:
        scanner = Scanner(db, [("DeskCalendar", 1, 3)], ["LolPop-8"])
        values = [scanner.next_slug() for _ in range(12)]
        assert {"DeskCalendar-1", "DeskCalendar-2", "DeskCalendar-3"}.issubset(values)


@pytest.mark.parametrize(
    "env",
    [
        {"REQUEST_INTERVAL": "nan"},
        {"REQUEST_INTERVAL": "-1"},
        {"MAX_REQUESTS": "0"},
        {"SCAN_RANGES": "DeskCalendar:4:2"},
        {"WATCH_SLUGS": "https://example.com"},
        {"NOTIFY_ENABLED": "true"},
        {"REQUEST_TIMEOUT": "inf"},
    ],
)
def test_config_rejects_unsafe_values(env):
    with pytest.raises(ValueError):
        Config.from_env(env)
