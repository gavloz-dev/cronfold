# Conformance adapter protocol (v1)

An adapter is an executable command (with arguments) that communicates over stdin/stdout using newline-delimited JSON (JSON Lines).

## Request

One JSON object per line:

```json
{
  "id": "ny-gap-shift",
  "cmd": "expand",
  "expression": "30 2 * * *",
  "timezone": "America/New_York",
  "start": "2026-03-08T00:00:00Z",
  "end": "2026-03-09T08:00:00Z",
  "policy": {"gap": "shift", "fold": "first"},
  "dom_dow_mode": "or"
}
```

- `start` is inclusive, `end` is exclusive.
- Timestamps are ISO-8601 with an explicit offset (usually `Z`).
- `policy.gap` is `"skip"` or `"shift"`; `policy.fold` is `"first"`, `"last"`, or `"both"`.
- `dom_dow_mode` is `"or"` (Vixie/POSIX) or `"and"`.

## Response

One JSON object per line, in any order, with a matching `id`:

```json
{"id": "ny-gap-shift", "instants": ["2026-03-08T07:30:00Z", "2026-03-09T06:30:00Z"]}
```

If the expression or policy is unsupported, emit an `error` string instead of `instants`:

```json
{"id": "impossible-date", "error": "CroniterBadDateError: failed to find next date"}
```

## Evaluation rules

- `instants` must be a JSON array of ISO-8601 timestamp strings with explicit offsets.
- Instants are normalized to UTC, deduplicated, and sorted before comparison.
- A case **passes** iff the normalized set equals the canonical expected set.
- Missing responses, malformed JSON, non-string instants, and `error` responses are counted as `errors` (not `failures`).
- A nonzero exit code, timeout (default 30 s), or stdout larger than 8 MiB aborts the run with `AdapterError`.
- Stderr is captured only for error messages; adapters should not write protocol data to stderr.

## Reference implementation

See `adapters/reference_adapter.py` for a complete Python template using `cronfold` itself, and `adapters/croniter_adapter.py` for a differential adapter wrapping a third-party scheduler.
