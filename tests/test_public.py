import pytest

from craft_hunter.public import parse_page


def test_public_page_is_candidate_not_raw_craft_confirmation():
    html = """<table class="tgme_gift_table"><tr><th>Owner</th>
    <td><a href="https://t.me/public_owner">Owner</a></td></tr>
    <tr><th>Model</th><td>Ruby <mark>Legendary</mark></td></tr></table>"""
    result = parse_page(html, "DeskCalendar-9")
    assert result["attributes"]["Model"] == "Ruby Legendary"
    assert result["craft_confirmed"] is False
    assert result["craft_candidate"] is True
    assert result["owner"]["username"] == "public_owner"
    assert result["owner"].get("id") is None


def test_real_model_named_rare_event_is_not_a_craft_tier():
    html = """<table class="tgme_gift_table"><tr><th>Model</th>
    <td>Rare Event <mark>0.7%</mark></td></tr></table>"""
    assert parse_page(html, "DeskCalendar-200000")["craft_candidate"] is False


def test_missing_page_with_http_200_is_not_gift():
    assert (
        parse_page('<a href="tg://nft?slug=Unknown-1">Open</a>', "Unknown-1")["status"]
        == "unavailable_or_unrecognized"
    )


def test_gifted_by_link_is_not_current_owner():
    html = """<table class="tgme_gift_table"><tr><th>Owner</th><td>@some_label</td></tr>
    <tr><th>Model</th><td>Ordinary <mark>2%</mark></td></tr>
    <tr><th colspan="2">Gifted by <a href="https://t.me/sender">Sender</a></th></tr></table>"""
    owner = parse_page(html, "DeskCalendar-9")["owner"]
    assert owner["status"] == "display_only"
    assert owner.get("username") is None


@pytest.mark.parametrize("slug", ["../bad", "x\n-1", "http://evil", "DeskCalendar-0"])
def test_public_slug_never_allows_arbitrary_url(slug):
    with pytest.raises(ValueError):
        parse_page("", slug)
