"""Enable coverage measurement inside CLI subprocesses when coverage is active."""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def pytest_configure(config) -> None:
    try:
        from coverage import Coverage
    except ImportError:
        return
    if Coverage.current() is None:
        return
    os.environ["COVERAGE_PROCESS_START"] = str(ROOT / "pyproject.toml")
    existing = os.environ.get("PYTHONPATH", "")
    test_dir = str(ROOT / "tests")
    os.environ["PYTHONPATH"] = test_dir + (os.pathsep + existing if existing else "")
