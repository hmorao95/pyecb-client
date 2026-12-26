"""This module provides incremental CSV updates: the look-back window, shape checks, deletions and the update (no HTTP)."""

from __future__ import annotations  # For postponed evaluation of annotations

import numbers  # For accepting numpy integers where ints are

# Structure messages are XML only; see _xml for why the standard library is safe here.
from typing import TYPE_CHECKING  # For imports needed only by the type checker

import pandas as pd  # For reading and merging stored extracts

# Shared plumbing of the wrappers (logging, retries, frames, CLI).
from wrapkit.incremental import (
    key_strings,  # For key text
    read_existing,  # For reading an extract
    update_frame,  # For the shared CSV update
)
from wrapkit.io import write_frame  # For writing the CSV without deleted rows
from wrapkit.log import package_logger  # For the package logger

from pyecb.frames import (
    _ACTION,  # For the action column
    _DATE,  # For the date column
    _KEY,  # For the key column
    _PERIOD,  # For the period column
    _VALUE,  # For the value column
    _dimension_columns,  # For an extract's dimension columns
    _growth,  # For the rows whose unit is not that of the level
)

if TYPE_CHECKING:
    import datetime as dt  # For the date type hint
    from collections.abc import Sequence  # For the sequence type hint
    from pathlib import Path  # For the CSV path type hint


# The package logger (shared with the client).
_log = package_logger("pyecb")

# The tidy shape's compared columns.
_TIDY_VALUES = ("value", "unit")

# Days re-fetched before the earliest last stored date on an update: the ECB
# revises monthly and quarterly series (HICP, MFI rates, balance of payments)
# over the following year or two, and two years of a daily series is only
# about 500 rows per series. Every 365 days count as one calendar year (see
# _lookback_start).
_LOOKBACK_DAYS = 730

# In a key for several series, a dimension with more codes than this keeps the
# caller's own key part, so that the address stays short.
_MAX_CODES = 30


def _holds_rows(path: Path) -> bool:
    """
    This function tells whether a CSV holds at least one row.

    An export without observations leaves a file with a line break, or with a
    header alone (tidy); neither is a stored extract.

    Args:
        path (Path): The CSV.

    Returns:
        bool: False for a missing file, an empty one and a header alone.
    """
    if not path.exists():
        return False
    try:
        return not pd.read_csv(path, nrows=1, dtype=str).empty
    except pd.errors.EmptyDataError:
        return False


def _stored_rows(path: Path, *, tidy: bool) -> pd.DataFrame:
    """
    This function reads a stored extract as text and checks its shape.

    Args:
        path (Path): The stored CSV.
        tidy (bool): Whether the extract is in the tidy shape.

    Returns:
        pd.DataFrame: The rows; only empty cells are missing (``NA`` is a
        code, Namibia).
    """
    stored = pd.read_csv(path, dtype=str, keep_default_na=False, na_values=[""])
    return _checked(stored, path, tidy=tidy)


def _dates(stored: pd.DataFrame) -> pd.Series:
    """
    This function reads the dates of a stored extract.

    Args:
        stored (pd.DataFrame): The rows, their dates as text.

    Returns:
        pd.Series: The dates (missing where a row has none).
    """
    return pd.to_datetime(stored[_DATE], format="ISO8601")


def _lookback_start(path: Path, days: int, *, tidy: bool) -> dt.date | None:
    """
    This function returns where a look-back re-fetch of a stored extract starts.

    Each series' last stored date is found (by ``key`` in the long shape, by
    the dimensions in the tidy one); the earliest of them, less ``days``, is
    the start, so a series that lags the others is re-read too. Every 365
    days go back one calendar year: the ECB leaves out a period that starts
    before the day asked for, so 730 days before 2025-01-01 (2 January 2023,
    as 2024 was a leap year) would leave out the year 2023.

    A file with a date later than today holds forecasts. A new edition can revise
    them together with the years before, so the start is the first stored date,
    whatever ``days`` is.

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
    stored = _stored_rows(path, tidy=tidy)
    series = (
        [c for c in stored.columns if c not in {_DATE, *_TIDY_VALUES}]
        if tidy
        else [_KEY]
    )
    dates = _dates(stored)
    last = dates.groupby([stored[c].fillna("") for c in series]).max().dropna()
    if last.empty:
        return None
    if last.max() > pd.Timestamp.now().normalize():
        return dates.min().date()
    years, rest = divmod(int(days), 365)
    return (last.min() - pd.DateOffset(years=years, days=rest)).date()


def _cut_short(stored: pd.DataFrame, live: pd.DataFrame, *, tidy: bool) -> list[str]:
    """
    This function lists the fetched series that need more than the look-back window (or the changes).

    Those are the series that the file does not hold, and, in a file without
    forecasts, the series that now come with some (see
    :func:`_lookback_start`).

    Args:
        stored (pd.DataFrame): The stored rows (see :func:`_stored_rows`).
        live (pd.DataFrame): The fetched rows, in the long shape, without
            deletions and the ``action`` column.
        tidy (bool): Whether the extract is in the tidy shape.

    Returns:
        list[str]: Their keys, with the dataflow. Empty when the file has
        other columns (``update_frame`` refuses it).
    """
    columns = _dimension_columns(live) if tidy else [_KEY]
    expected = {*columns, _DATE, *_TIDY_VALUES} if tidy else set(live.columns)
    if set(stored.columns) != expected:
        return []
    known = stored[columns].fillna("").drop_duplicates()
    held = set(map(tuple, known.to_numpy()))
    today = pd.Timestamp.now().normalize()
    ahead: set[str] = set()
    if not (_dates(stored) > today).any():
        ahead = set(live.loc[live[_DATE] > today, _KEY])
    series = live.drop_duplicates(_KEY)
    codes = map(tuple, series[columns].fillna("").to_numpy())
    return [
        key
        for key, name in zip(series[_KEY], codes, strict=True)
        if name not in held or key in ahead
    ]


def _series_key(series: Sequence[str], asked: str) -> str:
    """
    This function builds one key that asks for several series.

    Args:
        series (Sequence[str]): Their keys, with the dataflow
            (``HICP.M.PT``).
        asked (str): The caller's key, which matches them all.

    Returns:
        str: The codes of each dimension joined by ``+``, or the caller's key
        part for more than ``_MAX_CODES`` codes. It can match other series
        too.
    """
    codes = zip(*(key.split(".")[1:] for key in series), strict=True)
    return ".".join(
        "+".join(sorted(set(part))) if len(set(part)) <= _MAX_CODES else own
        for part, own in zip(codes, asked.split("."), strict=True)
    )


def _without_growth_units(
    path: Path, fresh: pd.DataFrame, *, named: bool
) -> pd.DataFrame:
    """
    This function adds the stored growth rates that have the unit of the level, without it.

    Version 0.4.0 gave them that unit (``EUR tens``). Without this, a tidy file
    would keep it in the rows before the look-back window.

    Args:
        path (Path): The stored CSV.
        fresh (pd.DataFrame): The fetched tidy rows (not empty).
        named (bool): Whether the dataflow has the attribute ``UNIT``. A stored
            unit can then be the ECB's own, so only the series that come
            without one in ``fresh`` are corrected.

    Returns:
        pd.DataFrame: ``fresh``, with the corrected rows it does not hold.
    """
    if not {"transformation", "unit_measure"} <= set(fresh.columns):
        return fresh
    prior = read_existing(path, fresh, _numeric(_TIDY_VALUES))
    if set(prior.columns) != set(fresh.columns):  # update_frame refuses the file
        return fresh
    keys, _ = _key_value(fresh, tidy=True)
    dims = [c for c in keys if c != _DATE]
    unit = prior["unit"].astype("string").fillna("").str.split(" ").str[0]
    wrong = prior[_growth(prior) & unit.eq(prior["unit_measure"]).fillna(value=False)]
    if named:
        bare = fresh.loc[fresh["unit"].isna(), dims].drop_duplicates()
        known = set(map(tuple, bare.to_numpy()))
        wrong = wrong[[tuple(codes) in known for codes in wrong[dims].to_numpy()]]
    if wrong.empty:
        return fresh
    right = wrong.assign(date=_dates(wrong), unit=None)
    right = right[list(fresh.columns)].astype(fresh.dtypes.to_dict())
    rows = pd.concat([right, fresh], ignore_index=True)
    return (
        rows.drop_duplicates(keys, keep="last")
        .sort_values(keys, kind="stable")
        .reset_index(drop=True)
    )


def _apply_update(
    path: Path, fresh: pd.DataFrame, gone: pd.DataFrame, *, tidy: bool
) -> pd.DataFrame:
    """
    This function creates or updates a CSV extract: deletions first, then wrapkit's ``update_frame``.

    The observations the ECB reports as deleted are removed from the stored
    file first (``update_frame`` only adds and revises). The new and revised
    rows are then upserted on the series key and date (in the tidy shape,
    the dimensions and date) and the file is sorted by that key, with the
    same bytes on every run. A stored file of the other shape is refused
    with the error naming the missing value column; any other change of
    columns raises ``wrapkit.incremental.SchemaChangeError``.

    Args:
        path (Path): The CSV to create or update.
        fresh (pd.DataFrame): New or revised observations.
        gone (pd.DataFrame): Observations the ECB has deleted.
        tidy (bool): Whether the extract is in the tidy shape.

    Returns:
        pd.DataFrame: The rows added or revised (all of ``fresh`` when the
        file was created).
    """
    basis = gone if fresh.empty else fresh
    if basis.empty:
        _log.info("%s is already up to date", path)
        return fresh
    keys, values = _key_value(basis, tidy=tidy)
    removed, rows = _remove_deleted(path, gone, keys, values, tidy=tidy)
    if fresh.empty:
        if removed:
            _log.info(
                "Upserted 0 new/revised rows into %s, removed %d (%d rows total)",
                path, removed, rows,
            )  # fmt: skip
        else:
            _log.info("%s is already up to date", path)
        return fresh
    result = update_frame(
        path, fresh, keys, value_cols=values, number_cols=_numeric(values)
    )
    if result.created and not removed:
        _log.info("Created %s with %d rows", path, result.rows)
    elif not result.written and not removed:
        _log.info("%s is already up to date", path)
    else:
        _log.info(
            "Upserted %d new/revised rows into %s, removed %d (%d rows total)",
            len(result.changes), path, removed, result.rows,
        )  # fmt: skip
    return result.changes


def _remove_deleted(
    path: Path, gone: pd.DataFrame, keys: list[str], values: list[str], *, tidy: bool
) -> tuple[int, int]:
    """
    This function removes the deleted observations from a stored CSV and checks its shape.

    The file is rewritten only when a row was removed. A file of the other
    shape raises :func:`_checked`'s ``ValueError``.

    Args:
        path (Path): The CSV; a missing or zero-byte file holds nothing.
        gone (pd.DataFrame): Observations the ECB has deleted.
        keys (list[str]): The key columns.
        values (list[str]): The compared columns.
        tidy (bool): Whether the extract is in the tidy shape.

    Returns:
        tuple[int, int]: How many rows were removed, and how many remain.
    """
    if not path.exists() or not path.stat().st_size:
        return 0, 0
    if gone.empty:
        _checked(pd.read_csv(path, nrows=0, dtype=str), path, tidy=tidy)
        return 0, 0
    prior = _checked(read_existing(path, gone, _numeric(values)), path, tidy=tidy)
    kept, removed = _drop_keys(prior, gone, keys)
    if removed:
        write_frame(kept, path, "csv")
    return removed, len(kept)


def _key_value(fresh: pd.DataFrame, *, tidy: bool) -> tuple[list[str], list[str]]:
    """
    This function returns the key and compared columns of an extract.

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
    This function returns the value columns to parse as numbers when reading a stored CSV.

    Args:
        values (Sequence[str]): The compared value columns.

    Returns:
        list[str]: ``obs_value`` or ``value``; attributes stay text.
    """
    return [c for c in values if c in {_VALUE, "value"}]


def _checked(prior: pd.DataFrame, path: str | Path, *, tidy: bool) -> pd.DataFrame:
    """
    This function checks that a stored extract has the shape being updated.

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
    This function removes stored rows whose key is among deleted observations (``gone`` is not empty).

    Args:
        prior (pd.DataFrame): The stored rows.
        gone (pd.DataFrame): The deleted observations, in the same shape.
        keys (list[str]): The key columns.

    Returns:
        tuple[pd.DataFrame, int]: The remaining rows and how many were removed.
    """
    stored = key_strings(prior, keys).apply(tuple, axis=1)
    dropped = set(key_strings(gone, keys).apply(tuple, axis=1))
    mask = stored.isin(dropped).to_numpy()
    return prior[~mask].reset_index(drop=True), int(mask.sum())
