"""Bounded PAPER collection driven by the existing owner-only control listener."""

import asyncio
import json
import time

from .flipping_scan import run
from .flipping_sources import MRKT, PORTALS, TONNEL
from .instance import InstanceBusy, InstanceLock
from .vault import restrict_directory

DEFAULT = {"enabled": False, "portals": True, "tonnel": True, "mrkt": True}
MARKETS = (PORTALS, TONNEL, MRKT)


class FlippingWorker:
    def __init__(self, store, folder, purchase):
        self.store, self.folder, self.purchase = store, folder, purchase
        self.changed = asyncio.Event()
        restrict_directory(folder)
        store.db.execute("""
            CREATE TABLE IF NOT EXISTS flipping_settings(
                id INTEGER PRIMARY KEY, version INTEGER NOT NULL, payload TEXT NOT NULL)
        """)
        with store.db:
            store.db.execute(
                "INSERT OR IGNORE INTO flipping_settings VALUES(1,1,?)", (json.dumps(DEFAULT),)
            )

    def settings(self):
        row = self.store.db.execute(
            "SELECT version,payload FROM flipping_settings WHERE id=1"
        ).fetchone()
        return row[0], json.loads(row[1])

    def update(self, version, action):
        current, config = self.settings()
        if current != version or action not in DEFAULT.keys() | {"stop", "resume"}:
            return False
        if action == "stop":
            self.purchase.emergency_stop(True)
            self.changed.set()
        with self.store.db:
            if action in DEFAULT:
                config[action] = not config[action]
            changed = self.store.db.execute(
                "UPDATE flipping_settings SET version=version+1,payload=? WHERE id=1 AND version=?",
                (json.dumps(config), version),
            ).rowcount
        if not changed:
            return False
        if action == "resume":
            self.purchase.emergency_stop(False)
        self.changed.set()
        return True

    def _health(self, status, **extra):
        self.store.set_state("flipping_health", {"status": status, "at": time.time(), **extra})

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
                lines.append(
                    f"Коллекции {last['checked_collections']}/{last['available_collections']}"
                    f" · лоты {last['tracked_listings']} · свежие {last['fresh_listings']}"
                )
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
        self._health("SCANNING")
        try:
            with InstanceLock(self.folder / "v15-scanner.lock"):
                result = await run(
                    self.folder,
                    markets=enabled,
                    collection=None,
                    tonnel_pages=2,
                    portals_pages=4,
                    keep_scanning=lambda: (
                        self.settings()[1]["enabled"] and not self.purchase.stopped
                    ),
                )
        except InstanceBusy:
            self._health("SCANNER_BUSY")
        except (OSError, ValueError) as exc:
            self._health("SCAN_FAILED", reason=type(exc).__name__)
        else:
            self.store.set_state("flipping_last_scan", {"at": time.time(), "markets": result})
            self._health("PAPER_ACTIVE")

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
