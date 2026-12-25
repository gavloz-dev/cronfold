#!/usr/bin/env python3
"""Reference JSON-lines conformance adapter backed by cronfold itself.

Use as a template for adapters in other languages. See docs/PROTOCOL.md.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone

from cronfold import Policy, ReferenceSchedule, ScheduleSpec


def main() -> int:
    for line in sys.stdin:
        if not line.strip():
            continue
        req = json.loads(line)
        try:
            spec = ScheduleSpec(
                expression=req["expression"],
                timezone=req["timezone"],
                policy=Policy.from_dict(req.get("policy")),
                dom_dow_mode=req.get("dom_dow_mode", "or"),
            )
            start = datetime.fromisoformat(req["start"].replace("Z", "+00:00"))
            end = datetime.fromisoformat(req["end"].replace("Z", "+00:00"))
            if start.tzinfo is None or end.tzinfo is None:
                raise ValueError("start/end must include explicit offsets")
            fires = ReferenceSchedule(spec).between(start, end, collect_hazards=False).fires
            resp = {
                "id": req["id"],
                "instants": [f.utc.astimezone(timezone.utc).isoformat().replace("+00:00", "Z") for f in fires],
            }
        except Exception as exc:  # noqa: BLE001 - protocol requires error response
            resp = {"id": req.get("id", ""), "error": f"{type(exc).__name__}: {exc}"}
        sys.stdout.write(json.dumps(resp, separators=(",", ":")) + "\n")
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
