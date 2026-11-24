"""Injected browser lifecycle and executable fetch-script tests, without network."""

import json
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from craft_hunter import market_read
from craft_hunter.browser_market import _FETCH_SCRIPT, BrowserGet, _preflight

URL = "https://portal-market.com/partners/market/config"


class BrowserFixture:
    def __init__(self):
        self.events = []
        self.launch_options = None
        self.context_options = None
        self.route_handler = None
        self.fetch_args = None
        self.url = "about:blank"
        self.status = 200
        self.content_type = "text/plain"
        self.title_text = "Portals"
        self.redirect = None
        self.failure = None
        self.result = {"status": 200, "payload": {"commission": "0.02"}, "headers": {}}

    def factory(self):
        self.events.append("start")
        return SimpleNamespace(
            start=lambda: SimpleNamespace(
                chromium=SimpleNamespace(launch=self.launch),
                stop=lambda: self.events.append("stop"),
            )
        )

    def launch(self, **kwargs):
        self.launch_options = kwargs
        self.events.append("launch")
        if self.failure == "launch":
            raise RuntimeError("secret fixture launch detail")
        return SimpleNamespace(
            new_context=self.new_context, close=lambda: self.events.append("browser.close")
        )

    def new_context(self, **kwargs):
        self.context_options = kwargs
        self.context = SimpleNamespace(
            route=self.route,
            new_page=lambda: self,
            close=lambda: self.events.append("context.close"),
        )
        return self.context

    def route(self, pattern, handler):
        assert pattern == "**/*"
        self.route_handler = handler

    def goto(self, url, **kwargs):
        self.events.append("goto")
        self.url = self.redirect or url
        if self.failure == "goto":
            raise RuntimeError("secret fixture navigation detail")
        return SimpleNamespace(status=self.status, headers={"content-type": self.content_type})

    def evaluate(self, script, arguments):
        self.events.append("evaluate")
        self.fetch_args = arguments
        if self.failure == "evaluate":
            raise RuntimeError("secret fixture fetch detail")
        return self.result

    def title(self):
        return self.title_text


@pytest.fixture
def harness(monkeypatch):
    fixture = BrowserFixture()

    def validate(url):
        if url != URL:
            raise ValueError("Only an explicitly permitted official read URL")
        return "/partners/market/config"

    monkeypatch.setattr(market_read, "validate_read_url", validate, raising=False)
    monkeypatch.setattr("craft_hunter.browser_market.urllib.request.getproxies", lambda: {})
    return fixture


@pytest.mark.parametrize(
    "url,headers,params",
    [
        ("https://evil.example/partners/market/config", {}, {}),
        (URL + "?key=fixture", {}, {}),
        (URL + "#fragment", {}, {}),
        ("https://user@portal-market.com/partners/market/config", {}, {}),
        ("https://portal-market.com/partners/users/wallets/", {}, {}),
        (URL, {"Cookie": "fixture"}, {}),
        (URL, {"Authorization": "Bearer fixture"}, {}),
        (URL, {"Authorization": "partners fixture\r\nExtra: value"}, {}),
        (URL, {}, {"key": "fixture"}),
        (URL, {}, {"limit": 20}),
    ],
)
def test_preflight_rejects_before_browser_or_navigation(harness, url, headers, params):
    with BrowserGet(playwright_factory=harness.factory) as get:
        with pytest.raises(ValueError):
            get(url, params=params, headers=headers)
    assert harness.events == []


def test_fresh_context_static_origin_and_proxy_preserved(harness, monkeypatch):
    monkeypatch.setattr(
        "craft_hunter.browser_market.urllib.request.getproxies",
        lambda: {
            "http": "http://127.0.0.1:8080",
            "https": "http://127.0.0.1:8080",
        },
    )
    with BrowserGet(playwright_factory=harness.factory) as get:
        response = get(URL, params={}, headers={"Authorization": "partners offline-fixture"})
        assert response.payload == {"commission": "0.02"}
        assert get.last_elapsed_seconds >= 0
        assert harness.url == "https://portal-market.com/robots.txt"
        assert harness.launch_options["channel"] == "chrome"
        assert harness.launch_options["headless"] is True
        assert harness.launch_options["proxy"] == {"server": "http://127.0.0.1:8080"}
        assert harness.context_options == {
            "service_workers": "block",
            "accept_downloads": False,
            "java_script_enabled": False,
        }
        assert harness.fetch_args["headers"] == {"Authorization": "partners offline-fixture"}
    assert harness.events[-3:] == ["context.close", "browser.close", "stop"]


@pytest.mark.parametrize("failure", ["launch", "goto", "evaluate"])
def test_failures_are_sanitized_and_resources_closed(harness, failure):
    harness.failure = failure
    with BrowserGet(playwright_factory=harness.factory) as get:
        with pytest.raises(OSError) as error:
            get(URL, params={}, headers={"Authorization": "partners offline-fixture"})
        assert "secret" not in str(error.value) and "offline-fixture" not in str(error.value)
    assert harness.events[-1] == "stop"
    if failure != "launch":
        assert "context.close" in harness.events and "browser.close" in harness.events


@pytest.mark.parametrize(
    "changes",
    [
        {"status": 403},
        {"content_type": "text/html", "title_text": "Just a moment..."},
        {"content_type": "application/octet-stream"},
        {"redirect": "https://evil.example/robots.txt"},
    ],
)
def test_challenge_or_redirect_never_receives_authorization(harness, changes):
    for key, value in changes.items():
        setattr(harness, key, value)
    with BrowserGet(playwright_factory=harness.factory) as get:
        with pytest.raises(OSError, match="access_blocked"):
            get(URL, params={}, headers={"Authorization": "partners offline-fixture"})
    assert "evaluate" not in harness.events


def test_route_blocks_external_origins_private_paths_and_mutations(harness):
    with BrowserGet(playwright_factory=harness.factory) as get:
        get(URL, params={}, headers={})
        for method, url, allowed in [
            ("GET", URL, True),
            ("HEAD", URL, True),
            ("OPTIONS", URL, True),
            ("POST", URL, False),
            ("GET", "https://evil.example/", False),
            ("GET", "https://portal-market.com/partners/users/wallets/", False),
        ]:
            decisions = []
            route = SimpleNamespace(
                request=SimpleNamespace(method=method, url=url),
                continue_=lambda decisions=decisions: decisions.append("allow"),
                abort=lambda decisions=decisions: decisions.append("block"),
            )
            harness.route_handler(route)
            assert decisions == ["allow" if allowed else "block"]


def run_fetch_script(case):
    node = shutil.which("node")
    if not node:
        pytest.skip("Node is needed to execute the isolated fetch-script unit")
    runner = """
        const fs = require('node:fs');
        const spec = JSON.parse(fs.readFileSync(0, 'utf8'));
        let options, reads = 0, cancelled = false;
        globalThis.fetch = async (url, settings) => {
            options = settings;
            if (spec.case === 'network') throw new Error('private fixture key');
            const bytes = spec.case === 'oversize' ? new Uint8Array(1048577)
                : new TextEncoder().encode(spec.case === 'empty' ? '' : '{"value":1}');
            return {status: 200, headers: {get: name => name === 'retry-after' ? '30' : null},
                body: {getReader: () => ({read: async () => reads++ === 0
                    ? {done:false,value:bytes} : {done:true},
                    cancel: async () => {cancelled=true;}})}};
        };
        (async () => {
            const fn = (0,eval)('('+spec.script+')');
            const result = await fn(spec.args);
            console.log(JSON.stringify({result, options, reads, cancelled}));
        })().catch(() => process.exit(1));
    """
    process = subprocess.run(
        [node, "-e", runner],
        input=json.dumps(
            {
                "script": _FETCH_SCRIPT,
                "case": case,
                "args": {"url": URL, "headers": {}, "timeout_ms": 1000, "max_bytes": 1048576},
            }
        ),
        capture_output=True,
        text=True,
        timeout=10,
        check=True,
    )
    return json.loads(process.stdout)


def test_javascript_fetch_disallows_redirects_and_cookies_and_limits_headers():
    actual = run_fetch_script("json")
    assert actual["options"]["method"] == "GET"
    assert actual["options"]["redirect"] == "error"
    assert actual["options"]["credentials"] == "omit"
    assert actual["options"]["mode"] == "same-origin"
    assert actual["result"]["payload"] == {"value": 1}
    assert actual["result"]["headers"] == {"retry-after": "30"}


def test_javascript_stream_cap_cancels_before_json_parse():
    actual = run_fetch_script("oversize")
    assert actual["result"]["error"] == "market_response_too_large"
    assert actual["cancelled"] and actual["reads"] == 1


def test_empty_json_and_network_errors_are_explicit_without_secrets():
    assert run_fetch_script("empty")["result"]["payload"] is None
    result = run_fetch_script("network")["result"]
    assert result == {"error": "market_browser_request_failed"}


def test_real_shared_allowlist_accepts_public_read_and_rejects_private_before_start(monkeypatch):
    browser = BrowserFixture()
    monkeypatch.setattr("craft_hunter.browser_market.urllib.request.getproxies", lambda: {})
    with BrowserGet(playwright_factory=browser.factory) as get:
        with pytest.raises(ValueError):
            get("https://portal-market.com/api/users/wallets/", params={}, headers={})
        assert not browser.events
        assert (
            get(
                "https://portal-market.com/api/collections", params={"limit": "1"}, headers={}
            ).status
            == 200
        )


@pytest.mark.parametrize(
    "proxy",
    [
        "socks5://127.0.0.1:8080",
        "http://user:private@127.0.0.1:8080",
        "http://127.0.0.1:999999",
        "http://127.0.0.1:0",
    ],
)
def test_unsupported_proxy_fails_closed_without_launch(harness, monkeypatch, proxy):
    monkeypatch.setattr(
        "craft_hunter.browser_market.urllib.request.getproxies", lambda: {"https": proxy}
    )
    with BrowserGet(playwright_factory=harness.factory) as get:
        with pytest.raises(OSError, match="proxy_configuration_unsupported"):
            get(URL, params={}, headers={})
    assert not harness.events


def test_only_retry_metadata_can_escape_response(harness):
    harness.result = {
        "status": 429,
        "payload": None,
        "headers": {
            "retry-after": "30",
            "authorization": "private",
            "set-cookie": "private",
        },
    }
    with BrowserGet(playwright_factory=harness.factory) as get:
        assert get(URL, params={}, headers={}).headers == {"retry-after": "30"}


def test_js_error_payload_is_not_allowed_to_echo_remote_secrets(harness):
    harness.result = {"error": "private-key from remote error"}
    with BrowserGet(playwright_factory=harness.factory) as get:
        with pytest.raises(OSError, match="^market_browser_request_failed$"):
            get(URL, params={}, headers={})


def test_cleanup_failure_still_closes_browser_and_driver(harness):
    def fail_context_close():
        harness.events.append("context.close.failed")
        raise RuntimeError("private cleanup detail")

    with pytest.raises(OSError, match="^market_browser_cleanup_failed$"):
        with BrowserGet(playwright_factory=harness.factory) as get:
            get(URL, params={}, headers={})
            harness.context.close = fail_context_close
    assert harness.events[-3:] == ["context.close.failed", "browser.close", "stop"]


def test_robots_spa_fallback_is_inert_before_authorized_fetch(harness):
    harness.content_type = "text/html"
    with BrowserGet(playwright_factory=harness.factory) as get:
        assert (
            get(URL, params={}, headers={"Authorization": "partners offline-fixture"}).status == 200
        )
    assert harness.context_options["java_script_enabled"] is False


def test_official_single_collection_buy_history_accepts_trait_filters():
    collection = "11111111-1111-4111-8111-111111111111"
    params = {
        "collection_id": collection,
        "action_types": "buy",
        "filter_by_models": "Black Swan",
        "filter_by_backdrops": "Onyx Black",
        "filter_by_symbols": "Star",
    }
    actions = "https://portal-market.com/partners/market/actions/"
    target, headers = _preflight(actions, params, {})
    assert target.startswith(actions + "?") and "filter_by_models=Black+Swan" in target
    assert headers == {}
    with pytest.raises(ValueError):
        _preflight(actions, {**params, "ids": collection}, {})
    with pytest.raises(ValueError):
        _preflight(actions, {**params, "action_types": "offer"}, {})
    with pytest.raises(ValueError):
        _preflight("https://portal-market.com/api/market/actions/", params, {})
    with pytest.raises(ValueError):
        _preflight(actions, {**params, "collection_id": ""}, {})
