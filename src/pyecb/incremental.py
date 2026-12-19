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
# about 500 rows per series.
_LOOKBACK_DAYS = 730


def _lookback_start(path: Path, days: int, *, tidy: bool) -> dt.date | None:
    """
    This function returns where a look-back re-fetch of a stored extract starts.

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
