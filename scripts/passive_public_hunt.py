"""Bounded native public Updates experiment; no joins, payments or owner DMs."""

import argparse
import asyncio
import json
import logging
import time
import uuid
from collections import Counter
from dataclasses import replace
from types import SimpleNamespace

from dotenv import dotenv_values
from public_profile_hunt import SOURCES, _select, _watch
from telethon import errors, events, functions, types

from craft_hunter.config import Config
from craft_hunter.instance import InstanceLock
from craft_hunter.main import client_for
from craft_hunter.models import as_dict, entity_username
from craft_hunter.owner_policy import observer_is_current, read_observer
from craft_hunter.profile_continuity import KEY as CHECKPOINT_KEY
from craft_hunter.profile_continuity import ClockChanged, ClockGuard
from craft_hunter.profile_continuity import load as checkpoint_load
from craft_hunter.profile_continuity import save as checkpoint_save
from craft_hunter.profile_hunt import ProfileHunt, native_craft_input
from craft_hunter.public_scout import SCOUT_APP_ID, experiment_path
from craft_hunter.public_updates import PublicUpdateBuffer, difference_state
from craft_hunter.runtime import Monitor
from craft_hunter.storage import Store
from craft_hunter.transition_hunt import _fresh_path, _write_json
from craft_hunter.transport import FLOOD_WAIT_ERRORS, BudgetExhausted, Reader
from craft_hunter.vault import restrict_directory


async def _bootstrap(reader, channel):
    observer = await read_observer(reader, raise_transient=True)
    if not observer_is_current(observer, now=time.time()):
        raise ValueError("Current observer required")
    resolved = await reader.call(functions.contacts.ResolveUsernameRequest(channel))
    if type(resolved.peer) is not types.PeerChannel:
        raise ValueError("Public supergroup identity required")
    chat = next((c for c in resolved.chats if c.id == resolved.peer.channel_id), None)
    if (
        type(chat) is not types.Channel
        or not chat.megagroup
        or not chat.left
        or entity_username(as_dict(chat))[0] != channel
        or type(chat.access_hash) is not int
        or not chat.access_hash
    ):
        raise ValueError("Verified public non-member supergroup required")
    page = await reader.call(
        functions.messages.GetHistoryRequest(
            types.InputPeerChannel(chat.id, chat.access_hash), 0, None, 0, 10, 0, 0, 0
        )
    )
    return (
        types.InputChannel(chat.id, chat.access_hash),
        _native_pts(page),
        observer["id"],
        _initial_message_id(page, chat.id),
    )


def _initial_message_id(page, channel_id):
    if not isinstance(page.messages, list) or len(page.messages) > 10:
        raise ValueError("Bounded native source history required")
    ids = [
        message.id
        for message in page.messages
        if type(message) in (types.Message, types.MessageService)
        and type(message.peer_id) is types.PeerChannel
        and message.peer_id.channel_id == channel_id
        and type(message.id) is int
        and 0 < message.id < 2**31
    ]
    if not ids:
        raise ValueError("Native source message checkpoint unavailable")
    return max(ids)


def _native_pts(page):
    if (
        type(page) is not types.messages.ChannelMessages
        or type(page.pts) is not int
        or not 0 < page.pts < 2**31
    ):
        raise ValueError("Positive native channel pts required; never guessed")
    return page.pts


async def _subscribe(reader, peer, pts, sink, result, stop_at):
    due = time.monotonic()
    while time.monotonic() < stop_at:
        await asyncio.sleep(max(0, min(due, stop_at) - time.monotonic()))
        if time.monotonic() >= stop_at:
            return
        response = await reader.call(
            functions.updates.GetChannelDifferenceRequest(
                peer, types.ChannelMessagesFilterEmpty(), pts, 100
            )
        )
        result["renewal_completion_lateness_seconds"].append(max(0, time.monotonic() - due))
        result.setdefault("difference_metadata", []).append(
            {
                "type": type(response).__name__,
                "requested_pts": pts,
                "pts": getattr(response, "pts", None),
                "final": getattr(response, "final", None),
                "timeout": getattr(response, "timeout", None),
            }
        )
        result["difference_calls"] += 1
        if type(response) is types.updates.ChannelDifferenceTooLong:
            timeout = response.timeout
            if response.final is not True or (
                timeout is not None and (type(timeout) is not int or not 0 <= timeout < 2**31)
            ):
                raise ValueError("Invalid public gap renewal metadata")
            result["coverage_gaps"] = result.get("coverage_gaps", 0) + 1
            result["source_coverage_complete"] = False
            page = await reader.call(
                functions.messages.GetHistoryRequest(
                    types.InputPeerChannel(peer.channel_id, peer.access_hash),
                    0,
                    None,
                    0,
                    10,
                    0,
                    0,
                    0,
                )
            )
            fresh_pts = _native_pts(page)
            if fresh_pts < pts:
                raise ValueError("Native channel resync regressed")
            pts = fresh_pts
            result["native_pts_resyncs"] = result.get("native_pts_resyncs", 0) + 1
            delay = 1 if timeout is None else timeout
        else:
            pts, delay = difference_state(response, pts)
        result["server_timeouts"].append(delay)
        if type(response) is types.updates.ChannelDifference:
            for message in response.new_messages:
                sink.accept(message, response.users, route="difference")
            for update in response.other_updates:
                if type(update) is types.UpdateNewChannelMessage:
                    sink.accept(update.message, response.users, route="difference")
        due = time.monotonic() + delay


async def _profiles(reader, store, sink, result, path, snapshot, stop_at, channel):
    input_ids = set()
    while time.monotonic() < stop_at:
        if not sink.authors:
            await asyncio.sleep(1)
            continue
        peers = [sink.authors.popleft() for _ in range(min(4, len(sink.authors)))]
        selection = {"profiles_sampled": []}
        try:
            selected, baselines = await _select(reader, peers, selection)
        finally:
            result["profiles_sampled"] += len(selection["profiles_sampled"])
        if not selected:
            continue
        hunt = ProfileHunt(store, reader, [p for _, p in selected], source_channel=channel)
        for _, peer in selected:
            gifts, at, mono = baselines[peer.user_id]
            await hunt._process(peer.user_id, hunt._page(gifts, peer.user_id, at))
            hunt.last_read[peer.user_id] = mono
        input_ids.update(
            o.gift.id
            for page in hunt.entries.values()
            for o in page.values()
            if native_craft_input(o.raw)
        )
        result["distinct_baseline_inputs"] = len(input_ids)
        result["cohorts_started"] += 1
        result["active_cohort"] = hunt.summary()
        result["cohort_active"] = True

        def live_snapshot(current=hunt):
            result["active_cohort"] = current.summary()
            return snapshot()

        try:
            await _watch(
                hunt, path, live_snapshot, {}, seconds=min(90, max(0, stop_at - time.monotonic()))
            )
        except TimeoutError:
            result["cohort_deadlines"] = result.get("cohort_deadlines", 0) + 1
        finally:
            result["active_cohort"] = hunt.summary()
            for key in ("verified_transitions", "verified_fresh_intervals"):
                result[key] += hunt.counts[key]
            for key, count in hunt.failures.items():
                result["failures"][key] = result["failures"].get(key, 0) + count
            result["cohort_active"] = False


async def _services(monitor, sink, result, stop_at):
    while time.monotonic() < stop_at:
        while sink.services:
            monitor.stage_update(SimpleNamespace(message=sink.services.popleft()))
        for candidate in monitor.store.candidates():
            await monitor.verify_candidate(candidate)
            result["service_verification_calls"] += 1
        with monitor.store.db:
            monitor.store.db.execute("UPDATE events SET delivery='disabled'")
        await asyncio.sleep(2)


async def _continuous_profiles(reader, store, sink, result, *, stop_at, channel, observer, resume):
    hunt, inputs, saved_version = None, set(), None
    if resume:
        hunt, restored = checkpoint_load(store, reader, observer=observer, source_channel=channel)
        result.update(restored)
        result["restored_profiles"] = len(hunt.peers)
        hunt.probe_missing = result.get("probe_missing", False)

    def progress():
        result["active_cohort"] = hunt.summary() | {
            "resume_supported": True,
            "resume_freshness": "new_ordinary_read_required",
        }
        result["continuous_profile_count"] = len(hunt.peers)
        for key in (
            "verified_transitions",
            "verified_fresh_intervals",
            "verified_restart_gap_intervals",
        ):
            result[key] = hunt.counts[key]
        result["failures"] = dict(hunt.failures)
        inputs.update(
            o.gift.id
            for page in hunt.entries.values()
            for o in page.values()
            if native_craft_input(o.raw)
        )
        result["distinct_baseline_inputs"] = len(inputs)

    try:
        while time.monotonic() < stop_at:
            capacity = 2 - (len(hunt.peers) if hunt else 0)
            if capacity and sink.authors:
                existing = {p.user_id for p in hunt.peers} if hunt else set()
                peers = [sink.authors.popleft() for _ in range(min(4, len(sink.authors)))]
                peers = [p for p in peers if p.user_id not in existing]
                selection = {"profiles_sampled": []}
                try:
                    selected, baselines = await _select(reader, peers, selection)
                finally:
                    result["profiles_sampled"] += len(selection["profiles_sampled"])
                selected = selected[:capacity]
                if selected:
                    if hunt is None:
                        hunt = ProfileHunt(
                            store, reader, [p for _, p in selected], source_channel=channel
                        )
                        hunt.probe_missing = result.get("probe_missing", False)
                        result["cohorts_started"] += 1
                    else:
                        for _, peer in selected:
                            hunt.peers.append(peer)
                            hunt.entries[peer.user_id] = {}
                    for _, peer in selected:
                        gifts, at, mono = baselines[peer.user_id]
                        await hunt._process(peer.user_id, hunt._page(gifts, peer.user_id, at))
                        hunt.last_read[peer.user_id] = mono
            if hunt:
                await hunt.cycle()
                progress()
                version = tuple(sorted(hunt.last_read.items()))
                if version != saved_version:
                    checkpoint_save(store, hunt, observer=observer)
                    result["checkpoint_written"] = True
                    saved_version = version
            await asyncio.sleep(min(1, max(0, stop_at - time.monotonic())))
    finally:
        if hunt:
            progress()
            checkpoint_save(store, hunt, observer=observer)
            result["checkpoint_written"] = True


async def _experiment(
    reader, store, client, config, result, path, channel, seconds, *, continuous=False, resume=False
):
    guard = ClockGuard() if continuous else None

    async def guarded_call(request):
        return await guard.call(reader, request)

    active_reader = SimpleNamespace(call=guarded_call) if guard else reader
    peer, pts, observer, message_id = await _bootstrap(active_reader, channel)
    result.update(subscription_started_at=time.time(), native_pts_bootstrap=True, non_member=True)
    result["native_message_checkpoint"] = True
    result["message_ages_are_uncalibrated"] = True
    sink = PublicUpdateBuffer(peer.channel_id, observer, after_message_id=message_id)

    async def on_update(update):
        sink.raw(update)

    client.add_event_handler(on_update, events.Raw(types=types.UpdateNewChannelMessage))
    stop_at = time.monotonic() + seconds

    def snapshot():
        live = result | {
            "heartbeat_at": time.time(),
            "explicit_rpc_count": reader.calls,
            "source_counts": dict(sink.counts),
            "public_message_ages_seconds": sink.message_ages,
            "public_message_ages_by_route": sink.ages_by_route,
            "authors_queued": len(sink.authors),
        }
        if result.get("cohort_active"):
            counts = result["active_cohort"]["counts"]
            for key in ("verified_transitions", "verified_fresh_intervals"):
                live[key] += counts.get(key, 0)
        return live

    monitor = Monitor(
        replace(config, notify=False, ranges=[], slugs=[], peers=[]), store, active_reader
    )
    profiles = (
        _continuous_profiles(
            active_reader,
            store,
            sink,
            result,
            stop_at=stop_at,
            channel=channel,
            observer=observer,
            resume=resume,
        )
        if continuous
        else _profiles(active_reader, store, sink, result, path, snapshot, stop_at, channel)
    )
    tasks = [
        asyncio.create_task(_subscribe(active_reader, peer, pts, sink, result, stop_at)),
        asyncio.create_task(profiles),
        asyncio.create_task(_services(monitor, sink, result, stop_at)),
    ]
    try:
        while time.monotonic() < stop_at:
            if guard:
                guard.check()
            for task in tasks:
                if task.done():
                    task.result()
            _write_json(path.with_suffix(".heartbeat.json"), snapshot())
            await asyncio.sleep(min(1, max(0, stop_at - time.monotonic())))
        result["status"] = "deadline_with_gaps" if result.get("coverage_gaps") else "deadline"
    finally:
        client.remove_event_handler(on_update)
        for task in tasks:
            task.cancel()
        outcomes = await asyncio.gather(*tasks, return_exceptions=True)
        result.update(snapshot())
        for outcome in outcomes:
            if isinstance(outcome, Exception):
                raise outcome


async def run(
    config, *, channel, database, seconds=120, continuous=False, resume=False, probe_missing=False
):
    if (
        not config.vault
        or type(seconds) is not int
        or not 120 <= seconds <= 600
        or channel not in SOURCES
        or type(continuous) is not bool
        or type(resume) is not bool
        or type(probe_missing) is not bool
        or probe_missing
        and not continuous
        or resume
        and not continuous
    ):
        raise ValueError("Protected session, verified source and120..600 seconds required")
    path = experiment_path(config, database) if resume else _fresh_path(config, database)
    if resume and not path.exists():
        raise ValueError("Resume requires an existing marked experiment")
    restrict_directory(path.parent)
    result = dict(
        status="observing",
        source_channel=channel,
        source_mode="native_public_updates",
        started_at=time.time(),
        seconds_requested=seconds,
        request_budget=180,
        profiles_sampled=0,
        cohorts_started=0,
        distinct_baseline_inputs=0,
        verified_transitions=0,
        verified_fresh_intervals=0,
        service_verification_calls=0,
        difference_calls=0,
        renewal_completion_lateness_seconds=[],
        server_timeouts=[],
        failures={},
        joins=0,
        messages_sent=0,
        financial_calls=0,
        notifications_sent=0,
        trade_readiness=False,
        craft_time=None,
        global_recall=None,
        contact_checked=False,
        listing_status="UNKNOWN",
        resume_supported=continuous,
        continuous=continuous,
        resumed=resume,
        probe_missing=probe_missing,
        run_id=uuid.uuid4().hex,
        internal_telethon_rpc_count=None,
        raw_handler_is_socket_proof=False,
    )
    with InstanceLock(config.vault + ".lock"), InstanceLock(config.database + ".lock"):
        if not resume:
            path.touch(exist_ok=False)
        with Store(config.database) as gates, Store(path) as store:
            if resume and store.get_state(CHECKPOINT_KEY) is None:
                raise ValueError("Resume requires a protected checkpoint")
            prior_events = {row[0] for row in store.db.execute("SELECT event_key FROM events")}
            store.db.execute(f"pragma application_id={SCOUT_APP_ID}")
            client = client_for(config, catch_up=False)
            reader = Reader(
                client, gates, interval=max(2, config.interval), budget=180, max_attempts=1
            )
            try:
                async with asyncio.timeout(seconds + 30):
                    await client.connect()
                    await _experiment(
                        reader,
                        store,
                        client,
                        config,
                        result,
                        path,
                        channel,
                        seconds,
                        continuous=continuous,
                        resume=resume,
                    )
            except ClockChanged as exc:
                result.update(
                    status="clock_changed", error_type=type(exc).__name__, freshness_valid=False
                )
                result["untrusted_fresh_intervals"] = result.get("verified_fresh_intervals", 0)
                result["verified_fresh_intervals"] = 0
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
            result.update(ended_at=time.time(), explicit_rpc_count=reader.calls)
            result["database_check"] = store.db.execute("pragma quick_check").fetchone()[0]
            result["event_kinds"] = dict(
                store.db.execute("SELECT kind,count(*) FROM events GROUP BY kind")
            )
            result["event_kinds_scope"] = "database_cumulative"
            result["new_event_kinds"] = dict(
                Counter(
                    row[1]
                    for row in store.db.execute("SELECT event_key,kind FROM events")
                    if row[0] not in prior_events
                )
            )
            with store.db:
                store.db.execute("UPDATE events SET delivery='disabled'")
            _write_json(path.with_suffix(".summary.json"), result)
            _write_json(path.with_suffix(".heartbeat.json"), result)
            if continuous:
                _write_json(
                    path.with_name(path.stem + ".run-" + result["run_id"] + ".summary.json"), result
                )
            return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", choices=SOURCES, default="PodarokDurovaChat")
    parser.add_argument("--database", required=True)
    parser.add_argument("--seconds", type=int, default=120)
    parser.add_argument("--env", default="data/secure-local/local.env")
    parser.add_argument("--continuous", action="store_true")
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--probe-missing", action="store_true")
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
                        seconds=args.seconds,
                        continuous=args.continuous,
                        resume=args.resume,
                        probe_missing=args.probe_missing,
                    )
                )
            )
        )
    except (ValueError, OSError, errors.RPCError) as exc:
        print(json.dumps({"status": "unavailable", "error_type": type(exc).__name__}))
        raise SystemExit(2) from None


if __name__ == "__main__":
    main()
