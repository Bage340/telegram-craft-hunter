"""Bounded public-profile owner/contact audit. Never reads dialogs or sends messages."""

import argparse
import asyncio
import json
import logging
import re
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from dotenv import dotenv_values
from telethon import errors, functions, types

from .config import Config
from .contact_check import check_contact
from .instance import InstanceLock
from .main import client_for
from .models import peer_identity
from .owner_policy import assess_owner, observer_is_current, read_observer
from .owners import normalize_owner
from .transport import BudgetExhausted, Reader
from .vault import restrict_directory


async def profile_sample(reader, name, *, premium, limit, contact_cache, observer=None):
    resolved = await reader.call(functions.contacts.ResolveUsernameRequest(name))
    if not isinstance(resolved.peer, types.PeerUser):
        return [{"source_profile": name, "status": "not_user_profile"}]
    person = next((u for u in resolved.users if u.id == resolved.peer.user_id), None)
    if person is None or person.bot or person.deleted or person.min:
        return [{"source_profile": name, "status": "not_available_human_profile"}]
    peer = types.InputPeerUser(person.id, person.access_hash)
    response = await reader.call(
        functions.payments.GetSavedStarGiftsRequest(
            peer,
            offset="",
            limit=limit,
            exclude_unlimited=True,
        )
    )
    observed = time.time()
    rows = []
    for saved in response.gifts:
        gift = saved.gift
        if not isinstance(gift, types.StarGiftUnique):
            continue
        owner = normalize_owner(
            gift.to_dict(),
            [u.to_dict() for u in response.users] + [person.to_dict()],
            [c.to_dict() for c in response.chats],
            observed_at=observed,
            now=time.time(),
        )
        row = {
            "source_profile": name,
            "slug": gift.slug,
            "owner": owner,
            "crafted": bool(gift.crafted),
            "wallet": bool(gift.owner_address),
            "hosted": bool(gift.host_id),
            "native_resale_reported": bool(gift.resell_amount),
            "external_listing_status": "unknown",
            "fresh_craft": False,
        }
        if not rows:
            direct = await reader.call(functions.payments.GetUniqueStarGiftRequest(gift.slug))
            dg = direct.gift
            raw_peer = peer_identity(dg.to_dict().get("owner_id"))
            previous_peer = (owner.get("peer_type"), owner.get("id"))
            row["identity_rechecked"] = dg.id == gift.id and dg.slug == gift.slug
            row["direct_owner_undisclosed"] = raw_peer[1] is None
            if (
                not row["identity_rechecked"]
                or dg.burned
                or dg.owner_address
                or (raw_peer[1] is not None and raw_peer != previous_peer)
            ):
                row["owner_changed"] = True
                owner = row["owner"] = owner | {"status": "stale", "can_message": False}
        key = (owner.get("peer_type"), owner.get("id"))
        if observer:
            key += (observer.get("id"), observer.get("premium"))
        eligible_owner = (
            owner.get("status") in {"owner_peer_verified", "username_verified"}
            and 0 <= time.time() - owner["observed_at"] <= 30
            and not gift.burned
        )
        if gift.burned:
            owner = row["owner"] = owner | {"status": "stale", "can_message": False}
        cached = contact_cache.get(key) if eligible_owner else None
        if cached is None or time.time() - cached["observed_at"] > 30:
            cached = await check_contact(reader, owner, observer_premium=premium)
            if owner.get("id"):
                contact_cache[key] = cached
        row["contact_conditions"] = cached
        row["owner_eligibility"] = assess_owner(owner, cached, observer or {}, now=time.time())
        rows.append(row)
    return rows or [{"source_profile": name, "status": "no_unique_gifts_in_bounded_page"}]


async def collect_profiles(reader, profiles, *, premium, limit, observer=None):
    rows, cache = [], {}
    for name in profiles:
        try:
            if observer is not None and not observer_is_current(observer, now=time.time()):
                observer = await read_observer(reader)
            rows.extend(
                await profile_sample(
                    reader,
                    name,
                    premium=observer.get("premium", premium) if observer else premium,
                    limit=limit,
                    contact_cache=cache,
                    observer=observer,
                )
            )
        except (errors.FloodWaitError, errors.FloodPremiumWaitError):
            raise
        except errors.RPCError as exc:
            rows.append(
                {
                    "source_profile": name,
                    "status": "profile_read_failed",
                    "error_type": type(exc).__name__,
                }
            )
    return rows


async def run(config, profiles, *, limit):
    if not config.vault:
        raise ValueError("Existing protected session required")
    with InstanceLock(config.vault + ".lock"), InstanceLock(config.database + ".lock"):
        from .storage import Store

        with Store(config.database) as store:
            client = client_for(config)
            reader = Reader(
                client,
                store,
                interval=max(2, config.interval),
                budget=1 + len(profiles) * (limit + 4),
            )
            try:
                await asyncio.wait_for(client.connect(), 20)
                if not await client.is_user_authorized():
                    raise ValueError("Existing session is not authorized")
                observer = await read_observer(reader)
                if not observer_is_current(observer, now=time.time()):
                    raise ValueError("Verified current user session required")
                rows = await collect_profiles(
                    reader, profiles, premium=observer["premium"], limit=limit, observer=observer
                )
                return {
                    "rows": rows,
                    "explicit_reads": reader.calls,
                    "observer_premium": observer["premium"],
                    "messages_sent": 0,
                }
            finally:
                await client.disconnect()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "profiles", nargs="+", help="Explicit publicly referenced profile usernames"
    )
    parser.add_argument("--env", default="data/secure-local/local.env")
    parser.add_argument("--limit", type=int, choices=range(1, 6), default=3)
    args = parser.parse_args()
    if len(args.profiles) > 3 or any(
        not re.fullmatch(r"[A-Za-z0-9_]{1,32}", p) for p in args.profiles
    ):
        parser.error("At most three explicit public usernames are permitted")
    logging.getLogger("telethon").setLevel(logging.CRITICAL)
    try:
        result = asyncio.run(
            run(Config.from_env(dotenv_values(args.env)), args.profiles, limit=args.limit)
        )
        folder = Path("data/secure-acceptance")
        restrict_directory(folder)
        filename = "owner-probe-" + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + ".json"
        (folder / filename).write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        gifts = [r for r in result["rows"] if "slug" in r]
        print(
            json.dumps(
                {
                    "gift_sample": len(gifts),
                    "explicit_reads": result["explicit_reads"],
                    "owner_states": dict(Counter(r["owner"]["status"] for r in gifts)),
                    "contact_conditions": dict(
                        Counter(r["contact_conditions"]["status"] for r in gifts)
                    ),
                    "strict_owner_statuses": dict(
                        Counter(r["owner_eligibility"]["status"] for r in gifts)
                    ),
                    "unique_free_humans": len(
                        {
                            r["owner"]["id"]
                            for r in gifts
                            if r["owner_eligibility"]["status"] == "HUMAN_CONTACTABLE_FREE"
                        }
                    ),
                    "profile_results": [r["status"] for r in result["rows"] if "status" in r],
                    "messages_sent": 0,
                    "global_recall": None,
                }
            )
        )
    except (ValueError, OSError, errors.RPCError, BudgetExhausted, TypeError, AttributeError):
        print(json.dumps({"status": "failed", "reason": "public_probe_unavailable"}))
        raise SystemExit(2) from None


if __name__ == "__main__":
    main()
