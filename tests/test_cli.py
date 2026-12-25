"""End-to-end CLI tests via subprocess."""

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run_cli(*args):
    return subprocess.run(
        [sys.executable, "-m", "cronfold", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def test_version():
    res = run_cli("--version")
    assert res.returncode == 0
    assert "cronfold 0.1.1" in res.stdout


def test_check_text_json_sarif_junit_and_exit_codes():
    common = [
        "check", "-e", "30 2 * * *", "--timezone", "America/New_York",
        "--start", "2026-03-07T00:00:00Z", "--end", "2026-03-10T00:00:00Z",
    ]
    text = run_cli(*common)
    assert text.returncode == 1  # default --fail-on error
    assert "GAP_SKIP" in text.stdout

    js = run_cli(*common, "--format", "json")
    assert js.returncode == 1
    data = json.loads(js.stdout)
    assert data["hazards"][0]["kind"] == "gap_skip"

    sarif = run_cli(*common, "--format", "sarif")
    assert sarif.returncode == 1
    assert json.loads(sarif.stdout)["version"] == "2.1.0"

    junit = run_cli(*common, "--format", "junit")
    assert junit.returncode == 1
    assert '<failure message=' in junit.stdout

    none = run_cli(*common, "--fail-on", "none")
    assert none.returncode == 0

    clean = run_cli("check", "-e", "0 12 * * *", "--timezone", "UTC",
                    "--start", "2026-01-01T00:00:00Z", "--end", "2026-01-02T00:00:00Z")
    assert clean.returncode == 0
    assert "OK: no DST gap or fold hazards" in clean.stdout


def test_check_warning_fail_on_and_path_discovery(tmp_path):
    p = tmp_path / "schedules.json"
    p.write_text('[{"expression": "30 1 * * *", "timezone": "America/New_York"}]', encoding="utf-8")
    args = ["check", str(p), "--start", "2026-11-01T00:00:00Z", "--end", "2026-11-01T12:00:00Z"]
    default = run_cli(*args)
    assert default.returncode == 0  # fold_first is a warning, not an error
    assert "FOLD_FIRST" in default.stdout
    strict = run_cli(*args, "--fail-on", "warning")
    assert strict.returncode == 1
    both = run_cli(*args, "--fold", "both")
    assert both.returncode == 1
    assert "FOLD_DOUBLE_FIRE" in both.stdout


def test_check_directory_discovery():
    res = run_cli("check", "examples", "--start", "2026-03-01T00:00:00Z",
                  "--end", "2026-04-01T00:00:00Z", "--format", "json")
    assert res.returncode == 0, res.stderr
    data = json.loads(res.stdout)
    assert len(data["specs"]) >= 2


def test_next_text_and_json():
    text = run_cli("next", "30 2 * * *", "--timezone", "America/New_York",
                   "--after", "2026-03-07T00:00:00Z", "--count", "3", "--gap", "shift")
    assert text.returncode == 0
    assert "2026-03-08T07:30:00+00:00" in text.stdout
    assert "[gap_shift]" in text.stdout
    js = run_cli("next", "0 0 * * *", "--after", "2026-01-01T00:00:00Z",
                 "--count", "2", "--format", "json")
    data = json.loads(js.stdout)
    assert len(data) == 2
    assert data[0]["utc"] == "2026-01-02T00:00:00Z"
    assert data[1]["utc"] == "2026-01-03T00:00:00Z"


def test_explain_gap_and_fold():
    gap = run_cli("explain", "30 2 * * *", "--timezone", "America/New_York",
                  "--wall", "2026-03-08T02:30:00", "--gap", "shift", "--format", "json")
    assert gap.returncode == 0
    data = json.loads(gap.stdout)
    assert data["kind"] == "gap"
    assert data["hazard"]["kind"] == "gap_shift"
    assert data["fires"][0]["utc"] == "2026-03-08T07:30:00Z"

    fold = run_cli("explain", "30 1 * * *", "--timezone", "America/New_York",
                   "--wall", "2026-11-01T01:30:00", "--fold", "both", "--format", "json")
    assert fold.returncode == 0
    assert len(json.loads(fold.stdout)["fires"]) == 2

    text = run_cli("explain", "--timezone", "UTC", "--wall", "2026-06-01T12:00:00")
    assert text.returncode == 0
    assert "unambiguous" in text.stdout


def test_conformance_self_check_and_reference_adapter():
    self_check = run_cli("conformance", "--self-check")
    assert self_check.returncode == 0
    assert "failed=0 errors=0" in self_check.stdout
    ref = run_cli("conformance", "--adapter", f"{sys.executable} adapters/reference_adapter.py")
    assert ref.returncode == 0
    junit = run_cli("conformance", "--self-check", "--format", "junit")
    assert junit.returncode == 0
    assert "<testsuites " in junit.stdout


def test_conformance_report_only():
    strict = run_cli("conformance", "--adapter", f"{sys.executable} adapters/croniter_adapter.py")
    assert strict.returncode == 1
    informational = run_cli(
        "conformance", "--adapter", f"{sys.executable} adapters/croniter_adapter.py",
        "--report-only", "--format", "json",
    )
    assert informational.returncode == 0
    summary = json.loads(informational.stdout)
    assert summary["failed"] > 0
    assert summary["failed"] + summary["passed"] + summary["errors"] == 34


def test_cli_error_paths():
    cases = [
        (["check"], 2, "no schedules found"),
        (["check", "-e", "bad", "--start", "2026-01-01T00:00:00Z"], 2, "expected 5 cron fields"),
        (["check", "-e", "* * * * *", "--timezone", "Invalid/Zone"], 2, "unknown or invalid timezone"),
        (["check", "-e", "* * * * *", "--start", "2026-01-01T00:00:00"], 2, "must include an explicit"),
        (["next", "* * * * *", "--after", "bad"], 2, "invalid ISO-8601"),
        (["explain", "--timezone", "UTC", "--wall", "2026-01-01T00:00:00Z"], 2, "naive local wall time"),
        (["explain", "--timezone", "UTC", "--wall", "not-a-date"], 2, "invalid naive local wall time"),
        (["conformance"], 2, "provide --adapter COMMAND or --self-check"),
    ]
    for args, code, expected in cases:
        res = run_cli(*args)
        assert res.returncode == code, (args, res.stdout, res.stderr)
        assert expected in res.stderr
