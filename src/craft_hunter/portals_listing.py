"""Portals listing links verified against the official mini-app share action."""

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
