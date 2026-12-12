"""
Fakes shared by the tests: an in-memory ECB service and a fake HTTP session.

The fake service answers with synthetic structure messages and ``csvdata``
answers in the ECB Data Portal's layout, with made-up values
(``tests/fixtures``, written by ``tests/fixtures/make_synthetic.py``).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import requests

from pyecb import (
    EcbClient,
)

if TYPE_CHECKING:
    pass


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


_EXR_DIMS = ["FREQ", "CURRENCY", "CURRENCY_DENOM", "EXR_TYPE", "EXR_SUFFIX"]
_EXR_DIMS_LOWER = [d.lower() for d in _EXR_DIMS]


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


def _session_client(session: FakeSession, **kwargs: Any) -> EcbClient:
    """Build a client on a fake session (the throttle's sleeps are recorded)."""
    return EcbClient(
        requests_per_second=None,
        session=cast("requests.Session", session),
        **kwargs,
    )
