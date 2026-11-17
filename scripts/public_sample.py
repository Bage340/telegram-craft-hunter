"""Bounded public-page sample without knowing individual IDs or owners."""

import argparse
import asyncio

from craft_hunter.benchmarks import summarize
from craft_hunter.main import save_json
from craft_hunter.models import validate_slug
from craft_hunter.public import probe

parser = argparse.ArgumentParser()
parser.add_argument("prefix")
parser.add_argument("--start", type=int, required=True)
parser.add_argument("--count", type=int, default=20)
parser.add_argument("--interval", type=float, default=2)
parser.add_argument("--output", default="data/public-sample.json")
args = parser.parse_args()
if not 1 <= args.count <= 100 or not 1 <= args.interval <= 60:
    parser.error("count must be 1..100; interval 1..60 seconds")
slugs = [validate_slug(f"{args.prefix}-{i}") for i in range(args.start, args.start + args.count)]
results = asyncio.run(probe(slugs, interval=args.interval))
save_json(
    args.output,
    {
        "type": "live_public_bounded_range_sample",
        "selection": vars(args),
        "individual_ids_known_before_probe": False,
        "owners_known_before_probe": False,
        "collection_namespace_known": True,
        "samples": results,
        "request_seconds": summarize([r["request_seconds"] for r in results]),
        "confirmed_crafts": 0,
        "craft_to_detection": None,
        "global_recall": None,
    },
)
print(f"Saved {len(results)} real HTTP responses to {args.output}; raw craft status unverified")
