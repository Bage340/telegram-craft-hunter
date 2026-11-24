"""Bounded multi-listing analysis for a priced Portals page."""

import time
from collections import Counter, defaultdict
from dataclasses import asdict, replace
from uuid import UUID

from .flipping_valuation import assess, best_paper_route, make_policy
from .market_history import DAY
from .markets import FeeSchedule
from .portals_catalog import PAUSE_REASONS
from .portals_exit import entry_blocker, resolve_seller_rate
from .portals_history_chain import (
    HistoryChain,
    check_history_page,
    extend_history,
    refresh_history_head,
)
from .portals_priority import listing_priority
from .resale_evidence import independent_matches
from .resale_market import competition_filters, exact_competition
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
        self.sample_type = "ask"
        self.by_sample = Counter()
        self.resale_evidence = Counter()
        self.history_visited = set()
        self.focused_history = {}
        self.competition_available = True
        self.local_seconds = 0.0

    def _check(self, side, result):
        self.calls.append(
            {"side": side, "status": result.status, "reason": result.reason, "rows": result.rows}
        )
        return result.reason if result.reason in PAUSE_REASONS else ""

    async def backfill(self, listings):
        if self.keep_scanning and not self.keep_scanning():
            return ""
        for (collection,) in self.sales.pending_portals_chains():
            if collection not in self.history_visited and listings.active_collection(collection):
                self.sales.record_backfill_attempt(collection, time.time())
                self.counts["independent_history_reads"] += 1
                if pause := await self._history(collection, deep_only=True):
                    return pause
                break
        return await self._focused_history()

    def _prioritize_history(self, ask, windows):
        if self.listing_store is None or entry_blocker(ask, ask.observed_at):
            return
        week = windows[0] if windows else None
        if independent_matches(week) >= 3 or (filters := competition_filters(ask)) is None:
            return
        priority = self.sample_type == "ask_priority"
        recent = listing_priority(ask, "new")
        floor = self.sample_type == "ask_floor"
        if not (priority or recent or floor):
            return
        order = (priority, recent, floor, -ask.price, ask.observed_at)
        key = (ask.collection_id, tuple(sorted(ask.attributes)))
        self.focused_history[key] = max(
            self.focused_history.get(key, (order, filters)),
            (order, filters),
            key=lambda row: row[0],
        )

    async def _focused_history(self):
        if self.keep_scanning and not self.keep_scanning():
            return ""
        ordered = sorted(self.focused_history.items(), reverse=True, key=lambda row: row[1][0])
        now = time.time()
        for (collection, attributes), (_, filters) in ordered[:12]:
            reserved = self.sales.reserve_focused_read(collection, filters, now)
            if reserved is None:
                break
            if not reserved:
                continue
            book = await self.source.scoped_history(collection, filters)
            pause = self._check("trade_focused", book)
            if pause or book.status != "ok":
                return pause
            now = time.time()
            matches = tuple(
                quote
                for quote in book.quotes
                if quote.collection_id == collection
                and quote.market == "portals"
                and quote.side == "trade"
                and quote.status == "completed"
                and quote.unit_price_verified
                and quote.currency == "GRAM"
                and quote.source_at is not None
                and now - 30 * DAY <= quote.source_at <= now
                and tuple(sorted(quote.attributes)) == attributes
            )
            added = self.sales.record("portals", collection, matches, cursor=None, focused=True)
            self.counts["focused_history_new"] += added
            self.counts["focused_history_matches"] += len(matches)
            self.counts["focused_history_distinct_gifts"] += len(
                {quote.native_id for quote in matches}
            )
            self.counts["history_new"] += added
            break
        return ""

    async def _history(self, collection, *, deep_only=False):
        started = time.time()
        self.history_visited.add(collection)
        checkpoint = self.sales.portals_chain(collection)
        earlier = None
        if checkpoint:
            earlier = HistoryChain(**{**checkpoint, "tail": tuple(checkpoint["tail"])})
        stored = self.sales.cursor("portals", collection) if checkpoint is not None else None
        head_at, last_head = self.sales.scan_phase("portals", collection)
        head_due = checkpoint is None or started - head_at >= 300
        if stored is None and (deep_only or not head_due):
            return ""
        head = not deep_only and (stored is None or (head_due and not last_head))
        cursor = None if head else stored
        page = await self.source.history_page(collection, cursor)
        result = page.snapshot
        pause = self._check("trade", result)
        if result.status not in {"ok", "empty"}:
            return pause

        checked = check_history_page(page, started)
        verified = None
        if checked is not None and (head or (earlier and earlier.next_cursor == cursor)):
            verified = extend_history(checked, None if head else earlier, started)
        if verified is None:
            self.counts["history_partial_pages"] += 1
        else:
            self.counts["history_verified_pages"] += 1
            self.counts["history_joined_pages"] += not head
        next_cursor = page.next_cursor if page.next_cursor != cursor else None
        keep_deep = (
            head
            and stored is not None
            and not page.terminal
            and (verified is None or (earlier and earlier.head_keys))
        )
        saved = earlier if keep_deep else verified
        keep_cursor = stored if keep_deep else next_cursor
        if head and earlier and (joined := refresh_history_head(checked, earlier, started)):
            saved = verified = joined
            keep_cursor = joined.next_cursor
            self.counts["history_refreshed_chains"] += 1
        self.counts["history_new"] += self.sales.record(
            "portals",
            collection,
            result.quotes,
            cursor=keep_cursor,
            reset_cursor=keep_cursor is None,
            phase=(started if head else head_at, head),
            chain=asdict(saved) if saved else {},
        )
        self.counts["history_rows"] += result.rows
        self.counts["history_verified_rows"] += sum(q.unit_price_verified for q in result.quotes)
        if verified and verified.oldest <= verified.head_at:
            self.sales.cover_history_chain("portals", collection, verified.oldest, verified.head_at)
            if head and page.terminal:
                self.counts["terminal_history_heads"] += 1
        return pause

    async def page(self, collection, quotes, zero_commission, *, sample="ask"):
        self.sample_type = sample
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
        local_start = time.perf_counter()
        now = time.time()
        past = defaultdict(list)
        for row in self.sales.comparables(candidates[0], now=now):
            traits, number = row[2], row[4]
            key = (
                traits.get("model"),
                traits.get("backdrop"),
                classify_number(number).pattern_class,
            )
            past[key].append(row)
        listings = (
            self.listing_store.listing_observations(collection, now - 7 * DAY)
            if self.listing_store
            else {}
        )
        windows_cache = {}
        assessments = []
        for ask in candidates:
            traits = tuple(sorted(ask.attributes))
            number = classify_number(ask.gift_number, now=now).pattern_class
            key = (traits, number, ask.gift_number)
            if key not in windows_cache:
                values = dict(traits)
                history = past[(values.get("model"), values.get("backdrop"), number)]
                windows_cache[key] = self.sales.windows(
                    ask, now=now, sampled=True, history=history, listings=listings
                )
            assessments.append(assess(ask, bids, rate, windows_cache[key], self.policy, now=now))
        self.local_seconds += time.perf_counter() - local_start
        pause = await self._check_resale_candidate(assessments, bids, rate)
        accepted = []
        for assessment in assessments:
            assessment = replace(
                assessment,
                bid_result=self._tier(assessment.bid_result),
                resale=replace(assessment.resale, result=self._tier(assessment.resale.result)),
            )
            self._record(assessment)
            if self.notify:
                priority, route = best_paper_route(assessment)
                if route:
                    accepted.append((priority, assessment))
        for _, assessment in sorted(accepted, key=lambda pair: pair[0], reverse=True):
            if self.keep_scanning and not self.keep_scanning():
                break
            if not pause:
                await self.notify(self, assessment)
        return pause

    async def _check_resale_candidate(self, assessments, bids, rate):
        if not self.competition_available or (self.keep_scanning and not self.keep_scanning()):
            return ""
        comparable = [
            (index, result)
            for index, result in enumerate(assessments)
            if result.resale.provisional_tier
            and any(tier >= result.resale.provisional_tier for tier in self.enabled_tiers)
            and competition_filters(result.ask) is not None
        ]
        if not comparable:
            return ""
        index, candidate = max(
            comparable,
            key=lambda pair: (
                pair[1].resale.provisional_tier in self.enabled_tiers,
                pair[1].resale.cashflow.profit,
            ),
        )
        ask = candidate.ask
        self.competition_available = False
        book = await self.source.scoped_asks(ask.collection_id, competition_filters(ask))
        pause = self._check("ask_competition", book)
        now = time.time()
        evidence = exact_competition(ask, book, now=now)
        assessments[index] = assess(
            ask, bids, rate, candidate.windows, self.policy, now=now, competition=evidence
        )
        self.counts["resale_competition_checks"] += 1
        return pause

    def _tier(self, result):
        if result and result.status == "ACCEPT" and result.tier not in self.enabled_tiers:
            return replace(result, status="REJECT", reasons=("TIER_DISABLED",))
        return result

    def _record(self, result):
        self._prioritize_history(result.ask, result.windows)
        self.counts["assessed"] += 1
        self.by_sample[self.sample_type] += 1
        self.counts["asks_with_comparables"] += any(window.observed for window in result.windows)
        week = result.windows[0] if result.windows else None
        if week:
            self.counts["asks_with_exact_7d"] += week.exact > 0
            self.counts["asks_with_3_exact_7d"] += (week.distinct_exact or 0) >= 3
        forecast = result.resale.forecast
        confidence = forecast.evidence if forecast else "ENTRY_UNVERIFIED"
        self.resale_evidence[confidence] += 1
        listed_at = result.ask.source_at
        if listed_at is not None and 0 <= result.ask.observed_at - listed_at <= 600:
            self.counts["recently_listed_assessed"] += 1
            self.counts["recent_listing_age_s_sum"] += round(result.ask.observed_at - listed_at)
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
        counts["nonpositive"] += bool(flow and flow.profit <= 0)
        counts["unpriced"] += flow is None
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
            "assessed_by_sample": dict(self.by_sample),
            "local_analysis_seconds": round(self.local_seconds, 5),
            "bid": dict(self.bid),
            "resale": dict(self.resale),
            "resale_evidence": dict(self.resale_evidence),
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
