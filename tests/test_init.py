"""This module tests :mod:`pyecb` itself: the version and the public names."""

from __future__ import annotations  # For postponed evaluation of annotations

from pathlib import Path  # For reading pyproject.toml and CITATION.cff
from typing import TYPE_CHECKING  # For imports needed only by the type checker

import pyecb  # For the package version and exports

if TYPE_CHECKING:
    pass


def test_version_matches_citation() -> None:
    """This function checks that the version in pyproject.toml and CITATION.cff agree."""
    root = Path(__file__).resolve().parents[1]
    pyproject = (root / "pyproject.toml").read_text("utf-8")
    citation = (root / "CITATION.cff").read_text("utf-8")
    version = pyproject.split('version = "', 1)[1].split('"', 1)[0]
    assert f'version: "{version}"' in citation


def test_package_version() -> None:
    """This function checks that ``pyecb.__version__`` is the version in pyproject.toml."""
    root = Path(__file__).resolve().parents[1]
    pyproject = (root / "pyproject.toml").read_text("utf-8")
    assert pyecb.__version__ == pyproject.split('version = "', 1)[1].split('"', 1)[0]


def test_public_names() -> None:
    """This function checks that every exported name is importable from the package."""
    assert sorted(pyecb.__all__) == [
        "BASE_URL",
        "EcbClient",
        "KeySpec",
        "RATE_LIMIT",
        "RateLimitError",
        "build_key",
        "main",
        "parse_period",
    ]
    for name in pyecb.__all__:
        assert hasattr(pyecb, name)
