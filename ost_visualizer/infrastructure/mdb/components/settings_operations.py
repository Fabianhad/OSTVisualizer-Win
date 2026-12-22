import uuid
from typing import Any

import pyodbc

from ....domain.entities.area import BidAreaChangeset
from ....domain.services.uom_service import normalize_uoms_for_calculations
from ....shared.texts import (
    SETTINGS_OPERATIONS_LABEL_NEW_CONDITION_TYPE,
    SETTINGS_OPERATIONS_LABEL_NEW_FOLDER,
    SETTINGS_OPERATIONS_LABEL_NEW_PAY_CLASS,
    SETTINGS_OPERATIONS_MESSAGE_BIDAREAS_CONTAINS_DUPLICATE_PENDING_IDENTITY,
    SETTINGS_OPERATIONS_MESSAGE_BIDPAGEFOLDERS_CONTAINS_DUPLICATE_PENDING_IDENTITY,
    SETTINGS_OPERATIONS_MESSAGE_BIDPAGEFOLDERS_PARENT_IS_NOT_AUTHORITATIVE,
    SETTINGS_OPERATIONS_MESSAGE_NEW_BID_AREA_PARENT_GRAPH_CONTAINS,
    SETTINGS_OPERATIONS_MESSAGE_NEW_PAGE_FOLDER_PARENT_GRAPH_CONTAINS,
    SETTINGS_OPERATIONS_MESSAGE_OST_DATABASE_DOES_NOT_SUPPORT_BID_AREA_HIERARCHY,
    SETTINGS_OPERATIONS_MESSAGE_OST_DATABASE_DOES_NOT_SUPPORT_BID_AREAS,
    SETTINGS_OPERATIONS_MESSAGE_OST_DATABASE_DOES_NOT_SUPPORT_CONDITION_TYPES,
    SETTINGS_OPERATIONS_MESSAGE_OST_DATABASE_DOES_NOT_SUPPORT_EMPLOYEES,
    SETTINGS_OPERATIONS_MESSAGE_OST_DATABASE_DOES_NOT_SUPPORT_ESTIMATOR_SELECTION,
    SETTINGS_OPERATIONS_MESSAGE_OST_DATABASE_DOES_NOT_SUPPORT_JOB_STATUS_SELECTION,
    SETTINGS_OPERATIONS_MESSAGE_OST_DATABASE_DOES_NOT_SUPPORT_JOB_STATUSES,
    SETTINGS_OPERATIONS_MESSAGE_OST_DATABASE_DOES_NOT_SUPPORT_PAGE_FOLDER_HIERARCHY,
    SETTINGS_OPERATIONS_MESSAGE_OST_DATABASE_DOES_NOT_SUPPORT_PAGE_FOLDER_PERSISTENCE,
    SETTINGS_OPERATIONS_MESSAGE_OST_DATABASE_DOES_NOT_SUPPORT_PAY_CLASSES,
    SETTINGS_OPERATIONS_MESSAGE_OST_DATABASE_DOES_NOT_SUPPORT_SELECTED_PAGE_PERSISTENCE,
)
from ...database.bid_owned_identity import (
    DanglingBidOwnedReferenceError,
    MissingBidOwnedUidError,
    require_acyclic_bid_owned_parent_graph,
    require_existing_bid_scoped_uid_matches,
    require_existing_unique_bid_owned_uid_matches,
    require_single_bid_scope_for_uids,
    require_unique_bid_owned_uid_matches,
    require_valid_unique_bid_owned_uids,
)
from ...database.master_data_identity import (
    require_existing_unique_master_data_uid,
    require_unique_master_data_uids,
)
from ...database.sql_text import bracketed
from ...errors import (
    bidareas_uid_cannot_be_updated,
    boolean_values_are_not_valid_access,
    page_does_not_exist,
    unsupported_access_integer_value,
)
from ...parsers.position_parser import convert_elevation_in_name
from ..bid_settings_contract import fetch_optional_bid_settings_row
from .constants import (
    COVER_SHEET_PAGE_SELECTION_TYPE,
    PAGE_DELETE_CHILD_TABLES,
    TAKEOFF_ANNOTATION_REFERENCE_COLUMNS,
    TAKEOFF_REFERENCE_TABLES,
    TAKEOFF_SELF_REFERENCE_COLUMNS,
)
from .identity_allocation import AccessIdentityAllocationMixin
from .overlay_rect import (
    overlay_path_storage_identity,
    replacement_overlay_storage_values,
)
from .serialization import encode_text_blob

_REQUIRE_UNIQUE_MASTER_DATA_ROW_SQL = "SELECT [UID] FROM {table} WHERE [UID]=?"
_REQUIRE_UNIQUE_MASTER_DATA_TARGETS_SQL = "SELECT [UID] FROM {table} WHERE {where_sql}"
_REQUIRE_VALID_COVER_SHEET_FOLDER_UPDATES_SQL = (
    "SELECT [UID], {parent_column} FROM [BidPageFolders] WHERE [BidUID]=?"
)
_NORMALIZE_CONDITIONS_FOR_SYSTEM_SQL = (
    "SELECT {select_columns_sql} FROM [BidConditions] WHERE [BidUID]=?"
)
_DELETE_PAGES_CASCADE_UPDATE_SQL = (
    "UPDATE [BidPages] SET [MasterPageUID]=NULL WHERE [BidUID]=? AND {where_sql}"
)
_DELETE_PAGES_CASCADE_SELECT_SQL = (
    "SELECT [UID] FROM [BidComments] WHERE [BidUID]=? AND {where_sql}"
)
_DELETE_PAGES_CASCADE_UPDATE_2_SQL = (
    "UPDATE [BidComments] SET [ParentCommentUID]=NULL WHERE [BidUID]=? AND {where_sql}"
)
_DELETE_PAGES_CASCADE_SELECT_2_SQL = (
    "SELECT [UID] FROM [BidTakeoffs] WHERE [BidUID]=? AND {where_sql}"
)
_DELETE_PAGES_CASCADE_UPDATE_3_SQL = (
    "UPDATE [BidTakeoffs] SET {reference_column}=NULL WHERE [BidUID]=? AND {where_sql}"
)
_DELETE_PAGES_CASCADE_DELETE_SQL = (
    "DELETE FROM [AffectDPCTypGroupViews] WHERE [BidTypGroupViewUID] IN "
    "(SELECT [UID] FROM [BidTypGroupViews] WHERE {where_sql})"
)
_DELETE_PAGES_CASCADE_DELETE_2_SQL = (
    "DELETE FROM [BidHotLinks] WHERE [BidPageViewUID] IN (SELECT [UID] FROM "
    "[BidNamedViews] WHERE {where_sql})"
)
_DELETE_PAGES_CASCADE_UPDATE_4_SQL = (
    "UPDATE [Bids] SET [CoverSheetSelItemUID]=NULL WHERE "
    "[CoverSheetSelItemType]=? AND {where_sql}"
)
_SAVE_EMPLOYEES_SQL = (
    "DELETE FROM [BidTimeCards] WHERE [BidEmployeeUID] IN (SELECT [UID] FROM "
    "[BidEmployees] WHERE {where_sql})"
)
_SAVE_CONDITION_TYPES_SQL = "SELECT [CdnTypeUID] FROM [BidConditions] WHERE {where_sql}"
_REQUIRE_VALID_BID_AREA_CHANGES_SQL = (
    "SELECT [UID], {parent_column} FROM [BidAreas] WHERE [BidUID]=?"
)
_SAVE_BID_AREAS_DELETE_SQL = (
    "DELETE FROM [BidAreaTranslations] WHERE {translation_columns_sql}"
)
_SAVE_BID_AREAS_DELETE_2_SQL = "DELETE FROM {table} WHERE [BidAreaUID]=?"


def _bidareas_uid_does_not_belong(uid, bid_uid) -> MissingBidOwnedUidError:
    return MissingBidOwnedUidError(
        f"BidAreas.UID={uid} does not belong to Bids.UID={bid_uid}."
    )


def _bidpagefolders_uid_does_not_belong(uid, bid_uid) -> MissingBidOwnedUidError:
    return MissingBidOwnedUidError(
        f"BidPageFolders.UID={uid} does not belong to Bids.UID={bid_uid}.",
    )


def _bidareas_uid_references_missing_bidareas_uid(
    child_uid, parent_uid
) -> DanglingBidOwnedReferenceError:
    return DanglingBidOwnedReferenceError(
        "BidAreas.UID="
        f"{child_uid}"
        " references missing BidAreas.UID="
        f"{parent_uid}"
        " through ParentUID.",
    )


def _bidareas_uid_has_a_non_authoritative(
    child_uid, raw_key
) -> MissingBidOwnedUidError:
    return MissingBidOwnedUidError(
        f"BidAreas.UID={child_uid} has a non-authoritative ParentUID {raw_key}.",
    )


def _require_unique_master_data_row(cursor, table: str, uid: int) -> None:
    cursor.execute(
        _REQUIRE_UNIQUE_MASTER_DATA_ROW_SQL.format(table=bracketed(table)), uid
    )
    require_unique_master_data_uids(
        (row[0] for row in cursor.fetchall()),
        table,
    )


def _require_supported_table(schema, table: str, message: str) -> None:
    if schema.optional_table_missing(table):
        raise RuntimeError(message)


def _require_no_reference(uid: int | None, message: str) -> None:
    if uid is not None:
        raise RuntimeError(message)


def _require_folder_not_in_chain(folder_uid: str, chain_uids: set) -> None:
    if folder_uid in chain_uids:
        raise ValueError(
            SETTINGS_OPERATIONS_MESSAGE_NEW_PAGE_FOLDER_PARENT_GRAPH_CONTAINS
        )


def _require_page_row(row, page_uid) -> None:
    if row is None:
        raise page_does_not_exist(page_uid)


def _require_cover_sheet_existing_uids(cursor, schema, bid_uid, updates: dict) -> None:
    existing_page_uids = list(updates.get("deleted_page_uids", []))
    existing_page_uids.extend(
        page["uid"] for page in updates.get("pages", []) if page.get("uid") is not None
    )
    require_existing_bid_scoped_uid_matches(
        cursor, "BidPages", existing_page_uids, int(bid_uid)
    )
    existing_folder_uids = list(updates.get("deleted_folder_uids", []))
    existing_folder_uids.extend(
        folder["uid"] for folder in updates.get("folders", []) if folder.get("uid")
    )
    if existing_folder_uids and not schema.optional_table_missing("BidPageFolders"):
        require_unique_bid_owned_uid_matches(
            cursor, "BidPageFolders", existing_folder_uids
        )


def _order_new_folders_parent_first(pending_new_folders: list) -> list:
    folders_by_local_uid = dict(pending_new_folders)
    ordered_new_folders = []
    appended_folder_uids = set()
    for local_uid, new_folder in pending_new_folders:
        chain = []
        chain_uids = set()
        current_uid = local_uid
        current_folder = new_folder
        while current_uid not in appended_folder_uids:
            _require_folder_not_in_chain(current_uid, chain_uids)
            chain.append((current_uid, current_folder))
            chain_uids.add(current_uid)
            parent_uid = str(current_folder.get("parent_uid") or "")
            current_folder = folders_by_local_uid.get(parent_uid)
            if current_folder is None:
                break
            current_uid = parent_uid
        for pending_folder in reversed(chain):
            ordered_new_folders.append(pending_folder)
            appended_folder_uids.add(pending_folder[0])
    return ordered_new_folders


class SettingsOperationsMixin(AccessIdentityAllocationMixin):
    def _require_unique_master_data_targets(
        self, cursor, table: str, uid_ints: list[int]
    ) -> None:
        matching_rows = []
        for uid_chunk in self._iter_access_chunks(uid_ints):
            where_sql, where_params = self._uid_where_clause("UID", uid_chunk)
            cursor.execute(
                _REQUIRE_UNIQUE_MASTER_DATA_TARGETS_SQL.format(
                    table=bracketed(table), where_sql=where_sql
                ),
                *where_params,
            )
            matching_rows.extend(cursor.fetchall())
        require_unique_master_data_uids(
            (row[0] for row in matching_rows),
            table,
        )

    @staticmethod
    def _windows_path_separators(path) -> str:
        if not path:
            return ""
        return str(path).replace("/", "\\")

    @staticmethod
    def _resolve_folder_uid(
        raw_uid,
        local_uid_map: dict,
        *,
        invalid_as_none: bool,
    ) -> int | None:
        if not raw_uid:
            return None
        local_key = str(raw_uid)
        if local_key in local_uid_map:
            return int(local_uid_map[local_key])
        try:
            return int(raw_uid)
        except (TypeError, ValueError):
            if invalid_as_none:
                return None
            raise

    def save_cover_sheet(self, db_path: str, bid_uid: str, updates: dict) -> bool:
        try:
            with self._connection(db_path) as conn:
                schema = self._schema(conn)
                self._require_write_columns(schema, "Bids", ("UID",))
                cursor = conn.cursor()
                require_existing_unique_bid_owned_uid_matches(
                    cursor, "Bids", (bid_uid,)
                )
                _require_cover_sheet_existing_uids(cursor, schema, bid_uid, updates)
                bid_uid_int = int(bid_uid)
                self._require_valid_cover_sheet_folder_updates(
                    cursor,
                    schema,
                    bid_uid_int,
                    updates,
                )
                new_mb = int(updates.get("measure_base", 0))
                old_mb = new_mb
                if schema.column_exists("Bids", "MeasureBase"):
                    cursor.execute(
                        "SELECT [MeasureBase] FROM [Bids] WHERE [UID]=?", bid_uid_int
                    )
                    row = cursor.fetchone()
                    old_mb = int(row[0] or 0) if row else new_mb
                notes = updates.get("notes", "") or ""
                notes = encode_text_blob(notes)
                master_reference_values = self._cover_sheet_master_reference_values(
                    cursor, schema, updates
                )
                bid_no = self._optional_integer(updates.get("bid_no"))
                bid_date = updates.get("bid_date")
                if bid_date in (None, ""):
                    bid_date = None
                self._execute_update_values(
                    cursor,
                    schema,
                    "Bids",
                    {
                        "JobName": updates.get("job_name", ""),
                        "Notes": notes,
                        "BidDate": bid_date,
                        "BidNo": bid_no,
                        "JobID": updates.get("job_id", ""),
                        "MeasureBase": new_mb,
                        "TakeoffIncrements": updates.get("takeoff_increments", 1.0),
                        "ScaleStyle": updates.get("scale_style", 1),
                        "ScaleFactor1": updates.get("scale_factor1", 0.25),
                        "ScaleFactor2": updates.get("scale_factor2", 12.0),
                        "PageWidth": updates.get("page_width", 42.0),
                        "PageHeight": updates.get("page_height", 30.0),
                        **master_reference_values,
                    },
                    ("UID", "JobName"),
                    "[UID]=?",
                    [bid_uid_int],
                    "save_cover_sheet_bid",
                )
                if old_mb != new_mb:
                    self._normalize_conditions_for_system(
                        cursor, bid_uid_int, metric=(new_mb == 1)
                    )
                self._delete_cover_sheet_pages_and_folders(
                    cursor, schema, bid_uid_int, updates
                )
                local_uid_map = self._save_cover_sheet_folders(
                    cursor, schema, bid_uid, updates
                )
                self._save_cover_sheet_pages(
                    cursor, schema, bid_uid, updates, local_uid_map
                )
                return True
        except Exception as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.exception(
                "Failed to save cover sheet for bid %s in %s", bid_uid, db_path
            )
            return False

    def _cover_sheet_master_reference_values(
        self, cursor, schema, updates: dict
    ) -> dict[str, object]:
        job_status_uid = self._optional_integer(updates.get("job_status_uid"))
        estimator_uid = self._optional_integer(updates.get("estimator_uid"))
        master_reference_values: dict[str, object] = {}
        if schema.column_exists("Bids", "JobStatusUID"):
            if schema.optional_table_missing("JobStatuses"):
                _require_no_reference(
                    job_status_uid,
                    SETTINGS_OPERATIONS_MESSAGE_OST_DATABASE_DOES_NOT_SUPPORT_JOB_STATUS_SELECTION,
                )
            else:
                if job_status_uid is not None:
                    require_existing_unique_master_data_uid(
                        cursor, "JobStatuses", job_status_uid
                    )
                master_reference_values["JobStatusUID"] = job_status_uid
        if schema.column_exists("Bids", "EstimatorUID"):
            if schema.optional_table_missing("Employees"):
                _require_no_reference(
                    estimator_uid,
                    SETTINGS_OPERATIONS_MESSAGE_OST_DATABASE_DOES_NOT_SUPPORT_ESTIMATOR_SELECTION,
                )
            else:
                if estimator_uid is not None:
                    require_existing_unique_master_data_uid(
                        cursor, "Employees", estimator_uid
                    )
                master_reference_values["EstimatorUID"] = estimator_uid
        return master_reference_values

    def _delete_cover_sheet_pages_and_folders(
        self, cursor, schema, bid_uid_int: int, updates: dict
    ) -> None:
        deleted_page_ints = self._normalize_int_uids(
            updates.get("deleted_page_uids", []), "BidPages"
        )
        if deleted_page_ints:
            self._delete_pages_cascade(cursor, schema, bid_uid_int, deleted_page_ints)
        deleted_folder_ints = self._normalize_int_uids(
            updates.get("deleted_folder_uids", []), "BidPageFolders"
        )
        if deleted_folder_ints and schema.column_exists("BidPages", "BidPageFolderUID"):
            self._execute_uid_in_update_chunks(
                cursor,
                "BidPages",
                "BidPageFolderUID",
                {"BidPageFolderUID": None},
                deleted_folder_ints,
            )
        if deleted_folder_ints and not schema.optional_table_missing("BidPageFolders"):
            if schema.column_exists("BidPageFolders", "ParentUID"):
                self._execute_uid_in_update_chunks(
                    cursor,
                    "BidPageFolders",
                    "ParentUID",
                    {"ParentUID": None},
                    deleted_folder_ints,
                )
            self._require_write_columns(schema, "BidPageFolders", ("UID",))
            self._execute_uid_in_delete_chunks(
                cursor, "BidPageFolders", "UID", deleted_folder_ints
            )

    def _save_cover_sheet_folders(
        self, cursor, schema, bid_uid: str, updates: dict
    ) -> dict:
        local_uid_map: dict = {}
        new_folders = list(updates.get("new_folders", []))
        pending_new_folders = [
            (
                str(folder.get("local_uid") or f"__new_folder_{index}"),
                folder,
            )
            for index, folder in enumerate(new_folders)
        ]
        new_folder_uids = tuple(
            self._next_uids_preserving_references(
                cursor, schema, "BidPageFolders", len(new_folders)
            )
        )
        local_uid_map.update(
            {
                local_uid: assigned_uid
                for (local_uid, _folder), assigned_uid in zip(
                    pending_new_folders, new_folder_uids, strict=False
                )
            }
        )
        for local_uid, new_folder in _order_new_folders_parent_first(
            pending_new_folders
        ):
            assigned_uid = local_uid_map[local_uid]
            name = new_folder.get("name") or SETTINGS_OPERATIONS_LABEL_NEW_FOLDER
            parent_uid_val = self._resolve_folder_uid(
                new_folder.get("parent_uid"),
                local_uid_map,
                invalid_as_none=False,
            )
            self._execute_insert_values(
                cursor,
                schema,
                "BidPageFolders",
                {
                    "UID": assigned_uid,
                    "BidUID": int(bid_uid),
                    "Name": name,
                    "ParentUID": parent_uid_val,
                },
                ("UID", "BidUID", "Name"),
                "save_cover_sheet_new_folder",
            )
        for folder in updates.get("folders", []):
            if not folder.get("uid"):
                continue
            values = {
                "ParentUID": self._resolve_folder_uid(
                    folder.get("parent_uid"),
                    local_uid_map,
                    invalid_as_none=False,
                )
            }
            required_columns = ("UID",)
            if folder.get("name"):
                values["Name"] = folder["name"]
                required_columns = ("UID", "Name")
            elif not schema.column_exists("BidPageFolders", "ParentUID"):
                continue
            self._execute_update_values(
                cursor,
                schema,
                "BidPageFolders",
                values,
                required_columns,
                "[UID]=?",
                [int(folder["uid"])],
                "save_cover_sheet_folder",
            )
        return local_uid_map

    def _save_cover_sheet_pages(
        self, cursor, schema, bid_uid: str, updates: dict, local_uid_map: dict
    ) -> None:
        pages = list(updates.get("pages", []))
        new_pages = [
            page
            for page in pages
            if page.get("width") is not None and page.get("uid") is None
        ]
        new_page_uids = iter(
            self._next_uids_preserving_references(
                cursor, schema, "BidPages", len(new_pages)
            )
        )
        for page in pages:
            if page.get("width") is None:
                continue
            if page.get("uid") is None:
                self._insert_cover_sheet_page(
                    cursor, schema, bid_uid, page, local_uid_map, new_page_uids
                )
            else:
                self._update_cover_sheet_page(cursor, schema, page, local_uid_map)

    def _insert_cover_sheet_page(
        self, cursor, schema, bid_uid: str, page: dict, local_uid_map, new_page_uids
    ) -> None:
        folder_uid_val = self._resolve_folder_uid(
            page.get("folder_uid"),
            local_uid_map,
            invalid_as_none=True,
        )
        new_guid = "{" + str(uuid.uuid4()).upper() + "}"
        assigned_page_uid = next(new_page_uids)
        overlay_values = replacement_overlay_storage_values(
            self._windows_path_separators(page.get("overlay_path")),
            page["width"],
            page["height"],
            page["scale_factor1"],
            page["scale_factor2"],
            original_image_path=page.get("image_path") or "",
        )
        self._execute_insert_values(
            cursor,
            schema,
            "BidPages",
            {
                "UID": assigned_page_uid,
                "BidUID": int(bid_uid),
                "SheetNo": page.get("sheet_no") or "",
                "Name": page.get("name") or "",
                "Width": page["width"],
                "Height": page["height"],
                "ScaleFactor1": page["scale_factor1"],
                "ScaleFactor2": page["scale_factor2"],
                "Show": page["show_mode"],
                "RasterDrawMethod": 1,
                "ScaleStyle": 1,
                "GUID": new_guid,
                "Index1": page.get("index") or 1,
                "Sequence": page.get("sequence") or 1,
                "MultiPageCount": page.get("multi_page_count") or 0,
                "ImagePath": self._windows_path_separators(page.get("image_path")),
                **overlay_values,
                "BidPageFolderUID": folder_uid_val,
            },
            ("UID", "BidUID"),
            "save_cover_sheet_new_page",
        )

    def _update_cover_sheet_page(
        self, cursor, schema, page: dict, local_uid_map
    ) -> None:
        page_uid = int(page["uid"])
        folder_uid_val = self._resolve_folder_uid(
            page.get("folder_uid"),
            local_uid_map,
            invalid_as_none=False,
        )
        overlay_path = self._windows_path_separators(page.get("overlay_path"))
        cursor.execute(
            "SELECT [OverlayImagePath] FROM [BidPages] WHERE [UID]=?",
            page_uid,
        )
        overlay_row = cursor.fetchone()
        _require_page_row(overlay_row, page_uid)
        overlay_replaced = overlay_path_storage_identity(
            overlay_row[0]
        ) != overlay_path_storage_identity(overlay_path)
        overlay_values = {"OverlayImagePath": overlay_path}
        if overlay_replaced:
            overlay_values = replacement_overlay_storage_values(
                overlay_path,
                page["width"],
                page["height"],
                page["scale_factor1"],
                page["scale_factor2"],
                original_image_path=page.get("image_path") or "",
            )
        self._rescale_page_content_for_scale_change(
            cursor,
            schema,
            page_uid,
            page["scale_factor1"],
            page["scale_factor2"],
            rescale_overlay=not overlay_replaced,
        )
        self._execute_update_values(
            cursor,
            schema,
            "BidPages",
            {
                "Width": page["width"],
                "Height": page["height"],
                "ScaleFactor1": page["scale_factor1"],
                "ScaleFactor2": page["scale_factor2"],
                "Show": page["show_mode"],
                "SheetNo": page.get("sheet_no") or "",
                "Index1": page.get("index") or 1,
                "Name": page.get("name") or "",
                "ImagePath": self._windows_path_separators(page.get("image_path")),
                **overlay_values,
                "BidPageFolderUID": folder_uid_val,
                "Sequence": page.get("sequence") or 1,
            },
            ("UID",),
            "[UID]=?",
            [page_uid],
            "save_cover_sheet_page",
        )

    @staticmethod
    def _require_valid_cover_sheet_folder_updates(
        cursor,
        schema,
        bid_uid: int,
        updates: dict,
    ) -> None:
        folder_updates = list(updates.get("folders", []))
        new_folders = list(updates.get("new_folders", []))
        deleted_uids = list(updates.get("deleted_folder_uids", []))
        page_folder_uids = [
            page.get("folder_uid")
            for page in updates.get("pages", [])
            if page.get("folder_uid") not in (None, "", 0, "0")
        ]
        if (
            not folder_updates
            and not new_folders
            and not deleted_uids
            and not page_folder_uids
        ):
            return
        _require_supported_table(
            schema,
            "BidPageFolders",
            SETTINGS_OPERATIONS_MESSAGE_OST_DATABASE_DOES_NOT_SUPPORT_PAGE_FOLDER_PERSISTENCE,
        )
        has_parent_column = schema.column_exists("BidPageFolders", "ParentUID")
        if not has_parent_column and any(
            folder.get("parent_uid") not in (None, "", 0, "0")
            for folder in (*folder_updates, *new_folders)
        ):
            raise RuntimeError(
                SETTINGS_OPERATIONS_MESSAGE_OST_DATABASE_DOES_NOT_SUPPORT_PAGE_FOLDER_HIERARCHY
            )
        schema.require_column("BidPageFolders", "UID")
        schema.require_column("BidPageFolders", "BidUID")
        parent_column = "[ParentUID]" if has_parent_column else "NULL AS [ParentUID]"
        cursor.execute(
            _REQUIRE_VALID_COVER_SHEET_FOLDER_UPDATES_SQL.format(
                parent_column=parent_column
            ),
            bid_uid,
        )
        rows = cursor.fetchall()
        require_valid_unique_bid_owned_uids((row[0] for row in rows), "BidPageFolders")
        parent_by_uid: dict[str, object] = {str(int(row[0])): row[1] for row in rows}
        deleted = {str(int(uid)) for uid in deleted_uids}
        for uid in deleted:
            if uid not in parent_by_uid:
                raise _bidpagefolders_uid_does_not_belong(uid, bid_uid)
            del parent_by_uid[uid]
        for uid, parent_uid in tuple(parent_by_uid.items()):
            if parent_uid not in (None, "", 0, "0") and str(int(parent_uid)) in deleted:
                parent_by_uid[uid] = None
        local_uids: set[str] = set()
        for index, folder in enumerate(new_folders):
            local_uid = str(folder.get("local_uid") or f"__new_folder_{index}")
            if local_uid in local_uids or local_uid in parent_by_uid:
                raise RuntimeError(
                    SETTINGS_OPERATIONS_MESSAGE_BIDPAGEFOLDERS_CONTAINS_DUPLICATE_PENDING_IDENTITY.format(
                        local_uid=local_uid
                    )
                )
            local_uids.add(local_uid)
            parent_by_uid[local_uid] = None

        def resolve_parent(raw_parent_uid) -> str | None:
            if raw_parent_uid in (None, "", 0, "0"):
                return None
            raw_key = str(raw_parent_uid)
            if raw_key in local_uids:
                return raw_key
            try:
                key = str(int(raw_parent_uid))
            except (TypeError, ValueError) as exc:
                raise MissingBidOwnedUidError(
                    SETTINGS_OPERATIONS_MESSAGE_BIDPAGEFOLDERS_PARENT_IS_NOT_AUTHORITATIVE.format(
                        raw_key=raw_key
                    )
                ) from exc
            if key not in parent_by_uid:
                raise _bidpagefolders_uid_does_not_belong(key, bid_uid)
            return key

        for folder in folder_updates:
            uid = str(int(folder["uid"]))
            if uid not in parent_by_uid:
                raise _bidpagefolders_uid_does_not_belong(uid, bid_uid)
            parent_by_uid[uid] = resolve_parent(folder.get("parent_uid"))
        for index, folder in enumerate(new_folders):
            local_uid = str(folder.get("local_uid") or f"__new_folder_{index}")
            parent_by_uid[local_uid] = resolve_parent(folder.get("parent_uid"))
        for page_folder_uid in page_folder_uids:
            resolve_parent(page_folder_uid)
        if has_parent_column:
            require_acyclic_bid_owned_parent_graph(
                parent_by_uid,
                "BidPageFolders",
            )

    @staticmethod
    def _optional_integer(value) -> int | None:
        if value is None:
            return None
        if isinstance(value, bool):
            raise boolean_values_are_not_valid_access()
        if isinstance(value, int):
            return value
        if isinstance(value, str):
            stripped = value.strip()
            return int(stripped) if stripped else None
        raise unsupported_access_integer_value(type(value).__name__)

    def delete_pages(self, db_path: str, page_uids: list[str]) -> bool:
        try:
            with self._connection(db_path) as conn:
                schema = self._schema(conn)
                cursor = conn.cursor()
                page_ints = self._normalize_int_uids(page_uids, "BidPages")
                bid_uid = require_single_bid_scope_for_uids(
                    cursor, "BidPages", page_ints
                )
                self._delete_pages_cascade(cursor, schema, bid_uid, page_ints)
                return True
        except Exception as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.exception("Failed to delete pages in %s", db_path)
            return False

    def update_bid_job_status(
        self, db_path: str, bid_uid: str, job_status_uid: str | None
    ) -> bool:
        try:
            bid_uid_int = int(bid_uid)
            status_uid = self._optional_integer(job_status_uid)
            with self._connection(db_path) as conn:
                schema = self._schema(conn)
                cursor = conn.cursor()
                require_existing_unique_bid_owned_uid_matches(
                    cursor, "Bids", (bid_uid_int,)
                )
                if status_uid is not None and schema.column_exists(
                    "Bids", "JobStatusUID"
                ):
                    require_existing_unique_master_data_uid(
                        cursor, "JobStatuses", status_uid
                    )
                self._execute_update_values(
                    cursor,
                    schema,
                    "Bids",
                    {"JobStatusUID": status_uid},
                    ("UID", "JobStatusUID"),
                    "[UID]=?",
                    [bid_uid_int],
                    "update_bid_job_status",
                )
        except Exception as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.exception(
                "Failed to update job status for bid %s in %s", bid_uid, db_path
            )
            return False
        else:
            return True

    def _normalize_conditions_for_system(
        self, cursor, bid_uid_int: int, metric: bool
    ) -> None:
        schema = self._schema(cursor.connection)
        if schema.optional_table_missing("BidConditions"):
            return
        required = ("UID", "BidUID", "Name")
        if not all(
            schema.column_exists("BidConditions", column) for column in required
        ):
            return
        uom_columns = [
            column
            for column in ("UOM1", "UOM2", "UOM3")
            if schema.column_exists("BidConditions", column)
        ]
        quantity_columns = [
            column
            for column in ("Quantity1", "Quantity2", "Quantity3")
            if schema.column_exists("BidConditions", column)
        ]
        selected_condition_columns = quantity_columns + uom_columns
        select_columns = ["[UID]", "[Name]"] + [
            f"[{column}]" for column in selected_condition_columns
        ]
        cursor.execute(
            _NORMALIZE_CONDITIONS_FOR_SYSTEM_SQL.format(
                select_columns_sql=", ".join(select_columns)
            ),
            bid_uid_int,
        )
        rows = cursor.fetchall()
        for row in rows:
            row_data = dict(
                zip([c.strip("[]") for c in select_columns], row, strict=False)
            )
            uid = row_data["UID"]
            name = row_data["Name"]
            old_u1 = int(row_data.get("UOM1") or 0)
            old_u2 = int(row_data.get("UOM2") or 0)
            old_u3 = int(row_data.get("UOM3") or 0)
            new_u1, new_u2, new_u3 = normalize_uoms_for_calculations(
                (
                    int(row_data.get("Quantity1") or 0),
                    int(row_data.get("Quantity2") or 0),
                    int(row_data.get("Quantity3") or 0),
                ),
                (old_u1, old_u2, old_u3),
                metric,
            )
            uom_values = {}
            if "UOM1" in uom_columns and new_u1 != old_u1:
                uom_values["UOM1"] = new_u1
            if "UOM2" in uom_columns and new_u2 != old_u2:
                uom_values["UOM2"] = new_u2
            if "UOM3" in uom_columns and new_u3 != old_u3:
                uom_values["UOM3"] = new_u3
            try:
                new_name = convert_elevation_in_name(name or "", metric)
            except ValueError as exc:
                self.logger.warning(
                    "Keeping unreadable elevation in condition %s (%r) of bid %s: %s",
                    uid,
                    name,
                    bid_uid_int,
                    exc,
                )
                new_name = name or ""
            name_changed = bool(name) and new_name != name
            if not uom_values and not name_changed:
                continue
            values = dict(uom_values)
            if name_changed:
                values["Name"] = new_name
            self._execute_update_values(
                cursor,
                schema,
                "BidConditions",
                values,
                ("UID", "BidUID"),
                "[UID]=? AND [BidUID]=?",
                [int(uid), bid_uid_int],
                "normalize_conditions_for_system",
            )

    def _delete_pages_cascade(
        self, cursor, schema, bid_uid: int, page_ints: list[int]
    ) -> None:
        self._clear_deleted_page_master_and_comment_references(
            cursor, schema, bid_uid, page_ints
        )
        deleted_takeoff_uids = self._clear_deleted_page_takeoff_references(
            cursor, schema, bid_uid, page_ints
        )
        self._delete_deleted_takeoff_dependents(cursor, schema, deleted_takeoff_uids)
        self._delete_deleted_page_children(cursor, schema, page_ints)
        self._delete_deleted_page_views_and_selection(cursor, schema, page_ints)
        self._require_write_columns(schema, "BidPages", ("UID",))
        self._execute_uid_in_delete_chunks(cursor, "BidPages", "UID", page_ints)

    def _clear_deleted_page_master_and_comment_references(
        self, cursor, schema, bid_uid: int, page_ints: list[int]
    ) -> None:
        if schema.column_exists("BidPages", "MasterPageUID"):
            for page_chunk in self._iter_access_chunks(page_ints):
                where_sql, where_params = self._uid_where_clause(
                    "MasterPageUID", page_chunk
                )
                cursor.execute(
                    _DELETE_PAGES_CASCADE_UPDATE_SQL.format(where_sql=where_sql),
                    bid_uid,
                    *where_params,
                )
        if not schema.optional_table_missing("BidComments") and all(
            schema.column_exists("BidComments", column)
            for column in ("UID", "BidUID", "BidPageUID", "ParentCommentUID")
        ):
            deleted_comment_rows = []
            for page_chunk in self._iter_access_chunks(page_ints):
                where_sql, where_params = self._uid_where_clause(
                    "BidPageUID", page_chunk
                )
                cursor.execute(
                    _DELETE_PAGES_CASCADE_SELECT_SQL.format(where_sql=where_sql),
                    bid_uid,
                    *where_params,
                )
                deleted_comment_rows.extend(cursor.fetchall())
            require_valid_unique_bid_owned_uids(
                (row[0] for row in deleted_comment_rows), "BidComments"
            )
            deleted_comment_uids = [int(row[0]) for row in deleted_comment_rows]
            for comment_chunk in self._iter_access_chunks(deleted_comment_uids):
                where_sql, where_params = self._uid_where_clause(
                    "ParentCommentUID", comment_chunk
                )
                cursor.execute(
                    _DELETE_PAGES_CASCADE_UPDATE_2_SQL.format(where_sql=where_sql),
                    bid_uid,
                    *where_params,
                )

    def _clear_deleted_page_takeoff_references(
        self, cursor, schema, bid_uid: int, page_ints: list[int]
    ) -> list[int]:
        deleted_takeoff_uids: list[int] = []
        if not schema.optional_table_missing("BidTakeoffs") and all(
            schema.column_exists("BidTakeoffs", column)
            for column in ("UID", "BidUID", "BidPageUID")
        ):
            deleted_takeoff_rows = []
            for page_chunk in self._iter_access_chunks(page_ints):
                where_sql, where_params = self._uid_where_clause(
                    "BidPageUID", page_chunk
                )
                cursor.execute(
                    _DELETE_PAGES_CASCADE_SELECT_2_SQL.format(where_sql=where_sql),
                    bid_uid,
                    *where_params,
                )
                deleted_takeoff_rows.extend(cursor.fetchall())
            require_valid_unique_bid_owned_uids(
                (row[0] for row in deleted_takeoff_rows), "BidTakeoffs"
            )
            deleted_takeoff_uids = [int(row[0]) for row in deleted_takeoff_rows]
            for reference_column in TAKEOFF_SELF_REFERENCE_COLUMNS:
                if not schema.column_exists("BidTakeoffs", reference_column):
                    continue
                for uid_chunk in self._iter_access_chunks(deleted_takeoff_uids):
                    where_sql, where_params = self._uid_where_clause(
                        reference_column, uid_chunk
                    )
                    cursor.execute(
                        _DELETE_PAGES_CASCADE_UPDATE_3_SQL.format(
                            reference_column=bracketed(reference_column),
                            where_sql=where_sql,
                        ),
                        bid_uid,
                        *where_params,
                    )
        return deleted_takeoff_uids

    def _delete_deleted_takeoff_dependents(
        self, cursor, schema, deleted_takeoff_uids: list[int]
    ) -> None:
        if not schema.optional_table_missing("BidPercents") and schema.column_exists(
            "BidPercents", "BidTakeoffUID"
        ):
            self._execute_uid_in_delete_chunks(
                cursor,
                "BidPercents",
                "BidTakeoffUID",
                deleted_takeoff_uids,
            )
        for child in TAKEOFF_REFERENCE_TABLES:
            if schema.optional_table_missing(child):
                continue
            for reference_column in TAKEOFF_ANNOTATION_REFERENCE_COLUMNS:
                if not schema.column_exists(child, reference_column):
                    continue
                self._execute_uid_in_delete_chunks(
                    cursor,
                    child,
                    reference_column,
                    deleted_takeoff_uids,
                )

    def _delete_deleted_page_children(
        self, cursor, schema, page_ints: list[int]
    ) -> None:
        if (
            not schema.optional_table_missing("AffectDPCTypGroupViews")
            and not schema.optional_table_missing("BidTypGroupViews")
            and schema.column_exists("AffectDPCTypGroupViews", "BidTypGroupViewUID")
            and schema.column_exists("BidTypGroupViews", "UID")
            and schema.column_exists("BidTypGroupViews", "BidPageUID")
        ):
            for page_chunk in self._iter_access_chunks(page_ints):
                where_sql, where_params = self._uid_where_clause(
                    "BidPageUID", page_chunk
                )
                cursor.execute(
                    _DELETE_PAGES_CASCADE_DELETE_SQL.format(where_sql=where_sql),
                    *where_params,
                )
        for table in PAGE_DELETE_CHILD_TABLES:
            try:
                if schema.optional_table_missing(table) or not schema.column_exists(
                    table, "BidPageUID"
                ):
                    continue
                self._execute_uid_in_delete_chunks(
                    cursor, table, "BidPageUID", page_ints
                )
            except pyodbc.Error as exc:
                if self._record_caught_mutation_error(exc):
                    raise
                self.logger.warning(
                    "Failed to delete from %s for pages %s: %s",
                    table,
                    page_ints,
                    exc,
                )
        if not schema.optional_table_missing("BidTakeoffs") and schema.column_exists(
            "BidTakeoffs", "BidPageUID"
        ):
            self._execute_uid_in_delete_chunks(
                cursor, "BidTakeoffs", "BidPageUID", page_ints
            )

    def _delete_deleted_page_views_and_selection(
        self, cursor, schema, page_ints: list[int]
    ) -> None:
        if (
            not schema.optional_table_missing("BidHotLinks")
            and not schema.optional_table_missing("BidNamedViews")
            and schema.column_exists("BidHotLinks", "BidPageViewUID")
            and schema.column_exists("BidNamedViews", "UID")
            and schema.column_exists("BidNamedViews", "BidPageUID")
        ):
            for page_chunk in self._iter_access_chunks(page_ints):
                where_sql, where_params = self._uid_where_clause(
                    "BidPageUID", page_chunk
                )
                cursor.execute(
                    _DELETE_PAGES_CASCADE_DELETE_2_SQL.format(where_sql=where_sql),
                    *where_params,
                )
        if not schema.optional_table_missing("BidHotLinks") and schema.column_exists(
            "BidHotLinks", "BidPageUID"
        ):
            self._execute_uid_in_delete_chunks(
                cursor, "BidHotLinks", "BidPageUID", page_ints
            )
        if not schema.optional_table_missing("BidNamedViews") and schema.column_exists(
            "BidNamedViews", "BidPageUID"
        ):
            self._execute_uid_in_delete_chunks(
                cursor, "BidNamedViews", "BidPageUID", page_ints
            )
        if not schema.optional_table_missing("BidSettings") and schema.column_exists(
            "BidSettings", "BidPageSelectedUID"
        ):
            self._execute_uid_in_update_chunks(
                cursor,
                "BidSettings",
                "BidPageSelectedUID",
                {"BidPageSelectedUID": None},
                page_ints,
            )
        if all(
            schema.column_exists("Bids", column)
            for column in ("CoverSheetSelItemType", "CoverSheetSelItemUID")
        ):
            for page_chunk in self._iter_access_chunks(page_ints):
                where_sql, where_params = self._uid_where_clause(
                    "CoverSheetSelItemUID", page_chunk
                )
                cursor.execute(
                    _DELETE_PAGES_CASCADE_UPDATE_4_SQL.format(where_sql=where_sql),
                    COVER_SHEET_PAGE_SELECTION_TYPE,
                    *where_params,
                )

    def save_job_statuses(
        self, db_path: str, changes: dict[str, Any]
    ) -> dict[str, str] | None:
        uid_map: dict[str, str] = {}
        try:
            with self._connection(db_path) as conn:
                schema = self._schema(conn)
                _require_supported_table(
                    schema,
                    "JobStatuses",
                    SETTINGS_OPERATIONS_MESSAGE_OST_DATABASE_DOES_NOT_SUPPORT_JOB_STATUSES,
                )
                cursor = conn.cursor()
                self._require_write_columns(schema, "JobStatuses", ("UID",))
                new_statuses = list(changes.get("new", []))
                self._require_unique_correlation_uids(
                    (status.get("uid") for status in new_statuses), "JobStatuses"
                )
                deleted_uid_ints = self._normalize_int_uids(
                    changes.get("deleted_uids", []), "JobStatuses"
                )
                self._require_unique_master_data_targets(
                    cursor, "JobStatuses", deleted_uid_ints
                )
                if deleted_uid_ints:
                    if not schema.optional_table_missing(
                        "Bids"
                    ) and schema.column_exists("Bids", "JobStatusUID"):
                        self._execute_uid_in_update_chunks(
                            cursor,
                            "Bids",
                            "JobStatusUID",
                            {"JobStatusUID": None},
                            deleted_uid_ints,
                        )
                    self._execute_uid_in_delete_chunks(
                        cursor, "JobStatuses", "UID", deleted_uid_ints
                    )
                for s in changes.get("updated", []):
                    uid = s.get("uid")
                    if uid is None:
                        continue
                    try:
                        uid_int = int(uid)
                        _require_unique_master_data_row(cursor, "JobStatuses", uid_int)
                        locked_val = -1 if s.get("locked") else 0
                        self._execute_update_values(
                            cursor,
                            schema,
                            "JobStatuses",
                            {
                                "Name": s.get("name", ""),
                                "Locked": locked_val,
                                "Sequence": s.get("sequence", 0),
                            },
                            ("UID", "Name"),
                            "[UID]=?",
                            [uid_int],
                            "save_job_status",
                        )
                    except (pyodbc.Error, ValueError) as exc:
                        if self._record_caught_mutation_error(exc):
                            raise
                new_status_uids = tuple(
                    self._next_uids_preserving_references(
                        cursor, schema, "JobStatuses", len(new_statuses)
                    )
                )
                for s, assigned_uid in zip(new_statuses, new_status_uids, strict=False):
                    try:
                        locked_val = -1 if s.get("locked") else 0
                        self._execute_insert_values(
                            cursor,
                            schema,
                            "JobStatuses",
                            {
                                "UID": assigned_uid,
                                "Name": s.get("name", "New Status"),
                                "Locked": locked_val,
                                "Sequence": s.get("sequence", 0),
                            },
                            ("UID", "Name"),
                            "save_job_status_new",
                        )
                        uid_map[str(s.get("uid", ""))] = str(assigned_uid)
                    except pyodbc.Error as exc:
                        if self._record_caught_mutation_error(exc):
                            raise
                return uid_map
        except Exception as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.exception("Failed to save job statuses in %s", db_path)
            return None

    def save_employees(self, db_path: str, changes: dict) -> dict | None:
        uid_map: dict = {}
        try:
            with self._connection(db_path) as conn:
                schema = self._schema(conn)
                _require_supported_table(
                    schema,
                    "Employees",
                    SETTINGS_OPERATIONS_MESSAGE_OST_DATABASE_DOES_NOT_SUPPORT_EMPLOYEES,
                )
                cursor = conn.cursor()
                self._require_write_columns(schema, "Employees", ("UID",))
                new_employees = list(changes.get("new", []))
                self._require_unique_correlation_uids(
                    (employee.uid for employee in new_employees), "Employees"
                )
                employee_changes = [
                    *changes.get("updated", []),
                    *new_employees,
                ]
                pay_class_uids = {
                    int(employee.pay_class_uid)
                    for employee in employee_changes
                    if employee.pay_class_uid
                    and not str(employee.pay_class_uid).startswith("new_")
                }
                for pay_class_uid in sorted(pay_class_uids):
                    require_existing_unique_master_data_uid(
                        cursor, "PayClasses", pay_class_uid
                    )
                deleted_uid_ints = self._normalize_int_uids(
                    changes.get("deleted_uids", []), "Employees"
                )
                self._require_unique_master_data_targets(
                    cursor, "Employees", deleted_uid_ints
                )
                if deleted_uid_ints:
                    self._delete_employees_cascade(cursor, schema, deleted_uid_ints)
                for e in changes.get("updated", []):
                    uid = e.uid
                    if uid is None:
                        continue
                    try:
                        uid_int = int(uid)
                        _require_unique_master_data_row(cursor, "Employees", uid_int)
                        raw_pc_uid = e.pay_class_uid
                        pc_uid_val = (
                            int(raw_pc_uid)
                            if raw_pc_uid and not str(raw_pc_uid).startswith("new_")
                            else None
                        )
                        self._execute_update_values(
                            cursor,
                            schema,
                            "Employees",
                            {
                                "EmployeeNo": e.employee_no,
                                "FirstName": e.first_name,
                                "LastName": e.last_name,
                                "Address1": e.address1,
                                "Address2": e.address2,
                                "City": e.city,
                                "State": e.state,
                                "Zip": e.zip,
                                "HomePhone": e.home_phone,
                                "MobilePhone": e.mobile_phone,
                                "EMail": e.email,
                                "PayClassUID": pc_uid_val,
                            },
                            ("UID",),
                            "[UID]=?",
                            [uid_int],
                            "save_employee",
                        )
                    except (pyodbc.Error, ValueError) as exc:
                        if self._record_caught_mutation_error(exc):
                            raise
                new_employee_uids = tuple(
                    self._next_uids_preserving_references(
                        cursor, schema, "Employees", len(new_employees)
                    )
                )
                for e, assigned_uid in zip(
                    new_employees, new_employee_uids, strict=False
                ):
                    try:
                        raw_pc_uid = e.pay_class_uid
                        pc_uid_val = (
                            int(raw_pc_uid)
                            if raw_pc_uid and not str(raw_pc_uid).startswith("new_")
                            else None
                        )
                        self._execute_insert_values(
                            cursor,
                            schema,
                            "Employees",
                            {
                                "UID": assigned_uid,
                                "EmployeeNo": e.employee_no,
                                "FirstName": e.first_name,
                                "LastName": e.last_name,
                                "Address1": e.address1,
                                "Address2": e.address2,
                                "City": e.city,
                                "State": e.state,
                                "Zip": e.zip,
                                "HomePhone": e.home_phone,
                                "MobilePhone": e.mobile_phone,
                                "EMail": e.email,
                                "PayClassUID": pc_uid_val,
                            },
                            ("UID",),
                            "save_employee_new",
                        )
                        uid_map[str(e.uid)] = str(assigned_uid)
                    except (pyodbc.Error, ValueError) as exc:
                        if self._record_caught_mutation_error(exc):
                            raise
                return uid_map
        except Exception as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.exception("Failed to save employees in %s", db_path)
            return None

    def _delete_employees_cascade(
        self, cursor, schema, deleted_uid_ints: list[int]
    ) -> None:
        if not schema.optional_table_missing("Bids"):
            for role_column in (
                "EstimatorUID",
                "PrManagerUID",
                "JobSiteManagerUID",
            ):
                if schema.column_exists("Bids", role_column):
                    self._execute_uid_in_update_chunks(
                        cursor,
                        "Bids",
                        role_column,
                        {role_column: None},
                        deleted_uid_ints,
                    )
        if not schema.optional_table_missing(
            "BidDPCSubscribers"
        ) and schema.column_exists("BidDPCSubscribers", "BidEmployeeUID"):
            self._execute_uid_in_delete_chunks(
                cursor,
                "BidDPCSubscribers",
                "BidEmployeeUID",
                deleted_uid_ints,
            )
        if (
            not schema.optional_table_missing("BidTimeCards")
            and not schema.optional_table_missing("BidEmployees")
            and schema.column_exists("BidTimeCards", "BidEmployeeUID")
            and schema.column_exists("BidEmployees", "UID")
            and schema.column_exists("BidEmployees", "EmployeeUID")
        ):
            for uid_chunk in self._iter_access_chunks(deleted_uid_ints):
                where_sql, where_params = self._uid_where_clause(
                    "EmployeeUID", uid_chunk
                )
                cursor.execute(
                    _SAVE_EMPLOYEES_SQL.format(where_sql=where_sql),
                    *where_params,
                )
        if not schema.optional_table_missing("BidEmployees") and schema.column_exists(
            "BidEmployees", "EmployeeUID"
        ):
            self._execute_uid_in_delete_chunks(
                cursor,
                "BidEmployees",
                "EmployeeUID",
                deleted_uid_ints,
            )
        try:
            if not schema.optional_table_missing(
                "ConditionSets"
            ) and schema.column_exists("ConditionSets", "EmployeeUID"):
                self._execute_uid_in_update_chunks(
                    cursor,
                    "ConditionSets",
                    "EmployeeUID",
                    {"EmployeeUID": None},
                    deleted_uid_ints,
                )
        except pyodbc.Error as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.warning(
                "Failed to clear ConditionSets.EmployeeUID for %s: %s",
                deleted_uid_ints,
                exc,
            )
        self._execute_uid_in_delete_chunks(cursor, "Employees", "UID", deleted_uid_ints)

    def save_pay_classes(
        self, db_path: str, changes: dict[str, Any]
    ) -> dict[str, str] | None:
        uid_map: dict[str, str] = {}
        try:
            with self._connection(db_path) as conn:
                schema = self._schema(conn)
                _require_supported_table(
                    schema,
                    "PayClasses",
                    SETTINGS_OPERATIONS_MESSAGE_OST_DATABASE_DOES_NOT_SUPPORT_PAY_CLASSES,
                )
                cursor = conn.cursor()
                self._require_write_columns(schema, "PayClasses", ("UID",))
                new_pay_classes = list(changes.get("new", []))
                self._require_unique_correlation_uids(
                    (pay_class.get("uid") for pay_class in new_pay_classes),
                    "PayClasses",
                )
                deleted_uid_ints = self._normalize_int_uids(
                    changes.get("deleted_uids", []), "PayClasses"
                )
                self._require_unique_master_data_targets(
                    cursor, "PayClasses", deleted_uid_ints
                )
                if deleted_uid_ints:
                    if not schema.optional_table_missing(
                        "Employees"
                    ) and schema.column_exists("Employees", "PayClassUID"):
                        self._execute_uid_in_update_chunks(
                            cursor,
                            "Employees",
                            "PayClassUID",
                            {"PayClassUID": None},
                            deleted_uid_ints,
                        )
                    if not schema.optional_table_missing(
                        "BidEmployees"
                    ) and schema.column_exists("BidEmployees", "PayClassUID"):
                        self._execute_uid_in_update_chunks(
                            cursor,
                            "BidEmployees",
                            "PayClassUID",
                            {"PayClassUID": None},
                            deleted_uid_ints,
                        )
                    self._execute_uid_in_delete_chunks(
                        cursor, "PayClasses", "UID", deleted_uid_ints
                    )
                for pc in changes.get("updated", []):
                    uid = pc.get("uid")
                    if uid is None:
                        continue
                    try:
                        uid_int = int(uid)
                        _require_unique_master_data_row(cursor, "PayClasses", uid_int)
                        self._execute_update_values(
                            cursor,
                            schema,
                            "PayClasses",
                            {"Name": pc.get("name", "")},
                            ("UID", "Name"),
                            "[UID]=?",
                            [uid_int],
                            "save_pay_class",
                        )
                    except (pyodbc.Error, ValueError) as exc:
                        if self._record_caught_mutation_error(exc):
                            raise
                new_pay_class_uids = tuple(
                    self._next_uids_preserving_references(
                        cursor, schema, "PayClasses", len(new_pay_classes)
                    )
                )
                for pc, assigned_uid in zip(
                    new_pay_classes, new_pay_class_uids, strict=False
                ):
                    try:
                        self._execute_insert_values(
                            cursor,
                            schema,
                            "PayClasses",
                            {
                                "UID": assigned_uid,
                                "Name": pc.get(
                                    "name", SETTINGS_OPERATIONS_LABEL_NEW_PAY_CLASS
                                ),
                            },
                            ("UID", "Name"),
                            "save_pay_class_new",
                        )
                        uid_map[str(pc.get("uid", ""))] = str(assigned_uid)
                    except pyodbc.Error as exc:
                        if self._record_caught_mutation_error(exc):
                            raise
                return uid_map
        except Exception as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.exception("Failed to save pay classes in %s", db_path)
            return None

    def save_condition_types(self, db_path: str, changes: dict) -> dict | None:
        uid_map: dict = {}
        try:
            with self._connection(db_path) as conn:
                schema = self._schema(conn)
                _require_supported_table(
                    schema,
                    "CdnTypes",
                    SETTINGS_OPERATIONS_MESSAGE_OST_DATABASE_DOES_NOT_SUPPORT_CONDITION_TYPES,
                )
                cursor = conn.cursor()
                self._require_write_columns(schema, "CdnTypes", ("UID",))
                new_condition_types = list(changes.get("new", []))
                self._require_unique_correlation_uids(
                    (item.get("uid") for item in new_condition_types), "CdnTypes"
                )
                deletion_uid_ints = self._normalize_int_uids(
                    changes.get("deleted_uids", []), "CdnTypes"
                )
                self._require_unique_master_data_targets(
                    cursor, "CdnTypes", deletion_uid_ints
                )
                if not schema.optional_table_missing(
                    "BidConditions"
                ) and schema.column_exists("BidConditions", "CdnTypeUID"):
                    for uid_chunk in self._iter_access_chunks(deletion_uid_ints):
                        try:
                            where_sql, where_params = self._uid_where_clause(
                                "CdnTypeUID", uid_chunk
                            )
                            cursor.execute(
                                _SAVE_CONDITION_TYPES_SQL.format(where_sql=where_sql),
                                *where_params,
                            )
                            row = cursor.fetchone()
                            if row:
                                self.logger.warning(
                                    "Refusing to delete condition types in use: %s",
                                    deletion_uid_ints,
                                )
                                return None
                        except pyodbc.Error as exc:
                            if self._record_caught_mutation_error(exc):
                                raise
                            self.logger.warning(
                                "Failed to validate condition type usage for %s: %s",
                                deletion_uid_ints,
                                exc,
                            )
                            return None
                self._execute_uid_in_delete_chunks(
                    cursor, "CdnTypes", "UID", deletion_uid_ints
                )
                for item in changes.get("updated", []):
                    uid = item.get("uid")
                    if uid is None:
                        continue
                    try:
                        uid_int = int(uid)
                        _require_unique_master_data_row(cursor, "CdnTypes", uid_int)
                        self._execute_update_values(
                            cursor,
                            schema,
                            "CdnTypes",
                            {"Name": item.get("name", "")},
                            ("UID", "Name"),
                            "[UID]=?",
                            [uid_int],
                            "save_condition_type",
                        )
                    except (pyodbc.Error, ValueError) as exc:
                        if self._record_caught_mutation_error(exc):
                            raise
                new_condition_type_uids = tuple(
                    self._next_uids_preserving_references(
                        cursor, schema, "CdnTypes", len(new_condition_types)
                    )
                )
                for item, assigned_uid in zip(
                    new_condition_types, new_condition_type_uids, strict=False
                ):
                    temp_uid = str(item.get("uid", ""))
                    try:
                        self._execute_insert_values(
                            cursor,
                            schema,
                            "CdnTypes",
                            {
                                "UID": assigned_uid,
                                "Name": item.get(
                                    "name", SETTINGS_OPERATIONS_LABEL_NEW_CONDITION_TYPE
                                ),
                            },
                            ("UID", "Name"),
                            "save_condition_type_new",
                        )
                        uid_map[temp_uid] = str(assigned_uid)
                    except pyodbc.Error as exc:
                        if self._record_caught_mutation_error(exc):
                            raise
                return uid_map
        except Exception as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.exception("Failed to save condition types in %s", db_path)
            return None

    @staticmethod
    def _require_valid_bid_area_changes(
        cursor,
        schema,
        bid_uid: int,
        changes: BidAreaChangeset,
    ) -> None:
        schema.require_column("BidAreas", "UID")
        schema.require_column("BidAreas", "BidUID")
        has_parent_column = schema.column_exists("BidAreas", "ParentUID")
        parent_column = "[ParentUID]" if has_parent_column else "NULL AS [ParentUID]"
        cursor.execute(
            _REQUIRE_VALID_BID_AREA_CHANGES_SQL.format(parent_column=parent_column),
            bid_uid,
        )
        rows = cursor.fetchall()
        require_valid_unique_bid_owned_uids((row[0] for row in rows), "BidAreas")
        existing_parent_by_uid = {
            str(int(row[0])): (
                None if row[1] in (None, "", 0, "0") else str(int(row[1]))
            )
            for row in rows
        }
        deleted_uids = [str(uid) for uid in changes.deleted_uids]
        updated_uids = [str(area.uid) for area in changes.updated]
        require_valid_unique_bid_owned_uids(deleted_uids, "BidAreas")
        require_valid_unique_bid_owned_uids(updated_uids, "BidAreas")
        deleted = {str(int(uid)) for uid in deleted_uids}
        updated = {str(int(uid)) for uid in updated_uids}
        overlap = deleted & updated
        if overlap:
            uid = min(overlap, key=int)
            raise bidareas_uid_cannot_be_updated(uid)
        missing_targets = (deleted | updated) - set(existing_parent_by_uid)
        if missing_targets:
            uid = min(missing_targets, key=int)
            raise _bidareas_uid_does_not_belong(uid, bid_uid)
        pending_uids: set[str] = set()
        for area in changes.new:
            local_uid = str(area.uid)
            if (
                not local_uid
                or local_uid in pending_uids
                or local_uid in existing_parent_by_uid
            ):
                raise RuntimeError(
                    SETTINGS_OPERATIONS_MESSAGE_BIDAREAS_CONTAINS_DUPLICATE_PENDING_IDENTITY.format(
                        pending_identity=local_uid or "<missing>"
                    )
                )
            pending_uids.add(local_uid)
        final_parent_by_uid = {
            uid: parent_uid
            for uid, parent_uid in existing_parent_by_uid.items()
            if uid not in deleted
        }
        final_parent_by_uid.update(dict.fromkeys(pending_uids))

        def resolve_parent(raw_parent_uid, child_uid: str) -> str | None:
            if raw_parent_uid in (None, "", 0, "0"):
                return None
            raw_key = str(raw_parent_uid)
            if raw_key in pending_uids:
                parent_uid = raw_key
            else:
                try:
                    parent_uid = str(int(raw_parent_uid))
                except (TypeError, ValueError) as exc:
                    raise _bidareas_uid_has_a_non_authoritative(
                        child_uid, raw_key
                    ) from exc
            if parent_uid not in final_parent_by_uid:
                raise _bidareas_uid_references_missing_bidareas_uid(
                    child_uid, parent_uid
                )
            return parent_uid

        for area in changes.updated:
            uid = str(int(area.uid))
            final_parent_by_uid[uid] = resolve_parent(area.parent_uid, uid)
        for area in changes.new:
            uid = str(area.uid)
            final_parent_by_uid[uid] = resolve_parent(area.parent_uid, uid)
        for uid, parent_uid in tuple(final_parent_by_uid.items()):
            final_parent_by_uid[uid] = resolve_parent(parent_uid, uid)
        if not has_parent_column and any(
            parent_uid is not None for parent_uid in final_parent_by_uid.values()
        ):
            raise RuntimeError(
                SETTINGS_OPERATIONS_MESSAGE_OST_DATABASE_DOES_NOT_SUPPORT_BID_AREA_HIERARCHY
            )
        require_acyclic_bid_owned_parent_graph(final_parent_by_uid, "BidAreas")

    @staticmethod
    def _order_new_bid_areas_for_insert(new_areas: list) -> list:
        areas_by_uid = {}
        for area in new_areas:
            uid = str(area.uid)
            areas_by_uid[uid] = area
        ordered = []
        appended = set()
        for area in new_areas:
            chain = []
            chain_uids = set()
            current = area
            while current is not None and str(current.uid) not in appended:
                uid = str(current.uid)
                if uid in chain_uids:
                    raise ValueError(
                        SETTINGS_OPERATIONS_MESSAGE_NEW_BID_AREA_PARENT_GRAPH_CONTAINS
                    )
                chain.append(current)
                chain_uids.add(uid)
                current = areas_by_uid.get(str(current.parent_uid))
            for ancestor in reversed(chain):
                ordered.append(ancestor)
                appended.add(str(ancestor.uid))
        return ordered

    def save_bid_areas(
        self, db_path: str, bid_uid: str, changes: BidAreaChangeset
    ) -> dict:
        uid_map: dict = {}
        try:
            with self._connection(db_path) as conn:
                schema = self._schema(conn)
                _require_supported_table(
                    schema,
                    "BidAreas",
                    SETTINGS_OPERATIONS_MESSAGE_OST_DATABASE_DOES_NOT_SUPPORT_BID_AREAS,
                )
                cursor = conn.cursor()
                require_existing_unique_bid_owned_uid_matches(
                    cursor, "Bids", (bid_uid,)
                )
                new_areas = list(changes.new)
                self._require_unique_correlation_uids(
                    (area.uid for area in new_areas), "BidAreas"
                )
                self._require_valid_bid_area_changes(
                    cursor,
                    schema,
                    int(bid_uid),
                    changes,
                )
                existing_area_uids = list(changes.deleted_uids)
                existing_area_uids.extend(area.uid for area in changes.updated)
                require_unique_bid_owned_uid_matches(
                    cursor, "BidAreas", existing_area_uids
                )
                for uid in changes.deleted_uids:
                    try:
                        self._delete_bid_area(cursor, schema, int(uid))
                    except (pyodbc.Error, ValueError) as exc:
                        if self._record_caught_mutation_error(exc):
                            raise
                ordered_new_areas = self._order_new_bid_areas_for_insert(new_areas)
                new_area_uids = tuple(
                    self._next_uids_preserving_references(
                        cursor, schema, "BidAreas", len(new_areas)
                    )
                )
                uid_map.update(
                    {
                        area.uid: str(assigned_uid)
                        for area, assigned_uid in zip(
                            new_areas, new_area_uids, strict=False
                        )
                    }
                )
                for area in ordered_new_areas:
                    try:
                        assigned_uid = int(uid_map[area.uid])
                        raw_parent_uid = uid_map.get(area.parent_uid, area.parent_uid)
                        parent_val = int(raw_parent_uid) if raw_parent_uid else None
                        new_guid = "{" + str(uuid.uuid4()).upper() + "}"
                        self._execute_insert_values(
                            cursor,
                            schema,
                            "BidAreas",
                            {
                                "UID": assigned_uid,
                                "BidUID": int(bid_uid),
                                "ParentUID": parent_val,
                                "Name": area.name,
                                "Sequence": area.sequence,
                                "WasSent": 0,
                                "GUID": new_guid,
                            },
                            ("UID", "BidUID", "Name"),
                            "save_bid_area_new",
                        )
                    except pyodbc.Error as exc:
                        if self._record_caught_mutation_error(exc):
                            raise
                for area in changes.updated:
                    try:
                        raw_parent_uid = uid_map.get(area.parent_uid, area.parent_uid)
                        parent_val = int(raw_parent_uid) if raw_parent_uid else None
                        self._execute_update_values(
                            cursor,
                            schema,
                            "BidAreas",
                            {
                                "Name": area.name,
                                "ParentUID": parent_val,
                                "Sequence": area.sequence,
                            },
                            ("UID", "Name"),
                            "[UID]=?",
                            [int(area.uid)],
                            "save_bid_area",
                        )
                    except (pyodbc.Error, ValueError) as exc:
                        if self._record_caught_mutation_error(exc):
                            raise
        except Exception as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.exception(
                "Failed to save bid areas for bid %s in %s", bid_uid, db_path
            )
            return {}
        return uid_map

    def _delete_bid_area(self, cursor, schema, uid_int: int) -> None:
        if not schema.optional_table_missing(
            "BidPageSettings"
        ) and schema.column_exists("BidPageSettings", "BidAreaUID"):
            cursor.execute(
                "UPDATE [BidPageSettings] SET [BidAreaUID]=NULL WHERE [BidAreaUID]=?",
                uid_int,
            )
        if not schema.optional_table_missing("BidTakeoffs") and schema.column_exists(
            "BidTakeoffs", "BidAreaUID"
        ):
            cursor.execute(
                "UPDATE [BidTakeoffs] SET [BidAreaUID]=NULL WHERE [BidAreaUID]=?",
                uid_int,
            )
        if not schema.optional_table_missing("BidAreaTranslations"):
            translation_columns = tuple(
                column
                for column in ("MasterAreaUID", "TranslateAreaUID")
                if schema.column_exists("BidAreaTranslations", column)
            )
        else:
            translation_columns = ()
        if translation_columns:
            cursor.execute(
                _SAVE_BID_AREAS_DELETE_SQL.format(
                    translation_columns_sql=" OR ".join(
                        f"[{column}]=?" for column in translation_columns
                    )
                ),
                *(uid_int for _column in translation_columns),
            )
        for table in (
            "BidTakeoffTotals",
            "BidLaborCostCodeTotals",
            "BidTypicalGroupTotals",
        ):
            if schema.optional_table_missing(table) or not schema.column_exists(
                table, "BidAreaUID"
            ):
                continue
            cursor.execute(
                _SAVE_BID_AREAS_DELETE_2_SQL.format(table=bracketed(table)),
                uid_int,
            )
        try:
            if not schema.optional_table_missing(
                "BidTimeCards"
            ) and schema.column_exists("BidTimeCards", "BidAreaUID"):
                cursor.execute(
                    "DELETE FROM [BidTimeCards] WHERE [BidAreaUID]=?",
                    uid_int,
                )
        except pyodbc.Error as exc:
            if self._record_caught_mutation_error(exc):
                raise
        try:
            if not schema.optional_table_missing(
                "BidTypAreaCounts"
            ) and schema.column_exists("BidTypAreaCounts", "BidAreaUID"):
                cursor.execute(
                    "DELETE FROM [BidTypAreaCounts] WHERE [BidAreaUID]=?",
                    uid_int,
                )
        except pyodbc.Error as exc:
            if self._record_caught_mutation_error(exc):
                raise
        self._require_write_columns(schema, "BidAreas", ("UID",))
        cursor.execute("DELETE FROM [BidAreas] WHERE [UID]=?", uid_int)

    def save_bid_selected_page(self, db_path: str, bid_uid: str, page_uid: str) -> bool:
        try:
            page_val = int(page_uid) if page_uid else None
        except ValueError:
            page_val = None
        try:
            with self._connection(db_path) as conn:
                schema = self._schema(conn)
                _require_supported_table(
                    schema,
                    "BidSettings",
                    SETTINGS_OPERATIONS_MESSAGE_OST_DATABASE_DOES_NOT_SUPPORT_SELECTED_PAGE_PERSISTENCE,
                )
                self._require_write_columns(
                    schema, "BidSettings", ("BidUID", "BidPageSelectedUID")
                )
                cursor = conn.cursor()
                require_existing_unique_bid_owned_uid_matches(
                    cursor, "Bids", (bid_uid,)
                )
                fetch_optional_bid_settings_row(cursor, int(bid_uid), ("BidUID",))
                if page_val is not None:
                    self._require_write_columns(schema, "BidPages", ("UID", "BidUID"))
                    cursor.execute(
                        "SELECT UID FROM [BidPages] WHERE UID=? AND BidUID=?",
                        page_val,
                        int(bid_uid),
                    )
                    if cursor.fetchone() is None:
                        return False
                cursor.execute(
                    "UPDATE [BidSettings] SET [BidPageSelectedUID]=? WHERE [BidUID]=?",
                    page_val,
                    int(bid_uid),
                )
                if cursor.rowcount == 0:
                    self._execute_insert_values(
                        cursor,
                        schema,
                        "BidSettings",
                        {"BidUID": int(bid_uid), "BidPageSelectedUID": page_val},
                        ("BidUID", "BidPageSelectedUID"),
                        "save_bid_selected_page",
                    )
                return True
        except Exception as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.exception(
                "Failed to save bid selected page for bid %s in %s",
                bid_uid,
                db_path,
            )
            return False
