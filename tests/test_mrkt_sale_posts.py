from decimal import Decimal

from craft_hunter.mrkt_sale_posts import parse_sale_posts

HTML = """<div class="tgme_widget_message" data-post="mrktnotification/27">
<div class="tgme_widget_message_text">⚡️ Gift Sold<br>
<a href="http://telegram.me/nft/PetSnake-99">Pet Snake #99</a><br>
- Model: Tempest (1.1%)<br>- Symbol: Mustang (%)<br>- Backdrop: Burnt Sienna (%)<br>
🤑Price: 8.75 GRAM</div>
<a class="tgme_widget_message_date"><time datetime="2026-11-24T06:00:00+00:00"></time></a>
</div>"""


def test_public_mrkt_sale_is_separate_from_private_api_and_unit_price():
    (quote,) = parse_sale_posts(HTML, now=1795500999)
    assert quote.market == "mrkt"
    assert quote.status == "reported_sale" and quote.side == "trade"
    assert quote.price == Decimal("8.75") and quote.currency == "GRAM"
    assert quote.native_id is None and quote.exact_url is None
    assert quote.telegram_reference == "PetSnake-99"
    assert quote.event_id == "27" and not quote.unit_price_verified
    assert parse_sale_posts(HTML.replace("PetSnake-99", "PetSnake-100"), now=1795500999) == ()
    assert parse_sale_posts(HTML.replace("Gift Sold", "Gift Listed"), now=1795500999) == ()


def test_public_source_context_link_does_not_become_an_exact_mrkt_listing():
    url = "https://t.me/mrkt/app?startapp=feed3d65a07143834f4d9a9c28f58497dd43"
    html = HTML.replace(
        "</div>\n<a class=", f'</div>\n<a href="{url}">Check it on MRKT</a>\n<a class='
    )
    (quote,) = parse_sale_posts(html, now=1795500999)
    assert quote.source_context_url == url
    assert quote.exact_url is None and quote.native_id is None
    (ambiguous,) = parse_sale_posts(
        html.replace(
            "Check it on MRKT</a>",
            'Check it on MRKT</a><a href="' + url.replace("43", "44") + '">Other</a>',
        ),
        now=1795500999,
    )
    assert ambiguous.source_context_url is None
