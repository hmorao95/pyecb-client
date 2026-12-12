"""Tests for :mod:`pyecb.structure`."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from pyecb import (
    structure,
)
from tests.fakes import _load

if TYPE_CHECKING:
    pass


def test_structure_errors() -> None:
    """A message without a data structure, or no XML at all, is an error."""
    with pytest.raises(RuntimeError, match="no data structure for EXR"):
        structure._parse_structure(_load("dataflows.xml"), "EXR")
    with pytest.raises(RuntimeError, match="not XML"):
        structure._xml("<html>oops")


def test_name_fallbacks() -> None:
    """A name falls back to the first name, then the id."""
    no_english = structure._xml(
        '<x xmlns:com="http://www.sdmx.org/resources/sdmxml/schemas/v2_1/common" id="X">'
        '<com:Name xml:lang="de">Wechselkurse</com:Name></x>'
    )
    assert structure._name(no_english) == "Wechselkurse"
    assert structure._name(structure._xml('<x id="X"/>')) == "X"
