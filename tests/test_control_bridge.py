from dataclasses import replace

from craft_hunter.config import Config
from craft_hunter.storage import Store


def test_monitor_uses_persisted_panel_interval_and_rejects_corruption(tmp_path):
    from craft_hunter.runtime import Monitor

    control = tmp_path / "control.db"
    with Store(control) as db:
        db.set_state("poll_interval_seconds", 60)
    with Store(tmp_path / "hunter.db") as db:
        monitor = Monitor(replace(Config(), control_database=str(control)), db, None)
        monitor.refresh_settings()
        assert monitor.scanner.interval == 60
        with Store(control) as settings:
            settings.set_state("poll_interval_seconds", 2)
        monitor.refresh_settings()
        assert monitor.scanner.interval == 30


def test_dedicated_vault_config_needs_no_plaintext_token():
    c = Config.from_env({"NOTIFY_ENABLED": "true", "BOT_VAULT": "test.dpapi"})
    assert c.notify and c.bot_vault == "test.dpapi" and not c.bot_token
