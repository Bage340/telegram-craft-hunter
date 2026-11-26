"""Explicit consent bootstrap for the single approved bot, without secret chat output."""

import argparse
import asyncio
import json
import logging
import math
import time
from dataclasses import asdict
from pathlib import Path

from dotenv import dotenv_values
from telethon import functions, types

from .bot_control import ControlError, ControlPanel
from .config import Config
from .dedicated_bot import (
    PROJECT_BOT_USERNAME,
    BotIdentity,
    DedicatedBotTransport,
    extract_creation_token,
)
from .flipping_alerts import OpportunityPublisher
from .flipping_cards import deliver, demo_quote
from .flipping_owner_tools import FlippingOwnerTools
from .flipping_sources import DEFAULT_COLLECTION, sources
from .flipping_worker import FlippingWorker
from .forum import ForumRouter
from .instance import InstanceLock
from .main import client_for
from .paths import project_root
from .purchase import PortalsPurchase, PurchaseCoordinator
from .storage import Store
from .telegram_gift_photo import fetch_telegram_gift_photo
from .vault import load_vault, restrict_directory, save_vault

ROOT = project_root()
BOT_DIR = ROOT / "data/secure-bot"
BOT_VAULT = BOT_DIR / "bot.dpapi"


def creation_message(message):
    # In a verified private dialog Telegram may omit the incoming sender field.
    return (
        isinstance(message, types.Message)
        and message.peer_id == types.PeerUser(93372553)
        and not message.out
        and message.from_id in (None, types.PeerUser(93372553))
        and not message.fwd_from
    )


def save_identity(path, identity):
    if Path(path).exists():
        raise ValueError("Dedicated bot profile exists; no overwrite")
    save_vault(path, {"kind": "craft-hunter-bot-v1", "identity": asdict(identity)})


def load_identity(path):
    payload = load_vault(path)
    if payload.get("kind") != "craft-hunter-bot-v1":
        raise ValueError("Not a dedicated bot vault")
    return BotIdentity(**payload["identity"])


async def import_from_botfather(config, store, *, consent):
    if consent is not True:
        raise ValueError("Specific BotFather read consent is required")
    if not config.vault:
        raise ValueError("Only the existing protected user session may import the new bot")
    if BOT_VAULT.exists():
        raise ValueError("Dedicated profile already exists")
    client = client_for(config)
    try:
        await asyncio.wait_for(client.connect(), 20)
        if not await client.is_user_authorized():
            raise ValueError("Existing session is not authorized")
        me = (await client(functions.users.GetUsersRequest([types.InputUserSelf()])))[0]
        if me.bot:
            raise ValueError("User account required")
        resolved = await client(functions.contacts.ResolveUsernameRequest("BotFather"))
        official = next((x for x in resolved.users if x.id == 93372553), None)
        if (
            not isinstance(resolved.peer, types.PeerUser)
            or resolved.peer.user_id != 93372553
            or official is None
            or not official.bot
            or not official.verified
            or (official.username or "").casefold() != "botfather"
        ):
            raise ValueError("Official BotFather identity was not verified")
        peer = types.InputPeerUser(official.id, official.access_hash)
        # Exact-username search is bounded to three results, not a history scrape.
        # Pausing/resuming Codex must not invalidate a genuine creation message.
        since = 0
        await asyncio.sleep(2)
        result = await client(
            functions.messages.SearchRequest(
                peer=peer,
                q=PROJECT_BOT_USERNAME,
                filter=types.InputMessagesFilterEmpty(),
                min_date=None,
                max_date=None,
                offset_id=0,
                add_offset=0,
                limit=3,
                max_id=0,
                min_id=0,
                hash=0,
            )
        )
        messages = []
        diagnostic = {
            "returned": len(result.messages),
            "eligible": 0,
            "missing_sender": 0,
            "different_peer": 0,
            "forwarded": 0,
            "recent": 0,
            "age_hours": [],
        }
        for message in result.messages:
            if isinstance(message, types.Message):
                diagnostic["missing_sender"] += int(message.from_id is None)
                diagnostic["different_peer"] += int(message.peer_id != types.PeerUser(93372553))
                diagnostic["forwarded"] += int(bool(message.fwd_from))
                diagnostic["recent"] += int(message.date.timestamp() >= since)
                diagnostic["age_hours"].append(
                    round((time.time() - message.date.timestamp()) / 3600, 1)
                )
            if creation_message(message):
                messages.append({"text": message.message or "", "at": message.date.timestamp()})
        diagnostic["eligible"] = len(messages)
        store.set_state("botfather_search_diagnostic", diagnostic)
        token = extract_creation_token(messages, PROJECT_BOT_USERNAME, since=since)
        identity = BotIdentity(PROJECT_BOT_USERNAME, token, me.id)
        transport = DedicatedBotTransport(identity, store)
        await transport.verify_identity()
        save_identity(BOT_VAULT, identity)
        return {"status": "imported_encrypted", "username": PROJECT_BOT_USERNAME}
    finally:
        await client.disconnect()


async def test_self(identity, store):
    transport = DedicatedBotTransport(identity, store)
    await transport.verify_identity()
    key = "dedicated_self_test:" + identity.token.split(":")[0]
    previous = store.get_state(key, {})
    if previous.get("status") in {"sent", "uncertain"}:
        return previous
    store.set_state(key, {"status": "uncertain"})
    response = await transport.call(
        "sendMessage",
        {
            "chat_id": identity.owner_id,
            "text": (
                "Craft Hunter: отдельный бот подключён. Это тест связи, "
                "свежий крафт не обнаружен. Финансовые операции отключены."
            ),
            "reply_markup": {
                "inline_keyboard": [
                    [
                        {"text": "Опрос 30с", "callback_data": "control:poll:1:30"},
                        {"text": "Опрос 60с", "callback_data": "control:poll:1:60"},
                    ],
                    [{"text": "Статус", "callback_data": "control:status:1"}],
                ]
            },
        },
    )
    r = response.get("result", {})
    if (
        response.get("ok") is True
        and isinstance(r, dict)
        and type(r.get("message_id")) is int
        and r["message_id"] > 0
        and isinstance(r.get("chat"), dict)
        and r["chat"].get("id") == identity.owner_id
    ):
        outcome = {"status": "sent", "message_id": r["message_id"], "chat_id": identity.owner_id}
    else:
        outcome = {
            "status": "failed" if response.get("error_code") in {400, 403, 429} else "uncertain",
            "http": response.get("error_code"),
        }
    store.set_state(key, outcome)
    return outcome


async def setup_forum(identity, store, chat_id):
    from dataclasses import replace

    identity = replace(identity, approved_chat_id=chat_id)
    transport = DedicatedBotTransport(identity, store)
    bot_id = await transport.verify_identity()
    router = ForumRouter(
        store,
        transport,
        approved_chat_id=chat_id,
        owner_user_id=identity.owner_id,
        bot_user_id=bot_id,
    )
    topics = await router.ensure_topics()
    # The user explicitly supplied this group; persist only after permission verification.
    save_vault(BOT_VAULT, {"kind": "craft-hunter-bot-v1", "identity": asdict(identity)})
    messages = {}
    for purpose in topics:
        outcome = await router.send_test(purpose, "setup-test:" + purpose)
        messages[purpose] = asdict(outcome)
    return {"topics": topics, "tests": messages}


async def paper_demo(identity, store, *, run_key, placeholder=False):
    transport = DedicatedBotTransport(identity, store)
    bot_id = await transport.verify_identity()
    router = ForumRouter(
        store,
        transport,
        approved_chat_id=identity.approved_chat_id,
        owner_user_id=identity.owner_id,
        bot_user_id=bot_id,
    )
    with PurchaseCoordinator(BOT_DIR / "paper-purchases.sqlite3") as coordinator:
        return await deliver(
            router,
            coordinator,
            demo_quote(),
            (),
            demo=True,
            dedupe_key="v15-demo:" + run_key,
            placeholder=placeholder,
        )


async def paper_portals_review(identity, store, *, listing_id, run_key, env, demo=False):
    folder = ROOT / "data" / "secure-market"
    portals = sources(folder, enabled=("portals",))["portals"]
    try:
        detail = await portals.detail(DEFAULT_COLLECTION, listing_id)
        if detail.status != "ok":
            return {"status": "unavailable", "reason": detail.reason or "listing_not_active"}
        quote = detail.quotes[0]
    finally:
        await portals.close()
    photo = await fetch_telegram_gift_photo(quote, env=env, owner_id=identity.owner_id)
    transport = DedicatedBotTransport(identity, store)
    bot_id = await transport.verify_identity()
    router = ForumRouter(
        store,
        transport,
        approved_chat_id=identity.approved_chat_id,
        owner_user_id=identity.owner_id,
        bot_user_id=bot_id,
    )
    with PurchaseCoordinator(BOT_DIR / "paper-purchases.sqlite3") as coordinator:
        return await deliver(
            router,
            coordinator,
            quote,
            (),
            demo=demo,
            listing_review=True,
            gift_photo=photo,
            dedupe_key="v15-portals-review:" + run_key,
        )


async def serve_control(identity, store, seconds, *, data_root=None):
    root = ROOT / "data" if data_root is None else data_root
    bot_dir = root / "secure-bot"
    folder = root / "secure-market"
    restrict_directory(bot_dir)
    portals = sources(folder, enabled=("portals",))["portals"]
    try:
        with PurchaseCoordinator(
            bot_dir / "paper-purchases.sqlite3", {"portals": PortalsPurchase(portals)}
        ) as purchase:
            worker = FlippingWorker(store, folder, purchase)
            return await _serve_control(identity, store, seconds, purchase, worker)
    finally:
        await portals.close()


async def _serve_control(identity, store, seconds, purchase, worker):
    if type(seconds) not in {int, float} or not math.isfinite(seconds) or not 0 < seconds <= 259200:
        raise ControlError("bounded_positive_duration_required")
    transport = DedicatedBotTransport(identity, store)

    async def connect_group(chat_id):
        result = await setup_forum(panel.identity, store, chat_id)
        panel.identity = load_identity(BOT_VAULT)
        transport.identity = panel.identity
        (BOT_DIR / "forum-result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")

    panel = ControlPanel(
        store,
        transport,
        identity,
        group_connector=connect_group,
        purchase=purchase,
        flipping=worker,
        owner_tools=FlippingOwnerTools(worker),
    )

    def publisher(dispatch_guard):
        current = panel.identity
        if current.approved_chat_id is None:
            return None
        router = ForumRouter(
            store,
            transport,
            approved_chat_id=current.approved_chat_id,
            owner_user_id=current.owner_id,
            bot_user_id=panel.bot_id,
        )

        async def fallback_photo(quote):
            return await fetch_telegram_gift_photo(
                quote,
                env=worker.folder.parent / "secure-local" / "local.env",
                owner_id=current.owner_id,
            )

        return OpportunityPublisher(router, purchase, fallback_photo, dispatch_guard=dispatch_guard)

    worker.publisher = publisher
    started_at = time.time()
    store.set_state(
        "control_listener_window",
        {"started_at": started_at, "expires_at": started_at + seconds},
    )
    scanning = asyncio.create_task(
        _supervise_scanner(worker, store, lambda: panel.settings().poll_interval_seconds)
    )
    try:
        return await _listen(panel, transport, store, seconds)
    finally:
        scanning.cancel()
        await asyncio.gather(scanning, return_exceptions=True)
        try:
            await panel.close()
        finally:
            store.set_state("control_listener_health", {"status": "stopped", "at": time.time()})


async def _supervise_scanner(worker, store, interval):
    delays = (5, 15, 30)
    recent_failures = []
    stats = {"status": "running", "restarts": 0}
    store.set_state("flipping_supervisor", stats)
    while True:
        try:
            await worker.serve(interval)
        except Exception as exc:
            now = time.time()
            recent_failures = [at for at in recent_failures if 0 <= now - at < 1800]
            reason = type(exc).__name__
            stats["last_failure"] = reason
            stats["last_failure_at"] = now
            if len(recent_failures) == len(delays):
                store.set_state(
                    "flipping_health",
                    {"status": "SCAN_FAILED_STOPPED", "at": now, "reason": reason},
                )
                store.set_state("flipping_supervisor", {**stats, "status": "retry_limit"})
                return
            delay = delays[len(recent_failures)]
            recent_failures.append(now)
            store.set_state(
                "flipping_health", {"status": "SCAN_RECOVERING", "at": now, "reason": reason}
            )
            store.set_state(
                "flipping_supervisor", {**stats, "status": "waiting", "retry_at": now + delay}
            )
            await asyncio.sleep(delay)
            stats["restarts"] += 1
            store.set_state("flipping_supervisor", stats)
        else:
            store.set_state("flipping_supervisor", {**stats, "status": "stopped"})
            return


async def _listen(panel, transport, store, seconds):
    deadline, counts = time.monotonic() + seconds, {}
    while time.monotonic() < deadline:
        store.set_state("control_listener_health", {"status": "listening", "at": time.time()})
        try:
            batch = await panel.run(deadline - time.monotonic(), poll=30, long_poll=True)
        except ControlError as exc:
            if str(exc) not in {"updates_unavailable", "identity_verification_unavailable"}:
                raise
            delay = max(30, store.get_state(transport.gate, 0) - time.time())
            await _wait_for_control_retry(store, min(deadline, time.monotonic() + delay), str(exc))
        else:
            for key, value in batch.items():
                counts[key] = counts.get(key, 0) + value
    store.set_state("control_listener_health", {"status": "stopped", "at": time.time()})
    return counts


async def _wait_for_control_retry(store, deadline, reason):
    seconds = max(0, deadline - time.monotonic())
    retry_at = time.time() + seconds
    while seconds > 0:
        store.set_state(
            "control_listener_health",
            {
                "status": "waiting_after_read_failure",
                "at": time.time(),
                "retry_at": retry_at,
                "reason": reason,
            },
        )
        await asyncio.sleep(min(30, seconds))
        seconds = max(0, deadline - time.monotonic())


def main():
    parser = argparse.ArgumentParser(description="Dedicated Craft Hunter bot onboarding")
    parser.add_argument("--env", default=str(ROOT / "data/secure-local/local.env"))
    sub = parser.add_subparsers(dest="command", required=True)
    imp = sub.add_parser("import")
    imp.add_argument("--consent-botfather-read", action="store_true")
    sub.add_parser("test-self")
    demo = sub.add_parser("paper-demo")
    demo.add_argument("--run-key", default="acceptance")
    demo.add_argument("--placeholder", action="store_true")
    review = sub.add_parser("paper-portals-review")
    review.add_argument("--listing", required=True)
    review.add_argument("--run-key", required=True)
    review.add_argument("--demo-confirmation", action="store_true")
    control = sub.add_parser("serve-control")
    control.add_argument("--seconds", type=float, default=1800)
    forum = sub.add_parser("setup-forum")
    forum.add_argument("--approved-chat-id", type=int, required=True)
    args = parser.parse_args()
    logging.getLogger("telethon").setLevel(logging.CRITICAL)
    try:
        restrict_directory(BOT_DIR)
        with InstanceLock(str(BOT_VAULT) + ".lock"), Store(BOT_DIR / "bot.sqlite3") as store:
            if args.command == "import":
                config = Config.from_env(dotenv_values(args.env))
                with InstanceLock(config.vault + ".lock"):
                    result = asyncio.run(
                        import_from_botfather(config, store, consent=args.consent_botfather_read)
                    )
            else:
                identity = load_identity(BOT_VAULT)
                if args.command == "test-self":
                    result = asyncio.run(test_self(identity, store))
                elif args.command == "paper-demo":
                    result = asyncio.run(
                        paper_demo(
                            identity,
                            store,
                            run_key=args.run_key,
                            placeholder=args.placeholder,
                        )
                    )
                elif args.command == "paper-portals-review":
                    result = asyncio.run(
                        paper_portals_review(
                            identity,
                            store,
                            listing_id=args.listing,
                            run_key=args.run_key,
                            env=args.env,
                            demo=args.demo_confirmation,
                        )
                    )
                elif args.command == "serve-control":
                    result = asyncio.run(serve_control(identity, store, args.seconds))
                else:
                    result = asyncio.run(setup_forum(identity, store, args.approved_chat_id))
            (BOT_DIR / (args.command + "-result.json")).write_text(
                json.dumps(result, indent=2), encoding="utf-8"
            )
            print(json.dumps(result))
    except Exception as exc:
        safe_reasons = {
            "Specific BotFather read consent is required",
            "Only the existing protected user session may import the new bot",
            "Dedicated profile already exists",
            "Existing session is not authorized",
            "Official BotFather identity was not verified",
            "Exactly one recent creation message for the approved username is required",
            "Creation message token ambiguous",
            "dedicated_bot_identity_mismatch",
        }
        reason = str(exc) if str(exc) in safe_reasons else "other"
        print(json.dumps({"status": "failed", "error_type": type(exc).__name__, "reason": reason}))
        raise SystemExit(2) from None


if __name__ == "__main__":
    main()
