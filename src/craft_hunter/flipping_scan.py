"""Bounded v1.5 read-only collection and reproducible acceptance probes."""

import argparse
import asyncio
import json
import sqlite3
import time
from collections import Counter
from datetime import UTC, datetime

from .flipping_market_screen import MarketScreen
from .flipping_sources import sources
from .instance import InstanceLock
from .market_binding import scope_matches
from .market_history import SaleStore
from .mrkt_sale_posts import MRKT_REPORTED_SALES
from .paths import project_root
from .portals_catalog import ListingStore, scan_catalog
from .portals_exit import exit_summary, match_exit, resolve_seller_rate
from .tonnel_announcements import TONNEL_ANNOUNCEMENTS
from .tonnel_sale_posts import TONNEL_REPORTED_SALES
from .vault import restrict_directory


def _successful(page):
    return page.snapshot.status in {"ok", "empty"}


def _stamp(value):
    return datetime.fromtimestamp(value, UTC).isoformat() if value is not None else None


async def collect_tonnel(source, store, page_budget, *, keep_scanning=None):
    market, scope = "tonnel", "*"
    started = time.time()
    gate = store.access_gate(market, started)
    if gate:
        return {"status": "HISTORY_ONLY", "reason": gate, "dispatch": "gated"}
    cursor = store.cursor(market, scope)
    prior = store.coverage(market, scope)
    counts = Counter()
    earliest, latest = None, None
    reason, complete = "page_budget", False
    for index in range(page_budget):
        if index:
            await asyncio.sleep(1.1)
        if keep_scanning and not keep_scanning():
            reason = "paused"
            break
        page = await source.page(scope, "trade", cursor)
        counts["pages"] += 1
        if not _successful(page):
            reason = page.snapshot.reason
            if reason in {"access_blocked", "auth_required"}:
                store.block_access(market, reason)
            elif reason == "rate_limited":
                store.block_access(market, reason, max(time.time() + 30, page.snapshot.retry_at))
            if reason == "cursor_invalid_or_expired" and cursor:
                store.gap(market, scope)
            break
        quotes = page.snapshot.quotes
        counts["rows"] += page.snapshot.rows
        counts["clock_skew_rows"] += sum(q.source_at > q.observed_at for q in quotes)
        counts.update(q.currency for q in quotes)
        if quotes:
            dates = [q.source_at for q in quotes]
            earliest = min(dates) if earliest is None else min(earliest, *dates)
            latest = max(dates) if latest is None else max(latest, *dates)
        if (page.snapshot.rows and page.next_cursor == cursor) or (
            not page.terminal and page.next_cursor is None
        ):
            reason = "cursor_did_not_advance"
            break
        counts["ingested"] += store.record(
            market,
            scope,
            quotes,
            cursor=page.next_cursor,
            oldest=earliest,
        )
        if page.terminal:
            complete, reason = True, ""
            oldest = prior[0] if prior else store.replay_oldest(market, scope)
            if oldest is not None:
                store.cover(market, scope, min(started, oldest), started)
            break
        cursor = page.next_cursor
    coverage = store.coverage(market, scope)
    return {
        "status": "HISTORY_ONLY",
        "reason": reason,
        "terminal": complete,
        **counts,
        "first_source_at": _stamp(earliest),
        "last_source_at": _stamp(latest),
        "coverage": [_stamp(t) for t in coverage] if coverage else None,
        "elapsed_seconds": round(time.time() - started, 3),
    }


async def collect_portals(source, store, collection, page_budget, *, acceptance=False):
    started = time.time()
    report = {"status": "READ_ONLY", "calls": [], "accepted": 0}
    asks, bids, estimates = {}, (), {}

    async def read(side, cursor=None, *, period=None):
        page = await source.page(collection, side, cursor, period=period)
        snapshot = page.snapshot
        report["calls"].append(
            {
                "side": side,
                "cursor": cursor,
                "period": period,
                "status": snapshot.status,
                "reason": snapshot.reason,
                "rows": snapshot.rows,
            }
        )
        return page

    async def scan():
        nonlocal bids
        cursor = None
        for _ in range(2):
            page = await read("ask", cursor)
            if not _successful(page):
                return
            asks.update((q.native_id, q) for q in page.snapshot.quotes)
            if page.terminal or page.next_cursor is None:
                break
            cursor = page.next_cursor
        for scope in ("broad", "trait"):
            book = await source.scoped_offers(collection, scope, limit=20)
            report["calls"].append(
                {
                    "side": "bid",
                    "scope": scope,
                    "status": book.status,
                    "reason": book.reason,
                    "rows": book.rows,
                }
            )
            if book.status not in {"ok", "empty"}:
                return
            scoped = tuple(quote for quote in book.quotes if quote.scope == scope)
            report["calls"][-1]["scope_mismatches"] = len(book.quotes) - len(scoped)
            bids += scoped
        fees = await source.fees(collection)
        report["calls"].append({"side": "config", "status": fees.status, "reason": fees.reason})
        report["base_seller_rate"] = str(fees.fees.seller_rate) if fees.status == "ok" else None
        if fees.status != "ok":
            return
        zero_commission = await source.zero_commission(collection)
        rate = resolve_seller_rate(fees.fees, zero_commission)
        report["calls"].append(
            {
                "side": "collection_commission",
                "status": "ok" if rate is not None else "unknown",
            }
        )
        balance = await source.balance() if acceptance and asks else None
        if balance is not None:
            report["calls"].append(
                {
                    "side": "balance",
                    "status": "ok" if balance.available is not None else "unavailable",
                    "reason": balance.reason,
                    "http_status": balance.http_status,
                }
            )
        now = time.time()
        estimates.update(
            (key, match_exit(ask, bids, rate, balance, now=now)) for key, ask in asks.items()
        )
        evaluated = [value for value in estimates.values() if value.cashflow is not None]
        best = max(evaluated, key=lambda value: value.cashflow.profit, default=None)
        report["exit_model"] = {
            "seller_rate": str(rate) if rate is not None else None,
            "zero_commission": zero_commission,
            "valued_asks": len(evaluated),
            "positive_estimates": sum(value.cashflow.profit > 0 for value in evaluated),
            "best": exit_summary(best) if best else None,
            "blockers_by_ask": dict(
                Counter(reason for value in estimates.values() for reason in value.blockers)
            ),
        }
        report["history"] = {}
        for period in (
            ("seven_days", "fourteen_days", "one_month") if acceptance else ("one_month",)
        ):
            cursor, raw, adds, unit = None, 0, 0, 0
            bundles, unknown = 0, 0
            terminal = False
            for _ in range(page_budget):
                page = await read("trade", cursor, period=period)
                if not _successful(page):
                    break
                quotes = page.snapshot.quotes
                raw += page.snapshot.rows
                bundles += page.snapshot.excluded_bundle_rows
                unknown += page.snapshot.excluded_unknown_sales
                adds += store.record("portals", collection, quotes, cursor=None)
                unit += sum(q.unit_price_verified for q in quotes)
                terminal = page.terminal
                if terminal or page.next_cursor is None:
                    break
                cursor = page.next_cursor
            report["history"][period] = {
                "observed": raw,
                "new_unique": adds,
                "explicit_nonbundle": unit,
                "bundle_rows_excluded": bundles,
                "unknown_sale_rows": unknown,
                "terminal": terminal,
                "coverage": "PARTIAL" if raw else "NO_DATA",
            }
            if not _successful(page):
                return
        if acceptance and asks:
            first = next(iter(asks.values()))
            detail = await source.detail(collection, first.native_id)
            report["calls"].append(
                {
                    "side": "detail",
                    "status": detail.status,
                    "reason": detail.reason,
                    "rows": detail.rows,
                }
            )

    await scan()
    rejections = Counter()
    scope_matched = 0
    for ask in asks.values():
        matches_scope = any(scope_matches(ask, bid) is True for bid in bids)
        scope_matched += int(matches_scope)
        if not ask.exact_url:
            rejections["exact_lot_link_unverified"] += 1
        elif not matches_scope:
            rejections["scope_matched_bid_unavailable"] += 1
        elif outcome := estimates.get(ask.native_id):
            rejections[outcome.blockers[0]] += 1
        else:
            rejections["execution_route_unverified"] += 1
    report.update(
        unique_asks=len(asks),
        bids=len(bids),
        scope_matched=scope_matched,
        exact_lot_links=sum(q.exact_url is not None for q in asks.values()),
        photo_fields=sum(q.photo_url is not None for q in asks.values()),
        rejections=dict(rejections),
        elapsed_seconds=round(time.time() - started, 3),
    )
    return report, next(iter(asks.values()), None)


async def run(
    folder,
    *,
    markets,
    collection,
    tonnel_pages,
    portals_pages,
    acceptance=False,
    listings_only=False,
    policy=None,
    notify=None,
    keep_scanning=None,
    filters=None,
    enabled_tiers=None,
    watchlist_enabled=False,
    price_update_watch=True,
):
    active = sources(folder, enabled=markets)
    reports = {}
    try:
        with SaleStore(folder / "v15-sales.sqlite3") as store:
            if "tonnel" in active and (not keep_scanning or keep_scanning()):
                try:
                    reports["tonnel"] = await collect_tonnel(
                        active["tonnel"], store, tonnel_pages, keep_scanning=keep_scanning
                    )
                    if not keep_scanning or keep_scanning():
                        reports["tonnel"]["public_posts"] = await TONNEL_ANNOUNCEMENTS.collect(
                            folder
                        )
                except (OSError, ValueError, KeyError, sqlite3.OperationalError) as exc:
                    reports["tonnel"] = {"status": "HISTORY_ONLY", "reason": type(exc).__name__}
                if not keep_scanning or keep_scanning():
                    try:
                        posts = await TONNEL_REPORTED_SALES.collect(folder)
                        reports["tonnel"]["reported_sales"] = posts
                    except (OSError, ValueError, sqlite3.OperationalError) as exc:
                        reports["tonnel"]["reported_sales"] = {
                            "status": "unavailable",
                            "reason": type(exc).__name__,
                        }
            if "portals" in active and (not keep_scanning or keep_scanning()):
                try:
                    if collection is None:
                        with ListingStore(folder / "v15-listings.sqlite3") as listings:
                            screen = (
                                None
                                if listings_only
                                else MarketScreen(
                                    active["portals"],
                                    store,
                                    policy=policy,
                                    notify=notify,
                                    keep_scanning=keep_scanning,
                                    filters=filters,
                                    enabled_tiers=enabled_tiers,
                                    listing_store=listings,
                                    watchlist_enabled=watchlist_enabled,
                                )
                            )
                            report = await scan_catalog(
                                active["portals"],
                                listings,
                                page_budget=portals_pages,
                                screen=screen,
                                keep_scanning=keep_scanning,
                                cheap_sample=not listings_only,
                                market_watch=not listings_only,
                                priority_watch=not listings_only,
                                price_update_watch=price_update_watch and not listings_only,
                            )
                            if screen is not None:
                                report["valuation"] = screen.summary()
                                report["sales_corpus"] = store.verified_sample(
                                    "portals", now=time.time()
                                )
                            reports["portals"] = report
                    else:
                        reports["portals"], _ = await collect_portals(
                            active["portals"],
                            store,
                            collection,
                            portals_pages,
                            acceptance=acceptance,
                        )
                except (OSError, KeyError, ValueError, sqlite3.OperationalError) as exc:
                    reports["portals"] = {"status": "unavailable", "reason": type(exc).__name__}
            if "mrkt" in active and (not keep_scanning or keep_scanning()):
                result = await active["mrkt"].page(collection, "ask")
                reports["mrkt"] = {"status": "ACCESS_BLOCKED", "reason": result.snapshot.reason}
                try:
                    reports["mrkt"]["public_posts"] = await MRKT_REPORTED_SALES.collect(folder)
                except (OSError, ValueError, sqlite3.OperationalError) as exc:
                    reports["mrkt"]["public_posts"] = {
                        "status": "unavailable",
                        "reason": type(exc).__name__,
                    }
    finally:
        closed = await asyncio.gather(
            *(source.close() for source in active.values()), return_exceptions=True
        )
        for market, outcome in zip(active, closed, strict=True):
            if isinstance(outcome, Exception):
                reports.setdefault(market, {})["cleanup_error"] = type(outcome).__name__
    return reports


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--market", action="append", choices=("portals", "tonnel", "mrkt"))
    parser.add_argument("--collection", help="Run the focused Portals acceptance probe")
    parser.add_argument("--listings-only", action="store_true", help="Skip valuation and history")
    parser.add_argument("--tonnel-pages", type=int, choices=range(1, 21), default=20)
    parser.add_argument("--portals-pages", type=int, choices=range(1, 21), default=4)
    args = parser.parse_args()
    folder = project_root() / "data" / "secure-market"
    restrict_directory(folder)
    with InstanceLock(folder / "v15-scanner.lock"):
        result = asyncio.run(
            run(
                folder,
                markets=args.market or ("portals", "tonnel", "mrkt"),
                collection=args.collection,
                tonnel_pages=args.tonnel_pages,
                portals_pages=args.portals_pages,
                acceptance=True,
                listings_only=args.listings_only,
            )
        )
    report = {"at": _stamp(time.time()), "market_financial_writes": 0, "markets": result}
    payload = json.dumps(report, ensure_ascii=False, indent=2)
    report_name = "v15-scan-result.json" if args.collection else "flipping-mvp-scan-result.json"
    (folder / report_name).write_text(payload, encoding="utf-8")
    print(payload)


if __name__ == "__main__":
    main()
