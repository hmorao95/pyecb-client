"""This module holds one live smoke test (opt in with ``-m live``)."""

from __future__ import annotations  # For postponed evaluation of annotations

from typing import TYPE_CHECKING  # For imports needed only by the type checker

import pandas as pd  # For the expected timestamps
import pytest  # For the live marker

from pyecb import (
    EcbClient,  # For the client under test
)

if TYPE_CHECKING:
    pass


@pytest.mark.live
def test_live_exchange_rates_and_structure() -> None:
    """This function checks that the live service gives the USD rate, a quarterly wide frame and the EXR key order."""
    ecb = EcbClient()
    usd = ecb.series("EXR", "D.USD.EUR.SP00.A", start="2024-01-02", end="2024-01-05")
    assert usd["time_period"].tolist() == [
        "2024-01-02",
        "2024-01-03",
        "2024-01-04",
        "2024-01-05",
    ]
    assert set(usd["unit"]) == {"USD"}
    wide = ecb.series(
        "EXR", {"freq": "Q", "currency": ["USD", "JPY"], "currency_denom": "EUR",
                "exr_type": "SP00", "exr_suffix": "A"},
        start="2024-Q1", end="2024", wide=True,
    )  # fmt: skip
    assert wide.shape == (4, 3)
    assert wide["date"].tolist() == [
        pd.Timestamp(f"2024-{m:02d}-01") for m in (1, 4, 7, 10)
    ]
    assert ecb.series("EXR", "D.XXX.EUR.SP00.A").empty
