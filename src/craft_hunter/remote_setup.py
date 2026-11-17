import argparse
import asyncio
import json
import logging
import secrets
import socket
import time
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlparse

from aiohttp import ClientConnectionError, ClientSession, ClientSSLError, ClientTimeout, web

from .config import Config
from .instance import InstanceLock
from .protected_tunnel import ROOT, ProtectedTunnel, TunnelError, build_command, diagnostic
from .remote_auth import AuthFlow, LoginError, Portal, create_app, validate_app_credentials
from .storage import Store
from .vault import restrict_directory


def write_status(**fields):
    path = ROOT / "data" / "remote-status.json"
    path.write_text(json.dumps({"at": time.time()} | fields, indent=2), encoding="utf-8")


def read_local_app_credentials(path):
    """Read only app keys from an explicitly supplied existing local configuration."""
    try:
        with Path(path).open("rb") as file:
            raw = file.read(65537)
        if len(raw) > 65536:
            raise ValueError
        telegram = json.loads(raw)["telegram"]
        return validate_app_credentials(telegram["api_id"], telegram["api_hash"])
    except (OSError, UnicodeError, ValueError, TypeError, KeyError):
        raise LoginError("local_app_credentials_unavailable") from None


async def check_unauthenticated_gate(url):
    # Cloudflared prints the allocated hostname before the connector is ready.
    async with asyncio.timeout(45), ClientSession(timeout=ClientTimeout(total=5)) as session:
        while True:
            try:
                async with session.get(url, allow_redirects=False) as response:
                    location = urlparse(response.headers.get("Location", ""))
                    if (
                        response.status in {301, 302, 303, 307, 308}
                        and location.scheme == "https"
                        and location.hostname
                        in {
                            "login.trycloudflare.com",
                            "cf-cloudflare-quicktunnels.cloudflareaccess.com",
                        }
                    ):
                        return
                    if response.status != 530:
                        raise TunnelError(
                            "Unauthenticated email challenge not verified; tunnel closed"
                        )
            except ClientSSLError:
                raise
            except (ClientConnectionError, TimeoutError):
                pass
            await asyncio.sleep(1)


async def watch(portal, tunnel):
    while not portal.auth.done.is_set():
        now = portal.clock()
        if (
            now >= portal.auth.deadline
            or tunnel.process.poll() is not None
            or (
                portal.last_seen is not None
                and now - portal.last_seen > (300 if portal.ready else 120)
            )
        ):
            portal.auth.stop()
            return
        await asyncio.sleep(0.25)


def profile_text(vault):
    return (
        f'TG_VAULT="{vault.as_posix()}"\n'
        f'HUNTER_DB="{(ROOT / "data/hunter.sqlite3").as_posix()}"\n'
        "REQUEST_INTERVAL=2\nMAX_REQUESTS=120\nNOTIFY_ENABLED=false\n"
        "SCAN_RANGES=DeskCalendar:200000:200029\n"
        "WATCH_SLUGS=DeskCalendar-1,LolPop-1,PlushPepe-1\nWATCH_PEERS=me\n"
    )


async def setup(args):
    if not args.launch_protected_tunnel:
        print(json.dumps(diagnostic(), indent=2))
        return
    if not 60 <= args.ttl <= 900 or not 1 <= args.trial_seconds <= 3600:
        raise TunnelError("Duration out of bounds")
    secure = ROOT / "data" / "secure-remote"
    if not secure.resolve().is_relative_to(ROOT.resolve()):
        raise TunnelError("Protected directory must stay within this project")
    vault, profile = secure / "account.dpapi", secure / "remote.env"
    if vault.exists() or profile.exists():
        raise TunnelError("Protected credentials already exist; no automatic overwrite")
    build_command(
        "cloudflared.exe",
        secure / "cloudflared-empty.yml",
        12345,
        args.email,
        confirmed=args.launch_protected_tunnel,
    )
    restrict_directory(secure)
    with InstanceLock(str(vault) + ".lock"), InstanceLock(str(ROOT / "data/hunter.sqlite3.lock")):
        provider = (
            (lambda: read_local_app_credentials(args.local_api_config))
            if args.local_api_config
            else None
        )
        flow = AuthFlow(vault, ttl=args.ttl, credentials_provider=provider)
        proxy_host = secrets.token_hex(32) + ".localhost"
        portal, tunnel = Portal(flow, proxy_host), ProtectedTunnel()
        runner = web.AppRunner(create_app(portal), access_log=None, shutdown_timeout=1)
        watcher = None
        port = None
        try:
            await runner.setup()
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            port = runner.addresses[0][1]
            url = await tunnel.start(
                secure,
                port,
                args.email,
                proxy_host,
                confirmed=args.launch_protected_tunnel,
                ttl=max(1, int(flow.deadline - time.monotonic())),
            )
            portal.set_origin(url)
            await check_unauthenticated_gate(url)
            write_status(
                stage="waiting_for_phone",
                url=url,
                tunnel_active=True,
                expires_at=time.time() + flow.deadline - time.monotonic(),
            )
            print(
                json.dumps(
                    {
                        "stage": "waiting_for_phone",
                        "url": url,
                        "ttl_seconds": int(flow.deadline - time.monotonic()),
                    }
                ),
                flush=True,
            )
            watcher = asyncio.create_task(watch(portal, tunnel))
            await flow.done.wait()
            # Revoke access immediately; briefly let the final response reach the phone.
            await asyncio.sleep(0.4)
        finally:
            flow.closed = True
            tunnel.close()
            await runner.cleanup()
            if watcher:
                watcher.cancel()
                await asyncio.gather(watcher, return_exceptions=True)
            if flow.backend:
                await flow.backend.close()
            write_status(
                stage=flow.stage,
                tunnel_active=False,
                authorized=flow.stage == "complete",
                cleanup_uncertain=bool(getattr(flow.backend, "cleanup_uncertain", False)),
            )
        if getattr(flow.backend, "cleanup_uncertain", False):
            raise TunnelError("Session cleanup uncertain; trial refused")
        if tunnel.process and tunnel.process.poll() is None:
            raise TunnelError("Tunnel still active; trial refused")
        if port is not None:
            with socket.socket() as probe:
                probe.settimeout(1)
                if probe.connect_ex(("127.0.0.1", port)) == 0:
                    raise TunnelError("Portal still listening; trial refused")
        if flow.stage != "complete":
            print(json.dumps({"stage": "closed", "authorized": False}), flush=True)
            return
        with profile.open("x", encoding="utf-8") as output:
            output.write(profile_text(vault))
        from dotenv import dotenv_values

        from .main import telegram_command

        config = Config.from_env(dotenv_values(profile))
        trial = SimpleNamespace(
            command="monitor",
            seconds=args.trial_seconds,
            output=str(ROOT / "data" / "remote-trial-report.json"),
        )
        write_status(stage="read_only_trial", tunnel_active=False, authorized=True)
        await telegram_command(trial, config)
        with Store(config.database) as db:
            snapshots = [
                json.loads(row[0]) for row in db.db.execute("SELECT payload FROM snapshots")
            ]
        summary = {
            "snapshot_count": len(snapshots),
            "owner_statuses": dict(Counter(s["owner"]["status"] for s in snapshots)),
            "crafted_snapshots": sum(s["crafted"] and not s["burned"] for s in snapshots),
            "exact_craft_latency": None,
            "global_recall": None,
        }
        (ROOT / "data" / "remote-inspection-summary.json").write_text(
            json.dumps(summary, indent=2), encoding="utf-8"
        )
        write_status(stage="trial_finished", tunnel_active=False, authorized=True, **summary)
        print(json.dumps({"stage": "trial_finished", **summary}), flush=True)


def main():
    parser = argparse.ArgumentParser(description="Temporary protected mobile Telegram onboarding")
    parser.add_argument(
        "--launch-protected-tunnel",
        action="store_true",
        help="Use ONLY after explicit user approval of Cloudflare/email access",
    )
    parser.add_argument("--email", default="", help="One exact recipient; never a wildcard/domain")
    parser.add_argument("--ttl", type=int, default=900)
    parser.add_argument("--trial-seconds", type=int, default=600)
    parser.add_argument(
        "--local-api-config",
        help="Optional path to your own existing app config; read locally after phone consent",
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.CRITICAL)
    for name in ("telethon", "aiohttp", "aiohttp.access", "aiohttp.server"):
        logging.getLogger(name).setLevel(logging.CRITICAL)
    try:
        asyncio.run(setup(args))
    except (ValueError, OSError, TimeoutError):
        print(json.dumps({"stage": "closed", "error": "setup_failed_no_insecure_fallback"}))
        raise SystemExit(2) from None
    except KeyboardInterrupt:
        raise SystemExit(130) from None


if __name__ == "__main__":
    main()
