"""Local read-only health summary, without account identities or secret output."""

import json
import sqlite3
import time

from .paths import project_root

HEARTBEAT_TTL = 120
ACTIVE_SCAN_STATUSES = {"SCANNING", "SCANNER_STALLED", "DRAINING"}


def _age(now, at):
    return round(now - at, 1) if type(at) in {float, int} and 0 < at <= now else None


def flipping_summary(state, *, now):
    health = state("flipping_health", {})
    monitor = state("flipping_monitor", {})
    heartbeat = _age(now, monitor.get("heartbeat_at"))
    status = health.get("status", "unknown")
    if status != "STOPPED" and (heartbeat is None or heartbeat > HEARTBEAT_TTL):
        status = "stale_or_stopped"
    active = monitor.get("in_flight_since") if status in ACTIVE_SCAN_STATUSES else None
    return {
        "status": status,
        "reason": health.get("reason"),
        "heartbeat_age_seconds": heartbeat,
        "active_cycle_age_seconds": _age(now, active),
        "last_live_cycle_at": state("flipping_last_success", None),
        "retry_after_seconds": max(0, round(monitor.get("retry_at", 0) - now, 1)),
        "counters": monitor.get("counters", {}),
        "resources": monitor.get("resources", {}),
        "sources": monitor.get("sources", {}),
    }


def main():
    path = project_root() / "data/secure-bot/bot.sqlite3"
    if not path.exists():
        print(json.dumps({"status": "not_configured"}))
        return
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    try:

        def state(key, default):
            row = db.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
            return json.loads(row[0]) if row else default

        now = time.time()
        health = state("control_listener_health", {})
        at = health.get("at")
        fresh = isinstance(at, (float, int)) and 0 <= now - at <= HEARTBEAT_TTL
        print(
            json.dumps(
                {
                    "status": health.get("status", "unknown") if fresh else "stale_or_stopped",
                    "heartbeat_age_seconds": _age(now, at),
                    "craft_monitor": "separate_bounded_command",
                    "flipping": flipping_summary(state, now=now),
                }
            )
        )
    finally:
        db.close()


if __name__ == "__main__":
    main()
