"""
trading_calendar.py — Centralized NYSE trading session helper.

Uses pandas.tseries.holiday (already a project dependency via pandas) to produce
a deterministic NYSE calendar with no additional pip packages required.

Half-days (early closes) are treated as full trading sessions.

Usage:
    from utils.trading_calendar import get_trading_days

    days = get_trading_days("2023-01-01", "2023-03-31")
    # → list of "YYYY-MM-DD" strings for every NYSE session in that range
"""

from __future__ import annotations

import pandas as pd
from pandas.tseries.holiday import (
    AbstractHolidayCalendar,
    GoodFriday,
    Holiday,
    USLaborDay,
    USMartinLutherKingJr,
    USMemorialDay,
    USPresidentsDay,
    USThanksgivingDay,
    nearest_workday,
)


class _NYSEHolidayCalendar(AbstractHolidayCalendar):
    """NYSE holiday calendar — excludes Columbus Day and Veterans Day (not NYSE holidays)."""

    rules = [
        Holiday("New Year's Day", month=1, day=1, observance=nearest_workday),
        USMartinLutherKingJr,
        USPresidentsDay,
        GoodFriday,
        USMemorialDay,
        Holiday(
            "Juneteenth",
            month=6,
            day=19,
            start_date="2022-01-01",
            observance=nearest_workday,
        ),
        Holiday("Independence Day", month=7, day=4, observance=nearest_workday),
        USLaborDay,
        USThanksgivingDay,
        Holiday("Christmas", month=12, day=25, observance=nearest_workday),
    ]


# Module-level singleton — holidays() call is cached inside AbstractHolidayCalendar
_NYSE_CALENDAR = _NYSEHolidayCalendar()


def get_trading_days(start: str, end: str) -> list[str]:
    """Return NYSE trading session date strings between *start* and *end* (inclusive).

    Excludes weekends and NYSE holidays. Half-days are treated as tradable sessions.
    The underlying calendar object caches its holiday list after first use.

    Args:
        start: ISO date string "YYYY-MM-DD" (inclusive).
        end:   ISO date string "YYYY-MM-DD" (inclusive).

    Returns:
        Sorted list of "YYYY-MM-DD" strings for every trading session in the range.
    """
    holidays = _NYSE_CALENDAR.holidays(start=start, end=end)
    sessions = pd.bdate_range(start=start, end=end, holidays=holidays, freq="C")
    return [d.strftime("%Y-%m-%d") for d in sessions]
