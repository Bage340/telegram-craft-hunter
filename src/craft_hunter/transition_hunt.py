"""Isolated bounded native transition experiment; no global coverage or trade readiness.

The default resale order is last resell-price-change, not sale/craft time. Leaving
its first page is only a lookup trigger. Craft time remains unknown. Each run
requires a new dedicated database; interrupted experiments are not resumed.
"""

import argparse
import asyncio
import hashlib
import json
import logging
import math
import os
import tempfile
import time
from collections import Counter
from dataclasses import dataclass, replace

from dotenv import dotenv_values
from telethon import errors, events, functions

from .config import Config
from .instance import InstanceLock
from .main import client_for
from .models import Gift, as_dict, inspect_gift
from .owner_policy import evaluate_contact_owner, observer_is_current, read_observer
from .public_scout import SCOUT_APP_ID, experiment_path
from .runtime import Monitor
from .storage import Store
from .transport import FLOOD_WAIT_ERRORS, BudgetExhausted, Reader
from .vault import restrict_directory

SOURCE = "native_resale_departure"


class _CapturedReader:
    """Keep the raw listing evidence from the same RPC used by Monitor.inspect."""

    def __init__(self, reader):
        self.reader = reader
        self.envelope = None

    async def call(self, request):
        result = await self.reader.call(request)
        if type(request) is functions.payments.GetUniqueStarGiftRequest:
            self.envelope = as_dict(result)
        return result


@dataclass
class _Entry:
    gift: Gift
    expires: float


@dataclass
class _Pending:
    gift: Gift
    detected_at: float


class TransitionHunt:
    def __init__(self, config, store, reader, gift_ids, *, source=SOURCE):
        if (
            not 1 <= len(gift_ids) <= 2
            or len(set(gift_ids)) != len(gift_ids)
            or any(type(i) is not int or not 0 < i < 2**63 for i in gift_ids)
        ):
            raise ValueError("One or two explicit collection IDs required")
        if source not in {SOURCE, "public_actor_profile_seed"}:
            raise ValueError("Explicit supported seed provenance required")
        self.source = source
        self.store, self.reader = store, reader
        self.capture = _CapturedReader(reader)
        self.monitor = Monitor(
            replace(config, notify=False, ranges=[], slugs=[], peers=[]), store, self.capture
        )
        self.pages: dict[int, dict[str, Gift]] = {i: {} for i in gift_ids}
        self.source_at: dict[int, float] = {}
        self.departures: dict[str, _Entry] = {}
        self.watches: dict[str, _Entry] = {}
        self.pending: dict[str, _Pending] = {}
        self.checked: set[str] = set()
        self.finished: set[str] = set()
        self.last_read: dict[str, float] = {}
        self.counts: Counter = Counter()
        self.failures: Counter = Counter()
        self.owner_statuses: Counter = Counter()
        self._clock = time.monotonic
        self._wall = time.time

    def _finish(self, slug):
        self.departures.pop(slug, None)
        self.watches.pop(slug, None)
        self.pending.pop(slug, None)
        if slug in self.checked:
            self.finished.add(slug)

    def _failure(self, source, exc):
        # Exception messages may contain identifiers or server-provided private data.
        self.failures[f"{source}:{type(exc).__name__}"] += 1

    def _page(self, response, gift_id):
        rows = getattr(response, "gifts", None)
        if not isinstance(rows, list) or len(rows) > 20:
            raise ValueError("Invalid bounded resale page")
        result = {}
        for row in rows:
            raw = as_dict(row)
            if (
                not isinstance(raw, dict)
                or raw.get("_") != "StarGiftUnique"
                or type(raw.get("id")) is not int
                or raw["id"] <= 0
                or type(raw.get("gift_id")) is not int
                or raw["gift_id"] != gift_id
                or raw.get("crafted")
                or raw.get("burned")
            ):
                raise ValueError("Mismatched ordinary collection page")
            gift = inspect_gift({"gift": raw})
            if gift.slug in result:
                raise ValueError("Duplicate resale page identity")
            result[gift.slug] = gift
        return result

    async def _refresh(self, gift_id, now, wall):
        if now - self.source_at.get(gift_id, -math.inf) < 60:
            return
        self.source_at[gift_id] = now
        self.counts["source_attempts"] += 1
        try:
            response = await self.reader.call(
                functions.payments.GetResaleStarGiftsRequest(
                    gift_id,
                    "",
                    20,
                    for_craft=True,
                    sort_by_price=False,
                    sort_by_num=False,
                )
            )
            page = self._page(response, gift_id)
        except (BudgetExhausted, *FLOOD_WAIT_ERRORS):
            raise
        except (errors.RPCError, OSError, TimeoutError) as exc:
            self._failure("source", exc)
            return
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            self._failure("source_page", exc)
            return
        finally:
            self.source_at[gift_id] = self._clock()
        now, wall = self._clock(), self._wall()
        old = self.pages[gift_id]
        for slug in old.keys() - page.keys():
            if slug not in self.finished and slug not in self.watches:
                if slug not in self.departures and len(self.departures) >= 40:
                    self.departures.pop(next(iter(self.departures)))
                    self.counts["departure_queue_evictions"] += 1
                self.departures.setdefault(slug, _Entry(old[slug], now + 900))
                self.counts["page_departures"] += 1
        for slug, gift in page.items():
            if slug in self.watches or slug in self.departures:
                self._finish(slug)
                self.counts["page_reappearances"] += 1
            self.monitor.engine.observe(gift, self.source, wall)
        self.pages[gift_id] = page
        self.counts["source_pages"] += 1
        self.counts["source_rows"] += len(page)

    async def _confirm(self, entry, gift, wall):
        slug = entry.gift.slug
        pending = self.pending.get(slug)
        if (
            pending is None
            or pending.gift.id != gift.id
            or pending.gift.fingerprint != gift.fingerprint
        ):
            self.pending[slug] = _Pending(gift, wall)
            self.watches[slug] = entry
            self.counts["crafted_candidates"] += 1
            return
        previous = self.store.last(slug)
        before = json.loads(previous["payload"]) if previous else None
        if (
            before
            and before["id"] == gift.id
            and before["gift_id"] == gift.gift_id
            and not before["crafted"]
            and not before["burned"]
        ):
            # Engine's transition key includes this exact previous observation time.
            identity = (
                f"{gift.id}:confirmed_transition:{gift.fingerprint}:{previous['observed_at']}"
            )
            event_key = hashlib.sha256(identity.encode()).hexdigest()
            proof = {
                "ordinary_before": {"observed_at": previous["observed_at"], "gift": before},
                "first_crafted": {
                    "observed_at": pending.detected_at,
                    "gift": pending.gift.to_dict(),
                },
                "second_crafted": {"observed_at": wall, "gift": gift.to_dict()},
                "craft_time": None,
            }
            with self.store.db:
                self.store.db.execute(
                    "INSERT OR IGNORE INTO state VALUES(?,?)",
                    ("transition_evidence:" + event_key, json.dumps(proof)),
                )
        event = self.monitor.engine.observe(gift, self.source, pending.detected_at)
        self._finish(slug)
        if not event:
            return
        self.store.delivery(event["event_key"], "disabled")
        with self.store.db:
            self.store.db.execute(
                "UPDATE events SET verified_at=? WHERE event_key=?", (wall, event["event_key"])
            )
        if event["kind"] != "confirmed_transition":
            return
        self.counts["verified_transitions"] += 1
        # A wide interval is verified state change, but is not a fresh contact target.
        if not 0 <= wall - event["window_start"] <= 120:
            self.counts["verified_stale_intervals"] += 1
            return
        self.counts["verified_fresh_intervals"] += 1
        try:
            decision = await evaluate_contact_owner(self.reader, gift.owner, raise_transient=True)
        except (BudgetExhausted, *FLOOD_WAIT_ERRORS):
            raise
        except (errors.RPCError, OSError, TimeoutError, ValueError) as exc:
            self._failure("contact", exc)
            return
        self.owner_statuses[decision["status"]] += 1
        self.store.set_state("transition_owner_status:" + event["event_key"], decision["status"])

    async def _inspect(self, slug, entry, now, wall):
        if now >= entry.expires:
            self._finish(slug)
            self.counts["expired_candidates"] += 1
            return
        if now - self.last_read.get(slug, -math.inf) < 30:
            return
        if slug not in self.checked and len(self.checked) >= 60:
            self.departures.pop(slug, None)
            return
        self.last_read[slug] = now
        self.checked.add(slug)
        self.counts["gift_lookup_attempts"] += 1
        if slug in self.departures:
            self.counts["departure_checks"] += 1
        else:
            self.counts["watch_checks"] += 1
        try:
            gift = await self.monitor.inspect(slug)
            raw = self.capture.envelope["gift"]
            if (
                type(raw.get("id")) is not int
                or raw["id"] <= 0
                or type(raw.get("gift_id")) is not int
                or gift.gift_id != entry.gift.gift_id
            ):
                raise ValueError("Lookup returned invalid collection identity")
        except (BudgetExhausted, *FLOOD_WAIT_ERRORS):
            raise
        except (errors.RPCError, OSError, TimeoutError) as exc:
            self._failure("lookup", exc)
            return
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            self._failure("lookup_payload", exc)
            self._finish(slug)
            return
        finally:
            self.last_read[slug] = self._clock()
        wall = self._wall()
        gift = replace(gift, slug=slug)
        self.departures.pop(slug, None)
        if gift.id != entry.gift.id or gift.burned:
            self.monitor.engine.observe(gift, self.source, wall)
            self.counts["burned_inputs" if gift.burned else "changed_instances"] += 1
            self._finish(slug)
        elif raw.get("resell_amount"):
            if not gift.crafted:
                self.monitor.engine.observe(gift, self.source, wall)
            self.counts["still_or_again_listed"] += 1
            self._finish(slug)
        elif gift.crafted:
            await self._confirm(entry, gift, wall)
        elif "resell_amount" not in raw:
            # TL to_dict includes absent optional fields as None. A malformed envelope
            # without that field cannot establish an actual unlisted state.
            self._failure("lookup_payload", ValueError())
            self._finish(slug)
        else:
            self.monitor.engine.observe(gift, self.source, wall)
            if slug not in self.watches:
                self.counts["unlisted_admissions"] += 1
            self.watches[slug] = entry
            self.pending.pop(slug, None)

    def _prune(self, now):
        for slug, entry in list(self.watches.items()) + list(self.departures.items()):
            if now >= entry.expires:
                self._finish(slug)
                self.counts["expired_candidates"] += 1
        # Keep only the latest two pages plus bounded pending/watch entries. Events
        # retain their evidence; there is no growing source-slug lookup backlog.
        keep = set(self.watches) | set(self.departures)
        keep.update(slug for page in self.pages.values() for slug in page)
        placeholders = ",".join("?" for _ in keep) or "NULL"
        with self.store.db:
            self.store.db.execute(
                f"DELETE FROM snapshots WHERE slug NOT IN ({placeholders}) "
                "AND NOT EXISTS(SELECT 1 FROM events WHERE events.slug=snapshots.slug)",
                tuple(keep),
            )

    async def cycle(self, *, now=None, wall=None):
        self._clock = time.monotonic if now is None else lambda: now
        self._wall = time.time if wall is None else lambda: wall
        self._prune(self._clock())
        for gift_id in self.pages:
            await self._refresh(gift_id, self._clock(), self._wall())
        for slug, entry in list(self.watches.items()):
            await self._inspect(slug, entry, self._clock(), self._wall())
        checked = 0
        for slug, entry in list(self.departures.items()):
            if len(self.watches) >= 6 or checked >= 4:
                break
            if self._clock() - self.last_read.get(slug, -math.inf) >= 30:
                await self._inspect(slug, entry, self._clock(), self._wall())
                checked += 1
        self._prune(self._clock())
        self.counts["cycles"] += 1

    def summary(self):
        return {
            "scope": "isolated_native_resale_departure_experiment",
            "counts": dict(self.counts),
            "failures": dict(self.failures),
            "owner_statuses": dict(self.owner_statuses),
            "active_watches": len(self.watches),
            "pending_crafted": len(self.pending),
            "queued_departures": len(self.departures),
            "distinct_checked": len(self.checked),
            "notifications_sent": 0,
            "craft_time": None,
            "global_recall": None,
            "trade_readiness": False,
            "resume_supported": False,
        }


def _write_json(path, payload):
    # Unique exclusive temporary file and replace never follow an existing sidecar link.
    descriptor, temporary = tempfile.mkstemp(prefix=".hunt-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _fresh_path(config, database):
    path = experiment_path(config, database)
    if path.exists():
        raise ValueError("Use a new experiment database; existing observations are preserved")
    return path


async def run(
    config, *, gift_ids, seconds=1800, database="data/secure-discovery/native-departure.sqlite3"
):
    if type(seconds) is not int or not 30 <= seconds <= 1800 or not config.vault:
        raise ValueError("Existing protected session and30–1800 seconds required")
    # Validate every input before changing ACLs or constructing a client.
    if (
        not 1 <= len(gift_ids) <= 2
        or len(set(gift_ids)) != len(gift_ids)
        or any(type(i) is not int or not 0 < i < 2**63 for i in gift_ids)
    ):
        raise ValueError("One or two explicit collection IDs required")
    path = await asyncio.to_thread(_fresh_path, config, database)
    await asyncio.to_thread(restrict_directory, path.parent)
    with (
        InstanceLock(config.vault + ".lock"),
        InstanceLock(config.database + ".lock"),
        InstanceLock(str(path) + ".lock"),
    ):
        await asyncio.to_thread(path.touch, exist_ok=False)
        with Store(config.database) as gates, Store(path) as store:
            store.db.execute(f"PRAGMA application_id={SCOUT_APP_ID}")
            client = client_for(config)
            reader = Reader(
                client, gates, interval=max(2, config.interval), budget=240, max_attempts=1
            )
            hunt = TransitionHunt(config, store, reader, gift_ids)
            started = time.time()
            status = "running"

            async def receive(update):
                message = getattr(update, "message", None)
                action = getattr(message, "action", None)
                raw = as_dict(getattr(action, "gift", None))
                if (
                    getattr(action, "craft", False)
                    and isinstance(raw, dict)
                    and raw.get("slug") in hunt.watches
                    and hunt.counts["accessible_service_candidates"] < 60
                    and str(raw.get("id")) == hunt.watches[raw["slug"]].gift.id
                    and str(raw.get("gift_id")) == hunt.watches[raw["slug"]].gift.gift_id
                ):
                    hunt.monitor.stage_update(update)
                    hunt.counts["accessible_service_candidates"] += 1
                # Authenticated native updates are supplemental evidence only;
                # the same two-read transition path still owns verification.

            client.add_event_handler(receive, events.Raw())

            def snapshot():
                result = hunt.summary() | {
                    "status": status,
                    "started_at": started,
                    "heartbeat_at": time.time(),
                    "seconds_requested": seconds,
                    "explicit_rpc_count": reader.calls,
                }
                current_events = [e for e in store.events() if e["detected_at"] >= started]
                result["event_kinds"] = dict(Counter(e["kind"] for e in current_events))
                return result

            try:
                async with asyncio.timeout(seconds):
                    await asyncio.to_thread(
                        _write_json, path.with_suffix(".heartbeat.json"), snapshot()
                    )
                    await asyncio.wait_for(client.connect(), 20)
                    observer = await read_observer(reader, raise_transient=True)
                    if not observer_is_current(observer, now=time.time()):
                        raise ValueError("Verified current user required")
                    while True:
                        await hunt.cycle()
                        await asyncio.to_thread(
                            _write_json, path.with_suffix(".heartbeat.json"), snapshot()
                        )
                        await asyncio.sleep(2)
            except BudgetExhausted as exc:
                status = "budget_exhausted"
                hunt._failure("shared_gate", exc)
            except FLOOD_WAIT_ERRORS as exc:
                status = "flood_wait"
                hunt._failure("shared_gate", exc)
            except TimeoutError:
                status = "deadline"
            except (errors.RPCError, OSError, ValueError) as exc:
                status = "unavailable"
                hunt._failure("startup", exc)
            finally:
                client.remove_event_handler(receive)
                await client.disconnect()
            result = snapshot() | {"ended_at": time.time()}
            result["database_check"] = store.db.execute("PRAGMA quick_check").fetchone()[0]
            await asyncio.to_thread(_write_json, path.with_suffix(".summary.json"), result)
            await asyncio.to_thread(_write_json, path.with_suffix(".heartbeat.json"), result)
            return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", default="data/secure-local/local.env")
    parser.add_argument("--gift-id", type=int, action="append", required=True)
    parser.add_argument("--seconds", type=int, default=1800)
    parser.add_argument("--database", default="data/secure-discovery/native-departure.sqlite3")
    args = parser.parse_args()
    logging.getLogger("telethon").setLevel(logging.CRITICAL)
    logging.getLogger("craft_hunter").setLevel(logging.CRITICAL)
    try:
        result = asyncio.run(
            run(
                Config.from_env(dotenv_values(args.env)),
                gift_ids=args.gift_id,
                seconds=args.seconds,
                database=args.database,
            )
        )
        print(json.dumps(result))
    except (ValueError, OSError, errors.RPCError) as exc:
        print(json.dumps({"status": "unavailable", "error_type": type(exc).__name__}))
        raise SystemExit(2) from None


if __name__ == "__main__":
    main()
