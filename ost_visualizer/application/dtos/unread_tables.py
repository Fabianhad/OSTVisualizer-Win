from __future__ import annotations

from typing import TYPE_CHECKING

from ...shared.texts import (
    UNREAD_TABLES_LABEL_ACCESS_LEVELS,
    UNREAD_TABLES_LABEL_ANNOTATIONS,
    UNREAD_TABLES_LABEL_AREAS,
    UNREAD_TABLES_LABEL_BID_DETAILS,
    UNREAD_TABLES_LABEL_BID_SETTINGS,
    UNREAD_TABLES_LABEL_COMPLETION_PERCENTAGES,
    UNREAD_TABLES_LABEL_CONDITION_DETAILS,
    UNREAD_TABLES_LABEL_CONDITION_FOLDERS,
    UNREAD_TABLES_LABEL_CONDITION_TYPES,
    UNREAD_TABLES_LABEL_CONDITIONS,
    UNREAD_TABLES_LABEL_COST_CODE_TOTALS,
    UNREAD_TABLES_LABEL_COST_CODES,
    UNREAD_TABLES_LABEL_DATABASE_SETTINGS,
    UNREAD_TABLES_LABEL_EMPLOYEES,
    UNREAD_TABLES_LABEL_HOTLINKS,
    UNREAD_TABLES_LABEL_JOB_STATUSES,
    UNREAD_TABLES_LABEL_LABOR_ACTIVITIES,
    UNREAD_TABLES_LABEL_LAYERS,
    UNREAD_TABLES_LABEL_LIST_OF_TABLES,
    UNREAD_TABLES_LABEL_MARKED_PAGES,
    UNREAD_TABLES_LABEL_NAMED_VIEWS,
    UNREAD_TABLES_LABEL_NOTES,
    UNREAD_TABLES_LABEL_OTHER_RECORDS,
    UNREAD_TABLES_LABEL_PAGE_FOLDERS,
    UNREAD_TABLES_LABEL_PAGE_SETTINGS,
    UNREAD_TABLES_LABEL_PAGES,
    UNREAD_TABLES_LABEL_PAY_CLASSES,
    UNREAD_TABLES_LABEL_PLAN_ROOMS,
    UNREAD_TABLES_LABEL_PROJECTS,
    UNREAD_TABLES_LABEL_TAKEOFF_TOTALS,
    UNREAD_TABLES_LABEL_TAKEOFFS,
    UNREAD_TABLES_LABEL_TIME_CARDS,
    UNREAD_TABLES_LABEL_TRANSACTION_HISTORY,
    UNREAD_TABLES_LABEL_TYPICAL_AREAS,
    UNREAD_TABLES_LABEL_TYPICAL_GROUP_TOTALS,
    UNREAD_TABLES_LABEL_TYPICAL_GROUPS,
    UNREAD_TABLES_LABEL_ZONES,
    UNREAD_TABLES_MESSAGE_COULD_NOT_BE_READ_CLOSE_OTHER_PROGRAMS,
    UNREAD_TABLES_MESSAGE_THE_FILE_WAS_NOT_WRITTEN,
    UNREAD_TABLES_MESSAGE_THE_FILE_WAS_NOT_WRITTEN_OPEN_THE_BID_AGAIN,
)

if TYPE_CHECKING:
    from collections.abc import Collection

_ANNOTATION_TABLES = (
    "BidDimensions",
    "BidALines",
    "BidArrows",
    "BidHighlights",
    "BidTexts",
    "BidCallOuts",
    "BidAnnotationRects",
    "BidAnnotationOvals",
    "BidAnnotationPolygons",
    "BidAnnotationClouds",
    "BidAnnoInk",
    "BidLegends",
    "BidComments",
)
RECORD_KINDS = {
    "BidTakeoffs": UNREAD_TABLES_LABEL_TAKEOFFS,
    **dict.fromkeys(_ANNOTATION_TABLES, UNREAD_TABLES_LABEL_ANNOTATIONS),
    "BidConditions": UNREAD_TABLES_LABEL_CONDITIONS,
    "BidConditionFolders": UNREAD_TABLES_LABEL_CONDITION_FOLDERS,
    "BidPages": UNREAD_TABLES_LABEL_PAGES,
    "BidPageFolders": UNREAD_TABLES_LABEL_PAGE_FOLDERS,
    "BidLayers": UNREAD_TABLES_LABEL_LAYERS,
    "BidAreas": UNREAD_TABLES_LABEL_AREAS,
    "BidTypAreas": UNREAD_TABLES_LABEL_TYPICAL_AREAS,
    "BidZones": UNREAD_TABLES_LABEL_ZONES,
    "BidNamedViews": UNREAD_TABLES_LABEL_NAMED_VIEWS,
    "BidHotLinks": UNREAD_TABLES_LABEL_HOTLINKS,
}
_UNREAD_KINDS = {
    **RECORD_KINDS,
    "Bids": UNREAD_TABLES_LABEL_BID_DETAILS,
    "BidPageSettings": UNREAD_TABLES_LABEL_PAGE_SETTINGS,
    "BidTypAreaCounts": UNREAD_TABLES_LABEL_TYPICAL_AREAS,
    "Employees": UNREAD_TABLES_LABEL_EMPLOYEES,
    "PayClasses": UNREAD_TABLES_LABEL_PAY_CLASSES,
    "AccessLevels": UNREAD_TABLES_LABEL_ACCESS_LEVELS,
    "CdnTypes": UNREAD_TABLES_LABEL_CONDITION_TYPES,
    "JobStatuses": UNREAD_TABLES_LABEL_JOB_STATUSES,
    "BidEmployees": UNREAD_TABLES_LABEL_EMPLOYEES,
    "BidSettings": UNREAD_TABLES_LABEL_BID_SETTINGS,
    "BidPercents": UNREAD_TABLES_LABEL_COMPLETION_PERCENTAGES,
    "BidConditionUser": UNREAD_TABLES_LABEL_CONDITION_DETAILS,
    "BidLaborCostCodeTotals": UNREAD_TABLES_LABEL_COST_CODE_TOTALS,
    "BidLaborCostCodes": UNREAD_TABLES_LABEL_COST_CODES,
    "CostCodes": UNREAD_TABLES_LABEL_COST_CODES,
    "Settings": UNREAD_TABLES_LABEL_DATABASE_SETTINGS,
    "BidLaborActivity": UNREAD_TABLES_LABEL_LABOR_ACTIVITIES,
    "BidMarkedPages": UNREAD_TABLES_LABEL_MARKED_PAGES,
    "BidNotes": UNREAD_TABLES_LABEL_NOTES,
    "BidPlanRooms": UNREAD_TABLES_LABEL_PLAN_ROOMS,
    "BidProjects": UNREAD_TABLES_LABEL_PROJECTS,
    "BidTakeoffTotals": UNREAD_TABLES_LABEL_TAKEOFF_TOTALS,
    "BidTimeCards": UNREAD_TABLES_LABEL_TIME_CARDS,
    "BidTimeCardStates": UNREAD_TABLES_LABEL_TIME_CARDS,
    "BidTransactionsHistory": UNREAD_TABLES_LABEL_TRANSACTION_HISTORY,
    "BidTypicalGroupTotals": UNREAD_TABLES_LABEL_TYPICAL_GROUP_TOTALS,
    "BidTypGroupViews": UNREAD_TABLES_LABEL_TYPICAL_GROUPS,
}
PDF_TABLES = frozenset(
    {
        *_ANNOTATION_TABLES,
        "BidHotLinks",
        "BidLayers",
        "BidNamedViews",
    }
)
SUMMARY_TABLES = frozenset({"BidConditionFolders", "Bids"})
MODEL_3D_TABLES = frozenset({"BidLayers"})
HTML_TABLES = MODEL_3D_TABLES | {"BidAreas"}


class UnreadTableError(Exception):
    def __init__(self, table: str) -> None:
        super().__init__(table)
        self.table = table


def _kinds(tables: Collection[str]) -> str:
    named = [kind for table, kind in _UNREAD_KINDS.items() if table in tables]
    unnamed = sorted(set(tables) - _UNREAD_KINDS.keys())
    if unnamed:
        named.append(
            UNREAD_TABLES_LABEL_OTHER_RECORDS.format(tables=", ".join(unnamed))
        )
    return ", ".join(dict.fromkeys(named))


def unread_records_message(table: str) -> str:
    return UNREAD_TABLES_MESSAGE_COULD_NOT_BE_READ_CLOSE_OTHER_PROGRAMS.format(
        kinds=_kinds((table,)) if table else UNREAD_TABLES_LABEL_LIST_OF_TABLES
    )


def unread_tables_message(format_name: str, tables: Collection[str]) -> str:
    return UNREAD_TABLES_MESSAGE_THE_FILE_WAS_NOT_WRITTEN.format(
        format_name=format_name, kinds=_kinds(tables)
    )


def unread_when_opened_message(format_name: str, tables: Collection[str]) -> str:
    return UNREAD_TABLES_MESSAGE_THE_FILE_WAS_NOT_WRITTEN_OPEN_THE_BID_AGAIN.format(
        format_name=format_name, kinds=_kinds(tables)
    )
