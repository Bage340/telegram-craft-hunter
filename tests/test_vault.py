import json
import os

import pytest
from telethon.crypto import AuthKey

from craft_hunter.vault import ProtectedSession, VaultError, load_vault, save_vault

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows user-bound DPAPI")


def test_dpapi_ciphertext_roundtrip_and_tamper_fail_closed(tmp_path):
    path = tmp_path / "secure" / "account.dpapi"
    value = {"api_id": 123, "api_hash": "a" * 32, "session": "synthetic-secret"}
    save_vault(path, value)
    assert b"synthetic-secret" not in path.read_bytes()
    assert b'"api_hash"' not in path.read_bytes()
    assert load_vault(path) == value
    data = bytearray(path.read_bytes())
    data[-10] ^= 0xFF
    path.write_bytes(data)
    with pytest.raises(VaultError):
        load_vault(path)


def test_protected_session_never_creates_plaintext_sqlite(tmp_path):
    path = tmp_path / "secure" / "account.dpapi"
    session = ProtectedSession(path, 123, "a" * 32)
    session.set_dc(2, "149.154.167.51", 443)
    session.auth_key = AuthKey(bytes(range(256)))
    session.save()
    assert not path.exists()  # incomplete authorization must not be saved
    session.enable_persistence()
    restored = ProtectedSession.from_vault(path)
    assert restored.auth_key.key == session.auth_key.key
    assert restored.dc_id == 2
    assert not list(tmp_path.rglob("*.session"))
    assert not list(tmp_path.rglob("*.sqlite*"))


def test_vault_config_and_client_do_not_fallback_to_sqlite(tmp_path):
    from craft_hunter.config import Config
    from craft_hunter.main import client_for

    path = tmp_path / "secure" / "account.dpapi"
    session = ProtectedSession(path, 123, "a" * 32)
    session.set_dc(2, "149.154.167.51", 443)
    session.auth_key = AuthKey(bytes(range(256)))
    session.enable_persistence()
    config = Config.from_env({"TG_VAULT": str(path)})
    assert config.api_id == 123
    client = client_for(config)
    assert isinstance(client.session, ProtectedSession)
    path.write_bytes(b"corrupt")
    with pytest.raises(VaultError):
        Config.from_env({"TG_VAULT": str(path), "TG_API_ID": "123", "TG_API_HASH": "a" * 32})


def test_vault_has_no_transient_login_fields(tmp_path):
    path = tmp_path / "secure" / "account.dpapi"
    session = ProtectedSession(path, 123, "a" * 32)
    session.set_dc(2, "149.154.167.51", 443)
    session.auth_key = AuthKey(bytes(range(256)))
    session.enable_persistence()
    stored = load_vault(path)
    assert set(stored) == {"version", "api_id", "api_hash", "session", "update_states"}
    assert "password" not in json.dumps(stored)


def test_failed_persist_does_not_enable_later_unexpected_save(tmp_path, monkeypatch):
    path = tmp_path / "secure" / "account.dpapi"
    session = ProtectedSession(path, 123, "a" * 32)
    session.set_dc(2, "149.154.167.51", 443)
    session.auth_key = AuthKey(bytes(range(256)))

    def refuse(*_):
        raise VaultError("simulated disk failure")

    monkeypatch.setattr("craft_hunter.vault.save_vault", refuse)
    with pytest.raises(VaultError):
        session.enable_persistence()
    assert session._persist_enabled is False


def test_update_cursor_survives_protected_session_restart(tmp_path):
    from datetime import UTC, datetime

    from telethon import types

    path = tmp_path / "secure" / "account.dpapi"
    session = ProtectedSession(path, 123, "a" * 32)
    session.set_dc(2, "149.154.167.51", 443)
    session.auth_key = AuthKey(bytes(range(256)))
    session.set_update_state(
        0, types.updates.State(pts=45, qts=2, seq=8, unread_count=0, date=datetime.now(UTC))
    )
    session.enable_persistence()
    assert ProtectedSession.from_vault(path).get_update_state(0).pts == 45
