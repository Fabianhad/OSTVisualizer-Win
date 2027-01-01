from __future__ import annotations

import contextvars
from contextlib import contextmanager
from typing import TYPE_CHECKING, TypeVar

import pyodbc

from ...application.dtos.collaboration_dtos import (
    ChangeOperation,
    DatabaseMutationRequest,
    DatabaseMutationResult,
    MutationOutcomeStatus,
    PlanTakeoffOwnership,
    ResourceRef,
)
from ...application.interfaces.i_database_mutation_executor import (
    DatabaseWriteError,
    ReplacedEntryError,
)
from ...domain.entities.database_descriptor import DatabaseBackend
from ...domain.entities.file_state import normalize_path
from ...shared.texts import (
    WRITER_ROUTER_MESSAGE_DATABASE_WRITER_OPERATION_HAS_NO_ACTIVE,
)
from ..errors import sql_page_view_state_must_use, sql_selected_page_state_must_use
from ..mdb.components.known_entries import (
    ENTRY_TYPES,
    require_known_entries,
    stored_name,
)
from ..mdb.mdb_writer import MdbWriter
from ..sql.writer import SqlProjectWriter
from .bid_owned_identity import MissingBidOwnedUidError
from .descriptor_registry import resolve_database_backend

if TYPE_CHECKING:
    import logging
    from collections.abc import Callable, Sequence

    from ...application.dtos.known_entry import KnownEntry
    from ...application.interfaces.i_credential_store import ICredentialStore
    from ...application.interfaces.i_database_descriptor_registry import (
        IDatabaseDescriptorRegistry,
    )
    from ...application.interfaces.i_database_mutation_executor import IMutationRecorder
    from ...application.interfaces.i_database_session_registry import (
        IDatabaseSessionRegistry,
    )
    from ...domain.dtos.raw_bid_data_dto import RawBidData
    from ...domain.entities.hierarchy_data import HierarchyFileEntry
    from ..mdb.connection_manager import MdbConnectionManager
    from .schema_inspector_contract import IDatabaseSchemaInspector

T = TypeVar("T")
_OwnName = tuple[str | None, str | None]


class DatabaseProjectWriter(SqlProjectWriter):
    def __init__(
        self,
        access_connections: MdbConnectionManager,
        descriptor_registry: IDatabaseDescriptorRegistry,
        credential_store: ICredentialStore,
        session_registry: IDatabaseSessionRegistry,
        logger: logging.Logger | None = None,
    ) -> None:
        super().__init__(
            descriptor_registry,
            credential_store,
            session_registry,
            logger=logger,
        )
        self._conn_manager = access_connections
        self._descriptor_registry = descriptor_registry
        self._access_transaction_depth = contextvars.ContextVar(
            "database_project_writer_access_transaction_depth",
            default=0,
        )
        self._access_transaction_error = contextvars.ContextVar(
            "database_project_writer_access_transaction_error",
            default=None,
        )
        self._own_names: dict[
            str, tuple[HierarchyFileEntry | None, dict[tuple[str, str], _OwnName]]
        ] = {}
        self._active_backend = contextvars.ContextVar(
            "database_writer_backend",
            default=None,
        )

    def _backend(self, locator: str) -> DatabaseBackend:
        active = self._active_backend.get()
        if active is not None:
            return active
        return resolve_database_backend(self._descriptor_registry, locator)

    def _is_sql(self, locator: str) -> bool:
        return self._backend(locator) == DatabaseBackend.SQL_SERVER

    @contextmanager
    def _connection(self, locator: str):
        token = None
        backend = self._active_backend.get()
        if backend is None:
            backend = resolve_database_backend(self._descriptor_registry, locator)
            token = self._active_backend.set(backend)
        try:
            if backend == DatabaseBackend.SQL_SERVER:
                with SqlProjectWriter._connection(self, locator) as connection:
                    yield connection
                return
            with MdbWriter._connection(self, locator) as connection:
                yield connection
        finally:
            if token is not None:
                self._active_backend.reset(token)

    @contextmanager
    def _backend_scope(self, locator: str):
        backend = resolve_database_backend(self._descriptor_registry, locator)
        token = self._active_backend.set(backend)
        try:
            yield backend
        finally:
            self._active_backend.reset(token)

    def _current_backend(self) -> DatabaseBackend:
        backend = self._active_backend.get()
        if backend is None:
            raise RuntimeError(
                WRITER_ROUTER_MESSAGE_DATABASE_WRITER_OPERATION_HAS_NO_ACTIVE
            )
        return backend

    def _own_names_since_the_list_was_read(
        self, request: DatabaseMutationRequest
    ) -> dict[tuple[str, str], _OwnName]:
        path = normalize_path(request.database_id)
        listed_in, own_names = self._own_names.get(path, (None, {}))
        if listed_in is not request.listed_in:
            own_names = {}
        self._own_names[path] = request.listed_in, own_names
        return own_names

    def execute(
        self,
        request: DatabaseMutationRequest,
        operation: Callable[[IMutationRecorder], T],
    ) -> DatabaseMutationResult[T]:
        with self._backend_scope(request.database_id) as backend:
            if backend == DatabaseBackend.SQL_SERVER:
                return SqlProjectWriter.execute(self, request, operation)
            own_names = self._own_names_since_the_list_was_read(request)
            listed_names = {
                (entry.resource_type, entry.uid): entry.name
                for entry in request.known_entries
            }
            recorder = _AccessMutationRecorder(request.known_entries)
            commit_started = False
            try:
                with MdbWriter._connection(self, request.database_id) as connection:
                    require_known_entries(
                        connection,
                        request.known_entries,
                        {
                            key: name
                            for key, (listed, name) in own_names.items()
                            if listed_names.get(key) == listed
                        },
                    )
                    value = operation(recorder)
                    written_names = recorder.read_names(connection)
                    commit_started = self._access_transaction_error.get() is None
                own_names.update(
                    (key, (listed_names.get(key), name))
                    for key, name in written_names.items()
                )
            except ReplacedEntryError:
                self._conn_manager.discard_database(request.database_id)
                raise
            except MissingBidOwnedUidError as exc:
                self.logger.exception(
                    "MDB mutation rejected an invalid owner: database=%s operation=%s",
                    request.database_id,
                    request.operation_id,
                )
                return DatabaseMutationResult(
                    operation_id=request.operation_id,
                    outcome_status=MutationOutcomeStatus.FAILED_BEFORE_COMMIT,
                    failure_reason=str(exc),
                )
            except pyodbc.Error as exc:
                if commit_started:
                    raise self._failed_commit(request.database_id, exc) from None
                raise DatabaseWriteError(str(exc)) from exc
            return DatabaseMutationResult(
                operation_id=request.operation_id,
                outcome_status=MutationOutcomeStatus.COMMITTED,
                value=value,
            )

    def _next_uid(self, cursor, table: str) -> int:
        if self._current_backend() == DatabaseBackend.SQL_SERVER:
            return SqlProjectWriter._next_uid(self, cursor, table)
        return MdbWriter._next_uid(self, cursor, table)

    def _next_uid_preserving_references(self, cursor, schema, table: str) -> int:
        if self._current_backend() == DatabaseBackend.SQL_SERVER:
            return SqlProjectWriter._next_uid_preserving_references(
                self, cursor, schema, table
            )
        return MdbWriter._next_uid_preserving_references(self, cursor, schema, table)

    def _next_uids_preserving_references(self, cursor, schema, table: str, count: int):
        if self._current_backend() == DatabaseBackend.SQL_SERVER:
            return SqlProjectWriter._next_uids_preserving_references(
                self, cursor, schema, table, count
            )
        return MdbWriter._next_uids_preserving_references(
            self, cursor, schema, table, count
        )

    def _record_caught_mutation_error(self, exc: BaseException) -> bool:
        if self._current_backend() == DatabaseBackend.SQL_SERVER:
            return SqlProjectWriter._record_caught_mutation_error(self, exc)
        return MdbWriter._record_caught_mutation_error(self, exc)

    def _is_access_resource_exceeded(self, exc: BaseException) -> bool:
        if self._current_backend() == DatabaseBackend.SQL_SERVER:
            return SqlProjectWriter._is_access_resource_exceeded(exc)
        return MdbWriter._is_access_resource_exceeded(self, exc)

    def _schema(self, connection) -> IDatabaseSchemaInspector:
        if self._current_backend() == DatabaseBackend.SQL_SERVER:
            return SqlProjectWriter._schema(self, connection)
        return MdbWriter._schema(self, connection)

    def _global_settings_read_table_sql(self) -> str:
        if self._current_backend() == DatabaseBackend.SQL_SERVER:
            return SqlProjectWriter._global_settings_read_table_sql()
        return MdbWriter._global_settings_read_table_sql()

    def _held_rows_table_sql(self, table: str) -> str:
        if self._current_backend() == DatabaseBackend.SQL_SERVER:
            return SqlProjectWriter._held_rows_table_sql(table)
        return MdbWriter._held_rows_table_sql(table)

    def _global_settings_write_table_sql(self) -> str:
        if self._current_backend() == DatabaseBackend.SQL_SERVER:
            return SqlProjectWriter._global_settings_write_table_sql()
        return MdbWriter._global_settings_write_table_sql()

    def _execute_insert_values(
        self,
        cursor,
        schema,
        table: str,
        values: dict,
        required_columns: tuple[str, ...],
        operation: str,
    ):
        if self._current_backend() == DatabaseBackend.SQL_SERVER:
            return SqlProjectWriter._execute_insert_values(
                self,
                cursor,
                schema,
                table,
                values,
                required_columns,
                operation,
            )
        return MdbWriter._execute_insert_values(
            self,
            cursor,
            schema,
            table,
            values,
            required_columns,
            operation,
        )

    def _filter_existing_write_values(
        self,
        schema,
        table: str,
        values: dict,
        required_columns: tuple[str, ...],
        operation: str,
    ) -> dict:
        if self._current_backend() == DatabaseBackend.SQL_SERVER:
            return SqlProjectWriter._filter_existing_write_values(
                self,
                schema,
                table,
                values,
                required_columns,
                operation,
            )
        return MdbWriter._filter_existing_write_values(
            self,
            schema,
            table,
            values,
            required_columns,
            operation,
        )

    def _assign_next_bid_no(self, connection, remapped) -> None:
        if self._current_backend() == DatabaseBackend.SQL_SERVER:
            return SqlProjectWriter._assign_next_bid_no(self, connection, remapped)
        return MdbWriter._assign_next_bid_no(self, connection, remapped)

    def _get_table_info(self, connection, table: str):
        if self._current_backend() == DatabaseBackend.SQL_SERVER:
            return SqlProjectWriter._get_table_info(self, connection, table)
        return MdbWriter._get_table_info(self, connection, table)

    def _load_existing_uid_candidates_by_column(
        self, connection, table: str, column: str
    ) -> dict[str, list[str]]:
        if self._current_backend() == DatabaseBackend.SQL_SERVER:
            return SqlProjectWriter._load_existing_uid_candidates_by_column(
                self, connection, table, column
            )
        return MdbWriter._load_existing_uid_candidates_by_column(
            self, connection, table, column
        )

    def _load_existing_employee_uid_candidates_by_key(
        self, connection
    ) -> dict[str, list[str]]:
        if self._current_backend() == DatabaseBackend.SQL_SERVER:
            return SqlProjectWriter._load_existing_employee_uid_candidates_by_key(
                self, connection
            )
        return MdbWriter._load_existing_employee_uid_candidates_by_key(self, connection)

    def _insert_page_area_selection(
        self,
        cursor,
        schema,
        page_uid: int,
        area_uid: int | None,
        selected_value: int,
    ) -> None:
        if self._current_backend() == DatabaseBackend.SQL_SERVER:
            return SqlProjectWriter._insert_page_area_selection(
                self,
                cursor,
                schema,
                page_uid,
                area_uid,
                selected_value,
            )
        return MdbWriter._insert_page_area_selection(
            self,
            cursor,
            schema,
            page_uid,
            area_uid,
            selected_value,
        )

    def _run_delete_takeoffs(
        self, database_id: str, uids: list[int], chunk_size: int
    ) -> None:
        if self._is_sql(database_id):
            return SqlProjectWriter._run_delete_takeoffs(
                self, database_id, uids, chunk_size
            )
        return MdbWriter._run_delete_takeoffs(self, database_id, uids, chunk_size)

    def verify_plan_items_exist(
        self,
        database_id: str,
        bid_uid: str,
        takeoff_uids: Sequence[str],
        annotations: Sequence[tuple[str, str]],
        *,
        takeoff_ownership: Sequence[PlanTakeoffOwnership] = (),
    ) -> None:
        if self._is_sql(database_id):
            return SqlProjectWriter.verify_plan_items_exist(
                self,
                database_id,
                bid_uid,
                takeoff_uids,
                annotations,
                takeoff_ownership=takeoff_ownership,
            )
        return MdbWriter.verify_plan_items_exist(
            self,
            database_id,
            bid_uid,
            takeoff_uids,
            annotations,
            takeoff_ownership=takeoff_ownership,
        )

    def create_project(self, db_path: str, name: str) -> str | None:
        with self._backend_scope(db_path) as backend:
            if backend == DatabaseBackend.SQL_SERVER:
                return SqlProjectWriter.create_project(self, db_path, name)
            return MdbWriter.create_project(self, db_path, name)

    def import_ost_data(
        self,
        db_path: str,
        raw_data: RawBidData,
        transform_fn: Callable,
        target_project_uid: str | None = None,
    ) -> bool:
        with self._backend_scope(db_path) as backend:
            if backend == DatabaseBackend.SQL_SERVER:
                return SqlProjectWriter.import_ost_data(
                    self,
                    db_path,
                    raw_data,
                    transform_fn,
                    target_project_uid,
                )
            return MdbWriter.import_ost_data(
                self,
                db_path,
                raw_data,
                transform_fn,
                target_project_uid,
            )

    def save_page_view_state(
        self,
        db_path: str,
        page_uid: str,
        zoom_fac: float,
        current_x: float,
        current_y: float,
    ) -> bool:
        if (
            resolve_database_backend(self._descriptor_registry, db_path)
            == DatabaseBackend.SQL_SERVER
        ):
            raise sql_page_view_state_must_use()
        return MdbWriter.save_page_view_state(
            self, db_path, page_uid, zoom_fac, current_x, current_y
        )

    def save_bid_selected_page(self, db_path: str, bid_uid: str, page_uid: str) -> bool:
        if (
            resolve_database_backend(self._descriptor_registry, db_path)
            == DatabaseBackend.SQL_SERVER
        ):
            raise sql_selected_page_state_must_use()
        return MdbWriter.save_bid_selected_page(self, db_path, bid_uid, page_uid)


class _AccessMutationRecorder:
    def __init__(self, known_entries: tuple[KnownEntry, ...]) -> None:
        # A change of part of a bid can rename it, so a named bid is read again too.
        self._written_entries = {
            (entry.resource_type, entry.uid): None
            for entry in known_entries
            if entry.name is not None
        }

    def read_names(self, connection) -> dict[tuple[str, str], str | None]:
        if not self._written_entries:
            return {}
        cursor = connection.cursor()
        return {key: stored_name(cursor, *key) for key in self._written_entries}

    def record(
        self,
        resource: ResourceRef,
        operation: ChangeOperation,
        *,
        changed_fields: tuple[str, ...] = (),
        payload: str = "",
    ) -> None:
        del operation, changed_fields, payload
        if resource.resource_type in ENTRY_TYPES:
            key = resource.resource_type, resource.resource_id
            self._written_entries[key] = None
