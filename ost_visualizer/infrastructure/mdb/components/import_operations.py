from collections.abc import Callable
from typing import Any

import pyodbc

from ....domain.dtos.raw_bid_data_dto import RawBidData
from ....domain.services.ost_text_values import parse_ost_datetime
from ...database.connection_wrapper import ConnectionWrapper
from ...database.master_data_identity import (
    MasterDataCandidateIndex,
    add_master_data_candidate,
    build_master_data_candidate_index,
    master_data_identity_key,
    require_unambiguous_incoming_identities,
    require_unique_master_data_uids,
    resolve_master_data_candidate,
)
from ...database.settings_cardinality import (
    fetch_optional_global_settings_row,
    normalize_next_bid_number,
    persist_next_bid_number,
    require_writable_bid_number_allocator,
)
from ...database.sql_text import bracketed
from ..raw_bid_integrity import BID_RELATIONSHIPS
from ..schema_compatibility import MdbReadError
from ..schema_contract import PAGE_SECTIONS, RAW_BID_TABLES
from .constants import BID_TABLES_WRITE_ORDER, NUMERIC_TYPE_SUBSTRINGS
from .identity_allocation import AccessIdentityAllocationMixin
from .serialization import (
    WINDOWS_1252_BLOB_COLUMNS,
    encode_annotation_text,
    encode_text_blob,
)

_GET_MAX_UID_SELECT_SQL = "SELECT MAX(UID) FROM {table}"
_GET_MAX_UID_SELECT_2_SQL = "SELECT MAX({child_column}) FROM {child_table}"
_LOAD_EXISTING_UID_CANDIDATES_BY_COLUMN_SQL = "SELECT [UID], {column} FROM {table}"
_LOAD_EXISTING_EMPLOYEE_UID_CANDIDATES_BY_KEY_SQL = (
    "SELECT {columns_sql} FROM [Employees]"
)
_INSERT_RAW_ROW_SQL = "INSERT INTO {table} ({col_names}) VALUES ({placeholders})"


class ImportOperationsMixin(AccessIdentityAllocationMixin):
    def import_ost_data(
        self,
        db_path: str,
        raw_data: RawBidData,
        transform_fn: Callable[
            [
                RawBidData,
                int,
                dict[str, str],
                dict[str, str],
                dict[str, str],
                dict[str, str],
            ],
            RawBidData,
        ],
        target_project_uid: str | None = None,
    ) -> bool:
        commit_started = False
        try:
            with self._connection(db_path) as conn:
                max_uid = self._get_max_uid(conn)
                cdn_uid_map, max_uid = self._resolve_cdn_types(conn, raw_data, max_uid)
                job_status_uid_map, max_uid = self._resolve_job_statuses(
                    conn, raw_data, max_uid
                )
                access_level_uid_map = self._resolve_access_levels(conn, raw_data)
                pay_class_uid_map = self._resolve_pay_classes(conn, raw_data)
                employee_uid_map = self._resolve_employees(
                    conn,
                    raw_data,
                    pay_class_uid_map,
                    access_level_uid_map,
                )
                remapped = transform_fn(
                    raw_data,
                    max_uid,
                    cdn_uid_map,
                    job_status_uid_map,
                    employee_uid_map,
                    pay_class_uid_map,
                )
                self._assign_next_bid_no(conn, remapped)
                if target_project_uid:
                    remapped.bid_row["BidProjectUID"] = target_project_uid
                else:
                    remapped.bid_row["BidProjectUID"] = None
                self._write_to_db(conn, remapped)
                commit_started = True
                return True
        except MdbReadError:
            raise
        except Exception as exc:
            if commit_started and isinstance(exc, pyodbc.Error):
                raise self._failed_commit(db_path, exc) from None
            self._log_failed_import(db_path, exc)
            return False

    def _get_max_uid(self, connection: ConnectionWrapper) -> int:
        max_uid = 0
        schema = self._schema(connection)
        tables_to_check = [
            "Bids",
            "CdnTypes",
            "JobStatuses",
            *RAW_BID_TABLES,
            *list(PAGE_SECTIONS),
        ]
        cursor = connection.cursor()
        try:
            for table in tables_to_check:
                if schema.optional_table_missing(table) or not schema.column_exists(
                    table, "UID"
                ):
                    continue
                cursor.execute(_GET_MAX_UID_SELECT_SQL.format(table=bracketed(table)))
                row = cursor.fetchone()
                if row and row[0] is not None:
                    val = int(row[0])
                    max_uid = max(max_uid, val)
            checked_references: set[tuple[str, str]] = set()
            target_tables = set(tables_to_check)
            for relationship in BID_RELATIONSHIPS:
                if (
                    relationship.parent_table not in target_tables
                    or relationship.parent_column != "UID"
                ):
                    continue
                reference = (relationship.child_table, relationship.child_column)
                if reference in checked_references:
                    continue
                checked_references.add(reference)
                if schema.optional_table_missing(
                    relationship.child_table
                ) or not schema.column_exists(
                    relationship.child_table, relationship.child_column
                ):
                    continue
                cursor.execute(
                    _GET_MAX_UID_SELECT_2_SQL.format(
                        child_column=bracketed(relationship.child_column),
                        child_table=bracketed(relationship.child_table),
                    )
                )
                row = cursor.fetchone()
                if row and row[0] is not None:
                    max_uid = max(max_uid, int(row[0]))
        finally:
            cursor.close()
        return max_uid

    def _assign_next_bid_no(
        self, connection: ConnectionWrapper, remapped: RawBidData
    ) -> None:
        next_bid_no = 1
        schema = self._schema(connection)
        require_writable_bid_number_allocator(schema)
        cursor = connection.cursor()
        try:
            row = fetch_optional_global_settings_row(cursor, "[NextBidNo]")
            if row is not None:
                next_bid_no = normalize_next_bid_number(row[0])
            persist_next_bid_number(cursor, row, next_bid_no + 1)
        finally:
            cursor.close()
        remapped.bid_row["BidNo"] = str(next_bid_no)

    def _resolve_cdn_types(
        self,
        connection: ConnectionWrapper,
        raw_data: RawBidData,
        max_uid: int,
    ) -> tuple[dict[str, str], int]:
        cdn_uid_map: dict[str, str] = {}
        incoming = raw_data.global_tables.get("CdnTypes", [])
        if not incoming:
            return cdn_uid_map, max_uid
        require_unambiguous_incoming_identities(
            incoming,
            lambda row: master_data_identity_key(
                "CdnTypes", "Name", row.get("Name", "")
            ),
            "CdnTypes.Name",
        )
        existing_by_name = self._load_existing_uid_candidates_by_column(
            connection, "CdnTypes", "Name"
        )
        next_uid = max_uid + 1
        table_info = self._get_table_info(connection, "CdnTypes")
        for cdn_row in incoming:
            old_uid = cdn_row.get("UID", "")
            name = master_data_identity_key("CdnTypes", "Name", cdn_row.get("Name", ""))
            existing_uid = resolve_master_data_candidate(
                existing_by_name, name, "CdnTypes.Name"
            )
            if existing_uid is not None:
                cdn_uid_map[old_uid] = existing_uid
            else:
                new_uid = str(next_uid)
                next_uid += 1
                cdn_uid_map[old_uid] = new_uid
                add_master_data_candidate(existing_by_name, name, new_uid)
                insert_row = dict(cdn_row)
                insert_row["UID"] = new_uid
                self._insert_raw_row(connection, "CdnTypes", insert_row, table_info)
        return cdn_uid_map, next_uid - 1

    def _resolve_job_statuses(
        self,
        connection: ConnectionWrapper,
        raw_data: RawBidData,
        max_uid: int,
    ) -> tuple[dict[str, str], int]:
        job_status_uid_map: dict[str, str] = {}
        incoming = raw_data.global_tables.get("JobStatuses", [])
        if not incoming:
            return job_status_uid_map, max_uid
        require_unambiguous_incoming_identities(
            incoming,
            lambda row: master_data_identity_key(
                "JobStatuses", "Name", row.get("Name", "")
            ),
            "JobStatuses.Name",
        )
        existing_by_name = self._load_existing_uid_candidates_by_column(
            connection, "JobStatuses", "Name"
        )
        next_uid = max_uid + 1
        table_info = self._get_table_info(connection, "JobStatuses")
        for js_row in incoming:
            old_uid = js_row.get("UID", "")
            name = master_data_identity_key(
                "JobStatuses", "Name", js_row.get("Name", "")
            )
            existing_uid = resolve_master_data_candidate(
                existing_by_name, name, "JobStatuses.Name"
            )
            if existing_uid is not None:
                job_status_uid_map[old_uid] = existing_uid
            else:
                new_uid = str(next_uid)
                next_uid += 1
                job_status_uid_map[old_uid] = new_uid
                add_master_data_candidate(existing_by_name, name, new_uid)
                insert_row = dict(js_row)
                insert_row["UID"] = new_uid
                self._insert_raw_row(connection, "JobStatuses", insert_row, table_info)
        return job_status_uid_map, next_uid - 1

    def _resolve_access_levels(
        self,
        connection: ConnectionWrapper,
        raw_data: RawBidData,
    ) -> dict[str, str]:
        access_level_uid_map: dict[str, str] = {}
        incoming = raw_data.global_tables.get("AccessLevels", [])
        if not incoming:
            return access_level_uid_map
        schema = self._schema(connection)
        if schema.optional_table_missing("AccessLevels"):
            return access_level_uid_map
        require_unambiguous_incoming_identities(
            incoming,
            lambda row: master_data_identity_key(
                "AccessLevels", "Description", row.get("Description", "")
            ),
            "AccessLevels.Description",
            ignore_empty=True,
        )
        existing_by_description = self._load_existing_uid_candidates_by_column(
            connection, "AccessLevels", "Description"
        )
        next_uid = self._next_table_uid(connection, "AccessLevels")
        table_info = self._get_table_info(connection, "AccessLevels")
        for row in incoming:
            old_uid = row.get("UID", "")
            description = master_data_identity_key(
                "AccessLevels", "Description", row.get("Description", "")
            )
            existing_uid = (
                resolve_master_data_candidate(
                    existing_by_description,
                    description,
                    "AccessLevels.Description",
                )
                if description
                else None
            )
            if existing_uid is not None:
                access_level_uid_map[old_uid] = existing_uid
                continue
            new_uid = str(next_uid)
            next_uid += 1
            access_level_uid_map[old_uid] = new_uid
            if description:
                add_master_data_candidate(existing_by_description, description, new_uid)
            insert_row = dict(row)
            insert_row["UID"] = new_uid
            self._insert_raw_row(connection, "AccessLevels", insert_row, table_info)
        return access_level_uid_map

    def _resolve_pay_classes(
        self,
        connection: ConnectionWrapper,
        raw_data: RawBidData,
    ) -> dict[str, str]:
        pay_class_uid_map: dict[str, str] = {}
        incoming = raw_data.global_tables.get("PayClasses", [])
        if not incoming:
            return pay_class_uid_map
        schema = self._schema(connection)
        if schema.optional_table_missing("PayClasses"):
            return pay_class_uid_map
        require_unambiguous_incoming_identities(
            incoming,
            lambda row: master_data_identity_key(
                "PayClasses", "Name", row.get("Name", "")
            ),
            "PayClasses.Name",
            ignore_empty=True,
        )
        existing_by_name = self._load_existing_uid_candidates_by_column(
            connection, "PayClasses", "Name"
        )
        next_uid = self._next_table_uid(connection, "PayClasses")
        table_info = self._get_table_info(connection, "PayClasses")
        for row in incoming:
            old_uid = row.get("UID", "")
            name = master_data_identity_key("PayClasses", "Name", row.get("Name", ""))
            existing_uid = (
                resolve_master_data_candidate(existing_by_name, name, "PayClasses.Name")
                if name
                else None
            )
            if existing_uid is not None:
                pay_class_uid_map[old_uid] = existing_uid
                continue
            new_uid = str(next_uid)
            next_uid += 1
            pay_class_uid_map[old_uid] = new_uid
            if name:
                add_master_data_candidate(existing_by_name, name, new_uid)
            insert_row = dict(row)
            insert_row["UID"] = new_uid
            self._insert_raw_row(connection, "PayClasses", insert_row, table_info)
        return pay_class_uid_map

    def _resolve_employees(
        self,
        connection: ConnectionWrapper,
        raw_data: RawBidData,
        pay_class_uid_map: dict[str, str],
        access_level_uid_map: dict[str, str],
    ) -> dict[str, str]:
        employee_uid_map: dict[str, str] = {}
        incoming = raw_data.global_tables.get("Employees", [])
        if not incoming:
            return employee_uid_map
        schema = self._schema(connection)
        if schema.optional_table_missing("Employees"):
            return employee_uid_map
        require_unambiguous_incoming_identities(
            incoming,
            self._employee_identity_key,
            "Employees business key",
            ignore_empty=True,
        )
        existing_by_key = self._load_existing_employee_uid_candidates_by_key(connection)
        next_uid = self._next_table_uid(connection, "Employees")
        table_info = self._get_table_info(connection, "Employees")
        for row in incoming:
            old_uid = row.get("UID", "")
            employee_key = self._employee_identity_key(row)
            existing_uid = (
                resolve_master_data_candidate(
                    existing_by_key, employee_key, "Employees business key"
                )
                if employee_key
                else None
            )
            if existing_uid is not None:
                employee_uid_map[old_uid] = existing_uid
                continue
            new_uid = str(next_uid)
            next_uid += 1
            employee_uid_map[old_uid] = new_uid
            if employee_key:
                add_master_data_candidate(existing_by_key, employee_key, new_uid)
            insert_row = dict(row)
            insert_row["UID"] = new_uid
            pay_class_uid = insert_row.get("PayClassUID", "")
            if pay_class_uid:
                insert_row["PayClassUID"] = pay_class_uid_map.get(pay_class_uid, "NULL")
            access_level_uid = insert_row.get("AccessLevelUID", "")
            if access_level_uid:
                insert_row["AccessLevelUID"] = access_level_uid_map.get(
                    access_level_uid, "NULL"
                )
            self._insert_raw_row(connection, "Employees", insert_row, table_info)
        return employee_uid_map

    def _write_to_db(
        self,
        connection: ConnectionWrapper,
        remapped: RawBidData,
    ) -> None:
        table_info = self._get_table_info(connection, "Bids")
        self._insert_raw_row(connection, "Bids", remapped.bid_row, table_info)
        for table in BID_TABLES_WRITE_ORDER:
            rows = remapped.bid_tables.get(table, [])
            if not rows:
                continue
            table_info = self._get_table_info(connection, table)
            for row in rows:
                try:
                    self._insert_raw_row(connection, table, row, table_info)
                except Exception as exc:
                    self._log_failed_row_insert(table, row, exc)
                    raise
        for table in PAGE_SECTIONS:
            rows = remapped.page_tables.get(table, [])
            if not rows:
                continue
            table_info = self._get_table_info(connection, table)
            for row in rows:
                try:
                    self._insert_raw_row(connection, table, row, table_info)
                except Exception as exc:
                    self._log_failed_row_insert(table, row, exc)
                    raise

    def _log_failed_import(self, db_path: str, error: Exception) -> None:
        self.logger.error(
            "Failed to write imported OST data to %s: %s",
            db_path,
            type(error).__name__,
        )

    def _log_failed_row_insert(self, table: str, row: dict, error: Exception) -> None:
        self.logger.error(
            "Failed inserting into [%s], row_uid=%s, columns=%s, error=%s",
            table,
            row.get("UID", ""),
            sorted(row.keys()),
            type(error).__name__,
        )

    def _load_existing_uid_candidates_by_column(
        self, connection: ConnectionWrapper, table: str, column: str
    ) -> MasterDataCandidateIndex:
        schema = self._schema(connection)
        if schema.optional_table_missing(table):
            return {}
        if not schema.column_exists(table, "UID") or not schema.column_exists(
            table, column
        ):
            return {}
        cursor = connection.cursor()
        try:
            cursor.execute(
                _LOAD_EXISTING_UID_CANDIDATES_BY_COLUMN_SQL.format(
                    column=bracketed(column), table=bracketed(table)
                )
            )
            rows = cursor.fetchall()
        finally:
            cursor.close()
        return build_master_data_candidate_index(rows, table, column)

    def _load_existing_employee_uid_candidates_by_key(
        self, connection: ConnectionWrapper
    ) -> MasterDataCandidateIndex:
        schema = self._schema(connection)
        if schema.optional_table_missing("Employees"):
            return {}
        if not schema.column_exists("Employees", "UID"):
            return {}
        columns = [
            column
            for column in ("UID", "EmployeeNo", "FirstName", "LastName", "EMail")
            if schema.column_exists("Employees", column)
        ]
        if "UID" not in columns:
            return {}
        existing_by_key: MasterDataCandidateIndex = {}
        cursor = connection.cursor()
        try:
            cursor.execute(
                _LOAD_EXISTING_EMPLOYEE_UID_CANDIDATES_BY_KEY_SQL.format(
                    columns_sql=", ".join(f"[{column}]" for column in columns)
                )
            )
            rows = cursor.fetchall()
            require_unique_master_data_uids((row[0] for row in rows), "Employees")
            for row in rows:
                row_data = {
                    columns[index]: str(row[index]) if row[index] is not None else ""
                    for index in range(len(columns))
                }
                key = self._employee_identity_key(row_data)
                if key:
                    add_master_data_candidate(existing_by_key, key, row_data["UID"])
        finally:
            cursor.close()
        return existing_by_key

    def _employee_identity_key(self, row: dict[str, str]) -> str:
        employee_no = (row.get("EmployeeNo") or "").strip().casefold()
        if employee_no:
            return f"no:{employee_no}"
        first_name = (row.get("FirstName") or "").strip().casefold()
        last_name = (row.get("LastName") or "").strip().casefold()
        email = (row.get("EMail") or "").strip().casefold()
        if first_name or last_name or email:
            return f"name:{first_name}|{last_name}|{email}"
        return ""

    def _next_table_uid(self, connection: ConnectionWrapper, table: str) -> int:
        cursor = connection.cursor()
        try:
            return self._next_uid_preserving_references(
                cursor,
                self._schema(connection),
                table,
            )
        finally:
            cursor.close()

    def _get_table_info(
        self, connection: ConnectionWrapper, table: str
    ) -> tuple[set[str], dict[str, str]]:
        return (
            self._get_table_columns(connection, table),
            self._get_column_types(connection, table),
        )

    def _get_table_columns(self, connection: ConnectionWrapper, table: str) -> set[str]:
        cols: set[str] = set()
        cursor = connection.cursor()
        try:
            rows = cursor.columns(table=table).fetchall()
            for col in rows:
                cols.add(col.column_name)
        finally:
            cursor.close()
        return cols

    def _get_column_types(
        self, connection: ConnectionWrapper, table: str
    ) -> dict[str, str]:
        types: dict[str, str] = {}
        cursor = connection.cursor()
        try:
            rows = cursor.columns(table=table).fetchall()
            for col in rows:
                types[col.column_name] = (col.type_name or "").lower()
        finally:
            cursor.close()
        return types

    def _insert_raw_row(
        self,
        connection: ConnectionWrapper,
        table: str,
        row: dict[str, str],
        table_info: tuple[set[str], dict[str, str]],
    ) -> None:
        db_columns, col_types = table_info
        filtered = {k: v for k, v in row.items() if k in db_columns}
        filtered = {
            column: value
            for column, value in filtered.items()
            if not self._should_omit_autonumber_uid(column, value, col_types)
        }
        if not filtered:
            return
        cols = list(filtered.keys())
        placeholders = ", ".join(["?"] * len(cols))
        col_names = ", ".join(f"[{c}]" for c in cols)
        values = [
            self._convert_access_value(
                filtered[column], col_types.get(column, ""), table=table, column=column
            )
            for column in cols
        ]
        cursor = connection.cursor()
        try:
            cursor.execute(
                _INSERT_RAW_ROW_SQL.format(
                    table=bracketed(table),
                    col_names=col_names,
                    placeholders=placeholders,
                ),
                values,
            )
        finally:
            cursor.close()

    def _should_omit_autonumber_uid(
        self, column: str, value: str, col_types: dict[str, str]
    ) -> bool:
        return (
            column == "UID"
            and col_types.get(column, "") == "counter"
            and value in (None, "", "0", "NULL")
        )

    def _convert_access_value(
        self, value: str, type_name: str, *, table: str = "", column: str = ""
    ) -> Any:
        if value is None or value == "NULL":
            return None
        if type_name == "yesno":
            if value in ("True", "true", "-1", "1"):
                return -1
            return 0
        if type_name == "datetime":
            if not value or value == "":
                return None
            return parse_ost_datetime(value)
        if "longbinary" in type_name or "memo" in type_name:
            return self._convert_access_blob_value(value, table, column)
        is_numeric = any(t in type_name for t in NUMERIC_TYPE_SUBSTRINGS)
        if is_numeric:
            return self._convert_access_numeric_value(value)
        return value

    @staticmethod
    def _convert_access_blob_value(value: str, table: str, column: str) -> Any:
        if not value or value == "":
            return None
        if (table, column) in WINDOWS_1252_BLOB_COLUMNS:
            return encode_annotation_text(value)
        return encode_text_blob(value)

    @staticmethod
    def _convert_access_numeric_value(value: str) -> Any:
        if value == "":
            return None
        if value == "0":
            return 0
        try:
            if "." in value:
                return float(value)
            return int(value)
        except (ValueError, TypeError):
            return None
