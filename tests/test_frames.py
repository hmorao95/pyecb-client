"""Tests for :mod:`pyecb.frames`."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pandas as pd
import pytest

from pyecb import (
    frames,
)

if TYPE_CHECKING:
    pass


@pytest.mark.parametrize(
    ("unit", "mult", "expected"),
    [
        ("EUR", "6", "EUR millions"),
        ("EUR", "0", "EUR"),
        ("PCPA", float("nan"), "PCPA"),
        ("EUR", "5", "EUR x 10^5"),
        ("EUR", "-3", "EUR thousandths"),
        (float("nan"), "6", pd.NA),
        ("", "0", pd.NA),
        (None, None, pd.NA),
    ],
)
def test_unit_label(unit: object, mult: object, expected: object) -> None:
    """UNIT_MULT folds into the unit."""
    result = frames._unit_label(unit, mult)
    assert result is pd.NA if expected is pd.NA else result == expected


def test_dimension_columns_of_empty_frame() -> None:
    """No rows, no dimensions."""
    assert frames._dimension_columns(pd.DataFrame()) == []
