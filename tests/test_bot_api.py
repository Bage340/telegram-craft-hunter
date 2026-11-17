import io
import json
import sqlite3
import urllib.error
from http.client import IncompleteRead

import pytest

from craft_hunter.bot_api import BotAPI, BotApiError, BotSnapshotStore, parse_unique_gift


def sample(*, slug="MythMask-1", rarity=None, per_mille=3, burned=False):
    return {
        "name": slug,
        "gift_id": "1234567",
        "model": {"name": "Rare Event", "rarity_per_mille": per_mille, "rarity": rarity},
        "backdrop": {"name": "Black"},
        "symbol": {"name": "Moon"},
        "is_burned": burned,
    }


def test_only_explicit_crafted_model_tier_is_positive():
    regular = parse_unique_gift("MythMask-1", sample(), 10)
    crafted = parse_unique_gift("MythMask-1", sample(rarity="uncommon", per_mille=0), 20)
    uncertain = parse_unique_gift("MythMask-1", sample(per_mille=0), 30)
    burned = parse_unique_gift("MythMask-1", sample(rarity="epic", per_mille=0, burned=True), 40)
    assert regular["state"] == "regular_model"
    assert crafted["state"] == "crafted_model" and crafted["tier"] == "uncommon"
    assert crafted["instance_id"] is None and crafted["owner_id"] is None
    assert uncertain["state"] == "unknown"
    assert burned["state"] == "burned"


def test_wrong_slug_rejected():
    with pytest.raises(BotApiError):
        parse_unique_gift("MythMask-1", sample(slug="MythMask-2"), 10)


def test_baseline_and_transition_survive_restart_without_duplicate(tmp_path):
    db = tmp_path / "bot.sqlite3"
    regular = parse_unique_gift("MythMask-1", sample(), 10)
    crafted = parse_unique_gift("MythMask-1", sample(rarity="uncommon", per_mille=0), 20)
    with BotSnapshotStore(db) as store:
        assert store.observe(regular) is None
        event = store.observe(crafted)
        assert event["kind"] == "crafted_model_transition_candidate"
        assert event["interval_start"] == 10 and event["interval_end"] == 20
        assert event["instance_id_confirmed"] is False
    crafted["observed_at"] = 30
    with BotSnapshotStore(db) as store:
        assert store.observe(crafted) is None
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM bot_events").fetchone()[0] == 1
        payload = json.loads(conn.execute("SELECT payload FROM bot_events").fetchone()[0])
        assert payload["kind"] == "crafted_model_transition_candidate"


def test_unknown_or_burned_snapshot_never_becomes_a_success(tmp_path):
    with BotSnapshotStore(tmp_path / "bot.sqlite3") as store:
        assert store.observe(parse_unique_gift("MythMask-1", sample(), 10)) is None
        assert store.observe(parse_unique_gift("MythMask-1", sample(per_mille=0), 20)) is None
        assert (
            store.observe(
                parse_unique_gift("MythMask-1", sample(rarity="epic", per_mille=0, burned=True), 30)
            )
            is None
        )
        assert store.events() == []


def test_historical_crafted_first_seen_is_not_a_fresh_event(tmp_path):
    with BotSnapshotStore(tmp_path / "bot.sqlite3") as store:
        assert (
            store.observe(parse_unique_gift("MythMask-1", sample(rarity="epic", per_mille=0), 10))
            is None
        )
        assert store.events() == []


def test_bot_api_reads_only_unique_gift_and_returns_sanitized_snapshot():
    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return None

        def read(self, _limit):
            return json.dumps({"ok": True, "result": sample(rarity="epic", per_mille=0)}).encode()

    class Opener:
        def open(self, request, timeout):
            assert request.full_url.endswith("/getUniqueGift")
            assert request.get_method() == "POST" and timeout == 20
            assert json.loads(request.data) == {"name": "MythMask-1"}
            return Response()

    snapshot, elapsed = BotAPI("123:" + "x" * 32, opener=Opener()).get_unique("MythMask-1")
    assert snapshot["state"] == "crafted_model" and elapsed >= 0
    assert "123:" not in json.dumps(snapshot)


def test_bot_api_rate_limit_and_network_error_do_not_leak_token():
    token = "123:" + "x" * 32

    class Limited:
        def open(self, request, timeout):
            raise urllib.error.HTTPError(
                request.full_url,
                429,
                "secret",
                {},
                io.BytesIO(b'{"ok":false,"error_code":429,"parameters":{"retry_after":37}}'),
            )

    with pytest.raises(BotApiError) as error:
        BotAPI(token, opener=Limited()).get_unique("MythMask-1")
    assert error.value.category == "rate_limited" and error.value.retry_after == 37
    assert token not in str(error.value) and error.value.__cause__ is None

    class Broken:
        def open(self, request, timeout):
            raise OSError(request.full_url)

    with pytest.raises(BotApiError) as error:
        BotAPI(token, opener=Broken()).get_unique("MythMask-1")
    assert error.value.category == "network_error" and token not in str(error.value)


def test_rate_limited_http_without_json_still_blocks_later_runs(tmp_path):
    from craft_hunter.bot_api import run_scan

    class Limited:
        calls = 0

        def open(self, request, timeout):
            self.calls += 1
            raise urllib.error.HTTPError(request.full_url, 429, "ignored", {}, io.BytesIO(b""))

    opener = Limited()
    api = BotAPI("123:" + "x" * 32, opener=opener)
    db = tmp_path / "cooldown.sqlite3"
    with BotSnapshotStore(db) as store:
        result = run_scan(api, store, ["MythMask-1"], rounds=1, interval=0, now=lambda: 100)
        assert result["stop_reason"] == "rate_limited"
    with BotSnapshotStore(db) as store:
        result = run_scan(api, store, ["MythMask-1"], rounds=1, interval=0, now=lambda: 101)
        assert result["stop_reason"] == "cooldown" and opener.calls == 1


def test_truncated_rate_limit_response_still_records_cooldown(tmp_path):
    from craft_hunter.bot_api import run_scan

    class Truncated:
        def read(self, _limit):
            raise IncompleteRead(b"", 50)

        def close(self):
            pass

    class Limited:
        def open(self, request, timeout):
            raise urllib.error.HTTPError(request.full_url, 429, "ignored", {}, Truncated())

    with BotSnapshotStore(tmp_path / "cooldown.sqlite3") as store:
        result = run_scan(
            BotAPI("123:" + "x" * 32, opener=Limited()),
            store,
            ["MythMask-1"],
            rounds=1,
            interval=0,
            now=lambda: 100,
        )
        assert result["stop_reason"] == "rate_limited"
        assert store.get_state("cooldown_until") > 100


def test_rate_limit_cooldown_persists_and_blocks_requests_after_restart(tmp_path):
    from craft_hunter.bot_api import run_scan

    class Limited:
        def __init__(self):
            self.calls = 0

        def get_unique(self, _slug):
            self.calls += 1
            raise BotApiError("rate_limited", status=429, retry_after=37)

    db = tmp_path / "bot.sqlite3"
    api = Limited()
    with BotSnapshotStore(db) as store:
        result = run_scan(api, store, ["MythMask-1"], rounds=1, interval=0, now=lambda: 100)
        assert result["stop_reason"] == "rate_limited" and api.calls == 1
    with BotSnapshotStore(db) as store:
        result = run_scan(api, store, ["MythMask-1"], rounds=1, interval=0, now=lambda: 110)
        assert result["stop_reason"] == "cooldown" and api.calls == 1


def test_bot_config_errors_are_sanitized(tmp_path):
    from craft_hunter.bot_api import load_bot_token

    path = tmp_path / "config.json"
    path.write_text('{"telegram":{"bot_token":"private-invalid-token"}}')
    with pytest.raises(BotApiError) as error:
        load_bot_token(path)
    assert "private-invalid-token" not in str(error.value)


def test_shared_cooldown_applies_across_different_observation_databases(tmp_path):
    from craft_hunter.bot_api import run_scan

    class Limited:
        calls = 0

        def get_unique(self, _slug):
            self.calls += 1
            raise BotApiError("rate_limited", status=429, retry_after=37)

    api = Limited()
    with BotSnapshotStore(tmp_path / "limits.sqlite3") as limits:
        with BotSnapshotStore(tmp_path / "first.sqlite3") as first:
            result = run_scan(
                api,
                first,
                ["MythMask-1"],
                rounds=1,
                interval=0,
                now=lambda: 100,
                cooldown_store=limits,
                gate_key="same-bot",
            )
            assert result["stop_reason"] == "rate_limited"
        with BotSnapshotStore(tmp_path / "second.sqlite3") as second:
            result = run_scan(
                api,
                second,
                ["MythMask-2"],
                rounds=1,
                interval=0,
                now=lambda: 101,
                cooldown_store=limits,
                gate_key="same-bot",
            )
            assert result["stop_reason"] == "cooldown" and api.calls == 1


def test_cooldown_is_checked_again_before_every_request(tmp_path):
    from craft_hunter.bot_api import run_scan

    with BotSnapshotStore(tmp_path / "limits.sqlite3") as limits:

        class TriggerCooldown:
            calls = 0

            def get_unique(self, slug):
                self.calls += 1
                # Simulate another authorized process imposing cooldown between two calls.
                if self.calls == 1:
                    with BotSnapshotStore(tmp_path / "limits.sqlite3") as other:
                        other.set_state("bot", 200)
                return parse_unique_gift(slug, sample(slug=slug), self.calls), 0.1

        api = TriggerCooldown()
        with BotSnapshotStore(tmp_path / "observations.sqlite3") as observations:
            result = run_scan(
                api,
                observations,
                ["MythMask-1", "MythMask-2"],
                rounds=1,
                interval=0,
                now=lambda: 100,
                cooldown_store=limits,
                gate_key="bot",
            )
        assert result["stop_reason"] == "cooldown" and api.calls == 1


def test_same_bot_has_same_exclusive_lock_across_different_databases(tmp_path):
    from craft_hunter.bot_api import account_lock_path
    from craft_hunter.instance import InstanceBusy, InstanceLock

    token = "123:" + "x" * 32
    lock = account_lock_path(tmp_path, token)
    assert lock == account_lock_path(tmp_path, token)
    assert token not in str(lock)
    with InstanceLock(lock):
        with pytest.raises(InstanceBusy):
            with InstanceLock(account_lock_path(tmp_path, token)):
                pass


def test_public_owner_distinguishes_unavailable_display_and_profile():
    from craft_hunter.bot_api import public_owner

    assert public_owner({"status": "error"})["status"] == "unknown"
    shown = public_owner(
        {"status": "public_page", "owner": {"status": "display_only", "display_name": "Emin"}}
    )
    assert shown["status"] == "display_only" and shown["owner_id"] is None
    assert shown["reason"] == "no_public_profile_link"
    linked = public_owner(
        {
            "status": "public_page",
            "owner": {
                "status": "public_profile_link",
                "username": "example",
                "profile_url": "https://t.me/example",
                "display_name": "E",
            },
        }
    )
    assert linked["status"] == "public_profile_link" and linked["owner_id"] is None
    assert linked["profile_url"] == "https://t.me/example"


def test_scan_persists_owner_separately_for_crafted_snapshot(tmp_path):
    from craft_hunter.bot_api import run_scan

    class API:
        def get_unique(self, slug):
            return parse_unique_gift(slug, sample(slug=slug, rarity="epic", per_mille=0), 10), 0.1

    def owner_probe(_slug):
        return {
            "status": "public_page",
            "http_status": 200,
            "owner": {"status": "display_only", "display_name": "Emin"},
        }

    db = tmp_path / "bot.sqlite3"
    with BotSnapshotStore(db) as store:
        result = run_scan(
            API(),
            store,
            ["MythMask-1"],
            rounds=1,
            interval=0,
            now=lambda: 100,
            owner_probe=owner_probe,
        )
        assert result["owner_checks"] == 1
    with sqlite3.connect(db) as conn:
        snapshot = json.loads(conn.execute("SELECT payload FROM bot_snapshots").fetchone()[0])
        assert snapshot["owner"]["status"] == "display_only"
        assert snapshot["owner_id"] is None and snapshot["owner_resolved_at"] is not None
