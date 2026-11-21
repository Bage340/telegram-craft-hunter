import urllib.error
import urllib.request
import urllib.response
from email.message import Message
from io import BytesIO
from types import SimpleNamespace

import pytest

from craft_hunter.public_controls import parse_claims


def post(number=1, *, body=None, date="2026-11-21T08:00:00+00:00", channel="craftalerts"):
    body = body or '<b>Gift crafted:</b><br><a href="https://t.me/nft/Example-9">Example-9</a>'
    return (
        f'<div class="tgme_widget_message" data-post="{channel}/{number}">'
        '<div class="tgme_widget_message_text js-message_text">'
        f'{body}</div><a class="tgme_widget_message_date"><time datetime="{date}">'
        "08:00</time></a></div>"
    )


def test_public_claim_is_never_fresh_proof_or_owner_identity():
    rows = parse_claims(post(), channel="craftalerts", observed_at=1795248060)
    assert len(rows) == 1
    row = rows[0]
    assert row["slug"] == "Example-9" and row["kind"] == "external_craft_claim"
    assert row["craft_time"] is None and row["fresh_proven"] is False
    assert "owner_id" not in row
    assert row["published_at"] == 1795248000 and row["observed_at"] == 1795248060
    assert row["source_url"] == "https://t.me/craftalerts/1"


def test_burns_and_two_posts_are_separate_and_deduplicated():
    burn = '<b>Gifts burned:</b><a href="https://t.me/nft/Example-8">input</a>'
    rows = parse_claims(
        post() + post(2, body=burn) + post(), channel="craftalerts", observed_at=1795248060
    )
    assert [(r["slug"], r["kind"]) for r in rows] == [
        ("Example-9", "external_craft_claim"),
        ("Example-8", "external_burn_claim"),
    ]


def test_mixed_craft_and_burn_post_is_ambiguous_not_two_successes():
    body = (
        'Gift crafted: <a href="https://t.me/nft/Example-9">output</a>'
        '<br>Gifts burned: <a href="https://t.me/nft/Example-8">input</a>'
    )
    assert parse_claims(post(body=body), channel="craftalerts", observed_at=1795248060) == []


@pytest.mark.parametrize(
    "html",
    [
        post(channel="different"),
        post(date="2026-11-22T08:00:00+00:00"),
        post(date="2026-11-21T08:00:00"),
        post(body='<b>New crafts available</b><a href="https://t.me/nft/Example-9">gift</a>'),
        post(body='<b>Gift crafted:</b><a href="https://t.me.evil/nft/Example-9">gift</a>'),
    ],
)
def test_malformed_wrong_source_release_or_future_claim_is_not_accepted(html):
    assert parse_claims(html, channel="craftalerts", observed_at=1795248060) == []


def test_inputs_are_bounded_and_channel_path_cannot_be_injected():
    with pytest.raises(ValueError):
        parse_claims(post(), channel="../private", observed_at=1795248060)
    with pytest.raises(ValueError):
        parse_claims("x" * 1_000_001, channel="craftalerts", observed_at=1795248060)


def test_public_http_denial_has_one_attempt_and_no_cookies(monkeypatch):
    from craft_hunter.public_controls import fetch_claims

    calls = []

    def denied(request, timeout):
        calls.append(request)
        assert request.full_url == "https://t.me/s/craftalerts"
        assert request.get_method() == "GET" and request.data is None
        assert "Cookie" not in request.headers and "Authorization" not in request.headers
        raise urllib.error.HTTPError(request.full_url, 403, "denied", {}, None)

    monkeypatch.setattr("urllib.request.build_opener", lambda *args: SimpleNamespace(open=denied))
    with pytest.raises(urllib.error.HTTPError):
        fetch_claims("craftalerts")
    assert len(calls) == 1


def test_public_http_collects_only_bounded_expected_page(monkeypatch):
    from craft_hunter.public_controls import fetch_claims

    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def geturl(self):
            return "https://t.me/s/craftalerts"

        def read(self, maximum):
            assert maximum == 1_000_001
            return post().encode()

    monkeypatch.setattr(
        "urllib.request.build_opener",
        lambda *args: SimpleNamespace(open=lambda *a, **kw: Response()),
    )
    result = fetch_claims("craftalerts")
    assert result["status"] == 200 and len(result["claims"]) == 1
    assert result["claims"][0]["fresh_proven"] is False


def test_redirect_target_is_never_dispatched(monkeypatch):
    from craft_hunter.public_controls import fetch_claims

    urls = []

    class OfflineHTTPS(urllib.request.HTTPSHandler):
        def https_open(self, request):
            urls.append(request.full_url)
            headers = Message()
            headers["Location"] = "https://other.example/redirect-target"
            response = urllib.response.addinfourl(BytesIO(b""), headers, request.full_url, 302)
            response.msg = "Found"
            return response

    build = urllib.request.build_opener
    monkeypatch.setattr(
        "urllib.request.build_opener", lambda *handlers: build(OfflineHTTPS(), *handlers)
    )
    with pytest.raises(urllib.error.HTTPError) as exc:
        fetch_claims("craftalerts")
    assert exc.value.code == 302
    assert urls == ["https://t.me/s/craftalerts"]
