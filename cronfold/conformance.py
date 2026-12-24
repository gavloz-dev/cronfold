"""Language-agnostic conformance harness for cron DST semantics.

Any scheduler can be tested by providing an adapter executable that speaks the
JSON-lines protocol documented in `docs/PROTOCOL.md`. The harness feeds a
declarative corpus of cases, normalizes reported instants to UTC, and reports
exact missing/extra instants.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .engine import ReferenceSchedule
from .model import (
    AdapterError,
    CronfoldError,
    InvalidRangeError,
    Policy,
    ScheduleSpec,
    as_utc,
)
from .report import ConformanceSummary

UTC = timezone.utc
DEFAULT_TIMEOUT = 30
MAX_OUTPUT_BYTES = 8 * 1024 * 1024


@dataclass(frozen=True)
class Case:
    id: str
    expression: str
    timezone: str
    start: str
    end: str
    expect: tuple[str, ...]
    policy: Policy = field(default_factory=Policy)
    dom_dow_mode: str = "or"
    rationale: str = ""
    tags: tuple[str, ...] = ()
    group: str = "corpus"

    def request(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "cmd": "expand",
            "expression": self.expression,
            "timezone": self.timezone,
            "start": self.start,
            "end": self.end,
            "policy": self.policy.to_dict(),
            "dom_dow_mode": self.dom_dow_mode,
        }


def load_corpus(path: str | Path | None = None) -> list[Case]:
    """Load all JSON case files from `cronfold/cases` or an explicit file/directory."""
    if path is None:
        root = Path(__file__).resolve().parent / "cases"
    else:
        root = Path(path)
    files: Iterable[Path]
    if root.is_file():
        files = [root]
    elif root.is_dir():
        files = sorted(root.glob("*.json"))
    else:
        raise CronfoldError(f"corpus path does not exist: {root}")

    cases: list[Case] = []
    seen: set[str] = set()
    for f in files:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise CronfoldError(f"invalid corpus file {f}: {exc}") from exc
        group = data.get("suite", f.stem)
        for raw in data.get("cases", []):
            try:
                case = Case(
                    id=str(raw["id"]),
                    expression=str(raw["expression"]),
                    timezone=str(raw.get("timezone", "UTC")),
                    start=str(raw["start"]),
                    end=str(raw["end"]),
                    expect=tuple(str(x) for x in raw["expect"]),
                    policy=Policy.from_dict(raw.get("policy")),
                    dom_dow_mode=str(raw.get("dom_dow_mode", "or")),
                    rationale=str(raw.get("rationale", "")),
                    tags=tuple(str(t) for t in raw.get("tags", ())),
                    group=group,
                )
            except KeyError as exc:
                raise CronfoldError(f"case in {f} missing required field {exc}") from exc
            if case.id in seen:
                raise CronfoldError(f"duplicate case id {case.id!r} in {f}")
            seen.add(case.id)
            cases.append(case)
    if not cases:
        raise CronfoldError(f"no conformance cases found in {root}")
    return cases


def expected_instants(case: Case) -> tuple[datetime, ...]:
    """Compute canonical expected UTC instants for a case from the reference oracle."""
    spec = ScheduleSpec(
        expression=case.expression,
        timezone=case.timezone,
        policy=case.policy,
        dom_dow_mode=case.dom_dow_mode,  # type: ignore[arg-type]
    )
    start, end = _parse_iso(case.start), _parse_iso(case.end)
    result = ReferenceSchedule(spec).between(start, end, inclusive_end=False, collect_hazards=False)
    return tuple(f.utc for f in result.fires)


def _parse_iso(value: str) -> datetime:
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise InvalidRangeError(f"invalid ISO-8601 timestamp {value!r}") from exc
    return as_utc(dt)


def normalize_instants(values: Any) -> tuple[datetime, ...]:
    """Parse and normalize adapter-reported instants to sorted unique UTC datetimes."""
    if not isinstance(values, (list, tuple)):
        raise AdapterError("adapter 'instants' must be a list of ISO-8601 strings")
    out: set[datetime] = set()
    for v in values:
        if not isinstance(v, str):
            raise AdapterError(f"instant must be a string, got {type(v).__name__}")
        out.add(_parse_iso(v))
    return tuple(sorted(out))


def evaluate_adapter(
    command: list[str],
    cases: list[Case] | None = None,
    *,
    timeout: float = DEFAULT_TIMEOUT,
    cwd: str | None = None,
) -> ConformanceSummary:
    """Run an external adapter against the conformance corpus."""
    cases = cases if cases is not None else load_corpus()
    if not command:
        raise AdapterError("adapter command must not be empty")
    payload = "".join(json.dumps(c.request(), separators=(",", ":")) + "\n" for c in cases)
    env = _safe_env()
    try:
        proc = subprocess.run(
            command,
            input=payload.encode("utf-8"),
            capture_output=True,
            timeout=timeout,
            cwd=cwd,
            env=env,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise AdapterError(f"failed to run adapter {command!r}: {exc}") from exc
    if len(proc.stdout) > MAX_OUTPUT_BYTES:
        raise AdapterError("adapter produced too much output")
    stderr = proc.stderr.decode("utf-8", errors="replace").strip()
    if proc.returncode != 0:
        raise AdapterError(f"adapter exited with code {proc.returncode}: {stderr[:500]}")
    stdout = proc.stdout.decode("utf-8", errors="replace")
    responses: dict[str, dict[str, Any]] = {}
    for lineno, line in enumerate(stdout.splitlines(), 1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            raise AdapterError(f"adapter output line {lineno} is not valid JSON: {exc}") from exc
        if not isinstance(obj, dict) or not isinstance(obj.get("id"), str):
            raise AdapterError(f"adapter output line {lineno} missing string 'id'")
        responses[obj["id"]] = obj

    results: list[dict[str, Any]] = []
    start_time = time.monotonic()
    for case in cases:
        resp = responses.get(case.id)
        if resp is None:
            results.append({
                "id": case.id,
                "group": case.group,
                "status": "error",
                "message": "adapter did not emit a response for this case",
                "detail": "",
            })
            continue
        if "error" in resp:
            results.append({
                "id": case.id,
                "group": case.group,
                "status": "error",
                "message": str(resp["error"]),
                "detail": "",
            })
            continue
        try:
            actual = normalize_instants(resp.get("instants"))
        except (AdapterError, InvalidRangeError) as exc:
            results.append({
                "id": case.id,
                "group": case.group,
                "status": "error",
                "message": str(exc),
                "detail": "",
            })
            continue
        expected = expected_instants(case)
        if actual == expected:
            results.append({"id": case.id, "group": case.group, "status": "pass", "message": "", "detail": ""})
        else:
            missing = [i.isoformat() for i in expected if i not in actual]
            extra = [i.isoformat() for i in actual if i not in expected]
            detail = json.dumps({"expected": [i.isoformat() for i in expected],
                                 "actual": [i.isoformat() for i in actual]}, indent=2)
            msg = f"mismatch: {len(missing)} missing, {len(extra)} extra"
            if missing:
                msg += f"; missing={missing[:3]}"
            if extra:
                msg += f"; extra={extra[:3]}"
            results.append({
                "id": case.id,
                "group": case.group,
                "status": "fail",
                "message": msg,
                "detail": detail,
            })
    _ = start_time
    return ConformanceSummary(adapter=" ".join(command), cases=results)


def _safe_env() -> dict[str, str]:
    """Pass only minimal environment variables to adapter subprocesses."""
    keys = ["PATH", "SYSTEMROOT", "HOME", "USERPROFILE", "PYTHONPATH", "NODE_PATH", "TZ"]
    env = {k: os.environ[k] for k in keys if k in os.environ}
    root = str(Path(__file__).resolve().parents[1])
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = root + (os.pathsep + existing if existing else "")
    return env


def run_reference_selfcheck(cases: list[Case] | None = None) -> ConformanceSummary:
    """Verify that the declared corpus expectations match the reference oracle."""
    cases = cases if cases is not None else load_corpus()
    results: list[dict[str, Any]] = []
    for case in cases:
        try:
            actual = expected_instants(case)
            wanted = normalize_instants(case.expect)
            if actual == wanted:
                results.append({"id": case.id, "group": case.group, "status": "pass", "message": "", "detail": ""})
            else:
                results.append({
                    "id": case.id,
                    "group": case.group,
                    "status": "fail",
                    "message": "corpus expectation disagrees with reference oracle",
                    "detail": json.dumps({"expected": [i.isoformat() for i in wanted],
                                          "oracle": [i.isoformat() for i in actual]}, indent=2),
                })
        except CronfoldError as exc:
            results.append({"id": case.id, "group": case.group, "status": "error", "message": str(exc), "detail": ""})
    return ConformanceSummary(adapter="reference", cases=results)
