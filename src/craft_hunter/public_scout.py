"""Bounded official public search. Publications are candidates, never craft proof."""

import argparse
import asyncio
import json
import logging
import re
import sqlite3
import time
from collections import Counter
from dataclasses import replace
from pathlib import Path

from dotenv import dotenv_values
from telethon import errors, events, functions, types

from .config import Config
from .engine import Engine
from .instance import InstanceLock
from .main import client_for
from .models import as_dict, inspect_gift, peer_identity
from .owner_policy import assess_owner, evaluate_contact_owner, observer_is_current, read_observer
from .owners import normalize_owner
from .paths import project_root
from .public_posts import extract_references, reserve_search, store_references
from .public_stories import public_publishers, story_references
from .runtime import Monitor
from .storage import Store
from .transport import FLOOD_WAIT_ERRORS, BudgetExhausted, Reader, SearchCooldown
from .vault import restrict_directory

SCOUT_APP_ID = 0x43534854


def experiment_path(config, database, *, root=None):
    raw_root = Path(root) if root is not None else project_root() / "data/secure-discovery"
    if raw_root.is_symlink() or raw_root.is_junction():
        raise ValueError("Discovery root must be app-owned")
    allowed, original = raw_root.resolve(), Path(database)
    path = original.resolve()
    if (
        path.parent != allowed
        or path.suffix != ".sqlite3"
        or original.is_symlink()
        or original.is_junction()
    ):
        raise ValueError("Only a dedicated discovery database is permitted")
    for name in (config.database, config.control_database, config.vault, config.bot_vault):
        if name and (
            path == Path(name).resolve()
            or path.exists()
            and Path(name).exists()
            and path.samefile(name)
        ):
            raise ValueError("Protected runtime database cannot be used")
    if path.exists():
        if not path.is_file() or path.stat().st_nlink != 1:
            raise ValueError("Linked or non-regular discovery database rejected")
        try:
            with sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True) as db:
                marker = db.execute("PRAGMA application_id").fetchone()[0]
        except sqlite3.Error as exc:
            raise ValueError("Unmarked discovery database") from exc
        if marker != SCOUT_APP_ID:
            raise ValueError("Unmarked discovery database")
    return path


async def search_once(reader, store, hashtag, *, source, now=None):
    if source not in {"posts", "stories"} or not re.fullmatch(r"\w{1,32}", hashtag):
        raise ValueError("Explicit bounded public source and bare hashtag required")
    at = time.time() if now is None else now
    if not reserve_search(store, source + "_" + hashtag, now=at):
        return {
            "status": "gated",
            "source": source,
            "hashtag": hashtag,
            "refs": [],
            "publishers": [],
            "new_refs": 0,
        }
    request = (
        functions.channels.SearchPostsRequest(
            0, types.InputPeerEmpty(), 0, 20, hashtag=hashtag, query=None, allow_paid_stars=None
        )
        if source == "posts"
        else functions.stories.SearchPostsRequest("", 20, hashtag=hashtag, area=None, peer=None)
    )
    try:
        response = await reader.call(request)
    except SearchCooldown:
        return {
            "status": "gated",
            "source": source,
            "hashtag": hashtag,
            "refs": [],
            "publishers": [],
            "new_refs": 0,
        }
    observed = time.time() if now is None else now
    raw = as_dict(response)
    refs = (extract_references if source == "posts" else story_references)(
        response, observed_at=observed
    )
    publishers = public_publishers(response, observed_at=observed) if source == "stories" else []
    return {
        "status": "ok",
        "source": source,
        "hashtag": hashtag,
        "returned": len(raw.get("messages" if source == "posts" else "stories") or []),
        "reported_count": raw.get("count"),
        "eligible_publishers": len(publishers),
        "reference_count": len(refs),
        "new_refs": store_references(store, refs),
        "refs": refs,
        "publishers": publishers,
    }


async def sample_profile(reader, store, publisher):
    """A public topic author selects a profile; only raw gift ownership proves owner."""
    peer = publisher.get("peer")
    if (
        type(peer) is not types.InputPeerUser
        or peer.user_id != publisher.get("peer_id")
        or type(peer.access_hash) is not int
        or not peer.access_hash
    ):
        raise ValueError("Matching public User peer required")
    if not 0 <= time.time() - publisher.get("observed_at", 0) <= 30:
        return []
    key = f"public_profile_attempt:{peer.user_id}"
    if time.time() - store.get_state(key, 0) < 30:
        return []
    store.set_state(key, time.time())
    page = await reader.call(
        functions.payments.GetSavedStarGiftsRequest(
            peer, "", 20, exclude_unlimited=True, exclude_hosted=True
        )
    )
    observed = time.time()
    users = [as_dict(u) for u in page.users] + [publisher["entity"]]
    chats = [as_dict(c) for c in page.chats]
    rows, cached = [], None
    for saved in page.gifts[:20]:
        raw = as_dict(getattr(saved, "gift", None))
        if not isinstance(raw, dict) or raw.get("_") != "StarGiftUnique":
            continue
        gift = inspect_gift({"gift": raw, "users": users, "chats": chats})
        owner = normalize_owner(raw, users, chats, observed_at=observed, now=time.time())
        gift = replace(gift, owner=owner)
        Engine(store).observe(gift, "public_story_profile", observed)
        if peer_identity(raw.get("owner_id")) != ("user", peer.user_id):
            status, owner_id = "OWNER_UNKNOWN", None
        else:
            if cached:
                decision = assess_owner(
                    owner, cached["contact"], cached["observer"], now=time.time()
                )
            else:
                decision = await evaluate_contact_owner(reader, owner)
            if isinstance(decision.get("contact"), dict):
                cached = decision
            status, owner_id = decision["status"], owner.get("id")
        ref = {
            "source_kind": "public_story_profile",
            "peer_type": "user",
            "peer_id": peer.user_id,
            "object_id": publisher["story_id"],
            "slug": gift.slug,
            "quoted": False,
            "published_at": publisher["published_at"],
            "observed_at": observed,
            "username": publisher["username"],
            "source_url": (
                f"https://t.me/{publisher['username']}/s/{publisher['story_id']}"
                if publisher["username"]
                else ""
            ),
            "offset_utf16": -1,
            "length_utf16": 0,
        }
        store_references(store, [ref])
        row = {
            "slug": gift.slug,
            "owner_status": status,
            "owner_id": owner_id,
            "crafted": gift.crafted,
            "burned": gift.burned,
            "fresh_craft": False,
            "observed_at": time.time(),
            "context": "public_profile",
        }
        store.set_state("public_check:" + gift.slug, row)
        rows.append(row)
        if len(rows) == 5:
            break
    return rows


async def inspect_reference(monitor, store, slug):
    gift = await monitor.inspect(slug)
    event = monitor.engine.observe(gift, "public_reference_lookup", time.time())
    decision = await evaluate_contact_owner(monitor.reader, gift.owner)
    row = {
        "slug": slug,
        "owner_status": decision["status"],
        "owner_id": gift.owner.get("id"),
        "crafted": gift.crafted,
        "burned": gift.burned,
        "observed_at": time.time(),
        "context": "direct_lookup",
        "event_kind": event["kind"] if event else None,
    }
    store.set_state("public_check:" + slug, row)
    return row


async def run(config, *, hashtags, cycles, source, database, profiles=2, inspections=10):
    if (
        not config.vault
        or not 1 <= cycles <= 5
        or not 0 <= profiles <= 2
        or not 1 <= inspections <= 10
        or not 1 <= len(hashtags) <= 3
        or any(not re.fullmatch(r"\w{1,32}", tag) for tag in hashtags)
        or source not in {"posts", "stories", "both"}
    ):
        raise ValueError("Bounded public discovery configuration required")
    path = await asyncio.to_thread(experiment_path, config, database)
    restrict_directory(path.parent)
    with (
        InstanceLock(config.vault + ".lock"),
        InstanceLock(config.database + ".lock"),
        InstanceLock(str(path) + ".lock"),
    ):
        with Store(config.database) as gates, Store(path) as store:
            store.db.execute(f"PRAGMA application_id={SCOUT_APP_ID}")
            client = client_for(config)
            reader = Reader(client, gates, interval=max(2, config.interval), budget=80)
            monitor = Monitor(
                replace(config, notify=False, ranges=[], slugs=[], peers=[]), store, reader
            )

            async def receive(update):
                monitor.stage_update(update)

            client.add_event_handler(receive, events.Raw())
            started = time.time()
            queries, checked, profile_rows, failures = [], {}, [], []
            sampled, disabled, direct_reads = set(), set(), 0
            candidate_reads = 0
            try:
                await asyncio.wait_for(client.connect(), 20)
                if not observer_is_current(await read_observer(reader), now=time.time()):
                    raise ValueError("Verified current user required")
                for cycle in range(cycles):
                    for tag in hashtags:
                        for kind in ("posts", "stories") if source == "both" else (source,):
                            if kind in disabled:
                                continue
                            try:
                                batch = await search_once(reader, store, tag, source=kind)
                                queries.append(
                                    {
                                        k: v
                                        for k, v in batch.items()
                                        if k not in {"refs", "publishers"}
                                    }
                                )
                                if tag.casefold() in {"telegramgifts", "nftgifts"}:
                                    for publisher in batch["publishers"]:
                                        if (
                                            len(sampled) >= profiles
                                            or publisher["peer_id"] in sampled
                                        ):
                                            continue
                                        sampled.add(publisher["peer_id"])
                                        try:
                                            rows = await sample_profile(reader, store, publisher)
                                            profile_rows.extend(rows)
                                            checked.update({row["slug"]: row for row in rows})
                                        except FLOOD_WAIT_ERRORS:
                                            raise
                                        except errors.RPCError as exc:
                                            failures.append(
                                                {
                                                    "source": "public_profile",
                                                    "error_type": type(exc).__name__,
                                                }
                                            )
                            except FLOOD_WAIT_ERRORS:
                                raise
                            except errors.RPCError as exc:
                                failures.append({"source": kind, "error_type": type(exc).__name__})
                                disabled.add(kind)
                    store_references(store, [])
                    refs = store.db.execute(
                        "SELECT slug,max(published_at) AS at FROM public_post_refs "
                        "GROUP BY slug ORDER BY at DESC LIMIT 30"
                    ).fetchall()
                    for row in refs:
                        old = store.get_state("public_check:" + row["slug"], {})
                        if time.time() - old.get("observed_at", 0) < 30:
                            continue
                        if old and (old.get("crafted") or old.get("burned")):
                            continue
                        if direct_reads >= inspections:
                            break
                        try:
                            checked[row["slug"]] = await inspect_reference(
                                monitor, store, row["slug"]
                            )
                            direct_reads += 1
                        except FLOOD_WAIT_ERRORS:
                            raise
                        except errors.RPCError as exc:
                            direct_reads += 1
                            failures.append(
                                {"source": "gift_lookup", "error_type": type(exc).__name__}
                            )
                    for candidate in store.candidates()[: min(2, inspections - direct_reads)]:
                        direct_reads += 1
                        candidate_reads += 1
                        try:
                            await monitor.verify_candidate(candidate)
                        except FLOOD_WAIT_ERRORS:
                            raise
                        except errors.RPCError as exc:
                            failures.append(
                                {"source": "service_lookup", "error_type": type(exc).__name__}
                            )
                    if cycle + 1 < cycles:
                        # Wait after dispatches, so the RPC gate does not skip the next batch.
                        await asyncio.sleep(30)
            except (BudgetExhausted, *FLOOD_WAIT_ERRORS) as exc:
                failures.append({"source": "shared_gate", "error_type": type(exc).__name__})
            finally:
                client.remove_event_handler(receive)
                await client.disconnect()
            current_events = [e for e in store.events() if e["detected_at"] >= started]
            summary = {
                "started_at": started,
                "ended_at": time.time(),
                "queries": queries,
                "explicit_reads": reader.calls,
                "direct_gift_reads": direct_reads,
                "candidate_verifications": candidate_reads,
                "reference_gift_reads": direct_reads - candidate_reads,
                "sampled_public_profiles": len(sampled),
                "profile_gifts": len(profile_rows),
                "profile_owner_statuses": dict(Counter(r["owner_status"] for r in profile_rows)),
                "unique_free_profile_owners": len(
                    {
                        r["owner_id"]
                        for r in profile_rows
                        if r["owner_status"] == "HUMAN_CONTACTABLE_FREE"
                    }
                ),
                "checked_unique_gifts": len(checked),
                "failures": failures,
                "event_kinds": dict(Counter(e["kind"] for e in current_events)),
                "notifications_sent": 0,
                "paid_authorization": False,
                "story_view_methods_called": False,
                "global_recall": None,
                "database_check": store.db.execute("PRAGMA quick_check").fetchone()[0],
            }
            await asyncio.to_thread(
                path.with_suffix(".summary.json").write_text,
                json.dumps(summary, indent=2),
                encoding="utf-8",
            )
            return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", default="data/secure-local/local.env")
    parser.add_argument("--hashtags", default="TelegramGifts,NFTGifts,крафт")
    parser.add_argument("--cycles", type=int, default=2)
    parser.add_argument("--source", choices=("posts", "stories", "both"), default="both")
    parser.add_argument("--database", default="data/secure-discovery/public-search.sqlite3")
    args = parser.parse_args()
    logging.getLogger("telethon").setLevel(logging.CRITICAL)
    try:
        result = asyncio.run(
            run(
                Config.from_env(dotenv_values(args.env)),
                hashtags=args.hashtags.split(","),
                cycles=args.cycles,
                source=args.source,
                database=args.database,
            )
        )
        print(json.dumps(result))
    except (ValueError, OSError, errors.RPCError) as exc:
        print(json.dumps({"status": "unavailable", "error_type": type(exc).__name__}))
        raise SystemExit(2) from None


if __name__ == "__main__":
    main()
