import asyncio
import time
from dataclasses import replace

from test_engine import snap

from craft_hunter.config import Config
from craft_hunter.project_notifications import ProjectNotifier


def test_historical_and_unknown_listing_never_touch_a_bot_vault():
    notifier = ProjectNotifier(replace(Config(), bot_vault="must-not-be-opened.dpapi"))
    event = {"kind": "historical_crafted", "detected_at": time.time()}
    assert asyncio.run(notifier(snap(), event))[1] == "historical_signal_filtered"
    event["kind"] = "confirmed_transition"
    assert asyncio.run(notifier(snap(), event))[1] == "craft_owner_or_unlisted_evidence_missing"
