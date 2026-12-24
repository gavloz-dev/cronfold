"""Tests for report renderers."""

import json
from datetime import datetime, timezone

import pytest

from cronfold import Hazard, HazardKind, Policy, ScheduleSpec, audit
from cronfold.report import (
    ConformanceSummary,
    render_json,
    render_junit,
    render_sarif,
    render_text,
)

UTC = timezone.utc


@pytest.fixture
def report():
    spec = ScheduleSpec("30 2 * * *", "America/New_York", label="backup", source="crontab:7")
    return audit([spec], datetime(2026, 3, 1, tzinfo=UTC), datetime(2026, 3, 10, tzinfo=UTC))


def test_render_text(report):
    text = render_text(report)
    assert "Hazards: 1" in text
    assert "GAP_SKIP" in text
    assert "crontab:7" in text
    clean = render_text(audit([], datetime(2026, 3, 1, tzinfo=UTC), datetime(2026, 3, 2, tzinfo=UTC)))
    assert "OK: no DST gap or fold hazards" in clean


def test_render_json_roundtrip(report):
    data = json.loads(render_json(report))
    assert data["ok"] is False
    assert data["hazards"][0]["kind"] == "gap_skip"
    assert data["specs"][0]["label"] == "backup"


def test_render_junit_escapes_and_counts():
    cases = [
        {"id": "a<&>", "group": "UTC", "status": "pass"},
        {"id": "b", "group": "UTC", "status": "fail", "message": 'bad "quote"', "detail": "<x>"},
        {"id": "c", "group": "UTC", "status": "error", "message": "boom"},
        {"id": "d", "group": "UTC", "status": "skip"},
    ]
    xml = render_junit("suite & name", cases, elapsed=1.25)
    assert 'tests="4" failures="1" errors="1" skipped="2"' in xml
    assert "a&lt;&amp;&gt;" in xml
    assert "&lt;x&gt;" in xml
    assert 'name="suite &amp; name"' in xml
    assert 'time="1.250"' in xml


def test_render_sarif(report):
    doc = json.loads(render_sarif(report))
    assert doc["version"] == "2.1.0"
    run = doc["runs"][0]
    assert [r["ruleId"] for r in run["tool"]["driver"]["rules"]] == ["CRONFOLD001"]
    result = run["results"][0]
    assert result["ruleId"] == "CRONFOLD001"
    assert result["level"] == "error"
    assert result["locations"][0]["physicalLocation"]["artifactLocation"]["uri"] == "crontab:7"
    assert result["locations"][0]["physicalLocation"]["region"]["startLine"] == 7


def test_render_sarif_levels_and_inline_location():
    hazard = Hazard(
        kind=HazardKind.FOLD_FIRST,
        expression="30 1 * * *",
        zone="America/New_York",
        source_wall=datetime(2026, 11, 1, 1, 30),
        policy=Policy(fold="first"),
        message="ambiguous",
    )
    report = audit([], datetime(2026, 11, 1, tzinfo=UTC), datetime(2026, 11, 2, tzinfo=UTC))
    report.hazards.append(hazard)
    doc = json.loads(render_sarif(report))
    assert doc["runs"][0]["results"][0]["level"] == "warning"
    assert doc["runs"][0]["results"][0]["locations"][0]["physicalLocation"]["artifactLocation"]["uri"] == "inline"


def test_conformance_summary_counts():
    summary = ConformanceSummary("ref", [
        {"status": "pass"}, {"status": "pass"}, {"status": "fail"}, {"status": "error"},
    ])
    assert (summary.passed, summary.failed, summary.errors) == (2, 1, 1)
    assert summary.to_dict()["total"] == 4
