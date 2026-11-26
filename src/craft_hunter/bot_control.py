"""Owner-only dedicated bot settings; durable claims never replay uncertain mutations."""

import asyncio
import json
import math
import re
import time
from typing import Protocol

from .dedicated_bot import BotIdentity
from .flipping_cards import callback_data, handle_callback
from .flipping_options import COMMANDS
from .flipping_owner_tools import COMMANDS as OWNER_COMMANDS
from .flipping_owner_tools import HELP as OWNER_HELP
from .flipping_owner_tools import OwnerCommand
from .forum import ForumSettings, ForumTransport
from .storage import Store


class ControlError(ValueError):
    """A local error category, without remote descriptions or credentials."""


class ControlTransport(ForumTransport, Protocol):
    async def verify_identity(self) -> int: ...


class ControlPanel:
    def __init__(
        self,
        store: Store,
        transport: ControlTransport,
        identity: BotIdentity,
        *,
        group_connector=None,
        purchase=None,
        flipping=None,
        owner_tools=None,
    ):
        self.store, self.transport, self.identity = store, transport, identity
        self.group_connector = group_connector
        self.purchase = purchase
        self.flipping = flipping
        self.owner_tools = owner_tools
        self._owner_recheck = None
        self.bot_id = int(identity.token.split(":")[0])
        self.offset_key = f"dedicated_control_offset:{self.bot_id}"
        self.store.db.executescript("""
            CREATE TABLE IF NOT EXISTS forum_settings(
                version INTEGER PRIMARY KEY, poll_interval_seconds REAL NOT NULL,
                changed_at REAL NOT NULL, CHECK(poll_interval_seconds >= 30));
            CREATE TABLE IF NOT EXISTS bot_control_updates(
                bot_id INTEGER NOT NULL, update_id INTEGER NOT NULL, status TEXT NOT NULL,
                PRIMARY KEY(bot_id,update_id));
        """)
        with self.store.db:
            self.store.db.execute(
                "INSERT OR IGNORE INTO forum_settings VALUES(1,30,?)", (time.time(),)
            )
            self._state("poll_interval_seconds", self.settings().poll_interval_seconds)

    def _state(self, key: str, value: object) -> None:
        self.store.db.execute(
            "INSERT INTO state VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, json.dumps(value)),
        )

    @staticmethod
    def _interval(seconds: float) -> None:
        if type(seconds) not in {int, float} or not math.isfinite(seconds) or seconds < 30:
            raise ControlError("poll_interval_must_be_at_least_30")

    def settings(self) -> ForumSettings:
        row = self.store.db.execute(
            "SELECT version,poll_interval_seconds FROM forum_settings ORDER BY version DESC LIMIT 1"
        ).fetchone()
        return ForumSettings(row["version"], row["poll_interval_seconds"])

    def set_poll_interval(self, seconds: float, *, expected_version: int) -> ForumSettings:
        self._interval(seconds)
        if type(expected_version) is not int or expected_version < 1:
            raise ControlError("settings_conflict")
        with self.store.db:
            changed = self.store.db.execute(
                "INSERT INTO forum_settings SELECT version+1,?,? FROM forum_settings "
                "WHERE version=? AND version=(SELECT max(version) FROM forum_settings)",
                (seconds, time.time(), expected_version),
            )
            if changed.rowcount != 1:
                raise ControlError("settings_conflict")
            self._state("poll_interval_seconds", seconds)
        return self.settings()

    def _authorized(self, message: object, user: object, *, purpose="control") -> bool:
        if not isinstance(message, dict) or not isinstance(user, dict):
            return False
        if type(user.get("id")) is not int or user["id"] != self.identity.owner_id:
            return False
        if any(
            key in message
            for key in (
                "forward_origin",
                "forward_from",
                "forward_from_chat",
                "forward_sender_name",
                "is_automatic_forward",
                "sender_chat",
            )
        ):
            return False
        chat = message.get("chat")
        if not isinstance(chat, dict) or type(chat.get("id")) is not int:
            return False
        if chat["id"] == self.identity.owner_id:
            return chat.get("type") == "private" and not message.get("message_thread_id")
        if chat["id"] != self.identity.approved_chat_id or chat.get("type") != "supergroup":
            return False
        exists = self.store.db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='forum_topics'"
        ).fetchone()
        if not exists or type(message.get("message_thread_id")) is not int:
            return False
        return (
            self.store.db.execute(
                "SELECT 1 FROM forum_topics WHERE chat_id=? AND thread_id=? "
                "AND purpose=? AND status='ready'",
                (chat["id"], message["message_thread_id"], purpose),
            ).fetchone()
            is not None
        )

    def _request(
        self, update: dict
    ) -> tuple[dict, dict | None, tuple | OwnerCommand | None] | None:
        callback = update.get("callback_query")
        if callback is not None:
            if not isinstance(callback, dict):
                return None
            message = callback.get("message")
            if not self._authorized(message, callback.get("from")):
                return None
            sender = message.get("from")
            if not isinstance(sender, dict) or sender.get("id") != self.bot_id:
                return None
            if type(message.get("message_id")) is not int or message["message_id"] <= 0:
                return None
            if not isinstance(callback.get("id"), str) or not callback["id"]:
                return None
            data = callback.get("data")
            if not isinstance(data, str):
                return None
            if self.flipping is not None:
                flip = re.fullmatch(
                    r"control:flip:([1-9][0-9]{0,9}):"
                    r"(portals|tonnel|mrkt|enabled|watchlist|stop|resume|t[123]|"
                    r"(?:profit|roi)=[0-9.]{1,8})",
                    data,
                )
                if flip:
                    return message, callback, (int(flip[1]), flip[2])
            match = re.fullmatch(
                r"control:(?:poll:([1-9][0-9]{0,9}):(30|60|120|300)|status:[1-9][0-9]*)",
                data,
            )
            if not match:
                return None
            change = (int(match[1]), int(match[2])) if match[1] else None
            return message, callback, change
        message = update.get("message")
        if not isinstance(message, dict) or not self._authorized(message, message.get("from")):
            return None
        text = message.get("text")
        if not isinstance(text, str):
            return None
        parts = text.strip().split(maxsplit=1)
        if not parts:
            return None
        command, _, username = parts[0].partition("@")
        if username and username.casefold() != self.identity.username.casefold():
            return None
        if self.owner_tools is not None and command in OWNER_COMMANDS:
            argument = parts[1].strip() if len(parts) == 2 else ""
            return message, None, OwnerCommand(command, argument)
        if self.flipping is not None and command.startswith("/") and command[1:] in COMMANDS:
            if len(parts) != 2 or len(parts[1]) > 500:
                return None
            action = COMMANDS[command[1:]] + "=" + parts[1].strip()
            return message, None, (self.flipping.settings()[0], action)
        if len(parts) != 1 or command not in {"/start", "/settings", "/status"}:
            return None
        return message, None, None

    def _group_request(self, update):
        if self.group_connector is None:
            return None
        m = update.get("message")
        if not isinstance(m, dict) or not isinstance(m.get("from"), dict):
            return None
        if type(m["from"].get("id")) is not int or m["from"]["id"] != self.identity.owner_id:
            return None
        if any(
            k in m
            for k in (
                "sender_chat",
                "forward_origin",
                "forward_from",
                "forward_from_chat",
                "forward_sender_name",
                "is_automatic_forward",
            )
        ):
            return None
        c = m.get("chat", {})
        if not isinstance(c, dict) or type(c.get("id")) is not int or c["id"] >= 0:
            return None
        text = m.get("text")
        if (
            c.get("type") not in {"group", "supergroup"}
            or not isinstance(text, str)
            or text.strip().casefold()
            not in {"/connect", "/connect@" + self.identity.username.casefold()}
        ):
            return None
        if self.identity.approved_chat_id not in (None, c["id"]):
            return None
        return c["id"]

    def _panel_key(self, message: dict) -> str:
        return (
            f"dedicated_control_panel:{self.bot_id}:{message['chat']['id']}:"
            f"{message.get('message_thread_id', 0)}"
        )

    async def _panel(self, message: dict, callback: dict | None) -> str:
        key = self._panel_key(message)
        previous = self.store.get_state(key, {})
        if not previous and message["chat"]["id"] == self.identity.owner_id:
            previous = self.store.get_state(f"dedicated_self_test:{self.bot_id}", {})
            if previous.get("chat_id") != self.identity.owner_id:
                previous = {}
        message_id = message["message_id"] if callback else previous.get("message_id")
        if not message_id and previous.get("status") == "uncertain":
            return "uncertain"
        settings = self.settings()
        periods = (30, 60, 120, 300) if self.flipping is not None else (30, 60, 120)
        buttons = [
            {"text": f"{seconds} с", "callback_data": f"control:poll:{settings.version}:{seconds}"}
            for seconds in periods
        ]
        status_text, extra_rows = (
            self.flipping.panel()
            if self.flipping is not None
            else ("Мониторинг крафтов и флиппинга: только наблюдение.", [])
        )
        parameters = {
            "chat_id": message["chat"]["id"],
            "text": (
                "⚙️ Craft Hunter\n"
                "Интервал сканирования: "
                f"{settings.poll_interval_seconds:g} с (минимум 30).\n"
                f"Настройки v{settings.version}. Изменения доступны только владельцу.\n"
                + status_text
                + ("\n\n" + OWNER_HELP if self.owner_tools is not None else "")
            ),
            "reply_markup": {
                "inline_keyboard": [
                    buttons,
                    [{"text": "Статус", "callback_data": f"control:status:{settings.version}"}],
                    *extra_rows,
                ]
            },
        }
        if message.get("message_thread_id"):
            parameters["message_thread_id"] = message["message_thread_id"]
        if message_id:
            parameters["message_id"] = message_id
        self.store.set_state(key, {"status": "uncertain", "message_id": message_id})
        response = await self.transport.call(
            "editMessageText" if message_id else "sendMessage", parameters
        )
        if (
            message_id
            and callback is None
            and isinstance(response, dict)
            and response.get("ok") is False
            and response.get("error_code") == 400
            and response.get("category") == "edit_target_missing"
        ):
            parameters.pop("message_id")
            self.store.set_state(key, {"status": "uncertain", "message_id": None})
            response = await self.transport.call("sendMessage", parameters)
        delivered = self._delivery_message_id(response, parameters)
        if delivered is None:
            return "uncertain"
        self.store.set_state(key, {"status": "sent", "message_id": delivered})
        return "sent"

    @staticmethod
    def _delivery_message_id(response, parameters):
        result = response.get("result") if isinstance(response, dict) else None
        if (
            not isinstance(result, dict)
            or response.get("ok") is not True
            or type(result.get("message_id")) is not int
            or result["message_id"] <= 0
            or not isinstance(result.get("chat"), dict)
            or result["chat"].get("id") != parameters["chat_id"]
            or result.get("message_thread_id") != parameters.get("message_thread_id")
            or ("message_id" in parameters and result["message_id"] != parameters["message_id"])
        ):
            return None
        return result["message_id"]

    def _complete_update(self, update_id, status):
        with self.store.db:
            self.store.db.execute(
                "UPDATE bot_control_updates SET status=? WHERE bot_id=? AND update_id=?",
                (status, self.bot_id, update_id),
            )
        return status

    async def _owner_reply(self, message, request, update_id, *, busy=False):
        status = "uncertain"
        try:
            if (
                self._authorized(message, message.get("from"))
                and await self.transport.verify_identity() == self.bot_id
            ):
                text = (
                    "Ручная проверка Portals уже выполняется."
                    if busy
                    else await self.owner_tools.execute(request)
                )
                if self._authorized(message, message.get("from")):
                    parameters = {
                        "chat_id": message["chat"]["id"],
                        "text": text,
                        "link_preview_options": {"is_disabled": True},
                    }
                    if message.get("message_thread_id"):
                        parameters["message_thread_id"] = message["message_thread_id"]
                    response = await self.transport.call("sendMessage", parameters)
                    if self._delivery_message_id(response, parameters) is not None:
                        status = "sent"
        except Exception:
            status = "uncertain"
        return self._complete_update(update_id, status)

    async def close(self):
        if self._owner_recheck is not None:
            self._owner_recheck.cancel()
            await asyncio.gather(self._owner_recheck, return_exceptions=True)
            self._owner_recheck = None

    async def process_update(self, update: dict, *, defer_recheck=False) -> str:
        if not isinstance(update, dict) or type(update.get("update_id")) is not int:
            return "ignored"
        paper = callback_data(update) if self.purchase is not None else None
        if paper:
            try:
                return await handle_callback(self, self.purchase, update, paper)
            except (ValueError, OSError):
                return "paper_ui_uncertain"
        group = self._group_request(update)
        request = self._request(update)
        if request is None and group is None:
            return "ignored"
        with self.store.db:
            claimed = self.store.db.execute(
                "INSERT OR IGNORE INTO bot_control_updates VALUES(?,?,'uncertain')",
                (self.bot_id, update["update_id"]),
            )
        if claimed.rowcount != 1:
            return "duplicate"
        if group is not None:
            try:
                await self.transport.verify_identity()
                await self.group_connector(group)
                status = "connected"
            except Exception as exc:
                status = "connection_unavailable"
                self.store.set_state("group_connection_error", {"error_type": type(exc).__name__})
                try:
                    await self.transport.call(
                        "sendMessage",
                        {
                            "chat_id": self.identity.owner_id,
                            "text": "Craft Hunter: группу подключить не удалось. Проверьте: группа "
                            "приватная, темы включены, вы администратор, у бота есть право "
                            "управлять темами. После исправления отправьте "
                            "/connect@Craft_Hunter_bot заново.",
                        },
                    )
                except Exception:
                    self.store.set_state("group_failure_notice", "uncertain")
            return self._complete_update(update["update_id"], status)
        message, callback, change = request
        if isinstance(change, OwnerCommand):
            update_id = update["update_id"]
            busy = self._owner_recheck is not None and not self._owner_recheck.done()
            if change.recheck and defer_recheck and not busy:
                self._owner_recheck = asyncio.create_task(
                    self._owner_reply(message, change, update_id)
                )
                return "started"
            return await self._owner_reply(message, change, update_id, busy=change.recheck and busy)
        status = "uncertain"
        try:
            await self.transport.verify_identity()
            if change:
                try:
                    if isinstance(change[1], str):
                        if not self.flipping.update(*change):
                            raise ControlError("settings_conflict")
                    else:
                        self.set_poll_interval(change[1], expected_version=change[0])
                except ControlError:
                    status = "stale"
            if status != "stale":
                status = await self._panel(message, callback)
            if callback:
                await self.transport.call(
                    "answerCallbackQuery",
                    {
                        "callback_query_id": callback["id"],
                        "text": "Настройки устарели. Откройте /settings."
                        if status == "stale"
                        else "Сохранено"
                        if change and status == "sent"
                        else "Статус обновлён",
                    },
                )
        except Exception:
            status = "uncertain"
        return self._complete_update(update["update_id"], status)

    async def run(self, seconds: float, poll: float = 30, *, long_poll=False) -> dict:
        self._interval(poll)
        if type(seconds) not in {int, float} or not math.isfinite(seconds) or seconds <= 0:
            raise ControlError("bounded_positive_duration_required")
        try:
            await self.transport.verify_identity()
        except Exception:
            raise ControlError("identity_verification_unavailable") from None
        deadline, counts = time.monotonic() + seconds, {}
        while time.monotonic() < deadline:
            offset = self.store.get_state(self.offset_key, 0)
            read_started = time.monotonic()
            hold = min(30, max(1, int(deadline - read_started))) if long_poll else 0
            try:
                response = await self.transport.call(
                    "getUpdates",
                    {
                        "offset": offset,
                        "timeout": hold,
                        "allowed_updates": ["message", "callback_query"],
                    },
                )
            except Exception:
                raise ControlError("updates_unavailable") from None
            if (
                not isinstance(response, dict)
                or response.get("ok") is not True
                or not isinstance(response.get("result"), list)
            ):
                raise ControlError("updates_unavailable")
            self.store.set_state(
                "control_listener_health", {"status": "listening", "at": time.time()}
            )
            updates = [
                u
                for u in response["result"]
                if isinstance(u, dict)
                and type(u.get("update_id")) is int
                and u["update_id"] >= offset
            ]
            for update in sorted(updates, key=lambda item: item["update_id"]):
                status = await self.process_update(update, defer_recheck=True)
                counts[status] = counts.get(status, 0) + 1
                self.store.set_state(self.offset_key, update["update_id"] + 1)
            remaining = deadline - time.monotonic()
            if remaining > 0:
                if long_poll:
                    # Updates wake the held request immediately; the gift polling period
                    # is independent. Empty fast replies must not create a busy loop.
                    pause = 0 if updates else max(0, hold - (time.monotonic() - read_started))
                else:
                    pause = max(poll, self.settings().poll_interval_seconds)
                await asyncio.sleep(min(remaining, pause))
        return counts
