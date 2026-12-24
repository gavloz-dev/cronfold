"""Property, fuzz, and cross-algorithm invariant tests."""

import importlib.util
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import available_timezones

import pytest

from cronfold import Policy, ReferenceSchedule, ScheduleSpec, resolve_wall_time
from cronfold.dst import transition_bounds

UTC = timezone.utc
ROOT = Path(__file__).resolve().parents[1]


def _load_scanner():
    spec = importlib.util.spec_from_file_location("build_corpus", ROOT / "tools" / "build_corpus.py")
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


SCANNER = _load_scanner()


def _iso(dt):
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


@pytest.mark.parametrize("zone,wall", [
    ("America/New_York", datetime(2026, 3, 8, 2, 30)),
    ("America/New_York", datetime(2026, 11, 1, 1, 30)),
    ("Europe/Berlin", datetime(2026, 3, 29, 2, 15)),
    ("Europe/London", datetime(2026, 10, 25, 1, 30)),
    ("Australia/Lord_Howe", datetime(2026, 10, 4, 2, 15)),
    ("Australia/Lord_Howe", datetime(2026, 4, 5, 1, 45)),
    ("Pacific/Apia", datetime(2011, 12, 30, 12, 30)),
    ("America/Santiago", datetime(2026, 9, 6, 0, 45)),
    ("America/St_Johns", datetime(2026, 3, 8, 2, 15)),
])
def test_differential_against_independent_scanner_at_transitions(zone, wall):
    res = resolve_wall_time(wall, zone)
    assert res.transition_utc is not None
    t = res.transition_utc
    start = t - timedelta(hours=2)
    end = t + timedelta(hours=26)
    for gap in ("skip", "shift"):
        for fold in ("first", "last", "both"):
            expr = f"{wall.minute} {wall.hour} * * *"
            spec = ScheduleSpec(expr, zone, Policy(gap=gap, fold=fold))
            fires = ReferenceSchedule(spec).between(start, end, collect_hazards=False).fires
            actual = [_iso(f.utc) for f in fires]
            expected = SCANNER.scan(expr, zone, _iso(start), _iso(end), gap, fold)
            assert actual == expected, (zone, wall, gap, fold, actual, expected)
            assert actual == sorted(set(actual))  # strictly increasing, unique UTC instants


def test_all_iana_zones_around_2026_transitions_do_not_crash_or_duplicate():
    zones = sorted(available_timezones())
    assert len(zones) >= 500
    for zone in zones:
        spec = ScheduleSpec("*/20 * * * *", zone, Policy(gap="shift", fold="both"))
        start = datetime(2026, 1, 1, tzinfo=UTC)
        # 6 short windows spanning each calendar quarter; 3 days each.
        for month in (1, 4, 7, 10, 11):
            w_start = start.replace(month=month)
            res = ReferenceSchedule(spec).between(w_start, w_start + timedelta(days=3),
                                                  collect_hazards=False)
            instants = [f.utc for f in res.fires]
            assert instants == sorted(set(instants)), (zone, month)
            assert all(f.local.utcoffset() is not None for f in res.fires)


def test_randomized_expressions_obey_invariants():
    rng = random.Random(20261224)
    zones = ["UTC", "America/New_York", "Europe/Berlin", "Australia/Lord_Howe",
             "Pacific/Apia", "America/Santiago", "Asia/Kathmandu", "America/St_Johns"]
    for _ in range(120):
        expr = (
            f"{rng.choice(['*', '*/15', '0', '30', '5,35', '10-50/20'])} "
            f"{rng.choice(['*', '*/3', '1', '2', '*/2', '23'])} "
            f"{rng.choice(['*', '1', '15', '1,15'])} "
            f"{rng.choice(['*', '3', '10', '11'])} "
            f"{rng.choice(['*', '0', '1', '7', 'MON'])}"
        )
        zone = rng.choice(zones)
        policy = Policy(gap=rng.choice(["skip", "shift"]), fold=rng.choice(["first", "last", "both"]))
        spec = ScheduleSpec(expr, zone, policy, dom_dow_mode=rng.choice(["or", "and"]))
        start = datetime(2026, rng.choice([3, 4, 9, 10, 11]), 1, tzinfo=UTC)
        fires = ReferenceSchedule(spec).between(start, start + timedelta(days=10),
                                                collect_hazards=False).fires
        instants = [f.utc for f in fires]
        assert instants == sorted(set(instants)), (expr, zone, policy)
        assert all(start <= i < start + timedelta(days=10) for i in instants)
        for fire in fires:
            assert fire.local.astimezone(UTC) == fire.utc
            assert fire.utc.astimezone(fire.local.tzinfo).replace(tzinfo=None) == fire.wall


def test_transition_bounds_cover_ambiguous_instants():
    wall = datetime(2026, 11, 1, 1, 30)
    res = resolve_wall_time(wall, "America/New_York")
    start, end = transition_bounds(res)
    assert start == datetime(2026, 11, 1, 5, 0, tzinfo=UTC)
    assert end == datetime(2026, 11, 1, 7, 0, tzinfo=UTC)
    assert all(start <= i.astimezone(UTC) < end for i in res.instants)
