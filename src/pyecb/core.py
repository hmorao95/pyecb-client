"""
Client and helpers for the ECB Data Portal (SDMX 2.1 REST API).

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
  * caches raw answers on disk so repeat calls are cheap.

The module also defines a small :class:`_Cli` facade that `python-fire
<https://github.com/google/python-fire>`_ turns into a command-line interface.

Data source (no API key needed):
    https://data.ecb.europa.eu/

Example:
    >>> from pyecb import EcbClient
    >>> ecb = EcbClient()
    >>> ecb.series("EXR", "D.USD.EUR.SP00.A", start="2024")
    >>> ecb.series("EXR", {"freq": "M", "currency": ["USD", "JPY"]}, wide=True)
    >>> ecb.series("HICP", "M.U2.N.000000.4D0.ANR", last_n=12, tidy=True)

Command line:
    ecb-api dataflows --search rate
    ecb-api series EXR D.USD.EUR.SP00.A --start 2024 --out usd.csv
    ecb-api update-csv rates.csv FM B.U2.EUR.4F.KR.MRR_FR.LEV --tidy
"""

from __future__ import annotations

import datetime as dt  # File times and the updatedAfter timestamp.
import io  # Reads CSV answers from text.
import math  # Tells NaN cells apart.
import numbers  # Accepts numpy integers where ints are.
import re  # Validates keys, flows and period labels.

# Structure messages are XML only; see _xml for why the standard library is safe here.
import xml.etree.ElementTree as ET  # ruff: ignore[suspicious-xml-etree-import] - safe for this input; see _xml
from collections.abc import Iterable, Mapping, Sequence  # Keys and code lists.
from itertools import starmap  # Pairs each unit with its multiplier.
from pathlib import Path  # Cross-platform paths for the cache and outputs.
from typing import TYPE_CHECKING, Any, Literal, NamedTuple, Union, overload

import pandas as pd  # The tabular data type returned throughout.
import requests  # HTTP client for the ECB web service.

# Shared plumbing of the wrappers (logging, cache, retries, frames, CLI).
from wrapkit.cache import DEFAULT_CACHE_DIR, DiskCache, resolve_cache_dir
from wrapkit.cli import as_text, resolve_out, run, set_parse_fns
from wrapkit.frames import as_polars as _to_polars
from wrapkit.frames import empty_tidy, tidy_frame
from wrapkit.http import (
    RateLimit,
    RateLimitError,
    RetryPolicy,
    Throttle,
    get_with_retries,
    user_agent,
)
from wrapkit.incremental import key_strings, read_existing, select_new, upsert
from wrapkit.io import write_frame
from wrapkit.log import configure_logging, loggable, package_logger

if TYPE_CHECKING:
    # Imported only for type checking; these names are used purely in annotations.
    from collections.abc import Callable

    import polars as pl
    from wrapkit.cache import CacheDir
    from wrapkit.io import FrameFormat

# Only the public surface is exported; helpers and the CLI facade stay private.
__all__ = [
    "BASE_URL",
    "DEFAULT_CACHE_DIR",
    "RATE_LIMIT",
    "EcbClient",
    "KeySpec",
    "RateLimitError",
    "build_key",
    "main",
    "parse_period",
]

# Package name, also the cache directory under ``~/.cache``.
_PACKAGE = "pyecb"

# Distribution name, for the polars install hint.
_DIST = "ecb-api"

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

# The maintenance agency of every ECB dataflow.
_AGENCY = "ECB"

# Browser-like User-Agent naming this project.
_USER_AGENT = user_agent("ecb-api", "0.1", "https://github.com/hmorao95/ecb-api")

#: What a series key argument accepts: a key string (``D.USD+JPY.EUR.SP00.A``,
#: empty parts are wildcards), a mapping of dimension ids to a code, a list of
#: codes or ``None`` (wildcard), or ``None`` for every series of the dataflow.
#: ``Union`` keeps it valid at runtime on Python 3.10.
KeySpec = Union[str, Mapping[str, Union[str, Sequence[str], None]], None]  # ruff: ignore[non-pep604-annotation-union]

# The columns the long frame always has besides the dimensions and attributes.
_KEY = "key"
_PERIOD = "time_period"
_DATE = "date"
_VALUE = "obs_value"
_ACTION = "action"

# The tidy shape's compared columns.
_TIDY_VALUES = ("value", "unit")

# Days re-fetched before the earliest last stored date on an update: the ECB
# revises monthly and quarterly series (HICP, MFI rates, balance of payments)
# over the following year or two, and two years of a daily series is only
# about 500 rows per series.
_LOOKBACK_DAYS = 730

# The SDMX action of an observation deleted since ``updatedAfter``.
_DELETE = "Delete"

# A dataflow reference: an id, or ``AGENCY,ID[,VERSION]``.
_FLOW = re.compile(r"^[A-Z0-9_]+(?:,[A-Z0-9_]+(?:,[A-Z0-9_.]+)?)?$")

# A series key: codes (letters, digits, ``_``, ``-``), ``+`` alternatives and
# dots between dimensions; an empty part is a wildcard.
_KEY_TEXT = re.compile(r"^[A-Z0-9_+.\-]*$")

# Period labels as the ECB writes them, by frequency.
_YEAR = re.compile(r"^(\d{4})$")
_HALF = re.compile(r"^(\d{4})-S([12])$")
_QUARTER = re.compile(r"^(\d{4})-Q([1-4])$")
_MONTH = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")
_WEEK = re.compile(r"^(\d{4})-W(\d{2})$")
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# Each label pattern with the first day of its period.
_PERIODS: tuple[tuple[re.Pattern[str], Callable[[re.Match[str]], dt.date]], ...] = (
    (_YEAR, lambda m: dt.date(int(m[1]), 1, 1)),
    (_HALF, lambda m: dt.date(int(m[1]), 6 * int(m[2]) - 5, 1)),
    (_QUARTER, lambda m: dt.date(int(m[1]), 3 * int(m[2]) - 2, 1)),
    (_MONTH, lambda m: dt.date(int(m[1]), int(m[2]), 1)),
    (_WEEK, lambda m: dt.date.fromisocalendar(int(m[1]), int(m[2]), 1)),
    (_DAY, lambda m: dt.date.fromisoformat(m[0])),
)

# Each label pattern with the length of its period.
_LENGTHS: tuple[tuple[re.Pattern[str], pd.DateOffset], ...] = (
    (_YEAR, pd.DateOffset(years=1)),
    (_HALF, pd.DateOffset(months=6)),
    (_QUARTER, pd.DateOffset(months=3)),
    (_MONTH, pd.DateOffset(months=1)),
    (_WEEK, pd.DateOffset(days=7)),
    (_DAY, pd.DateOffset(days=1)),
)

# A 404 detail that means "the query matched nothing" (not an unknown dataflow).
_NO_SERIES = "No Series was returned"

# The words for common UNIT_MULT powers of ten (the ECB's CL_UNIT_MULT names).
_MULTIPLIERS = {
    "1": "tens",
    "2": "hundreds",
    "3": "thousands",
    "6": "millions",
    "9": "billions",
    "12": "trillions",
    "-2": "hundredths",
    "-3": "thousandths",
}

# Columns the CLI prints for the long shape, when present.
_MAIN_COLUMNS = (_KEY, _PERIOD, _VALUE, "obs_status", "unit", "unit_mult", "title")

# SDMX-ML 2.1 namespaces of the structure messages.
_NS = {
    "mes": "http://www.sdmx.org/resources/sdmxml/schemas/v2_1/message",
    "str": "http://www.sdmx.org/resources/sdmxml/schemas/v2_1/structure",
    "com": "http://www.sdmx.org/resources/sdmxml/schemas/v2_1/common",
}
_XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"

# The package logger. As a library it only emits records; the NullHandler keeps
# them silent until an application (or the CLI) attaches a handler.
_log = package_logger(_PACKAGE)

# Marks the handlers the CLI installs, so reconfiguring replaces them.
_CLI_HANDLER_FLAG = "_pyecb_cli_handler"


# --------------------------------------------------------------------------- #
# Periods
# --------------------------------------------------------------------------- #
def _period_start(label: object) -> pd.Timestamp | None:
    """
    Return the first day of an ECB period label, or ``None`` if it is not one.

    Args:
        label (object): A label such as ``2024``, ``2024-S2``, ``2024-Q3``,
            ``2024-07``, ``2024-W27`` or ``2024-07-01``.

    Returns:
        pd.Timestamp | None: The period's first day (a week starts on its ISO
        Monday), or ``None``.
    """
    text = str(label).strip().upper()
    for pattern, first_day in _PERIODS:
        if m := pattern.match(text):
            try:
                return pd.Timestamp(first_day(m))
            except ValueError:  # week 53 of a 52-week year, 2024-02-30
                return None
    return None


def parse_period(label: str) -> pd.Timestamp:
    """
    Turn an ECB period label into the first day of the period.

    The labels follow the frequency: ``2024`` (annual), ``2024-S1`` (half-year),
    ``2024-Q2`` (quarter), ``2024-06`` (month), ``2024-W23`` (ISO week, which
    starts on Monday) and ``2024-06-03`` (daily and business-daily).

    Args:
        label (str): The label.

    Returns:
        pd.Timestamp: The period start.

    Raises:
        ValueError: If ``label`` is not an ECB period label.
    """
    start = _period_start(label)
    if start is None:
        msg = (
            f"Cannot parse period {label!r}; use 2024, 2024-S1, 2024-Q2, "
            "2024-06, 2024-W23 or 2024-06-03."
        )
        raise ValueError(msg)
    return start


def _period_after(label: str) -> pd.Timestamp:
    """
    Return the first day after the period of an ECB period label.

    An end bound covers its whole period: ``end="2024"`` runs to the end of
    2024, so the day after is 2025-01-01.

    Args:
        label (str): A period label, already checked (see :func:`_bound`).

    Returns:
        pd.Timestamp: The first day of the next period.
    """
    start = parse_period(label)
    text = label.strip().upper()
    length = next(step for pattern, step in _LENGTHS if pattern.match(text))
    return start + length


def _bound(value: str | dt.date | None, name: str) -> str | None:
    """
    Check a ``start``/``end`` argument and return it as the ECB expects it.

    Args:
        value (str | dt.date | None): A period label or a date.
        name (str): The argument name, for the error message.

    Returns:
        str | None: The label (dates in ISO form), or ``None``.

    Raises:
        ValueError: If the value is not a period label.
    """
    if value is None:
        return None
    if isinstance(value, dt.date):
        day = value.date() if isinstance(value, dt.datetime) else value
        return day.isoformat()
    label = str(value).strip().upper()
    if _period_start(label) is None:
        msg = (
            f"{name}={value!r} is not a period; use 2024, 2024-S1, 2024-Q2, "
            "2024-06, 2024-W23 or 2024-06-03."
        )
        raise ValueError(msg)
    return label


def _timestamp(value: str | dt.date) -> str:
    """
    Format an ``updated_after`` argument as an ISO 8601 timestamp with offset.

    Args:
        value (str | dt.date): A timestamp, a date or text pandas parses; a
            naive value is taken as UTC.

    Returns:
        str: Such as ``2026-11-02T00:00:00+00:00``.

    Raises:
        ValueError: If the value cannot be parsed.
    """
    try:
        stamp = pd.Timestamp(value)
    except (TypeError, ValueError) as exc:
        msg = f"updated_after={value!r} is not a timestamp."
        raise ValueError(msg) from exc
    if pd.isna(stamp):
        msg = f"updated_after={value!r} is not a timestamp."
        raise ValueError(msg)
    if stamp.tzinfo is None:
        stamp = stamp.tz_localize("UTC")
    return stamp.isoformat()


# --------------------------------------------------------------------------- #
# Keys
# --------------------------------------------------------------------------- #
def _flow_ref(flow: str) -> str:
    """
    Normalise and check a dataflow reference.

    Args:
        flow (str): ``EXR`` or ``ECB,EXR,1.0`` (any case).

    Returns:
        str: The reference in upper case.

    Raises:
        ValueError: If it is not a dataflow reference.
    """
    ref = str(flow).strip().upper()
    if not _FLOW.match(ref):
        msg = f"{flow!r} is not a dataflow id (such as EXR or HICP)."
        raise ValueError(msg)
    return ref


def _flow_id(flow: str) -> str:
    """
    Return the bare dataflow id of a reference.

    Args:
        flow (str): ``EXR`` or ``ECB,EXR,1.0``.

    Returns:
        str: ``EXR``.
    """
    parts = _flow_ref(flow).split(",")
    return parts[1] if len(parts) > 1 else parts[0]


def _codes_text(value: str | Sequence[str] | None) -> str:
    """
    Render one dimension's value in a key: a code, ``+`` alternatives or a wildcard.

    Args:
        value (str | Sequence[str] | None): A code (``"USD"`` or
            ``"USD+JPY"``), several codes, or ``None`` for any. Any other
            scalar (such as the int ``5``) is one code.

    Returns:
        str: The key part (empty for a wildcard).
    """
    if value is None:
        return ""
    if isinstance(value, str) or not isinstance(value, Iterable):
        return str(value).strip().upper()
    return "+".join(str(v).strip().upper() for v in value if str(v).strip())


def build_key(dimensions: Sequence[str], values: Mapping[str, Any]) -> str:
    """
    Build a series key from dimension values, in the data structure's order.

    Dimension ids match ignoring case (``currency`` or ``CURRENCY``). A
    dimension left out, or given ``None`` or an empty list, is a wildcard.

    Args:
        dimensions (Sequence[str]): The dimension ids in key order (see
            :meth:`EcbClient.dimensions`).
        values (Mapping[str, Any]): Dimension id to a code, a ``+``-joined
            string of codes, a list of codes or ``None``.

    Returns:
        str: The key, such as ``D.USD+JPY.EUR.SP00.A`` or ``M..EUR.SP00.A``.

    Raises:
        ValueError: If a name is not one of the dimensions.
    """
    order = [d.upper() for d in dimensions]
    given = {str(k).strip().upper(): v for k, v in values.items()}
    if unknown := sorted(set(given) - set(order)):
        msg = (
            f"Unknown dimension(s) {', '.join(unknown)}; the key's dimensions "
            f"are {', '.join(order)}."
        )
        raise ValueError(msg)
    return ".".join(_codes_text(given.get(d)) for d in order)


def _key_text(key: str) -> str:
    """
    Normalise and check a key string.

    The ECB's codes are upper case and the service matches them exactly
    (a lower-case key finds nothing), so the key is upper-cased.

    Args:
        key (str): Such as ``d.usd.eur.sp00.a``.

    Returns:
        str: The key in upper case, without blanks.

    Raises:
        ValueError: If it holds characters a key cannot have.
    """
    text = re.sub(r"\s+", "", str(key)).upper()
    if not _KEY_TEXT.match(text):
        msg = f"{key!r} is not a series key (codes joined by dots, such as D.USD.EUR.SP00.A)."
        raise ValueError(msg)
    return text


# --------------------------------------------------------------------------- #
# Structure messages
# --------------------------------------------------------------------------- #
class _Component(NamedTuple):
    """A dimension or attribute of a data structure."""

    id: str
    position: int | None
    codelist: str | None


class _Structure(NamedTuple):
    """The parts of a dataflow's structure message this package uses."""

    flow: str
    name: str
    dsd: str
    dimensions: tuple[_Component, ...]
    attributes: tuple[_Component, ...]
    concepts: dict[str, str]
    codelists: dict[str, dict[str, str]]


def _xml(text: str) -> ET.Element:
    """
    Parse a structure message.

    The message comes from the ECB over HTTPS. The standard-library parser
    (expat >= 2.4.1, bundled with every supported Python) never resolves
    external entities and caps entity expansion, which covers the attacks
    ``defusedxml`` guards against.

    Args:
        text (str): The XML document.

    Returns:
        ET.Element: The root element.

    Raises:
        RuntimeError: If the text is not XML.
    """
    try:
        return ET.fromstring(text)  # ruff: ignore[suspicious-xml-element-tree-usage] - see docstring
    except ET.ParseError as exc:
        msg = f"Unexpected answer from the ECB (not XML): {text[:200]!r}"
        raise RuntimeError(msg) from exc


def _name(element: ET.Element) -> str:
    """
    Return an element's English name (or its first name, or its id).

    Args:
        element (ET.Element): A dataflow, concept, codelist or code.

    Returns:
        str: The name.
    """
    names = element.findall("com:Name", _NS)
    for name in names:
        if name.get(_XML_LANG) == "en" and name.text:
            return name.text.strip()
    if names and names[0].text:
        return names[0].text.strip()
    return element.get("id", "")


def _parse_dataflows(text: str) -> pd.DataFrame:
    """
    Read the dataflow list.

    Args:
        text (str): A ``dataflow/ECB`` structure message.

    Returns:
        pd.DataFrame: Columns ``[flow, name, structure, version]``, sorted by
        ``flow``.
    """
    rows = [
        {
            "flow": flow.get("id", ""),
            "name": _name(flow),
            "structure": ref.get("id", "") if (ref := flow.find("str:Structure/Ref", _NS)) is not None else "",
            "version": flow.get("version", ""),
        }
        for flow in _xml(text).iter(f"{{{_NS['str']}}}Dataflow")
    ]  # fmt: skip
    frame = pd.DataFrame(rows, columns=["flow", "name", "structure", "version"])
    return frame.sort_values("flow").reset_index(drop=True)


def _component(element: ET.Element) -> _Component:
    """
    Read a dimension or attribute definition.

    Args:
        element (ET.Element): A ``str:Dimension`` or ``str:Attribute``.

    Returns:
        _Component: Its id, key position and code list.
    """
    ref = element.find("str:LocalRepresentation/str:Enumeration/Ref", _NS)
    position = element.get("position")
    return _Component(
        element.get("id", ""),
        int(position) if position else None,
        ref.get("id") if ref is not None else None,
    )


def _parse_structure(text: str, flow: str) -> _Structure:
    """
    Read a dataflow's structure message (with its children or descendants).

    Only the dimensions of the dimension list count: ``str:Dimension`` also
    appears inside attribute relationships.

    Args:
        text (str): The structure message.
        flow (str): The dataflow id, for messages.

    Returns:
        _Structure: Dimensions in key order, attributes, and (with
        descendants) concept names and code lists.

    Raises:
        RuntimeError: If the message has no data structure.
    """
    root = _xml(text)
    dsd = root.find(".//str:DataStructures/str:DataStructure", _NS)
    if dsd is None:
        msg = f"The ECB sent no data structure for {flow}."
        raise RuntimeError(msg)
    dims = dsd.findall(".//str:DimensionList/str:Dimension", _NS)
    attrs = dsd.findall(".//str:AttributeList/str:Attribute", _NS)
    dataflow = root.find(".//str:Dataflows/str:Dataflow", _NS)
    concepts = {
        c.get("id", ""): _name(c) for c in root.iter(f"{{{_NS['str']}}}Concept")
    }
    codelists = {
        cl.get("id", ""): {c.get("id", ""): _name(c) for c in cl.findall("str:Code", _NS)}
        for cl in root.iter(f"{{{_NS['str']}}}Codelist")
    }  # fmt: skip
    return _Structure(
        flow=flow,
        name=_name(dataflow) if dataflow is not None else flow,
        dsd=dsd.get("id", ""),
        dimensions=tuple(sorted(map(_component, dims), key=lambda d: d.position or 0)),
        attributes=tuple(map(_component, attrs)),
        concepts=concepts,
        codelists=codelists,
    )


# --------------------------------------------------------------------------- #
# Frames
# --------------------------------------------------------------------------- #
def _read_csv(text: str) -> pd.DataFrame:
    """
    Read a ``csvdata`` answer as text, with lower-case column names.

    Only empty cells count as missing: ``NA`` is a code (Namibia).

    Args:
        text (str): The CSV body; empty for a query without observations.

    Returns:
        pd.DataFrame: Every column as text (missing cells as NaN).
    """
    if not text.strip():
        return pd.DataFrame()
    frame = pd.read_csv(
        io.StringIO(text), dtype=str, keep_default_na=False, na_values=[""]
    )
    frame.columns = [str(c).lower() for c in frame.columns]
    return frame


def _dimension_columns(frame: pd.DataFrame) -> list[str]:
    """
    Return a long frame's dimension columns.

    In every ``csvdata`` answer the dimensions follow ``KEY``, one per dot-
    separated part after the dataflow id (``EXR.D.USD.EUR.SP00.A``).

    Args:
        frame (pd.DataFrame): A long frame (or a raw answer) with ``key``.

    Returns:
        list[str]: The dimension columns in key order (empty for no rows).
    """
    if frame.empty or _KEY not in frame.columns:
        return []
    parts = str(frame[_KEY].iloc[0]).count(".")
    start = list(frame.columns).index(_KEY) + 1
    return list(frame.columns[start : start + parts])


def _typed(text: str) -> pd.DataFrame:
    """
    Build the typed long frame from a ``csvdata`` answer.

    One row per series and observation: ``key``, the dimensions, the raw
    ``time_period`` label, ``date`` (the period start), ``obs_value`` (float)
    and every attribute as text, under the ECB's names in lower case. Rows are
    sorted by key, then date.

    Args:
        text (str): The CSV body.

    Returns:
        pd.DataFrame: The rows (empty, without columns, for no observations).
    """
    frame = _read_csv(text)
    if frame.empty or _PERIOD not in frame.columns:
        return frame
    labels = frame[_PERIOD].astype(str)
    starts = {label: _period_start(label) for label in labels.unique()}
    dates = pd.to_datetime(labels.map(starts)).astype("datetime64[ns]")
    frame.insert(list(frame.columns).index(_PERIOD) + 1, _DATE, dates)
    if _VALUE in frame.columns:
        frame[_VALUE] = pd.to_numeric(frame[_VALUE], errors="coerce").astype("float64")
    return frame.sort_values([_KEY, _DATE], kind="stable").reset_index(drop=True)


def _cell(value: object) -> str:
    """
    Return a cell as trimmed text, with missing values as ``""``.

    Args:
        value (object): A cell (text, NaN, ``pd.NA`` or ``None``).

    Returns:
        str: The text.
    """
    if (
        value is None
        or value is pd.NA
        or (isinstance(value, float) and math.isnan(value))
    ):
        return ""
    return str(value).strip()


def _unit_label(unit: object, mult: object) -> object:
    """
    Combine ``UNIT`` and ``UNIT_MULT`` into the tidy ``unit``.

    Args:
        unit (object): The ``UNIT`` code (``EUR``, ``PCPA``) or NaN.
        mult (object): The ``UNIT_MULT`` power of ten (``6``) or NaN.

    Returns:
        object: ``EUR`` for a multiplier of 0 or none, ``EUR millions`` for
        6, ``EUR x 10^5`` for a power without a word; NA without a unit.
    """
    code, power = _cell(unit), _cell(mult)
    if not code:
        return pd.NA
    if power in {"", "0"}:
        return code
    word = _MULTIPLIERS.get(power, f"x 10^{power}")
    return f"{code} {word}"


def _deleted(frame: pd.DataFrame) -> pd.DataFrame:
    """
    Return the observations an ``updatedAfter`` answer marks as deleted.

    Args:
        frame (pd.DataFrame): A long frame.

    Returns:
        pd.DataFrame: The ``action == "Delete"`` rows, without ``action``.
    """
    if _ACTION not in frame.columns:
        return frame.iloc[0:0]
    gone = frame[frame[_ACTION].eq(_DELETE).to_numpy()]
    return gone.drop(columns=_ACTION)


def _live(frame: pd.DataFrame) -> pd.DataFrame:
    """
    Drop the observations an ``updatedAfter`` answer marks as deleted.

    Args:
        frame (pd.DataFrame): A long frame.

    Returns:
        pd.DataFrame: The frame without ``action == "Delete"`` rows.
    """
    if _ACTION not in frame.columns:
        return frame
    return frame[frame[_ACTION].ne(_DELETE).to_numpy()]


def _to_tidy(frame: pd.DataFrame) -> pd.DataFrame:
    """
    Reshape a long frame to the tidy shape.

    Columns ``date``, the key's dimensions (lower case), ``value`` and
    ``unit`` (``UNIT`` with ``UNIT_MULT`` folded in, see :func:`_unit_label`).
    Deleted observations are left out. Rows are sorted by the dimensions,
    then date.

    Args:
        frame (pd.DataFrame): The typed long frame.

    Returns:
        pd.DataFrame: The tidy frame.
    """
    dims = _dimension_columns(frame)
    frame = _live(frame)
    if frame.empty:
        return empty_tidy(dims)
    mult = (
        frame["unit_mult"]
        if "unit_mult" in frame.columns
        else pd.Series(pd.NA, index=frame.index)
    )
    units = (
        list(starmap(_unit_label, zip(frame["unit"], mult, strict=True)))
        if "unit" in frame.columns
        else [pd.NA] * len(frame)
    )
    long = pd.DataFrame(
        {
            _DATE: frame[_DATE].to_numpy(),
            **{d: frame[d].to_numpy() for d in dims},
            "value": frame[_VALUE].to_numpy(),
            "unit": units,
        }
    )
    return tidy_frame(long, dims)


def _to_wide(frame: pd.DataFrame) -> pd.DataFrame:
    """
    Pivot a long frame to one column per series key.

    Args:
        frame (pd.DataFrame): The typed long frame.

    Returns:
        pd.DataFrame: ``date`` and one float column per key, sorted by date.
        Deleted observations are left out.
    """
    frame = _live(frame)
    if frame.empty:
        return pd.DataFrame({_DATE: pd.Series(dtype="datetime64[ns]")})
    wide = frame.pivot_table(
        index=_DATE, columns=_KEY, values=_VALUE, aggfunc="last", dropna=False
    )
    wide.columns.name = None
    return wide.reset_index()


def _main_columns(frame: pd.DataFrame) -> list[str]:
    """
    Pick the columns the CLI prints for a long frame.

    Args:
        frame (pd.DataFrame): A long frame.

    Returns:
        list[str]: Key, period, value, status, unit and title, when present.
    """
    return [c for c in _MAIN_COLUMNS if c in frame.columns]


# --------------------------------------------------------------------------- #
# Client
# --------------------------------------------------------------------------- #
class EcbClient:
    """
    Client for the ECB Data Portal.

    One instance lists dataflows, describes their dimensions and codes, builds
    series keys and pulls series into typed DataFrames. Network access,
    retries and on-disk response caching are handled internally. No API key is
    needed.

    Args:
        cache_dir (str | Path | None): Directory for cached answers. Defaults
            to :data:`DEFAULT_CACHE_DIR`, i.e. ``~/.cache/pyecb`` (resolved
            when the client is built). ``None`` (or ``""``) disables on-disk
            caching.
        cache_ttl_hours (float): How long a cached answer stays fresh. The ECB
            publishes most series once a working day (the euro reference rates
            around 16:00 CET); 6 hours keeps a morning answer from hiding the
            afternoon's release for long.
        timeout (float): Per-request timeout in seconds.
        requests_per_second (float | None): Rate of network requests (cache
            hits never wait). ``None`` or ``0`` means :data:`RATE_LIMIT`, one
            per second; a slower rate is allowed, a faster one raises
            :class:`RateLimitError`. It cannot be turned off. Every client in
            the process shares one budget.
        max_retries (int): Retries after a 429/5xx answer or a dropped
            connection, with exponential back-off.
        session (requests.Session | None): Optional pre-configured session.
    """

    def __init__(
        self,
        cache_dir: CacheDir = DEFAULT_CACHE_DIR,
        cache_ttl_hours: float = 6.0,
        timeout: float = 60.0,
        requests_per_second: float | None = None,
        max_retries: int = 4,
        session: requests.Session | None = None,
    ) -> None:
        """
        Initialise the client; performs no network access.

        Args:
            cache_dir (str | Path | None): Where to cache answers; omit it (or
                pass :data:`DEFAULT_CACHE_DIR`) for the default, ``None`` to
                disable disk caching.
            cache_ttl_hours (float): Freshness window for cached answers.
            timeout (float): Per-request timeout in seconds.
            requests_per_second (float | None): Rate of network requests;
                ``None`` or ``0`` for :data:`RATE_LIMIT`. A faster rate raises
                :class:`RateLimitError` (from the throttle).
            max_retries (int): Retries for 429/5xx answers and transport errors.
            session (requests.Session | None): Optional pre-built HTTP session.
        """
        self.cache_dir = resolve_cache_dir(cache_dir, _PACKAGE)
        self._cache = DiskCache(self.cache_dir, cache_ttl_hours * 3600.0, logger=_log)
        self.timeout = timeout
        self._policy = RetryPolicy(max_retries=max_retries)
        if session is None:
            session = requests.Session()
            session.headers["User-Agent"] = _USER_AGENT
        self.session = session
        self._throttle = Throttle(
            requests_per_second, _log, limit=RATE_LIMIT, key=_THROTTLE_KEY
        )
        # Per-process memos of the dataflow list and structure messages.
        self._flows: pd.DataFrame | None = None
        self._structures: dict[tuple[str, bool], _Structure] = {}

    def __repr__(self) -> str:
        """
        Describe the client.

        Returns:
            str: ``EcbClient(cache_dir=...)``.
        """
        return f"EcbClient(cache_dir={self.cache_dir!r})"

    # ------------------------------------------------------------------ #
    # HTTP + cache
    # ------------------------------------------------------------------ #
    def _request(
        self,
        path: str,
        params: Sequence[tuple[str, str]] = (),
        *,
        missing_ok: bool = False,
    ) -> str:
        """
        Perform one GET below :data:`BASE_URL` and return the body as text.

        Serves a fresh cached answer when one exists; otherwise calls the
        service (retrying 429/5xx answers and dropped connections), turns an
        HTTP error into a short message and caches the answer.

        Args:
            path (str): Path below the base URL, e.g. ``"data/EXR/D.USD.EUR.SP00.A"``.
            params (Sequence[tuple[str, str]]): Query parameters.
            missing_ok (bool): Answer ``""`` (and cache nothing) when the
                service says no series matched (a 404 "No Series was
                returned"), instead of raising.

        Returns:
            str: The body.

        Raises:
            RuntimeError: If the service answers with an HTTP error.
        """
        url = f"{BASE_URL}/{path}"
        hit, payload = self._cache.get(url, params)
        if hit:
            return str(payload)
        _log.debug("GET %s %s", path, loggable(params, ()))
        resp = get_with_retries(
            self.session,
            url,
            policy=self._policy,
            throttle=self._throttle,
            logger=_log,
            label=path,
            params=list(params),
            timeout=self.timeout,
        )
        if resp.status_code >= 400:  # ruff: ignore[magic-value-comparison] - HTTP error statuses
            detail = _error_text(resp)
            if missing_ok and resp.status_code == 404 and detail.startswith(_NO_SERIES):  # ruff: ignore[magic-value-comparison] - HTTP 404
                _log.debug("No series for %s", path)
                return ""
            msg = f"ECB API error (HTTP {resp.status_code}) for {path}: {detail}"
            raise RuntimeError(msg)
        # The answers are UTF-8 without a charset in Content-Type, where
        # requests would assume ISO-8859-1.
        text = resp.content.decode("utf-8", errors="replace")
        self._cache.put(url, params, text)
        return text

    # ------------------------------------------------------------------ #
    # Browsing
    # ------------------------------------------------------------------ #
    def dataflows(self, search: str | None = None) -> pd.DataFrame:
        """
        List the ECB's dataflows.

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
        Fetch (once per process) a dataflow's structure.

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
        Describe a dataflow's key: its dimensions in order.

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
        List the codes of a dimension (or a coded attribute such as ``UNIT``).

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
        Build a series key for a dataflow from dimension values.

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
        Turn a key argument into a key string.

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
        Run one data query and return the typed long frame.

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
        """
        ref = _flow_ref(flow)
        lo, hi = _bound(start, "start"), _bound(end, "end")
        # The end covers its whole period: 2024-07 to 2024 is a valid range.
        if lo and hi and parse_period(lo) >= _period_after(hi):
            msg = f"start={start!r} is after end={end!r}."
            raise ValueError(msg)
        text_key = self._key(ref, key)
        if lo and parse_period(lo) > pd.Timestamp.now().normalize():
            # The service answers a start in the future with HTTP 400.
            _log.info(
                "%s/%s: start %s is in the future; nothing to fetch", ref, text_key, lo
            )
            return pd.DataFrame()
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
        text = self._request(f"data/{ref}/{text_key}", params, missing_ok=True)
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
        Fetch series of a dataflow into a DataFrame.

        The default (long) frame has one row per series and observation, as
        the ECB publishes it: ``key`` (``EXR.D.USD.EUR.SP00.A``), one column
        per dimension, the raw ``time_period`` label, ``date`` (the first day
        of the period: ``2024-Q3`` is 2024-07-01, ``2024-W27`` its Monday),
        ``obs_value`` (float) and the attributes as text (``obs_status``,
        ``unit``, ``unit_mult``, ``decimals``, ``title``, ...), all under the
        ECB's names in lower case. Rows are sorted by key, then date.

        ``wide=True`` pivots to ``date`` plus one column per series key;
        ``tidy=True`` returns the long shape shared with the other wrappers:
        ``date``, the key's dimensions, ``value`` and ``unit`` (``UNIT`` with
        ``UNIT_MULT`` folded in: ``EUR millions``).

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
        Describe the series a key matches, without their observations.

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
        Run :meth:`series` for a pandas result, ignoring ``as_polars``.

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
        Fetch with :meth:`series` and write the result.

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
        Fetch with :meth:`series` and write a CSV.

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
        Fetch with :meth:`series` and write an Excel workbook (sheet ``data``).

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
        Fetch with :meth:`series` and write a Parquet file.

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
        Fetch with :meth:`series` and write JSON records (ISO dates).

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
        Fetch only the observations missing from an already-extracted set.

        The file-free building block behind :meth:`update_csv`: it fetches with
        :meth:`series` and returns the rows whose key (series key and date; in
        the tidy shape the dimensions and date) is not in ``existing``, plus,
        with ``include_revisions``, rows whose values have since changed. Pass
        ``start`` or ``updated_after`` to limit the fetch.

        Args:
            existing (pd.DataFrame | str | Path): The prior extract (long or
                tidy), or a path to its CSV (a missing file counts as empty).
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
        Incrementally update a CSV with new and revised observations.

        On the first run the full extract is written. Later runs re-fetch a
        look-back window: from ``lookback_days`` (730 by default) before the
        earliest of the series' last stored dates, so every series is
        re-read over the stretch where the ECB still revises monthly and
        quarterly data. The rows are upserted on the key (series key and
        date; in the tidy shape the dimensions and date): new rows are
        appended, changed values overwrite stale ones, and stored history
        is kept. An unchanged file is left untouched. An explicit ``start``
        replaces the look-back. Use the same key and filters on every run.

        With ``updated_after`` the run asks the ECB instead for what changed
        after that time (``updatedAfter``), and also removes the observations
        the ECB reports as deleted; a plain re-fetch cannot see deletions.

        Args:
            path (str | Path): CSV to create or update in place.
            flow (str): The dataflow id.
            key (KeySpec): The key.
            updated_after (str | dt.date | None): Fetch only the changes after
                this time, deletions included, instead of the look-back window.
            lookback_days (int): Days re-fetched before the earliest of the
                series' last stored dates.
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
        stored = path.exists() and path.stat().st_size > 0
        if stored and updated_after is None and options.get("start") is None:
            options["start"] = _lookback_start(path, lookback_days, tidy=tidy)
        long = self.series(flow, key, updated_after=updated_after, **options)
        live = _live(long).drop(columns=_ACTION, errors="ignore")
        deleted = _deleted(long)
        fresh = _to_tidy(live) if tidy else live
        gone = _to_tidy(deleted) if tidy else deleted
        if not stored:
            if fresh.empty:
                _log.info("Nothing to write to %s", path)
                return fresh
            write_frame(fresh, path, "csv")
            _log.info("Created %s with %d rows", path, len(fresh))
            return fresh
        return _apply_update(path, fresh, gone, tidy=tidy)


def _lookback_start(path: Path, days: int, *, tidy: bool) -> dt.date | None:
    """
    Return where a look-back re-fetch of a stored extract starts.

    Each series' last stored date is found (by ``key`` in the long shape, by
    the dimensions in the tidy one); the earliest of them, less ``days``, is
    the start, so a series that lags the others is re-read too.

    Args:
        path (Path): The stored CSV (it exists and is not empty).
        days (int): The look-back in days.
        tidy (bool): Whether the extract is in the tidy shape.

    Returns:
        dt.date | None: The start, or ``None`` when no dates are stored.

    Raises:
        TypeError: If ``days`` is not a whole number.
        ValueError: If ``days`` is negative.
    """
    if isinstance(days, bool) or not isinstance(days, numbers.Integral):
        msg = f"lookback_days must be a whole number of days, got {days!r}."
        raise TypeError(msg)
    if days < 0:
        msg = f"lookback_days must be zero or more, got {days!r}."
        raise ValueError(msg)
    stored = _checked(pd.read_csv(path, dtype=str), path, tidy=tidy)
    series = (
        [c for c in stored.columns if c not in {_DATE, *_TIDY_VALUES}]
        if tidy
        else [_KEY]
    )
    dates = pd.to_datetime(stored[_DATE], format="ISO8601")
    last = dates.groupby([stored[c].fillna("") for c in series]).max().dropna()
    if last.empty:
        return None
    return (last.min() - pd.Timedelta(days=days)).date()


def _apply_update(
    path: Path, fresh: pd.DataFrame, gone: pd.DataFrame, *, tidy: bool
) -> pd.DataFrame:
    """
    Merge fetched changes into a stored CSV extract.

    Args:
        path (Path): The stored CSV (it exists and is not empty).
        fresh (pd.DataFrame): New or revised observations.
        gone (pd.DataFrame): Observations the ECB has deleted.
        tidy (bool): Whether the extract is in the tidy shape.

    Returns:
        pd.DataFrame: The rows added or revised.
    """
    basis = gone if fresh.empty else fresh
    if basis.empty:
        _log.info("%s is already up to date", path)
        return fresh
    keys, values = _key_value(basis, tidy=tidy)
    prior = _checked(read_existing(path, basis, _numeric(values)), path, tidy=tidy)
    prior, removed = _drop_keys(prior, gone, keys)
    delta = fresh if fresh.empty else select_new(fresh, prior, keys, values)
    if delta.empty and not removed:
        _log.info("%s is already up to date", path)
        return delta
    combined = upsert(prior, fresh, keys)
    write_frame(combined, path, "csv")
    _log.info(
        "Upserted %d new/revised rows into %s, removed %d (%d rows total)",
        len(delta), path, removed, len(combined),
    )  # fmt: skip
    return delta


def _count(value: int | None, name: str) -> str | None:
    """
    Check an observation count.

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
    Refuse the wide shape for incremental updates.

    Args:
        kwargs (Mapping[str, Any]): The :meth:`EcbClient.series` arguments.

    Raises:
        ValueError: If ``wide`` is set.
    """
    if kwargs.get("wide"):
        msg = "Incremental updates keep the long or tidy shape, not wide=True."
        raise ValueError(msg)


def _key_value(fresh: pd.DataFrame, *, tidy: bool) -> tuple[list[str], list[str]]:
    """
    Return the key and compared columns of an extract.

    Args:
        fresh (pd.DataFrame): A freshly fetched frame.
        tidy (bool): Whether it is in the tidy shape.

    Returns:
        tuple[list[str], list[str]]: Key columns and value columns.
    """
    if tidy:
        dims = [c for c in fresh.columns if c not in {_DATE, *_TIDY_VALUES}]
        return [*dims, _DATE], list(_TIDY_VALUES)
    fixed = {_KEY, _PERIOD, _DATE, _ACTION, *_dimension_columns(fresh)}
    return [_KEY, _DATE], [c for c in fresh.columns if c not in fixed]


def _numeric(values: Sequence[str]) -> list[str]:
    """
    Return the value columns to parse as numbers when reading a stored CSV.

    Args:
        values (Sequence[str]): The compared value columns.

    Returns:
        list[str]: ``obs_value`` or ``value``; attributes stay text.
    """
    return [c for c in values if c in {_VALUE, "value"}]


def _checked(prior: pd.DataFrame, path: str | Path, *, tidy: bool) -> pd.DataFrame:
    """
    Check that a stored extract has the shape being updated.

    Args:
        prior (pd.DataFrame): The stored rows.
        path (str | Path): Their file (or a description of them).
        tidy (bool): Whether the update is in the tidy shape.

    Returns:
        pd.DataFrame: ``prior`` unchanged.

    Raises:
        ValueError: If the file is in the other shape.
    """
    column = "value" if tidy else _VALUE
    if column not in prior.columns:
        shape = "tidy" if tidy else "long"
        msg = f"{path} has no {column!r} column; is it a {shape} extract?"
        raise ValueError(msg)
    return prior


def _drop_keys(
    prior: pd.DataFrame, gone: pd.DataFrame, keys: list[str]
) -> tuple[pd.DataFrame, int]:
    """
    Remove stored rows whose key is among deleted observations.

    Args:
        prior (pd.DataFrame): The stored rows.
        gone (pd.DataFrame): The deleted observations, in the same shape.
        keys (list[str]): The key columns.

    Returns:
        tuple[pd.DataFrame, int]: The remaining rows and how many were removed.
    """
    if gone.empty:
        return prior, 0
    stored = key_strings(prior, keys).apply(tuple, axis=1)
    dropped = set(key_strings(gone, keys).apply(tuple, axis=1))
    mask = stored.isin(dropped).to_numpy()
    return prior[~mask].reset_index(drop=True), int(mask.sum())


def _error_text(resp: requests.Response) -> str:
    """
    Extract a short error message from an ECB error answer.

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
                "key, the codes and the period formats (a start in the future "
                "is rejected too)"
            )
        return resp.text.strip()[:200] or resp.reason or "no details"
    if isinstance(body, dict):
        text = body.get("detail") or body.get("title")
        if text:
            return str(text).split(": <?xml", 1)[0][:300]
    return str(body)[:200]


# --------------------------------------------------------------------------- #
# Command line
# --------------------------------------------------------------------------- #
# Bare boolean flags pinned to True by main(), so ``--tidy`` works anywhere.
_BOOL_FLAGS = ("tidy", "wide", "no_attributes")

# CLI arguments kept as typed: python-fire would read ``2024-06`` as a
# subtraction, ``000000`` as 0 and ``USD,JPY`` as a tuple.
_RAW_TEXT_ARGS = (
    "flow",
    "key",
    "dims",
    "dimension",
    "search",
    "start",
    "end",
    "updated_after",
    "path",
    "out",
)


def _dims(value: str | None) -> dict[str, str] | None:
    """
    Parse the CLI's ``--dims`` argument.

    Args:
        value (str | None): ``FREQ=D;CURRENCY=USD+JPY`` (``,`` also separates
            pairs).

    Returns:
        dict[str, str] | None: Dimension id to its key part, or ``None``.

    Raises:
        ValueError: If a pair has no ``=``.
    """
    if value is None:
        return None
    pairs: dict[str, str] = {}
    for part in re.split(r"[;,]", str(value)):
        if not part.strip():
            continue
        name, sep, codes = part.partition("=")
        if not sep:
            msg = f"--dims takes DIMENSION=CODE pairs separated by ';', got {part!r}."
            raise ValueError(msg)
        pairs[name.strip()] = codes.strip()
    return pairs


class _Cli:
    """
    Command-line facade over :class:`EcbClient`, exposed through python-fire.

    Each method becomes a subcommand. Tables are returned as text; with
    ``--out`` the result is written instead (the suffix picks CSV, Excel,
    Parquet or JSON) and a bare filename goes into ``outputs/``. A series is
    chosen by a key string or by ``--dims "FREQ=D;CURRENCY=USD+JPY"``.

    The constructor's parameters become global flags, accepted with any
    command: ``--log-level`` and ``--log-file``.
    """

    def __init__(self, log_level: str = "WARNING", log_file: str | None = None) -> None:
        """
        Set up CLI logging and a default :class:`EcbClient`.

        Tests replace ``EcbClient`` with a client fed by a fake service.

        Args:
            log_level (str): Console log threshold: ``DEBUG``, ``INFO``,
                ``WARNING`` (default, quiet) or ``ERROR``. Log lines go to
                stderr, so command output on stdout stays clean.
            log_file (str | None): Append a full DEBUG log with timestamps to
                this file. A bare filename is written into ``outputs/``.
        """
        configure_logging(
            _log,
            log_level,
            resolve_out(log_file) if log_file else None,
            flag=_CLI_HANDLER_FLAG,
        )
        self._ecb = EcbClient()

    @staticmethod
    def _show(frame: pd.DataFrame, out: str | None, *, long: bool = False) -> str:
        """
        Render a frame as text, or write it to ``out``.

        Args:
            frame (pd.DataFrame): The result.
            out (str | None): Destination; the suffix picks the format.
            long (bool): A long frame: print only its main columns.

        Returns:
            str: The table, or a status line naming the file written.
        """
        if out:
            written = write_frame(frame, resolve_out(out))
            _log.info("Wrote %d rows to %s", len(frame), written)
            return f"Wrote {len(frame):,} rows -> {written}"
        if frame.empty:
            return "No observations."
        if long:
            frame = frame[_main_columns(frame)]
        return frame.to_string(index=False)

    def dataflows(self, search: str | None = None, out: str | None = None) -> str:
        """
        List the ECB's dataflows.

        Args:
            search (str | None): Text to look for in the id or name.
            out (str | None): Write here instead of printing.

        Returns:
            str: The listing, or a status line when ``out`` is used.
        """
        return self._show(self._ecb.dataflows(search), out)

    def dimensions(self, flow: str) -> str:
        """
        Describe a dataflow's key dimensions.

        Args:
            flow (str): The dataflow id.

        Returns:
            str: The table rendered as text.
        """
        return self._ecb.dimensions(flow).to_string(index=False)

    def codes(
        self,
        flow: str,
        dimension: str,
        search: str | None = None,
        out: str | None = None,
    ) -> str:
        """
        List the codes of a dimension or coded attribute.

        Args:
            flow (str): The dataflow id.
            dimension (str): The dimension or attribute id.
            search (str | None): Text to look for in the code or name.
            out (str | None): Write here instead of printing.

        Returns:
            str: The listing, or a status line when ``out`` is used.
        """
        return self._show(self._ecb.codes(flow, dimension, search), out)

    def build_key(self, flow: str, dims: str | None = None) -> str:
        """
        Build a series key from dimension values.

        Args:
            flow (str): The dataflow id.
            dims (str | None): ``DIMENSION=CODE`` pairs separated by ``;``.

        Returns:
            str: The key.
        """
        return self._ecb.build_key(flow, _dims(dims))

    def series(
        self,
        flow: str,
        key: str | None = None,
        start: str | None = None,
        end: str | None = None,
        dims: str | None = None,
        updated_after: str | None = None,
        first_n: int | None = None,
        last_n: int | None = None,
        out: str | None = None,
        *,
        tidy: bool = False,
        wide: bool = False,
        no_attributes: bool = False,
    ) -> str:
        """
        Fetch series and print them or write them to ``out``.

        Args:
            flow (str): The dataflow id.
            key (str | None): The key string; or use ``--dims``.
            start (str | None): Inclusive first period.
            end (str | None): Inclusive last period.
            dims (str | None): ``DIMENSION=CODE`` pairs separated by ``;``.
            updated_after (str | None): Only changes after this timestamp.
            first_n (int | None): Observations per series from the first.
            last_n (int | None): Observations per series from the latest.
            out (str | None): Write here instead of printing.
            tidy (bool): Return the tidy long shape.
            wide (bool): Return one column per series.
            no_attributes (bool): Leave the attributes out.

        Returns:
            str: The rendered table (main columns of the long shape), or a
            status line when ``out`` is used.
        """
        frame = self._ecb.series(
            flow, _dims(dims) if dims else key, as_text(start), as_text(end),
            updated_after=as_text(updated_after), first_n=first_n, last_n=last_n,
            attributes=not no_attributes, wide=wide, tidy=tidy,
        )  # fmt: skip
        return self._show(frame, out, long=not (tidy or wide))

    def info(
        self,
        flow: str,
        key: str | None = None,
        dims: str | None = None,
        out: str | None = None,
    ) -> str:
        """
        Describe the series a key matches, without observations.

        Args:
            flow (str): The dataflow id.
            key (str | None): The key string; or use ``--dims``.
            dims (str | None): ``DIMENSION=CODE`` pairs separated by ``;``.
            out (str | None): Write here instead of printing.

        Returns:
            str: Key, title and unit per series, or a status line.
        """
        frame = self._ecb.series_info(flow, _dims(dims) if dims else key)
        if not out and not frame.empty:
            frame = frame[
                [c for c in (_KEY, "title", "unit", "unit_mult") if c in frame.columns]
            ]
        return self._show(frame, out)

    def update_csv(
        self,
        path: str,
        flow: str,
        key: str | None = None,
        start: str | None = None,
        end: str | None = None,
        dims: str | None = None,
        updated_after: str | None = None,
        lookback_days: int = _LOOKBACK_DAYS,
        *,
        tidy: bool = False,
    ) -> str:
        """
        Incrementally update a CSV and report the row count.

        Args:
            path (str): CSV to create or update; a bare name goes to ``outputs/``.
            flow (str): The dataflow id.
            key (str | None): The key string; or use ``--dims``.
            start (str | None): Inclusive first period.
            end (str | None): Inclusive last period.
            dims (str | None): ``DIMENSION=CODE`` pairs separated by ``;``.
            updated_after (str | None): Fetch only the changes after this
                timestamp (deletions included) instead of the look-back window.
            lookback_days (int): Days re-fetched before the earliest of the
                series' last stored dates.
            tidy (bool): Keep the CSV in the tidy long shape.

        Returns:
            str: A status line with the number of rows added or revised.
        """
        path = resolve_out(path)
        changed = self._ecb.update_csv(
            path, flow, _dims(dims) if dims else key, start=as_text(start),
            end=as_text(end), updated_after=as_text(updated_after),
            lookback_days=lookback_days, tidy=tidy,
        )  # fmt: skip
        return f"Wrote {len(changed):,} new/revised rows -> {path}"


# Fire stores parse functions on the methods themselves; registering them here
# means fire.Fire(_Cli, ...) behaves the same in tests as through main().
set_parse_fns(_Cli, dict.fromkeys(_RAW_TEXT_ARGS, str))


def main() -> None:
    """
    Run the Fire-generated command-line interface.

    An expected error (bad key, period or argument type, unknown dimension,
    missing output folder, HTTP failure) prints a concise ``Error: ...``
    message on stderr and exits with code 1 (a :class:`SystemExit`); the
    traceback goes to the log.
    """
    run(
        _Cli,
        name="ecb-api",
        logger=_log,
        expected=(
            ValueError,
            TypeError,
            RuntimeError,
            OSError,
            requests.RequestException,
        ),
        bool_flags=_BOOL_FLAGS,
    )


if __name__ == "__main__":
    main()
