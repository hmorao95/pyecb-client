"""
This module provides fakes shared by the tests: an in-memory ECB service and a fake HTTP session.

The fake service answers with synthetic structure messages and ``csvdata``
answers in the ECB Data Portal's layout, with made-up values
(``tests/fixtures``, written by ``tests/fixtures/make_synthetic.py``).
"""

from __future__ import annotations  # For postponed evaluation of annotations

import json  # For encoding JSON bodies
from pathlib import Path  # For the fixtures folder path
from typing import (
    TYPE_CHECKING,  # For type-only imports
    Any,  # For untyped arguments
    cast,  # For typing the fake session
)

import requests  # For the response type the fake mimics

from pyecb import (
    EcbClient,  # For the client built on a fake session
    parse_period,  # For applying a request's start
)

if TYPE_CHECKING:
    pass


FIXTURES = Path(__file__).parent / "fixtures"


def _load(name: str) -> str:
    """This function reads one fixture as text."""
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


def _rows(key: str, values: dict[str, float], attributes: str = "A") -> list[str]:
    """
    This function writes one made-up series as ``csvdata`` rows.

    Args:
        key (str): The series key with the dataflow, such as ``HICP.M.PT``.
        values (dict[str, float]): Period label to value.
        attributes (str): The attribute cells, joined by commas.

    Returns:
        list[str]: One row per observation.
    """
    codes = ",".join(key.split(".")[1:])
    return [f"{key},{codes},{p},{v},{attributes}" for p, v in values.items()]


# --------------------------------------------------------------------------- #
# A fake ECB service
# --------------------------------------------------------------------------- #
class FakeEcb:
    """This class is an in-memory stand-in for the ECB Data Portal."""

    def __init__(self) -> None:
        """This method sets up the fake."""
        self.answers: dict[str, str] = {k: _load(v) for k, v in _DATA.items()}
        self.updated = _load("exr_updated.csv")
        # Whole dataflows, each a header and its rows (see _rows), answered as
        # the service does: the key and startPeriod select the rows. ``deltas``
        # holds their updatedAfter answers.
        self.tables: dict[str, list[str]] = {}
        self.deltas: dict[str, list[str]] = {}
        self.calls: list[tuple[str, dict[str, str]]] = []

    def data_calls(self) -> list[tuple[str, dict[str, str]]]:
        """This method returns the data requests so far."""
        return [(p, q) for p, q in self.calls if p.startswith("data/")]

    def _select(self, path: str, query: dict[str, str]) -> str:
        """This method answers a data request from ``tables`` (or ``deltas``)."""
        _, flow, *rest = path.split("/")
        source = self.deltas if "updatedAfter" in query else self.tables
        header, *rows = source[flow]
        parts = [p.split("+") if p else [] for p in rest[0].split(".")] if rest else []
        since = query.get("startPeriod")
        place = header.split(",").index("TIME_PERIOD")
        found = [
            row
            for row in rows
            if all(
                not wanted or code in wanted
                for wanted, code in zip(parts, row.split(",")[1:], strict=False)
            )
            and (
                since is None
                or parse_period(row.split(",")[place]) >= parse_period(since)
            )
        ]
        return "\n".join([header, *found]) + "\n" if found else ""

    def request(self, path: str, params: Any = (), *, missing_ok: bool = False) -> str:
        """This method answers one request like the service would."""
        query = dict(params)
        self.calls.append((path, query))
        if path == "dataflow/ECB":
            return _load("dataflows.xml")
        if path == "dataflow/ECB/EXR/latest":
            if query["references"] == "descendants":
                return _load("structure_exr.xml")
            return _load("structure_exr_children.xml")
        if path.startswith("data/") and path.split("/")[1] in self.tables:
            return self._select(path, query)
        if "updatedAfter" in query and path == "data/EXR/D.USD.EUR.SP00.A":
            return self.updated
        if missing_ok or path in self.answers:
            return self.answers.get(path, "")
        msg = f"ECB API error (HTTP 404) for {path}: No results found."
        raise RuntimeError(msg)


_EXR_DIMS = ["FREQ", "CURRENCY", "CURRENCY_DENOM", "EXR_TYPE", "EXR_SUFFIX"]
_EXR_DIMS_LOWER = [d.lower() for d in _EXR_DIMS]


class FakeResponse:
    """This class is a minimal stand-in for :class:`requests.Response`."""

    def __init__(self, status: int, body: Any = None, text: str = "") -> None:
        """This method sets up the fake."""
        self.status_code = status
        self._body = body
        self.text = text if body is None else json.dumps(body)
        self.content = self.text.encode("utf-8")
        self.reason = "Reason"
        self.headers: dict[str, str] = {}

    def json(self) -> Any:
        """This method returns the decoded body, or fails like a non-JSON answer."""
        if self._body is None:
            msg = "not JSON"
            raise ValueError(msg)
        return self._body


class FakeSession:
    """This class answers GETs from a queue of responses and records the calls."""

    def __init__(self, *responses: FakeResponse) -> None:
        """This method sets up the fake."""
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []
        self.headers: dict[str, str] = {}

    def get(self, url: str, **kwargs: Any) -> FakeResponse:
        """This method returns the next queued response."""
        self.calls.append({"url": url, **kwargs})
        return self.responses.pop(0)


def _session_client(session: FakeSession, **kwargs: Any) -> EcbClient:
    """This function builds a client on a fake session (the throttle's sleeps are recorded)."""
    return EcbClient(
        requests_per_second=None,
        session=cast("requests.Session", session),
        **kwargs,
    )
