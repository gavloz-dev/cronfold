"""Exercise the optional APScheduler adapter without starting a scheduler."""

import importlib.util
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from cronfold import load_corpus
from cronfold.conformance import evaluate_adapter

CronTrigger = pytest.importorskip("apscheduler.triggers.cron").CronTrigger

ADAPTER = Path(__file__).resolve().parents[1] / "adapters" / "apscheduler_adapter.py"


def request(case_id, expression="* * * * *", zone="UTC", start="2026-01-01T00:00:00Z",
            end="2026-01-01T00:03:00Z", **extra):
    return {"id": case_id, "cmd": "expand", "expression": expression, "timezone": zone,
            "start": start, "end": end, "policy": {"gap": "skip", "fold": "first"},
            "dom_dow_mode": "or", **extra}


def exchange(requests):
    payload = "\n".join(json.dumps(r) if isinstance(r, dict) else r for r in requests) + "\n"
    result = subprocess.run([sys.executable, str(ADAPTER)], input=payload, text=True,
                            capture_output=True, timeout=15, check=True)
    assert result.stderr == ""
    return [json.loads(line) for line in result.stdout.splitlines()]


def test_boundaries_and_errors_in_one_process():
    cases = [request("start"), request("bad", expression="@daily"),
             request("naive", start="2026-01-01T00:00:00"),
             request("bad-end", end="2026-01-01T00:03:00"),
             request("reverse", start="2026-01-02T00:00:00Z"),
             request("bad-zone", zone="No/Such_Zone"), request("bad-command", cmd="other"),
             "not json", "[]", request("empty", end="2026-01-01T00:00:00Z"),
             request("impossible", expression="0 0 30 2 *"),
             request("last", start="2026-01-01T00:01:00Z")]
    results = exchange(cases)
    assert results[0] == {"id": "start", "instants": ["2026-01-01T00:00:00Z",
                                                     "2026-01-01T00:01:00Z",
                                                     "2026-01-01T00:02:00Z"]}
    for result, case in zip(results[1:9], cases[1:9]):
        assert result["id"] == (case["id"] if isinstance(case, dict) else "")
        assert isinstance(result["error"], str) and result["error"]
        assert "instants" not in result
    assert results[9] == {"id": "empty", "instants": []}
    assert results[10] == {"id": "impossible", "instants": []}
    assert results[11] == {"id": "last", "instants": ["2026-01-01T00:01:00Z", "2026-01-01T00:02:00Z"]}


@pytest.mark.parametrize("req", [
    request("fractional", start="2026-01-01T00:00:00.500000Z"),
    request("gap", "30 2 * * *", "America/New_York", "2026-03-08T00:00:00Z", "2026-03-09T08:00:00Z"),
    request("fold", "30 1 * * *", "America/New_York", "2026-11-01T00:00:00Z", "2026-11-02T08:00:00Z"),
    request("fold-window", "30 1 * * *", "America/New_York", "2026-11-01T01:15:00-05:00", "2026-11-01T01:45:00-05:00"),
    request("offset", "30 2 * * *", "Asia/Kathmandu", "2026-01-01T00:00:00+05:45", "2026-01-03T00:00:00+05:45"),
    request("and", "0 12 1 * mon", start="2026-01-01T00:00:00Z", end="2026-02-01T00:00:00Z"),
])
def test_observed_instants_match_native_trigger(req):
    tz = ZoneInfo(req["timezone"])
    begin = datetime.fromisoformat(req["start"].replace("Z", "+00:00")).astimezone(timezone.utc)
    end = datetime.fromisoformat(req["end"].replace("Z", "+00:00")).astimezone(timezone.utc)
    trigger = CronTrigger.from_crontab(req["expression"], start_time=begin.astimezone(tz), timezone=tz)
    observed = []
    for _ in range(100):
        current = trigger.next()
        if current is None or current.astimezone(timezone.utc) >= end:
            break
        observed.append(current.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"))
    else:
        pytest.fail("native test window did not finish")
    assert exchange([req])[0] == {"id": req["id"], "instants": observed}


def test_corpus_reports_native_divergences():
    summary = evaluate_adapter([sys.executable, str(ADAPTER)])
    assert len(summary.cases) == len(load_corpus())
    assert summary.passed > 0 and summary.failed > 0
    assert {case["id"] for case in summary.cases if case["status"] == "error"} == {
        "alias-daily", "alias-hourly",
    }


@pytest.mark.parametrize("kind", ["duplicate", "backwards", "before-start", "naive", "limit"])
def test_nonadvancing_or_excessive_native_results_are_errors(monkeypatch, kind):
    spec = importlib.util.spec_from_file_location("apscheduler_adapter", ADAPTER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    a = datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)
    b = datetime(2026, 1, 1, 0, 1, tzinfo=timezone.utc)
    prior = datetime(2025, 12, 31, 23, 59, tzinfo=timezone.utc)
    values = {"duplicate": [a, a], "backwards": [b, a], "before-start": [prior],
              "naive": [a.replace(tzinfo=None)], "limit": [a, b]}[kind]
    class StubTrigger:
        def __init__(self):
            self.values = iter(values)

        def next(self):
            return next(self.values)

    monkeypatch.setattr(module.CronTrigger, "from_crontab", lambda *a, **kw: StubTrigger())
    monkeypatch.setattr(module, "MAX_FIRINGS", 1 if kind == "limit" else 10000)
    with pytest.raises(ValueError, match="native|limit"):
        module.expand(request(kind))
