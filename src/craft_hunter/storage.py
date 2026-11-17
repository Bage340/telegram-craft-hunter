import json
import sqlite3
import time
from pathlib import Path


class Store:
    def __init__(self, path: str | Path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            PRAGMA busy_timeout=5000;
            CREATE TABLE IF NOT EXISTS snapshots(
                slug TEXT PRIMARY KEY, observed_at REAL NOT NULL, payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS events(
                event_key TEXT PRIMARY KEY, slug TEXT NOT NULL, kind TEXT NOT NULL,
                detected_at REAL NOT NULL, verified_at REAL,
                owner_resolved_at REAL, notification_sent_at REAL,
                craft_time REAL, service_time REAL, window_start REAL, window_end REAL,
                source TEXT NOT NULL, payload TEXT NOT NULL,
                delivery TEXT NOT NULL DEFAULT 'disabled', error TEXT);
            CREATE TABLE IF NOT EXISTS requests(
                at REAL, method TEXT, status TEXT, seconds REAL, error TEXT);
            CREATE TABLE IF NOT EXISTS state(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS candidates(
                key TEXT PRIMARY KEY, slug TEXT NOT NULL, detected_at REAL NOT NULL,
                fingerprint TEXT NOT NULL, instance_id TEXT, service_time REAL,
                attempts INTEGER DEFAULT 0,
                status TEXT DEFAULT 'pending', error TEXT);
            CREATE TABLE IF NOT EXISTS event_links(
                action_key TEXT PRIMARY KEY, event_key TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS events_slug_kind ON events(slug,kind,detected_at);
            CREATE INDEX IF NOT EXISTS events_delivery ON events(delivery,detected_at);
        """)
        # Additive compatibility for databases created during earlier prototype experiments.
        for table, column, kind in (
            ("events", "service_time", "REAL"),
            ("candidates", "instance_id", "TEXT"),
        ):
            columns = {row[1] for row in self.db.execute(f"PRAGMA table_info({table})")}
            if column not in columns:
                self.db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
        self.db.commit()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.db.close()

    def last(self, slug):
        return self.db.execute("SELECT * FROM snapshots WHERE slug=?", (slug,)).fetchone()

    def save_observation(self, gift, observed_at, event, link=None):
        payload = json.dumps(gift.to_dict(), ensure_ascii=False)
        with self.db:
            self.db.execute(
                "INSERT INTO snapshots VALUES(?,?,?) ON CONFLICT(slug) DO UPDATE "
                "SET observed_at=excluded.observed_at,payload=excluded.payload",
                (gift.slug, observed_at, payload),
            )
            if event:
                fields = tuple(event)
                self.db.execute(
                    f"INSERT OR IGNORE INTO events({','.join(fields)}) "
                    f"VALUES({','.join('?' for _ in fields)})",
                    tuple(event.values()),
                )
            if link:
                self.db.execute("INSERT OR IGNORE INTO event_links VALUES(?,?)", link)

    def events(self):
        return [dict(r) for r in self.db.execute("SELECT * FROM events ORDER BY detected_at")]

    def has_event(self, key):
        return self.db.execute("SELECT 1 FROM events WHERE event_key=?", (key,)).fetchone()

    def unlinked_transition(self, gift):
        row = self.db.execute(
            "SELECT event_key,payload FROM events WHERE slug=? AND kind='confirmed_transition' "
            "AND NOT EXISTS(SELECT 1 FROM event_links "
            "WHERE event_links.event_key=events.event_key) "
            "ORDER BY detected_at DESC LIMIT 1",
            (gift.slug,),
        ).fetchone()
        if row:
            payload = json.loads(row["payload"])
            if payload["id"] == gift.id and payload["fingerprint"] == gift.fingerprint:
                return row["event_key"]
        return None

    def linked(self, action_key):
        return self.db.execute(
            "SELECT 1 FROM event_links WHERE action_key=?", (action_key,)
        ).fetchone()

    def pending_events(self):
        return [
            dict(r)
            for r in self.db.execute(
                "SELECT * FROM events WHERE delivery='pending' ORDER BY detected_at LIMIT 20"
            )
        ]

    def delivery(self, key, status, error=None, sent_at=None):
        with self.db:
            self.db.execute(
                "UPDATE events SET delivery=?,error=?,notification_sent_at=? WHERE event_key=?",
                (status, error, sent_at, key),
            )

    def claim_delivery(self, key):
        with self.db:
            result = self.db.execute(
                "UPDATE events SET delivery='preparing' WHERE event_key=? AND delivery='pending'",
                (key,),
            )
        return result.rowcount == 1

    def recover_deliveries(self):
        # Only the monitor holding the process lock can declare a previous sender interrupted.
        with self.db:
            self.db.execute("UPDATE events SET delivery='pending' WHERE delivery='preparing'")
            self.db.execute(
                "UPDATE events SET delivery='uncertain', error='interrupted_send' "
                "WHERE delivery='sending'"
            )

    def refresh_owner(self, key, gift, at):
        row = self.db.execute("SELECT payload FROM events WHERE event_key=?", (key,)).fetchone()
        original = json.loads(row[0])
        detected_owner = original.get("owner_at_detection", original["owner"])
        payload = gift.to_dict() | {
            "owner_at_detection": detected_owner,
            "owner_changed": detected_owner != gift.owner,
        }
        with self.db:
            self.db.execute(
                "UPDATE events SET payload=?,owner_resolved_at=? WHERE event_key=?",
                (json.dumps(payload, ensure_ascii=False), at, key),
            )

    def record_request(self, method, status, seconds, error=None):
        with self.db:
            self.db.execute(
                "INSERT INTO requests VALUES(?,?,?,?,?)",
                (time.time(), method, status, seconds, error),
            )

    def get_state(self, key, default=None):
        row = self.db.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def set_state(self, key, value):
        with self.db:
            self.db.execute(
                "INSERT INTO state VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, json.dumps(value)),
            )

    def add_candidate(self, key, gift, detected_at, service_time):
        with self.db:
            self.db.execute(
                "INSERT OR IGNORE INTO candidates"
                "(key,slug,detected_at,fingerprint,instance_id,service_time) VALUES(?,?,?,?,?,?)",
                (key, gift.slug, detected_at, gift.fingerprint, gift.id, service_time),
            )

    def candidates(self):
        return [
            dict(r)
            for r in self.db.execute(
                "SELECT * FROM candidates WHERE status='pending' ORDER BY detected_at LIMIT 20"
            )
        ]

    def candidate_result(self, key, status, error=None):
        with self.db:
            self.db.execute(
                "UPDATE candidates SET status=?,attempts=attempts+1,error=? WHERE key=?",
                (status, error, key),
            )
