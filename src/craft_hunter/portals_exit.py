"""Read-only PAPER estimates for one Portals listing against an existing offer."""

import math
from dataclasses import dataclass, replace
from decimal import Decimal, DecimalException

from .market_binding import scope_matches
from .markets import FeeSchedule, Quote
from .portals_listing import portals_share_url
from .purchase import Cashflow, cashflow, money

MAX_SNAPSHOT_AGE = 30
POST_PURCHASE = "post_purchase_unverified"


@dataclass(frozen=True)
class ExitEstimate:
    ask: Quote
    bid: Quote | None = None
    seller_rate: Decimal | None = None
    seller_fee: Decimal | None = None
    cashflow: Cashflow | None = None
    blockers: tuple[str, ...] = ()
    book_rechecked: bool = False


def resolve_seller_rate(fees: FeeSchedule, zero_commission: bool | None):
    if fees.currency != "GRAM" or type(zero_commission) is not bool:
        return None
    if zero_commission:
        return Decimal(0)
    if money(fees.seller_rate) and fees.seller_rate < 1:
        return fees.seller_rate
    return None


def _current(quote: Quote, side: str, now: float):
    return (
        quote.market == "portals"
        and quote.currency == "GRAM"
        and quote.side == side
        and quote.status == "active"
        and quote.self_owned is False
        and money(quote.price, positive=True)
        and portals_share_url(quote.native_id) is not None
        and math.isfinite(quote.observed_at)
        and 0 <= now - quote.observed_at < MAX_SNAPSHOT_AGE
    )


def _eligible_bid(ask, bid, now):
    return (
        _current(bid, "bid", now)
        and bid.scope in {"broad", "trait"}
        and type(bid.depth) is int
        and bid.depth > 0
        and bid.expiry_known
        and (bid.expires_at is None or bid.expires_at > now)
        and scope_matches(ask, bid) is True
    )


def entry_blocker(ask, now):
    if not _current(ask, "ask", now):
        return "ask_unverified_or_stale"
    if ask.single_gift is not True:
        return "ask_bundle_or_unverified"
    if ask.unlocked is not True or ask.fiat_in_progress is not False:
        return "ask_restricted_or_unverified"
    return ""


def match_exit(ask: Quote, bids, seller_rate, wallet, *, now: float):
    blocker = entry_blocker(ask, now)
    if blocker:
        return ExitEstimate(ask, blockers=(blocker,))
    eligible = (bid for bid in bids if _eligible_bid(ask, bid, now))
    bid = max(eligible, key=lambda quote: quote.price, default=None)
    if bid is None:
        return ExitEstimate(ask, blockers=("active_matching_bid_unverified",))
    if not money(seller_rate) or seller_rate >= 1:
        return ExitEstimate(ask, bid, blockers=("seller_rate_unverified",))
    try:
        fee = bid.price * seller_rate
        flow = cashflow(ask.price, bid.price, Decimal(0), fee, Decimal(0))
    except DecimalException:
        return ExitEstimate(ask, bid, blockers=("invalid_arithmetic",))
    if flow is None:
        return ExitEstimate(ask, bid, blockers=("invalid_arithmetic",))
    blockers = []
    if flow.profit <= 0:
        blockers.append("nonpositive_net")
    if wallet is None or wallet.reason or wallet.currency != "GRAM" or not money(wallet.available):
        blockers.append("wallet_unverified")
    elif wallet.available < ask.price:
        blockers.append("insufficient_balance")
    blockers.append(POST_PURCHASE)
    return ExitEstimate(ask, bid, seller_rate, fee, flow, tuple(blockers))


def _book_identity(bid):
    return (
        bid.native_id,
        bid.collection_id,
        bid.price,
        bid.scope,
        bid.raw_attributes,
        bid.expires_at,
        bid.depth,
    )


def revalidate_exit(baseline, ask, bids, seller_rate, wallet, *, now):
    if baseline.bid is None or baseline.cashflow is None:
        return replace(baseline, blockers=("no_initial_pair",))
    if (
        ask.native_id != baseline.ask.native_id
        or ask.collection_id != baseline.ask.collection_id
        or ask.price != baseline.ask.price
        or ask.raw_attributes != baseline.ask.raw_attributes
        or ask.observed_at <= baseline.ask.observed_at
    ):
        return replace(baseline, cashflow=None, blockers=("ask_changed_or_missing",))
    identity = _book_identity(baseline.bid)
    rechecked = [bid for bid in bids if _book_identity(bid) == identity]
    if len(rechecked) != 1 or rechecked[0].observed_at <= baseline.bid.observed_at:
        return replace(baseline, cashflow=None, blockers=("bid_changed_or_missing",))
    if seller_rate != baseline.seller_rate:
        return replace(baseline, cashflow=None, blockers=("rates_changed_or_unverified",))
    result = match_exit(ask, rechecked, seller_rate, wallet, now=now)
    return replace(result, book_rechecked=result.cashflow is not None)


def exit_summary(estimate):
    """Whitelist market observations. Wallet amounts never enter the report."""
    flow = estimate.cashflow
    return {
        "gift": estimate.ask.telegram_reference,
        "listing_id": estimate.ask.native_id,
        "bid_id": estimate.bid.native_id if estimate.bid else None,
        "scope": estimate.bid.scope if estimate.bid else None,
        "remaining_bid_slots": estimate.bid.depth if estimate.bid else None,
        "ask": str(estimate.ask.price),
        "bid": str(estimate.bid.price) if estimate.bid else None,
        "seller_rate": str(estimate.seller_rate) if estimate.seller_rate is not None else None,
        "seller_fee": str(estimate.seller_fee) if flow else None,
        "proceeds": str(flow.sell_net) if flow else None,
        "net": str(flow.profit) if flow else None,
        "break_even_bid": str(flow.buy_all_in / (1 - estimate.seller_rate)) if flow else None,
        "roi_pct": str(flow.roi) if flow else None,
        "observed_pair_rechecked": estimate.book_rechecked,
        "blockers": list(estimate.blockers),
    }
