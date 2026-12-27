from __future__ import annotations

import contextlib
import os
import re
import sqlite3
import time
from typing import TYPE_CHECKING
from unittest.mock import patch

from sql_server.python.ostv_sql_admin import common
from tests.paths import REPO_ROOT

if TYPE_CHECKING:
    from pathlib import Path

_LAST_REPLACE_ATTEMPT = 39
_QUOTENAME_LIMIT = 128

HOSTILE_PASSWORDS = (
    "plain",
    "o'neil",
    "a]b",
    "b}{",
    "x;--",
    "p%s",
    "l1\nl2",
    "'",
)


SQL_SERVER_ROOT = REPO_ROOT / "sql_server"


def _quotename(value, quote="["):
    """SQL Server's QUOTENAME: NULL above 128 characters."""
    if value is None or len(value) > _QUOTENAME_LIMIT:
        return None
    closing = {"[": "]", "'": "'"}[quote]
    return quote + value.replace(closing, closing * 2) + closing


def built_statements(sql: str, parameters: tuple) -> list[str]:
    """The dynamic statements a batch assembles, evaluated from its own expressions."""
    remaining = list(parameters)
    secret = None
    header = re.match(r"DECLARE @secret nvarchar\(128\)=\?;", sql)
    if header:
        secret = remaining.pop(0)
        sql = sql[header.end() :]
    statements = []
    position = 0
    with contextlib.closing(sqlite3.connect(":memory:")) as database:
        database.create_function("QUOTENAME", -1, _quotename)
        database.create_function("NCHAR", 1, chr)
        for match in re.finditer(
            r"@(?:sql|statement|remap)(?: nvarchar\(max\))?=((?:N?'(?:[^']|'')*'|[^';])*);",
            sql,
        ):
            remaining = remaining[sql[position : match.start()].count("?") :]
            position = match.end()
            expression = match[1].replace("N'", "'").replace("+", "||")
            count = expression.count("?")
            bound = {"secret": secret}
            for index in range(count):
                expression = expression.replace("?", f":p{index}", 1)
                bound[f"p{index}"] = remaining[index]
            remaining = remaining[count:]
            expression = expression.replace("@secret", ":secret")
            [statement] = database.execute(f"SELECT {expression}", bound).fetchone()
            statements.append(statement)
    return statements


def _environment_text(state_root: Path) -> str:
    values = {
        "OSTV_STATE_ROOT": str(state_root),
        "OSTV_SQL_IMAGE": (
            "mcr.microsoft.com/mssql/server:2025-CU7-ubuntu-24.04@sha256:" + "a" * 64
        ),
        "OSTV_CONTAINER_NAME": "ostv-sql-test",
        "OSTV_DEPLOYMENT_ID": "00000000-0000-4000-8000-000000000001",
        "OSTV_SQL_EDITION": "Express",
        "OSTV_SA_PASSWORD": "<GENERATED_BY_SETUP>",
        "OSTV_SQL_DATABASE": "OSTVisualizer",
        "OSTV_SQL_ADMIN_LOGIN": "OSTV_PROVISIONER",
        "OSTV_SQL_CLIENT_LOGIN": "OSTV_CLIENT",
        "OSTV_SQL_HOST_PORT": "11433",
        "OSTV_SQL_VPN_PORT": "11433",
        "OSTV_SQL_PUBLIC_BIND_ADDRESS": "8.8.8.8",
        "OSTV_SQL_PUBLIC_PORT": "11433",
        "OSTV_SQL_ALLOWED_SOURCE_CIDR": "9.9.9.9/32",
        "OSTV_SQL_CERTIFICATE_NAME": "sql.example.internal",
        "OSTV_WG_INTERFACE": "wg-ostv",
        "OSTV_WG_SERVER_ADDRESS": "10.250.240.1",
        "OSTV_WG_PREFIX_LENGTH": "24",
        "OSTV_WG_LISTEN_PORT": "51820",
        "OSTV_PUBLIC_INTERFACE": "eth0",
        "OSTV_PUBLIC_ENDPOINT": "vpn.example.invalid",
        "OSTV_DOCKER_NETWORK": "ostv_sql_private",
        "OSTV_DOCKER_SUBNET": "172.29.240.0/24",
        "OSTV_SQL_CONTAINER_ADDRESS": "172.29.240.10",
    }
    return "".join(f"{key}={value}\n" for key, value in values.items())


ADMINISTRATOR_LOGIN_IS_SA = (
    "The administrator login OSTV_SQL_ADMIN_LOGIN must not be sa, because setup "
    "disables sa when it finishes. Set it to a separate login name."
)


@contextlib.contextmanager
def private_state_with_login_sa(folder: Path):
    """A valid private state whose administrator login is sa; yields a file listing.
    Only the POSIX owner and mode checks are replaced.
    """
    state_root = folder / "state"
    credentials = state_root / "secrets" / "container"
    credentials.mkdir(parents=True)
    text = _environment_text(state_root).replace("OSTV_PROVISIONER", "sa")
    (state_root / ".env").write_text(text, encoding="utf-8")
    (credentials / "client.json").write_text("{}", encoding="utf-8")

    def files():
        return {
            str(path.relative_to(folder)): path.read_bytes() if path.is_file() else None
            for path in folder.rglob("*")
        }

    with (
        patch.object(common, "PRIVATE_STATE_ROOT", state_root),
        patch.object(common, "_require_private_root"),
        patch.object(common, "require_private_file"),
    ):
        yield files


def windows_safe_replace() -> patch:
    """Patcher making os.replace retry the transient Windows sharing violation.
    A freshly written file can be locked for a few milliseconds by the search
    indexer or antivirus, which makes the tooling's atomic temp-file rename
    fail with WinError 32. The retry only applies on Windows; POSIX behaviour
    (and every other error) is unchanged.
    """
    real_replace = os.replace

    def replace(source, target, *args, **kwargs):
        for attempt in range(40):
            try:
                return real_replace(source, target, *args, **kwargs)
            except PermissionError:
                if os.name != "nt" or attempt == _LAST_REPLACE_ATTEMPT:
                    raise
                time.sleep(0.05)
        return None

    return patch.object(os, "replace", replace)
