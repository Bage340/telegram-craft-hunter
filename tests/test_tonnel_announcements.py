from craft_hunter.tonnel_announcements import parse_announcements

HTML = """<div class="tgme_widget_message" data-post="TonnelGift/19">
<div class="tgme_widget_message_text">New Gift Listed<br>
<a href="https://t.me/nft/MythMask-42">Myth Mask #42</a><br>
Model: Red Clay (1%)<br>Symbol: Bat (2%)<br>Backdrop: Black (1.5%)<br>
Price: 12.35 $TON<br>
<a href="https://t.me/tonnel_network_bot/gift?startapp=123">View Gift</a></div>
<a class="tgme_widget_message_date"><time datetime="2026-11-24T06:00:00+00:00"></time></a>
</div>"""


def test_tonnel_public_post_is_normalized_but_never_current_quote():
    now = 1795500999
    (quote,) = parse_announcements(HTML, now=now)
    assert quote.status == "announced" and quote.side == "ask"
    assert quote.price.as_tuple().exponent == -2
    assert quote.collection_id == "Myth Mask"
    assert quote.native_id == "123"
    assert quote.telegram_reference == "MythMask-42"
    assert dict(quote.attributes) == {"model": "Red Clay", "symbol": "Bat", "backdrop": "Black"}
    assert quote.photo_url is None and quote.exact_url.endswith("=123")
    assert quote.source_at < quote.observed_at
    assert parse_announcements(HTML.replace("MythMask-42", "MythMask-43"), now=now) == ()
    assert parse_announcements(HTML.replace("12.35 $TON", "12.35 $XYZ"), now=now) == ()
    assert parse_announcements(HTML.replace("startapp=123", "startapp=123&amp;x=1"), now=now) == ()
