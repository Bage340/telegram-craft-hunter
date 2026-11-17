"""Bind public venue attributes to a separately observed official Telegram gift."""

import json
import math
from dataclasses import replace

from .markets import Quote
from .valuation import GiftTraits


def _attributes(quote: Quote) -> dict[str, str] | None:
    try:
        rows = json.loads(quote.raw_attributes)
    except (TypeError, ValueError):
        return None
    if not isinstance(rows, list):
        return None
    result = {}
    for row in rows:
        if not isinstance(row, dict):
            return None
        name, value = row.get("type"), row.get("value")
        if name not in {"model", "backdrop", "symbol"} or name in result:
            return None
        if not isinstance(value, str) or not value.strip():
            return None
        result[name] = value
    return result


def scope_matches(ask: Quote, bid: Quote) -> bool | None:
    """OR within each trait list, AND across categories; unknown is never a match."""
    if ask.collection_id != bid.collection_id or ask.market != bid.market:
        return False
    if ask.side != "ask" or bid.side != "bid":
        return None
    try:
        scope = json.loads(bid.raw_attributes)
    except (TypeError, ValueError):
        return None
    names = {"models": "model", "backdrops": "backdrop", "symbols": "symbol"}
    if not isinstance(scope, dict) or set(scope) - names.keys():
        return None
    attributes = _attributes(ask)
    unknown = False
    for name, values in scope.items():
        if not isinstance(values, list) or any(
            not isinstance(v, str) or not v.strip() for v in values
        ):
            return None
        if values:
            actual = attributes.get(names[name]) if attributes else None
            if actual is None:
                unknown = True
            elif actual not in values:
                return False
    return None if unknown else True


def bind_ask(quote: Quote, binding: dict, *, now: float, max_age: float = 30):
    """Verify identity/traits only; never promote ownership, fees or executability."""
    traits = GiftTraits(quote.collection_id, "", "", binding.get("number"))
    attributes = _attributes(quote)
    stamp = binding.get("observed_at")
    valid = (
        quote.side == "ask"
        and isinstance(quote.telegram_reference, str)
        and quote.telegram_reference == binding.get("slug")
        and attributes is not None
        and attributes.get("model") == binding.get("model_name")
        and attributes.get("backdrop") == binding.get("backdrop_name")
        and all(isinstance(binding.get(k), str) and binding[k] for k in ("model_id", "backdrop_id"))
        and type(binding.get("number")) is int
        and binding["number"] > 0
        and type(binding.get("crafted")) is bool
        and binding.get("burned") is False
        and type(stamp) in (int, float)
        and all(type(v) in (int, float) and math.isfinite(v) for v in (stamp, now, max_age))
        and max_age > 0
        and 0 <= now - stamp <= max_age
        and 0 <= now - quote.observed_at <= max_age
    )
    if not valid:
        return quote, traits, False
    canonical = (("model", binding["model_id"]), ("backdrop", binding["backdrop_id"]))
    traits = replace(
        traits,
        model_id=binding["model_id"],
        backdrop_id=binding["backdrop_id"],
        crafted=binding["crafted"],
        backdrop_name=binding["backdrop_name"],
    )
    return (
        replace(quote, item_id=binding["slug"], attributes=canonical, attributes_verified=True),
        traits,
        True,
    )
