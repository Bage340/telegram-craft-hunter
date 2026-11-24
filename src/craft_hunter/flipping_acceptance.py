"""Bounded read-only PAPER market run with per-cycle evidence and resource measurements."""

import argparse
import asyncio
import json
import os
import time
from datetime import UTC, datetime

from .benchmarks import process_memory
from .flipping_scan import run
from .instance import InstanceLock
from .paths import project_root
from .vault import restrict_directory


async def exercise(folder, stream, args):
    started, cpu = time.monotonic(), time.process_time()
    deadline = started + args.seconds

    def remaining():
        return deadline - time.monotonic()

    for index in range(args.catalog_cycles + args.screen_cycles):
        if index:
            if remaining() <= args.interval:
                break
            await asyncio.sleep(args.interval)
        if remaining() <= 0:
            break
        catalog_only = index < args.catalog_cycles
        markets = await run(
            folder,
            markets=("portals", "tonnel", "mrkt"),
            collection=None,
            tonnel_pages=1,
            portals_pages=args.catalog_pages if catalog_only else args.screen_pages,
            listings_only=catalog_only,
            price_update_watch=not args.snapshot_only,
            keep_scanning=lambda: remaining() > 0,
        )
        report = {
            "at": time.time(),
            "cycle": index + 1,
            "listing_only": catalog_only,
            "market_financial_writes": 0,
            "markets": markets,
            "wall_seconds": round(time.monotonic() - started, 3),
            "cpu_seconds": round(time.process_time() - cpu, 3),
            "memory": process_memory(),
        }
        stream.write(json.dumps(report, ensure_ascii=False) + "\n")
        stream.flush()
        os.fsync(stream.fileno())
        portals = markets.get("portals", {})
        print(
            json.dumps(
                {
                    "cycle": index + 1,
                    "status": portals.get("status"),
                    "reason": portals.get("reason"),
                    "collections": portals.get("checked_collections"),
                    "tracked_listings": portals.get("tracked_listings"),
                }
            ),
            flush=True,
        )
        if portals.get("reason") or not portals:
            break


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog-cycles", type=int, default=8, choices=range(21))
    parser.add_argument("--screen-cycles", type=int, default=5, choices=range(21))
    parser.add_argument("--catalog-pages", type=int, default=14, choices=range(1, 21))
    parser.add_argument("--screen-pages", type=int, default=6, choices=range(1, 13))
    parser.add_argument("--snapshot-only", action="store_true")
    parser.add_argument("--interval", type=int, default=30)
    parser.add_argument("--seconds", type=int, default=1200)
    args = parser.parse_args()
    if not 30 <= args.interval <= 900 or not 60 <= args.seconds <= 3600:
        parser.error("Use an interval of 30 to 900 seconds and a duration of 60 to 3600 seconds")
    if not args.catalog_cycles + args.screen_cycles:
        parser.error("At least one cycle required")
    folder = project_root() / "data" / "secure-market"
    restrict_directory(folder)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    path = folder / f"flipping-mvp-acceptance-{stamp}.jsonl"
    with InstanceLock(folder / "v15-scanner.lock"), path.open("x", encoding="utf-8") as stream:
        print(path.name, flush=True)
        asyncio.run(exercise(folder, stream, args))


if __name__ == "__main__":
    main()
