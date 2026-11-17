import json

import pytest

from craft_hunter.release_layout import export_source


def project(tmp_path):
    source = tmp_path / "working"
    source.mkdir()
    (source / "pyproject.toml").write_text('[project]\nname="sample"\n')
    (source / "README.md").write_text("source")
    return source, tmp_path / "github"


def test_export_uses_allowlist_never_copies_runtime_and_preserves_git(tmp_path):
    source, target = project(tmp_path)
    (source / "data").mkdir()
    (source / "data" / "account.dpapi").write_bytes(b"private")
    (source / ".env").write_text("SECRET=private")
    (source / "docs").mkdir()
    (source / "docs" / "report.md").write_text("public report")
    (source / "docs" / "private.sqlite3").write_bytes(b"private")
    target.mkdir()
    (target / ".git").mkdir()
    (target / ".git" / "config").write_text("git settings")
    result = export_source(source, target)
    assert result["files"] == 3
    assert not (target / "data").exists() and not (target / ".env").exists()
    assert (target / ".git" / "config").read_text() == "git settings"
    assert len(json.loads((target / "SOURCE_MANIFEST.json").read_text())["sha256"]) == 3


def test_secret_match_aborts_before_mutating_export(tmp_path):
    source, target = project(tmp_path)
    (source / "README.md").write_text("oops actual-private-value")
    with pytest.raises(ValueError, match="Sensitive content"):
        export_source(source, target, secrets=("actual-private-value",))
    assert not target.exists()


def test_nested_export_and_unmanaged_target_are_refused(tmp_path):
    source, target = project(tmp_path)
    with pytest.raises(ValueError):
        export_source(source, source / "export")
    target.mkdir()
    (target / "user-notes.txt").write_text("preserve me")
    with pytest.raises(ValueError, match="Unmanaged"):
        export_source(source, target)
    assert (target / "user-notes.txt").read_text() == "preserve me"


def test_stale_managed_files_removed_but_manual_changes_are_refused(tmp_path):
    source, target = project(tmp_path)
    export_source(source, target)
    (source / "README.md").unlink()
    export_source(source, target)
    assert not (target / "README.md").exists()
    (target / "pyproject.toml").write_text("manual change")
    with pytest.raises(ValueError, match="Modified export"):
        export_source(source, target)


def test_sensitive_names_and_links_cannot_hide_in_allowed_tree(tmp_path):
    source, target = project(tmp_path)
    (source / "src").mkdir()
    (source / "src" / ".env.example").write_text("not allowed here")
    (source / "src" / "account.dpapi").write_bytes(b"private")
    artifact = source / "src" / "telegram_craft_hunter.egg-info"
    artifact.mkdir()
    (artifact / "SOURCES.txt").write_text("generated build metadata")
    export_source(source, target)
    assert not (target / "src" / ".env.example").exists()
    assert not (target / "src" / "account.dpapi").exists()
    assert not (target / "src" / "telegram_craft_hunter.egg-info").exists()


@pytest.mark.parametrize(
    "name", [".git/config", ".GIT/config", "D:outside.txt", "../outside.md", "docs/a.md:stream"]
)
def test_forged_manifest_cannot_prune_git_or_escape_export(tmp_path, name):
    source, target = project(tmp_path)
    export_source(source, target)
    (target / ".git").mkdir()
    (target / ".git" / "config").write_text("preserve Git config")
    manifest = target / "SOURCE_MANIFEST.json"
    prior = json.loads(manifest.read_text())
    prior["sha256"][name] = "0" * 64
    manifest.write_text(json.dumps(prior))
    with pytest.raises(ValueError, match="Invalid manifest"):
        export_source(source, target)
    assert (target / ".git" / "config").read_text() == "preserve Git config"


def test_repeat_export_with_relative_parent_target(tmp_path, monkeypatch):
    source, target = project(tmp_path)
    monkeypatch.chdir(source)
    export_source(".", "../github")
    assert export_source(".", "../github")["files"] == 2
