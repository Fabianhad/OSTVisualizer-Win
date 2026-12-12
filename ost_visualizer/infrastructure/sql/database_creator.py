from __future__ import annotations
import getpass
from dataclasses import replace
from typing import Callable, Optional
import pyodbc
from ...application.interfaces.i_sql_database_creator import (
    SqlDatabaseCreationResult,
    SqlDatabaseRuntimeCredentials,
)
from ...domain.entities.database_descriptor import (
    SqlServerDatabaseLocation,
    validate_sql_database_creation_name,
)
from ..mdb.database_creator import get_reference_seed_data
from .client_permissions import apply_sql_client_permissions
from .client_provisioning import (
    authenticate_runtime_client,
    provision_runtime_client,
    verify_runtime_client,
)
from .connection_manager import SqlConnectionManager, SqlConnectionRequest
from .errors import (
    SqlErrorCode,
    SqlErrorDetails,
    SqlInfrastructureError,
    classify_pyodbc_error,
)
from .schema_definition import SQL_CHANGE_TRACKING_RETENTION_DAYS, SQL_SCHEMA_V1
from .schema_inspector import SqlSchemaInspector
from .schema_lock import SQL_SCHEMA_LOCK_RESOURCE, acquire_schema_transaction_lock
from .schema_validator import SqlSchemaValidator
from ...shared.texts import (
    DATABASE_CREATOR_LABEL_AUTHENTICATING_APPLICATION_USER,
    DATABASE_CREATOR_LABEL_CONNECTING_AND_CHECKING_CREATION_PERMISSIONS,
    DATABASE_CREATOR_LABEL_CREATING_DATABASE,
    DATABASE_CREATOR_LABEL_INITIALIZING_SCHEMA_AND_REFERENCE_DATA,
    DATABASE_CREATOR_LABEL_PROVISIONING_APPLICATION_USER,
    DATABASE_CREATOR_LABEL_VERIFYING_RUNTIME_PERMISSIONS,
    DATABASE_CREATOR_MESSAGE_AUTHENTICATION_PREFLIGHT_FAILED,
    DATABASE_CREATOR_MESSAGE_A_DATABASE_WITH_THAT_NAME_ALREADY,
    DATABASE_CREATOR_MESSAGE_CANNOT_CREATE_A_DATABASE_ON_THIS,
    DATABASE_CREATOR_MESSAGE_CREATOR_AND_NORMAL_USE_ACCESS_MUST,
    DATABASE_CREATOR_MESSAGE_INITIALIZATION_DID_NOT_FINISH,
    DATABASE_CREATOR_MESSAGE_INITIALIZATION_VALIDATION_FAILED,
    DATABASE_CREATOR_MESSAGE_RUNTIME_PERMISSION_VERIFICATION_FAILED_DATABASE_RETAINED,
    DATABASE_CREATOR_MESSAGE_RUNTIME_USER_PROVISIONING_FAILED_DATABASE_RETAINED,
    DATABASE_CREATOR_MESSAGE_SQL_SERVER_CHANGE_TRACKING_MUST_USE,
    DATABASE_CREATOR_MESSAGE_SQL_SERVER_SNAPSHOT_ISOLATION_COULD_NOT,
    DATABASE_CREATOR_MESSAGE_THE_DATABASE_CONTAINER_WAS_CREATED_BUT,
    DATABASE_CREATOR_MESSAGE_THE_EXACT_SQL_DATABASE_TARGET_COULD,
    DATABASE_CREATOR_MESSAGE_THE_NORMAL_USE_CONNECTION_COULD_NOT,
    DATABASE_CREATOR_MESSAGE_THE_SELECTED_DATABASE_IS_NOT_BLANK,
)

_CREATE_PERMISSION_PREDICATE = (
    "HAS_PERMS_BY_NAME(NULL, NULL, N'CREATE ANY DATABASE')=1 "
    "OR HAS_PERMS_BY_NAME(NULL, NULL, N'ALTER ANY DATABASE')=1 "
    "OR HAS_PERMS_BY_NAME(N'master', N'DATABASE', N'CREATE DATABASE')=1"
)


def _add_exception_note(error: BaseException, note: str) -> None:
    error.add_note(note)


class SqlDatabaseCreator:
    def __init__(
        self,
        connection_manager: Optional[SqlConnectionManager] = None,
    ) -> None:
        self._schema_model = SQL_SCHEMA_V1.core_schema
        self._schema_versions, self._default_layers = get_reference_seed_data()
        self._connections = connection_manager or SqlConnectionManager()
        self._inspector = SqlSchemaInspector(self._connections)
        self._validator = SqlSchemaValidator(self._schema_model)

    def create_database_for_client(
        self,
        location: SqlServerDatabaseLocation,
        database_name: str,
        password: str = "",
        *,
        runtime_credentials: SqlDatabaseRuntimeCredentials,
        application_version: str,
        actor: str = "",
        progress: Callable[[str], None] | None = None,
    ) -> SqlDatabaseCreationResult:
        validate_sql_database_creation_name(database_name)
        if progress:
            progress(
                DATABASE_CREATOR_LABEL_CONNECTING_AND_CHECKING_CREATION_PERMISSIONS
            )
        creator_request = SqlConnectionRequest(
            location, password, database_override="master"
        )
        with self._connections.connection(creator_request, autocommit=True) as lease:
            with lease.cursor() as cursor:
                cursor.execute(
                    f"SELECT CASE WHEN {_CREATE_PERMISSION_PREDICATE} THEN 1 ELSE 0 END, "
                    "SUSER_SID(), CONVERT(nvarchar(128), SERVERPROPERTY(N'ServerName'))"
                )
                creator = cursor.fetchone()
                if (
                    creator is None
                    or creator[0] != 1
                    or not creator[1]
                    or not creator[2]
                ):
                    raise SqlInfrastructureError(
                        SqlErrorDetails(
                            SqlErrorCode.PERMISSION_DENIED,
                            DATABASE_CREATOR_MESSAGE_CANNOT_CREATE_A_DATABASE_ON_THIS,
                        )
                    )
        client_location = replace(
            location,
            database="",
            database_guid="",
            authentication_mode=runtime_credentials.authentication_mode,
            username=runtime_credentials.username,
        )
        client_request = SqlConnectionRequest(
            client_location, runtime_credentials.password, database_override="master"
        )
        if progress:
            progress(DATABASE_CREATOR_LABEL_AUTHENTICATING_APPLICATION_USER)
        try:
            client = authenticate_runtime_client(self._connections, client_request)
        except SqlInfrastructureError as exc:
            raise SqlInfrastructureError(
                replace(
                    exc.details,
                    user_message=DATABASE_CREATOR_MESSAGE_AUTHENTICATION_PREFLIGHT_FAILED.format(
                        detail=exc.details.user_message
                    ),
                )
            ) from None
        if client.sid == bytes(creator[1]) or client.server_name != str(creator[2]):
            raise SqlInfrastructureError(
                SqlErrorDetails(
                    SqlErrorCode.PERMISSION_DENIED,
                    DATABASE_CREATOR_MESSAGE_CREATOR_AND_NORMAL_USE_ACCESS_MUST,
                )
            )
        if progress:
            progress(DATABASE_CREATOR_LABEL_CREATING_DATABASE)
        created = self.create_database(
            location,
            database_name,
            password,
            application_version=application_version,
            actor=actor,
            progress=progress,
        )
        client_location = replace(
            client_location,
            database=created.location.database,
            database_guid=created.location.database_guid,
        )
        stage_failed_message = (
            DATABASE_CREATOR_MESSAGE_RUNTIME_USER_PROVISIONING_FAILED_DATABASE_RETAINED
        )
        try:
            if progress:
                progress(DATABASE_CREATOR_LABEL_PROVISIONING_APPLICATION_USER)
            provision_runtime_client(
                self._connections,
                SqlConnectionRequest(created.location, password),
                client,
            )
            stage_failed_message = DATABASE_CREATOR_MESSAGE_RUNTIME_PERMISSION_VERIFICATION_FAILED_DATABASE_RETAINED
            if progress:
                progress(DATABASE_CREATOR_LABEL_VERIFYING_RUNTIME_PERMISSIONS)
            verify_runtime_client(
                self._connections,
                SqlConnectionRequest(client_location, runtime_credentials.password),
                client,
            )
        except (SqlInfrastructureError, OSError, ValueError) as exc:
            detail = (
                exc.details
                if isinstance(exc, SqlInfrastructureError)
                else SqlErrorDetails(
                    SqlErrorCode.PERMISSION_DENIED,
                    DATABASE_CREATOR_MESSAGE_THE_NORMAL_USE_CONNECTION_COULD_NOT,
                )
            )
            raise SqlInfrastructureError(
                replace(
                    detail,
                    user_message=stage_failed_message.format(
                        database_name=database_name,
                        detail=detail.user_message,
                    ),
                )
            ) from None
        return SqlDatabaseCreationResult(client_location, created.schema_version)

    def create_database(
        self,
        location: SqlServerDatabaseLocation,
        database_name: str,
        password: str = "",
        *,
        application_version: str,
        actor: str = "",
        progress: Callable[[str], None] | None = None,
    ) -> SqlDatabaseCreationResult:
        validate_sql_database_creation_name(database_name)
        master_request = SqlConnectionRequest(
            location=location,
            password=password,
            database_override="master",
        )
        with self._connections.connection(master_request, autocommit=True) as lease:
            with lease.cursor() as cursor:
                cursor.execute(
                    "SELECT CASE WHEN DB_ID(?) IS NULL THEN 0 ELSE 1 END",
                    database_name,
                )
                if bool(cursor.fetchone()[0]):
                    raise SqlInfrastructureError(
                        SqlErrorDetails(
                            SqlErrorCode.SCHEMA_MISMATCH,
                            DATABASE_CREATOR_MESSAGE_A_DATABASE_WITH_THAT_NAME_ALREADY,
                        )
                    )
                cursor.execute(f"CREATE DATABASE {_quote_identifier(database_name)}")
        target = replace(location, database=database_name)
        try:
            if progress:
                progress(DATABASE_CREATOR_LABEL_INITIALIZING_SCHEMA_AND_REFERENCE_DATA)
            return self.initialize_blank_database(
                target,
                password,
                application_version=application_version,
                actor=actor,
            )
        except SqlInfrastructureError as exc:
            raise SqlInfrastructureError(
                replace(
                    exc.details,
                    user_message=DATABASE_CREATOR_MESSAGE_INITIALIZATION_DID_NOT_FINISH.format(
                        detail=exc.details.user_message
                    ),
                )
            ) from exc
        except (OSError, ValueError) as exc:
            raise SqlInfrastructureError(
                SqlErrorDetails(
                    SqlErrorCode.SCHEMA_MISMATCH,
                    DATABASE_CREATOR_MESSAGE_THE_DATABASE_CONTAINER_WAS_CREATED_BUT.format(
                        database_name=database_name
                    ),
                )
            ) from exc

    def initialize_blank_database(
        self,
        location: SqlServerDatabaseLocation,
        password: str = "",
        *,
        application_version: str,
        actor: str = "",
    ) -> SqlDatabaseCreationResult:
        if not location.database:
            raise ValueError("A target SQL Server database is required")
        validate_sql_database_creation_name(location.database)
        self._validate_blank_candidate(location, password)
        enabled_snapshot_isolation = self._ensure_snapshot_isolation(location, password)
        enabled_change_tracking = False
        initialized = False
        initialization_error: Exception | None = None
        try:
            enabled_change_tracking = self._ensure_database_change_tracking(
                location, password
            )
            request = SqlConnectionRequest(location=location, password=password)
            actor_name = actor.strip() or location.username.strip() or getpass.getuser()
            with self._connections.connection(request, autocommit=False) as lease:
                committed = False
                try:
                    with lease.cursor() as cursor:
                        acquire_schema_transaction_lock(cursor)
                        cursor.execute(
                            "SELECT COUNT(*) FROM sys.tables t "
                            "JOIN sys.schemas s ON s.schema_id=t.schema_id "
                            "WHERE s.name IN (N'dbo', N'ostv')"
                        )
                        if int(cursor.fetchone()[0]) != 0:
                            raise SqlInfrastructureError(
                                SqlErrorDetails(
                                    SqlErrorCode.SCHEMA_MISMATCH,
                                    DATABASE_CREATOR_MESSAGE_THE_SELECTED_DATABASE_IS_NOT_BLANK,
                                )
                            )
                        for statement in SQL_SCHEMA_V1.statements:
                            cursor.execute(statement)
                        self._insert_seed_data(cursor, location.database)
                        self._initialize_collaboration_state(cursor)
                        self._record_schema(
                            cursor,
                            application_version=application_version,
                            actor=actor_name,
                        )
                        apply_sql_client_permissions(cursor, location.username)
                    inventory = self._inspector.inspect_connection(lease)
                    report = self._validator.validate(inventory)
                    if not report.is_valid:
                        raise SqlInfrastructureError(
                            SqlErrorDetails(
                                SqlErrorCode.SCHEMA_MISMATCH,
                                DATABASE_CREATOR_MESSAGE_INITIALIZATION_VALIDATION_FAILED.format(
                                    detail=report.user_message
                                ),
                            )
                        )
                    lease.commit()
                    committed = True
                    initialized = True
                except pyodbc.Error as exc:
                    raise SqlInfrastructureError(classify_pyodbc_error(exc)) from None
                finally:
                    if not committed:
                        try:
                            lease.rollback()
                        except pyodbc.Error:
                            pass
        except Exception as exc:
            initialization_error = exc
            raise
        finally:
            if not initialized:
                cleanup_errors: list[SqlInfrastructureError] = []
                if enabled_change_tracking:
                    try:
                        self._disable_database_change_tracking(location, password)
                    except SqlInfrastructureError as cleanup_error:
                        cleanup_errors.append(cleanup_error)
                if enabled_snapshot_isolation:
                    try:
                        self._disable_snapshot_isolation(location, password)
                    except SqlInfrastructureError as cleanup_error:
                        cleanup_errors.append(cleanup_error)
                if cleanup_errors:
                    if initialization_error is None:
                        raise cleanup_errors[0]
                    for cleanup_error in cleanup_errors:
                        _add_exception_note(
                            initialization_error,
                            "SQL database initialization cleanup also failed: "
                            f"{cleanup_error.details.user_message}",
                        )
        final_location = replace(location, database_guid=inventory.database_guid)
        return SqlDatabaseCreationResult(final_location, SQL_SCHEMA_V1.version)

    def _ensure_database_change_tracking(
        self, location: SqlServerDatabaseLocation, password: str
    ) -> bool:
        request = SqlConnectionRequest(location=location, password=password)
        try:
            with self._connections.connection(request, autocommit=True) as lease:
                with lease.cursor() as cursor:
                    cursor.execute(
                        "SELECT [retention_period], [retention_period_units_desc], "
                        "[is_auto_cleanup_on] FROM sys.change_tracking_databases "
                        "WHERE [database_id]=DB_ID()"
                    )
                    row = cursor.fetchone()
                    if row is None:
                        cursor.execute(
                            "ALTER DATABASE CURRENT SET CHANGE_TRACKING = ON "
                            "(CHANGE_RETENTION = "
                            f"{SQL_CHANGE_TRACKING_RETENTION_DAYS} DAYS, "
                            "AUTO_CLEANUP = ON)"
                        )
                        return True
                    if (
                        int(row[0]) != SQL_CHANGE_TRACKING_RETENTION_DAYS
                        or str(row[1]).casefold() != "days"
                        or not bool(row[2])
                    ):
                        raise SqlInfrastructureError(
                            SqlErrorDetails(
                                SqlErrorCode.SCHEMA_MISMATCH,
                                DATABASE_CREATOR_MESSAGE_SQL_SERVER_CHANGE_TRACKING_MUST_USE,
                            )
                        )
        except pyodbc.Error as exc:
            raise SqlInfrastructureError(classify_pyodbc_error(exc)) from None
        return False

    def _ensure_snapshot_isolation(
        self, location: SqlServerDatabaseLocation, password: str
    ) -> bool:
        request = SqlConnectionRequest(location=location, password=password)
        enabled_by_this_call = False
        verification_error: SqlInfrastructureError | None = None
        try:
            with self._connections.connection(request, autocommit=True) as lease:
                with lease.cursor() as cursor:
                    cursor.execute(
                        "SELECT [snapshot_isolation_state] FROM sys.databases "
                        "WHERE [database_id]=DB_ID()"
                    )
                    row = cursor.fetchone()
                    if row is None:
                        raise SqlInfrastructureError(
                            SqlErrorDetails(
                                SqlErrorCode.CONNECTION_FAILED,
                                DATABASE_CREATOR_MESSAGE_THE_EXACT_SQL_DATABASE_TARGET_COULD,
                            )
                        )
                    if int(row[0]) != 1:
                        cursor.execute(
                            "ALTER DATABASE CURRENT SET ALLOW_SNAPSHOT_ISOLATION ON"
                        )
                        enabled_by_this_call = True
                        cursor.execute(
                            "SELECT [snapshot_isolation_state] FROM sys.databases "
                            "WHERE [database_id]=DB_ID()"
                        )
                        verified = cursor.fetchone()
                        if verified is None or int(verified[0]) != 1:
                            verification_error = SqlInfrastructureError(
                                SqlErrorDetails(
                                    SqlErrorCode.SCHEMA_MISMATCH,
                                    DATABASE_CREATOR_MESSAGE_SQL_SERVER_SNAPSHOT_ISOLATION_COULD_NOT,
                                )
                            )
        except pyodbc.Error as exc:
            verification_error = SqlInfrastructureError(classify_pyodbc_error(exc))
        if verification_error is not None:
            if enabled_by_this_call:
                try:
                    self._disable_snapshot_isolation(location, password)
                except SqlInfrastructureError as cleanup_error:
                    _add_exception_note(
                        verification_error,
                        "Snapshot-isolation cleanup also failed: "
                        f"{cleanup_error.details.user_message}",
                    )
            raise verification_error
        return enabled_by_this_call

    def _disable_snapshot_isolation(
        self, location: SqlServerDatabaseLocation, password: str
    ) -> None:
        request = SqlConnectionRequest(location=location, password=password)
        try:
            with self._connections.connection(request, autocommit=True) as lease:
                with lease.cursor() as cursor:
                    cursor.execute(
                        "DECLARE @result int; "
                        "EXEC @result=sys.sp_getapplock @Resource=?, "
                        "@LockMode=N'Exclusive', @LockOwner=N'Session', "
                        "@LockTimeout=10000; "
                        "IF @result < 0 THROW 51000, "
                        "'Could not verify snapshot-isolation ownership.', 1; "
                        "BEGIN TRY "
                        "IF NOT EXISTS (SELECT 1 FROM sys.tables t "
                        "JOIN sys.schemas s ON s.[schema_id]=t.[schema_id] "
                        "WHERE s.[name]=N'ostv') "
                        "ALTER DATABASE CURRENT SET ALLOW_SNAPSHOT_ISOLATION OFF; "
                        "EXEC sys.sp_releaseapplock @Resource=?, "
                        "@LockOwner=N'Session'; "
                        "END TRY BEGIN CATCH "
                        "EXEC sys.sp_releaseapplock @Resource=?, "
                        "@LockOwner=N'Session'; THROW; END CATCH",
                        SQL_SCHEMA_LOCK_RESOURCE,
                        SQL_SCHEMA_LOCK_RESOURCE,
                        SQL_SCHEMA_LOCK_RESOURCE,
                    )
        except pyodbc.Error as exc:
            raise SqlInfrastructureError(classify_pyodbc_error(exc)) from None

    def _disable_database_change_tracking(
        self, location: SqlServerDatabaseLocation, password: str
    ) -> None:
        request = SqlConnectionRequest(location=location, password=password)
        try:
            with self._connections.connection(request, autocommit=True) as lease:
                with lease.cursor() as cursor:
                    cursor.execute(
                        "DECLARE @result int; "
                        "EXEC @result=sys.sp_getapplock @Resource=?, "
                        "@LockMode=N'Exclusive', @LockOwner=N'Session', "
                        "@LockTimeout=10000; "
                        "IF @result < 0 THROW 51000, "
                        "'Could not verify Change Tracking ownership.', 1; "
                        "BEGIN TRY "
                        "IF NOT EXISTS (SELECT 1 FROM sys.tables t "
                        "JOIN sys.schemas s ON s.[schema_id]=t.[schema_id] "
                        "WHERE s.[name]=N'ostv') "
                        "ALTER DATABASE CURRENT SET CHANGE_TRACKING = OFF; "
                        "EXEC sys.sp_releaseapplock @Resource=?, "
                        "@LockOwner=N'Session'; "
                        "END TRY BEGIN CATCH "
                        "EXEC sys.sp_releaseapplock @Resource=?, "
                        "@LockOwner=N'Session'; THROW; END CATCH",
                        SQL_SCHEMA_LOCK_RESOURCE,
                        SQL_SCHEMA_LOCK_RESOURCE,
                        SQL_SCHEMA_LOCK_RESOURCE,
                    )
        except pyodbc.Error as exc:
            raise SqlInfrastructureError(classify_pyodbc_error(exc)) from None

    def _validate_blank_candidate(
        self, location: SqlServerDatabaseLocation, password: str
    ) -> None:
        request = SqlConnectionRequest(
            location=location,
            password=password,
            read_only=True,
        )
        with self._connections.connection(request, autocommit=True) as lease:
            with lease.cursor() as cursor:
                cursor.execute(
                    "SELECT COUNT(*) FROM sys.tables t JOIN sys.schemas s "
                    "ON s.schema_id=t.schema_id WHERE s.name IN (N'dbo', N'ostv')"
                )
                if int(cursor.fetchone()[0]) != 0:
                    raise SqlInfrastructureError(
                        SqlErrorDetails(
                            SqlErrorCode.SCHEMA_MISMATCH,
                            DATABASE_CREATOR_MESSAGE_THE_SELECTED_DATABASE_IS_NOT_BLANK,
                        )
                    )

    @staticmethod
    def _record_schema(cursor, *, application_version: str, actor: str) -> None:
        cursor.execute(
            "SELECT CONVERT(uniqueidentifier, database_guid) "
            "FROM sys.database_recovery_status WHERE database_id=DB_ID()"
        )
        database_guid = cursor.fetchone()[0]
        cursor.execute(
            "INSERT INTO [ostv].[DatabaseMetadata] "
            "([DatabaseGuid], [Product], [SchemaVersion], [CreatedBy], "
            "[LastMigratedAt], [LastMigratedBy]) "
            "VALUES (?, N'OST Visualizer', ?, ?, SYSUTCDATETIME(), ?)",
            database_guid,
            SQL_SCHEMA_V1.version,
            actor,
            actor,
        )
        cursor.execute(
            "INSERT INTO [ostv].[SchemaMigrations] "
            "([Version], [Name], [Checksum], [AppliedBy], [ApplicationVersion]) "
            "VALUES (?, ?, ?, ?, ?)",
            SQL_SCHEMA_V1.version,
            SQL_SCHEMA_V1.name,
            SQL_SCHEMA_V1.checksum,
            actor,
            application_version,
        )

    @staticmethod
    def _initialize_collaboration_state(cursor) -> None:
        for statement in SQL_SCHEMA_V1.collaboration_initialization_statements:
            cursor.execute(statement)

    def _insert_seed_data(self, cursor, database_name: str) -> None:
        cursor.execute(
            "INSERT INTO [dbo].[Settings] ([Name], [Created], [NextBidNo], "
            "[LoginRequired], [MeasureBase], [PriceUsing], "
            "[QuantitiesInLegend], [HoursPerDay], [StartWeekOn], "
            "[GridCountMethod], [TakeoffIncrements], [ScaleStyle], "
            "[IsCustomScale], [ScaleFactor1], [ScaleFactor2], "
            "[PageScale], [PageWidth], [PageHeight], "
            "[LabelHours1], [LabelHours2], [LabelHours3], [LabelHours4], "
            "[IgnoreBidAreas], [SendImageFiles], [BackupNo], [BackupPeriod], "
            "[CompressPeriod]) VALUES (?, SYSUTCDATETIME(), 1, 0, 0, 0, 1, "
            "8, 0, 0, 1.0, 1, 0, 0.125, 12.0, 1.0, 42.0, 30.0, "
            "N'Regular', N'Overtime', N'Time + 1/2', N'Double', 0, 0, 2, 2, 2)",
            database_name,
        )
        cursor.execute(
            "INSERT INTO [dbo].[BidProjects] ([Name]) VALUES (N'Deleted Bids')"
        )
        for layer_name, show, locked, sequence in self._default_layers:
            cursor.execute(
                "INSERT INTO [dbo].[BidLayers] "
                "([IsTemplate], [Name], [Show], [IsLocked], [Sequence]) "
                "VALUES (1, ?, ?, ?, ?)",
                layer_name,
                bool(show),
                bool(locked),
                sequence,
            )
        for version in self._schema_versions:
            cursor.execute(
                "INSERT INTO [dbo].[SchemaRegistry] "
                "([Version], [Product]) VALUES (?, 2)",
                version,
            )


def _quote_identifier(value: str) -> str:
    return "[" + value.replace("]", "]]") + "]"
