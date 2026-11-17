import asyncio
import json

import pytest
from aiohttp.test_utils import TestClient, TestServer
from telethon import errors

from craft_hunter.remote_auth import AuthFlow, LoginError, Portal, TelegramAuth, create_app


class Clock:
    def __init__(self):
        self.now = 0.0


class Backend:
    def __init__(self, *_):
        self.calls = []
        self.persisted = False

    async def send_code(self, phone):
        self.calls.append("send_code")

    async def code(self, value):
        self.calls.append("code")
        if value == "bad":
            raise errors.PhoneCodeInvalidError(None)
        if value == "2fa":
            raise errors.SessionPasswordNeededError(None)

    async def password(self, value):
        self.calls.append("password")

    def persist(self):
        self.persisted = True

    async def close(self):
        self.calls.append("close")


def flow(tmp_path, clock=None, backend_factory=Backend):
    return AuthFlow(
        tmp_path / "secure/account.dpapi",
        clock=clock or (lambda: 0),
        backend_factory=backend_factory,
    )


def test_auth_state_machine_no_resend_and_2fa(tmp_path):
    async def scenario():
        auth = flow(tmp_path)
        await auth.step(
            "credentials", {"api_id": "123", "api_hash": "a" * 32, "phone": "+12345678901"}
        )
        with pytest.raises(LoginError):
            await auth.step(
                "credentials", {"api_id": "123", "api_hash": "a" * 32, "phone": "+12345678901"}
            )
        assert auth.backend.calls == ["send_code"]
        await auth.step("code", {"code": "2fa"})
        assert auth.stage == "password"
        await auth.step("password", {"password": "local-only-secret"})
        assert auth.stage == "complete" and auth.backend.persisted
        assert "local-only-secret" not in json.dumps(auth.public_state())

    asyncio.run(scenario())


def test_expiry_during_auth_await_must_not_persist(tmp_path):
    clock = Clock()

    class Slow(Backend):
        async def code(self, value):
            clock.now = 901

    async def scenario():
        auth = flow(tmp_path, lambda: clock.now, Slow)
        await auth.step(
            "credentials", {"api_id": "123", "api_hash": "a" * 32, "phone": "+12345678901"}
        )
        with pytest.raises(LoginError):
            await auth.step("code", {"code": "not-logged"})
        assert not auth.backend.persisted

    asyncio.run(scenario())


def test_invalid_code_attempt_limit(tmp_path):
    async def scenario():
        auth = flow(tmp_path)
        await auth.step(
            "credentials", {"api_id": "123", "api_hash": "a" * 32, "phone": "+12345678901"}
        )
        for _ in range(3):
            with pytest.raises(LoginError):
                await auth.step("code", {"code": "bad"})
        assert auth.closed and not auth.backend.persisted

    asyncio.run(scenario())


def test_backend_refusal_closes_flow_without_resend(tmp_path):
    class Refused(Backend):
        async def send_code(self, _):
            raise LoginError("unsupported_or_paid_login")

    async def scenario():
        auth = flow(tmp_path, backend_factory=Refused)
        with pytest.raises(LoginError):
            await auth.step(
                "credentials", {"api_id": "123", "api_hash": "a" * 32, "phone": "+12345678901"}
            )
        assert auth.closed

    asyncio.run(scenario())


def test_parallel_factor_posts_cannot_replay_success(tmp_path):
    async def scenario():
        auth = flow(tmp_path)
        await auth.step(
            "credentials", {"api_id": "123", "api_hash": "a" * 32, "phone": "+12345678901"}
        )
        result = await asyncio.gather(
            auth.step("code", {"code": "12345"}),
            auth.step("code", {"code": "12345"}),
            return_exceptions=True,
        )
        assert sum(isinstance(x, LoginError) for x in result) == 1
        assert auth.backend.calls.count("code") == 1

    asyncio.run(scenario())


def test_auth_restart_never_repeats_code_request(tmp_path):
    class FakeClient:
        def __init__(self):
            self.requests = []

        async def connect(self):
            pass

        async def __call__(self, request):
            self.requests.append(request)
            raise errors.AuthRestartError(request)

        async def send_code_request(self, _):
            raise AssertionError("Retrying convenience helper must not be used")

    async def scenario():
        backend = TelegramAuth(123, "a" * 32, tmp_path / "account.dpapi")
        backend.client = FakeClient()
        auth = flow(tmp_path, backend_factory=lambda *_: backend)
        with pytest.raises(LoginError):
            await auth.step(
                "credentials", {"api_id": "123", "api_hash": "a" * 32, "phone": "+12345678901"}
            )
        assert len(backend.client.requests) == 1
        assert auth.closed

    asyncio.run(scenario())


def test_onboarding_transport_never_replays_pending_auth_after_disconnect(tmp_path):
    backend = TelegramAuth(123, "a" * 32, tmp_path / "account.dpapi")
    assert backend.client._sender._auto_reconnect is False


def test_disconnect_vault_failure_is_reported_as_uncertain(tmp_path):
    from craft_hunter.vault import VaultError

    class FakeClient:
        def is_connected(self):
            return False

        async def disconnect(self):
            raise VaultError("simulated unavailable DPAPI")

    async def scenario():
        backend = TelegramAuth(123, "a" * 32, tmp_path / "account.dpapi")
        backend.client = FakeClient()
        await backend.close()
        assert backend.cleanup_uncertain

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "mode,calls,accepted",
    [
        ("redirect", 2, True),
        ("mismatch", 1, False),
        ("second_redirect", 2, False),
        ("disconnect", 1, False),
    ],
)
def test_only_one_explicit_dc_redirect_can_follow_rejected_code_request(
    tmp_path, mode, calls, accepted
):
    from telethon import types

    class FakeClient:
        def __init__(self, session):
            self.session, self.requests = session, []

        async def connect(self):
            self.session.set_dc(2, "149.154.167.51", 443)

        async def __call__(self, request):
            self.requests.append(request)
            if mode == "disconnect":
                raise ConnectionError("unacknowledged")
            if len(self.requests) == 1:
                if mode != "mismatch":
                    self.session.set_dc(4, "149.154.167.91", 443)
                raise errors.PhoneMigrateError(request, capture=4)
            if mode == "second_redirect":
                raise errors.NetworkMigrateError(request, capture=5)
            return types.auth.SentCode(
                type=types.auth.SentCodeTypeApp(length=5), phone_code_hash="synthetic-hash"
            )

    async def scenario():
        backend = TelegramAuth(123, "a" * 32, tmp_path / "account.dpapi")
        backend.client = FakeClient(backend.session)
        auth = flow(tmp_path, backend_factory=lambda *_: backend)
        values = {"api_id": "123", "api_hash": "a" * 32, "phone": "+12345678901"}
        if accepted:
            await auth.step("credentials", values)
            assert auth.stage == "code"
        else:
            with pytest.raises(LoginError):
                await auth.step("credentials", values)
            assert auth.closed
        assert len(backend.client.requests) == calls

    asyncio.run(scenario())


def test_local_http_gate_cookie_csrf_origin_and_single_browser(tmp_path):
    async def scenario():
        clock = Clock()
        auth = flow(tmp_path, lambda: clock.now)
        portal = Portal(auth, "proxy-secret.localhost", clock=lambda: clock.now)
        portal.set_origin("https://test-protected.trycloudflare.com")
        async with TestClient(TestServer(create_app(portal))) as client:
            # A normal loopback request or spoofed public Host cannot claim the page.
            assert (await client.get("/")).status == 404
            assert (
                await client.get("/", headers={"Host": "test-protected.trycloudflare.com"})
            ).status == 404
            response = await client.get("/", headers={"Host": "proxy-secret.localhost"})
            assert response.status == 200
            cookie = response.cookies["__Host-hunter"].value
            assert response.cookies["__Host-hunter"]["secure"]
            assert response.cookies["__Host-hunter"]["httponly"]
            headers = {"Host": "proxy-secret.localhost", "Cookie": f"__Host-hunter={cookie}"}
            assert (await client.get("/", headers={"Host": "proxy-secret.localhost"})).status == 404
            for _ in range(7):
                clock.now += 5
                assert (await client.get("/state", headers=headers)).status == 200
            body = {
                "action": "credentials",
                "api_id": "123",
                "api_hash": "a" * 32,
                "phone": "+12345678901",
            }
            assert (await client.post("/action", headers=headers, json=body)).status == 403
            headers |= {"Origin": portal.origin, "X-CSRF-Token": portal.csrf}
            assert (
                await client.post(
                    "/action", headers=headers | {"Origin": "https://evil.example"}, json=body
                )
            ).status == 403
            response = await client.post("/action", headers=headers, json=body)
            assert response.status == 200 and auth.stage == "code"
            assert response.headers["Cache-Control"] == "no-store"
            assert (await client.get("/state?code=secret", headers=headers)).status == 404
            auth.stop()
            assert (await client.get("/state", headers=headers)).status == 410

    asyncio.run(scenario())


def test_portal_does_not_accept_credentials_before_stability_check(tmp_path):
    async def scenario():
        portal = Portal(flow(tmp_path), "proxy-secret.localhost")
        portal.set_origin("https://test-protected.trycloudflare.com")
        async with TestClient(TestServer(create_app(portal))) as client:
            response = await client.get("/", headers={"Host": "proxy-secret.localhost"})
            cookie = response.cookies["__Host-hunter"].value
            headers = {
                "Host": "proxy-secret.localhost",
                "Cookie": f"__Host-hunter={cookie}",
                "Origin": portal.origin,
                "X-CSRF-Token": portal.csrf,
            }
            response = await client.post("/action", headers=headers, json={"action": "credentials"})
            assert response.status == 409 and portal.auth.backend is None

    asyncio.run(scenario())


def test_mobile_background_gap_restarts_stability_check_without_accepting_credentials(tmp_path):
    async def scenario():
        clock = Clock()
        auth = flow(tmp_path, lambda: clock.now)
        portal = Portal(auth, "proxy-secret.localhost", clock=lambda: clock.now)
        portal.set_origin("https://test-protected.trycloudflare.com")
        async with TestClient(TestServer(create_app(portal))) as client:
            response = await client.get("/", headers={"Host": "proxy-secret.localhost"})
            cookie = response.cookies["__Host-hunter"].value
            headers = {
                "Host": "proxy-secret.localhost",
                "Cookie": f"__Host-hunter={cookie}",
                "Origin": portal.origin,
                "X-CSRF-Token": portal.csrf,
            }
            for moment in (0, 5, 10, 15, 50, 55, 60, 65, 70, 75):
                clock.now = moment
                state = await (await client.get("/state", headers=headers)).json()
                assert not state["connection_checked"]
            body = {
                "action": "credentials",
                "api_id": "123",
                "api_hash": "a" * 32,
                "phone": "+12345678901",
            }
            assert (await client.post("/action", headers=headers, json=body)).status == 409
            assert auth.backend is None
            clock.now = 80
            state = await (await client.get("/state", headers=headers)).json()
            assert state["connection_checked"]
            clock.now = 200  # Switching to Telegram after the check does not undo it.
            assert portal.ready

    asyncio.run(scenario())


@pytest.mark.parametrize("ready,initial_time,close_time", [(False, 16, 121), (True, 121, 301)])
def test_mobile_idle_grace_does_not_close_while_switching_apps(
    tmp_path, monkeypatch, ready, initial_time, close_time
):
    from types import SimpleNamespace

    from craft_hunter.remote_setup import watch

    async def scenario():
        clock = Clock()
        clock.now = initial_time
        auth = flow(tmp_path, lambda: clock.now)
        portal = SimpleNamespace(auth=auth, clock=lambda: clock.now, last_seen=0, ready=ready)
        tunnel = SimpleNamespace(process=SimpleNamespace(poll=lambda: None))
        waits = []

        async def advance(_):
            waits.append(clock.now)
            clock.now = close_time

        monkeypatch.setattr("craft_hunter.remote_setup.asyncio.sleep", advance)
        await watch(portal, tunnel)
        assert waits == [initial_time]
        assert auth.closed

    asyncio.run(scenario())


def test_local_application_credentials_stay_on_pc_and_are_read_only_on_submit(tmp_path):
    from craft_hunter.remote_setup import read_local_app_credentials

    config = tmp_path / "old-app.json"
    api_id, api_hash = 314159, "f" * 32
    config.write_text(json.dumps({"telegram": {"api_id": api_id, "api_hash": api_hash}}))
    reads, supplied = [], []

    def provider():
        reads.append(True)
        return read_local_app_credentials(config)

    def backend_factory(given_id, given_hash, path):
        supplied.append((given_id, given_hash))
        return Backend(path)

    async def scenario():
        clock = Clock()
        auth = AuthFlow(
            tmp_path / "account.dpapi",
            clock=lambda: clock.now,
            backend_factory=backend_factory,
            credentials_provider=provider,
        )
        portal = Portal(auth, "proxy-secret.localhost", clock=lambda: clock.now)
        portal.set_origin("https://test-protected.trycloudflare.com")
        async with TestClient(TestServer(create_app(portal))) as client:
            response = await client.get("/", headers={"Host": "proxy-secret.localhost"})
            html = await response.text()
            assert api_hash not in html and str(api_id) not in html
            cookie = response.cookies["__Host-hunter"].value
            headers = {"Host": "proxy-secret.localhost", "Cookie": f"__Host-hunter={cookie}"}
            for _ in range(7):
                clock.now += 5
                state_response = await client.get("/state", headers=headers)
            state_text = await state_response.text()
            assert json.loads(state_text)["local_credentials"] is True
            assert api_hash not in state_text and str(api_id) not in state_text
            assert reads == []
            headers |= {"Origin": portal.origin, "X-CSRF-Token": portal.csrf}
            injected = {
                "action": "credentials",
                "phone": "+12345678901",
                "api_id": "123",
                "api_hash": "a" * 32,
            }
            assert (await client.post("/action", headers=headers, json=injected)).status == 400
            assert reads == [] and supplied == []
            response = await client.post(
                "/action",
                headers=headers,
                json={"action": "credentials", "phone": "+12345678901"},
            )
            body = await response.text()
            assert response.status == 200 and json.loads(body)["stage"] == "code"
            assert api_hash not in body and str(api_id) not in body
            assert len(reads) == 1 and supplied == [(api_id, api_hash)]
            assert json.loads(config.read_text())["telegram"]["api_hash"] == api_hash

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "content",
    [
        "bad-json",
        "{}",
        '{"telegram":{"api_id":true,"api_hash":"' + "f" * 32 + '"}}',
        '{"telegram":{"api_id":123,"api_hash":"private-invalid"}}',
        "x" * 65537,
    ],
)
def test_local_application_config_rejects_invalid_without_exposing_values(tmp_path, content):
    from craft_hunter.remote_setup import read_local_app_credentials

    config = tmp_path / "private.json"
    config.write_text(content)
    with pytest.raises(LoginError) as error:
        read_local_app_credentials(config)
    assert str(error.value) == "local_app_credentials_unavailable"


def test_local_application_config_error_cannot_fall_back_to_web_credentials(tmp_path):
    from craft_hunter.remote_setup import read_local_app_credentials

    def provider():
        return read_local_app_credentials(tmp_path / "missing.json")

    async def scenario():
        auth = AuthFlow(
            tmp_path / "account.dpapi",
            clock=lambda: 0,
            backend_factory=Backend,
            credentials_provider=provider,
        )
        with pytest.raises(LoginError):
            await auth.step("credentials", {"phone": "+12345678901"})
        assert auth.backend is None
        with pytest.raises(LoginError):
            await auth.step(
                "credentials", {"phone": "+12345678901", "api_id": "123", "api_hash": "a" * 32}
            )
        assert auth.backend is None

    asyncio.run(scenario())
