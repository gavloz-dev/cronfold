"""Unit tests for PEP 495 wall-time classification."""

from datetime import datetime, timedelta, timezone

import pytest

from cronfold import (
    InvalidTimezoneError,
    TimeResolutionError,
    WallKind,
    get_zone,
    resolve_wall_time,
)
from cronfold.dst import offset_at, transition_bounds

UTC = timezone.utc


def test_unambiguous_wall_time():
    res = resolve_wall_time(datetime(2026, 6, 15, 12, 0), "America/New_York")
    assert res.kind == WallKind.UNAMBIGUOUS
    assert len(res.instants) == 1
    assert res.instants[0].astimezone(UTC) == datetime(2026, 6, 15, 16, 0, tzinfo=UTC)
    assert res.transition_utc is None
    assert res.gap_duration is None


@pytest.mark.parametrize("zone,wall,expected_delta,expected_transition", [
    ("America/New_York", datetime(2026, 3, 8, 2, 30), timedelta(hours=1), datetime(2026, 3, 8, 7, 0, tzinfo=UTC)),
    ("Europe/Berlin", datetime(2026, 3, 29, 2, 15), timedelta(hours=1), datetime(2026, 3, 29, 1, 0, tzinfo=UTC)),
    ("Australia/Lord_Howe", datetime(2026, 10, 4, 2, 15), timedelta(minutes=30), datetime(2026, 10, 3, 15, 30, tzinfo=UTC)),
    ("Pacific/Apia", datetime(2011, 12, 30, 12, 30), timedelta(hours=24), datetime(2011, 12, 30, 10, 0, tzinfo=UTC)),
])
def test_gap_classification(zone, wall, expected_delta, expected_transition):
    res = resolve_wall_time(wall, zone)
    assert res.kind == WallKind.GAP
    assert res.instants == ()
    assert res.gap_duration == expected_delta
    assert res.transition_utc == expected_transition
    start, end = transition_bounds(res)
    assert start == expected_transition
    assert end == expected_transition + expected_delta


@pytest.mark.parametrize("zone,wall,first,second", [
    ("America/New_York", datetime(2026, 11, 1, 1, 30),
     datetime(2026, 11, 1, 5, 30, tzinfo=UTC), datetime(2026, 11, 1, 6, 30, tzinfo=UTC)),
    ("Europe/London", datetime(2026, 10, 25, 1, 30),
     datetime(2026, 10, 25, 0, 30, tzinfo=UTC), datetime(2026, 10, 25, 1, 30, tzinfo=UTC)),
    ("Australia/Lord_Howe", datetime(2026, 4, 5, 1, 45),
     datetime(2026, 4, 4, 14, 45, tzinfo=UTC), datetime(2026, 4, 4, 15, 15, tzinfo=UTC)),
])
def test_fold_classification(zone, wall, first, second):
    res = resolve_wall_time(wall, zone)
    assert res.kind == WallKind.FOLD
    assert (res.instants[0].astimezone(UTC), res.instants[1].astimezone(UTC)) == (first, second)
    assert res.offset_before == max(res.offset_before, res.offset_after)
    assert res.offset_after == min(res.offset_before, res.offset_after)
    start, end = transition_bounds(res)
    delta = res.offset_before - res.offset_after
    assert start == res.transition_utc - delta
    assert end == res.transition_utc + delta
    assert start <= first < end and start <= second < end


def test_historical_pre_1970_transition():
    res = resolve_wall_time(datetime(1960, 4, 24, 2, 30), "America/New_York")
    assert res.kind == WallKind.GAP
    assert res.transition_utc == datetime(1960, 4, 24, 7, 0, tzinfo=UTC)


def test_get_zone_cached_and_validated():
    assert get_zone("UTC") is get_zone("UTC")
    with pytest.raises(InvalidTimezoneError):
        get_zone("Mars/Olympus_Mons")
    with pytest.raises(InvalidTimezoneError):
        get_zone("")


def test_reject_aware_wall_time():
    with pytest.raises(TimeResolutionError, match="naive"):
        resolve_wall_time(datetime(2026, 1, 1, tzinfo=UTC), "UTC")


def test_transition_bounds_requires_transition():
    res = resolve_wall_time(datetime(2026, 6, 1), "UTC")
    with pytest.raises(TimeResolutionError):
        transition_bounds(res)


def test_offset_at():
    assert offset_at(datetime(2026, 1, 1, tzinfo=UTC), get_zone("UTC")) == timedelta(0)
