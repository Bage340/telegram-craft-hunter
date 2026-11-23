"""Fetch the official Telegram preview photo for an exact Portals collectible."""

import asyncio
import io
import json
import re
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import dotenv_values
from telethon import functions, types

from .config import Config
from .instance import InstanceLock
from .models import validate_slug
from .storage import Store
from .transport import FLOOD_WAIT_ERRORS

PHOTO_LIMIT = 5_000_000
PUBLIC_GIFT_ORIGIN = "https://t.me/nft/"


@dataclass(frozen=True)
class VerifiedGiftPhoto:
    slug: str
    data: bytes
    source: str


def validate_photo(data, content_type=None):
    from PIL import Image

    if not isinstance(data, bytes) or not 0 < len(data) <= PHOTO_LIMIT:
        raise ValueError("Photo exceeds byte limit")
    with Image.open(io.BytesIO(data), formats=("JPEG", "PNG")) as image:
        expected = {"JPEG": "image/jpeg", "PNG": "image/png"}[image.format]
        width, height = image.size
        if (
            (content_type is not None and content_type != expected)
            or not 0 < width + height <= 10000
            or width * height > 16_000_000
            or max(width, height) > min(width, height) * 20
            or getattr(image, "is_animated", False)
        ):
            raise ValueError("Invalid photo dimensions or format")
        image.load()
    return data


def _listing_slug(quote):
    if (
        quote.market != "portals"
        or quote.side != "ask"
        or not isinstance(quote.telegram_reference, str)
        or type(quote.gift_number) is not int
        or quote.gift_number <= 0
    ):
        raise ValueError("Exact Telegram gift identity required")
    slug = validate_slug(quote.telegram_reference)
    if slug.rsplit("-", 1)[-1] != str(quote.gift_number):
        raise ValueError("Gift slug and number mismatch")
    return slug


def telegram_preview(quote, page):
    slug = _listing_slug(quote)
    if not isinstance(page, types.WebPage) or not isinstance(page.photo, types.Photo):
        raise ValueError("Official preview photo unavailable")
    url = urlsplit(page.url)
    if (
        (url.scheme, url.netloc, url.path.casefold())
        != ("https", "t.me", "/nft/" + slug.casefold())
        or url.query
        or url.fragment
        or not re.search(rf"#{quote.gift_number}(?![0-9])", page.title or "")
    ):
        raise ValueError("Telegram preview identity mismatch")
    traits = {name: value.strip().casefold() for name, value in quote.attributes}
    names = {"model", "symbol", "backdrop"}
    observed = {}
    for line in (page.description or "").splitlines():
        field, sep, value = line.partition(":")
        field = field.strip().casefold()
        if sep and field in names:
            if field in observed:
                raise ValueError("Telegram preview traits are ambiguous")
            observed[field] = value.strip().casefold()
    if len(quote.attributes) != 3 or set(traits) != names or observed != traits:
        raise ValueError("Telegram preview traits mismatch")
    valid = [
        size
        for size in page.photo.sizes
        if isinstance(size, types.PhotoSize)
        and 0 < size.size <= PHOTO_LIMIT
        and 0 < size.w <= 4096
        and 0 < size.h <= 4096
    ]
    if not valid:
        raise ValueError("Official preview has no bounded photo size")
    return page.photo, max(valid, key=lambda size: size.w * size.h)


async def fetch_telegram_gift_photo(quote, *, env, owner_id):
    from .main import client_for

    slug = _listing_slug(quote)
    config = Config.from_env(dotenv_values(env))
    if not config.vault:
        raise ValueError("Protected Telegram user session required")
    with InstanceLock(config.vault + ".lock"), InstanceLock(config.database + ".lock"):
        db = await asyncio.to_thread(Path(config.database).resolve, strict=True)
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as state:
            gate = state.execute("SELECT value FROM state WHERE key='flood_until'").fetchone()
            if gate and json.loads(gate[0]) > time.time():
                raise ValueError("Telegram read is delayed by FloodWait")
        client = client_for(config, catch_up=False, receive_updates=False)
        client.session._persist_enabled = False
        try:
            async with asyncio.timeout(35):
                await client.connect()
                me = await client.get_me()
                if not me or me.bot or me.id != owner_id:
                    raise ValueError("Telegram session does not match the bot owner")
                await asyncio.sleep(max(2, config.interval))
                preview = await client(
                    functions.messages.GetWebPageRequest(PUBLIC_GIFT_ORIGIN + slug, 0)
                )
                photo, size = telegram_preview(quote, preview.webpage)
                await asyncio.sleep(max(2, config.interval))
                payload = await client.download_media(photo, file=bytes, thumb=size)
                return VerifiedGiftPhoto(
                    slug, validate_photo(payload), "telegram_unique_gift_webpage"
                )
        except FLOOD_WAIT_ERRORS as exc:
            with Store(config.database) as store:
                store.set_state("flood_until", time.time() + exc.seconds + 1)
            raise
        finally:
            await client.disconnect()
