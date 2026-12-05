"""Unit tests for :mod:`pyecb`.

The tests never touch the network: a small in-memory ECB service answers the
client with synthetic structure messages and ``csvdata`` answers in the
ECB Data Portal's layout, with made-up values (``tests/fixtures``, written by
``tests/fixtures/make_synthetic.py``). It is fed to the client by
monkeypatching :meth:`EcbClient._request` (the single HTTP choke point), or a
fake ``requests.Session`` is put underneath it.
"""

from __future__ import annotations

import builtins
import datetime as dt
import json
import logging
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import fire
import numpy as np
import pandas as pd
import polars as pl
import pytest
import requests

from pyecb import (
    BASE_URL,
    RATE_LIMIT,
    EcbClient,
    RateLimitError,
    build_key,
    core,
    parse_period,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

FIXTURES = Path(__file__).parent / "fixtures"


def _load(name: str) -> str:
    """Read one fixture as text."""
    return (FIXTURES / name).read_text("utf-8")


# Data answers by request path (synthetic, see tests/fixtures/NOTICE.md).
_DATA = {
    "data/EXR/D.USD.EUR.SP00.A": "exr_daily.csv",
    "data/EXR/Q+A.USD+JPY.EUR.SP00.A": "exr_multi.csv",
    "data/EXR/M..EUR.SP00.A": "exr_wildcard.csv",
    "data/EXR/M.USD+JPY.EUR.SP00.A": "exr_nodata.csv",
    "data/ICP/M.U2.N.000000.4.ANR": "icp_monthly.csv",
    "data/FM/B.U2.EUR.4F.KR.MRR_FR.LEV": "fm_business.csv",
    "data/ILM/W.U2.C.T000000.Z5.Z01": "ilm_weekly.csv",
    "data/SAFE/H.U2.SME.A.0.0.0.Q0B....": "safe_halfyear.csv",
}


# --------------------------------------------------------------------------- #
# A fake ECB service
# --------------------------------------------------------------------------- #
class FakeEcb:
    """An in-memory stand-in for the ECB Data Portal."""

    def __init__(self) -> None:
        """Set up the fake."""
        self.answers: dict[str, str] = {k: _load(v) for k, v in _DATA.items()}
        self.updated = _load("exr_updated.csv")
        self.calls: list[tuple[str, dict[str, str]]] = []

    def data_calls(self) -> list[tuple[str, dict[str, str]]]:
        """The data requests so far."""
        return [(p, q) for p, q in self.calls if p.startswith("data/")]

    def request(self, path: str, params: Any = (), *, missing_ok: bool = False) -> str:
        """Answer one request like the service would."""
        query = dict(params)
        self.calls.append((path, query))
        if path == "dataflow/ECB":
            return _load("dataflows.xml")
        if path == "dataflow/ECB/EXR/latest":
            if query["references"] == "descendants":
                return _load("structure_exr.xml")
            return _load("structure_exr_children.xml")
        if "updatedAfter" in query and path == "data/EXR/D.USD.EUR.SP00.A":
            return self.updated
        if path in self.answers:
            return self.answers[path]
        if missing_ok:
            return ""
        msg = f"ECB API error (HTTP 404) for {path}: No results found."
        raise RuntimeError(msg)


@pytest.fixture(autouse=True)
def _close_cli_log_handlers() -> Iterator[None]:
    """Remove the handlers a CLI run attached, so no log file stays open."""
    yield
    logger = logging.getLogger("pyecb")
    for handler in list(logger.handlers):
        if getattr(handler, core._CLI_HANDLER_FLAG, False):
            logger.removeHandler(handler)
            handler.close()
    logger.setLevel(logging.NOTSET)


@pytest.fixture
def fake() -> FakeEcb:
    """The fake service behind the ``client`` fixture."""
    return FakeEcb()


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, fake: FakeEcb) -> EcbClient:
    """A cache-free client answered by the fake service."""
    monkeypatch.setattr(
        EcbClient,
        "_request",
        lambda self, path, params=(), *, missing_ok=False: fake.request(
            path, params, missing_ok=missing_ok
        ),
    )
    return EcbClient(cache_dir=None, requests_per_second=None)


# --------------------------------------------------------------------------- #
# Periods
# --------------------------------------------------------------------------- #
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
    """Each frequency's label maps to the first day of its period."""
    assert parse_period(label) == pd.Timestamp(expected)


@pytest.mark.parametrize(
    "label", ["2024-13", "2024Q2", "2025-W53", "2024-02-30", "24", "2024-H1"]
)
def test_parse_period_rejects(label: str) -> None:
    """Labels the ECB does not write are rejected."""
    with pytest.raises(ValueError, match="Cannot parse period"):
        parse_period(label)


def test_bounds_and_timestamps() -> None:
    """Bounds keep the ECB's labels; dates become ISO days; stamps get an offset."""
    assert core._bound(None, "start") is None
    assert core._bound(" 2024-q2 ", "start") == "2024-Q2"
    assert core._bound(dt.date(2024, 6, 3), "start") == "2024-06-03"
    assert (
        core._bound(dt.datetime(2024, 6, 3, 15, 0, tzinfo=dt.timezone.utc), "end")
        == "2024-06-03"
    )
    with pytest.raises(ValueError, match=r"end='June' is not a period"):
        core._bound("June", "end")
    assert core._timestamp("2026-11-02") == "2026-11-02T00:00:00+00:00"
    assert core._timestamp(dt.date(2026, 11, 2)) == "2026-11-02T00:00:00+00:00"
    aware = dt.datetime(2026, 11, 2, 14, 15, tzinfo=dt.timezone(dt.timedelta(hours=1)))
    assert core._timestamp(aware) == "2026-11-02T14:15:00+01:00"
    for bad in ("soon", ""):
        with pytest.raises(ValueError, match="is not a timestamp"):
            core._timestamp(bad)


# --------------------------------------------------------------------------- #
# Keys
# --------------------------------------------------------------------------- #
_EXR_DIMS = ["FREQ", "CURRENCY", "CURRENCY_DENOM", "EXR_TYPE", "EXR_SUFFIX"]
_EXR_DIMS_LOWER = [d.lower() for d in _EXR_DIMS]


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
    assert core._key_text(" d.usd.eur.sp00.a ") == "D.USD.EUR.SP00.A"
    assert core._key_text("M..EUR.SP00.A") == "M..EUR.SP00.A"
    with pytest.raises(ValueError, match="is not a series key"):
        core._key_text("D.USD/../EUR")
    assert core._flow_ref("exr") == "EXR"
    assert core._flow_ref("ECB,EXR,1.0") == "ECB,EXR,1.0"
    assert core._flow_id("ecb,exr,1.0") == "EXR"
    with pytest.raises(ValueError, match="is not a dataflow id"):
        core._flow_ref("EXR/D")


def test_client_build_key(client: EcbClient, fake: FakeEcb) -> None:
    """The client reads the dimension order from the small structure message."""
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
    """The dataflow list, with search."""
    flows = client.dataflows()
    assert list(flows.columns) == ["flow", "name", "structure", "version"]
    assert flows["flow"].tolist() == ["EXR", "FM", "HICP", "ICP", "ILM", "MIR", "SAFE"]
    assert flows.set_index("flow").loc["FM", "structure"] == "ECB_FMD2"
    assert client.dataflows("consumer")["flow"].tolist() == ["HICP", "ICP"]
    assert client.dataflows(" exr ")["flow"].tolist() == ["EXR"]
    assert len(fake.calls) == 1  # remembered


def test_dimensions(client: EcbClient) -> None:
    """Dimensions in key order, with concept names and code counts."""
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
    """Codes of a dimension or coded attribute, with search."""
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
    """The full structure also serves later key building."""
    client.dimensions("EXR")
    client.build_key("EXR", {"freq": "D"})
    assert fake.calls == [("dataflow/ECB/EXR/latest", {"references": "descendants"})]


def test_structure_errors() -> None:
    """A message without a data structure, or no XML at all, is an error."""
    with pytest.raises(RuntimeError, match="no data structure for EXR"):
        core._parse_structure(_load("dataflows.xml"), "EXR")
    with pytest.raises(RuntimeError, match="not XML"):
        core._xml("<html>oops")


def test_name_fallbacks() -> None:
    """A name falls back to the first name, then the id."""
    no_english = core._xml(
        '<x xmlns:com="http://www.sdmx.org/resources/sdmxml/schemas/v2_1/common" id="X">'
        '<com:Name xml:lang="de">Wechselkurse</com:Name></x>'
    )
    assert core._name(no_english) == "Wechselkurse"
    assert core._name(core._xml('<x id="X"/>')) == "X"


# --------------------------------------------------------------------------- #
# The long frame
# --------------------------------------------------------------------------- #
def test_series_long_frame(client: EcbClient, fake: FakeEcb) -> None:
    """The long frame: key, dimensions, period, date, value, attributes."""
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
    """Quoted comments with commas survive; codes keep leading zeros."""
    frame = client.series("ICP", "M.U2.N.000000.4.ANR")
    assert frame["icp_item"].tolist() == ["000000"] * 3
    assert frame["obs_com"].iloc[1].startswith("Made-up comment for the tests,")
    assert frame["obs_status"].tolist() == ["E", "A", "A"]


def test_series_parameters(client: EcbClient, fake: FakeEcb) -> None:
    """Every query option reaches the request."""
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
    """A numpy integer is a whole number like an int."""
    # Typed as int; at run time any integral number (a numpy count) works.
    client.series("EXR", "D.USD.EUR.SP00.A", last_n=cast("int", np.int64(2)))
    assert fake.data_calls()[-1][1]["lastNObservations"] == "2"


def test_series_dict_and_missing_key(client: EcbClient, fake: FakeEcb) -> None:
    """A mapping is built into a key; no key means every series."""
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
    """Business-daily, weekly and half-yearly labels map to period starts."""
    flow, key = path.removeprefix("data/").split("/", 1)
    frame = client.series(flow, key)
    assert frame["time_period"].tolist() == labels
    assert frame["date"].tolist() == [pd.Timestamp(d) for d in dates]


def test_series_sorted_by_key_then_date(client: EcbClient) -> None:
    """Annual and quarterly rows of two currencies sort by key, then date."""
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
    """A query that matches nothing gives empty frames in every shape."""
    assert client.series("EXR", "D.XXX.EUR.SP00.A").empty
    tidy = client.series("EXR", "D.XXX.EUR.SP00.A", tidy=True)
    assert list(tidy.columns) == ["date", "value", "unit"]
    wide = client.series("EXR", "D.XXX.EUR.SP00.A", wide=True)
    assert list(wide.columns) == ["date"]


def test_future_start_skips_the_request(client: EcbClient, fake: FakeEcb) -> None:
    """The service rejects a start in the future; nothing is asked."""
    assert client.series("EXR", "D.USD.EUR.SP00.A", start="2999").empty
    assert fake.data_calls() == []


def test_series_argument_errors(client: EcbClient) -> None:
    """Bad combinations and counts are rejected before any request."""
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
    """A start inside the end's period is a valid range and is sent as given."""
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
    """A start after the last day of the end's period is rejected unasked."""
    with pytest.raises(ValueError, match="is after end"):
        client.series("EXR", "D.USD.EUR.SP00.A", start=start, end=end)
    assert fake.data_calls() == []


# --------------------------------------------------------------------------- #
# Wide and tidy shapes
# --------------------------------------------------------------------------- #
def test_wide_shape(client: EcbClient) -> None:
    """One column per series key, by date."""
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
    """Date, the key's dimensions, value and unit."""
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
    """Without attributes there is no unit."""
    fake.answers["data/EXR/D.USD.EUR.SP00.A"] = (
        "KEY,FREQ,CURRENCY,CURRENCY_DENOM,EXR_TYPE,EXR_SUFFIX,TIME_PERIOD,OBS_VALUE\n"
        "EXR.D.USD.EUR.SP00.A,D,USD,EUR,SP00,A,2020-01-02,1.1193\n"
    )
    tidy = client.series("EXR", "D.USD.EUR.SP00.A", attributes=False, tidy=True)
    assert tidy["unit"].isna().all()
    assert tidy["value"].tolist() == [1.1193]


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
    result = core._unit_label(unit, mult)
    assert result is pd.NA if expected is pd.NA else result == expected


def _with_delete(text: str) -> str:
    """Mark the first observation of an updatedAfter answer as deleted."""
    lines = text.splitlines()
    first = lines[1].rsplit(",", 1)[0] + ",Delete"
    return "\n".join([lines[0], first, *lines[2:]]) + "\n"


def test_updated_after_actions(client: EcbClient, fake: FakeEcb) -> None:
    """The long frame keeps ``action``; tidy and wide leave deletions out."""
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
    """Series descriptions without observations."""
    info = client.series_info("EXR", "M.USD+JPY.EUR.SP00.A")
    assert info["key"].tolist() == ["EXR.M.USD.EUR.SP00.A", "EXR.M.JPY.EUR.SP00.A"]
    assert info["title"].iloc[1] == "Test rate JPY/EUR"
    assert "time_period" not in info.columns
    assert fake.data_calls()[-1][1] == {"format": "csvdata", "detail": "nodata"}
    assert core._dimension_columns(info) == _EXR_DIMS_LOWER


def test_dimension_columns_of_empty_frame() -> None:
    """No rows, no dimensions."""
    assert core._dimension_columns(pd.DataFrame()) == []


def test_polars_output(client: EcbClient) -> None:
    """Polars output, long or tidy."""
    out = client.series("EXR", "D.USD.EUR.SP00.A", as_polars=True)
    assert isinstance(out, pl.DataFrame)
    assert out.height == 3
    tidy = client.series("EXR", "D.USD.EUR.SP00.A", tidy=True, as_polars=True)
    assert tidy.columns[-2:] == ["value", "unit"]


def test_polars_missing_gives_hint(
    client: EcbClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without polars the error names the extra."""
    real_import = builtins.__import__

    def fake_import(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "polars":
            raise ImportError(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    with pytest.raises(ImportError, match=r"ecb-api\[polars\]"):
        client.series("EXR", "D.USD.EUR.SP00.A", as_polars=True)


# --------------------------------------------------------------------------- #
# HTTP layer and cache
# --------------------------------------------------------------------------- #
class FakeResponse:
    """A minimal stand-in for :class:`requests.Response`."""

    def __init__(self, status: int, body: Any = None, text: str = "") -> None:
        """Set up the fake."""
        self.status_code = status
        self._body = body
        self.text = text if body is None else json.dumps(body)
        self.content = self.text.encode("utf-8")
        self.reason = "Reason"
        self.headers: dict[str, str] = {}

    def json(self) -> Any:
        """Return the decoded body, or fail like a non-JSON answer."""
        if self._body is None:
            msg = "not JSON"
            raise ValueError(msg)
        return self._body


class FakeSession:
    """Answers GETs from a queue of responses and records the calls."""

    def __init__(self, *responses: FakeResponse) -> None:
        """Set up the fake."""
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []
        self.headers: dict[str, str] = {}

    def get(self, url: str, **kwargs: Any) -> FakeResponse:
        """Return the next queued response."""
        self.calls.append({"url": url, **kwargs})
        return self.responses.pop(0)


def _session_client(
    session: FakeSession, tmp_path: Path | None = None, **kwargs: Any
) -> EcbClient:
    """Build a client on a fake session (the throttle's sleeps are recorded)."""
    return EcbClient(
        cache_dir=tmp_path,
        requests_per_second=None,
        session=cast("requests.Session", session),
        **kwargs,
    )


def test_request_caches_answers_as_utf8(tmp_path: Path) -> None:
    """Answers are decoded as UTF-8 and cached."""
    session = FakeSession(FakeResponse(200, text="KEY,TITLE\nX.A,Złoty/Euro\n"))
    ecb = _session_client(session, tmp_path)
    params = [("format", "csvdata")]
    assert ecb._request("data/EXR/A", params).endswith("Złoty/Euro\n")
    call = session.calls[0]
    assert call["url"] == f"{BASE_URL}/data/EXR/A"
    assert call["params"] == params
    # A second client reads the cache; the session is never called again.
    again = _session_client(session, tmp_path)
    assert "Złoty" in again._request("data/EXR/A", params)
    assert len(session.calls) == 1
    assert len(list(tmp_path.iterdir())) == 1


def test_no_series_is_empty_and_not_cached(tmp_path: Path) -> None:
    """A 404 "No Series" answer is empty with missing_ok, and never cached."""
    not_found = json.loads(_load("error_404.json"))
    session = FakeSession(FakeResponse(404, not_found), FakeResponse(404, not_found))
    ecb = _session_client(session, tmp_path)
    assert not ecb._request("data/EXR/D.XXX.EUR.SP00.A", missing_ok=True)
    assert list(tmp_path.iterdir()) == []
    with pytest.raises(
        RuntimeError,
        match=r"HTTP 404\) for data/EXR/D.XXX.EUR.SP00.A: No Series was returned for the query$",
    ):
        ecb._request("data/EXR/D.XXX.EUR.SP00.A")


def test_http_errors_are_short() -> None:
    """Error answers become one short line."""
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


def test_retries_on_server_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    """A 503 is retried."""
    monkeypatch.setattr("wrapkit.http.time.sleep", lambda _s: None)
    session = FakeSession(FakeResponse(503, None, "busy"), FakeResponse(200, text="ok"))
    ecb = _session_client(session, max_retries=2)
    assert ecb._request("data/X/Y") == "ok"
    assert len(session.calls) == 2


def test_rate_limit_default_and_ceiling() -> None:
    """The default rate is the limit; slower is kept, faster raises."""
    assert RATE_LIMIT.interval == pytest.approx(1.0)
    assert "no published limit" in RATE_LIMIT.source
    assert EcbClient(cache_dir=None)._throttle.interval == pytest.approx(1.0)
    slow = EcbClient(cache_dir=None, requests_per_second=0.25)
    assert slow._throttle.interval == pytest.approx(4.0)
    with pytest.raises(RateLimitError, match="exceeds the provider's limit"):
        EcbClient(cache_dir=None, requests_per_second=2.0)


@pytest.mark.parametrize("rate", [None, 0])
def test_rate_limit_cannot_be_disabled(rate: float | None) -> None:
    """``None`` and ``0`` mean the limit's rate, not "no throttle"."""
    ecb = EcbClient(cache_dir=None, requests_per_second=rate)
    assert ecb._throttle.interval == pytest.approx(RATE_LIMIT.interval)


def test_every_request_waits_on_shared_throttle(sleeps: list[float]) -> None:
    """Requests, retries included, are spaced; clients share one budget."""
    first = FakeSession(FakeResponse(200, text="a"))
    second = FakeSession(FakeResponse(503, None, "busy"), FakeResponse(200, text="b"))
    assert _session_client(first)._request("data/X/A") == "a"
    assert not sleeps  # the first request never waits
    other = _session_client(second, max_retries=1)
    assert other._request("data/X/B") == "b"
    # Two throttle waits of about 1 s (the second client's first attempt and
    # its retry) plus the retry's back-off.
    throttled = [s for s in sleeps if s == pytest.approx(1.0, abs=0.05)]
    assert len(throttled) >= 2
    assert len(sleeps) == 3


def test_retry_after_is_honoured(sleeps: list[float]) -> None:
    """A 429's Retry-After is waited out in full, and the retry is throttled."""
    busy = FakeResponse(429, None, "slow down")
    busy.headers["Retry-After"] = "90"
    session = FakeSession(busy, FakeResponse(200, text="ok"))
    assert _session_client(session, max_retries=1)._request("data/X/Y") == "ok"
    assert 90.0 in sleeps
    assert len(session.calls) == 2


def test_cache_hits_do_not_wait(tmp_path: Path, sleeps: list[float]) -> None:
    """A cached answer is served without touching the throttle."""
    session = FakeSession(FakeResponse(200, text="x"))
    ecb = _session_client(session, tmp_path)
    for _ in range(3):
        assert ecb._request("data/X/Y") == "x"
    assert not sleeps
    assert len(session.calls) == 1


def test_default_session_and_cache_dir(fake_home: Path) -> None:
    """The default client caches under ~/.cache/pyecb and names itself."""
    ecb = EcbClient()
    assert ecb.cache_dir == fake_home / ".cache" / "pyecb"
    assert "ecb-api" in str(ecb.session.headers["User-Agent"])
    assert repr(ecb).startswith("EcbClient(cache_dir=")


# --------------------------------------------------------------------------- #
# Writers and incremental updates
# --------------------------------------------------------------------------- #
def test_writers(client: EcbClient, tmp_path: Path) -> None:
    """CSV, Excel, Parquet and JSON."""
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
    """Only rows missing from (or changed in) the existing extract."""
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
    """An existing extract in the other shape is refused, as in update_csv."""
    key = "D.USD.EUR.SP00.A"
    client.update_csv(tmp_path / "tidy.csv", "EXR", key, tidy=True)
    with pytest.raises(ValueError, match="no 'obs_value' column; is it a long"):
        client.new_observations(tmp_path / "tidy.csv", "EXR", key)
    long = client.series("EXR", key)
    with pytest.raises(ValueError, match="no 'value' column; is it a tidy"):
        client.new_observations(long, "EXR", key, tidy=True)


def _no_writes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make any write of an extract fail, to prove a file is left alone."""

    def refuse(*_args: Any, **_kwargs: Any) -> Path:
        msg = "the file should not be rewritten"
        raise AssertionError(msg)

    monkeypatch.setattr(core, "write_frame", refuse)


@pytest.mark.parametrize("tidy", [False, True])
def test_update_csv_lookback(
    client: EcbClient,
    fake: FakeEcb,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    tidy: bool,
) -> None:
    """Create, then re-fetch a look-back window: no-op, then an old revision."""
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
    """An explicit start wins; lookback_days sets the margin."""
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
    """The window starts before the series whose data end first."""
    path = tmp_path / "fx.csv"
    key = "Q+A.USD+JPY.EUR.SP00.A"
    client.update_csv(path, "EXR", key, tidy=tidy)
    client.update_csv(path, "EXR", key, tidy=tidy, lookback_days=0)
    # Annual series end at 2025 (2025-01-01), quarterly ones at 2025-Q4.
    assert fake.data_calls()[-1][1]["startPeriod"] == "2025-01-01"


def test_lookback_start_without_dates(tmp_path: Path) -> None:
    """A stored header without rows gives no start."""
    path = tmp_path / "empty.csv"
    path.write_text("key,date,obs_value\n", "utf-8")
    assert core._lookback_start(path, 730, tidy=False) is None


@pytest.mark.parametrize("tidy", [False, True])
def test_update_csv_updated_after_revises_and_deletes(
    client: EcbClient, fake: FakeEcb, tmp_path: Path, *, tidy: bool
) -> None:
    """An explicit updated_after fetches the delta and applies deletions."""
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
    client: EcbClient, fake: FakeEcb, tmp_path: Path
) -> None:
    """A delta with nothing but deletions removes rows."""
    path = tmp_path / "usd.csv"
    client.update_csv(path, "EXR", "D.USD.EUR.SP00.A")
    lines = _with_delete(fake.updated).splitlines()
    fake.updated = "\n".join(lines[:2]) + "\n"
    assert client.update_csv(
        path, "EXR", "D.USD.EUR.SP00.A", updated_after="2026-11-01"
    ).empty
    assert len(pd.read_csv(path)) == 2


def test_update_csv_nothing_changed(
    client: EcbClient,
    fake: FakeEcb,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An empty delta leaves the file alone; nothing at all writes nothing."""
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


def test_update_csv_shape_mismatch(client: EcbClient, tmp_path: Path) -> None:
    """A tidy file is not updated as a long one, nor the other way round."""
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


# --------------------------------------------------------------------------- #
# Command line
# --------------------------------------------------------------------------- #
@pytest.fixture
def cli(client: EcbClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    """The CLI class, building the fake-backed client, run from ``tmp_path``."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(core, "EcbClient", lambda: client)
    return core._Cli


def test_cli_browsing(cli: Any) -> None:
    """Dataflows, dimensions, codes and keys."""
    assert "Test flow: exchange rates" in fire.Fire(cli, command=["dataflows"])
    assert "HICP" in fire.Fire(cli, command=["dataflows", "--search", "consumer"])
    assert "CL_CURRENCY" in fire.Fire(cli, command=["dimensions", "EXR"])
    assert "Dollar (test)" in fire.Fire(
        cli, command=["codes", "EXR", "currency", "--search", "dollar"]
    )
    key = fire.Fire(
        cli, command=["build-key", "EXR", "--dims", "freq=D;currency=USD+JPY"]
    )
    assert key == "D.USD+JPY..."


def test_cli_series(cli: Any, tmp_path: Path, fake: FakeEcb) -> None:
    """Series in each shape, printed or written."""
    text = fire.Fire(
        cli, command=["series", "EXR", "D.USD.EUR.SP00.A", "--start", "2026-10"]
    )
    assert "obs_value" in text
    assert "title_compl" not in text  # only the main columns are printed
    assert fake.data_calls()[-1][1]["startPeriod"] == "2026-10"
    assert "EUR millions" in fire.Fire(
        cli, command=["series", "ILM", "W.U2.C.T000000.Z5.Z01", "--tidy"]
    )
    wide = fire.Fire(cli, command=["series", "EXR", "Q+A.USD+JPY.EUR.SP00.A", "--wide"])
    assert "EXR.Q.USD.EUR.SP00.A" in wide
    fire.Fire(
        cli,
        command=["series", "EXR", "--dims", "freq=M;currency_denom=EUR;exr_type=SP00;exr_suffix=A",
                 "--last-n", "1", "--no-attributes"],
    )  # fmt: skip
    assert fake.data_calls()[-1] == (
        "data/EXR/M..EUR.SP00.A",
        {"format": "csvdata", "lastNObservations": "1", "detail": "dataonly"},
    )
    status = fire.Fire(
        cli, command=["series", "ICP", "M.U2.N.000000.4.ANR", "--out", "hicp.csv"]
    )
    assert status.endswith(f"-> {Path('outputs') / 'hicp.csv'}")
    stored = pd.read_csv(tmp_path / "outputs" / "hicp.csv", dtype=str)
    assert stored["icp_item"].tolist() == ["000000"] * 3
    assert (
        fire.Fire(cli, command=["series", "EXR", "D.XXX.EUR.SP00.A"])
        == "No observations."
    )


def test_cli_info(cli: Any, tmp_path: Path) -> None:
    """Series descriptions."""
    text = fire.Fire(cli, command=["info", "EXR", "M.USD+JPY.EUR.SP00.A"])
    assert "Test rate JPY/EUR" in text
    assert "title_compl" not in text
    fire.Fire(
        cli, command=["info", "EXR", "M.USD+JPY.EUR.SP00.A", "--out", "info.json"]
    )
    assert (
        "title_compl" in json.loads((tmp_path / "outputs" / "info.json").read_text())[0]
    )


def test_cli_update_csv(cli: Any, tmp_path: Path, fake: FakeEcb) -> None:
    """Update-csv creates, then reports nothing new."""
    command = [
        "update-csv",
        "usd.csv",
        "EXR",
        "D.USD.EUR.SP00.A",
        "--start",
        "2026-10",
        "--tidy",
    ]
    status = fire.Fire(cli, command=command)
    assert status == f"Wrote 3 new/revised rows -> {Path('outputs') / 'usd.csv'}"
    status = fire.Fire(cli, command=[*command, "--updated-after", "2026-11-01"])
    assert status.startswith("Wrote 0 new/revised rows")
    assert fake.data_calls()[-1][1]["updatedAfter"] == "2026-11-01T00:00:00+00:00"
    plain = [
        "update-csv",
        "usd.csv",
        "EXR",
        "D.USD.EUR.SP00.A",
        "--lookback-days",
        "3",
        "--tidy",
    ]
    assert fire.Fire(cli, command=plain).startswith("Wrote 0 new/revised rows")
    assert fake.data_calls()[-1][1] == {
        "format": "csvdata",
        "startPeriod": "2026-10-31",
    }


def test_dims_parsing() -> None:
    """The --dims argument."""
    assert core._dims(None) is None
    assert core._dims("FREQ=D; currency = USD+JPY,;") == {
        "FREQ": "D",
        "currency": "USD+JPY",
    }
    with pytest.raises(ValueError, match="DIMENSION=CODE pairs"):
        core._dims("FREQ")


def test_main_turns_errors_into_exit_code(
    cli: Any, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An expected error prints one line and exits 1."""
    monkeypatch.setattr(
        sys, "argv", ["ecb-api", "series", "EXR", "D.USD", "--start", "June"]
    )
    with pytest.raises(SystemExit) as excinfo:
        core.main()
    assert excinfo.value.code == 1
    assert "Error: start='June' is not a period" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (
            ["update-csv", "nodir/x.csv", "EXR", "D.USD.EUR.SP00.A"],
            "Error: Cannot save file into a non-existent directory",
        ),
        (
            ["update-csv", "x.csv", "EXR", "D.USD.EUR.SP00.A", "--lookback-days", "a"],
            "Error: lookback_days must be a whole number of days, got 'a'.",
        ),
    ],
)
def test_main_exits_cleanly_on_os_and_type_errors(
    cli: Any,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    args: list[str],
    message: str,
) -> None:
    """A missing output folder or a mistyped argument exits 1 without a traceback."""
    fire.Fire(cli, command=["update-csv", "x.csv", "EXR", "D.USD.EUR.SP00.A"])
    monkeypatch.setattr(sys, "argv", ["ecb-api", *args])
    with pytest.raises(SystemExit) as excinfo:
        core.main()
    assert excinfo.value.code == 1
    assert message in capsys.readouterr().err


def test_main_runs_and_logs_to_file(
    cli: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The log file collects the fetch summary."""
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "x",
            "series",
            "EXR",
            "D.USD.EUR.SP00.A",
            "--log-file",
            "run.log",
            "--log-level",
            "info",
        ],
    )
    core.main()
    log = (tmp_path / "outputs" / "run.log").read_text("utf-8")
    assert "EXR/D.USD.EUR.SP00.A: fetched 3 rows" in log


def test_main_columns() -> None:
    """The printed columns of the long shape."""
    frame = pd.DataFrame(
        columns=[
            "key",
            "freq",
            "time_period",
            "date",
            "obs_value",
            "unit",
            "title_compl",
        ]
    )
    assert core._main_columns(frame) == ["key", "time_period", "obs_value", "unit"]


# --------------------------------------------------------------------------- #
# Packaging
# --------------------------------------------------------------------------- #
def test_version_matches_citation() -> None:
    """The version in pyproject.toml and CITATION.cff agree."""
    root = Path(__file__).resolve().parents[1]
    pyproject = (root / "pyproject.toml").read_text("utf-8")
    citation = (root / "CITATION.cff").read_text("utf-8")
    version = pyproject.split('version = "', 1)[1].split('"', 1)[0]
    assert f'version: "{version}"' in citation


# --------------------------------------------------------------------------- #
# Live smoke test (opt in with -m live)
# --------------------------------------------------------------------------- #
@pytest.mark.live
def test_live_exchange_rates_and_structure(tmp_path: Path) -> None:
    """Live: the USD rate, a quarterly wide frame and the EXR key order."""
    ecb = EcbClient(cache_dir=tmp_path)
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
