"""Aggregate the first blocking step and observed economics for each PAPER strategy."""

from collections import Counter
from dataclasses import dataclass, field

from .market_comparisons import best_comparison
from .portals_exit import entry_blocker

BID = "INSTANT BID"
RESALE = "MARKET FLIP"
STAGES = {
    BID: ("entry", "exit_price", "fees", "thresholds", "analogs", "liquidity", "delivery"),
    RESALE: ("entry", "analogs", "exit_price", "fees", "thresholds", "liquidity", "delivery"),
}
NOT_ATTEMPTED = {"cycle_limit", "paused", "not_attempted", "deduplicated"}
POLICY_NOTES = {"CONDITIONAL_BID", "ESTIMATED_EXIT_FROM_TRADES"}
POLICY_STAGES = {
    "NUMBER_INVALID": "entry",
    "MARKET_STALE": "entry",
    "MARKET_FROM_FUTURE": "entry",
    "MARKET_SOURCE_MISSING": "entry",
    "ACQUISITION_COST_INVALID": "entry",
    "COSTS_UNKNOWN": "fees",
    "FX_UNVERIFIED": "fees",
    "EXIT_UNKNOWN": "exit_price",
    "ASK_IS_NOT_EXIT": "exit_price",
    "BID_NOT_EXECUTABLE": "exit_price",
    "COMPARABLE_MISMATCH": "analogs",
    "INSUFFICIENT_COMPARABLES": "analogs",
    "VOLUME_BELOW_THRESHOLD": "analogs",
    "DEMAND_BELOW_THRESHOLD": "liquidity",
    "CONFIDENCE_BELOW_THRESHOLD": "liquidity",
}


@dataclass
class Bucket:
    listings: int = 0
    stages: dict = field(default_factory=dict)
    reasons: Counter = field(default_factory=Counter)
    economics: Counter = field(default_factory=Counter)

    def stage(self, name):
        return self.stages.setdefault(name, Counter())

    def summary(self, stages):
        steps = {}
        for name in stages:
            counts = self.stages.get(name, {})
            passed, rejected = counts.get("passed", 0), counts.get("rejected", 0)
            pending = counts.get("not_attempted", 0)
            checked = passed + rejected
            steps[name] = {
                "reached": checked + pending,
                "passed": passed,
                "rejected": rejected,
                "not_attempted": pending,
                "rejected_pct": round(rejected / checked * 100, 2) if checked else None,
            }
        return {
            "listings": self.listings,
            "stages": steps,
            "reasons": dict(self.reasons),
            "economics": dict(self.economics),
        }


class MarketFunnel:
    def __init__(self):
        self.routes = {name: (Bucket(), {}, {}) for name in STAGES}

    def record(self, name, collection, evidence, failure, economics):
        total, collections, sources = self.routes[name]
        buckets = (
            total,
            collections.setdefault(collection, Bucket()),
            sources.setdefault(evidence, Bucket()),
        )
        for bucket in buckets:
            bucket.listings += 1
            bucket.economics[economics] += 1
            for stage in STAGES[name]:
                if failure and failure[0] == stage:
                    bucket.stage(stage)["rejected"] += 1
                    bucket.reasons[failure[1]] += 1
                    break
                bucket.stage(stage)["not_attempted" if stage == "delivery" else "passed"] += 1
        return None if failure else buckets

    @staticmethod
    def finish(buckets, outcome):
        if buckets is None or outcome in NOT_ATTEMPTED:
            return
        for bucket in buckets:
            delivery = bucket.stage("delivery")
            delivery["not_attempted"] -= 1
            delivered = outcome == "sent"
            delivery["passed" if delivered else "rejected"] += 1
            if not delivered:
                bucket.reasons["delivery:" + outcome] += 1

    def record_assessment(self, assessment, now):
        checked = {}
        best = best_comparison(assessment.comparisons)
        level = best.level if best else "NONE"
        for name, item, result in (
            (BID, assessment.bid, assessment.bid_result),
            (RESALE, assessment.resale, assessment.resale.result),
        ):
            flow = item.cashflow
            economics = ("positive" if flow.profit > 0 else "nonpositive") if flow else "unpriced"
            evidence = (
                (
                    "MATCHING_" + (item.bid.scope or "unknown").upper()
                    if item.bid
                    else "NO_MATCHING_BID"
                )
                if name == BID
                else item.forecast.evidence
                if item.forecast
                else "NO_FORECAST"
            )
            failure = first_blocker(name, assessment, result, now)
            checked[name] = self.record(
                name, assessment.ask.collection_id, f"{level}:{evidence}", failure, economics
            )
        return checked

    def summary(self):
        return {
            name: {
                "total": total.summary(STAGES[name]),
                "by_collection": {
                    key: group.summary(STAGES[name]) for key, group in collections.items()
                },
                "by_evidence": {
                    key: group.summary(STAGES[name]) for key, group in evidence.items()
                },
            }
            for name, (total, collections, evidence) in self.routes.items()
        }


def first_blocker(name, assessment, result, now):
    if reason := entry_blocker(assessment.ask, now):
        return "entry", reason
    if name == BID:
        bid = assessment.bid
        if bid.bid is None:
            return "exit_price", "active_matching_bid_unverified"
        if bid.cashflow is None:
            return "fees", bid.blockers[0]
        if bid.cashflow.profit <= 0:
            return "thresholds", "nonpositive_net"
    else:
        resale = assessment.resale
        if resale.cashflow is None:
            reason = resale.reason or "forecast_unavailable"
            stage = "analogs" if reason in {"RESALE_TOO_FEW_EXACT", "SALES_UNAVAILABLE"} else "fees"
            return stage, reason
        forecast = resale.forecast
        if forecast.evidence == "RESEARCH_SAMPLE":
            return "analogs", result.reasons[0]
        if resale.cashflow.profit <= 0:
            return "thresholds", "nonpositive_net"
        if result.status == "NEEDS_REVIEW" and (
            resale.competition is not None
            or result.reasons[0]
            in {"RESALE_COMPETITION_REQUIRED", "RELIST_SELL_THROUGH_UNVERIFIED"}
        ):
            reason = result.reasons[0]
            if reason not in POLICY_STAGES:
                return "liquidity", reason
    if result and result.status == "ACCEPT":
        return None
    reasons = (
        tuple(reason for reason in result.reasons if reason not in POLICY_NOTES) if result else ()
    )
    for stage in STAGES[name]:
        for reason in reasons:
            if POLICY_STAGES.get(reason, "thresholds") == stage:
                return stage, reason
    return "thresholds", "valuation_unverified"
