#!/usr/bin/env python3
"""Build the conformance corpus using an independent instant-scanning oracle.

The generator below walks UTC one minute at a time and decides membership from
PEP 495 `fold=0/1` round-trips. This is deliberately a different algorithm from
`cronfold.engine.ReferenceSchedule`, which enumerates local calendar dates.
The `cronfold conformance --self-check` command cross-validates the two.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

UTC = timezone.utc

MONTHS = {n: i for i, n in enumerate(
    ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"), 1)}
DOWS = {n: i for i, n in enumerate(("SUN", "MON", "TUE", "WED", "THU", "FRI", "SAT"))}

ALIASES = {
    "@yearly": "0 0 1 1 *", "@annually": "0 0 1 1 *", "@monthly": "0 0 1 * *",
    "@weekly": "0 0 * * 0", "@daily": "0 0 * * *", "@midnight": "0 0 * * *",
    "@hourly": "0 * * * *",
}


def field(spec: str, lo: int, hi: int, names: dict[str, int] | None = None) -> set[int]:
    def val(tok: str) -> int:
        if names and tok.upper() in names:
            return names[tok.upper()]
        return int(tok)
    out: set[int] = set()
    for part in spec.split(","):
        if "/" in part:
            body, step_s = part.split("/")
            step = int(step_s)
        else:
            body, step = part, 1
        if body == "*":
            a, b = lo, hi
        elif "-" in body:
            a, b = val(body.split("-")[0]), val(body.split("-")[1])
        else:
            a = val(body)
            b = hi if "/" in part else a
        out.update(range(a, b + 1, step))
    return out


def matches(expr: str, wall: datetime, dom_dow_mode: str = "or") -> bool:
    expr = ALIASES.get(expr.strip().lower(), expr.strip())
    m, h, dom, mon, dow = expr.split()
    mins = field(m, 0, 59)
    hrs = field(h, 0, 23)
    doms = field(dom, 1, 31)
    mons = field(mon, 1, 12, MONTHS)
    dows = {0 if d == 7 else d for d in field(dow, 0, 7, DOWS)}
    if wall.month not in mons or wall.minute not in mins or wall.hour not in hrs:
        return False
    dom_hit = wall.day in doms
    dow_hit = ((wall.weekday() + 1) % 7) in dows
    if dom_dow_mode == "and":
        return dom_hit and dow_hit
    dom_restricted = doms != set(range(1, 32))
    dow_restricted = dows != set(range(7))
    if dom_restricted and dow_restricted:
        return dom_hit or dow_hit
    if dom_restricted:
        return dom_hit
    if dow_restricted:
        return dow_hit
    return True


def scan(expr: str, zone: str, start: str, end: str, gap: str = "skip",
         fold: str = "first", dom_dow_mode: str = "or") -> list[str]:
    zi = ZoneInfo(zone)
    cur = datetime.fromisoformat(start.replace("Z", "+00:00")).astimezone(UTC)
    window_start = cur
    stop = datetime.fromisoformat(end.replace("Z", "+00:00")).astimezone(UTC)
    if stop - cur > timedelta(days=40):
        raise ValueError("scan window too large")
    found: set[datetime] = set()
    transitions: list[tuple[datetime, timedelta]] = []
    prev_offset = cur.astimezone(zi).utcoffset()
    while cur < stop:
        local = cur.astimezone(zi)
        offset = local.utcoffset()
        if prev_offset is not None and offset is not None and offset != prev_offset:
            delta = offset - prev_offset
            if delta > timedelta(0):
                transitions.append((cur, delta))
        prev_offset = offset

        wall = local.replace(tzinfo=None, fold=0)
        if matches(expr, wall, dom_dow_mode):
            d0 = wall.replace(tzinfo=zi, fold=0)
            d1 = wall.replace(tzinfo=zi, fold=1)
            u0, u1 = d0.astimezone(UTC), d1.astimezone(UTC)
            if u0 == u1:
                if cur == u0:
                    found.add(u0)
            else:
                r0 = u0.astimezone(zi).replace(tzinfo=None)
                r1 = u1.astimezone(zi).replace(tzinfo=None)
                if r0 == wall and r1 == wall:
                    allowed = {
                        "first": {min(u0, u1)},
                        "last": {max(u0, u1)},
                        "both": {u0, u1},
                    }[fold]
                    if cur in allowed:
                        found.add(cur)
        cur += timedelta(minutes=1)

    if gap == "shift":
        for transition_utc, delta in transitions:
            first_missing = (transition_utc - timedelta(minutes=1)).astimezone(zi).replace(tzinfo=None) + timedelta(minutes=1)
            wall = first_missing
            while wall < first_missing + delta:
                if matches(expr, wall, dom_dow_mode):
                    shifted_utc = wall.replace(tzinfo=zi, fold=0).astimezone(UTC)
                    shifted_wall = shifted_utc.astimezone(zi).replace(tzinfo=None)
                    if shifted_wall == wall + delta and window_start <= shifted_utc < stop:
                        found.add(shifted_utc)
                wall += timedelta(minutes=1)
    return [d.isoformat().replace("+00:00", "Z") for d in sorted(found)]


# (id, expression, timezone, start, end, policy, dom_dow_mode, rationale, tags)
CASES: list[tuple[str, str, str, str, str, dict[str, str], str, str, tuple[str, ...]]] = [
    # --- Spring-forward gaps (1-hour, 30-minute, 24-hour) ---
    ("ny-gap-skip", "30 2 * * *", "America/New_York", "2026-03-08T00:00:00Z", "2026-03-09T08:00:00Z",
     {"gap": "skip", "fold": "first"}, "or",
     "02:30 does not exist on 2026-03-08 in New York; gap='skip' must drop it.", ("gap", "1h")),
    ("ny-gap-shift", "30 2 * * *", "America/New_York", "2026-03-08T00:00:00Z", "2026-03-09T08:00:00Z",
     {"gap": "shift", "fold": "first"}, "or",
     "02:30 shifted by the exact 60-minute gap fires at 03:30-04:00 (07:30Z), not 03:00.",
     ("gap", "1h", "shift")),
    ("berlin-gap-shift", "15 2 * * *", "Europe/Berlin", "2026-03-29T00:00:00Z", "2026-03-30T06:00:00Z",
     {"gap": "shift", "fold": "first"}, "or",
     "Europe/Berlin jumps 02:00->03:00 on 2026-03-29; 02:15 shifts to 03:15+02:00.", ("gap", "shift")),
    ("lord-howe-gap-skip", "15 2 * * *", "Australia/Lord_Howe", "2026-10-03T14:00:00Z", "2026-10-04T16:00:00Z",
     {"gap": "skip", "fold": "first"}, "or",
     "Lord Howe has a 30-minute DST gap (02:00->02:30); 02:15 is nonexistent.", ("gap", "30m")),
    ("lord-howe-gap-shift", "15 2 * * *", "Australia/Lord_Howe", "2026-10-03T14:00:00Z", "2026-10-04T16:00:00Z",
     {"gap": "shift", "fold": "first"}, "or",
     "A 30-minute gap shifts 02:15 to 02:45 local, preserving the :15 minute.", ("gap", "30m", "shift")),
    ("santiago-gap-shift", "45 0 * * *", "America/Santiago", "2026-09-05T03:00:00Z", "2026-09-06T06:00:00Z",
     {"gap": "shift", "fold": "first"}, "or",
     "Chile spring-forward at midnight; 00:45 shifts to 01:45 local.", ("gap", "shift")),
    ("caracas-gap-shift", "30 2 * * *", "America/Caracas", "2016-04-30T06:00:00Z", "2016-05-01T09:00:00Z",
     {"gap": "shift", "fold": "first"}, "or",
     "Venezuela's 30-minute shift on 2016-05-01: 02:30 shifts by 30 minutes.", ("gap", "30m", "historical")),
    ("apia-skipped-day-skip", "30 12 30 12 *", "Pacific/Apia", "2011-12-29T00:00:00Z", "2011-12-31T12:00:00Z",
     {"gap": "skip", "fold": "first"}, "or",
     "Samoa skipped 2011-12-30 entirely when crossing the date line; no fire that day.",
     ("gap", "24h", "historical")),
    ("apia-skipped-day-shift", "30 12 30 12 *", "Pacific/Apia", "2011-12-29T00:00:00Z", "2012-01-01T00:00:00Z",
     {"gap": "shift", "fold": "first"}, "or",
     "24-hour gap shifts 2011-12-30 12:30 to 2011-12-31 12:30 local.", ("gap", "24h", "shift")),

    # --- Fall-back folds (1-hour, 30-minute) ---
    ("ny-fold-first", "30 1 * * *", "America/New_York", "2026-11-01T00:00:00Z", "2026-11-01T12:00:00Z",
     {"gap": "skip", "fold": "first"}, "or",
     "01:30 occurs at 05:30Z (-04:00) and 06:30Z (-05:00); fold='first' picks 05:30Z.", ("fold", "1h")),
    ("ny-fold-last", "30 1 * * *", "America/New_York", "2026-11-01T00:00:00Z", "2026-11-01T12:00:00Z",
     {"gap": "skip", "fold": "last"}, "or",
     "fold='last' picks the second occurrence at 06:30Z (-05:00).", ("fold", "1h")),
    ("ny-fold-both", "30 1 * * *", "America/New_York", "2026-11-01T00:00:00Z", "2026-11-01T12:00:00Z",
     {"gap": "skip", "fold": "both"}, "or",
     "fold='both' emits two distinct UTC instants 05:30Z and 06:30Z.", ("fold", "1h", "double")),
    ("london-fold-both", "30 1 * * *", "Europe/London", "2026-10-25T00:00:00Z", "2026-10-25T03:00:00Z",
     {"gap": "skip", "fold": "both"}, "or",
     "London falls back 02:00->01:00; 01:30 occurs at 00:30Z and 01:30Z.", ("fold", "1h", "double")),
    ("lord-howe-fold-first", "15 1 * * *", "Australia/Lord_Howe", "2026-04-04T13:00:00Z", "2026-04-05T00:00:00Z",
     {"gap": "skip", "fold": "first"}, "or",
     "Lord Howe 30-minute fold repeats 01:30..02:00 local.", ("fold", "30m")),
    ("lord-howe-fold-both", "15 1 * * *", "Australia/Lord_Howe", "2026-04-04T13:00:00Z", "2026-04-05T00:00:00Z",
     {"gap": "skip", "fold": "both"}, "or",
     "Both 30-minute-fold occurrences must be distinct UTC instants.", ("fold", "30m", "double")),
    ("sydney-fold-last", "0 2 * * *", "Australia/Sydney", "2026-04-04T14:00:00Z", "2026-04-05T02:00:00Z",
     {"gap": "skip", "fold": "last"}, "or",
     "Sydney fall-back at 03:00->02:00; fold='last' selects the later 02:00 occurrence.", ("fold", "1h")),
    ("havana-fold-both", "30 0 * * *", "America/Havana", "2026-11-01T03:00:00Z", "2026-11-01T07:00:00Z",
     {"gap": "skip", "fold": "both"}, "or",
     "Cuba falls back at 01:00->00:00, making 00:30 ambiguous.", ("fold", "1h", "double")),

    # --- Cron field semantics (UTC, deterministic) ---
    ("step-minutes", "*/15 * * * *", "UTC", "2026-01-01T00:00:00Z", "2026-01-01T01:00:00Z",
     {"gap": "skip", "fold": "first"}, "or", "*/15 fires at :00, :15, :30, :45.", ("fields",)),
    ("range-and-list", "5,10-12 2 * * *", "UTC", "2026-01-01T00:00:00Z", "2026-01-02T00:00:00Z",
     {"gap": "skip", "fold": "first"}, "or", "Mixed list and inclusive range.", ("fields",)),
    ("range-step", "0 0-12/3 * * *", "UTC", "2026-01-01T00:00:00Z", "2026-01-02T00:00:00Z",
     {"gap": "skip", "fold": "first"}, "or", "Stepped hour range 0,3,6,9,12.", ("fields",)),
    ("month-and-dow-names", "0 12 * JAN,FEB MON-FRI", "UTC", "2026-01-01T00:00:00Z", "2026-01-06T00:00:00Z",
     {"gap": "skip", "fold": "first"}, "or", "Named months and weekdays, Monday-Friday.", ("fields", "names")),
    ("sunday-zero-and-seven", "0 0 * * 0,7", "UTC", "2026-01-04T00:00:00Z", "2026-01-05T00:00:00Z",
     {"gap": "skip", "fold": "first"}, "or", "Both 0 and 7 denote Sunday and must not double-fire.", ("fields", "dedupe")),
    ("dom-dow-or", "0 0 1 * 1", "UTC", "2026-02-01T00:00:00Z", "2026-02-09T00:00:00Z",
     {"gap": "skip", "fold": "first"}, "or", "Vixie/POSIX OR: 1st of month OR any Monday.", ("fields", "dom_dow")),
    ("dom-dow-and", "0 0 1 * 1", "UTC", "2026-02-01T00:00:00Z", "2026-02-09T00:00:00Z",
     {"gap": "skip", "fold": "first"}, "and", "AND mode: only Monday the 1st.", ("fields", "dom_dow")),
    ("alias-daily", "@daily", "UTC", "2026-01-01T00:00:00Z", "2026-01-04T00:00:00Z",
     {"gap": "skip", "fold": "first"}, "or", "@daily equals 0 0 * * *.", ("fields", "alias")),
    ("alias-hourly", "@hourly", "UTC", "2026-01-01T00:00:00Z", "2026-01-01T03:00:00Z",
     {"gap": "skip", "fold": "first"}, "or", "@hourly equals 0 * * * *.", ("fields", "alias")),
    ("impossible-date", "0 0 30 2 *", "UTC", "2026-02-01T00:00:00Z", "2026-03-01T00:00:00Z",
     {"gap": "skip", "fold": "first"}, "or", "Feb 30 never exists; no firings.", ("fields", "empty")),
    ("leap-day", "0 0 29 2 *", "UTC", "2028-02-01T00:00:00Z", "2028-03-01T00:00:00Z",
     {"gap": "skip", "fold": "first"}, "or", "Leap day fires once in 2028.", ("fields", "leap")),

    # --- Non-UTC fixed offsets, southern hemisphere, and boundary windows ---
    ("kolkata-half-hour", "30 2 * * *", "Asia/Kolkata", "2026-03-01T00:00:00Z", "2026-03-02T00:00:00Z",
     {"gap": "skip", "fold": "first"}, "or", "+05:30 offset conversion to UTC (21:00Z previous day).",
     ("offset", "fixed")),
    ("kathmandu-45min", "0 0 * * *", "Asia/Kathmandu", "2026-06-01T00:00:00Z", "2026-06-02T00:00:00Z",
     {"gap": "skip", "fold": "first"}, "or", "+05:45 offset conversion to UTC.", ("offset", "fixed")),
    ("berlin-gap-skip-boundary", "0 2 * * *", "Europe/Berlin", "2026-03-29T00:00:00Z", "2026-03-29T02:00:00Z",
     {"gap": "skip", "fold": "first"}, "or", "Exclusive end boundary: 01:00Z is included, later ones excluded.",
     ("gap", "boundary")),
    ("ny-fold-dedupe", "*/30 1 * * *", "America/New_York", "2026-11-01T04:00:00Z", "2026-11-01T07:00:00Z",
     {"gap": "skip", "fold": "both"}, "or",
     "Fold='both' with 30-minute steps must emit strictly increasing unique UTC instants.",
     ("fold", "double", "dedupe")),
    ("southern-gap", "30 2 * * *", "Australia/Sydney", "2026-10-04T00:00:00Z", "2026-10-05T00:00:00Z",
     {"gap": "shift", "fold": "first"}, "or", "Southern hemisphere spring-forward.", ("gap", "shift")),
    ("apollo-45min-shift-gap", "15 2 * * *", "America/St_Johns", "2026-03-08T03:00:00Z", "2026-03-09T08:00:00Z",
     {"gap": "shift", "fold": "first"}, "or", "Newfoundland (-03:30/-02:30) spring gap.", ("gap", "shift", "offset")),
]


def main() -> None:
    root = Path(__file__).resolve().parents[1] / "cronfold" / "cases"
    root.mkdir(parents=True, exist_ok=True)
    groups: dict[str, list[dict[str, object]]] = {
        "dst_gaps": [], "dst_folds": [], "cron_fields": [], "boundaries": [],
    }
    for cid, expr, zone, start, end, policy, mode, rationale, tags in CASES:
        expect = scan(expr, zone, start, end, policy["gap"], policy["fold"], mode)
        group = ("cron_fields" if "fields" in tags else
                 "dst_folds" if "fold" in tags and "gap" not in tags else
                 "dst_gaps" if "gap" in tags else "boundaries")
        groups[group].append({
            "id": cid,
            "expression": expr,
            "timezone": zone,
            "start": start,
            "end": end,
            "policy": policy,
            "dom_dow_mode": mode,
            "expect": expect,
            "rationale": rationale,
            "tags": list(tags),
        })
    titles = {
        "dst_gaps": "Spring-forward gaps (nonexistent local wall times)",
        "dst_folds": "Fall-back folds (ambiguous local wall times)",
        "cron_fields": "Cron field semantics and aliases",
        "boundaries": "Offsets, hemisphere, and window boundaries",
    }
    for name, cases in groups.items():
        if not cases:
            continue
        doc = {"suite": name, "description": titles[name], "cases": cases}
        (root / f"{name}.json").write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
        print(f"wrote {len(cases):>2} cases -> {root / (name + '.json')}")


if __name__ == "__main__":
    main()
