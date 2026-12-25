"""Conformance adapter for APScheduler 4.x (https://github.com/agronholm/apscheduler).

Requires: pip install APScheduler==4.0.0a6

Call the stateful public CronTrigger directly, without running a scheduler or
translating cronfold's gap, fold, or DOM/DOW policies. Observed divergences
(including unsupported cron aliases) are intentional differential results.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from apscheduler.triggers.cron import CronTrigger

MAX_FIRINGS = 10000


def utc_timestamp(value: str) -> datetime:
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.utcoffset() is None:
        raise ValueError("start/end must include explicit offsets")
    return stamp.astimezone(timezone.utc)


def expand(req: dict) -> list[str]:
    if req["cmd"] != "expand":
        raise ValueError("unsupported command; expected expand")
    tz = ZoneInfo(req["timezone"])
    start = utc_timestamp(req["start"])
    end = utc_timestamp(req["end"])
    if start > end:
        raise ValueError("start must be <= end")
    trigger = CronTrigger.from_crontab(req["expression"], start_time=start.astimezone(tz), timezone=tz)
    instants: list[str] = []
    previous: datetime | None = None
    if start == end:
        return instants
    while True:
        observed = trigger.next()
        if observed is None:
            return instants
        if observed.utcoffset() is None:
            raise ValueError("native CronTrigger returned a naive timestamp")
        utc = observed.astimezone(timezone.utc)
        if utc >= end:
            return instants
        if utc < start or (previous is not None and utc <= previous):
            raise ValueError("native CronTrigger returned a timestamp before start or did not advance")
        if len(instants) >= MAX_FIRINGS:
            raise ValueError(f"adapter firing limit exceeded ({MAX_FIRINGS})")
        instants.append(utc.isoformat().replace("+00:00", "Z"))
        previous = utc


def main() -> int:
    for line in sys.stdin:
        if not line.strip():
            continue
        request_id = ""
        try:
            req = json.loads(line)
            if not isinstance(req, dict) or not isinstance(req.get("id"), str):
                raise TypeError("request must be an object with a string id")
            request_id = req["id"]
            resp = {"id": request_id, "instants": expand(req)}
        except Exception as exc:  # noqa: BLE001 - protocol requires error response
            resp = {"id": request_id, "error": f"{type(exc).__name__}: {exc}"}
        sys.stdout.write(json.dumps(resp, separators=(",", ":")) + "\n")
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
