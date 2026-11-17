"""Local read-only health summary, without account identities or secret output."""

import json
import sqlite3
import time

from .paths import project_root


def main():
    path = project_root() / "data/secure-bot/bot.sqlite3"
    if not path.exists():
        print(json.dumps({"status": "not_configured"}))
        return
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    try:
        row = db.execute("SELECT value FROM state WHERE key='control_listener_health'").fetchone()
        health = json.loads(row[0]) if row else {}
        at = health.get("at")
        fresh = isinstance(at, (float, int)) and 0 <= time.time() - at <= 120
        print(
            json.dumps(
                {
                    "status": health.get("status", "unknown") if fresh else "stale_or_stopped",
                    "heartbeat_age_seconds": round(time.time() - at, 1) if at else None,
                    "craft_monitor": "separate_bounded_command",
                }
            )
        )
    finally:
        db.close()


if __name__ == "__main__":
    main()
