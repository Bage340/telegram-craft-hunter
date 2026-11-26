"""Bounded PAPER collection driven by the existing owner-only control listener."""

import asyncio
import json
import sqlite3
import time
from datetime import UTC, datetime
from decimal import Decimal
from threading import Event

from .benchmarks import process_memory
from .flipping_options import DEFAULT_OPTIONS, PROFIT_PRESETS, ROI_PRESETS, matches, modify
from .flipping_scan import run
from .flipping_sources import MRKT, PORTALS, TONNEL
from .flipping_valuation import make_policy
from .instance import InstanceBusy, InstanceLock
from .market_history import DISPLAY_SALE_DAYS
from .vault import restrict_directory

MARKETS = (PORTALS, TONNEL, MRKT)
MONITOR_KEY = "flipping_monitor"
HEARTBEAT_SECONDS = 10
STALL_SECONDS = 180
READ_STATUSES = {"ok", "empty"}
RETRYABLE_ERRORS = {"network_error", "OSError", "OperationalError", "TimeoutError"}


def _transient(reason):
    return reason in RETRYABLE_ERRORS or reason.startswith("http_5")


def _read_summary(previous, report, at):
    status, reason = report.get("status", "UNKNOWN"), report.get("reason") or ""
    valuation = report.get("valuation", {})
    calls = [*report.get("calls", ()), *valuation.get("calls", ())]
    live = any(call.get("status") in READ_STATUSES for call in calls)
    replay = status == "HISTORY_ONLY" and bool(
        report.get("last_source_at")
        or (report.get("pages") and reason in {"", "page_budget", "cursor_did_not_advance"})
    )
    info = {**previous, "status": status, "reason": reason, "checked_at": at}
    if live:
        info["last_live_read_at"] = at
    if replay:
        info["last_history_read_at"] = at
    if posts := report.get("public_posts"):
        info["public_feed_status"] = posts.get("status")
    return info, live


def _utc_stamp(at):
    return datetime.fromtimestamp(at, UTC).strftime("%d.%m %H:%M UTC")


def _portals_summary(last):
    lines = [
        f"Коллекции {last['checked_collections']}/{last['available_collections']}"
        f" · лоты {last['tracked_listings']}"
        f" · свежие при скане {last['fresh_listings']}"
    ]
    if corpus := last.get("sales_corpus"):
        lines.extend(_corpus_sales_lines(corpus))
    valuation = last.get("valuation", {})
    funnel = valuation.get("funnel", {})
    lines.append(f"Оценено {valuation.get('assessed', 0)} · допуск к PAPER")
    for key, category, label in (
        ("bid", "INSTANT BID", "Заявки"),
        ("resale", "MARKET FLIP", "Перепродажа"),
    ):
        strategy = valuation.get(key, {})
        lines.append(
            f"{category} · {label} {strategy.get('paper_candidates', 0)}"
            f" · положительных оценок {strategy.get('positive', 0)}"
        )
        if route := funnel.get(category):
            total = route["total"]
            delivery = total["stages"]["delivery"]
            lines.append(
                f"доставлено {delivery['passed']} · ошибки {delivery['rejected']}"
                f" · без отправки {delivery['not_attempted']}"
            )
            if reasons := total["reasons"]:
                reason = max(reasons, key=reasons.get)
                lines.append(f"Основной отсев {reason} {reasons[reason]}")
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
    if rejects and not funnel:
        lines.append("Отсев: " + " · ".join(f"{reason} {n}" for reason, n in rejects))
    return lines


def _corpus_sales_lines(corpus):
    observed = corpus.get("observed_windows", {})
    coverage = corpus.get("covered_collections", {})
    for days in DISPLAY_SALE_DAYS:
        period = str(days)
        sample = observed.get(period, {})
        count = sample.get("sales")
        if count is None and days == 30:
            count = corpus.get("verified_sales_30d")
        price, currency = sample.get("average_price"), sample.get("currency")
        average = f"{Decimal(price):.6g} {currency}" if price is not None and currency else "н/д"
        count = "н/д" if count is None else count
        full_coverage = coverage.get(period, "н/д")
        yield f"Продажи за {days} дн. {count} · ср. {average} · полный охват {full_coverage}"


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

    def _checkpoint(self, *, counter=None, **fields):
        state = self.store.get_state(MONITOR_KEY, {})
        if counter:
            counters = state.setdefault("counters", {})
            counters[counter] = counters.get(counter, 0) + 1
        self.store.set_state(MONITOR_KEY, {**state, **fields, "heartbeat_at": time.time()})

    def _pulse(self):
        state = self.store.get_state(MONITOR_KEY, {})
        if not 0 <= time.time() - state.get("heartbeat_at", 0) < HEARTBEAT_SECONDS:
            self._checkpoint()

    def _finish(self, outcome, started, cpu_start, *, retry=False, **fields):
        monitor = self.store.get_state(MONITOR_KEY, {})
        failures = monitor.get("consecutive_failures", 0) + 1 if retry else 0
        delay = min(300, 30 * 2 ** min(4, failures - 1)) if failures else 0
        resources = {
            "wall_seconds": round(time.monotonic() - started, 3),
            "cpu_seconds": round(time.process_time() - cpu_start, 3),
        }
        try:
            resources.update(process_memory())
        except OSError as exc:
            resources["memory_error"] = type(exc).__name__
        self._checkpoint(
            counter=outcome,
            in_flight_since=None,
            retry_at=time.time() + delay if delay else 0,
            consecutive_failures=failures,
            resources=resources,
            **fields,
        )

    async def _observe(self, scan, cancellation, last_progress):
        stalled = False
        try:
            while not scan.done():
                await asyncio.wait((scan,), timeout=HEARTBEAT_SECONDS)
                if not scan.done():
                    if (
                        not cancellation.is_set()
                        and time.monotonic() - last_progress() >= STALL_SECONDS
                    ):
                        stalled = True
                        cancellation.set()
                    if cancellation.is_set():
                        self._health("SCANNER_STALLED" if stalled else "DRAINING")
                self._pulse()
            return scan.result(), stalled
        finally:
            # Retain the instance lock and databases until in-flight reads release them.
            if not scan.done():
                cancellation.set()
                try:
                    self._health("DRAINING")
                finally:
                    while not scan.done():
                        try:
                            await asyncio.wait((scan,))
                        except asyncio.CancelledError:
                            continue
                    if not scan.cancelled():
                        scan.exception()

    def panel(self):
        version, settings = self.settings()
        health = self.store.get_state("flipping_health", {})
        monitor = self.store.get_state(MONITOR_KEY, {})
        report = self.store.get_state("flipping_last_scan", {})
        markets = report.get("markets", {})
        sources = monitor.get("sources", {})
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
        window = self.store.get_state("control_listener_window", {})
        expires = window.get("expires_at", 0)
        if isinstance(expires, (int, float)) and expires > time.time():
            remaining = int((expires - time.time()) // 60)
            lines.append(f"Лимит запуска · осталось {remaining // 60} ч {remaining % 60:02d} мин")
        recovery = self.store.get_state("flipping_supervisor", {})
        if recovery.get("restarts"):
            lines.append(f"Восстановлений сканера · {recovery['restarts']}")
        if recovery.get("status") == "retry_limit":
            lines.append("Лимит восстановлений исчерпан · нужен перезапуск слушателя")
        latest_success = self.store.get_state("flipping_last_success", 0)
        if latest_success:
            lines.append(f"Последний цикл с чтением {_utc_stamp(latest_success)}")
        counters = monitor.get("counters", {})
        if counters:
            lines.append(
                f"Циклы с чтением {counters.get('completed', 0)} · без чтения "
                f"{counters.get('no_live_reads', 0)} · ошибки {counters.get('failed', 0)}"
                f" · пропуски {counters.get('busy', 0) + counters.get('backoff_skips', 0)}"
            )
        if (retry_at := monitor.get("retry_at", 0)) > time.time():
            lines.append(f"Следующая попытка после {_utc_stamp(retry_at)}")
        if health.get("reason"):
            lines.append(f"Ошибка цикла · {health['reason']}")
        portals = markets.get("portals", {})
        valuation = portals.get("valuation", {})
        lines.extend(_watchlist_summary(settings["watchlist"], valuation.get("watchlist", {})))
        lines.append("Фильтры: /flip_collections и /flip_rarity · через |, сброс *")
        for at, market, currency, amount, demo in self.purchase.recent():
            stamp = datetime.fromtimestamp(at, UTC).strftime("%d.%m %H:%M UTC")
            mode = "DEMO" if demo else "PAPER"
            lines.append(f"{stamp} · {mode} {market} {amount} {currency}")
        market_buttons = []
        for caps in MARKETS:
            market = caps.market
            last = markets.get(market, {})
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
            source = sources.get(market, {})
            if stamp := source.get("last_live_read_at"):
                lines.append(f"Последнее чтение рынка {_utc_stamp(stamp)}")
            if stamp := source.get("last_history_read_at"):
                lines.append(f"Последнее чтение истории {_utc_stamp(stamp)}")
            if market == "portals" and "available_collections" in last:
                lines.extend(_portals_summary(last))
            if posts := last.get("public_posts"):
                count = posts.get("sample", 0)
                if posts["status"] in {"ANNOUNCEMENTS_ONLY", "REPORTED_SALES_ONLY"}:
                    label = "объявления" if market == "tonnel" else "публикации продаж"
                    row = f"{market.upper()} · {label} {count} · текущих котировок 0"
                    if count and (contexts := posts.get("source_context_links")):
                        row += f" · ссылок к публикациям {contexts}"
                    lines.append(row)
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
        return "\n".join(lines), self._buttons(version, settings, market_buttons)

    def _buttons(self, version, settings, market_buttons):
        action = "resume" if self.purchase.stopped else "stop"
        return [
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

    async def cycle(self, enabled):
        started, cpu_start = time.monotonic(), time.process_time()
        try:
            with InstanceLock(self.folder / "v15-scanner.lock"):
                await self._cycle_locked(enabled)
        except InstanceBusy:
            self._checkpoint(counter="busy")
            if not self.store.get_state(MONITOR_KEY, {}).get("in_flight_since"):
                self._health("SCANNER_BUSY")
        except OSError as exc:
            self._finish("failed", started, cpu_start, retry=True)
            self._health("SCAN_FAILED", reason=type(exc).__name__)

    async def _cycle_locked(self, enabled):
        version, options = self.settings()
        started, cpu_start = time.monotonic(), time.process_time()
        progress = started
        cancellation = Event()

        def keep_scanning():
            nonlocal progress
            progress = time.monotonic()
            current, config = self.settings()
            return (
                not cancellation.is_set()
                and current == version
                and config["enabled"]
                and not self.purchase.stopped
            )

        self.dispatch_cancellation = cancellation
        publisher = self.publisher(lambda: not cancellation.is_set()) if self.publisher else None
        policy = make_policy(
            Decimal(options["profit"]),
            Decimal(options["roi"]) / 100,
            enable_t3="T3" in options["tiers"],
        )
        monitor = self.store.get_state(MONITOR_KEY, {})
        if monitor.get("in_flight_since"):
            self._checkpoint(counter="restart_interruptions")
        self._health("SCANNING")
        self._checkpoint(counter="started", in_flight_since=time.time())
        try:
            scan = asyncio.create_task(
                run(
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
            )
            result, stalled = await self._observe(scan, cancellation, lambda: progress)
        except asyncio.CancelledError:
            self._finish("interrupted", started, cpu_start)
            self._health("STOPPED")
            raise
        except (OSError, ValueError, sqlite3.OperationalError) as exc:
            reason = type(exc).__name__
            self._finish(
                "failed",
                started,
                cpu_start,
                retry=isinstance(exc, (OSError, sqlite3.OperationalError)),
            )
            self._health("SCAN_FAILED", reason=reason)
        else:
            checked_at = time.time()
            self.store.set_state("flipping_last_scan", {"at": checked_at, "markets": result})
            sources = dict(monitor.get("sources", {}))
            live = False
            for market, report in result.items():
                sources[market], read = _read_summary(sources.get(market, {}), report, checked_at)
                live |= read
            if live:
                self.store.set_state("flipping_last_success", checked_at)
            if stalled:
                outcome, status, retry = "failed", "SCANNER_STALLED", True
            elif not keep_scanning():
                outcome, status, retry = "interrupted", "PAUSED", False
            elif live:
                outcome, status, retry = "completed", "PAPER_ACTIVE", False
            else:
                outcome, status = "no_live_reads", "PAPER_WAITING_DATA"
                retry = any(_transient(row.get("reason") or "") for row in result.values())
            self._finish(outcome, started, cpu_start, retry=retry, sources=sources)
            self._health(status)
        finally:
            cancellation.set()

    async def serve(self, interval):
        last_cycle = float("-inf")
        backoff_seen = 0
        try:
            while True:
                self.changed.clear()
                self._pulse()
                _, settings = self.settings()
                enabled = tuple(caps.market for caps in MARKETS if settings[caps.market])
                if not settings["enabled"] or self.purchase.stopped or not enabled:
                    self._health("PAUSED")
                elif time.monotonic() - last_cycle >= max(30, interval()):
                    retry_at = self.store.get_state(MONITOR_KEY, {}).get("retry_at", 0)
                    if retry_at <= time.time():
                        await self.cycle(enabled)
                        last_cycle = time.monotonic()
                        continue
                    if retry_at != backoff_seen:
                        self._checkpoint(counter="backoff_skips")
                        backoff_seen = retry_at
                try:
                    await asyncio.wait_for(self.changed.wait(), timeout=5)
                except TimeoutError:
                    continue
        finally:
            self._checkpoint()
            self._health("STOPPED")
