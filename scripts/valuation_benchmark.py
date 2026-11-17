"""No network or secrets: synthetic computation timing, never real opportunities."""

import json
import time
from decimal import Decimal as D

from craft_hunter.valuation import (
    GiftTraits,
    MarketEvidence,
    TierThreshold,
    ValuationPolicy,
    VisualMatch,
    score_opportunity,
)

policy = ValuationPolicy(
    tiers=(
        TierThreshold("T1", D("10"), D("0.5"), 0.9, 0.8, 10),
        TierThreshold("T2", D("5"), D("0.2"), 0.8, 0.6, 5),
        TierThreshold("T3", D("1"), D("0.1"), 0.6, 0.3, 1),
    )
)
market = MarketEvidence(
    collection_id="fixture",
    model_id="model",
    backdrop_id="backdrop",
    source="synthetic-only",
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
)
cache = {
    ("fixture", "model", "backdrop"): VisualMatch("HIGH", 0.9, "fixture-hash", "synthetic", 1000)
}
gifts = [GiftTraits("fixture", "model", "backdrop", n, True, "EPIC") for n in range(1, 10001)]
for g in gifts[:100]:
    score_opportunity(g, market, policy, now=1030, visual_cache=cache)
samples = []
started = time.perf_counter()
for g in gifts:
    before = time.perf_counter_ns()
    score_opportunity(g, market, policy, now=1030, visual_cache=cache)
    samples.append((time.perf_counter_ns() - before) / 1000)
elapsed = time.perf_counter() - started
samples.sort()
print(
    json.dumps(
        {
            "sample": "synthetic_only",
            "n": len(samples),
            "wall_seconds": elapsed,
            "p50_us": samples[int(0.5 * (len(samples) - 1))],
            "p95_us": samples[int(0.95 * (len(samples) - 1))],
            "max_us": samples[-1],
        }
    )
)
