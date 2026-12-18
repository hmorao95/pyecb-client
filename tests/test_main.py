"""This module tests :mod:`pyecb.__main__` (``python -m pyecb``)."""

from __future__ import annotations  # For postponed evaluation of annotations

import runpy  # For running python -m pyecb in process
import sys  # For swapping sys.argv

import pytest  # For raises, capsys and monkeypatch


def test_python_m_runs_the_cli(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """This function checks that ``python -m pyecb`` runs the same CLI as the console script."""
    monkeypatch.setattr(sys, "argv", ["pyecb-client", "--help"])
    with pytest.raises(SystemExit) as excinfo:
        runpy.run_module("pyecb", run_name="__main__")
    assert excinfo.value.code == 0
    assert "--log_level" in capsys.readouterr().err  # Fire prints help on stderr
