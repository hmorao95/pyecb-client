"""
This module provides the client for the ECB Data Portal (SDMX 2.1 REST API).

The European Central Bank (ECB) publishes its statistics, from euro reference
exchange rates and key interest rates to HICP inflation, money, banking,
balance of payments and financial-market data, through the ECB Data Portal.
Its web service, ``https://data-api.ecb.europa.eu/service``, speaks SDMX 2.1
REST: data are grouped in dataflows (``EXR``, ``FM``, ``HICP``, ``MIR``, ...),
each series is addressed by a dot-separated key with one code per dimension of
the dataflow's data structure (``D.USD.EUR.SP00.A`` in ``EXR``), and
structure queries describe the dimensions and their code lists. No key is
needed.

This module hides that behind a small, typed client. :class:`EcbClient`:

  * lists the dataflows (:meth:`~EcbClient.dataflows`), a dataflow's dimensions
    (:meth:`~EcbClient.dimensions`) and the codes of a dimension or attribute
    (:meth:`~EcbClient.codes`),
  * builds series keys from a mapping of dimension values
    (:meth:`~EcbClient.build_key`), with wildcards and ``+`` alternatives,
  * fetches series into a typed long DataFrame, one row per series and
    observation with every attribute (:meth:`~EcbClient.series`), or a wide
    one (``wide=True``, one column per series), or the tidy long shape shared
    with the other wrappers (``tidy=True``),
  * describes matching series without their observations
    (:meth:`~EcbClient.series_info`),
  * writes CSV/Excel/Parquet/JSON and keeps a CSV current by re-fetching a
    look-back window, or an ``updatedAfter`` delta, and upserting
    (:meth:`~EcbClient.update_csv`),
  * sends every call to the service (nothing is stored on disk unless you
    export it), keeping to the request limit.

This is the only module of the package that makes HTTP requests.

Data source (no API key needed):
    https://data.ecb.europa.eu/

Example:
    >>> from pyecb import EcbClient
    >>> ecb = EcbClient()
    >>> ecb.series("EXR", "D.USD.EUR.SP00.A", start="2024")
    >>> ecb.series("EXR", {"freq": "M", "currency": ["USD", "JPY"]}, wide=True)
    >>> ecb.series("HICP", "M.U2.N.000000.4D0.ANR", last_n=12, tidy=True)
"""

from __future__ import annotations  # For postponed evaluation of annotations

import numbers  # For accepting numpy integers where ints are

# Structure messages are XML only; see _xml for why the standard library is safe here.
from collections.abc import Mapping  # For keys given as dimension mappings
from pathlib import Path  # For the output file paths
from typing import (
    TYPE_CHECKING,  # For imports needed only by the type checker
    Any,  # For untyped arguments passed through
    Literal,  # For the frame shape options
    overload,  # For the typed series overloads
    override,  # For marking BaseClient hook overrides
)

import pandas as pd  # For building and typing DataFrames

# Shared plumbing of the wrappers (client base, retries, frames, CLI).
from wrapkit.client import BaseClient  # For the shared HTTP client base
from wrapkit.frames import as_polars as _to_polars  # For converting results to polars
from wrapkit.http import RateLimit, RetryPolicy  # For the request limit and retry rules
from wrapkit.incremental import (
    read_existing,  # For reading a prior extract
    select_new,  # For picking new rows
)
from wrapkit.io import write_frame  # For writing frames to files
from wrapkit.log import package_logger  # For the package logger

from pyecb.frames import (
    _ACTION,  # For the action column
    _DATE,  # For the date column
    _KEY,  # For the key column
    _deleted,  # For deletions
    _live,  # For live rows
    _read_csv,  # For reading answers
    _to_tidy,  # For the tidy shape
    _to_wide,  # For the wide shape
    _typed,  # For the typed long frame
)
from pyecb.incremental import (
    _LOOKBACK_DAYS,  # For the default look-back window
    _apply_update,  # For merging an update into a CSV
    _checked,  # For checking a stored extract's shape
    _cut_short,  # For the series that need more than the look-back window
    _dates,  # For a stored extract's first date
    _holds_rows,  # For telling a stored extract from an empty export
    _key_value,  # For an extract's key and compared columns
    _lookback_start,  # For where a look-back re-fetch starts
    _numeric,  # For the value columns read as numbers
    _series_key,  # For asking for several series at once
    _stored_rows,  # For reading a stored extract
    _without_growth_units,  # For stored growth rates with a wrong unit
)
from pyecb.keys import (
    _AGENCY,  # For the ECB agency id
    _flow_id,  # For bare flow ids
    _flow_ref,  # For flow references
    _key_text,  # For key strings
    build_key,  # For building series keys
)
from pyecb.periods import (
    _bound,  # For start and end bounds
    _period_after,  # For the day after a period
    _timestamp,  # For updatedAfter stamps
    parse_period,  # For parsing period labels
)
from pyecb.structure import (
    _parse_dataflows,  # For reading the dataflow list
    _parse_structure,  # For reading a structure message
)

if TYPE_CHECKING:
    # Imported only for type checking; these names are used purely in annotations.

    import datetime as dt  # For the date type hints
    from collections.abc import Sequence  # For the sequence type hint

    import polars as pl  # For the polars DataFrame type hint
    import requests  # For the session and response type hints
    from wrapkit.io import FrameFormat  # For the output format type hint

    from pyecb.keys import KeySpec  # For the key argument type hint
    from pyecb.structure import _Structure  # For the structure type hint


# Package name, also the logger name.
_PACKAGE = "pyecb"

# Distribution name, for the polars install hint.
_DIST = "pyecb-client"

#: Root of the ECB Data Portal web service.
BASE_URL = "https://data-api.ecb.europa.eu/service"

#: The request limit this client keeps to. The ECB publishes none (its API
#: help pages and robots.txt give no number), so one request per second is
#: the client's own choice. Every client in the process shares it.
RATE_LIMIT = RateLimit(
    requests_per_second=1.0,
    source=(
        "no published limit; client default "
        "(https://data.ecb.europa.eu/help/api/overview, read 2026-12-05)"
    ),
)

# Throttle key: every client in the process shares one request budget.
_THROTTLE_KEY = "data-api.ecb.europa.eu"


# A 404 detail that means "the query matched nothing" (not an unknown dataflow).
_NO_SERIES = "No Series was returned"


# The package logger. As a library it only emits records; the NullHandler keeps
# them silent until an application (or the CLI) attaches a handler.
_log = package_logger(_PACKAGE)


class _RejectedQueryError(RuntimeError):
    """This class is the error for a query that the service rejects with HTTP 400."""


# --------------------------------------------------------------------------- #
# Client
# --------------------------------------------------------------------------- #
class EcbClient(BaseClient):
    """
    This class is the client for the ECB Data Portal.

    One instance lists dataflows, describes their dimensions and codes, builds
    series keys and pulls series into typed DataFrames. Network access and
    retries are handled internally; every call goes to the service and no
    answer is stored on disk. No API key is needed. Use it as a context
    manager, or call :meth:`close`, to close a session the client created.

    Args:
        timeout (float): Per-request timeout in seconds.
        requests_per_second (float | None): Rate of network requests.
            ``None`` or ``0`` means :data:`RATE_LIMIT`, one
            per second; a slower rate is allowed, a faster one raises
            :class:`RateLimitError`. It cannot be turned off. Every client in
            the process shares one budget.
        max_retries (int): Retries after a 429/5xx answer or a dropped
            connection, with exponential back-off.
        session (requests.Session | None): Optional pre-configured session.
    """

    distribution = _DIST
    project_url = "https://github.com/hmorao95/pyecb-client"
    default_base_url = BASE_URL
    default_timeout = 60.0
    rate_limit = RATE_LIMIT
    throttle_key = _THROTTLE_KEY
    retry_policy = RetryPolicy()
    logger = _log
    # Bodies are decoded here: the answers are UTF-8 without a charset in
    # Content-Type, where requests would assume ISO-8859-1.
    response_encoding = None
    # A caller's session keeps its own User-Agent, as it always has; the
    # client's is sent only when the session has requests' stock one.
    force_user_agent = False

    def __init__(
        self,
        timeout: float = 60.0,
        requests_per_second: float | None = None,
        max_retries: int = 4,
        session: requests.Session | None = None,
    ) -> None:
        """
        This method initialises the client; performs no network access.

        Args:
            timeout (float): Per-request timeout in seconds.
            requests_per_second (float | None): Rate of network requests;
                ``None`` or ``0`` for :data:`RATE_LIMIT`. A faster rate raises
                :class:`RateLimitError` (from the throttle).
            max_retries (int): Retries for 429/5xx answers and transport errors.
            session (requests.Session | None): Optional pre-built HTTP session.
        """
        # BaseClient owns the session (closed by close() and ``with`` when it
        # created it), the User-Agent, the timeout, the retries and the
        # throttle. It is given no cache folder: nothing is stored on disk.
        super().__init__(
            timeout=timeout,
            requests_per_second=requests_per_second,
            max_retries=max_retries,
            session=session,
        )
        if session is None:
            # The client's own session carries the User-Agent itself.
            self.session.headers["User-Agent"] = self.user_agent
        # Per-process, in-memory memos of the dataflow list and structure
        # messages (reference metadata every key lookup needs); nothing is
        # written to disk.
        self._flows: pd.DataFrame | None = None
        self._structures: dict[tuple[str, bool], _Structure] = {}

    # ------------------------------------------------------------------ #
    # HTTP
    # ------------------------------------------------------------------ #
    @override
    def _check(self, resp: requests.Response, label: str) -> None:
        """
        This method turns an HTTP error into a short message, except a "no series" 404.

        A 404 "No Series was returned" means the query matched nothing; it is
        left to :meth:`_request`, which answers ``""`` for it when asked to.

        Args:
            resp (requests.Response): The answer.
            label (str): The path, for the message.

        Raises:
            _RejectedQueryError: If the service answers with HTTP 400.
            RuntimeError: If the service answers with another HTTP error.
        """
        if resp.status_code < 400:  # ruff: ignore[magic-value-comparison] - HTTP error statuses
            return
        detail = _error_text(resp)
        if resp.status_code == 404 and detail.startswith(_NO_SERIES):  # ruff: ignore[magic-value-comparison] - HTTP 404
            return
        msg = f"ECB API error (HTTP {resp.status_code}) for {label}: {detail}"
        if resp.status_code == 400:  # ruff: ignore[magic-value-comparison] - HTTP 400
            raise _RejectedQueryError(msg)
        raise RuntimeError(msg)

    def _request(
        self,
        path: str,
        params: Sequence[tuple[str, str]] = (),
        *,
        missing_ok: bool = False,
    ) -> str:
        """
        This method performs one GET below :data:`BASE_URL` and returns the body as text.

        Calls the service (retrying 429/5xx answers and dropped connections)
        and turns an HTTP error into a short message. Nothing is stored on
        disk.

        Args:
            path (str): Path below the base URL, e.g. ``"data/EXR/D.USD.EUR.SP00.A"``.
            params (Sequence[tuple[str, str]]): Query parameters.
            missing_ok (bool): Answer ``""`` when the
                service says no series matched (a 404 "No Series was
                returned"), instead of raising.

        Returns:
            str: The body.

        Raises:
            RuntimeError: If the service answers with an HTTP error.
        """
        resp = self._send("GET", path, params=list(params), label=path)
        if resp.status_code == 404:  # ruff: ignore[magic-value-comparison] - HTTP 404, "no series" (see _check)
            if missing_ok:
                _log.debug("No series for %s", path)
                return ""
            msg = f"ECB API error (HTTP 404) for {path}: {_error_text(resp)}"
            raise RuntimeError(msg)
        # The answers are UTF-8 without a charset in Content-Type, where
        # requests would assume ISO-8859-1.
        return resp.content.decode("utf-8", errors="replace")

    # ------------------------------------------------------------------ #
    # Browsing
    # ------------------------------------------------------------------ #
    def dataflows(self, search: str | None = None) -> pd.DataFrame:
        """
        This method lists the ECB's dataflows.

        Args:
            search (str | None): Keep the dataflows whose id or name contains
                this text, ignoring case.

        Returns:
            pd.DataFrame: Columns ``[flow, name, structure, version]``:
            ``structure`` is the data structure (DSD) id; several dataflows
            can share one (``FM``, ``YC`` and ``CISS`` use ``ECB_FMD2``).
        """
        if self._flows is None:
            self._flows = _parse_dataflows(self._request(f"dataflow/{_AGENCY}"))
        flows = self._flows
        if search:
            needle = search.strip().lower()
            text = flows["flow"].str.lower() + " " + flows["name"].str.lower()
            flows = flows[text.str.contains(needle, regex=False).to_numpy()]
        return flows.reset_index(drop=True)

    def _structure(self, flow: str, *, codes: bool = False) -> _Structure:
        """
        This method fetches (once per process) a dataflow's structure.

        Args:
            flow (str): The dataflow id.
            codes (bool): Also fetch the code lists and concepts (the
                dataflow's descendants, a few hundred kilobytes) rather than
                the dataflow and data structure only.

        Returns:
            _Structure: The parsed structure.
        """
        flow_id = _flow_id(flow)
        if (flow_id, True) in self._structures:
            return self._structures[flow_id, True]
        if (flow_id, codes) not in self._structures:
            text = self._request(
                f"dataflow/{_AGENCY}/{flow_id}/latest",
                [("references", "descendants" if codes else "children")],
            )
            self._structures[flow_id, codes] = _parse_structure(text, flow_id)
        return self._structures[flow_id, codes]

    def dimensions(self, flow: str) -> pd.DataFrame:
        """
        This method describes a dataflow's key: its dimensions in order.

        Args:
            flow (str): The dataflow id, such as ``EXR``.

        Returns:
            pd.DataFrame: Columns ``[position, dimension, name, codelist,
            codes]``: the dimension id, its concept name, its code list and
            the number of codes in it. The code lists are the data
            structure's, shared by every dataflow that uses it, so not every
            code has data in this dataflow.
        """
        spec = self._structure(flow, codes=True)
        return pd.DataFrame(
            [
                {
                    "position": d.position,
                    "dimension": d.id,
                    "name": spec.concepts.get(d.id, d.id),
                    "codelist": d.codelist,
                    "codes": len(spec.codelists.get(d.codelist or "", {})),
                }
                for d in spec.dimensions
            ],
            columns=["position", "dimension", "name", "codelist", "codes"],
        )

    def codes(
        self, flow: str, dimension: str, search: str | None = None
    ) -> pd.DataFrame:
        """
        This method lists the codes of a dimension (or a coded attribute such as ``UNIT``).

        Args:
            flow (str): The dataflow id.
            dimension (str): A dimension or attribute id, ignoring case.
            search (str | None): Keep the codes whose code or name contains
                this text, ignoring case.

        Returns:
            pd.DataFrame: Columns ``[code, name]``.

        Raises:
            ValueError: If the dataflow has no such dimension or attribute, or
                it is not coded.
        """
        spec = self._structure(flow, codes=True)
        wanted = dimension.strip().upper()
        found = {c.id: c for c in (*spec.dimensions, *spec.attributes)}.get(wanted)
        if found is None:
            dims = ", ".join(d.id for d in spec.dimensions)
            msg = f"{spec.flow} has no dimension {dimension!r}; its dimensions are {dims}."
            raise ValueError(msg)
        if found.codelist is None:
            msg = f"{spec.flow}'s {found.id} is free text, without a code list."
            raise ValueError(msg)
        listing = spec.codelists.get(found.codelist, {})
        frame = pd.DataFrame(list(listing.items()), columns=["code", "name"])
        if search:
            needle = search.strip().lower()
            text = frame["code"].str.lower() + " " + frame["name"].str.lower()
            frame = frame[text.str.contains(needle, regex=False).to_numpy()]
        return frame.reset_index(drop=True)

    def build_key(self, flow: str, values: Mapping[str, Any] | None = None) -> str:
        """
        This method builds a series key for a dataflow from dimension values.

        Reads the dimension order from the dataflow's data structure (one
        small request, then remembered); see :func:`build_key`.

        Args:
            flow (str): The dataflow id.
            values (Mapping[str, Any] | None): Dimension id (any case) to a
                code, ``+``-joined codes, a list of codes or ``None``; missing
                dimensions are wildcards.

        Returns:
            str: The key, such as ``M.USD+JPY.EUR.SP00.A``.
        """
        spec = self._structure(flow)
        return build_key([d.id for d in spec.dimensions], values or {})

    def _key(self, flow: str, key: KeySpec) -> str:
        """
        This method turns a key argument into a key string.

        Args:
            flow (str): The dataflow id.
            key (KeySpec): A key string, a mapping of dimension values or
                ``None`` (every series).

        Returns:
            str: The key.
        """
        if isinstance(key, Mapping):
            return self.build_key(flow, key)
        if key is None or not str(key).strip():
            return self.build_key(flow)
        return _key_text(key)

    # ------------------------------------------------------------------ #
    # Data
    # ------------------------------------------------------------------ #
    def _fetch_long(
        self,
        flow: str,
        key: KeySpec = None,
        start: str | dt.date | None = None,
        end: str | dt.date | None = None,
        *,
        updated_after: str | dt.date | None = None,
        first_n: int | None = None,
        last_n: int | None = None,
        attributes: bool = True,
        detail: str | None = None,
    ) -> pd.DataFrame:
        """
        This method runs one data query and returns the typed long frame.

        Args:
            flow (str): The dataflow.
            key (KeySpec): The series key.
            start (str | dt.date | None): Inclusive first period.
            end (str | dt.date | None): Inclusive last period.
            updated_after (str | dt.date | None): Only observations added,
                revised or deleted after this time.
            first_n (int | None): At most this many observations per series,
                from the first.
            last_n (int | None): At most this many observations per series,
                from the latest.
            attributes (bool): Include the attributes (``detail=full``).
            detail (str | None): Override the ``detail`` parameter
                (``nodata`` for :meth:`series_info`).

        Returns:
            pd.DataFrame: The rows.

        Raises:
            ValueError: For a bad bound, a start after the end or a bad count.
            _RejectedQueryError: If the service rejects the query (HTTP 400)
                and the start is not in the future.
        """
        ref = _flow_ref(flow)
        lo, hi = _bound(start, "start"), _bound(end, "end")
        # The end covers its whole period: 2024-07 to 2024 is a valid range.
        if lo and hi and parse_period(lo) >= _period_after(hi):
            msg = f"start={start!r} is after end={end!r}."
            raise ValueError(msg)
        text_key = self._key(ref, key)
        # "." and ".." (every series of two or three dimensions) are steps to
        # another folder in an address; without a key the service sends them all.
        path = f"data/{ref}" if text_key in {".", ".."} else f"data/{ref}/{text_key}"
        params = [("format", "csvdata")]
        for name, value in (
            ("startPeriod", lo),
            ("endPeriod", hi),
            (
                "updatedAfter",
                _timestamp(updated_after) if updated_after is not None else None,
            ),
            ("firstNObservations", _count(first_n, "first_n")),
            ("lastNObservations", _count(last_n, "last_n")),
            ("detail", detail or (None if attributes else "dataonly")),
        ):
            if value is not None:
                params.append((name, value))
        try:
            text = self._request(path, params, missing_ok=True)
        except _RejectedQueryError:
            if lo is None or parse_period(lo) <= pd.Timestamp.now().normalize():
                raise
            # So does the service answer a start in the future in a dataflow
            # without forecasts.
            _log.info(
                "%s: rejected; read as no observations, as start %s is in the future",
                path, lo,
            )  # fmt: skip
            return pd.DataFrame()
        frame = _read_csv(text) if detail == "nodata" else _typed(text)
        _log.info(
            "%s/%s: fetched %d rows", ref, text_key or "(all)", len(frame)
        )  # fmt: skip
        return frame

    @overload
    def series(
        self,
        flow: str,
        key: KeySpec = ...,
        start: str | dt.date | None = ...,
        end: str | dt.date | None = ...,
        *,
        updated_after: str | dt.date | None = ...,
        first_n: int | None = ...,
        last_n: int | None = ...,
        attributes: bool = ...,
        wide: bool = ...,
        tidy: bool = ...,
        as_polars: Literal[False] = ...,
    ) -> pd.DataFrame: ...

    @overload
    def series(
        self,
        flow: str,
        key: KeySpec = ...,
        start: str | dt.date | None = ...,
        end: str | dt.date | None = ...,
        *,
        updated_after: str | dt.date | None = ...,
        first_n: int | None = ...,
        last_n: int | None = ...,
        attributes: bool = ...,
        wide: bool = ...,
        tidy: bool = ...,
        as_polars: Literal[True],
    ) -> pl.DataFrame: ...

    def series(
        self,
        flow: str,
        key: KeySpec = None,
        start: str | dt.date | None = None,
        end: str | dt.date | None = None,
        *,
        updated_after: str | dt.date | None = None,
        first_n: int | None = None,
        last_n: int | None = None,
        attributes: bool = True,
        wide: bool = False,
        tidy: bool = False,
        as_polars: bool = False,
    ) -> pd.DataFrame | pl.DataFrame:
        """
        This method fetches series of a dataflow into a DataFrame.

        The default (long) frame has one row per series and observation, as
        the ECB publishes it: ``key`` (``EXR.D.USD.EUR.SP00.A``), one column
        per dimension, the raw ``time_period`` label, ``date`` (the first day
        of the period: ``2024-Q3`` is 2024-07-01, ``2024-W27`` its Monday),
        ``obs_value`` (float) and the attributes as text (``obs_status``,
        ``unit``, ``unit_mult``, ``decimals``, ``title``, ...), all under the
        ECB's names in lower case. Rows are sorted by key, then date.

        ``wide=True`` pivots to ``date`` plus one column per series key;
        ``tidy=True`` returns the long shape shared with the other wrappers:
        ``date``, the key's dimensions, ``value`` and ``unit`` (``UNIT``, or
        ``UNIT_MEASURE`` in the dataflows that have that instead, with
        ``UNIT_MULT`` folded in: ``EUR millions``). Growth rates and
        contributions to growth in the latter have no ``unit``: the code there
        is that of the level.

        A query that matches nothing returns an empty frame. Both period
        bounds are inclusive and take the ECB's labels for the series'
        frequency: ``2024``, ``2024-S1``, ``2024-Q2``, ``2024-06``,
        ``2024-W23`` or a day; a coarser label covers its whole period
        (``end="2024"`` includes 2024-Q4 and 2024-12-31).

        Args:
            flow (str): The dataflow id, such as ``EXR``, ``FM``, ``HICP``.
            key (KeySpec): A key string (``D.USD.EUR.SP00.A``; empty parts are
                wildcards, ``+`` joins alternatives), a mapping of dimension
                values (``{"freq": "D", "currency": ["USD", "JPY"]}``) or
                ``None`` for every series of the dataflow.
            start (str | dt.date | None): Inclusive first period.
            end (str | dt.date | None): Inclusive last period.
            updated_after (str | dt.date | None): Only observations added,
                revised or deleted after this time (naive values are UTC); the
                long frame then has an ``action`` column (``Replace`` or
                ``Delete``) and the other shapes leave deletions out.
            first_n (int | None): At most this many observations per series,
                counting from the first.
            last_n (int | None): At most this many observations per series,
                counting back from the latest.
            attributes (bool): Include the attributes; ``False`` asks for
                ``detail=dataonly`` (smaller answers, no ``unit``).
            wide (bool): Return one column per series.
            tidy (bool): Return the tidy long shape.
            as_polars (bool): Return a polars DataFrame (needs the ``polars``
                extra).

        A bad argument raises ``ValueError``; an error answer from the service
        raises ``RuntimeError``.

        Returns:
            pd.DataFrame | pl.DataFrame: The observations.

        Raises:
            ValueError: If both ``wide`` and ``tidy`` are asked for.
        """
        if wide and tidy:
            msg = "Pick one of wide=True and tidy=True."
            raise ValueError(msg)
        frame = self._fetch_long(
            flow, key, start, end, updated_after=updated_after, first_n=first_n,
            last_n=last_n, attributes=attributes,
        )  # fmt: skip
        if tidy:
            frame = _to_tidy(frame)
        elif wide:
            frame = _to_wide(frame)
        return _to_polars(frame, _DIST) if as_polars else frame

    def series_info(self, flow: str, key: KeySpec = None) -> pd.DataFrame:
        """
        This method describes the series a key matches, without their observations.

        Args:
            flow (str): The dataflow id.
            key (KeySpec): The key (see :meth:`series`).

        Returns:
            pd.DataFrame: One row per series: ``key``, the dimensions and the
            series attributes (``title``, ``title_compl``, ``unit``,
            ``unit_mult``, ``decimals``, ...), as text. Empty when nothing
            matches.
        """
        return self._fetch_long(flow, key, detail="nodata")

    def _fetch(
        self, flow: str, key: KeySpec, kwargs: Mapping[str, Any]
    ) -> pd.DataFrame:
        """
        This method runs :meth:`series` for a pandas result, ignoring ``as_polars``.

        Args:
            flow (str): The dataflow.
            key (KeySpec): The key.
            kwargs (Mapping[str, Any]): Further :meth:`series` arguments.

        Returns:
            pd.DataFrame: The rows.
        """
        options = {k: v for k, v in kwargs.items() if k != "as_polars"}
        return self.series(flow, key, **options, as_polars=False)

    # ------------------------------------------------------------------ #
    # Export
    # ------------------------------------------------------------------ #
    def _write(
        self,
        path: str | Path,
        fmt: FrameFormat,
        flow: str,
        key: KeySpec,
        kwargs: Mapping[str, Any],
    ) -> Path:
        """
        This method fetches with :meth:`series` and writes the result.

        Args:
            path (str | Path): Destination.
            fmt (FrameFormat): Output format.
            flow (str): The dataflow.
            key (KeySpec): The key.
            kwargs (Mapping[str, Any]): Further :meth:`series` arguments.

        Returns:
            Path: The path written.
        """
        frame = self._fetch(flow, key, kwargs)
        written = write_frame(frame, path, fmt)
        _log.info("Wrote %d rows to %s", len(frame), written)
        return written

    def to_csv(
        self, path: str | Path, flow: str, key: KeySpec = None, **kwargs: Any
    ) -> Path:
        """
        This method fetches with :meth:`series` and writes a CSV.

        Args:
            path (str | Path): Destination ``.csv`` path.
            flow (str): The dataflow id.
            key (KeySpec): The key.
            **kwargs (Any): Further :meth:`series` arguments.

        Returns:
            Path: The path written.
        """
        return self._write(path, "csv", flow, key, kwargs)

    def to_excel(
        self, path: str | Path, flow: str, key: KeySpec = None, **kwargs: Any
    ) -> Path:
        """
        This method fetches with :meth:`series` and writes an Excel workbook (sheet ``data``).

        Args:
            path (str | Path): Destination ``.xlsx`` path.
            flow (str): The dataflow id.
            key (KeySpec): The key.
            **kwargs (Any): Further :meth:`series` arguments.

        Returns:
            Path: The path written.
        """
        return self._write(path, "excel", flow, key, kwargs)

    def to_parquet(
        self, path: str | Path, flow: str, key: KeySpec = None, **kwargs: Any
    ) -> Path:
        """
        This method fetches with :meth:`series` and writes a Parquet file.

        Args:
            path (str | Path): Destination ``.parquet`` path.
            flow (str): The dataflow id.
            key (KeySpec): The key.
            **kwargs (Any): Further :meth:`series` arguments.

        Returns:
            Path: The path written.
        """
        return self._write(path, "parquet", flow, key, kwargs)

    def to_json(
        self, path: str | Path, flow: str, key: KeySpec = None, **kwargs: Any
    ) -> Path:
        """
        This method fetches with :meth:`series` and writes JSON records (ISO dates).

        Args:
            path (str | Path): Destination ``.json`` path.
            flow (str): The dataflow id.
            key (KeySpec): The key.
            **kwargs (Any): Further :meth:`series` arguments.

        Returns:
            Path: The path written.
        """
        return self._write(path, "json", flow, key, kwargs)

    # ------------------------------------------------------------------ #
    # Incremental update
    # ------------------------------------------------------------------ #
    def new_observations(
        self,
        existing: pd.DataFrame | str | Path,
        flow: str,
        key: KeySpec = None,
        *,
        include_revisions: bool = True,
        **kwargs: Any,
    ) -> pd.DataFrame:
        """
        This method fetches only the observations missing from an already-extracted set.

        The file-free building block behind :meth:`update_csv`: it fetches with
        :meth:`series` and returns the rows whose key (series key and date; in
        the tidy shape the dimensions and date) is not in ``existing``, plus,
        with ``include_revisions``, rows whose values have since changed. Pass
        ``start`` or ``updated_after`` to limit the fetch; a series that is not
        in ``existing`` then comes without its earlier rows.

        Args:
            existing (pd.DataFrame | str | Path): The prior extract (long or
                tidy), or a path to its CSV (a missing file, or one without
                rows, counts as empty).
            flow (str): The dataflow id.
            key (KeySpec): The key.
            include_revisions (bool): Also return revised rows.
            **kwargs (Any): Further :meth:`series` arguments (``start``,
                ``tidy``, ...); not ``wide``.

        Returns:
            pd.DataFrame: The new (and revised) rows.
        """
        tidy = bool(kwargs.get("tidy"))
        _no_wide(kwargs)
        fresh = _live(self._fetch(flow, key, kwargs))
        if fresh.empty:
            return fresh
        keys, values = _key_value(fresh, tidy=tidy)
        if isinstance(existing, (str, Path)) and not _holds_rows(Path(existing)):
            existing = pd.DataFrame()
        prior = read_existing(existing, fresh, _numeric(values))
        if len(prior.columns):  # an empty DataFrame() means nothing stored yet
            source = (
                "The existing extract"
                if isinstance(existing, pd.DataFrame)
                else existing
            )
            _checked(prior, source, tidy=tidy)
        new = select_new(
            fresh, prior, keys, values, include_revisions=include_revisions
        )
        _log.info("%s: %d new/revised rows versus the existing extract", flow, len(new))
        return new

    def update_csv(
        self,
        path: str | Path,
        flow: str,
        key: KeySpec = None,
        *,
        updated_after: str | dt.date | None = None,
        lookback_days: int = _LOOKBACK_DAYS,
        **kwargs: Any,
    ) -> pd.DataFrame:
        """
        This method incrementally updates a CSV with new and revised observations.

        On the first run (no file, or one without rows) the full extract is
        written. Later runs re-fetch a look-back window: from
        ``lookback_days`` (730 by default) before the earliest of the series'
        last stored dates, so every series is re-read over the stretch where
        the ECB still revises monthly and quarterly data. A file that holds
        forecasts (dates later than today) is re-read from its first date,
        since a new edition can revise all of it. A series that the file does not
        hold yet, such as a country the ECB added since, is fetched from the
        file's first date (one more request). The rows are upserted on the key
        (series key and date; in the tidy shape the dimensions and date): new
        rows are appended, changed values overwrite stale ones, and stored
        history is kept. An unchanged file is left untouched. An explicit
        ``start`` is kept in every case; a warning in the log names the new
        series it cuts. Use the same key and filters on every run. The update
        is wrapkit's ``update_frame``: the file is sorted by the key and has
        the same bytes on every run, and a stored file with other columns
        raises ``wrapkit.incremental.SchemaChangeError``.

        A new series is noticed by its values in the look-back window. One
        that ended before the window is not, and nothing says so: after
        widening the key, run once with the file's first date as ``start``.

        With ``updated_after`` a later run asks the ECB instead for what
        changed after that time (``updatedAfter``), and also removes the
        observations the ECB reports as deleted; a plain re-fetch cannot see
        deletions. On the first run it has no effect.

        In a tidy file of version 0.4.0, growth rates have the unit of the
        level they are computed from (``EUR tens``); the next run clears it in
        every stored row.

        Args:
            path (str | Path): CSV to create or update in place.
            flow (str): The dataflow id.
            key (KeySpec): The key.
            updated_after (str | dt.date | None): Fetch only the changes after
                this time, deletions included, instead of the look-back window
                (not on the first run).
            lookback_days (int): Days re-fetched before the earliest of the
                series' last stored dates (not for a file with forecasts);
                every 365 days are one calendar year.
            **kwargs (Any): Further :meth:`series` arguments (``start``,
                ``end``, ``tidy``, ...); not ``wide``.

        Returns:
            pd.DataFrame: The rows newly added or revised; empty when the file
            was already up to date.
        """
        path = Path(path)
        tidy = bool(kwargs.get("tidy"))
        _no_wide(kwargs)
        options = {k: v for k, v in kwargs.items() if k not in {"tidy", "as_polars"}}
        stored = _holds_rows(path)
        if not stored and updated_after is not None:
            _log.info(
                "%s holds no rows yet: fetching the full extract, not only the "
                "changes after %s",
                path, updated_after,
            )  # fmt: skip
            updated_after = None
        chosen = options.get("start") is not None
        if stored and updated_after is None and not chosen:
            options["start"] = _lookback_start(path, lookback_days, tidy=tidy)
        long = self.series(flow, key, updated_after=updated_after, **options)
        if stored:
            long = self._completed(
                path, flow, key, long, options, tidy=tidy, chosen=chosen
            )
        live = _live(long).drop(columns=_ACTION, errors="ignore")
        deleted = _deleted(long)
        fresh = _to_tidy(live) if tidy else live
        gone = _to_tidy(deleted) if tidy else deleted
        if not stored:
            if fresh.empty:
                _log.info("Nothing to write to %s", path)
                return fresh
            path.unlink(missing_ok=True)  # an empty export, whatever its header
        elif tidy and not fresh.empty:
            fresh = _without_growth_units(path, fresh, named="unit" in live.columns)
        return _apply_update(path, fresh, gone, tidy=tidy)

    def _completed(
        self,
        path: Path,
        flow: str,
        key: KeySpec,
        long: pd.DataFrame,
        options: Mapping[str, Any],
        *,
        tidy: bool,
        chosen: bool,
    ) -> pd.DataFrame:
        """
        This method adds the earlier rows of series that a later run fetched only in part.

        The look-back window, and an ``updatedAfter`` answer, are meant for
        series already stored. The others (see :func:`_cut_short`) are fetched
        from the file's first date, with one request for all of them.

        Args:
            path (Path): The stored CSV.
            flow (str): The dataflow.
            key (KeySpec): The key.
            long (pd.DataFrame): The rows fetched, in the long shape.
            options (Mapping[str, Any]): The :meth:`series` arguments they were
                fetched with, without ``updated_after``.
            tidy (bool): Whether the file is in the tidy shape.
            chosen (bool): Whether the caller chose the start. It is then
                kept, and a warning names the series it cuts.

        Returns:
            pd.DataFrame: ``long``, with the whole period of those series.
        """
        live = _live(long).drop(columns=_ACTION, errors="ignore")
        if live.empty:
            return long
        stored = _stored_rows(path, tidy=tidy)
        first, label = _dates(stored).min(), _bound(options.get("start"), "start")
        if pd.isna(first) or (label and parse_period(label) <= first):
            return long
        series = _cut_short(stored, live, tidy=tidy)
        if not series:
            return long
        asked = _series_key(series, self._key(flow, key))
        if chosen:
            _log.warning(
                "Series or forecasts new to %s: %s. The start you gave leaves out "
                "their earlier rows; update once with start='%s' to read them",
                path, asked, first.date(),
            )  # fmt: skip
            return long
        _log.info(
            "Series or forecasts new to %s, fetched from %s: %s",
            path, first.date(), asked,
        )  # fmt: skip
        whole: pd.DataFrame = self.series(
            flow, asked, **{**options, "start": first.date()}
        )
        if whole.empty:
            _log.warning(
                "Series or forecasts new to %s have only their latest rows, as the "
                "ECB sent nothing for %s alone; update once with start='%s' to "
                "complete them",
                path, asked, first.date(),
            )  # fmt: skip
            return long
        rows = pd.concat([long, whole[whole[_KEY].isin(series)]], ignore_index=True)
        return (
            rows.drop_duplicates([_KEY, _DATE], keep="last")
            .sort_values([_KEY, _DATE], kind="stable")
            .reset_index(drop=True)
        )


def _count(value: int | None, name: str) -> str | None:
    """
    This function checks an observation count.

    Args:
        value (int | None): The count.
        name (str): The argument name.

    Returns:
        str | None: The count as text, or ``None``.

    Raises:
        ValueError: If the count is not a positive whole number.
    """
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, numbers.Integral) or value < 1:
        msg = f"{name} must be a positive whole number, got {value!r}."
        raise ValueError(msg)
    return str(int(value))


def _no_wide(kwargs: Mapping[str, Any]) -> None:
    """
    This function refuses the wide shape for incremental updates.

    Args:
        kwargs (Mapping[str, Any]): The :meth:`EcbClient.series` arguments.

    Raises:
        ValueError: If ``wide`` is set.
    """
    if kwargs.get("wide"):
        msg = "Incremental updates keep the long or tidy shape, not wide=True."
        raise ValueError(msg)


def _error_text(resp: requests.Response) -> str:
    """
    This function extracts a short error message from an ECB error answer.

    The service answers errors with ``application/problem+json``
    (``{"title": ..., "status": ..., "detail": ...}``); a "no series" detail
    quotes the whole query as XML after ``: <?xml``, which is cut. A 400 comes
    back as an HTML "access blocked" page from the content-delivery network
    instead, which says nothing about the cause; it is replaced by a hint.

    Args:
        resp (requests.Response): The failed answer.

    Returns:
        str: The message.
    """
    try:
        body = resp.json()
    except ValueError:
        if resp.status_code == 400:  # ruff: ignore[magic-value-comparison] - HTTP 400
            return (
                "the query was rejected; check the number of dimensions in the "
                "key, the codes and the period formats"
            )
        return resp.text.strip()[:200] or resp.reason or "no details"
    if isinstance(body, dict):
        text = body.get("detail") or body.get("title")
        if text:
            return str(text).split(": <?xml", 1)[0][:300]
    return str(body)[:200]
