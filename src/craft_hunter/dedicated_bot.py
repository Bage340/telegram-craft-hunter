"""Pinned project bot identity and secret-safe Bot API transport. No legacy config import."""

import asyncio
import http.client
import json
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field

from .bot_api import NoRedirect

PROJECT_BOT_USERNAME = "Craft_Hunter_bot"


def retry_after(payload):
    if isinstance(payload, dict) and isinstance(payload.get("parameters"), dict):
        value = payload["parameters"].get("retry_after")
        if type(value) is int and 0 < value <= 2**31 - 1:
            return value
    return 3600


@dataclass(frozen=True)
class BotIdentity:
    username: str
    token: str = field(repr=False)
    owner_id: int
    approved_chat_id: int | None = None

    def __post_init__(self):
        if self.username.casefold() != PROJECT_BOT_USERNAME.casefold():
            raise ValueError("Only the explicitly approved Craft Hunter bot is permitted")
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{4,31}", self.username):
            raise ValueError("Invalid dedicated bot username")
        if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]{20,}", self.token):
            raise ValueError("Invalid dedicated bot token format")
        if type(self.owner_id) is not int or self.owner_id <= 0:
            raise ValueError("Verified self user ID required")
        if self.approved_chat_id is not None and (
            type(self.approved_chat_id) is not int or self.approved_chat_id >= 0
        ):
            raise ValueError("Explicit approved group ID required")


def extract_creation_token(messages, username, *, since):
    if username.casefold() != PROJECT_BOT_USERNAME.casefold():
        raise ValueError("Only the approved project bot creation message may be inspected")
    target = re.compile(
        r"(?<![A-Za-z0-9_.:/-])(?:https?://)?t\.me/" + re.escape(username) + r"(?![A-Za-z0-9_])",
        re.I,
    )
    matches = []
    for message in messages:
        if message["at"] < since or not target.search(message["text"]):
            continue
        tokens = re.findall(
            r"(?<![A-Za-z0-9_-])[0-9]+:[A-Za-z0-9_-]{20,}(?![A-Za-z0-9_-])", message["text"]
        )
        if len(tokens) != 1:
            raise ValueError("Creation message token ambiguous")
        matches.append(tokens[0])
    if len(matches) != 1:
        raise ValueError(
            "Exactly one recent creation message for the approved username is required"
        )
    return matches[0]


def validate_destination(identity, method, parameters):
    if method in {
        "getChat",
        "getChatMember",
        "sendMessage",
        "editMessageText",
        "createForumTopic",
        "sendPhoto",
        "editMessageCaption",
    }:
        chat = parameters.get("chat_id")
        if type(chat) is not int or chat not in {identity.owner_id, identity.approved_chat_id}:
            raise ValueError("Destination is not explicitly pinned to this project")
        if method == "createForumTopic" and chat != identity.approved_chat_id:
            raise ValueError("Forum group must be explicitly approved")
    if method in {"sendPhoto", "editMessageCaption"} and (
        parameters.get("chat_id") != identity.approved_chat_id
        or type(parameters.get("message_thread_id")) is not int
        or parameters["message_thread_id"] <= 0
    ):
        raise ValueError("A verified flipping topic is required")
    if method == "getChatMember" and parameters.get("user_id") not in {
        identity.owner_id,
        int(identity.token.split(":")[0]),
    }:
        raise ValueError("Only owner and dedicated bot membership may be checked")


class BotTransportError(ValueError):
    pass


class DispatchGuardRejected(BotTransportError):
    """The guarded mutation was rejected before any HTTP dispatch."""


def _check_dispatch_guard(guard):
    if guard is None:
        return
    try:
        permitted = guard() is True
    except Exception:
        raise DispatchGuardRejected("dispatch_guard_rejected") from None
    if not permitted:
        raise DispatchGuardRejected("dispatch_guard_rejected")


def _photo_body(parameters):
    allowed = {"chat_id", "message_thread_id", "caption", "photo", "reply_markup"}
    if parameters.keys() - allowed:
        raise BotTransportError("unexpected_photo_parameter")
    photo = parameters.get("photo")
    if not isinstance(photo, bytes) or not 0 < len(photo) <= 5_000_000:
        raise BotTransportError("invalid_photo")
    if photo.startswith(b"\x89PNG\r\n\x1a\n"):
        extension, mime = "png", "image/png"
    elif photo.startswith(b"\xff\xd8\xff"):
        extension, mime = "jpg", "image/jpeg"
    else:
        raise BotTransportError("invalid_photo")
    boundary = "craft-hunter-" + secrets.token_hex(20)
    items = []
    for key, value in parameters.items():
        if key == "photo":
            header = (
                f'Content-Disposition: form-data; name="photo"; filename="gift.{extension}"\r\n'
                f"Content-Type: {mime}"
            )
            data = value
        else:
            header = f'Content-Disposition: form-data; name="{key}"'
            data = (json.dumps(value) if isinstance(value, dict) else str(value)).encode()
        items.extend((f"--{boundary}\r\n{header}\r\n\r\n".encode(), data, b"\r\n"))
    items.append(f"--{boundary}--\r\n".encode())
    return b"".join(items), {"Content-Type": f"multipart/form-data; boundary={boundary}"}


class DedicatedBotTransport:
    METHODS = {
        "getMe",
        "getChat",
        "getChatMember",
        "sendMessage",
        "editMessageText",
        "sendPhoto",
        "editMessageCaption",
        "createForumTopic",
        "getUpdates",
        "answerCallbackQuery",
    }

    def __init__(self, identity, store):
        self.identity, self.store = identity, store
        self.verified = False
        self.lock = asyncio.Lock()
        self.poll_lock = asyncio.Lock()
        self.verification_lock = asyncio.Lock()
        self.last_request_at = 0.0
        self.gate = "dedicated_bot_until:" + identity.token.split(":")[0]

    def _request(self, method, parameters):
        headers = {}
        if method == "sendPhoto":
            body, headers = _photo_body(parameters)
        else:
            body = urllib.parse.urlencode(
                {
                    k: json.dumps(v) if isinstance(v, (dict, list)) else v
                    for k, v in parameters.items()
                    if method != "editMessageCaption" or k != "message_thread_id"
                }
            ).encode()
        request = urllib.request.Request(
            "https://api.telegram.org/bot" + self.identity.token + "/" + method,
            data=body,
            headers=headers,
            method="POST",
        )
        opener = urllib.request.build_opener(NoRedirect())
        try:
            network_timeout = 15 + parameters.get("timeout", 0) if method == "getUpdates" else 15
            with opener.open(request, timeout=network_timeout) as response:
                raw = response.read(1_048_577)
                if len(raw) > 1_048_576:
                    raise BotTransportError("response_too_large")
                return json.loads(raw)
        except urllib.error.HTTPError as exc:
            delay = 3600
            if exc.code == 429:
                try:
                    delay = retry_after(json.loads(exc.read(65536)))
                except Exception:
                    delay = 3600
            result = {
                "ok": False,
                "error_code": exc.code,
                "parameters": {"retry_after": delay} if exc.code == 429 else {},
            }
            if exc.code == 400 and method == "editMessageText":
                try:
                    payload = json.loads(exc.read(65536))
                except (OSError, ValueError, http.client.HTTPException):
                    payload = None
                if (
                    isinstance(payload, dict)
                    and payload.get("ok") is False
                    and payload.get("error_code") == 400
                    and payload.get("description") == "Bad Request: message to edit not found"
                ):
                    result["category"] = "edit_target_missing"
            return result
        except (OSError, ValueError, http.client.HTTPException):
            raise BotTransportError("network_or_response_outcome_unknown") from None

    async def call(self, method, parameters):
        return await self._call(method, parameters)

    async def call_guarded(self, method, parameters, guard: Callable[[], bool]):
        if not callable(guard):
            raise DispatchGuardRejected("dispatch_guard_rejected")
        return await self._call(method, parameters, guard=guard)

    def _guarded_request(self, method, parameters, guard):
        _check_dispatch_guard(guard)
        return self._request(method, parameters)

    async def _call(self, method, parameters, *, guard=None):
        if method not in self.METHODS:
            raise BotTransportError("dedicated_identity_verification_required")
        validate_destination(self.identity, method, parameters)
        if method in {"sendPhoto", "editMessageCaption"}:
            topic = self.store.db.execute(
                "SELECT 1 FROM forum_topics WHERE chat_id=? AND thread_id=? "
                "AND purpose='flipping' AND status='ready'",
                (parameters["chat_id"], parameters["message_thread_id"]),
            ).fetchone()
            if not topic:
                raise BotTransportError("verified_flipping_topic_required")
            caption = parameters.get("caption")
            if not isinstance(caption, str) or len(caption.encode("utf-16-le")) > 2048:
                raise BotTransportError("invalid_photo_caption")
        if method == "getUpdates":
            hold = parameters.get("timeout", 0)
            if type(hold) is not int or not 0 <= hold <= 30:
                raise BotTransportError("invalid_update_hold")
        if method == "getUpdates":
            async with self.poll_lock:
                async with self.lock:
                    await self._reserve(method, guard)
                return await self._perform(method, parameters, guard)
        async with self.lock:
            await self._reserve(method, guard)
            return await self._perform(method, parameters, guard)

    async def _reserve(self, method, guard):
        if method != "getMe" and not self.verified:
            raise BotTransportError("dedicated_identity_verification_required")
        if time.time() < self.store.get_state(self.gate, 0):
            raise BotTransportError("shared_bot_cooldown")
        await asyncio.sleep(max(0, 1 - (time.monotonic() - self.last_request_at)))
        if time.time() < self.store.get_state(self.gate, 0):
            raise BotTransportError("shared_bot_cooldown")
        _check_dispatch_guard(guard)
        self.last_request_at = time.monotonic()

    async def _perform(self, method, parameters, guard):
        started = time.monotonic()
        outcome = "completed_or_unknown"
        try:
            result = await asyncio.to_thread(self._guarded_request, method, parameters, guard)
            if not isinstance(result, dict):
                raise BotTransportError("invalid_response")
            if result.get("error_code") == 429:
                self.store.set_state(self.gate, time.time() + retry_after(result) + 1)
            return result
        except DispatchGuardRejected:
            outcome = "not_dispatched"
            raise
        finally:
            self.store.record_request("bot." + method, outcome, time.monotonic() - started)

    async def verify_identity(self):
        async with self.verification_lock:
            return await self._verify_identity_locked()

    async def _verify_identity_locked(self):
        self.verified = False
        response = await self.call("getMe", {})
        actual = response.get("result", {})
        if not isinstance(actual, dict):
            raise BotTransportError("dedicated_bot_identity_mismatch")
        if (
            response.get("ok") is not True
            or actual.get("is_bot") is not True
            or actual.get("username", "").casefold() != self.identity.username.casefold()
            or actual.get("id") != int(self.identity.token.split(":")[0])
        ):
            raise BotTransportError("dedicated_bot_identity_mismatch")
        self.verified = True
        return actual["id"]
