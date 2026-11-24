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
