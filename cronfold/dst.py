"""Exact local wall-time resolution against the IANA timezone database.

The classification below uses the `fold` attribute semantics defined by
PEP 495 and `zoneinfo`:

* `fold=0` and `fold=1` yield distinct UTC instants only when the local wall
  time lies near a UTC offset transition.
* If both instants round-trip back to the same naive wall time, the wall time
  occurs twice (a *fold*, i.e. fall-back).
* If neither round-trips back, the wall time never occurs (a *gap*, i.e.
  spring-forward).

This avoids heuristics based on comparing current/future offsets, and works
for 60-minute, 30-minute, 24-hour, and historical sub-minute transitions.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .model import (
    UTC_EPOCH,
    InvalidTimezoneError,
    TimeResolutionError,
    WallKind,
    WallTimeResolution,
)

UTC = timezone.utc
_MAX_TRANSITION_SEARCH = timedelta(days=3)


@lru_cache(maxsize=512)
def get_zone(name: str) -> ZoneInfo:
    """Resolve an IANA timezone name, raising `InvalidTimezoneError` on failure."""
    if not isinstance(name, str) or not name.strip():
        raise InvalidTimezoneError("timezone must be a non-empty IANA name")
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, KeyError) as exc:
        raise InvalidTimezoneError(f"unknown or invalid timezone {name!r}") from exc


def offset_at(instant: datetime, zone: ZoneInfo) -> timedelta:
    """Return the UTC offset in effect at an aware UTC instant."""
    return instant.astimezone(zone).utcoffset() or timedelta(0)


def resolve_wall_time(wall: datetime, zone_name: str) -> WallTimeResolution:
    """Classify a naive local wall time in `zone_name`.

    Returns a `WallTimeResolution` with 1 instant for UNAMBIGUOUS, 0 for GAP,
    and 2 (earlier UTC first) for FOLD.
    """
    if wall.tzinfo is not None:
        raise TimeResolutionError("wall time must be naive; pass a local datetime without tzinfo")
    zone = get_zone(zone_name)
    dt0 = wall.replace(tzinfo=zone, fold=0)
    dt1 = wall.replace(tzinfo=zone, fold=1)
    u0 = dt0.astimezone(UTC)
    u1 = dt1.astimezone(UTC)
    off0 = dt0.utcoffset() or timedelta(0)
    off1 = dt1.utcoffset() or timedelta(0)

    if u0 == u1:
        roundtrip = u0.astimezone(zone).replace(tzinfo=None)
        if roundtrip != wall:
            raise TimeResolutionError(
                f"unexpected zoneinfo behaviour for {wall.isoformat()} in {zone_name!r}: "
                f"round-trip produced {roundtrip.isoformat()}"
            )
        return WallTimeResolution(
            wall=wall,
            zone=zone_name,
            kind=WallKind.UNAMBIGUOUS,
            instants=(dt0,),
            offset_before=off0,
            offset_after=off0,
        )

    r0 = u0.astimezone(zone).replace(tzinfo=None)
    r1 = u1.astimezone(zone).replace(tzinfo=None)

    if r0 == wall and r1 == wall:
        # Fold: both UTC instants represent the same wall clock reading.
        earlier, later = (dt0, dt1) if u0 < u1 else (dt1, dt0)
        transition = _find_transition_utc(earlier.astimezone(UTC), later.astimezone(UTC), zone)
        return WallTimeResolution(
            wall=wall,
            zone=zone_name,
            kind=WallKind.FOLD,
            instants=(earlier, later),
            offset_before=max(off0, off1),
            offset_after=min(off0, off1),
            transition_utc=transition,
        )

    if off1 > off0:
        # Gap: offset increases, wall clock jumps forward over `wall`.
        transition = _find_transition_utc(min(u0, u1), max(u0, u1), zone)
        return WallTimeResolution(
            wall=wall,
            zone=zone_name,
            kind=WallKind.GAP,
            instants=(),
            offset_before=off0,
            offset_after=off1,
            transition_utc=transition,
            gap_duration=off1 - off0,
        )

    raise TimeResolutionError(
        f"could not classify wall time {wall.isoformat()} in {zone_name!r}: "
        f"offsets {off0} (fold=0) and {off1} (fold=1)"
    )


def _find_transition_utc(lo: datetime, hi: datetime, zone: ZoneInfo) -> datetime:
    """Binary-search the first UTC second at which the zone's offset changes."""
    lo = lo.astimezone(UTC)
    hi = hi.astimezone(UTC)
    if hi < lo:
        lo, hi = hi, lo
    if hi - lo > _MAX_TRANSITION_SEARCH:
        raise TimeResolutionError(
            f"offset transition search window too large: {lo.isoformat()} .. {hi.isoformat()}"
        )
    o_lo = offset_at(lo, zone)
    o_hi = offset_at(hi, zone)
    if o_lo == o_hi:
        raise TimeResolutionError(
            f"no offset change between {lo.isoformat()} and {hi.isoformat()}"
        )
    a = int(lo.timestamp())
    b = int(hi.timestamp())
    while b - a > 1:
        mid = (a + b) // 2
        if offset_at((UTC_EPOCH + timedelta(seconds=mid)).replace(tzinfo=UTC), zone) == o_lo:
            a = mid
        else:
            b = mid
    candidate = (UTC_EPOCH + timedelta(seconds=b)).replace(tzinfo=UTC)
    if offset_at(candidate, zone) == o_hi:
        return candidate
    return (UTC_EPOCH + timedelta(seconds=a)).replace(tzinfo=UTC)


def transition_bounds(resolution: WallTimeResolution) -> tuple[datetime, datetime]:
    """Return the UTC interval `[start, end)` during which the wall time is invalid/ambiguous.

    For a GAP, all UTC instants in this interval correspond to skipped local times.
    For a FOLD, all UTC instants in this interval correspond to repeated local times.
    """
    if resolution.transition_utc is None or resolution.offset_before is None or resolution.offset_after is None:
        raise TimeResolutionError("resolution has no transition information")
    t = resolution.transition_utc
    if resolution.kind == WallKind.GAP:
        return t, t + (resolution.offset_after - resolution.offset_before)
    fold = resolution.offset_before - resolution.offset_after
    return t - fold, t + fold
