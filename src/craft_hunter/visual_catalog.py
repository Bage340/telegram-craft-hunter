"""Offline thumbnail palettes and persisted lookup; no media/network on the hot path."""

import hashlib
import io
import json
import math
import os
import tempfile
import warnings
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from pathlib import Path

from .valuation import PairKey, Palette, PaletteThresholds, VisualMatch, precompute_palette_match

LIMITATIONS = (
    "model_thumbnail_only",
    "opaque_background_not_segmented",
    "backdrop_center_edge_only",
    "backdrop_pattern_and_symbol_excluded",
    "visual_confidence_uncalibrated",
    "no_price_premium_inferred",
)


def _finite(value: object) -> bool:
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


@dataclass(frozen=True)
class ManifestEntry:
    collection_id: str
    model_id: str
    backdrop_id: str
    source_slug: str
    observed_at: float
    model_image_path: str
    center_color: int
    edge_color: int

    @property
    def key(self) -> PairKey:
        return self.collection_id, self.model_id, self.backdrop_id


def load_manifest(rows: list[dict]) -> tuple[ManifestEntry, ...]:
    """Validate a caller-supplied list; no paths are opened here."""
    if not isinstance(rows, list):
        raise ValueError("Manifest must be a list of objects")
    entries, keys = [], set()
    for row in rows:
        if not isinstance(row, dict) or set(row) != set(ManifestEntry.__dataclass_fields__):
            raise ValueError("Invalid manifest fields")
        entry = ManifestEntry(**row)
        if (
            any(
                not isinstance(v, str) or not v.strip()
                for v in (
                    entry.collection_id,
                    entry.model_id,
                    entry.backdrop_id,
                    entry.source_slug,
                    entry.model_image_path,
                )
            )
            or not _finite(entry.observed_at)
            or entry.observed_at < 0
            or any(
                type(v) is not int or not 0 <= v <= 0xFFFFFF
                for v in (entry.center_color, entry.edge_color)
            )
        ):
            raise ValueError("Invalid manifest identity, time, path or RGB color")
        if entry.key in keys:
            raise ValueError("Duplicate collection/model/backdrop identity")
        keys.add(entry.key)
        entries.append(entry)
    return tuple(entries)


@dataclass(frozen=True)
class CatalogEntry(ManifestEntry):
    image_sha256: str
    model_palette: Palette | None
    backdrop_palette: Palette
    match: VisualMatch
    unknown_reasons: tuple[str, ...]
    limitations: tuple[str, ...] = LIMITATIONS
    retained_foreground_fraction: float = 0.0


def _backdrop(entry: ManifestEntry) -> Palette:
    colors = tuple(
        ((color >> 16) & 255, (color >> 8) & 255, color & 255)
        for color in (entry.center_color, entry.edge_color)
    )
    return Palette(
        colors,
        (0.5, 0.5),
        hashlib.sha256(bytes(sum(colors, ()))).hexdigest(),
        f"caller-manifest/{entry.source_slug}/backdrop-center-edge",
        entry.observed_at,
    )


def _model_palette(
    entry: ManifestEntry,
    root: Path,
    max_pixels: int,
    max_file_bytes: int,
) -> tuple[Palette | None, str, float, tuple[str, ...]]:
    path = Path(entry.model_image_path)
    path = (root / path).resolve() if not path.is_absolute() else path.resolve()
    if not path.is_relative_to(root):
        return None, "", 0, ("media_outside_root",)
    try:
        if path.stat().st_size > max_file_bytes:
            return None, "", 0, ("media_bytes_exceeded",)
        with path.open("rb") as stream:
            payload = stream.read(max_file_bytes + 1)
    except FileNotFoundError:
        return None, "", 0, ("media_missing",)
    except OSError:
        return None, "", 0, ("media_read_error",)
    if len(payload) > max_file_bytes:
        return None, "", 0, ("media_bytes_exceeded",)
    digest = hashlib.sha256(payload).hexdigest()
    try:
        from PIL import Image, UnidentifiedImageError
    except ImportError:
        return None, digest, 0, ("pillow_unavailable",)
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(payload)) as image:
                if image.width * image.height > max_pixels:
                    return None, digest, 0, ("media_pixels_exceeded",)
                first_frame = getattr(image, "n_frames", 1) > 1
                rgba = image.convert("RGBA")
                # RGB bins of width 32 bound memory to 512 buckets. Alpha weights
                # reject invisible pixels and reduce antialiasing-edge influence.
                bins: dict[tuple[int, int, int], list[int]] = {}
                pixels = (
                    rgba.get_flattened_data()
                    if hasattr(rgba, "get_flattened_data")
                    else rgba.getdata()
                )
                for r, g, b, alpha in pixels:
                    if alpha == 0:
                        continue
                    bucket = bins.setdefault((r // 32, g // 32, b // 32), [0, 0, 0, 0])
                    for index, value in enumerate((r, g, b, 1)):
                        bucket[index] += value * alpha
    except (
        UnidentifiedImageError,
        OSError,
        ValueError,
        Image.DecompressionBombWarning,
        Image.DecompressionBombError,
    ):
        return None, digest, 0, ("media_decode_error",)
    if not bins:
        return None, digest, 0, ("foreground_missing",)
    dominant = sorted(bins.values(), key=lambda values: (-values[3], tuple(values[:3])))[:8]
    retained = sum(values[3] for values in dominant)
    total = sum(values[3] for values in bins.values())
    palette = Palette(
        tuple(tuple(round(value / values[3]) for value in values[:3]) for values in dominant),
        tuple(values[3] / retained for values in dominant),
        digest,
        f"caller-manifest/{entry.source_slug}/model-thumbnail",
        entry.observed_at,
    )
    notes = ("first_frame_only",) if first_frame else ()
    return palette, digest, retained / total, notes


def _match(
    model: Palette | None,
    backdrop: Palette,
    thresholds: PaletteThresholds | None,
    entry: ManifestEntry,
    digest: str,
) -> VisualMatch:
    if model is not None and thresholds is not None:
        return precompute_palette_match(model, backdrop, thresholds)
    return VisualMatch(
        image_hash=digest,
        source=f"caller-manifest/{entry.source_slug}/uncalibrated-thumbnail",
        reviewed_at=entry.observed_at,
    )


def build_catalog(
    manifest: list[dict],
    *,
    media_root: str | Path,
    thresholds: PaletteThresholds | None = None,
    max_pixels: int = 4_000_000,
    max_file_bytes: int = 10_000_000,
) -> "VisualCatalog":
    """Build solely from explicit media and identity evidence; defaults never grade."""
    for limit in (max_pixels, max_file_bytes):
        if type(limit) is not int or limit < 1:
            raise ValueError("Media limits must be positive integers")
    entries = load_manifest(manifest)
    root = Path(media_root).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Explicit media root must be a directory")
    results = []
    for entry in entries:
        model, digest, retained, reasons = _model_palette(entry, root, max_pixels, max_file_bytes)
        backdrop = _backdrop(entry)
        if thresholds is None:
            reasons += ("calibration_missing",)
        results.append(
            CatalogEntry(
                **asdict(entry),
                image_sha256=digest,
                model_palette=model,
                backdrop_palette=backdrop,
                match=_match(model, backdrop, thresholds, entry, digest),
                unknown_reasons=reasons,
                retained_foreground_fraction=retained,
            )
        )
    return VisualCatalog(tuple(results), thresholds)


def _palette(data: Mapping) -> Palette:
    palette = Palette(
        colors=tuple(tuple(color) for color in data["colors"]),
        weights=tuple(data["weights"]),
        image_hash=data["image_hash"],
        source=data["source"],
        observed_at=data["observed_at"],
    )
    if (
        not palette.colors
        or len(palette.colors) > 8
        or len(palette.colors) != len(palette.weights)
        or any(
            len(c) != 3 or any(type(v) is not int or not 0 <= v <= 255 for v in c)
            for c in palette.colors
        )
        or any(not _finite(w) or w <= 0 for w in palette.weights)
        or not math.isclose(sum(palette.weights), 1, abs_tol=1e-6)
        or not _finite(palette.observed_at)
        or not isinstance(palette.source, str)
        or not palette.source.strip()
        or not isinstance(palette.image_hash, str)
        or len(palette.image_hash) != 64
        or any(c not in "0123456789abcdef" for c in palette.image_hash)
    ):
        raise ValueError("Invalid persisted palette")
    return palette


@dataclass(frozen=True)
class VisualCatalog:
    entries: tuple[CatalogEntry, ...]
    thresholds: PaletteThresholds | None = None

    def lookup(self) -> dict[PairKey, VisualMatch]:
        return {entry.key: entry.match for entry in self.entries}

    def save(self, path: str | Path) -> None:
        """Replace one explicitly selected JSON file atomically; preserve old on failure."""
        destination = Path(path)
        payload = json.dumps({"version": 1, **asdict(self)}, ensure_ascii=False, allow_nan=False)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=destination.parent,
                prefix=f".{destination.name}.",
                suffix=".tmp",
                delete=False,
            ) as stream:
                temporary = Path(stream.name)
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, destination)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    @classmethod
    def load(cls, path: str | Path) -> "VisualCatalog":
        """Load precomputed palettes/matches without Pillow or opening model paths."""
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            if data["version"] != 1:
                raise ValueError("Unsupported visual catalog version")
            thresholds = PaletteThresholds(**data["thresholds"]) if data["thresholds"] else None
            rows = data["entries"]
            manifest = load_manifest(
                [{name: row[name] for name in ManifestEntry.__dataclass_fields__} for row in rows]
            )
            entries = []
            for row, entry in zip(rows, manifest, strict=True):
                model = _palette(row["model_palette"]) if row["model_palette"] else None
                backdrop = _palette(row["backdrop_palette"])
                digest = row["image_sha256"]
                match = VisualMatch(**row["match"])
                retained = row["retained_foreground_fraction"]
                if (
                    not isinstance(digest, str)
                    or (
                        digest
                        and (len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest))
                    )
                    or (model and model.image_hash != digest)
                    or (
                        model
                        and (
                            model.source != f"caller-manifest/{entry.source_slug}/model-thumbnail"
                            or model.observed_at != entry.observed_at
                        )
                    )
                    or not _finite(retained)
                    or not 0 <= retained <= 1
                    or (model is not None and retained <= 0)
                    or backdrop != _backdrop(entry)
                    or match != _match(model, backdrop, thresholds, entry, digest)
                    or not isinstance(row["unknown_reasons"], list)
                    or not all(isinstance(v, str) for v in row["unknown_reasons"])
                    or tuple(row["limitations"]) != LIMITATIONS
                ):
                    raise ValueError("Inconsistent persisted visual evidence")
                entries.append(
                    CatalogEntry(
                        **asdict(entry),
                        image_sha256=digest,
                        model_palette=model,
                        backdrop_palette=backdrop,
                        match=match,
                        unknown_reasons=tuple(row["unknown_reasons"]),
                        limitations=tuple(row["limitations"]),
                        retained_foreground_fraction=retained,
                    )
                )
            return cls(tuple(entries), thresholds)
        except (KeyError, TypeError, AttributeError, OverflowError) as exc:
            raise ValueError("Invalid visual catalog structure") from exc
