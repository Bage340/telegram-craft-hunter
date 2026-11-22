import pytest
from telethon import functions, types

from craft_hunter.transport import safe_read_request


def request(**changes):
    return functions.updates.GetChannelDifferenceRequest(
        **(
            dict(
                channel=types.InputChannel(10, 20),
                filter=types.ChannelMessagesFilterEmpty(),
                pts=123,
                limit=10,
            )
            | changes
        )
    )


def test_channel_difference_is_bounded_owned_read():
    original = request()
    outgoing = safe_read_request(original)
    original.channel.access_hash = 99
    original.pts = 1000
    assert outgoing is not original
    assert outgoing.channel.access_hash == 20 and outgoing.pts == 123
    assert type(outgoing.filter) is types.ChannelMessagesFilterEmpty
    assert outgoing.limit == 10 and outgoing.force is None


@pytest.mark.parametrize(
    "changes",
    [
        {"channel": types.InputChannelEmpty()},
        {"channel": types.InputChannel(True, 20)},
        {"channel": types.InputChannel(10, 0)},
        {"channel": types.InputPeerChannel(10, 20)},
        {"pts": 0},
        {"pts": True},
        {"pts": 2**31},
        {"limit": 9},
        {"limit": True},
        {"limit": 101},
        {"force": True},
        {"filter": types.ChannelMessagesFilter([])},
    ],
)
def test_invalid_channel_difference_rejected(changes):
    with pytest.raises(ValueError):
        safe_read_request(request(**changes))


def test_larger_official_bounded_page_is_owned():
    outgoing = safe_read_request(request(limit=100))
    assert outgoing.limit == 100 and outgoing.force is None
