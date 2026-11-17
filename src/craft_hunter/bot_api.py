"""Read-only Bot API observations; no assumption that slug identifies an MTProto instance."""

import argparse
import asyncio
import hashlib
import json
import math
import os
import re
import sqlite3
import time
import urllib.error
import urllib.request
from pathlib import Path

from .benchmarks import summarize
from .instance import InstanceLock
from .models import validate_slug

TIERS = {"uncommon", "rare", "epic", "legendary"}


class BotApiError(ValueError):
    """Sanitized failure; never include a bot token, request URL or response body."""

    def __init__(self, category, *, status=None, retry_after=None):
        super().__init__(category)
        self.category, self.status, self.retry_after = category, status, retry_after


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


class BotAPI:
    def __init__(self, token, *, opener=None, timeout=20):
        if not isinstance(token, str) or not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]{20,}", token):
            raise BotApiError("invalid_bot_token")
        self._token = token
        self._opener = opener or urllib.request.build_opener(NoRedirect())
        self.timeout = timeout

    @staticmethod
    def _read(response):
        raw = response.read(1_000_001)
        if len(raw) > 1_000_000:
            raise BotApiError("response_too_large")
        try:
            value = json.loads(raw)
        except (ValueError, UnicodeError):
            raise BotApiError("invalid_api_response") from None
        if not isinstance(value, dict):
            raise BotApiError("invalid_api_response")
        return value

    @classmethod
    def _read_for_status(cls, response, status):
        try:
            return cls._read(response)
        except Exception:
            if status == 429:
                return {}
            raise BotApiError("invalid_api_response", status=status) from None

    def get_unique(self, slug):
        validate_slug(slug)
        body = json.dumps({"name": slug}).encode()
        request = urllib.request.Request(
            "https://api.telegram.org/bot" + self._token + "/getUniqueGift",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        start = time.monotonic()
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                status = response.status
                value = self._read_for_status(response, status)
        except urllib.error.HTTPError as exc:
            status = exc.code
            value = self._read_for_status(exc, status)
        except (urllib.error.URLError, TimeoutError, OSError):
            raise BotApiError("network_error") from None
        elapsed = time.monotonic() - start
        if status == 429 or value.get("error_code") == 429:
            parameters = value.get("parameters")
            retry_after = parameters.get("retry_after") if isinstance(parameters, dict) else None
            raise BotApiError("rate_limited", status=429, retry_after=retry_after)
        if status != 200 or value.get("ok") is not True:
            raise BotApiError("api_error", status=status)
        return parse_unique_gift(slug, value.get("result"), time.time()), elapsed


def load_bot_token(path):
    try:
        with Path(path).open("rb") as source:
            raw = source.read(65537)
        if len(raw) > 65536:
            raise ValueError
        token = json.loads(raw)["telegram"]["bot_token"]
        if not isinstance(token, str) or not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]{20,}", token):
            raise ValueError
        return token
    except (OSError, UnicodeError, ValueError, TypeError, KeyError):
        raise BotApiError("bot_config_unavailable") from None


def parse_unique_gift(slug, gift, observed_at):
    validate_slug(slug)
    if not isinstance(gift, dict) or not isinstance(gift.get("name"), str):
        raise BotApiError("invalid_gift_response")
    if gift["name"].casefold() != slug.casefold():
        raise BotApiError("unexpected_gift_slug")
    if not isinstance(observed_at, (int, float)) or not math.isfinite(observed_at):
        raise BotApiError("invalid_observation_time")
    model = gift.get("model")
    if not isinstance(model, dict):
        raise BotApiError("missing_model")
    tier, per_mille = model.get("rarity"), model.get("rarity_per_mille")
    valid_rarity = isinstance(per_mille, int) and not isinstance(per_mille, bool)
    if gift.get("is_burned") is True:
        state = "burned"
    elif isinstance(tier, str) and tier in TIERS and valid_rarity and per_mille == 0:
        state = "crafted_model"
    elif tier is None and valid_rarity and per_mille > 0:
        state = "regular_model"
    else:
        state = "unknown"
    backdrop, symbol = gift.get("backdrop"), gift.get("symbol")
    return {
        "slug": slug,
        "observed_at": float(observed_at),
        "state": state,
        "base_gift_id": str(gift["gift_id"]) if gift.get("gift_id") is not None else None,
        "instance_id": None,
        "owner_id": None,
        "model": model.get("name"),
        "tier": tier,
        "rarity_per_mille": per_mille,
        "background": backdrop.get("name") if isinstance(backdrop, dict) else None,
        "symbol": symbol.get("name") if isinstance(symbol, dict) else None,
    }


def public_owner(page):
    result = {"status": "unknown", "owner_id": None, "profile_url": None, "username": None}
    if not isinstance(page, dict) or page.get("status") != "public_page":
        return result | {"reason": "public_page_unavailable"}
    owner = page.get("owner")
    if not isinstance(owner, dict):
        return result | {"reason": "owner_not_shown"}
    name, username, url = owner.get("display_name"), owner.get("username"), owner.get("profile_url")
    if (
        owner.get("status") == "public_profile_link"
        and isinstance(username, str)
        and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{3,31}", username)
        and url == f"https://t.me/{username}"
    ):
        return result | {
            "status": "public_profile_link",
            "display_name": name,
            "username": username,
            "profile_url": url,
            "reason": "numeric_id_unavailable",
        }
    if isinstance(name, str) and name.strip():
        return result | {
            "status": "display_only",
            "display_name": name,
            "reason": "no_public_profile_link",
        }
    return result | {"reason": "owner_not_shown"}


class BotSnapshotStore:
    """Keep Bot API snapshots separate from MTProto instance IDs and confirmed events."""

    def __init__(self, path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            PRAGMA busy_timeout=5000;
            CREATE TABLE IF NOT EXISTS bot_snapshots(
                slug TEXT PRIMARY KEY, observed_at REAL NOT NULL, payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS bot_events(
                slug TEXT NOT NULL, interval_start REAL NOT NULL, interval_end REAL NOT NULL,
                payload TEXT NOT NULL, PRIMARY KEY(slug, interval_start, interval_end));
            CREATE TABLE IF NOT EXISTS bot_requests(
                at REAL NOT NULL, slug TEXT NOT NULL, status TEXT NOT NULL,
                seconds REAL NOT NULL, http_status INTEGER);
            CREATE TABLE IF NOT EXISTS bot_state(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS bot_owner_checks(
                at REAL NOT NULL, slug TEXT NOT NULL, status TEXT NOT NULL,
                seconds REAL NOT NULL, http_status INTEGER);
        """)
        self.db.commit()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.db.close()

    def observe(self, snapshot):
        previous = self.db.execute(
            "SELECT payload FROM bot_snapshots WHERE slug=?", (snapshot["slug"],)
        ).fetchone()
        old = json.loads(previous[0]) if previous else None
        if old and snapshot["observed_at"] <= old["observed_at"]:
            raise BotApiError("observation_time_not_increasing")
        event = None
        if (
            old
            and old["state"] == "regular_model"
            and snapshot["state"] == "crafted_model"
            and old["base_gift_id"]
            and old["base_gift_id"] == snapshot["base_gift_id"]
        ):
            event = {
                "kind": "crafted_model_transition_candidate",
                "slug": snapshot["slug"],
                "interval_start": old["observed_at"],
                "interval_end": snapshot["observed_at"],
                "instance_id_confirmed": False,
                "snapshot": snapshot,
            }
        with self.db:
            self.db.execute(
                "INSERT INTO bot_snapshots VALUES(?,?,?) ON CONFLICT(slug) DO UPDATE SET "
                "observed_at=excluded.observed_at,payload=excluded.payload",
                (snapshot["slug"], snapshot["observed_at"], json.dumps(snapshot)),
            )
            if event:
                self.db.execute(
                    "INSERT OR IGNORE INTO bot_events VALUES(?,?,?,?)",
                    (
                        event["slug"],
                        event["interval_start"],
                        event["interval_end"],
                        json.dumps(event),
                    ),
                )
        return event

    def events(self):
        return [json.loads(row[0]) for row in self.db.execute("SELECT payload FROM bot_events")]

    def get_state(self, key, default=None):
        row = self.db.execute("SELECT value FROM bot_state WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def set_state(self, key, value):
        with self.db:
            self.db.execute(
                "INSERT INTO bot_state VALUES(?,?) ON CONFLICT(key) DO UPDATE SET "
                "value=excluded.value",
                (key, json.dumps(value)),
            )

    def request(self, slug, status, seconds, http_status=None):
        with self.db:
            self.db.execute(
                "INSERT INTO bot_requests VALUES(?,?,?,?,?)",
                (time.time(), slug, status, seconds, http_status),
            )

    def owner_check(self, slug, status, seconds, http_status):
        with self.db:
            self.db.execute(
                "INSERT INTO bot_owner_checks VALUES(?,?,?,?,?)",
                (time.time(), slug, status, seconds, http_status),
            )


def account_lock_path(directory, token):
    fingerprint = hashlib.sha256(token.encode("ascii")).hexdigest()
    return Path(directory) / f"bot-api-{fingerprint}.lock"


async def scan(
    api,
    store,
    slugs,
    *,
    rounds,
    interval,
    now=time.time,
    cooldown_store=None,
    gate_key="cooldown_until",
    owner_probe=None,
):
    gate = cooldown_store or store
    counts, timings, success_timings, events = {}, [], [], 0
    owner_checks = 0
    stop_reason = None
    cooldown = None
    for _ in range(rounds):
        for slug in slugs:
            cooldown = gate.get_state(gate_key, 0)
            if cooldown == "manual" or (isinstance(cooldown, (int, float)) and cooldown > now()):
                stop_reason = "cooldown"
                break
            started = time.monotonic()
            try:
                snapshot, seconds = await asyncio.to_thread(api.get_unique, slug)
                if owner_probe and snapshot["state"] == "crafted_model":
                    if interval:
                        await asyncio.sleep(interval)
                    owner_started = time.monotonic()
                    try:
                        page = await asyncio.to_thread(owner_probe, slug)
                    except Exception:
                        page = {"status": "error"}
                    snapshot["owner"] = public_owner(page)
                    snapshot["owner_observed_at"] = time.time()
                    snapshot["owner_resolved_at"] = (
                        snapshot["owner_observed_at"]
                        if snapshot["owner"]["status"] != "unknown"
                        else None
                    )
                    owner_checks += 1
                    store.owner_check(
                        slug,
                        snapshot["owner"]["status"],
                        time.monotonic() - owner_started,
                        page.get("http_status"),
                    )
                    if page.get("http_status") in {403, 429}:
                        stop_reason = "public_access_restricted"
                event = store.observe(snapshot)
                events += bool(event)
                state = snapshot["state"]
                counts[state] = counts.get(state, 0) + 1
                status, http_status = "ok", 200
                success_timings.append(seconds)
            except BotApiError as exc:
                seconds, status, http_status = time.monotonic() - started, exc.category, exc.status
                counts[status] = counts.get(status, 0) + 1
                if status == "rate_limited":
                    delay = exc.retry_after
                    if not isinstance(delay, int) or isinstance(delay, bool) or delay <= 0:
                        delay = 3600
                    gate.set_state(gate_key, "manual" if delay > 315360000 else now() + delay)
                    stop_reason = status
                elif status != "api_error" or http_status in {401, 403, 404}:
                    stop_reason = status
            store.request(slug, status, seconds, http_status)
            timings.append(seconds)
            if stop_reason:
                break
            if interval:
                await asyncio.sleep(interval)
        if stop_reason:
            break
    return {
        "attempts": len(timings),
        "counts": counts,
        "candidate_transitions": events,
        "owner_checks": owner_checks,
        "request_rtt_seconds": summarize(timings),
        "successful_rtt_seconds": summarize(success_timings),
        "stop_reason": stop_reason,
        "cooldown_until": cooldown if stop_reason == "cooldown" else None,
        "global_recall": None,
        "craft_time": None,
    }


def run_scan(
    api,
    store,
    slugs,
    *,
    rounds,
    interval,
    now=time.time,
    cooldown_store=None,
    gate_key="cooldown_until",
    owner_probe=None,
):
    return asyncio.run(
        scan(
            api,
            store,
            slugs,
            rounds=rounds,
            interval=interval,
            now=now,
            cooldown_store=cooldown_store,
            gate_key=gate_key,
            owner_probe=owner_probe,
        )
    )


def main():
    parser = argparse.ArgumentParser(description="Bounded read-only Bot API gift sampler")
    parser.add_argument("--bot-config", help="Local JSON from your own bot; never a token argument")
    parser.add_argument("--prefix", required=True, help="Verified collection slug prefix")
    parser.add_argument("--start", type=int, required=True)
    parser.add_argument("--end", type=int, required=True)
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument("--interval", type=float, default=2)
    parser.add_argument("--database", default="data/bot-api.sqlite3")
    parser.add_argument(
        "--public-owner", action="store_true", help="Check public owner page for crafted models"
    )
    args = parser.parse_args()
    try:
        if (
            args.start < 1
            or args.end < args.start
            or args.end - args.start + 1 > 200
            or not 1 <= args.rounds <= 10
            or (args.end - args.start + 1) * args.rounds > 400
            or not math.isfinite(args.interval)
            or args.interval < 1
        ):
            raise BotApiError("invalid_scan_bounds")
        slugs = [
            validate_slug(f"{args.prefix}-{number}") for number in range(args.start, args.end + 1)
        ]
        token = (
            load_bot_token(args.bot_config) if args.bot_config else os.environ.get("BOT_TOKEN", "")
        )
        api = BotAPI(token)
        from .paths import project_root

        data = project_root() / "data"
        limits = data / "bot-api-limits.sqlite3"
        if Path(args.database).resolve() == limits.resolve():
            raise BotApiError("invalid_database_path")
        fingerprint = hashlib.sha256(token.encode("ascii")).hexdigest()
        if args.public_owner:
            from .public import fetch_page

        with InstanceLock(account_lock_path(data, token)), InstanceLock(args.database + ".lock"):
            with BotSnapshotStore(limits) as gate, BotSnapshotStore(args.database) as store:
                result = run_scan(
                    api,
                    store,
                    slugs,
                    rounds=args.rounds,
                    interval=args.interval,
                    cooldown_store=gate,
                    gate_key=fingerprint,
                    owner_probe=fetch_page if args.public_owner else None,
                )
        print(json.dumps(result, ensure_ascii=False))
    except (BotApiError, OSError, ValueError, sqlite3.Error) as exc:
        category = exc.category if isinstance(exc, BotApiError) else "local_error"
        print(json.dumps({"error": category}))
        raise SystemExit(2) from None


if __name__ == "__main__":
    main()
