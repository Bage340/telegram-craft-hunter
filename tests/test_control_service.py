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
    assert waits == [30] if cooldown == 0 else waits == [61]
    assert result == ({"sent": 1} if expected_attempts == 2 else {})
