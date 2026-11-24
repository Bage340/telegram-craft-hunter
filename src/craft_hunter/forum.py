"""Durable forum routing with an injected Bot API transport; no credential access."""

import hashlib
import json
import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, Protocol

from .contact_check import _fresh
from .dedicated_bot import DispatchGuardRejected
from .models import Gift
from .owner_policy import contact_is_current
from .storage import Store
from .valuation import (
    GiftTraits,
    MarketEvidence,
    ValuationPolicy,
    ValuationResult,
    score_opportunity,
)

Purpose = Literal["craft", "flipping", "control"]
TOPICS: dict[Purpose, str] = {
    "craft": "🔎 Крафт-охота",
    "flipping": "⚡ Флиппинг",
    "control": "⚙️ Управление",
}


class ForumTransport(Protocol):
    async def call(self, method: str, parameters: dict) -> dict:
        """Return a Bot API envelope without retrying mutation requests."""
        ...

    async def call_guarded(self, method: str, parameters: dict, guard: Callable[[], bool]) -> dict:
        """Check guard after all waits and again immediately before HTTP dispatch."""
        ...


class ForumError(ValueError):
    """Sanitized local category, never a remote description or request URL."""


@dataclass(frozen=True)
class CraftEligibility:
    """Evidence from the caller's independent craft/owner/listing verification."""

    crafted: bool
    fresh: bool
    owner_status: str
    listing_status: str
    current_gift: Gift | None = None
    event: dict | None = None

    @property
    def eligible(self) -> bool:
        gift, now = self.current_gift, time.time()
        if not (
            self.crafted is True
            and self.fresh is True
            and self.owner_status
            in {
                "owner_peer_verified",
                "public_username_verified",
                "username_verified",
            }
            and self.listing_status == "unlisted"
            and isinstance(gift, Gift)
            and gift.crafted
            and not gift.burned
            and gift.owner.get("status") == self.owner_status
            and gift.listing_status == "unlisted"
        ):
            return False
        contact = gift.contact_evidence
        if not isinstance(contact, dict) or not contact_is_current(
            contact,
            gift.owner,
            observer_id=contact.get("observer_id"),
            observer_premium=contact.get("observer_premium"),
            now=now,
        ):
            return False
        if not self._fresh_craft(now) or not self._bound(gift.listing_evidence, gift, now):
            return False
        listing = gift.listing_evidence
        if listing.get("status") != "unlisted" or listing.get("scope") != "current_gift":
            return False
        return self._profitable(gift, now)

    def _fresh_craft(self, now):
        event = self.event
        if not isinstance(event, dict) or not _fresh(event.get("verified_at"), now):
            return False
        gift = self.current_gift
        if event.get("slug") != gift.slug:
            return False
        try:
            payload = json.loads(event.get("payload", ""))
        except (TypeError, ValueError):
            return False
        if (
            not isinstance(payload, dict)
            or payload.get("id") != gift.id
            or payload.get("fingerprint") != gift.fingerprint
        ):
            return False
        if event.get("kind") == "confirmed_service_event":
            return _recent(event.get("service_time"), now, 120)
        if event.get("kind") != "confirmed_transition":
            return False
        start, end = event.get("window_start"), event.get("window_end")
        return (
            _recent(start, now, 120)
            and _recent(end, now, 120)
            and start <= end <= event["verified_at"]
        )

    @staticmethod
    def _bound(evidence, gift, now):
        return (
            isinstance(evidence, dict)
            and evidence.get("gift_id") == gift.id
            and evidence.get("fingerprint") == gift.fingerprint
            and evidence.get("owner_id") == gift.owner.get("id")
            and isinstance(evidence.get("source"), str)
            and bool(evidence["source"].strip())
            and _fresh(evidence.get("observed_at"), now)
        )

    def _profitable(self, gift, now):
        evidence = gift.valuation_evidence
        if not self._bound(evidence, gift, now):
            return False
        traits, market, policy, result = (
            evidence.get(k) for k in ("traits", "market", "policy", "result")
        )
        if not (
            type(traits) is GiftTraits
            and type(market) is MarketEvidence
            and type(policy) is ValuationPolicy
            and type(result) is ValuationResult
        ):
            return False
        attributes = {a["type"]: a for a in gift.attributes}
        model = attributes.get("StarGiftAttributeModel", {})
        backdrop = attributes.get("StarGiftAttributeBackdrop", {})
        if (
            (traits.collection_id, traits.model_id, traits.backdrop_id, traits.number)
            != (gift.gift_id, str(model.get("id")), str(backdrop.get("id")), gift.num)
            or traits.crafted is not True
            or traits.craft_rarity != str(model.get("rarity", "")).upper()
        ):
            return False
        checked = score_opportunity(traits, market, policy, now=now)
        return (
            checked == result
            and result.status == "ACCEPT"
            and result.tier in {"T1", "T2", "T3"}
            and result.net_profit is not None
            and result.net_profit > 0
        )


def _recent(at, now, max_age):
    return type(at) in (int, float) and math.isfinite(at) and 0 <= now - at <= max_age


@dataclass(frozen=True)
class DeliveryResult:
    status: str
    message_id: int | None = None
    error: str | None = None


@dataclass(frozen=True)
class ForumSettings:
    version: int
    poll_interval_seconds: float


class ForumRouter:
    def __init__(
        self,
        store: Store,
        transport: ForumTransport,
        *,
        approved_chat_id: int | None,
        owner_user_id: int,
        bot_user_id: int,
    ):
        if type(approved_chat_id) is not int or approved_chat_id >= 0:
            raise ForumError("approved_chat_id_required")
        if any(type(value) is not int or value <= 0 for value in (owner_user_id, bot_user_id)):
            raise ForumError("verified_user_ids_required")
        self.store, self.transport = store, transport
        self.chat_id = approved_chat_id
        self.owner_user_id, self.bot_user_id = owner_user_id, bot_user_id
        self._migrate()

    def _migrate(self) -> None:
        self.store.db.executescript("""
            CREATE TABLE IF NOT EXISTS forum_topics(
                chat_id INTEGER NOT NULL, thread_id INTEGER, purpose TEXT NOT NULL,
                created_at REAL NOT NULL, status TEXT NOT NULL, error TEXT,
                PRIMARY KEY(chat_id,purpose), UNIQUE(chat_id,thread_id),
                CHECK(purpose IN ('craft','flipping','control')),
                CHECK(status IN ('ready','uncertain','failed')),
                CHECK(thread_id IS NULL OR thread_id > 0));
            CREATE TABLE IF NOT EXISTS forum_notifications(
                chat_id INTEGER NOT NULL, dedupe_key TEXT NOT NULL, purpose TEXT NOT NULL,
                thread_id INTEGER NOT NULL, content_hash TEXT NOT NULL,
                status TEXT NOT NULL, message_id INTEGER, error TEXT, created_at REAL NOT NULL,
                PRIMARY KEY(chat_id,dedupe_key),
                CHECK(status IN ('sent','uncertain','failed')));
            CREATE TABLE IF NOT EXISTS forum_settings(
                version INTEGER PRIMARY KEY, poll_interval_seconds REAL NOT NULL,
                changed_at REAL NOT NULL, CHECK(poll_interval_seconds >= 30));
        """)
        with self.store.db:
            self.store.db.execute(
                "INSERT OR IGNORE INTO forum_settings VALUES(1,30,?)",
                (time.time(),),
            )

    async def _read(self, method: str, parameters: dict) -> dict:
        try:
            response = await self.transport.call(method, parameters)
        except Exception:
            raise ForumError("destination_check_unavailable") from None
        if not isinstance(response, dict) or response.get("ok") is not True:
            raise ForumError("destination_check_rejected")
        result = response.get("result")
        if not isinstance(result, dict):
            raise ForumError("destination_check_invalid")
        return result

    async def verify_destination(self) -> None:
        chat = await self._read("getChat", {"chat_id": self.chat_id})
        if (
            chat.get("id") != self.chat_id
            or chat.get("type") != "supergroup"
            or chat.get("is_forum") is not True
            or chat.get("username")
            or chat.get("active_usernames")
        ):
            raise ForumError("private_forum_required")
        owner = await self._read(
            "getChatMember",
            {"chat_id": self.chat_id, "user_id": self.owner_user_id},
        )
        if (
            owner.get("status") not in {"creator", "administrator"}
            or not isinstance(owner.get("user"), dict)
            or owner["user"].get("id") != self.owner_user_id
        ):
            raise ForumError("owner_admin_required")
        bot = await self._read(
            "getChatMember",
            {"chat_id": self.chat_id, "user_id": self.bot_user_id},
        )
        # Supergroup administrators can send by role; can_send_messages is normally
        # present only on restricted members, but an explicit denial fails closed.
        if (
            bot.get("status") != "administrator"
            or bot.get("can_manage_topics") is not True
            or bot.get("can_send_messages") is False
            or not isinstance(bot.get("user"), dict)
            or bot["user"].get("id") != self.bot_user_id
        ):
            raise ForumError("bot_topic_and_send_permissions_required")

    def _topic(self, purpose: Purpose):
        if purpose not in TOPICS:
            raise ForumError("unknown_purpose")
        return self.store.db.execute(
            "SELECT * FROM forum_topics WHERE chat_id=? AND purpose=?",
            (self.chat_id, purpose),
        ).fetchone()

    @staticmethod
    def _result(response: object) -> tuple[dict | None, str]:
        if not isinstance(response, dict):
            return None, "uncertain"
        if response.get("ok") is True and isinstance(response.get("result"), dict):
            return response["result"], "uncertain"
        code = response.get("error_code")
        status = "failed" if type(code) is int and 400 <= code < 500 else "uncertain"
        return None, status

    async def ensure_topics(self) -> dict[Purpose, int]:
        await self.verify_destination()
        routes = {}
        for purpose, name in TOPICS.items():
            row = self._topic(purpose)
            if row is None:
                with self.store.db:
                    claim = self.store.db.execute(
                        "INSERT OR IGNORE INTO forum_topics"
                        "(chat_id,purpose,created_at,status,error) VALUES(?,?,?,'uncertain',?)",
                        (self.chat_id, purpose, time.time(), "create_not_acknowledged"),
                    )
                if claim.rowcount == 1:
                    await self._create_topic(purpose, name)
                row = self._topic(purpose)
            if row["status"] != "ready":
                raise ForumError(f"topic_{row['status']}_manual_reconciliation_required")
            routes[purpose] = row["thread_id"]
        return routes

    async def _create_topic(self, purpose: Purpose, name: str) -> None:
        try:
            response = await self.transport.call(
                "createForumTopic",
                {"chat_id": self.chat_id, "name": name},
            )
            result, status = self._result(response)
            thread_id = result.get("message_thread_id") if result else None
            if type(thread_id) is int and thread_id > 0:
                with self.store.db:
                    self.store.db.execute(
                        "UPDATE forum_topics SET thread_id=?,status='ready',error=NULL "
                        "WHERE chat_id=? AND purpose=?",
                        (thread_id, self.chat_id, purpose),
                    )
                return
        except Exception:
            status = "uncertain"
        with self.store.db:
            self.store.db.execute(
                "UPDATE forum_topics SET status=?,error='create_not_acknowledged' "
                "WHERE chat_id=? AND purpose=?",
                (status, self.chat_id, purpose),
            )

    async def send(
        self,
        purpose: Purpose,
        text: str,
        dedupe_key: str,
        *,
        craft: CraftEligibility | None = None,
    ) -> DeliveryResult:
        if purpose == "craft" and not self._craft_allowed(craft):
            raise ForumError("craft_ineligible")
        return await self._send(purpose, text, dedupe_key, craft=craft)

    def flipping_thread(self):
        row = self._topic("flipping")
        if row is None or row["status"] != "ready":
            raise ForumError("verified_topic_required")
        return row["thread_id"]

    async def send_photo(self, caption, photo, markup, dedupe_key, *, guard=None):
        if (
            not isinstance(caption, str)
            or not caption.strip()
            or len(caption.encode("utf-16-le")) > 2048
            or not isinstance(photo, bytes)
            or not photo
        ):
            raise ForumError("invalid_photo_card")
        return await self._send(
            "flipping", caption, dedupe_key, photo=photo, markup=markup, dispatch_guard=guard
        )

    def _craft_allowed(self, craft):
        return (
            isinstance(craft, CraftEligibility)
            and craft.eligible
            and craft.current_gift.contact_evidence["observer_id"] == self.owner_user_id
        )

    async def send_test(self, purpose: Purpose, dedupe_key: str) -> DeliveryResult:
        """Explicit setup diagnostic; cannot carry a gift signal or owner contact."""
        return await self._send(
            purpose, "Craft Hunter: проверка доставки в тему.", dedupe_key, diagnostic=True
        )

    def _existing_delivery(self, dedupe_key: str, purpose: Purpose, content_hash: str):
        row = self.store.db.execute(
            "SELECT * FROM forum_notifications WHERE chat_id=? AND dedupe_key=?",
            (self.chat_id, dedupe_key),
        ).fetchone()
        if row:
            if row["purpose"] != purpose or row["content_hash"] != content_hash:
                raise ForumError("dedupe_conflict")
            return DeliveryResult(row["status"], row["message_id"], row["error"])
        return None

    async def _send(
        self,
        purpose: Purpose,
        text: str,
        dedupe_key: str,
        *,
        craft: CraftEligibility | None = None,
        diagnostic=False,
        photo=None,
        markup=None,
        dispatch_guard=None,
    ) -> DeliveryResult:
        row = self._topic(purpose)
        if row is None or row["status"] != "ready":
            raise ForumError("verified_topic_required")
        if not isinstance(text, str) or not text.strip() or len(text) > 4096:
            raise ForumError("invalid_message")
        if not isinstance(dedupe_key, str) or not dedupe_key.strip() or len(dedupe_key) > 200:
            raise ForumError("invalid_dedupe_key")
        hash_input = text.encode()
        if photo is not None:
            hash_input += photo + repr(markup).encode()
        content_hash = hashlib.sha256(hash_input).hexdigest()
        existing = self._existing_delivery(dedupe_key, purpose, content_hash)
        if existing:
            return existing
        await self.verify_destination()
        if dispatch_guard is not None and not dispatch_guard():
            return DeliveryResult("paused", error="flipping_paused_before_dispatch")
        if purpose == "craft" and not diagnostic and not self._craft_allowed(craft):
            raise ForumError("craft_ineligible")
        with self.store.db:
            claim = self.store.db.execute(
                "INSERT OR IGNORE INTO forum_notifications VALUES(?,?,?,?,?,'uncertain',NULL,?,?)",
                (
                    self.chat_id,
                    dedupe_key,
                    purpose,
                    row["thread_id"],
                    content_hash,
                    "send_not_acknowledged",
                    time.time(),
                ),
            )
        if claim.rowcount != 1:
            return self._existing_delivery(dedupe_key, purpose, content_hash)
        guard = (
            (lambda: self._craft_allowed(craft))
            if purpose == "craft" and not diagnostic
            else dispatch_guard
        )
        delivery = await self._send_claimed(
            row["thread_id"], text, guard=guard, photo=photo, markup=markup
        )
        with self.store.db:
            if delivery.error == "flipping_paused_before_dispatch":
                self.store.db.execute(
                    "DELETE FROM forum_notifications WHERE chat_id=? AND dedupe_key=?",
                    (self.chat_id, dedupe_key),
                )
            else:
                self.store.db.execute(
                    "UPDATE forum_notifications SET status=?,message_id=?,error=? "
                    "WHERE chat_id=? AND dedupe_key=?",
                    (
                        delivery.status,
                        delivery.message_id,
                        delivery.error,
                        self.chat_id,
                        dedupe_key,
                    ),
                )
        return delivery

    async def _send_claimed(
        self,
        thread_id: int,
        text: str,
        *,
        guard=None,
        photo=None,
        markup=None,
    ) -> DeliveryResult:
        try:
            parameters = {
                "chat_id": self.chat_id,
                "message_thread_id": thread_id,
                "text": text,
                "link_preview_options": {"is_disabled": True},
            }
            if photo is not None:
                parameters.pop("text")
                parameters.pop("link_preview_options")
                parameters.update(caption=text, photo=photo, reply_markup=markup)
            method = "sendPhoto" if photo is not None else "sendMessage"
            if guard is None:
                response = await self.transport.call(method, parameters)
            else:
                dispatch = getattr(self.transport, "call_guarded", None)
                if not callable(dispatch):
                    return DeliveryResult("failed", error="guarded_dispatch_required")
                response = await dispatch(method, parameters, guard)
            result, status = self._result(response)
            if result and (
                type(result.get("message_id")) is int
                and result["message_id"] > 0
                and isinstance(result.get("chat"), dict)
                and result["chat"].get("id") == self.chat_id
                and result.get("message_thread_id") == thread_id
                and (photo is None or bool(result.get("photo")))
            ):
                return DeliveryResult("sent", result["message_id"])
        except DispatchGuardRejected:
            if photo is not None:
                return DeliveryResult("paused", error="flipping_paused_before_dispatch")
            return DeliveryResult("failed", error="craft_ineligible_before_dispatch")
        except Exception:
            status = "uncertain"
        return DeliveryResult(status, error="send_not_acknowledged")

    def settings(self) -> ForumSettings:
        row = self.store.db.execute(
            "SELECT version,poll_interval_seconds FROM forum_settings ORDER BY version DESC LIMIT 1"
        ).fetchone()
        return ForumSettings(row["version"], row["poll_interval_seconds"])

    def set_poll_interval(self, seconds: float, *, expected_version: int) -> ForumSettings:
        if type(seconds) not in {int, float} or not math.isfinite(seconds) or seconds < 30:
            raise ForumError("poll_interval_must_be_at_least_30")
        with self.store.db:
            inserted = self.store.db.execute(
                "INSERT INTO forum_settings(version,poll_interval_seconds,changed_at) "
                "SELECT version+1,?,? FROM forum_settings WHERE version=? "
                "AND version=(SELECT max(version) FROM forum_settings)",
                (seconds, time.time(), expected_version),
            )
            if inserted.rowcount != 1:
                raise ForumError("settings_conflict")
        return self.settings()
