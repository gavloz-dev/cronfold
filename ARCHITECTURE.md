# Architecture

`cronfold` is organized as a small, layered Python package with no runtime dependencies on POSIX (`tzdata` is a conditional dependency on Windows to supply an IANA timezone database).

```
cronfold/
  model.py        Data model, policies, exceptions, UTC helpers
  parser.py       Strict 5-field Vixie/POSIX cron parser
  dst.py          PEP 495 wall-time classification and transition search
  engine.py       Reference evaluator, audit(), hazard resolution
  discover.py     Schedule discovery (JSON, crontab, narrow YAML)
  conformance.py  JSON-lines adapter runner and corpus loader
  report.py       Text, JSON, JUnit XML, SARIF 2.1.0 renderers
  cli.py          argparse CLI (check, next, explain, conformance)
  cases/*.json    Declarative conformance corpus (34 cases)
adapters/         Reference adapter + croniter differential adapter
tools/            Independent corpus generator (minute-scanning oracle)
tests/            Unit, integration, property/fuzz, negative, and E2E tests
examples/         Sample schedules in four supported formats
```

## Data flow

1. **Input**: `ScheduleSpec(expression, timezone, policy, dom_dow_mode, label, source)` from the API, CLI, or `discover.load_specs`.
2. **Parsing**: `parse_cron` validates syntax and produces a `CronExpression` with `frozenset` values for each field.
3. **Evaluation**: `ReferenceSchedule.between` converts bounds to UTC, walks local calendar dates, enumerates candidate wall times, and calls `resolve_wall_time` for each.
4. **Classification**: `dst.resolve_wall_time` uses PEP 495 `fold=0/1` round-trips to classify UNAMBIGUOUS / GAP / FOLD and binary-searches the UTC transition instant.
5. **Resolution**: `engine._resolve_fire` and `_resolve_hazard` apply the `Policy` to produce `Fire` and `Hazard` records; results are deduplicated by UTC instant and sorted.
6. **Reporting**: `report.py` renders audits as text/JSON/JUnit/SARIF, and conformance results as text/JSON/JUnit.

## Why two independent oracles

`tools/build_corpus.py` generates expected UTC instants by scanning UTC one minute at a time and checking PEP 495 round-trips, then detecting offset transitions and shifting matching gap wall times by the exact gap duration. `engine.ReferenceSchedule` instead enumerates local calendar dates and resolves each candidate wall time directly.

`cronfold conformance --self-check` cross-validates these two algorithms against all 34 corpus cases. Agreement between them reduces the risk that the conformance corpus merely encodes bugs in the reference evaluator.

## Error and safety model

- All public errors inherit `CronfoldError` with specific subclasses for syntax, timezone, range, resolution, limits, and adapters.
- Naive datetimes are rejected at API boundaries (`as_utc`) instead of silently assuming local system time.
- Subprocess adapters receive a minimal environment (`_safe_env`), a bounded timeout, and an 8 MiB stdout cap.
- Discovery caps directory scans at 2,000 files and rejects YAML anchors, aliases, merge keys, and tabs.

## Extending to another scheduler

Write an executable that reads the JSON-lines protocol in [docs/PROTOCOL.md](docs/PROTOCOL.md) and run:

```bash
cronfold conformance --adapter "python adapters/your_adapter.py" --format junit
```

An adapter should expose the scheduler's *actual* behavior rather than silently translating to cronfold policies; divergences are the point of the harness. See `adapters/croniter_adapter.py` for a minimal example.
