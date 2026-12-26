"""
This module provides the command-line interface: the ``pyecb-client`` console script and ``python -m pyecb``.

A small :class:`_Cli` facade over :class:`~pyecb.client.EcbClient` that
`python-fire <https://github.com/google/python-fire>`_ turns into subcommands.
:func:`cli` is the console-script entry point: it sets UTF-8 on redirected
output and runs :func:`main`.

Command line:
    pyecb-client dataflows --search rate
    pyecb-client series EXR D.USD.EUR.SP00.A --start 2024 --out usd.csv
    pyecb-client update-csv rates.csv FM B.U2.EUR.4F.KR.MRR_FR.LEV --tidy
"""

from __future__ import annotations  # For postponed evaluation of annotations

import io  # For reconfiguring redirected output to UTF-8
import re  # For splitting the --dims argument
import sys  # For the standard streams

# Structure messages are XML only; see _xml for why the standard library is safe here.
from typing import TYPE_CHECKING  # For imports needed only by the type checker

import requests  # For network errors reported as one line

# Shared plumbing of the wrappers (logging, retries, frames, CLI).
from wrapkit.cli import (
    as_text,  # For CSV text
    resolve_out,  # For output paths
    run,  # For running Fire
    set_parse_fns,  # For Fire's parsers
)
from wrapkit.io import write_frame  # For writing frames to files
from wrapkit.log import configure_logging  # For attaching the CLI log handlers

from pyecb.client import EcbClient, _log  # For the client and package logger
from pyecb.frames import _KEY, _PERIOD, _VALUE  # For the key, period and value columns
from pyecb.incremental import _LOOKBACK_DAYS  # For the default look-back window

if TYPE_CHECKING:
    import pandas as pd  # For the DataFrame type hint


# Columns the CLI prints for the long shape, when present.
_MAIN_COLUMNS = (
    _KEY,
    _PERIOD,
    _VALUE,
    "obs_status",
    "unit",
    "unit_measure",
    "unit_mult",
    "title",
)


# Marks the handlers the CLI installs, so reconfiguring replaces them.
_CLI_HANDLER_FLAG = "_pyecb_cli_handler"


def _main_columns(frame: pd.DataFrame) -> list[str]:
    """
    This function picks the columns the CLI prints for a long frame.

    Args:
        frame (pd.DataFrame): A long frame.

    Returns:
        list[str]: Key, period, value, status, unit and title, when present.
    """
    return [c for c in _MAIN_COLUMNS if c in frame.columns]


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
    This function parses the CLI's ``--dims`` argument.

    Args:
        value (str | None): ``FREQ=D;CURRENCY=USD+JPY`` (``,`` also separates
            pairs).

    Returns:
        dict[str, str] | None: Dimension id to its key part, or ``None``.

    Raises:
        ValueError: If a pair has no ``=``, or a dimension is named twice.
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
        name, codes = name.strip(), codes.strip()
        given = {known.upper(): value for known, value in pairs.items()}
        if (first := given.get(name.upper())) is not None:
            msg = (
                f"--dims names {name.upper()} twice; join several codes with '+': "
                f"{name.upper()}={first}+{codes}."
            )
            raise ValueError(msg)
        pairs[name] = codes
    return pairs


class _Cli:
    """
    This class is a command-line facade over :class:`EcbClient`, exposed through python-fire.

    Each method becomes a subcommand. Tables are returned as text; with
    ``--out`` the result is written instead (the suffix picks CSV, Excel,
    Parquet or JSON) and a bare filename goes into ``outputs/``. A series is
    chosen by a key string or by ``--dims "FREQ=D;CURRENCY=USD+JPY"``.

    The constructor's parameters become global flags, accepted with any
    command: ``--log-level`` and ``--log-file``.
    """

    def __init__(self, log_level: str = "WARNING", log_file: str | None = None) -> None:
        """
        This method sets up CLI logging and a default :class:`EcbClient`.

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
        This method renders a frame as text, or writes it to ``out``.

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
        This method lists the ECB's dataflows.

        Args:
            search (str | None): Text to look for in the id or name.
            out (str | None): Write here instead of printing.

        Returns:
            str: The listing, or a status line when ``out`` is used.
        """
        return self._show(self._ecb.dataflows(search), out)

    def dimensions(self, flow: str) -> str:
        """
        This method describes a dataflow's key dimensions.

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
        This method lists the codes of a dimension or coded attribute.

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
        This method builds a series key from dimension values.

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
        This method fetches series and prints them or writes them to ``out``.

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
        This method describes the series a key matches, without observations.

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
                [
                    c
                    for c in (_KEY, "title", "unit", "unit_measure", "unit_mult")
                    if c in frame.columns
                ]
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
        This method incrementally updates a CSV and reports the row count.

        Args:
            path (str): CSV to create or update; a bare name goes to ``outputs/``.
            flow (str): The dataflow id.
            key (str | None): The key string; or use ``--dims``.
            start (str | None): Inclusive first period.
            end (str | None): Inclusive last period.
            dims (str | None): ``DIMENSION=CODE`` pairs separated by ``;``.
            updated_after (str | None): Fetch only the changes after this
                timestamp (deletions included) instead of the look-back window;
                without effect on the first run.
            lookback_days (int): Days re-fetched before the earliest of the
                series' last stored dates; every 365 are one calendar year.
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
    This function runs the Fire-generated command-line interface.

    An expected error (bad key, period or argument type, unknown dimension,
    missing output folder, HTTP failure) prints a concise ``Error: ...``
    message on stderr and exits with code 1 (a :class:`SystemExit`); the
    traceback goes to the log.
    """
    run(
        _Cli,
        name="pyecb-client",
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


def _utf8_pipes() -> None:
    """
    This function writes UTF-8 to stdout and stderr when they are pipes or files.

    On Windows, Python writes to a pipe or a file in the ANSI code page
    (cp1252), so text outside it piped to another program or redirected to a
    file arrives garbled. An interactive console is left alone: Python already
    writes Unicode to it. The original streams are changed, as colorama
    (imported with colorlog) wraps ``sys.stdout`` on Windows and writes
    through to them.
    """
    for stream in (sys.__stdout__, sys.__stderr__):
        if isinstance(stream, io.TextIOWrapper) and not stream.isatty():
            stream.reconfigure(encoding="utf-8")


def cli() -> None:
    """
    This function runs the ``pyecb-client`` console script (and ``python -m pyecb``).

    The console-script wrapper passes the entry point's return value to
    ``sys.exit``; this returns ``None``, so a successful command exits 0
    after Fire has printed its output. Piped output is UTF-8.
    """
    _utf8_pipes()
    main()
