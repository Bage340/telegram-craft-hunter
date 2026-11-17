import asyncio
import json
import logging
import math
import sqlite3
import time
from dataclasses import replace
from pathlib import Path

from telethon import errors, functions, types

from .engine import Engine
from .forum import CraftEligibility
from .models import as_dict, inspect_gift, peer_identity
from .owner_policy import evaluate_contact_owner
from .owners import normalize_owner
from .project_notifications import ProjectNotifier
from .scheduler import PollScanner
from .transport import FLOOD_WAIT_ERRORS

logger = logging.getLogger("craft_hunter")


def log(event, **fields):
    logger.info(json.dumps({"at": time.time(), "event": event} | fields, ensure_ascii=False))


def craft_event_expired(event, now):
    field = {"confirmed_transition": "window_start", "confirmed_service_event": "service_time"}.get(
        event.get("kind")
    )
    at = event.get(field) if field else None
    return not (type(at) in (int, float) and math.isfinite(at) and 0 <= now - at <= 120)


class Monitor:
    def __init__(self, config, store, reader, sender=None):
        self.config, self.store, self.reader = config, store, reader
        self.engine = Engine(store)
        self.scanner = PollScanner(
            store, config.ranges, config.slugs, interval=config.poll_interval
        )
        self.sender = sender or ProjectNotifier(config)
        self.resolved_peers = {}
        self.settings_at = 0

    def refresh_settings(self):
        value = self.config.poll_interval
        path = self.config.control_database
        if path:
            try:
                with sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True) as db:
                    row = db.execute(
                        "SELECT value FROM state WHERE key='poll_interval_seconds'"
                    ).fetchone()
                    parsed = json.loads(row[0]) if row else None
                    if type(parsed) in {int, float} and math.isfinite(parsed) and parsed >= 30:
                        value = parsed
            except (OSError, sqlite3.Error, ValueError, TypeError) as exc:
                log(
                    "control_settings_unavailable",
                    error_type=type(exc).__name__,
                    fallback_seconds=value,
                )
        self.scanner.interval = value

    def stage_update(self, update):
        message = getattr(update, "message", None)
        action = getattr(message, "action", None)
        if not action or not getattr(action, "craft", False):
            return
        try:
            gift = inspect_gift({"gift": as_dict(action.gift)})
            peer_type, peer_id = peer_identity(as_dict(message.peer_id))
            if peer_id is None:
                log("update_rejected", reason="missing_message_peer")
                return
            key = f"{peer_type}:{peer_id}:{message.id}"
            service_time = message.date.timestamp() if message.date else None
            count = self.store.db.execute(
                "SELECT count(*) FROM candidates WHERE status='pending'"
            ).fetchone()[0]
            if count >= 10_000:
                log("candidate_overflow", reason="local_observation_gap")
                return
            self.store.add_candidate(key, gift, time.time(), service_time)
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            log("update_rejected", error=type(exc).__name__)

    async def inspect(self, slug):
        envelope = await self.reader.call(functions.payments.GetUniqueStarGiftRequest(slug))
        observed_at = time.time()
        gift = inspect_gift(envelope)
        if gift.slug.casefold() != slug.casefold():
            raise ValueError("Server returned unexpected gift slug")
        raw = as_dict(envelope)
        owner = normalize_owner(
            raw["gift"],
            raw.get("users") or [],
            raw.get("chats") or [],
            observed_at=observed_at,
            now=time.time(),
        )
        return replace(gift, owner=owner)

    async def verify_candidate(self, candidate):
        gift = await self.inspect(candidate["slug"])
        if (
            not gift.crafted
            or gift.burned
            or gift.fingerprint != candidate["fingerprint"]
            or gift.id != candidate["instance_id"]
        ):
            status = "pending" if candidate["attempts"] < 2 else "not_verified"
            self.store.candidate_result(candidate["key"], status, "state_not_updated_or_changed")
            return
        event = self.engine.observe(
            gift,
            "accessible_service_update",
            time.time(),
            action_key=candidate["key"],
            detected_at=candidate["detected_at"],
            service_time=candidate["service_time"],
        )
        self.store.candidate_result(candidate["key"], "verified")
        if event:
            log("craft_verified", kind=event["kind"], slug=gift.slug)

    async def deliver(self, event):
        if not self.config.notify or time.time() < self.store.get_state("bot_until", 0):
            return
        if not self.store.claim_delivery(event["event_key"]):
            return
        if craft_event_expired(event, time.time()):
            self.store.delivery(event["event_key"], "stale", "craft_window_expired")
            return
        try:
            current = await self.inspect(event["slug"])
        except asyncio.CancelledError:
            self.store.delivery(event["event_key"], "pending", "inspection_interrupted")
            raise
        except (errors.RPCError, OSError, TimeoutError, ValueError) as exc:
            self.store.delivery(event["event_key"], "pending", type(exc).__name__)
            raise
        original = json.loads(event["payload"])
        if (
            not current.crafted
            or current.burned
            or current.id != original["id"]
            or current.fingerprint != original["fingerprint"]
        ):
            self.store.delivery(event["event_key"], "stale", "gift_state_changed")
            return
        self.store.refresh_owner(event["event_key"], current, time.time())
        try:
            contact = await evaluate_contact_owner(self.reader, current.owner, raise_transient=True)
        except asyncio.CancelledError:
            self.store.delivery(event["event_key"], "pending", "contact_inspection_interrupted")
            raise
        except (errors.RPCError, OSError, TimeoutError, ValueError) as exc:
            self.store.delivery(event["event_key"], "pending", type(exc).__name__)
            raise
        current = replace(current, contact_evidence=contact)
        if contact["status"] != "HUMAN_CONTACTABLE_FREE":
            self.store.delivery(event["event_key"], "failed", contact["status"])
            return
        eligibility = CraftEligibility(
            current.crafted,
            True,
            current.owner["status"],
            current.listing_status,
            current_gift=current,
            event=event,
        )
        if not eligibility.eligible:
            self.store.delivery(event["event_key"], "failed", "craft_evidence_missing")
            return
        try:
            current, reason = await self._final_delivery_gift(current, event, eligibility)
        except asyncio.CancelledError:
            self.store.delivery(event["event_key"], "pending", "final_inspection_interrupted")
            raise
        except (errors.RPCError, OSError, TimeoutError, ValueError) as exc:
            self.store.delivery(event["event_key"], "pending", type(exc).__name__)
            raise
        if current is None:
            status = (
                "stale" if reason in {"gift_or_owner_changed", "observer_changed"} else "failed"
            )
            self.store.delivery(event["event_key"], status, reason)
            return
        self.store.refresh_owner(event["event_key"], current, time.time())
        self.store.delivery(event["event_key"], "sending")
        try:
            status, detail = await self.sender(current, event)
        except asyncio.CancelledError:
            self.store.delivery(event["event_key"], "uncertain", "interrupted_send")
            raise
        self.store.delivery(
            event["event_key"], status, detail, time.time() if status == "sent" else None
        )
        log("notification", status=status)

    async def _final_delivery_gift(self, current, event, eligibility):
        final = await self.inspect(event["slug"])
        if (
            not final.crafted
            or final.burned
            or final.id != current.id
            or final.fingerprint != current.fingerprint
            or final.owner.get("id") != current.owner.get("id")
            or final.owner.get("peer_type") != current.owner.get("peer_type")
        ):
            return None, "gift_or_owner_changed"
        contact = current.contact_evidence
        final_contact = await evaluate_contact_owner(self.reader, final.owner, raise_transient=True)
        if final_contact["status"] != "HUMAN_CONTACTABLE_FREE":
            return None, final_contact["status"]
        if (
            final_contact["observer_id"] != contact["observer_id"]
            or final_contact["observer_premium"] is not contact["observer_premium"]
        ):
            return None, "observer_changed"
        final = replace(
            final,
            contact_evidence=final_contact,
            listing_status=current.listing_status,
            listing_evidence=current.listing_evidence,
            valuation_evidence=current.valuation_evidence,
        )
        if not replace(
            eligibility, current_gift=final, owner_status=final.owner["status"]
        ).eligible:
            return None, "final_evidence_expired"
        return final, None

    async def scan_one(self):
        if time.monotonic() >= self.settings_at:
            self.refresh_settings()
            self.settings_at = time.monotonic() + 5
        slug = self.scanner.next_slug(time.time())
        if slug is None:
            return
        gift = await self.inspect(slug)
        event = self.engine.observe(gift, "slug_rescan", time.time())
        if event:
            log("observation", slug=gift.slug, kind=event["kind"])

    async def catalog(self):
        result = await self.reader.call(
            functions.payments.GetStarGiftsRequest(self.store.get_state("catalog_hash", 0))
        )
        if isinstance(result, types.payments.StarGiftsNotModified):
            return
        old = self.store.get_state("catalog", {})
        current = {}
        queued = self.store.get_state("attribute_queue", [])
        for gift in result.gifts:
            item = {
                "title": getattr(gift, "title", None),
                "upgrade_variants": getattr(gift, "upgrade_variants", None),
            }
            gift_id = str(gift.id)
            current[gift_id] = item
            if item != old.get(gift_id):
                log(
                    "catalog_change",
                    gift_id=gift_id,
                    details=item,
                    individual_craft=False,
                    slug_namespace="unresolved",
                )
                if item["upgrade_variants"]:
                    queued.append(gift_id)
        # Merge: catalog disappearance is not evidence of destruction or crafting.
        self.store.set_state("catalog", old | current)
        self.store.set_state("attribute_queue", list(dict.fromkeys(queued)))
        self.store.set_state("catalog_hash", result.hash)

    async def attributes_one(self):
        queue = self.store.get_state("attribute_queue", [])
        if not queue:
            return
        result = await self.reader.call(
            functions.payments.GetStarGiftUpgradeAttributesRequest(int(queue[0]))
        )
        attrs = [
            {"name": a.name, "crafted": bool(a.crafted), "rarity": type(a.rarity).__name__}
            for a in result.attributes
            if isinstance(a, types.StarGiftAttributeModel)
        ]
        self.store.set_state("attributes:" + queue[0], attrs)
        self.store.set_state("attribute_queue", queue[1:])

    async def resolve_peer(self, name):
        if name == "me":
            return types.InputPeerSelf()
        if name in self.resolved_peers:
            return self.resolved_peers[name]
        result = await self.reader.call(functions.contacts.ResolveUsernameRequest(name))
        if isinstance(result.peer, types.PeerUser):
            entity = next(u for u in result.users if u.id == result.peer.user_id)
            peer = types.InputPeerUser(entity.id, entity.access_hash)
        elif isinstance(result.peer, types.PeerChannel):
            entity = next(c for c in result.chats if c.id == result.peer.channel_id)
            peer = types.InputPeerChannel(entity.id, entity.access_hash)
        else:
            raise ValueError("Unsupported public peer")
        self.resolved_peers[name] = peer
        return peer

    async def peer_page(self, name):
        # Each cycle fetches one page, retaining offsets; hosted profiles are not owners.
        peer = await self.resolve_peer(name)
        key = "peer_offset:" + name
        offset = self.store.get_state(key, "")
        result = await self.reader.call(
            functions.payments.GetSavedStarGiftsRequest(
                peer=peer, offset=offset, limit=100, exclude_unlimited=True, exclude_hosted=True
            )
        )
        for saved in result.gifts:
            if isinstance(saved.gift, types.StarGiftUnique):
                envelope = {
                    "gift": as_dict(saved.gift),
                    "users": [as_dict(u) for u in result.users],
                    "chats": [as_dict(c) for c in result.chats],
                }
                self.engine.observe(inspect_gift(envelope), "public_peer_page", time.time())
        following = getattr(result, "next_offset", None) or ""
        seen = self.store.get_state("peer_seen:" + name, []) if offset else []
        seen.append(offset)
        if following and (following in seen or len(seen) >= 10_000):
            log("pagination_error", reason="cycle_or_page_limit", complete=False)
            following = ""
        self.store.set_state(key, following)
        self.store.set_state("peer_seen:" + name, seen if following else [])

    async def guarded(self, operation, *, candidate=None):
        try:
            await operation()
        except FLOOD_WAIT_ERRORS as exc:
            log("flood_wait", seconds=exc.seconds, shared_cooldown=True)
        except errors.UnauthorizedError:
            raise
        except (errors.RPCError, TimeoutError, ConnectionError, OSError, ValueError) as exc:
            log("read_error", error=type(exc).__name__)
            if candidate:
                status = "pending" if candidate["attempts"] < 2 else "error"
                self.store.candidate_result(candidate["key"], status, type(exc).__name__)

    async def run(self, seconds):
        catalog_at, peer_at, attributes_at = 0.0, 0.0, 0.0
        peer_cursor = 0
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            # At most two priority jobs per turn: scanning cannot be starved indefinitely.
            for candidate in self.store.candidates()[:2]:
                await self.guarded(
                    lambda c=candidate: self.verify_candidate(c), candidate=candidate
                )
            if self.config.notify:
                for event in self.store.pending_events()[:2]:
                    await self.guarded(lambda e=event: self.deliver(e))
            if time.monotonic() >= catalog_at:
                await self.guarded(self.catalog)
                catalog_at = time.monotonic() + self.config.catalog_interval
            if self.config.peers and time.monotonic() >= peer_at:
                name = self.config.peers[peer_cursor % len(self.config.peers)]
                await self.guarded(lambda n=name: self.peer_page(n))
                peer_cursor += 1
                peer_at = time.monotonic() + self.config.peer_interval
            await self.guarded(self.scan_one)
            if time.monotonic() >= attributes_at:
                await self.guarded(self.attributes_one)
                attributes_at = time.monotonic() + self.config.attribute_interval
            await asyncio.sleep(0.1)
