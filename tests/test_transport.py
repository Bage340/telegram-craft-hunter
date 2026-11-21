import asyncio

import pytest
from telethon import errors, functions, types

from craft_hunter.config import Config
from craft_hunter.scheduler import Scanner
from craft_hunter.storage import Store
from craft_hunter.transport import BudgetExhausted, Reader


def test_search_quota_check_is_read_only_and_copies_query():
    from craft_hunter.transport import safe_read_request

    request = functions.channels.CheckSearchPostsFloodRequest(query="крафт")
    outgoing = safe_read_request(request)
    request.query = "other"
    assert outgoing.query == "крафт" and outgoing is not request


@pytest.mark.parametrize("query", ["", "x" * 81, 123])
def test_search_quota_rejects_invalid_query(query):
    from craft_hunter.transport import safe_read_request

    with pytest.raises(ValueError):
        safe_read_request(functions.channels.CheckSearchPostsFloodRequest(query=query))


def scoped_search(**changes):
    return functions.messages.SearchRequest(
        **(
            dict(
                peer=types.InputPeerChannel(7, 8),
                q="craft",
                filter=types.InputMessagesFilterEmpty(),
                min_date=0,
                max_date=0,
                offset_id=0,
                add_offset=0,
                limit=20,
                max_id=0,
                min_id=0,
                hash=0,
            )
            | changes
        )
    )


def test_scoped_public_search_copies_peer_and_has_no_payment_field():
    from craft_hunter.transport import safe_read_request

    request = scoped_search()
    outgoing = safe_read_request(request)
    request.peer.channel_id = 99
    assert outgoing.peer.channel_id == 7 and outgoing.q == "craft"
    assert not hasattr(outgoing, "allow_paid_stars")


@pytest.mark.parametrize(
    "changes",
    [
        {"peer": types.InputPeerUser(7, 8)},
        {"limit": 21},
        {"limit": True},
        {"q": ""},
        {"q": "x" * 81},
        {"offset_id": 1},
        {"hash": 1},
        {"from_id": types.InputPeerUser(7, 8)},
        {"min_date": -1},
        {"filter": types.InputMessagesFilterPhotos()},
    ],
)
def test_scoped_search_private_or_unbounded_variants_rejected(changes):
    from craft_hunter.transport import safe_read_request

    with pytest.raises(ValueError):
        safe_read_request(scoped_search(**changes))


def test_scoped_search_physical_gate_persists_across_readers(tmp_path, monkeypatch):
    from craft_hunter import transport

    clock = Clock()
    clock.now = 100
    monkeypatch.setattr(transport.time, "time", lambda: clock.now)
    calls = []

    async def rpc(request):
        calls.append(clock.now)
        return "public"

    with Store(tmp_path / "db") as first, Store(tmp_path / "db") as second:
        a = Reader(rpc, first, clock=lambda: clock.now, sleep=clock.sleep)
        b = Reader(rpc, second, clock=lambda: clock.now, sleep=clock.sleep)
        asyncio.run(a.call(scoped_search()))
        with pytest.raises(transport.SearchCooldown):
            asyncio.run(b.call(scoped_search()))
        clock.now = 130
        asyncio.run(b.call(scoped_search()))
    assert calls == [100, 130]


def test_scoped_search_does_not_retry_network_failures(tmp_path):
    calls = []

    async def rpc(request):
        calls.append(1)
        raise OSError("offline")

    with Store(tmp_path / "db") as store, pytest.raises(OSError):
        asyncio.run(Reader(rpc, store, interval=0).call(scoped_search()))
    assert len(calls) == 1


def test_channel_metadata_request_is_owned_and_not_a_write():
    from craft_hunter.transport import safe_read_request

    request = functions.channels.GetFullChannelRequest(types.InputChannel(10, 20))
    outgoing = safe_read_request(request)
    request.channel.access_hash = 99
    assert type(outgoing) is functions.channels.GetFullChannelRequest
    assert outgoing.channel.channel_id == 10 and outgoing.channel.access_hash == 20


@pytest.mark.parametrize(
    "peer",
    [
        types.InputChannelEmpty(),
        types.InputPeerUser(10, 20),
        types.InputChannel(0, 20),
        types.InputChannel(10, 0),
        types.InputChannel(True, 20),
    ],
)
def test_channel_metadata_rejects_ambiguous_peers(peer):
    from craft_hunter.transport import safe_read_request

    with pytest.raises(ValueError):
        safe_read_request(functions.channels.GetFullChannelRequest(peer))


def test_single_attempt_reader_does_not_retry_ordinary_reads(tmp_path):
    calls = []

    async def rpc(request):
        calls.append(type(request).__name__)
        raise OSError("temporary")

    with Store(tmp_path / "db") as store:
        reader = Reader(rpc, store, interval=0, max_attempts=1)
        with pytest.raises(OSError):
            asyncio.run(reader.call(functions.payments.GetUniqueStarGiftRequest("Example-1")))
        assert reader.calls == 1
    assert calls == ["GetUniqueStarGiftRequest"]


@pytest.mark.parametrize("attempts", [0, 4, True, 1.5, "1"])
def test_reader_rejects_invalid_retry_cap(tmp_path, attempts):
    with Store(tmp_path / "db") as store:
        with pytest.raises(ValueError, match="max_attempts"):
            Reader(None, store, max_attempts=attempts)


def history_request(**changes):
    return functions.messages.GetHistoryRequest(
        **(
            {
                "peer": types.InputPeerChannel(7, 9),
                "offset_id": 0,
                "offset_date": None,
                "add_offset": 0,
                "limit": 50,
                "max_id": 0,
                "min_id": 0,
                "hash": 0,
            }
            | changes
        )
    )


def test_bounded_channel_history_read_owns_outgoing_peer(tmp_path):
    original = history_request()

    async def rpc(request):
        assert request is not original and request.peer is not original.peer
        assert request.peer.channel_id == 7 and request.limit == 50
        return "public_metadata"

    with Store(tmp_path / "db") as store:
        assert asyncio.run(Reader(rpc, store).call(original)) == "public_metadata"


@pytest.mark.parametrize(
    "changes",
    [
        {"peer": types.InputPeerUser(1, 2)},
        {"limit": 1000},
        {"limit": True},
        {"offset_id": 1},
        {"add_offset": -1},
        {"hash": 1},
    ],
)
def test_history_guard_rejects_private_peer_or_unbounded_reads(tmp_path, changes):
    with Store(tmp_path / "db") as store:
        with pytest.raises(ValueError):
            asyncio.run(Reader(None, store).call(history_request(**changes)))


def hashtag_request(**changes):
    from telethon import types

    return functions.channels.SearchPostsRequest(
        **(
            dict(
                offset_rate=0,
                offset_peer=types.InputPeerEmpty(),
                offset_id=0,
                limit=20,
                hashtag="крафт",
                query=None,
                allow_paid_stars=None,
            )
            | changes
        )
    )


def test_free_hashtag_search_is_copied_without_financial_authorization(tmp_path):
    original = hashtag_request()

    async def rpc(request):
        original.allow_paid_stars = 100
        assert request is not original
        assert request.allow_paid_stars is None and request.query is None
        return "public_posts"

    with Store(tmp_path / "db") as db:
        assert asyncio.run(Reader(rpc, db).call(original)) == "public_posts"


@pytest.mark.parametrize(
    "changes",
    [
        {"allow_paid_stars": 0},
        {"allow_paid_stars": 1},
        {"allow_paid_stars": True},
        {"query": "craft"},
        {"hashtag": None},
        {"hashtag": "#craft"},
        {"limit": 1000},
        {"limit": True},
    ],
)
def test_public_search_paid_or_unbounded_variants_never_reach_rpc(tmp_path, changes):
    async def rpc(_):
        pytest.fail("Forbidden search reached RPC")

    with Store(tmp_path / "db") as db:
        with pytest.raises(ValueError, match="free hashtag"):
            asyncio.run(Reader(rpc, db).call(hashtag_request(**changes)))


def test_search_request_mutated_during_gate_wait_is_rejected(tmp_path):
    request = hashtag_request()

    async def sleep(_):
        request.allow_paid_stars = 1

    async def rpc(_):
        pytest.fail("Mutated financial authorization reached RPC")

    with Store(tmp_path / "db") as db:
        with pytest.raises(ValueError, match="free hashtag"):
            asyncio.run(Reader(rpc, db, sleep=sleep).call(request))


def test_search_network_failure_is_not_automatically_retried(tmp_path):
    calls = []

    async def rpc(_):
        calls.append(1)
        raise OSError("temporary network failure")

    with Store(tmp_path / "db") as db:
        with pytest.raises(OSError):
            asyncio.run(Reader(rpc, db, interval=0).call(hashtag_request()))
    assert len(calls) == 1


def test_physical_search_dispatch_gate_is_shared_across_readers(tmp_path, monkeypatch):
    import craft_hunter.transport as transport

    clock = Clock()
    clock.now = 100
    monkeypatch.setattr(transport.time, "time", lambda: clock.now)
    calls = []

    async def rpc(_):
        calls.append(clock.now)
        return "ok"

    with Store(tmp_path / "db") as first, Store(tmp_path / "db") as second:
        a = Reader(rpc, first, clock=lambda: clock.now, sleep=clock.sleep)
        b = Reader(rpc, second, clock=lambda: clock.now, sleep=clock.sleep)
        asyncio.run(a.call(hashtag_request()))
        with pytest.raises(transport.SearchCooldown):
            asyncio.run(b.call(hashtag_request()))
        clock.now = 130
        asyncio.run(b.call(hashtag_request()))
    assert calls == [100, 130]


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
