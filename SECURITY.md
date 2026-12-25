# Security Policy

## Supported versions

| Version | Supported |
| --- | --- |
| 0.1.x | Yes |

Report vulnerabilities privately through GitHub Security Advisories for `taraprive/cronfold`, or by contacting the maintainer via GitHub. Please do not open a public issue for an unpatched vulnerability.

## Threat model

`cronfold` is a local library and CLI with **no runtime dependencies on POSIX (only `tzdata` on Windows), no network access, and no credential handling**. Its most security-relevant surface is running untrusted third-party conformance adapters and parsing untrusted schedule files.

| Surface | Threat | Mitigation |
| --- | --- | --- |
| External adapter subprocess | Arbitrary code execution by design (the user supplies the command) | Documented as trusted input; adapter runs with a minimal environment (`PATH`, `SYSTEMROOT`, `HOME`, `USERPROFILE`, `PYTHONPATH`, `NODE_PATH`, `TZ`), a 30 s timeout, and an 8 MiB stdout cap. No secrets are passed explicitly. |
| Adapter output | Giant/malformed output causing memory exhaustion or parser confusion | 8 MiB stdout cap, line-by-line JSON parsing, strict type checks on `id` and `instants`, bounded error message length. |
| Schedule discovery | YAML parser abuse (anchors/aliases/merge keys/billion laughs), path traversal, huge directory trees | Narrow line-oriented YAML extractor; anchors/aliases/merge keys/tabs are rejected; directory scan capped at 2,000 files; files read as UTF-8 text with explicit decode errors. |
| Evaluation | DoS via huge windows or `* * * * *` expansion | 10-year window cap, 250,000-firing cap, 10,000-item `next_after` cap, calendar-date enumeration with safety limit. |
| Timezone database | Invalid zone names | `zoneinfo.ZoneInfo` validation with `InvalidTimezoneError`; no filesystem path interpolation. |
| Dependencies | Vulnerable packages | No runtime dependencies on POSIX; `tzdata>=2024.1` on Windows. Dev dependencies are pinned by lower bounds and checked by CI (`pip-audit`). |

## Secure usage guidance

- Only run `--adapter` commands you trust; adapters execute code with your user privileges.
- When auditing untrusted repositories, pass a specific path rather than a broad directory and review discovered source locations.
- Do not put credentials in cron commands inside audited crontab files; `cronfold` ignores command text but reports source line numbers.

## Disclosure

We aim to acknowledge reports within 7 days and publish a fix or mitigation in a release before public disclosure where feasible.
