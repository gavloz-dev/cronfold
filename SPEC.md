# cronfold Specification v0.1

This document defines the normative semantics of `cronfold` and the expected behavior of conforming cron schedule evaluators.

## 1. Terms

- **Wall time** `w`: a naive local calendar datetime (`YYYY-MM-DD HH:MM`), interpreted in an IANA timezone `Z`.
- **UTC instant** `u`: a timezone-aware datetime normalized to `UTC`.
- **Offset transition**: a point in UTC time at which the UTC offset of `Z` changes.
- **Gap**: a wall time `w` that no UTC instant in `Z` maps to (spring-forward, or date-line skip).
- **Fold**: a wall time `w` that two distinct UTC instants in `Z` map to (fall-back).

## 2. Wall-time classification (PEP 495)

Given naive `w` and zone `Z`:

1. Form `d0 = w.replace(tzinfo=Z, fold=0)` and `d1 = w.replace(tzinfo=Z, fold=1)`.
2. Convert both to UTC: `u0`, `u1`, and round-trip each back to naive wall times `r0`, `r1`.
3. If `u0 == u1` and `r0 == r1 == w`: `w` is **UNAMBIGUOUS** with one instant `u0`.
4. If `u0 != u1` and `r0 == r1 == w`: `w` is a **FOLD** with two instants sorted ascending `(min(u0, u1), max(u0, u1))`.
5. If `u0 != u1`, `u0.utcoffset() < u1.utcoffset()`, and neither round-trip equals `w`: `w` is a **GAP** with duration `delta = u1.utcoffset() - u0.utcoffset()`.
6. Any other combination is a `TimeResolutionError`.

The UTC transition instant `t` is found by binary search over the interval between `u0` and `u1` for the first UTC second where the offset equals the post-transition offset.

For a **GAP**, the skipped UTC interval is `[t, t + delta)`.
For a **FOLD**, letting `d = offset_before - offset_after > 0`, the repeated UTC interval is `[t - d, t + d)`.

This classification handles 60-minute, 30-minute, and 24-hour transitions without heuristics tied to a particular DST rule.

## 3. Cron expression grammar

An expression is five whitespace-separated fields:

| Field | Range | Names |
| --- | --- | --- |
| minute | 0–59 | — |
| hour | 0–23 | — |
| day-of-month | 1–31 | — |
| month | 1–12 | `JAN`…`DEC` |
| day-of-week | 0–7 (0 and 7 both Sunday) | `SUN`…`SAT` |

Each field is a comma-separated list of items:

- `*` — every value in range
- `a` — single value
- `a-b` — inclusive range (`a <= b` required)
- `*/n` — every `n`-th value from the field minimum
- `a-b/n` — every `n`-th value from `a` through `b`
- `a/n` — every `n`-th value from `a` through the field maximum

`n >= 1`. Duplicate values are collapsed to a set.

Aliases: `@yearly`/`@annually` = `0 0 1 1 *`, `@monthly` = `0 0 1 * *`, `@weekly` = `0 0 * * 0`, `@daily`/`@midnight` = `0 0 * * *`, `@hourly` = `0 * * * *`.

Unsupported syntax must be rejected with `CronSyntaxError`: 6/7-field expressions, seconds, `@reboot`, `?`, `L`, `W`, `#`, descending ranges, out-of-range values, environment assignments.

### Day-of-month / day-of-week combination

Let `D` be the day-of-month field and `W` the day-of-week field, and let `D_all`, `W_all` be their full ranges.

- In `"and"` mode, a date matches iff `day ∈ D` **and** `weekday ∈ W`.
- In `"or"` mode (Vixie/POSIX, the default):
  - if both `D` and `W` are restricted: match iff `day ∈ D` **or** `weekday ∈ W`;
  - if only `D` is restricted: match iff `day ∈ D`;
  - if only `W` is restricted: match iff `weekday ∈ W`;
  - if neither is restricted: every date matches.

## 4. Schedule evaluation

Given `(expression E, timezone Z, Policy P)` and a UTC window `[start, end)` (or `[start, end]` when `inclusive_end=True`):

1. Enumerate local calendar dates covering `[start - 2 days, end + 2 days]` in `Z`. The 2-day margin ensures shifted or repeated instants near window bounds are considered.
2. For each date matching `E`'s date rules, enumerate candidate wall times `w = date at (hour, minute)` for `hour ∈ E.hours`, `minute ∈ E.minutes`, in ascending order.
3. Classify `w` in `Z` per §2 and resolve via policy `P` (§5).
4. Keep resolved `Fire` records whose `utc` lies inside the window.
5. Deduplicate by `utc` and sort strictly ascending.

Evaluation is driven by calendar dates, **not** by stepping from the previous fire time. This guarantees termination and strict monotonicity even across pathological folds and gaps.

## 5. Policies

### Gap policy

- `gap="skip"` (default): emit no fire; record a `gap_skip` hazard with `instants=()` and `transition_utc=t`.
- `gap="shift"`: let `w' = w + delta` (local wall time shifted by the exact gap duration). Resolve `w'` in `Z`; if it is UNAMBIGUOUS, emit one fire at that instant with `wall=w'`, `source_wall=w`, `shifted_by=delta`, and hazard `gap_shift`. If `w'` is not unambiguous (a second transition immediately follows), emit no fire and record `gap_shift` with `instants=()`.

**Rationale for exact-duration shift:** a 60-minute gap moves `02:30` to `03:30` (preserving `:30`), and a 30-minute gap moves `02:15` to `02:45`. Snapping to the transition boundary (`03:00` / `02:30`) loses the minute field, a common source of drift.

### Fold policy

- `fold="first"` (default): emit one fire at the earlier instant; hazard `fold_first`.
- `fold="last"`: emit one fire at the later instant; hazard `fold_last`.
- `fold="both"`: emit two fires at both distinct instants; hazard `fold_double_fire`.

Each hazard carries `source_wall`, `policy`, `transition_utc`, selected `instants`, and a human-readable `message`.

### Hazard window membership

A hazard is reported for a window iff its `transition_utc`, any of its selected `instants`, or (for `gap_skip`) the instant that `gap="shift"` would have produced lies inside the window. This prevents unrelated transitions from being reported while still surfacing a skipped/ shifted firing inside a narrow window.

## 6. Conformance protocol

Implementations are tested by an executable adapter that reads one JSON request per line from stdin and emits one JSON response per line on stdout. See [docs/PROTOCOL.md](docs/PROTOCOL.md).

A case passes iff the set of sorted, deduplicated UTC instants reported by the adapter equals the canonical expected set computed by the reference oracle and cross-validated by an independent minute-scanning generator (`tools/build_corpus.py`).

## 7. Safety limits

| Limit | Value |
| --- | --- |
| Evaluation window | 10 years (3660 days) |
| Firings per evaluation | 250,000 |
| `next_after` count | 1–10,000 |
| `next_after` search span | ~3.4 years (40 × 31-day windows) |
| Adapter timeout | 30 seconds (configurable) |
| Adapter stdout | 8 MiB |

Exceeding a limit raises `InvalidRangeError` or `LimitExceededError` rather than hanging or exhausting memory.
