"""PAPER-only screening of sampled resale and eligible current Portals bids."""

from dataclasses import dataclass, replace
from decimal import Decimal

from .market_comparisons import ComparisonWindow
from .market_history import SaleWindow
from .markets import Quote
from .portals_exit import ExitEstimate, entry_blocker, match_exit
from .purchase import Cashflow, cashflow, money
from .resale_evidence import ResaleEvidence, estimate_resale, independent_matches
from .resale_market import Competition
from .valuation import (
    GiftTraits,
    MarketEvidence,
    TierThreshold,
    ValuationPolicy,
    ValuationResult,
    score_opportunity,
)

ZERO = Decimal(0)


def make_policy(min_profit=Decimal("0.5"), min_roi=Decimal("0.05"), *, enable_t3=False):
    return ValuationPolicy(
        tiers=(
            TierThreshold("T1", min_profit * 4, min_roi * 3, 0.85, 0.75, 5),
            TierThreshold("T2", min_profit * 2, min_roi * 2, 0.70, 0.50, 3),
            TierThreshold("T3", min_profit, min_roi, 0.60, 0.30, 2),
        ),
        currency="GRAM",
        max_market_age_seconds=30,
        enable_t3=enable_t3,
        allow_conditional_bid=True,
    )


@dataclass(frozen=True)
class Resale:
    exit_price: Decimal | None = None
    seller_fee: Decimal | None = None
    cashflow: Cashflow | None = None
    result: ValuationResult | None = None
    reason: str = ""
    forecast: ResaleEvidence | None = None
    competition: Competition | None = None
    provisional_tier: str | None = None


@dataclass(frozen=True)
class Assessment:
    ask: Quote
    windows: tuple[SaleWindow, ...]
    bid: ExitEstimate
    bid_result: ValuationResult | None
    resale: Resale
    seller_rate: Decimal | None
    comparisons: tuple[ComparisonWindow, ...] = ()


def _market(
    ask,
    gift,
    price,
    fee,
    *,
    strategy,
    sample,
    depth,
    confidence,
    demand,
    material,
    reserve=ZERO,
):
    return MarketEvidence(
        gift.collection_id,
        gift.model_id,
        gift.backdrop_id,
        ask.source,
        ask.observed_at,
        ask.currency,
        price,
        ask.price,
        fee,
        reserve,
        confidence,
        demand,
        sample,
        sample,
        strategy,
        active_bids=depth,
        costs_complete=True,
        fx_verified=True,
        transfer_verified=True,
        entry_fees=ZERO,
        material_attributes_match=material,
        exit_observed=strategy == "BID",
    )


def _resale_confidence(week, independent, forecast):
    if forecast.evidence == "ROBUST_SAMPLE":
        return 0.76
    if week.coverage == "COVERED_REPLAY" and "PRICE_OUTLIER" not in week.flags:
        if independent >= 12 and forecast.linked_sales >= 4:
            return 0.88
        if independent >= 8 and forecast.linked_sales >= 3:
            return 0.72
    return 0.8 if week.confidence == "MATCHED_TRAITS" else 0.65


def _resale(ask, gift, rate, windows, policy, now, competition):
    reason = entry_blocker(ask, now)
    if reason:
        return Resale(reason=reason)
    floor = competition.floor if competition and not competition.reason else None
    forecast = estimate_resale(windows, ask.price, rate, now=now, floor=floor)
    if forecast.cashflow is None:
        return Resale(reason=forecast.reason, forecast=forecast)
    week = next(window for window in windows if window.days == 7)
    independent = forecast.sample
    evidence = _market(
        ask,
        gift,
        forecast.price,
        forecast.seller_fee,
        strategy="TRADE",
        sample=independent,
        depth=0,
        confidence=_resale_confidence(week, independent, forecast),
        demand=min(1, independent / 8),
        material=independent >= 3 and "PRICE_OUTLIER" not in week.flags,
        reserve=forecast.risk_reserve,
    )
    result = score_opportunity(gift, evidence, policy, now=now)
    if forecast.evidence == "RESEARCH_SAMPLE":
        reason = (
            "SALE_COVERAGE_PARTIAL" if week.coverage != "COVERED_REPLAY" else "SALE_PRICE_UNSTABLE"
        )
    elif result.status == "ACCEPT":
        if not forecast.can_check_competition:
            reason = "RELIST_SELL_THROUGH_UNVERIFIED"
        elif competition is None:
            reason = "RESALE_COMPETITION_REQUIRED"
        elif competition.reason or not competition.valid_until or competition.valid_until <= now:
            reason = competition.reason or "resale_competition_unverified"
    provisional_tier = result.tier if reason == "RESALE_COMPETITION_REQUIRED" else None
    if reason:
        result = replace(result, status="NEEDS_REVIEW", tier=None, reasons=(reason,))
    return Resale(
        forecast.price,
        forecast.seller_fee,
        forecast.cashflow,
        result,
        forecast=forecast,
        competition=competition,
        provisional_tier=provisional_tier,
    )


def historical_downside(assessment):
    """Observed low-tail resale scenario, with the current route's fee and reserve."""
    resale = assessment.resale
    if (
        resale.forecast is None
        or resale.cashflow is None
        or resale.exit_price is None
        or not money(assessment.seller_rate)
    ):
        return None
    exact = next(
        (window for window in assessment.comparisons if window.level == "A" and window.days == 7),
        None,
    )
    if exact is None or not exact.supported or not money(exact.price_low, positive=True):
        return None
    gross = min(exact.price_low, resale.exit_price)
    return cashflow(
        assessment.ask.price,
        gross,
        ZERO,
        gross * assessment.seller_rate,
        resale.forecast.risk_reserve,
    )


def best_paper_route(assessment):
    scored = []
    for route, verdict, flow in (
        ("BID", assessment.bid_result, assessment.bid.cashflow),
        ("TRADE", assessment.resale.result, assessment.resale.cashflow),
    ):
        if (
            verdict
            and verdict.status == "ACCEPT"
            and verdict.tier in {"T1", "T2", "T3"}
            and flow
            and flow.profit > 0
        ):
            scored.append(
                ((4 - int(verdict.tier[1]), route == "BID", flow.profit, flow.roi), route)
            )
    return max(scored, default=((0, False, ZERO, ZERO), None))


def assess(ask, bids, rate, windows, policy, *, now, competition=None, comparisons=()):
    traits = dict(ask.attributes)
    gift = GiftTraits(
        ask.collection_id,
        traits.get("model", ""),
        traits.get("backdrop", ""),
        ask.gift_number,
        backdrop_name=traits.get("backdrop", ""),
        symbol_id=traits.get("symbol"),
    )
    bid = match_exit(ask, bids, rate, None, now=now)
    bid_result = None
    if bid.cashflow is not None:
        # Observed slot depth supports the conditional BID screen.
        # Comparable sales supply demand evidence for both strategies.
        week = next((window for window in windows if window.days == 7), None)
        count = independent_matches(week)
        depth = bid.bid.depth
        evidence = _market(
            ask,
            gift,
            bid.bid.price,
            bid.seller_fee,
            strategy="BID",
            sample=count,
            depth=depth,
            confidence=0.9,
            demand=min(1, count / 6),
            material=bool(gift.symbol_id),
        )
        bid_result = score_opportunity(gift, evidence, policy, now=now)
    resale = _resale(ask, gift, rate, windows, policy, now, competition)
    return Assessment(ask, windows, bid, bid_result, resale, rate, comparisons)
