"""External public-channel claims for comparison only, never native craft proof."""

import re
import time
import urllib.request
from datetime import datetime
from html.parser import HTMLParser

from .bot_api import NoRedirect
from .public_posts import _epoch, _slug


class _Posts(HTMLParser):
    def __init__(self, channel):
        super().__init__(convert_charrefs=True)
        self.channel = channel
        self.depth = 0
        self.text_depth = 0
        self.date_link = False
        self.current = None
        self.posts = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = attrs.get("class", "").split()
        if tag == "div":
            if self.depth:
                self.depth += 1
            elif "tgme_widget_message" in classes:
                match = re.fullmatch(
                    re.escape(self.channel) + r"/([1-9]\d{0,11})", attrs.get("data-post", "")
                )
                if match:
                    self.depth = 1
                    self.current = {
                        "post_id": int(match[1]),
                        "text": [],
                        "slugs": [],
                        "date": None,
                        "links": [],
                        "post_links": [],
                    }
            if self.depth and "tgme_widget_message_text" in classes:
                self.text_depth = self.depth
        if not self.current:
            return
        if tag == "a":
            self.date_link = "tgme_widget_message_date" in classes
            if isinstance(href := attrs.get("href"), str):
                self.current["post_links"].append(href)
                if self.text_depth:
                    self.current["links"].append(href)
                    if slug := _slug(href):
                        self.current["slugs"].append(slug)
        elif tag == "time" and self.date_link:
            self.current["date"] = attrs.get("datetime")
        elif tag == "br" and self.text_depth:
            self.current["text"].append("\n")

    def handle_data(self, value):
        if self.current and self.text_depth:
            self.current["text"].append(value)

    def handle_endtag(self, tag):
        if tag == "a":
            self.date_link = False
        if tag == "div" and self.depth:
            if self.depth == self.text_depth:
                self.text_depth = 0
            self.depth -= 1
            if not self.depth:
                self.posts.append(self.current)
                self.current = None


def parse_public_posts(html, channel):
    if (
        not isinstance(channel, str)
        or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{3,31}", channel)
        or not isinstance(html, str)
        or len(html) > 1_000_000
    ):
        raise ValueError("Bounded explicit public channel HTML required")
    parser = _Posts(channel)
    parser.feed(html)
    return parser.posts[:100]


def parse_claims(html, *, channel, observed_at):
    observed_at = _epoch(observed_at)
    rows, seen = [], set()
    for post in parse_public_posts(html, channel):
        text = "".join(post["text"])
        craft = bool(re.search(r"\bGift crafted:\s*", text))
        burn = bool(re.search(r"\bGifts? burned:\s*", text))
        if craft and burn:
            continue
        if craft:
            kind = "external_craft_claim"
        elif burn:
            kind = "external_burn_claim"
        else:
            continue
        try:
            published = datetime.fromisoformat(post["date"])
            if published.tzinfo is None or published.utcoffset() is None:
                continue
            published_at = _epoch(published.timestamp())
        except (TypeError, ValueError):
            continue
        if published_at > observed_at:
            continue
        for slug in post["slugs"][:20]:
            key = post["post_id"], slug, kind
            if key in seen:
                continue
            seen.add(key)
            rows.append(
                {
                    "source_url": f"https://t.me/{channel}/{post['post_id']}",
                    "post_id": post["post_id"],
                    "slug": slug,
                    "kind": kind,
                    "published_at": published_at,
                    "observed_at": observed_at,
                    "craft_time": None,
                    "fresh_proven": False,
                }
            )
    return rows


def fetch_public_channel(channel):
    parse_public_posts("", channel)
    url = f"https://t.me/s/{channel}"
    request = urllib.request.Request(url, headers={"User-Agent": "CraftHunterResearch/0.1"})
    started = time.monotonic()
    with urllib.request.build_opener(NoRedirect()).open(request, timeout=15) as response:
        if response.status != 200 or response.geturl() != url:
            raise ValueError("Expected public channel page unavailable")
        body = response.read(1_000_001)
        if len(body) > 1_000_000:
            raise ValueError("Public channel response too large")
    return body.decode("utf-8"), time.time(), time.monotonic() - started


def fetch_claims(channel):
    body, observed, duration = fetch_public_channel(channel)
    return {
        "status": 200,
        "observed_at": observed,
        "http_seconds": duration,
        "claims": parse_claims(body, channel=channel, observed_at=observed),
    }
