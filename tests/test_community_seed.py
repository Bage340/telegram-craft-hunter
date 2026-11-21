from telethon import types

from craft_hunter.community_seed import authors


def user(number=1, **changes):
    return {
        "_": "User",
        "id": number,
        "access_hash": 123,
        "emoji_status": {
            "_": "EmojiStatusCollectible",
            "slug": "Example-9",
            "collectible_id": 99,
            "until": None,
        },
    } | changes


def message(number=1, channel=7):
    return {
        "_": "Message",
        "peer_id": {"_": "PeerChannel", "channel_id": channel},
        "from_id": {"_": "PeerUser", "user_id": number},
    }


def test_only_actual_public_message_authors_supply_gift_seeds_not_mentions():
    rows = authors({"messages": [message()], "users": [user(2), user()]}, channel_id=7, now=100)
    assert len(rows) == 1 and rows[0]["peer"].user_id == 1
    assert rows[0]["slug"] == "Example-9" and rows[0]["collectible_id"] == 99
    assert rows[0]["owner_verified"] is False and rows[0]["fresh_proven"] is False


def test_min_bot_deleted_hashless_and_expired_or_plain_emoji_are_not_seeds():
    variants = [
        user(min=True),
        user(bot=True),
        user(deleted=True),
        user(access_hash=None),
        user(emoji_status={"_": "EmojiStatus", "document_id": 99}),
        user(
            emoji_status={
                "_": "EmojiStatusCollectible",
                "slug": "Example-9",
                "collectible_id": 99,
                "until": 99,
            }
        ),
    ]
    for entity in variants:
        assert authors({"messages": [message()], "users": [entity]}, channel_id=7, now=100) == []


def test_wrong_chat_history_cannot_seed_and_author_count_is_two():
    page = {"messages": [message(1, channel=8)], "users": [user()]}
    assert authors(page, channel_id=7, now=100) == []
    page = {"messages": [message(n) for n in range(1, 6)], "users": [user(n) for n in range(1, 6)]}
    assert len(authors(page, channel_id=7, now=100)) == 2


def test_real_telethon_self_user_is_not_an_unknown_author():
    status = types.EmojiStatusCollectible(99, 1, "Example", "Example-9", 2, 1, 1, 1, 1)
    own = types.User(1, is_self=True, access_hash=123, emoji_status=status)
    page = {"messages": [message()], "users": [own]}
    assert authors(page, channel_id=7, now=100) == []
    own.is_self = False
    assert len(authors(page, channel_id=7, now=100)) == 1
