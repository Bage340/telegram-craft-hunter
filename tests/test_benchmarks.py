from test_engine import snap

from craft_hunter.benchmarks import (
    evaluate_reference,
    local_benchmark,
    process_memory,
    report,
    summarize,
)
from craft_hunter.engine import Engine
from craft_hunter.storage import Store


def test_run_metrics_exclude_previous_runs_and_future_requests(tmp_path):
    from dataclasses import replace

    with Store(tmp_path / "db") as db:
        engine = Engine(db)
        engine.observe(snap(), "scan", 10)
        engine.observe(snap(crafted=True), "scan", 14)
        gift = replace(snap(), id="902", slug="DeskCalendar-10", num=10)
        engine.observe(gift, "scan", 101)
        engine.observe(replace(gift, crafted=True), "scan", 105)
        db.set_state("run_start", 100)
        db.set_state("run_end", 110)
        db.db.executemany(
            "INSERT INTO requests VALUES(?,?,?,?,?)",
            [
                (12, "read", "error", 1, "old"),
                (102, "read", "ok", 0.1, None),
                (200, "read", "error", 2, "future"),
            ],
        )
        db.db.commit()
        metrics = report(db, scope="run")
        assert metrics["metrics_scope"] == "run"
        assert metrics["request_count"] == 1 and metrics["error_fraction"] == 0
        assert metrics["confirmed_events"] == 1 and metrics["event_rate_per_hour"] == 360
        lifetime = report(db)
        assert lifetime["request_count"] == 3 and lifetime["confirmed_events"] == 2
        assert lifetime["event_rate_per_hour"] is None


def test_run_metrics_without_a_completed_window_do_not_fall_back_to_lifetime(tmp_path):
    import pytest

    with Store(tmp_path / "db") as db:
        with pytest.raises(ValueError):
            report(db, scope="run")
        db.set_state("run_start", 110)
        db.set_state("run_end", 100)
        with pytest.raises(ValueError):
            report(db, scope="run")


def test_small_sample_never_invents_craft_latency(tmp_path):
    with Store(tmp_path / "db") as db:
        engine = Engine(db)
        engine.observe(snap(), "scan", 10)
        engine.observe(snap(crafted=True), "scan", 14)
        metrics = report(db)
        assert metrics["confirmed_events"] == 1
        assert metrics["global_recall"] is None
        assert metrics["craft_to_detection"] is None
        assert metrics["verification_after_detection"]["n"] == 1
        assert metrics["verification_after_detection"]["p95"] is None
        assert metrics["duplicate_notifications"] is None
        assert metrics["polling_windows_seconds"]["max"] == 4


def test_tail_percentiles_require_sufficient_sample():
    assert summarize([1, 2, 3])["p90"] is None
    assert summarize(list(range(100)))["p95"] == 94.05


def test_benchmark_counts_all_events_beyond_outbox_batch_limit():
    result = local_benchmark(25)
    assert result["events"] == result["events_after_restart"] == 25
    assert result["duplicate_events"] == 0


def test_os_memory_measurement_is_for_actual_interpreter():
    import os

    result = process_memory()
    assert result["pid"] == os.getpid()
    assert result["peak_working_set_bytes"] > 1_000_000


def test_independent_sample_recall_and_latency_do_not_become_global(tmp_path):
    with Store(tmp_path / "db") as db:
        engine = Engine(db)
        engine.observe(snap(), "scan", 100)
        engine.observe(snap(crafted=True), "scan", 104)
        reference = {
            "start": 100,
            "end": 110,
            "exhaustive": False,
            "crafts": [
                {
                    "id": "901",
                    "slug": "DeskCalendar-9",
                    "craft_time": 102,
                    "evidence": "controlled independent test clock",
                },
                {
                    "id": "902",
                    "slug": "DeskCalendar-10",
                    "craft_time": 103,
                    "evidence": "controlled independent test clock",
                },
            ],
        }
        result = evaluate_reference(db, reference)
        assert result["reference_crafts"] == 2
        assert result["detected"] == 1
        assert result["missed"] == 1
        assert result["sample_recall"] == 0.5
        assert result["global_recall"] is None
        assert result["craft_to_detection"]["mean"] == 2
        assert result["false_positive_count"] is None
