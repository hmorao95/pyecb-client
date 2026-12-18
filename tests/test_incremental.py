"""This module tests :mod:`pyecb.incremental`."""

from __future__ import annotations  # For postponed evaluation of annotations

from pathlib import Path  # For the stored CSV path
from typing import TYPE_CHECKING  # For imports needed only by the type checker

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
