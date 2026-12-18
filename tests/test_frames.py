"""This module tests :mod:`pyecb.frames`."""

from __future__ import annotations  # For postponed evaluation of annotations

from typing import TYPE_CHECKING  # For imports needed only by the type checker

import pandas as pd  # For building input frames
import pytest  # For parametrize

from pyecb import (
    frames,  # For the frame helpers under test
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
    """This function checks that UNIT_MULT folds into the unit."""
    result = frames._unit_label(unit, mult)
    assert result is pd.NA if expected is pd.NA else result == expected


def test_dimension_columns_of_empty_frame() -> None:
    """This function checks that a frame with no rows has no dimensions."""
    assert frames._dimension_columns(pd.DataFrame()) == []
