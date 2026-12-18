"""This module provides shared pytest fixtures."""

from __future__ import annotations  # For postponed evaluation of annotations

from typing import TYPE_CHECKING, Any  # For type-only imports and untyped arguments

import pytest  # For fixtures and monkeypatching
from wrapkit.testing import cli_logger_fixture  # For wrapkit's CLI logger fixture

from pyecb import EcbClient  # For the client fixture
from pyecb import cli as cli_module  # For the CLI class and its handler flag
from tests.fakes import FakeEcb  # For the fake service

if TYPE_CHECKING:
    from pathlib import Path  # For the tmp_path type hint

# wrapkit's fixtures: fresh throttles, recorded sleeps, CLI logger reset.
pytest_plugins = ["wrapkit.testing"]


@pytest.fixture(autouse=True)
def sleeps(wrapkit_fresh_throttles: None, wrapkit_sleeps: list[float]) -> list[float]:
    """
    This function records wrapkit's sleeps instead of sleeping, on a fresh request budget.

    Every client shares one throttle state per key, so the state is cleared
    for each test; the throttle then spaces requests by recorded sleeps, and
    the suite runs no slower (the clock moves only by the recorded sleeps).

    Args:
        wrapkit_fresh_throttles (None): Clears the shared throttle state.
        wrapkit_sleeps (list[float]): The recorded sleeps.

    Returns:
        list[float]: The sleeps requested, in seconds.
    """
    return wrapkit_sleeps


# Remove the handlers a CLI run attached, so no log file stays open.
_close_cli_log_handlers = cli_logger_fixture("pyecb", cli_module._CLI_HANDLER_FLAG)


@pytest.fixture
def fake() -> FakeEcb:
    """This function provides the fake service behind the ``client`` fixture."""
    return FakeEcb()


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, fake: FakeEcb) -> EcbClient:
    """This function provides a client answered by the fake service."""
    monkeypatch.setattr(
        EcbClient,
        "_request",
        lambda self, path, params=(), *, missing_ok=False: fake.request(
            path, params, missing_ok=missing_ok
        ),
    )
    return EcbClient(requests_per_second=None)


@pytest.fixture
def cli(client: EcbClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    """This function provides the CLI class, building the fake-backed client, run from ``tmp_path``."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli_module, "EcbClient", lambda: client)
    return cli_module._Cli
