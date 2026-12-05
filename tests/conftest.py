"""Shared pytest fixtures."""

from __future__ import annotations

import pytest
from wrapkit import http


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
