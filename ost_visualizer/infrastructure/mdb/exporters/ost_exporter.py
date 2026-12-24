import contextlib
import logging
import os
import re
import tempfile
from collections import defaultdict
from dataclasses import dataclass
from xml.etree.ElementTree import Element, SubElement

from ....application.dtos.export_dto import (
    ExportErrorCode,
    ExportProgressCallback,
    ExportResultDto,
)
from ....application.interfaces.i_uom_service import IUOMService
from ....domain.dtos.raw_bid_data_dto import RawBidData
from ....domain.entities.area import UNASSIGNED_AREA_UID
from ....domain.entities.condition import Condition
from ....domain.services.file_error_reasons import describe_write_failure
from ....domain.services.uom_service import (
    ConditionQuantityRequest,
    convert_and_round_quantity,
    is_supported_condition_type,
    normalize_uoms_for_calculations,
)
from ....domain.utils.position import parse_position
from ....shared.texts import (
    EXPORT_SERVICE_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_EXPORT,
    EXPORT_SERVICE_MESSAGE_THE_FILE_COULD_NOT_BE_WRITTEN,
    EXPORT_SERVICE_MESSAGE_THE_FILE_COULD_NOT_BE_WRITTEN_REASON,
    OST_EXPORTER_LABEL_ANNOTATIONS,
    OST_EXPORTER_LABEL_AREAS,
    OST_EXPORTER_LABEL_CONDITION_FOLDERS,
    OST_EXPORTER_LABEL_CONDITIONS,
    OST_EXPORTER_LABEL_HOTLINKS,
    OST_EXPORTER_LABEL_LAYERS,
    OST_EXPORTER_LABEL_NAMED_VIEWS,
    OST_EXPORTER_LABEL_OTHER_RECORDS,
    OST_EXPORTER_LABEL_PAGE_FOLDERS,
    OST_EXPORTER_LABEL_PAGES,
    OST_EXPORTER_LABEL_TAKEOFFS,
    OST_EXPORTER_LABEL_TYPICAL_AREAS,
    OST_EXPORTER_LABEL_WRITING_OST,
    OST_EXPORTER_LABEL_ZONES,
    OST_EXPORTER_MESSAGE_CANNOT_EXPORT_OST_BECAUSE_SOME_DATA_HAS_INVALID,
    OST_EXPORTER_MESSAGE_ITEM_WAS_LEFT_OUT_OF_THE_FILE,
    OST_EXPORTER_MESSAGE_ITEMS_WERE_LEFT_OUT_OF_THE_FILE,
    OST_EXPORTER_MESSAGE_SOME_TEXTS_CONTAINED_CHARACTERS_THAT,
)
from ...parsers.ost_serializer import serialize_value
from ..components.constants import PAGE_ANNOTATION_TABLES
from ..raw_bid_integrity import (
    count_rows_left_out_of_export,
    format_integrity_issues,
    prepare_raw_bid_data_for_export,
    validate_raw_bid_integrity,
)
from ..schema_contract import (
    BID_SECTIONS as _BID_SECTIONS,
    BID_TAIL_SECTIONS as _BID_TAIL_SECTIONS,
    DATABASE_TO_OST_XML_COLUMN as _COLUMN_NAME_MAP,
    GLOBAL_SECTIONS as _GLOBAL_SECTIONS,
    PAGE_SECTIONS as _PAGE_SECTIONS,
    singular as _singular,
)

logger = logging.getLogger(__name__)
_PRIORITY_ATTRS = [
    "UID",
    "BidUID",
    "BidPageUID",
    "BidConditionUID",
    "BidLayerUID",
    "BidZoneUID",
    "BidAreaUID",
    "BidTypAreaUID",
    "AreaUID",
    "TypAreaUID",
    "ParentUID",
    "CdnTypeUID",
]
_BID_CONDITION_ATTR_ORDER = [
    "UID",
    "BidUID",
    "BidConditionFolderUID",
    "BidLayerUID",
    "CdnTypeUID",
    "ExternalID",
    "GUID",
    "RefNo",
    "Name",
    "Notes",
    "Type",
    "Shape",
    "Pattern",
    "ColorLine",
    "ColorFill",
    "Width",
    "Height",
    "Spacing",
    "Thickness",
    "Rise",
    "Run",
    "Depth",
    "UOM1",
    "UOM2",
    "UOM3",
    "RoundUp",
    "Backout",
    "DropRun",
    "DropValue",
    "Grid",
    "GridSize1",
    "GridSize2",
    "Gap",
    "Connect",
    "ConnectTolerance",
    "Trim",
    "Curve",
    "SnapToGrid",
    "SnapToLinear",
    "SnapToLinearTolerance",
    "ManualLength",
    "MatAmount",
    "LabAmount",
    "SubAmount",
    "DirectQuantity1",
    "DirectQuantity2",
    "DirectQuantity3",
    "FontName",
    "FontSize",
    "FontBold",
    "FontItalic",
    "DisplayDimension",
    "RoundQuantity",
    "Quantity1",
    "Quantity2",
    "Quantity3",
    "IsTemplate",
    "ExcelCell1",
    "ExcelCell2",
    "ExcelCell3",
    "IsCurvedSegment",
    "OpenExternalID",
    "DisplayGridWhileDrawing",
    "TypGroupUID",
    "ShowTakeoff",
    "DisplaySize",
    "DisplayName",
]
_BID_PAGE_ATTR_ORDER = [
    "UID",
    "BidUID",
    "BidPageFolderUID",
    "Name",
    "ImagePath",
    "OverlayImagePath",
    "Show",
    "RasterDrawMethod",
    "ScaleStyle",
    "IsCustomScale",
    "ScaleFactor1",
    "ScaleFactor2",
    "Scale",
    "Width",
    "Height",
    "ZoomFac",
    "CurrentX",
    "CurrentY",
    "FlipX",
    "FlipY",
    "Rotation",
    "DeskewRotation",
    "OverlayOffsetX",
    "OverlayOffsetY",
    "OverlayRotation",
    "MultiPageCount",
    "Index1",
    "Sequence",
    "Invert",
    "Bitonal",
    "DigitizerNX1",
    "DigitizerNY1",
    "DigitizerNX2",
    "DigitizerNY2",
    "DigitizerWidth",
    "DigitizerHeight",
    "DigitizerResX",
    "DigitizerResY",
    "WasSent",
    "MasterPageUID",
    "TypicalPageRepeats",
    "GUID",
    "OverlayRect",
    "OverlayResized",
    "DeskewRotationOverlay",
    "ZoomFlag",
    "SheetNo",
    "OCRState",
    "OCRUID",
]
_BID_LAYER_ATTR_ORDER = [
    "UID",
    "BidUID",
    "IsTemplate",
    "Name",
    "Show",
    "IsLocked",
    "Sequence",
]
_CDN_TYPE_ATTR_ORDER = ["UID", "Name", "ExpandState"]
_EMPLOYEE_ATTR_ORDER = [
    "UID",
    "PayClassUID",
    "AccessLevelUID",
    "EmployeeNo",
    "FirstName",
    "LastName",
    "EnableLogin",
    "LoginName",
    "Password",
    "Address1",
    "Address2",
    "City",
    "State",
    "Zip",
    "HomePhone",
    "MobilePhone",
    "EMail",
]
_PAY_CLASS_ATTR_ORDER = ["UID", "Name"]
_ACCESS_LEVEL_ATTR_ORDER = ["UID", "Description", "Privileges"]
_BID_SETTING_ATTR_ORDER = [
    "UID",
    "BidUID",
    "BidPageSelectedUID",
    "STSGUID",
    "STSServerName",
    "STSClientName",
]
_BID_CONDITION_FOLDER_ATTR_ORDER = [
    "UID",
    "BidUID",
    "ParentUID",
    "Name",
    "Description",
    "ExpandState",
]
_BID_AREA_ATTR_ORDER = [
    "UID",
    "BidUID",
    "ParentUID",
    "Name",
    "Sequence",
    "WasSent",
    "GUID",
]
_BID_PAGE_FOLDER_ATTR_ORDER = [
    "UID",
    "BidUID",
    "ParentUID",
    "Name",
    "Description",
    "WasSent",
    "GUID",
    "ExpandState",
]
_BID_ZONE_ATTR_ORDER = [
    "UID",
    "BidUID",
    "BidLayerUID",
    "ExternalID",
    "Name",
    "Notes",
    "Pattern",
    "ColorLine",
    "ColorFill",
    "Spacing",
    "IsNegativeValues",
    "Sequence",
    "GUID",
]
_BID_DIMENSION_ATTR_ORDER = [
    "UID",
    "BidUID",
    "BidPageUID",
    "BidTakeoffFromUID",
    "BidTakeoffToUID",
    "Position",
    "FontName",
    "FontColor",
    "FontSize",
    "FontBold",
    "FontItalic",
    "FontUnderline",
]
_BID_NAMED_VIEW_ATTR_ORDER = [
    "UID",
    "BidUID",
    "BidPageUID",
    "Name",
    "Position",
]
_BID_HOT_LINK_ATTR_ORDER = [
    "UID",
    "BidUID",
    "BidPageUID",
    "BidPageViewUID",
    "BidLayerUID",
    "Color",
    "Position",
]
_BID_ALINE_ATTR_ORDER = [
    "UID",
    "BidUID",
    "BidPageUID",
    "BidTakeoffFromUID",
    "BidTakeoffToUID",
    "Position",
    "Color",
    "Width",
]
_BID_TEXT_ATTR_ORDER = [
    "UID",
    "BidUID",
    "BidPageUID",
    "BidLayerUID",
    "Name",
    "FontName",
    "FontColor",
    "FontSize",
    "FontBold",
    "FontItalic",
    "FontUnderline",
    "TextAlign",
    "Position",
]
_BID_LEGEND_ATTR_ORDER = [
    "UID",
    "BidUID",
    "BidPageUID",
    "Position",
    "Rotation",
    "FontName",
    "FontColor",
    "FontSize",
    "FontBold",
    "FontItalic",
    "FontUnderline",
    "IsShowTotals",
    "MoveToCorner",
]
_BID_TAKEOFF_ATTR_ORDER = [
    "UID",
    "BidUID",
    "BidConditionUID",
    "BidZoneUID",
    "BidPageUID",
    "BidAreaUID",
    "BidTypAreaUID",
    "ParentUID",
    "No",
    "Quantity",
    "Count",
    "Rotation",
    "Position",
    "GridOffsetX",
    "GridOffsetY",
    "GridRotation",
    "IsNegativeQuantity",
    "FontName",
    "FontColor",
    "FontSize",
    "FontBold",
    "FontItalic",
    "FontUnderline",
    "TypGroupTakeoffUID",
    "TypPageTakeoffUID",
    "TakeoffModified",
    "TypGroupUID",
    "TypGroupMarkerUID",
    "FlipX",
    "FlipY",
    "GUID",
    "NameFontName",
    "NameFontColor",
    "NameFontSize",
    "NameFontBold",
    "NameFontItalic",
    "NameFontUnderline",
    "Curve",
]
_BID_ATTR_ORDER = [
    "UID",
    "BidProjectUID",
    "ParentBidUID",
    "OrigBidProjectUID",
    "OrigParentBidUID",
    "JobStatusUID",
    "EstimatorUID",
    "PrManagerUID",
    "JobSiteManagerUID",
    "SourceBidUID",
    "ExternalID",
    "QuickBidDB",
    "BidNo",
    "BidType",
    "JobID",
    "JobName",
    "ImageFolder",
    "Notes",
    "IsAccepted",
    "RecalcNeeded",
    "CreateDateTime",
    "ModDateTime",
    "PriceUsing",
    "PriceUsingDatabase",
    "PriceUsingWorksheet",
    "TakeoffIncrements",
    "HoursPerDay",
    "MeasureBase",
    "WeekStartDay",
    "QuantitiesInLegend",
    "JobSendRec",
    "ScaleStyle",
    "IsCustomScale",
    "ScaleFactor1",
    "ScaleFactor2",
    "PageScale",
    "PageWidth",
    "PageHeight",
    "LastReceiveDateTime",
    "LastSendDateTime",
    "DeliverEntireBid",
    "EstimatedDays",
    "Percent",
    "ProjectOver",
    "DPCMode",
    "IsDPCUpdated",
    "IgnoreBidAreas",
    "SendImageFiles",
    "HasSTSClash",
    "SRPending",
    "IsUnlocked",
    "FullBidSent",
    "TypicalType",
    "GUID",
    "BidDate",
    "CopyFromBidNO",
    "CopyTimestamp",
    "CoverSheetSelItemType",
    "CoverSheetSelItemUID",
    "LegendFlags",
    "IsCalculatedForSlope",
    "IsCalculatedForLaborCostCodeTotals",
]
_ZERO_DEFAULT_FIELDS = {
    "AreaUID",
    "TypAreaUID",
    "ParentUID",
    "BidProjectUID",
    "ParentBidUID",
    "OrigBidProjectUID",
    "OrigParentBidUID",
    "EstimatorUID",
    "PrManagerUID",
    "JobSiteManagerUID",
    "ExternalID",
    "OpenExternalID",
    "TypGroupUID",
    "BidZoneUID",
    "BidAreaUID",
    "BidTypAreaUID",
    "TypGroupTakeoffUID",
    "TypPageTakeoffUID",
    "TypGroupMarkerUID",
    "BidTakeoffFromUID",
    "BidTakeoffToUID",
    "MasterPageUID",
    "BidPageFolderUID",
    "BidConditionFolderUID",
    "CdnTypeUID",
    "BidLayerUID",
    "BidPageUID",
    "BidConditionUID",
    "BidUID",
    "JobStatusUID",
    "PayClassUID",
    "AccessLevelUID",
    "CoverSheetSelItemUID",
    "BidPageSelectedUID",
    "OCRUID",
    "OCRState",
}
_OMIT_IF_EMPTY_FIELDS = {
    "BFperLF",
    "ALState",
}
_OMIT_IF_EMPTY_BY_ELEMENT = {
    "BidNamedView": frozenset({"Color", "Origin"}),
}
_XML_NEWLINE = "\r\n"
_XML_FORBIDDEN_CHARACTERS = re.compile(
    "[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]"
)
_LEFT_OUT_KINDS = {
    "BidTakeoffs": OST_EXPORTER_LABEL_TAKEOFFS,
    **dict.fromkeys(PAGE_ANNOTATION_TABLES, OST_EXPORTER_LABEL_ANNOTATIONS),
    "BidConditions": OST_EXPORTER_LABEL_CONDITIONS,
    "BidConditionFolders": OST_EXPORTER_LABEL_CONDITION_FOLDERS,
    "BidPages": OST_EXPORTER_LABEL_PAGES,
    "BidPageFolders": OST_EXPORTER_LABEL_PAGE_FOLDERS,
    "BidLayers": OST_EXPORTER_LABEL_LAYERS,
    "BidAreas": OST_EXPORTER_LABEL_AREAS,
    "BidTypAreas": OST_EXPORTER_LABEL_TYPICAL_AREAS,
    "BidZones": OST_EXPORTER_LABEL_ZONES,
    "BidNamedViews": OST_EXPORTER_LABEL_NAMED_VIEWS,
    "BidHotLinks": OST_EXPORTER_LABEL_HOTLINKS,
}
_ALWAYS_SELF_CLOSE_CHILD = frozenset({"BidAreas", "BidTypAreas", "BidTypAreaCounts"})
_ATTR_ORDER_MAP: dict[str, list[str]] = {
    "BidCondition": _BID_CONDITION_ATTR_ORDER,
    "BidPage": _BID_PAGE_ATTR_ORDER,
    "BidTakeoff": _BID_TAKEOFF_ATTR_ORDER,
    "Bid": _BID_ATTR_ORDER,
    "BidLayer": _BID_LAYER_ATTR_ORDER,
    "CdnType": _CDN_TYPE_ATTR_ORDER,
    "Employee": _EMPLOYEE_ATTR_ORDER,
    "PayClass": _PAY_CLASS_ATTR_ORDER,
    "AccessLevel": _ACCESS_LEVEL_ATTR_ORDER,
    "BidSetting": _BID_SETTING_ATTR_ORDER,
    "BidConditionFolder": _BID_CONDITION_FOLDER_ATTR_ORDER,
    "BidArea": _BID_AREA_ATTR_ORDER,
    "BidPageFolder": _BID_PAGE_FOLDER_ATTR_ORDER,
    "BidZone": _BID_ZONE_ATTR_ORDER,
    "BidLegend": _BID_LEGEND_ATTR_ORDER,
    "BidNamedView": _BID_NAMED_VIEW_ATTR_ORDER,
    "BidHotLink": _BID_HOT_LINK_ATTR_ORDER,
    "BidDimension": _BID_DIMENSION_ATTR_ORDER,
    "BidALine": _BID_ALINE_ATTR_ORDER,
    "BidText": _BID_TEXT_ATTR_ORDER,
}


def _sort_attrs(attrs: dict[str, str], element_type: str = "") -> dict[str, str]:
    attr_order = _ATTR_ORDER_MAP.get(element_type, _PRIORITY_ATTRS)
    seen: set = set()
    ordered: dict[str, str] = {}
    for key in attr_order:
        if key in attrs:
            ordered[key] = attrs[key]
            seen.add(key)
    for key in sorted(attrs):
        if key not in seen:
            ordered[key] = attrs[key]
    return ordered


def _normalize_nulls(row: dict[str, str]) -> dict[str, str]:
    result = {}
    for key, value in row.items():
        if value == "NULL":
            result[key] = "0" if key in _ZERO_DEFAULT_FIELDS else ""
        elif value == "" and key in _ZERO_DEFAULT_FIELDS:
            result[key] = "0"
        else:
            result[key] = value
    return result


def _normalize_table_rows(tables: dict[str, list]) -> dict[str, list]:
    return {
        table_name: [_normalize_nulls(row) for row in rows]
        for table_name, rows in tables.items()
    }


def _normalize_condition_uoms_for_bid_system(
    bid_row: dict[str, str], bid_tables: dict[str, list]
) -> None:
    metric = int(bid_row.get("MeasureBase", "0") or "0") == 1
    for condition_row in bid_tables.get("BidConditions", []):
        calc_types = tuple(
            int(condition_row.get(f"Quantity{index}", "0") or "0")
            for index in range(1, 4)
        )
        uom_codes = tuple(
            int(condition_row.get(f"UOM{index}", "0") or "0") for index in range(1, 4)
        )
        normalized = normalize_uoms_for_calculations(calc_types, uom_codes, metric)
        for index, uom_code in enumerate(normalized, start=1):
            key = f"UOM{index}"
            if key in condition_row or calc_types[index - 1] != 0:
                condition_row[key] = str(uom_code)


def _filter_empty_attrs(row: dict[str, str], element_type: str = "") -> dict[str, str]:
    element_omit_fields = _OMIT_IF_EMPTY_BY_ELEMENT.get(element_type, frozenset())
    return {
        key: value
        for key, value in row.items()
        if not (
            (key in _OMIT_IF_EMPTY_FIELDS or key in element_omit_fields)
            and value in ("", "NULL")
        )
    }


def _normalize_column_names(row: dict[str, str]) -> dict[str, str]:
    return {_COLUMN_NAME_MAP.get(key, key): value for key, value in row.items()}


def _build_section(
    parent: Element,
    table_name: str,
    rows: list[dict[str, str]],
) -> None:
    container = SubElement(parent, table_name)
    item_tag = _singular(table_name)
    for row in rows:
        filtered_row = _filter_empty_attrs(row, item_tag)
        sorted_row = _sort_attrs(filtered_row, element_type=item_tag)
        SubElement(container, item_tag, sorted_row)
    if table_name in _ALWAYS_SELF_CLOSE_CHILD:
        SubElement(container, table_name)


def _group_by_key(
    rows: list[dict[str, str]], key: str
) -> dict[str, list[dict[str, str]]]:
    grouped: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in rows:
        grouped[row.get(key, "")].append(row)
    return grouped


def _accumulate_raw_quantities(
    area_totals: dict[tuple[str, str], list[float]],
    area_key: tuple[str, str],
    quantities: tuple[float, float, float],
) -> None:
    totals = area_totals.setdefault(area_key, [0.0, 0.0, 0.0])
    for index, quantity in enumerate(quantities):
        totals[index] += quantity


def _escape_xml_attr(text: str) -> str:
    if not text:
        return text
    text = text.replace("&", "&amp;")
    text = text.replace("'", "&apos;")
    text = text.replace("<", "&lt;")
    text = text.replace(">", "&gt;")
    text = text.replace('"', "&quot;")
    text = text.replace("\r", "&#xd;")
    return text.replace("\n", "&#xa;")


def _write_element(file_obj, elem: Element) -> None:
    attrs = []
    for key, value in elem.attrib.items():
        escaped_value = _escape_xml_attr(str(value))
        attrs.append(f'{key}="{escaped_value}"')
    attr_str = " " + " ".join(attrs) if attrs else ""
    children = list(elem)
    text = elem.text or ""
    if not children and not text.strip():
        file_obj.write(f"<{elem.tag}{attr_str}/>{_XML_NEWLINE}")
    elif not children:
        escaped_text = _escape_xml_attr(text)
        file_obj.write(
            f"<{elem.tag}{attr_str}>{escaped_text}</{elem.tag}>{_XML_NEWLINE}"
        )
    else:
        file_obj.write(f"<{elem.tag}{attr_str}>{_XML_NEWLINE}")
        for child in children:
            _write_element(file_obj, child)
        file_obj.write(f"</{elem.tag}>{_XML_NEWLINE}")


def _remove_characters_xml_forbids(root: Element) -> bool:
    removed = False
    for element in root.iter():
        for key, value in element.attrib.items():
            text = str(value)
            if _XML_FORBIDDEN_CHARACTERS.search(text):
                element.attrib[key] = _XML_FORBIDDEN_CHARACTERS.sub("", text)
                removed = True
    return removed


def _left_out_message(left_out: dict[str, int]) -> str:
    counts = dict.fromkeys(
        (*_LEFT_OUT_KINDS.values(), OST_EXPORTER_LABEL_OTHER_RECORDS), 0
    )
    for table, count in left_out.items():
        counts[_LEFT_OUT_KINDS.get(table, OST_EXPORTER_LABEL_OTHER_RECORDS)] += count
    kinds = ", ".join(f"{kind} ({count})" for kind, count in counts.items() if count)
    item_count = sum(left_out.values())
    if item_count == 1:
        return OST_EXPORTER_MESSAGE_ITEM_WAS_LEFT_OUT_OF_THE_FILE.format(kinds=kinds)
    return OST_EXPORTER_MESSAGE_ITEMS_WERE_LEFT_OUT_OF_THE_FILE.format(
        item_count=item_count, kinds=kinds
    )


def _invalid_references_result() -> ExportResultDto:
    return ExportResultDto(
        success=False,
        format_name="OST",
        error_message=OST_EXPORTER_MESSAGE_CANNOT_EXPORT_OST_BECAUSE_SOME_DATA_HAS_INVALID,
        error_code=ExportErrorCode.UNEXPECTED,
    )


def _log_rejected_export(output_path: str, error: ValueError) -> None:
    logger.error("OST export rejected for %s: %s", output_path, error)


@dataclass(frozen=True)
class _ConditionQuantityInputs:
    condition_type: int
    width: float
    depth: float
    rise: float
    run: float
    grid_size1: float
    grid_size2: float
    gap: float
    round_quantity: bool
    round_up: float
    calc_type1: int
    calc_type2: int
    calc_type3: int
    uom1: int
    uom2: int
    uom3: int
    height: float
    thickness: float


def _condition_props(condition_rows: list[dict[str, str]]) -> dict:
    condition_props = {}
    for cdn_row in condition_rows:
        cdn_uid = cdn_row.get("UID", "")
        condition_props[cdn_uid] = {
            "type": int(cdn_row.get("Type", "0") or "0"),
            "width": float(cdn_row.get("Width", "0") or "0"),
            "depth": float(cdn_row.get("Depth", "0") or "0"),
            "rise": float(cdn_row.get("Rise", "0") or "0"),
            "run": float(cdn_row.get("Run", "0") or "0"),
            "grid_size1": float(cdn_row.get("GridSize1", "0") or "0"),
            "grid_size2": float(cdn_row.get("GridSize2", "0") or "0"),
            "gap": float(cdn_row.get("Gap", "0") or "0"),
            "round_quantity": str(cdn_row.get("RoundQuantity", "0") or "0")
            in ("1", "True", "true"),
            "round_up": float(cdn_row.get("RoundUp", "0") or "0"),
        }
    return condition_props


def _condition_quantity_inputs(
    cdn_row: dict[str, str], props: dict
) -> _ConditionQuantityInputs:
    return _ConditionQuantityInputs(
        condition_type=props["type"],
        width=props["width"],
        depth=props["depth"],
        rise=props["rise"],
        run=props["run"],
        grid_size1=props["grid_size1"],
        grid_size2=props["grid_size2"],
        gap=props["gap"],
        round_quantity=props["round_quantity"],
        round_up=props["round_up"],
        calc_type1=int(cdn_row.get("Quantity1", "0") or "0"),
        calc_type2=int(cdn_row.get("Quantity2", "0") or "0"),
        calc_type3=int(cdn_row.get("Quantity3", "0") or "0"),
        uom1=int(cdn_row.get("UOM1", "0") or "0"),
        uom2=int(cdn_row.get("UOM2", "0") or "0"),
        uom3=int(cdn_row.get("UOM3", "0") or "0"),
        height=float(cdn_row.get("Height", "0") or "0"),
        thickness=float(cdn_row.get("Thickness", "0") or "0"),
    )


def _takeoff_area_key(takeoff: dict[str, str]) -> tuple[str, str]:
    return (
        takeoff.get("BidAreaUID", UNASSIGNED_AREA_UID) or UNASSIGNED_AREA_UID,
        takeoff.get("BidTypAreaUID", UNASSIGNED_AREA_UID) or UNASSIGNED_AREA_UID,
    )


def _takeoff_quantity_sign(takeoff: dict[str, str]) -> float:
    return (
        -1.0
        if str(takeoff.get("IsNegativeQuantity", "0")).lower() in {"1", "-1", "true"}
        else 1.0
    )


def _append_area_conditions(
    area_container: Element,
    area_totals: dict[tuple[str, str], list[float]],
    cdn_uid: str,
    inputs: _ConditionQuantityInputs,
    area_condition_uid: int,
) -> int:
    if not area_totals:
        area_totals[("0", "0")] = [0.0, 0.0, 0.0]
    ordered_area_totals = sorted(
        area_totals.items(),
        key=lambda item: (
            int(item[0][0] or "0"),
            int(item[0][1] or "0"),
        ),
    )
    area_condition_rows = []
    for (area_uid, typ_area_uid), totals in ordered_area_totals:
        converted_totals = (
            convert_and_round_quantity(
                totals[0],
                inputs.uom1,
                round_quantity=inputs.round_quantity,
                round_up=inputs.round_up,
            ),
            convert_and_round_quantity(
                totals[1],
                inputs.uom2,
                round_quantity=inputs.round_quantity,
                round_up=inputs.round_up,
            ),
            convert_and_round_quantity(
                totals[2],
                inputs.uom3,
                round_quantity=inputs.round_quantity,
                round_up=inputs.round_up,
            ),
        )
        area_condition = {
            "UID": str(area_condition_uid),
            "BidConditionUID": cdn_uid,
            "AreaUID": area_uid,
            "TypAreaUID": typ_area_uid,
            "Quantity1": serialize_value(converted_totals[0]),
            "Quantity2": serialize_value(converted_totals[1]),
            "Quantity3": serialize_value(converted_totals[2]),
        }
        sorted_area = _sort_attrs(area_condition, element_type="BidAreaCondition")
        area_condition_rows.append(sorted_area)
        area_condition_uid += 1
    for area_condition in reversed(area_condition_rows):
        SubElement(area_container, "BidAreaCondition", area_condition)
    return area_condition_uid


class OstExporter:
    def __init__(self, uom_service: IUOMService):
        self._uom_service = uom_service

    def export(
        self,
        raw_data: RawBidData,
        output_path: str,
        on_progress: ExportProgressCallback | None = None,
    ) -> ExportResultDto:
        source_data = raw_data
        try:
            try:
                raw_data = prepare_raw_bid_data_for_export(raw_data)
            except ValueError as exc:
                _log_rejected_export(output_path, exc)
                return _invalid_references_result()
            integrity_issues = validate_raw_bid_integrity(raw_data)
            if integrity_issues:
                logger.error(
                    "OST export rejected for %s: invalid database references: %s",
                    output_path,
                    format_integrity_issues(integrity_issues),
                )
                return _invalid_references_result()
            warnings = []
            left_out = count_rows_left_out_of_export(source_data, raw_data)
            if left_out:
                logger.warning(
                    "OST export to %s left out rows with missing references: %s",
                    output_path,
                    left_out,
                )
                warnings.append(_left_out_message(left_out))
            root = Element("XML_ROOT")
            SubElement(root, "OST", Version="3.2.0")
            bid_row = _normalize_column_names(_normalize_nulls(raw_data.bid_row))
            bid_tables = _normalize_table_rows(raw_data.bid_tables)
            page_tables = _normalize_table_rows(raw_data.page_tables)
            global_tables = _normalize_table_rows(raw_data.global_tables)
            _normalize_condition_uoms_for_bid_system(bid_row, bid_tables)
            if "ExternalID" not in bid_row or not bid_row["ExternalID"]:
                bid_row["ExternalID"] = "0"
            sorted_bid_row = _sort_attrs(bid_row, element_type="Bid")
            bid_elem = SubElement(root, "Bid", sorted_bid_row)
            self._build_bid_sections(bid_elem, bid_tables, page_tables)
            self._build_pages_section(bid_elem, bid_tables, page_tables)
            self._build_tail_sections(bid_elem, bid_tables)
            self._build_global_sections(root, bid_tables, global_tables, bid_row)
            if _remove_characters_xml_forbids(root):
                warnings.append(
                    OST_EXPORTER_MESSAGE_SOME_TEXTS_CONTAINED_CHARACTERS_THAT
                )
            if on_progress:
                on_progress(1, 1, OST_EXPORTER_LABEL_WRITING_OST)
            output_path = os.path.abspath(output_path)
            output_dir = os.path.dirname(output_path)
            fd, temp_path = tempfile.mkstemp(
                prefix=f".{os.path.basename(output_path)}.",
                suffix=".tmp",
                dir=output_dir,
                text=True,
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
                    _write_element(f, root)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(temp_path, output_path)
                temp_path = ""
            finally:
                if temp_path:
                    with contextlib.suppress(FileNotFoundError):
                        os.remove(temp_path)
            return ExportResultDto(
                success=True, format_name="OST", warnings=tuple(warnings)
            )
        except Exception as exc:
            logger.exception("Failed to export OST file to %s", output_path)
            return ExportResultDto(
                success=False,
                format_name="OST",
                error_message=(
                    describe_write_failure(
                        exc,
                        EXPORT_SERVICE_MESSAGE_THE_FILE_COULD_NOT_BE_WRITTEN_REASON,
                        EXPORT_SERVICE_MESSAGE_THE_FILE_COULD_NOT_BE_WRITTEN,
                    )
                    if isinstance(exc, OSError)
                    else EXPORT_SERVICE_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_EXPORT
                ),
                error_code=ExportErrorCode.UNEXPECTED,
            )

    def _build_bid_sections(
        self,
        bid_elem: Element,
        bid_tables: dict[str, list],
        page_tables: dict[str, list],
    ) -> None:
        for table_name in _BID_SECTIONS:
            rows = bid_tables.get(table_name, [])
            if table_name == "BidEmployees" and not rows:
                continue
            sorted_rows = self._sort_rows(table_name, rows)
            if table_name == "BidConditions":
                self._build_conditions_section(
                    bid_elem, sorted_rows, bid_tables, page_tables
                )
            else:
                _build_section(bid_elem, table_name, sorted_rows)

    def _sort_rows(
        self, table_name: str, rows: list[dict[str, str]]
    ) -> list[dict[str, str]]:
        if not rows:
            return rows
        rows_copy = list(rows)
        if table_name in ("BidLayers", "BidAreas", "BidPageFolders"):
            rows_copy.sort(key=lambda x: int(x.get("UID", 0)), reverse=True)
        elif table_name == "BidConditions":
            rows_copy.sort(key=lambda x: int(x.get("UID", 0)))
        elif table_name in (
            "BidTakeoffs",
            "BidHighlights",
            "BidALines",
            "BidArrows",
            "BidTexts",
            "BidCallOuts",
            "BidDimensions",
            "BidAnnotationRects",
            "BidAnnotationOvals",
            "BidAnnotationPolygons",
            "BidAnnotationClouds",
            "BidAnnoInk",
            "BidLegends",
            "BidComments",
        ):
            rows_copy.sort(key=lambda x: int(x.get("UID", 0)), reverse=True)
        elif table_name == "BidPages":
            rows_copy.sort(key=lambda x: float(x.get("Sequence") or 0))
        elif table_name == "BidPageSettings":
            rows_copy.sort(
                key=lambda x: (
                    int(x.get("BidAreaSelected", 0) or 0),
                    int(x.get("UID", 0) or 0),
                ),
                reverse=True,
            )
        elif table_name in ("BidNamedViews", "BidHotLinks"):
            rows_copy.sort(key=lambda x: int(x.get("UID", 0)), reverse=True)
        return rows_copy

    def _build_conditions_section(
        self,
        bid_elem: Element,
        condition_rows: list[dict[str, str]],
        bid_tables: dict[str, list],
        page_tables: dict[str, list],
    ) -> None:
        container = SubElement(bid_elem, "BidConditions")
        all_takeoffs = page_tables.get("BidTakeoffs", [])
        takeoffs_by_condition: dict[str, list[dict[str, str]]] = defaultdict(list)
        takeoffs_by_parent: dict[str, list[dict[str, str]]] = defaultdict(list)
        for _t in all_takeoffs:
            takeoffs_by_condition[_t.get("BidConditionUID", "")].append(_t)
            takeoffs_by_parent[_t.get("ParentUID", "")].append(_t)
        condition_props = _condition_props(condition_rows)
        area_condition_uid = 1
        for cdn_row in condition_rows:
            if "ExternalID" not in cdn_row or not cdn_row["ExternalID"]:
                cdn_row["ExternalID"] = "0"
            filtered_cdn = _filter_empty_attrs(cdn_row, "BidCondition")
            sorted_cdn = _sort_attrs(filtered_cdn, element_type="BidCondition")
            cdn_elem = SubElement(container, "BidCondition", sorted_cdn)
            cdn_uid = cdn_row.get("UID", "")
            inputs = _condition_quantity_inputs(cdn_row, condition_props[cdn_uid])
            condition_takeoffs = takeoffs_by_condition.get(cdn_uid, [])
            if condition_takeoffs and not is_supported_condition_type(
                inputs.condition_type
            ):
                logger.warning(
                    "Exporting condition %s with zero quantities: unsupported "
                    "condition type %s",
                    cdn_uid,
                    inputs.condition_type,
                )
                condition_takeoffs = []
            area_container = SubElement(cdn_elem, "BidAreaConditions")
            area_totals: dict[tuple[str, str], list[float]] = {}
            if condition_takeoffs:
                self._accumulate_condition_area_totals(
                    area_totals,
                    condition_takeoffs,
                    inputs,
                    takeoffs_by_parent,
                    condition_props,
                )
            area_condition_uid = _append_area_conditions(
                area_container, area_totals, cdn_uid, inputs, area_condition_uid
            )

    def _accumulate_condition_area_totals(
        self,
        area_totals: dict[tuple[str, str], list[float]],
        condition_takeoffs: list[dict[str, str]],
        inputs: _ConditionQuantityInputs,
        takeoffs_by_parent: dict[str, list[dict[str, str]]],
        condition_props: dict,
    ) -> None:
        if inputs.condition_type == Condition.TYPE_AREA:
            main_takeoffs = [
                t for t in condition_takeoffs if (t.get("ParentUID", "0") or "0") == "0"
            ]
            for takeoff in main_takeoffs:
                area_key = _takeoff_area_key(takeoff)
                q1, q2, q3 = self._area_takeoff_quantities(
                    takeoff, inputs, takeoffs_by_parent, condition_props
                )
                sign = _takeoff_quantity_sign(takeoff)
                _accumulate_raw_quantities(
                    area_totals,
                    area_key,
                    (q1 * sign, q2 * sign, q3 * sign),
                )
        else:
            for takeoff in condition_takeoffs:
                area_key = _takeoff_area_key(takeoff)
                q1, q2, q3 = self._non_area_takeoff_quantities(takeoff, inputs)
                sign = _takeoff_quantity_sign(takeoff)
                _accumulate_raw_quantities(
                    area_totals,
                    area_key,
                    (q1 * sign, q2 * sign, q3 * sign),
                )

    def _area_takeoff_quantities(
        self,
        takeoff: dict[str, str],
        inputs: _ConditionQuantityInputs,
        takeoffs_by_parent: dict[str, list[dict[str, str]]],
        condition_props: dict,
    ):
        position = parse_position(takeoff.get("Position", ""))
        takeoff_uid = takeoff.get("UID", "")
        children = takeoffs_by_parent.get(takeoff_uid, [])
        hole_positions = []
        att_footprint = 0.0
        att_perimeter = 0.0
        for child in children:
            child_cdn_uid = child.get("BidConditionUID", "")
            child_props = condition_props.get(child_cdn_uid, {})
            if child_props.get("type") == Condition.TYPE_AREA:
                child_pos = parse_position(child.get("Position", ""))
                if child_pos:
                    hole_positions.append(child_pos)
            if child_props.get("type") == Condition.TYPE_ATTACHMENT:
                w = child_props.get("width", 0.0)
                d = child_props.get("depth", 0.0)
                att_footprint += w * d
                att_perimeter += 2.0 * (w + d)
        return self._uom_service.calculate_condition_quantities(
            ConditionQuantityRequest(
                condition_type=inputs.condition_type,
                calc_type1=inputs.calc_type1,
                calc_type2=inputs.calc_type2,
                calc_type3=inputs.calc_type3,
                uom1=0,
                uom2=0,
                uom3=0,
                width=inputs.width,
                height=inputs.height,
                depth=inputs.depth,
                thickness=inputs.thickness,
                position=position,
                hole_positions=hole_positions or None,
                attachment_footprint=att_footprint,
                attachment_perimeter=att_perimeter,
                rise=inputs.rise,
                run=inputs.run,
                grid_size1=inputs.grid_size1,
                grid_size2=inputs.grid_size2,
                gap=inputs.gap,
                round_quantity=False,
                round_up=0.0,
            )
        )

    def _non_area_takeoff_quantities(
        self, takeoff: dict[str, str], inputs: _ConditionQuantityInputs
    ):
        position = parse_position(takeoff.get("Position", ""))
        return self._uom_service.calculate_condition_quantities(
            ConditionQuantityRequest(
                condition_type=inputs.condition_type,
                calc_type1=inputs.calc_type1,
                calc_type2=inputs.calc_type2,
                calc_type3=inputs.calc_type3,
                uom1=0,
                uom2=0,
                uom3=0,
                width=inputs.width,
                height=inputs.height,
                depth=inputs.depth,
                thickness=inputs.thickness,
                position=position,
                rise=inputs.rise,
                run=inputs.run,
                grid_size1=inputs.grid_size1,
                grid_size2=inputs.grid_size2,
                gap=inputs.gap,
                curve=int(takeoff.get("Curve", "-1") or "-1"),
                round_quantity=False,
                round_up=0.0,
            )
        )

    def _build_pages_section(
        self,
        bid_elem: Element,
        bid_tables: dict[str, list],
        page_tables: dict[str, list],
    ) -> None:
        pages_container = SubElement(bid_elem, "BidPages")
        page_rows = bid_tables.get("BidPages", [])
        page_rows = self._sort_rows("BidPages", page_rows)
        grouped_page_data: dict[str, dict[str, list]] = {}
        for table_name in _PAGE_SECTIONS:
            rows = page_tables.get(table_name, [])
            by_page = _group_by_key(rows, "BidPageUID")
            for page_uid, page_rows_for_table in by_page.items():
                grouped_page_data.setdefault(page_uid, {})[table_name] = (
                    self._sort_rows(table_name, page_rows_for_table)
                )
        for page_row in page_rows:
            filtered_page = _filter_empty_attrs(page_row, "BidPage")
            sorted_page = _sort_attrs(filtered_page, element_type="BidPage")
            page_uid = page_row.get("UID", "")
            page_elem = SubElement(pages_container, "BidPage", sorted_page)
            page_data = grouped_page_data.get(page_uid, {})
            for table_name in _PAGE_SECTIONS:
                rows = page_data.get(table_name, [])
                _build_section(page_elem, table_name, rows)

    def _build_tail_sections(
        self, bid_elem: Element, bid_tables: dict[str, list]
    ) -> None:
        for table_name in _BID_TAIL_SECTIONS:
            rows = bid_tables.get(table_name, [])
            sorted_rows = self._sort_rows(table_name, rows)
            _build_section(bid_elem, table_name, sorted_rows)

    def _build_global_sections(
        self,
        root: Element,
        bid_tables: dict[str, list],
        global_tables: dict[str, list],
        bid_row: dict[str, str],
    ) -> None:
        job_status_uid = bid_row.get("JobStatusUID", "")
        condition_rows = bid_tables.get("BidConditions", [])
        bid_employee_rows = bid_tables.get("BidEmployees", [])
        used_cdn_types = {
            c.get("CdnTypeUID") for c in condition_rows if c.get("CdnTypeUID")
        }
        used_employee_uids = {
            uid
            for uid in (
                bid_row.get("EstimatorUID", ""),
                bid_row.get("PrManagerUID", ""),
                bid_row.get("JobSiteManagerUID", ""),
            )
            if uid and uid != "0"
        }
        used_employee_uids.update(
            row.get("EmployeeUID", "")
            for row in bid_employee_rows
            if row.get("EmployeeUID") and row.get("EmployeeUID") != "0"
        )
        employee_rows = [
            row
            for row in global_tables.get("Employees", [])
            if row.get("UID") in used_employee_uids
        ]
        used_pay_class_uids = {
            row.get("PayClassUID", "")
            for row in employee_rows + bid_employee_rows
            if row.get("PayClassUID") and row.get("PayClassUID") != "0"
        }
        used_access_level_uids = {
            row.get("AccessLevelUID", "")
            for row in employee_rows
            if row.get("AccessLevelUID") and row.get("AccessLevelUID") != "0"
        }
        for table_name in _GLOBAL_SECTIONS:
            rows = global_tables.get(table_name, [])
            if table_name == "Employees":
                rows = employee_rows
            elif table_name == "PayClasses":
                rows = [r for r in rows if r.get("UID") in used_pay_class_uids]
            elif table_name == "AccessLevels":
                rows = [r for r in rows if r.get("UID") in used_access_level_uids]
            elif table_name == "CdnTypes":
                rows = [r for r in rows if r.get("UID") in used_cdn_types]
            elif table_name == "JobStatuses":
                rows = [r for r in rows if r.get("UID") == job_status_uid]
            if rows:
                _build_section(root, table_name, rows)
