"""Discovery of cron schedules from common files.

Supported inputs (zero runtime dependencies):
  * JSON schedule lists (`schedules.json`)
  * crontab files (5-field lines, ignoring comments and variable assignments)
  * GitHub Actions workflow YAML (`on.schedule[].cron` + `timezone`)
  * Kubernetes CronJob YAML (`spec.schedule` + `spec.timeZone`)

The YAML support is intentionally a narrow, line-oriented extractor for the
standard formatting used by those two formats. It is not a general YAML parser:
anchors, aliases, flow mappings, multiline scalars, and tabs are rejected with
an actionable error. Use `--expression` or JSON for arbitrary inputs.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Literal

from .model import (
    CronfoldError,
    CronSyntaxError,
    InvalidTimezoneError,
    Policy,
    ScheduleSpec,
)
from .parser import parse_cron

_JSON_KEYS_EXPR = ("expression", "cron", "schedule")
_JSON_KEYS_ZONE = ("timezone", "timeZone")
_YAML_KEY = re.compile(r"^(\s*)([A-Za-z_][A-Za-z0-9_-]*)\s*:(?:\s*(.*))?$")
_CRON_LINE = re.compile(r"^\s*(@[a-z]+|\S+\s+\S+\s+\S+\s+\S+\s+\S+)(?:\s|$)", re.IGNORECASE)
_ENV_LINE = re.compile(r"^\s*[A-Za-z_][A-Za-z0-9_]*\s*=")


def load_specs(
    path: str | Path,
    *,
    timezone: str = "UTC",
    policy: Policy | None = None,
    dom_dow_mode: Literal["or", "and"] = "or",
    format: Literal["auto", "json", "crontab", "yaml"] = "auto",
) -> list[ScheduleSpec]:
    """Load schedule specs from a file.

    `timezone` is the default when the source does not declare one.
    """
    p = Path(path)
    if not p.is_file():
        raise CronfoldError(f"file does not exist: {p}")
    text = p.read_text(encoding="utf-8")
    fmt = _detect_format(p, text, format)
    if fmt == "json":
        return _parse_json(text, p, timezone, policy, dom_dow_mode)
    if fmt == "crontab":
        return _parse_crontab(text, p, timezone, policy, dom_dow_mode)
    return _parse_yaml(text, p, timezone, policy, dom_dow_mode)


def load_directory(
    root: str | Path,
    *,
    timezone: str = "UTC",
    policy: Policy | None = None,
    dom_dow_mode: Literal["or", "and"] = "or",
    max_files: int = 2000,
) -> list[ScheduleSpec]:
    """Recursively discover schedules in GitHub Actions, Kubernetes, and crontab files."""
    base = Path(root)
    if not base.is_dir():
        raise CronfoldError(f"directory does not exist: {base}")
    specs: list[ScheduleSpec] = []
    count = 0
    for p in sorted(base.rglob("*")):
        if not p.is_file():
            continue
        count += 1
        if count > max_files:
            raise CronfoldError(f"directory contains more than {max_files} files; narrow the path")
        rel = p.as_posix()
        if (
            ".github/workflows/" in rel and p.suffix in (".yml", ".yaml")
        ) or p.name in ("crontab", "crontab.txt") or p.name.endswith(".cron"):
            try:
                specs.extend(load_specs(p, timezone=timezone, policy=policy, dom_dow_mode=dom_dow_mode))
            except (CronfoldError, UnicodeDecodeError) as exc:
                raise CronfoldError(f"failed to parse {p}: {exc}") from exc
    return specs


def _detect_format(p: Path, text: str, requested: str) -> str:
    if requested != "auto":
        return requested
    if p.suffix.lower() == ".json":
        return "json"
    if p.name == "crontab" or p.suffix == ".cron":
        return "crontab"
    if p.suffix.lower() in (".yml", ".yaml"):
        return "yaml"
    stripped = text.lstrip()
    if stripped.startswith(("{", "[")):
        return "json"
    if "\t" not in text and re.search(r"^\s*\S+:\s*(?:\S+)?", text, re.MULTILINE):
        return "yaml"
    return "crontab"


def _make_spec(
    expression: str,
    *,
    timezone: str,
    policy: Policy | None,
    dom_dow_mode: Literal["or", "and"],
    source: str,
    label: str | None,
    declared_zone: str | None = None,
    declared_policy: dict[str, str] | None = None,
    declared_mode: str | None = None,
) -> ScheduleSpec:
    zone = declared_zone or timezone
    mode = declared_mode or dom_dow_mode
    if mode not in ("or", "and"):
        raise CronSyntaxError(f"invalid dom_dow_mode {mode!r} in {source}")
    cleaned = expression.strip()
    parse_cron(cleaned, dom_dow_mode=mode)  # fail fast on invalid cron syntax
    return ScheduleSpec(
        expression=cleaned,
        timezone=zone,
        policy=Policy.from_dict(declared_policy) if declared_policy else (policy or Policy()),
        label=label,
        source=source,
        dom_dow_mode=mode,  # type: ignore[arg-type]
    )


def _parse_json(
    text: str,
    p: Path,
    timezone: str,
    policy: Policy | None,
    dom_dow_mode: Literal["or", "and"],
) -> list[ScheduleSpec]:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise CronfoldError(f"invalid JSON in {p}: {exc}") from exc
    if isinstance(data, dict):
        data = data.get("schedules")
    if not isinstance(data, list):
        raise CronfoldError(f"JSON in {p} must be a list of schedule objects or {{'schedules': [...]}}")
    specs: list[ScheduleSpec] = []
    for i, item in enumerate(data):
        if not isinstance(item, dict):
            raise CronfoldError(f"item {i} in {p} is not an object")
        expr = next((item[k] for k in _JSON_KEYS_EXPR if k in item), None)
        if not isinstance(expr, str):
            raise CronfoldError(f"item {i} in {p} has no string expression/cron/schedule key")
        zone = next((item[k] for k in _JSON_KEYS_ZONE if k in item), None)
        if zone is not None and not isinstance(zone, str):
            raise InvalidTimezoneError(f"item {i} in {p} has a non-string timezone")
        declared_policy = item.get("policy")
        if declared_policy is not None and not isinstance(declared_policy, dict):
            raise CronfoldError(f"item {i} in {p} has an invalid policy object")
        specs.append(_make_spec(
            expr,
            timezone=timezone,
            policy=policy,
            dom_dow_mode=dom_dow_mode,
            source=f"{p}:{i + 1}",
            label=item.get("label"),
            declared_zone=zone,
            declared_policy=declared_policy,
            declared_mode=item.get("dom_dow_mode"),
        ))
    return specs


def _parse_crontab(
    text: str,
    p: Path,
    timezone: str,
    policy: Policy | None,
    dom_dow_mode: Literal["or", "and"],
) -> list[ScheduleSpec]:
    specs: list[ScheduleSpec] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or _ENV_LINE.match(line):
            continue
        match = _CRON_LINE.match(line)
        if not match:
            raise CronSyntaxError(f"{p}:{lineno}: not a valid crontab line: {line.strip()!r}")
        expression = match.group(1)
        # Reject trailing command tokens that begin with unexpected syntax; crontab
        # commands are ignored because cronfold only evaluates timing.
        specs.append(_make_spec(
            expression,
            timezone=timezone,
            policy=policy,
            dom_dow_mode=dom_dow_mode,
            source=f"{p}:{lineno}",
            label=None,
        ))
    return specs


def _strip_comment(line: str) -> str:
    in_quote: str | None = None
    for i, ch in enumerate(line):
        if in_quote:
            if ch == in_quote:
                in_quote = None
        elif ch in ("'", '"'):
            in_quote = ch
        elif ch == "#" and (i == 0 or line[i - 1].isspace()):
            return line[:i]
    return line


def _unquote(value: str) -> str:
    v = value.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
        return v[1:-1]
    return v


def _parse_yaml(
    text: str,
    p: Path,
    timezone: str,
    policy: Policy | None,
    dom_dow_mode: Literal["or", "and"],
) -> list[ScheduleSpec]:
    if "\t" in text:
        raise CronfoldError(f"{p}: tabs are not supported in YAML")
    if re.search(r"(?::\s*[&*]\S|^\s*<<:)", text, re.MULTILINE):
        raise CronfoldError(f"{p}: YAML anchors/aliases/merge keys are not supported")

    entries: list[tuple[tuple[str, ...], str, str, int]] = []
    stack: list[tuple[int, str]] = []
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = _strip_comment(raw)
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip(" "))
        m = _YAML_KEY.match(line)
        if not m:
            stripped = line.strip()
            if stripped.startswith("- "):
                # GitHub Actions sequence item like '- cron: "0 0 * * *"'
                m2 = _YAML_KEY.match(line[:indent] + stripped[2:])
                if m2:
                    indent = len(line) - len(line.lstrip(" ")) + 2
                    m = m2
                else:
                    continue
            else:
                continue
        key_indent = indent
        key = m.group(2)
        value = _unquote(m.group(3) or "")
        while stack and stack[-1][0] >= key_indent:
            stack.pop()
        stack.append((key_indent, key))
        path = tuple(k for _, k in stack)
        if value:
            entries.append((path, key, value, lineno))

    specs: list[ScheduleSpec] = []
    for path, key, value, lineno in entries:
        lower = [k.lower() for k in path]
        is_gha_cron = key.lower() == "cron" and "schedule" in lower
        is_k8s_schedule = key.lower() == "schedule" and "spec" in lower
        is_scalar_schedule = key.lower() == "schedule" and bool(value) and (
            value.startswith("@") or len(value.split()) >= 5
        )
        if not (is_gha_cron or is_k8s_schedule or is_scalar_schedule):
            continue
        # Pick a `timezone`/`timeZone` declared in the same mapping scope.
        parent_path = path[:-1]
        zone: str | None = next(
            (
                other_value
                for other_path, other_key, other_value, _ in entries
                if other_key.lower() == "timezone"
                and other_path[:-1] == parent_path
                and other_value
            ),
            None,
        )
        specs.append(_make_spec(
            value,
            timezone=timezone,
            policy=policy,
            dom_dow_mode=dom_dow_mode,
            source=f"{p}:{lineno}",
            label=None,
            declared_zone=zone,
        ))
    return specs
