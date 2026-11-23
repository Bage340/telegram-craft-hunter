"""Bounded official Portals GET diagnostic; credentials never enter output."""

import argparse
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import nullcontext
from dataclasses import asdict

from dotenv import dotenv_values

from .bot_api import NoRedirect
from .market_credentials import load_key
from .markets import HttpResponse, MarketCache, PortalsAdapter, PublicPortalsAdapter
from .paths import project_root
from .vault import restrict_directory


def validate_read_url(url):
    parsed = urllib.parse.urlsplit(url)
    if (
        parsed.scheme != "https"
        or parsed.netloc != "portal-market.com"
        or parsed.query
        or parsed.fragment
        or "/../" in parsed.path
    ):
        raise ValueError("Only the official read-only Portals API is permitted")
    fixed = {
        "market/config",
        "collections/preview",
        "collections/floors",
        "collections/attribute-floors",
        "collections/backdrops/floors",
        "collections/models/backgrounds/floors",
        "collection-offers/collections",
        "market/actions/",
        "nfts/search",
    }
    prefix = next((p for p in ("/partners/", "/api/") if parsed.path.startswith(p)), None)
    if prefix is None:
        raise ValueError("Invalid Portals API path")
    suffix = parsed.path[len(prefix) :]
    uuid = r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"
    if (
        suffix not in fixed
        and not (prefix == "/api/" and suffix == "collections")
        and not (prefix == "/partners/" and suffix == "users/wallets/")
        and not (
            re.fullmatch(r"collection-offers/" + uuid + r"/(?:all|top)", suffix)
            or re.fullmatch(r"collections/" + uuid + r"/metrics", suffix)
        )
    ):
        raise ValueError("Endpoint is not in the read-only allowlist")
    return parsed.path


def public_get(url, *, params, headers):
    from .browser_market import _preflight

    target, safe_headers = _preflight(url, params, headers)
    request = urllib.request.Request(target, headers=safe_headers, method="GET")
    opener = urllib.request.build_opener(NoRedirect())
    try:
        with opener.open(request, timeout=15) as response:
            raw = response.read(1_048_577)
            if len(raw) > 1_048_576:
                raise OSError("market_response_too_large")
            try:
                payload = json.loads(raw)
            except (ValueError, UnicodeError):
                payload = None  # Adapter explicitly reports schema_error.
            return HttpResponse(response.status, payload, dict(response.headers))
    except urllib.error.HTTPError as exc:
        return HttpResponse(exc.code, None, dict(exc.headers))
    except OSError:
        raise OSError("market_network_unavailable") from None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", default=".env")
    parser.add_argument("--collection", required=True, help="Official Portals collection UUID")
    parser.add_argument("--side", choices=("ask", "bid", "trade", "config"), required=True)
    parser.add_argument("--transport", choices=("http", "browser"))
    parser.add_argument("--public", action="store_true", help="Anonymous official web-app reads")
    args = parser.parse_args()
    settings = dotenv_values(args.env)
    folder = project_root() / "data" / "secure-market"
    restrict_directory(folder)
    try:
        token = None
        if not args.public and settings.get("PORTALS_KEY_VAULT"):
            token = load_key(
                settings["PORTALS_KEY_VAULT"], owner_id=int(settings.get("PORTALS_OWNER_ID", "0"))
            ).token
        mode = args.transport or settings.get("MARKET_TRANSPORT", "http")
        if mode == "browser":
            from .browser_market import BrowserGet

            context = BrowserGet()
        elif mode == "http":
            context = nullcontext(public_get)
        else:
            raise ValueError("Unknown market transport")
        with context as get, MarketCache(folder / "quotes.sqlite3") as cache:
            from .flipping_sources import PortalsPacedGet

            paced = PortalsPacedGet(get, folder / "v15-portals-gate.sqlite3")
            adapter = (
                PublicPortalsAdapter(paced)
                if args.public
                else PortalsAdapter(paced, partner_key=token)
            )
            start = time.monotonic()
            snapshot = cache.read(adapter, args.collection, args.side, now=time.time())
            elapsed = time.monotonic() - start
        (folder / "last-read.json").write_text(
            json.dumps(asdict(snapshot), default=str, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(
            json.dumps(
                {
                    "market": snapshot.market,
                    "status": snapshot.status,
                    "reason": snapshot.reason,
                    "quotes": len(snapshot.quotes),
                    "stale": snapshot.stale,
                    "processing_seconds": elapsed,
                }
            )
        )
    except (ValueError, OSError):
        print(json.dumps({"status": "failed", "reason": "local_input_or_network_error"}))
        raise SystemExit(2) from None


if __name__ == "__main__":
    main()
