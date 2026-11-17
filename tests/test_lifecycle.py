import asyncio
from types import SimpleNamespace

import pytest
from test_engine import raw
from test_runtime import update

from craft_hunter import main
from craft_hunter.config import Config
from craft_hunter.instance import InstanceBusy, InstanceLock
from craft_hunter.storage import Store


def test_lock_rejects_second_instance_and_releases_on_exception(tmp_path):
    path = tmp_path / "hunter.lock"
    with pytest.raises(ValueError), InstanceLock(path):
        with pytest.raises(InstanceBusy), InstanceLock(path):
            pass
        raise ValueError("simulated failure")
    with InstanceLock(path):
        pass


def test_handler_registered_before_connect_can_consume_updates(tmp_path, monkeypatch):
    class Client:
        def __init__(self):
            self.handler = None

        def add_event_handler(self, handler, _):
            self.handler = handler

        def remove_event_handler(self, _):
            self.handler = None

        async def connect(self):
            assert self.handler is not None
            await self.handler(update(raw(crafted=True)))

        async def is_user_authorized(self):
            return True

        async def disconnect(self):
            pass

    async def run_monitor(self, _):
        assert len(self.store.candidates()) == 1

    monkeypatch.setattr(main, "client_for", lambda _: Client())
    monkeypatch.setattr(main.Monitor, "run", run_monitor)
    config = Config(database=str(tmp_path / "db"))
    args = SimpleNamespace(command="monitor", seconds=1, output=tmp_path / "report.json")
    asyncio.run(main.telegram_command(args, config))
    with Store(config.database) as db:
        assert len(db.candidates()) == 1
