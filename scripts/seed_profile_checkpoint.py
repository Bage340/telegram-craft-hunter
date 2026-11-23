"""Bounded official public-history seed for a later continuous profile watch."""

import argparse
import asyncio
import json
import logging
import time
from types import SimpleNamespace

from dotenv import dotenv_values
from public_profile_hunt import SOURCES, _select, _source
from telethon import errors

from craft_hunter.config import Config
from craft_hunter.instance import InstanceLock
from craft_hunter.main import client_for
from craft_hunter.owner_policy import observer_is_current, read_observer
from craft_hunter.profile_continuity import ClockChanged, ClockGuard, save
from craft_hunter.profile_hunt import ProfileHunt
from craft_hunter.public_scout import SCOUT_APP_ID
from craft_hunter.storage import Store
from craft_hunter.transition_hunt import _fresh_path, _write_json
from craft_hunter.transport import FLOOD_WAIT_ERRORS, BudgetExhausted, Reader
from craft_hunter.vault import restrict_directory


async def run(config, *, channel, database):
    if not config.vault or channel not in SOURCES:
        raise ValueError("Protected session and verified public source required")
    path = _fresh_path(config, database)
    restrict_directory(path.parent)
    result = dict(
        started_at=time.time(),
        source_channel=channel,
        source_mode="bounded_native_public_history_seed",
        intent_query=None,
        profiles_sampled=[],
        notifications_sent=0,
        financial_calls=0,
        messages_sent=0,
        craft_time=None,
        global_recall=None,
        trade_readiness=False,
    )
    with InstanceLock(config.vault + ".lock"), InstanceLock(config.database + ".lock"):
        path.touch(exist_ok=False)
        with Store(config.database) as gates, Store(path) as store:
            store.db.execute(f"pragma application_id={SCOUT_APP_ID}")
            client = client_for(config, catch_up=False)
            reader = Reader(
                client, gates, interval=max(2, config.interval), budget=40, max_attempts=1
            )
            guard = ClockGuard()

            async def call(request):
                return await guard.call(reader, request)

            scoped = SimpleNamespace(call=call)
            try:
                async with asyncio.timeout(90):
                    await client.connect()
                    observer = await read_observer(scoped, raise_transient=True)
                    if not observer_is_current(observer, now=time.time()):
                        raise ValueError("Current observer required")
                    peers = await _source(scoped, channel, result)
                    selected, baselines = await _select(scoped, peers, result)
                    result["status"] = "no_supported_inputs"
                    if selected:
                        hunt = ProfileHunt(
                            store, scoped, [p for _, p in selected], source_channel=channel
                        )
                        for _, peer in selected:
                            gifts, at, mono = baselines[peer.user_id]
                            await hunt._process(peer.user_id, hunt._page(gifts, peer.user_id, at))
                            hunt.last_read[peer.user_id] = mono
                        guard.check()
                        save(store, hunt, observer=observer["id"])
                        result.update(
                            status="seed_checkpoint_written",
                            checkpoint_written=True,
                            baseline=hunt.summary(),
                        )
            except ClockChanged as exc:
                result.update(status="clock_changed", error_type=type(exc).__name__)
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
            result.update(
                ended_at=time.time(),
                explicit_rpc_count=reader.calls,
                database_check=store.db.execute("pragma quick_check").fetchone()[0],
            )
            _write_json(path.with_suffix(".seed.json"), result)
            return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", choices=SOURCES, required=True)
    parser.add_argument("--database", required=True)
    parser.add_argument("--env", default="data/secure-local/local.env")
    args = parser.parse_args()
    logging.getLogger("telethon").setLevel(logging.CRITICAL)
    logging.getLogger("craft_hunter").setLevel(logging.CRITICAL)
    try:
        print(
            json.dumps(
                asyncio.run(
                    run(
                        Config.from_env(dotenv_values(args.env)),
                        channel=args.channel,
                        database=args.database,
                    )
                )
            )
        )
    except (ValueError, OSError, errors.RPCError) as exc:
        print(json.dumps({"status": "unavailable", "error_type": type(exc).__name__}))
        raise SystemExit(2) from None


if __name__ == "__main__":
    main()
