"""Command-line interface for cronfold."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone

from .conformance import (
    evaluate_adapter,
    load_corpus,
    run_reference_selfcheck,
)
from .discover import load_directory, load_specs
from .dst import resolve_wall_time
from .engine import ReferenceSchedule, audit
from .model import (
    CronfoldError,
    HazardKind,
    Policy,
    ScheduleSpec,
    as_utc,
)
from .report import render_json, render_junit, render_sarif, render_text

UTC = timezone.utc
VERSION = "0.1.0"
ERROR_KINDS = {HazardKind.GAP_SKIP, HazardKind.FOLD_DOUBLE_FIRE}


def _parse_dt(value: str) -> datetime:
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid ISO-8601 datetime {value!r}") from exc
    if dt.tzinfo is None:
        raise argparse.ArgumentTypeError(
            f"datetime {value!r} must include an explicit UTC offset or 'Z'"
        )
    return as_utc(dt)


def _policy(args: argparse.Namespace) -> Policy:
    return Policy(gap=args.gap, fold=args.fold)


def _add_policy_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--gap", choices=["skip", "shift"], default="skip",
                   help="policy for nonexistent spring-forward wall times (default: skip)")
    p.add_argument("--fold", choices=["first", "last", "both"], default="first",
                   help="policy for ambiguous fall-back wall times (default: first)")
    p.add_argument("--dom-dow-mode", choices=["or", "and"], default="or",
                   help="day-of-month / day-of-week combination (default: or, Vixie/POSIX)")


def _load_specs_from_args(args: argparse.Namespace) -> list[ScheduleSpec]:
    policy = _policy(args)
    specs: list[ScheduleSpec] = []
    if args.expression:
        specs.append(ScheduleSpec(
            expression=args.expression,
            timezone=args.timezone,
            policy=policy,
            label=args.label,
            source="<inline>",
            dom_dow_mode=args.dom_dow_mode,
        ))
    for path in args.paths:
        import os
        if os.path.isdir(path):
            specs.extend(load_directory(path, timezone=args.timezone, policy=policy,
                                        dom_dow_mode=args.dom_dow_mode))
        else:
            specs.extend(load_specs(path, timezone=args.timezone, policy=policy,
                                    dom_dow_mode=args.dom_dow_mode))
    return specs


def _cmd_check(args: argparse.Namespace) -> int:
    specs = _load_specs_from_args(args)
    if not specs:
        raise CronfoldError("no schedules found; pass --expression or one or more paths")
    now = as_utc(datetime.now(UTC)).replace(second=0, microsecond=0)
    start = args.start or now
    end = args.end or (start + timedelta(days=args.horizon_days))
    report = audit(specs, start, end, include_fires=args.include_fires)

    if args.format == "json":
        print(render_json(report))
    elif args.format == "sarif":
        print(render_sarif(report))
    elif args.format == "junit":
        cases = [{
            "id": f"{h.kind.value}:{h.source or 'inline'}:{h.source_wall.isoformat(timespec='seconds')}",
            "group": h.zone,
            "status": "fail" if h.kind in ERROR_KINDS else "skip",
            "message": h.message,
            "detail": "",
        } for h in report.hazards]
        print(render_junit("cronfold-audit", cases), end="")
    else:
        print(render_text(report))

    if args.fail_on == "none":
        return 0
    if args.fail_on == "error":
        return 1 if any(h.kind in ERROR_KINDS for h in report.hazards) else 0
    return 1 if report.hazards else 0


def _cmd_next(args: argparse.Namespace) -> int:
    spec = ScheduleSpec(
        expression=args.expression,
        timezone=args.timezone,
        policy=_policy(args),
        dom_dow_mode=args.dom_dow_mode,
    )
    schedule = ReferenceSchedule(spec)
    fires = schedule.next_after(args.after, args.count)
    if args.format == "json":
        print(json.dumps([f.to_dict() for f in fires], indent=2))
    else:
        for f in fires:
            suffix = f"  [{f.hazard.value}]" if f.hazard else ""
            print(f"{f.utc.isoformat()}  ({f.local.isoformat()}){suffix}")
    return 0


def _cmd_explain(args: argparse.Namespace) -> int:
    try:
        wall = datetime.fromisoformat(args.wall.replace("Z", "+00:00"))
    except ValueError as exc:
        raise CronfoldError(f"invalid naive local wall time {args.wall!r}") from exc
    if wall.tzinfo is not None:
        raise CronfoldError("--wall must be a naive local wall time (no offset)")
    res = resolve_wall_time(wall, args.timezone)
    policy = _policy(args)
    spec = ScheduleSpec(
        expression=args.expression or "* * * * *",
        timezone=args.timezone,
        policy=policy,
    )
    from .engine import _resolve_fire, _resolve_hazard
    fires = _resolve_fire(res, spec, policy, collect_hazards=True)
    hazard = _resolve_hazard(res, spec, policy)
    out: dict[str, object] = {
        "wall": wall.isoformat(timespec="seconds"),
        "timezone": args.timezone,
        "kind": res.kind.value,
        "offset_before": str(res.offset_before),
        "offset_after": str(res.offset_after),
        "transition_utc": res.transition_utc.isoformat() if res.transition_utc else None,
        "gap_duration": str(res.gap_duration) if res.gap_duration else None,
        "policy": policy.to_dict(),
        "instants": [i.isoformat() for i in res.instants],
        "fires": [f.to_dict() for f in fires],
        "hazard": hazard.to_dict() if hazard else None,
    }
    if args.format == "json":
        print(json.dumps(out, indent=2))
    else:
        print(f"Wall time : {out['wall']} ({args.timezone})")
        print(f"Kind      : {res.kind.value}")
        if res.transition_utc:
            print(f"Transition: {out['transition_utc']} "
                  f"({out['offset_before']} -> {out['offset_after']})")
        print(f"Policy    : gap={policy.gap.value}, fold={policy.fold.value}")
        print("Fires     :")
        for f in fires:
            print(f"  {f.utc.isoformat()}  ({f.local.isoformat()})")
        if hazard:
            print(f"Hazard    : {hazard.message}")
    return 0


def _cmd_conformance(args: argparse.Namespace) -> int:
    cases = load_corpus(args.corpus)
    if args.self_check:
        summary = run_reference_selfcheck(cases)
    else:
        if not args.adapter:
            raise CronfoldError("provide --adapter COMMAND or --self-check")
        summary = evaluate_adapter(_split_command(args.adapter), cases, timeout=args.timeout)

    if args.format == "json":
        print(json.dumps(summary.to_dict(), indent=2))
    elif args.format == "junit":
        print(render_junit("cronfold-conformance", summary.cases), end="")
    else:
        print(f"Adapter: {summary.adapter}")
        print(f"Cases: {len(summary.cases)} | passed={summary.passed} "
              f"failed={summary.failed} errors={summary.errors}")
        for c in summary.cases:
            if c["status"] != "pass":
                print(f"  [{c['status'].upper()}] {c['id']}: {c['message']}")
    if args.report_only:
        return 0
    return 0 if summary.failed == 0 and summary.errors == 0 else 1


def _split_command(command: str) -> list[str]:
    """Split a shell-quoted adapter command, preserving Windows backslashes."""
    import os
    import shlex
    posix = os.name != "nt"
    parts = shlex.split(command, posix=posix)
    if not posix:
        parts = [p[1:-1] if len(p) >= 2 and p[0] == p[-1] and p[0] in ("'", '"') else p for p in parts]
    return parts


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cronfold",
        description="Formal DST semantics, reference oracle, and conformance harness for cron.",
    )
    parser.add_argument("--version", action="version", version=f"cronfold {VERSION}")
    sub = parser.add_subparsers(dest="command", required=True)

    check = sub.add_parser("check", help="audit schedules for DST gap/fold hazards")
    check.add_argument("paths", nargs="*", help="files or directories to scan")
    check.add_argument("-e", "--expression", help="single cron expression to audit")
    check.add_argument("--timezone", default="UTC", help="default IANA timezone (default: UTC)")
    check.add_argument("--label", help="label for inline expression")
    check.add_argument("--start", type=_parse_dt, help="window start (ISO-8601 with offset)")
    check.add_argument("--end", type=_parse_dt, help="window end (ISO-8601 with offset)")
    check.add_argument("--horizon-days", type=int, default=730, help="days from start (default: 730)")
    check.add_argument("--format", choices=["text", "json", "sarif", "junit"], default="text")
    check.add_argument("--fail-on", choices=["error", "warning", "none"], default="error")
    check.add_argument("--include-fires", action="store_true", help="include firing instants in JSON")
    _add_policy_args(check)
    check.set_defaults(func=_cmd_check)

    nxt = sub.add_parser("next", help="compute the next N firing instants")
    nxt.add_argument("expression", help="5-field cron expression or alias")
    nxt.add_argument("--timezone", default="UTC")
    nxt.add_argument("--after", type=_parse_dt, required=True, help="exclusive UTC lower bound")
    nxt.add_argument("--count", type=int, default=5)
    nxt.add_argument("--format", choices=["text", "json"], default="text")
    _add_policy_args(nxt)
    nxt.set_defaults(func=_cmd_next)

    explain = sub.add_parser("explain", help="classify a local wall time and show policy outcome")
    explain.add_argument("expression", nargs="?", help="cron expression (default: * * * * *)")
    explain.add_argument("--timezone", required=True)
    explain.add_argument("--wall", required=True, help="naive local wall time, e.g. 2026-03-08T02:30:00")
    explain.add_argument("--format", choices=["text", "json"], default="text")
    _add_policy_args(explain)
    explain.set_defaults(func=_cmd_explain)

    conf = sub.add_parser("conformance", help="test an external adapter against the corpus")
    conf.add_argument("--adapter", help="shell-quoted adapter command (JSON-lines protocol)")
    conf.add_argument("--corpus", help="path to a corpus file or directory")
    conf.add_argument("--self-check", action="store_true", help="verify corpus against reference oracle")
    conf.add_argument("--timeout", type=float, default=30.0, help="adapter timeout in seconds")
    conf.add_argument("--format", choices=["text", "json", "junit"], default="text")
    conf.add_argument("--report-only", action="store_true",
                      help="report divergence without failing (for informational differential runs)")
    conf.set_defaults(func=_cmd_conformance)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except CronfoldError as exc:
        print(f"cronfold: error: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("cronfold: interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
