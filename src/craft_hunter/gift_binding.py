"""Bounded official item verification for market quotes; no owner inference."""

import asyncio
import time

from dotenv import dotenv_values
from telethon import functions, types

from .config import Config
from .instance import InstanceLock
from .models import validate_slug
from .storage import Store
from .transport import Reader


def official_binding(gift, slug, *, observed_at):
    validate_slug(slug)
    if gift.slug != slug:
        raise ValueError("Official gift identity mismatch")
    models = [a for a in gift.attributes if isinstance(a, types.StarGiftAttributeModel)]
    backdrops = [a for a in gift.attributes if isinstance(a, types.StarGiftAttributeBackdrop)]
    if len(models) != 1 or len(backdrops) != 1:
        raise ValueError("Official attributes missing or ambiguous")
    model, backdrop = models[0], backdrops[0]
    return {
        "slug": slug,
        "id": str(gift.id),
        "gift_id": str(gift.gift_id),
        "number": gift.num,
        "crafted": bool(gift.crafted),
        "burned": bool(gift.burned),
        "model_id": str(model.document.id),
        "model_name": model.name,
        "backdrop_id": str(backdrop.backdrop_id),
        "backdrop_name": backdrop.name,
        "observed_at": observed_at,
    }


async def refresh_bindings(slugs, *, env, limit=3):
    if type(limit) is not int or not 1 <= limit <= 5:
        raise ValueError("Bounded verification limit required")
    selected = list(dict.fromkeys(validate_slug(s) for s in slugs if isinstance(s, str)))[:limit]
    from .main import client_for

    config = Config.from_env(dotenv_values(env))
    if not config.vault:
        raise ValueError("Existing protected user session required")
    with (
        InstanceLock(config.vault + ".lock"),
        InstanceLock(config.database + ".lock"),
        Store(config.database) as store,
    ):
        client = client_for(config)
        reader = Reader(client, store, interval=max(2, config.interval), budget=limit + 1)
        try:
            await asyncio.wait_for(client.connect(), 20)
            if not await client.is_user_authorized():
                raise ValueError("Existing Telegram session is not authorized")
            me = (await reader.call(functions.users.GetUsersRequest([types.InputUserSelf()])))[0]
            if me.bot:
                raise ValueError("User session required")
            bindings = []
            for slug in selected:
                result = await reader.call(functions.payments.GetUniqueStarGiftRequest(slug))
                bindings.append(official_binding(result.gift, slug, observed_at=time.time()))
            return bindings, reader.calls
        finally:
            await client.disconnect()
