"""This module reads SDMX-ML 2.1 structure messages: dataflows, dimensions and codes (no HTTP)."""

from __future__ import annotations  # For postponed evaluation of annotations

# Structure messages are XML only; see _xml for why the standard library is safe here.
import xml.etree.ElementTree as ET  # For parsing structure messages  # ruff: ignore[suspicious-xml-etree-import] - safe for this input; see _xml
from typing import NamedTuple  # For the component and structure records

import pandas as pd  # For the dataflow list frame

# SDMX-ML 2.1 namespaces of the structure messages.
_NS = {
    "mes": "http://www.sdmx.org/resources/sdmxml/schemas/v2_1/message",
    "str": "http://www.sdmx.org/resources/sdmxml/schemas/v2_1/structure",
    "com": "http://www.sdmx.org/resources/sdmxml/schemas/v2_1/common",
}
_XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"


# --------------------------------------------------------------------------- #
# Structure messages
# --------------------------------------------------------------------------- #
class _Component(NamedTuple):
    """This class is a dimension or attribute of a data structure."""

    id: str
    position: int | None
    codelist: str | None


class _Structure(NamedTuple):
    """This class holds the parts of a dataflow's structure message this package uses."""

    flow: str
    name: str
    dsd: str
    dimensions: tuple[_Component, ...]
    attributes: tuple[_Component, ...]
    concepts: dict[str, str]
    codelists: dict[str, dict[str, str]]


def _xml(text: str) -> ET.Element:
    """
    This function parses a structure message.

    The message comes from the ECB over HTTPS. The standard-library parser
    (expat >= 2.4.1, bundled with every supported Python) never resolves
    external entities and caps entity expansion, which covers the attacks
    ``defusedxml`` guards against.

    Args:
        text (str): The XML document.

    Returns:
        ET.Element: The root element.

    Raises:
        RuntimeError: If the text is not XML.
    """
    try:
        return ET.fromstring(text)  # ruff: ignore[suspicious-xml-element-tree-usage] - see docstring
    except ET.ParseError as exc:
        msg = f"Unexpected answer from the ECB (not XML): {text[:200]!r}"
        raise RuntimeError(msg) from exc


def _name(element: ET.Element) -> str:
    """
    This function returns an element's English name (or its first name, or its id).

    Args:
        element (ET.Element): A dataflow, concept, codelist or code.

    Returns:
        str: The name.
    """
    names = element.findall("com:Name", _NS)
    for name in names:
        if name.get(_XML_LANG) == "en" and name.text:
            return name.text.strip()
    if names and names[0].text:
        return names[0].text.strip()
    return element.get("id", "")


def _parse_dataflows(text: str) -> pd.DataFrame:
    """
    This function reads the dataflow list.

    Args:
        text (str): A ``dataflow/ECB`` structure message.

    Returns:
        pd.DataFrame: Columns ``[flow, name, structure, version]``, sorted by
        ``flow``.
    """
    rows = [
        {
            "flow": flow.get("id", ""),
            "name": _name(flow),
            "structure": ref.get("id", "") if (ref := flow.find("str:Structure/Ref", _NS)) is not None else "",
            "version": flow.get("version", ""),
        }
        for flow in _xml(text).iter(f"{{{_NS['str']}}}Dataflow")
    ]  # fmt: skip
    frame = pd.DataFrame(rows, columns=["flow", "name", "structure", "version"])
    return frame.sort_values("flow").reset_index(drop=True)


def _component(element: ET.Element) -> _Component:
    """
    This function reads a dimension or attribute definition.

    Args:
        element (ET.Element): A ``str:Dimension`` or ``str:Attribute``.

    Returns:
        _Component: Its id, key position and code list.
    """
    ref = element.find("str:LocalRepresentation/str:Enumeration/Ref", _NS)
    position = element.get("position")
    return _Component(
        element.get("id", ""),
        int(position) if position else None,
        ref.get("id") if ref is not None else None,
    )


def _parse_structure(text: str, flow: str) -> _Structure:
    """
    This function reads a dataflow's structure message (with its children or descendants).

    Only the dimensions of the dimension list count: ``str:Dimension`` also
    appears inside attribute relationships.

    Args:
        text (str): The structure message.
        flow (str): The dataflow id, for messages.

    Returns:
        _Structure: Dimensions in key order, attributes, and (with
        descendants) concept names and code lists.

    Raises:
        RuntimeError: If the message has no data structure.
    """
    root = _xml(text)
    dsd = root.find(".//str:DataStructures/str:DataStructure", _NS)
    if dsd is None:
        msg = f"The ECB sent no data structure for {flow}."
        raise RuntimeError(msg)
    dims = dsd.findall(".//str:DimensionList/str:Dimension", _NS)
    attrs = dsd.findall(".//str:AttributeList/str:Attribute", _NS)
    dataflow = root.find(".//str:Dataflows/str:Dataflow", _NS)
    concepts = {
        c.get("id", ""): _name(c) for c in root.iter(f"{{{_NS['str']}}}Concept")
    }
    codelists = {
        cl.get("id", ""): {c.get("id", ""): _name(c) for c in cl.findall("str:Code", _NS)}
        for cl in root.iter(f"{{{_NS['str']}}}Codelist")
    }  # fmt: skip
    return _Structure(
        flow=flow,
        name=_name(dataflow) if dataflow is not None else flow,
        dsd=dsd.get("id", ""),
        dimensions=tuple(sorted(map(_component, dims), key=lambda d: d.position or 0)),
        attributes=tuple(map(_component, attrs)),
        concepts=concepts,
        codelists=codelists,
    )
