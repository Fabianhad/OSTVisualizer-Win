import logging
import xml.etree.ElementTree as ET

from ....application.dtos.collaboration_dtos import ChangeOperation, ResourceRef
from ....application.dtos.import_result import (
    IMPORT_FAILED_UNEXPECTEDLY,
    IMPORT_SUCCEEDED,
    ImportResult,
    ImportStatus,
)
from ....application.interfaces.i_database_mutation_executor import (
    DatabaseCommitError,
)
from ....domain.dtos.raw_bid_data_dto import RawBidData
from ....domain.services.annotation_text_storage import (
    first_unstorable_annotation_character,
)
from ....shared.texts import (
    OST_IMPORTER_LOG_DISCARDED_STALE_NAMED_VIEW_S_AND,
    OST_IMPORTER_LOG_REJECTING_OST_IMPORT_BECAUSE_IT_CONTAINS,
    OST_IMPORTER_LOG_SKIPPING_INVALID_TAKEOFF_S_DURING_OST,
    OST_IMPORTER_MESSAGE_CONDITION_ON_A_PAGE_WITHOUT_A_NAME_CUTOUT,
    OST_IMPORTER_MESSAGE_CONDITION_ON_THE_PAGE_CUTOUT,
    OST_IMPORTER_MESSAGE_CONDITION_WITHOUT_A_NAME_ON_A_PAGE_CUTOUT,
    OST_IMPORTER_MESSAGE_CONDITION_WITHOUT_A_NAME_ON_THE_PAGE_CUTOUT,
    OST_IMPORTER_MESSAGE_SOME_TAKEOFFS_IN_THE_OST_FILE_ARE_INVALID,
    OST_IMPORTER_MESSAGE_THE_FILE_WAS_NOT_IMPORTED_AN_AREA,
    OST_IMPORTER_MESSAGE_THE_FILE_WAS_NOT_IMPORTED_NEITHER_A_NAME,
    OST_IMPORTER_MESSAGE_THE_FILE_WAS_NOT_IMPORTED_TAKEOFF_OF_THE_CONDITION,
    OST_IMPORTER_MESSAGE_THE_FILE_WAS_NOT_IMPORTED_TAKEOFF_ON_A_PAGE_THAT,
    OST_IMPORTER_MESSAGE_THE_FILE_WAS_NOT_IMPORTED_TAKEOFF_ON_THE_PAGE,
    OST_IMPORTER_MESSAGE_THE_FILE_WAS_NOT_IMPORTED_THE_AREA,
    OST_IMPORTER_MESSAGE_THE_IMPORTED_PROJECT_CONTAINS_INVALID_REFERENCES,
    OST_IMPORTER_MESSAGE_THE_OST_FILE_CONTAINS_NO_BID,
    OST_IMPORTER_MESSAGE_THE_OST_FILE_IS_DAMAGED,
    OST_IMPORTER_MESSAGE_THE_OST_FILE_WAS_NOT_IMPORTED_BECAUSE_A_NOTE,
    OST_IMPORTER_MESSAGE_THE_SQL_IMPORT_WRITER_DID_NOT_RETURN_ONE_BID,
)
from ...database.page_area_selection import canonicalize_page_area_settings
from ...errors import sql_import_writer_returned_no_result
from ..components.serialization import WINDOWS_1252_BLOB_COLUMNS
from ..raw_bid_integrity import (
    RawBidIntegrityIssue,
    clear_missing_annotation_takeoff_references,
    clear_missing_selected_page_references,
    format_integrity_issues,
    resolve_takeoff_graph,
    validate_raw_bid_integrity,
)
from ..reference_validation import is_present_uid
from ..schema_compatibility import MdbReadError
from ..schema_contract import (
    BID_SECTIONS,
    BID_TAIL_SECTIONS,
    GLOBAL_SECTIONS,
    OST_XML_TO_DATABASE_COLUMN,
    PAGE_SECTIONS,
    singular as _singular,
)
from ..xml_documents import parse_xml_file

logger = logging.getLogger(__name__)
_GLOBAL_ZERO_UID_FIELDS: set[str] = {
    "BidProjectUID",
    "ParentBidUID",
    "OrigBidProjectUID",
    "OrigParentBidUID",
    "SourceBidUID",
    "OCRUID",
    "CoverSheetSelItemUID",
}
_EMPLOYEE_UID_FIELDS: set[str] = {
    "EstimatorUID",
    "PrManagerUID",
    "JobSiteManagerUID",
    "EmployeeUID",
}
_BID_INTERNAL_UID_FIELDS: set[str] = {
    "UID",
    "BidUID",
    "BidPageUID",
    "BidConditionUID",
    "ConditionUID",
    "BidLayerUID",
    "BidZoneUID",
    "BidAreaUID",
    "BidTypAreaUID",
    "ParentUID",
    "ParentCommentUID",
    "MasterPageUID",
    "MasterAreaUID",
    "TranslateAreaUID",
    "BidConditionFolderUID",
    "BidPageFolderUID",
    "BidTakeoffFromUID",
    "BidTakeoffToUID",
    "BidPageViewUID",
    "TypGroupTakeoffUID",
    "TypPageTakeoffUID",
    "TypGroupMarkerUID",
    "TypGroupUID",
    "BidPageSelectedUID",
}
_HIDDEN_PARENT_TAKEOFF_MESSAGES = {
    (True, True): OST_IMPORTER_MESSAGE_CONDITION_ON_THE_PAGE_CUTOUT,
    (True, False): OST_IMPORTER_MESSAGE_CONDITION_ON_A_PAGE_WITHOUT_A_NAME_CUTOUT,
    (False, True): OST_IMPORTER_MESSAGE_CONDITION_WITHOUT_A_NAME_ON_THE_PAGE_CUTOUT,
    (False, False): OST_IMPORTER_MESSAGE_CONDITION_WITHOUT_A_NAME_ON_A_PAGE_CUTOUT,
}


def _matches_section_child(section: str, tag: str) -> bool:
    if tag == _singular(section):
        return True
    return bool(section.endswith("s") and tag == section[:-1])


def _database_row(attributes) -> dict[str, str]:
    return {
        OST_XML_TO_DATABASE_COLUMN.get(column, column): value
        for column, value in attributes.items()
    }


def _section_rows(container, section: str) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    if container is not None:
        rows.extend(
            _database_row(child.attrib)
            for child in container
            if _matches_section_child(section, child.tag)
        )
    return rows


def _collect_bid_pages(
    pages_container, page_tables: dict[str, list]
) -> list[dict[str, str]]:
    bid_pages: list[dict[str, str]] = []
    if pages_container is None:
        return bid_pages
    for page_elem in pages_container:
        if page_elem.tag != "BidPage":
            continue
        bid_pages.append(_database_row(page_elem.attrib))
        for section in PAGE_SECTIONS:
            container = page_elem.find(section)
            if container is not None:
                for child in container:
                    if _matches_section_child(section, child.tag):
                        page_tables.setdefault(section, []).append(
                            _database_row(child.attrib)
                        )
    return bid_pages


class OstImportRefusedError(ValueError):
    status = ImportStatus.UNEXPECTED


class OstNoBidError(OstImportRefusedError):
    status = ImportStatus.NO_BID


class OstInvalidTakeoffsError(OstImportRefusedError):
    status = ImportStatus.INVALID_TAKEOFFS


class OstDamagedError(OstImportRefusedError):
    status = ImportStatus.DAMAGED


def _is_shown(row: dict[str, str]) -> bool:
    return is_present_uid(row.get("BidUID", ""))


def _stored_name(row: dict[str, str]) -> str:
    return row.get("Name", "").strip()


def _hidden_rows(rows: list[dict[str, str]]) -> dict[str, dict[str, str]]:
    return {row["UID"]: row for row in rows if not _is_shown(row)}


def _require_shown_conditions_of_takeoffs(raw_data: RawBidData) -> None:
    hidden = _hidden_rows(raw_data.bid_tables.get("BidConditions", []))
    for takeoff in raw_data.page_tables.get("BidTakeoffs", []):
        condition = hidden.get(takeoff["BidConditionUID"])
        if condition is None or not _is_shown(takeoff):
            continue
        name = _stored_name(condition)
        raise OstInvalidTakeoffsError(
            OST_IMPORTER_MESSAGE_THE_FILE_WAS_NOT_IMPORTED_TAKEOFF_OF_THE_CONDITION.format(
                condition_name=name
            )
            if name
            else OST_IMPORTER_MESSAGE_THE_FILE_WAS_NOT_IMPORTED_NEITHER_A_NAME
        )


def _require_shown_pages_of_takeoffs(raw_data: RawBidData) -> None:
    hidden = _hidden_rows(raw_data.bid_tables.get("BidPages", []))
    for takeoff in raw_data.page_tables.get("BidTakeoffs", []):
        page = hidden.get(takeoff["BidPageUID"])
        if page is None or not _is_shown(takeoff):
            continue
        name = _stored_name(page)
        raise OstInvalidTakeoffsError(
            OST_IMPORTER_MESSAGE_THE_FILE_WAS_NOT_IMPORTED_TAKEOFF_ON_THE_PAGE.format(
                page_name=name
            )
            if name
            else OST_IMPORTER_MESSAGE_THE_FILE_WAS_NOT_IMPORTED_TAKEOFF_ON_A_PAGE_THAT
        )


def _require_shown_parents_of_takeoffs(raw_data: RawBidData) -> None:
    takeoffs = raw_data.page_tables.get("BidTakeoffs", [])
    hidden = _hidden_rows(takeoffs)
    for takeoff in takeoffs:
        parent = hidden.get(takeoff.get("ParentUID", ""))
        if parent is None or not _is_shown(takeoff):
            continue
        condition_name, page_name = (
            next(
                _stored_name(row)
                for row in raw_data.bid_tables[table]
                if row["UID"] == parent[column]
            )
            for table, column in (
                ("BidConditions", "BidConditionUID"),
                ("BidPages", "BidPageUID"),
            )
        )
        raise OstInvalidTakeoffsError(
            _HIDDEN_PARENT_TAKEOFF_MESSAGES[
                bool(condition_name), bool(page_name)
            ].format(condition_name=condition_name, page_name=page_name)
        )


def _require_shown_parents_of_areas(raw_data: RawBidData) -> None:
    areas = raw_data.bid_tables.get("BidAreas", [])
    hidden = _hidden_rows(areas)
    for area in areas:
        parent = hidden.get(area.get("ParentUID", ""))
        if parent is None or not _is_shown(area):
            continue
        name = _stored_name(parent)
        raise OstInvalidTakeoffsError(
            OST_IMPORTER_MESSAGE_THE_FILE_WAS_NOT_IMPORTED_THE_AREA.format(
                area_name=name
            )
            if name
            else OST_IMPORTER_MESSAGE_THE_FILE_WAS_NOT_IMPORTED_AN_AREA
        )


def _require_storable_texts(raw_data: RawBidData) -> None:
    rows_by_table = {
        "Bids": [raw_data.bid_row],
        **raw_data.bid_tables,
        **raw_data.page_tables,
    }
    for table, column in WINDOWS_1252_BLOB_COLUMNS:
        for row in rows_by_table.get(table, []):
            character = first_unstorable_annotation_character(row.get(column))
            if character is not None:
                raise OstImportRefusedError(
                    OST_IMPORTER_MESSAGE_THE_OST_FILE_WAS_NOT_IMPORTED_BECAUSE_A_NOTE.format(
                        character=character, code_point=f"U+{ord(character):04X}"
                    )
                )


def _log_invalid_ost_xml(ost_path: str, error: ET.ParseError) -> None:
    logger.error("OST file %s is not valid XML: %s", ost_path, type(error).__name__)


def _log_failed_import(ost_path: str, error: Exception) -> None:
    logger.error("Failed to import OST file %s: %s", ost_path, type(error).__name__)


class OstImporter:
    def __init__(self, mdb_writer) -> None:
        self._mdb_writer = mdb_writer

    def import_ost(
        self,
        ost_file_path: str,
        target_db_path: str,
        target_project_uid: str | None = None,
    ) -> ImportResult:
        try:
            raw_data = self._validated_raw_data(ost_file_path)
            imported = self._mdb_writer.import_ost_data(
                target_db_path, raw_data, self._transform, target_project_uid
            )
        except DatabaseCommitError:
            raise
        except OstImportRefusedError as exc:
            _log_failed_import(ost_file_path, exc)
            return ImportResult(exc.status, str(exc))
        except MdbReadError as exc:
            _log_failed_import(ost_file_path, exc)
            return ImportResult(ImportStatus.UNEXPECTED, str(exc))
        except Exception as exc:
            _log_failed_import(ost_file_path, exc)
            return IMPORT_FAILED_UNEXPECTEDLY
        return IMPORT_SUCCEEDED if imported else IMPORT_FAILED_UNEXPECTEDLY

    def import_ost_mutation(
        self,
        ost_file_path: str,
        target_db_path: str,
        target_project_uid: str | None,
        recorder,
    ) -> dict[str, object]:
        raw_data = self._validated_raw_data(ost_file_path)
        value = self._mdb_writer.import_ost_data(
            target_db_path,
            raw_data,
            self._transform,
            target_project_uid,
        )
        if not isinstance(value, dict):
            raise sql_import_writer_returned_no_result()
        bid_map = value.get("bid_uids")
        if not isinstance(bid_map, dict) or len(bid_map) != 1:
            raise RuntimeError(
                OST_IMPORTER_MESSAGE_THE_SQL_IMPORT_WRITER_DID_NOT_RETURN_ONE_BID
            )
        bid_uid = str(next(iter(bid_map.values())))
        bid_value = int(bid_uid)
        project_collection = ResourceRef("project_bids", target_project_uid or "orphan")
        recorder.record(ResourceRef("bid", bid_uid, bid_value), ChangeOperation.CREATE)
        recorder.record(project_collection, ChangeOperation.UPDATE)
        for resource_type in (
            "conditions_collection",
            "areas_collection",
            "pages_collection",
            "layers_collection",
            "takeoffs_collection",
            "annotations_collection",
        ):
            recorder.record(
                ResourceRef(resource_type, bid_uid, bid_value),
                ChangeOperation.BULK_REFRESH,
            )
        recorder.record(
            ResourceRef("cover_sheet", bid_uid, bid_value),
            ChangeOperation.BULK_REFRESH,
        )
        for table_name, resource_type in (
            ("CdnTypes", "condition_types_collection"),
            ("JobStatuses", "job_statuses_collection"),
            ("Employees", "employees_collection"),
            ("PayClasses", "pay_classes_collection"),
        ):
            if raw_data.global_tables.get(table_name):
                recorder.record(
                    ResourceRef(resource_type, "database"),
                    ChangeOperation.BULK_REFRESH,
                )
        return value

    def _validated_raw_data(self, ost_file_path: str) -> RawBidData:
        raw_data = self._parse_ost_xml(ost_file_path)
        takeoff_graph = resolve_takeoff_graph(raw_data)
        if takeoff_graph.fatal_issues:
            logger.error(
                "OST import rejected for %s: invalid takeoff graph: %s",
                ost_file_path,
                format_integrity_issues(takeoff_graph.fatal_issues),
            )
            raise OstInvalidTakeoffsError(
                OST_IMPORTER_MESSAGE_SOME_TAKEOFFS_IN_THE_OST_FILE_ARE_INVALID
            )
        if takeoff_graph.skipped_count:
            descendant_diagnostic = (
                "; skipped dependent descendants: "
                + format_integrity_issues(takeoff_graph.dependent_descendants)
                if takeoff_graph.dependent_descendants
                else ""
            )
            logger.warning(
                OST_IMPORTER_LOG_SKIPPING_INVALID_TAKEOFF_S_DURING_OST.format(
                    skipped_count=takeoff_graph.skipped_count,
                    issues=format_integrity_issues(takeoff_graph.missing_parent_roots),
                    descendant_diagnostic=descendant_diagnostic,
                )
            )
        cleared_selected_pages = clear_missing_selected_page_references(raw_data)
        if cleared_selected_pages:
            logger.warning(
                "Cleared %d missing selected-page reference(s) during OST import: %s",
                len(cleared_selected_pages),
                format_integrity_issues(cleared_selected_pages),
            )
        cleared_annotation_refs = clear_missing_annotation_takeoff_references(raw_data)
        if cleared_annotation_refs:
            logger.warning(
                "Cleared %d missing annotation takeoff attachment reference(s) "
                "during OST import: %s",
                len(cleared_annotation_refs),
                format_integrity_issues(cleared_annotation_refs),
            )
        self._discard_stale_named_views(raw_data)
        if not self._validate_page_references(raw_data):
            raise OstInvalidTakeoffsError(
                OST_IMPORTER_MESSAGE_THE_IMPORTED_PROJECT_CONTAINS_INVALID_REFERENCES
            )
        _require_shown_conditions_of_takeoffs(raw_data)
        _require_shown_pages_of_takeoffs(raw_data)
        _require_shown_parents_of_takeoffs(raw_data)
        _require_shown_parents_of_areas(raw_data)
        _require_storable_texts(raw_data)
        return raw_data

    @staticmethod
    def _discard_stale_named_views(raw_data: RawBidData) -> None:
        page_uids = {row.get("UID") for row in raw_data.bid_tables.get("BidPages", [])}
        views = raw_data.bid_tables.get("BidNamedViews", [])
        stale = {
            RawBidIntegrityIssue(
                "BidNamedViews",
                row.get("UID", ""),
                "BidPageUID",
                row.get("BidPageUID", ""),
                "BidPages",
            )
            for row in views
            if row.get("BidUID") == raw_data.bid_row.get("UID")
            and row.get("BidPageUID", "").isascii()
            and row.get("BidPageUID", "").isdecimal()
            and int(row["BidPageUID"]) > 0
            and row["BidPageUID"] not in page_uids
        }
        if not stale or any(
            issue not in stale for issue in validate_raw_bid_integrity(raw_data)
        ):
            return
        stale_uids = {issue.row_uid for issue in stale}
        links = raw_data.bid_tables.get("BidHotLinks", [])
        retained_links = [
            row for row in links if row.get("BidPageViewUID") not in stale_uids
        ]
        raw_data.bid_tables["BidNamedViews"] = [
            row for row in views if row.get("UID") not in stale_uids
        ]
        raw_data.bid_tables["BidHotLinks"] = retained_links
        logger.warning(
            OST_IMPORTER_LOG_DISCARDED_STALE_NAMED_VIEW_S_AND.format(
                stale_uid_count=len(stale_uids),
                discarded_link_count=len(links) - len(retained_links),
                bid_uid=raw_data.bid_row.get("UID"),
                issues=format_integrity_issues(
                    sorted(stale, key=lambda issue: issue.row_uid)
                ),
            )
        )

    def _transform(
        self,
        raw_data: RawBidData,
        max_uid: int,
        cdn_uid_map: dict[str, str],
        job_status_uid_map: dict[str, str],
        employee_uid_map: dict[str, str],
        pay_class_uid_map: dict[str, str],
    ) -> RawBidData:
        uid_map = self._build_uid_map(raw_data, max_uid)
        page_uid_map = self._build_page_uid_map(raw_data, uid_map)
        return self._remap_data(
            raw_data,
            uid_map,
            page_uid_map,
            cdn_uid_map,
            job_status_uid_map,
            employee_uid_map,
            pay_class_uid_map,
        )

    def _build_uid_map(self, raw_data: RawBidData, max_uid: int) -> dict[str, str]:
        uid_map: dict[str, str] = {}
        next_uid = max_uid + 1

        def assign(uid_val: str) -> None:
            nonlocal next_uid
            if uid_val and uid_val != "0" and uid_val not in uid_map:
                uid_map[uid_val] = str(next_uid)
                next_uid += 1

        assign(raw_data.bid_row.get("UID", ""))
        for rows in raw_data.bid_tables.values():
            for row in rows:
                assign(row.get("UID", ""))
        for rows in raw_data.page_tables.values():
            for row in rows:
                assign(row.get("UID", ""))
        return uid_map

    def _build_page_uid_map(
        self, raw_data: RawBidData, uid_map: dict[str, str]
    ) -> dict[str, str]:
        page_uid_map: dict[str, str] = {}
        for page_row in raw_data.bid_tables.get("BidPages", []):
            source_uid = (page_row.get("UID") or "").strip()
            if not source_uid or source_uid == "0":
                continue
            mapped_uid = uid_map.get(source_uid)
            if mapped_uid:
                page_uid_map[source_uid] = mapped_uid
        return page_uid_map

    def _remap_uid_value(
        self,
        field: str,
        value: str,
        uid_map: dict[str, str],
        page_uid_map: dict[str, str],
        cdn_uid_map: dict[str, str],
        job_status_uid_map: dict[str, str],
        employee_uid_map: dict[str, str],
        pay_class_uid_map: dict[str, str],
    ) -> str:
        if field == "BidPageSelectedUID":
            source_uid = (value or "").strip()
            if not source_uid or source_uid == "0":
                return "NULL"
            return page_uid_map.get(source_uid, "NULL")
        if not value:
            return value
        if value == "0":
            return "NULL" if field.endswith("UID") else value
        return self._remap_nonzero_uid_value(
            field,
            value,
            uid_map,
            cdn_uid_map,
            job_status_uid_map,
            employee_uid_map,
            pay_class_uid_map,
        )

    @staticmethod
    def _remap_nonzero_uid_value(
        field: str,
        value: str,
        uid_map: dict[str, str],
        cdn_uid_map: dict[str, str],
        job_status_uid_map: dict[str, str],
        employee_uid_map: dict[str, str],
        pay_class_uid_map: dict[str, str],
    ) -> str:
        if field == "CdnTypeUID":
            return cdn_uid_map.get(value, value)
        if field == "JobStatusUID":
            return job_status_uid_map.get(value, "NULL")
        if field in _EMPLOYEE_UID_FIELDS:
            return employee_uid_map.get(value, "NULL")
        if field == "PayClassUID":
            return pay_class_uid_map.get(value, "NULL")
        if field in _GLOBAL_ZERO_UID_FIELDS:
            return "NULL"
        if field in _BID_INTERNAL_UID_FIELDS:
            return uid_map.get(value, value)
        return value

    def _remap_row(
        self,
        row: dict[str, str],
        uid_map: dict[str, str],
        page_uid_map: dict[str, str],
        cdn_uid_map: dict[str, str],
        job_status_uid_map: dict[str, str],
        employee_uid_map: dict[str, str],
        pay_class_uid_map: dict[str, str],
    ) -> dict[str, str]:
        return {
            field: self._remap_uid_value(
                field,
                value,
                uid_map,
                page_uid_map,
                cdn_uid_map,
                job_status_uid_map,
                employee_uid_map,
                pay_class_uid_map,
            )
            for field, value in row.items()
        }

    def _remap_data(
        self,
        raw_data: RawBidData,
        uid_map: dict[str, str],
        page_uid_map: dict[str, str],
        cdn_uid_map: dict[str, str],
        job_status_uid_map: dict[str, str],
        employee_uid_map: dict[str, str],
        pay_class_uid_map: dict[str, str],
    ) -> RawBidData:
        remapped_bid_row = self._remap_row(
            raw_data.bid_row,
            uid_map,
            page_uid_map,
            cdn_uid_map,
            job_status_uid_map,
            employee_uid_map,
            pay_class_uid_map,
        )
        remapped_bid_tables = {
            table: [
                self._remap_row(
                    r,
                    uid_map,
                    page_uid_map,
                    cdn_uid_map,
                    job_status_uid_map,
                    employee_uid_map,
                    pay_class_uid_map,
                )
                for r in rows
            ]
            for table, rows in raw_data.bid_tables.items()
        }
        remapped_page_tables = {
            table: [
                self._remap_row(
                    r,
                    uid_map,
                    page_uid_map,
                    cdn_uid_map,
                    job_status_uid_map,
                    employee_uid_map,
                    pay_class_uid_map,
                )
                for r in rows
            ]
            for table, rows in raw_data.page_tables.items()
        }
        remapped_page_tables["BidPageSettings"] = self._canonicalize_page_area_settings(
            remapped_page_tables.get("BidPageSettings", [])
        )
        return RawBidData(
            bid_row=remapped_bid_row,
            bid_tables=remapped_bid_tables,
            page_tables=remapped_page_tables,
        )

    def _validate_page_references(self, raw_data: RawBidData) -> bool:
        invalid_refs = validate_raw_bid_integrity(raw_data)
        if invalid_refs:
            logger.error(
                OST_IMPORTER_LOG_REJECTING_OST_IMPORT_BECAUSE_IT_CONTAINS.format(
                    issues=format_integrity_issues(invalid_refs)
                )
            )
            return False
        return True

    def _canonicalize_page_area_settings(
        self, rows: list[dict[str, str]]
    ) -> list[dict[str, str]]:
        return canonicalize_page_area_settings(rows)

    def _parse_ost_xml(self, ost_path: str) -> RawBidData:
        try:
            tree = parse_xml_file(ost_path)
        except ET.ParseError as exc:
            _log_invalid_ost_xml(ost_path, exc)
            raise OstDamagedError(OST_IMPORTER_MESSAGE_THE_OST_FILE_IS_DAMAGED) from exc
        root = tree.getroot()
        bid_elem = root.find("Bid")
        if bid_elem is None:
            logger.error("No Bid element found in OST file %s", ost_path)
            raise OstNoBidError(OST_IMPORTER_MESSAGE_THE_OST_FILE_CONTAINS_NO_BID)
        bid_row = _database_row(bid_elem.attrib)
        bid_tables: dict[str, list] = {}
        page_tables: dict[str, list] = {}
        global_tables: dict[str, list] = {}
        for section in BID_SECTIONS:
            bid_tables[section] = _section_rows(bid_elem.find(section), section)
        bid_tables["BidPages"] = _collect_bid_pages(
            bid_elem.find("BidPages"), page_tables
        )
        for section in BID_TAIL_SECTIONS:
            bid_tables[section] = _section_rows(bid_elem.find(section), section)
        for section in GLOBAL_SECTIONS:
            global_tables[section] = _section_rows(root.find(section), section)
        return RawBidData(
            bid_row=bid_row,
            bid_tables=bid_tables,
            page_tables=page_tables,
            global_tables=global_tables,
        )
