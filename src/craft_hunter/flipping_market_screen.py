"""Bounded multi-listing analysis for a priced Portals page."""

import time
from collections import Counter
from dataclasses import replace
from uuid import UUID

from .flipping_valuation import assess, make_policy
from .portals_catalog import PAUSE_REASONS
from .portals_exit import resolve_seller_rate
from .valuation import classify_number


class MarketScreen:
    def __init__(
        self,
        source,
        sales,
        *,
        policy=None,
        notify=None,
        keep_scanning=None,
        filters=None,
        enabled_tiers=None,
    ):
        self.source, self.sales = source, sales
        self.policy = policy or make_policy()
        self.notify, self.keep_scanning, self.filters = notify, keep_scanning, filters
        self.enabled_tiers = {"T1", "T2", "T3"} if enabled_tiers is None else set(enabled_tiers)
        self.fees = None
        self.attempted_config = False
        self.calls = []
        self.counts = Counter()
        self.bid = Counter()
        self.resale = Counter()
        self.rejections = Counter()
        self.seen = set()
        self.best = {}

    def _check(self, side, result):
        self.calls.append(
            {"side": side, "status": result.status, "reason": result.reason, "rows": result.rows}
        )
        return result.reason if result.reason in PAUSE_REASONS else ""

    async def _history(self, collection, head):
        stored = self.sales.cursor("portals", collection)
        cursor = None if head else stored
        page = await self.source.page(collection, "trade", cursor, period="one_month")
        result = page.snapshot
        pause = self._check("trade", result)
        if result.status in {"ok", "empty"}:
            keep_cursor = stored if head and stored else page.next_cursor
            if keep_cursor == cursor and not head:
                keep_cursor = None
            if keep_cursor is None and stored is not None:
                self.sales.clear_cursor("portals", collection)
            self.counts["history_new"] += self.sales.record(
                "portals", collection, result.quotes, cursor=keep_cursor
            )
            self.counts["history_rows"] += result.rows
        return pause

    async def page(self, collection, quotes, zero_commission, *, head=False):
        candidates = []
        for quote in quotes:
            if quote.native_id in self.seen:
                continue
            self.seen.add(quote.native_id)
            if self.filters and not self.filters(quote):
                self.rejections["FILTERED"] += 1
                continue
            candidates.append(quote)
        if not candidates:
            return ""
        if not self.attempted_config:
            self.attempted_config = True
            result = await self.source.fees(collection)
            if pause := self._check("config", result):
                return pause
            if result.status == "ok":
                self.fees = result.fees
        if self.keep_scanning and not self.keep_scanning():
            return ""
        if pause := await self._history(collection, head):
            return pause
        bids = []
        for scope in ("broad", "trait"):
            if self.keep_scanning and not self.keep_scanning():
                return ""
            book = await self.source.scoped_offers(collection, scope, limit=25)
            if pause := self._check("bid_" + scope, book):
                return pause
            if book.status in {"ok", "empty"}:
                bids.extend(bid for bid in book.quotes if bid.scope == scope)
        rate = resolve_seller_rate(self.fees, zero_commission) if self.fees else None
        now = time.time()
        history = self.sales.comparables(candidates[0], now=now)
        windows_cache = {}
        for ask in candidates:
            traits = tuple(sorted(ask.attributes))
            number = classify_number(ask.gift_number, now=now).pattern_class
            key = (traits, number)
            if key not in windows_cache:
                windows_cache[key] = self.sales.windows(ask, now=now, sampled=True, history=history)
            assessment = assess(ask, bids, rate, windows_cache[key], self.policy, now=now)
            assessment = replace(
                assessment,
                bid_result=self._tier(assessment.bid_result),
                resale=replace(assessment.resale, result=self._tier(assessment.resale.result)),
            )
            self._record(assessment)
            if self.notify and (not self.keep_scanning or self.keep_scanning()):
                await self.notify(self, assessment)
        return ""

    def _tier(self, result):
        if result and result.status == "ACCEPT" and result.tier not in self.enabled_tiers:
            return replace(result, status="REJECT", reasons=("TIER_DISABLED",))
        return result

    def _record(self, result):
        self.counts["assessed"] += 1
        self.counts["asks_with_comparables"] += any(window.observed for window in result.windows)
        self._strategy(
            "bid", self.bid, result, result.bid.cashflow, result.bid_result, result.bid.blockers
        )
        self._strategy(
            "resale",
            self.resale,
            result,
            result.resale.cashflow,
            result.resale.result,
            (result.resale.reason,),
        )

    def _strategy(self, strategy, counts, assessment, flow, result, missing):
        counts["valued"] += flow is not None
        counts["positive"] += bool(flow and flow.profit > 0)
        if flow and (strategy not in self.best or flow.profit > self.best[strategy][0].profit):
            self.best[strategy] = (flow, assessment.ask)
        if result and result.status == "ACCEPT":
            counts["paper_candidates"] += 1
        else:
            for reason in result.reasons if result else missing:
                if reason and reason not in {"CONDITIONAL_BID", "ESTIMATED_EXIT_FROM_TRADES"}:
                    self.rejections[strategy + ":" + reason] += 1

    def summary(self):
        return {
            **dict(self.counts),
            "calls": self.calls,
            "bid": dict(self.bid),
            "resale": dict(self.resale),
            "rejections": dict(self.rejections),
            "best": {
                strategy: {
                    "listing": str(UUID(ask.native_id)),
                    "gift": ask.telegram_reference
                    if isinstance(ask.telegram_reference, str)
                    else None,
                    "net": str(flow.profit),
                    "roi_pct": str(flow.roi),
                }
                for strategy, (flow, ask) in self.best.items()
            },
        }
