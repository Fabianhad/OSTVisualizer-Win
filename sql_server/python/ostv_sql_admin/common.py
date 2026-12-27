from __future__ import annotations

import argparse
import hmac
import ipaddress
import json
import os
import re
import stat
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal

import pyodbc

from .console import echo
from .errors import (
    configured_administrator_login_is_sa,
    configured_client_login_is_an_administrator,
    configured_container_name_is_invalid,
    configured_docker_network_name_is_invalid,
    configured_interface_name_is_invalid,
    configured_port_is_invalid,
    configured_public_wireguard_endpoint_is_invalid,
    configured_sql_certificate_name_is_invalid,
    configured_sql_identifier_is_invalid,
    configured_sql_server_edition_is_invalid,
    credential_does_not_match_the_deployment,
    credential_file_has_an_invalid_shape,
    credential_file_has_invalid_types,
    credential_file_is_unreadable,
    is_required,
    must_be_owned_by_root,
    ostv_sql_image,
    ostv_state_root_must_be_exactly,
    permissions_must_be_0600,
    permissions_must_be_0700,
    private_deployment_configuration_contains_unresolved_placeholders,
    private_deployment_configuration_has_an_invalid,
    private_deployment_configuration_is_malformed,
    private_deployment_configuration_is_unreadable,
    private_deployment_contains_an_invalid_uuid,
    private_deployment_files_must_be_under,
    private_deployment_path_has_a_missing,
    private_state_root,
    private_state_root_2,
    private_state_root_must_be_owned,
    public_sql_access_requires_one_global,
    refusing_an_unsafe_sql_database_identifier,
    refusing_an_unsafe_sql_identifier,
    refusing_operation_because_the_ownership_marker,
    requested_configuration_key_is_not_available,
    required_is_missing,
    required_must_not_be_a_symbolic,
    required_private_state_root_is_missing,
    sql_connection_value_contains_a_null,
    sql_container_address_is_not_usable,
    wireguard_and_docker_subnets,
    wireguard_and_docker_subnets_must_use,
    wireguard_server_address_is_not_usable,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

_PRIVATE_FILE_MODE = 0o600
_PRIVATE_DIRECTORY_MODE = 0o700
_IPV4_VERSION = 4
_IPV4_HOST_PREFIX_LENGTH = 32
_MAX_TCP_PORT = 65535
_GENERATED_BY_SETUP_PLACEHOLDER = "<GENERATED_BY_SETUP>"


# Administration commands are short-lived. Disabling pooling guarantees that a
# closed context also closes its SQL session before guarded cleanup continues.
pyodbc.pooling = False
PRIVATE_STATE_ROOT = Path("/home/SQLServer")
REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
DEPLOYMENT_PROPERTY = "OSTVisualizerUbuntuDeployment"
DEPLOYMENT_KIND_PROPERTY = "OSTVisualizerDeploymentKind"
DATABASE_PROPERTY = "OSTVisualizerUbuntuDatabase"
BACKUP_PROPERTY = "OSTVisualizerUbuntuBackupDirectory"
DISPOSABLE_PROPERTY = "OSTVisualizerDisposableTestRun"
CLIENT_LOGIN_PROPERTY = "OSTVisualizerClientLogin"
GENERATED_CREDENTIAL_PREFIX = "Ov!"
_GENERATED_CREDENTIAL = re.compile(
    re.escape(GENERATED_CREDENTIAL_PREFIX) + r"[A-Za-z0-9_-]+", re.ASCII
)
EXPECTED_DRIVER = "ODBC Driver 18 for SQL Server"
SAFE_SQL_IDENTIFIER = re.compile(r"\A[A-Za-z][A-Za-z0-9_]{0,127}\Z", re.ASCII)
SAFE_CONTAINER_NAME = re.compile(r"\A[A-Za-z][A-Za-z0-9_.-]{0,127}\Z", re.ASCII)
SAFE_INTERFACE_NAME = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9_.-]{0,14}\Z", re.ASCII)
SAFE_DNS_NAME = re.compile(
    r"\A[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?\Z", re.ASCII
)
PINNED_SQL_IMAGE = re.compile(
    r"\Amcr\.microsoft\.com/mssql/server:2025-CU[0-9]+-ubuntu-24\.04@sha256:[0-9a-f]{64}\Z",
    re.ASCII,
)
ENVIRONMENT_KEYS = frozenset(
    {
        "OSTV_STATE_ROOT",
        "OSTV_SQL_IMAGE",
        "OSTV_CONTAINER_NAME",
        "OSTV_DEPLOYMENT_ID",
        "OSTV_SQL_EDITION",
        "OSTV_SA_PASSWORD",
        "OSTV_SQL_DATABASE",
        "OSTV_SQL_ADMIN_LOGIN",
        "OSTV_SQL_CLIENT_LOGIN",
        "OSTV_SQL_HOST_PORT",
        "OSTV_SQL_VPN_PORT",
        "OSTV_SQL_PUBLIC_BIND_ADDRESS",
        "OSTV_SQL_PUBLIC_PORT",
        "OSTV_SQL_ALLOWED_SOURCE_CIDR",
        "OSTV_SQL_CERTIFICATE_NAME",
        "OSTV_WG_INTERFACE",
        "OSTV_WG_SERVER_ADDRESS",
        "OSTV_WG_PREFIX_LENGTH",
        "OSTV_WG_LISTEN_PORT",
        "OSTV_PUBLIC_INTERFACE",
        "OSTV_PUBLIC_ENDPOINT",
        "OSTV_DOCKER_NETWORK",
        "OSTV_DOCKER_SUBNET",
        "OSTV_SQL_CONTAINER_ADDRESS",
    }
)
NON_SECRET_ENVIRONMENT_KEYS = ENVIRONMENT_KEYS - {"OSTV_SA_PASSWORD"}


@dataclass(frozen=True, repr=False)
class ConnectionSecret:
    server: str
    port: int
    database: str
    username: str
    password: str
    encrypt: bool
    trust_server_certificate: bool
    ownership_marker: str

    def __repr__(self) -> str:
        return "ConnectionSecret(<redacted>)"


@dataclass(frozen=True)
class DeploymentConfig:
    server: str
    port: int
    database: str
    admin_login: str
    client_login: str
    edition: str
    secrets_directory: Path
    ownership_marker_file: Path
    backup_host_directory: Path
    backup_sql_directory: Path
    data_sql_directory: Path
    container_name: str


def load_config() -> DeploymentConfig:
    values = load_environment()
    return DeploymentConfig(
        server=values["OSTV_SQL_CERTIFICATE_NAME"],
        port=_port(values, "OSTV_SQL_HOST_PORT"),
        database=values["OSTV_SQL_DATABASE"],
        admin_login=values["OSTV_SQL_ADMIN_LOGIN"],
        client_login=values["OSTV_SQL_CLIENT_LOGIN"],
        edition=values["OSTV_SQL_EDITION"],
        secrets_directory=PRIVATE_STATE_ROOT / "secrets" / "container",
        ownership_marker_file=PRIVATE_STATE_ROOT / "ownership" / "container-marker",
        backup_host_directory=PRIVATE_STATE_ROOT / "backups",
        backup_sql_directory=Path("/var/opt/mssql/backup"),
        data_sql_directory=Path("/var/opt/mssql/data"),
        container_name=values["OSTV_CONTAINER_NAME"],
    )


def config_value(key: str) -> str:
    if key not in NON_SECRET_ENVIRONMENT_KEYS:
        raise requested_configuration_key_is_not_available()
    return load_environment()[key]


def read_secret(path: Path) -> ConnectionSecret:
    require_private_file(path)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise credential_file_is_unreadable(path.name) from exc
    expected = {
        "server",
        "port",
        "database",
        "username",
        "password",
        "encrypt",
        "trust_server_certificate",
        "ownership_marker",
    }
    string_keys = expected - {"port", "encrypt", "trust_server_certificate"}
    if not isinstance(payload, dict) or set(payload) != expected:
        raise credential_file_has_an_invalid_shape(path.name)
    if (
        any(not isinstance(payload[key], str) for key in string_keys)
        or type(payload["port"]) is not int
        or type(payload["encrypt"]) is not bool
        or type(payload["trust_server_certificate"]) is not bool
    ):
        raise credential_file_has_invalid_types(path.name)
    return ConnectionSecret(**payload)


def write_secret(path: Path, secret: ConnectionSecret) -> None:
    payload = {
        "server": secret.server,
        "port": secret.port,
        "database": secret.database,
        "username": secret.username,
        "password": secret.password,
        "encrypt": secret.encrypt,
        "trust_server_certificate": secret.trust_server_certificate,
        "ownership_marker": secret.ownership_marker,
    }
    atomic_write_private(path, json.dumps(payload, indent=2, sort_keys=True) + "\n")


def atomic_write_private(path: Path, content: str) -> None:
    _require_under_private_root(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(path.parent, 0o700)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            descriptor = -1
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        os.chmod(path, 0o600)
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        temporary.unlink(missing_ok=True)


def verify_secret_matches(
    secret: ConnectionSecret,
    config: DeploymentConfig,
    *,
    role: Literal["admin", "client"],
) -> None:
    expected_user = config.admin_login if role == "admin" else config.client_login
    if (
        secret.server != config.server
        or secret.port != config.port
        or secret.database != config.database
        or secret.username != expected_user
        or secret.encrypt is not True
        or secret.trust_server_certificate is not False
        or not secret.ownership_marker
    ):
        raise credential_does_not_match_the_deployment(role)


@contextmanager
def connect(
    secret: ConnectionSecret,
    *,
    database: str | None = None,
    app: str = "OSTV SQL Admin",
    autocommit: bool = True,
) -> Iterator[pyodbc.Connection]:
    if EXPECTED_DRIVER not in pyodbc.drivers():
        raise is_required(EXPECTED_DRIVER)
    target = database if database is not None else secret.database
    if not SAFE_SQL_IDENTIFIER.fullmatch(target):
        raise refusing_an_unsafe_sql_database_identifier()
    connection_string = (
        ";".join(
            (
                f"DRIVER={_brace(EXPECTED_DRIVER)}",
                f"SERVER={_brace(f'tcp:{secret.server},{secret.port}')}",
                f"DATABASE={_brace(target)}",
                f"UID={_brace(secret.username)}",
                f"PWD={_brace(secret.password)}",
                "Encrypt=yes",
                "TrustServerCertificate=no",
                "Connection Timeout=10",
                "MARS_Connection=no",
                f"APP={_brace(app)}",
            )
        )
        + ";"
    )
    connection = pyodbc.connect(connection_string, autocommit=autocommit, timeout=10)
    try:
        yield connection
    finally:
        connection.close()


def scalar(connection: pyodbc.Connection, sql: str, *params: object) -> object | None:
    cursor = connection.cursor()
    try:
        cursor.execute(sql, *params)
        row = cursor.fetchone()
        return None if row is None else row[0]
    finally:
        cursor.close()


def server_marker(connection: pyodbc.Connection) -> str:
    value = scalar(
        connection,
        "SELECT CONVERT(nvarchar(128), value) FROM sys.extended_properties WHERE class=0 AND name=?",
        DEPLOYMENT_PROPERTY,
    )
    return str(value or "")


def database_marker(connection: pyodbc.Connection) -> str:
    value = scalar(
        connection,
        "SELECT CONVERT(nvarchar(128), value) FROM sys.extended_properties WHERE class=0 AND name=?",
        DATABASE_PROPERTY,
    )
    return str(value or "")


def require_marker(actual: str, expected: str, label: str) -> None:
    if not actual or not expected or not hmac.compare_digest(actual, expected):
        raise refusing_operation_because_the_ownership_marker(label)


def set_extended_property(cursor: pyodbc.Cursor, name: str, value: str) -> None:
    cursor.execute(
        "IF EXISTS (SELECT 1 FROM sys.extended_properties WHERE class=0 AND name=?) "
        "EXEC sys.sp_updateextendedproperty @name=?, @value=? "
        "ELSE EXEC sys.sp_addextendedproperty @name=?, @value=?",
        name,
        name,
        value,
        name,
        value,
    )


def quote_identifier(value: str) -> str:
    if not SAFE_SQL_IDENTIFIER.fullmatch(value):
        raise refusing_an_unsafe_sql_identifier()
    return f"[{value}]"


def active_application_sessions(
    connection: pyodbc.Connection, database_name: str
) -> int:
    return int(
        scalar(
            connection,
            "SELECT COUNT(*) FROM sys.dm_exec_sessions WHERE database_id=DB_ID(?) "
            "AND (program_name=N'OST Visualizer' OR program_name LIKE N'OST Visualizer%')",
            database_name,
        )
        or 0
    )


def require_private_file(path: Path, *, label: str = "credential file") -> None:
    _require_under_private_root(path)
    if path.is_symlink():
        raise required_must_not_be_a_symbolic(label, path.name)
    try:
        metadata = path.stat()
    except OSError as exc:
        raise required_is_missing(label, path.name) from exc
    if (
        not stat.S_ISREG(metadata.st_mode)
        or stat.S_IMODE(metadata.st_mode) != _PRIVATE_FILE_MODE
    ):
        raise permissions_must_be_0600(label, path.name)
    if metadata.st_uid != 0:
        raise must_be_owned_by_root(label, path.name)


def require_private_directory(path: Path, *, label: str) -> None:
    _require_under_private_root(path)
    if path.is_symlink():
        raise required_must_not_be_a_symbolic(label, path.name)
    try:
        metadata = path.stat()
    except OSError as exc:
        raise required_is_missing(label, path.name) from exc
    if (
        not stat.S_ISDIR(metadata.st_mode)
        or stat.S_IMODE(metadata.st_mode) != _PRIVATE_DIRECTORY_MODE
    ):
        raise permissions_must_be_0700(label, path.name)
    if metadata.st_uid != 0:
        raise must_be_owned_by_root(label, path.name)


def redact_text(text: str, secrets: tuple[str, ...]) -> str:
    redacted = text
    for secret in sorted((value for value in secrets if value), key=len, reverse=True):
        redacted = redacted.replace(secret, "<redacted>")
    return _GENERATED_CREDENTIAL.sub("<redacted>", redacted)


def load_environment() -> dict[str, str]:
    _require_private_root()
    path = PRIVATE_STATE_ROOT / ".env"
    require_private_file(path, label="deployment configuration")
    values = _read_env_file(path)
    if set(values) != ENVIRONMENT_KEYS:
        raise private_deployment_configuration_has_an_invalid()
    if values["OSTV_STATE_ROOT"] != str(PRIVATE_STATE_ROOT):
        raise ostv_state_root_must_be_exactly(PRIVATE_STATE_ROOT)
    unresolved = {key for key, value in values.items() if "<" in value or ">" in value}
    if unresolved - {"OSTV_SA_PASSWORD"} or (
        unresolved and values["OSTV_SA_PASSWORD"] != _GENERATED_BY_SETUP_PLACEHOLDER
    ):
        raise private_deployment_configuration_contains_unresolved_placeholders()
    _require_valid_environment_names(values)
    _require_valid_environment_network(values)
    return values


def _require_valid_environment_names(values: dict[str, str]) -> None:
    if not PINNED_SQL_IMAGE.fullmatch(values["OSTV_SQL_IMAGE"]):
        raise ostv_sql_image()
    for key in ("OSTV_SQL_DATABASE", "OSTV_SQL_ADMIN_LOGIN", "OSTV_SQL_CLIENT_LOGIN"):
        if not SAFE_SQL_IDENTIFIER.fullmatch(values[key]):
            raise configured_sql_identifier_is_invalid(key)
    admin_login = values["OSTV_SQL_ADMIN_LOGIN"].casefold()
    if admin_login == "sa":
        raise configured_administrator_login_is_sa()
    client_login = values["OSTV_SQL_CLIENT_LOGIN"]
    if client_login.casefold() in {"sa", admin_login}:
        raise configured_client_login_is_an_administrator(client_login)
    if not SAFE_CONTAINER_NAME.fullmatch(values["OSTV_CONTAINER_NAME"]):
        raise configured_container_name_is_invalid()
    if not SAFE_CONTAINER_NAME.fullmatch(values["OSTV_DOCKER_NETWORK"]):
        raise configured_docker_network_name_is_invalid()
    if values["OSTV_SQL_EDITION"] not in {
        "Express",
        "Developer",
        "Standard",
        "Enterprise",
    }:
        raise configured_sql_server_edition_is_invalid()
    for key in ("OSTV_WG_INTERFACE", "OSTV_PUBLIC_INTERFACE"):
        if not SAFE_INTERFACE_NAME.fullmatch(values[key]):
            raise configured_interface_name_is_invalid(key)
    if not SAFE_DNS_NAME.fullmatch(values["OSTV_SQL_CERTIFICATE_NAME"]):
        raise configured_sql_certificate_name_is_invalid()
    try:
        ipaddress.ip_address(values["OSTV_PUBLIC_ENDPOINT"])
    except ValueError:
        if not SAFE_DNS_NAME.fullmatch(values["OSTV_PUBLIC_ENDPOINT"]):
            raise configured_public_wireguard_endpoint_is_invalid() from None


def _require_valid_environment_network(values: dict[str, str]) -> None:
    for key in (
        "OSTV_SQL_HOST_PORT",
        "OSTV_SQL_VPN_PORT",
        "OSTV_SQL_PUBLIC_PORT",
        "OSTV_WG_LISTEN_PORT",
    ):
        _port(values, key)
    try:
        uuid.UUID(values["OSTV_DEPLOYMENT_ID"])
        wireguard = ipaddress.ip_interface(
            f"{values['OSTV_WG_SERVER_ADDRESS']}/{values['OSTV_WG_PREFIX_LENGTH']}"
        )
        docker_network = ipaddress.ip_network(values["OSTV_DOCKER_SUBNET"], strict=True)
        container_address = ipaddress.ip_address(values["OSTV_SQL_CONTAINER_ADDRESS"])
        public_bind_address = ipaddress.ip_address(
            values["OSTV_SQL_PUBLIC_BIND_ADDRESS"]
        )
        allowed_sources = tuple(
            ipaddress.ip_network(source, strict=True)
            for source in values["OSTV_SQL_ALLOWED_SOURCE_CIDR"].split(",")
        )
    except ValueError as exc:
        raise private_deployment_contains_an_invalid_uuid() from exc
    if (
        public_bind_address.version != _IPV4_VERSION
        or not public_bind_address.is_global
        or not allowed_sources
        or len(set(allowed_sources)) != len(allowed_sources)
        or any(
            source.version != _IPV4_VERSION
            or source.prefixlen != _IPV4_HOST_PREFIX_LENGTH
            or not source.is_global
            for source in allowed_sources
        )
    ):
        raise public_sql_access_requires_one_global()
    if wireguard.version != docker_network.version:
        raise wireguard_and_docker_subnets_must_use()
    if wireguard.ip in {
        wireguard.network.network_address,
        wireguard.network.broadcast_address,
    }:
        raise wireguard_server_address_is_not_usable()
    if container_address not in docker_network or container_address in {
        docker_network.network_address,
        docker_network.broadcast_address,
    }:
        raise sql_container_address_is_not_usable()
    if wireguard.network.overlaps(docker_network):
        raise wireguard_and_docker_subnets()


def _read_env_file(path: Path) -> dict[str, str]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError) as exc:
        raise private_deployment_configuration_is_unreadable() from exc
    result: dict[str, str] = {}
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise private_deployment_configuration_is_malformed()
        key, value = line.split("=", 1)
        if (
            not key
            or key in result
            or not value
            or any(character.isspace() for character in key)
        ):
            raise private_deployment_configuration_is_malformed()
        result[key] = value
    return result


def _require_private_root() -> None:
    root = PRIVATE_STATE_ROOT
    if root.is_symlink():
        raise private_state_root(root)
    try:
        metadata = root.stat()
    except OSError as exc:
        raise required_private_state_root_is_missing(root) from exc
    if (
        not stat.S_ISDIR(metadata.st_mode)
        or stat.S_IMODE(metadata.st_mode) != _PRIVATE_DIRECTORY_MODE
    ):
        raise private_state_root_2(root)
    if metadata.st_uid != 0:
        raise private_state_root_must_be_owned(root)


def _require_under_private_root(path: Path) -> None:
    try:
        root = PRIVATE_STATE_ROOT.resolve(strict=True)
        parent = path.parent.resolve(strict=True)
    except OSError as exc:
        raise private_deployment_path_has_a_missing() from exc
    if root not in parent.parents and parent != root:
        raise private_deployment_files_must_be_under(PRIVATE_STATE_ROOT)


def _port(values: dict[str, str], key: str) -> int:
    try:
        value = int(values[key])
    except (KeyError, ValueError) as exc:
        raise configured_port_is_invalid(key) from exc
    if not 1 <= value <= _MAX_TCP_PORT:
        raise configured_port_is_invalid(key)
    return value


def _brace(value: str) -> str:
    if "\x00" in value:
        raise sql_connection_value_contains_a_null()
    return "{" + value.replace("}", "}}") + "}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Read validated public deployment configuration."
    )
    parser.add_argument("command", choices=("get", "validate"))
    parser.add_argument("key", nargs="?")
    args = parser.parse_args(argv)
    try:
        if args.command == "get":
            if args.key is None:
                parser.error("A configuration key is required.")
            echo(config_value(args.key), end="")
        elif args.key is not None:
            parser.error("The validate command does not accept a key.")
        else:
            load_config()
    except RuntimeError as exc:
        print(f"Configuration error: {exc}", file=os.sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
