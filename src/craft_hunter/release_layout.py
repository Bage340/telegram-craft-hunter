"""Allowlisted source export; runtime data and Git metadata never come from development."""

import argparse
import hashlib
import json
import os
import re
from pathlib import Path, PurePosixPath, PureWindowsPath

ROOT_FILES = {
    "AGENTS.md",
    ".gitattributes",
    "pyproject.toml",
    "requirements.lock",
    "requirements-runtime.lock",
    "README.md",
    "CHANGELOG.md",
    ".env.example",
    ".gitignore",
    "START_LOGIN.cmd",
    "START_QR_LOGIN.cmd",
}
TREES = {"src", "tests", "scripts", "docs", ".github"}
EXTENSIONS = {".py", ".md", ".html", ".toml", ".yml", ".yaml", ".cmd", ".ps1", ".txt"}
MANIFEST = "SOURCE_MANIFEST.json"
GENERATED_DIRS = {"__pycache__", "data", "build", "dist", "node_modules"}


def _generated_directory(name: str) -> bool:
    return name in GENERATED_DIRS or name.endswith((".egg-info", ".dist-info"))


def _hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _linked(path: Path) -> bool:
    return path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction())


def _managed_name(name: object) -> bool:
    if not isinstance(name, str) or not name or any(ord(c) < 32 for c in name):
        return False
    if "\\" in name or ":" in name or PureWindowsPath(name).drive:
        return False
    path = PurePosixPath(name)
    if (
        path.is_absolute()
        or path.as_posix() != name
        or any(
            p in {".", ".."} or p.casefold() == ".git" or p.endswith((".", " ")) for p in path.parts
        )
        or any(_generated_directory(p) for p in path.parts)
    ):
        return False
    return name in ROOT_FILES or (
        len(path.parts) >= 2
        and path.parts[0] in TREES
        and path.suffix in EXTENSIONS
        and all(not p.startswith(".") for p in path.parts[1:])
    )


def _source_files(root: Path):
    for name in sorted(ROOT_FILES):
        path = root / name
        if path.is_file() and not _linked(path):
            yield path
    for tree in sorted(TREES):
        folder = root / tree
        if not folder.exists():
            continue
        if _linked(folder):
            raise ValueError("Source links are not exportable")
        for current, dirs, files in os.walk(folder, followlinks=False):
            dirs[:] = [d for d in dirs if not _generated_directory(d) and not d.startswith(".")]
            if any(_linked(Path(current) / d) for d in dirs):
                raise ValueError("Source links are not exportable")
            for name in sorted(files):
                path = Path(current) / name
                if _linked(path):
                    raise ValueError("Source links are not exportable")
                if path.suffix in EXTENSIONS and not name.startswith("."):
                    yield path


def export_source(source, target, *, secrets=()):
    """Preflight the complete export before touching an existing managed checkout.

    Existing unexpected files or modified exported files require explicit local
    reconciliation. Only unchanged files in our previous manifest can be pruned.
    """
    source, target = Path(source).resolve(), Path(target).absolute()
    if _linked(target):
        raise ValueError("Export target must not be a link")
    resolved = target.resolve()
    if resolved == source or source in resolved.parents or resolved in source.parents:
        raise ValueError("Source and target must be separate directories")
    target = resolved
    payload = {}
    needles = tuple(s.encode() for s in secrets if isinstance(s, str) and len(s) >= 8)
    for path in _source_files(source):
        data = path.read_bytes()
        if any(secret in data for secret in needles):
            raise ValueError(
                "Sensitive content in source export: " + path.relative_to(source).as_posix()
            )
        payload[path.relative_to(source).as_posix()] = data
    prior = {}
    manifest = target / MANIFEST
    if _linked(manifest):
        raise ValueError("Invalid manifest link")
    if manifest.exists():
        prior = json.loads(manifest.read_text(encoding="utf-8"))["sha256"]
        if not isinstance(prior, dict):
            raise ValueError("Invalid source manifest")
    for name, digest in prior.items():
        if (
            not _managed_name(name)
            or not isinstance(digest, str)
            or not re.fullmatch(r"[0-9a-f]{64}", digest)
        ):
            raise ValueError("Invalid manifest entry")
    if target.exists():
        for current, dirs, files in os.walk(target, followlinks=False):
            if Path(current) == target:
                dirs[:] = [d for d in dirs if d.casefold() != ".git"]
            if any(_linked(Path(current) / d) for d in dirs):
                raise ValueError("Export target links are forbidden")
            for name in files:
                path = Path(current) / name
                relative = path.relative_to(target).as_posix()
                if _linked(path):
                    raise ValueError("Export target links are forbidden")
                if relative == MANIFEST:
                    continue
                if relative not in prior:
                    raise ValueError("Unmanaged export file: " + relative)
                if _hash(path.read_bytes()) != prior[relative]:
                    raise ValueError("Modified export file: " + relative)
    # Resolve again before pruning, including a missing file's existing parents.
    for name in prior:
        path = target / name
        if target not in path.resolve().parents:
            raise ValueError("Invalid manifest path")
    target.mkdir(parents=True, exist_ok=True)
    for name in prior.keys() - payload.keys():
        path = target / name
        if path.is_file():
            path.unlink()
    for name, data in payload.items():
        path = target / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists() or path.read_bytes() != data:
            temporary = path.with_name(path.name + ".export-tmp")
            temporary.write_bytes(data)
            temporary.replace(path)
    hashes = {name: _hash(data) for name, data in sorted(payload.items())}
    manifest.write_text(json.dumps({"sha256": hashes}, indent=2) + "\n", encoding="utf-8")
    return {"files": len(payload), "bytes": sum(map(len, payload.values()))}


def private_secrets(root: Path):
    """Decrypt only this project's known vaults locally; never return values to logs."""
    from .bot_setup import load_identity
    from .market_credentials import load_key
    from .vault import load_vault

    values = []
    account = root / "data/secure-local/account.dpapi"
    if account.exists():
        payload = load_vault(account)
        values.extend((payload["api_hash"], payload["session"]))
    bot = root / "data/secure-bot/bot.dpapi"
    if bot.exists():
        values.append(load_identity(bot).token)
    market = root / "data/secure-market/portals.dpapi"
    if market.exists():
        from dotenv import dotenv_values

        settings = dotenv_values(root / "data/secure-market/market.env")
        values.append(load_key(market, owner_id=int(settings["PORTALS_OWNER_ID"])).token)
    swift = root / "data/secure-market/swift-partner-trial.dpapi"
    if swift.exists():
        from .swift_probe import load_trial

        values.append(load_trial(swift).token)
    return tuple(values)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--target", type=Path, required=True)
    args = parser.parse_args()
    result = export_source(args.source, args.target, secrets=private_secrets(args.source))
    print(json.dumps(result))


if __name__ == "__main__":
    main()
