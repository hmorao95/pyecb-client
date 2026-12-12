"""Tests for :mod:`pyecb.incremental`."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from pyecb import (
    incremental,
)

if TYPE_CHECKING:
    pass


def test_lookback_start_without_dates(tmp_path: Path) -> None:
    """A stored header without rows gives no start."""
    path = tmp_path / "empty.csv"
    path.write_text("key,date,obs_value\n", "utf-8")
    assert incremental._lookback_start(path, 730, tidy=False) is None
