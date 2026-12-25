#!/usr/bin/env python3
"""Conformance adapter for `croniter` (https://github.com/kiorky/croniter).

Requires: pip install croniter

This adapter exposes croniter's actual DST behaviour without applying any
cronfold policy translation, so conformance failures represent real
divergences between croniter and the cronfold specification.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from croniter import croniter


def main() -> int:
    for line in sys.stdin:
        if not line.strip():
            continue
        req = json.loads(line)
        try:
            tz = ZoneInfo(req["timezone"])
            start = datetime.fromisoformat(req["start"].replace("Z", "+00:00")).astimezone(tz)
            end = datetime.fromisoformat(req["end"].replace("Z", "+00:00"))
            if end.tzinfo is None:
                raise ValueError("end must include explicit offset")
            end_u = end.astimezone(timezone.utc)
            it = croniter(req["expression"], start - timedelta(microseconds=1))
            instants: list[str] = []
            for _ in range(10000):
                nxt = it.get_next(datetime)
                if nxt.tzinfo is None:
                    nxt = nxt.replace(tzinfo=tz)
                u = nxt.astimezone(timezone.utc)
                if u >= end_u:
                    break
                instants.append(u.isoformat().replace("+00:00", "Z"))
            resp = {"id": req["id"], "instants": instants}
        except Exception as exc:  # noqa: BLE001 - protocol requires error response
            resp = {"id": req.get("id", ""), "error": f"{type(exc).__name__}: {exc}"}
        sys.stdout.write(json.dumps(resp, separators=(",", ":")) + "\n")
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
