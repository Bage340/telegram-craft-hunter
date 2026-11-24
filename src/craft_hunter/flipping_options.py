"""Versioned phone controls for PAPER scanning."""

import re
from decimal import Decimal

from .valuation import classify_number

TOGGLES = ("enabled", "portals", "tonnel", "mrkt", "watchlist")
DEFAULT_OPTIONS = {
    "enabled": False,
    "portals": True,
    "tonnel": True,
    "mrkt": True,
    "watchlist": False,
    "profit": "0.5",
    "roi": "5",
    "tiers": ["T1", "T2"],
    "collections": [],
    "rarity": [],
}
COMMANDS = {
    "flip_profit": "profit",
    "flip_roi": "roi",
    "flip_collections": "collections",
    "flip_rarity": "rarity",
}
PROFIT_PRESETS = ("0.5", "1", "3")
ROI_PRESETS = ("5", "10", "20")


def modify(options, action):
    if action in TOGGLES:
        return {**options, action: not options[action]}
    if action in {"stop", "resume"}:
        return options
    if action in {"t1", "t2", "t3"}:
        tier = action.upper()
        return {**options, "tiers": sorted(set(options["tiers"]) ^ {tier})}
    field, sep, value = action.partition("=")
    if not sep:
        return None
    if field in {"profit", "roi"}:
        if not re.fullmatch(r"[0-9]{1,7}(?:[.,][0-9]{1,4})?", value):
            return None
        amount = Decimal(value.replace(",", "."))
        if amount <= 0 or (field == "roi" and amount > 10000):
            return None
        return {**options, field: format(amount.normalize(), "f")}
    if field in {"collections", "rarity"}:
        if value == "*":
            return {**options, field: []}
        terms = [term.strip().casefold() for term in value.split("|")]
        if not 1 <= len(terms) <= 8 or any(
            not 1 <= len(term) <= 60 or not term.isprintable() for term in terms
        ):
            return None
        return {**options, field: list(dict.fromkeys(terms))}
    return None


def matches(options, quote):
    collection = (quote.gift_name or "").strip().casefold()
    if options["collections"] and not (
        collection in options["collections"] or quote.collection_id in options["collections"]
    ):
        return False
    if not options["rarity"]:
        return True
    traits = {value.strip().casefold() for _, value in quote.attributes}
    number = classify_number(quote.gift_number)
    features = traits | {
        number.pattern_class.casefold(),
        *(label.casefold() for label in number.labels),
    }
    return bool(features.intersection(options["rarity"]))
