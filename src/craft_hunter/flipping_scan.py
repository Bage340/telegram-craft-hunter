"""Bounded v1.5 read-only collection and reproducible acceptance probes."""

import argparse
import asyncio
import json
import time
from collections import Counter
from datetime import UTC, datetime

from .flipping_sources import DEFAULT_COLLECTION, sources
from .instance import InstanceLock
from .market_binding import scope_matches
from .market_history import SaleStore
from .paths import project_root
from .vault import restrict_directory


def _successful(page):
    return page.snapshot.status in {"ok", "empty"}


def _stamp(value):
    return datetime.fromtimestamp(value, UTC).isoformat() if value is not None else None


async def collect_tonnel(source, store, page_budget):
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
    asks, bids = {}, ()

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
        page = await read("bid")
        if not _successful(page):
            return
        bids = page.snapshot.quotes
        fees = await source.fees(collection)
        report["calls"].append({"side": "config", "status": fees.status, "reason": fees.reason})
        report["base_seller_rate"] = str(fees.fees.seller_rate) if fees.status == "ok" else None
        if fees.status != "ok":
            return
        report["history"] = {}
        for period in (
            ("seven_days", "fourteen_days", "one_month") if acceptance else ("one_month",)
        ):
            cursor, raw, adds, unit = None, 0, 0, 0
            terminal = False
            for _ in range(page_budget):
                page = await read("trade", cursor, period=period)
                if not _successful(page):
                    break
                quotes = page.snapshot.quotes
                raw += page.snapshot.rows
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
            if detail.status not in {"ok", "empty"}:
                return
            balance = await source.balance()
            report["calls"].append(
                {
                    "side": "balance",
                    "status": "ok" if balance.available is not None else "unavailable",
                    "reason": balance.reason,
                    "http_status": balance.http_status,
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


async def run(folder, *, markets, collection, tonnel_pages, portals_pages, acceptance=False):
    active = sources(folder, enabled=markets)
    reports = {}
    try:
        with SaleStore(folder / "v15-sales.sqlite3") as store:
            if "tonnel" in active:
                reports["tonnel"] = await collect_tonnel(active["tonnel"], store, tonnel_pages)
            if "portals" in active:
                try:
                    reports["portals"], _ = await collect_portals(
                        active["portals"],
                        store,
                        collection,
                        portals_pages,
                        acceptance=acceptance,
                    )
                except (OSError, KeyError, ValueError) as exc:
                    reports["portals"] = {"status": "unavailable", "reason": type(exc).__name__}
            if "mrkt" in active:
                result = await active["mrkt"].page(collection, "ask")
                reports["mrkt"] = {"status": "ACCESS_BLOCKED", "reason": result.snapshot.reason}
    finally:
        await asyncio.gather(*(source.close() for source in active.values()))
    return reports


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--market", action="append", choices=("portals", "tonnel", "mrkt"))
    parser.add_argument("--collection", default=DEFAULT_COLLECTION)
    parser.add_argument("--tonnel-pages", type=int, choices=range(1, 21), default=20)
    parser.add_argument("--portals-pages", type=int, choices=range(1, 6), default=2)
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
            )
        )
    report = {"at": _stamp(time.time()), "market_financial_writes": 0, "markets": result}
    payload = json.dumps(report, ensure_ascii=False, indent=2)
    (folder / "v15-scan-result.json").write_text(payload, encoding="utf-8")
    print(payload)


if __name__ == "__main__":
    main()
