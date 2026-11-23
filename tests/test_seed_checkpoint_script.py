import asyncio
import importlib.util
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from telethon import types

from craft_hunter.config import Config


@pytest.mark.parametrize(
    "config,channel",
    [(Config(), "tonnel_chat_ru"), (Config(vault="protected"), "private_unverified")],
)
def test_seed_requires_vault_and_verified_source_before_side_effects(monkeypatch, config, channel):
    folder = Path(__file__).parents[1] / "scripts"
    monkeypatch.syspath_prepend(str(folder))
    spec = importlib.util.spec_from_file_location(
        "seed_probe", folder / "seed_profile_checkpoint.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(
        module, "_fresh_path", lambda *a: pytest.fail("No path mutation"), raising=False
    )
    with pytest.raises(ValueError):
        asyncio.run(module.run(config, channel=channel, database="unused"))


@pytest.mark.parametrize("positive", [True, False])
def test_seed_checkpoint_only_after_actual_owned_positive_selection(
    monkeypatch, tmp_path, positive
):
    from test_profile_hunt import raw

    folder = Path(__file__).parents[1] / "scripts"
    monkeypatch.syspath_prepend(str(folder))
    spec = importlib.util.spec_from_file_location(
        "seed_flow", folder / "seed_profile_checkpoint.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    path = tmp_path / "seed.sqlite3"
    monkeypatch.setattr(module, "_fresh_path", lambda *a: path)
    monkeypatch.setattr(module, "restrict_directory", lambda *a: None)

    async def noop():
        pass

    monkeypatch.setattr(
        module, "client_for", lambda *a, **k: SimpleNamespace(connect=noop, disconnect=noop)
    )

    async def observer(*a, **k):
        return {"id": 1}

    monkeypatch.setattr(module, "read_observer", observer)
    monkeypatch.setattr(module, "observer_is_current", lambda *a, **k: True)
    peer = types.InputPeerUser(2, 22)

    async def source(*a):
        return [peer]

    async def select(*a):
        page = SimpleNamespace(gifts=[{"gift": raw(1)}], count=1, next_offset=None)
        return ([(1, peer)], {2: (page, time.time(), time.monotonic())}) if positive else ([], {})

    monkeypatch.setattr(module, "_source", source)
    monkeypatch.setattr(module, "_select", select)
    written = []

    def save(store, hunt, *, observer):
        assert observer == 1 and hunt.entries[2]["Example-1"].raw["owner_id"]["user_id"] == 2
        written.append(True)

    monkeypatch.setattr(module, "save", save)
    result = asyncio.run(
        module.run(
            Config(vault=str(tmp_path / "vault"), database=str(tmp_path / "main")),
            channel="tonnel_chat_ru",
            database=str(path),
        )
    )
    assert result["status"] == ("seed_checkpoint_written" if positive else "no_supported_inputs")
    assert bool(written) == positive and result["database_check"] == "ok"
