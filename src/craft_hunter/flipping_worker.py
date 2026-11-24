"""Bounded PAPER collection driven by the existing owner-only control listener."""

import asyncio
import json
import sqlite3
import time
from datetime import UTC, datetime
from decimal import Decimal
from threading import Event

from .flipping_options import DEFAULT_OPTIONS, PROFIT_PRESETS, ROI_PRESETS, matches, modify
from .flipping_scan import run
from .flipping_sources import MRKT, PORTALS, TONNEL
from .flipping_valuation import make_policy
from .instance import InstanceBusy, InstanceLock
from .vault import restrict_directory

MARKETS = (PORTALS, TONNEL, MRKT)


def _portals_summary(last):
    lines = [
        f"Коллекции {last['checked_collections']}/{last['available_collections']}"
        f" · лоты {last['tracked_listings']}"
        f" · свежие при скане {last['fresh_listings']}"
    ]
    if corpus := last.get("sales_corpus"):
        periods = ("7", "14", "30")
        if observed := corpus.get("observed_windows"):
            sizes = "/".join(str(observed[days]["sales"]) for days in periods)
            lines.append(f"Продажи 7/14/30 дн. {sizes}")
        coverage = "/".join(str(corpus["covered_collections"][days]) for days in periods)
        lines.append(f"Продажи за 30 дн. {corpus['verified_sales_30d']} · полный охват {coverage}")
    valuation = last.get("valuation", {})
    lines.append(f"Оценено {valuation.get('assessed', 0)} · допуск к PAPER")
    for key, label in (("bid", "INSTANT BID · Заявки"), ("resale", "MARKET FLIP · Перепродажа")):
        strategy = valuation.get(key, {})
        lines.append(
            f"{label} {strategy.get('paper_candidates', 0)}"
            f" · положительных оценок {strategy.get('positive', 0)}"
        )
    if levels := valuation.get("comparison_levels"):
        lines.append(
            "Качество сравнения "
            + " · ".join(f"{level} {levels.get(level, 0)}" for level in "ABCD")
        )
    if "priority_checked" in last:
        lines.append(
            f"Снижения {last['price_drops']} · приоритет {last['priority_checked']} проверено / "
            f"{last['priority_pending']} в очереди"
        )
    rejects = sorted(valuation.get("rejections", {}).items(), key=lambda row: -row[1])[:3]
    if rejects:
        lines.append("Отсев: " + " · ".join(f"{reason} {n}" for reason, n in rejects))
    return lines


def _watchlist_summary(enabled, watchlist):
    if not enabled:
        return ["WATCHLIST · выключен"]
    lines = [f"WATCHLIST · наблюдение · {watchlist.get('candidates', 0)}"]
    by_level = watchlist.get("by_level", {})
    if by_level:
        lines.append(" · ".join(f"{level} {by_level.get(level, 0)}" for level in "ABCD"))
    for item in watchlist.get("recent", ())[:3]:
        gift = " ".join(str(item["gift"]).split())[:46]
        reason = " ".join(str(item["reason"]).split())[:52]
        lines.append(f"• {gift} · {item['level']} · {reason}")
    return lines


class FlippingWorker:
    def __init__(self, store, folder, purchase):
        self.store, self.folder, self.purchase = store, folder, purchase
        self.changed = asyncio.Event()
        self.publisher = None
        self.dispatch_cancellation = Event()
        restrict_directory(folder)
        store.db.execute("""
            CREATE TABLE IF NOT EXISTS flipping_settings(
                id INTEGER PRIMARY KEY, version INTEGER NOT NULL, payload TEXT NOT NULL)
        """)
        with store.db:
            store.db.execute(
                "INSERT OR IGNORE INTO flipping_settings VALUES(1,1,?)",
                (json.dumps(DEFAULT_OPTIONS),),
            )

    def settings(self):
        row = self.store.db.execute(
            "SELECT version,payload FROM flipping_settings WHERE id=1"
        ).fetchone()
        return row[0], {**DEFAULT_OPTIONS, **json.loads(row[1])}

    def update(self, version, action):
        current, config = self.settings()
        edited = modify(config, action) if current == version else None
        if edited is None:
            return False
        if action == "stop":
            self.dispatch_cancellation.set()
            self.purchase.emergency_stop(True)
            edited = {**edited, "enabled": False}
        with self.store.db:
            changed = self.store.db.execute(
                "UPDATE flipping_settings SET version=version+1,payload=? WHERE id=1 AND version=?",
                (json.dumps(edited), version),
            ).rowcount
        if not changed:
            return False
        self.dispatch_cancellation.set()
        if action == "resume":
            self.purchase.emergency_stop(False)
        self.changed.set()
        return True

    def _health(self, status, **extra):
        data = {"status": status, **extra}
        previous = self.store.get_state("flipping_health", {})
        if data != {key: value for key, value in previous.items() if key != "at"}:
            self.store.set_state("flipping_health", {**data, "at": time.time()})

    def panel(self):
        version, settings = self.settings()
        health = self.store.get_state("flipping_health", {})
        report = self.store.get_state("flipping_last_scan", {})
        real, demo = self.purchase.ledger()
        lines = [
            "CRAFT PAUSED · PAPER · REAL PURCHASE DISABLED",
            f"Флиппинг: {health.get('status', 'не запущен')} · "
            f"запрос запуска: {'да' if settings['enabled'] else 'нет'}",
            f"Журнал: {real} PAPER / {demo} DEMO · "
            f"аварийная пауза: {'да' if self.purchase.stopped else 'нет'}",
        ]
        lines.append(
            f"От {settings['profit']} GRAM · ROI от {settings['roi']}% · "
            f"{' / '.join(settings['tiers']) or 'тиры выключены'}"
        )
        filters = " · ".join(
            f"{name} {', '.join(settings[key])[:100] or 'все'}"
            for key, name in (("collections", "Коллекции"), ("rarity", "Признаки"))
        )
        lines.append(filters)
        latest_success = self.store.get_state("flipping_last_success", 0)
        if latest_success:
            stamp = datetime.fromtimestamp(latest_success, UTC).strftime("%d.%m %H:%M UTC")
            lines.append(f"Последний успешный цикл {stamp}")
        valuation = report.get("markets", {}).get("portals", {}).get("valuation", {})
        lines.extend(_watchlist_summary(settings["watchlist"], valuation.get("watchlist", {})))
        lines.append("Фильтры: /flip_collections и /flip_rarity · через |, сброс *")
        for at, market, currency, amount, demo in self.purchase.recent():
            stamp = datetime.fromtimestamp(at, UTC).strftime("%d.%m %H:%M UTC")
            mode = "DEMO" if demo else "PAPER"
            lines.append(f"{stamp} · {mode} {market} {amount} {currency}")
        market_buttons = []
        for caps in MARKETS:
            market = caps.market
            last = report.get("markets", {}).get(market, {})
            age = report.get("at")
            calls = last.get("calls", ())
            latest_error = next(
                (call["reason"] for call in reversed(calls) if call.get("reason")), ""
            )
            reason = last.get("reason") or latest_error or caps.reason
            enabled = settings[market]
            lines.append(
                f"{market.upper()}: {caps.status if enabled else 'OFF'} · {reason}"
                + (f" · {int(time.time() - age)} с назад" if last and age else "")
            )
            if market == "portals" and "available_collections" in last:
                lines.extend(_portals_summary(last))
            if posts := last.get("public_posts"):
                count = posts.get("sample", 0)
                if posts["status"] in {"ANNOUNCEMENTS_ONLY", "REPORTED_SALES_ONLY"}:
                    label = "объявления" if market == "tonnel" else "публикации продаж"
                    lines.append(f"{market.upper()} · {label} {count} · текущих котировок 0")
                elif posts.get("reason"):
                    lines.append(f"{market.upper()} · канал: {posts['reason']}")
            if market == "tonnel" and (reported := last.get("reported_sales")):
                lines.append(f"Tonnel · публикации продаж {reported.get('sample', 0)}")
            if market == "tonnel" and last.get("coverage"):
                lines.append("Tonnel replay: " + " … ".join(last["coverage"]))
            market_buttons.append(
                {
                    "text": f"{market.upper()} {'✓' if enabled else '○'}",
                    "callback_data": f"control:flip:{version}:{market}",
                }
            )
        action = "resume" if self.purchase.stopped else "stop"
        rows = [
            market_buttons,
            [
                {
                    "text": f"WATCHLIST {'✓' if settings['watchlist'] else '○'}",
                    "callback_data": f"control:flip:{version}:watchlist",
                }
            ],
            [
                {
                    "text": f"{tier} {'✓' if tier in settings['tiers'] else '○'}",
                    "callback_data": f"control:flip:{version}:{tier.lower()}",
                }
                for tier in ("T1", "T2", "T3")
            ],
            [
                {
                    "text": f"{amount} GRAM",
                    "callback_data": f"control:flip:{version}:profit={amount}",
                }
                for amount in PROFIT_PRESETS
            ],
            [
                {"text": f"ROI {pct}%", "callback_data": f"control:flip:{version}:roi={pct}"}
                for pct in ROI_PRESETS
            ],
            [
                {
                    "text": "Пауза сканера" if settings["enabled"] else "Запустить PAPER",
                    "callback_data": f"control:flip:{version}:enabled",
                },
                {
                    "text": "Снять аварийную паузу" if action == "resume" else "Аварийная пауза",
                    "callback_data": f"control:flip:{version}:{action}",
                },
            ],
        ]
        return "\n".join(lines), rows

    async def cycle(self, enabled):
        version, options = self.settings()
        self._health("SCANNING")

        def keep_scanning():
            current, config = self.settings()
            return current == version and config["enabled"] and not self.purchase.stopped

        cancellation = Event()
        self.dispatch_cancellation = cancellation
        publisher = self.publisher(lambda: not cancellation.is_set()) if self.publisher else None
        policy = make_policy(
            Decimal(options["profit"]),
            Decimal(options["roi"]) / 100,
            enable_t3="T3" in options["tiers"],
        )
        try:
            with InstanceLock(self.folder / "v15-scanner.lock"):
                result = await run(
                    self.folder,
                    markets=enabled,
                    collection=None,
                    tonnel_pages=2,
                    portals_pages=4,
                    policy=policy,
                    notify=publisher.send if publisher else None,
                    keep_scanning=keep_scanning,
                    filters=lambda quote: matches(options, quote),
                    enabled_tiers=options["tiers"],
                    watchlist_enabled=options["watchlist"],
                )
        except InstanceBusy:
            self._health("SCANNER_BUSY")
        except (OSError, ValueError, sqlite3.OperationalError) as exc:
            self._health("SCAN_FAILED", reason=type(exc).__name__)
        else:
            checked_at = time.time()
            self.store.set_state("flipping_last_scan", {"at": checked_at, "markets": result})
            if not keep_scanning():
                self._health("PAUSED")
            elif any(
                row.get("status") == "READ_ONLY" and not row.get("reason")
                for row in result.values()
            ):
                self.store.set_state("flipping_last_success", checked_at)
                self._health("PAPER_ACTIVE")
            else:
                self._health("PAPER_WAITING_DATA")
        finally:
            cancellation.set()

    async def serve(self, interval):
        next_scan = 0.0
        try:
            while True:
                self.changed.clear()
                _, settings = self.settings()
                enabled = tuple(caps.market for caps in MARKETS if settings[caps.market])
                if not settings["enabled"] or self.purchase.stopped or not enabled:
                    self._health("PAUSED")
                elif time.monotonic() >= next_scan:
                    await self.cycle(enabled)
                    next_scan = time.monotonic() + max(30, interval())
                    continue
                try:
                    await asyncio.wait_for(self.changed.wait(), timeout=5)
                except TimeoutError:
                    continue
        finally:
            self._health("STOPPED")
