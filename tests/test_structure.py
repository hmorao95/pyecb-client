"""This module tests :mod:`pyecb.structure`."""

from __future__ import annotations  # For postponed evaluation of annotations

from typing import TYPE_CHECKING  # For imports needed only by the type checker

import pytest  # For raises

from pyecb import (
    structure,  # For the structure readers under test
)
from tests.fakes import _load  # For loading fixtures as text

if TYPE_CHECKING:
    pass


def test_structure_errors() -> None:
    """This function checks that a message without a data structure, or no XML at all, is an error."""
    with pytest.raises(RuntimeError, match="no data structure for EXR"):
        structure._parse_structure(_load("dataflows.xml"), "EXR")
    with pytest.raises(RuntimeError, match="not XML"):
        structure._xml("<html>oops")


def test_name_fallbacks() -> None:
    """This function checks that a name falls back to the first name, then the id."""
    no_english = structure._xml(
        '<x xmlns:com="http://www.sdmx.org/resources/sdmxml/schemas/v2_1/common" id="X">'
        '<com:Name xml:lang="de">Wechselkurse</com:Name></x>'
    )
    assert structure._name(no_english) == "Wechselkurse"
    assert structure._name(structure._xml('<x id="X"/>')) == "X"
