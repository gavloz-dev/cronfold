"""cronfold: formal DST semantics, reference oracle, and conformance harness for cron.

Quick start::

    from cronfold import Policy, ReferenceSchedule, ScheduleSpec, audit
    from datetime import datetime, timezone

    spec = ScheduleSpec("30 2 * * *", "America/New_York", Policy(gap="shift"))
    fires = ReferenceSchedule(spec).next_after(datetime(2026, 3, 1, tzinfo=timezone.utc), 3)
"""

from .conformance import Case, evaluate_adapter, load_corpus, run_reference_selfcheck
from .dst import get_zone, resolve_wall_time
from .engine import ReferenceSchedule, audit
from .model import (
    AdapterError,
    AuditReport,
    CronExpression,
    CronfoldError,
    CronSyntaxError,
    Fire,
    GapPolicy,
    Hazard,
    HazardKind,
    InvalidRangeError,
    InvalidTimezoneError,
    LimitExceededError,
    Policy,
    ScheduleSpec,
    TimeResolutionError,
    WallKind,
    WallTimeResolution,
)
from .parser import parse_cron

__version__ = "0.1.0"

__all__ = [
    "AdapterError",
    "AuditReport",
    "Case",
    "CronExpression",
    "CronSyntaxError",
    "CronfoldError",
    "Fire",
    "GapPolicy",
    "Hazard",
    "HazardKind",
    "InvalidRangeError",
    "InvalidTimezoneError",
    "LimitExceededError",
    "Policy",
    "ReferenceSchedule",
    "ScheduleSpec",
    "TimeResolutionError",
    "WallKind",
    "WallTimeResolution",
    "__version__",
    "audit",
    "evaluate_adapter",
    "get_zone",
    "load_corpus",
    "parse_cron",
    "resolve_wall_time",
    "run_reference_selfcheck",
]
