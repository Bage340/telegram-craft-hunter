from datetime import UTC, datetime

import pytest
from telethon import types

from craft_hunter import public_updates


def message(number=11, *, peer=None, date=1000, actor=2):
    return types.Message(
        number,
        peer or types.PeerChannel(10),
        datetime.fromtimestamp(date, UTC),
        "do not persist text",
        from_id=types.PeerUser(actor),
    )


def buffer():
    return public_updates.PublicUpdateBuffer(10, 1, after_message_id=10, now=lambda: 1001)


def test_only_new_public_messages_seed_native_authors():
    sink = buffer()
    users = [types.User(2, access_hash=20)]
    sink.accept(message(), users, route="difference")
    sink.accept(message(), users, route="raw_handler")
    assert len(sink.authors) == 1 and sink.authors[0].user_id == 2
    assert sink.counts["new_public_messages"] == 1
    assert sink.counts["duplicate_raw_handler"] == 1
    assert sink.message_ages == [1]
    assert sink.counts["verified_crafts"] == 0


@pytest.mark.parametrize(
    "bad",
    [
        message(peer=types.PeerUser(2)),
        message(peer=types.PeerChannel(11)),
        message(number=True),
        message(number=9),
        message(number=10),
        types.MessageEmpty(1, types.PeerChannel(10)),
    ],
)
def test_private_wrong_peer_malformed_and_prebootstrap_cannot_seed(bad):
    sink = buffer()
    sink.accept(bad, [types.User(2, access_hash=20)], route="raw_handler")
    assert not sink.authors and not sink.services


@pytest.mark.parametrize(
    "flags",
    [dict(bot=True), dict(deleted=True), dict(min=True), dict(is_self=True), dict(access_hash=0)],
)
def test_only_actual_usable_human_author_can_seed(flags):
    sink = buffer()
    sink.accept(message(), [types.User(2, **(dict(access_hash=20) | flags))], route="difference")
    assert not sink.authors


def test_raw_does_not_touch_private_entities():
    sink = buffer()

    class Private:
        message = message(peer=types.PeerUser(2))

        @property
        def _entities(self):
            pytest.fail("Private update entities must not be inspected")

    sink.raw(Private())
    assert not sink.seen_messages and not sink.authors


def test_exact_author_cap_and_replay_dedup():
    sink = buffer()
    for n in range(30):
        uid = n + 2
        sink.accept(
            message(n + 11, actor=uid), [types.User(uid, access_hash=20)], route="difference"
        )
    assert len(sink.authors) == 24 and len(sink.seen_authors) == 24


def test_passthrough_raw_uses_native_source_entities():
    sink = buffer()
    update = types.UpdateNewChannelMessage(message(), 50, 1)
    update._entities = {2: types.User(2, access_hash=20)}
    sink.raw(update)
    assert sink.counts["new_raw_handler"] == 1 and len(sink.authors) == 1


def test_difference_timeout_and_native_pts():
    response = types.updates.ChannelDifferenceEmpty(124, final=True, timeout=30)
    assert public_updates.difference_state(response, 123) == (124, 30)
    response.timeout = None
    assert public_updates.difference_state(response, 123) == (124, 1)
    response.final = False
    assert public_updates.difference_state(response, 123) == (124, 0)


@pytest.mark.parametrize(
    "response",
    [
        types.updates.ChannelDifferenceEmpty(122, final=True),
        types.updates.ChannelDifferenceEmpty(True, final=True),
        types.updates.ChannelDifferenceEmpty(123, final=False),
        types.updates.ChannelDifferenceEmpty(124, final=True, timeout=-1),
        object(),
    ],
)
def test_gap_or_invalid_native_state_fails_closed(response):
    with pytest.raises(ValueError):
        public_updates.difference_state(response, 123)


def test_plain_public_claim_is_not_a_native_service_action():
    sink = buffer()
    m = message()
    m.message = "I crafted it just now https://t.me/nft/Example-1"
    sink.accept(m, [], route="raw_handler")
    assert not sink.services and sink.counts["verified_crafts"] == 0


def test_native_craft_services_are_candidates_only_and_total_cap_persists():
    sink = buffer()
    for number in range(15):
        m = types.MessageService(
            number + 11,
            types.PeerChannel(10),
            date=datetime.fromtimestamp(1000, UTC),
            action=types.MessageActionStarGiftUnique(types.StarGift(1, None, 0, 0), craft=True),
        )
        sink.accept(m, [], route="difference")
        if sink.services:
            sink.services.popleft()
    assert sink.counts["native_craft_actions"] == 15
    assert sink.counts["services_admitted"] == 10
    assert sink.counts["service_queue_overflow"] == 5
    assert sink.counts["verified_crafts"] == 0


def test_native_checkpoint_admits_new_ids_despite_server_clock_offset():
    sink = public_updates.PublicUpdateBuffer(10, 1, after_message_id=10, now=lambda: 1001)
    sink.accept(message(11, date=1040), [types.User(2, access_hash=20)], route="raw_handler")
    assert len(sink.authors) == 1 and sink.counts["new_public_messages"] == 1
    assert sink.message_ages == [-39]
    assert sink.counts["verified_crafts"] == 0


def test_native_checkpoint_is_fixed_and_tolerates_reordered_deliveries():
    sink = public_updates.PublicUpdateBuffer(10, 1, after_message_id=10, now=lambda: 1001)
    for number in (10, 9, 13, 12, 13):
        sink.accept(message(number), [], route="difference")
    assert sink.seen_messages == {12, 13}
    assert sink.counts["before_checkpoint"] == 2
    assert sink.counts["duplicate_difference"] == 1


@pytest.mark.parametrize("boundary", [0, -1, True, 2**31])
def test_unknown_or_invalid_native_checkpoint_is_rejected(boundary):
    with pytest.raises(ValueError):
        public_updates.PublicUpdateBuffer(10, 1, after_message_id=boundary)
