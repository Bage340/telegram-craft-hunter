"""Strict read-only Portals GET through an ordinary temporary Chrome context."""

from __future__ import annotations

import time
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Protocol
from uuid import UUID

from .markets import HttpResponse

if TYPE_CHECKING:
    from playwright.sync_api import Browser, BrowserContext, Page, Playwright, Route

ORIGIN = "https://portal-market.com"
STATIC_URL = ORIGIN + "/robots.txt"
MAX_BYTES = 1_048_576
RETRY_HEADERS = frozenset(
    {
        "retry-after",
        "x-ratelimit-limit",
        "x-ratelimit-remaining",
        "x-ratelimit-reset",
    }
)
READ_PARAMS = frozenset(
    {
        "collection_id",
        "collection_name",
        "limit",
        "offset",
        "status",
        "sort_by",
        "action_types",
        "period",
        "scope",
        "model_id",
        "backdrop_id",
        "symbol_id",
        "search",
        "ids",
        "tg_ids",
        "is_owned",
        "filter_by_models",
        "filter_by_backdrops",
        "filter_by_symbols",
    }
)

_FETCH_SCRIPT = """async ({url, headers, timeout_ms, max_bytes}) => {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeout_ms);
    try {
        const response = await fetch(url, {
            method: 'GET', headers, redirect: 'error', credentials: 'omit',
            mode: 'same-origin', cache: 'no-store', referrerPolicy: 'no-referrer',
            signal: controller.signal
        });
        const metadata = {};
        for (const name of ['retry-after', 'x-ratelimit-limit',
                            'x-ratelimit-remaining', 'x-ratelimit-reset']) {
            const value = response.headers.get(name);
            if (value !== null) metadata[name] = value;
        }
        const reader = response.body ? response.body.getReader() : null;
        const chunks = [];
        let size = 0;
        if (reader) {
            while (true) {
                const {done, value} = await reader.read();
                if (done) break;
                size += value.byteLength;
                if (size > max_bytes) {
                    await reader.cancel();
                    return {error: 'market_response_too_large'};
                }
                chunks.push(value);
            }
        }
        const bytes = new Uint8Array(size);
        let offset = 0;
        for (const chunk of chunks) { bytes.set(chunk, offset); offset += chunk.byteLength; }
        let payload = null;
        try {
            const text = new TextDecoder('utf-8', {fatal: true}).decode(bytes);
            if (text.trim()) payload = JSON.parse(text);
        } catch { payload = null; }
        return {status: response.status, payload, headers: metadata};
    } catch {
        return {error: controller.signal.aborted
            ? 'market_browser_timeout' : 'market_browser_request_failed'};
    } finally { clearTimeout(timer); }
}"""


class _DriverManager(Protocol):
    def start(self) -> Playwright: ...


def _preflight(
    url: str,
    params: Mapping[str, str],
    headers: Mapping[str, str],
) -> tuple[str, dict[str, str]]:
    # One shared path policy, imported only at call time to avoid CLI import cycles.
    from .market_read import validate_read_url

    if not isinstance(url, str) or any(ord(c) <= 32 or ord(c) == 127 for c in url):
        raise ValueError("Invalid read-only URL")
    parsed = urllib.parse.urlsplit(url)
    if (
        parsed.scheme != "https"
        or parsed.netloc != "portal-market.com"
        or parsed.query
        or parsed.fragment
        or parsed.username
        or parsed.password
    ):
        raise ValueError("Only an explicit official read-only URL is permitted")
    validate_read_url(url)
    if not isinstance(params, Mapping) or not isinstance(headers, Mapping):
        raise ValueError("Expected explicit request mappings")
    if len(params) > 20 or any(
        key not in READ_PARAMS
        or not isinstance(value, str)
        or len(value) > 2048
        or any(ord(c) < 32 or ord(c) == 127 for c in value)
        for key, value in params.items()
    ):
        raise ValueError("Invalid read-only query parameters")
    if parsed.path.endswith("/users/wallets/") and params:
        raise ValueError("Wallet query parameters are not permitted")
    if not parsed.path.endswith("/nfts/search"):
        _validate_history_filters(parsed.path, params)
    clean_headers = {}
    for key, value in headers.items():
        if (
            not isinstance(key, str)
            or key.lower() != "authorization"
            or clean_headers
            or not isinstance(value, str)
            or not value.startswith("partners ")
            or not 0 < len(value[9:]) <= 4096
            or any(not 33 <= ord(c) <= 126 for c in value[9:])
        ):
            raise ValueError("Only an explicit partners Authorization header is permitted")
        clean_headers["Authorization"] = value
    target = url + ("?" + urllib.parse.urlencode(params) if params else "")
    if len(target) > 8192:
        raise ValueError("Read-only URL exceeds the request bound")
    return target, clean_headers


def _validate_history_filters(path, params):
    if {"ids", "tg_ids", "is_owned"} & params.keys():
        raise ValueError("Detail parameters require NFT search")
    traits = {"filter_by_models", "filter_by_backdrops", "filter_by_symbols"} & params.keys()
    if not traits:
        return
    if (
        path != "/partners/market/actions/"
        or params.get("action_types") != "buy"
        or not params.get("collection_id")
        or any(not params[key].strip() or "," in params[key] for key in traits)
    ):
        raise ValueError("Trait parameters require single-collection purchase history")
    UUID(params["collection_id"])


def _proxy() -> dict[str, str] | None:
    proxies = urllib.request.getproxies()
    server = proxies.get("https") or proxies.get("http") or proxies.get("all")
    if not server:
        return None
    parsed = urllib.parse.urlsplit(server)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or parsed.path not in {"", "/"}
    ):
        raise OSError("market_proxy_configuration_unsupported")
    try:
        proxy_port = parsed.port
    except ValueError:
        raise OSError("market_proxy_configuration_unsupported") from None
    if proxy_port is not None and proxy_port < 1:
        raise OSError("market_proxy_configuration_unsupported")
    return {"server": server}


class BrowserGet:
    """A sync context-manager HttpGet; no persistent browser profile or artifacts.

    Invalid requests fail before launching Chrome. Browser failures discard the
    temporary context and expose only fixed error codes, never remote details.
    """

    def __init__(
        self,
        *,
        timeout_ms: int = 15_000,
        playwright_factory: Callable[[], _DriverManager] | None = None,
    ):
        if type(timeout_ms) is not int or not 1 <= timeout_ms <= 60_000:
            raise ValueError("Browser timeout must be between 1 and 60000 ms")
        self.timeout_ms = timeout_ms
        self.last_elapsed_seconds: float | None = None
        self._factory = playwright_factory
        self._playwright: Playwright | None = None
        self._browser: Browser | None = None
        self._context: BrowserContext | None = None
        self._page: Page | None = None
        self._entered = False
        self._active_url = ""

    def __enter__(self) -> BrowserGet:
        if self._entered:
            raise RuntimeError("BrowserGet is already active")
        self._entered = True
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self._entered = False
        failed = self._close()
        if failed and exc_type is None:
            raise OSError("market_browser_cleanup_failed")

    def _close(self) -> bool:
        resources = (
            (self._context, "close"),
            (self._browser, "close"),
            (self._playwright, "stop"),
        )
        self._context = self._browser = self._playwright = self._page = None
        failed = False
        for resource, method in resources:
            if resource is not None:
                try:
                    getattr(resource, method)()
                except Exception:
                    failed = True
        return failed

    def _route(self, route: Route) -> None:
        request = route.request
        if request.method in {"GET", "HEAD", "OPTIONS"} and request.url in {
            STATIC_URL,
            self._active_url,
        }:
            route.continue_()
        else:
            route.abort()

    def _start(self) -> None:
        proxy = _proxy()
        factory = self._factory
        if factory is None:
            from playwright.sync_api import sync_playwright

            factory = sync_playwright
        self._playwright = factory().start()
        options = {"channel": "chrome", "headless": True}
        if proxy:
            options["proxy"] = proxy
        self._browser = self._playwright.chromium.launch(**options)
        self._context = self._browser.new_context(
            service_workers="block",
            accept_downloads=False,
            java_script_enabled=False,
        )
        self._context.route("**/*", self._route)
        self._page = self._context.new_page()
        response = self._page.goto(
            STATIC_URL,
            wait_until="domcontentloaded",
            timeout=self.timeout_ms,
        )
        if (
            response is None
            or self._page.url != STATIC_URL
            or response.status != 200
            or response.headers.get("content-type", "").split(";", 1)[0].lower().strip()
            not in {"text/plain", "text/html"}
            or response.headers.get("cf-mitigated", "").lower() == "challenge"
        ):
            raise OSError("market_browser_access_blocked")
        # robots.txt can be an HTML SPA fallback. Disabled page scripts make it
        # inert; Playwright evaluation still performs the one explicit GET.
        title = self._page.title().casefold()
        if any(
            marker in title
            for marker in (
                "just a moment",
                "attention required",
                "access denied",
                "captcha",
                "challenge",
            )
        ):
            raise OSError("market_browser_access_blocked")

    def __call__(
        self,
        url: str,
        *,
        params: Mapping[str, str],
        headers: Mapping[str, str],
    ) -> HttpResponse:
        if not self._entered:
            raise RuntimeError("BrowserGet requires an active context manager")
        self.last_elapsed_seconds = None
        target, clean_headers = _preflight(url, params, headers)
        self._active_url = target
        started = time.monotonic()
        try:
            if self._page is None:
                self._start()
            assert self._page is not None
            result = self._page.evaluate(
                _FETCH_SCRIPT,
                {
                    "url": target,
                    "headers": clean_headers,
                    "timeout_ms": self.timeout_ms,
                    "max_bytes": MAX_BYTES,
                },
            )
            if not isinstance(result, dict):
                raise OSError("market_browser_invalid_result")
            if "error" in result:
                allowed = {
                    "market_response_too_large",
                    "market_browser_timeout",
                    "market_browser_request_failed",
                }
                error = result["error"]
                raise OSError(error if error in allowed else "market_browser_request_failed")
            status, metadata = result.get("status"), result.get("headers")
            if (
                type(status) is not int
                or not 100 <= status <= 599
                or not isinstance(metadata, dict)
            ):
                raise OSError("market_browser_invalid_result")
            return HttpResponse(
                status,
                result.get("payload"),
                {
                    key: value
                    for key, value in metadata.items()
                    if key in RETRY_HEADERS and isinstance(value, str)
                },
            )
        except OSError as exc:
            self._close()
            code = str(exc)
            if code not in {
                "market_response_too_large",
                "market_browser_timeout",
                "market_browser_request_failed",
                "market_browser_invalid_result",
                "market_browser_access_blocked",
                "market_proxy_configuration_unsupported",
            }:
                code = "market_browser_unavailable"
            raise OSError(code) from None
        except Exception:
            self._close()
            raise OSError("market_browser_unavailable") from None
        finally:
            self.last_elapsed_seconds = time.monotonic() - started
