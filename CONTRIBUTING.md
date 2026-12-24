# Contributing to cronfold

Thanks for helping make cron scheduling safer. This project is small by design; clear, well-tested changes are welcome.

## Getting started

```bash
python -m pip install -e ".[dev]"
python -m coverage erase
python -m coverage run -m pytest -q
python -m coverage combine
python -m coverage report -m
python -m cronfold conformance --self-check
python -m cronfold conformance --adapter "python adapters/reference_adapter.py"
```

CI requires **>= 90% branch coverage**, a clean `ruff check`, and a passing corpus self-check.

## Where to contribute

- **Adapters**: the highest-value contribution is an adapter for a real cron scheduler (APScheduler, node-cron, croniter, Quartz, systemd timers, etc.). See [docs/PROTOCOL.md](docs/PROTOCOL.md) and `adapters/croniter_adapter.py`. Adapters must report the scheduler's real behavior, not work around divergences.
- **Corpus cases**: add reproducible cases with real DST transitions, especially non-1-hour gaps/folds, southern hemisphere zones, and historical transitions. Regenerate with `python tools/build_corpus.py` and verify both `conformance --self-check` and `conformance --adapter ".../reference_adapter.py"`.
- **Discovery formats**: support for additional schedule formats is welcome, provided parsing is dependency-free and fails with actionable errors on unsupported syntax.
- **Bug reports**: include the cron expression, IANA timezone, start/end UTC window, policy, expected instants, and actual instants. A minimal reproducer is ideal.

## Pull request checklist

- [ ] Tests added for new behavior and failure paths
- [ ] `pytest` and `coverage report` pass (>= 90%)
- [ ] `ruff check .` passes
- [ ] Docs/SPEC.md/CHANGELOG.md updated if semantics changed
- [ ] No secrets, credentials, or personal data in commits
- [ ] Commit messages describe *why*, not just *what*

## Code of conduct

All participants are expected to follow [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).

## License

By contributing, you agree that your contributions are licensed under the MIT License.
