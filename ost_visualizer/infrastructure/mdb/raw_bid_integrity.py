from collections import Counter, deque
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from ...domain.dtos.raw_bid_data_dto import RawBidData, RawTable
from ...domain.entities.takeoff import (
    find_takeoff_parent_cycle_uids,
    find_takeoff_parent_page_mismatches,
)
from ..errors import cannot_export_invalid_takeoff_graph
from .reference_validation import is_present_uid
from .schema_contract import (
    BID_SECTIONS,
    BID_TAIL_SECTIONS,
    GLOBAL_SECTIONS,
    PAGE_SECTIONS,
)


def _shown_uid(uid: str) -> str:
    if not uid:
        return "<no UID>"
    return uid if uid.isascii() and uid.isdecimal() else "<not a number>"


@dataclass(frozen=True)
class RawBidRelationship:
    child_table: str
    child_column: str
    parent_table: str
    parent_column: str = "UID"
    required: bool = False


@dataclass(frozen=True)
class RawBidIntegrityIssue:
    table: str
    row_uid: str
    column: str
    missing_uid: str
    parent_table: str

    def format(self) -> str:
        return (
            f"{self.table}.UID={_shown_uid(self.row_uid)} {self.column} "
            f"refers to missing {self.parent_table}.UID"
        )


@dataclass(frozen=True)
class RawBidDuplicateUid:
    table: str
    uid: str
    count: int

    def format(self) -> str:
        return f"{self.table}.UID={_shown_uid(self.uid)} occurs {self.count} times"


@dataclass(frozen=True)
class RawBidMalformedUid:
    table: str
    row_uid: str
    column: str
    value: str

    def format(self) -> str:
        return (
            f"{self.table}.UID={_shown_uid(self.row_uid)} has malformed {self.column}"
        )


@dataclass(frozen=True)
class RawBidParentCycle:
    table: str
    uid: str

    def format(self) -> str:
        return (
            f"{self.table}.UID={_shown_uid(self.uid)} participates in a ParentUID cycle"
        )


@dataclass(frozen=True)
class RawBidTakeoffPageMismatch:
    table: str
    uid: str

    def format(self) -> str:
        return f"{self.table}.UID={_shown_uid(self.uid)} has a parent on another Page"


@dataclass(frozen=True)
class RawBidCardinalityIssue:
    table: str
    owner_table: str
    owner_uid: str
    count: int
    maximum: int

    def format(self) -> str:
        return (
            f"{self.table} has {self.count} rows for "
            f"{self.owner_table}.UID={_shown_uid(self.owner_uid)}; "
            f"expected at most {self.maximum}"
        )


RawBidGraphIssue = (
    RawBidDuplicateUid
    | RawBidMalformedUid
    | RawBidParentCycle
    | RawBidCardinalityIssue
    | RawBidTakeoffPageMismatch
)
RawBidFormattedIssue = RawBidIntegrityIssue | RawBidGraphIssue


@dataclass(frozen=True)
class TakeoffGraphResolution:
    fatal_issues: tuple[RawBidGraphIssue, ...] = ()
    missing_parent_roots: tuple[RawBidIntegrityIssue, ...] = ()
    dependent_descendants: tuple[RawBidIntegrityIssue, ...] = ()

    @property
    def skipped_count(self) -> int:
        return len(self.missing_parent_roots) + len(self.dependent_descendants)


BID_RELATIONSHIPS: tuple[RawBidRelationship, ...] = (
    RawBidRelationship("Bids", "BidProjectUID", "BidProjects"),
    RawBidRelationship("Bids", "OrigBidProjectUID", "BidProjects"),
    RawBidRelationship("Bids", "JobStatusUID", "JobStatuses"),
    RawBidRelationship("Bids", "EstimatorUID", "Employees"),
    RawBidRelationship("Bids", "PrManagerUID", "Employees"),
    RawBidRelationship("Bids", "JobSiteManagerUID", "Employees"),
    RawBidRelationship(
        "AffectDPCTypGroupViews", "BidTypGroupViewUID", "BidTypGroupViews"
    ),
    RawBidRelationship("AffectDPCTypGroupViews", "BidUID", "Bids"),
    RawBidRelationship("BidPlanRooms", "BidUID", "Bids"),
    RawBidRelationship("BidAreas", "BidUID", "Bids"),
    RawBidRelationship("BidAreas", "ParentUID", "BidAreas"),
    RawBidRelationship("BidTypAreas", "BidUID", "Bids"),
    RawBidRelationship("BidConditionFolders", "BidUID", "Bids"),
    RawBidRelationship("BidConditionFolders", "ParentUID", "BidConditionFolders"),
    RawBidRelationship("BidPageFolders", "BidUID", "Bids"),
    RawBidRelationship("BidPageFolders", "ParentUID", "BidPageFolders"),
    RawBidRelationship("BidSettings", "BidUID", "Bids"),
    RawBidRelationship("BidSettings", "BidPageSelectedUID", "BidPages"),
    RawBidRelationship("BidEmployees", "BidUID", "Bids"),
    RawBidRelationship("BidEmployees", "EmployeeUID", "Employees"),
    RawBidRelationship("BidEmployees", "PayClassUID", "PayClasses"),
    RawBidRelationship("BidLayers", "BidUID", "Bids"),
    RawBidRelationship("BidTypAreaCounts", "BidAreaUID", "BidAreas"),
    RawBidRelationship("BidTypAreaCounts", "BidTypAreaUID", "BidTypAreas"),
    RawBidRelationship("BidConditions", "BidUID", "Bids"),
    RawBidRelationship("BidConditions", "BidConditionFolderUID", "BidConditionFolders"),
    RawBidRelationship("BidConditions", "BidLayerUID", "BidLayers"),
    RawBidRelationship("BidConditions", "CdnTypeUID", "CdnTypes"),
    RawBidRelationship("BidConditionUser", "BidUID", "Bids"),
    RawBidRelationship("BidConditionUser", "ConditionUID", "BidConditions"),
    RawBidRelationship("BidDPCSubscribers", "BidUID", "Bids"),
    RawBidRelationship("BidDPCSubscribers", "BidEmployeeUID", "Employees"),
    RawBidRelationship("BidLaborActivity", "BidUID", "Bids"),
    RawBidRelationship("BidLaborActivity", "BidConditionUID", "BidConditions"),
    RawBidRelationship("BidLaborActivity", "BidLaborCostCodeUID", "BidLaborCostCodes"),
    RawBidRelationship("BidLaborCostCodes", "BidUID", "Bids"),
    RawBidRelationship("BidLaborCostCodes", "CostCodeUID", "CostCodes"),
    RawBidRelationship("BidLaborCostCodeTotals", "BidUID", "Bids"),
    RawBidRelationship("BidLaborCostCodeTotals", "BidPageUID", "BidPages"),
    RawBidRelationship("BidLaborCostCodeTotals", "BidAreaUID", "BidAreas"),
    RawBidRelationship(
        "BidLaborCostCodeTotals", "BidLaborCostCodeUID", "BidLaborCostCodes"
    ),
    RawBidRelationship("BidNotes", "BidUID", "Bids"),
    RawBidRelationship("BidPercents", "BidTimeCardStateUID", "BidTimeCardStates"),
    RawBidRelationship("BidPercents", "BidLaborCostCodeUID", "BidLaborCostCodes"),
    RawBidRelationship("BidPercents", "BidLaborActivityUID", "BidLaborActivity"),
    RawBidRelationship("BidPercents", "BidTakeoffUID", "BidTakeoffs"),
    RawBidRelationship("BidPercents", "BidPageUID", "BidPages"),
    RawBidRelationship("BidZones", "BidUID", "Bids"),
    RawBidRelationship("BidZones", "BidLayerUID", "BidLayers"),
    RawBidRelationship("BidTypGroupViews", "BidUID", "Bids"),
    RawBidRelationship("BidTypGroupViews", "BidPageUID", "BidPages"),
    RawBidRelationship("BidTypGroupViews", "BidConditionUID", "BidConditions"),
    RawBidRelationship("BidPages", "BidUID", "Bids"),
    RawBidRelationship("BidPages", "BidPageFolderUID", "BidPageFolders"),
    RawBidRelationship("BidPages", "MasterPageUID", "BidPages"),
    RawBidRelationship("BidTakeoffs", "BidUID", "Bids"),
    RawBidRelationship("BidTakeoffs", "BidPageUID", "BidPages", required=True),
    RawBidRelationship(
        "BidTakeoffs", "BidConditionUID", "BidConditions", required=True
    ),
    RawBidRelationship("BidTakeoffs", "BidZoneUID", "BidZones"),
    RawBidRelationship("BidTakeoffs", "BidAreaUID", "BidAreas"),
    RawBidRelationship("BidTakeoffs", "BidTypAreaUID", "BidTypAreas"),
    RawBidRelationship("BidTakeoffs", "ParentUID", "BidTakeoffs"),
    RawBidRelationship("BidTakeoffs", "TypGroupTakeoffUID", "BidTakeoffs"),
    RawBidRelationship("BidTakeoffs", "TypPageTakeoffUID", "BidTakeoffs"),
    RawBidRelationship("BidTakeoffs", "TypGroupMarkerUID", "BidTakeoffs"),
    RawBidRelationship("BidTakeoffTotals", "BidUID", "Bids"),
    RawBidRelationship("BidTakeoffTotals", "BidPageUID", "BidPages"),
    RawBidRelationship("BidTakeoffTotals", "BidZoneUID", "BidZones"),
    RawBidRelationship("BidTakeoffTotals", "BidAreaUID", "BidAreas"),
    RawBidRelationship("BidTakeoffTotals", "BidTypAreaUID", "BidTypAreas"),
    RawBidRelationship("BidTakeoffTotals", "BidConditionUID", "BidConditions"),
    RawBidRelationship("BidTimeCardStates", "BidUID", "Bids"),
    RawBidRelationship("BidTimeCards", "BidTimeCardStateUID", "BidTimeCardStates"),
    RawBidRelationship("BidTimeCards", "BidEmployeeUID", "BidEmployees"),
    RawBidRelationship("BidTimeCards", "BidAreaUID", "BidAreas"),
    RawBidRelationship("BidTimeCards", "BidTypicalAreaUID", "BidTypAreas"),
    RawBidRelationship("BidTimeCards", "BidLaborCostCodeUID", "BidLaborCostCodes"),
    RawBidRelationship("BidTransactionsHistory", "BidUID", "Bids"),
    RawBidRelationship("BidHighlights", "BidUID", "Bids"),
    RawBidRelationship("BidHighlights", "BidPageUID", "BidPages"),
    RawBidRelationship("BidHighlights", "BidLayerUID", "BidLayers"),
    RawBidRelationship("BidTexts", "BidUID", "Bids"),
    RawBidRelationship("BidTexts", "BidPageUID", "BidPages"),
    RawBidRelationship("BidTexts", "BidLayerUID", "BidLayers"),
    RawBidRelationship("BidDimensions", "BidUID", "Bids"),
    RawBidRelationship("BidDimensions", "BidPageUID", "BidPages"),
    RawBidRelationship("BidDimensions", "BidTakeoffFromUID", "BidTakeoffs"),
    RawBidRelationship("BidDimensions", "BidTakeoffToUID", "BidTakeoffs"),
    RawBidRelationship("BidArrows", "BidUID", "Bids"),
    RawBidRelationship("BidArrows", "BidPageUID", "BidPages"),
    RawBidRelationship("BidArrows", "BidTakeoffFromUID", "BidTakeoffs"),
    RawBidRelationship("BidArrows", "BidTakeoffToUID", "BidTakeoffs"),
    RawBidRelationship("BidALines", "BidUID", "Bids"),
    RawBidRelationship("BidALines", "BidPageUID", "BidPages"),
    RawBidRelationship("BidALines", "BidTakeoffFromUID", "BidTakeoffs"),
    RawBidRelationship("BidALines", "BidTakeoffToUID", "BidTakeoffs"),
    RawBidRelationship("BidCallOuts", "BidUID", "Bids"),
    RawBidRelationship("BidCallOuts", "BidPageUID", "BidPages"),
    RawBidRelationship("BidCallOuts", "BidLayerUID", "BidLayers"),
    RawBidRelationship("BidAnnotationRects", "BidUID", "Bids"),
    RawBidRelationship("BidAnnotationRects", "BidPageUID", "BidPages"),
    RawBidRelationship("BidAnnotationRects", "BidLayerUID", "BidLayers"),
    RawBidRelationship("BidAnnotationOvals", "BidUID", "Bids"),
    RawBidRelationship("BidAnnotationOvals", "BidPageUID", "BidPages"),
    RawBidRelationship("BidAnnotationOvals", "BidLayerUID", "BidLayers"),
    RawBidRelationship("BidAnnotationPolygons", "BidUID", "Bids"),
    RawBidRelationship("BidAnnotationPolygons", "BidPageUID", "BidPages"),
    RawBidRelationship("BidAnnotationPolygons", "BidLayerUID", "BidLayers"),
    RawBidRelationship("BidAnnotationClouds", "BidUID", "Bids"),
    RawBidRelationship("BidAnnotationClouds", "BidPageUID", "BidPages"),
    RawBidRelationship("BidAnnotationClouds", "BidLayerUID", "BidLayers"),
    RawBidRelationship("BidAnnoInk", "BidUID", "Bids"),
    RawBidRelationship("BidAnnoInk", "BidPageUID", "BidPages"),
    RawBidRelationship("BidLegends", "BidUID", "Bids"),
    RawBidRelationship("BidLegends", "BidPageUID", "BidPages"),
    RawBidRelationship("BidPageSettings", "BidPageUID", "BidPages"),
    RawBidRelationship("BidPageSettings", "BidAreaUID", "BidAreas"),
    RawBidRelationship("BidPageSettings", "BidTypAreaUID", "BidTypAreas"),
    RawBidRelationship("BidAreaTranslations", "BidPageUID", "BidPages"),
    RawBidRelationship("BidAreaTranslations", "MasterAreaUID", "BidAreas"),
    RawBidRelationship("BidAreaTranslations", "TranslateAreaUID", "BidAreas"),
    RawBidRelationship("BidMarkedPages", "BidPageUID", "BidPages"),
    RawBidRelationship("BidComments", "BidUID", "Bids"),
    RawBidRelationship("BidComments", "BidPageUID", "BidPages"),
    RawBidRelationship("BidComments", "BidLayerUID", "BidLayers"),
    RawBidRelationship("BidComments", "ParentCommentUID", "BidComments"),
    RawBidRelationship("BidNamedViews", "BidUID", "Bids"),
    RawBidRelationship("BidNamedViews", "BidPageUID", "BidPages"),
    RawBidRelationship("BidHotLinks", "BidUID", "Bids"),
    RawBidRelationship("BidHotLinks", "BidPageUID", "BidPages"),
    RawBidRelationship("BidHotLinks", "BidPageViewUID", "BidNamedViews"),
    RawBidRelationship("BidHotLinks", "BidLayerUID", "BidLayers"),
    RawBidRelationship("BidTypicalGroupTotals", "BidUID", "Bids"),
    RawBidRelationship("BidTypicalGroupTotals", "BidPageUID", "BidPages"),
    RawBidRelationship("BidTypicalGroupTotals", "BidZoneUID", "BidZones"),
    RawBidRelationship("BidTypicalGroupTotals", "BidAreaUID", "BidAreas"),
    RawBidRelationship("BidTypicalGroupTotals", "BidConditionUID", "BidConditions"),
    RawBidRelationship("Boost", "BidUID", "Bids"),
    RawBidRelationship("Boost", "BidPageUID", "BidPages"),
    RawBidRelationship("DPCCalcFilter", "BidUID", "Bids"),
    RawBidRelationship("DPCCalcFilter", "BidPageUID", "BidPages"),
    RawBidRelationship("STSTransactionHistory", "BidUID", "Bids"),
    RawBidRelationship("Employees", "PayClassUID", "PayClasses"),
    RawBidRelationship("Employees", "AccessLevelUID", "AccessLevels"),
)
_RAW_TABLES = (
    "Bids",
    *tuple(BID_SECTIONS),
    "BidPages",
    *tuple(BID_TAIL_SECTIONS),
    *tuple(PAGE_SECTIONS),
    *tuple(GLOBAL_SECTIONS),
)
_RAW_TABLE_SET = set(_RAW_TABLES)
_GLOBAL_TABLE_SET = set(GLOBAL_SECTIONS)
_IMPORT_RECONCILED_OPTIONAL_MASTER_REFERENCES = frozenset(
    {
        ("Bids", "JobStatusUID"),
        ("Bids", "EstimatorUID"),
        ("Bids", "PrManagerUID"),
        ("Bids", "JobSiteManagerUID"),
    }
)
RAW_BID_RELATIONSHIPS: tuple[RawBidRelationship, ...] = tuple(
    relationship
    for relationship in BID_RELATIONSHIPS
    if relationship.child_table in _RAW_TABLE_SET
    and relationship.parent_table in _RAW_TABLE_SET
    and (
        relationship.child_table,
        relationship.child_column,
    )
    not in _IMPORT_RECONCILED_OPTIONAL_MASTER_REFERENCES
)
_TAKEOFF_GRAPH_REFERENCES = {("BidTakeoffs", "ParentUID")}
_NULL_REFERENCE_UID = "0"
_ANNOTATION_TAKEOFF_REFERENCE_COLUMNS = {
    "BidDimensions": ("BidTakeoffFromUID", "BidTakeoffToUID"),
    "BidArrows": ("BidTakeoffFromUID", "BidTakeoffToUID"),
    "BidALines": ("BidTakeoffFromUID", "BidTakeoffToUID"),
}
_CLEARABLE_EXPORT_COLUMNS = {
    "BidSettings": ("BidPageSelectedUID",),
    "BidAreas": ("ParentUID",),
    "BidConditionFolders": ("ParentUID",),
    "BidPageFolders": ("ParentUID",),
    "BidConditions": ("BidConditionFolderUID", "BidLayerUID"),
    "BidZones": ("BidLayerUID",),
    "BidPages": ("BidPageFolderUID", "MasterPageUID"),
    "BidTakeoffs": (
        "BidZoneUID",
        "BidAreaUID",
        "BidTypAreaUID",
        "TypGroupTakeoffUID",
        "TypPageTakeoffUID",
        "TypGroupMarkerUID",
    ),
    **_ANNOTATION_TAKEOFF_REFERENCE_COLUMNS,
    "BidHighlights": ("BidLayerUID",),
    "BidTexts": ("BidLayerUID",),
    "BidCallOuts": ("BidLayerUID",),
    "BidAnnotationRects": ("BidLayerUID",),
    "BidAnnotationOvals": ("BidLayerUID",),
    "BidAnnotationPolygons": ("BidLayerUID",),
    "BidAnnotationClouds": ("BidLayerUID",),
    "BidPageSettings": ("BidAreaUID", "BidTypAreaUID"),
    "BidComments": ("BidLayerUID", "ParentCommentUID"),
    "BidHotLinks": ("BidPageViewUID", "BidLayerUID"),
}
_AUTHORITATIVE_BID_OWNED_UID_TABLES = frozenset(
    {
        "Bids",
        "BidAreas",
        "BidTypAreas",
        "BidConditionFolders",
        "BidPageFolders",
        "BidLayers",
        "BidConditions",
        "BidZones",
        "BidPages",
        "BidAnnotationClouds",
        "BidAnnotationOvals",
        "BidAnnotationPolygons",
        "BidAnnotationRects",
        "BidAnnoInk",
        "BidALines",
        "BidDimensions",
        "BidArrows",
        "BidTexts",
        "BidHighlights",
        "BidNamedViews",
        "BidHotLinks",
        "BidCallOuts",
        "BidComments",
    }
)


def clone_raw_bid_data(raw_data: RawBidData) -> RawBidData:
    return RawBidData(
        bid_row=dict(raw_data.bid_row),
        bid_tables={
            table: [dict(row) for row in rows]
            for table, rows in raw_data.bid_tables.items()
        },
        page_tables={
            table: [dict(row) for row in rows]
            for table, rows in raw_data.page_tables.items()
        },
        global_tables={
            table: [dict(row) for row in rows]
            for table, rows in raw_data.global_tables.items()
        },
    )


def raw_bid_table_rows(raw_data: RawBidData) -> dict[str, RawTable]:
    rows: dict[str, RawTable] = {table: [] for table in _RAW_TABLES}
    if raw_data.bid_row:
        rows["Bids"] = [raw_data.bid_row]
    for source in (raw_data.bid_tables, raw_data.page_tables, raw_data.global_tables):
        for table, table_rows in source.items():
            rows.setdefault(table, [])
            rows[table].extend(table_rows)
    return rows


def _present_uids(rows: Iterable[Mapping[str, str]], column: str) -> set[str]:
    return {
        str(row.get(column, ""))
        for row in rows
        if is_present_uid(str(row.get(column, "")))
    }


def validate_raw_bid_integrity(
    raw_data: RawBidData,
    relationships: Sequence[RawBidRelationship] = RAW_BID_RELATIONSHIPS,
) -> list[RawBidFormattedIssue]:
    rows_by_table = raw_bid_table_rows(raw_data)
    parent_uid_cache: dict[tuple[str, str], set[str]] = {}
    issues: list[RawBidFormattedIssue] = []
    for table in _RAW_TABLES:
        table_rows = rows_by_table.get(table, [])
        uid_counts: Counter[str] = Counter()
        if table in _AUTHORITATIVE_BID_OWNED_UID_TABLES:
            for row in table_rows:
                uid = str(row.get("UID", ""))
                if not uid.isascii() or not uid.isdecimal() or int(uid) <= 0:
                    issues.append(RawBidMalformedUid(table, uid, "UID", uid))
                    continue
                uid_counts[str(int(uid))] += 1
        else:
            uid_counts.update(
                str(row.get("UID", ""))
                for row in table_rows
                if is_present_uid(str(row.get("UID", "")))
            )
        issues.extend(
            RawBidDuplicateUid(table, uid, count)
            for uid, count in sorted(uid_counts.items())
            if count > 1
        )
    for table in ("BidAreas", "BidConditionFolders", "BidPageFolders"):
        parent_by_uid = {
            str(row.get("UID", "")): str(row.get("ParentUID", ""))
            for row in rows_by_table.get(table, [])
            if is_present_uid(str(row.get("UID", "")))
            and is_present_uid(str(row.get("ParentUID", "")))
        }
        issues.extend(
            RawBidParentCycle(table, uid)
            for uid in sorted(find_takeoff_parent_cycle_uids(parent_by_uid))
        )
    takeoff_rows = rows_by_table.get("BidTakeoffs", [])
    issues.extend(
        RawBidTakeoffPageMismatch("BidTakeoffs", uid)
        for uid in sorted(
            find_takeoff_parent_page_mismatches(
                {
                    str(row.get("UID", "")): str(row.get("ParentUID", ""))
                    for row in takeoff_rows
                },
                {
                    str(row.get("UID", "")): str(row.get("BidPageUID", ""))
                    for row in takeoff_rows
                },
            )
        )
    )
    settings_counts = Counter(
        str(row.get("BidUID", ""))
        for row in rows_by_table.get("BidSettings", [])
        if is_present_uid(str(row.get("BidUID", "")))
    )
    issues.extend(
        RawBidCardinalityIssue("BidSettings", "Bids", bid_uid, count, 1)
        for bid_uid, count in sorted(settings_counts.items())
        if count > 1
    )
    for relationship in relationships:
        child_rows = rows_by_table.get(relationship.child_table, [])
        if not child_rows:
            continue
        key = (relationship.parent_table, relationship.parent_column)
        if key not in parent_uid_cache:
            parent_uid_cache[key] = _present_uids(
                rows_by_table.get(relationship.parent_table, []),
                relationship.parent_column,
            )
        valid_parent_uids = parent_uid_cache[key]
        for row in child_rows:
            if relationship.child_column not in row:
                if relationship.required:
                    issues.append(
                        RawBidIntegrityIssue(
                            table=relationship.child_table,
                            row_uid=str(row.get("UID", "")),
                            column=relationship.child_column,
                            missing_uid="<missing>",
                            parent_table=relationship.parent_table,
                        )
                    )
                continue
            value = str(row.get(relationship.child_column, ""))
            if not is_present_uid(value):
                if relationship.required:
                    issues.append(
                        RawBidIntegrityIssue(
                            table=relationship.child_table,
                            row_uid=str(row.get("UID", "")),
                            column=relationship.child_column,
                            missing_uid="<missing>",
                            parent_table=relationship.parent_table,
                        )
                    )
                continue
            if value in valid_parent_uids:
                continue
            issues.append(
                RawBidIntegrityIssue(
                    table=relationship.child_table,
                    row_uid=str(row.get("UID", "")),
                    column=relationship.child_column,
                    missing_uid=value,
                    parent_table=relationship.parent_table,
                )
            )
    return issues


def format_integrity_issues(
    issues: Sequence[RawBidFormattedIssue],
    *,
    limit: int = 10,
) -> str:
    preview = "; ".join(issue.format() for issue in issues[:limit])
    if len(issues) > limit:
        preview += f"; +{len(issues) - limit} more"
    return preview


def resolve_takeoff_graph(raw_data: RawBidData) -> TakeoffGraphResolution:
    rows = raw_data.page_tables.get("BidTakeoffs", [])
    if not rows:
        return TakeoffGraphResolution()
    malformed: list[RawBidMalformedUid] = []
    rows_by_uid: dict[str, Mapping[str, str]] = {}
    duplicate_counts: dict[str, int] = {}
    for row in rows:
        uid = str(row.get("UID", ""))
        if not _is_valid_takeoff_uid(uid):
            malformed.append(RawBidMalformedUid("BidTakeoffs", uid, "UID", uid))
            continue
        if uid in rows_by_uid:
            duplicate_counts[uid] = duplicate_counts.get(uid, 1) + 1
        else:
            rows_by_uid[uid] = row
    duplicates = [
        RawBidDuplicateUid("BidTakeoffs", uid, count)
        for uid, count in sorted(duplicate_counts.items())
    ]
    if malformed or duplicates:
        return TakeoffGraphResolution(fatal_issues=tuple(malformed + duplicates))
    parent_by_uid: dict[str, str] = {}
    children_by_parent_uid: dict[str, list[str]] = {}
    for uid, row in rows_by_uid.items():
        parent_uid = str(row.get("ParentUID", ""))
        if not is_present_uid(parent_uid):
            continue
        if not _is_valid_takeoff_uid(parent_uid):
            malformed.append(
                RawBidMalformedUid("BidTakeoffs", uid, "ParentUID", parent_uid)
            )
            continue
        parent_by_uid[uid] = parent_uid
        children_by_parent_uid.setdefault(parent_uid, []).append(uid)
    if malformed:
        return TakeoffGraphResolution(fatal_issues=tuple(malformed))
    cycle_uids = sorted(find_takeoff_parent_cycle_uids(parent_by_uid))
    if cycle_uids:
        return TakeoffGraphResolution(
            fatal_issues=tuple(
                RawBidParentCycle("BidTakeoffs", uid) for uid in cycle_uids
            )
        )
    missing_parent_roots = tuple(
        RawBidIntegrityIssue(
            table="BidTakeoffs",
            row_uid=uid,
            column="ParentUID",
            missing_uid=parent_uid,
            parent_table="BidTakeoffs",
        )
        for uid, parent_uid in parent_by_uid.items()
        if parent_uid not in rows_by_uid
    )
    invalid_uids = {issue.row_uid for issue in missing_parent_roots}
    pending = deque(issue.row_uid for issue in missing_parent_roots)
    dependent_descendants: list[RawBidIntegrityIssue] = []
    while pending:
        invalid_parent_uid = pending.popleft()
        for child_uid in children_by_parent_uid.get(invalid_parent_uid, []):
            if child_uid in invalid_uids:
                continue
            invalid_uids.add(child_uid)
            pending.append(child_uid)
            dependent_descendants.append(
                RawBidIntegrityIssue(
                    table="BidTakeoffs",
                    row_uid=child_uid,
                    column="ParentUID",
                    missing_uid=invalid_parent_uid,
                    parent_table="BidTakeoffs",
                )
            )
    if invalid_uids:
        raw_data.page_tables["BidTakeoffs"] = [
            row for row in rows if str(row["UID"]) not in invalid_uids
        ]
    return TakeoffGraphResolution(
        missing_parent_roots=missing_parent_roots,
        dependent_descendants=tuple(dependent_descendants),
    )


def _is_valid_takeoff_uid(value: str) -> bool:
    return value.isascii() and value.isdecimal() and int(value) > 0


def clear_missing_selected_page_references(
    raw_data: RawBidData,
) -> list[RawBidIntegrityIssue]:
    page_uids = _present_uids(raw_data.bid_tables.get("BidPages", []), "UID")
    cleared: list[RawBidIntegrityIssue] = []
    for row in raw_data.bid_tables.get("BidSettings", []):
        selected_uid = str(row.get("BidPageSelectedUID", ""))
        if (
            not is_present_uid(selected_uid)
            or selected_uid in page_uids
            or not selected_uid.isdecimal()
        ):
            continue
        cleared.append(
            RawBidIntegrityIssue(
                table="BidSettings",
                row_uid=str(row.get("UID", "")),
                column="BidPageSelectedUID",
                missing_uid=selected_uid,
                parent_table="BidPages",
            )
        )
        row["BidPageSelectedUID"] = _NULL_REFERENCE_UID
    return cleared


def clear_missing_annotation_takeoff_references(
    raw_data: RawBidData,
) -> list[RawBidIntegrityIssue]:
    takeoff_uids = _present_uids(raw_data.page_tables.get("BidTakeoffs", []), "UID")
    cleared: list[RawBidIntegrityIssue] = []
    for table, columns in _ANNOTATION_TAKEOFF_REFERENCE_COLUMNS.items():
        for row in raw_data.page_tables.get(table, []):
            for column in columns:
                takeoff_uid = str(row.get(column, ""))
                if (
                    not is_present_uid(takeoff_uid)
                    or takeoff_uid in takeoff_uids
                    or not takeoff_uid.isdecimal()
                ):
                    continue
                cleared.append(
                    RawBidIntegrityIssue(
                        table=table,
                        row_uid=str(row.get("UID", "")),
                        column=column,
                        missing_uid=takeoff_uid,
                        parent_table="BidTakeoffs",
                    )
                )
                row[column] = _NULL_REFERENCE_UID
    return cleared


def prepare_raw_bid_data_for_export(
    raw_data: RawBidData, cleared_links: Counter[str] | None = None
) -> RawBidData:
    prepared = clone_raw_bid_data(raw_data)
    while _prune_export_orphans(prepared):
        pass
    resolution = resolve_takeoff_graph(prepared)
    if resolution.fatal_issues:
        raise cannot_export_invalid_takeoff_graph(
            format_integrity_issues(resolution.fatal_issues)
        )
    cleared = _clear_missing_export_references(prepared)
    if cleared_links is not None:
        cleared_links.update(cleared)
    return prepared


def count_rows_left_out_of_export(
    raw_data: RawBidData, prepared: RawBidData
) -> dict[str, int]:
    exported_counts = {table: len(rows) for table, rows in prepared.bid_tables.items()}
    page_uids = _present_uids(prepared.bid_tables.get("BidPages", []), "UID")
    for table in PAGE_SECTIONS:
        exported_counts[table] = sum(
            str(row.get("BidPageUID", "")) in page_uids
            for row in prepared.page_tables.get(table, [])
        )
    left_out: dict[str, int] = {}
    for tables in (raw_data.bid_tables, raw_data.page_tables):
        for table, rows in tables.items():
            count = len(rows) - exported_counts.get(table, len(rows))
            if count:
                left_out[table] = count
    return left_out


def _clear_missing_export_references(raw_data: RawBidData) -> Counter[str]:
    cleared: Counter[str] = Counter()
    rows_by_table = raw_bid_table_rows(raw_data)
    page_uids = _present_uids(rows_by_table["BidPages"], "UID")
    for relationship in RAW_BID_RELATIONSHIPS:
        if not _is_clearable_for_export(relationship):
            continue
        parent_uids = _present_uids(
            rows_by_table[relationship.parent_table], relationship.parent_column
        )
        for row in rows_by_table[relationship.child_table]:
            uid = str(row.get(relationship.child_column, ""))
            if is_present_uid(uid) and uid not in parent_uids:
                row[relationship.child_column] = _NULL_REFERENCE_UID
                if (
                    relationship.child_table not in PAGE_SECTIONS
                    or str(row.get("BidPageUID", "")) in page_uids
                ):
                    cleared[relationship.parent_table] += 1
    return cleared


def _is_clearable_for_export(relationship: RawBidRelationship) -> bool:
    return relationship.child_column in _CLEARABLE_EXPORT_COLUMNS.get(
        relationship.child_table, ()
    )


def _prune_export_orphans(raw_data: RawBidData) -> bool:
    rows_by_table = raw_bid_table_rows(raw_data)
    parent_uid_cache = {
        (relationship.parent_table, relationship.parent_column): _present_uids(
            rows_by_table.get(relationship.parent_table, []),
            relationship.parent_column,
        )
        for relationship in RAW_BID_RELATIONSHIPS
    }
    pruned_any = False
    for table, rows in list(raw_data.bid_tables.items()):
        pruned_rows = _prune_rows(table, rows, parent_uid_cache)
        if len(pruned_rows) != len(rows):
            raw_data.bid_tables[table] = pruned_rows
            pruned_any = True
    for table, rows in list(raw_data.page_tables.items()):
        pruned_rows = _prune_rows(table, rows, parent_uid_cache)
        if len(pruned_rows) != len(rows):
            raw_data.page_tables[table] = pruned_rows
            pruned_any = True
    return pruned_any


def _prune_rows(
    table: str,
    rows: RawTable,
    parent_uid_cache: Mapping[tuple[str, str], set[str]],
) -> RawTable:
    if table not in _RAW_TABLE_SET or table in _GLOBAL_TABLE_SET:
        return rows
    table_relationships = [
        relationship
        for relationship in RAW_BID_RELATIONSHIPS
        if relationship.child_table == table
        and relationship.parent_table not in _GLOBAL_TABLE_SET
        and not _is_clearable_for_export(relationship)
        and (relationship.child_table, relationship.child_column)
        not in _TAKEOFF_GRAPH_REFERENCES
    ]
    if not table_relationships:
        return rows
    kept: RawTable = []
    for row in rows:
        keep = True
        for relationship in table_relationships:
            value = str(row.get(relationship.child_column, ""))
            if not is_present_uid(value):
                continue
            valid_parent_uids = parent_uid_cache.get(
                (relationship.parent_table, relationship.parent_column),
                set(),
            )
            if value not in valid_parent_uids:
                keep = False
                break
        if keep:
            kept.append(row)
    return kept
