import asyncio
import os
import subprocess
import sys

import pytest

from craft_hunter.protected_tunnel import (
    ProtectedTunnel,
    TunnelError,
    build_command,
    diagnostic,
    tunnel_environment,
)


def test_gate_waits_for_cloudflare_530_before_accepting_protected_redirect(monkeypatch):
    from aiohttp import web
    from aiohttp.test_utils import TestServer

    from craft_hunter.remote_setup import check_unauthenticated_gate

    async def scenario():
        calls = []

        async def endpoint(_):
            calls.append(True)
            if len(calls) < 3:
                return web.Response(status=530)
            return web.Response(
                status=302, headers={"Location": "https://login.trycloudflare.com/"}
            )

        app = web.Application()
        app.router.add_get("/", endpoint)
        async with TestServer(app) as server:
            original_sleep = asyncio.sleep

            async def short_sleep(_):
                await original_sleep(0)

            monkeypatch.setattr("craft_hunter.remote_setup.asyncio.sleep", short_sleep)
            await check_unauthenticated_gate(str(server.make_url("/")))
        assert len(calls) == 3

    asyncio.run(scenario())


def test_gate_rejects_unprotected_response_after_cloudflare_530(monkeypatch):
    from aiohttp import web
    from aiohttp.test_utils import TestServer

    from craft_hunter.remote_setup import check_unauthenticated_gate

    async def scenario():
        calls = []

        async def endpoint(_):
            calls.append(True)
            return web.Response(status=530 if len(calls) == 1 else 200)

        app = web.Application()
        app.router.add_get("/", endpoint)
        async with TestServer(app) as server:
            original_sleep = asyncio.sleep

            async def short_sleep(_):
                await original_sleep(0)

            monkeypatch.setattr("craft_hunter.remote_setup.asyncio.sleep", short_sleep)
            with pytest.raises(TunnelError):
                await check_unauthenticated_gate(str(server.make_url("/")))
        assert len(calls) == 2

    asyncio.run(scenario())


def test_gate_rejects_insecure_redirect_to_allowed_hostname():
    from aiohttp import web
    from aiohttp.test_utils import TestServer

    from craft_hunter.remote_setup import check_unauthenticated_gate

    async def scenario():
        async def endpoint(_):
            return web.Response(status=302, headers={"Location": "http://login.trycloudflare.com/"})

        app = web.Application()
        app.router.add_get("/", endpoint)
        async with TestServer(app) as server:
            with pytest.raises(TunnelError):
                await check_unauthenticated_gate(str(server.make_url("/")))

    asyncio.run(scenario())


def test_gate_retries_network_timeout_but_not_tls_validation_failure(monkeypatch):
    from aiohttp import ClientSSLError

    from craft_hunter.remote_setup import check_unauthenticated_gate

    class Request:
        def __init__(self, problem=None):
            self.problem = problem

        async def __aenter__(self):
            if self.problem:
                raise self.problem
            self.status = 302
            self.headers = {"Location": "https://login.trycloudflare.com/"}
            return self

        async def __aexit__(self, *_):
            return False

    class Session:
        def __init__(self, *_, **__):
            self.calls = 0

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return False

        def get(self, *_args, **_kwargs):
            self.calls += 1
            return Request(TimeoutError() if self.calls == 1 else None)

    async def scenario():
        session = Session()
        monkeypatch.setattr("craft_hunter.remote_setup.ClientSession", lambda **_: session)
        original_sleep = asyncio.sleep

        async def short_sleep(_):
            await original_sleep(0)

        monkeypatch.setattr("craft_hunter.remote_setup.asyncio.sleep", short_sleep)
        await check_unauthenticated_gate("https://test.trycloudflare.com")
        assert session.calls == 2

        session.get = lambda *_args, **_kwargs: Request(ClientSSLError(None, OSError("synthetic")))
        with pytest.raises(ClientSSLError):
            await check_unauthenticated_gate("https://test.trycloudflare.com")

    asyncio.run(scenario())


def test_no_launch_without_explicit_confirmation(tmp_path):
    with pytest.raises(TunnelError):
        build_command(
            "cloudflared.exe", tmp_path / "config.yml", 12345, "me@example.com", confirmed=False
        )


@pytest.mark.parametrize("email", ["*@example.com", "a@a.com,b@a.com", "", "a@example.com\n"])
def test_tunnel_only_one_exact_email(tmp_path, email):
    with pytest.raises(TunnelError):
        build_command("cloudflared.exe", tmp_path / "config.yml", 12345, email, confirmed=True)


def test_command_always_contains_email_gate_and_loopback(tmp_path):
    command = build_command(
        "cloudflared.exe", tmp_path / "config.yml", 12345, "me@example.com", confirmed=True
    )
    assert command[command.index("--allowed-mail") + 1] == "me@example.com"
    assert command[command.index("--url") + 1] == "http://127.0.0.1:12345"
    assert command[command.index("--protocol") + 1] == "http2"
    env = tunnel_environment(tmp_path, "not-in-command.localhost")
    assert env["TUNNEL_HTTP_HOST_HEADER"] == "not-in-command.localhost"
    assert "not-in-command.localhost" not in " ".join(command)
    assert "TG_API_HASH" not in env and "BOT_TOKEN" not in env


def test_diagnostic_verifies_binary_without_opening_tunnel(monkeypatch, tmp_path):
    import hashlib

    import craft_hunter.protected_tunnel as module

    binary = tmp_path / "offline-tool.fixture"
    binary.write_bytes(b"known offline fixture; not an executable")
    monkeypatch.setattr(module, "BINARY", binary)
    monkeypatch.setattr(module, "SHA256", hashlib.sha256(binary.read_bytes()).hexdigest())

    def forbidden(*_, **__):
        raise AssertionError("diagnostic must not spawn tunnel")

    monkeypatch.setattr(subprocess, "Popen", forbidden)
    result = diagnostic()
    assert result["tunnel_opened"] is False
    assert result["binary_sha256_verified"] is True
    binary.write_bytes(b"tampered fixture")
    with pytest.raises(module.TunnelError):
        diagnostic()


@pytest.mark.skipif(os.name != "nt", reason="Windows Job object")
def test_parent_exit_kills_owned_dummy_child():
    # This starts only disposable Python processes, never cloudflared or a network listener.
    code = """from craft_hunter.protected_tunnel import own_job
import subprocess,sys
own_job()
child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)'])
print(child.pid,flush=True)
"""
    completed = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, timeout=10, check=True
    )
    pid = int(completed.stdout.strip())
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    handle = kernel.OpenProcess(0x100000, False, pid)
    if handle:
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        try:
            assert kernel.WaitForSingleObject(handle, 3000) == 0
        finally:
            kernel.CloseHandle(handle)


@pytest.mark.skipif(os.name != "nt", reason="Windows hidden process watchdog")
def test_watchdog_terminates_only_owned_dummy_process(tmp_path):
    tunnel = ProtectedTunnel()
    try:
        # Base interpreter is the real process, not Windows' venv redirector.
        tunnel.spawn(
            [sys._base_executable, "-c", "import time;time.sleep(60)"],
            tmp_path,
            "test-only.localhost",
            0.1,
        )
        assert tunnel.process.wait(timeout=5) != 0
    finally:
        tunnel.close()
