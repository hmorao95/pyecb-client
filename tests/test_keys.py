"""Tests for :mod:`pyecb.keys`."""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np
import pytest

from pyecb import (
    build_key,
    keys,
)
from tests.fakes import _EXR_DIMS

if TYPE_CHECKING:
    pass


def test_build_key() -> None:
    """Keys follow the dimension order; missing dimensions are wildcards."""
    assert build_key(_EXR_DIMS, {"freq": "d", "Currency": ["USD", "jpy"]}) == (
        "D.USD+JPY..."
    )
    assert build_key(_EXR_DIMS, {"CURRENCY_DENOM": "EUR", "currency": None}) == (
        "..EUR.."
    )
    assert build_key(_EXR_DIMS, {"currency": "USD+JPY", "exr_type": []}) == (
        ".USD+JPY..."
    )
    assert build_key(_EXR_DIMS, {}) == "...."
    with pytest.raises(ValueError, match=r"Unknown dimension\(s\) REF_AREA"):
        build_key(_EXR_DIMS, {"ref_area": "U2"})


def test_build_key_scalar_codes() -> None:
    """A code that is not text (an int, a numpy int) is one code, not a list."""
    assert build_key(_EXR_DIMS, {"freq": "d", "currency": 5}) == "D.5..."
    assert build_key(_EXR_DIMS, {"currency": np.int64(7)}) == ".7..."


def test_key_and_flow_text() -> None:
    """Keys and flows are upper-cased and checked."""
    assert keys._key_text(" d.usd.eur.sp00.a ") == "D.USD.EUR.SP00.A"
    assert keys._key_text("M..EUR.SP00.A") == "M..EUR.SP00.A"
    with pytest.raises(ValueError, match="is not a series key"):
        keys._key_text("D.USD/../EUR")
    assert keys._flow_ref("exr") == "EXR"
    assert keys._flow_ref("ECB,EXR,1.0") == "ECB,EXR,1.0"
    assert keys._flow_id("ecb,exr,1.0") == "EXR"
    with pytest.raises(ValueError, match="is not a dataflow id"):
        keys._flow_ref("EXR/D")
