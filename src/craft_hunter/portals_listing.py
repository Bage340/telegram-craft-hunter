"""Portals listing links verified against the official mini-app share action."""

import json
from decimal import Decimal
from uuid import UUID

PORTALS_SHARE_SOURCE = "verified_portals_miniapp_share"
PORTALS_LISTINGS = "https://t.me/portals/market?startapp=gift_"


def portals_share_url(native_id: object) -> str | None:
    if not isinstance(native_id, str) or len(native_id) != 36:
        return None
    try:
        listing = str(UUID(native_id))
    except ValueError:
        return None
    if native_id.lower() != listing:
        return None
    return PORTALS_LISTINGS + listing


def trait_rarities(quote):
    traits, rarity = dict(quote.attributes), {}
    try:
        raw = json.loads(quote.raw_attributes, parse_float=Decimal)
    except (TypeError, ValueError):
        return rarity
    if not isinstance(raw, list):
        return rarity
    for row in raw:
        if not isinstance(row, dict):
            continue
        key, per_mille = row.get("type"), row.get("rarity_per_mille")
        if (
            key in ("model", "backdrop", "symbol")
            and traits.get(key) == row.get("value")
            and type(per_mille) in (int, Decimal)
            and Decimal(per_mille).is_finite()
            and 0 < per_mille <= 1000
        ):
            rarity[key] = Decimal(per_mille)
    return rarity
