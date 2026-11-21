"""Bounded activity-driven polling; public posts are seeds, never craft proof."""

import argparse
import asyncio
import json
import logging
import time
from collections import Counter
from datetime import datetime
from types import SimpleNamespace

from dotenv import dotenv_values
from public_profile_hunt import SOURCES, _select, _source, _watch
from telethon import errors, functions, types

from craft_hunter.config import Config
from craft_hunter.instance import InstanceLock
from craft_hunter.main import client_for
from craft_hunter.profile_hunt import ProfileHunt, native_craft_input
from craft_hunter.public_scout import SCOUT_APP_ID
from craft_hunter.storage import Store
from craft_hunter.transition_hunt import _fresh_path, _write_json
from craft_hunter.transport import FLOOD_WAIT_ERRORS, BudgetExhausted, Reader
from craft_hunter.vault import restrict_directory


class FreshActivityReader:
    """Only filter source history; native gift responses remain untouched."""

    def __init__(self, reader, *, now=time.time):
        self.reader, self.now = reader, now
        self.seen = set()
        self.counts = Counter()

    async def call(self, request):
        response = await self.reader.call(request)
        if type(request) is not functions.messages.GetHistoryRequest:
            return response
        rows = getattr(response, "messages", None)
        users = getattr(response, "users", None)
        if not isinstance(rows, list) or len(rows) > 50 or not isinstance(users, list):
            raise ValueError("Bounded public history response required")
        recent, now = [], self.now()
        for message in rows:
            self.counts["source_rows"] += 1
            if (
                type(message) is not types.Message
                or type(message.id) is not int
                or not 0 < message.id < 2**31
                or type(message.peer_id) is not types.PeerChannel
                or message.peer_id.channel_id != request.peer.channel_id
                or not isinstance(message.date, datetime)
                or message.date.tzinfo is None
                or message.date.utcoffset() is None
            ):
                self.counts["malformed_or_wrong_peer"] += 1
                continue
            if not now - 120 <= message.date.timestamp() <= now + 5:
                self.counts["outside_activity_window"] += 1
                continue
            key = (message.peer_id.channel_id, message.id)
            if key in self.seen:
                self.counts["replayed_messages"] += 1
                continue
            if len(self.seen) >= 1024:
                raise ValueError("Public activity message cap exhausted")
            self.seen.add(key)
            recent.append(message)
        self.counts["new_recent_messages"] += len(recent)
        return SimpleNamespace(messages=recent, users=users)


async def _rolling(reader, store, path, result, snapshot, *, channel, seconds):
    source_reader = FreshActivityReader(reader)
    seen_authors, input_ids = set(), set()
    stop_at, source_completed = time.monotonic() + seconds, float("-inf")
    while time.monotonic() < stop_at:
        await asyncio.sleep(max(0, min(stop_at, source_completed + 60) - time.monotonic()))
        if time.monotonic() >= stop_at:
            break
        source = {"intent_query": None, "profiles_sampled": []}
        peers = await _source(source_reader, channel, source)
        source_completed = time.monotonic()
        result["source_rounds"] += 1
        peers = [p for p in peers if p.user_id not in seen_authors][: 24 - len(seen_authors)]
        seen_authors.update(p.user_id for p in peers)
        result["authors_considered"] = len(seen_authors)
        try:
            selected, baselines = await _select(reader, peers, source)
        finally:
            result["authors_sampled"] += len(source["profiles_sampled"])
            result["source_counts"] = dict(source_reader.counts)
            result["last_selection"] = source
        if selected:
            hunt = ProfileHunt(store, reader, [p for _, p in selected], source_channel=channel)
            for _, peer in selected:
                gifts, at, mono = baselines[peer.user_id]
                await hunt._process(peer.user_id, hunt._page(gifts, peer.user_id, at))
                hunt.last_read[peer.user_id] = mono
            input_ids.update(
                observed.gift.id
                for page in hunt.entries.values()
                for observed in page.values()
                if native_craft_input(observed.raw)
            )
            result["distinct_baseline_inputs"] = len(input_ids)
            result["cohorts_started"] += 1
            result["selected_inputs_total"] += source["selected_initial_inputs"]
            result["active_cohort"] = hunt.summary()
            _write_json(path.with_suffix(".heartbeat.json"), snapshot())
            keys = ("verified_transitions", "verified_fresh_intervals", "disappearances_unknown")

            def live_snapshot(current=hunt, counters=keys):
                return (
                    snapshot()
                    | {"active_cohort": current.summary()}
                    | {key: result[key] + current.counts[key] for key in counters}
                )

            try:
                await _watch(
                    hunt,
                    path,
                    live_snapshot,
                    {},
                    seconds=min(90, max(0, stop_at - time.monotonic())),
                )
            except TimeoutError:
                result["cohort_deadlines"] = result.get("cohort_deadlines", 0) + 1
            finally:
                result["active_cohort"] = hunt.summary()
                for key in keys:
                    result[key] += hunt.counts[key]
                for key, count in hunt.failures.items():
                    result["failures"][key] = result["failures"].get(key, 0) + count
        result["rounds"].append(
            {
                "actual_authors": source["eligible_actual_authors"],
                "new_authors": len(peers),
                "selected_profiles": source["selected_profiles"],
                "selected_inputs": source["selected_initial_inputs"],
                "profiles_sampled": source["profiles_sampled"],
            }
        )
        _write_json(path.with_suffix(".heartbeat.json"), snapshot())
        if len(seen_authors) >= 24:
            result["status"] = "author_cap"
            return
    result["status"] = "deadline"


async def run(config, *, channel, database, seconds=600):
    if not config.vault or type(seconds) is not int or not 120 <= seconds <= 900:
        raise ValueError("Protected session and120Р Р†Р вЂљРІР‚Сљ900 seconds required")
    if channel not in SOURCES:
        raise ValueError("Verified public source required")
    path = _fresh_path(config, database)
    restrict_directory(path.parent)
    result = {
        "status": "observing",
        "source_channel": channel,
        "source_mode": "rolling_recent_public_authors",
        "started_at": time.time(),
        "seconds_requested": seconds,
        "request_budget": 150,
        "source_rounds": 0,
        "authors_sampled": 0,
        "cohorts_started": 0,
        "selected_inputs_total": 0,
        "distinct_baseline_inputs": 0,
        "verified_transitions": 0,
        "verified_fresh_intervals": 0,
        "disappearances_unknown": 0,
        "failures": {},
        "rounds": [],
        "notifications_sent": 0,
        "financial_calls": 0,
        "joins": 0,
        "messages_sent": 0,
        "contact_checked": False,
        "listing_status": "UNKNOWN",
        "craft_time": None,
        "global_recall": None,
        "trade_readiness": False,
        "resume_supported": False,
    }
    with InstanceLock(config.vault + ".lock"), InstanceLock(config.database + ".lock"):
        path.touch(exist_ok=False)
        with Store(config.database) as gates, Store(path) as store:
            store.db.execute(f"pragma application_id={SCOUT_APP_ID}")
            client = client_for(config)
            reader = Reader(
                client, gates, interval=max(2, config.interval), budget=150, max_attempts=1
            )

            def snapshot():
                return result | {"heartbeat_at": time.time(), "explicit_rpc_count": reader.calls}

            try:
                async with asyncio.timeout(seconds + 30):
                    await client.connect()
                    await _rolling(
                        reader, store, path, result, snapshot, channel=channel, seconds=seconds
                    )
            except TimeoutError as exc:
                result.update(status="timed_out", error_type=type(exc).__name__)
            except (BudgetExhausted, *FLOOD_WAIT_ERRORS) as exc:
                result.update(status="gate_stopped", error_type=type(exc).__name__)
            except (
                errors.RPCError,
                OSError,
                ValueError,
                TypeError,
                KeyError,
                AttributeError,
            ) as exc:
                result.update(status="unavailable", error_type=type(exc).__name__)
            finally:
                await client.disconnect()
            result["ended_at"] = time.time()
            result["database_check"] = store.db.execute("pragma quick_check").fetchone()[0]
            final = snapshot()
            _write_json(path.with_suffix(".summary.json"), final)
            _write_json(path.with_suffix(".heartbeat.json"), final)
            return final


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", choices=SOURCES, default="PodarokDurovaChat")
    parser.add_argument("--database", required=True)
    parser.add_argument("--seconds", type=int, default=600)
    parser.add_argument("--env", default="data/secure-local/local.env")
    args = parser.parse_args()
    logging.getLogger("telethon").setLevel(logging.CRITICAL)
    logging.getLogger("craft_hunter").setLevel(logging.CRITICAL)
    try:
        result = asyncio.run(
            run(
                Config.from_env(dotenv_values(args.env)),
                channel=args.channel,
                database=args.database,
                seconds=args.seconds,
            )
        )
        print(json.dumps(result))
    except (ValueError, OSError, errors.RPCError) as exc:
        print(json.dumps({"status": "unavailable", "error_type": type(exc).__name__}))
        raise SystemExit(2) from None


if __name__ == "__main__":
    main()
