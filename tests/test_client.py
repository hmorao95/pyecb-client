"""
This module tests :mod:`pyecb.client`, never on the network.

The fake service is fed to the client by monkeypatching
:meth:`EcbClient._request` (the single HTTP choke point), or a fake
``requests.Session`` is put underneath it.
"""

from __future__ import annotations  # For postponed evaluation of annotations

import builtins  # For faking a missing polars import
import datetime as dt  # For date arguments
import json  # For reading JSON output and error bodies
import logging  # For the level of captured log lines
from pathlib import Path  # For output file paths
from typing import (
    TYPE_CHECKING,  # For type-only imports
    Any,  # For untyped arguments
    cast,  # For passing a numpy count through
)

import numpy as np  # For numpy integer counts
import pandas as pd  # For timestamps and reading written files
import polars as pl  # For the polars DataFrame check
import pytest  # For parametrize, raises, approx and monkeypatch
import requests  # For the connection error a dropped request raises
from wrapkit import incremental as wrapkit_incremental  # For refusing its writes
from wrapkit.incremental import SchemaChangeError  # For the column-change error
from wrapkit.testing import (
    FakeResponse as WrapkitResponse,  # For wrapkit's canned response
)
from wrapkit.testing import FakeSession as WrapkitSession  # For wrapkit's fake session

from pyecb import (
    BASE_URL,  # For the base URL
    RATE_LIMIT,  # For the request limit
    EcbClient,  # For the client under test
    RateLimitError,  # For the rate-limit error
    frames,  # For the frame helpers
    incremental,  # For the incremental module
    structure,  # For a made-up dataflow of three dimensions
)
from pyecb import (
    client as client_module,  # For the client module whose writer is patched
)
from tests.fakes import (
    _EXR_DIMS,  # For the EXR dimension ids
    _EXR_DIMS_LOWER,  # For the lower-case EXR dimension columns
    FakeEcb,  # For the fake service
    FakeResponse,  # For canned responses
    FakeSession,  # For a session answering from a queue
    _load,  # For loading fixtures as text
    _rows,  # For made-up series
    _session_client,  # For a client on a fake session
)

if TYPE_CHECKING:
    pass

# The header of a made-up dataflow with a series per area.
_AREAS = "KEY,FREQ,REF_AREA,TIME_PERIOD,OBS_VALUE,OBS_STATUS"


def test_client_build_key(client: EcbClient, fake: FakeEcb) -> None:
    """This function checks that the client reads the dimension order from the small structure message."""
    assert client.build_key("exr", {"freq": "M", "currency_denom": "EUR"}) == (
        "M..EUR.."
    )
    assert client.build_key("EXR") == "...."
    # One request, with children only (no code lists), remembered.
    assert fake.calls == [("dataflow/ECB/EXR/latest", {"references": "children"})]


# --------------------------------------------------------------------------- #
# Structure
# --------------------------------------------------------------------------- #
def test_dataflows(client: EcbClient, fake: FakeEcb) -> None:
    """This function checks that the dataflow list comes back, with search."""
    flows = client.dataflows()
    assert list(flows.columns) == ["flow", "name", "structure", "version"]
    assert flows["flow"].tolist() == ["EXR", "FM", "HICP", "ICP", "ILM", "MIR", "SAFE"]
    assert flows.set_index("flow").loc["FM", "structure"] == "ECB_FMD2"
    assert client.dataflows("consumer")["flow"].tolist() == ["HICP", "ICP"]
    assert client.dataflows(" exr ")["flow"].tolist() == ["EXR"]
    assert len(fake.calls) == 1  # remembered


def test_dimensions(client: EcbClient) -> None:
    """This function checks that dimensions come in key order, with concept names and code counts."""
    dims = client.dimensions("EXR")
    assert dims["dimension"].tolist() == _EXR_DIMS
    assert dims["position"].tolist() == [1, 2, 3, 4, 5]
    first = dims.iloc[1].to_dict()
    assert first == {
        "position": 2,
        "dimension": "CURRENCY",
        "name": "Currency (test)",
        "codelist": "CL_CURRENCY",
        "codes": 5,
    }


def test_codes(client: EcbClient) -> None:
    """This function checks that codes of a dimension or coded attribute are listed, with search."""
    currencies = client.codes("EXR", "currency")
    assert list(currencies.columns) == ["code", "name"]
    assert "USD" in currencies["code"].tolist()
    assert client.codes("EXR", "CURRENCY", search="dollar").to_dict("records") == [
        {"code": "USD", "name": "Dollar (test)"}
    ]
    assert client.codes("EXR", "unit_mult")["code"].tolist() == ["0", "3", "6"]
    with pytest.raises(ValueError, match="EXR has no dimension 'REF_AREA'"):
        client.codes("EXR", "REF_AREA")
    with pytest.raises(ValueError, match="TITLE is free text"):
        client.codes("EXR", "title")


def test_structure_memo(client: EcbClient, fake: FakeEcb) -> None:
    """This function checks that the full structure also serves later key building."""
    client.dimensions("EXR")
    client.build_key("EXR", {"freq": "D"})
    assert fake.calls == [("dataflow/ECB/EXR/latest", {"references": "descendants"})]


def test_series_long_frame(client: EcbClient, fake: FakeEcb) -> None:
    """This function checks that the long frame has key, dimensions, period, date, value and attributes."""
    frame = client.series("exr", "d.usd.eur.sp00.a", start="2026-10", last_n=3)
    assert list(frame.columns[:10]) == [
        "key", "freq", "currency", "currency_denom", "exr_type", "exr_suffix",
        "time_period", "date", "obs_value", "obs_status",
    ]  # fmt: skip
    assert {"title", "unit", "unit_mult", "decimals", "title_compl"} <= set(
        frame.columns
    )
    assert frame["date"].dtype == "datetime64[ns]"
    assert frame["obs_value"].dtype == "float64"
    assert frame["time_period"].tolist() == ["2026-10-30", "2026-11-02", "2026-11-03"]
    assert frame["obs_value"].tolist() == [1.2345, 1.2381, 1.2297]
    assert frame["unit"].tolist() == ["USD"] * 3
    assert frame["decimals"].iloc[0] == "4"  # attributes stay text
    assert pd.isna(frame["obs_pre_break"].iloc[0])
    path, params = fake.data_calls()[-1]
    assert path == "data/EXR/D.USD.EUR.SP00.A"
    assert params == {
        "format": "csvdata",
        "startPeriod": "2026-10",
        "lastNObservations": "3",
    }


def test_series_quoted_comment_and_codes(client: EcbClient) -> None:
    """This function checks that quoted comments with commas survive; codes keep leading zeros."""
    frame = client.series("ICP", "M.U2.N.000000.4.ANR")
    assert frame["icp_item"].tolist() == ["000000"] * 3
    assert frame["obs_com"].iloc[1].startswith("Made-up comment for the tests,")
    assert frame["obs_status"].tolist() == ["E", "A", "A"]


def test_series_parameters(client: EcbClient, fake: FakeEcb) -> None:
    """This function checks that every query option reaches the request."""
    client.series(
        "EXR", "D.USD.EUR.SP00.A", start=dt.date(2026, 1, 1), end="2026-12",
        first_n=5, attributes=False, updated_after="2026-11-01T12:00",
    )  # fmt: skip
    assert fake.data_calls()[-1][1] == {
        "format": "csvdata",
        "startPeriod": "2026-01-01",
        "endPeriod": "2026-12",
        "updatedAfter": "2026-11-01T12:00:00+00:00",
        "firstNObservations": "5",
        "detail": "dataonly",
    }


def test_series_numpy_counts(client: EcbClient, fake: FakeEcb) -> None:
    """This function checks that a numpy integer is a whole number like an int."""
    # Typed as int; at run time any integral number (a numpy count) works.
    client.series("EXR", "D.USD.EUR.SP00.A", last_n=cast("int", np.int64(2)))
    assert fake.data_calls()[-1][1]["lastNObservations"] == "2"


def test_series_dict_and_missing_key(client: EcbClient, fake: FakeEcb) -> None:
    """This function checks that a mapping is built into a key; no key means every series."""
    frame = client.series(
        "EXR",
        {"freq": "M", "currency_denom": "EUR", "exr_type": "SP00", "exr_suffix": "A"},
        last_n=1,
    )
    assert fake.data_calls()[-1][0] == "data/EXR/M..EUR.SP00.A"
    assert frame["currency"].tolist() == ["ARS", "AUD", "BGN", "BRL"]
    assert client.series("EXR").empty
    assert client.series("EXR", "  ").empty
    assert [p for p, _ in fake.data_calls()[-2:]] == ["data/EXR/....", "data/EXR/...."]


@pytest.mark.parametrize("key", [None, "  ", {}, ".."])
def test_every_series_of_three_dimensions(
    client: EcbClient, fake: FakeEcb, key: Any
) -> None:
    """This function checks that a key of two dots, a step to the parent folder in an address, is left out."""
    dims = tuple(structure._Component(d, i, None) for i, d in enumerate("ABC", start=1))
    client._structures["EST", False] = structure._Structure(
        "EST", "", "", dims, (), {}, {}
    )
    fake.tables["EST"] = [
        "KEY,A,B,C,TIME_PERIOD,OBS_VALUE,OBS_STATUS",
        *_rows("EST.B.X.WT", {"2026-12-23": 2.5}),
        *_rows("EST.B.Y.WT", {"2026-12-23": 2.6}),
    ]
    assert client.series("EST", key)["b"].tolist() == ["X", "Y"]
    assert client.series("EST", "B..")["b"].tolist() == ["X", "Y"]
    assert [p for p, _ in fake.data_calls()] == ["data/EST", "data/EST/B.."]


@pytest.mark.parametrize(
    ("path", "labels", "dates"),
    [
        ("data/FM/B.U2.EUR.4F.KR.MRR_FR.LEV", ["2026-06-17", "2026-09-16"], ["2026-06-17", "2026-09-16"]),
        ("data/ILM/W.U2.C.T000000.Z5.Z01", ["2026-W43", "2026-W44"], ["2026-10-19", "2026-10-26"]),
        ("data/SAFE/H.U2.SME.A.0.0.0.Q0B....", ["2026-S1"] * 3, ["2026-01-01"] * 3),
    ],
)  # fmt: skip
def test_series_frequencies(
    client: EcbClient, path: str, labels: list[str], dates: list[str]
) -> None:
    """This function checks that business-daily, weekly and half-yearly labels map to period starts."""
    flow, key = path.removeprefix("data/").split("/", 1)
    frame = client.series(flow, key)
    assert frame["time_period"].tolist() == labels
    assert frame["date"].tolist() == [pd.Timestamp(d) for d in dates]


def test_series_sorted_by_key_then_date(client: EcbClient) -> None:
    """This function checks that annual and quarterly rows of two currencies sort by key, then date."""
    frame = client.series("EXR", "Q+A.USD+JPY.EUR.SP00.A")
    assert frame["key"].drop_duplicates().tolist() == [
        "EXR.A.JPY.EUR.SP00.A",
        "EXR.A.USD.EUR.SP00.A",
        "EXR.Q.JPY.EUR.SP00.A",
        "EXR.Q.USD.EUR.SP00.A",
    ]
    quarterly = frame[frame["key"] == "EXR.Q.USD.EUR.SP00.A"]
    assert quarterly["date"].is_monotonic_increasing


def test_series_no_match_is_empty(client: EcbClient) -> None:
    """This function checks that a query that matches nothing gives empty frames in every shape."""
    assert client.series("EXR", "D.XXX.EUR.SP00.A").empty
    tidy = client.series("EXR", "D.XXX.EUR.SP00.A", tidy=True)
    assert list(tidy.columns) == ["date", "value", "unit"]
    wide = client.series("EXR", "D.XXX.EUR.SP00.A", wide=True)
    assert list(wide.columns) == ["date"]


def _forecasts(edition: int, ahead: int = 2) -> list[str]:
    """
    This function builds a made-up annual dataflow with forecasts, every year new in each edition.

    Args:
        edition (int): Its number, the value of every year.
        ahead (int): Years after the current one.

    Returns:
        list[str]: The header and the rows of the dataflow.
    """
    last = pd.Timestamp.now().year + ahead
    values = {str(y): float(edition) for y in range(last - 12, last + 1)}
    return [_AREAS, *_rows("AME.A.DEU", values)]


def test_future_start_returns_forecasts(client: EcbClient, fake: FakeEcb) -> None:
    """This function checks that a start in the future is asked for: some dataflows hold forecasts."""
    fake.tables["AME"] = _forecasts(1)
    ahead = str(pd.Timestamp.now().year + 1)
    frame = client.series("AME", "A.DEU", start=ahead)
    assert frame["time_period"].tolist() == [ahead, str(int(ahead) + 1)]
    assert fake.data_calls()[-1][1]["startPeriod"] == ahead


def test_future_start_rejected_is_empty() -> None:
    """This function checks that a 400 is no observations for a start in the future, and an error for another."""
    page = "<html><title>European Central Bank</title>blocked</html>"
    ecb = _session_client(FakeSession(*(FakeResponse(400, None, page),) * 4))
    key = "D.USD.EUR.SP00.A"
    assert ecb.series("EXR", key, start="2999").empty
    assert list(ecb.series("EXR", key, start="2999", wide=True).columns) == ["date"]
    tidy = ecb.series("EXR", key, start="2999", tidy=True)
    assert list(tidy.columns) == ["date", "value", "unit"]
    with pytest.raises(RuntimeError, match=r"HTTP 400\).*number of dimensions"):
        ecb.series("EXR", key, start="2024")


def test_series_argument_errors(client: EcbClient) -> None:
    """This function checks that bad combinations and counts are rejected before any request."""
    with pytest.raises(ValueError, match="Pick one of wide=True and tidy=True"):
        client.series("EXR", "D.USD.EUR.SP00.A", wide=True, tidy=True)
    with pytest.raises(ValueError, match="is after end"):
        client.series("EXR", "D.USD.EUR.SP00.A", start="2025", end="2024-Q4")
    for bad in (0, -1, True):
        with pytest.raises(ValueError, match="last_n must be a positive whole number"):
            client.series("EXR", "D.USD.EUR.SP00.A", last_n=bad)


@pytest.mark.parametrize(
    ("start", "end"),
    [
        ("2024-07", "2024"),
        ("2024-Q3", "2024"),
        ("2024-S2", "2024-Q4"),
        ("2024-06-15", "2024-06"),
        ("2024-12-31", "2024"),
        ("2024-07-05", "2024-W27"),  # the ISO week runs 1 to 7 July
        ("2024-06", "2024-06"),
    ],
)
def test_end_covers_its_period(
    client: EcbClient, fake: FakeEcb, start: str, end: str
) -> None:
    """This function checks that a start inside the end's period is a valid range and is sent as given."""
    client.series("EXR", "D.USD.EUR.SP00.A", start=start, end=end)
    asked = fake.data_calls()[-1][1]
    assert (asked["startPeriod"], asked["endPeriod"]) == (start, end)


@pytest.mark.parametrize(
    ("start", "end"),
    [
        ("2025", "2024"),
        ("2025-01", "2024"),
        ("2024-07", "2024-S1"),
        ("2024-07-01", "2024-06"),
        ("2024-07-08", "2024-W27"),
        ("2024-06-16", "2024-06-15"),
    ],
)
def test_start_after_end_period_is_rejected(
    client: EcbClient, fake: FakeEcb, start: str, end: str
) -> None:
    """This function checks that a start after the last day of the end's period is rejected unasked."""
    with pytest.raises(ValueError, match="is after end"):
        client.series("EXR", "D.USD.EUR.SP00.A", start=start, end=end)
    assert fake.data_calls() == []


# --------------------------------------------------------------------------- #
# Wide and tidy shapes
# --------------------------------------------------------------------------- #
def test_wide_shape(client: EcbClient) -> None:
    """This function checks that the wide shape has one column per series key, by date."""
    wide = client.series("EXR", "Q+A.USD+JPY.EUR.SP00.A", wide=True)
    assert list(wide.columns) == [
        "date",
        "EXR.A.JPY.EUR.SP00.A",
        "EXR.A.USD.EUR.SP00.A",
        "EXR.Q.JPY.EUR.SP00.A",
        "EXR.Q.USD.EUR.SP00.A",
    ]
    assert wide["date"].is_monotonic_increasing
    row = wide.set_index("date").loc[pd.Timestamp("2025-01-01")]
    assert row["EXR.A.USD.EUR.SP00.A"] == pytest.approx(1.2398765432101)
    assert row["EXR.Q.USD.EUR.SP00.A"] == pytest.approx(1.2234567890123)


def test_tidy_shape(client: EcbClient) -> None:
    """This function checks that the tidy shape has date, the key's dimensions, value and unit."""
    tidy = client.series("ILM", "W.U2.C.T000000.Z5.Z01", tidy=True)
    assert list(tidy.columns) == [
        "date", "freq", "ref_area", "bs_rep_sector", "bs_item", "count_area",
        "currency_trans", "value", "unit",
    ]  # fmt: skip
    assert tidy["unit"].tolist() == ["EUR millions"] * 2  # UNIT_MULT 6
    assert tidy["value"].tolist() == [4321987.0, 4330456.0]
    assert str(tidy["freq"].dtype) == "string"
    rates = client.series("FM", "B.U2.EUR.4F.KR.MRR_FR.LEV", tidy=True)
    assert set(rates["unit"]) == {"PCPA"}
    exr = client.series("EXR", "Q+A.USD+JPY.EUR.SP00.A", tidy=True)
    assert exr[["freq", "currency"]].drop_duplicates().to_numpy().tolist() == [
        ["A", "JPY"], ["A", "USD"], ["Q", "JPY"], ["Q", "USD"],
    ]  # fmt: skip


def test_tidy_without_attributes(client: EcbClient, fake: FakeEcb) -> None:
    """This function checks that without attributes there is no unit."""
    fake.answers["data/EXR/D.USD.EUR.SP00.A"] = (
        "KEY,FREQ,CURRENCY,CURRENCY_DENOM,EXR_TYPE,EXR_SUFFIX,TIME_PERIOD,OBS_VALUE\n"
        "EXR.D.USD.EUR.SP00.A,D,USD,EUR,SP00,A,2020-01-02,1.1193\n"
    )
    tidy = client.series("EXR", "D.USD.EUR.SP00.A", attributes=False, tidy=True)
    assert tidy["unit"].isna().all()
    assert tidy["value"].tolist() == [1.1193]


def _bps(*rows: tuple[str, str], attributes: bool = True) -> str:
    """
    This function builds a made-up balance-of-payments answer, whose unit is a dimension.

    Args:
        *rows (tuple[str, str]): Period and value of each observation.
        attributes (bool): Whether the answer has the attributes, as without
            ``detail=dataonly``.

    Returns:
        str: The ``csvdata`` body.
    """
    head = "KEY,FREQ,REF_AREA,UNIT_MEASURE,TIME_PERIOD,OBS_VALUE"
    lines: list[str] = [head + ",OBS_STATUS,UNIT_MULT" * attributes]
    lines += [
        f"BPS.Q.I9.EUR,Q,I9,EUR,{period},{value}" + ",A,6" * attributes
        for period, value in rows
    ]
    return "\n".join(lines) + "\n"


def test_tidy_unit_measure(client: EcbClient, fake: FakeEcb) -> None:
    """This function checks that a UNIT_MEASURE dimension gives the unit, with the multiplier."""
    fake.answers["data/BPS/Q.I9.EUR"] = _bps(("2025-Q4", "12345.6"))
    tidy = client.series("BPS", "Q.I9.EUR", tidy=True)
    assert tidy["unit"].tolist() == ["EUR millions"]
    assert tidy["unit_measure"].tolist() == ["EUR"]
    assert tidy["value"].tolist() == [12345.6]


def test_tidy_unit_measure_without_multiplier(client: EcbClient, fake: FakeEcb) -> None:
    """This function checks that no unit is claimed when the answer leaves out the multiplier."""
    fake.answers["data/BPS/Q.I9.EUR"] = _bps(("2025-Q4", "1.5"), attributes=False)
    tidy = client.series("BPS", "Q.I9.EUR", attributes=False, tidy=True)
    assert tidy["unit"].isna().all()


def test_update_csv_fills_missing_units(
    client: EcbClient, fake: FakeEcb, tmp_path: Path
) -> None:
    """This function checks that a stored tidy CSV without units gets them for the rows fetched again."""
    path = tmp_path / "bps.csv"
    path.write_text(
        "date,freq,ref_area,unit_measure,value,unit\n"
        "2020-01-01,Q,I9,EUR,1.0,\n2025-10-01,Q,I9,EUR,2.0,\n",
        encoding="utf-8",
    )
    fake.answers["data/BPS/Q.I9.EUR"] = _bps(("2025-Q4", "2.0"))
    delta = client.update_csv(path, "BPS", "Q.I9.EUR", tidy=True)
    assert len(delta) == 1
    units = pd.read_csv(path)["unit"]
    assert units.isna().tolist() == [True, False]

    fake.answers["data/BPS/Q.I9.EUR"] = _bps(("2020-Q1", "1.0"), ("2025-Q4", "2.0"))
    delta = client.update_csv(path, "BPS", "Q.I9.EUR", tidy=True, start="2020")
    assert len(delta) == 1
    stored = pd.read_csv(path)
    assert stored["unit"].tolist() == ["EUR millions"] * 2
    assert stored["value"].tolist() == [1.0, 2.0]


def _growth(*rows: tuple[str, str, float, str]) -> list[str]:
    """
    This function builds made-up national accounts, whose unit is a dimension.

    Args:
        *rows (tuple[str, str, float, str]): Transformation, period, value and
            multiplier of each observation.

    Returns:
        list[str]: The header and the rows of the dataflow.
    """
    head = "KEY,FREQ,UNIT_MEASURE,TRANSFORMATION,TIME_PERIOD,OBS_VALUE,OBS_STATUS,UNIT_MULT"
    lines = [
        line
        for code, period, value, mult in rows
        for line in _rows(f"MNA.Q.EUR.{code}", {period: value}, f"A,{mult}")
    ]
    return [head, *lines]


def test_tidy_growth_rates_have_no_unit(client: EcbClient, fake: FakeEcb) -> None:
    """This function checks that growth rates and contributions do not get the unit of the level."""
    growth = ("ACR", "C4G", "F12", "FO1", "G1", "GO1", "GY")
    levels = ("C4", "CY", "D1", "N", "_Z")
    fake.tables["MNA"] = _growth(
        *((code, "2025-Q4", 1.1, "1") for code in growth),
        *((code, "2025-Q4", 3300.0, "6") for code in levels),
    )
    tidy = client.series("MNA", "Q.EUR.", tidy=True).set_index("transformation")
    assert tidy.loc[list(growth), "unit"].isna().all()
    assert set(tidy.loc[list(levels), "unit"]) == {"EUR millions"}
    assert set(tidy["unit_measure"]) == {"EUR"}


def test_update_csv_clears_the_units_of_stored_growth_rates(
    client: EcbClient, fake: FakeEcb, tmp_path: Path
) -> None:
    """This function checks that a file of 0.4.0 does not keep two units for one growth rate."""
    path = tmp_path / "gdp.csv"
    path.write_text(
        "date,freq,unit_measure,transformation,value,unit\n"
        "2001-01-01,Q,EUR,G1,0.4,EUR tens\n"  # ended before the window
        "2015-01-01,Q,EUR,GY,1.25,EUR tens\n2025-10-01,Q,EUR,GY,1.1,EUR tens\n"
        "2015-01-01,Q,EUR,N,3000.0,EUR millions\n2025-10-01,Q,EUR,N,3300.0,EUR millions\n",
        encoding="utf-8",
    )
    fake.tables["MNA"] = _growth(
        ("GY", "2015-Q1", 1.25, "1"), ("GY", "2025-Q4", 1.1, "1"),
        ("N", "2015-Q1", 3000.0, "6"), ("N", "2025-Q4", 3300.0, "6"),
    )  # fmt: skip
    delta = client.update_csv(path, "MNA", "Q.EUR.", tidy=True, start="2025")
    assert delta["transformation"].tolist() == ["G1", "GY", "GY"]
    assert delta["unit"].isna().all()
    stored = pd.read_csv(path)
    assert stored["unit"].isna().tolist() == [True, True, True, False, False]
    assert stored["value"].tolist() == [0.4, 1.25, 1.1, 3000.0, 3300.0]
    assert client.update_csv(path, "MNA", "Q.EUR.", tidy=True).empty


def test_update_csv_keeps_a_unit_the_ecb_names(
    client: EcbClient, fake: FakeEcb, tmp_path: Path
) -> None:
    """This function checks that a growth rate keeps the unit of its own attribute UNIT, fetched again or not."""
    path = tmp_path / "pay.csv"
    head = "KEY,FREQ,UNIT_MEASURE,TRANSFORMATION,TIME_PERIOD,OBS_VALUE,UNIT,UNIT_MULT"
    values = {"2015-Q1": 1.0, "2025-Q4": 2.0}
    fake.tables["PAY"] = [
        head,
        *_rows("PAY.Q.EUR.F4", values, ",0"),  # the attribute is empty
        *_rows("PAY.Q.EUR.G1", {"2015-Q1": 3.0}, "EUR,0"),
        *_rows("PAY.Q.EUR.GY", values, "EUR,0"),
    ]
    client.update_csv(path, "PAY", "Q.EUR.", tidy=True)
    for start in (None, "2025"):
        assert client.update_csv(path, "PAY", "Q.EUR.", tidy=True, start=start).empty
    # Version 0.4.0 used UNIT_MEASURE where the attribute was empty.
    stored = pd.read_csv(path).assign(unit="EUR")
    stored.to_csv(path, index=False)
    delta = client.update_csv(path, "PAY", "Q.EUR.", tidy=True, start="2025")
    assert delta["transformation"].tolist() == ["F4", "F4"]
    units = pd.read_csv(path)["unit"].fillna("").tolist()
    assert units == ["", "", "EUR", "EUR", "EUR"]


def _with_delete(text: str) -> str:
    """This function marks the first observation of an updatedAfter answer as deleted."""
    lines = text.splitlines()
    first = lines[1].rsplit(",", 1)[0] + ",Delete"
    return "\n".join([lines[0], first, *lines[2:]]) + "\n"


def test_updated_after_actions(client: EcbClient, fake: FakeEcb) -> None:
    """This function checks that the long frame keeps ``action``; tidy and wide leave deletions out."""
    fake.updated = _with_delete(fake.updated)
    long = client.series("EXR", "D.USD.EUR.SP00.A", updated_after="2026-11-01")
    assert long["action"].tolist() == ["Delete", "Replace"]
    tidy = client.series(
        "EXR", "D.USD.EUR.SP00.A", updated_after="2026-11-01", tidy=True
    )
    assert tidy["date"].tolist() == [pd.Timestamp("2026-11-03")]
    wide = client.series(
        "EXR", "D.USD.EUR.SP00.A", updated_after="2026-11-01", wide=True
    )
    assert wide["date"].tolist() == [pd.Timestamp("2026-11-03")]


def test_series_info(client: EcbClient, fake: FakeEcb) -> None:
    """This function checks that series descriptions come back without observations."""
    info = client.series_info("EXR", "M.USD+JPY.EUR.SP00.A")
    assert info["key"].tolist() == ["EXR.M.USD.EUR.SP00.A", "EXR.M.JPY.EUR.SP00.A"]
    assert info["title"].iloc[1] == "Test rate JPY/EUR"
    assert "time_period" not in info.columns
    assert fake.data_calls()[-1][1] == {"format": "csvdata", "detail": "nodata"}
    assert frames._dimension_columns(info) == _EXR_DIMS_LOWER


def test_polars_output(client: EcbClient) -> None:
    """This function checks that polars output works, long or tidy."""
    out = client.series("EXR", "D.USD.EUR.SP00.A", as_polars=True)
    assert isinstance(out, pl.DataFrame)
    assert out.height == 3
    tidy = client.series("EXR", "D.USD.EUR.SP00.A", tidy=True, as_polars=True)
    assert tidy.columns[-2:] == ["value", "unit"]


def test_polars_missing_gives_hint(
    client: EcbClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """This function checks that without polars the error names the extra."""
    real_import = builtins.__import__

    def fake_import(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "polars":
            raise ImportError(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    with pytest.raises(ImportError, match=r"pyecb-client\[polars\]"):
        client.series("EXR", "D.USD.EUR.SP00.A", as_polars=True)


def test_request_decodes_utf8_and_never_caches() -> None:
    """This function checks that answers are decoded as UTF-8; a repeat request goes to the service again."""
    body = "KEY,TITLE\nX.A,Złoty/Euro\n"
    session = FakeSession(FakeResponse(200, text=body), FakeResponse(200, text=body))
    ecb = _session_client(session)
    params = [("format", "csvdata")]
    assert ecb._request("data/EXR/A", params).endswith("Złoty/Euro\n")
    call = session.calls[0]
    assert call["url"] == f"{BASE_URL}/data/EXR/A"
    assert call["params"] == params
    assert "Złoty" in ecb._request("data/EXR/A", params)
    assert len(session.calls) == 2
    assert not hasattr(ecb, "cache_dir")


def test_no_series_is_empty() -> None:
    """This function checks that a 404 "No Series" answer is empty with missing_ok, an error without."""
    not_found = json.loads(_load("error_404.json"))
    session = FakeSession(FakeResponse(404, not_found), FakeResponse(404, not_found))
    ecb = _session_client(session)
    assert not ecb._request("data/EXR/D.XXX.EUR.SP00.A", missing_ok=True)
    with pytest.raises(
        RuntimeError,
        match=r"HTTP 404\) for data/EXR/D.XXX.EUR.SP00.A: No Series was returned for the query$",
    ):
        ecb._request("data/EXR/D.XXX.EUR.SP00.A")


def test_http_errors_are_short() -> None:
    """This function checks that error answers become one short line."""
    session = FakeSession(
        FakeResponse(404, json.loads(_load("error_404_flow.json"))),
        FakeResponse(
            400, None, "<html><title>European Central Bank</title>blocked</html>"
        ),
        FakeResponse(406, {"title": "Not Acceptable", "status": 406}),
        FakeResponse(500, None, "Internal error"),
        FakeResponse(503, None, ""),
        FakeResponse(400, ["odd"]),
    )
    ecb = _session_client(session, max_retries=0)
    with pytest.raises(
        RuntimeError, match=r"HTTP 404\) for dataflow/ECB/NOPE: No results found\.$"
    ):
        ecb._request("dataflow/ECB/NOPE", missing_ok=True)
    with pytest.raises(RuntimeError, match="number of dimensions in the key"):
        ecb._request("data/EXR/D.USD")
    with pytest.raises(RuntimeError, match="Not Acceptable"):
        ecb._request("data/EXR/D.USD")
    with pytest.raises(RuntimeError, match="Internal error"):
        ecb._request("data/EXR/D.USD")
    with pytest.raises(RuntimeError, match=r"HTTP 503.*Reason"):
        ecb._request("data/EXR/D.USD")
    with pytest.raises(RuntimeError, match=r"\['odd'\]"):
        ecb._request("data/EXR/D.USD")


def test_retries_on_server_errors(sleeps: list[float]) -> None:
    """This function checks that a 503 is retried, after a back-off."""
    session = FakeSession(FakeResponse(503, None, "busy"), FakeResponse(200, text="ok"))
    ecb = _session_client(session, max_retries=2)
    assert ecb._request("data/X/Y") == "ok"
    assert len(session.calls) == 2
    assert sleeps == [1.0]


def test_rate_limit_default_and_ceiling() -> None:
    """This function checks that the default rate is the limit; slower is kept, faster raises."""
    assert RATE_LIMIT.interval == pytest.approx(1.0)
    assert "no published limit" in RATE_LIMIT.source
    assert EcbClient()._throttle.interval == pytest.approx(1.0)
    slow = EcbClient(requests_per_second=0.25)
    assert slow._throttle.interval == pytest.approx(4.0)
    with pytest.raises(RateLimitError, match="exceeds the provider's limit"):
        EcbClient(requests_per_second=2.0)


@pytest.mark.parametrize("rate", [None, 0])
def test_rate_limit_cannot_be_disabled(rate: float | None) -> None:
    """This function checks that ``None`` and ``0`` mean the limit's rate, not "no throttle"."""
    ecb = EcbClient(requests_per_second=rate)
    assert ecb._throttle.interval == pytest.approx(RATE_LIMIT.interval)


def test_every_request_waits_on_shared_throttle(sleeps: list[float]) -> None:
    """This function checks that requests, retries included, are spaced; clients share one budget."""
    first = FakeSession(FakeResponse(200, text="a"))
    second = FakeSession(FakeResponse(503, None, "busy"), FakeResponse(200, text="b"))
    assert _session_client(first)._request("data/X/A") == "a"
    assert not sleeps  # the first request never waits
    other = _session_client(second, max_retries=1)
    assert other._request("data/X/B") == "b"
    # The second client's first attempt waits 1 s behind the first client's
    # request; the retry's 1 s back-off already spaces the retry, so the
    # throttle adds no wait (the test clock moves only by the sleeps).
    assert sleeps == [1.0, 1.0]
    assert len(second.calls) == 2


def test_retry_after_is_honoured(sleeps: list[float]) -> None:
    """This function checks that a 429's Retry-After is waited out in full, and the retry is throttled."""
    busy = FakeResponse(429, None, "slow down")
    busy.headers["Retry-After"] = "90"
    session = FakeSession(busy, FakeResponse(200, text="ok"))
    assert _session_client(session, max_retries=1)._request("data/X/Y") == "ok"
    assert 90.0 in sleeps
    assert len(session.calls) == 2


def test_repeat_requests_are_all_throttled(sleeps: list[float]) -> None:
    """This function checks that with no cache, every repeat of a request is sent and waits its turn."""
    session = FakeSession(*(FakeResponse(200, text="x") for _ in range(3)))
    ecb = _session_client(session)
    for _ in range(3):
        assert ecb._request("data/X/Y") == "x"
    assert len(session.calls) == 3
    assert len(sleeps) == 2


def test_default_session() -> None:
    """This function checks that the default client sends the package User-Agent and names itself."""
    ecb = EcbClient()
    assert "pyecb-client" in str(ecb.session.headers["User-Agent"])
    assert repr(ecb) == "EcbClient(timeout=60.0)"
    assert repr(EcbClient(timeout=5)) == "EcbClient(timeout=5)"


def test_callers_session_keeps_its_user_agent() -> None:
    """This function checks that a caller's own User-Agent is kept; requests' stock one is replaced."""
    custom = WrapkitSession(WrapkitResponse(text="a"))
    custom.headers["User-Agent"] = "custom/1.0"
    EcbClient(session=custom)._request("dataflow/ECB")
    assert "headers" not in custom.calls[0][2]
    stock = WrapkitSession(WrapkitResponse(text="b"))
    EcbClient(session=stock)._request("dataflow/ECB")
    assert "pyecb-client" in stock.calls[0][2]["headers"]["User-Agent"]


def test_close_and_context_manager(monkeypatch: pytest.MonkeyPatch) -> None:
    """This function checks that the client closes a session it made, never a caller's."""
    closed: list[bool] = []
    with EcbClient() as ecb:
        monkeypatch.setattr(ecb.session, "close", lambda: closed.append(True))
    assert closed
    theirs = WrapkitSession()
    with EcbClient(session=theirs):
        pass
    assert not theirs.closed


def test_transport_error_is_raised_as_its_type() -> None:
    """This function checks that a dropped connection, once retries are spent, keeps its requests type."""
    session = WrapkitSession(requests.ConnectionError("down"))
    with pytest.raises(requests.ConnectionError, match="down"):
        EcbClient(session=session, max_retries=0)._request("data/X/Y")


def test_writers(client: EcbClient, tmp_path: Path) -> None:
    """This function checks that the CSV, Excel, Parquet and JSON writers work."""
    key = "D.USD.EUR.SP00.A"
    assert client.to_csv(tmp_path / "a.csv", "EXR", key).exists()
    assert client.to_excel(tmp_path / "a.xlsx", "EXR", key, tidy=True).exists()
    assert client.to_parquet(
        tmp_path / "a.parquet", "EXR", key, as_polars=True
    ).exists()
    written = client.to_json(tmp_path / "a.json", "EXR", key, wide=True)
    records = json.loads(written.read_text("utf-8"))
    assert records[0]["EXR.D.USD.EUR.SP00.A"] == pytest.approx(1.2345)
    assert pd.read_parquet(tmp_path / "a.parquet")["obs_value"].tolist() == [
        1.2345,
        1.2381,
        1.2297,
    ]


def test_new_observations(client: EcbClient, fake: FakeEcb, tmp_path: Path) -> None:
    """This function checks that only rows missing from (or changed in) the existing extract come back."""
    key = "D.USD.EUR.SP00.A"
    stored = client.series("EXR", key).iloc[:2]
    stored.to_csv(tmp_path / "old.csv", index=False)
    new = client.new_observations(tmp_path / "old.csv", "EXR", key)
    assert new["time_period"].tolist() == ["2026-11-03"]
    revised = stored.copy()
    revised.loc[0, "obs_value"] = 9.9
    again = client.new_observations(revised, "EXR", key)
    assert again["time_period"].tolist() == ["2026-10-30", "2026-11-03"]
    assert client.new_observations(revised, "EXR", key, include_revisions=False)[
        "time_period"
    ].tolist() == ["2026-11-03"]
    tidy = client.new_observations(tmp_path / "missing.csv", "EXR", key, tidy=True)
    assert len(tidy) == 3
    assert client.new_observations(stored, "EXR", "D.XXX.EUR.SP00.A").empty
    with pytest.raises(ValueError, match="not wide=True"):
        client.new_observations(stored, "EXR", key, wide=True)


def test_new_observations_shape_mismatch(client: EcbClient, tmp_path: Path) -> None:
    """This function checks that an existing extract in the other shape is refused, as in update_csv."""
    key = "D.USD.EUR.SP00.A"
    client.update_csv(tmp_path / "tidy.csv", "EXR", key, tidy=True)
    with pytest.raises(ValueError, match="no 'obs_value' column; is it a long"):
        client.new_observations(tmp_path / "tidy.csv", "EXR", key)
    long = client.series("EXR", key)
    with pytest.raises(ValueError, match="no 'value' column; is it a tidy"):
        client.new_observations(long, "EXR", key, tidy=True)


def _no_writes(monkeypatch: pytest.MonkeyPatch) -> None:
    """This function makes any write of an extract fail, to prove a file is left alone."""

    def refuse(*_args: Any, **_kwargs: Any) -> Path:
        msg = "the file should not be rewritten"
        raise AssertionError(msg)

    # The client writes a new extract; incremental removes deleted rows from a
    # stored one, and wrapkit's update_frame writes the update.
    monkeypatch.setattr(client_module, "write_frame", refuse)
    monkeypatch.setattr(incremental, "write_frame", refuse)
    monkeypatch.setattr(wrapkit_incremental, "write_frame", refuse)


@pytest.mark.parametrize("tidy", [False, True])
def test_update_csv_lookback(
    client: EcbClient,
    fake: FakeEcb,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    tidy: bool,
) -> None:
    """This function checks that update_csv creates, then re-fetches a look-back window: no-op, then an old revision."""
    path = tmp_path / "usd.csv"
    key = "D.USD.EUR.SP00.A"
    first = client.update_csv(path, "EXR", key, start="2026-10", tidy=tidy)
    assert len(first) == 3
    assert "updatedAfter" not in fake.data_calls()[-1][1]
    before = path.read_bytes()
    # Unchanged answer: nothing to do, the file is not rewritten.
    with monkeypatch.context() as patch:
        _no_writes(patch)
        assert client.update_csv(path, "EXR", key, tidy=tidy).empty
    asked = fake.data_calls()[-1][1]
    assert asked["startPeriod"] == "2024-11-03"  # 2026-11-03 less 730 days
    assert "updatedAfter" not in asked
    assert path.read_bytes() == before
    # The file was just written (a fresh modification time), yet a revision of
    # its oldest observation is still picked up.
    path.touch()
    path_key = "data/EXR/D.USD.EUR.SP00.A"
    fake.answers[path_key] = fake.answers[path_key].replace(",1.2345,", ",1.1000,")
    delta = client.update_csv(path, "EXR", key, tidy=tidy)
    value = "value" if tidy else "obs_value"
    assert delta[value].tolist() == [1.1]
    assert delta["date"].tolist() == [pd.Timestamp("2026-10-30")]
    stored = pd.read_csv(path, dtype=str)
    assert stored["date"].str[:10].tolist() == [
        "2026-10-30",
        "2026-11-02",
        "2026-11-03",
    ]
    assert stored[value].tolist() == ["1.1", "1.2381", "1.2297"]


def test_update_csv_lookback_options(
    client: EcbClient, fake: FakeEcb, tmp_path: Path
) -> None:
    """This function checks that an explicit start wins; lookback_days sets the margin."""
    path = tmp_path / "usd.csv"
    key = "D.USD.EUR.SP00.A"
    client.update_csv(path, "EXR", key)
    client.update_csv(path, "EXR", key, start="2026-10")
    assert fake.data_calls()[-1][1]["startPeriod"] == "2026-10"
    client.update_csv(path, "EXR", key, lookback_days=3)
    assert fake.data_calls()[-1][1]["startPeriod"] == "2026-10-31"
    with pytest.raises(ValueError, match="lookback_days must be zero or more"):
        client.update_csv(path, "EXR", key, lookback_days=-1)


@pytest.mark.parametrize("tidy", [False, True])
def test_update_csv_lookback_from_earliest_series(
    client: EcbClient, fake: FakeEcb, tmp_path: Path, *, tidy: bool
) -> None:
    """This function checks that the window starts before the series whose data end first."""
    path = tmp_path / "fx.csv"
    key = "Q+A.USD+JPY.EUR.SP00.A"
    client.update_csv(path, "EXR", key, tidy=tidy)
    client.update_csv(path, "EXR", key, tidy=tidy, lookback_days=0)
    # Annual series end at 2025 (2025-01-01), quarterly ones at 2025-Q4.
    assert fake.data_calls()[-1][1]["startPeriod"] == "2025-01-01"


@pytest.mark.parametrize("tidy", [False, True])
def test_update_csv_updated_after_revises_and_deletes(
    client: EcbClient, fake: FakeEcb, tmp_path: Path, *, tidy: bool
) -> None:
    """This function checks that an explicit updated_after fetches the delta and applies deletions."""
    path = tmp_path / "usd.csv"
    key = "D.USD.EUR.SP00.A"
    client.update_csv(path, "EXR", key, tidy=tidy)
    # A revision of 2026-11-03 and a deletion of 2026-11-02.
    fake.updated = _with_delete(fake.updated).replace(",1.2297,", ",1.2000,")
    delta = client.update_csv(path, "EXR", key, updated_after="2026-11-01", tidy=tidy)
    asked = fake.data_calls()[-1][1]
    assert asked["updatedAfter"] == "2026-11-01T00:00:00+00:00"
    assert "startPeriod" not in asked
    value = "value" if tidy else "obs_value"
    assert delta[value].tolist() == [1.2]
    stored = pd.read_csv(path, dtype=str)
    assert stored["date"].str[:10].tolist() == ["2026-10-30", "2026-11-03"]
    assert stored[value].tolist() == ["1.2345", "1.2"]
    assert "action" not in stored.columns


def test_update_csv_only_deletions(
    client: EcbClient,
    fake: FakeEcb,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """This function checks that a delta with nothing but deletions removes rows."""
    path = tmp_path / "usd.csv"
    client.update_csv(path, "EXR", "D.USD.EUR.SP00.A")
    lines = _with_delete(fake.updated).splitlines()
    fake.updated = "\n".join(lines[:2]) + "\n"
    assert client.update_csv(
        path, "EXR", "D.USD.EUR.SP00.A", updated_after="2026-11-01"
    ).empty
    assert len(pd.read_csv(path)) == 2
    # The same deletion again finds nothing to remove: the file is left alone.
    with monkeypatch.context() as patch:
        _no_writes(patch)
        assert client.update_csv(
            path, "EXR", "D.USD.EUR.SP00.A", updated_after="2026-11-01"
        ).empty


def test_update_csv_nothing_changed(
    client: EcbClient,
    fake: FakeEcb,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """This function checks that an empty delta leaves the file alone; nothing at all writes nothing."""
    path = tmp_path / "usd.csv"
    client.update_csv(path, "EXR", "D.USD.EUR.SP00.A")
    fake.updated = ""
    with monkeypatch.context() as patch:
        _no_writes(patch)
        assert client.update_csv(
            path, "EXR", "D.USD.EUR.SP00.A", updated_after="2026-11-01"
        ).empty
    assert client.update_csv(tmp_path / "none.csv", "EXR", "D.XXX.EUR.SP00.A").empty
    assert not (tmp_path / "none.csv").exists()


def _months(first: str, last: str) -> dict[str, float]:
    """This function gives made-up monthly values from the first to the last month."""
    return {
        str(m): 100.0 + i for i, m in enumerate(pd.period_range(first, last, freq="M"))
    }


@pytest.mark.parametrize("tidy", [False, True])
def test_update_csv_new_series_from_the_files_start(
    client: EcbClient, fake: FakeEcb, tmp_path: Path, *, tidy: bool
) -> None:
    """This function checks that a series new to the file gets its history, not the look-back window alone."""
    path = tmp_path / "hicp.csv"
    fake.tables["HICP"] = [
        _AREAS,
        *_rows("HICP.M.DE", _months("2000-01", "2026-11")),
        *_rows("HICP.M.NA", _months("2000-01", "2026-11")),
    ]
    client.update_csv(path, "HICP", "M.", tidy=tidy)
    fake.tables["HICP"] += _rows("HICP.M.BG", _months("1995-01", "2026-11"))
    delta = client.update_csv(path, "HICP", "M.", tidy=tidy)
    assert [
        (p, q["startPeriod"]) for p, q in fake.data_calls()[-2:]
    ] == [("data/HICP/M.", "2024-11-01"), ("data/HICP/M.BG", "2000-01-01")]  # fmt: skip
    assert set(delta["ref_area"]) == {"BG"}
    assert delta["date"].is_monotonic_increasing
    stored = pd.read_csv(path, keep_default_na=False)
    assert stored.groupby("ref_area").size().to_dict() == {"BG": 323, "DE": 323, "NA": 323}  # fmt: skip
    # The next run is one request again, and finds nothing.
    calls = len(fake.data_calls())
    assert client.update_csv(path, "HICP", "M.", tidy=tidy).empty
    assert len(fake.data_calls()) == calls + 1


def test_update_csv_new_series_with_updated_after(
    client: EcbClient, fake: FakeEcb, tmp_path: Path
) -> None:
    """This function checks that a delta does not cut a series that is new to the file either."""
    path = tmp_path / "hicp.csv"
    fake.tables["HICP"] = [
        _AREAS,
        *_rows("HICP.M.DE", _months("2000-01", "2026-11")),
        *_rows("HICP.M.BG", _months("2000-01", "2026-11")),
    ]
    client.update_csv(path, "HICP", "M.DE")
    fake.deltas["HICP"] = [
        _AREAS + ",ACTION",
        *_rows("HICP.M.DE", {"2026-10": 1.5}, "A,Replace"),
        *_rows("HICP.M.DE", {"2026-11": 0.0}, "A,Delete"),
        *_rows("HICP.M.BG", {"2026-11": 422.0}, "A,Replace"),
    ]
    client.update_csv(path, "HICP", "M.DE+BG", updated_after="2026-12-01")
    path_asked, query = fake.data_calls()[-1]
    assert path_asked == "data/HICP/M.BG"
    assert query == {"format": "csvdata", "startPeriod": "2000-01-01"}
    stored = pd.read_csv(path)
    assert stored.groupby("ref_area").size().to_dict() == {"BG": 323, "DE": 322}
    assert stored["obs_value"].tolist()[-1:] == [1.5]
    assert "action" not in stored.columns


def test_update_csv_many_new_series(
    client: EcbClient, fake: FakeEcb, tmp_path: Path
) -> None:
    """This function checks that a long list of new codes is asked for with the caller's own key part."""
    path = tmp_path / "hicp.csv"
    values = _months("2020-01", "2026-11")
    fake.tables["HICP"] = [_AREAS, *_rows("HICP.M.DE", values)]
    client.update_csv(path, "HICP", "M+A.")
    for i in range(40):
        fake.tables["HICP"] += _rows(f"HICP.M.X{i}", values)
    client.update_csv(path, "HICP", "M+A.")
    assert fake.data_calls()[-1][0] == "data/HICP/M."
    assert set(pd.read_csv(path).groupby("ref_area").size()) == {len(values)}


@pytest.mark.parametrize("start", ["2024-01", None])
def test_update_csv_new_series_needs_one_request(
    client: EcbClient, fake: FakeEcb, tmp_path: Path, start: str | None
) -> None:
    """This function checks that a caller's start is kept, and that a window over the whole file is enough."""
    path = tmp_path / "hicp.csv"
    fake.tables["HICP"] = [_AREAS, *_rows("HICP.M.DE", _months("2025-01", "2026-11"))]
    client.update_csv(path, "HICP", "M.", start=start)
    fake.tables["HICP"] += _rows("HICP.M.BG", _months("2025-01", "2026-11"))
    assert len(client.update_csv(path, "HICP", "M.", start=start)) == 23
    assert len(fake.data_calls()) == 2


@pytest.mark.parametrize("tidy", [False, True])
def test_update_csv_other_dataflow_needs_one_request(
    client: EcbClient, fake: FakeEcb, tmp_path: Path, *, tidy: bool
) -> None:
    """This function checks that a file of another dataflow is refused without a request for "new" series."""
    path = tmp_path / "hicp.csv"
    values = _months("2000-01", "2026-11")
    fake.tables["HICP"] = [_AREAS, *_rows("HICP.M.DE", values)]
    fake.tables["ICP"] = [
        _AREAS.replace("REF_AREA", "AREA"),
        *_rows("ICP.M.DE", values),
    ]
    client.update_csv(path, "HICP", "M.DE", tidy=tidy)
    before = path.read_bytes()
    with pytest.raises(SchemaChangeError, match="ref_area"):
        client.update_csv(path, "ICP", "M.DE", tidy=tidy)
    assert len(fake.data_calls()) == 2
    assert path.read_bytes() == before


@pytest.mark.parametrize("tidy", [False, True])
def test_update_csv_new_series_with_a_later_start(
    client: EcbClient,
    fake: FakeEcb,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    *,
    tidy: bool,
) -> None:
    """This function checks that a start inside the file is kept, with a warning on the series it cuts."""
    path = tmp_path / "hicp.csv"
    fake.tables["HICP"] = [_AREAS, *_rows("HICP.M.DE", _months("2000-01", "2026-11"))]
    client.update_csv(path, "HICP", "M.", tidy=tidy)
    client.update_csv(path, "HICP", "M.", tidy=tidy, start="2026-Q4")
    assert not caplog.records
    fake.tables["HICP"] += _rows("HICP.M.BG", _months("2000-01", "2026-11"))
    delta = client.update_csv(path, "HICP", "M.", tidy=tidy, start="2026-Q4")
    assert len(delta) == 2
    assert len(fake.data_calls()) == 3
    assert "M.BG. The start you gave" in caplog.text
    assert "start='2000-01-01'" in caplog.text


def test_update_csv_new_series_unanswered(
    client: EcbClient,
    fake: FakeEcb,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """This function checks that a warning names the new series when the ECB sends nothing for them alone."""
    path = tmp_path / "hicp.csv"
    fake.tables["HICP"] = [_AREAS, *_rows("HICP.M.DE", _months("2000-01", "2026-11"))]
    client.update_csv(path, "HICP", "M.")
    fake.tables["HICP"] += _rows("HICP.M.BG", _months("2000-01", "2026-11"))
    select = fake._select
    monkeypatch.setattr(
        fake, "_select", lambda p, q: "" if p.endswith("M.BG") else select(p, q)
    )
    with caplog.at_level(logging.WARNING, logger="pyecb"):
        assert len(client.update_csv(path, "HICP", "M.")) == 25
    assert "M.BG" in caplog.text
    assert "start='2000-01-01'" in caplog.text


def test_update_csv_lookback_across_a_leap_day(
    client: EcbClient, fake: FakeEcb, tmp_path: Path
) -> None:
    """This function checks that two years back from an annual value is a year, not the day after its start."""
    path = tmp_path / "gdp.csv"
    fake.tables["MNA"] = [
        _AREAS,
        *_rows("MNA.A.DE", {str(y): 1.0 for y in range(2015, 2026)}),
    ]
    client.update_csv(path, "MNA", "A.DE")
    fake.tables["MNA"] = [
        _AREAS,
        *_rows("MNA.A.DE", {str(y): 2.0 for y in range(2015, 2026)}),
    ]
    delta = client.update_csv(path, "MNA", "A.DE")
    assert delta["time_period"].tolist() == ["2023", "2024", "2025"]


@pytest.mark.parametrize("tidy", [False, True])
@pytest.mark.parametrize("days", [730, 0])
def test_update_csv_reads_forecasts_from_the_files_start(
    client: EcbClient, fake: FakeEcb, tmp_path: Path, days: int, *, tidy: bool
) -> None:
    """This function checks that a file with forecasts does not mix two editions."""
    path = tmp_path / "gdp.csv"
    fake.tables["AME"] = _forecasts(1)
    client.update_csv(path, "AME", "A.DEU", tidy=tidy)
    fake.tables["AME"] = _forecasts(2)
    client.update_csv(path, "AME", "A.DEU", tidy=tidy, lookback_days=days)
    stored = pd.read_csv(path)
    assert set(stored["value" if tidy else "obs_value"]) == {2.0}
    assert fake.data_calls()[-1][1]["startPeriod"] == stored["date"].min()[:10]
    assert len(fake.data_calls()) == 2


def test_update_csv_forecasts_new_to_the_file(
    client: EcbClient, fake: FakeEcb, tmp_path: Path
) -> None:
    """This function checks that a file whose forecast years have passed is read in full by a new edition."""
    path = tmp_path / "gdp.csv"
    fake.tables["AME"] = _forecasts(1, ahead=0)
    client.update_csv(path, "AME", "A.DEU")
    fake.tables["AME"] = _forecasts(2, ahead=0) + _rows(
        "AME.A.DEU", {str(pd.Timestamp.now().year + 1): 2.0}
    )
    client.update_csv(path, "AME", "A.DEU")
    assert set(pd.read_csv(path)["obs_value"]) == {2.0}


@pytest.mark.parametrize("tidy", [False, True])
@pytest.mark.parametrize("content", [None, "", "\n", "date,value,unit\n"])
def test_update_csv_first_run_ignores_updated_after(
    client: EcbClient, tmp_path: Path, content: str | None, *, tidy: bool
) -> None:
    """This function checks that the full extract is written when no rows are stored, not only the changes."""
    path = tmp_path / "usd.csv"
    if content is not None:
        path.write_text(content, "utf-8")
    key = "D.USD.EUR.SP00.A"
    delta = client.update_csv(path, "EXR", key, updated_after="2026-11-01", tidy=tidy)
    assert len(delta) == 3
    assert len(pd.read_csv(path)) == 3


@pytest.mark.parametrize("tidy", [False, True])
@pytest.mark.parametrize("start", [None, "2020"])
def test_update_csv_after_an_empty_export(
    client: EcbClient, fake: FakeEcb, tmp_path: Path, start: str | None, *, tidy: bool
) -> None:
    """This function checks that a file without rows, as an empty export leaves it, is a first run."""
    path = tmp_path / "usd.csv"
    key = "D.USD.EUR.SP00.A"
    full, fake.answers[f"data/EXR/{key}"] = fake.answers[f"data/EXR/{key}"], ""
    client.to_csv(path, "EXR", key, tidy=tidy)
    empty = path.read_bytes()
    assert client.update_csv(path, "EXR", key, start=start, tidy=tidy).empty
    assert path.read_bytes() == empty
    fake.answers[f"data/EXR/{key}"] = full
    assert len(client.new_observations(path, "EXR", key, tidy=tidy)) == 3
    assert len(client.update_csv(path, "EXR", key, start=start, tidy=tidy)) == 3
    assert len(pd.read_csv(path)) == 3


def test_update_csv_refuses_other_columns(client: EcbClient, tmp_path: Path) -> None:
    """This function checks that a stored file with other columns raises and is left as it is."""
    path = tmp_path / "usd.csv"
    client.update_csv(path, "EXR", "D.USD.EUR.SP00.A")
    stored = pd.read_csv(path, dtype=str)
    assert stored.equals(stored.sort_values(["key", "date"]).reset_index(drop=True))
    stored.drop(columns=stored.columns[-1]).to_csv(path, index=False)
    written = path.read_bytes()
    with pytest.raises(SchemaChangeError, match="add"):
        client.update_csv(path, "EXR", "D.USD.EUR.SP00.A")
    assert path.read_bytes() == written


def test_update_csv_shape_mismatch(client: EcbClient, tmp_path: Path) -> None:
    """This function checks that a tidy file is not updated as a long one, nor the other way round."""
    path = tmp_path / "usd.csv"
    client.update_csv(path, "EXR", "D.USD.EUR.SP00.A", tidy=True)
    for since in (None, "2026-11-01"):
        with pytest.raises(
            ValueError, match="no 'obs_value' column; is it a long extract"
        ):
            client.update_csv(path, "EXR", "D.USD.EUR.SP00.A", updated_after=since)
    client.update_csv(tmp_path / "long.csv", "EXR", "D.USD.EUR.SP00.A")
    with pytest.raises(ValueError, match="no 'value' column; is it a tidy extract"):
        client.update_csv(tmp_path / "long.csv", "EXR", "D.USD.EUR.SP00.A", tidy=True)
    with pytest.raises(ValueError, match="not wide=True"):
        client.update_csv(path, "EXR", "D.USD.EUR.SP00.A", wide=True)
