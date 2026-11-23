"""Offline acceptance for exact Portals assets and wallet preflight."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from telethon import types

from craft_hunter.flipping_cards import card
from craft_hunter.flipping_sources import Balance, PortalsSource
from craft_hunter.markets import FeeSchedule, HttpResponse, MarketSnapshot, Quote
from craft_hunter.portals_listing import PORTALS_SHARE_SOURCE, portals_share_url
from craft_hunter.purchase import Audience, PortalsPurchase, PurchaseCoordinator
from craft_hunter.telegram_gift_photo import telegram_preview

LISTING = "01a208ab-d923-704e-a1f5-b1057be97f03"
GIFT_URL = "https://t.me/nft/MythMask-155740"
SHARE = "https://t.me/portals/market?startapp=gift_" + LISTING
QUOTE = Quote(
    "portals",
    "collection",
    "ask",
    Decimal("9"),
    "GRAM",
    100,
    native_id=LISTING,
    gift_number=155740,
    telegram_reference="MythMask-155740",
    attributes=(("model", "Soft Bloom"), ("symbol", "Wepwawet"), ("backdrop", "Silver Blue")),
    exact_url=SHARE,
    exact_url_source=PORTALS_SHARE_SOURCE,
    self_owned=False,
    unlocked=True,
    single_gift=True,
    fiat_in_progress=False,
)


def test_verified_share_survives_rendering_and_ignores_wrong_lot():
    assert portals_share_url(LISTING) == SHARE
    assert portals_share_url(LISTING.upper()) == SHARE
    assert portals_share_url(LISTING + "_other") is None
    for suffix in ("_ref", "&other=1", "#fragment"):
        wrong = replace(QUOTE, exact_url=SHARE + suffix)
        _, markup = card(wrong, (), "sample", now=100)
        assert markup["inline_keyboard"][0][1]["text"] == "🔗 Открыть маркет"
    caption, markup = card(QUOTE, (), "sample", listing_review=True, now=100)
    assert "Проверка лота" in caption
    assert markup["inline_keyboard"][0][1] == {"text": "🔗 Открыть лот", "url": SHARE}


def _page(*, url=GIFT_URL, title="Myth Mask #155740", description=None, sizes=None):
    if description is None:
        description = "Model: Soft Bloom\nBackdrop: Silver Blue\nSymbol: Wepwawet"
    if sizes is None:
        sizes = [types.PhotoSize("m", 320, 320, 5000), types.PhotoSize("x", 640, 640, 9000)]
    photo = types.Photo(1, 2, b"ref", datetime.now(UTC), sizes, 2)
    return types.WebPage(1, url, url, 0, title=title, description=description, photo=photo)


def test_only_the_verified_unique_gift_webpage_can_supply_the_photo():
    assert telegram_preview(QUOTE, _page())[1].w == 640
    for page in (
        _page(url="https://t.me/nft/MythMask-155741"),
        _page(url=GIFT_URL + "?proxy=other"),
        _page(url=GIFT_URL.replace("t.me", "t.me.example")),
        _page(title="Myth Mask #1557400"),
        _page(description="Model: Soft Bloom\nBackdrop: Other\nSymbol: Wepwawet"),
        _page(description="Model: Silver Blue\nBackdrop: Soft Bloom\nSymbol: Wepwawet"),
        _page(sizes=[types.PhotoSize("x", 640, 640, 9_000_000)]),
    ):
        with pytest.raises(ValueError):
            telegram_preview(QUOTE, page)


class WalletAdapter:
    def __init__(self, response):
        self.response = response

    def read(self, path, query):
        assert path == "/users/wallets/" and query == {}
        return self.response


@pytest.mark.parametrize(
    ("response", "expected"),
    (
        (HttpResponse(500, {"message": "private", "balance": "99"}), "wallet_server_error"),
        (HttpResponse(429, {"message": "private"}), "wallet_rate_limited"),
        (HttpResponse(200, {"balance": "9"}), "wallet_schema_unverified"),
        (HttpResponse(200, {"balance": "9", "frozen_funds": 0}), "wallet_schema_unverified"),
        (HttpResponse(200, {"balance": "0", "frozen_funds": "0"}), ""),
    ),
)
def test_wallet_diagnosis_distinguishes_unavailable_from_zero(response, expected):
    balance = PortalsSource(WalletAdapter(response)).balance()
    assert balance.reason == expected
    assert balance.available == (None if expected else Decimal(0))
    assert balance.http_status == response.status


def test_preflight_preserves_wallet_blocker_without_exposing_balances():
    class Source:
        async def detail(self, collection, listing):
            return MarketSnapshot("portals", "ok", (QUOTE,))

        async def fees(self, collection):
            return MarketSnapshot("portals", "ok", fees=FeeSchedule(seller_rate=Decimal(".02")))

        async def balance(self):
            return Balance("GRAM", reason="wallet_server_error", http_status=500)

    intent = {"collection": "collection", "listing": LISTING, "currency": "GRAM", "price": "9"}
    result = asyncio.run(PortalsPurchase(Source()).preflight(intent, now=100))
    assert result.reason == "wallet_server_error"
    assert result.available is None and result.frozen is None


@pytest.mark.parametrize(
    ("fields", "reason"),
    (
        ({"single_gift": False}, "ask_bundle_or_unverified"),
        ({"single_gift": None}, "ask_bundle_or_unverified"),
        ({"fiat_in_progress": True}, "ask_restricted_or_unverified"),
        ({"fiat_in_progress": None}, "ask_restricted_or_unverified"),
    ),
)
def test_listing_review_blocks_bundle_and_fiat_before_wallet(fields, reason):
    class Source:
        async def detail(self, collection, listing):
            return MarketSnapshot("portals", "ok", (replace(QUOTE, **fields),))

    intent = {"collection": "collection", "listing": LISTING, "currency": "GRAM", "price": "9"}
    assert asyncio.run(PortalsPurchase(Source()).preflight(intent, now=100)).reason == reason


def test_callback_keeps_only_the_link_accepted_at_delivery(tmp_path):
    db = tmp_path / "purchases.sqlite"
    audience = Audience(11, 22, -33, 44, 55)
    with PurchaseCoordinator(db) as coordinator:
        legacy = coordinator.create(
            "portals",
            "collection",
            LISTING,
            "GRAM",
            Decimal(9),
            Decimal(9),
            audience,
            expires_at=200,
        )
        verified = coordinator.create(
            "portals",
            "collection",
            LISTING,
            "GRAM",
            Decimal(9),
            Decimal(9),
            audience,
            expires_at=200,
            exact_url=SHARE,
        )
    with PurchaseCoordinator(db) as coordinator:
        assert coordinator.bound_share_url(legacy, audience) is None
        assert coordinator.bound_share_url(verified, audience) == SHARE
        assert coordinator.bound_share_url(verified, replace(audience, message=56)) is None
