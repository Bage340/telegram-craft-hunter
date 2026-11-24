"""Pure local trait classification and evidence-gated paper valuation.

No network, image decoding, session access, orders or inferred monetary premiums.
"""

import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from itertools import groupby
from types import MappingProxyType
from typing import Literal

VisualGrade = Literal["HIGH", "MEDIUM", "LOW", "COMBO", "NONE", "UNKNOWN"]
TradeTier = Literal["T1", "T2", "T3"]
PairKey = tuple[str, str, str]


@dataclass(frozen=True)
class SemanticNumber:
    category: str
    culture: str
    source: str
    reviewed_at: str
    confidence: float
    expires_at: float | None = None


_SEMANTIC_SOURCE = "user specification 2026-11-16 / master plan v1.3 section 33.2"
DEFAULT_SEMANTIC_NUMBERS: Mapping[int, SemanticNumber] = MappingProxyType(
    {
        n: SemanticNumber(
            "collector-reference", "context-dependent", _SEMANTIC_SOURCE, "2026-11-16", 1.0
        )
        for n in (8, 69, 88, 168, 322, 404, 420, 520, 911, 1337, 1688)
    }
)


@dataclass(frozen=True)
class NumberFeatures:
    valid: bool
    labels: tuple[str, ...] = ()
    pattern_class: str = "UNKNOWN"
    digits_count: int | None = None
    repeated_digit: int | None = None
    trailing_zeros: int = 0
    low_mint_band: str | None = None
    semantic: SemanticNumber | None = None


def classify_number(
    number: object,
    semantic_catalog: Mapping[int, SemanticNumber] = DEFAULT_SEMANTIC_NUMBERS,
    *,
    now: float | None = None,
) -> NumberFeatures:
    """Classify an official positive integer; ranks are research priority, not money."""
    if type(number) is not int or number <= 0:
        return NumberFeatures(False)
    try:
        digits = str(number)
    except ValueError:
        return NumberFeatures(False)
    size, labels = len(digits), []
    repdigit = len(set(digits)) == 1
    if size == 1:
        labels.append("SINGLE_DIGIT")
    if number == 1:
        labels.append("FIRST_MINT")
    if size == 2:
        labels.append("TWO_DIGIT")
    if repdigit:
        labels.append("REPDIGIT")
    if size >= 3 and digits == digits[::-1]:
        labels.append("PALINDROME")
    zeros = size - len(digits.rstrip("0"))
    if zeros:
        labels.append("ROUND_NUMBER")
        prefix = digits[:-zeros]
        if prefix == "1":
            labels.append("POWER_OF_TEN")
        if len(set(prefix)) == 1:
            labels.append("REPEATED_DIGITS_PLUS_ZEROS")
    if size >= 2:
        differences = [int(b) - int(a) for a, b in zip(digits, digits[1:], strict=False)]
        if all(d == 1 for d in differences):
            labels.append("ASCENDING_SEQUENCE")
        if all(d == -1 for d in differences):
            labels.append("DESCENDING_SEQUENCE")
    if not repdigit:
        if size >= 4 and size % 2 == 0 and digits == digits[:2] * (size // 2):
            labels.append("ALTERNATING")
        if any(
            digits == digits[:k] * (size // k) for k in range(2, size // 2 + 1) if size % k == 0
        ):
            labels.append("REPEATED_BLOCK")
        groups = [len(list(g)) for _, g in groupby(digits)]
        if len(groups) >= 2 and min(groups) >= 2 and len(set(groups)) == 1:
            labels.append("GROUP_REPEAT")
    semantic = semantic_catalog.get(number)
    if semantic and semantic.expires_at is not None:
        if now is None or semantic.expires_at <= now:
            semantic = None
    if semantic and semantic.source and semantic.reviewed_at:
        labels.append("MEANINGFUL_NUMBER")
    else:
        semantic = None
    band = "1-9" if size == 1 else "10-99" if size == 2 else "100-999" if size == 3 else None
    if band:
        labels.append("LOW_MINT")
    if repdigit:
        rank = "N-S"
    elif zeros or semantic or ("REPEATED_BLOCK" in labels and "ALTERNATING" not in labels):
        rank = "N-A"
    elif any(label in labels for label in ("PALINDROME", "ALTERNATING", "GROUP_REPEAT")):
        rank = "N-B"
    elif band or any(label.endswith("SEQUENCE") for label in labels):
        rank = "N-C"
    else:
        rank = "N-D"
    return NumberFeatures(
        True, tuple(labels), rank, size, int(digits[0]) if repdigit else None, zeros, band, semantic
    )


@dataclass(frozen=True)
class Palette:
    """Offline foreground RGB palette; transparency/UI must already be excluded."""

    colors: tuple[tuple[int, int, int], ...]
    weights: tuple[float, ...]
    image_hash: str
    source: str
    observed_at: float


@dataclass(frozen=True)
class PaletteThresholds:
    high: float
    medium: float
    low: float
    calibration_source: str

    def __post_init__(self):
        if not (0 <= self.high < self.medium < self.low and math.isfinite(self.low)):
            raise ValueError("Require finite ordered OKLab thresholds")
        if not self.calibration_source.strip():
            raise ValueError("Palette thresholds require a calibration source")


@dataclass(frozen=True)
class VisualMatch:
    grade: VisualGrade = "UNKNOWN"
    confidence: float = 0.0
    image_hash: str = ""
    source: str = ""
    reviewed_at: float | None = None
    distance: float | None = None

    @property
    def is_monochrome(self) -> bool:
        return self.grade in {"HIGH", "MEDIUM", "LOW"}


def _oklab(rgb: tuple[int, int, int]) -> tuple[float, float, float]:
    channels = [v / 255 for v in rgb]
    r, g, b = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in channels]
    light = (0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b) ** (1 / 3)
    m = (0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b) ** (1 / 3)
    s = (0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b) ** (1 / 3)
    return (
        0.2104542553 * light + 0.7936177850 * m - 0.0040720468 * s,
        1.9779984951 * light - 2.4285922050 * m + 0.4505937099 * s,
        0.0259040371 * light + 0.7827717662 * m - 0.8086757660 * s,
    )


def _valid_palette(palette: Palette | None) -> bool:
    return bool(
        palette
        and palette.image_hash
        and palette.source
        and palette.colors
        and len(palette.colors) == len(palette.weights)
        and all(
            len(c) == 3 and all(type(v) is int and 0 <= v <= 255 for v in c) for c in palette.colors
        )
        and all(math.isfinite(w) and w > 0 for w in palette.weights)
        and math.isclose(sum(palette.weights), 1.0, abs_tol=1e-6)
        and math.isfinite(palette.observed_at)
    )


def precompute_palette_match(
    model: Palette | None, backdrop: Palette | None, thresholds: PaletteThresholds | None
) -> VisualMatch:
    """Offline weighted perceptual distance; requires explicitly calibrated boundaries."""
    if thresholds is None or not _valid_palette(model) or not _valid_palette(backdrop):
        return VisualMatch()
    # The guard establishes both non-optional palettes before conversion.
    assert model is not None and backdrop is not None
    foreground = [_oklab(c) for c in model.colors]
    background = [_oklab(c) for c in backdrop.colors]
    distance = sum(
        weight
        * sum(bw * math.dist(c, bc) for bc, bw in zip(background, backdrop.weights, strict=True))
        for c, weight in zip(foreground, model.weights, strict=True)
    )
    grade: VisualGrade = "NONE"
    for boundary, candidate in (
        (thresholds.high, "HIGH"),
        (thresholds.medium, "MEDIUM"),
        (thresholds.low, "LOW"),
    ):
        if distance <= boundary:
            grade = candidate
            break
    # A numeric distance is not a calibrated classification probability.
    return VisualMatch(
        grade,
        0.0,
        model.image_hash,
        f"{model.source}; {backdrop.source}; {thresholds.calibration_source}",
        min(model.observed_at, backdrop.observed_at),
        distance,
    )


@dataclass(frozen=True)
class TraitEvidence:
    """Caller-verified factual rarity/demand or synergy, never a price multiplier."""

    kind: str
    value: str
    source: str
    observed_at: float
    verified: bool = False


@dataclass(frozen=True)
class GiftTraits:
    collection_id: str
    model_id: str
    backdrop_id: str
    number: object
    crafted: bool = False
    craft_rarity: str = "UNKNOWN"
    backdrop_name: str = ""
    symbol_id: str | None = None
    evidence: tuple[TraitEvidence, ...] = ()


@dataclass(frozen=True)
class GiftFeatures:
    number: NumberFeatures
    visual: VisualMatch
    craft_rarity: str
    backdrop_flags: tuple[str, ...]
    evidence: tuple[TraitEvidence, ...]


def _finite_number(value: object) -> bool:
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def extract_features(
    gift: GiftTraits,
    visual_cache: Mapping[PairKey, VisualMatch] | None = None,
    *,
    now: float | None = None,
) -> GiftFeatures:
    visual = (visual_cache or {}).get(
        (gift.collection_id, gift.model_id, gift.backdrop_id), VisualMatch()
    )
    if (
        not gift.model_id
        or not gift.backdrop_id
        or not visual.image_hash
        or not visual.source
        or visual.reviewed_at is None
        or not _finite_number(visual.reviewed_at)
        or (now is not None and visual.reviewed_at > now)
        or not _finite_number(visual.confidence)
        or not 0 <= visual.confidence <= 1
        or visual.grade not in {"HIGH", "MEDIUM", "LOW", "COMBO", "NONE", "UNKNOWN"}
    ):
        visual = VisualMatch()
    rarity = gift.craft_rarity.upper()
    if not gift.crafted or rarity not in {"UNCOMMON", "RARE", "EPIC", "LEGENDARY"}:
        rarity = "UNKNOWN"
    name = gift.backdrop_name.casefold().strip()
    flags = (
        ("ONYX_BLACK", "BLACK", "DARK")
        if name == "onyx black"
        else (("BLACK", "DARK") if name == "black" else ())
    )
    evidence = tuple(
        e
        for e in gift.evidence
        if e.verified
        and e.source
        and math.isfinite(e.observed_at)
        and (now is None or e.observed_at <= now)
    )
    return GiftFeatures(classify_number(gift.number, now=now), visual, rarity, flags, evidence)


@dataclass(frozen=True)
class MarketEvidence:
    """Neutral snapshot: same-currency all-in costs, matching trades or executable bid.

    Source verification, fee coverage, FX availability and transferability belong
    to the supplying market adapter. False/unknown flags fail closed here.
    """

    collection_id: str
    model_id: str
    backdrop_id: str
    source: str
    observed_at: float
    currency: str
    conservative_sale: Decimal
    acquisition_cost: Decimal
    total_fees: Decimal
    risk_reserve: Decimal
    confidence: float
    demand_score: float
    recent_sales: int
    comparable_sales: int
    exit_kind: Literal["BID", "TRADE", "ASK"]
    active_bids: int = 0
    exit_executable: bool = False
    costs_complete: bool = False
    fx_verified: bool = False
    transfer_verified: bool = False
    entry_fees: Decimal | None = None
    material_attributes_match: bool = False
    exit_observed: bool = False


@dataclass(frozen=True)
class TierThreshold:
    tier: TradeTier
    min_net_profit: Decimal
    min_roi: Decimal
    min_confidence: float
    min_demand: float
    min_recent_sales: int

    def __post_init__(self):
        if (
            any(
                not isinstance(v, Decimal) or not v.is_finite() or v <= 0
                for v in (self.min_net_profit, self.min_roi)
            )
            or not _finite_number(self.min_confidence)
            or not 0 < self.min_confidence <= 1
            or not _finite_number(self.min_demand)
            or not 0 < self.min_demand <= 1
            or type(self.min_recent_sales) is not int
            or self.min_recent_sales < 1
        ):
            raise ValueError("Invalid tier thresholds")


@dataclass(frozen=True)
class ValuationPolicy:
    tiers: tuple[TierThreshold, TierThreshold, TierThreshold]
    currency: str = "TON"
    max_market_age_seconds: float = 60
    min_comparable_sales: int = 3
    enable_t3: bool = False
    allow_conditional_bid: bool = False

    def __post_init__(self):
        if tuple(t.tier for t in self.tiers) != ("T1", "T2", "T3"):
            raise ValueError("Require exactly ordered T1, T2, T3")
        if (
            not self.currency.strip()
            or not math.isfinite(self.max_market_age_seconds)
            or self.max_market_age_seconds <= 0
            or type(self.min_comparable_sales) is not int
            or self.min_comparable_sales < 1
        ):
            raise ValueError("Invalid valuation policy")
        for strict, relaxed in zip(self.tiers, self.tiers[1:], strict=False):
            if any(
                a < b
                for a, b in zip(
                    (
                        strict.min_net_profit,
                        strict.min_roi,
                        strict.min_confidence,
                        strict.min_demand,
                        strict.min_recent_sales,
                    ),
                    (
                        relaxed.min_net_profit,
                        relaxed.min_roi,
                        relaxed.min_confidence,
                        relaxed.min_demand,
                        relaxed.min_recent_sales,
                    ),
                    strict=True,
                )
            ):
                raise ValueError("Higher tiers must have equally strict or stricter thresholds")


@dataclass(frozen=True)
class ValuationResult:
    status: Literal["ACCEPT", "REJECT", "NEEDS_REVIEW"]
    tier: TradeTier | None
    reasons: tuple[str, ...]
    features: GiftFeatures
    net_profit: Decimal | None = None
    roi: Decimal | None = None
    currency: str | None = None
    passed_thresholds: tuple[str, ...] = field(default_factory=tuple)


def _market_errors(
    gift: GiftTraits, m: MarketEvidence, p: ValuationPolicy, now: float
) -> list[str]:
    amounts = (m.conservative_sale, m.acquisition_cost, m.total_fees, m.risk_reserve)
    if m.entry_fees is not None:
        amounts += (m.entry_fees,)
    counts = (m.recent_sales, m.comparable_sales, m.active_bids)
    if (
        any(not isinstance(v, Decimal) or not v.is_finite() or v < 0 for v in amounts)
        or not _finite_number(now)
        or not _finite_number(m.observed_at)
        or any(not _finite_number(v) or not 0 <= v <= 1 for v in (m.confidence, m.demand_score))
        or any(type(v) is not int or v < 0 for v in counts)
    ):
        return ["MARKET_INVALID"]
    errors = []
    for condition, reason in (
        (not m.source.strip(), "MARKET_SOURCE_MISSING"),
        (now - m.observed_at > p.max_market_age_seconds, "MARKET_STALE"),
        (m.observed_at > now, "MARKET_FROM_FUTURE"),
        (m.currency != p.currency, "CURRENCY_MISMATCH"),
        (m.costs_complete is not True, "COSTS_UNKNOWN"),
        (m.fx_verified is not True, "FX_UNVERIFIED"),
        (m.transfer_verified is not True, "TRANSFER_UNVERIFIED"),
        (
            (gift.collection_id, gift.model_id, gift.backdrop_id)
            != (m.collection_id, m.model_id, m.backdrop_id)
            or not all(
                isinstance(v, str) and v.strip()
                for v in (gift.collection_id, gift.model_id, gift.backdrop_id)
            )
            or m.material_attributes_match is not True,
            "COMPARABLE_MISMATCH",
        ),
        (m.exit_kind == "ASK", "ASK_IS_NOT_EXIT"),
        (m.exit_kind not in {"ASK", "BID", "TRADE"}, "EXIT_UNKNOWN"),
        (
            m.exit_kind == "BID"
            and (
                m.active_bids < 1
                or (
                    m.exit_executable is not True
                    and (p.allow_conditional_bid is not True or m.exit_observed is not True)
                )
            ),
            "BID_NOT_EXECUTABLE",
        ),
        (
            m.exit_kind == "TRADE" and m.comparable_sales < p.min_comparable_sales,
            "INSUFFICIENT_COMPARABLES",
        ),
        (m.acquisition_cost <= 0, "ACQUISITION_COST_INVALID"),
    ):
        if condition:
            errors.append(reason)
    return errors


def score_opportunity(
    gift: GiftTraits,
    market: MarketEvidence | None,
    policy: ValuationPolicy,
    *,
    now: float,
    visual_cache: Mapping[PairKey, VisualMatch] | None = None,
) -> ValuationResult:
    """Evaluate supplied evidence, never price rarity/number/palette by itself."""
    features = extract_features(gift, visual_cache, now=now)
    if not features.number.valid:
        return ValuationResult("REJECT", None, ("NUMBER_INVALID",), features)
    if market is None:
        collector = (
            features.number.pattern_class in {"N-S", "N-A", "N-B"}
            or features.visual.is_monochrome
            or features.craft_rarity != "UNKNOWN"
        )
        reason = "COLLECTOR_SIGNAL_UNPRICED" if collector else "MARKET_MISSING"
        return ValuationResult("NEEDS_REVIEW", None, (reason,), features)
    errors = _market_errors(gift, market, policy, now)
    if errors:
        return ValuationResult("NEEDS_REVIEW", None, tuple(errors), features)
    cost = market.acquisition_cost + market.total_fees + market.risk_reserve
    profit = market.conservative_sale - cost
    # Legacy external valuations did not provide separate entry/exit allocations.
    denominator = cost if market.entry_fees is None else market.acquisition_cost + market.entry_fees
    roi = profit / denominator
    notes = ()
    if market.exit_kind == "TRADE":
        notes = ("ESTIMATED_EXIT_FROM_TRADES",)
    elif market.exit_executable is not True:
        notes = ("CONDITIONAL_BID",)
    for threshold in policy.tiers:
        failures = tuple(
            reason
            for actual, minimum, reason in (
                (profit, threshold.min_net_profit, "PROFIT_BELOW_THRESHOLD"),
                (roi, threshold.min_roi, "ROI_BELOW_THRESHOLD"),
                (market.confidence, threshold.min_confidence, "CONFIDENCE_BELOW_THRESHOLD"),
                (market.demand_score, threshold.min_demand, "DEMAND_BELOW_THRESHOLD"),
                (market.recent_sales, threshold.min_recent_sales, "VOLUME_BELOW_THRESHOLD"),
            )
            if actual < minimum
        )
        if failures:
            continue
        if threshold.tier == "T3" and not policy.enable_t3:
            return ValuationResult(
                "REJECT", None, notes + ("T3_DISABLED",), features, profit, roi, market.currency
            )
        return ValuationResult(
            "ACCEPT",
            threshold.tier,
            notes,
            features,
            profit,
            roi,
            market.currency,
            ("PROFIT", "ROI", "CONFIDENCE", "DEMAND", "VOLUME"),
        )
    return ValuationResult("REJECT", None, notes + failures, features, profit, roi, market.currency)
