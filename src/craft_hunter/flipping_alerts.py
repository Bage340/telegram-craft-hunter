"""Verify and deliver a maximum of one non-demo opportunity per scan cycle."""

import json
import time
from dataclasses import astuple, dataclass
from decimal import Decimal

from .flipping_cards import card_delivery, deliver, exact_link
from .flipping_valuation import best_paper_route, historical_downside
from .purchase import ExitTerms, PortalsPurchase
from .resale_evidence import ResaleEvidence
from .transport import FLOOD_WAIT_ERRORS


@dataclass(frozen=True)
class CardValuation:
    terms: ExitTerms
    seller_fee: Decimal
    tier: str
    rarity: tuple[str, ...]
    bid_slots: int = 0
    forecast: ResaleEvidence | None = None
    confidence: str = ""
    competition_count: int = 0
    downside_profit: Decimal | None = None


class OpportunityPublisher:
    def __init__(self, router, purchase, fallback_photo, *, dispatch_guard=lambda: True):
        self.router, self.purchase, self.fallback_photo = router, purchase, fallback_photo
        self.dispatch_guard = dispatch_guard
        self.attempted = False

    async def send(self, screen, assessment):
        if self.attempted:
            return "cycle_limit"
        if self.purchase.stopped:
            return "paused"
        choice = self._choose(assessment)
        if choice is None:
            return "not_attempted"
        flow, valuation = choice
        ask = assessment.ask
        if exact_link(ask) is None:
            screen.rejections["alert:exact_lot_unverified"] += 1
            return "exact_lot_unverified"
        dedupe = f"flipping-mvp:{ask.market}:{ask.native_id}"
        if card_delivery(self.router, dedupe):
            screen.rejections["alert:deduplicated"] += 1
            return "deduplicated"
        self.attempted = True
        try:
            return await self._verify_and_send(screen, assessment, valuation, flow, dedupe)
        except (OSError, ValueError, TimeoutError, *FLOOD_WAIT_ERRORS) as exc:
            reason = type(exc).__name__
            screen.rejections["alert:" + reason] += 1
            return reason

    async def _verify_and_send(self, screen, assessment, valuation, flow, dedupe):
        ask = assessment.ask
        intent = {
            "currency": ask.currency,
            "collection": ask.collection_id,
            "listing": ask.native_id,
            "price": str(ask.price),
        }
        adapter = PortalsPurchase(screen.source)
        intent["exit_terms"] = json.dumps(astuple(valuation.terms))

        valid_until = 0.0
        verification_failure = "paused"

        def dispatch_guard():
            return self.dispatch_guard() and time.time() < valid_until

        async def verify():
            nonlocal valid_until, verification_failure
            if self.purchase.stopped or (screen.keep_scanning and not screen.keep_scanning()):
                return False
            result = await adapter.market_preflight(intent)
            if result.reason:
                verification_failure = result.reason
                screen.rejections["alert:" + result.reason] += 1
            valid_until = result.valid_until or 0.0
            return (
                not result.reason
                and not self.purchase.stopped
                and (not screen.keep_scanning or screen.keep_scanning())
            )

        if not await verify():
            return verification_failure
        result = await deliver(
            self.router,
            self.purchase,
            ask,
            assessment.windows,
            dedupe_key=dedupe,
            economics=flow,
            comparisons=getattr(assessment, "comparisons", ()),
            valuation=valuation,
            fallback_photo=self.fallback_photo,
            verify=verify,
            dispatch_guard=dispatch_guard,
        )
        screen.counts["cards_" + result["status"]] += 1
        if result.get("deduplicated"):
            return "deduplicated"
        if result["status"] == "stale" and verification_failure != "paused":
            return verification_failure
        return result["status"]

    @staticmethod
    def _choose(assessment):
        ask, bid, resale = assessment.ask, assessment.bid, assessment.resale
        _, route = best_paper_route(assessment)
        rate = assessment.seller_rate
        if route == "BID":
            result = assessment.bid_result
            terms = ExitTerms.for_bid(ask, bid.bid, rate)
            valuation = CardValuation(
                terms,
                bid.seller_fee,
                result.tier,
                _rarity(result),
                bid.bid.depth,
                confidence="Свежая заявка",
            )
            return bid.cashflow, valuation
        if route == "TRADE":
            result = resale.result
            downside = historical_downside(assessment)
            terms = ExitTerms.for_resale(
                ask, resale.exit_price, rate, reserve=resale.forecast.risk_reserve
            )
            return resale.cashflow, CardValuation(
                terms,
                resale.seller_fee,
                result.tier,
                _rarity(result),
                forecast=resale.forecast,
                confidence=(
                    "Покрытая история"
                    if resale.forecast.evidence == "COVERED_HISTORY"
                    else "Сильная частичная выборка"
                ),
                competition_count=resale.competition.count,
                downside_profit=downside.profit if downside else None,
            )
        return None


def _rarity(result):
    number = result.features.number
    flags = result.features.backdrop_flags
    if number.pattern_class not in {"UNKNOWN", "N-D"}:
        flags = (number.pattern_class, *flags)
    if result.features.visual.is_monochrome:
        flags = (*flags, "MONOCHROME")
    return flags
