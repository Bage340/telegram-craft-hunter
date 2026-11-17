from datetime import UTC, datetime

import pytest

from craft_hunter.public_posts import extract_references, reserve_search, store_references
from craft_hunter.storage import Store


def page(text, *, entities=None, chat=None):
    return {
        "messages": [
            {
                "_": "Message",
                "id": 7,
                "peer_id": {"channel_id": 11},
                "message": text,
                "entities": entities,
                "date": datetime.fromtimestamp(100, UTC),
            }
        ],
        "chats": [
            chat or {"_": "Channel", "id": 11, "broadcast": True, "username": "public_source"}
        ],
    }


def test_public_post_time_is_not_craft_time_and_sender_is_not_owner():
    refs = extract_references(
        page("Fresh craft https://t.me/nft/Example-1?track=private"), observed_at=200
    )
    assert len(refs) == 1
    assert refs[0]["slug"] == "Example-1" and refs[0]["published_at"] == 100
    assert refs[0]["fresh"] is False and refs[0]["craft_time"] is None
    assert "owner_id" not in refs[0] and "private" not in str(refs)
    assert refs[0]["source_url"] == "https://t.me/public_source/7"


def test_hidden_links_quote_offsets_are_utf16_and_duplicate_roles_remain_distinct():
    entities = [
        {
            "_": "MessageEntityTextUrl",
            "offset": 3,
            "length": 3,
            "url": "https://t.me/nft/Example-1",
        },
        {"_": "MessageEntityBlockquote", "offset": 3, "length": 3},
        {
            "_": "MessageEntityTextUrl",
            "offset": 7,
            "length": 3,
            "url": "https://t.me/nft/Example-1",
        },
    ]
    refs = extract_references(page("🎁 old new", entities=entities), observed_at=200)
    assert len(refs) == 2 and {r["quoted"] for r in refs} == {True, False}


@pytest.mark.parametrize(
    "url",
    [
        "https://t.me.evil.test/nft/Example-1",
        "https://evil.t.me/nft/Example-1",
        "https://user:secret@t.me/nft/Example-1",
        "https://t.me/nft/Example-1.evil",
        "https://t.me:8443/nft/Example-1",
    ],
)
def test_misleading_gift_urls_do_not_seed_requests(url):
    assert extract_references(page(url), observed_at=200) == []


def test_private_or_non_channel_context_is_not_accepted_as_public():
    assert (
        extract_references(
            page(
                "https://t.me/nft/Example-1",
                chat={
                    "_": "Channel",
                    "id": 11,
                    "broadcast": True,
                },
            ),
            observed_at=200,
        )
        == []
    )
    value = page("https://t.me/nft/Example-1")
    value["messages"][0]["peer_id"] = {"user_id": 11}
    assert extract_references(value, observed_at=200) == []


def test_attempt_gate_survives_restart_and_provenance_deduplicates(tmp_path):
    path = tmp_path / "db"
    with Store(path) as first, Store(path) as second:
        assert reserve_search(first, "craft", now=100)
        assert not reserve_search(second, "CRAFT", now=129.99)
        refs = extract_references(page("https://t.me/nft/Example-1"), observed_at=200)
        assert store_references(first, refs) == 1
        assert store_references(second, refs) == 0
        with pytest.raises(ValueError):
            reserve_search(first, "craft", now=200, interval=29)
    with Store(path) as restarted:
        assert reserve_search(restarted, "craft", now=130)
        assert restarted.db.execute("select count(*) from public_post_refs").fetchone()[0] == 1


@pytest.mark.parametrize(
    "entity",
    [
        {
            "_": "MessageEntityTextUrl",
            "offset": 1,
            "length": 1,
            "url": "https://t.me/nft/Example-1",
        },
        {
            "_": "MessageEntityTextUrl",
            "offset": -1,
            "length": 3,
            "url": "https://t.me/nft/Example-1",
        },
        {"_": "MessageEntityBlockquote", "offset": 3, "length": 99},
    ],
)
def test_invalid_utf16_entity_ranges_fail_closed(entity):
    assert (
        extract_references(
            page("🎁 https://t.me/nft/Example-1", entities=[entity]), observed_at=200
        )
        == []
    )


@pytest.mark.parametrize(
    "date",
    [
        datetime.fromtimestamp(100),
        datetime.fromtimestamp(201, UTC),
        float("nan"),
        float("inf"),
        -1,
        True,
        "100",
    ],
)
def test_invalid_or_future_publication_times_are_rejected(date):
    value = page("https://t.me/nft/Example-1")
    value["messages"][0]["date"] = date
    assert extract_references(value, observed_at=200) == []


@pytest.mark.parametrize("now", [float("nan"), float("inf"), -1, True, "100"])
def test_invalid_gate_times_are_not_persisted(tmp_path, now):
    with Store(tmp_path / "db") as store:
        with pytest.raises(ValueError):
            reserve_search(store, "craft", now=now)
        assert reserve_search(store, "craft", now=100)


def test_invalid_unicode_and_unbounded_messages_fail_closed():
    assert extract_references(page("\ud800 https://t.me/nft/Example-1"), observed_at=200) == []
    assert (
        extract_references(page("x" * 17000 + " https://t.me/nft/Example-1"), observed_at=200) == []
    )


def test_limits_apply_to_messages_and_distinct_reference_roles():
    value = page(" ".join(f"https://t.me/nft/Example-{i}" for i in range(1, 30)))
    value["messages"] *= 30
    refs = extract_references(value, observed_at=200)
    assert len(refs) == 20
    value = page("https://t.me/nft/Example-1")
    value["messages"] = [value["messages"][0] | {"id": i} for i in range(1, 30)]
    assert len(extract_references(value, observed_at=200)) == 20


def test_persisted_rows_do_not_retain_query_text_or_sender(tmp_path):
    value = page("Secret text https://t.me/nft/Example-1?token=private#secret")
    value["messages"][0].update(from_id={"user_id": 888}, post_author="Private Author")
    refs = extract_references(value, observed_at=200)
    with Store(tmp_path / "db") as store:
        assert store_references(store, refs) == 1
        rows = [dict(row) for row in store.db.execute("SELECT * FROM public_post_refs")]
    assert not any(
        secret in str(rows) for secret in ("Secret text", "private", "Private Author", "888")
    )
    assert rows[0]["peer_type"] == "channel" and rows[0]["object_id"] == 7


def test_alias_username_and_tl_response_are_supported():
    class Envelope:
        def to_dict(self):
            return page(
                "https://t.me/nft/Example-1",
                chat={
                    "_": "Channel",
                    "id": 11,
                    "broadcast": True,
                    "usernames": [{"username": "public_alias", "active": True}],
                },
            )

    assert (
        extract_references(Envelope(), observed_at=200)[0]["source_url"]
        == "https://t.me/public_alias/7"
    )


def test_content_references_is_shared_without_owner_or_publication_fields():
    from craft_hunter.public_posts import content_references

    assert content_references(
        "🎁 old",
        [
            {
                "_": "MessageEntityTextUrl",
                "offset": 3,
                "length": 3,
                "url": "https://t.me/nft/Example-1",
            },
            {"_": "MessageEntityBlockquote", "offset": 3, "length": 3},
        ],
    ) == [{"slug": "Example-1", "quoted": True, "offset_utf16": 3, "length_utf16": 3}]


def test_invalid_unicode_in_hidden_url_is_rejected():
    value = page(
        "link",
        entities=[
            {
                "_": "MessageEntityTextUrl",
                "offset": 0,
                "length": 4,
                "url": "https://t.me/nft/Example-1?secret=\ud800",
            }
        ],
    )
    assert extract_references(value, observed_at=200) == []


def test_generic_story_rows_have_no_freshness_inference(tmp_path):
    refs = extract_references(page("https://t.me/nft/Example-1"), observed_at=200)
    refs[0].update(
        source_kind="public_story",
        peer_type="user",
        username="",
        source_url="",
        offset_utf16=-1,
        length_utf16=0,
    )
    refs[0].pop("fresh")
    refs[0].pop("craft_time")
    with Store(tmp_path / "db") as store:
        assert store_references(store, refs) == 1
        row = dict(store.db.execute("SELECT * FROM public_post_refs").fetchone())
    assert row["fresh"] == 0 and row["craft_time"] is None and row["peer_type"] == "user"


@pytest.mark.parametrize(
    "url, expected",
    [
        ("t.me/nft/Example-1", ["Example-1"]),
        ("t.me.evil.test/nft/Example-1", []),
        ("t.me:443/nft/Example-1", []),
        ("user:secret@t.me/nft/Example-1", []),
        ("t.me/nft/Example-1.evil", []),
    ],
)
def test_bare_entity_url_uses_exact_domain_and_utf16_span(url, expected):
    refs = extract_references(
        page(
            "🎁 " + url,
            entities=[
                {
                    "_": "MessageEntityUrl",
                    "offset": 3,
                    "length": len(url),
                }
            ],
        ),
        observed_at=200,
    )
    assert [ref["slug"] for ref in refs] == expected
    if refs:
        assert refs[0]["offset_utf16"] == 3 and refs[0]["length_utf16"] == len(url)
