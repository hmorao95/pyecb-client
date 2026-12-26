"""
This module handles ECB period labels: parsing them into dates, period bounds and timestamps (no HTTP).

Labels are ``2024``, ``2024-S1``, ``2024-Q3``, ``2024-07``, ``2024-W27`` and
``2024-07-01``.
"""

from __future__ import annotations  # For postponed evaluation of annotations

import datetime as dt  # For dates, file times and the updatedAfter timestamp
import numbers  # For telling a bare number from a date
import re  # For the period label patterns

# Structure messages are XML only; see _xml for why the standard library is safe here.
from typing import TYPE_CHECKING  # For imports needed only by the type checker

import pandas as pd  # For timestamps, offsets and missing values

if TYPE_CHECKING:
    # Imported only for type checking; these names are used purely in annotations.
    from collections.abc import Callable  # For the label parser table type hint


# Period labels as the ECB writes them, by frequency.
_YEAR = re.compile(r"^(\d{4})$")
_HALF = re.compile(r"^(\d{4})-S([12])$")
_QUARTER = re.compile(r"^(\d{4})-Q([1-4])$")
_MONTH = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")
_WEEK = re.compile(r"^(\d{4})-W(\d{2})$")
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# A day, a month and a year in figures, the year last: 01/11/2026, 1.11.2026,
# 01-11-26.
_YEAR_LAST = re.compile(r"^\s*(\d{1,2})[/.\- ](\d{1,2})[/.\- ](\d{4}|\d{2})(?!\d)")

# Each label pattern with the first day of its period.
_PERIODS: tuple[tuple[re.Pattern[str], Callable[[re.Match[str]], dt.date]], ...] = (
    (_YEAR, lambda m: dt.date(int(m[1]), 1, 1)),
    (_HALF, lambda m: dt.date(int(m[1]), 6 * int(m[2]) - 5, 1)),
    (_QUARTER, lambda m: dt.date(int(m[1]), 3 * int(m[2]) - 2, 1)),
    (_MONTH, lambda m: dt.date(int(m[1]), int(m[2]), 1)),
    (_WEEK, lambda m: dt.date.fromisocalendar(int(m[1]), int(m[2]), 1)),
    (_DAY, lambda m: dt.date.fromisoformat(m[0])),
)

# Each label pattern with the length of its period.
_LENGTHS: tuple[tuple[re.Pattern[str], pd.DateOffset], ...] = (
    (_YEAR, pd.DateOffset(years=1)),
    (_HALF, pd.DateOffset(months=6)),
    (_QUARTER, pd.DateOffset(months=3)),
    (_MONTH, pd.DateOffset(months=1)),
    (_WEEK, pd.DateOffset(days=7)),
    (_DAY, pd.DateOffset(days=1)),
)


# --------------------------------------------------------------------------- #
# Periods
# --------------------------------------------------------------------------- #
def _period_start(label: object) -> pd.Timestamp | None:
    """
    This function returns the first day of an ECB period label, or ``None`` if it is not one.

    Args:
        label (object): A label such as ``2024``, ``2024-S2``, ``2024-Q3``,
            ``2024-07``, ``2024-W27`` or ``2024-07-01``.

    Returns:
        pd.Timestamp | None: The period's first day (a week starts on its ISO
        Monday), or ``None``.
    """
    text = str(label).strip().upper()
    for pattern, first_day in _PERIODS:
        if m := pattern.match(text):
            try:
                return pd.Timestamp(first_day(m))
            except ValueError:  # week 53 of a 52-week year, 2024-02-30
                return None
    return None


def parse_period(label: str) -> pd.Timestamp:
    """
    This function turns an ECB period label into the first day of the period.

    The labels follow the frequency: ``2024`` (annual), ``2024-S1`` (half-year),
    ``2024-Q2`` (quarter), ``2024-06`` (month), ``2024-W23`` (ISO week, which
    starts on Monday) and ``2024-06-03`` (daily and business-daily).

    Args:
        label (str): The label.

    Returns:
        pd.Timestamp: The period start.

    Raises:
        ValueError: If ``label`` is not an ECB period label.
    """
    start = _period_start(label)
    if start is None:
        msg = (
            f"Cannot parse period {label!r}; use 2024, 2024-S1, 2024-Q2, "
            "2024-06, 2024-W23 or 2024-06-03."
        )
        raise ValueError(msg)
    return start


def _period_after(label: str) -> pd.Timestamp:
    """
    This function returns the first day after the period of an ECB period label.

    An end bound covers its whole period: ``end="2024"`` runs to the end of
    2024, so the day after is 2025-01-01.

    Args:
        label (str): A period label, already checked (see :func:`_bound`).

    Returns:
        pd.Timestamp: The first day of the next period.
    """
    start = parse_period(label)
    text = label.strip().upper()
    length = next(step for pattern, step in _LENGTHS if pattern.match(text))
    return start + length


def _bound(value: str | dt.date | None, name: str) -> str | None:
    """
    This function checks a ``start``/``end`` argument and returns it as the ECB expects it.

    Args:
        value (str | dt.date | None): A period label or a date.
        name (str): The argument name, for the error message.

    Returns:
        str | None: The label (dates in ISO form), or ``None``.

    Raises:
        ValueError: If the value is not a period label.
    """
    if value is None:
        return None
    if isinstance(value, dt.date):
        day = value.date() if isinstance(value, dt.datetime) else value
        return day.isoformat()
    label = str(value).strip().upper()
    if _period_start(label) is None:
        msg = (
            f"{name}={value!r} is not a period; use 2024, 2024-S1, 2024-Q2, "
            "2024-06, 2024-W23 or 2024-06-03."
        )
        raise ValueError(msg)
    return label


def _unclear_day(text: str) -> bool:
    """
    This function tells whether a day in figures can be read two ways.

    pandas reads the month first when it can and the day first when it
    cannot, so ``01/11/2026`` is 11 January to it and ``30/11/2026`` is 30
    November.

    Args:
        text (str): The day as given.

    Returns:
        bool: True when day and month could change places, or the year has two
        digits.
    """
    match = _YEAR_LAST.match(text)
    if match is None:
        return False
    figures = {int(match[1]), int(match[2])}
    both_months = len(figures) > 1 and max(figures) <= 12  # ruff: ignore[magic-value-comparison] - months of a year
    return both_months or len(match[3]) == 2  # ruff: ignore[magic-value-comparison] - a year without its century


def _timestamp(value: str | dt.date) -> str:
    """
    This function formats an ``updated_after`` argument as an ISO 8601 timestamp with offset.

    Args:
        value (str | dt.date): A timestamp, a date, a period label (its first
            day; a year may be a number) or text pandas parses; a naive value
            is taken as UTC.

    Returns:
        str: Such as ``2026-11-02T00:00:00+00:00``.

    Raises:
        ValueError: If the value cannot be parsed, is a number other than a
            year, or is a day that can be read two ways (``01/11/2026``).
    """
    msg = (
        f"updated_after={value!r} is not a timestamp; write it year first, such "
        "as 2026-11-01 or 2026-11-01T12:00."
    )
    stamp = _period_start(value)
    if stamp is None:
        if isinstance(value, numbers.Number) or _unclear_day(str(value)):
            raise ValueError(msg)
        try:
            stamp = pd.Timestamp(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(msg) from exc
    if pd.isna(stamp):
        raise ValueError(msg)
    if stamp.tzinfo is None:
        stamp = stamp.tz_localize("UTC")
    return stamp.isoformat()
