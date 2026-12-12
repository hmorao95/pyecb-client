"""Tests for :mod:`pyecb.cli`: the Fire commands and the entry point."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

import fire
import pandas as pd
import pytest

from pyecb import cli as cli_module
from tests.fakes import FakeEcb

if TYPE_CHECKING:
    pass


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
    assert cli_module._dims(None) is None
    assert cli_module._dims("FREQ=D; currency = USD+JPY,;") == {
        "FREQ": "D",
        "currency": "USD+JPY",
    }
    with pytest.raises(ValueError, match="DIMENSION=CODE pairs"):
        cli_module._dims("FREQ")


def test_main_turns_errors_into_exit_code(
    cli: Any, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An expected error prints one line and exits 1."""
    monkeypatch.setattr(
        sys, "argv", ["pyecb-client", "series", "EXR", "D.USD", "--start", "June"]
    )
    with pytest.raises(SystemExit) as excinfo:
        cli_module.main()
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
    monkeypatch.setattr(sys, "argv", ["pyecb-client", *args])
    with pytest.raises(SystemExit) as excinfo:
        cli_module.main()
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
    cli_module.main()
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
    assert cli_module._main_columns(frame) == [
        "key",
        "time_period",
        "obs_value",
        "unit",
    ]


def test_cli_entry_point_returns_none(monkeypatch: pytest.MonkeyPatch) -> None:
    """``cli()`` sets UTF-8 pipes, runs ``main()`` and returns None (exit 0)."""
    calls: list[str] = []
    monkeypatch.setattr(cli_module, "_utf8_pipes", lambda: calls.append("pipes"))
    monkeypatch.setattr(cli_module, "main", lambda: calls.append("main"))
    assert cli_module.cli() is None  # type: ignore[func-returns-value]
    assert calls == ["pipes", "main"]


def test_utf8_pipes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Redirected streams are switched to UTF-8; a console is left alone."""

    class Stream:
        """A stand-in for a text stream."""

        def __init__(self, *, tty: bool) -> None:
            self.tty = tty
            self.encoding = "cp1252"

        def isatty(self) -> bool:
            return self.tty

        def reconfigure(self, encoding: str) -> None:
            self.encoding = encoding

    piped, console = Stream(tty=False), Stream(tty=True)
    monkeypatch.setattr("pyecb.cli.io.TextIOWrapper", Stream)
    monkeypatch.setattr(sys, "__stdout__", piped)
    monkeypatch.setattr(sys, "__stderr__", console)
    cli_module._utf8_pipes()
    assert piped.encoding == "utf-8"
    assert console.encoding == "cp1252"
