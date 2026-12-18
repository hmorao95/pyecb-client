"""
This module handles dataflow references and series keys (no HTTP).

A dataflow is an id or ``AGENCY,ID[,VERSION]`` (the agency is ``ECB``); a
series key has one code per dimension, ``+`` between alternatives and an
empty part for a wildcard (``D.USD+JPY.EUR.SP00.A``).
"""

from __future__ import annotations  # For postponed evaluation of annotations

import re  # For validating keys and flows

# Structure messages are XML only; see _xml for why the standard library is safe here.
from collections.abc import (
    Iterable,  # For iterable codes
    Mapping,  # For dimension mappings
    Sequence,  # For ordered dimension lists
)
from typing import Any  # For untyped dimension values

# The maintenance agency of every ECB dataflow.
_AGENCY = "ECB"


#: What a series key argument accepts: a key string (``D.USD+JPY.EUR.SP00.A``,
#: empty parts are wildcards), a mapping of dimension ids to a code, a list of
#: codes or ``None`` (wildcard), or ``None`` for every series of the dataflow.
KeySpec = str | Mapping[str, str | Sequence[str] | None] | None


# A dataflow reference: an id, or ``AGENCY,ID[,VERSION]``.
_FLOW = re.compile(r"^[A-Z0-9_]+(?:,[A-Z0-9_]+(?:,[A-Z0-9_.]+)?)?$")

# A series key: codes (letters, digits, ``_``, ``-``), ``+`` alternatives and
# dots between dimensions; an empty part is a wildcard.
_KEY_TEXT = re.compile(r"^[A-Z0-9_+.\-]*$")


# --------------------------------------------------------------------------- #
# Keys
# --------------------------------------------------------------------------- #
def _flow_ref(flow: str) -> str:
    """
    This function normalises and checks a dataflow reference.

    Args:
        flow (str): ``EXR`` or ``ECB,EXR,1.0`` (any case).

    Returns:
        str: The reference in upper case.

    Raises:
        ValueError: If it is not a dataflow reference.
    """
    ref = str(flow).strip().upper()
    if not _FLOW.match(ref):
        msg = f"{flow!r} is not a dataflow id (such as EXR or HICP)."
        raise ValueError(msg)
    return ref


def _flow_id(flow: str) -> str:
    """
    This function returns the bare dataflow id of a reference.

    Args:
        flow (str): ``EXR`` or ``ECB,EXR,1.0``.

    Returns:
        str: ``EXR``.
    """
    parts = _flow_ref(flow).split(",")
    return parts[1] if len(parts) > 1 else parts[0]


def _codes_text(value: str | Sequence[str] | None) -> str:
    """
    This function renders one dimension's value in a key: a code, ``+`` alternatives or a wildcard.

    Args:
        value (str | Sequence[str] | None): A code (``"USD"`` or
            ``"USD+JPY"``), several codes, or ``None`` for any. Any other
            scalar (such as the int ``5``) is one code.

    Returns:
        str: The key part (empty for a wildcard).
    """
    if value is None:
        return ""
    if isinstance(value, str) or not isinstance(value, Iterable):
        return str(value).strip().upper()
    return "+".join(str(v).strip().upper() for v in value if str(v).strip())


def build_key(dimensions: Sequence[str], values: Mapping[str, Any]) -> str:
    """
    This function builds a series key from dimension values, in the data structure's order.

    Dimension ids match ignoring case (``currency`` or ``CURRENCY``). A
    dimension left out, or given ``None`` or an empty list, is a wildcard.

    Args:
        dimensions (Sequence[str]): The dimension ids in key order (see
            :meth:`EcbClient.dimensions`).
        values (Mapping[str, Any]): Dimension id to a code, a ``+``-joined
            string of codes, a list of codes or ``None``.

    Returns:
        str: The key, such as ``D.USD+JPY.EUR.SP00.A`` or ``M..EUR.SP00.A``.

    Raises:
        ValueError: If a name is not one of the dimensions.
    """
    order = [d.upper() for d in dimensions]
    given = {str(k).strip().upper(): v for k, v in values.items()}
    if unknown := sorted(set(given) - set(order)):
        msg = (
            f"Unknown dimension(s) {', '.join(unknown)}; the key's dimensions "
            f"are {', '.join(order)}."
        )
        raise ValueError(msg)
    return ".".join(_codes_text(given.get(d)) for d in order)


def _key_text(key: str) -> str:
    """
    This function normalises and checks a key string.

    The ECB's codes are upper case and the service matches them exactly
    (a lower-case key finds nothing), so the key is upper-cased.

    Args:
        key (str): Such as ``d.usd.eur.sp00.a``.

    Returns:
        str: The key in upper case, without blanks.

    Raises:
        ValueError: If it holds characters a key cannot have.
    """
    text = re.sub(r"\s+", "", str(key)).upper()
    if not _KEY_TEXT.match(text):
        msg = f"{key!r} is not a series key (codes joined by dots, such as D.USD.EUR.SP00.A)."
        raise ValueError(msg)
    return text
