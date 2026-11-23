"""Run one bounded Portals PAPER comparison and recheck one pair per scope."""

import argparse
import asyncio
import json
import time
from collections import Counter
from uuid import UUID

from .flipping_sources import DEFAULT_COLLECTION, sources
from .instance import InstanceLock
from .paths import project_root
from .portals_exit import exit_summary, match_exit, resolve_seller_rate, revalidate_exit
from .vault import restrict_directory

SCOPES = ("broad", "trait")
STOP = {"rate_limited", "access_blocked", "auth_rejected"}


async def _initial_book(portals, collection, traits, report):
    broad, focused = [], []
    floor = await portals.page(collection, "ask")
    report["floor_rows"] = floor.snapshot.rows
    if floor.snapshot.reason in STOP:
        return (), {}, floor.snapshot.reason
    broad.extend(floor.snapshot.quotes)
    for model, backdrop in traits:
        page = await portals.scoped_asks(collection, {"models": model, "backdrops": backdrop})
        report["trait_asks"].append(
            {"model": model, "backdrop": backdrop, "rows": page.rows, "reason": page.reason}
        )
        if page.reason in STOP:
            return (), {}, page.reason
        focused.extend(page.quotes)
    book = {}
    for scope in SCOPES:
        snapshot = await portals.scoped_offers(collection, scope)
        report["book_rows"][scope] = snapshot.rows
        if snapshot.reason in STOP:
            return (), {}, snapshot.reason
        report["book_status"][scope] = snapshot.status if not snapshot.reason else snapshot.reason
        book[scope] = tuple(quote for quote in snapshot.quotes if quote.scope == scope)
        report["book_scope_mismatches"][scope] = len(snapshot.quotes) - len(book[scope])
    return tuple({q.native_id: q for q in broad + focused}.values()), book, ""


async def _recheck(portals, collection, baseline, seller_rate, wallet):
    detail = await portals.detail(collection, baseline.ask.native_id)
    if detail.status != "ok":
        return {"observed_pair_rechecked": False, "detail_status": detail.reason or detail.status}
    scope = baseline.bid.scope
    book = await portals.scoped_offers(collection, scope)
    if book.status != "ok":
        return {"observed_pair_rechecked": False, "bid_book_status": book.reason or book.status}
    return exit_summary(
        revalidate_exit(
            baseline,
            detail.quotes[0],
            tuple(q for q in book.quotes if q.scope == scope),
            seller_rate,
            wallet,
            now=time.time(),
        )
    )


async def probe(portals, collection, traits):
    start = time.time()
    report = {
        "mode": "PAPER",
        "financial_writes": 0,
        "floor_rows": 0,
        "trait_asks": [],
        "book_rows": {},
        "book_status": {},
        "book_scope_mismatches": {},
    }
    config = await portals.fees(collection)
    if config.status != "ok":
        return {**report, "reason": config.reason or "market_config_unavailable"}
    zero = await portals.zero_commission(collection)
    rate = resolve_seller_rate(config.fees, zero)
    report["zero_commission"] = zero
    report["seller_rate"] = str(rate) if rate is not None else None
    asks, book, stop_reason = await _initial_book(portals, collection, traits, report)
    if stop_reason:
        return {**report, "reason": stop_reason}
    wallet = await portals.balance()
    report["wallet_status"] = wallet.reason or "ok"
    report["wallet_http"] = wallet.http_status
    now = time.time()
    report["unique_asks"] = len(asks)
    report["scopes"] = {}

    best = {}
    for scope in SCOPES:
        observations = [match_exit(ask, book[scope], rate, wallet, now=now) for ask in asks]
        complete = [o for o in observations if o.cashflow is not None]
        report["scopes"][scope] = {
            "matched_asks": sum(o.bid is not None for o in observations),
            "valued_asks": len(complete),
            "positive_asks": sum(o.cashflow.profit > 0 for o in complete),
            "blockers_by_ask": dict(
                Counter(b for observation in observations for b in observation.blockers)
            ),
        }
        if complete:
            best[scope] = max(complete, key=lambda o: o.cashflow.profit)
            report["scopes"][scope]["best_observed"] = exit_summary(best[scope])
    if best:
        fresh_config = await portals.fees(collection)
        if fresh_config.status == "ok":
            fresh_zero = await portals.zero_commission(collection)
            fresh_rate = resolve_seller_rate(fresh_config.fees, fresh_zero)
            fresh_wallet = await portals.balance()
            report["recheck_terms"] = {
                "seller_rate": str(fresh_rate) if fresh_rate is not None else None,
                "wallet_status": fresh_wallet.reason or "ok",
                "wallet_http": fresh_wallet.http_status,
            }
            for scope, estimate in best.items():
                report["scopes"][scope]["recheck"] = await _recheck(
                    portals, collection, estimate, fresh_rate, fresh_wallet
                )
        else:
            report["recheck_terms"] = {"reason": fresh_config.reason or "market_config_unavailable"}
    report["elapsed_seconds"] = round(time.time() - start, 3)
    return report


async def _run(folder, collection, traits):
    source = sources(folder, enabled=("portals",))["portals"]
    try:
        return await probe(source, collection, traits)
    finally:
        await source.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--collection", default=DEFAULT_COLLECTION)
    parser.add_argument("--trait", nargs=2, action="append", metavar=("MODEL", "BACKDROP"))
    args = parser.parse_args()
    collection = str(UUID(args.collection))
    traits = args.trait or []
    if len(traits) > 3:
        parser.error("At most three targeted trait reads")
    folder = project_root() / "data" / "secure-market"
    restrict_directory(folder)
    with InstanceLock(folder / "v15-scanner.lock"):
        report = asyncio.run(_run(folder, collection, traits))
    payload = json.dumps(report, ensure_ascii=False, indent=2)
    (folder / "v15-portals-exit-result.json").write_text(payload, encoding="utf-8")
    print(payload)


if __name__ == "__main__":
    main()
