from dataclasses import replace
from decimal import Decimal as D

import pytest

from craft_hunter.valuation import (
    GiftTraits,
    MarketEvidence,
    Palette,
    PaletteThresholds,
    SemanticNumber,
    TierThreshold,
    TraitEvidence,
    ValuationPolicy,
    VisualMatch,
    classify_number,
    extract_features,
    precompute_palette_match,
    score_opportunity,
)


@pytest.mark.parametrize(
    ("number", "labels", "rank"),
    [
        (1, {"FIRST_MINT", "SINGLE_DIGIT", "REPDIGIT"}, "N-S"),
        (7, {"SINGLE_DIGIT", "REPDIGIT"}, "N-S"),
        (11, {"TWO_DIGIT", "REPDIGIT"}, "N-S"),
        (77, {"TWO_DIGIT", "REPDIGIT"}, "N-S"),
        (777, {"REPDIGIT", "PALINDROME"}, "N-S"),
        (7777, {"REPDIGIT", "PALINDROME"}, "N-S"),
        (121, {"PALINDROME"}, "N-B"),
        (1221, {"PALINDROME"}, "N-B"),
        (1234, {"ASCENDING_SEQUENCE"}, "N-C"),
        (9876, {"DESCENDING_SEQUENCE"}, "N-C"),
        (1000, {"ROUND_NUMBER", "POWER_OF_TEN"}, "N-A"),
        (7000, {"ROUND_NUMBER", "REPEATED_DIGITS_PLUS_ZEROS"}, "N-A"),
        (7878, {"ALTERNATING", "REPEATED_BLOCK"}, "N-B"),
        (123123, {"REPEATED_BLOCK"}, "N-A"),
        (111222, {"GROUP_REPEAT"}, "N-B"),
        (69, {"MEANINGFUL_NUMBER", "TWO_DIGIT"}, "N-A"),
        (420, {"MEANINGFUL_NUMBER", "ROUND_NUMBER"}, "N-A"),
        (1337, {"MEANINGFUL_NUMBER"}, "N-A"),
    ],
)
def test_number_patterns_keep_overlapping_labels_and_one_research_rank(number, labels, rank):
    result = classify_number(number, now=1_800_000_000)
    assert labels <= set(result.labels)
    assert result.pattern_class == rank
    assert result.digits_count == len(str(number))


@pytest.mark.parametrize("value", [None, 0, -1, True, False, "777", 7.0, [], {}])
def test_invalid_number_is_unknown_without_coercing_strings_or_bools(value):
    result = classify_number(value, now=1_800_000_000)
    assert not result.valid
    assert result.pattern_class == "UNKNOWN"
    assert result.labels == ()


def test_sequences_do_not_wrap_and_repeated_groups_are_not_repeated_blocks():
    assert "ASCENDING_SEQUENCE" not in classify_number(7890).labels
    assert "REPEATED_BLOCK" not in classify_number(111222).labels
    assert "REPDIGIT" not in classify_number(121).labels


def traits(**kwargs):
    return replace(GiftTraits("collection", "model", "backdrop", 777, crafted=True), **kwargs)


def market(**kwargs):
    return replace(
        MarketEvidence(
            collection_id="collection",
            model_id="model",
            backdrop_id="backdrop",
            source="synthetic-test",
            observed_at=1000,
            currency="TON",
            conservative_sale=D("30"),
            acquisition_cost=D("10"),
            total_fees=D("2"),
            risk_reserve=D("1"),
            confidence=0.95,
            demand_score=0.9,
            recent_sales=20,
            comparable_sales=10,
            exit_kind="BID",
            active_bids=2,
            exit_executable=True,
            costs_complete=True,
            fx_verified=True,
            transfer_verified=True,
            material_attributes_match=True,
        ),
        **kwargs,
    )


def policy(**kwargs):
    return replace(
        ValuationPolicy(
            tiers=(
                TierThreshold("T1", D("10"), D("0.5"), 0.9, 0.8, 10),
                TierThreshold("T2", D("5"), D("0.2"), 0.8, 0.6, 5),
                TierThreshold("T3", D("1"), D("0.1"), 0.6, 0.3, 1),
            ),
            max_market_age_seconds=60,
        ),
        **kwargs,
    )


def test_tier_uses_all_costs_and_never_adds_number_rarity_or_monochrome_premiums():
    result = score_opportunity(traits(craft_rarity="LEGENDARY"), market(), policy(), now=1030)
    assert result.tier == "T1"
    assert result.net_profit == D("17")
    assert result.roi == D("17") / D("13")
    ordinary = score_opportunity(traits(number=6352), market(), policy(), now=1030)
    assert ordinary.net_profit == result.net_profit
    assert ordinary.tier == result.tier


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"observed_at": 939}, "MARKET_STALE"),
        ({"observed_at": 1031}, "MARKET_FROM_FUTURE"),
        ({"exit_kind": "ASK"}, "ASK_IS_NOT_EXIT"),
        ({"costs_complete": False}, "COSTS_UNKNOWN"),
        ({"fx_verified": False}, "FX_UNVERIFIED"),
        ({"transfer_verified": False}, "TRANSFER_UNVERIFIED"),
        ({"exit_executable": False}, "BID_NOT_EXECUTABLE"),
        ({"collection_id": "other"}, "COMPARABLE_MISMATCH"),
        ({"material_attributes_match": False}, "COMPARABLE_MISMATCH"),
        ({"confidence": float("nan")}, "MARKET_INVALID"),
        ({"conservative_sale": D("NaN")}, "MARKET_INVALID"),
        ({"source": ""}, "MARKET_SOURCE_MISSING"),
    ],
)
def test_bad_market_evidence_fails_closed(changes, reason):
    result = score_opportunity(traits(), market(**changes), policy(), now=1030)
    assert result.tier is None
    assert reason in result.reasons


def test_rarity_does_not_override_zero_demand_volume_or_negative_profit():
    for changes, reason in [
        ({"demand_score": 0}, "DEMAND_BELOW_THRESHOLD"),
        ({"recent_sales": 0}, "VOLUME_BELOW_THRESHOLD"),
        ({"acquisition_cost": D("40")}, "PROFIT_BELOW_THRESHOLD"),
        ({"confidence": 0.1}, "CONFIDENCE_BELOW_THRESHOLD"),
    ]:
        result = score_opportunity(
            traits(craft_rarity="LEGENDARY"), market(**changes), policy(), now=1030
        )
        assert result.tier is None
        assert reason in result.reasons


def test_unpriced_collector_traits_and_missing_palettes_remain_unknown():
    result = score_opportunity(traits(), None, policy(), now=1030)
    assert result.tier is None
    assert result.net_profit is None
    assert "COLLECTOR_SIGNAL_UNPRICED" in result.reasons
    assert result.features.visual.grade == "UNKNOWN"


def test_visual_match_uses_palette_not_matching_names_and_requires_source_image():
    red = Palette(((255, 0, 0),), (1.0,), "image-hash", "fixture", 1000)
    blue = replace(red, colors=((0, 0, 255),))
    calibration = PaletteThresholds(0.01, 0.05, 0.1, "synthetic-only")
    assert precompute_palette_match(red, red, calibration).grade == "HIGH"
    assert precompute_palette_match(red, blue, calibration).grade == "NONE"
    assert precompute_palette_match(None, red, calibration).grade == "UNKNOWN"
    assert (
        precompute_palette_match(replace(red, image_hash=""), red, calibration).grade == "UNKNOWN"
    )
    assert precompute_palette_match(red, red, None).grade == "UNKNOWN"


def test_hot_path_only_looks_up_verified_cache_and_combo_is_not_monochrome():
    visual = VisualMatch("HIGH", 0.9, "image-hash", "manual", 1000)
    cached = {("collection", "model", "backdrop"): visual}
    result = extract_features(traits(), cached, now=1030)
    assert result.visual == visual
    assert result.visual.is_monochrome
    assert not replace(visual, grade="COMBO").is_monochrome
    assert extract_features(traits(model_id="other"), cached, now=1030).visual.grade == "UNKNOWN"
    cached[("collection", "model", "backdrop")] = replace(visual, image_hash="")
    assert extract_features(traits(), cached, now=1030).visual.grade == "UNKNOWN"


def test_t3_is_disabled_by_default_and_thresholds_are_configurable():
    evidence = market(conservative_sale=D("15"), confidence=0.7, demand_score=0.4, recent_sales=2)
    result = score_opportunity(traits(), evidence, policy(), now=1030)
    assert result.tier is None
    assert "T3_DISABLED" in result.reasons
    assert score_opportunity(traits(), evidence, policy(enable_t3=True), now=1030).tier == "T3"


def test_trade_based_exit_needs_sufficient_matching_sales():
    result = score_opportunity(
        traits(),
        market(exit_kind="TRADE", active_bids=0, exit_executable=False),
        policy(),
        now=1030,
    )
    assert result.tier == "T1"
    assert "ESTIMATED_EXIT_FROM_TRADES" in result.reasons
    result = score_opportunity(
        traits(), market(exit_kind="TRADE", comparable_sales=0), policy(), now=1030
    )
    assert result.tier is None
    assert "INSUFFICIENT_COMPARABLES" in result.reasons


@pytest.mark.parametrize("number", [8, 9, 22, 88, 99, 101, 111, 123, 520, 77777, 7887, 10000])
def test_required_number_catalog_is_total_for_additional_cases(number):
    assert classify_number(number).valid
    assert classify_number(number).pattern_class != "UNKNOWN"


@pytest.mark.parametrize("number", [1056, 2584, 3916, 4936, 5138, 6259, 7639, 8251, 9436, 9642])
def test_ordinary_controls_do_not_get_fancy_pattern_labels(number):
    assert classify_number(number).labels == ()
    assert classify_number(number).pattern_class == "N-D"


def test_expired_semantic_entry_and_future_trait_evidence_do_not_become_verified_features():
    catalog = {432: SemanticNumber("meme", "local", "reference", "2026-11-16", 0.5, 100)}
    assert "MEANINGFUL_NUMBER" in classify_number(432, catalog, now=99).labels
    assert "MEANINGFUL_NUMBER" not in classify_number(432, catalog, now=100).labels
    assert "MEANINGFUL_NUMBER" not in classify_number(432, catalog).labels
    evidence = TraitEvidence("symbol_synergy", "thematic", "trade-history", 1000, True)
    features = extract_features(
        traits(backdrop_name="Onyx Black", evidence=(evidence, replace(evidence, verified=False))),
        now=1000,
    )
    assert features.backdrop_flags == ("ONYX_BLACK", "BLACK", "DARK")
    assert features.evidence == (evidence,)
    assert extract_features(traits(evidence=(evidence,)), now=999).evidence == ()


@pytest.mark.parametrize(
    "flag",
    [
        "costs_complete",
        "fx_verified",
        "transfer_verified",
        "exit_executable",
        "material_attributes_match",
    ],
)
def test_truthy_unverified_values_cannot_bypass_evidence_gates(flag):
    result = score_opportunity(traits(), market(**{flag: "yes"}), policy(), now=1030)
    assert result.tier is None


def test_currency_roi_tier2_and_exact_age_boundary():
    result = score_opportunity(traits(), market(currency="STARS"), policy(), now=1030)
    assert "CURRENCY_MISMATCH" in result.reasons
    result = score_opportunity(traits(), market(conservative_sale=D("20")), policy(), now=1060)
    assert result.tier == "T2"
    assert result.net_profit == D("7")
    result = score_opportunity(
        traits(),
        market(
            conservative_sale=D("15"),
            acquisition_cost=D("11"),
            total_fees=D("0"),
            risk_reserve=D("0"),
        ),
        policy(
            tiers=(
                TierThreshold("T1", D("1"), D("1"), 0.9, 0.8, 10),
                TierThreshold("T2", D("1"), D("0.8"), 0.8, 0.6, 5),
                TierThreshold("T3", D("1"), D("0.6"), 0.6, 0.3, 1),
            )
        ),
        now=1030,
    )
    assert result.tier is None
    assert "ROI_BELOW_THRESHOLD" in result.reasons


def test_invalid_policy_fails_explicitly_before_scoring():
    with pytest.raises(ValueError):
        policy(max_market_age_seconds=-1)
    with pytest.raises(ValueError):
        policy(tiers=tuple(reversed(policy().tiers)))
    with pytest.raises(ValueError):
        TierThreshold("T1", D("NaN"), D("0.2"), 0.8, 0.8, 5)


def test_bad_palette_weights_and_missing_model_data_remain_unknown():
    red = Palette(((255, 0, 0),), (1.0,), "hash", "fixture", 1000)
    thresholds = PaletteThresholds(0.01, 0.05, 0.1, "synthetic-only")
    for weights in [(0.0,), (float("nan"),), (0.5,), ()]:
        assert (
            precompute_palette_match(replace(red, weights=weights), red, thresholds).grade
            == "UNKNOWN"
        )
    cached = {("collection", "", "backdrop"): VisualMatch("HIGH", 1, "hash", "fixture", 1000)}
    assert extract_features(traits(model_id=""), cached).visual.grade == "UNKNOWN"


def test_palette_distance_uses_area_and_secondary_colors():
    red = Palette(((255, 0, 0),), (1.0,), "hash", "fixture", 1000)
    mixed = replace(red, colors=((255, 0, 0), (0, 0, 255)), weights=(0.1, 0.9))
    result = precompute_palette_match(mixed, red, PaletteThresholds(0.01, 0.05, 0.1, "fixture"))
    assert result.grade == "NONE"
    assert result.confidence == 0  # No empirical precision calibration supplied.


def test_corrupt_huge_number_and_future_visual_evidence_fail_closed():
    assert not classify_number(10**5000).valid
    cached = {("collection", "model", "backdrop"): VisualMatch("HIGH", 1, "hash", "fixture", 1031)}
    assert extract_features(traits(), cached, now=1030).visual.grade == "UNKNOWN"


@pytest.mark.parametrize(
    "field,value", [("confidence", None), ("demand_score", "high"), ("observed_at", None)]
)
def test_malformed_numeric_evidence_is_rejected_without_crashing(field, value):
    result = score_opportunity(traits(), market(**{field: value}), policy(), now=1030)
    assert result.status == "NEEDS_REVIEW"
    assert "MARKET_INVALID" in result.reasons


def test_no_collector_claim_for_plain_unpriced_object():
    result = score_opportunity(traits(number=6352), None, policy(), now=1030)
    assert result.reasons == ("MARKET_MISSING",)


@pytest.mark.parametrize(
    "field,value",
    [("min_net_profit", D("0")), ("min_roi", D("0")), ("min_confidence", 0), ("min_demand", 0)],
)
def test_config_cannot_disable_profit_demand_or_confidence_gates(field, value):
    with pytest.raises(ValueError):
        replace(policy().tiers[0], **{field: value})


def test_missing_identifiers_cannot_become_matching_market_evidence():
    result = score_opportunity(traits(model_id=""), market(model_id=""), policy(), now=1030)
    assert result.tier is None
    assert "COMPARABLE_MISMATCH" in result.reasons


def test_high_visual_grade_does_not_overrule_poor_demand_or_change_exact_price():
    cache = {("collection", "model", "backdrop"): VisualMatch("HIGH", 0.95, "hash", "review", 1000)}
    result = score_opportunity(
        traits(craft_rarity="LEGENDARY"),
        market(demand_score=0),
        policy(),
        now=1030,
        visual_cache=cache,
    )
    assert result.tier is None
    assert result.net_profit == D("17")
    assert "DEMAND_BELOW_THRESHOLD" in result.reasons
    priced = score_opportunity(traits(), market(), policy(), now=1030, visual_cache=cache)
    assert priced.net_profit == D("17")
