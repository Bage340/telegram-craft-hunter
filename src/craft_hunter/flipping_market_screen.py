"""Bounded multi-listing analysis for a priced Portals page."""

import json
import time
from collections import Counter, defaultdict, deque
from dataclasses import asdict, replace
from uuid import UUID

from .flipping_sources import Page
from .flipping_valuation import assess, best_paper_route, historical_downside, make_policy
from .market_comparisons import ComparisonIndex, best_comparison, hierarchical_floor
from .market_funnel import BID, RESALE, MarketFunnel, first_blocker
from .market_history import DAY
from .markets import FeeSchedule
from .portals_catalog import PAUSE_REASONS
from .portals_exit import entry_blocker, resolve_seller_rate
from .portals_history_chain import (
    MAX_HISTORY_OFFSET,
    OVERLAP,
    SIZE,
    HistoryChain,
    check_history_page,
    extend_history,
    refresh_history_head,
)
from .portals_priority import listing_priority
from .resale_evidence import independent_matches
from .resale_market import TRAIT_KEYS, competition_filters, exact_competition
from .valuation import classify_number

FOCUS_LEVELS = {
    "A": ("model", "backdrop", "symbol"),
    "B": ("model", "backdrop"),
    "C": ("model",),
}
FOCUS_TERMINAL = {
    "empty",
    "terminal",
    "scope_unverified",
    "page_unverified",
    "overlap_lost",
    "offset_limit",
}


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
        watchlist_enabled=False,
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
        self.funnel = MarketFunnel()
        self.seen = set()
        self.best = {}
        self.sample_type = "ask"
        self.by_sample = Counter()
        self.input_by_collection = defaultdict(Counter)
        self.resale_evidence = Counter()
        self.history_visited = set()
        self.deferred_history = {}
        self.focused_history = {}
        self.focused_records = []
        self.competition_available = True
        self.watchlist_enabled = watchlist_enabled
        self.comparison_levels = Counter()
        self.model_watchlist = Counter()
        self.watchlist_counts = Counter()
        self.watchlist_recent = deque(maxlen=3)
        self.local_seconds = 0.0

    def _check(self, side, result):
        self.calls.append(
            {"side": side, "status": result.status, "reason": result.reason, "rows": result.rows}
        )
        return result.reason if result.reason in PAUSE_REASONS else ""

    async def backfill(self, listings):
        if self.keep_scanning and not self.keep_scanning():
            return ""

        def available(rows):
            return next(
                (
                    collection
                    for (collection,) in rows
                    if collection not in self.history_visited
                    and listings.active_collection(collection)
                ),
                None,
            )

        now = time.time()
        pending = available(self.sales.pending_portals_chains())
        refresh = available(self.sales.due_coverage_refresh(now, has_backfill=pending is not None))
        if refresh:
            before = self.sales.coverage("portals", refresh, verified=True)
            self.sales.record_head_refresh_attempt(refresh, now)
            self.counts["coverage_refresh_attempts"] += 1
            self.counts["independent_history_reads"] += 1
            if pause := await self._history(refresh, head_only=True):
                return pause
            after = self.sales.coverage("portals", refresh, verified=True)
            self.counts["coverage_refresh_proven"] += bool(
                after and after[0] <= now - 7 * DAY and after[1] > before[1]
            )
        elif pending:
            self.sales.record_backfill_attempt(pending, now)
            self.counts["independent_history_reads"] += 1
            if pause := await self._history(pending, deep_only=True):
                return pause
        elif deferred := next(
            (key for key in self.deferred_history if key not in self.history_visited), None
        ):
            if pause := await self._history(deferred):
                return pause
        return await self._focused_history()

    def _prioritize_history(self, ask, windows, comparisons=()):
        if self.listing_store is None or entry_blocker(ask, ask.observed_at):
            return
        week = windows[0] if windows else None
        if independent_matches(week) >= 14 or (filters := competition_filters(ask)) is None:
            return
        priority = self.sample_type == "ask_priority"
        recent = listing_priority(ask, "new")
        floor = self.sample_type == "ask_floor"
        if not (priority or recent or floor):
            return
        level, attributes, filters, progress = self._choose_focus(ask, filters, comparisons)
        key = (ask.collection_id, attributes)
        order = (priority, recent, floor, progress[2], -ask.price, ask.observed_at)
        prior = self.focused_history.get(key)
        if prior is None or order > prior[0]:
            self.focused_history[key] = order, filters, progress, level

    def _choose_focus(self, ask, filters, comparisons):
        supported = {row.level for row in comparisons if row.days == 7 and row.supported}
        actual = dict(ask.attributes)
        fallback = None
        for level, names in FOCUS_LEVELS.items():
            if level != "A" and (not comparisons or level in supported):
                continue
            scoped = {TRAIT_KEYS[name]: filters[TRAIT_KEYS[name]] for name in names}
            progress = self.sales.focused_progress(ask.collection_id, scoped)
            target = level, tuple(sorted((name, actual[name]) for name in names)), scoped, progress
            if fallback is None:
                fallback = target
            if progress[0] or progress[3] not in FOCUS_TERMINAL:
                return target
        return fallback

    async def _focused_history(self):
        if self.keep_scanning and not self.keep_scanning():
            return ""
        now = time.time()
        resumed = {}
        if self.listing_store is not None:
            for collection, filters, progress in self.sales.pending_focused_reads(now):
                if not self.listing_store.active_collection(collection):
                    continue
                for level, names in FOCUS_LEVELS.items():
                    if set(filters) == {TRAIT_KEYS[name] for name in names}:
                        attributes = tuple(
                            sorted((name, filters[TRAIT_KEYS[name]]) for name in names)
                        )
                        order = (False, 0, False, progress[2], 0, 0)
                        resumed[(collection, attributes)] = order, filters, progress, level
                        break
        ordered = list(resumed.items())
        ordered.extend(
            sorted(
                ((key, item) for key, item in self.focused_history.items() if key not in resumed),
                reverse=True,
                key=lambda row: row[1][0],
            )
        )
        for (collection, attributes), (_, filters, progress, level) in ordered[:12]:
            reserved = self.sales.reserve_focused_read(collection, filters, now)
            if reserved is None:
                break
            if not reserved:
                continue
            offset, previous_tail, _, _ = progress
            kwargs = {"offset": offset} if offset else {}
            book = await self.source.scoped_history(collection, filters, **kwargs)
            pause = self._check("trade_focused", book)
            if pause or book.status not in {"ok", "empty"}:
                self.sales.record_focused_progress(
                    collection,
                    filters,
                    offset=offset,
                    tail=previous_tail,
                    added=0,
                    status=book.reason or book.status,
                )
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
                and dict(attributes).items() <= dict(quote.attributes).items()
            )
            new_gifts = self.sales.independent_new_gifts(collection, matches, now)
            next_offset, tail, state = self._focused_seam(book, matches, offset, previous_tail, now)
            added = self.sales.record("portals", collection, matches, cursor=None, focused=True)
            self.sales.record_focused_progress(
                collection, filters, offset=next_offset, tail=tail, added=new_gifts, status=state
            )
            self.focused_records.append(
                {
                    "collection": collection,
                    "traits": filters,
                    "level": level,
                    "offset": offset,
                    "next_offset": next_offset,
                    "status": state,
                    "new_independent": new_gifts,
                }
            )
            self.counts["focused_history_new_gifts"] += new_gifts
            self.counts["focused_history_new"] += added
            self.counts["focused_history_matches"] += len(matches)
            self.counts["focused_history_distinct_gifts"] += len(
                {quote.native_id for quote in matches}
            )
            self.counts["history_new"] += added
            break
        return ""

    @staticmethod
    def _focused_seam(book, matches, offset, tail, now):
        terminal = book.rows < SIZE
        if not book.rows and book.status == "empty" and not offset:
            return 0, (), "empty"
        if len(matches) != len(book.quotes):
            return 0, (), "scope_unverified"
        checked = check_history_page(Page(book, None, terminal), now)
        if checked is None:
            return 0, (), "page_unverified"
        keys = checked.keys
        if offset and not any(
            keys[i : i + OVERLAP] == tail for i in range(len(keys) - OVERLAP + 1)
        ):
            return 0, (), "overlap_lost"
        if terminal:
            return 0, (), "terminal"
        next_offset = offset + SIZE - OVERLAP
        if next_offset > MAX_HISTORY_OFFSET:
            return 0, (), "offset_limit"
        return next_offset, keys[-OVERLAP:], "continue"

    async def _history(self, collection, *, deep_only=False, head_only=False):
        started = time.time()
        checkpoint = self.sales.portals_chain(collection)
        earlier = None
        if checkpoint:
            earlier = HistoryChain(**{**checkpoint, "tail": tuple(checkpoint["tail"])})
        stored = self.sales.cursor("portals", collection) if checkpoint is not None else None
        head_at, last_head = self.sales.scan_phase("portals", collection)
        head_due = checkpoint is None or started - head_at >= 300
        if not head_only and stored is None and (deep_only or not head_due):
            return ""
        self.history_visited.add(collection)
        head = head_only or (not deep_only and (stored is None or (head_due and not last_head)))
        cursor = None if head else stored
        page = await self.source.history_page(collection, cursor)
        result = page.snapshot
        pause = self._check("trade", result)
        if result.status not in {"ok", "empty"}:
            return pause

        checked = check_history_page(page, started, received=time.time())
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
        reads_at = time.time()
        verified_quotes = (
            q
            for q in result.quotes
            if q.currency == "GRAM"
            and q.unit_price_verified
            and q.source_at is not None
            and reads_at - 30 * DAY <= q.source_at <= reads_at
        )
        independent = self.sales.independent_new_gifts(collection, verified_quotes, reads_at)
        self.sales.record_history_yield(collection, independent)
        self.counts["history_new_independent"] += independent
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
        inputs = self.input_by_collection[collection]
        for quote in quotes:
            if quote.native_id in self.seen:
                continue
            self.seen.add(quote.native_id)
            inputs["discovered"] += 1
            if self.filters and not self.filters(quote):
                inputs["filtered"] += 1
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
        if sample in {"ask_priority", "market_head"}:
            self.deferred_history[collection] = None
        elif pause := await self._history(collection):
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
        historical_rows = self.sales.comparables(candidates[0], now=now)
        comparison_index = ComparisonIndex(historical_rows, now=now)
        for row in historical_rows:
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
        model_asks = self.listing_store.model_asks(collection, now) if self.listing_store else None
        if model_asks is not None:
            self.listing_store.record_model_floors(model_asks)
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
            comparisons = comparison_index.profile(ask, excluding_gift=ask.native_id)
            assessments.append(
                assess(
                    ask,
                    bids,
                    rate,
                    windows_cache[key],
                    self.policy,
                    now=now,
                    comparisons=comparisons,
                )
            )
        self.local_seconds += time.perf_counter() - local_start
        pause = await self._check_resale_candidate(assessments, bids, rate)
        accepted, decisions = [], []
        inputs["assessed"] += len(assessments)
        for assessment in assessments:
            assessment = replace(
                assessment,
                bid_result=self._tier(assessment.bid_result),
                resale=replace(assessment.resale, result=self._tier(assessment.resale.result)),
            )
            self._record(assessment)
            checked = self.funnel.record_assessment(assessment, now)
            priority, route = best_paper_route(assessment)
            model_context = model_asks.context_for(assessment.ask) if model_asks else None
            self.counts["model_ask_context"] += model_context is not None
            decisions.extend(self._decisions(assessment, route, now, model_context=model_context))
            if self.notify and route:
                accepted.append((priority, assessment, checked[BID if route == "BID" else RESALE]))
        self.sales.record_market_decisions(decisions)
        for _, assessment, eligible in sorted(accepted, key=lambda pair: pair[0], reverse=True):
            if self.keep_scanning and not self.keep_scanning():
                break
            if not pause:
                outcome = await self.notify(self, assessment)
                if outcome:
                    self.funnel.finish(eligible, outcome)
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
            ask,
            bids,
            rate,
            candidate.windows,
            self.policy,
            now=now,
            competition=evidence,
            comparisons=candidate.comparisons,
        )
        self.counts["resale_competition_checks"] += 1
        return pause

    def queue_watch_reviews(self, now):
        if not self.watchlist_enabled or self.listing_store is None:
            return
        for listing, collection, reviewed_at in self.sales.due_watch_reviews(now):
            if listing in self.seen:
                continue
            queued = self.listing_store.queue_watch_review(listing, collection, now)
            if queued is not None:
                self.sales.mark_watch_queued(listing, reviewed_at, now)
                self.counts["watchlist_rechecks_queued"] += queued

    def _decisions(self, assessment, route, now, *, model_context=None):
        ask = assessment.ask
        best = best_comparison(assessment.comparisons)
        level = best.level if best else "NONE"
        self.comparison_levels[level] += 1
        base = {"level": level, "independent": best.gifts if best else 0}
        decisions = []
        for category, result in (
            ("INSTANT BID", assessment.bid_result),
            ("MARKET FLIP", assessment.resale.result),
        ):
            if not result or result.status != "ACCEPT":
                continue
            flow = (
                assessment.bid.cashflow if category == "INSTANT BID" else assessment.resale.cashflow
            )
            payload = {
                **base,
                "tier": result.tier,
                "reasons": result.reasons,
                "net": str(flow.profit),
                "roi": str(flow.roi),
            }
            if category == "MARKET FLIP" and (downside := historical_downside(assessment)):
                payload["downside_net"] = str(downside.profit)
            decisions.append(self._decision_row(ask, category, payload))
        floor = hierarchical_floor(assessment.comparisons)
        below_sales = floor is not None and ask.price < floor
        below_model = bool(model_context and model_context.discounted)
        watching = not route and (below_sales or below_model) and not entry_blocker(ask, now)
        if watching and below_model:
            self.model_watchlist[level] += 1
        if self.watchlist_enabled:
            self.sales.retain_watch_review(ask, now, watching=watching)
        if watching:
            self.watchlist_counts[level] += 1
            if self.watchlist_enabled:
                payload = {
                    **base,
                    "gift": ask.telegram_reference or ask.gift_name or "Подарок",
                    "reason": (
                        "Цена ниже квартиля · требуется проверка"
                        if below_sales
                        else "Цена ниже наблюдавшихся лотов модели"
                    ),
                    "entry": str(ask.price),
                    "reference": str(floor if below_sales else model_context.floor),
                    "sampled_model_asks": model_context.lots if model_context else 0,
                }
                for strategy, result, key in (
                    (BID, assessment.bid_result, "bid_blocker"),
                    (RESALE, assessment.resale.result, "resale_blocker"),
                ):
                    if failure := first_blocker(strategy, assessment, result, now):
                        payload[key] = failure[1]
                self.watchlist_recent.appendleft(payload)
                decisions.append(self._decision_row(ask, "WATCHLIST", payload))
        return decisions

    @staticmethod
    def _decision_row(ask, category, payload):
        return ask.market, ask.native_id, category, ask.observed_at, json.dumps(payload)

    def _tier(self, result):
        if result and result.status == "ACCEPT" and result.tier not in self.enabled_tiers:
            return replace(result, status="REJECT", reasons=("TIER_DISABLED",))
        return result

    def _record(self, result):
        self._prioritize_history(result.ask, result.windows, result.comparisons)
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
            "comparison_levels": dict(self.comparison_levels),
            "focused_reads": self.focused_records,
            "history_yield": self.sales.history_yields(),
            "funnel": self.funnel.summary(),
            "screen_input": {
                collection: {
                    **counts,
                    "not_assessed": counts["discovered"] - counts["filtered"] - counts["assessed"],
                }
                for collection, counts in self.input_by_collection.items()
            },
            "watchlist": {
                "candidates": sum(self.watchlist_counts.values()),
                "by_level": dict(self.watchlist_counts),
                "recent": list(self.watchlist_recent),
            },
            "model_discount_watchlist": sum(self.model_watchlist.values()),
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
