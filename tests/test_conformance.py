"""Tests for the conformance harness, corpus, and external adapters."""

import sys
from pathlib import Path

import pytest

from cronfold import AdapterError, CronfoldError, load_corpus, run_reference_selfcheck
from cronfold.conformance import evaluate_adapter, expected_instants, normalize_instants

ROOT = Path(__file__).resolve().parents[1]
ADAPTERS = ROOT / "adapters"


def test_corpus_loads_and_self_checks():
    cases = load_corpus()
    assert len(cases) >= 30
    ids = [c.id for c in cases]
    assert len(ids) == len(set(ids))
    summary = run_reference_selfcheck(cases)
    assert summary.failed == 0 and summary.errors == 0
    assert summary.passed == len(cases)


def test_corpus_expectations_have_utc_iso_instants():
    for case in load_corpus():
        normalized = normalize_instants(case.expect)
        assert normalized == expected_instants(case)


def test_reference_adapter_passes_all_cases():
    summary = evaluate_adapter([sys.executable, str(ADAPTERS / "reference_adapter.py")])
    assert summary.passed == len(load_corpus())
    assert summary.failed == 0 and summary.errors == 0


def test_croniter_adapter_reports_real_divergences():
    pytest.importorskip("croniter")
    summary = evaluate_adapter([sys.executable, str(ADAPTERS / "croniter_adapter.py")])
    # croniter versions differ; assert only that the harness reports real divergences
    # rather than silently normalizing them away.
    assert summary.failed >= 1
    assert summary.passed >= 1


def test_load_corpus_errors(tmp_path):
    with pytest.raises(CronfoldError, match="does not exist"):
        load_corpus(tmp_path / "nope.json")
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(CronfoldError, match="no conformance cases"):
        load_corpus(empty)
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(CronfoldError, match="invalid corpus"):
        load_corpus(bad)
    bad.write_text('{"cases": [{"id": "x"}]}', encoding="utf-8")
    with pytest.raises(CronfoldError, match="missing required field"):
        load_corpus(bad)
    bad.write_text(
        '{"cases": [{"id": "x", "expression": "* * * * *", "start": "2026-01-01T00:00:00Z",'
        ' "end": "2026-01-01T01:00:00Z", "expect": []},'
        ' {"id": "x", "expression": "* * * * *", "start": "2026-01-01T00:00:00Z",'
        ' "end": "2026-01-01T01:00:00Z", "expect": []}]}',
        encoding="utf-8",
    )
    with pytest.raises(CronfoldError, match="duplicate case id"):
        load_corpus(bad)


def test_adapter_failure_paths(tmp_path):
    cases = load_corpus()[:2]
    with pytest.raises(AdapterError, match="must not be empty"):
        evaluate_adapter([], cases)

    bad_exit = tmp_path / "bad_exit.py"
    bad_exit.write_text("import sys; sys.stderr.write('boom\\n'); sys.exit(3)\n", encoding="utf-8")
    with pytest.raises(AdapterError, match="exited with code 3"):
        evaluate_adapter([sys.executable, str(bad_exit)], cases)

    bad_json = tmp_path / "bad_json.py"
    bad_json.write_text("print('not json')\n", encoding="utf-8")
    with pytest.raises(AdapterError, match="not valid JSON"):
        evaluate_adapter([sys.executable, str(bad_json)], cases)

    bad_shape = tmp_path / "bad_shape.py"
    bad_shape.write_text("print('[]')\n", encoding="utf-8")
    with pytest.raises(AdapterError, match="missing string 'id'"):
        evaluate_adapter([sys.executable, str(bad_shape)], cases)

    slow = tmp_path / "slow.py"
    slow.write_text("import time; time.sleep(3)\n", encoding="utf-8")
    with pytest.raises(AdapterError, match="failed to run adapter"):
        evaluate_adapter([sys.executable, str(slow)], cases, timeout=0.2)


def test_adapter_missing_and_error_responses(tmp_path):
    cases = load_corpus()[:2]
    script = tmp_path / "partial.py"
    script.write_text(
        "import sys, json\n"
        "req = json.loads(sys.stdin.readline())\n"
        "sys.stdout.write(json.dumps({'id': req['id'], 'instants': ['bad-timestamp']}) + '\\n')\n"
        "sys.stdout.write(json.dumps({'id': 'other', 'error': 'unsupported'}) + '\\n')\n",
        encoding="utf-8",
    )
    summary = evaluate_adapter([sys.executable, str(script)], cases)
    assert summary.errors == 2
    assert all(c["status"] == "error" for c in summary.cases)


def test_normalize_instants_validation():
    assert normalize_instants(["2026-01-01T00:00:00Z", "2026-01-01T00:00:00+00:00"]) == (
        __import__("datetime").datetime(2026, 1, 1, tzinfo=__import__("datetime").timezone.utc),
    )
    with pytest.raises(AdapterError):
        normalize_instants("2026-01-01T00:00:00Z")
    with pytest.raises(AdapterError):
        normalize_instants([123])
    with pytest.raises(CronfoldError):
        normalize_instants(["not-a-date"])


def test_corpus_file_subset():
    path = ROOT / "cronfold" / "cases" / "dst_gaps.json"
    assert len(load_corpus(path)) == 12
