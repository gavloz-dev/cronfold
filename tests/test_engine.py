"""Unit and integration tests for the reference schedule evaluator."""

from datetime import datetime, timedelta, timezone

import pytest

from cronfold import (
    HazardKind,
    InvalidRangeError,
    LimitExceededError,
    Policy,
    ReferenceSchedule,
    ScheduleSpec,
    WallKind,
    audit,
)

UTC = timezone.utc


def utc(y, m, d, H=0, M=0):
    return datetime(y, m, d, H, M, tzinfo=UTC)


def test_gap_skip_drops_nonexistent_fire():
    spec = ScheduleSpec("30 2 * * *", "America/New_York")
    res = ReferenceSchedule(spec).between(utc(2026, 3, 8), utc(2026, 3, 10))
    assert [f.utc for f in res.fires] == [utc(2026, 3, 9, 6, 30)]
    assert len(res.hazards) == 1
    assert res.hazards[0].kind == HazardKind.GAP_SKIP
    assert res.hazards[0].instants == ()


def test_gap_shift_preserves_minute_for_1h_and_30m_gaps():
    spec = ScheduleSpec("30 2 * * *", "America/New_York", Policy(gap="shift"))
    res = ReferenceSchedule(spec).between(utc(2026, 3, 8), utc(2026, 3, 9))
    assert [f.utc for f in res.fires] == [utc(2026, 3, 8, 7, 30)]
    fire = res.fires[0]
    assert fire.kind == WallKind.GAP
    assert fire.hazard == HazardKind.GAP_SHIFT
    assert fire.wall == datetime(2026, 3, 8, 3, 30)
    assert fire.source_wall == datetime(2026, 3, 8, 2, 30)
    assert fire.shifted_by == timedelta(hours=1)
    assert fire.local.utcoffset() == timedelta(hours=-4)

    lh = ScheduleSpec("15 2 * * *", "Australia/Lord_Howe", Policy(gap="shift"))
    lh_res = ReferenceSchedule(lh).between(utc(2026, 10, 3, 14), utc(2026, 10, 4, 16))
    assert utc(2026, 10, 3, 15, 45) in [f.utc for f in lh_res.fires]


def test_fold_policies_first_last_both():
    window = (utc(2026, 11, 1), utc(2026, 11, 2))
    expected = {
        "first": [utc(2026, 11, 1, 5, 30)],
        "last": [utc(2026, 11, 1, 6, 30)],
        "both": [utc(2026, 11, 1, 5, 30), utc(2026, 11, 1, 6, 30)],
    }
    hazard_kinds = {
        "first": HazardKind.FOLD_FIRST,
        "last": HazardKind.FOLD_LAST,
        "both": HazardKind.FOLD_DOUBLE_FIRE,
    }
    for fold, instants in expected.items():
        spec = ScheduleSpec("30 1 * * *", "America/New_York", Policy(fold=fold))
        res = ReferenceSchedule(spec).between(*window)
        assert [f.utc for f in res.fires] == instants
        assert res.hazards[0].kind == hazard_kinds[fold]
        assert all(f.hazard == hazard_kinds[fold] for f in res.fires)


def test_between_inclusive_end_and_window_boundaries():
    spec = ScheduleSpec("0 * * * *", "UTC")
    exclusive = ReferenceSchedule(spec).between(utc(2026, 1, 1), utc(2026, 1, 1, 2))
    inclusive = ReferenceSchedule(spec).between(utc(2026, 1, 1), utc(2026, 1, 1, 2), inclusive_end=True)
    assert len(exclusive.fires) == 2
    assert len(inclusive.fires) == 3


def test_next_after_is_strictly_future_and_monotonic():
    spec = ScheduleSpec("30 1 * * *", "America/New_York", Policy(fold="both"))
    fires = ReferenceSchedule(spec).next_after(utc(2026, 11, 1, 5, 0), 4)
    assert [f.utc for f in fires] == [
        utc(2026, 11, 1, 5, 30),
        utc(2026, 11, 1, 6, 30),
        utc(2026, 11, 2, 6, 30),
        utc(2026, 11, 3, 6, 30),
    ]


def test_audit_deduplicates_hazards_and_counts_fires():
    spec = ScheduleSpec("30 2 * * *", "America/New_York", label="nightly", source="crontab:4")
    report = audit([spec, spec], utc(2026, 3, 1), utc(2026, 3, 10), include_fires=True)
    assert len(report.hazards) == 1
    assert report.hazards[0].label == "nightly"
    assert report.fire_count == len(report.fires) == 8
    assert report.hazards_by_kind() == {"gap_skip": 1}
    assert not report.ok
    assert report.to_dict()["fire_count"] == 8


def test_hazard_window_filter():
    spec = ScheduleSpec("30 2 * * *", "America/New_York", Policy(gap="shift"))
    far = audit([spec], utc(2026, 3, 1), utc(2026, 3, 2))
    assert far.ok
    narrow = audit([spec], utc(2026, 3, 8, 7, 15), utc(2026, 3, 8, 7, 45))
    assert len(narrow.hazards) == 1
    assert narrow.fire_count == 1


def test_negative_and_limit_errors():
    spec = ScheduleSpec("* * * * *", "UTC")
    schedule = ReferenceSchedule(spec)
    with pytest.raises(InvalidRangeError, match="start must be <= end"):
        schedule.between(utc(2026, 1, 2), utc(2026, 1, 1))
    with pytest.raises(InvalidRangeError, match="naive"):
        schedule.between(datetime(2026, 1, 1), utc(2026, 1, 2))
    with pytest.raises(InvalidRangeError, match="exceeds"):
        schedule.between(utc(2026, 1, 1), utc(2037, 1, 1))
    with pytest.raises(InvalidRangeError, match="count"):
        schedule.next_after(utc(2026, 1, 1), 0)
    with pytest.raises(InvalidRangeError, match="count"):
        schedule.next_after(utc(2026, 1, 1), 10001)
    with pytest.raises(LimitExceededError):
        audit([ScheduleSpec("* * * * *", "UTC")], utc(2026, 1, 1), utc(2030, 1, 1))
    assert audit([ScheduleSpec("0 0 30 2 *", "UTC")], utc(2026, 1, 1), utc(2026, 12, 31)).ok
    with pytest.raises(InvalidRangeError):
        audit([], utc(2026, 1, 2), utc(2026, 1, 1))
