"""Reported MRKT public sale posts, kept isolated from valuation evidence."""

import re
from decimal import Decimal

from .market_public_feed import PublicFeed, post_time
from .markets import Quote
from .public_controls import parse_public_posts

CHANNEL = "mrktnotification"
GIFT_LINK = re.compile(r"https?://(?:telegram\.me|t\.me)/nft/([A-Za-z][A-Za-z0-9]{0,80}-[1-9]\d*)")
SALE_CONTEXT = re.compile(r"https://t\.me/mrkt/app\?startapp=feed[0-9a-f]{32}")
TITLE = re.compile(r"([^#\n]{1,80}) #([1-9]\d{0,11})")
PRICE = re.compile(r"🤑\s*Price: ([0-9]{1,12}(?:\.[0-9]{1,9})?) (GRAM|TON)")
TRAIT = re.compile(r"- (Model|Backdrop|Symbol): (.{1,90}?)\s*\([0-9.]*%\)")


def parse_sale_posts(html, *, now):
    return tuple(
        quote
        for post in parse_public_posts(html, CHANNEL)
        if (quote := _sale(post, now)) is not None
    )


def _sale(post, now):
    lines = [line.strip() for line in "".join(post["text"]).splitlines() if line.strip()]
    if len(lines) != 6 or lines[0].lstrip("⚡️ ") != "Gift Sold":
        return None
    title = TITLE.fullmatch(lines[1])
    listed = PRICE.fullmatch(lines[-1])
    recorded = post_time(post, now)
    if not title or not listed or not recorded:
        return None
    name, number = title.groups()
    amount, currency = Decimal(listed[1]), listed[2]
    slugs = {match[1] for link in post["links"] if (match := GIFT_LINK.fullmatch(link))}
    traits = [
        (match[1].lower(), match[2].strip())
        for line in lines[2:5]
        if (match := TRAIT.fullmatch(line))
    ]
    if amount <= 0 or len(slugs) != 1 or {k for k, _ in traits} != {"model", "symbol", "backdrop"}:
        return None
    slug = slugs.pop()
    if slug.rsplit("-", 1)[-1] != number:
        return None
    context = {link for link in post["post_links"] if SALE_CONTEXT.fullmatch(link)}
    return Quote(
        "mrkt",
        name,
        "trade",
        amount,
        currency,
        now,
        recorded,
        depth=0,
        status="reported_sale",
        source=f"https://t.me/{CHANNEL}/{post['post_id']}",
        source_confidence="official_public_announcement",
        attributes=tuple(traits),
        telegram_reference=slug,
        event_id=str(post["post_id"]),
        gift_number=int(number),
        gift_name=name,
        source_context_url=next(iter(context)) if len(context) == 1 else None,
        unknown_reasons=("unit_price_unverified", "coverage_unknown", "current_listing_unverified"),
    )


MRKT_REPORTED_SALES = PublicFeed(
    "mrkt-reported-sales", CHANNEL, "trade", "REPORTED_SALES_ONLY", parse_sale_posts
)
