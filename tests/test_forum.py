import asyncio
import sqlite3
from dataclasses import replace

import pytest

from craft_hunter.dedicated_bot import DispatchGuardRejected
from craft_hunter.forum import CraftEligibility, ForumError, ForumRouter
from craft_hunter.storage import Store

CHAT = -1001234567890


class TelegramFixture:
    """Bot API boundary fixture; never opens a connection."""

    def __init__(self):
        self.calls = []
        self.chat = {"id": CHAT, "type": "supergroup", "is_forum": True}
        self.owner = {"user": {"id": 11}, "status": "creator"}
        self.bot = {
            "user": {"id": 22},
            "status": "administrator",
            "can_manage_topics": True,
        }
        self.failure = None
        self.send_result = None
        self.thread = 100

    async def call(self, method, parameters):
        self.calls.append((method, dict(parameters)))
        if method == "getChat":
            return {"ok": True, "result": self.chat}
        if method == "getChatMember":
            member = self.owner if parameters["user_id"] == 11 else self.bot
            return {"ok": True, "result": member}
        if self.failure:
            raise self.failure
        if method == "createForumTopic":
            self.thread += 1
            return {"ok": True, "result": {"message_thread_id": self.thread}}
        if method == "sendMessage":
            if self.send_result is not None:
                return self.send_result
            return {
                "ok": True,
                "result": {
                    "message_id": 700,
                    "chat": {"id": CHAT},
                    "message_thread_id": parameters["message_thread_id"],
                },
            }
        raise AssertionError(method)

    def writes(self, method):
        return [parameters for name, parameters in self.calls if name == method]

    async def call_guarded(self, method, parameters, guard):
        if guard() is not True:
            raise DispatchGuardRejected("dispatch_guard_rejected")
        return await self.call(method, parameters)


def router(store, transport, chat_id=CHAT):
    return ForumRouter(
        store,
        transport,
        approved_chat_id=chat_id,
        owner_user_id=11,
        bot_user_id=22,
    )


def test_three_topics_route_messages_and_survive_restart(tmp_path):
    api = TelegramFixture()
    path = tmp_path / "forum.sqlite3"
    with Store(path) as store:
        routes = router(store, api)
        assert asyncio.run(routes.ensure_topics()) == {
            "craft": 101,
            "flipping": 102,
            "control": 103,
        }
        for purpose in ("craft", "flipping", "control"):
            assert asyncio.run(routes.send_test(purpose, f"setup-{purpose}")).status == "sent"
        assert [p["message_thread_id"] for p in api.writes("sendMessage")] == [101, 102, 103]
        assert all(p["chat_id"] == CHAT for p in api.writes("sendMessage"))
    with Store(path) as store:
        routes = router(store, api)
        assert asyncio.run(routes.ensure_topics())["control"] == 103
        result = asyncio.run(routes.send_test("control", "setup-control"))
        assert (result.status, result.message_id) == ("sent", 700)
        assert len(api.writes("createForumTopic")) == 3
        assert len(api.writes("sendMessage")) == 3


@pytest.mark.parametrize("chat_id", [None, 0, 123, True, "-1001234567890"])
def test_unapproved_or_invalid_destination_cannot_make_requests(tmp_path, chat_id):
    api = TelegramFixture()
    with Store(tmp_path / "db") as store:
        with pytest.raises(ForumError, match="approved_chat_id"):
            router(store, api, chat_id)
    assert api.calls == []


@pytest.mark.parametrize(
    "change",
    [
        {"id": -100999},
        {"type": "group"},
        {"is_forum": False},
        {"username": "public_group"},
        {"active_usernames": ["public_group"]},
    ],
)
def test_public_or_wrong_group_is_rejected_before_topic_creation(tmp_path, change):
    api = TelegramFixture()
    api.chat.update(change)
    with Store(tmp_path / "db") as store:
        with pytest.raises(ForumError, match="private_forum"):
            asyncio.run(router(store, api).ensure_topics())
    assert not api.writes("createForumTopic")


@pytest.mark.parametrize(
    "target,change",
    [
        ("owner", {"status": "left"}),
        ("owner", {"status": "member"}),
        ("owner", {"user": {"id": 55}}),
        ("bot", {"status": "member"}),
        ("bot", {"can_manage_topics": False}),
        ("bot", {"can_send_messages": False}),
        ("bot", {"user": {"id": 44}}),
    ],
)
def test_membership_and_bot_permissions_are_checked(tmp_path, target, change):
    api = TelegramFixture()
    getattr(api, target).update(change)
    with Store(tmp_path / "db") as store:
        with pytest.raises(ForumError):
            asyncio.run(router(store, api).ensure_topics())
    assert not api.writes("createForumTopic")


def test_create_timeout_is_terminal_across_restart_and_does_not_leak(tmp_path):
    api = TelegramFixture()
    api.failure = TimeoutError("secret-token")
    path = tmp_path / "db"
    with Store(path) as store:
        with pytest.raises(ForumError, match="topic_uncertain") as error:
            asyncio.run(router(store, api).ensure_topics())
        assert "secret-token" not in str(error.value)
        row = store.db.execute("SELECT * FROM forum_topics").fetchone()
        assert row["purpose"] == "craft" and row["status"] == "uncertain"
    api.failure = None
    with Store(path) as store:
        with pytest.raises(ForumError, match="topic_uncertain"):
            asyncio.run(router(store, api).ensure_topics())
    assert len(api.writes("createForumTopic")) == 1


def test_send_timeout_never_replays_across_restart(tmp_path):
    api = TelegramFixture()
    path = tmp_path / "db"
    with Store(path) as store:
        routes = router(store, api)
        asyncio.run(routes.ensure_topics())
        api.failure = TimeoutError("secret-token")
        result = asyncio.run(routes.send("flipping", "paper signal", "event-1"))
        assert (result.status, result.error) == ("uncertain", "send_not_acknowledged")
    api.failure = None
    with Store(path) as store:
        result = asyncio.run(router(store, api).send("flipping", "paper signal", "event-1"))
        assert result.status == "uncertain"
    assert len(api.writes("sendMessage")) == 1


@pytest.mark.parametrize(
    "response,status",
    [
        ({"ok": False, "error_code": 400, "description": "secret-token"}, "failed"),
        ({"ok": False, "error_code": 500}, "uncertain"),
        (
            {
                "ok": True,
                "result": {"message_id": 7, "chat": {"id": -100999}, "message_thread_id": 103},
            },
            "uncertain",
        ),
        (
            {
                "ok": True,
                "result": {"message_id": 7, "chat": {"id": CHAT}, "message_thread_id": 999},
            },
            "uncertain",
        ),
    ],
)
def test_rejection_and_wrong_acknowledgement_do_not_become_sent(tmp_path, response, status):
    api = TelegramFixture()
    with Store(tmp_path / "db") as store:
        routes = router(store, api)
        asyncio.run(routes.ensure_topics())
        api.send_result = response
        result = asyncio.run(routes.send("control", "test", "test-1"))
        assert result.status == status
        assert "secret-token" not in str(result)
        assert asyncio.run(routes.send("control", "test", "test-1")).status == status
    assert len(api.writes("sendMessage")) == 1


def test_craft_requires_fresh_craft_verified_owner_and_unlisted(tmp_path):
    api = TelegramFixture()
    evidence = CraftEligibility(
        crafted=True,
        fresh=True,
        owner_status="owner_peer_verified",
        listing_status="unlisted",
    )
    with Store(tmp_path / "db") as store:
        routes = router(store, api)
        asyncio.run(routes.ensure_topics())
        invalid = [
            None,
            replace(evidence, crafted=False),
            replace(evidence, fresh=False),
            replace(evidence, owner_status="display_name_only"),
            replace(evidence, owner_status="stale"),
            replace(evidence, listing_status="unknown"),
            replace(evidence, listing_status="listed"),
        ]
        for item in invalid:
            with pytest.raises(ForumError, match="craft_ineligible"):
                asyncio.run(routes.send("craft", "gift", "craft-1", craft=item))
        assert not api.writes("sendMessage")
        with pytest.raises(ForumError, match="craft_ineligible"):
            asyncio.run(routes.send("craft", "gift", "craft-1", craft=evidence))
        assert not api.writes("sendMessage")


def test_dedupe_key_cannot_be_reused_with_different_content_or_route(tmp_path):
    api = TelegramFixture()
    with Store(tmp_path / "db") as store:
        routes = router(store, api)
        asyncio.run(routes.ensure_topics())
        asyncio.run(routes.send("flipping", "one", "shared-key"))
        for purpose, text in [("control", "one"), ("flipping", "two")]:
            with pytest.raises(ForumError, match="dedupe_conflict"):
                asyncio.run(routes.send(purpose, text, "shared-key"))
    assert len(api.writes("sendMessage")) == 1


def test_poll_setting_is_versioned_persistent_and_cannot_go_below_30(tmp_path):
    api = TelegramFixture()
    path = tmp_path / "db"
    with Store(path) as store:
        routes = router(store, api)
        assert routes.settings().poll_interval_seconds == 30
        for seconds in [29, float("nan"), float("inf"), True, "60"]:
            with pytest.raises(ForumError, match="poll_interval"):
                routes.set_poll_interval(seconds, expected_version=1)
        updated = routes.set_poll_interval(60, expected_version=1)
        assert (updated.version, updated.poll_interval_seconds) == (2, 60)
        with pytest.raises(ForumError, match="settings_conflict"):
            routes.set_poll_interval(90, expected_version=1)
    with Store(path) as store:
        state = router(store, api).settings()
        assert (state.version, state.poll_interval_seconds) == (2, 60)
        assert store.db.execute("SELECT count(*) FROM forum_settings").fetchone()[0] == 2
    assert api.calls == []


def test_additive_schema_preserves_existing_database(tmp_path):
    path = tmp_path / "db"
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE unrelated(value TEXT)")
        connection.execute("INSERT INTO unrelated VALUES('keep')")
    with Store(path) as store:
        router(store, TelegramFixture())
        assert store.db.execute("SELECT value FROM unrelated").fetchone()[0] == "keep"


@pytest.mark.parametrize("member", [None, [], "invalid"])
def test_malformed_member_response_is_sanitized_before_writes(tmp_path, member):
    api = TelegramFixture()
    api.owner["user"] = member
    with Store(tmp_path / "db") as store:
        with pytest.raises(ForumError, match="owner_admin_required"):
            asyncio.run(router(store, api).ensure_topics())
    assert not api.writes("createForumTopic")


@pytest.mark.parametrize("mutation", ["create", "send"])
def test_cancelled_mutation_is_durably_uncertain(tmp_path, mutation):
    api = TelegramFixture()
    path = tmp_path / "db"
    with Store(path) as store:
        routes = router(store, api)
        if mutation == "send":
            asyncio.run(routes.ensure_topics())
        api.failure = asyncio.CancelledError()
        with pytest.raises(asyncio.CancelledError):
            if mutation == "create":
                asyncio.run(routes.ensure_topics())
            else:
                asyncio.run(routes.send("control", "test", "cancelled"))
    api.failure = None
    with Store(path) as store:
        routes = router(store, api)
        if mutation == "create":
            with pytest.raises(ForumError, match="topic_uncertain"):
                asyncio.run(routes.ensure_topics())
            assert len(api.writes("createForumTopic")) == 1
        else:
            assert asyncio.run(routes.send("control", "test", "cancelled")).status == "uncertain"
            assert len(api.writes("sendMessage")) == 1


def test_two_routers_cannot_send_one_dedupe_key_twice(tmp_path):
    api = TelegramFixture()

    async def exercise(first, second):
        entered, release = asyncio.Event(), asyncio.Event()
        original = api.call

        async def slow_send(method, parameters):
            if method == "sendMessage":
                entered.set()
                await release.wait()
            return await original(method, parameters)

        api.call = slow_send
        pending = asyncio.create_task(first.send("control", "test", "concurrent"))
        await entered.wait()
        other = await second.send("control", "test", "concurrent")
        assert other.status == "uncertain"
        release.set()
        assert (await pending).status == "sent"

    with Store(tmp_path / "db") as store, Store(tmp_path / "db") as other_store:
        first, second = router(store, api), router(other_store, api)
        asyncio.run(first.ensure_topics())
        asyncio.run(exercise(first, second))
    assert len(api.writes("sendMessage")) == 1


def test_bot_permission_revocation_blocks_new_send(tmp_path):
    api = TelegramFixture()
    with Store(tmp_path / "db") as store:
        routes = router(store, api)
        asyncio.run(routes.ensure_topics())
        api.bot["can_manage_topics"] = False
        with pytest.raises(ForumError, match="bot_topic_and_send_permissions_required"):
            asyncio.run(routes.send("control", "test", "revoked"))
        assert not api.writes("sendMessage")


def test_two_routers_do_not_create_duplicate_topics(tmp_path):
    api = TelegramFixture()

    async def exercise(first, second):
        entered, release = asyncio.Event(), asyncio.Event()
        original = api.call

        async def slow_create(method, parameters):
            if method == "createForumTopic":
                entered.set()
                await release.wait()
            return await original(method, parameters)

        api.call = slow_create
        pending = asyncio.create_task(first.ensure_topics())
        await entered.wait()
        with pytest.raises(ForumError, match="topic_uncertain"):
            await second.ensure_topics()
        release.set()
        assert await pending == {"craft": 101, "flipping": 102, "control": 103}

    with Store(tmp_path / "db") as store, Store(tmp_path / "db") as other_store:
        asyncio.run(exercise(router(store, api), router(other_store, api)))
    assert len(api.writes("createForumTopic")) == 3
