"""
Tests for utils/trading_calendar.py — NYSE holiday calendar.

Acceptance criteria (ClickUp 86ex3q49z):
  - Known holidays (Christmas, New Year's) are excluded.
  - A normal 5-day trading week returns exactly 5 sessions.
  - Good Friday is excluded.
  - Juneteenth observed from 2022 onwards.
"""

from __future__ import annotations

import pytest

from utils.trading_calendar import get_trading_days


# ---------------------------------------------------------------------------
# Holiday exclusion tests
# ---------------------------------------------------------------------------


def test_christmas_and_new_years_excluded():
    """Dec 25 2023 (Mon) and Jan 1 2024 (Mon) must not appear."""
    days = get_trading_days("2023-12-22", "2024-01-03")
    assert "2023-12-25" not in days, "Christmas Day must be excluded"
    assert "2024-01-01" not in days, "New Year's Day must be excluded"
    # Verify adjacent days ARE present
    assert "2023-12-22" in days
    assert "2023-12-26" in days
    assert "2024-01-02" in days


def test_christmas_observed_on_monday_when_sunday():
    """Dec 25 2022 was Sunday — NYSE observed on Mon Dec 26."""
    days = get_trading_days("2022-12-23", "2022-12-30")
    assert "2022-12-26" not in days, "Christmas observed (Mon) must be excluded"
    assert "2022-12-23" in days
    assert "2022-12-27" in days


def test_good_friday_excluded():
    """Good Friday 2023 was Apr 7 — must not be a trading session."""
    days = get_trading_days("2023-04-03", "2023-04-11")
    assert "2023-04-07" not in days, "Good Friday must be excluded"
    assert "2023-04-06" in days   # Thursday before
    assert "2023-04-11" in days   # Tuesday after


def test_juneteenth_excluded_from_2022():
    """Juneteenth (Jun 19) observed from 2022. Jun 19 2023 was Monday."""
    days = get_trading_days("2023-06-16", "2023-06-23")
    assert "2023-06-19" not in days, "Juneteenth 2023 must be excluded"


def test_juneteenth_not_excluded_before_2022():
    """Juneteenth was not a NYSE holiday before 2022."""
    days = get_trading_days("2021-06-18", "2021-06-21")
    assert "2021-06-18" in days  # Friday
    assert "2021-06-21" in days  # Monday (Jun 19 was Sat — no observance pre-2022)


# ---------------------------------------------------------------------------
# Normal trading week
# ---------------------------------------------------------------------------


def test_normal_week_has_five_sessions():
    """A plain Mon-Fri week with no holidays must return exactly 5 sessions."""
    # Feb 6-10, 2023 — no NYSE holidays
    days = get_trading_days("2023-02-06", "2023-02-10")
    assert len(days) == 5, f"Expected 5 sessions, got {len(days)}: {days}"
    assert days == [
        "2023-02-06",
        "2023-02-07",
        "2023-02-08",
        "2023-02-09",
        "2023-02-10",
    ]


# ---------------------------------------------------------------------------
# Weekends excluded
# ---------------------------------------------------------------------------


def test_weekends_excluded():
    """Saturdays and Sundays never appear."""
    days = get_trading_days("2023-03-01", "2023-03-31")
    for day in days:
        import datetime
        weekday = datetime.date.fromisoformat(day).weekday()
        assert weekday < 5, f"{day} is a weekend (weekday={weekday})"


# ---------------------------------------------------------------------------
# Edge cases
# ---------------------------------------------------------------------------


def test_single_trading_day():
    """Single date that is a trading day returns a one-element list."""
    days = get_trading_days("2023-02-06", "2023-02-06")
    assert days == ["2023-02-06"]


def test_single_holiday_returns_empty():
    """Single date that is a NYSE holiday returns an empty list."""
    days = get_trading_days("2023-12-25", "2023-12-25")
    assert days == [], f"Expected empty list for Christmas, got {days}"


def test_result_is_sorted():
    """Returned list must be in ascending chronological order."""
    days = get_trading_days("2023-01-01", "2023-03-31")
    assert days == sorted(days)
