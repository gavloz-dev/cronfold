# Changelog

All notable changes to this project are documented here. The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- An optional APScheduler 4.x differential adapter that reports native `CronTrigger` instants and per-case errors without translating DST policies.

## [0.1.1] - 2026-12-25

### Fixed

- Declare `tzdata>=2024.1` as a Windows-only runtime dependency so a plain `pip install cronfold` provides an IANA timezone database on Windows (which does not ship one); POSIX installs still have zero runtime dependencies.

## [0.1.0] - 2026-12-24

### Added

- Normative DST semantics specification ([SPEC.md](SPEC.md)) with explicit `gap` (`skip`, `shift`) and `fold` (`first`, `last`, `both`) policies.
- PEP 495 wall-time classification against IANA `zoneinfo`, including 60-minute, 30-minute, and 24-hour transitions; binary-search transition detection.
- Strict 5-field Vixie/POSIX cron parser with aliases, names, `0`/`7` Sunday normalization, and `dom_dow_mode` (`or`/`and`).
- Deterministic reference oracle (`ReferenceSchedule.between`, `next_after`) and `audit()` with strictly monotonic, deduplicated UTC instants.
- Schedule discovery for JSON, crontab, GitHub Actions workflow YAML, and Kubernetes CronJob YAML.
- 34-case declarative conformance corpus generated and cross-validated by an independent minute-scanning oracle (`tools/build_corpus.py`).
- Language-agnostic JSON-lines conformance harness (`cronfold conformance`), reference adapter template, and `croniter` differential adapter.
- CLI with `check`, `next`, `explain`, and `conformance` subcommands; text, JSON, JUnit XML, and SARIF 2.1.0 outputs.
- Safety limits, structured errors, security threat model (`SECURITY.md`), CI, and 113 tests with 93% measured branch coverage.

### Known limitations

- Narrow line-oriented YAML discovery (not a general YAML parser).
- Minute-precision cron only; no `@reboot`, seconds fields, or non-IANA fixed offsets.
- No job execution or scheduler runtime.
