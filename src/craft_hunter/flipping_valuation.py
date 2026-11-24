"""PAPER-only screening of sampled resale and eligible current Portals bids."""

from dataclasses import dataclass, replace
from decimal import Decimal, DecimalException

from .market_history import SaleWindow
from .markets import Quote
from .portals_exit import ExitEstimate, entry_blocker, match_exit
from .purchase import Cashflow, cashflow, money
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


@dataclass(frozen=True)
class Assessment:
    ask: Quote
    windows: tuple[SaleWindow, ...]
    bid: ExitEstimate
    bid_result: ValuationResult | None
    resale: Resale
    seller_rate: Decimal | None


def _market(ask, gift, price, fee, *, strategy, sample, depth, confidence, demand, material):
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
        ZERO,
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


def _resale(ask, gift, rate, windows, policy, now):
    week = next((window for window in windows if window.days == 7), None)
    if not week or week.conservative_exit is None:
        return Resale(reason="SALES_UNAVAILABLE")
    reason = entry_blocker(ask, now)
    if reason:
        return Resale(reason=reason)
    if not money(rate) or rate >= 1:
        return Resale(reason="seller_rate_unverified")
    try:
        fee = week.conservative_exit * rate
        flow = cashflow(ask.price, week.conservative_exit, ZERO, fee, ZERO)
    except DecimalException:
        return Resale(reason="invalid_arithmetic")
    evidence = _market(
        ask,
        gift,
        week.conservative_exit,
        fee,
        strategy="TRADE",
        sample=week.exact,
        depth=0,
        confidence=0.8 if week.confidence == "MATCHED_TRAITS" else 0.65,
        demand=min(1, week.exact / 8),
        material=week.exact >= 3 and "PRICE_OUTLIER" not in week.flags,
    )
    result = score_opportunity(gift, evidence, policy, now=now)
    if week.coverage != "COVERED_REPLAY":
        result = replace(
            result, status="NEEDS_REVIEW", tier=None, reasons=("SALE_COVERAGE_PARTIAL",)
        )
    elif result.status == "ACCEPT" and week.linked_sales < 2:
        result = replace(
            result,
            status="NEEDS_REVIEW",
            tier=None,
            reasons=("RELIST_SELL_THROUGH_UNVERIFIED",),
        )
    return Resale(week.conservative_exit, fee, flow, result)


def assess(ask, bids, rate, windows, policy, *, now):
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
        count = next((window.exact for window in windows if window.days == 7), 0)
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
    resale = _resale(ask, gift, rate, windows, policy, now)
    return Assessment(ask, windows, bid, bid_result, resale, rate)
