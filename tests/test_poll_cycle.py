from craft_hunter.scheduler import PollScanner
from craft_hunter.storage import Store


def test_cycle_waits_30_seconds_and_survives_restart(tmp_path):
    path = tmp_path / "db"
    with Store(path) as db:
        s = PollScanner(db, [("Sample", 1, 2)], ["Sample-1"], interval=30)
        assert s.next_slug(100) == "Sample-1"
        assert s.next_slug(102) == "Sample-2"
        assert s.next_slug(104) is None
    with Store(path) as db:
        s = PollScanner(db, [("Sample", 1, 2)], ["Sample-1"], interval=30)
        assert s.next_slug(129) is None
        assert s.next_slug(130) == "Sample-1"


def test_long_cycle_does_not_claim_unachievable_30_second_coverage(tmp_path):
    with Store(tmp_path / "db") as db:
        s = PollScanner(db, [("Sample", 1, 2)], [], interval=30)
        assert s.next_slug(100) == "Sample-1"
        assert s.next_slug(140) == "Sample-2"
        assert s.next_slug(142) is None
        assert s.next_slug(143) == "Sample-1"


def test_not_yet_due_object_is_waited_for_instead_of_skipping_entire_cycle(tmp_path):
    from test_engine import snap

    from craft_hunter.scheduler import PollScanner
    from craft_hunter.storage import Store

    with Store(tmp_path / "db") as db:
        scan = PollScanner(db, [], ["MythMask-1"], interval=30)
        assert scan.next_slug(100) == "MythMask-1"
        from dataclasses import replace

        db.save_observation(replace(snap(), slug="MythMask-1"), 100.2, None, None)
        assert scan.next_slug(102) is None
        assert scan.next_slug(130) is None
        assert scan.next_slug(130.3) == "MythMask-1"
