"""One bounded Portals read/paper pass. No orders or financial API methods."""

import argparse
import asyncio
import json
import logging
import time
from collections import Counter
from dataclasses import asdict
from decimal import Decimal
from pathlib import Path

from dotenv import dotenv_values
from telethon import errors

from .flipping_sources import PortalsPacedGet
from .market_binding import bind_ask, scope_matches
from .market_credentials import load_key
from .markets import FeeSchedule, MarketCache, MarketSnapshot, PortalsAdapter
from .paper_pipeline import PaperCandidate, PaperStore
from .paths import project_root
from .transport import BudgetExhausted
from .valuation import TierThreshold, ValuationPolicy


def research_policy():
    """Explicit experimental gates, not calibrated expected returns or premiums."""
    return ValuationPolicy(
        (
            TierThreshold("T1", Decimal("5"), Decimal("0.3"), 0.9, 0.8, 10),
            TierThreshold("T2", Decimal("3"), Decimal("0.2"), 0.8, 0.6, 5),
            TierThreshold("T3", Decimal("1"), Decimal("0.1"), 0.6, 0.3, 1),
        ),
        currency="GRAM",
        max_market_age_seconds=30,
    )


def evaluate_snapshots(snapshots, bindings, store, *, now, visual_cache=None):
    """Persist actual evidence gaps; a collection's highest bid is not universal."""
    asks = snapshots.get("ask", MarketSnapshot("portals", "empty"))
    bids = snapshots.get("bid", MarketSnapshot("portals", "empty"))
    config = snapshots.get("config", MarketSnapshot("portals", "empty"))
    by_slug = {b["slug"]: b for b in bindings}
    counts, reasons = Counter(), Counter()
    if asks.status == "ok" and not asks.stale:
        for ask in asks.quotes:
            binding = by_slug.get(ask.telegram_reference, {})
            bound, traits, verified = bind_ask(ask, binding, now=now)
            matching = (
                [b for b in bids.quotes if scope_matches(ask, b) is True]
                if (bids.status == "ok" and not bids.stale)
                else []
            )
            bid = max(matching, key=lambda b: b.price) if matching else None
            # Snapshot contains only a partial fee schedule. Missing cashout, network,
            # self-trade, depth and demand confidence must remain explicit unknowns.
            candidate = PaperCandidate(
                str(ask.telegram_reference or ask.native_id or "unknown"),
                traits,
                ask=bound,
                bid=bid,
                fees=config.fees if config.status == "ok" else FeeSchedule(),
                traits_source="official Telegram getUniqueStarGift" if verified else "",
                traits_verified=verified,
                input_reasons=("market_execution_not_accepted",),
            )
            saved = store.evaluate_and_save(
                candidate, research_policy(), now=now, visual_cache=visual_cache
            )
            counts.update(
                candidates=1,
                inserted=int(saved.inserted),
                matched_bids=int(bid is not None),
                official_bindings=int(verified),
                accepted=int(saved.evaluation.result.status == "ACCEPT"),
            )
            reasons.update(saved.evaluation.reasons)
    return {
        **{
            k: counts[k]
            for k in ("candidates", "inserted", "matched_bids", "official_bindings", "accepted")
        },
        "reasons": dict(sorted(reasons.items())),
        "pending_notifications": len(store.pending()),
        "policy": "experimental_uncalibrated",
        "paper_only": True,
    }


async def notify_diagnostic(summary, *, run_key):
    """Send an explicitly labelled test summary to the approved forum only."""
    from .bot_setup import BOT_DIR, BOT_VAULT, load_identity
    from .dedicated_bot import DedicatedBotTransport
    from .forum import ForumRouter
    from .storage import Store

    identity = load_identity(BOT_VAULT)
    with Store(BOT_DIR / "bot.sqlite3") as store:
        transport = DedicatedBotTransport(identity, store)
        bot_id = await transport.verify_identity()
        router = ForumRouter(
            store,
            transport,
            approved_chat_id=identity.approved_chat_id,
            owner_user_id=identity.owner_id,
            bot_user_id=bot_id,
        )
        from .paper_dispatch import dispatch_pending

        with PaperStore(Path("data/secure-market/paper.sqlite3")) as paper:
            dispatched = await dispatch_pending(paper, router)
        text = (
            "Диагностика Craft Hunter: реальные данные Portals, только paper-проверка.\n"
            f"Проверено ask: {summary['candidates']}; "
            f"подходящих scope bid: {summary['matched_bids']}.\n"
            f"Принято возможностей: {summary['accepted']}. Покупки и офферы не выполнялись.\n"
            "Неполные комиссии, маршрут и спрос блокируют торговые сигналы."
        )
        outcome = await router.send("flipping", text, "paper-diagnostic:" + run_key)
        return asdict(outcome) | {"paper_dispatch": dispatched}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", default="data/secure-market/market.env")
    parser.add_argument("--collection", default="6d216503-7294-4204-aece-ac11534640a4")
    parser.add_argument("--notify-diagnostic", action="store_true")
    parser.add_argument("--verify-telegram-limit", type=int, choices=range(0, 6), default=0)
    parser.add_argument("--telegram-env", default="data/secure-local/local.env")
    args = parser.parse_args()
    from .browser_market import BrowserGet

    folder = project_root() / "data" / "secure-market"
    try:
        settings = dotenv_values(args.env)
        token = load_key(
            settings["PORTALS_KEY_VAULT"], owner_id=int(settings["PORTALS_OWNER_ID"])
        ).token
        snapshots, reads = {}, []
        with BrowserGet() as browser, MarketCache(folder / "quotes.sqlite3") as cache:

            def get(url, *, params, headers):
                response = browser(url, params=params, headers=headers)
                reads.append(
                    {
                        "path": url.removeprefix("https://portal-market.com"),
                        "status": response.status,
                        "request_processing_seconds": browser.last_elapsed_seconds,
                    }
                )
                return response

            paced = PortalsPacedGet(get, folder / "v15-portals-gate.sqlite3")
            adapter = PortalsAdapter(paced, partner_key=token)
            for side in ("config", "ask", "bid", "trade"):
                if snapshots and next(reversed(snapshots.values())).status == "unavailable":
                    break
                snapshots[side] = cache.read(adapter, args.collection, side, now=time.time())
                time.sleep(1.1)
        path = folder / "telegram-bindings.json"
        bindings = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
        telegram_reads = 0
        if args.verify_telegram_limit and "ask" in snapshots:
            from .gift_binding import refresh_bindings

            logging.getLogger("telethon").setLevel(logging.CRITICAL)
            bindings, telegram_reads = asyncio.run(
                refresh_bindings(
                    [q.telegram_reference for q in snapshots["ask"].quotes],
                    env=args.telegram_env,
                    limit=args.verify_telegram_limit,
                )
            )
            path.write_text(json.dumps(bindings, ensure_ascii=False, indent=2), encoding="utf-8")
        with PaperStore(folder / "paper.sqlite3") as store:
            summary = evaluate_snapshots(snapshots, bindings, store, now=time.time())
        summary.update(
            observed_at=time.time(),
            http_reads=reads,
            snapshots={
                side: {
                    "status": s.status,
                    "reason": s.reason,
                    "quotes": len(s.quotes),
                    "stale": s.stale,
                }
                for side, s in snapshots.items()
            },
            craft_time=None,
            global_craft_recall=None,
            telegram_reads=telegram_reads,
        )
        if args.notify_diagnostic:
            summary["notification"] = asyncio.run(
                notify_diagnostic(summary, run_key="stage13-completion")
            )
        (folder / "paper-live-result.json").write_text(
            json.dumps(summary, default=str, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(json.dumps(summary, default=str, ensure_ascii=False))
        if any(s.status not in {"ok", "empty"} for s in snapshots.values()):
            raise SystemExit(2)
    except (OSError, ValueError, KeyError, errors.RPCError, BudgetExhausted):
        print(json.dumps({"status": "failed", "reason": "local_input_or_network_error"}))
        raise SystemExit(2) from None


if __name__ == "__main__":
    main()
