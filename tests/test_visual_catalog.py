"""Small generated image fixtures; these do not count as a real gift catalog."""

import builtins
import hashlib
import json

import pytest

from craft_hunter.valuation import PaletteThresholds
from craft_hunter.visual_catalog import VisualCatalog, build_catalog, load_manifest


@pytest.fixture
def image_module():
    return pytest.importorskip("PIL.Image")


def manifest(path="model.png", **changes):
    row = {
        "collection_id": "collection",
        "model_id": "model",
        "backdrop_id": "backdrop",
        "source_slug": "Gift-777",
        "observed_at": 1800000000.0,
        "model_image_path": path,
        "center_color": 0xFF0000,
        "edge_color": 0xFF0000,
    }
    row.update(changes)
    return [row]


def test_transparent_pixels_are_ignored_and_partial_alpha_is_weighted(tmp_path, image_module):
    image = image_module.new("RGBA", (4, 1))
    image.putdata([(255, 0, 0, 255), (255, 0, 0, 255), (0, 0, 255, 128), (0, 255, 0, 0)])
    path = tmp_path / "model.png"
    image.save(path)
    catalog = build_catalog(manifest(), media_root=tmp_path)
    (entry,) = catalog.entries
    assert entry.image_sha256 == hashlib.sha256(path.read_bytes()).hexdigest()
    assert entry.model_palette.colors == ((255, 0, 0), (0, 0, 255))
    assert entry.model_palette.weights == pytest.approx((510 / 638, 128 / 638))
    assert entry.model_palette.source.endswith("Gift-777/model-thumbnail")
    assert entry.match.grade == "UNKNOWN" and entry.match.confidence == 0
    assert "calibration_missing" in entry.unknown_reasons
    assert catalog.lookup()[("collection", "model", "backdrop")].image_hash == entry.image_sha256


def test_explicit_thresholds_are_named_and_never_invent_confidence(tmp_path, image_module):
    image_module.new("RGB", (2, 2), (255, 0, 0)).save(tmp_path / "model.png")
    thresholds = PaletteThresholds(0.01, 0.05, 0.1, "offline fixture calibration only")
    (entry,) = build_catalog(manifest(), media_root=tmp_path, thresholds=thresholds).entries
    assert entry.match.grade == "HIGH" and entry.match.distance == pytest.approx(0)
    assert entry.match.confidence == 0
    assert "offline fixture calibration only" in entry.match.source
    assert entry.backdrop_palette.colors == ((255, 0, 0), (255, 0, 0))
    assert entry.backdrop_palette.weights == (0.5, 0.5)


@pytest.mark.parametrize(
    "changes",
    [
        {"collection_id": ""},
        {"model_id": " "},
        {"source_slug": ""},
        {"observed_at": float("nan")},
        {"observed_at": True},
        {"center_color": -1},
        {"edge_color": 0x1000000},
        {"center_color": True},
    ],
)
def test_bad_manifest_identity_time_and_colors_are_rejected(changes):
    with pytest.raises(ValueError):
        load_manifest(manifest(**changes))


def test_duplicate_lookup_identity_is_rejected_before_any_media_read(tmp_path):
    rows = manifest() * 2
    with pytest.raises(ValueError, match="Duplicate"):
        build_catalog(rows, media_root=tmp_path)


def test_missing_and_outside_root_media_are_unknown_without_path_escape(tmp_path):
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"untrusted contents")
    root = tmp_path / "media"
    root.mkdir()
    for path, reason in [
        ("missing.png", "media_missing"),
        ("../outside.png", "media_outside_root"),
    ]:
        (entry,) = build_catalog(manifest(path), media_root=root).entries
        assert entry.model_palette is None and entry.match.grade == "UNKNOWN"
        assert reason in entry.unknown_reasons


def test_file_byte_limit_applies_before_decoding(tmp_path):
    (tmp_path / "model.png").write_bytes(b"x" * 101)
    (entry,) = build_catalog(manifest(), media_root=tmp_path, max_file_bytes=100).entries
    assert "media_bytes_exceeded" in entry.unknown_reasons


def test_header_pixel_limit_blocks_oversized_images(tmp_path, image_module):
    image_module.new("RGB", (11, 10), (255, 0, 0)).save(tmp_path / "model.png")
    (entry,) = build_catalog(manifest(), media_root=tmp_path, max_pixels=100).entries
    assert entry.model_palette is None
    assert "media_pixels_exceeded" in entry.unknown_reasons


def test_malformed_and_all_transparent_media_fail_closed(tmp_path, image_module):
    (tmp_path / "model.png").write_bytes(b"not a PNG")
    (entry,) = build_catalog(manifest(), media_root=tmp_path).entries
    assert "media_decode_error" in entry.unknown_reasons
    image_module.new("RGBA", (2, 2), (255, 0, 0, 0)).save(tmp_path / "model.png")
    (entry,) = build_catalog(manifest(), media_root=tmp_path).entries
    assert "foreground_missing" in entry.unknown_reasons


def test_atomic_catalog_roundtrip_keeps_evidence_without_reopening_images(tmp_path, image_module):
    image_module.new("RGB", (2, 2), (255, 0, 0)).save(tmp_path / "model.png")
    catalog = build_catalog(manifest(), media_root=tmp_path)
    path = tmp_path / "lookup.json"
    catalog.save(path)
    (tmp_path / "model.png").unlink()
    restored = VisualCatalog.load(path)
    assert restored == catalog
    assert restored.lookup()[("collection", "model", "backdrop")].grade == "UNKNOWN"
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["version"] == 1
    assert payload["entries"][0]["source_slug"] == "Gift-777"
    assert "model_thumbnail_only" in payload["entries"][0]["limitations"]


def test_failed_atomic_replace_preserves_previous_catalog(tmp_path, monkeypatch):
    path = tmp_path / "lookup.json"
    path.write_text("previous content", encoding="utf-8")

    def fail_replace(*args):
        raise OSError("offline replace failure")

    monkeypatch.setattr("craft_hunter.visual_catalog.os.replace", fail_replace)
    catalog = build_catalog(manifest(), media_root=tmp_path)
    with pytest.raises(OSError, match="offline replace failure"):
        catalog.save(path)
    assert path.read_text(encoding="utf-8") == "previous content"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["lookup.json"]


def test_load_rejects_duplicate_entries_and_invalid_palettes(tmp_path, image_module):
    image_module.new("RGB", (2, 2), (255, 0, 0)).save(tmp_path / "model.png")
    path = tmp_path / "lookup.json"
    build_catalog(manifest(), media_root=tmp_path).save(path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["entries"] *= 2
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError):
        VisualCatalog.load(path)
    payload["entries"] = payload["entries"][:1]
    payload["entries"][0]["model_palette"]["weights"] = [-1]
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError):
        VisualCatalog.load(path)


def test_invalid_limits_are_rejected_even_when_media_is_missing(tmp_path):
    for changes in [{"max_pixels": 0}, {"max_file_bytes": -1}, {"max_pixels": True}]:
        with pytest.raises(ValueError):
            build_catalog(manifest(), media_root=tmp_path, **changes)


def test_pillow_is_optional_and_absence_is_explicit(tmp_path, monkeypatch):
    (tmp_path / "model.png").write_bytes(b"offline media bytes")
    original_import = builtins.__import__

    def without_pillow(name, *args, **kwargs):
        if name == "PIL":
            raise ImportError("optional Pillow is unavailable")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", without_pillow)
    (entry,) = build_catalog(manifest(), media_root=tmp_path).entries
    assert "pillow_unavailable" in entry.unknown_reasons
    assert entry.image_sha256 == hashlib.sha256(b"offline media bytes").hexdigest()
    assert entry.match.grade == "UNKNOWN"


def test_load_rejects_palette_source_identity_mismatch(tmp_path, image_module):
    image_module.new("RGB", (2, 2), (255, 0, 0)).save(tmp_path / "model.png")
    path = tmp_path / "lookup.json"
    build_catalog(manifest(), media_root=tmp_path).save(path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["entries"][0]["model_palette"]["source"] = "different gift source"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="Inconsistent"):
        VisualCatalog.load(path)
