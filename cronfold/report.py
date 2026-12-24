"""Machine-readable and human-readable reports for audits and conformance runs."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any
from xml.sax.saxutils import escape, quoteattr

from .model import AuditReport, HazardKind

_SARIF_RULES: dict[str, dict[str, str]] = {
    HazardKind.GAP_SKIP.value: {
        "id": "CRONFOLD001",
        "name": "GapSkip",
        "shortDescription": {"text": "Cron wall time falls in a DST spring-forward gap and is skipped"},
        "help": {"text": "Choose a wall time outside the gap or set gap='shift'."},
    },
    HazardKind.GAP_SHIFT.value: {
        "id": "CRONFOLD002",
        "name": "GapShift",
        "shortDescription": {"text": "Cron wall time is shifted forward out of a DST gap"},
        "help": {"text": "Verify that the shifted firing time is acceptable."},
    },
    HazardKind.FOLD_FIRST.value: {
        "id": "CRONFOLD003",
        "name": "FoldFirst",
        "shortDescription": {"text": "Cron wall time is ambiguous in a DST fall-back fold"},
        "help": {"text": "Only the first UTC instant fires; set fold='both' or fold='last' if needed."},
    },
    HazardKind.FOLD_LAST.value: {
        "id": "CRONFOLD004",
        "name": "FoldLast",
        "shortDescription": {"text": "Cron wall time is ambiguous in a DST fall-back fold"},
        "help": {"text": "Only the second UTC instant fires; set fold='both' or fold='first' if needed."},
    },
    HazardKind.FOLD_DOUBLE_FIRE.value: {
        "id": "CRONFOLD005",
        "name": "FoldDoubleFire",
        "shortDescription": {"text": "Cron wall time fires twice during a DST fall-back fold"},
        "help": {"text": "Ensure the job is idempotent or set fold='first'/'last'."},
    },
}


def render_text(report: AuditReport) -> str:
    lines = [
        f"Window: {report.start.isoformat()} -> {report.end.isoformat()}",
        f"Schedules: {len(report.specs)} | Hazards: {len(report.hazards)} | Fires: {len(report.fires)}",
    ]
    if not report.hazards:
        lines.append("OK: no DST gap or fold hazards in this window.")
        return "\n".join(lines)
    for h in report.hazards:
        where = h.source or "<inline>"
        lines.append(f"\n[{h.kind.value.upper()}] {where} ({h.expression!r}, {h.zone})")
        lines.append(f"  {h.message}")
    return "\n".join(lines)


def render_json(report: AuditReport) -> str:
    return json.dumps(report.to_dict(), indent=2, sort_keys=True)


def render_junit(name: str, cases: list[dict[str, Any]], *, elapsed: float = 0.0) -> str:
    """Render conformance or audit cases as JUnit XML."""
    total = len(cases)
    failures = sum(1 for c in cases if c.get("status") == "fail")
    errors = sum(1 for c in cases if c.get("status") == "error")
    skipped = total - failures - errors
    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<testsuites tests="{total}" failures="{failures}" errors="{errors}" skipped="{skipped}">',
        (f'  <testsuite name={quoteattr(name)} tests="{total}" failures="{failures}" '
         f'errors="{errors}" skipped="{skipped}" time="{elapsed:.3f}">'),
    ]
    for c in cases:
        status = c.get("status", "pass")
        parts.append(f'    <testcase classname={quoteattr(str(c.get("group", "cronfold")))} name={quoteattr(str(c.get("id", "")))}>')
        if status == "fail":
            parts.append(f'      <failure message={quoteattr(str(c.get("message", "conformance mismatch")))}>'
                         f'{escape(str(c.get("detail", "")))}</failure>')
        elif status == "error":
            parts.append(f'      <error message={quoteattr(str(c.get("message", "adapter error")))}>'
                         f'{escape(str(c.get("detail", "")))}</error>')
        elif status == "skip":
            parts.append("      <skipped/>")
        parts.append("    </testcase>")
    parts.append("  </testsuite>")
    parts.append("</testsuites>")
    return "\n".join(parts) + "\n"


def render_sarif(report: AuditReport, tool_uri: str = "https://github.com/taraprive/cronfold") -> str:
    """Render an audit report as SARIF 2.1.0."""
    used = {h.kind.value for h in report.hazards}
    rules = [
        {"ruleId": payload["id"], **{k: v for k, v in payload.items() if k != "id"}}
        for rule_id, payload in _SARIF_RULES.items()
        if rule_id in used
    ]
    results = []
    for h in report.hazards:
        rule_id = _SARIF_RULES[h.kind.value]["id"]
        region = {}
        if h.source and ":" in h.source:
            tail = h.source.rsplit(":", 1)[-1]
            if tail.isdigit():
                region = {"startLine": int(tail)}
        results.append({
            "ruleId": rule_id,
            "level": "error" if h.kind in (HazardKind.GAP_SKIP, HazardKind.FOLD_DOUBLE_FIRE) else "warning",
            "message": {"text": h.message},
            "locations": [{
                "physicalLocation": {
                    "artifactLocation": {"uri": h.source or "inline"},
                    **({"region": region} if region else {}),
                }
            }],
            "properties": {
                "expression": h.expression,
                "timezone": h.zone,
                "sourceWall": h.source_wall.isoformat(timespec="seconds"),
                "policy": h.policy.to_dict(),
            },
        })
    doc = {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [{
            "tool": {
                "driver": {
                    "name": "cronfold",
                    "version": "0.1.0",
                    "informationUri": tool_uri,
                    "rules": rules,
                }
            },
            "results": results,
        }],
    }
    return json.dumps(doc, indent=2, sort_keys=True)


@dataclass
class ConformanceSummary:
    adapter: str
    cases: list[dict[str, Any]]

    @property
    def passed(self) -> int:
        return sum(1 for c in self.cases if c["status"] == "pass")

    @property
    def failed(self) -> int:
        return sum(1 for c in self.cases if c["status"] == "fail")

    @property
    def errors(self) -> int:
        return sum(1 for c in self.cases if c["status"] == "error")

    def to_dict(self) -> dict[str, Any]:
        return {
            "adapter": self.adapter,
            "total": len(self.cases),
            "passed": self.passed,
            "failed": self.failed,
            "errors": self.errors,
            "cases": self.cases,
        }
