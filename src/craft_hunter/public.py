import asyncio
import hashlib
import re
import time
import urllib.error
import urllib.request
from html.parser import HTMLParser

from .models import validate_slug


class GiftTable(HTMLParser):
    def __init__(self):
        super().__init__()
        self.depth = 0
        self.cell = None
        self.heading, self.text, self.links = "", "", []
        self.marks, self.mark_text, self.in_mark = [], "", False
        self.rows = {}

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "table" and "tgme_gift_table" in attrs.get("class", "").split():
            self.depth = 1
        elif self.depth and tag == "table":
            self.depth += 1
        if self.depth and tag in {"th", "td"}:
            self.cell, self.text, self.links = tag, "", []
            self.marks = []
        if self.depth and tag == "mark":
            self.in_mark, self.mark_text = True, ""
        if self.depth and self.cell == "td" and tag == "a":
            self.links.append(attrs.get("href", ""))

    def handle_data(self, data):
        if self.depth and self.cell:
            self.text += data
            if self.in_mark:
                self.mark_text += data

    def handle_endtag(self, tag):
        if self.depth and tag == "mark":
            self.marks.append(" ".join(self.mark_text.split()))
            self.in_mark = False
        if tag == "table" and self.depth:
            self.depth -= 1
        if self.depth and tag == self.cell:
            text = " ".join(self.text.split())
            if tag == "th":
                self.heading = text
            else:
                self.rows[self.heading] = (text, self.links.copy(), self.marks.copy())
            self.cell = None


def parse_page(html: str, slug: str) -> dict:
    validate_slug(slug)
    parser = GiftTable()
    parser.feed(html)
    rows = parser.rows
    owner = {"status": "display_only", "display_name": rows.get("Owner", (None, []))[0]}
    for url in rows.get("Owner", (None, []))[1]:
        match = re.fullmatch(r"https://t\.me/([A-Za-z][A-Za-z0-9_]{3,31})", url)
        if match and match[1].lower() not in {"nft", "share", "addstickers"}:
            owner.update(status="public_profile_link", username=match[1], profile_url=url)
            break
    candidate = any(
        tier.lower() in {"uncommon", "rare", "epic", "legendary"}
        for tier in rows.get("Model", ("", [], []))[2]
    )
    return {
        "slug": slug,
        "url": f"https://t.me/nft/{slug}",
        "status": "public_page" if "Model" in rows else "unavailable_or_unrecognized",
        "attributes": {key: value[0] for key, value in rows.items() if key != "Owner"},
        "owner": owner,
        "craft_candidate": candidate,
        "craft_confirmed": False,
        "craft_time": None,
        "parser_version": 2,
    }


def fetch_page(slug: str) -> dict:
    validate_slug(slug)
    started = time.monotonic()
    url = f"https://t.me/nft/{slug}"
    request = urllib.request.Request(url, headers={"User-Agent": "CraftHunterResearch/0.1"})
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            body = response.read(1_000_001)
            if len(body) > 1_000_000:
                raise ValueError("Unexpected page size")
            result = parse_page(body.decode("utf-8"), slug)
            result.update(
                http_status=response.status,
                server_date=response.headers.get("Date"),
                cache_control=response.headers.get("Cache-Control"),
                age=response.headers.get("Age"),
                sha256=hashlib.sha256(body).hexdigest(),
                bytes=len(body),
            )
    except urllib.error.HTTPError as exc:
        result = {
            "slug": slug,
            "status": "http_error",
            "http_status": exc.code,
            "retry_after": exc.headers.get("Retry-After"),
            "craft_confirmed": False,
        }
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        result = {
            "slug": slug,
            "status": "error",
            "error": type(exc).__name__,
            "craft_confirmed": False,
        }
    return result | {"observed_at": time.time(), "request_seconds": time.monotonic() - started}


async def probe(slugs: list[str], rounds: int = 1, interval: float = 2):
    results = []
    for _ in range(rounds):
        for slug in slugs:
            result = await asyncio.to_thread(fetch_page, slug)
            results.append(result)
            if result.get("http_status") in {403, 429}:
                return results
            await asyncio.sleep(interval)
    return results
