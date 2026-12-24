"""Public data model for cronfold.

All instants are timezone-aware `datetime` objects. Wall times are naive
`datetime` objects interpreted in a specific IANA timezone via `ZoneInfo`.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Literal

UTC_EPOCH = datetime(1970, 1, 1)


class CronfoldError(Exception):
    """Base error for all cronfold failures."""


class CronSyntaxError(CronfoldError, ValueError):
    """A cron expression or schedule definition is invalid."""


class InvalidTimezoneError(CronfoldError, ValueError):
    """A timezone name cannot be resolved from the IANA database."""


class InvalidRangeError(CronfoldError, ValueError):
    """An input range, horizon, or limit is invalid."""


class TimeResolutionError(CronfoldError):
    """A local wall time could not be classified against the timezone database."""


class LimitExceededError(CronfoldError):
    """A safety limit was reached while expanding a schedule."""


class AdapterError(CronfoldError):
    """An external conformance adapter failed or produced invalid output."""


class GapPolicy(str, Enum):
    """What to do when a cron wall time falls in a spring-forward DST gap."""

    SKIP = "skip"
    SHIFT = "shift"


class FoldPolicy(str, Enum):
    """What to do when a cron wall time falls in a fall-back DST fold."""

    FIRST = "first"
    LAST = "last"
    BOTH = "both"


@dataclass(frozen=True)
class Policy:
    """Explicit semantics for DST gaps and folds.

    `gap="skip"` drops nonexistent wall times.
    `gap="shift"` moves a nonexistent wall time forward by the exact gap
    duration (e.g. 02:30 -> 03:30 for a 60-minute gap; 02:15 -> 02:45 for
    a 30-minute gap).
    `fold="first"` selects the earlier UTC instant (fold=0).
    `fold="last"` selects the later UTC instant (fold=1).
    `fold="both"` fires at both distinct UTC instants.
    """

    gap: GapPolicy = GapPolicy.SKIP
    fold: FoldPolicy = FoldPolicy.FIRST

    def __post_init__(self) -> None:
        if not isinstance(self.gap, GapPolicy):
            object.__setattr__(self, "gap", GapPolicy(self.gap))
        if not isinstance(self.fold, FoldPolicy):
            object.__setattr__(self, "fold", FoldPolicy(self.fold))

    def to_dict(self) -> dict[str, str]:
        return {"gap": self.gap.value, "fold": self.fold.value}

    @classmethod
    def from_dict(cls, data: dict[str, str] | None) -> Policy:
        if not data:
            return cls()
        return cls(gap=data.get("gap", "skip"), fold=data.get("fold", "first"))  # type: ignore[arg-type]


DEFAULT_POLICY = Policy()


class WallKind(str, Enum):
    UNAMBIGUOUS = "unambiguous"
    GAP = "gap"
    FOLD = "fold"


@dataclass(frozen=True)
class WallTimeResolution:
    """Resolution of a naive local wall time in a specific IANA zone."""

    wall: datetime
    zone: str
    kind: WallKind
    instants: tuple[datetime, ...]
    offset_before: timedelta | None = None
    offset_after: timedelta | None = None
    transition_utc: datetime | None = None
    gap_duration: timedelta | None = None


class HazardKind(str, Enum):
    GAP_SKIP = "gap_skip"
    GAP_SHIFT = "gap_shift"
    FOLD_FIRST = "fold_first"
    FOLD_LAST = "fold_last"
    FOLD_DOUBLE_FIRE = "fold_double_fire"


@dataclass(frozen=True)
class Fire:
    """One scheduled firing, in both UTC and the schedule's local zone."""

    utc: datetime
    local: datetime
    wall: datetime
    kind: WallKind
    source_wall: datetime
    hazard: HazardKind | None = None
    shifted_by: timedelta | None = None
    label: str | None = None
    source: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "utc": _iso(self.utc),
            "local": _iso(self.local),
            "wall": self.wall.isoformat(timespec="seconds"),
            "kind": self.kind.value,
            "source_wall": self.source_wall.isoformat(timespec="seconds"),
            "hazard": self.hazard.value if self.hazard else None,
            "shifted_by_seconds": int(self.shifted_by.total_seconds()) if self.shifted_by else None,
            "label": self.label,
            "source": self.source,
        }


@dataclass(frozen=True)
class Hazard:
    """A DST-related event encountered while evaluating a schedule."""

    kind: HazardKind
    expression: str
    zone: str
    source_wall: datetime
    source: str | None = None
    label: str | None = None
    policy: Policy = DEFAULT_POLICY
    instants: tuple[datetime, ...] = ()
    shift: timedelta | None = None
    transition_utc: datetime | None = None
    message: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "kind": self.kind.value,
            "expression": self.expression,
            "zone": self.zone,
            "source_wall": self.source_wall.isoformat(timespec="seconds"),
            "source": self.source,
            "label": self.label,
            "policy": self.policy.to_dict(),
            "instants": [_iso(i) for i in self.instants],
            "shift_seconds": int(self.shift.total_seconds()) if self.shift else None,
            "transition_utc": _iso(self.transition_utc) if self.transition_utc else None,
            "message": self.message,
        }


@dataclass(frozen=True)
class CronExpression:
    """A parsed 5-field Vixie/POSIX cron expression."""

    raw: str
    minutes: frozenset[int]
    hours: frozenset[int]
    days_of_month: frozenset[int]
    months: frozenset[int]
    days_of_week: frozenset[int]
    dom_dow_mode: Literal["or", "and"] = "or"

    def matches_date(self, date: datetime) -> bool:
        """Return whether the calendar date matches DOM/DOW rules."""
        if date.month not in self.months:
            return False
        monthday = frozenset({date.day})
        weekday = frozenset({(date.weekday() + 1) % 7})  # Python Mon=0 -> cron Sun=0
        dom_match = bool(monthday & self.days_of_month)
        dow_match = bool(weekday & self.days_of_week)
        if self.dom_dow_mode == "and":
            return dom_match and dow_match
        # Vixie/POSIX: if either field is restricted, the match is an OR.
        dom_restricted = self.days_of_month != frozenset(range(1, 32))
        dow_restricted = self.days_of_week != frozenset(range(7))
        if dom_restricted and dow_restricted:
            return dom_match or dow_match
        if dom_restricted:
            return dom_match
        if dow_restricted:
            return dow_match
        return True


@dataclass(frozen=True)
class ScheduleSpec:
    """A single cron schedule bound to an IANA timezone."""

    expression: str
    timezone: str = "UTC"
    policy: Policy = DEFAULT_POLICY
    label: str | None = None
    source: str | None = None
    dom_dow_mode: Literal["or", "and"] = "or"

    def __post_init__(self) -> None:
        if not isinstance(self.policy, Policy):
            object.__setattr__(self, "policy", Policy.from_dict(self.policy))  # type: ignore[arg-type]


@dataclass
class AuditReport:
    """Result of auditing one or more schedules over a UTC time window."""

    start: datetime
    end: datetime
    hazards: list[Hazard] = field(default_factory=list)
    specs: list[ScheduleSpec] = field(default_factory=list)
    fires: list[Fire] = field(default_factory=list)
    fire_count: int = 0

    @property
    def ok(self) -> bool:
        return not self.hazards

    def hazards_by_kind(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for h in self.hazards:
            counts[h.kind.value] = counts.get(h.kind.value, 0) + 1
        return counts

    def to_dict(self) -> dict[str, object]:
        return {
            "start": _iso(self.start),
            "end": _iso(self.end),
            "ok": self.ok,
            "hazards": [h.to_dict() for h in self.hazards],
            "fire_count": self.fire_count,
            "specs": [
                {
                    "expression": s.expression,
                    "timezone": s.timezone,
                    "policy": s.policy.to_dict(),
                    "label": s.label,
                    "source": s.source,
                    "dom_dow_mode": s.dom_dow_mode,
                }
                for s in self.specs
            ],
        }


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def as_utc(dt: datetime) -> datetime:
    """Validate that `dt` is aware and return it normalized to UTC."""
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise InvalidRangeError("datetimes must be timezone-aware; naive datetimes are ambiguous")
    return dt.astimezone(timezone.utc)


def iter_dates(start: datetime, end: datetime) -> Iterable[datetime]:
    """Yield naive midnights from `start.date()` through `end.date()` inclusive."""
    cur = start.date()
    last = end.date()
    while cur <= last:
        yield datetime(cur.year, cur.month, cur.day)
        cur += timedelta(days=1)
