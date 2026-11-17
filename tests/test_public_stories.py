from datetime import UTC, datetime

from craft_hunter.public_stories import public_publishers, story_references


def page(*, public=True, expired=False, bot=False, username="public_user"):
    return {
        "stories": [
            {
                "peer": {"user_id": 42},
                "story": {
                    "_": "StoryItem",
                    "id": 3,
                    "public": public,
                    "date": datetime.fromtimestamp(100, UTC),
                    "expire_date": datetime.fromtimestamp(150 if expired else 1000, UTC),
                    "caption": "",
                    "media_areas": [{"_": "MediaAreaStarGift", "slug": "Example-1"}],
                },
            }
        ],
        "users": [{"_": "User", "id": 42, "access_hash": 99, "username": username, "bot": bot}],
        "chats": [],
    }


def test_native_gift_story_area_is_exact_reference_not_owner_or_fresh_event():
    (ref,) = story_references(page(), observed_at=200)
    assert ref["slug"] == "Example-1" and ref["peer_type"] == "user"
    assert ref["source_url"] == "https://t.me/public_user/s/3"
    assert ref["fresh"] is False and ref["craft_time"] is None and "owner_id" not in ref
    assert ref["offset_utf16"] == -1 and ref["length_utf16"] == 0


def test_only_active_public_story_is_candidate():
    assert story_references(page(public=False), observed_at=200) == []
    assert story_references(page(expired=True), observed_at=200) == []


def test_verified_publisher_peer_can_select_profile_but_never_proves_gift_ownership():
    (publisher,) = public_publishers(page(), observed_at=200)
    assert publisher["peer"].user_id == 42 and publisher["peer"].access_hash == 99
    assert "owner_id" not in publisher
    assert public_publishers(page(bot=True), observed_at=200) == []
    raw = page()
    raw["users"][0]["min"] = True
    assert public_publishers(raw, observed_at=200) == []


def test_missing_username_does_not_get_an_invented_story_link():
    (ref,) = story_references(page(username=None), observed_at=200)
    assert ref["source_url"] == "" and ref["username"] == ""
    assert len(public_publishers(page(username=None), observed_at=200)) == 1
