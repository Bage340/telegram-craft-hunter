from decimal import Decimal

from craft_hunter.tonnel_sale_posts import parse_tonnel_sales

HTML = """<div class="tgme_widget_message" data-post="GiftNotification/21">
<div class="tgme_widget_message_text">Gift Sold (Internal Purchase)<br>
<a href="https://t.me/nft/MythMask-42">Myth Mask #42  🎁</a><br>Price: 1.234 💰</div>
<a class="tgme_widget_message_date"><time datetime="2026-11-24T06:00:00+00:00"></time></a>
</div>"""


def test_tonnel_reports_dont_infer_currency_or_promote_sweeps():
    now = 1795500999
    (sale,) = parse_tonnel_sales(HTML, now=now)
    assert sale.status == "reported_sale"
    assert sale.currency == "UNKNOWN" and sale.price == Decimal("1.234")
    assert sale.telegram_reference == "MythMask-42" and not sale.unit_price_verified
    assert sale.exact_url is None and sale.native_id is None and sale.depth == 0
    assert (
        parse_tonnel_sales(HTML.replace("Gift Sold (Internal Purchase)", "Gifts Swept"), now=now)
        == ()
    )
    assert parse_tonnel_sales(HTML.replace("MythMask-42", "MythMask-43"), now=now) == ()


def test_public_archive_deduplicates_and_cannot_create_current_quotes(tmp_path, monkeypatch):
    from craft_hunter import market_public_feed
    from craft_hunter.tonnel_sale_posts import TONNEL_REPORTED_SALES

    monkeypatch.setattr(market_public_feed.time, "time", lambda: 1795500999)
    monkeypatch.setattr(
        market_public_feed,
        "fetch_public_channel",
        lambda channel: (HTML, 1795500999, 0.5),
    )
    observe = TONNEL_REPORTED_SALES._collect
    first, second = observe(tmp_path), observe(tmp_path)
    assert first["archived_new"] == first["archived_30d"] == 1
    assert second["archived_new"] == 0 and second["current_quotes"] == 0
