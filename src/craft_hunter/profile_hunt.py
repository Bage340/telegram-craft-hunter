"""Bounded public-author profile batch experiment; no notifications or global recall.

Only the first public profile page is observed. Disappearance remains unknown;
an ordinary-to-crafted candidate requires an independent direct gift response.
"""

import argparse
import asyncio
import json
import logging
import math
import time
from collections import Counter
from dataclasses import dataclass

from dotenv import dotenv_values
from telethon import errors, functions, types

from .community_seed import authors
from .config import Config
from .engine import Engine
from .instance import InstanceLock
from .main import client_for
from .models import Gift, as_dict, entity_username, inspect_gift
from .owner_policy import assess_owner, observer_is_current, read_observer
from .owners import normalize_owner
from .profile_missing import probe_missing
from .public_scout import SCOUT_APP_ID
from .storage import Store
from .transition_hunt import _fresh_path, _write_json
from .transport import FLOOD_WAIT_ERRORS, BudgetExhausted, Reader
from .vault import restrict_directory

SOURCE = "public_actor_profile_batch"
CHANNEL = "portals_gamers"
# Kept for older local pilot scripts; live input selection uses the native instance signal.
COLLECTIONS = {5775966332847654507, 5832279504491381684}


def native_craft_input(gift):
    """Positive native contribution; missing eligibility remains unknown."""
    raw = as_dict(gift)
    return (
        isinstance(raw, dict)
        and raw.get("_") == "StarGiftUnique"
        and not raw.get("crafted")
        and not raw.get("burned")
        and type(raw.get("craft_chance_permille")) is int
        and 0 < raw["craft_chance_permille"] <= 1000
    )


@dataclass
class Observation:
    gift: Gift
    raw: dict
    at: float
    continuity_verified: bool = True

    def evidence(self):
        raw = {
            key: self.raw.get(key)
            for key in (
                "_",
                "id",
                "gift_id",
                "slug",
                "title",
                "num",
                "crafted",
                "craft_chance_permille",
                "burned",
                "owner_id",
                "owner_name",
                "owner_address",
                "host_id",
            )
        }
        raw["attributes"] = []
        for attribute in self.raw.get("attributes", []):
            item = {
                key: attribute[key]
                for key in (
                    "_",
                    "name",
                    "backdrop_id",
                    "rarity",
                    "rarity_permille",
                    "center_color",
                    "edge_color",
                    "pattern_color",
                    "text_color",
                )
                if key in attribute
            }
            document = attribute.get("document")
            if isinstance(document, dict):
                item["document"] = {"id": document.get("id")}
            raw["attributes"].append(item)
        return {"observed_at": self.at, "raw": raw, "gift": self.gift.to_dict()}


def _gift(raw, *, envelope=None):
    if (
        not isinstance(raw, dict)
        or raw.get("_") != "StarGiftUnique"
        or any(type(raw.get(k)) is not int or raw[k] <= 0 for k in ("id", "gift_id"))
    ):
        raise ValueError("Positive native unique gift identity required")
    return inspect_gift(envelope if envelope is not None else {"gift": raw})


def _owned(raw, actor):
    owner = raw.get("owner_id")
    return (
        isinstance(owner, dict)
        and owner.get("_") == "PeerUser"
        and type(owner.get("user_id")) is int
        and owner["user_id"] == actor
    )


class ProfileHunt:
    def __init__(self, store, reader, peers, *, source_channel=CHANNEL):
        source_channel, _ = entity_username({"username": source_channel})
        if source_channel is None:
            raise ValueError("Explicit public source channel username required")
        if (
            not 1 <= len(peers) <= 2
            or any(
                type(p) is not types.InputPeerUser
                or type(p.user_id) is not int
                or p.user_id <= 0
                or type(p.access_hash) is not int
                or not p.access_hash
                for p in peers
            )
            or len({p.user_id for p in peers}) != len(peers)
        ):
            raise ValueError("One or two verified public authors required")
        self.store, self.reader, self.peers = store, reader, peers
        self.source_channel = source_channel
        self.engine = Engine(store)
        self.entries: dict[int, dict[str, Observation]] = {p.user_id: {} for p in peers}
        self.pending: dict[tuple[int, str], Observation] = {}
        self.last_read: dict[int, float] = {}
        self.profiles: dict[int, dict] = {}
        self.initialized: set[int] = set()
        self.counts: Counter = Counter()
        self.failures: Counter = Counter()
        self.owner_statuses: Counter = Counter()
        self._clock, self._wall = time.monotonic, time.time
        self.probe_missing = False
        self.missing_attempted = set()
        self.missing_cycle_calls = 0

    def failure(self, source, exc):
        self.failures[f"{source}:{type(exc).__name__}"] += 1

    def _page(self, response, actor, wall):
        rows = getattr(response, "gifts", None)
        count = getattr(response, "count", None)
        offset = getattr(response, "next_offset", None)
        if (
            not isinstance(rows, list)
            or len(rows) > 50
            or type(count) is not int
            or count < len(rows)
            or offset is not None
            and not isinstance(offset, str)
        ):
            raise ValueError("Invalid bounded profile page")
        page = {}
        for row in rows:
            saved = as_dict(row)
            if not isinstance(saved, dict):
                raise ValueError("Invalid saved gift row")
            raw = as_dict(saved.get("gift"))
            if not isinstance(raw, dict) or raw.get("_") != "StarGiftUnique":
                continue
            gift = _gift(raw)
            if not _owned(raw, actor):
                self.counts["profile_owner_unmatched"] += 1
                continue
            if gift.slug in page:
                raise ValueError("Duplicate profile identity")
            page[gift.slug] = Observation(gift, raw, wall)
        self.profiles[actor] = {
            "returned_rows": len(rows),
            "owned_unique_rows": len(page),
            "reported_count": count,
            "next_offset_present": bool(offset),
            "incomplete": bool(offset) or count > len(rows),
        }
        self.counts["observed_profile_rows"] += len(rows)
        self.counts["owned_unique_observations"] += len(page)
        return page

    async def _confirm(self, actor, before, current, *, origin="profile_page"):
        key = (actor, current.gift.slug)
        first = self.pending.get(key)
        if first is None or first.gift.fingerprint != current.gift.fingerprint:
            first = current
            self.pending[key] = first
        self.counts["direct_verification_attempts"] += 1
        try:
            envelope = as_dict(
                await self.reader.call(
                    functions.payments.GetUniqueStarGiftRequest(current.gift.slug)
                )
            )
            raw = as_dict(envelope["gift"])
            gift = _gift(raw, envelope=envelope)
            if (
                gift.id != current.gift.id
                or gift.gift_id != current.gift.gift_id
                or gift.slug != current.gift.slug
                or gift.fingerprint != current.gift.fingerprint
                or not gift.crafted
                or gift.burned
            ):
                raise ValueError("Direct response does not confirm profile transition")
        except (BudgetExhausted, *FLOOD_WAIT_ERRORS):
            raise
        except (
            errors.RPCError,
            OSError,
            TimeoutError,
            ValueError,
            KeyError,
            TypeError,
            AttributeError,
        ) as exc:
            self.failure("direct_verification", exc)
            return False
        verified_at = self._wall()
        direct = Observation(gift, raw, verified_at)
        owner = normalize_owner(
            raw,
            envelope.get("users", []),
            envelope.get("chats", []),
            observed_at=verified_at,
            now=verified_at,
        )
        owner_status = assess_owner(owner, None, {}, now=verified_at)["status"]
        proof = {
            "ordinary_before": before.evidence(),
            "profile_first_crafted"
            if origin == "profile_page"
            else "direct_first_crafted": first.evidence(),
            "first_crafted_source": origin,
            "direct_verified": direct.evidence(),
            "profile_owner_provenance": {
                "actor_id": actor,
                "channel_username": self.source_channel,
                "source": "raw_profile_owner_peer_match",
            },
            "direct_owner_status": owner_status,
            "direct_owner_matches_profile": _owned(raw, actor) if raw.get("owner_id") else None,
            "contact_checked": False,
            "craft_time": None,
            "continuity_verified": before.continuity_verified,
            "freshness_status": "RESTART_GAP_UNKNOWN"
            if not before.continuity_verified
            else "OBSERVED_INTERVAL"
            if 0 <= verified_at - before.at <= 120
            else "STALE",
        }
        # Validate evidence before Engine can persist a transition.
        json.dumps(proof)
        event = self.engine.observe(gift, SOURCE, first.at)
        if event:
            self.store.delivery(event["event_key"], "disabled")
            with self.store.db:
                self.store.db.execute(
                    "UPDATE events SET verified_at=?,owner_resolved_at=NULL WHERE event_key=?",
                    (verified_at, event["event_key"]),
                )
            self.owner_statuses[owner_status] += 1
            self.store.set_state(
                "transition_evidence:" + event["event_key"],
                proof,
            )
            if event["kind"] == "confirmed_transition":
                self.counts["verified_transitions"] += 1
                self.counts[
                    "verified_restart_gap_intervals"
                    if not before.continuity_verified
                    else "verified_fresh_intervals"
                    if 0 <= verified_at - before.at <= 120
                    else "verified_stale_intervals"
                ] += 1
        self.pending.pop(key, None)
        return True

    async def _process(self, actor, page):
        old = self.entries[actor]
        initial = actor not in self.initialized
        self.counts["disappearances_unknown"] += len(old.keys() - page.keys())
        if self.probe_missing:
            await probe_missing(self, actor, page)
        for slug, current in list(page.items()):
            gift = current.gift
            before = old.get(slug)
            same = before and before.gift.id == gift.id and before.gift.gift_id == gift.gift_id
            transition = same and not before.gift.crafted and not before.gift.burned
            if initial:
                self.counts[
                    "initial_historical_crafted" if gift.crafted else "initial_ordinary"
                ] += int(not gift.burned)
            if gift.crafted and not gift.burned and transition:
                if not native_craft_input(before.raw):
                    self.counts["unanticipated_native_transition"] += 1
                if not await self._confirm(actor, before, current):
                    page[slug] = before
            else:
                self.pending.pop((actor, slug), None)
                if gift.crafted:
                    previous = self.store.last(slug)
                    if previous and not json.loads(previous["payload"])["crafted"]:
                        # Engine snapshots use global slugs; a different author's
                        # ordinary baseline cannot qualify this first crafted page.
                        with self.store.db:
                            self.store.db.execute("DELETE FROM snapshots WHERE slug=?", (slug,))
                event = self.engine.observe(gift, SOURCE, current.at)
                if event:
                    self.store.delivery(event["event_key"], "disabled")
        self.entries[actor] = page
        self.initialized.add(actor)
        for key in list(self.pending):
            if key[0] == actor and key[1] not in page:
                self.pending.pop(key)

    def _prune(self):
        keep = {slug for page in self.entries.values() for slug in page}
        placeholders = ",".join("?" for _ in keep) or "NULL"
        with self.store.db:
            self.store.db.execute(
                f"DELETE FROM snapshots WHERE slug NOT IN ({placeholders}) "
                "AND NOT EXISTS(SELECT 1 FROM events WHERE events.slug=snapshots.slug)",
                tuple(keep),
            )

    async def cycle(self, *, now=None, wall=None):
        self.missing_cycle_calls = 0
        self._clock = time.monotonic if now is None else lambda: now
        self._wall = time.time if wall is None else lambda: wall
        for peer in self.peers:
            actor = peer.user_id
            if self._clock() - self.last_read.get(actor, -math.inf) < 30:
                continue
            self.counts["profile_attempts"] += 1
            try:
                response = await self.reader.call(
                    functions.payments.GetSavedStarGiftsRequest(
                        peer, "", 50, exclude_unlimited=True, exclude_hosted=True
                    )
                )
                await self._process(actor, self._page(response, actor, self._wall()))
                self.counts["profile_pages"] += 1
            except (BudgetExhausted, *FLOOD_WAIT_ERRORS):
                raise
            except (
                errors.RPCError,
                OSError,
                TimeoutError,
                ValueError,
                KeyError,
                TypeError,
                AttributeError,
            ) as exc:
                self.failure("profile", exc)
            finally:
                self.last_read[actor] = self._clock()
                self._prune()

    def summary(self):
        return {
            "scope": "bounded_public_author_profile_first_pages",
            "source_channel": self.source_channel,
            "counts": dict(self.counts),
            "failures": dict(self.failures),
            "owner_statuses": dict(self.owner_statuses),
            "profiles": list(self.profiles.values()),
            "unique_instances": len({o.gift.id for p in self.entries.values() for o in p.values()}),
            "supported_ordinary_inputs": sum(
                native_craft_input(o.raw) for page in self.entries.values() for o in page.values()
            ),
            "input_selection": "native_positive_craft_chance",
            "pending_verifications": len(self.pending),
            "notifications_sent": 0,
            "craft_time": None,
            "global_recall": None,
            "trade_readiness": False,
            "resume_supported": False,
            "contact_checked": False,
        }


async def _bootstrap(reader):
    observer = await read_observer(reader, raise_transient=True)
    if not observer_is_current(observer, now=time.time()):
        raise ValueError("Verified current observer required")
    resolved = await reader.call(functions.contacts.ResolveUsernameRequest(CHANNEL))
    if type(resolved.peer) is not types.PeerChannel:
        raise ValueError("Expected official public supergroup")
    chat = next((c for c in resolved.chats if c.id == resolved.peer.channel_id), None)
    if (
        type(chat) is not types.Channel
        or not chat.megagroup
        or entity_username(as_dict(chat))[0] != CHANNEL
        or type(chat.access_hash) is not int
        or not chat.access_hash
    ):
        raise ValueError("Expected official public supergroup")
    page = await reader.call(
        functions.messages.GetHistoryRequest(
            types.InputPeerChannel(chat.id, chat.access_hash), 0, None, 0, 50, 0, 0, 0
        )
    )
    selected = authors(page, channel_id=chat.id, now=time.time())
    return [a["peer"] for a in selected if a["peer"].user_id != observer["id"]], {
        "history_messages": len(page.messages),
        "returned_user_entities": len(page.users),
        "eligible_authors": sum(a["peer"].user_id != observer["id"] for a in selected),
    }


async def run(config, *, seconds=600, database="data/secure-discovery/profile-batch-trial.sqlite3"):
    if type(seconds) is not int or not 30 <= seconds <= 600 or not config.vault:
        raise ValueError("Existing protected session and30–600 seconds required")
    path = await asyncio.to_thread(_fresh_path, config, database)
    await asyncio.to_thread(restrict_directory, path.parent)
    with (
        InstanceLock(config.vault + ".lock"),
        InstanceLock(config.database + ".lock"),
        InstanceLock(str(path) + ".lock"),
    ):
        path.touch(exist_ok=False)
        with Store(config.database) as gates, Store(path) as store:
            store.db.execute(f"PRAGMA application_id={SCOUT_APP_ID}")
            client = client_for(config)
            reader = Reader(
                client, gates, interval=max(2, config.interval), budget=80, max_attempts=1
            )
            started = time.time()
            status, hunt, discovery, failures = "running", None, {}, Counter()

            def snapshot():
                return (hunt.summary() if hunt else {"failures": dict(failures)}) | {
                    "status": status,
                    "started_at": started,
                    "heartbeat_at": time.time(),
                    "elapsed_seconds": time.time() - started,
                    "seconds_requested": seconds,
                    "explicit_rpc_count": reader.calls,
                    "request_budget": 80,
                    "source": CHANNEL,
                    "discovery": discovery,
                }

            try:
                async with asyncio.timeout(seconds):
                    await asyncio.to_thread(
                        _write_json, path.with_suffix(".heartbeat.json"), snapshot()
                    )
                    await asyncio.wait_for(client.connect(), 20)
                    peers, discovery = await _bootstrap(reader)
                    if not peers:
                        status = "no_eligible_authors"
                    else:
                        hunt = ProfileHunt(store, reader, peers)
                        while True:
                            await hunt.cycle()
                            if (
                                len(hunt.initialized) == len(peers)
                                and not hunt.summary()["supported_ordinary_inputs"]
                                and not hunt.pending
                            ):
                                status = "no_supported_inputs"
                                break
                            await asyncio.to_thread(
                                _write_json, path.with_suffix(".heartbeat.json"), snapshot()
                            )
                            await asyncio.sleep(2)
            except BudgetExhausted as exc:
                status = "budget_exhausted"
                failures[type(exc).__name__] += 1
            except FLOOD_WAIT_ERRORS as exc:
                status = "flood_wait"
                failures[type(exc).__name__] += 1
            except TimeoutError:
                status = "deadline"
            except (
                errors.RPCError,
                OSError,
                ValueError,
                KeyError,
                TypeError,
                AttributeError,
            ) as exc:
                status = "unavailable"
                failures[type(exc).__name__] += 1
            finally:
                await client.disconnect()
            result = snapshot() | {"ended_at": time.time(), "run_failures": dict(failures)}
            result["database_check"] = store.db.execute("PRAGMA quick_check").fetchone()[0]
            for suffix in (".summary.json", ".heartbeat.json"):
                await asyncio.to_thread(_write_json, path.with_suffix(suffix), result)
            return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", default="data/secure-local/local.env")
    parser.add_argument("--seconds", type=int, default=600)
    parser.add_argument("--database", default="data/secure-discovery/profile-batch-trial.sqlite3")
    args = parser.parse_args()
    logging.getLogger("telethon").setLevel(logging.CRITICAL)
    logging.getLogger("craft_hunter").setLevel(logging.CRITICAL)
    try:
        result = asyncio.run(
            run(
                Config.from_env(dotenv_values(args.env)),
                seconds=args.seconds,
                database=args.database,
            )
        )
        print(json.dumps(result))
    except (ValueError, OSError, errors.RPCError) as exc:
        print(json.dumps({"status": "unavailable", "error_type": type(exc).__name__}))
        raise SystemExit(2) from None


if __name__ == "__main__":
    main()
