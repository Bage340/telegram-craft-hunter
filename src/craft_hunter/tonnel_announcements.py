"""Official Tonnel published listings as observations, without current market claims."""

import re
from decimal import Decimal

from .market_public_feed import PublicFeed, post_time
from .markets import Quote
from .public_controls import parse_public_posts

CHANNEL = "TonnelGift"
LOT = re.compile(r"https://t\.me/tonnel_network_bot/gift\?startapp=([1-9][0-9]{0,14})")
COLLECTION = re.compile(r"([^#\n]{1,80}) #([1-9][0-9]{0,11})")
PRICE = re.compile(r"Price: ([0-9]{1,12}(?:\.[0-9]{1,9})?) \$(TON|TONNEL|USDT)")
TRAIT = re.compile(r"(Model|Backdrop|Symbol): (.{1,90}?)\s*\((?:[0-9.]+%|[A-Za-z]+)\)")


def parse_announcements(html, *, now):
    quotes = []
    for post in parse_public_posts(html, CHANNEL):
        quote = _quote(post, now)
        if quote is not None:
            quotes.append(quote)
    return tuple(quotes)


def _quote(post, now):
    lines = [line.strip() for line in "".join(post["text"]).splitlines() if line.strip()]
    if len(lines) < 6 or lines[0] != "New Gift Listed":
        return None
    names = COLLECTION.fullmatch(lines[1])
    if names is None:
        return None
    if (published := post_time(post, now)) is None:
        return None
    name, number = names.groups()
    prices = [match.groups() for line in lines if (match := PRICE.fullmatch(line))]
    if len(prices) != 1 or (amount := Decimal(prices[0][0])) <= 0:
        return None
    traits = [
        (match[1].lower(), match[2].strip()) for line in lines if (match := TRAIT.fullmatch(line))
    ]
    if len(traits) != 3 or {kind for kind, _ in traits} != {"model", "backdrop", "symbol"}:
        return None
    slugs = set(post["slugs"])
    links = {href for href in post["links"] if LOT.fullmatch(href)}
    if len(slugs) != 1 or len(links) != 1:
        return None
    slug, link = slugs.pop(), links.pop()
    if slug.rsplit("-", 1)[-1] != number:
        return None
    return Quote(
        "tonnel",
        name,
        "ask",
        amount,
        prices[0][1],
        now,
        published,
        depth=0,
        status="announced",
        source=f"https://t.me/{CHANNEL}/{post['post_id']}",
        source_confidence="official_public_announcement",
        attributes=tuple(traits),
        native_id=LOT.fullmatch(link)[1],
        telegram_reference=slug,
        gift_number=int(number),
        gift_name=name,
        exact_url=link,
        exact_url_source="official_tonnel_public_post",
        unknown_reasons=("current_listing_unverified", "liquidity_unverified", "fees_unknown"),
        event_id=str(post["post_id"]),
    )


TONNEL_ANNOUNCEMENTS = PublicFeed(
    "tonnel-announcements", CHANNEL, "ask", "ANNOUNCEMENTS_ONLY", parse_announcements
)
