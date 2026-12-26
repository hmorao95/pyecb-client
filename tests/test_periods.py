"""This module tests :mod:`pyecb.periods`."""

from __future__ import annotations  # For postponed evaluation of annotations

import datetime as dt  # For dates, datetimes and time zones
from typing import (
    TYPE_CHECKING,  # For imports needed only by the type checker
    Any,  # For values of other types
)

import numpy as np  # For numpy years and days
import pandas as pd  # For the expected timestamps
import pytest  # For parametrize and raises

from pyecb import (
    parse_period,  # For the period parser under test
    periods,  # For the bound and timestamp helpers
)

if TYPE_CHECKING:
    pass


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("2025", "2025-01-01"),
        ("2026-S1", "2026-01-01"),
        ("2026-s2", "2026-07-01"),
        ("2024-Q3", "2024-07-01"),
        ("2025-12", "2025-12-01"),
        ("2026-W43", "2026-10-19"),  # the ISO week's Monday
        ("2026-W01", "2025-12-29"),
        ("2026-11-03", "2026-11-03"),
    ],
)
def test_parse_period(label: str, expected: str) -> None:
    """This function checks that each frequency's label maps to the first day of its period."""
    assert parse_period(label) == pd.Timestamp(expected)


@pytest.mark.parametrize(
    "label", ["2024-13", "2024Q2", "2025-W53", "2024-02-30", "24", "2024-H1"]
)
def test_parse_period_rejects(label: str) -> None:
    """This function checks that labels the ECB does not write are rejected."""
    with pytest.raises(ValueError, match="Cannot parse period"):
        parse_period(label)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (2025, "2025-01-01"),
        (np.int64(2025), "2025-01-01"),
        ("2025", "2025-01-01"),
        ("2026-Q3", "2026-07-01"),
        ("2026-W43", "2026-10-19"),
        ("20261101", "2026-11-01"),
        ("30/11/2026", "2026-11-30"),
        ("11.11.2026", "2026-11-11"),
        ("11/2026", "2026-11-01"),
        (np.datetime64("2026-11-01"), "2026-11-01"),
    ],
)
def test_timestamp_spellings(value: Any, expected: str) -> None:
    """This function checks that a year as a number and the ECB's labels are read as such."""
    assert periods._timestamp(value) == f"{expected}T00:00:00+00:00"


@pytest.mark.parametrize(
    "value",
    [
        "01/11/2026",
        "01.11.2026 12:00",
        "01-11-2026",
        "1-11-26",
        "30/11/26",
        5,
        2025.5,
        True,
    ],
)
def test_timestamp_refuses_unclear_values(value: Any) -> None:
    """This function checks that a day that can be read two ways, or a bare number, is refused."""
    with pytest.raises(ValueError, match=r"is not a timestamp; .*2026-11-01"):
        periods._timestamp(value)


def test_bounds_and_timestamps() -> None:
    """This function checks that bounds keep the ECB's labels; dates become ISO days; stamps get an offset."""
    assert periods._bound(None, "start") is None
    assert periods._bound(" 2024-q2 ", "start") == "2024-Q2"
    assert periods._bound(dt.date(2024, 6, 3), "start") == "2024-06-03"
    assert (
        periods._bound(dt.datetime(2024, 6, 3, 15, 0, tzinfo=dt.UTC), "end")
        == "2024-06-03"
    )
    with pytest.raises(ValueError, match=r"end='June' is not a period"):
        periods._bound("June", "end")
    assert periods._timestamp("2026-11-02") == "2026-11-02T00:00:00+00:00"
    assert periods._timestamp(dt.date(2026, 11, 2)) == "2026-11-02T00:00:00+00:00"
    aware = dt.datetime(2026, 11, 2, 14, 15, tzinfo=dt.timezone(dt.timedelta(hours=1)))
    assert periods._timestamp(aware) == "2026-11-02T14:15:00+01:00"
    for bad in ("soon", ""):
        with pytest.raises(ValueError, match="is not a timestamp"):
            periods._timestamp(bad)
