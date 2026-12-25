# cronfold

**Formal DST semantics, a reference oracle, and a cross-implementation conformance harness for cron schedulers.**

Cron expressions specify *local wall-clock times*, but daylight saving time (DST) makes some wall times nonexistent (spring-forward gaps) and others ambiguous (fall-back folds). Different schedulers resolve those cases differently — often in ways that skip jobs, fire them twice, or hang. `cronfold` gives the problem an explicit, testable specification and a language-agnostic harness for measuring conformance.

- **Zero runtime dependencies** (Python 3.10+, standard library `zoneinfo`)
- **PEP 495 exact classification** of wall times against the IANA timezone database
- **Deterministic reference oracle** that enumerates calendar wall times, so pathological gaps/folds cannot cause infinite loops or duplicate firings
- **34-case conformance corpus** covering 1-hour, 30-minute, and 24-hour gaps/folds, half-hour/45-minute offsets, cron field semantics, and window boundaries
- **JSON-lines adapter protocol** — test any scheduler written in any language
- **Machine-readable reports**: text, JSON, JUnit XML, and SARIF 2.1.0

## Why this exists

Real, publicly documented scheduler bugs shows the gap:

| Project | Issue | Failure mode |
| --- | --- | --- |
| APScheduler | [#1183](https://github.com/agronholm/apscheduler/issues/1183), [#1021](https://github.com/agronholm/apscheduler/issues/1021), [#1200](https://github.com/agronholm/apscheduler/issues/1200), [#120](https://github.com/agronholm/apscheduler/issues/120) | Infinite loop during fall-back, duplicate fire, undefined DST semantics |
| node-cron | [#625](https://github.com/node-cron/node-cron/issues/625), [#637](https://github.com/node-cron/node-cron/issues/637), [#624](https://github.com/node-cron/node-cron/issues/624) | Missed runs after DST, double fire on fall-back, infinite missed-execution loop |
| croniter | verified locally against 8.0.1 | `30 2 * * *` in `America/New_York` on 2026-03-08 fires at `03:00-04:00` instead of `03:30-04:00`; `30 1 * * *` on 2026-11-01 double-fires at `05:30Z` and `06:30Z` under default `fold='first'` |

`cronfold` is **not** another cron runner. It is a specification, oracle, and test harness that scheduler maintainers can use to define and verify their DST behavior.

## Install

```bash
pip install git+https://github.com/taraprive/cronfold.git@v0.1.0
# or from a checkout:
pip install -e ".[dev]"
```

On POSIX systems `cronfold` has zero runtime dependencies and uses the system IANA timezone database. On Windows, `tzdata` is installed automatically as a conditional dependency because Windows does not ship an IANA database.

## Quick start

### CLI

```bash
# Audit a single expression over a window (default: 730 days from now)
cronfold check -e '30 2 * * *' --timezone America/New_York \
  --start 2026-03-01T00:00:00Z --end 2026-04-01T00:00:00Z

# Choose explicit DST policies
cronfold check -e '30 2 * * *' --timezone America/New_York --gap shift --fold both

# Audit crontabs, GitHub Actions workflows, Kubernetes CronJobs, or JSON schedules
cronfold check ./examples --start 2026-03-01T00:00:00Z --end 2026-04-01T00:00:00Z \
  --format sarif --fail-on warning

# Compute the next firing instants (UTC + local wall time)
cronfold next '30 1 * * *' --timezone America/New_York \
  --after 2026-11-01T00:00:00Z --count 3 --fold both

# Explain how a specific local wall time is classified
cronfold explain '30 2 * * *' --timezone America/New_York \
  --wall 2026-03-08T02:30:00 --gap shift

# Verify the corpus against the reference oracle
cronfold conformance --self-check

# Test an external scheduler adapter
cronfold conformance --adapter "python adapters/croniter_adapter.py" --format junit
```

Exit codes for `check`: `0` = no hazards at the `--fail-on` level, `1` = hazards found, `2` = invalid input.

### Python API

```python
from datetime import datetime, timezone
from cronfold import Policy, ReferenceSchedule, ScheduleSpec, audit

spec = ScheduleSpec(
    expression="30 2 * * *",
    timezone="America/New_York",
    policy=Policy(gap="shift", fold="first"),
)
fires = ReferenceSchedule(spec).next_after(datetime(2026, 3, 7, tzinfo=timezone.utc), 3)
for f in fires:
    print(f.utc.isoformat(), f.wall.isoformat(), f.hazard)

report = audit([spec], datetime(2026, 3, 1, tzinfo=timezone.utc),
               datetime(2026, 4, 1, tzinfo=timezone.utc))
print(report.hazards_by_kind())
```

## Explicit semantics

See [SPEC.md](SPEC.md) for the normative definition. Summary:

| Situation | Policy | Behavior |
| --- | --- | --- |
| Nonexistent wall time (gap) | `gap="skip"` (default) | Drop the firing; report `gap_skip` |
| Nonexistent wall time (gap) | `gap="shift"` | Fire at `wall + gap_duration` (e.g. `02:30 → 03:30` for a 60-minute gap, `02:15 → 02:45` for a 30-minute gap); report `gap_shift` |
| Ambiguous wall time (fold) | `fold="first"` (default) | Fire once at the earlier UTC instant; report `fold_first` |
| Ambiguous wall time (fold) | `fold="last"` | Fire once at the later UTC instant; report `fold_last` |
| Ambiguous wall time (fold) | `fold="both"` | Fire at both distinct UTC instants; report `fold_double_fire` |

Firings are always emitted as **strictly increasing, deduplicated UTC instants**. Both bounds of `between()` are timezone-aware UTC; `start` is inclusive and `end` is exclusive unless `inclusive_end=True`.

### Supported cron syntax

Strict 5-field Vixie/POSIX cron: `*`, `*/n`, `a`, `a-b`, `a-b/n`, `a/n`, and comma-separated lists; three-letter English month/weekday names; `0` and `7` both mean Sunday. Aliases: `@yearly`, `@annually`, `@monthly`, `@weekly`, `@daily`, `@midnight`, `@hourly`. `dom_dow_mode` selects Vixie OR semantics (`"or"`, default) or `"and"`.

Explicitly rejected: 6/7-field expressions, seconds, `@reboot`, `?`, `L`, `W`, `#`, descending ranges, and environment assignments.

## Conformance harness

Adapters speak a small JSON-lines protocol ([docs/PROTOCOL.md](docs/PROTOCOL.md)): one request per line on stdin, one response per line on stdout. This lets maintainers test Python, JavaScript, Go, Rust, or Java schedulers with the same corpus.

Bundled adapters:

- `adapters/reference_adapter.py` — template and sanity check (34/34 pass)
- `adapters/croniter_adapter.py` — exposes real `croniter` 8.0.1 behavior without policy translation
- `adapters/apscheduler_adapter.py` — exposes APScheduler 4.0.0a6 `CronTrigger` results directly, including divergences from cronfold policies

Measured with `croniter 8.0.1` on Python 3.11 (Windows, system tzdata):

```
cronfold conformance --adapter "python adapters/croniter_adapter.py"
Cases: 34 | passed=19 failed=14 errors=1
```

The `error` is `impossible-date` (`0 0 30 2 *`), where `croniter` raises `CroniterBadDateError`. The 14 failures are concrete divergences in gap shifting, fold deduplication, and DOM/DOW AND semantics. Run the command yourself to reproduce; results depend on the installed `croniter` and tzdata versions. Add `--report-only` to print the same summary while exiting `0` (used by CI for informational differential runs).

### APScheduler adapter

For differential testing (the 4.x release used here is an alpha):

```bash
python -m pip install APScheduler==4.0.0a6
cronfold conformance --adapter "python adapters/apscheduler_adapter.py" --report-only
```

The adapter calls `CronTrigger.from_crontab()` and `next()` without starting a
scheduler or running jobs. It reports observed UTC instants over the inclusive
start/exclusive end window, without translating `gap`, `fold`, `dom_dow_mode`,
or cron syntax. Unsupported expressions, nonadvancing results, or more than
10,000 firings produce per-case errors instead of truncated results. An upstream
call that hangs is subject to the existing harness timeout. APScheduler is a
development dependency only, not a cronfold runtime dependency.

Measured on Linux with Python 3.12.16, APScheduler 4.0.0a6, and the system
IANA database 2026c: 23 passed, 9 failed, 2 errors. The two errors are native
rejections of `@daily` and `@hourly`; the failures include gap/fold and DOM/DOW
policy differences. The installed tzdata 2026.6 wheel (IANA 2026f) was not
used by the adapter. On this system the existing corpus self-check also
reports a `havana-fold-both` mismatch (the 2026c oracle reports two instants,
while the stored expectation contains one). That timezone-data difference is
independent of this adapter. Results vary with scheduler and timezone-data
versions.


## Security and limits

See [SECURITY.md](SECURITY.md) for the threat model. In short: adapters run as subprocesses with a minimal environment, a 30-second timeout, and an 8 MiB stdout cap; audit windows are capped at 10 years and 250,000 firings; YAML discovery is deliberately narrow and rejects anchors/aliases/tabs; no network access or secrets are used.

## Development

```bash
python -m pip install -e ".[dev]"
python -m coverage erase
python -m coverage run -m pytest -q
python -m coverage combine
python -m coverage report -m      # 94% measured on 114 tests
python -m cronfold conformance --self-check
python -m cronfold conformance --adapter "python adapters/reference_adapter.py"
```

To regenerate the conformance corpus from its independent minute-scanning oracle:

```bash
python tools/build_corpus.py
```

## Limitations

- Wall-time resolution is second-precision; cron has minute precision, so expressions always land on `:00` seconds.
- YAML discovery is a narrow line-oriented extractor for the common formatting of GitHub Actions workflows and Kubernetes CronJobs, not a general YAML parser.
- Only IANA timezones (via `zoneinfo`) are supported; fixed-offset strings like `UTC+2` are not.
- `cronfold` does not execute jobs, handle `@reboot`, or model leap seconds.
- The conformance corpus is a starting point, not an exhaustive proof of scheduler correctness.

## License

MIT — see [LICENSE](LICENSE).
