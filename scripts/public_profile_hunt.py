"""Bounded research: actual public authors without requiring collectible emoji.

Reuses the tested ProfileHunt. No joins, messages, finance or notifications.
"""

import argparse
import asyncio
import json
import logging
import time
from datetime import datetime

from dotenv import dotenv_values
from telethon import errors, functions, types

from craft_hunter.config import Config
from craft_hunter.instance import InstanceLock
from craft_hunter.main import client_for
from craft_hunter.models import as_dict, entity_username
from craft_hunter.owner_policy import observer_is_current, read_observer
from craft_hunter.profile_hunt import ProfileHunt, native_craft_input
from craft_hunter.public_scout import SCOUT_APP_ID
from craft_hunter.storage import Store
from craft_hunter.transition_hunt import _fresh_path, _write_json
from craft_hunter.transport import FLOOD_WAIT_ERRORS, BudgetExhausted, Reader
from craft_hunter.vault import restrict_directory

SOURCES = ("portals_gamers", "tonnel_chat", "tonnel_chat_ru", "PodarokDurovaChat")


async def _source(reader, channel, result):
    observer = await read_observer(reader, raise_transient=True)
    if not observer_is_current(observer, now=time.time()):
        raise ValueError("Current observer required")
    resolved = await reader.call(functions.contacts.ResolveUsernameRequest(channel))
    if type(resolved.peer) is not types.PeerChannel:
        raise ValueError("Verified public supergroup required")
    chat = next((c for c in resolved.chats if c.id == resolved.peer.channel_id), None)
    if (
        type(chat) is not types.Channel
        or not chat.megagroup
        or entity_username(as_dict(chat))[0] != channel
        or type(chat.access_hash) is not int
        or not chat.access_hash
    ):
        raise ValueError("Verified public supergroup required")
    peer = types.InputPeerChannel(chat.id, chat.access_hash)
    if result["intent_query"]:
        result["source_min_date"] = int(time.time()) - 86400
        request = functions.messages.SearchRequest(
            peer,
            result["intent_query"],
            types.InputMessagesFilterEmpty(),
            result["source_min_date"],
            0,
            0,
            0,
            20,
            0,
            0,
            0,
        )
    else:
        request = functions.messages.GetHistoryRequest(peer, 0, None, 0, 50, 0, 0, 0)
    page = await reader.call(request)
    entities = {u.id: u for u in page.users if type(u) is types.User}
    peers, seen = [], set()
    for message in page.messages[:50]:
        if (
            type(message) is not types.Message
            or type(message.peer_id) is not types.PeerChannel
            or message.peer_id.channel_id != chat.id
            or type(message.from_id) is not types.PeerUser
        ):
            continue
        if result["intent_query"] and (
            not isinstance(message.date, datetime)
            or message.date.tzinfo is None
            or not result["source_min_date"] <= message.date.timestamp() <= time.time() + 5
        ):
            continue
        uid = message.from_id.user_id
        user = entities.get(uid)
        if (
            type(uid) is not int
            or uid <= 0
            or uid in seen
            or user is None
            or user.is_self
            or uid == observer["id"]
            or user.min
            or user.bot
            or user.deleted
            or type(user.access_hash) is not int
            or not user.access_hash
        ):
            continue
        seen.add(uid)
        peers.append(types.InputPeerUser(uid, user.access_hash))
        if len(peers) == 24:
            break
    result["search_messages" if result["intent_query"] else "history_messages"] = len(page.messages)
    result["eligible_actual_authors"] = len(peers)
    return peers


async def _select(reader, peers, result):
    scored, baselines = [], {}
    for peer in peers:
        try:
            gifts = await reader.call(
                functions.payments.GetSavedStarGiftsRequest(
                    peer, "", 50, exclude_unlimited=True, exclude_hosted=True
                )
            )
        except FLOOD_WAIT_ERRORS:
            raise
        except errors.RPCError as exc:
            result["profiles_sampled"].append({"error_type": type(exc).__name__})
            continue
        owned = [
            s.gift
            for s in gifts.gifts
            if type(s.gift) is types.StarGiftUnique
            and type(s.gift.owner_id) is types.PeerUser
            and s.gift.owner_id.user_id == peer.user_id
        ]
        ordinary = [g for g in owned if native_craft_input(g)]
        result["profiles_sampled"].append(
            {
                "returned_rows": len(gifts.gifts),
                "reported_count": gifts.count,
                "owned_unique": len(owned),
                "ordinary_inputs": len(ordinary),
                "incomplete": bool(gifts.next_offset) or gifts.count > len(gifts.gifts),
            }
        )
        if ordinary:
            scored.append((len(ordinary), peer))
            baselines[peer.user_id] = (gifts, time.time(), time.monotonic())
    selected = sorted(scored, key=lambda x: x[0], reverse=True)[:2]
    result["selected_profiles"] = len(selected)
    result["selected_initial_inputs"] = sum(score for score, _ in selected)
    result["selection_completed_at"] = time.time()
    return selected, baselines


async def _watch(hunt, path, snapshot, result, *, seconds):
    async with asyncio.timeout(seconds):
        while True:
            await hunt.cycle()
            if (
                len(hunt.initialized) == len(hunt.peers)
                and not hunt.summary()["supported_ordinary_inputs"]
                and not hunt.pending
            ):
                result["status"] = "no_supported_inputs"
                break
            _write_json(path.with_suffix(".heartbeat.json"), snapshot())
            await asyncio.sleep(2)


async def run(config, *, channel, database, seconds=600, intent=False, query=None):
    if not config.vault:
        raise ValueError("Existing protected session required")
    if type(seconds) is not int or not 30 <= seconds <= 3600:
        raise ValueError("Observation must be30–3600 seconds")
    if type(intent) is not bool:
        raise ValueError("Explicit intent mode required")
    if query is not None and (
        not intent or not isinstance(query, str) or not query.strip() or len(query) > 80
    ):
        raise ValueError("Bounded query requires explicit public chat intent mode")
    if channel not in SOURCES:
        raise ValueError("Supported public community source required")
    path = _fresh_path(config, database)
    restrict_directory(path.parent)
    result = {
        "source": "official_public_community_authors",
        "source_channel": channel,
        "source_mode": "craft_related_search" if intent else "latest_history",
        "intent_query": (query or ("craft" if channel == "tonnel_chat" else "крафт"))
        if intent
        else None,
        "started_at": time.time(),
        "profiles_sampled": [],
        "messages_sent": 0,
        "joins": 0,
        "financial_calls": 0,
        "notifications_sent": 0,
        "selection_max_authors": 24,
        "contact_checked": False,
        "seconds_requested": seconds,
        "request_budget": 95 if seconds <= 600 else 300,
    }
    with InstanceLock(config.vault + ".lock"), InstanceLock(config.database + ".lock"):
        path.touch(exist_ok=False)
        with Store(config.database) as gates, Store(path) as store:
            store.db.execute(f"pragma application_id={SCOUT_APP_ID}")
            client = client_for(config)
            reader = Reader(
                client,
                gates,
                interval=max(2, config.interval),
                budget=result["request_budget"],
                max_attempts=1,
            )
            hunt = None

            def snapshot():
                return (
                    result
                    | (hunt.summary() if hunt else {})
                    | {"heartbeat_at": time.time(), "explicit_rpc_count": reader.calls}
                )

            try:
                async with asyncio.timeout(seconds + 300):
                    await client.connect()
                    peers = await _source(reader, channel, result)
                    selected, baselines = await _select(reader, peers, result)
                    if selected:
                        hunt = ProfileHunt(
                            store,
                            reader,
                            [peer for _, peer in selected],
                            source_channel=channel,
                        )
                        for _, peer in selected:
                            gifts, at, mono = baselines[peer.user_id]
                            await hunt._process(peer.user_id, hunt._page(gifts, peer.user_id, at))
                            hunt.last_read[peer.user_id] = mono
                        result["status"] = "observing"
                        await _watch(hunt, path, snapshot, result, seconds=seconds)
                    else:
                        result["status"] = "no_ordinary_inputs"
            except TimeoutError:
                result["status"] = "deadline"
            except (BudgetExhausted, *FLOOD_WAIT_ERRORS) as exc:
                result.update(status="gate_stopped", error_type=type(exc).__name__)
            except (
                errors.RPCError,
                OSError,
                ValueError,
                TypeError,
                KeyError,
                AttributeError,
            ) as exc:
                result.update(status="unavailable", error_type=type(exc).__name__)
            finally:
                await client.disconnect()
            result["ended_at"] = time.time()
            final = snapshot()
            final["database_check"] = store.db.execute("pragma quick_check").fetchone()[0]
            _write_json(path.with_suffix(".summary.json"), final)
            _write_json(path.with_suffix(".heartbeat.json"), final)
            return final


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--channel",
        choices=SOURCES,
        default="tonnel_chat",
    )
    parser.add_argument("--database", required=True)
    parser.add_argument("--env", default="data/secure-local/local.env")
    parser.add_argument("--seconds", type=int, default=600)
    parser.add_argument("--intent", action="store_true")
    parser.add_argument("--query", help="Bounded term for --intent in the selected public chat")
    args = parser.parse_args()
    logging.getLogger("telethon").setLevel(logging.CRITICAL)
    logging.getLogger("craft_hunter").setLevel(logging.CRITICAL)
    try:
        result = asyncio.run(
            run(
                Config.from_env(dotenv_values(args.env)),
                channel=args.channel,
                database=args.database,
                seconds=args.seconds,
                intent=args.intent,
                query=args.query,
            )
        )
        print(json.dumps(result))
    except (ValueError, OSError, errors.RPCError) as exc:
        print(json.dumps({"status": "unavailable", "error_type": type(exc).__name__}))
        raise SystemExit(2) from None


if __name__ == "__main__":
    main()
