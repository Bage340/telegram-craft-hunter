import asyncio
from types import SimpleNamespace

import pytest

from craft_hunter.bot_control import ControlError
from craft_hunter.storage import Store


@pytest.mark.parametrize("cooldown,expected_attempts", [(0, 2), (3600, 1)])
def test_control_service_recovers_read_failures_without_replaying_commands(
    tmp_path, monkeypatch, cooldown, expected_attempts
):
    import craft_hunter.bot_setup as module

    now, attempts, waits = [0.0], [], []
    monkeypatch.setattr(module.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(module.time, "time", lambda: now[0])

    async def sleep(seconds):
        waits.append(seconds)
        now[0] += seconds

    monkeypatch.setattr(module.asyncio, "sleep", sleep)
    monkeypatch.setattr(module, "DedicatedBotTransport", lambda *args: SimpleNamespace(gate="gate"))

    class Panel:
        def __init__(self, *args, **kwargs):
            pass

        async def close(self):
            pass

        async def run(self, seconds, **kwargs):
            attempts.append(seconds)
            if len(attempts) == 1:
                raise ControlError("updates_unavailable")
            now[0] += seconds
            return {"sent": 1}

    monkeypatch.setattr(module, "ControlPanel", Panel)
    with Store(tmp_path / "db") as db:
        db.set_state("gate", cooldown)
        result = asyncio.run(module.serve_control(None, db, 61, data_root=tmp_path))
    assert len(attempts) == expected_attempts
    assert waits == ([30] if cooldown == 0 else [30, 30, 1])
    assert result == ({"sent": 1} if expected_attempts == 2 else {})


def test_scanner_supervisor_recovers_a_transient_crash_and_records_reason(tmp_path, monkeypatch):
    import craft_hunter.bot_setup as module

    calls, delays = [], []

    async def run(interval):
        calls.append(interval())
        if len(calls) < 3:
            raise RuntimeError("fixture")

    async def sleep(seconds):
        delays.append(seconds)

    monkeypatch.setattr(module.asyncio, "sleep", sleep)
    with Store(tmp_path / "db") as store:
        asyncio.run(module._supervise_scanner(SimpleNamespace(serve=run), store, lambda: 60))
        info = store.get_state("flipping_supervisor")
    assert calls == [60, 60, 60]
    assert delays == [5, 15]
    assert info["restarts"] == 2
    assert info["last_failure"] == "RuntimeError"
    assert info["status"] == "stopped"


def test_scanner_supervisor_stops_retrying_persistent_failures(tmp_path, monkeypatch):
    import craft_hunter.bot_setup as module

    attempts, delays = [], []

    async def run(interval):
        attempts.append(interval())
        raise ValueError("fixture")

    async def sleep(seconds):
        delays.append(seconds)

    monkeypatch.setattr(module.asyncio, "sleep", sleep)
    with Store(tmp_path / "db") as store:
        asyncio.run(module._supervise_scanner(SimpleNamespace(serve=run), store, lambda: 60))
        assert store.get_state("flipping_health")["status"] == "SCAN_FAILED_STOPPED"
    assert attempts == [60] * 4
    assert delays == [5, 15, 30]
