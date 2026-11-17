"""Diagnose the official MRKT WebView, without quotes or token extraction.

Run from1_working with its existing protected session and optional Playwright.
The returned signed launch URL remains in memory and goes only to the browser.
No storage-state, raw page text, credentials, request headers or API bodies persist.
An HTTP200 shell is not accepted market data.
"""

import asyncio
import json
import logging
import re
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from dotenv import dotenv_values
from telethon import errors, functions, types

from craft_hunter.browser_market import _proxy
from craft_hunter.config import Config
from craft_hunter.instance import InstanceLock
from craft_hunter.main import client_for
from craft_hunter.storage import Store
from craft_hunter.transport import Reader

logging.getLogger("telethon").setLevel(logging.CRITICAL)


def validate_launch_url(url):
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or parsed.netloc != "cdn.tgmrkt.io"
        or parsed.path != "/index.html"
        or parsed.username
        or parsed.password
    ):
        raise ValueError("unexpected_app_origin")
    return parsed


def summarize_ui(status, blocked_statuses, body):
    blocked = status in (401, 403, 429) or any(s in (401, 403, 429) for s in blocked_statuses)
    return {
        "status": "access_blocked"
        if blocked
        else "empty_ui"
        if not body.strip()
        else "visible_ui_unverified",
        "visible_characters": len(body),
        "visible_markers": {
            k: k in body.casefold()
            for k in (
                "captcha",
                "access denied",
                "open in telegram",
                "collection",
                "model",
                "backdrop",
                "history",
                "коллекц",
                "история",
                "ton",
                "stars",
            )
        },
        "price_extraction_implemented": False,
    }


async def main():
    from playwright.async_api import async_playwright

    config = Config.from_env(dotenv_values("data/secure-local/local.env"))
    result = {
        "source": "official_own_account_webview",
        "auth_tokens_extracted": False,
        "storage_state_saved": False,
        "financial_clicks": 0,
    }
    with (
        InstanceLock(config.vault + ".lock"),
        InstanceLock(config.database + ".lock"),
        Store(config.database) as store,
    ):
        client = client_for(config)
        reader = Reader(client, store, interval=2, budget=2)
        try:
            await asyncio.wait_for(client.connect(), 20)
            resolved = await reader.call(functions.contacts.ResolveUsernameRequest("mrkt"))
            bot = next(
                (
                    u
                    for u in resolved.users
                    if isinstance(u, types.User)
                    and u.id == resolved.peer.user_id
                    and u.bot
                    and not u.deleted
                ),
                None,
            )
            if not bot:
                raise ValueError("official_bot_unavailable")
            await asyncio.sleep(2)
            response = await asyncio.wait_for(
                client(
                    functions.messages.RequestAppWebViewRequest(
                        peer=types.InputPeerUser(bot.id, bot.access_hash),
                        app=types.InputBotAppShortName(
                            types.InputUser(bot.id, bot.access_hash), "app"
                        ),
                        platform="tdesktop",
                        theme_params=types.DataJSON(
                            json.dumps(
                                {
                                    "bg_color": "#ffffff",
                                    "text_color": "#000000",
                                    "hint_color": "#707579",
                                    "link_color": "#3390ec",
                                    "button_color": "#3390ec",
                                    "button_text_color": "#ffffff",
                                    "secondary_bg_color": "#f4f4f5",
                                }
                            )
                        ),
                        write_allowed=False,
                    )
                ),
                20,
            )
            parsed = validate_launch_url(response.url)
            result["launch_parameter_presence"] = {
                k: k in parse_qs(parsed.fragment) or k in parse_qs(parsed.query)
                for k in (
                    "tgWebAppData",
                    "tgWebAppVersion",
                    "tgWebAppPlatform",
                    "tgWebAppThemeParams",
                )
            }
            result["launch_platform"] = "tdesktop"
            values = parse_qs(parsed.fragment) or parse_qs(parsed.query)
            version = values.get("tgWebAppVersion", [""])[0]
            result["server_launch_metadata"] = {
                "platform_matches": values.get("tgWebAppPlatform") == ["tdesktop"],
                "version": version
                if re.fullmatch(r"[0-9]{1,2}\.[0-9]{1,2}", version)
                else "unverified",
            }
            result["official_origin"] = "https://cdn.tgmrkt.io/index.html"
            async with async_playwright() as p:
                browser = await p.chromium.launch(channel="chrome", headless=True, proxy=_proxy())
                context = None
                try:
                    context = await browser.new_context(
                        viewport={"width": 1280, "height": 900}, accept_downloads=False
                    )
                    page = await context.new_page()
                    blocked = asyncio.Event()
                    statuses = []
                    failures = []
                    js_errors = []
                    error_categories = []

                    def ui_error(e):
                        text = str(e).casefold()
                        js_errors.append(type(e).__name__)
                        error_categories.extend(
                            k
                            for k in (
                                "launch parameters",
                                "schema",
                                "initdata",
                                "webview",
                                "telegramwebviewproxy",
                                "window.external",
                                "not initialized",
                                "not supported",
                                "cannot read properties",
                                "crypto",
                                "undefined",
                                "not a function",
                                "unauthorized",
                                "failed to fetch",
                            )
                            if k in text
                        )

                    def failure(req):
                        value = req.failure or ""
                        failures.append(
                            value
                            if value.startswith("net::ERR_") and len(value) < 80
                            else "request_failed"
                        )

                    page.on("requestfailed", failure)
                    page.on("pageerror", ui_error)

                    def observed(r):
                        if r.status in (401, 403, 429):
                            statuses.append(r.status)
                            blocked.set()

                    page.on("response", observed)
                    started = time.perf_counter()
                    navigation = await page.goto(
                        response.url, wait_until="domcontentloaded", timeout=45000
                    )
                    result["navigation_seconds"] = time.perf_counter() - started
                    result["navigation_status"] = navigation.status if navigation else None
                    try:
                        await asyncio.wait_for(blocked.wait(), 15)
                    except TimeoutError:
                        result["observation_window_elapsed"] = True
                    result["blocked_statuses"] = statuses[:5]
                    # Read only visible text, never browser storage, response bodies or headers.
                    body = (await page.locator("body").inner_text(timeout=5000))[:12000]
                    result.update(
                        summarize_ui(navigation.status if navigation else None, statuses, body)
                    )
                    result["failed_request_codes"] = list(dict.fromkeys(failures))[:8]
                    result["javascript_error_types"] = js_errors[:8]
                    result["javascript_error_categories"] = sorted(set(error_categories))
                    result["script_elements"] = await page.locator("script").count()
                    result["canvas_elements"] = await page.locator("canvas").count()
                    # No arbitrary UI text is persisted: it can include account data.
                    final = urlsplit(page.url)
                    result["final_destination"] = (
                        "official_app"
                        if (final.scheme, final.hostname, final.path)
                        == ("https", "cdn.tgmrkt.io", "/index.html")
                        else "unexpected_navigation"
                    )
                finally:
                    try:
                        if context is not None:
                            await context.close()
                    finally:
                        await browser.close()
        except (errors.FloodWaitError, errors.FloodPremiumWaitError) as exc:
            store.set_state("flood_until", time.time() + exc.seconds + 1)
            result["status"] = "floodwait_deferred"
        except Exception as exc:
            result.update(status="unavailable", error_type=type(exc).__name__)
        finally:
            await client.disconnect()
    await asyncio.to_thread(
        Path("data/secure-acceptance/mrkt-ui-diagnostic.json").write_text,
        json.dumps(result, indent=2),
        encoding="utf-8",
    )
    print(json.dumps(result))


if __name__ == "__main__":
    asyncio.run(main())
