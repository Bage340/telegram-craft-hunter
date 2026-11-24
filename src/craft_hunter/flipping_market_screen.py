"""Bounded multi-listing analysis for a priced Portals page."""

import time
from collections import Counter
from dataclasses import replace
from uuid import UUID

from .flipping_valuation import assess, make_policy
from .market_history import DAY
from .markets import FeeSchedule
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
        listing_store=None,
    ):
        self.source, self.sales = source, sales
        self.policy = policy or make_policy()
        self.notify, self.keep_scanning, self.filters = notify, keep_scanning, filters
        self.enabled_tiers = {"T1", "T2", "T3"} if enabled_tiers is None else set(enabled_tiers)
        self.listing_store = listing_store
        cached = listing_store.cached_fee(time.time()) if listing_store else None
        self.fees = FeeSchedule(seller_rate=cached) if cached is not None else None
        self.attempted_config = self.fees is not None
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

    async def _history(self, collection):
        started = time.time()
        stored = self.sales.cursor("portals", collection)
        head_at, last_head = self.sales.scan_phase("portals", collection)
        head_due = started - head_at >= 300
        if stored is None and not head_due:
            return ""
        head = stored is None or (head_due and not last_head)
        cursor = None if head else stored
        page = await self.source.page(collection, "trade", cursor, period="one_month")
        result = page.snapshot
        pause = self._check("trade", result)
        if result.status in {"ok", "empty"}:
            next_cursor = page.next_cursor if page.next_cursor != cursor else None
            keep_cursor = stored if head and not page.terminal and stored else next_cursor
            self.counts["history_new"] += self.sales.record(
                "portals",
                collection,
                result.quotes,
                cursor=keep_cursor,
                reset_cursor=keep_cursor is None,
                phase=(started if head else head_at, head),
            )
            self.counts["history_rows"] += result.rows
            if head and self._complete_month_head(page, started):
                oldest = min(quote.source_at for quote in result.quotes)
                self.sales.cover("portals", collection, oldest, started)
                self.counts["terminal_history_heads"] += 1
        return pause

    @staticmethod
    def _complete_month_head(page, started):
        result = page.snapshot
        return (
            page.terminal
            and page.next_cursor is None
            and bool(result.quotes)
            and result.rows < 20
            and result.rows == result.excluded_bundle_rows + len(result.quotes)
            and all(
                quote.unit_price_verified
                and quote.source_at is not None
                and started - 32 * DAY <= quote.source_at <= started
                for quote in result.quotes
            )
        )

    async def page(self, collection, quotes, zero_commission):
        candidates = []
        for quote in quotes:
            if quote.native_id in self.seen:
                continue
            self.seen.add(quote.native_id)
            if self.filters and not self.filters(quote):
                self.rejections["FILTERED"] += 1
                continue
            candidates.append(quote)
        if not candidates or (self.keep_scanning and not self.keep_scanning()):
            return ""
        if not self.attempted_config:
            self.attempted_config = True
            result = await self.source.fees(collection)
            if pause := self._check("config", result):
                return pause
            if result.status == "ok" and result.fees.seller_rate is not None:
                self.fees = result.fees
                if self.listing_store is not None:
                    self.listing_store.save_fee(time.time(), self.fees.seller_rate)
        if self.keep_scanning and not self.keep_scanning():
            return ""
        if pause := await self._history(collection):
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
        listings = (
            self.listing_store.listing_observations(collection, now - 7 * DAY)
            if self.listing_store
            else {}
        )
        windows_cache = {}
        for ask in candidates:
            traits = tuple(sorted(ask.attributes))
            number = classify_number(ask.gift_number, now=now).pattern_class
            key = (traits, number)
            if key not in windows_cache:
                windows_cache[key] = self.sales.windows(
                    ask, now=now, sampled=True, history=history, listings=listings
                )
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
