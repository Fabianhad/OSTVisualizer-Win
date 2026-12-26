from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import struct
import sys
import uuid
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time
from pathlib import Path
from typing import TYPE_CHECKING

import pyodbc

from .common import (
    BACKUP_PROPERTY,
    CLIENT_LOGIN_PROPERTY,
    DATABASE_PROPERTY,
    DEPLOYMENT_KIND_PROPERTY,
    DEPLOYMENT_PROPERTY,
    DISPOSABLE_PROPERTY,
    GENERATED_CREDENTIAL_PREFIX,
    PRIVATE_STATE_ROOT,
    REPOSITORY_ROOT,
    ConnectionSecret,
    DeploymentConfig,
    active_application_sessions,
    atomic_write_private,
    connect,
    database_marker,
    load_config,
    quote_identifier,
    read_secret,
    redact_text,
    require_marker,
    require_private_file,
    scalar,
    server_marker,
    set_extended_property,
    verify_secret_matches,
    write_secret,
)

if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))
from ost_visualizer.application.dtos.collaboration_dtos import (
    PresenceMode,
    ResourceRef,
)
from ost_visualizer.domain.entities.database_descriptor import (
    DatabaseDescriptor,
    SqlAuthenticationMode,
    SqlServerDatabaseLocation,
)
from ost_visualizer.infrastructure.database.descriptor_registry import (
    DatabaseDescriptorRegistry,
)
from ost_visualizer.infrastructure.sql.client_permissions import (
    SQL_CLIENT_DATABASE_ROLES,
    apply_sql_client_permissions,
    drain_results,
    require_sql_client_editability,
)
from ost_visualizer.infrastructure.sql.collaboration_store import (
    SqlCollaborationStore,
)
from ost_visualizer.infrastructure.sql.connection_manager import (
    SqlConnectionManager,
)
from ost_visualizer.infrastructure.sql.database_creator import (
    SqlDatabaseCreator,
)
from ost_visualizer.infrastructure.sql.remote_change_reader import (
    SqlRemoteChangeReader,
)
from ost_visualizer.infrastructure.sql.schema_definition import (
    SQL_SCHEMA_V1,
)
from ost_visualizer.infrastructure.sql.schema_inspector import (
    SqlSchemaInspector,
)
from ost_visualizer.infrastructure.sql.schema_validator import (
    SqlSchemaValidator,
)

from .console import echo
from .errors import (
    and_deterministic_cleanup_both_failed,
    application_database_role_membership,
    application_lifecycle_validation_left_an_active,
    application_login_has_a_forbidden_database,
    application_login_has_a_forbidden_server,
    application_login_has_forbidden_elevated_permissions,
    bootstrap_credential_is_invalid,
    change_tracking_collaboration_feed_versions,
    cleanup_failed,
    client_login_password_was_not_changed,
    client_password_rotation_and_rollback_both,
    configured_database_already_exists_without,
    database_provisioning_ended_without_canonical_validation,
    dedicated_administrator_access_is_not_available,
    dedicated_administrator_did_not_receive_sysadmin,
    existing_client_login_is_not_ours,
    existing_secret_has_a_different_ownership,
    expected_migration_fingerprint_is_unreadable,
    initial_collaboration_feed_reconciliation,
    installed_sql_server_edition,
    lifecycle_validation_credentials_are_read,
    migration_ended_without_a_validated_fingerprint,
    migration_ended_without_canonical_validation,
    recovery_bootstrap_credential_is_invalid,
    refusing_cleanup_while_application_sessions_use,
    refusing_cleanup_while_ost_visualizer_sessions,
    refusing_operation_because_the_sql_container,
    refusing_uninstall_while_ost_visualizer_sessions,
    refusing_unmarked_cleanup_for_a_non,
    restore_database_lacks_the_expected_disposable,
    restore_expects_exactly_one_data,
    restore_prefixed_database_has_an_unsafe,
    restore_source_is_outside_the_owned,
    restore_verification_ended_without_a_result,
    restored_database_does_not_have_one,
    restored_database_fingerprint_does_not_match,
    set_ostv_confirm_destructive_cleanup_restore,
    set_ostv_confirm_destructive_for_migration,
    set_ostv_confirm_destructive_for_owned,
    sql_server_did_not_create,
    stored_client_credential_no_longer_authenticates,
    this_deployment_requires_supported_sql_server,
    validated_administrator_connection_is_not_encrypted,
)

if TYPE_CHECKING:
    from collections.abc import Callable

_SUPPORTED_SQL_SERVER_MAJOR_VERSION = 17


APPLICATION_VERSION = "container-server"
CONTAINER_DEPLOYMENT_KIND = "container"
_LOGIN_REFUSED_SQLSTATE = "28000"
RESTORE_DATABASE_NAME = re.compile(
    r"\AOSTV_(?:RESTORE|MIGRATE)_[0-9]{8}_[0-9]{6}_[0-9a-f]{8}\Z", re.ASCII
)


_FINGERPRINT_CONNECTION_SQL = (
    "SELECT {column_sql} FROM {schema}.{table} ORDER BY {order_sql}"
)


def _secret_path(config: DeploymentConfig, role: str) -> Path:
    return config.secrets_directory / f"{role}.json"


def _password() -> str:
    # SQL Server accepts 128 characters; this includes all policy character groups.
    return GENERATED_CREDENTIAL_PREFIX + secrets.token_urlsafe(72)


def create_secrets(config: DeploymentConfig) -> dict[str, object]:
    marker_path = config.ownership_marker_file
    config.secrets_directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    marker_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(config.secrets_directory, 0o700)
    os.chmod(marker_path.parent, 0o700)
    if marker_path.exists():
        require_private_file(marker_path, label="ownership marker")
        marker = marker_path.read_text(encoding="utf-8").strip()
        uuid.UUID(marker)
    else:
        marker = str(uuid.uuid4())
        atomic_write_private(marker_path, marker + "\n")
    created: list[str] = []
    role_specs = [
        ("admin", config.admin_login, config.database),
        ("client", config.client_login, config.database),
    ]
    if not _secret_path(config, "admin").exists():
        role_specs.insert(0, ("bootstrap", "sa", "master"))
    for role, username, database in role_specs:
        path = _secret_path(config, role)
        if path.exists():
            existing = read_secret(path)
            if existing.ownership_marker != marker:
                raise existing_secret_has_a_different_ownership(role)
            continue
        write_secret(
            path,
            ConnectionSecret(
                server=config.server,
                port=config.port,
                database=database,
                username=username,
                password=_password(),
                encrypt=True,
                trust_server_certificate=False,
                ownership_marker=marker,
            ),
        )
        created.append(role)
    return {"status": "ready", "created_credentials": created, "secrets_printed": False}


def create_recovery_bootstrap(config: DeploymentConfig) -> dict[str, object]:
    """Create a one-use sa secret while preserving the deployment marker."""
    create_secrets(config)
    path = _secret_path(config, "bootstrap")
    admin = read_secret(_secret_path(config, "admin"))
    verify_secret_matches(admin, config, role="admin")
    if path.exists():
        bootstrap = read_secret(path)
        if (
            bootstrap.username != "sa"
            or bootstrap.database != "master"
            or bootstrap.ownership_marker != admin.ownership_marker
        ):
            raise recovery_bootstrap_credential_is_invalid()
    else:
        write_secret(
            path,
            ConnectionSecret(
                server=config.server,
                port=config.port,
                database="master",
                username="sa",
                password=_password(),
                encrypt=True,
                trust_server_certificate=False,
                ownership_marker=admin.ownership_marker,
            ),
        )
    return {"status": "recovery-bootstrap-ready", "secrets_printed": False}


def bootstrap_admin(config: DeploymentConfig) -> dict[str, object]:
    bootstrap_path = _secret_path(config, "bootstrap")
    bootstrap = read_secret(bootstrap_path)
    admin = read_secret(_secret_path(config, "admin"))
    if bootstrap.username != "sa" or bootstrap.database != "master":
        raise bootstrap_credential_is_invalid()
    verify_secret_matches(admin, config, role="admin")
    require_marker(bootstrap.ownership_marker, admin.ownership_marker, "credential")
    with connect(bootstrap, database="master", app="OSTV SQL Bootstrap") as connection:
        existing_marker = server_marker(connection)
        if existing_marker:
            require_marker(existing_marker, admin.ownership_marker, "server")
        cursor = connection.cursor()
        try:
            cursor.execute(
                "DECLARE @secret nvarchar(128)=?; DECLARE @sql nvarchar(max); "
                "IF SUSER_ID(?) IS NULL BEGIN "
                "SET @sql=N'CREATE LOGIN ' + QUOTENAME(?) + N' WITH PASSWORD=' + "
                "QUOTENAME(@secret, NCHAR(39)) + N', CHECK_POLICY=ON, "
                "CHECK_EXPIRATION=OFF, DEFAULT_DATABASE=[master]'; EXEC(@sql); END "
                "ELSE BEGIN SET @sql=N'ALTER LOGIN ' + QUOTENAME(?) + N' WITH PASSWORD=' + "
                "QUOTENAME(@secret, NCHAR(39)); EXEC(@sql); END; "
                "SET @sql=N'ALTER SERVER ROLE [sysadmin] ADD MEMBER ' + QUOTENAME(?); EXEC(@sql); "
                "SET @sql=N'ALTER LOGIN ' + QUOTENAME(?) + N' ENABLE'; EXEC(@sql);",
                admin.password,
                config.admin_login,
                config.admin_login,
                config.admin_login,
                config.admin_login,
                config.admin_login,
            )
            drain_results(cursor)
            set_extended_property(cursor, DEPLOYMENT_PROPERTY, admin.ownership_marker)
            set_extended_property(
                cursor,
                DEPLOYMENT_KIND_PROPERTY,
                f"{CONTAINER_DEPLOYMENT_KIND}:{config.container_name}",
            )
            set_extended_property(
                cursor, BACKUP_PROPERTY, str(config.backup_sql_directory)
            )
        finally:
            cursor.close()
    with connect(
        replace(admin, database="master"),
        database="master",
        app="OSTV SQL Admin Verification",
    ) as connection:
        _require_owned_server(connection, admin, config)
        if int(scalar(connection, "SELECT IS_SRVROLEMEMBER(N'sysadmin')") or 0) != 1:
            raise dedicated_administrator_did_not_receive_sysadmin()
        cursor = connection.cursor()
        try:
            cursor.execute("ALTER LOGIN [sa] DISABLE")
        finally:
            cursor.close()
    bootstrap_path.unlink()
    return {
        "status": "administrator-configured",
        "sa_disabled": True,
        "administrator_verified": True,
    }


@dataclass
class _ProvisionProgress:
    container_created: bool = False
    created: bool = False
    marked: bool = False
    client_login_created: bool = False

    def note_container_created(self, _step: str) -> None:
        self.container_created = True

    def note_client_login_created(self) -> None:
        self.client_login_created = True


def provision_database(config: DeploymentConfig) -> dict[str, object]:
    admin = read_secret(_secret_path(config, "admin"))
    client = read_secret(_secret_path(config, "client"))
    verify_secret_matches(admin, config, role="admin")
    verify_secret_matches(client, config, role="client")
    require_marker(admin.ownership_marker, client.ownership_marker, "credential")
    admin_master = replace(admin, database="master")
    database_exists = _inspect_provision_target(config, admin, admin_master)
    disposable_marker = f"provision-{uuid.uuid4()}"
    progress = _ProvisionProgress()
    verification: dict[str, object] | None = None
    operation_error: Exception | None = None
    try:
        if not database_exists:
            _create_provisioned_database(config, admin, admin_master, progress)
        _mark_provisioned_database(config, admin, progress, disposable_marker)
        _configure_client(
            config,
            admin_master,
            admin,
            client,
            rotate=False,
            login_created=progress.note_client_login_created,
        )
        verification = validate_environment(config, run_backup=False)
        if progress.created:
            with connect(admin, database=config.database) as connection:
                _drop_disposable_property(connection)
            progress.created = False
    except Exception as exc:
        operation_error = exc
    cleanup_errors: list[Exception] = []
    if progress.created:
        try:
            _drop_created_database(
                config,
                admin,
                config.database,
                disposable_marker=disposable_marker if progress.marked else None,
                allow_configured_name=True,
            )
        except Exception as exc:
            cleanup_errors.append(exc)
    if operation_error is not None and progress.client_login_created:
        try:
            _drop_created_client_login(config, admin)
        except Exception as exc:
            cleanup_errors.append(exc)
    _raise_after_cleanup(
        "Database provisioning", operation_error, tuple(cleanup_errors)
    )
    if verification is None:
        raise database_provisioning_ended_without_canonical_validation()
    return {
        "status": "configured",
        "database_created": not database_exists,
        "schema_version": verification["schema_version"],
        "schema_checksum": verification["schema_checksum"],
        "client_verified": verification["client_editability"],
    }


def _inspect_provision_target(
    config: DeploymentConfig,
    admin: ConnectionSecret,
    admin_master: ConnectionSecret,
) -> bool:
    with connect(admin_master, database="master") as connection:
        _require_owned_server(connection, admin, config)
        database_exists = bool(
            scalar(
                connection,
                "SELECT CASE WHEN DB_ID(?) IS NULL THEN 0 ELSE 1 END",
                config.database,
            )
        )
        if database_exists:
            with connect(admin, database=config.database) as database_connection:
                existing_marker = database_marker(database_connection)
                if not existing_marker:
                    quarantine = _backup(
                        config, connection, config.database, prefix="unowned-mismatch"
                    )
                    raise configured_database_already_exists_without(quarantine)
                require_marker(existing_marker, admin.ownership_marker, "database")
    return database_exists


def _create_provisioned_database(
    config: DeploymentConfig,
    admin: ConnectionSecret,
    admin_master: ConnectionSecret,
    progress: _ProvisionProgress,
) -> None:
    creator = SqlDatabaseCreator(SqlConnectionManager())
    try:
        creator.create_database(
            _location(admin, "master"),
            config.database,
            admin.password,
            application_version=APPLICATION_VERSION,
            actor=config.admin_login,
            progress=progress.note_container_created,
        )
    finally:
        with connect(admin_master, database="master") as connection:
            _require_owned_server(connection, admin, config)
            progress.created = (
                scalar(connection, "SELECT DB_ID(?)", config.database) is not None
                and progress.container_created
            )


def _mark_provisioned_database(
    config: DeploymentConfig,
    admin: ConnectionSecret,
    progress: _ProvisionProgress,
    disposable_marker: str,
) -> None:
    with connect(admin, database=config.database) as connection:
        cursor = connection.cursor()
        try:
            if progress.created:
                set_extended_property(cursor, DISPOSABLE_PROPERTY, disposable_marker)
                progress.marked = True
            set_extended_property(cursor, DATABASE_PROPERTY, admin.ownership_marker)
        finally:
            cursor.close()


def _drop_disposable_property(connection: pyodbc.Connection) -> None:
    cursor = connection.cursor()
    try:
        cursor.execute(
            "IF EXISTS (SELECT 1 FROM sys.extended_properties WHERE class=0 AND name=?) "
            "EXEC sys.sp_dropextendedproperty @name=?",
            DISPOSABLE_PROPERTY,
            DISPOSABLE_PROPERTY,
        )
    finally:
        cursor.close()


def _client_login_exists(
    connection: pyodbc.Connection, config: DeploymentConfig
) -> bool:
    return bool(
        scalar(
            connection,
            "SELECT CASE WHEN SUSER_ID(?) IS NULL THEN 0 ELSE 1 END",
            config.client_login,
        )
    )


def _client_login_identity(
    connection: pyodbc.Connection, config: DeploymentConfig, admin: ConnectionSecret
) -> str:
    sid = scalar(
        connection,
        "SELECT CONVERT(varchar(172), SUSER_SID(?), 1)",
        config.client_login,
    )
    return f"{admin.ownership_marker}:{sid}"


def _stored_password_refusal(client: ConnectionSecret) -> pyodbc.Error | None:
    try:
        with connect(
            client, database="master", app="OSTV Client Credential Verification"
        ):
            return None
    except pyodbc.Error as exc:
        if exc.args[0] != _LOGIN_REFUSED_SQLSTATE:
            raise
        return exc


def _client_login_confirmation(config: DeploymentConfig) -> str:
    return f"change-client-login-{config.client_login}"


def _client_login_may_change(
    connection: pyodbc.Connection, config: DeploymentConfig, admin: ConnectionSecret
) -> bool:
    recorded = scalar(
        connection,
        "SELECT CONVERT(nvarchar(256), value) FROM sys.extended_properties "
        "WHERE class=0 AND name=?",
        CLIENT_LOGIN_PROPERTY,
    )
    return recorded == _client_login_identity(connection, config, admin) or (
        os.environ.get("OSTV_CONFIRM_CLIENT_LOGIN_CHANGE")
        == _client_login_confirmation(config)
    )


def _configure_client(
    config: DeploymentConfig,
    admin_master: ConnectionSecret,
    admin: ConnectionSecret,
    client: ConnectionSecret,
    *,
    rotate: bool,
    migrating: bool = False,
    login_created: Callable[[], None] | None = None,
) -> None:
    with connect(admin_master, database="master") as connection:
        _require_owned_server(connection, admin, config)
        login_exists = _client_login_exists(connection, config)
        if login_exists and not rotate:
            refusal = _stored_password_refusal(client)
            if refusal is not None:
                if not migrating:
                    raise stored_client_credential_no_longer_authenticates() from refusal
                if not _client_login_may_change(connection, config, admin):
                    raise existing_client_login_is_not_ours(
                        config.client_login, _client_login_confirmation(config)
                    ) from refusal
                rotate = True
        if not login_exists:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    "DECLARE @secret nvarchar(128)=?; "
                    "DECLARE @sql nvarchar(max)=N'CREATE LOGIN ' + QUOTENAME(?) + "
                    "N' WITH PASSWORD=' + QUOTENAME(@secret, NCHAR(39)) + "
                    "N', CHECK_POLICY=ON, CHECK_EXPIRATION=OFF, DEFAULT_DATABASE=' + QUOTENAME(?); "
                    "EXEC(@sql);",
                    client.password,
                    config.client_login,
                    config.database,
                )
                if login_created is not None:
                    login_created()
                set_extended_property(
                    cursor,
                    CLIENT_LOGIN_PROPERTY,
                    _client_login_identity(connection, config, admin),
                )
            finally:
                cursor.close()
        elif rotate:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    "DECLARE @secret nvarchar(128)=?; "
                    "DECLARE @sql nvarchar(max)=N'ALTER LOGIN ' + QUOTENAME(?) + "
                    "N' WITH PASSWORD=' + QUOTENAME(@secret, NCHAR(39)); EXEC(@sql); "
                    "SET @sql=N'ALTER LOGIN ' + QUOTENAME(?) + N' ENABLE'; EXEC(@sql);",
                    client.password,
                    config.client_login,
                    config.client_login,
                )
                drain_results(cursor)
            finally:
                cursor.close()
    with connect(admin, database=config.database) as connection:
        cursor = connection.cursor()
        try:
            cursor.execute(
                "IF USER_ID(?) IS NULL BEGIN DECLARE @sql nvarchar(max)=N'CREATE USER ' + "
                "QUOTENAME(?) + N' FOR LOGIN ' + QUOTENAME(?) + N' WITH DEFAULT_SCHEMA=[dbo]'; EXEC(@sql); END "
                "ELSE BEGIN DECLARE @remap nvarchar(max)=N'ALTER USER ' + QUOTENAME(?) + "
                "N' WITH LOGIN = ' + QUOTENAME(?); EXEC(@remap); END",
                config.client_login,
                config.client_login,
                config.client_login,
                config.client_login,
                config.client_login,
            )
            apply_sql_client_permissions(cursor, config.client_login)
        finally:
            cursor.close()
    with connect(
        client, database=config.database, app="OST Visualizer Permission Verification"
    ) as connection:
        cursor = connection.cursor()
        try:
            require_sql_client_editability(cursor)
        finally:
            cursor.close()


def validate_environment(
    config: DeploymentConfig, *, run_backup: bool = False
) -> dict[str, object]:
    admin = read_secret(_secret_path(config, "admin"))
    client = read_secret(_secret_path(config, "client"))
    verify_secret_matches(admin, config, role="admin")
    verify_secret_matches(client, config, role="client")
    require_marker(admin.ownership_marker, client.ownership_marker, "credential")
    with connect(
        replace(admin, database="master"), database="master", app="OSTV SQL Validator"
    ) as connection:
        _require_owned_server(connection, admin, config)
        cursor = connection.cursor()
        try:
            cursor.execute(
                "SELECT CONVERT(nvarchar(128), SERVERPROPERTY('ProductVersion')), "
                "CONVERT(nvarchar(128), SERVERPROPERTY('Edition')), "
                "CONVERT(int, SERVERPROPERTY('ProductMajorVersion')), "
                "CASE WHEN IS_SRVROLEMEMBER(N'sysadmin')=1 THEN 1 ELSE 0 END, "
                "c.encrypt_option, c.auth_scheme FROM sys.dm_exec_connections c "
                "WHERE c.session_id=@@SPID"
            )
            server_row = cursor.fetchone()
        finally:
            cursor.close()
    if int(server_row[2]) != _SUPPORTED_SQL_SERVER_MAJOR_VERSION:
        raise this_deployment_requires_supported_sql_server()
    if int(server_row[3]) != 1:
        raise dedicated_administrator_access_is_not_available()
    if not str(server_row[1]).casefold().startswith(config.edition.casefold()):
        raise installed_sql_server_edition()
    with connect(
        admin, database=config.database, app="OSTV SQL Schema Validator"
    ) as connection:
        require_marker(database_marker(connection), admin.ownership_marker, "database")
    inventory = SqlSchemaInspector().inspect(
        _location(admin, config.database), admin.password
    )
    report = SqlSchemaValidator(SQL_SCHEMA_V1.core_schema).validate(inventory)
    if not report.is_valid:
        raise RuntimeError("Canonical schema validation failed: " + report.user_message)
    with connect(
        client, database=config.database, app="OST Visualizer Client Validator"
    ) as connection:
        cursor = connection.cursor()
        try:
            require_sql_client_editability(cursor)
            permissions = _permission_inventory(cursor)
            cursor.execute(
                "SELECT CHANGE_TRACKING_CURRENT_VERSION(), "
                "CHANGE_TRACKING_MIN_VALID_VERSION(OBJECT_ID(N'ostv.ChangeTransactions'))"
            )
            feed_row = cursor.fetchone()
        finally:
            cursor.close()
    if str(server_row[4]).casefold() != "true":
        raise validated_administrator_connection_is_not_encrypted()
    _validate_permission_inventory(permissions)
    if feed_row[0] is None or feed_row[1] is None:
        raise change_tracking_collaboration_feed_versions()
    backup_result: dict[str, object] = {"performed": False}
    if run_backup:
        backup_path = backup_database(config)
        restore_result = restore_verify(config, backup_path)
        backup_result = {"performed": True, "path": str(backup_path), **restore_result}
    return {
        "status": "valid",
        "server_version": str(server_row[0]),
        "edition": str(server_row[1]),
        "schema_version": inventory.schema_version,
        "schema_checksum": inventory.schema_checksum,
        "canonical_checksum": SQL_SCHEMA_V1.checksum,
        "schema_valid": True,
        "snapshot_isolation": inventory.snapshot_isolation_enabled,
        "change_tracking": inventory.change_tracking_enabled,
        "change_tracking_retention_days": inventory.change_tracking_retention_days,
        "change_tracking_auto_cleanup": inventory.change_tracking_auto_cleanup,
        "tracked_tables": [
            f"{s}.{t}" for s, t in sorted(inventory.change_tracking_tables)
        ],
        "client_editability": True,
        "client_server_roles": permissions["server_roles"],
        "client_database_roles": permissions["database_roles"],
        "connection_encrypted": True,
        "certificate_validated": True,
        "feed_current_version": int(feed_row[0]),
        "feed_min_valid_version": int(feed_row[1]),
        "backup_restore": backup_result,
    }


def validate_tls_connectivity(config: DeploymentConfig) -> dict[str, object]:
    """Validate a renewed certificate without coupling renewal to schema state."""
    admin = read_secret(_secret_path(config, "admin"))
    verify_secret_matches(admin, config, role="admin")
    with connect(
        replace(admin, database="master"),
        database="master",
        app="OSTV SQL TLS Validator",
    ) as connection:
        _require_owned_server(connection, admin, config)
        cursor = connection.cursor()
        try:
            cursor.execute(
                "SELECT CONVERT(nvarchar(128), SERVERPROPERTY('ProductVersion')), "
                "CONVERT(int, SERVERPROPERTY('ProductMajorVersion')), "
                "c.encrypt_option FROM sys.dm_exec_connections c "
                "WHERE c.session_id=@@SPID"
            )
            row = cursor.fetchone()
        finally:
            cursor.close()
    if int(row[1]) != _SUPPORTED_SQL_SERVER_MAJOR_VERSION:
        raise this_deployment_requires_supported_sql_server()
    if str(row[2]).casefold() != "true":
        raise validated_administrator_connection_is_not_encrypted()
    return {
        "status": "tls-connectivity-valid",
        "server_version": str(row[0]),
        "connection_encrypted": True,
        "certificate_validated": True,
        "container_ownership_validated": True,
    }


def _permission_inventory(cursor) -> dict[str, object]:
    cursor.execute(
        "SELECT r.name FROM sys.server_role_members rm JOIN sys.server_principals r "
        "ON r.principal_id=rm.role_principal_id JOIN sys.server_principals m "
        "ON m.principal_id=rm.member_principal_id WHERE m.name=ORIGINAL_LOGIN() ORDER BY r.name"
    )
    server_roles = [str(row[0]) for row in cursor.fetchall()]
    cursor.execute(
        "SELECT r.name FROM sys.database_role_members rm JOIN sys.database_principals r "
        "ON r.principal_id=rm.role_principal_id JOIN sys.database_principals m "
        "ON m.principal_id=rm.member_principal_id WHERE m.name=USER_NAME() ORDER BY r.name"
    )
    database_roles = [str(row[0]) for row in cursor.fetchall()]
    cursor.execute(
        "SELECT COALESCE(HAS_PERMS_BY_NAME(DB_NAME(), N'DATABASE', N'ALTER'),0), "
        "COALESCE(HAS_PERMS_BY_NAME(DB_NAME(), N'DATABASE', N'CONTROL'),0), "
        "COALESCE(HAS_PERMS_BY_NAME(NULL,NULL,N'CREATE ANY DATABASE'),0), "
        "COALESCE(HAS_PERMS_BY_NAME(NULL,NULL,N'ALTER ANY LOGIN'),0)"
    )
    elevated = tuple(int(value) for value in cursor.fetchone())
    return {
        "server_roles": server_roles,
        "database_roles": database_roles,
        "elevated": elevated,
    }


def _validate_permission_inventory(value: dict[str, object]) -> None:
    forbidden_server = {"sysadmin", "dbcreator", "securityadmin", "serveradmin"}
    forbidden_database = {"db_owner", "db_ddladmin", "db_securityadmin"}
    if forbidden_server.intersection(value["server_roles"]):
        raise application_login_has_a_forbidden_server()
    if forbidden_database.intersection(value["database_roles"]):
        raise application_login_has_a_forbidden_database()
    if set(value["database_roles"]) != set(SQL_CLIENT_DATABASE_ROLES):
        raise application_database_role_membership()
    if tuple(value["elevated"]) != (0, 0, 0, 0):
        raise application_login_has_forbidden_elevated_permissions()


def _require_database_absent(connection, database: str, message: str) -> None:
    if scalar(connection, "SELECT DB_ID(?)", database) is not None:
        raise RuntimeError(message)


def _require_canonical(report, prefix: str) -> None:
    if not report.is_valid:
        raise RuntimeError(prefix + report.user_message)


def _require_matching_fingerprint(actual: object, expected: object) -> None:
    if actual != expected:
        raise restored_database_fingerprint_does_not_match()


def _require_owned_server(
    connection: pyodbc.Connection,
    secret: ConnectionSecret,
    config: DeploymentConfig,
) -> None:
    require_marker(server_marker(connection), secret.ownership_marker, "server")
    actual_kind = str(
        scalar(
            connection,
            "SELECT CONVERT(nvarchar(256), value) FROM sys.extended_properties "
            "WHERE class=0 AND name=?",
            DEPLOYMENT_KIND_PROPERTY,
        )
        or ""
    )
    expected_kind = f"{CONTAINER_DEPLOYMENT_KIND}:{config.container_name}"
    if actual_kind != expected_kind:
        raise refusing_operation_because_the_sql_container()


def repair_permissions(config: DeploymentConfig) -> dict[str, object]:
    admin = read_secret(_secret_path(config, "admin"))
    client = read_secret(_secret_path(config, "client"))
    with connect(replace(admin, database="master"), database="master") as connection:
        _require_owned_server(connection, admin, config)
    with connect(admin, database=config.database) as connection:
        require_marker(database_marker(connection), admin.ownership_marker, "database")
    _configure_client(
        config, replace(admin, database="master"), admin, client, rotate=False
    )
    validate_environment(config, run_backup=False)
    return {"status": "permissions-repaired", "client_verified": True}


def rotate_client_password(config: DeploymentConfig) -> dict[str, object]:
    admin = read_secret(_secret_path(config, "admin"))
    old = read_secret(_secret_path(config, "client"))
    with connect(replace(admin, database="master"), database="master") as connection:
        _require_owned_server(connection, admin, config)
        if _client_login_exists(connection, config) and not _client_login_may_change(
            connection, config, admin
        ):
            raise client_login_password_was_not_changed(
                config.client_login, _client_login_confirmation(config)
            )
    replacement = replace(old, password=_password())
    temporary = config.secrets_directory / "client.next.json"
    write_secret(temporary, replacement)
    try:
        _configure_client(
            config,
            replace(admin, database="master"),
            admin,
            replacement,
            rotate=True,
        )
        os.replace(temporary, _secret_path(config, "client"))
    except Exception as rotation_error:
        temporary.unlink(missing_ok=True)
        try:
            _configure_client(
                config,
                replace(admin, database="master"),
                admin,
                old,
                rotate=True,
            )
        except Exception as rollback_error:
            raise client_password_rotation_and_rollback_both(
                (rotation_error, rollback_error)
            ) from rollback_error
        raise
    return {
        "status": "client-password-rotated",
        "client_verified": True,
        "secret_printed": False,
    }


def backup_database(config: DeploymentConfig) -> Path:
    admin = read_secret(_secret_path(config, "admin"))
    with connect(
        replace(admin, database="master"), database="master", app="OSTV SQL Backup"
    ) as connection:
        _require_owned_server(connection, admin, config)
        with connect(
            admin, database=config.database, app="OSTV SQL Backup Ownership"
        ) as database_connection:
            require_marker(
                database_marker(database_connection), admin.ownership_marker, "database"
            )
        return _backup(config, connection, config.database, prefix="full")


def _backup(
    config: DeploymentConfig,
    connection: pyodbc.Connection,
    database_name: str,
    *,
    prefix: str,
) -> Path:
    config.backup_host_directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    path = config.backup_host_directory / f"{database_name}_{prefix}_{timestamp}.bak"
    sql_path = config.backup_sql_directory / path.name
    quoted = quote_identifier(database_name)
    connection.timeout = 600
    cursor = connection.cursor()
    try:
        cursor.execute(
            f"DECLARE @path nvarchar(4000)=?; BACKUP DATABASE {quoted} TO DISK=@path "
            "WITH COPY_ONLY, CHECKSUM, INIT, STATS=10; "
            "RESTORE VERIFYONLY FROM DISK=@path WITH CHECKSUM;",
            str(sql_path),
        )
        drain_results(cursor)
    finally:
        cursor.close()
    if not path.is_file() or path.stat().st_size == 0:
        raise sql_server_did_not_create()
    os.chmod(path, 0o600)
    return path


def restore_verify(config: DeploymentConfig, path: Path) -> dict[str, object]:
    _, sql_path = _resolve_backup_path(config, path)
    admin = read_secret(_secret_path(config, "admin"))
    marker = f"restore-{uuid.uuid4()}"
    target = (
        "OSTV_RESTORE_"
        + datetime.now(UTC).strftime("%Y%m%d_%H%M%S_")
        + secrets.token_hex(4)
    )
    quote_identifier(target)
    data_path = config.data_sql_directory / f"{target}.mdf"
    log_path = config.data_sql_directory / f"{target}_log.ldf"
    admin_master = replace(admin, database="master")
    target_secret = replace(admin, database=target)
    created = False
    marked = False
    result: dict[str, object] | None = None
    operation_error: Exception | None = None
    try:
        with connect(
            admin_master, database="master", app="OSTV SQL Restore Verification"
        ) as connection:
            _require_owned_server(connection, admin, config)
            _require_database_absent(
                connection,
                target,
                "The unique restore-validation database already exists.",
            )
            try:
                _restore_database_files(
                    connection, sql_path, target, data_path, log_path
                )
            finally:
                created = scalar(connection, "SELECT DB_ID(?)", target) is not None
        with connect(
            target_secret, database=target, app="OSTV SQL Restore Ownership"
        ) as connection:
            cursor = connection.cursor()
            try:
                set_extended_property(cursor, DISPOSABLE_PROPERTY, marker)
                marked = True
            finally:
                cursor.close()
            require_marker(
                database_marker(connection), admin.ownership_marker, "restored database"
            )
            _adopt_restored_database_identity(connection)
        inventory = SqlSchemaInspector().inspect(
            _location(admin, target), admin.password
        )
        report = SqlSchemaValidator(SQL_SCHEMA_V1.core_schema).validate(inventory)
        _require_canonical(
            report, "The restored validation database is not canonical: "
        )
        result = {
            "restore_verified": True,
            "restore_schema_valid": True,
            "restore_target_removed": True,
        }
    except Exception as exc:
        operation_error = exc
    cleanup_error: Exception | None = None
    try:
        if created:
            _drop_created_database(
                config,
                admin,
                target,
                disposable_marker=marker if marked else None,
            )
    except Exception as exc:
        cleanup_error = exc
    _raise_after_cleanup(
        "Restore verification",
        operation_error,
        () if cleanup_error is None else (cleanup_error,),
    )
    if result is None:
        raise restore_verification_ended_without_a_result()
    return result


def _resolve_backup_path(config: DeploymentConfig, path: Path) -> tuple[Path, Path]:
    path = path.resolve()
    backup_root = config.backup_host_directory.resolve()
    if (
        backup_root not in path.parents
        or not path.is_file()
        or path.suffix.casefold() != ".bak"
    ):
        raise restore_source_is_outside_the_owned()
    return path, config.backup_sql_directory / path.relative_to(backup_root)


def _quoted_text(variable: str) -> str:
    return f"NCHAR(39) + REPLACE({variable},NCHAR(39),NCHAR(39)+NCHAR(39)) + NCHAR(39)"


def _restore_database_files(
    connection: pyodbc.Connection,
    sql_path: Path,
    target: str,
    data_path: Path,
    log_path: Path,
) -> None:
    connection.timeout = 600
    cursor = connection.cursor()
    try:
        cursor.execute(
            "DECLARE @path nvarchar(4000)=?; RESTORE VERIFYONLY FROM DISK=@path WITH CHECKSUM",
            str(sql_path),
        )
        cursor.execute(
            "DECLARE @path nvarchar(4000)=?; RESTORE FILELISTONLY FROM DISK=@path",
            str(sql_path),
        )
        rows = cursor.fetchall()
        data_rows = [row for row in rows if str(row[2]).upper() == "D"]
        log_rows = [row for row in rows if str(row[2]).upper() == "L"]
        if len(data_rows) != 1 or len(log_rows) != 1:
            raise restore_expects_exactly_one_data()
        cursor.execute(
            f"DECLARE @path nvarchar(4000)=?, @data sysname=?, @log sysname=?, "
            f"@dataPath nvarchar(4000)=?, @logPath nvarchar(4000)=?; "
            f"DECLARE @sql nvarchar(max)=N'RESTORE DATABASE {quote_identifier(target)} FROM DISK=' + "
            f"{_quoted_text('@path')} + N' WITH CHECKSUM, RECOVERY, MOVE ' + "
            f"QUOTENAME(@data,NCHAR(39)) + N' TO ' + {_quoted_text('@dataPath')} + "
            f"N', MOVE ' + QUOTENAME(@log,NCHAR(39)) + N' TO ' + {_quoted_text('@logPath')}; EXEC(@sql);",
            str(sql_path),
            str(data_rows[0][0]),
            str(log_rows[0][0]),
            str(data_path),
            str(log_path),
        )
        drain_results(cursor)
    finally:
        cursor.close()


def _drop_created_database(
    config: DeploymentConfig,
    admin: ConnectionSecret,
    target: str,
    *,
    disposable_marker: str | None,
    allow_configured_name: bool = False,
) -> None:
    unmarked_name_is_safe = RESTORE_DATABASE_NAME.fullmatch(target) or (
        allow_configured_name and target == config.database
    )
    if disposable_marker is None and not unmarked_name_is_safe:
        raise refusing_unmarked_cleanup_for_a_non()
    admin_master = replace(admin, database="master")
    with connect(
        admin_master, database="master", app="OSTV SQL Deterministic Cleanup"
    ) as connection:
        _require_owned_server(connection, admin, config)
        if scalar(connection, "SELECT DB_ID(?)", target) is None:
            return
        if active_application_sessions(connection, target):
            raise refusing_cleanup_while_ost_visualizer_sessions()
        if disposable_marker is not None:
            target_secret = replace(admin, database=target)
            with connect(target_secret, database=target) as target_connection:
                value = scalar(
                    target_connection,
                    "SELECT CONVERT(nvarchar(128), value) FROM sys.extended_properties "
                    "WHERE class=0 AND name=?",
                    DISPOSABLE_PROPERTY,
                )
                require_marker(
                    str(value or ""), disposable_marker, "temporary database"
                )
        _drop_database(connection, target)


def _drop_database(connection: pyodbc.Connection, name: str) -> None:
    cursor = connection.cursor()
    try:
        cursor.execute(
            f"ALTER DATABASE {quote_identifier(name)} SET SINGLE_USER "
            f"WITH ROLLBACK IMMEDIATE; DROP DATABASE {quote_identifier(name)}"
        )
        drain_results(cursor)
    finally:
        cursor.close()


def _drop_client_login(connection: pyodbc.Connection, config: DeploymentConfig) -> None:
    cursor = connection.cursor()
    try:
        cursor.execute(
            "DECLARE @sql nvarchar(max)=N'DROP LOGIN ' + QUOTENAME(?); EXEC(@sql);",
            config.client_login,
        )
    finally:
        cursor.close()


def _drop_created_client_login(
    config: DeploymentConfig, admin: ConnectionSecret
) -> None:
    admin_master = replace(admin, database="master")
    with connect(
        admin_master, database="master", app="OSTV SQL Provisioning Cleanup"
    ) as connection:
        _require_owned_server(connection, admin, config)
        if scalar(connection, "SELECT SUSER_ID(?)", config.client_login) is None:
            return
        _drop_client_login(connection, config)


def _raise_after_cleanup(
    operation: str,
    operation_error: Exception | None,
    cleanup_errors: tuple[Exception, ...],
) -> None:
    if operation_error is not None and cleanup_errors:
        raise and_deterministic_cleanup_both_failed(
            operation, (operation_error, *cleanup_errors)
        )
    if cleanup_errors:
        raise cleanup_failed(operation, cleanup_errors)
    if operation_error is not None:
        raise operation_error


def database_fingerprint(config: DeploymentConfig) -> dict[str, object]:
    admin = read_secret(_secret_path(config, "admin"))
    with connect(
        admin, database=config.database, app="OSTV Data Fingerprint"
    ) as connection:
        require_marker(database_marker(connection), admin.ownership_marker, "database")
        return _fingerprint_connection(config.database, connection)


def _fingerprint_connection(
    database_name: str, connection: pyodbc.Connection
) -> dict[str, object]:
    definitions: list[tuple[str, str, tuple[str, ...], tuple[str, ...]]] = []
    definitions.extend(
        (
            "dbo",
            table.name,
            tuple(column.name for column in table.columns),
            tuple(column.name for column in table.columns if column.primary_key),
        )
        for table in SQL_SCHEMA_V1.core_schema.tables
    )
    definitions.extend(
        (
            table.schema,
            table.name,
            tuple(column.name for column in table.columns),
            table.primary_key,
        )
        for table in SQL_SCHEMA_V1.tables
    )
    tables: dict[str, dict[str, object]] = {}
    for schema, table, columns, primary_key in sorted(definitions):
        column_sql = ",".join(quote_identifier(column) for column in columns)
        order_columns = primary_key or columns
        order_sql = ",".join(quote_identifier(column) for column in order_columns)
        cursor = connection.cursor()
        digest = hashlib.sha256()
        count = 0
        try:
            cursor.execute(
                _FINGERPRINT_CONNECTION_SQL.format(
                    column_sql=column_sql,
                    schema=quote_identifier(schema),
                    table=quote_identifier(table),
                    order_sql=order_sql,
                )
            )
            while True:
                rows = cursor.fetchmany(512)
                if not rows:
                    break
                for row in rows:
                    count += 1
                    for value in row:
                        encoded = _fingerprint_value(value)
                        digest.update(len(encoded).to_bytes(8, "big"))
                        digest.update(encoded)
        finally:
            cursor.close()
        tables[f"{schema}.{table}"] = {"rows": count, "sha256": digest.hexdigest()}
    canonical = json.dumps(tables, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )
    return {
        "database": database_name,
        "schema_checksum": SQL_SCHEMA_V1.checksum,
        "database_sha256": hashlib.sha256(canonical).hexdigest(),
        "tables": tables,
    }


def _fingerprint_value(value: object) -> bytes:
    if value is None:
        return b"N"
    if isinstance(value, bytes):
        return b"B" + value
    if isinstance(value, float):
        return b"F" + struct.pack(">d", value)
    if isinstance(value, bool):
        return b"T1" if value else b"T0"
    if isinstance(value, (date, datetime, time)):
        return b"D" + value.isoformat().encode("utf-8")
    return b"S" + str(value).encode("utf-8")


def _adopt_restored_database_identity(connection: pyodbc.Connection) -> bool:
    """Re-key canonical collaboration rows to a restored database incarnation."""
    cursor = connection.cursor()
    try:
        cursor.execute(
            "SELECT CONVERT(nvarchar(36), m.[DatabaseGuid]), "
            "CONVERT(nvarchar(36), r.database_guid), "
            "(SELECT COUNT_BIG(*) FROM [ostv].[DatabaseMetadata] counted "
            "WHERE counted.[Product]=N'OST Visualizer') "
            "FROM [ostv].[DatabaseMetadata] m "
            "CROSS JOIN sys.database_recovery_status r "
            "WHERE m.[Product]=N'OST Visualizer' AND r.database_id=DB_ID()"
        )
        row = cursor.fetchone()
        if row is None or int(row[2]) != 1:
            raise restored_database_does_not_have_one()
        old_guid, current_guid = str(row[0]), str(row[1])
        if old_guid.casefold() == current_guid.casefold():
            return False
        cursor.execute(
            "SET XACT_ABORT ON; "
            "BEGIN TRY "
            "BEGIN TRANSACTION; "
            "DECLARE @old uniqueidentifier=?, @current uniqueidentifier=?; "
            "IF EXISTS (SELECT 1 FROM [ostv].[DatabaseMetadata] WHERE [DatabaseGuid]=@current) "
            "THROW 51000, 'The restored database identity is already present.', 1; "
            "INSERT INTO [ostv].[DatabaseMetadata] "
            "([DatabaseGuid],[Product],[SchemaVersion],[CreatedAt],[CreatedBy],"
            "[LastMigratedAt],[LastMigratedBy],[WriterMode]) "
            "SELECT @current,[Product],[SchemaVersion],[CreatedAt],[CreatedBy],"
            "[LastMigratedAt],[LastMigratedBy],[WriterMode] "
            "FROM [ostv].[DatabaseMetadata] WHERE [DatabaseGuid]=@old; "
            "IF @@ROWCOUNT<>1 THROW 51000, 'The source database identity disappeared.', 1; "
            "UPDATE [ostv].[Sessions] SET [DatabaseGuid]=@current WHERE [DatabaseGuid]=@old; "
            "UPDATE [ostv].[UserBidWorkspaceState] SET [DatabaseGuid]=@current WHERE [DatabaseGuid]=@old; "
            "UPDATE [ostv].[UserPageWorkspaceState] SET [DatabaseGuid]=@current WHERE [DatabaseGuid]=@old; "
            "UPDATE [ostv].[ChangeLog] SET [DatabaseGuid]=@current WHERE [DatabaseGuid]=@old; "
            "UPDATE [ostv].[ChangeTransactions] SET [DatabaseGuid]=@current WHERE [DatabaseGuid]=@old; "
            "DELETE FROM [ostv].[DatabaseMetadata] WHERE [DatabaseGuid]=@old; "
            "IF @@ROWCOUNT<>1 THROW 51000, 'The old database identity was not removed.', 1; "
            "COMMIT TRANSACTION; "
            "END TRY "
            "BEGIN CATCH "
            "IF @@TRANCOUNT>0 ROLLBACK TRANSACTION; "
            "THROW; "
            "END CATCH",
            old_guid,
            current_guid,
        )
        drain_results(cursor)
        return True
    finally:
        cursor.close()


@dataclass
class _MigrationProgress:
    current_name: str
    created: bool = False
    marked: bool = False
    client_login_created: bool = False

    def note_client_login_created(self) -> None:
        self.client_login_created = True


def restore_migration(
    config: DeploymentConfig,
    path: Path,
    source_marker_path: Path,
    expected_fingerprint_path: Path,
) -> dict[str, object]:
    expected_opt_in = f"restore-migration-{config.database}"
    if os.environ.get("OSTV_CONFIRM_DESTRUCTIVE") != expected_opt_in:
        raise set_ostv_confirm_destructive_for_migration(expected_opt_in)
    _, sql_path = _resolve_backup_path(config, path)
    for private_file in (source_marker_path, expected_fingerprint_path):
        require_private_file(private_file, label="migration validation file")
    source_marker = source_marker_path.read_text(encoding="utf-8").strip()
    uuid.UUID(source_marker)
    expected_fingerprint = _read_expected_fingerprint(expected_fingerprint_path)
    admin = read_secret(_secret_path(config, "admin"))
    admin_master = replace(admin, database="master")
    staging = (
        "OSTV_MIGRATE_"
        + datetime.now(UTC).strftime("%Y%m%d_%H%M%S_")
        + secrets.token_hex(4)
    )
    quote_identifier(staging)
    disposable_marker = f"migration-{uuid.uuid4()}"
    progress = _MigrationProgress(current_name=staging)
    operation_error: Exception | None = None
    actual_fingerprint: dict[str, object] | None = None
    validation: dict[str, object] | None = None
    try:
        _restore_migration_staging(config, admin, admin_master, sql_path, progress)
        actual_fingerprint = _validate_migration_staging(
            config,
            admin,
            progress,
            disposable_marker=disposable_marker,
            source_marker=source_marker,
            expected_fingerprint=expected_fingerprint,
        )
        _adopt_migration_staging(config, admin_master, admin, progress)
        restored = replace(admin, database=config.database)
        _configure_client(
            config,
            admin_master,
            restored,
            read_secret(_secret_path(config, "client")),
            rotate=False,
            migrating=True,
            login_created=progress.note_client_login_created,
        )
        validation = validate_environment(config, run_backup=False)
        with connect(
            restored, database=config.database, app="OSTV Migration Finalization"
        ) as connection:
            _drop_disposable_property(connection)
        progress.created = False
    except Exception as exc:
        operation_error = exc
    cleanup_errors = _migration_cleanup_errors(
        config, admin, progress, disposable_marker, operation_error
    )
    _raise_after_cleanup("Migration", operation_error, cleanup_errors)
    if actual_fingerprint is None:
        raise migration_ended_without_a_validated_fingerprint()
    if validation is None:
        raise migration_ended_without_canonical_validation()
    return {
        "status": "migration-restored",
        "schema_valid": validation["schema_valid"],
        "data_fingerprint_match": True,
        "database_sha256": actual_fingerprint["database_sha256"],
    }


def _read_expected_fingerprint(expected_fingerprint_path: Path) -> object:
    try:
        return json.loads(expected_fingerprint_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise expected_migration_fingerprint_is_unreadable() from exc


def _restore_migration_staging(
    config: DeploymentConfig,
    admin: ConnectionSecret,
    admin_master: ConnectionSecret,
    sql_path: str,
    progress: _MigrationProgress,
) -> None:
    staging = progress.current_name
    with connect(
        admin_master, database="master", app="OSTV Container Migration"
    ) as connection:
        _require_owned_server(connection, admin, config)
        _require_database_absent(
            connection,
            config.database,
            "The migration target database already exists; refusing overwrite.",
        )
        _require_database_absent(
            connection,
            staging,
            "The unique migration staging database already exists.",
        )
        try:
            _restore_database_files(
                connection,
                sql_path,
                staging,
                config.data_sql_directory / f"{staging}.mdf",
                config.data_sql_directory / f"{staging}_log.ldf",
            )
        finally:
            progress.created = (
                scalar(connection, "SELECT DB_ID(?)", staging) is not None
            )


def _validate_migration_staging(
    config: DeploymentConfig,
    admin: ConnectionSecret,
    progress: _MigrationProgress,
    *,
    disposable_marker: str,
    source_marker: str,
    expected_fingerprint: object,
) -> dict[str, object]:
    staging = progress.current_name
    staged = replace(admin, database=staging)
    with connect(
        staged, database=staging, app="OSTV Migration Validation"
    ) as connection:
        cursor = connection.cursor()
        try:
            set_extended_property(cursor, DISPOSABLE_PROPERTY, disposable_marker)
            progress.marked = True
        finally:
            cursor.close()
        require_marker(database_marker(connection), source_marker, "source database")
        actual_fingerprint = _fingerprint_connection(config.database, connection)
        _require_matching_fingerprint(actual_fingerprint, expected_fingerprint)
        _adopt_restored_database_identity(connection)
        inventory = SqlSchemaInspector().inspect(
            _location(admin, staging), admin.password
        )
        report = SqlSchemaValidator(SQL_SCHEMA_V1.core_schema).validate(inventory)
        _require_canonical(report, "The adopted migration database is not canonical: ")
        cursor = connection.cursor()
        try:
            set_extended_property(cursor, DATABASE_PROPERTY, admin.ownership_marker)
        finally:
            cursor.close()
    return actual_fingerprint


def _adopt_migration_staging(
    config: DeploymentConfig,
    admin_master: ConnectionSecret,
    admin: ConnectionSecret,
    progress: _MigrationProgress,
) -> None:
    staging = progress.current_name
    with connect(
        admin_master, database="master", app="OSTV Migration Adoption"
    ) as connection:
        _require_owned_server(connection, admin, config)
        _require_database_absent(
            connection,
            config.database,
            "The migration target appeared during validation; refusing overwrite.",
        )
        cursor = connection.cursor()
        try:
            cursor.execute(
                f"ALTER DATABASE {quote_identifier(staging)} MODIFY NAME = "
                f"{quote_identifier(config.database)}"
            )
        finally:
            cursor.close()
        progress.current_name = config.database
        cursor = connection.cursor()
        try:
            cursor.execute(
                f"ALTER AUTHORIZATION ON DATABASE::{quote_identifier(config.database)} "
                f"TO {quote_identifier(config.admin_login)}"
            )
        finally:
            cursor.close()


def _migration_cleanup_errors(
    config: DeploymentConfig,
    admin: ConnectionSecret,
    progress: _MigrationProgress,
    disposable_marker: str,
    operation_error: Exception | None,
) -> tuple[Exception, ...]:
    cleanup_error: Exception | None = None
    if progress.created:
        try:
            _drop_created_database(
                config,
                admin,
                progress.current_name,
                disposable_marker=disposable_marker if progress.marked else None,
            )
        except Exception as exc:
            cleanup_error = exc
    login_cleanup_error: Exception | None = None
    if operation_error is not None and progress.client_login_created:
        try:
            _drop_created_client_login(config, admin)
        except Exception as exc:
            login_cleanup_error = exc
    return tuple(
        error for error in (cleanup_error, login_cleanup_error) if error is not None
    )


def uninstall_database(config: DeploymentConfig) -> dict[str, object]:
    expected = f"uninstall-{config.database}"
    if os.environ.get("OSTV_CONFIRM_DESTRUCTIVE") != expected:
        raise set_ostv_confirm_destructive_for_owned(expected)
    admin = read_secret(_secret_path(config, "admin"))
    admin_master = replace(admin, database="master")
    with connect(
        admin_master, database="master", app="OSTV SQL Uninstall"
    ) as connection:
        _require_owned_server(connection, admin, config)
        if active_application_sessions(connection, config.database):
            raise refusing_uninstall_while_ost_visualizer_sessions()
        with connect(admin, database=config.database) as database_connection:
            require_marker(
                database_marker(database_connection), admin.ownership_marker, "database"
            )
        login_exists = _client_login_exists(connection, config)
        login_removable = login_exists and _client_login_may_change(
            connection, config, admin
        )
        backup = _backup(config, connection, config.database, prefix="pre-uninstall")
        _drop_database(connection, config.database)
        if login_removable:
            _drop_client_login(connection, config)
    if login_removable:
        login_result = "was removed."
    elif login_exists:
        login_result = (
            "was kept because it is not marked as created by this deployment."
        )
    else:
        login_result = "did not exist."
    return {
        "status": "owned-database-removed",
        "recovery_backup": str(backup),
        "client_login": f"The SQL login {config.client_login} {login_result}",
        "sql_package_removed": False,
    }


def cleanup_restore_databases(config: DeploymentConfig) -> dict[str, object]:
    if os.environ.get("OSTV_CONFIRM_DESTRUCTIVE") != "cleanup-restore-validation":
        raise set_ostv_confirm_destructive_cleanup_restore()
    admin = read_secret(_secret_path(config, "admin"))
    admin_master = replace(admin, database="master")
    removed: list[str] = []
    with connect(
        admin_master, database="master", app="OSTV SQL Restore Recovery"
    ) as connection:
        _require_owned_server(connection, admin, config)
        cursor = connection.cursor()
        try:
            cursor.execute(
                "SELECT name FROM sys.databases WHERE name LIKE N'OSTV[_]RESTORE[_]%'"
            )
            names = [str(row[0]) for row in cursor.fetchall()]
        finally:
            cursor.close()
        for name in names:
            if not name.startswith(
                "OSTV_RESTORE_"
            ) or not RESTORE_DATABASE_NAME.fullmatch(name):
                raise restore_prefixed_database_has_an_unsafe()
            if active_application_sessions(connection, name):
                raise refusing_cleanup_while_application_sessions_use(name)
            target = replace(admin, database=name)
            with connect(
                target, database=name, app="OSTV SQL Restore Recovery Marker"
            ) as target_connection:
                require_marker(
                    database_marker(target_connection),
                    admin.ownership_marker,
                    "restored database",
                )
                disposable = str(
                    scalar(
                        target_connection,
                        "SELECT CONVERT(nvarchar(128), value) FROM sys.extended_properties WHERE class=0 AND name=?",
                        DISPOSABLE_PROPERTY,
                    )
                    or ""
                )
                if not disposable.startswith("restore-"):
                    raise restore_database_lacks_the_expected_disposable()
                uuid.UUID(disposable.removeprefix("restore-"))
            _drop_database(connection, name)
            removed.append(name)
    return {"status": "restore-cleanup-complete", "removed": removed}


def lifecycle_test(config: DeploymentConfig) -> dict[str, object]:
    client = read_secret(_secret_path(config, "client"))
    verify_secret_matches(client, config, role="client")
    inventory = SqlSchemaInspector().inspect(
        _location(client, config.database), client.password
    )
    location = replace(
        _location(client, config.database), database_guid=inventory.database_guid
    )
    descriptor = DatabaseDescriptor.for_sql_server(
        location,
        schema_version=SQL_SCHEMA_V1.version,
    )
    registry = DatabaseDescriptorRegistry()
    registry.register(descriptor)

    class _CredentialStore:
        def read_password(self, _target: str) -> str:
            return client.password

        def write_password(self, _target: str, _username: str, _password: str) -> None:
            raise lifecycle_validation_credentials_are_read()

        def delete_password(self, _target: str) -> None:
            raise lifecycle_validation_credentials_are_read()

    credentials = _CredentialStore()
    remote_reader = SqlRemoteChangeReader(registry, credentials)
    store = SqlCollaborationStore(registry, credentials, remote_reader)
    session = store.start_session(
        descriptor.database_id,
        str(uuid.uuid4()),
        str(uuid.uuid4()),
        "sql-deployment-validation",
        "sql-server",
        APPLICATION_VERSION,
    )
    lock = None
    feed_valid = False
    try:
        store.heartbeat(
            descriptor.database_id,
            session.session_id,
            session.last_acknowledged_version,
            None,
            None,
            PresenceMode.VIEWING,
        )
        lock = store.acquire_lock(
            descriptor.database_id,
            session.session_id,
            ResourceRef("database", descriptor.database_id),
            "SQL deployment lifecycle validation",
        )
        poll = store.poll_changes(
            descriptor.database_id,
            session.last_acknowledged_version,
            1,
            session.session_id,
        )
        observed = poll.observed_batch
        feed_valid = bool(
            observed.feed_epoch
            and observed.minimum_valid_version <= observed.high_water_version
            and observed.delivered_through_version <= observed.high_water_version
        )
        if not feed_valid:
            raise initial_collaboration_feed_reconciliation()
    finally:
        if lock is not None:
            store.release_lock(
                descriptor.database_id,
                session.session_id,
                lock.lock_token,
            )
        store.close_session(
            descriptor.database_id,
            session.session_id,
            "sql-deployment-validation-complete",
        )
    with connect(
        client, database=config.database, app="OSTV SQL Lifecycle Cleanup Verification"
    ) as connection:
        cursor = connection.cursor()
        try:
            cursor.execute(
                "SELECT "
                "(SELECT COUNT(*) FROM [ostv].[Sessions] WHERE [SessionId]=? AND [DisconnectedAt] IS NULL), "
                "(SELECT COUNT(*) FROM [ostv].[Presence] WHERE [SessionId]=?), "
                "(SELECT COUNT(*) FROM [ostv].[Locks] WHERE [OwnerSessionId]=?)",
                session.session_id,
                session.session_id,
                session.session_id,
            )
            cleanup = tuple(int(value) for value in cursor.fetchone())
        finally:
            cursor.close()
    if cleanup != (0, 0, 0):
        raise application_lifecycle_validation_left_an_active()
    return {
        "status": "lifecycle-valid",
        "session_started": True,
        "heartbeat_and_presence": True,
        "lease_acquire_release": True,
        "initial_feed_reconciliation": feed_valid,
        "active_sessions_after_close": cleanup[0],
        "presence_rows_after_close": cleanup[1],
        "locks_after_close": cleanup[2],
    }


def _location(secret: ConnectionSecret, database: str) -> SqlServerDatabaseLocation:
    return SqlServerDatabaseLocation(
        server=f"tcp:{secret.server},{secret.port}",
        database=database,
        authentication_mode=SqlAuthenticationMode.SQL_SERVER,
        username=secret.username,
        encrypt=True,
        trust_server_certificate=False,
        connection_timeout_seconds=10,
        command_timeout_seconds=600,
    )


def _error_lines(error: Exception, indent: str = "") -> list[str]:
    lines = [f"{indent}{type(error).__name__}: {error}"]
    if isinstance(error, ExceptionGroup):
        for reason in error.exceptions:
            lines.extend(_error_lines(reason, f"{indent}  "))
    return lines


def _redacted_error(error: Exception) -> str:
    passwords: list[str] = []
    for role in ("bootstrap", "admin", "client"):
        path = PRIVATE_STATE_ROOT / "secrets" / "container" / f"{role}.json"
        if not path.exists():
            continue
        try:
            passwords.append(read_secret(path).password)
        except RuntimeError:
            continue
    return redact_text("\n".join(_error_lines(error)), tuple(passwords))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Manage the owned OST Visualizer SQL Server deployment."
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("create-secrets")
    sub.add_parser("create-recovery-bootstrap")
    sub.add_parser("bootstrap-admin")
    sub.add_parser("provision")
    validate_parser = sub.add_parser("validate")
    validate_parser.add_argument("--with-backup-restore", action="store_true")
    sub.add_parser("validate-tls-connectivity")
    sub.add_parser("backup")
    restore_parser = sub.add_parser("restore-verify")
    restore_parser.add_argument("path")
    migrate_parser = sub.add_parser("restore-migration")
    migrate_parser.add_argument("path")
    migrate_parser.add_argument("source_marker")
    migrate_parser.add_argument("expected_fingerprint")
    sub.add_parser("fingerprint")
    sub.add_parser("repair-permissions")
    sub.add_parser("rotate-client-password")
    sub.add_parser("uninstall-database")
    sub.add_parser("cleanup-restores")
    sub.add_parser("lifecycle-test")
    args = parser.parse_args(argv)
    try:
        config = load_config()
        if args.command == "create-secrets":
            result = create_secrets(config)
        elif args.command == "create-recovery-bootstrap":
            result = create_recovery_bootstrap(config)
        elif args.command == "bootstrap-admin":
            result = bootstrap_admin(config)
        elif args.command == "provision":
            result = provision_database(config)
        elif args.command == "validate":
            result = validate_environment(config, run_backup=args.with_backup_restore)
        elif args.command == "validate-tls-connectivity":
            result = validate_tls_connectivity(config)
        elif args.command == "backup":
            result = {"status": "backup-complete", "path": str(backup_database(config))}
        elif args.command == "restore-verify":
            result = restore_verify(config, Path(args.path))
        elif args.command == "restore-migration":
            result = restore_migration(
                config,
                Path(args.path),
                Path(args.source_marker),
                Path(args.expected_fingerprint),
            )
        elif args.command == "fingerprint":
            result = database_fingerprint(config)
        elif args.command == "repair-permissions":
            result = repair_permissions(config)
        elif args.command == "rotate-client-password":
            result = rotate_client_password(config)
        elif args.command == "uninstall-database":
            result = uninstall_database(config)
        elif args.command == "cleanup-restores":
            result = cleanup_restore_databases(config)
        else:
            result = lifecycle_test(config)
    except Exception as exc:
        echo(_redacted_error(exc), file=sys.stderr)
        return 1
    echo(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
