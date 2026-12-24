"""Strict parser for 5-field Vixie/POSIX cron expressions.

Supported syntax per field:
    *               all values
    */n             every n-th value starting at the field minimum
    a               single value
    a-b             inclusive range
    a-b/n           inclusive range with step
    x,y,z           comma-separated list of any of the above

Month and day-of-week fields additionally accept three-letter English names
(case-insensitive). Day-of-week accepts both 0 and 7 for Sunday.

Unsupported (rejected with actionable errors): 6/7-field expressions, seconds,
`@reboot`, `?`, `L`, `W`, `#`, environment assignments, and wrap-around ranges.
"""

from __future__ import annotations

import re
from typing import Literal

from .model import CronExpression, CronSyntaxError

_MONTH_NAMES = {name: i for i, name in enumerate(
    ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"), 1
)}
_DOW_NAMES = {name: i for i, name in enumerate(
    ("SUN", "MON", "TUE", "WED", "THU", "FRI", "SAT")
)}

_ALIASES: dict[str, str] = {
    "@yearly": "0 0 1 1 *",
    "@annually": "0 0 1 1 *",
    "@monthly": "0 0 1 * *",
    "@weekly": "0 0 * * 0",
    "@daily": "0 0 * * *",
    "@midnight": "0 0 * * *",
    "@hourly": "0 * * * *",
}

_NUMBER = re.compile(r"^\d+$")


def parse_cron(expr: str, *, dom_dow_mode: Literal["or", "and"] = "or") -> CronExpression:
    """Parse a deterministic 5-field cron expression.

    Raises `CronSyntaxError` with a field-specific message on any invalid input.
    """
    if not isinstance(expr, str):
        raise CronSyntaxError("cron expression must be a string")
    if dom_dow_mode not in ("or", "and"):
        raise CronSyntaxError("dom_dow_mode must be 'or' or 'and'")

    text = expr.strip()
    if not text:
        raise CronSyntaxError("cron expression is empty")

    if text.startswith("@"):
        alias = text.lower()
        if alias in _ALIASES:
            text = _ALIASES[alias]
        elif alias == "@reboot":
            raise CronSyntaxError("@reboot is non-deterministic and cannot be expanded")
        else:
            raise CronSyntaxError(f"unknown cron alias {expr!r}")

    fields = text.split()
    if len(fields) != 5:
        raise CronSyntaxError(
            f"expected 5 cron fields (minute hour dom month dow), got {len(fields)}: {expr!r}"
        )

    minute = _parse_field(fields[0], 0, 59, "minute")
    hour = _parse_field(fields[1], 0, 23, "hour")
    dom = _parse_field(fields[2], 1, 31, "day-of-month")
    month = _parse_field(fields[3], 1, 12, "month", _MONTH_NAMES)
    dow = _parse_field(fields[4], 0, 7, "day-of-week", _DOW_NAMES)
    if 7 in dow:
        dow = frozenset((dow - {7}) | {0})

    return CronExpression(
        raw=text,
        minutes=minute,
        hours=hour,
        days_of_month=dom,
        months=month,
        days_of_week=dow,
        dom_dow_mode=dom_dow_mode,
    )


def _parse_field(
    raw: str,
    low: int,
    high: int,
    name: str,
    names: dict[str, int] | None = None,
) -> frozenset[int]:
    result: set[int] = set()
    for part in raw.split(","):
        if not part:
            raise CronSyntaxError(f"empty item in {name} field: {raw!r}")
        result.update(_parse_item(part, low, high, name, names))
    if not result:
        raise CronSyntaxError(f"empty {name} field: {raw!r}")
    return frozenset(result)


def _parse_item(
    item: str,
    low: int,
    high: int,
    name: str,
    names: dict[str, int] | None,
) -> set[int]:
    step = 1
    body = item
    if "/" in item:
        pieces = item.split("/")
        if len(pieces) != 2:
            raise CronSyntaxError(f"invalid step syntax in {name} field: {item!r}")
        body, step_text = pieces
        if not _NUMBER.match(step_text):
            raise CronSyntaxError(f"invalid step {step_text!r} in {name} field")
        step = int(step_text)
        if step < 1:
            raise CronSyntaxError(f"step must be >= 1 in {name} field, got {step}")

    def value(token: str) -> int:
        if names is not None and token.upper() in names:
            return names[token.upper()]
        if not _NUMBER.match(token):
            raise CronSyntaxError(f"invalid value {token!r} in {name} field")
        v = int(token)
        if not (low <= v <= high):
            raise CronSyntaxError(f"value {v} out of range {low}..{high} in {name} field")
        return v

    if body == "*":
        start, end = low, high
    elif "-" in body:
        pieces = body.split("-")
        if len(pieces) != 2:
            raise CronSyntaxError(f"invalid range in {name} field: {body!r}")
        start, end = value(pieces[0]), value(pieces[1])
        if start > end:
            raise CronSyntaxError(f"descending range {body!r} in {name} field is not supported")
    else:
        start = end = value(body)
        if "/" in item:
            # e.g. "5/10" means 5 through the field maximum, every 10.
            end = high

    return set(range(start, end + 1, step))
