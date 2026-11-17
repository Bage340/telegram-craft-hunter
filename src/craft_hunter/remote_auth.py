"""Ephemeral loopback-only onboarding behind an explicitly approved protected proxy."""

import asyncio
import hmac
import json
import re
import secrets
import time
from collections import deque
from pathlib import Path

from aiohttp import web
from telethon import TelegramClient, errors, functions, types

from .vault import ProtectedSession


class LoginError(ValueError):
    pass


def validate_app_credentials(api_id, api_hash):
    if isinstance(api_id, bool) or not isinstance(api_id, (str, int)):
        raise LoginError("invalid_credentials_format")
    api_id = str(api_id)
    if (
        not api_id.isascii()
        or not api_id.isdigit()
        or len(api_id) > 10
        or not 0 < int(api_id) < 2**31
        or not isinstance(api_hash, str)
        or not re.fullmatch(r"[a-fA-F0-9]{32}", api_hash)
    ):
        raise LoginError("invalid_credentials_format")
    return int(api_id), api_hash


class TelegramAuth:
    def __init__(self, api_id, api_hash, path):
        if Path(path).exists():
            raise LoginError("vault_already_exists")
        self.session = ProtectedSession(path, api_id, api_hash)
        self.client = TelegramClient(
            self.session,
            api_id,
            api_hash,
            request_retries=0,
            connection_retries=2,
            auto_reconnect=False,
            flood_sleep_threshold=0,
            raise_last_call_error=True,
            device_model="HOME-PC Craft Hunter",
        )
        self.phone, self.code_hash = None, None
        self.cleanup_uncertain = False

    async def send_code(self, phone):
        await self.client.connect()
        request = functions.auth.SendCodeRequest(
            phone, self.session.api_id, self.session.api_hash, types.CodeSettings()
        )
        previous_dc = self.session.dc_id
        try:
            result = await self.client(request)
        except (errors.PhoneMigrateError, errors.NetworkMigrateError) as redirect:
            # Explicit rejection before a code is sent, not an ambiguous network outcome.
            if self.session.dc_id != redirect.new_dc or previous_dc == redirect.new_dc:
                raise
            result = await self.client(request)  # One directed follow-up, never recursive.
        if not isinstance(result, types.auth.SentCode):
            raise LoginError("unsupported_or_paid_login")
        self.phone, self.code_hash = phone, result.phone_code_hash

    async def code(self, value):
        user = await self.client.sign_in(self.phone, value, phone_code_hash=self.code_hash)
        if user.bot:
            raise LoginError("user_account_required")

    async def password(self, value):
        user = await self.client.sign_in(password=value)
        if user.bot:
            raise LoginError("user_account_required")

    def persist(self):
        self.session.enable_persistence()
        self.phone = self.code_hash = None

    async def close(self):
        try:
            if self.client.is_connected() and not self.session._persist_enabled:
                try:
                    if await asyncio.wait_for(self.client.is_user_authorized(), 10):
                        # Only this new onboarding session, never other devices or existing vaults.
                        if not await asyncio.wait_for(self.client.log_out(), 10):
                            self.cleanup_uncertain = True
                except (errors.RPCError, OSError, TimeoutError):
                    self.cleanup_uncertain = True
            elif not self.session._persist_enabled:
                self.cleanup_uncertain = True
        finally:
            try:
                await self.client.disconnect()
            except (errors.RPCError, OSError, TimeoutError, ValueError):
                self.cleanup_uncertain = True


class AuthFlow:
    def __init__(
        self,
        vault,
        *,
        ttl=900,
        clock=time.monotonic,
        backend_factory=TelegramAuth,
        credentials_provider=None,
    ):
        if not 1 <= ttl <= 900:
            raise LoginError("invalid_ttl")
        self.vault, self.clock = Path(vault), clock
        self.deadline = clock() + ttl
        self.backend_factory, self.backend = backend_factory, None
        self.credentials_provider = credentials_provider
        self.stage, self.closed = "credentials", False
        self.done, self.lock = asyncio.Event(), asyncio.Lock()
        self.attempts = {"code": 0, "password": 0}

    def stop(self, *, success=False):
        self.closed = True
        self.stage = "complete" if success else "closed"
        self.done.set()

    def alive(self):
        if self.closed or self.clock() >= self.deadline:
            if not self.closed:
                self.stop()
            raise LoginError("closed_or_expired")

    def public_state(self):
        return {
            "stage": self.stage,
            "seconds_left": max(0, int(self.deadline - self.clock())),
            "local_credentials": self.credentials_provider is not None,
        }

    async def step(self, action, data):
        async with self.lock:
            self.alive()
            if action != self.stage:
                raise LoginError("wrong_stage")
            request_started = False
            try:
                if action == "credentials":
                    expected = (
                        {"phone"} if self.credentials_provider else {"api_id", "api_hash", "phone"}
                    )
                    if (
                        set(data) != expected
                        or not all(isinstance(v, str) for v in data.values())
                        or not re.fullmatch(r"\+[1-9][0-9]{6,14}", data["phone"])
                    ):
                        raise LoginError("invalid_credentials_format")
                    source = self.credentials_provider
                    credentials = source() if source else (data["api_id"], data["api_hash"])
                    api_id, api_hash = validate_app_credentials(*credentials)
                    self.backend = self.backend_factory(api_id, api_hash, self.vault)
                    request_started = True
                    await asyncio.wait_for(self.backend.send_code(data["phone"]), 30)
                    self.alive()
                    self.stage = "code"
                elif action in {"code", "password"}:
                    if (
                        set(data) != {action}
                        or not isinstance(data[action], str)
                        or not 1 <= len(data[action]) <= (64 if action == "code" else 512)
                    ):
                        raise LoginError("invalid_factor_format")
                    self.attempts[action] += 1
                    request_started = True
                    operation = self.backend.code if action == "code" else self.backend.password
                    await asyncio.wait_for(operation(data[action]), 30)
                    self.alive()
                    self.backend.persist()
                    self.stop(success=True)
                else:
                    raise LoginError("wrong_stage")
            except errors.SessionPasswordNeededError:
                self.alive()
                self.stage = "password"
            except (errors.PhoneCodeInvalidError, errors.PasswordHashInvalidError):
                if self.attempts[action] >= 3:
                    self.stop()
                raise LoginError("factor_not_accepted") from None
            except LoginError:
                if request_started:
                    self.stop()
                raise
            except ValueError:
                self.stop()
                raise LoginError("protected_state_not_saved") from None
            except (errors.RPCError, OSError, TimeoutError):
                self.stop()
                raise LoginError("telegram_request_failed_no_retry") from None
            return self.public_state()


class Portal:
    def __init__(self, auth, proxy_host, *, clock=time.monotonic):
        self.auth, self.proxy_host, self.clock = auth, proxy_host, clock
        self.origin = None
        self.cookie = self.csrf = None
        self.claimed_at = self.last_seen = None
        self.stable_since = self.last_heartbeat = None
        self.heartbeats = 0
        self._ready = False
        self.recent = deque()

    def set_origin(self, origin):
        if self.origin is not None or not re.fullmatch(
            r"https://[a-z0-9-]+\.trycloudflare\.com", origin
        ):
            raise LoginError("invalid_or_repeated_origin")
        self.origin = origin

    @property
    def ready(self):
        return self._ready

    def heartbeat(self):
        now = self.clock()
        if not self._ready:
            if self.last_heartbeat is None or now - self.last_heartbeat > 12:
                self.stable_since, self.heartbeats = now, 0
            self.heartbeats += 1
            if self.heartbeats >= 5 and now - self.stable_since >= 30:
                self._ready = True
        self.last_heartbeat = now

    def authorized(self, request):
        return self.cookie and hmac.compare_digest(
            request.cookies.get("__Host-hunter", ""), self.cookie
        )

    def headers(self, response, nonce=None):
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
                "X-Content-Type-Options": "nosniff",
                "X-Frame-Options": "DENY",
                "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
            }
        )
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'; "
            f"script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; connect-src 'self'"
        )
        return response


def create_app(portal):
    @web.middleware
    async def guard(request, handler):
        if (
            portal.origin is None
            or request.query_string
            or not hmac.compare_digest(request.headers.get("Host", ""), portal.proxy_host)
        ):
            return portal.headers(web.Response(status=404))
        try:
            portal.auth.alive()
        except LoginError:
            return portal.headers(web.Response(status=410))
        now = portal.clock()
        while portal.recent and now - portal.recent[0] > 60:
            portal.recent.popleft()
        if len(portal.recent) >= 120:
            portal.auth.stop()
            return portal.headers(web.Response(status=429))
        portal.recent.append(now)
        if request.path != "/" or portal.cookie is not None:
            if not portal.authorized(request):
                return portal.headers(web.Response(status=404))
        if request.method == "POST":
            if (
                request.headers.get("Origin") != portal.origin
                or not portal.csrf
                or not hmac.compare_digest(request.headers.get("X-CSRF-Token", ""), portal.csrf)
            ):
                return portal.headers(web.Response(status=403))
            if request.content_type != "application/json":
                return portal.headers(web.Response(status=415))
        portal.last_seen = now
        try:
            response = await handler(request)
        except web.HTTPException as exc:
            response = web.Response(status=exc.status)
        except Exception:
            # Do not print request bodies, exception strings, or traceback locals.
            portal.auth.stop()
            response = web.json_response({"error": "closed_internal_error"}, status=500)
        return (
            portal.headers(response)
            if "Content-Security-Policy" not in response.headers
            else response
        )

    app = web.Application(middlewares=[guard], client_max_size=8192)

    async def index(request):
        if portal.cookie is None:
            portal.cookie, portal.csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
            portal.claimed_at = portal.clock()
        nonce = secrets.token_urlsafe(24)
        html = Path(__file__).with_name("remote_auth.html").read_text(encoding="utf-8")
        html = html.replace("{{NONCE}}", nonce).replace("{{CSRF}}", portal.csrf)
        response = portal.headers(web.Response(text=html, content_type="text/html"), nonce)
        response.set_cookie(
            "__Host-hunter",
            portal.cookie,
            secure=True,
            httponly=True,
            samesite="Strict",
            path="/",
            max_age=max(1, int(portal.auth.deadline - portal.auth.clock())),
        )
        return response

    async def state(request):
        portal.heartbeat()
        return web.json_response(portal.auth.public_state() | {"connection_checked": portal.ready})

    async def action(request):
        if not portal.ready:
            return web.json_response({"error": "connection_check_required"}, status=409)
        try:
            payload = json.loads(await request.text())
            if not isinstance(payload, dict) or not isinstance(payload.get("action"), str):
                raise LoginError("invalid_request")
            kind = payload.pop("action")
            result = await portal.auth.step(kind, payload)
            return web.json_response(result)
        except (LoginError, ValueError):
            return web.json_response(
                {"error": "step_not_accepted", "stage": portal.auth.stage}, status=400
            )
        finally:
            if "payload" in locals() and isinstance(payload, dict):
                payload.clear()

    async def abort(request):
        portal.auth.stop()
        return web.json_response({"stage": "closed"})

    app.router.add_get("/", index)
    app.router.add_get("/state", state)
    app.router.add_post("/action", action)
    app.router.add_post("/abort", abort)
    return app
