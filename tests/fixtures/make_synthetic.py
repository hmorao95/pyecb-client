"""
This module writes the synthetic ECB fixtures (run from anywhere: ``python make_synthetic.py``).

Every observation, title, comment and name in these files is made up; no
ECB answer is read. The files copy only the layout of the ECB Data Portal's
answers: the ``csvdata`` columns of each dataflow (comma-separated, LF line
ends, quotes only where a cell holds a comma), the period labels of each
frequency, and the SDMX 2.1 structure messages (dataflow list, and the EXR
dataflow with its data structure, with or without code lists and concepts).
Series keys, dimension and attribute ids and codes are kept, because the
client builds and reads keys from them.

Written here: ``dataflows.xml``, ``structure_exr.xml``,
``structure_exr_children.xml`` and the ``*.csv`` answers. The two
``error_404*.json`` files are not written here: they are the service's own
error answers, kept whole.
"""

from __future__ import annotations  # For postponed evaluation of annotations

import csv  # For writing csvdata answers
import io  # For building CSV text in memory
import xml.etree.ElementTree as ET  # For building structure messages  # ruff: ignore[suspicious-xml-etree-import] - builds XML, parses none
from pathlib import Path  # For the fixture folder path

HERE = Path(__file__).parent

_NS = {
    "mes": "http://www.sdmx.org/resources/sdmxml/schemas/v2_1/message",
    "str": "http://www.sdmx.org/resources/sdmxml/schemas/v2_1/structure",
    "com": "http://www.sdmx.org/resources/sdmxml/schemas/v2_1/common",
}
_XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"
for _prefix, _uri in _NS.items():
    ET.register_namespace(_prefix, _uri)

# --------------------------------------------------------------------------- #
# Structure messages
# --------------------------------------------------------------------------- #
# Dataflow id, made-up name, data structure id.
_FLOWS = [
    ("EXR", "Test flow: exchange rates", "ECB_EXR1"),
    ("FM", "Test flow: markets", "ECB_FMD2"),
    ("HICP", "Test flow: consumer prices, new", "ECB_ICP3"),
    ("ICP", "Test flow: consumer prices, old", "ECB_ICP1"),
    ("ILM", "Test flow: liquidity", "ECB_ILM1"),
    ("MIR", "Test flow: interest rates", "ECB_MIR1"),
    ("SAFE", "Test flow: survey", "ECB_SAFE"),
]

# Code lists of the EXR structure: code and made-up name.
_CODELISTS: dict[str, list[tuple[str, str]]] = {
    "CL_COLLECTION": [
        ("A", "Average (test)"),
        ("E", "End (test)"),
        ("M", "Middle (test)"),
    ],
    "CL_CURRENCY": [
        ("_Z", "Not applicable"),
        ("EUR", "Euro (test)"),
        ("GBP", "Pound (test)"),
        ("JPY", "Yen (test)"),
        ("USD", "Dollar (test)"),
    ],
    "CL_DECIMALS": [("0", "Zero"), ("3", "Three"), ("6", "Six")],
    "CL_EXR_SUFFIX": [("A", "Suffix A (test)"), ("E", "Suffix E (test)")],
    "CL_EXR_TYPE": [("EN00", "Type EN00 (test)"), ("SP00", "Type SP00 (test)")],
    "CL_FREQ": [
        ("A", "Annual"),
        ("D", "Daily"),
        ("E", "Event"),
        ("M", "Monthly"),
        ("Q", "Quarterly"),
    ],
    "CL_OBS_CONF": [
        ("A", "Conf A (test)"),
        ("D", "Conf D (test)"),
        ("M", "Conf M (test)"),
        ("E", "Conf E (test)"),
    ],
    "CL_OBS_STATUS": [
        ("A", "Status A (test)"),
        ("D", "Status D (test)"),
        ("E", "Status E (test)"),
        ("M", "Status M (test)"),
        ("Q", "Status Q (test)"),
    ],
    "CL_ORGANISATION": [
        ("0", "Org 0 (test)"),
        ("3", "Org 3 (test)"),
        ("6", "Org 6 (test)"),
    ],
    "CL_UNIT": [
        ("_Z", "Not applicable"),
        ("EUR", "Euro (test)"),
        ("GBP", "Pound (test)"),
        ("JPY", "Yen (test)"),
        ("M", "Unit M (test)"),
        ("USD", "Dollar (test)"),
    ],
    "CL_UNIT_MULT": [("0", "Units"), ("3", "Thousands"), ("6", "Millions")],
}

# Dimensions of the EXR key, in order, with their code lists.
_DIMENSIONS = [
    ("FREQ", "CL_FREQ"),
    ("CURRENCY", "CL_CURRENCY"),
    ("CURRENCY_DENOM", "CL_CURRENCY"),
    ("EXR_TYPE", "CL_EXR_TYPE"),
    ("EXR_SUFFIX", "CL_EXR_SUFFIX"),
]

# Attributes: id, status, code list (None: free text), attached to the
# observation ("obs"), the whole key ("series") or the key less FREQ ("group").
_ATTRIBUTES: list[tuple[str, str, str | None, str]] = [
    ("TIME_FORMAT", "Mandatory", None, "series"),
    ("OBS_STATUS", "Mandatory", "CL_OBS_STATUS", "obs"),
    ("OBS_CONF", "Conditional", "CL_OBS_CONF", "obs"),
    ("OBS_PRE_BREAK", "Conditional", None, "obs"),
    ("OBS_COM", "Conditional", None, "obs"),
    ("BREAKS", "Conditional", None, "series"),
    ("COLLECTION", "Mandatory", "CL_COLLECTION", "series"),
    ("COMPILING_ORG", "Conditional", "CL_ORGANISATION", "series"),
    ("DISS_ORG", "Conditional", "CL_ORGANISATION", "series"),
    ("DOM_SER_IDS", "Conditional", None, "series"),
    ("PUBL_ECB", "Conditional", None, "series"),
    ("PUBL_MU", "Conditional", None, "series"),
    ("PUBL_PUBLIC", "Conditional", None, "series"),
    ("UNIT_INDEX_BASE", "Conditional", None, "series"),
    ("COMPILATION", "Conditional", None, "group"),
    ("COVERAGE", "Conditional", None, "group"),
    ("DECIMALS", "Mandatory", "CL_DECIMALS", "group"),
    ("NAT_TITLE", "Conditional", None, "group"),
    ("SOURCE_AGENCY", "Conditional", "CL_ORGANISATION", "group"),
    ("SOURCE_PUB", "Conditional", None, "group"),
    ("TITLE", "Conditional", None, "group"),
    ("TITLE_COMPL", "Mandatory", None, "group"),
    ("UNIT", "Mandatory", "CL_UNIT", "group"),
    ("UNIT_MULT", "Mandatory", "CL_UNIT_MULT", "group"),
]

# Concepts with made-up names.
_CONCEPTS = [
    ("CURRENCY", "Currency (test)"),
    ("CURRENCY_DENOM", "Currency denominator (test)"),
    ("EXR_SUFFIX", "Suffix (test)"),
    ("EXR_TYPE", "Type (test)"),
    ("FREQ", "Frequency (test)"),
    ("OBS_VALUE", "Value (test)"),
    ("TIME_PERIOD", "Period (test)"),
    ("TITLE", "Title (test)"),
    ("UNIT", "Unit (test)"),
    ("UNIT_MULT", "Unit multiplier (test)"),
]


def _el(parent: ET.Element, tag: str, **attrib: str) -> ET.Element:
    """
    This function adds a child element.

    Args:
        parent (ET.Element): The parent.
        tag (str): ``prefix:name``.
        **attrib (str): Its attributes.

    Returns:
        ET.Element: The child.
    """
    prefix, name = tag.split(":") if ":" in tag else ("", tag)
    return ET.SubElement(parent, f"{{{_NS[prefix]}}}{name}" if prefix else name, attrib)


def _named(parent: ET.Element, tag: str, name: str, **attrib: str) -> ET.Element:
    """
    This function adds a child with an English ``com:Name``.

    Args:
        parent (ET.Element): The parent.
        tag (str): ``prefix:name``.
        name (str): The English name.
        **attrib (str): Its attributes.

    Returns:
        ET.Element: The child.
    """
    child = _el(parent, tag, **attrib)
    _el(child, "com:Name", **{_XML_LANG: "en"}).text = name
    return child


def _message(header_id: str) -> tuple[ET.Element, ET.Element]:
    """
    This function starts a structure message.

    Args:
        header_id (str): The made-up message id.

    Returns:
        tuple[ET.Element, ET.Element]: The root and its ``mes:Structures``.
    """
    root = ET.Element(f"{{{_NS['mes']}}}Structure")
    header = _el(root, "mes:Header")
    _el(header, "mes:ID").text = header_id
    _el(header, "mes:Test").text = "true"
    _el(header, "mes:Prepared").text = "2026-11-03T00:00:00Z"
    _el(header, "mes:Sender", id="Unknown")
    _el(header, "mes:Receiver", id="not_supplied")
    return root, _el(root, "mes:Structures")


def _maintainable(kind: str, ident: str) -> dict[str, str]:
    """
    This function returns the attributes of an ECB-maintained artefact.

    Args:
        kind (str): The URN class, such as ``datastructure.Dataflow``.
        ident (str): Its id.

    Returns:
        dict[str, str]: ``urn``, ``agencyID``, ``id``, ``version`` and flags.
    """
    return {
        "urn": f"urn:sdmx:org.sdmx.infomodel.{kind}=ECB:{ident}(1.0)",
        "isExternalReference": "false",
        "agencyID": "ECB",
        "id": ident,
        "isFinal": "false",
        "version": "1.0",
    }


def _dataflow(parent: ET.Element, flow: str, name: str, dsd: str) -> None:
    """
    This function adds one dataflow.

    Args:
        parent (ET.Element): ``str:Dataflows``.
        flow (str): The dataflow id.
        name (str): Its name.
        dsd (str): Its data structure id.
    """
    element = _named(
        parent, "str:Dataflow", name, **_maintainable("datastructure.Dataflow", flow)
    )
    structure = _el(element, "str:Structure")
    _el(
        structure,
        "Ref",
        package="datastructure",
        agencyID="ECB",
        id=dsd,
        version="1.0",
        **{"class": "DataStructure"},
    )


def _concept_ref(parent: ET.Element, ident: str) -> None:
    """
    This function adds a ``str:ConceptIdentity`` pointing at an ECB concept.

    Args:
        parent (ET.Element): The component.
        ident (str): The concept id.
    """
    identity = _el(parent, "str:ConceptIdentity")
    _el(
        identity, "Ref", maintainableParentID="ECB_CONCEPTS", package="conceptscheme",
        agencyID="ECB", id=ident, **{"class": "Concept"},
    )  # fmt: skip


def _representation(
    parent: ET.Element, codelist: str | None, text_type: str = "String"
) -> None:
    """
    This function adds a ``str:LocalRepresentation``: a code list or a text format.

    Args:
        parent (ET.Element): The component.
        codelist (str | None): The code list id, or None for free text.
        text_type (str): The text type when there is no code list.
    """
    local = _el(parent, "str:LocalRepresentation")
    if codelist is None:
        _el(local, "str:TextFormat", textType=text_type)
        return
    enumeration = _el(local, "str:Enumeration")
    _el(
        enumeration,
        "Ref",
        package="codelist",
        agencyID="ECB",
        id=codelist,
        version="1.0",
        **{"class": "Codelist"},
    )
    _el(local, "str:EnumerationFormat", textType="String")


def _data_structure(parent: ET.Element) -> None:
    """
    This function adds the EXR data structure.

    Args:
        parent (ET.Element): ``str:DataStructures``.
    """
    dsd = _named(
        parent,
        "str:DataStructure",
        "Test structure: exchange rates",
        **_maintainable("datastructure.DataStructure", "ECB_EXR1"),
    )
    components = _el(dsd, "str:DataStructureComponents")
    dims = _el(components, "str:DimensionList", id="DimensionDescriptor")
    for position, (ident, codelist) in enumerate(_DIMENSIONS, start=1):
        dim = _el(dims, "str:Dimension", id=ident, position=str(position))
        _concept_ref(dim, ident)
        _representation(dim, codelist)
    time = _el(
        dims, "str:TimeDimension", id="TIME_PERIOD", position=str(len(_DIMENSIONS) + 1)
    )
    _concept_ref(time, "TIME_PERIOD")
    _representation(time, None, "ObservationalTimePeriod")
    group = _el(components, "str:Group", id="Group")
    for ident, _ in _DIMENSIONS[1:]:
        _el(
            _el(_el(group, "str:GroupDimension"), "str:DimensionReference"),
            "Ref",
            id=ident,
        )
    attrs = _el(components, "str:AttributeList", id="AttributeDescriptor")
    for ident, status, coded, level in _ATTRIBUTES:
        attr = _el(attrs, "str:Attribute", id=ident, assignmentStatus=status)
        _concept_ref(attr, ident)
        _representation(attr, coded)
        relation = _el(attr, "str:AttributeRelationship")
        if level == "obs":
            _el(_el(relation, "str:PrimaryMeasure"), "Ref", id="OBS_VALUE")
            continue
        for dim_id, _ in _DIMENSIONS if level == "series" else _DIMENSIONS[1:]:
            _el(_el(relation, "str:Dimension"), "Ref", id=dim_id)
    measures = _el(components, "str:MeasureList", id="MeasureDescriptor")
    measure = _el(measures, "str:PrimaryMeasure", id="OBS_VALUE")
    _concept_ref(measure, "OBS_VALUE")
    _representation(measure, None)


def _xml_text(root: ET.Element) -> bytes:
    """
    This function serialises a message on one line, with an XML declaration.

    Args:
        root (ET.Element): The message.

    Returns:
        bytes: UTF-8 XML.
    """
    data: bytes = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    return data


def dataflows() -> bytes:
    """
    This function builds the ``dataflow/ECB`` answer.

    Returns:
        bytes: The structure message.
    """
    root, structures = _message("IREF000001")
    flows = _el(structures, "str:Dataflows")
    for flow, name, dsd in _FLOWS:
        _dataflow(flows, flow, name, dsd)
    return _xml_text(root)


def structure_exr(*, descendants: bool) -> bytes:
    """
    This function builds the ``dataflow/ECB/EXR/latest`` answer.

    Args:
        descendants (bool): With code lists and concepts (``descendants``)
            or without (``children``).

    Returns:
        bytes: The structure message.
    """
    root, structures = _message("IREF000003" if descendants else "IREF000002")
    _dataflow(_el(structures, "str:Dataflows"), *_FLOWS[0])
    if descendants:
        codelists = _el(structures, "str:Codelists")
        for ident, codes in _CODELISTS.items():
            codelist = _named(
                codelists,
                "str:Codelist",
                f"{ident} (test)",
                **_maintainable("codelist.Codelist", ident),
            )
            for code, name in codes:
                _named(codelist, "str:Code", name, id=code)
        concepts = _el(structures, "str:Concepts")
        scheme = _named(
            concepts,
            "str:ConceptScheme",
            "Test concepts",
            **_maintainable("conceptscheme.ConceptScheme", "ECB_CONCEPTS"),
        )
        for ident, name in _CONCEPTS:
            _named(scheme, "str:Concept", name, id=ident)
    _data_structure(_el(structures, "str:DataStructures"))
    return _xml_text(root)


# --------------------------------------------------------------------------- #
# csvdata answers
# --------------------------------------------------------------------------- #
_EXR_COLUMNS = [
    "KEY",
    "FREQ",
    "CURRENCY",
    "CURRENCY_DENOM",
    "EXR_TYPE",
    "EXR_SUFFIX",
    "TIME_PERIOD",
    "OBS_VALUE",
    "OBS_STATUS",
    "OBS_CONF",
    "OBS_PRE_BREAK",
    "OBS_COM",
    "TIME_FORMAT",
    "BREAKS",
    "COLLECTION",
    "COMPILING_ORG",
    "DISS_ORG",
    "DOM_SER_IDS",
    "PUBL_ECB",
    "PUBL_MU",
    "PUBL_PUBLIC",
    "UNIT_INDEX_BASE",
    "COMPILATION",
    "COVERAGE",
    "DECIMALS",
    "NAT_TITLE",
    "SOURCE_AGENCY",
    "SOURCE_PUB",
    "TITLE",
    "TITLE_COMPL",
    "UNIT",
    "UNIT_MULT",
]

_TIME_FORMAT = {"A": "P1Y", "Q": "P3M", "M": "P1M", "D": "P1D"}


def _csv(columns: list[str], rows: list[dict[str, str]]) -> bytes:
    """
    This function writes a ``csvdata`` answer: LF line ends, quotes only where needed.

    Args:
        columns (list[str]): The header.
        rows (list[dict[str, str]]): The rows; missing cells are empty.

    Returns:
        bytes: UTF-8 CSV.
    """
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(columns)
    for row in rows:
        unknown = set(row) - set(columns)
        if unknown:
            msg = f"Unknown columns {sorted(unknown)}"
            raise ValueError(msg)
        writer.writerow([row.get(c, "") for c in columns])
    return buf.getvalue().encode("utf-8")


def _exr(
    freq: str, currency: str, period: str | None, value: str | None, **extra: str
) -> dict[str, str]:
    """
    This function returns one EXR row with made-up attributes.

    Args:
        freq (str): The frequency code.
        currency (str): The currency code.
        period (str | None): The period label (None: a series without data).
        value (str | None): The made-up value.
        **extra (str): Cells that differ from the defaults.

    Returns:
        dict[str, str]: The row.
    """
    row = {
        "KEY": f"EXR.{freq}.{currency}.EUR.SP00.A",
        "FREQ": freq,
        "CURRENCY": currency,
        "CURRENCY_DENOM": "EUR",
        "EXR_TYPE": "SP00",
        "EXR_SUFFIX": "A",
        "TIME_FORMAT": _TIME_FORMAT[freq],
        "COLLECTION": "A",
        "UNIT_INDEX_BASE": "" if freq == "A" else "99Q1=100",
        "DECIMALS": "2" if currency == "JPY" else "4",
        "SOURCE_AGENCY": "4F0",
        "TITLE": f"Test rate {currency}/EUR",
        "TITLE_COMPL": f"Test exchange rate, {currency} per EUR, made up",
        "UNIT": currency,
        "UNIT_MULT": "0",
    }
    if period is not None and value is not None:
        row |= {
            "TIME_PERIOD": period,
            "OBS_VALUE": value,
            "OBS_STATUS": "A",
            "OBS_CONF": "F",
        }
    return row | extra


def _exr_files() -> dict[str, bytes]:
    """
    This function builds the EXR answers.

    Returns:
        dict[str, bytes]: File name and contents.
    """
    files: dict[str, bytes] = {}
    daily = [
        ("2026-10-30", "1.2345"),
        ("2026-11-02", "1.2381"),
        ("2026-11-03", "1.2297"),
    ]
    files["exr_daily.csv"] = _csv(
        _EXR_COLUMNS, [_exr("D", "USD", p, v) for p, v in daily]
    )
    files["exr_updated.csv"] = _csv(
        [*_EXR_COLUMNS, "ACTION"],
        [_exr("D", "USD", p, v, ACTION="Replace") for p, v in daily[1:]],
    )
    quarters = ["2024-Q3", "2024-Q4", "2025-Q1", "2025-Q2", "2025-Q3", "2025-Q4"]
    jpy = [
        "151.2345678901234",
        "152.3456789012345",
        "153.4567890123456",
        "154.5678901234567",
        "155.6789012345678",
        "156.7890123456789",
    ]
    usd = [
        "1.2012345678901",
        "1.2123456789012",
        "1.2234567890123",
        "1.2345678901234",
        "1.2456789012345",
        "1.2567890123456",
    ]
    multi = [
        _exr("A", "JPY", "2025", "153.98765432109876"),
        _exr("A", "USD", "2025", "1.2398765432101"),
        *(_exr("Q", "JPY", p, v) for p, v in zip(quarters, jpy, strict=True)),
        *(_exr("Q", "USD", p, v) for p, v in zip(quarters, usd, strict=True)),
    ]
    files["exr_multi.csv"] = _csv(_EXR_COLUMNS, multi)
    wildcard = [
        _exr(
            "M",
            "ARS",
            "2020-10",
            "95.4321098765432",
            OBS_CONF="",
            OBS_COM="Indicative (test)",
            DECIMALS="5",
        ),
        _exr("M", "AUD", "2026-10", "1.7123456789012345"),
        _exr("M", "BGN", "2025-12", "1.9876"),
        _exr("M", "BRL", "2026-10", "6.123456789012345"),
    ]
    files["exr_wildcard.csv"] = _csv(_EXR_COLUMNS, wildcard)
    nodata_columns = [
        c
        for c in _EXR_COLUMNS
        if c
        not in {
            "TIME_PERIOD",
            "OBS_VALUE",
            "OBS_STATUS",
            "OBS_CONF",
            "OBS_PRE_BREAK",
            "OBS_COM",
        }
    ]
    files["exr_nodata.csv"] = _csv(
        nodata_columns, [_exr("M", "USD", None, None), _exr("M", "JPY", None, None)]
    )
    return files


def _other_files() -> dict[str, bytes]:
    """
    This function builds the ICP, FM, ILM and SAFE answers.

    Returns:
        dict[str, bytes]: File name and contents.
    """
    files: dict[str, bytes] = {}
    icp_columns = [
        "KEY",
        "FREQ",
        "REF_AREA",
        "ADJUSTMENT",
        "ICP_ITEM",
        "STS_INSTITUTION",
        "ICP_SUFFIX",
        "TIME_PERIOD",
        "OBS_VALUE",
        "OBS_STATUS",
        "OBS_CONF",
        "OBS_PRE_BREAK",
        "OBS_COM",
        "TIME_FORMAT",
        "BREAKS",
        "COLLECTION",
        "COMPILING_ORG",
        "DATA_COMP",
        "DISS_ORG",
        "DOM_SER_IDS",
        "PUBL_ECB",
        "PUBL_MU",
        "PUBL_PUBLIC",
        "UNIT_INDEX_BASE",
        "COMPILATION",
        "COVERAGE",
        "DECIMALS",
        "SOURCE_AGENCY",
        "TITLE",
        "TITLE_COMPL",
        "UNIT",
        "UNIT_MULT",
    ]
    icp_key = {
        "KEY": "ICP.M.U2.N.000000.4.ANR", "FREQ": "M", "REF_AREA": "U2", "ADJUSTMENT": "N",
        "ICP_ITEM": "000000", "STS_INSTITUTION": "4", "ICP_SUFFIX": "ANR", "OBS_CONF": "F",
        "TIME_FORMAT": "P1M", "COLLECTION": "A", "DOM_SER_IDS": "TEST.M.ICP.1", "DECIMALS": "1",
        "TITLE": "Test price index", "TITLE_COMPL": "Test area - test price index, annual rate of change, made up",
        "UNIT": "PCCH", "UNIT_MULT": "0",
    }  # fmt: skip
    comment = (
        "Made-up comment for the tests, with commas, a non-breaking\u00a0space "
        "and two  spaces, inside quotes."
    )
    files["icp_monthly.csv"] = _csv(
        icp_columns,
        [
            icp_key | {"TIME_PERIOD": "2025-10", "OBS_VALUE": "3.4", "OBS_STATUS": "E"},
            icp_key
            | {
                "TIME_PERIOD": "2025-11",
                "OBS_VALUE": "3.1",
                "OBS_STATUS": "A",
                "OBS_COM": comment,
            },
            icp_key | {"TIME_PERIOD": "2025-12", "OBS_VALUE": "2.8", "OBS_STATUS": "A"},
        ],
    )
    fm_columns = [
        "KEY",
        "FREQ",
        "REF_AREA",
        "CURRENCY",
        "PROVIDER_FM",
        "INSTRUMENT_FM",
        "PROVIDER_FM_ID",
        "DATA_TYPE_FM",
        "TIME_PERIOD",
        "OBS_VALUE",
        "OBS_STATUS",
        "OBS_CONF",
        "OBS_PRE_BREAK",
        "OBS_COM",
        "TIME_FORMAT",
        "BREAKS",
        "COLLECTION",
        "COMPILING_ORG",
        "DISS_ORG",
        "DOM_SER_IDS",
        "FM_CONTRACT_TIME",
        "FM_COUPON_RATE",
        "FM_IDENTIFIER",
        "FM_LOT_SIZE",
        "FM_MATURITY",
        "FM_OUTS_AMOUNT",
        "FM_PUT_CALL",
        "FM_STRIKE_PRICE",
        "PUBL_MU",
        "PUBL_PUBLIC",
        "UNIT_INDEX_BASE",
        "COMPILATION",
        "COVERAGE",
        "DECIMALS",
        "SOURCE_AGENCY",
        "SOURCE_PUB",
        "TITLE",
        "TITLE_COMPL",
        "UNIT",
        "UNIT_MULT",
    ]
    fm_key = {
        "KEY": "FM.B.U2.EUR.4F.KR.MRR_FR.LEV", "FREQ": "B", "REF_AREA": "U2", "CURRENCY": "EUR",
        "PROVIDER_FM": "4F", "INSTRUMENT_FM": "KR", "PROVIDER_FM_ID": "MRR_FR", "DATA_TYPE_FM": "LEV",
        "OBS_STATUS": "A", "OBS_CONF": "F", "TIME_FORMAT": "P1D", "COLLECTION": "E",
        "COMPILING_ORG": "4F0", "DECIMALS": "7", "TITLE": "Test policy rate - level",
        "TITLE_COMPL": "Test area - test policy rate, level, made up", "UNIT": "PCPA", "UNIT_MULT": "0",
    }  # fmt: skip
    files["fm_business.csv"] = _csv(
        fm_columns,
        [
            fm_key | {"TIME_PERIOD": "2026-06-17", "OBS_VALUE": "3.15"},
            fm_key | {"TIME_PERIOD": "2026-09-16", "OBS_VALUE": "3.4"},
        ],
    )
    ilm_columns = [
        "KEY",
        "FREQ",
        "REF_AREA",
        "BS_REP_SECTOR",
        "BS_ITEM",
        "COUNT_AREA",
        "CURRENCY_TRANS",
        "TIME_PERIOD",
        "OBS_VALUE",
        "OBS_STATUS",
        "OBS_CONF",
        "OBS_PRE_BREAK",
        "OBS_COM",
        "TIME_FORMAT",
        "BREAKS",
        "COLLECTION",
        "COMPILING_ORG",
        "DISS_ORG",
        "PUBL_ECB",
        "PUBL_MU",
        "PUBL_PUBLIC",
        "AGG_EQUN",
        "COMPILATION",
        "COVERAGE",
        "DECIMALS",
        "SOURCE_AGENCY",
        "TITLE",
        "TITLE_COMPL",
        "UNIT",
        "UNIT_MULT",
    ]
    ilm_key = {
        "KEY": "ILM.W.U2.C.T000000.Z5.Z01", "FREQ": "W", "REF_AREA": "U2", "BS_REP_SECTOR": "C",
        "BS_ITEM": "T000000", "COUNT_AREA": "Z5", "CURRENCY_TRANS": "Z01", "OBS_STATUS": "A",
        "OBS_CONF": "F", "TIME_FORMAT": "P7D", "COLLECTION": "E", "DECIMALS": "0",
        "TITLE": "Test balance sheet total", "TITLE_COMPL": "Test area, test sector - balance sheet total, made up",
        "UNIT": "EUR", "UNIT_MULT": "6",
    }  # fmt: skip
    files["ilm_weekly.csv"] = _csv(
        ilm_columns,
        [
            ilm_key | {"TIME_PERIOD": "2026-W43", "OBS_VALUE": "4321987"},
            ilm_key | {"TIME_PERIOD": "2026-W44", "OBS_VALUE": "4330456"},
        ],
    )
    safe_columns = [
        "KEY",
        "FREQ",
        "REF_AREA",
        "FIRM_SIZE",
        "FIRM_SECTOR",
        "FIRM_TURNOVER",
        "FIRM_AGE",
        "FIRM_OWNERSHIP",
        "SAFE_QUESTION",
        "SAFE_ITEM",
        "SAFE_ANSWER",
        "SAFE_FILTER",
        "SAFE_DENOM",
        "TIME_PERIOD",
        "OBS_VALUE",
    ]
    safe_rows = []
    for answer, value in (("L1", "1.2345"), ("L10", "8.7654"), ("L2", "0.4321")):
        codes = ["H", "U2", "SME", "A", "0", "0", "0", "Q0B", "N8", answer, "AL", "WP"]
        safe_rows.append(
            dict(
                zip(
                    safe_columns,
                    ["SAFE." + ".".join(codes), *codes, "2026-S1", value],
                    strict=True,
                )
            )
        )
    files["safe_halfyear.csv"] = _csv(safe_columns, safe_rows)
    return files


def build() -> dict[str, bytes]:
    """
    This function builds every synthetic fixture.

    Returns:
        dict[str, bytes]: File name and contents.
    """
    return {
        "dataflows.xml": dataflows(),
        "structure_exr.xml": structure_exr(descendants=True),
        "structure_exr_children.xml": structure_exr(descendants=False),
        **_exr_files(),
        **_other_files(),
    }


def main() -> None:
    """This function writes the synthetic fixtures next to this script."""
    for name, data in build().items():
        (HERE / name).write_bytes(data)


if __name__ == "__main__":
    main()
