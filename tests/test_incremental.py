"""This module tests :mod:`pyecb.incremental`."""

from __future__ import annotations  # For postponed evaluation of annotations

import datetime as dt  # For the expected start
from pathlib import Path  # For the stored CSV path
from typing import TYPE_CHECKING  # For imports needed only by the type checker

import pytest  # For parametrize

from pyecb import (
    incremental,  # For the incremental helpers under test
)

if TYPE_CHECKING:
    pass


def test_lookback_start_without_dates(tmp_path: Path) -> None:
    """This function checks that a stored header without rows gives no start."""
    path = tmp_path / "empty.csv"
    path.write_text("key,date,obs_value\n", "utf-8")
    assert incremental._lookback_start(path, 730, tidy=False) is None


@pytest.mark.parametrize("tidy", [False, True])
@pytest.mark.parametrize(
    ("last", "days", "start"),
    [
        ("2025-01-01", 730, "2023-01-01"),  # 2024 was a leap year
        ("2026-01-01", 730, "2024-01-01"),
        ("2024-01-01", 730, "2022-01-01"),
        ("2025-10-01", 730, "2023-10-01"),
        ("2025-01-01", 365, "2024-01-01"),
        ("2025-01-01", 3650, "2015-01-01"),
        ("2026-10-01", 30, "2026-09-01"),
        ("2025-03-01", 395, "2024-01-31"),
        ("2025-01-01", 0, "2025-01-01"),
    ],
)
def test_lookback_counts_calendar_years(
    tmp_path: Path, last: str, days: int, start: str, *, tidy: bool
) -> None:
    """This function checks that every 365 days of the look-back go back one calendar year."""
    path = tmp_path / "x.csv"
    header = "date,ref_area,value,unit" if tidy else "date,key,obs_value,unit"
    path.write_text(f"{header}\n2010-01-01,PT,1,EUR\n{last},PT,1,EUR\n", "utf-8")
    found = incremental._lookback_start(path, days, tidy=tidy)
    assert found == dt.date.fromisoformat(start)
