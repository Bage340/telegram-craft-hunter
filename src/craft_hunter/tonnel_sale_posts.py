"""Tonnel's public sale announcements with the stated fields only."""

import re
from decimal import Decimal

from .market_public_feed import PublicFeed, post_time
from .markets import Quote
from .public_controls import parse_public_posts

CHANNEL = "GiftNotification"
TITLE = re.compile(r"([^#\n]{1,80}) #([1-9][0-9]{0,11})\s*🎁")
PRICE = re.compile(r"Price: ([0-9]{1,12}(?:\.[0-9]{1,9})?) (💰|TON|TONNEL|USDT)")
TYPES = {
    "Gift Sold",
    "Gift Sold (Internal Purchase)",
    "Offer Accepted",
    "Offer Accepted (Internal Purchase)",
}


def _sale(post, now):
    lines = [line.strip() for line in "".join(post["text"]).splitlines() if line.strip()]
    if len(lines) < 3 or lines[0] not in TYPES:
        return None
    title = TITLE.fullmatch(lines[1])
    price = PRICE.fullmatch(lines[2])
    published = post_time(post, now)
    slugs = set(post["slugs"])
    if not title or not price or published is None or len(slugs) != 1:
        return None
    name, number = title.groups()
    amount = Decimal(price[1])
    slug = slugs.pop()
    if amount <= 0 or slug.rsplit("-", 1)[-1] != number:
        return None
    currency = "UNKNOWN" if price[2] == "💰" else price[2]
    return Quote(
        "tonnel",
        name,
        "trade",
        amount,
        currency,
        now,
        published,
        depth=0,
        status="reported_sale",
        source=f"https://t.me/{CHANNEL}/{post['post_id']}",
        source_confidence="official_public_announcement",
        telegram_reference=slug,
        event_id=str(post["post_id"]),
        gift_number=int(number),
        gift_name=name,
        unknown_reasons=(
            "unit_price_unverified",
            "coverage_unknown",
            "current_listing_unverified",
            "fee_basis_unknown",
        ),
    )


def parse_tonnel_sales(html, *, now):
    return tuple(
        quote
        for post in parse_public_posts(html, CHANNEL)
        if (quote := _sale(post, now)) is not None
    )


TONNEL_REPORTED_SALES = PublicFeed(
    "tonnel-reported-sales", CHANNEL, "trade", "REPORTED_SALES_ONLY", parse_tonnel_sales
)
