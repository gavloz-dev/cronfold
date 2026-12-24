---
name: Bug report
about: Report incorrect DST classification, evaluation, discovery, or CLI behavior
labels: bug
---

## Reproducer

```python
from datetime import datetime, timezone
from cronfold import Policy, ReferenceSchedule, ScheduleSpec

spec = ScheduleSpec("<expression>", "<IANA timezone>", Policy(gap="...", fold="..."))
start = datetime(2026, 3, 1, tzinfo=timezone.utc)
end = datetime(2026, 4, 1, tzinfo=timezone.utc)
print([f.utc.isoformat() for f in ReferenceSchedule(spec).between(start, end).fires])
```

## Expected UTC instants

## Actual UTC instants

## Environment

- cronfold version:
- Python version:
- OS:
- tzdata source (system or `tzdata` package):
