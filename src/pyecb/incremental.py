"""This module provides incremental CSV updates: the look-back window, shape checks, deletions and the upsert (no HTTP)."""

from __future__ import annotations  # For postponed evaluation of annotations

import numbers  # For accepting numpy integers where ints are

# Structure messages are XML only; see _xml for why the standard library is safe here.
from typing import TYPE_CHECKING  # For imports needed only by the type checker

import pandas as pd  # For reading and merging stored extracts

# Shared plumbing of the wrappers (logging, retries, frames, CLI).
from wrapkit.incremental import (
    key_strings,  # For key text
    read_existing,  # For reading an extract
    select_new,  # For picking new rows
    upsert,  # For merging them
)
from wrapkit.io import write_frame  # For writing the updated CSV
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
    This function merges fetched changes into a stored CSV extract.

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
    This function removes stored rows whose key is among deleted observations.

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
