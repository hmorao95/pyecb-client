"""This module turns ``csvdata`` answers into DataFrames: the long, wide and tidy shapes (no HTTP)."""

from __future__ import annotations  # For postponed evaluation of annotations

import io  # For reading CSV answers from text
import math  # For telling NaN cells apart

# Structure messages are XML only; see _xml for why the standard library is safe here.
from itertools import starmap  # For pairing each unit with its multiplier

import pandas as pd  # For building, typing and reshaping DataFrames

# Shared plumbing of the wrappers (logging, retries, frames, CLI).
from wrapkit.frames import (
    empty_tidy,  # For the empty tidy frame
    tidy_frame,  # For the shared tidy shape
)

from pyecb.periods import _period_start  # For the first day of each period

# The columns the long frame always has besides the dimensions and attributes.
_KEY = "key"
_PERIOD = "time_period"
_DATE = "date"
_VALUE = "obs_value"
_ACTION = "action"


# The SDMX action of an observation deleted since ``updatedAfter``.
_DELETE = "Delete"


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

# The codes of the dimension TRANSFORMATION whose values are growth rates or
# contributions to growth: every code that begins with F or G, and two more.
_GROWTH = r"(?:[FG].*|ACR|C4G)$"


# --------------------------------------------------------------------------- #
# Frames
# --------------------------------------------------------------------------- #
def _read_csv(text: str) -> pd.DataFrame:
    """
    This function reads a ``csvdata`` answer as text, with lower-case column names.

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
    This function returns a long frame's dimension columns.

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
    This function builds the typed long frame from a ``csvdata`` answer.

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
    This function returns a cell as trimmed text, with missing values as ``""``.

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
    This function combines a unit code and ``UNIT_MULT`` into the tidy ``unit``.

    Args:
        unit (object): The ``UNIT`` (or ``UNIT_MEASURE``) code (``EUR``,
            ``PCPA``) or NaN.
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


def _growth(frame: pd.DataFrame) -> pd.Series:
    """
    This function marks the growth rates and contributions to growth of a frame.

    Args:
        frame (pd.DataFrame): A long or tidy frame, fetched or stored.

    Returns:
        pd.Series: True where the dimension ``TRANSFORMATION`` says so; False
        throughout in a dataflow without it.
    """
    if "transformation" not in frame.columns:
        return pd.Series(data=False, index=frame.index)
    codes = frame["transformation"].astype("string").fillna("")
    return codes.str.match(_GROWTH).astype(bool)


def _units(frame: pd.DataFrame) -> list[object]:
    """
    This function returns the tidy ``unit`` of each row of a long frame.

    Most dataflows name the unit in the attribute ``UNIT``. The balance of
    payments (``BPS``), national accounts (``MNA``) and others have the
    dimension ``UNIT_MEASURE`` instead. As part of the key it also comes with
    answers without attributes, which leave out the multiplier; it is then not
    used, because ``EUR`` alone would hide that the values are in millions.
    Nor is it used for growth rates and contributions to growth: there it is
    the unit of the level they are computed from (``EUR`` for the growth of
    GDP), and the answer does not name theirs.

    Args:
        frame (pd.DataFrame): A long frame.

    Returns:
        list[object]: One label per row (see :func:`_unit_label`).
    """
    blank = pd.Series(pd.NA, index=frame.index, dtype="string")
    mult = frame.get("unit_mult", blank)
    codes = frame.get("unit", blank)
    if "unit_mult" in frame.columns and "unit_measure" in frame.columns:
        codes = codes.fillna(frame["unit_measure"].mask(_growth(frame)))
    return list(starmap(_unit_label, zip(codes, mult, strict=True)))


def _deleted(frame: pd.DataFrame) -> pd.DataFrame:
    """
    This function returns the observations an ``updatedAfter`` answer marks as deleted.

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
    This function drops the observations an ``updatedAfter`` answer marks as deleted.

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
    This function reshapes a long frame to the tidy shape.

    Columns ``date``, the key's dimensions (lower case), ``value`` and
    ``unit`` (``UNIT`` or ``UNIT_MEASURE`` with ``UNIT_MULT`` folded in, and
    missing for growth rates that have only the latter, see :func:`_units`).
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
    long = pd.DataFrame(
        {
            _DATE: frame[_DATE].to_numpy(),
            **{d: frame[d].to_numpy() for d in dims},
            "value": frame[_VALUE].to_numpy(),
            "unit": _units(frame),
        }
    )
    return tidy_frame(long, dims)


def _to_wide(frame: pd.DataFrame) -> pd.DataFrame:
    """
    This function pivots a long frame to one column per series key.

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
