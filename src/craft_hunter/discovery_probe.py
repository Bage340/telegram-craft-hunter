"""Bounded server-filtered discovery and event-seeded transition experiment.

Listings are only a source of candidates. First-seen crafted state is historical;
this does not supply an independent global craft stream or an unlisted guarantee.
"""

import argparse
import asyncio
import json
import logging
import time
from dataclasses import replace
from pathlib import Path

from dotenv import dotenv_values
from telethon import events, functions, types

from .config import Config
from .engine import Engine
from .instance import InstanceLock
from .main import client_for
from .models import as_dict, inspect_gift
from .runtime import Monitor
from .storage import Store
from .transport import BudgetExhausted, Reader
from .vault import restrict_directory


def model_ids(attributes):
    result = []
    for value in attributes:
        attr = as_dict(value)
        document = attr.get("document") or {}
        identity = document.get("id") if isinstance(document, dict) else None
        if (
            attr.get("_") == "StarGiftAttributeModel"
            and attr.get("crafted") is True
            and type(identity) is int
            and identity > 0
            and identity not in result
        ):
            result.append(identity)
    return result


def select_inputs(rows, *, gift_id, limit):
    result, seen = [], set()
    for row in rows:
        gift = as_dict(row)
        if (
            gift.get("_") == "StarGiftUnique"
            and gift.get("gift_id") == gift_id
            and not gift.get("crafted")
            and not gift.get("burned")
            and gift.get("slug") not in seen
        ):
            inspect_gift({"gift": gift})  # Validate identity/slug; never guess a number.
            seen.add(gift["slug"])
            result.append(gift)
            if len(result) >= limit:
                break
    return result


async def discover(reader, store, gift_id, *, limit=5, max_models=2, now=None):
    if type(gift_id) is not int or gift_id <= 0 or not 1 <= limit <= 10 or not 1 <= max_models <= 3:
        raise ValueError("Explicit collection and bounded sample required")
    at = time.time() if now is None else now
    response = await reader.call(functions.payments.GetStarGiftUpgradeAttributesRequest(gift_id))
    models = model_ids(response.attributes)
    store.set_state(f"discovery:model_ids:{gift_id}", models)
    cursor = store.get_state(f"discovery:model_cursor:{gift_id}", 0)
    selected = (models[cursor:] + models[:cursor])[:max_models]
    engine = Engine(store)
    crafted, rejected = [], 0
    for model in selected:
        page = await reader.call(
            functions.payments.GetResaleStarGiftsRequest(
                gift_id,
                "",
                limit,
                for_craft=False,
                sort_by_price=False,
                sort_by_num=False,
                attributes_hash=0,
                attributes=[types.StarGiftAttributeIdModel(model)],
            )
        )
        for row in page.gifts[:limit]:
            raw = as_dict(row)
            if (
                raw.get("gift_id") != gift_id
                or not raw.get("crafted")
                or raw.get("burned")
                or model not in model_ids(raw.get("attributes") or [])
            ):
                rejected += 1
                continue
            gift = inspect_gift({"gift": raw})
            engine.observe(gift, "server_craft_model_resale", at)
            if gift.slug not in crafted:
                crafted.append(gift.slug)
    store.set_state(
        f"discovery:model_cursor:{gift_id}", (cursor + len(selected)) % max(1, len(models))
    )
    inputs_page = await reader.call(
        functions.payments.GetResaleStarGiftsRequest(gift_id, "", limit, for_craft=True)
    )
    inputs = select_inputs(inputs_page.gifts[:limit], gift_id=gift_id, limit=limit)
    for raw in inputs:
        engine.observe(inspect_gift({"gift": raw}), "event_seeded_input", at)
    return {
        "gift_id": gift_id,
        "crafted_model_count": len(models),
        "queried_models": len(selected),
        "crafted_slugs": crafted,
        "input_slugs": [g["slug"] for g in inputs],
        "rejected_rows": rejected,
        "craft_time": None,
        "global_recall": None,
        "scope": "native_resale_candidates_only",
    }


async def run(config, *, gift_id, seconds, output):
    if not 30 <= seconds <= 1200 or not config.vault:
        raise ValueError("Protected existing session and30–1200 second experiment required")
    folder = Path(output)
    if await asyncio.to_thread(folder.exists):
        raise ValueError("Use a new experiment directory to preserve earlier observations")
    restrict_directory(folder)
    with InstanceLock(config.vault + ".lock"), InstanceLock(config.database + ".lock"):
        with Store(config.database) as gates, Store(folder / "discovery.sqlite3") as store:
            client = client_for(config)
            reader = Reader(client, gates, interval=max(2, config.interval), budget=180)
            bounded = replace(config, notify=False, ranges=[], slugs=[], peers=[])
            monitor = Monitor(bounded, store, reader)

            async def receive(update):
                monitor.stage_update(update)

            client.add_event_handler(receive, events.Raw())
            started = time.time()
            errors = []
            try:
                await asyncio.wait_for(client.connect(), 20)
                if not await client.is_user_authorized():
                    raise ValueError("Existing session is not authorized")
                batch = await discover(reader, store, gift_id)
                # Re-read candidate input identities before they become a baseline.
                cohort = []
                for slug in batch["input_slugs"]:
                    gift = await monitor.inspect(slug)
                    monitor.engine.observe(gift, "input_baseline_verified", time.time())
                    if not gift.crafted and not gift.burned:
                        cohort.append(slug)
                deadline = time.monotonic() + seconds
                cycles = 0
                while time.monotonic() < deadline:
                    turn = time.monotonic()
                    for candidate in store.candidates()[:2]:
                        await monitor.verify_candidate(candidate)
                    for slug in cohort:
                        gift = await monitor.inspect(slug)
                        monitor.engine.observe(gift, "event_seeded_cohort_poll", time.time())
                    cycles += 1
                    await asyncio.sleep(
                        max(0, min(deadline - time.monotonic(), 30 - (time.monotonic() - turn)))
                    )
            except BudgetExhausted:
                errors.append("budget_exhausted")
            except Exception as exc:
                errors.append(type(exc).__name__)
            finally:
                client.remove_event_handler(receive)
                await client.disconnect()
            all_events = store.events()
            summary = {
                "started_at": started,
                "ended_at": time.time(),
                "seconds_requested": seconds,
                "seed": batch if "batch" in locals() else None,
                "input_cohort_size": len(cohort) if "cohort" in locals() else 0,
                "poll_cycles": cycles if "cycles" in locals() else 0,
                "explicit_rpc_count": reader.calls,
                "errors": errors,
                "event_kinds": {
                    k: sum(e["kind"] == k for e in all_events)
                    for k in sorted({e["kind"] for e in all_events})
                },
                "recent_verified_service_events": sum(
                    e["kind"] == "confirmed_service_event"
                    and isinstance(e.get("service_time"), (int, float))
                    and started <= e["service_time"] <= e["verified_at"]
                    and e["verified_at"] - e["service_time"] <= 120
                    for e in all_events
                ),
                "independent_ground_truth_available": False,
                "global_recall": None,
                "craft_time": None,
                "notifications_sent": 0,
                "database_check": store.db.execute("PRAGMA quick_check").fetchone()[0],
            }
            (folder / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
            return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", default="data/secure-local/local.env")
    parser.add_argument("--gift-id", type=int, required=True)
    parser.add_argument("--seconds", type=int, default=600)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    logging.getLogger("telethon").setLevel(logging.CRITICAL)
    try:
        summary = asyncio.run(
            run(
                Config.from_env(dotenv_values(args.env)),
                gift_id=args.gift_id,
                seconds=args.seconds,
                output=args.output,
            )
        )
        print(json.dumps(summary))
    except (ValueError, OSError):
        print(json.dumps({"status": "unavailable", "detail": "see_local_experiment_configuration"}))
        raise SystemExit(2) from None


if __name__ == "__main__":
    main()
