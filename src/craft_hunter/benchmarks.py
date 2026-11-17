import json
import math
import os
import statistics
import tempfile
import time
import tracemalloc
from dataclasses import replace
from pathlib import Path

from .engine import Engine
from .models import Gift
from .storage import Store


def process_memory():
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("page_faults", wintypes.DWORD)] + [
                (field, ctypes.c_size_t)
                for field in (
                    "peak",
                    "current",
                    "quota_peak_paged",
                    "quota_paged",
                    "quota_peak_nonpaged",
                    "quota_nonpaged",
                    "pagefile",
                    "peak_pagefile",
                )
            ]

        counters = Counters()
        counters.cb = ctypes.sizeof(counters)
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        psapi.GetProcessMemoryInfo.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(Counters),
            wintypes.DWORD,
        ]
        if not psapi.GetProcessMemoryInfo(
            kernel.GetCurrentProcess(), ctypes.byref(counters), counters.cb
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        peak = counters.peak
        source = "Windows GetProcessMemoryInfo for actual interpreter"
    else:
        import resource
        import sys

        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        peak *= 1 if sys.platform == "darwin" else 1024
        source = "getrusage RUSAGE_SELF"
    return {"pid": os.getpid(), "peak_working_set_bytes": peak, "source": source}


def summarize(values):
    values = sorted(v for v in values if v is not None and math.isfinite(v) and v >= 0)

    def percentile(q):
        index = (len(values) - 1) * q
        lower = int(index)
        return values[lower] + (values[min(lower + 1, len(values) - 1)] - values[lower]) * (
            index - lower
        )

    return {
        "n": len(values),
        "min": min(values) if values else None,
        "max": max(values) if values else None,
        "mean": statistics.mean(values) if values else None,
        "p50": percentile(0.5) if len(values) >= 20 else None,
        "p90": percentile(0.9) if len(values) >= 100 else None,
        "p95": percentile(0.95) if len(values) >= 100 else None,
    }


def report(store, *, scope="lifetime"):
    """Keep one measurement scope for counts, errors and derived rates."""
    if scope not in {"lifetime", "run"}:
        raise ValueError("Unknown report scope")
    start, end = store.get_state("run_start"), store.get_state("run_end")
    valid_window = (
        type(start) in (int, float)
        and type(end) in (int, float)
        and math.isfinite(start)
        and math.isfinite(end)
        and 0 <= start <= end
    )
    if scope == "run" and not valid_window:
        raise ValueError("A completed run window is required")
    events = store.events()
    if scope == "run":
        events = [e for e in events if start <= e["detected_at"] <= end]
    confirmed = [
        e for e in events if e["kind"] in {"confirmed_service_event", "confirmed_transition"}
    ]
    requests = list(
        store.db.execute(
            "SELECT * FROM requests WHERE at>=? AND at<=?"
            if scope == "run"
            else "SELECT * FROM requests",
            (start, end) if scope == "run" else (),
        )
    )
    duration = end - start if valid_window else None
    owner_count = sum(
        json.loads(e["payload"])["owner"]["status"].startswith("public_id") for e in confirmed
    )
    result = {
        "metrics_scope": scope,
        "observation_window": {"start": start, "end": end} if scope == "run" else None,
        "confirmed_events": len(confirmed),
        "all_observation_events": len(events),
        "historical_crafted": sum(e["kind"] == "historical_crafted" for e in events),
        "request_count": len(requests),
        "owner_id_available": owner_count,
        "owner_id_fraction": owner_count / len(confirmed) if confirmed else None,
        "requests_per_detection": len(requests) / len(confirmed) if confirmed else None,
        "error_fraction": (
            sum(r["status"] != "ok" for r in requests) / len(requests) if requests else None
        ),
        "global_recall": None,
        "false_positive_fraction": None,
        "duplicate_notifications": None,
        "craft_to_detection": None,
        "note": "No independent craft-time/coverage/delivery ground truth supplied",
        "last_run_seconds": duration,
        "event_rate_per_hour": None,
        "request_rtt_seconds": summarize([r["seconds"] for r in requests]),
        "polling_windows_seconds": summarize(
            [
                e["window_end"] - e["window_start"]
                for e in confirmed
                if e["window_start"] is not None
            ]
        ),
    }
    if scope == "run" and duration and duration > 0:
        result["event_rate_per_hour"] = (
            sum(start <= e["detected_at"] <= end for e in confirmed) / duration * 3600
        )
    for key, field in (
        ("verification_after_detection", "verified_at"),
        ("owner_after_detection", "owner_resolved_at"),
        ("notification_after_detection", "notification_sent_at"),
    ):
        result[key] = summarize(
            [e[field] - e["detected_at"] for e in confirmed if e[field] is not None]
        )
    return result


def evaluate_reference(store, reference):
    """Evaluate a user-supplied independent sample, never an inferred global ground truth."""
    start, end = float(reference["start"]), float(reference["end"])
    if not math.isfinite(start) or not math.isfinite(end) or end <= start:
        raise ValueError("Invalid reference observation window")
    known = reference["crafts"]
    if not isinstance(known, list) or not known:
        raise ValueError("Reference must contain independently evidenced crafts")
    for craft in known:
        timestamp = float(craft["craft_time"])
        if not math.isfinite(timestamp) or not start <= timestamp <= end or not craft["evidence"]:
            raise ValueError("Reference craft needs a time in the window and independent evidence")
    observed = [
        e
        for e in store.events()
        if e["kind"] in {"confirmed_transition", "confirmed_service_event"}
        and start <= e["detected_at"] <= end
    ]
    used, detection_delays, notification_delays = set(), [], []
    missed = []
    for craft in sorted(known, key=lambda c: float(c["craft_time"])):
        match = next(
            (
                event
                for event in observed
                if event["event_key"] not in used
                and event["slug"] == craft["slug"]
                and json.loads(event["payload"])["id"] == str(craft["id"])
                and event["detected_at"] >= float(craft["craft_time"])
            ),
            None,
        )
        if match is None:
            missed.append({"slug": craft["slug"], "reason": "no_matching_detection_in_window"})
            continue
        used.add(match["event_key"])
        detection_delays.append(match["detected_at"] - float(craft["craft_time"]))
        if match["notification_sent_at"] is not None:
            notification_delays.append(match["notification_sent_at"] - float(craft["craft_time"]))
    return {
        "reference_crafts": len(known),
        "detected": len(used),
        "missed": len(missed),
        "miss_details": missed,
        "sample_recall": len(used) / len(known),
        "global_recall": None,
        "false_positive_count": len(observed) - len(used)
        if reference.get("exhaustive") is True
        else None,
        "craft_to_detection": summarize(detection_delays),
        "craft_to_notification": summarize(notification_delays),
        "reference_trust": "user-supplied evidence; not verified by this calculation",
        "window_end_censors_late_detections": True,
    }


def local_benchmark(count=1000):
    durations = []
    started, cpu_start = time.monotonic(), time.process_time()
    tracemalloc.start()
    with tempfile.TemporaryDirectory(prefix="craft-hunter-bench-") as folder:
        path = Path(folder) / "synthetic.sqlite3"
        with Store(path) as db:
            engine = Engine(db)
            for i in range(1, count + 1):
                gift = Gift(
                    str(i),
                    "77",
                    "Synthetic",
                    f"Synthetic-{i}",
                    i,
                    False,
                    False,
                    [{"type": "model", "name": "test"}],
                    {"status": "hidden", "contact": "unknown"},
                )
                engine.observe(gift, "synthetic", time.time())
                at = time.perf_counter()
                engine.observe(replace(gift, crafted=True), "synthetic", time.time())
                durations.append(time.perf_counter() - at)
                engine.observe(replace(gift, crafted=True), "synthetic_replay", time.time())
            events_before_restart = db.db.execute(
                "SELECT count(*) FROM events WHERE delivery='pending'"
            ).fetchone()[0]
        with Store(path) as db:
            preserved = db.db.execute(
                "SELECT count(*) FROM events WHERE delivery='pending'"
            ).fetchone()[0]
            size = path.stat().st_size
        _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    elapsed = time.monotonic() - started
    return {
        "type": "synthetic_local_storage_and_engine",
        "not_telegram_latency": True,
        "sample_size": count,
        "events": events_before_restart,
        "events_after_restart": preserved,
        "duplicate_events": preserved - count,
        "elapsed_seconds": elapsed,
        "cpu_seconds": time.process_time() - cpu_start,
        "python_peak_bytes": peak,
        "database_bytes": size,
        "processing_seconds": summarize(durations),
        "simulated_events_per_second": count / elapsed,
        "telegram_requests": 0,
        "global_recall": None,
        "process_memory": process_memory(),
    }
