"""Reference cron schedule evaluator under explicit DST policies.

The evaluator enumerates candidate *local wall times* from calendar dates,
resolves each against the IANA timezone database, applies the configured
DST policy, and emits strictly increasing, deduplicated UTC instants.

Because enumeration is driven by calendar dates (not by stepping from the
previous fire time), pathological folds and gaps cannot cause infinite loops
or duplicate firings.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from .dst import get_zone, resolve_wall_time
from .model import (
    AuditReport,
    CronExpression,
    Fire,
    Hazard,
    HazardKind,
    InvalidRangeError,
    LimitExceededError,
    Policy,
    ScheduleSpec,
    WallKind,
    WallTimeResolution,
    as_utc,
)
from .parser import parse_cron

UTC = timezone.utc
MAX_DAYS_PER_WINDOW = 3660  # 10 years
MAX_FIRES = 250_000
_DATE_MARGIN = timedelta(days=2)


@dataclass(frozen=True)
class EvaluationResult:
    fires: tuple[Fire, ...]
    hazards: tuple[Hazard, ...]


class ReferenceSchedule:
    """Deterministic cron schedule oracle for one expression, zone, and policy."""

    def __init__(self, spec: ScheduleSpec) -> None:
        self.spec = spec
        self.expression: CronExpression = parse_cron(spec.expression, dom_dow_mode=spec.dom_dow_mode)
        self.zone = get_zone(spec.timezone)
        self.policy = spec.policy

    def between(
        self,
        start: datetime,
        end: datetime,
        *,
        inclusive_end: bool = False,
        collect_hazards: bool = True,
    ) -> EvaluationResult:
        """Evaluate all firings in `[start, end)` (or `[start, end]`).

        Both bounds must be timezone-aware; `start` must not exceed `end`.
        """
        start_u, end_u = as_utc(start), as_utc(end)
        if start_u > end_u:
            raise InvalidRangeError("start must be <= end")
        if (end_u - start_u).days > MAX_DAYS_PER_WINDOW:
            raise InvalidRangeError(
                f"evaluation window exceeds {MAX_DAYS_PER_WINDOW} days; split into smaller windows"
            )
        return _evaluate(self, start_u, end_u, inclusive_end=inclusive_end, collect_hazards=collect_hazards)

    def next_after(self, instant: datetime, count: int = 1) -> list[Fire]:
        """Return the next `count` strictly-future firings after `instant` (UTC)."""
        if count < 1 or count > 10_000:
            raise InvalidRangeError("count must be between 1 and 10000")
        origin = as_utc(instant)
        found: list[Fire] = []
        cursor = origin
        for _ in range(40):  # at most 40 * 31 days ~= 3.4 years
            window_end = cursor + timedelta(days=31)
            result = _evaluate(self, cursor, window_end, inclusive_end=False, collect_hazards=False)
            for fire in result.fires:
                if fire.utc > origin:
                    found.append(fire)
                    if len(found) == count:
                        return found
            cursor = window_end
        raise LimitExceededError(f"could not find {count} firings within ~3.4 years")


def audit(
    specs: list[ScheduleSpec],
    start: datetime,
    end: datetime,
    *,
    inclusive_end: bool = False,
    include_fires: bool = False,
) -> AuditReport:
    """Audit one or more schedules for DST hazards over a UTC window."""
    start_u, end_u = as_utc(start), as_utc(end)
    if start_u > end_u:
        raise InvalidRangeError("start must be <= end")
    report = AuditReport(start=start_u, end=end_u, specs=list(specs))
    seen: set[tuple[object, ...]] = set()
    seen_specs: set[tuple[object, ...]] = set()
    for spec in specs:
        spec_key = (spec.expression, spec.timezone, spec.policy.gap.value,
                    spec.policy.fold.value, spec.dom_dow_mode, spec.label, spec.source)
        if spec_key in seen_specs:
            continue
        seen_specs.add(spec_key)
        result = _evaluate(ReferenceSchedule(spec), start_u, end_u,
                           inclusive_end=inclusive_end, collect_hazards=True)
        for hazard in result.hazards:
            key = (hazard.kind, hazard.expression, hazard.zone, hazard.source_wall,
                   hazard.transition_utc, hazard.source, hazard.label)
            if key not in seen:
                seen.add(key)
                report.hazards.append(hazard)
        report.fire_count += len(result.fires)
        if include_fires:
            report.fires.extend(result.fires)
    report.fires.sort(key=lambda f: f.utc)
    return report


def _candidate_wall_times(expr: CronExpression, date: datetime):
    for hour in sorted(expr.hours):
        for minute in sorted(expr.minutes):
            yield date.replace(hour=hour, minute=minute, second=0, microsecond=0)


def _evaluate(
    schedule: ReferenceSchedule,
    start_u: datetime,
    end_u: datetime,
    *,
    inclusive_end: bool,
    collect_hazards: bool,
) -> EvaluationResult:
    spec = schedule.spec
    expr = schedule.expression
    policy = schedule.policy

    local_start = start_u.astimezone(schedule.zone) - _DATE_MARGIN
    local_end = end_u.astimezone(schedule.zone) + _DATE_MARGIN

    fires: list[Fire] = []
    hazards: list[Hazard] = []
    days = 0
    current = local_start.date()
    last = local_end.date()

    while current <= last:
        days += 1
        if days > MAX_DAYS_PER_WINDOW:
            raise LimitExceededError("date enumeration exceeded safety limit")
        date_naive = datetime(current.year, current.month, current.day)
        if expr.matches_date(date_naive):
            for wall in _candidate_wall_times(expr, date_naive):
                if len(fires) > MAX_FIRES:
                    raise LimitExceededError(f"more than {MAX_FIRES} firings; narrow the window")
                res = resolve_wall_time(wall, spec.timezone)
                for fire in _resolve_fire(res, spec, policy, collect_hazards):
                    if fire.utc < start_u:
                        continue
                    if inclusive_end:
                        if fire.utc > end_u:
                            continue
                    elif fire.utc >= end_u:
                        continue
                    fires.append(fire)
                if collect_hazards:
                    hazard = _resolve_hazard(res, spec, policy)
                    if hazard is not None and _hazard_in_window(
                        hazard, start_u, end_u, inclusive_end=inclusive_end
                    ):
                        hazards.append(hazard)
        current += timedelta(days=1)

    # Deduplicate by UTC instant (policy 'both' produces distinct instants, but
    # defensive deduplication guarantees strict monotonicity for all inputs).
    unique: dict[datetime, Fire] = {}
    for fire in fires:
        unique.setdefault(fire.utc, fire)
    ordered = tuple(unique[k] for k in sorted(unique))
    return EvaluationResult(fires=ordered, hazards=tuple(hazards))


def _hazard_in_window(
    hazard: Hazard,
    start_u: datetime,
    end_u: datetime,
    *,
    inclusive_end: bool,
) -> bool:
    """Keep only hazards whose transition, chosen instants, or shifted fire is in-window."""
    def inside(u: datetime) -> bool:
        return start_u <= u <= end_u if inclusive_end else start_u <= u < end_u

    if hazard.transition_utc is not None and inside(hazard.transition_utc):
        return True
    if any(inside(i) for i in hazard.instants):
        return True
    if hazard.kind == HazardKind.GAP_SKIP and hazard.shift is not None:
        replacement = resolve_wall_time(hazard.source_wall + hazard.shift, hazard.zone)
        if replacement.kind == WallKind.UNAMBIGUOUS and inside(replacement.instants[0].astimezone(UTC)):
            return True
    return False


def _resolve_fire(
    res: WallTimeResolution,
    spec: ScheduleSpec,
    policy: Policy,
    collect_hazards: bool,
) -> list[Fire]:
    if res.kind == WallKind.UNAMBIGUOUS:
        instant = res.instants[0]
        return [Fire(
            utc=instant.astimezone(UTC),
            local=instant,
            wall=instant.astimezone(get_zone(spec.timezone)).replace(tzinfo=None),
            kind=WallKind.UNAMBIGUOUS,
            source_wall=res.wall,
            label=spec.label,
            source=spec.source,
        )]

    if res.kind == WallKind.GAP:
        if policy.gap.value == "skip" or res.gap_duration is None:
            return []
        shifted = res.wall + res.gap_duration
        replacement = resolve_wall_time(shifted, spec.timezone)
        if replacement.kind != WallKind.UNAMBIGUOUS:
            # Extremely rare: a second transition immediately after the first.
            return []
        instant = replacement.instants[0]
        return [Fire(
            utc=instant.astimezone(UTC),
            local=instant.astimezone(get_zone(spec.timezone)),
            wall=shifted,
            kind=WallKind.GAP,
            source_wall=res.wall,
            hazard=HazardKind.GAP_SHIFT,
            shifted_by=res.gap_duration,
            label=spec.label,
            source=spec.source,
        )]

    # Fold
    chosen: tuple[datetime, ...]
    if policy.fold.value == "first":
        chosen = (res.instants[0],)
    elif policy.fold.value == "last":
        chosen = (res.instants[-1],)
    else:
        chosen = res.instants
    hazard_kind = {
        "first": HazardKind.FOLD_FIRST,
        "last": HazardKind.FOLD_LAST,
        "both": HazardKind.FOLD_DOUBLE_FIRE,
    }[policy.fold.value]
    return [Fire(
        utc=instant.astimezone(UTC),
        local=instant,
        wall=res.wall,
        kind=WallKind.FOLD,
        source_wall=res.wall,
        hazard=hazard_kind,
        label=spec.label,
        source=spec.source,
    ) for instant in chosen]


def _resolve_hazard(
    res: WallTimeResolution,
    spec: ScheduleSpec,
    policy: Policy,
) -> Hazard | None:
    if res.kind == WallKind.GAP:
        assert res.gap_duration is not None and res.transition_utc is not None
        minutes = int(res.gap_duration.total_seconds() // 60)
        gap_label = f"{minutes}-minute" if minutes % 60 else f"{minutes // 60}-hour"
        if policy.gap.value == "skip":
            kind = HazardKind.GAP_SKIP
            shifted = res.wall + res.gap_duration
            message = (
                f"{res.wall.isoformat(timespec='seconds')} does not exist in "
                f"{spec.timezone} ({gap_label} gap at {res.transition_utc.isoformat()}); "
                f"policy gap='skip' drops this firing. Use gap='shift' to fire at "
                f"{shifted.strftime('%H:%M')} local or move the schedule outside the gap."
            )
            instants: tuple[datetime, ...] = ()
            shift = None
        else:
            kind = HazardKind.GAP_SHIFT
            shifted_instant = res.wall + res.gap_duration
            message = (
                f"{res.wall.isoformat(timespec='seconds')} does not exist in "
                f"{spec.timezone} ({gap_label} gap); policy gap='shift' moves the "
                f"firing to {shifted_instant.strftime('%H:%M')} local."
            )
            replacement = resolve_wall_time(shifted_instant, spec.timezone)
            instants = (
                (replacement.instants[0].astimezone(UTC),)
                if replacement.kind == WallKind.UNAMBIGUOUS
                else ()
            )
            shift = res.gap_duration
        return Hazard(
            kind=kind,
            expression=spec.expression,
            zone=spec.timezone,
            source_wall=res.wall,
            source=spec.source,
            label=spec.label,
            policy=policy,
            instants=instants,
            shift=shift,
            transition_utc=res.transition_utc,
            message=message,
        )

    if res.kind == WallKind.FOLD:
        first_u, second_u = (i.astimezone(UTC) for i in res.instants)
        kind = {
            "first": HazardKind.FOLD_FIRST,
            "last": HazardKind.FOLD_LAST,
            "both": HazardKind.FOLD_DOUBLE_FIRE,
        }[policy.fold.value]
        chosen = {
            "first": (first_u,),
            "last": (second_u,),
            "both": (first_u, second_u),
        }[policy.fold.value]
        message = (
            f"{res.wall.isoformat(timespec='seconds')} occurs twice in {spec.timezone} "
            f"({first_u.isoformat()} and {second_u.isoformat()}); "
            f"policy fold='{policy.fold.value}' selects {', '.join(i.isoformat() for i in chosen)}."
        )
        return Hazard(
            kind=kind,
            expression=spec.expression,
            zone=spec.timezone,
            source_wall=res.wall,
            source=spec.source,
            label=spec.label,
            policy=policy,
            instants=chosen,
            transition_utc=res.transition_utc,
            message=message,
        )
    return None
