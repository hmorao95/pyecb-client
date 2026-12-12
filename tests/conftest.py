"""Shared pytest fixtures."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

import pytest
from wrapkit import http

from pyecb import EcbClient
from pyecb import cli as cli_module
from tests.fakes import FakeEcb

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


@pytest.fixture(autouse=True)
def sleeps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """
    Record wrapkit's sleeps instead of sleeping, on a fresh request budget.

    Every client shares one throttle state per key, so the state is cleared
    for each test; the throttle then spaces requests by recorded sleeps, and
    the suite runs no slower.

    Args:
        monkeypatch (pytest.MonkeyPatch): Patches ``time.sleep`` in wrapkit.

    Returns:
        list[float]: The sleeps requested, in seconds.
    """
    http._SHARED.clear()
    slept: list[float] = []
    monkeypatch.setattr("wrapkit.http.time.sleep", slept.append)
    return slept


@pytest.fixture(autouse=True)
def _close_cli_log_handlers() -> Iterator[None]:
    """Remove the handlers a CLI run attached, so no log file stays open."""
    yield
    logger = logging.getLogger("pyecb")
    for handler in list(logger.handlers):
        if getattr(handler, cli_module._CLI_HANDLER_FLAG, False):
            logger.removeHandler(handler)
            handler.close()
    logger.setLevel(logging.NOTSET)


@pytest.fixture
def fake() -> FakeEcb:
    """The fake service behind the ``client`` fixture."""
    return FakeEcb()


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, fake: FakeEcb) -> EcbClient:
    """A client answered by the fake service."""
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
    """The CLI class, building the fake-backed client, run from ``tmp_path``."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli_module, "EcbClient", lambda: client)
    return cli_module._Cli
