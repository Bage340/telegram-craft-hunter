import json
from dataclasses import replace

from craft_hunter.engine import Engine
from craft_hunter.models import inspect_gift, resolve_owner
from craft_hunter.storage import Store


def raw(crafted=False, burned=False, owner=True, model="January"):
    return {
        "_": "StarGiftUnique",
        "id": 901,
        "gift_id": 77,
        "title": "Desk Calendar",
        "slug": "DeskCalendar-9",
        "num": 9,
        "crafted": crafted,
        "burned": burned,
        "owner_id": {"_": "PeerUser", "user_id": 42} if owner else None,
        "attributes": [
            {
                "_": "StarGiftAttributeModel",
                "name": model,
                "document": {"id": 5},
                "rarity": {"_": "StarGiftAttributeRarityEpic"},
            }
        ],
    }


def snap(**kwargs):
    return inspect_gift({"gift": raw(**kwargs), "users": [{"id": 42, "username": "public_owner"}]})


def test_baseline_crafted_is_historical_and_never_notified(tmp_path):
    with Store(tmp_path / "db") as db:
        result = Engine(db).observe(snap(crafted=True), "scan", 100)
        assert result["kind"] == "historical_crafted"
        assert db.pending_events() == []
        assert result["craft_time"] is None


def test_reused_id_transition_survives_restart_and_deduplicates(tmp_path):
    path = tmp_path / "db"
    with Store(path) as db:
        Engine(db).observe(snap(), "scan", 100)
    with Store(path) as db:
        engine = Engine(db)
        event = engine.observe(snap(crafted=True), "scan", 103)
        assert event["kind"] == "confirmed_transition"
        assert event["window_start"] == 100
        assert event["window_end"] == 103
        assert event["craft_time"] is None
        assert engine.observe(snap(crafted=True), "scan", 104) is None
        assert len(db.pending_events()) == 1


def test_burn_and_rarity_are_not_success(tmp_path):
    with Store(tmp_path / "db") as db:
        engine = Engine(db)
        engine.observe(snap(), "scan", 100)
        assert engine.observe(snap(burned=True), "scan", 101) is None
        assert engine.observe(snap(crafted=True, burned=True), "scan", 102) is None
        assert db.pending_events() == []


def test_owner_change_does_not_create_new_craft(tmp_path):
    with Store(tmp_path / "db") as db:
        engine = Engine(db)
        engine.observe(snap(), "scan", 100)
        engine.observe(snap(crafted=True), "scan", 101)
        other = replace(snap(crafted=True), owner={"status": "hidden", "contact": "unknown"})
        assert engine.observe(other, "scan", 102) is None
        assert len(db.pending_events()) == 1


def test_changed_attributes_on_crafted_not_claimed_new_craft(tmp_path):
    with Store(tmp_path / "db") as db:
        engine = Engine(db)
        engine.observe(snap(crafted=True), "scan", 100)
        event = engine.observe(snap(crafted=True, model="Changed"), "scan", 102)
        assert event["kind"] == "crafted_attribute_change"
        assert db.pending_events() == []


def test_service_craft_event_is_distinct_but_replays_are_deduped(tmp_path):
    with Store(tmp_path / "db") as db:
        engine = Engine(db)
        event = engine.observe(
            snap(crafted=True), "update", 100, action_key="user:42:18", service_time=99
        )
        assert event["kind"] == "confirmed_service_event"
        assert engine.observe(snap(crafted=True), "update", 101, action_key="user:42:18") is None
        assert len(db.pending_events()) == 1


def test_distinct_service_events_and_old_catchup_do_not_depend_on_fingerprint(tmp_path):
    with Store(tmp_path / "db") as db:
        engine = Engine(db)
        first = engine.observe(
            snap(crafted=True), "update", 1000, action_key="user:42:1", service_time=999
        )
        second = engine.observe(
            snap(crafted=True), "update", 1010, action_key="user:42:2", service_time=1009
        )
        old = engine.observe(
            snap(crafted=True), "update", 2000, action_key="user:42:3", service_time=500
        )
        assert first["event_key"] != second["event_key"]
        assert old["kind"] == "historical_service_event"
        assert len(db.pending_events()) == 2


def test_reused_id_second_transition_is_not_suppressed_forever(tmp_path):
    with Store(tmp_path / "db") as db:
        engine = Engine(db)
        engine.observe(snap(), "scan", 1)
        first = engine.observe(snap(crafted=True), "scan", 2)
        engine.observe(snap(), "scan", 3)
        second = engine.observe(snap(crafted=True), "scan", 4)
        assert first["event_key"] != second["event_key"]
        assert len(db.pending_events()) == 2


def test_same_slug_with_different_instance_id_is_not_a_fresh_transition(tmp_path):
    with Store(tmp_path / "db") as db:
        engine = Engine(db)
        engine.observe(snap(), "scan", 1)
        event = engine.observe(replace(snap(crafted=True), id="different"), "scan", 2)
        assert event["kind"] == "historical_crafted"
        assert db.pending_events() == []


def test_hidden_no_username_and_host_are_different():
    assert resolve_owner(raw(owner=False), [], [])["status"] == "hidden"
    no_name = resolve_owner(raw(), [{"id": 42}], [])
    assert no_name["status"] == "public_id_no_username"
    assert no_name["contact"] == "unknown"
    hosted = raw(owner=False) | {"owner_address": "wallet", "host_id": {"user_id": 42}}
    result = resolve_owner(hosted, [{"id": 42, "username": "host"}], [])
    assert result["status"] == "blockchain_wallet"
    assert result.get("username") is None
    assert result.get("id") is None


def test_display_name_without_owner_id_is_not_a_verified_profile():
    gift = raw(owner=False) | {"owner_name": "Example @looks_like_username"}
    result = resolve_owner(gift, [], [])
    assert result["status"] == "display_name_only"
    assert result["display_name"] == "Example @looks_like_username"
    assert result.get("id") is None
    assert result.get("username") is None
    assert result.get("profile_url") is None
    assert result["contact"] == "unknown"


def test_missing_entity_does_not_mean_no_username():
    assert resolve_owner(raw(), [], [])["status"] == "public_id_entity_unavailable"
    empty = [{"_": "UserEmpty", "id": 42}]
    assert resolve_owner(raw(), empty, [])["status"] == "public_id_entity_unavailable"


def test_deletion_and_contact_restriction():
    assert resolve_owner(raw(), [{"id": 42, "deleted": True}], [])["contact"] == "unavailable"
    result = resolve_owner(
        raw(), [{"id": 42, "username": "a", "contact_require_premium": True}], []
    )
    assert result["contact"] == "premium_requirement_hint"


def test_error_cannot_replace_last_good_observation(tmp_path):
    with Store(tmp_path / "db") as db:
        engine = Engine(db)
        engine.observe(snap(), "scan", 100)
        db.record_request("getUnique", "error", 0.4, "FloodWaitError")
        assert json.loads(db.last("DeskCalendar-9")["payload"])["crafted"] is False


def test_outbox_sending_crash_is_uncertain_not_retried(tmp_path):
    path = tmp_path / "db"
    with Store(path) as db:
        engine = Engine(db)
        engine.observe(snap(), "scan", 100)
        event = engine.observe(snap(crafted=True), "scan", 101)
        db.delivery(event["event_key"], "sending")
    with Store(path) as db:
        db.recover_deliveries()
        assert db.pending_events() == []
        assert db.events()[0]["delivery"] == "uncertain"
