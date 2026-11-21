"""Bounded public-community seed experiment; no joins, owner DMs or purchases.

Run separately from any other user-session probe. Requires a new experiment DB.
The single public chat comes from official Portals security/official-links docs.
"""

import argparse
import asyncio
import json
import logging
import time

from dotenv import dotenv_values
from telethon import errors, functions, types

from craft_hunter.community_seed import authors
from craft_hunter.config import Config
from craft_hunter.instance import InstanceLock
from craft_hunter.main import client_for
from craft_hunter.models import as_dict, entity_username, peer_identity
from craft_hunter.owner_policy import observer_is_current, read_observer
from craft_hunter.public_scout import SCOUT_APP_ID
from craft_hunter.storage import Store
from craft_hunter.transition_hunt import TransitionHunt, _Entry, _fresh_path, _write_json
from craft_hunter.transport import FLOOD_WAIT_ERRORS, BudgetExhausted, Reader
from craft_hunter.vault import restrict_directory

GIFT_IDS = [5775966332847654507, 5832279504491381684]


async def main(database):
    config = Config.from_env(dotenv_values("data/secure-local/local.env"))
    path = _fresh_path(config, database)
    restrict_directory(path.parent)
    started = time.time()
    result = {
        "source": "official_public_community_emoji_authors",
        "started_at": started,
        "joined_chats": 0,
        "messages_sent": 0,
        "financial_calls": 0,
        "profiles": [],
    }
    with (
        InstanceLock(config.vault + ".lock"),
        InstanceLock(config.database + ".lock"),
        InstanceLock(str(path) + ".lock"),
    ):
        path.touch(exist_ok=False)
        with Store(config.database) as gates, Store(path) as store:
            store.db.execute(f"pragma application_id={SCOUT_APP_ID}")
            client = client_for(config)
            reader = Reader(client, gates, interval=2, budget=15, max_attempts=1)
            hunt = TransitionHunt(
                config, store, reader, GIFT_IDS, source="public_actor_profile_seed"
            )
            try:
                await asyncio.wait_for(client.connect(), 20)
                if not observer_is_current(await read_observer(reader), now=time.time()):
                    raise ValueError("current_user_not_verified")
                resolved = await reader.call(
                    functions.contacts.ResolveUsernameRequest("portals_gamers")
                )
                if not isinstance(resolved.peer, types.PeerChannel):
                    raise ValueError("expected_public_supergroup")
                chat = next((c for c in resolved.chats if c.id == resolved.peer.channel_id), None)
                if (
                    not isinstance(chat, types.Channel)
                    or not chat.megagroup
                    or entity_username(as_dict(chat))[0] != "portals_gamers"
                ):
                    raise ValueError("expected_public_supergroup")
                page = await reader.call(
                    functions.messages.GetHistoryRequest(
                        types.InputPeerChannel(chat.id, chat.access_hash), 0, None, 0, 50, 0, 0, 0
                    )
                )
                result["history_messages"] = len(page.messages)
                result["returned_user_entities"] = len(page.users)
                selected = authors(page, channel_id=chat.id, now=time.time())
                result["eligible_authors"] = len(selected)
                for author in selected:
                    peer = author["peer"]
                    profile = await reader.call(
                        functions.payments.GetSavedStarGiftsRequest(
                            peer, "", 50, exclude_unlimited=True, exclude_hosted=True
                        )
                    )
                    raw = [
                        as_dict(s.gift)
                        for s in profile.gifts
                        if isinstance(s.gift, types.StarGiftUnique)
                    ]
                    row = {
                        "returned": len(raw),
                        "reported": profile.count,
                        "incomplete": bool(profile.next_offset),
                        "status_gift_owned_match": any(
                            str(g["id"]) == str(author["collectible_id"])
                            and g["slug"] == author["slug"]
                            and peer_identity(g.get("owner_id")) == ("user", peer.user_id)
                            for g in raw
                        ),
                        "ordinary_craftable_candidates": 0,
                    }
                    eligible = [
                        g
                        for g in raw
                        if g["gift_id"] in GIFT_IDS
                        and not g.get("crafted")
                        and not g.get("burned")
                        and peer_identity(g.get("owner_id")) == ("user", peer.user_id)
                    ]
                    row["ordinary_craftable_candidates"] = len(eligible)
                    result["profiles"].append(row)
                    if not eligible:
                        continue
                    original = eligible[0]
                    gift = await hunt.monitor.inspect(original["slug"])
                    if gift.id != str(original["id"]) or gift.gift_id != str(original["gift_id"]):
                        continue
                    hunt.monitor.engine.observe(gift, hunt.source, time.time())
                    if gift.crafted or gift.burned:
                        continue
                    slug = gift.slug
                    hunt.watches[slug] = _Entry(gift, time.monotonic() + 300)
                    # Same first verification contributes to the gift's physical interval.
                    hunt.last_read[slug] = time.monotonic()
                    store.set_state(
                        "community_provenance:" + slug,
                        {
                            "channel_username": "portals_gamers",
                            "author_id": peer.user_id,
                            "status_slug": author["slug"],
                            "profile_owner_verified_at": time.time(),
                        },
                    )
                result["initial_ordinary_cohort"] = len(hunt.watches)
                for _ in range(3):
                    if not hunt.watches:
                        break
                    await asyncio.sleep(60)
                    for slug, entry in list(hunt.watches.items()):
                        await hunt._inspect(slug, entry, time.monotonic(), time.time())
            except (
                BudgetExhausted,
                *FLOOD_WAIT_ERRORS,
                errors.RPCError,
                OSError,
                ValueError,
            ) as exc:
                result["stop_reason"] = type(exc).__name__
            finally:
                await client.disconnect()
            result.update(
                hunt=hunt.summary(),
                explicit_rpc_count=reader.calls,
                ended_at=time.time(),
                database_check=store.db.execute("pragma quick_check").fetchone()[0],
            )
            _write_json(path.with_suffix(".summary.json"), result)
            print(json.dumps(result))


logging.getLogger("telethon").setLevel(logging.CRITICAL)
logging.getLogger("craft_hunter").setLevel(logging.CRITICAL)
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", default="data/secure-discovery/community-seed-probe.sqlite3")
    args = parser.parse_args()
    try:
        asyncio.run(main(args.database))
    except (ValueError, OSError, errors.RPCError) as exc:
        print(json.dumps({"status": "unavailable", "error_type": type(exc).__name__}))
        raise SystemExit(2) from None
