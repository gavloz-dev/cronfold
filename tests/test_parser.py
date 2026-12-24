"""Unit tests for the strict 5-field cron parser."""

import pytest

from cronfold import CronSyntaxError, parse_cron


@pytest.mark.parametrize("expr,field,expected", [
    ("* * * * *", "minutes", set(range(60))),
    ("*/15 * * * *", "minutes", {0, 15, 30, 45}),
    ("0-10/3 * * * *", "minutes", {0, 3, 6, 9}),
    ("5/20 * * * *", "minutes", {5, 25, 45}),
    ("5,10-12,*/30 * * * *", "minutes", {0, 5, 10, 11, 12, 30}),
    ("0 0-12/3 * * *", "hours", {0, 3, 6, 9, 12}),
    ("0 0 1,15 * *", "days_of_month", {1, 15}),
    ("0 0 * JAN,dec *", "months", {1, 12}),
    ("0 0 * * SUN,7", "days_of_week", {0}),
    ("0 0 * * MON-FRI", "days_of_week", {1, 2, 3, 4, 5}),
    ("@hourly", "minutes", {0}),
    ("@daily", "hours", {0}),
    ("@weekly", "days_of_week", {0}),
    ("@monthly", "days_of_month", {1}),
    ("@yearly", "months", {1}),
    ("@annually", "months", {1}),
    ("@midnight", "hours", {0}),
])
def test_valid_expressions(expr, field, expected):
    parsed = parse_cron(expr)
    assert getattr(parsed, field) == frozenset(expected)


def test_aliases_normalize_raw():
    assert parse_cron("  @DAILY  ").raw == "0 0 * * *"


def test_dom_dow_restricted_or_and():
    expr = "0 0 1 * 0"
    assert parse_cron(expr).dom_dow_mode == "or"
    or_expr = parse_cron(expr, dom_dow_mode="or")
    and_expr = parse_cron(expr, dom_dow_mode="and")
    days = [__import__("datetime").datetime(2026, 2, d) for d in (1, 2, 8)]
    assert [or_expr.matches_date(d) for d in days] == [True, False, True]
    assert [and_expr.matches_date(d) for d in days] == [True, False, False]


def test_dom_only_and_dow_only_ignore_mode():
    expr = parse_cron("0 0 15 * *", dom_dow_mode="and")
    assert expr.matches_date(__import__("datetime").datetime(2026, 2, 15))
    assert not expr.matches_date(__import__("datetime").datetime(2026, 2, 16))


@pytest.mark.parametrize("expr", [
    "",
    "   ",
    "* * * *",
    "* * * * * *",
    "0 0 * * * *",
    "60 * * * *",
    "* 24 * * *",
    "0 0 0 * *",
    "0 0 32 * *",
    "0 0 * 13 *",
    "0 0 * * 8",
    "*/0 * * * *",
    "*/-1 * * * *",
    "5-2 * * * *",
    "1/2/3 * * * *",
    "1,,2 * * * *",
    "1-2-3 * * * *",
    "abc * * * *",
    "0 0 * FOO *",
    "0 0 * * FOO",
    "@reboot",
    "@hourly_extra",
    "SECOND=1 * * * * *",
    "0 0 ? * *",
    "0 0 L * *",
    "0 0 * * 5#3",
    "0 0 15W * *",
    None,
])
def test_invalid_expressions(expr):
    with pytest.raises(CronSyntaxError):
        parse_cron(expr)


def test_invalid_dom_dow_mode():
    with pytest.raises(CronSyntaxError, match="dom_dow_mode"):
        parse_cron("* * * * *", dom_dow_mode="xor")
