import asyncio

import pytest
from telethon import functions, types

from craft_hunter.storage import Store
from craft_hunter.transport import Reader


def request(**changes):
    return functions.stories.SearchPostsRequest(
        **({"offset": "", "limit": 20, "hashtag": "крафт", "peer": None, "area": None} | changes)
    )


def test_only_global_public_story_hashtags_are_read_without_view_side_effect(tmp_path):
    original = request()

    async def rpc(actual):
        assert actual is not original
        assert actual.peer is None and actual.area is None and actual.hashtag == "крафт"
        return "stories"

    with Store(tmp_path / "db") as store:
        assert asyncio.run(Reader(rpc, store).call(original)) == "stories"


@pytest.mark.parametrize(
    "changes",
    [
        {"peer": types.InputPeerSelf()},
        {"area": object()},
        {"hashtag": None},
        {"hashtag": "craft words"},
        {"limit": 21},
        {"limit": True},
    ],
)
def test_scoped_or_unbounded_story_queries_cannot_reach_rpc(tmp_path, changes):
    async def rpc(_):
        pytest.fail("Forbidden story read reached network")

    with Store(tmp_path / "db") as store:
        with pytest.raises(ValueError, match="public story hashtag"):
            asyncio.run(Reader(rpc, store).call(request(**changes)))


def test_marking_stories_read_is_not_in_the_readonly_allowlist(tmp_path):
    async def rpc(_):
        pytest.fail("Story view must not be recorded")

    with Store(tmp_path / "db") as store:
        with pytest.raises(ValueError, match="read-only"):
            asyncio.run(
                Reader(rpc, store).call(
                    functions.stories.ReadStoriesRequest(types.InputPeerEmpty(), 1)
                )
            )
