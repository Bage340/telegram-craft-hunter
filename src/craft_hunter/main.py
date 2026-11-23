import argparse
import asyncio
import getpass
import inspect
import json
import logging
import os
import platform
import time
from pathlib import Path

import telethon
from dotenv import dotenv_values
from telethon import TelegramClient, errors, events, functions, types
from telethon.tl import alltlobjects

from .benchmarks import evaluate_reference, local_benchmark, report, summarize
from .config import Config
from .instance import InstanceLock
from .public import probe
from .runtime import Monitor, log
from .storage import Store
from .transport import BudgetExhausted, Reader


def save_json(path, payload):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def schema_check():
    required = {
        types.StarGiftUnique: {"crafted", "burned", "owner_id", "host_id", "gift_id"},
        types.MessageActionStarGiftUnique: {"craft"},
        types.StarGiftAttributeModel: {"rarity", "crafted"},
    }
    return {
        cls.__name__: sorted(fields - inspect.signature(cls).parameters.keys())
        for cls, fields in required.items()
    }


def doctor(config):
    missing = schema_check()
    return {
        "python": platform.python_version(),
        "telethon": telethon.__version__,
        "tl_layer": alltlobjects.LAYER,
        "missing_schema_fields": missing,
        "schema_supported": not any(missing.values()),
        "credentials_configured": bool(config.api_id and config.api_hash),
        "session_file_present": Path(
            config.vault if config.vault else config.session.removesuffix(".session") + ".session"
        ).exists(),
        "session_storage": "current-user-dpapi" if config.vault else "sqlite",
        "telegram_authorization_verified": False,
        "scan_ranges": config.ranges,
        "watch_slug_count": len(config.slugs),
        "watch_peer_count": len(config.peers),
        "notifications_enabled": config.notify,
        "request_interval": config.interval,
        "request_budget": config.budget,
    }


def client_for(config, *, catch_up=True, receive_updates=True):
    config.require_credentials()
    if any(schema_check().values()):
        raise ValueError("Installed Telethon schema lacks required craft fields")
    if config.vault:
        from .vault import ProtectedSession

        session = ProtectedSession.from_vault(config.vault)
    else:
        Path(config.session).parent.mkdir(parents=True, exist_ok=True)
        session = config.session
    return TelegramClient(
        session,
        config.api_id,
        config.api_hash,
        request_retries=0,
        connection_retries=3,
        retry_delay=2,
        flood_sleep_threshold=0,
        raise_last_call_error=True,
        sequential_updates=True,
        catch_up=catch_up,
        receive_updates=receive_updates,
    )


async def telegram_command(args, config):
    client = client_for(config)
    with Store(config.database) as db:
        reader = Reader(
            client, db, interval=config.interval, timeout=config.timeout, budget=config.budget
        )
        monitor = Monitor(config, db, reader)

        async def on_update(update):
            monitor.stage_update(update)

        if args.command == "monitor":
            db.recover_deliveries()
            # Telethon starts catch-up during connect(), so the durable handler must exist first.
            client.add_event_handler(
                on_update, events.Raw(types=(types.UpdateNewMessage, types.UpdateNewChannelMessage))
            )
        try:
            await asyncio.wait_for(client.connect(), config.timeout)
            if args.command == "login":
                await client.start(
                    phone=lambda: input("Your phone (local terminal): "),
                    code_callback=lambda: getpass.getpass("Telegram code: "),
                    password=lambda: getpass.getpass("Telegram 2FA password: "),
                )
                print(json.dumps({"authorized": await client.is_user_authorized()}))
                return
            if not await client.is_user_authorized():
                raise ValueError("Session not authorized. Run craft-hunter login locally first")
            if config.notify:
                from .bot_setup import load_identity

                me = (await reader.call(functions.users.GetUsersRequest([types.InputUserSelf()])))[
                    0
                ]
                if me.bot or me.id != load_identity(config.bot_vault).owner_id:
                    raise ValueError(
                        "Dedicated bot owner must match your authenticated Telegram user"
                    )
            if args.command == "inspect":
                gift = await monitor.inspect(args.slug)
                save_json(args.output, gift.to_dict() | {"observed_at": time.time()})
                print(
                    json.dumps(
                        {
                            "saved": args.output,
                            "crafted": gift.crafted,
                            "owner_status": gift.owner["status"],
                        }
                    )
                )
                return
            if args.command == "notify-test":
                if not config.notify:
                    raise ValueError("Enable your own bot notifications in .env first")
                from .bot_setup import test_self

                with Store(Path(config.bot_vault).parent / "bot.sqlite3") as bot_db:
                    result = await test_self(load_identity(config.bot_vault), bot_db)
                print(json.dumps({"test_notification": result["status"]}))
                return

            db.set_state("run_start", time.time())
            try:
                async with asyncio.timeout(args.seconds):
                    await monitor.run(args.seconds)
            except TimeoutError:
                log("monitor_stopped", reason="duration_limit")
            except BudgetExhausted:
                log("monitor_stopped", reason="request_budget")
            finally:
                db.set_state("run_end", time.time())
                save_json(args.output, report(db, scope="run"))
        finally:
            if args.command == "monitor":
                client.remove_event_handler(on_update)
            await client.disconnect()


def positive_int(value):
    value = int(value)
    if value < 1:
        raise argparse.ArgumentTypeError("Must be positive")
    return value


def parser():
    cli = argparse.ArgumentParser(description="Read-only Telegram craft experiments")
    cli.add_argument("--env", default=".env", help="Local config, secrets never printed")
    commands = cli.add_subparsers(dest="command", required=True)
    commands.add_parser("doctor")
    commands.add_parser("login")
    commands.add_parser("notify-test")
    monitor = commands.add_parser("monitor")
    monitor.add_argument("--seconds", type=positive_int, default=600)
    monitor.add_argument("--output", default="data/monitor-report.json")
    inspector = commands.add_parser("inspect")
    inspector.add_argument("slug")
    inspector.add_argument("--output", default="data/inspection.json")
    public = commands.add_parser("public-probe")
    public.add_argument("slugs", nargs="+")
    public.add_argument("--rounds", type=positive_int, default=1)
    public.add_argument("--interval", type=float, default=2.0)
    public.add_argument("--output", default="data/public-probe.json")
    bench = commands.add_parser("benchmark")
    bench.add_argument("--count", type=positive_int, default=1000)
    bench.add_argument("--output", default="data/local-benchmark.json")
    stats = commands.add_parser("report")
    stats.add_argument("--scope", choices=("lifetime", "run"), default="lifetime")
    stats.add_argument("--output", default="data/database-report.json")
    stats.add_argument("--reference", help="Local independent ground-truth sample JSON")
    return cli


def main():
    cli = parser()
    args = cli.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    logging.getLogger("craft_hunter").setLevel(logging.INFO)
    logging.getLogger("telethon").setLevel(logging.CRITICAL)
    try:
        config = Config.from_env(dict(dotenv_values(args.env)) | dict(os.environ))
        if args.command == "doctor":
            print(json.dumps(doctor(config), ensure_ascii=False, indent=2))
        elif args.command == "public-probe":
            if not 1 <= args.rounds <= 100 or not 0.1 <= args.interval <= 3600:
                raise ValueError("Probe rounds/interval outside experimental bounds")
            results = asyncio.run(probe(args.slugs, args.rounds, args.interval))
            payload = {
                "type": "live_public_http",
                "samples": results,
                "http_request_seconds": summarize([r["request_seconds"] for r in results]),
                "craft_to_detection": None,
                "global_recall": None,
            }
            save_json(args.output, payload)
            print(
                json.dumps({"samples": len(results), "saved": args.output, "confirmed_crafts": 0})
            )
        elif args.command == "benchmark":
            if args.count > 100_000:
                raise ValueError("Benchmark count must be <=100000")
            result = local_benchmark(args.count)
            save_json(args.output, result)
            print(json.dumps(result, indent=2))
        elif args.command == "report":
            with Store(config.database) as db:
                result = report(db, scope=args.scope)
                if args.reference:
                    reference = json.loads(Path(args.reference).read_text(encoding="utf-8"))
                    result["independent_sample"] = evaluate_reference(db, reference)
                save_json(args.output, result)
            print(json.dumps({"saved": args.output}))
        else:
            session = config.vault or config.session.removesuffix(".session") + ".session"
            with InstanceLock(config.database + ".lock"), InstanceLock(session + ".lock"):
                asyncio.run(telegram_command(args, config))
    except (ValueError, errors.RPCError, OSError, BudgetExhausted) as exc:
        # Exception strings from networking may contain credentials/URLs. Never print them.
        print(
            json.dumps(
                {
                    "status": "error",
                    "type": type(exc).__name__,
                    "action": "Check local configuration/session and README",
                }
            )
        )
        raise SystemExit(2) from None
    except KeyboardInterrupt:
        print(json.dumps({"status": "stopped"}))
        raise SystemExit(130) from None


if __name__ == "__main__":
    main()
