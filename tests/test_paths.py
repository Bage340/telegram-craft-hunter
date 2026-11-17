import pytest

from craft_hunter.paths import project_root


def test_installed_root_can_be_explicit_without_changing_global_settings(monkeypatch, tmp_path):
    monkeypatch.setenv("HUNTER_HOME", str(tmp_path))
    assert project_root() == tmp_path.resolve()


def test_relative_root_is_rejected(monkeypatch):
    monkeypatch.setenv("HUNTER_HOME", "relative-data")
    with pytest.raises(ValueError):
        project_root()
