from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import re
import sqlite3
import tempfile
import traceback
import unittest
import uuid
from datetime import date, datetime, time
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar
from unittest.mock import patch

from sql_server.python.ostv_sql_admin import admin, common
from tests.sql_server.python.ostv_sql_admin.environment_support import (
    ADMINISTRATOR_LOGIN_IS_SA,
    HOSTILE_PASSWORDS,
    built_statements,
    private_state_with_login_sa,
    windows_safe_replace,
)

_NEW_CREDENTIAL = "new"
_FIXTURE_FOREIGN_CREDENTIAL = "foreign-password"

ADMIN_CREDENTIAL = "unique-admin-secret"
_GENERATE_PASSWORD = admin._password


def _connection_failed(admin_credential) -> RuntimeError:
    return RuntimeError(f"connection failed with {admin_credential}")


def _login_exists() -> Exception:
    return admin.pyodbc.ProgrammingError("42000", "The login already exists.")


def _login_refused() -> Exception:
    return admin.pyodbc.InterfaceError("28000", "Login failed for user. (18456)")


def _no_such_database() -> Exception:
    return admin.pyodbc.ProgrammingError("42000", "Cannot open database. (4060)")


def _file_in_use() -> PermissionError:
    return PermissionError("file in use")


def _config(root: Path) -> common.DeploymentConfig:
    return common.DeploymentConfig(
        server="sql.example.internal",
        port=11433,
        database="OSTVisualizer",
        admin_login="OSTV_PROVISIONER",
        client_login="OSTV_CLIENT",
        edition="Express",
        secrets_directory=root / "secrets" / "container",
        ownership_marker_file=root / "ownership" / "container-marker",
        backup_host_directory=root / "backups",
        backup_sql_directory=Path("/var/opt/mssql/backup"),
        data_sql_directory=Path("/var/opt/mssql/data"),
        container_name="ostv-sql-test",
    )


def _secret(**overrides) -> common.ConnectionSecret:
    values = {
        "server": "sql.example.internal",
        "port": 11433,
        "database": "OSTVisualizer",
        "username": "OSTV_PROVISIONER",
        "password": ADMIN_CREDENTIAL,
        "encrypt": True,
        "trust_server_certificate": False,
        "ownership_marker": "marker",
    }
    values.update(overrides)
    return common.ConnectionSecret(**values)


# These cleanup-boundary tests do not touch file permissions or any server, so
# unlike the permission-bit tests in test_common/test_host_state they run on
# every platform.
class SqlAdminCleanupBoundaryTests(unittest.TestCase):
    def test_cleanup_boundary_reports_operation_and_rollback_failures(self):
        operation = RuntimeError("operation")
        cleanup = RuntimeError("cleanup")
        with self.assertRaises(ExceptionGroup) as raised:
            admin._raise_after_cleanup("Provision", operation, (cleanup,))
        self.assertEqual(raised.exception.exceptions, (operation, cleanup))
        self.assertEqual(
            raised.exception.message,
            "Provision and deterministic cleanup both failed.",
        )
        with self.assertRaisesRegex(RuntimeError, "operation") as only_operation:
            admin._raise_after_cleanup("Provision", operation, ())
        self.assertIs(only_operation.exception, operation)

    def test_cleanup_failures_alone_are_reported_without_an_operation_error(self):
        first, second = RuntimeError("first"), RuntimeError("second")
        with self.assertRaises(ExceptionGroup) as raised:
            admin._raise_after_cleanup("Restore", None, (first, second))
        self.assertEqual(raised.exception.message, "Restore cleanup failed.")
        self.assertEqual(raised.exception.exceptions, (first, second))

    def test_successful_operation_and_cleanup_raises_nothing(self):
        self.assertIsNone(admin._raise_after_cleanup("Restore", None, ()))


class SqlAdminHelperTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.config = _config(self.root)

    def test_generated_passwords_are_long_unique_and_cover_character_groups(self):
        passwords = {admin._password() for _ in range(20)}
        self.assertEqual(len(passwords), 20)
        for password in passwords:
            self.assertTrue(password.startswith("Ov!"))
            self.assertLessEqual(len(password), 128)
            self.assertGreaterEqual(len(password), 90)
            self.assertEqual(len(password), 3 + 96)
            self.assertTrue(any(c.islower() for c in password))
            self.assertTrue(any(c.isupper() for c in password))
            self.assertIn("!", password)
            self.assertNotIn("'", password)
            self.assertNotIn("\x00", password)

    def test_secret_files_live_under_the_configured_secrets_directory(self):
        self.assertEqual(
            admin._secret_path(self.config, "admin"),
            self.root / "secrets" / "container" / "admin.json",
        )

    def test_fingerprint_values_are_type_tagged_so_equal_text_cannot_collide(self):
        fingerprint = admin._fingerprint_value
        self.assertEqual(fingerprint(None), b"N")
        self.assertEqual(fingerprint(b"\x01\x02"), b"B\x01\x02")
        self.assertEqual(fingerprint(1.5), b"F\x3f\xf8\x00\x00\x00\x00\x00\x00")
        self.assertEqual(fingerprint(True), b"T1")
        self.assertEqual(fingerprint(False), b"T0")
        self.assertEqual(fingerprint(7), b"S7")
        self.assertEqual(fingerprint("text"), b"Stext")
        self.assertEqual(fingerprint("é"), b"S\xc3\xa9")
        self.assertEqual(fingerprint(date(2026, 1, 2)), b"D2026-01-02")
        self.assertEqual(
            fingerprint(datetime(2026, 1, 2, 3, 4, 5)), b"D2026-01-02T03:04:05"
        )
        self.assertEqual(fingerprint(time(3, 4, 5)), b"D03:04:05")
        # Integers deliberately share the text tag with strings: both sides of
        # a comparison read the same column type, so only cross-kind values
        # (None, bytes, floats, booleans, temporal values) need distinct tags.
        values = [None, b"1", 1.0, True, "1", date(1, 1, 1)]
        self.assertEqual(len({fingerprint(v) for v in values}), len(values))
        self.assertEqual(fingerprint(1), fingerprint("1"))

    def test_location_always_requires_encryption_and_a_verified_certificate(self):
        location = admin._location(_secret(trust_server_certificate=True), "Other")
        self.assertEqual(location.server, "tcp:sql.example.internal,11433")
        self.assertEqual(location.database, "Other")
        self.assertEqual(location.username, "OSTV_PROVISIONER")
        self.assertEqual(location.authentication_mode.value, "sql_server")
        self.assertTrue(location.encrypt)
        self.assertFalse(location.trust_server_certificate)
        self.assertEqual(location.connection_timeout_seconds, 10)
        self.assertEqual(location.command_timeout_seconds, 600)
        self.assertNotIn(ADMIN_CREDENTIAL, repr(location))
        self.assertNotIn(ADMIN_CREDENTIAL, json.dumps(location.to_dict()))

    def test_drain_results_advances_until_no_result_sets_remain(self):
        class Cursor:
            def __init__(self):
                self.remaining = 3
                self.calls = 0

            def nextset(self):
                self.calls += 1
                self.remaining -= 1
                return self.remaining >= 0

        cursor = Cursor()
        admin.drain_results(cursor)
        self.assertEqual(cursor.calls, 4)

    def test_permission_inventory_accepts_only_the_canonical_application_login(self):
        canonical = {
            "server_roles": [],
            "database_roles": ["db_datareader", "db_datawriter"],
            "elevated": (0, 0, 0, 0),
        }
        self.assertIsNone(admin._validate_permission_inventory(canonical))
        reordered = {**canonical, "database_roles": ["db_datawriter", "db_datareader"]}
        self.assertIsNone(admin._validate_permission_inventory(reordered))
        rejected = {
            "sysadmin": ({"server_roles": ["sysadmin"]}, "forbidden server role"),
            "dbcreator": ({"server_roles": ["dbcreator"]}, "forbidden server role"),
            "securityadmin": (
                {"server_roles": ["securityadmin"]},
                "forbidden server role",
            ),
            "serveradmin": ({"server_roles": ["serveradmin"]}, "forbidden server role"),
            "db_owner": (
                {"database_roles": ["db_datareader", "db_datawriter", "db_owner"]},
                "forbidden database role",
            ),
            "db_ddladmin": (
                {"database_roles": ["db_datareader", "db_datawriter", "db_ddladmin"]},
                "forbidden database role",
            ),
            "db_securityadmin": (
                {
                    "database_roles": [
                        "db_datareader",
                        "db_datawriter",
                        "db_securityadmin",
                    ]
                },
                "forbidden database role",
            ),
            "missing writer": ({"database_roles": ["db_datareader"]}, "not canonical"),
            "extra role": (
                {
                    "database_roles": [
                        "db_datareader",
                        "db_datawriter",
                        "db_backupoperator",
                    ]
                },
                "not canonical",
            ),
            "alter database": ({"elevated": (1, 0, 0, 0)}, "forbidden elevated"),
            "control database": ({"elevated": (0, 1, 0, 0)}, "forbidden elevated"),
            "create any database": ({"elevated": (0, 0, 1, 0)}, "forbidden elevated"),
            "alter any login": ({"elevated": [0, 0, 0, 1]}, "forbidden elevated"),
        }
        for label, (changes, message) in rejected.items():
            with (
                self.subTest(label),
                self.assertRaisesRegex(RuntimeError, message),
            ):
                admin._validate_permission_inventory({**canonical, **changes})

    def test_restore_sources_must_be_bak_files_inside_the_owned_backup_directory(self):
        backups = self.root / "backups"
        (backups / "nightly").mkdir(parents=True)
        good = backups / "nightly" / "Ostv.bak"
        good.write_bytes(b"x")
        upper = backups / "UPPER.BAK"
        upper.write_bytes(b"x")
        resolved, sql_path = admin._resolve_backup_path(self.config, good)
        self.assertEqual(resolved, good.resolve())
        self.assertEqual(
            sql_path, Path("/var/opt/mssql/backup") / "nightly" / "Ostv.bak"
        )
        self.assertEqual(
            admin._resolve_backup_path(self.config, upper)[1],
            Path("/var/opt/mssql/backup") / "UPPER.BAK",
        )
        outside = self.root / "outside.bak"
        outside.write_bytes(b"x")
        wrong_suffix = backups / "notes.txt"
        wrong_suffix.write_bytes(b"x")
        (backups / "folder.bak").mkdir()
        refused = {
            "outside": outside,
            "traversal": backups / ".." / "outside.bak",
            "wrong suffix": wrong_suffix,
            "directory": backups / "folder.bak",
            "missing": backups / "absent.bak",
            "backup root itself": backups,
        }
        for label, path in refused.items():
            with (
                self.subTest(label),
                self.assertRaisesRegex(
                    RuntimeError, "outside the owned backup directory"
                ),
            ):
                admin._resolve_backup_path(self.config, path)

    def test_error_text_hides_every_readable_stored_password(self):
        secrets_directory = self.root / "secrets" / "container"
        secrets_directory.mkdir(parents=True)
        passwords = {
            "bootstrap": "boot-pw-1",
            "admin": "admin-pw-2",
            "client": "client-pw-3",
        }
        # The admin file is absent and the client file is unreadable: neither
        # password may be consulted, so neither is redacted.
        for role in ("bootstrap", "client"):
            (secrets_directory / f"{role}.json").write_text("{}", encoding="utf-8")

        def fake_read(path):
            if path.name == "client.json":
                msg = "unreadable"
                raise RuntimeError(msg)
            return _secret(password=passwords[path.stem])

        with (
            patch.object(admin, "PRIVATE_STATE_ROOT", self.root),
            patch.object(admin, "read_secret", side_effect=fake_read) as read,
        ):
            message = admin._redacted_error(
                ValueError("login failed for boot-pw-1 and client-pw-3 (admin-pw-2)")
            )
        self.assertEqual(
            message,
            "ValueError: login failed for <redacted> and client-pw-3 (admin-pw-2)",
        )
        self.assertEqual(
            [c.args[0].name for c in read.call_args_list],
            ["bootstrap.json", "client.json"],
        )

    def test_error_text_hides_all_three_passwords_when_every_secret_is_readable(self):
        secrets_directory = self.root / "secrets" / "container"
        secrets_directory.mkdir(parents=True)
        passwords = {
            "bootstrap": "boot-pw-1",
            "admin": "admin-pw-2",
            "client": "client-pw-3",
        }
        for role in passwords:
            (secrets_directory / f"{role}.json").write_text("{}", encoding="utf-8")
        with (
            patch.object(admin, "PRIVATE_STATE_ROOT", self.root),
            patch.object(
                admin,
                "read_secret",
                side_effect=lambda path: _secret(password=passwords[path.stem]),
            ),
        ):
            message = admin._redacted_error(
                ValueError("boot-pw-1 admin-pw-2 client-pw-3")
            )
        self.assertEqual(message, "ValueError: <redacted> <redacted> <redacted>")

    def test_error_text_hides_the_passwords_stored_after_an_unreadable_file(self):
        secrets_directory = self.root / "secrets" / "container"
        secrets_directory.mkdir(parents=True)
        for role in ("bootstrap", "admin", "client"):
            (secrets_directory / f"{role}.json").write_text("{}", encoding="utf-8")

        def fake_read(path):
            if path.name == "bootstrap.json":
                raise admin.bootstrap_credential_is_invalid()
            return _secret(password=f"{path.stem}-pw")

        with (
            patch.object(admin, "PRIVATE_STATE_ROOT", self.root),
            patch.object(admin, "read_secret", fake_read),
        ):
            message = admin._redacted_error(ValueError("admin-pw client-pw"))
        self.assertEqual(message, "ValueError: <redacted> <redacted>")

    def test_error_text_survives_missing_secret_files(self):
        with patch.object(admin, "PRIVATE_STATE_ROOT", self.root):
            self.assertEqual(
                admin._redacted_error(KeyError("plain")), "KeyError: 'plain'"
            )


class SqlAdminSecretCreationTests(unittest.TestCase):
    """create_secrets/create_recovery_bootstrap with private-file checks bypassed."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "state"
        self.root.mkdir()
        self.config = _config(self.root)
        self.admin_private_file = patch.object(admin, "require_private_file")
        for target in (
            windows_safe_replace(),
            patch.object(common, "PRIVATE_STATE_ROOT", self.root),
            patch.object(admin, "PRIVATE_STATE_ROOT", self.root),
            patch.object(common, "require_private_file"),
            self.admin_private_file,
        ):
            started = target.start()
            if target is self.admin_private_file:
                self.admin_private_file = started
            self.addCleanup(target.stop)

    def read(self, role):
        return common.read_secret(self.config.secrets_directory / f"{role}.json")

    def test_first_run_creates_bootstrap_admin_and_client_with_one_marker(self):
        result = admin.create_secrets(self.config)
        self.assertEqual(
            result,
            {
                "status": "ready",
                "created_credentials": ["bootstrap", "admin", "client"],
                "secrets_printed": False,
            },
        )
        marker = self.config.ownership_marker_file.read_text(encoding="utf-8").strip()
        self.assertEqual(str(uuid.UUID(marker)), marker)
        secrets = {role: self.read(role) for role in ("bootstrap", "admin", "client")}
        self.assertEqual(
            {role: (s.username, s.database) for role, s in secrets.items()},
            {
                "bootstrap": ("sa", "master"),
                "admin": ("OSTV_PROVISIONER", "OSTVisualizer"),
                "client": ("OSTV_CLIENT", "OSTVisualizer"),
            },
        )
        for secret in secrets.values():
            self.assertEqual(secret.ownership_marker, marker)
            self.assertEqual(
                (secret.server, secret.port), ("sql.example.internal", 11433)
            )
            self.assertTrue(secret.encrypt)
            self.assertFalse(secret.trust_server_certificate)
            self.assertNotIn(secret.password, json.dumps(result))
        self.assertEqual(len({s.password for s in secrets.values()}), 3)

    def test_the_marker_file_is_checked_only_when_it_already_exists(self):
        admin.create_secrets(self.config)
        self.admin_private_file.assert_not_called()
        admin.create_secrets(self.config)
        self.admin_private_file.assert_called_once_with(
            self.config.ownership_marker_file, label="ownership marker"
        )

    def test_secret_and_marker_directories_are_created_and_restricted_to_the_owner(
        self,
    ):
        # A first run creates everything (its writes repeat the same mkdir/chmod calls),
        # the second run writes nothing, so only create_secrets' own calls remain.
        admin.create_secrets(self.config)
        chmods, makes = [], []
        real_chmod, real_mkdir = os.chmod, Path.mkdir

        def spy_chmod(path, mode, **kwargs):
            chmods.append((Path(path), mode))
            return real_chmod(path, mode, **kwargs)

        def spy_mkdir(self, mode=0o777, parents=False, exist_ok=False):
            makes.append((self, mode, parents, exist_ok))
            return real_mkdir(self, mode=mode, parents=parents, exist_ok=exist_ok)

        with (
            patch.object(os, "chmod", spy_chmod),
            patch.object(Path, "mkdir", spy_mkdir),
        ):
            admin.create_secrets(self.config)
        secrets_directory = self.config.secrets_directory
        marker_directory = self.config.ownership_marker_file.parent
        self.assertEqual(
            makes,
            [
                (secrets_directory, 0o700, True, True),
                (marker_directory, 0o700, True, True),
            ],
        )
        self.assertEqual(
            chmods, [(secrets_directory, 0o700), (marker_directory, 0o700)]
        )

    def test_rerun_keeps_existing_credentials_and_creates_nothing(self):
        admin.create_secrets(self.config)
        before = {role: self.read(role) for role in ("bootstrap", "admin", "client")}
        again = admin.create_secrets(self.config)
        self.assertEqual(again["created_credentials"], [])
        self.assertEqual({role: self.read(role) for role in before}, before)

    def test_bootstrap_is_not_recreated_once_the_admin_exists(self):
        admin.create_secrets(self.config)
        (self.config.secrets_directory / "bootstrap.json").unlink()
        again = admin.create_secrets(self.config)
        self.assertEqual(again["created_credentials"], [])
        self.assertFalse((self.config.secrets_directory / "bootstrap.json").exists())
        (self.config.secrets_directory / "client.json").unlink()
        self.assertEqual(
            admin.create_secrets(self.config)["created_credentials"], ["client"]
        )

    def test_foreign_marker_in_an_existing_secret_is_refused(self):
        admin.create_secrets(self.config)
        foreign = _secret(
            username="OSTV_CLIENT",
            ownership_marker=str(uuid.uuid4()),
            password=_FIXTURE_FOREIGN_CREDENTIAL,
        )
        common.write_secret(self.config.secrets_directory / "client.json", foreign)
        with self.assertRaisesRegex(
            RuntimeError, "different ownership marker"
        ) as raised:
            admin.create_secrets(self.config)
        self.assertNotIn("foreign-password", str(raised.exception))
        self.assertEqual(self.read("client"), foreign)

    def test_invalid_stored_marker_aborts_before_writing_credentials(self):
        self.config.ownership_marker_file.parent.mkdir(parents=True)
        self.config.ownership_marker_file.write_text("not-a-uuid\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            admin.create_secrets(self.config)
        self.assertEqual(list(self.config.secrets_directory.glob("*.json")), [])

    def test_recovery_bootstrap_reuses_the_admin_marker(self):
        result = admin.create_recovery_bootstrap(self.config)
        self.assertEqual(
            result, {"status": "recovery-bootstrap-ready", "secrets_printed": False}
        )
        admin_secret = self.read("admin")
        bootstrap = self.read("bootstrap")
        self.assertEqual(bootstrap.ownership_marker, admin_secret.ownership_marker)
        self.assertEqual((bootstrap.username, bootstrap.database), ("sa", "master"))
        self.assertEqual(
            (bootstrap.server, bootstrap.port, bootstrap.encrypt),
            ("sql.example.internal", 11433, True),
        )
        self.assertIs(bootstrap.trust_server_certificate, False)
        self.assertTrue(bootstrap.password.startswith("Ov!"))
        (self.config.secrets_directory / "bootstrap.json").unlink()
        admin.create_recovery_bootstrap(self.config)
        recreated = self.read("bootstrap")
        self.assertEqual(recreated.ownership_marker, admin_secret.ownership_marker)
        self.assertEqual(
            (recreated.server, recreated.port, recreated.database, recreated.username),
            ("sql.example.internal", 11433, "master", "sa"),
        )
        self.assertIs(recreated.encrypt, True)
        self.assertIs(recreated.trust_server_certificate, False)
        self.assertNotEqual(recreated.password, bootstrap.password)

    def test_recovery_bootstrap_refuses_an_admin_credential_for_another_deployment(
        self,
    ):
        admin.create_secrets(self.config)
        admin_secret = self.read("admin")
        bootstrap_path = self.config.secrets_directory / "bootstrap.json"
        bootstrap_path.unlink()
        common.write_secret(
            self.config.secrets_directory / "admin.json",
            _secret(
                server="other.example.internal",
                ownership_marker=admin_secret.ownership_marker,
            ),
        )
        with self.assertRaisesRegex(RuntimeError, "admin credential does not match"):
            admin.create_recovery_bootstrap(self.config)
        self.assertFalse(bootstrap_path.exists())

    def test_recovery_bootstrap_refuses_a_bootstrap_with_the_wrong_identity(self):
        admin.create_secrets(self.config)
        admin_secret = self.read("admin")
        for label, bad in {
            "user": _secret(
                username="admin",
                database="master",
                ownership_marker=admin_secret.ownership_marker,
            ),
            "database": _secret(
                username="sa",
                database="Other",
                ownership_marker=admin_secret.ownership_marker,
            ),
            "marker": _secret(
                username="sa", database="master", ownership_marker="foreign"
            ),
        }.items():
            with self.subTest(label):
                common.write_secret(
                    self.config.secrets_directory / "bootstrap.json", bad
                )
                with self.assertRaisesRegex(
                    RuntimeError, "recovery bootstrap credential is invalid"
                ):
                    admin.create_recovery_bootstrap(self.config)

    def test_bootstrap_admin_refuses_unsafe_credentials_before_connecting(self):
        admin.create_secrets(self.config)
        admin_secret = self.read("admin")
        path = self.config.secrets_directory / "bootstrap.json"
        cases = {
            "wrong user": (
                _secret(
                    username="admin",
                    database="master",
                    ownership_marker=admin_secret.ownership_marker,
                ),
                "bootstrap credential is invalid",
            ),
            "wrong database": (
                _secret(
                    username="sa",
                    database="Other",
                    ownership_marker=admin_secret.ownership_marker,
                ),
                "bootstrap credential is invalid",
            ),
            "foreign marker": (
                _secret(username="sa", database="master", ownership_marker="foreign"),
                "ownership marker does not match",
            ),
        }
        with patch.object(admin, "connect") as connect:
            for label, (bad, message) in cases.items():
                with self.subTest(label):
                    common.write_secret(path, bad)
                    with self.assertRaisesRegex(RuntimeError, message):
                        admin.bootstrap_admin(self.config)
            connect.assert_not_called()
            self.assertTrue(path.exists())
            common.write_secret(
                self.config.secrets_directory / "admin.json",
                _secret(
                    server="other.example.internal",
                    ownership_marker=admin_secret.ownership_marker,
                ),
            )
            common.write_secret(
                path,
                _secret(
                    username="sa",
                    database="master",
                    ownership_marker=admin_secret.ownership_marker,
                ),
            )
            with self.assertRaisesRegex(
                RuntimeError, "admin credential does not match"
            ):
                admin.bootstrap_admin(self.config)
            connect.assert_not_called()

    def bootstrap(
        self, *, server_marker="", kind=None, sysadmin=1, verify_marker="", late=None
    ):
        """Run bootstrap_admin against scripted connections; return what it did."""
        admin.create_secrets(self.config)
        admin_secret = self.read("admin")
        bootstrap_path = self.config.secrets_directory / "bootstrap.json"
        connections = []

        def answer(label):
            def reply(sql, parameters):
                if "IS_SRVROLEMEMBER" in sql:
                    return [(sysadmin,)]
                if "class=0 AND name=?" in sql:
                    if parameters == (common.DEPLOYMENT_PROPERTY,):
                        if label == "admin":
                            return [(verify_marker or admin_secret.ownership_marker,)]
                        return [(server_marker,)] if server_marker else []
                    if parameters == (common.DEPLOYMENT_KIND_PROPERTY,):
                        return [(kind or "container:ostv-sql-test",)]
                return []

            return reply

        @contextlib.contextmanager
        def fake_connect(
            secret, *, database=None, app="OSTV SQL Admin", autocommit=True
        ):
            label = "bootstrap" if secret.username == "sa" else "admin"
            connection = _ScriptedConnection(answer(label))
            connection.late = late
            connections.append((secret, database, app, connection))
            yield connection

        with patch.object(admin, "connect", side_effect=fake_connect):
            try:
                result = admin.bootstrap_admin(self.config)
                error = None
            except RuntimeError as exc:
                result, error = None, exc
        return result, error, connections, admin_secret, bootstrap_path

    def statements(self, connection):
        return [sql for sql, _parameters in connection.executed]

    def test_bootstrap_creates_the_administrator_verifies_it_and_only_then_disables_sa(
        self,
    ):
        result, error, connections, admin_secret, bootstrap_path = self.bootstrap()
        self.assertIsNone(error)
        self.assertEqual(
            result,
            {
                "status": "administrator-configured",
                "sa_disabled": True,
                "administrator_verified": True,
            },
        )
        self.assertEqual(
            [(c[0].username, c[1], c[2]) for c in connections],
            [
                ("sa", "master", "OSTV SQL Bootstrap"),
                ("OSTV_PROVISIONER", "master", "OSTV SQL Admin Verification"),
            ],
        )
        self.assertEqual(connections[1][0].password, admin_secret.password)
        first, second = connections[0][3], connections[1][3]
        login_sql, login_parameters = next(
            (sql, parameters)
            for sql, parameters in first.executed
            if "CREATE LOGIN" in sql
        )
        self.assertEqual(
            login_parameters, (admin_secret.password,) + ("OSTV_PROVISIONER",) * 5
        )
        self.assertNotIn(admin_secret.password, login_sql)
        self.assertIn("ALTER SERVER ROLE [sysadmin] ADD MEMBER", login_sql)
        self.assertIn("CHECK_POLICY=ON", login_sql)
        properties = [
            parameters
            for sql, parameters in first.executed
            if "sp_updateextendedproperty" in sql
        ]
        self.assertEqual(
            [(p[0], p[2]) for p in properties],
            [
                (common.DEPLOYMENT_PROPERTY, admin_secret.ownership_marker),
                (common.DEPLOYMENT_KIND_PROPERTY, "container:ostv-sql-test"),
                (common.BACKUP_PROPERTY, str(self.config.backup_sql_directory)),
            ],
        )
        self.assertNotIn("ALTER LOGIN [sa] DISABLE", " ".join(self.statements(first)))
        self.assertEqual(
            [s for s in self.statements(second) if "DISABLE" in s],
            ["ALTER LOGIN [sa] DISABLE"],
        )
        self.assertLess(
            next(
                i
                for i, s in enumerate(self.statements(second))
                if "IS_SRVROLEMEMBER" in s
            ),
            next(i for i, s in enumerate(self.statements(second)) if "DISABLE" in s),
        )
        self.assertFalse(bootstrap_path.exists())
        self.assertTrue(
            all(c[3].closed_cursors == c[3].opened_cursors for c in connections)
        )

    def test_a_late_error_of_the_login_batch_stops_the_bootstrap(self):
        _result, error, connections, _secret, bootstrap_path = self.bootstrap(
            late=RuntimeError("cannot add the member")
        )
        self.assertEqual(str(error), "cannot add the member")
        self.assertEqual(len(connections), 1)
        self.assertTrue(bootstrap_path.exists())

    def test_the_administrator_statements_quote_name_and_password(self):
        for password in HOSTILE_PASSWORDS:
            with (
                self.subTest(password=password),
                patch.object(admin, "_password", return_value=password),
            ):
                for stored in self.config.secrets_directory.glob("*.json"):
                    stored.unlink()
                _result, _error, connections, _secret, _path = self.bootstrap()
                [batch] = [
                    batch
                    for batch in connections[0][3].executed
                    if "CREATE LOGIN" in batch[0]
                ]
                quoted = password.replace("'", "''")
                self.assertEqual(
                    built_statements(*batch),
                    [
                        (
                            f"CREATE LOGIN [OSTV_PROVISIONER] WITH PASSWORD='{quoted}', "
                            "CHECK_POLICY=ON, CHECK_EXPIRATION=OFF, "
                            "DEFAULT_DATABASE=[master]"
                        ),
                        f"ALTER LOGIN [OSTV_PROVISIONER] WITH PASSWORD='{quoted}'",
                        "ALTER SERVER ROLE [sysadmin] ADD MEMBER [OSTV_PROVISIONER]",
                        "ALTER LOGIN [OSTV_PROVISIONER] ENABLE",
                    ],
                )

    def test_a_foreign_server_marker_stops_the_bootstrap_before_any_login_change(self):
        _result, error, connections, _admin_secret, bootstrap_path = self.bootstrap(
            server_marker=str(uuid.uuid4())
        )
        self.assertRegex(str(error), "server ownership marker does not match")
        self.assertEqual(len(connections), 1)
        self.assertFalse(
            any("LOGIN" in sql for sql in self.statements(connections[0][3]))
        )
        self.assertTrue(bootstrap_path.exists())

    def test_sa_stays_enabled_when_the_verified_server_carries_another_marker(self):
        _result, error, connections, _secret, bootstrap_path = self.bootstrap(
            verify_marker=str(uuid.uuid4())
        )
        self.assertRegex(str(error), "server ownership marker does not match")
        self.assertEqual(len(connections), 2)
        self.assertFalse(
            any("DISABLE" in s for s in self.statements(connections[1][3]))
        )
        self.assertTrue(bootstrap_path.exists())

    def test_sa_stays_enabled_when_the_administrator_cannot_be_verified(self):
        cases = {
            "no sysadmin membership": ({"sysadmin": 0}, "did not receive sysadmin"),
            "NULL sysadmin answer": ({"sysadmin": None}, "did not receive sysadmin"),
            "another container": (
                {"kind": "container:someone-else"},
                "container ownership identity does not match",
            ),
        }
        for label, (changes, message) in cases.items():
            with self.subTest(label):
                _result, error, connections, _secret, bootstrap_path = self.bootstrap(
                    **changes
                )
                self.assertRegex(str(error), message)
                self.assertEqual(len(connections), 2)
                self.assertFalse(
                    any("DISABLE" in s for s in self.statements(connections[1][3]))
                )
                self.assertTrue(bootstrap_path.exists())


def _next_result(cursor):
    """Like pyodbc: a later statement of a batch reports its error only here."""
    late, cursor._late = cursor._late, None
    if late is not None:
        raise late
    return False


class _ScriptedCursor:
    def __init__(self, connection):
        self._connection = connection
        self._late = None
        self._rows = []
        connection.opened_cursors += 1

    def execute(self, sql, *parameters):
        self._connection.executed.append((sql, parameters))
        self._rows = list(self._connection.reply(sql, parameters))
        self._late = self._connection.late if "CREATE LOGIN" in sql else None

    def fetchone(self):
        return self._rows.pop(0) if self._rows else None

    def nextset(self):
        return _next_result(self)

    def close(self):
        self._connection.closed_cursors += 1


class _ScriptedConnection:
    def __init__(self, reply):
        self.reply = reply
        self.late = None
        self.executed = []
        self.opened_cursors = 0
        self.closed_cursors = 0

    def cursor(self):
        return _ScriptedCursor(self)


class SqlAdminMainTests(unittest.TestCase):
    def run_main(self, argv, **patches):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.ExitStack() as stack:
            for name, value in patches.items():
                stack.enter_context(patch.object(admin, name, **value))
            stack.enter_context(contextlib.redirect_stdout(out))
            stack.enter_context(contextlib.redirect_stderr(err))
            code = admin.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_successful_commands_print_sorted_json_and_return_zero(self):
        config = object()
        code, out, err = self.run_main(
            ["fingerprint"],
            load_config={"return_value": config},
            database_fingerprint={"return_value": {"b": 1, "a": [2]}},
        )
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(out, '{\n  "a": [\n    2\n  ],\n  "b": 1\n}\n')

    COMMANDS: ClassVar[dict] = {
        "create-secrets": ("create_secrets", (), ()),
        "create-recovery-bootstrap": ("create_recovery_bootstrap", (), ()),
        "bootstrap-admin": ("bootstrap_admin", (), ()),
        "provision": ("provision_database", (), ()),
        "validate-tls-connectivity": ("validate_tls_connectivity", (), ()),
        "restore-verify": ("restore_verify", ("a.bak",), (Path("a.bak"),)),
        "restore-migration": (
            "restore_migration",
            ("a.bak", "marker.txt", "fingerprint.json"),
            (Path("a.bak"), Path("marker.txt"), Path("fingerprint.json")),
        ),
        "fingerprint": ("database_fingerprint", (), ()),
        "repair-permissions": ("repair_permissions", (), ()),
        "rotate-client-password": ("rotate_client_password", (), ()),
        "uninstall-database": ("uninstall_database", (), ()),
        "cleanup-restores": ("cleanup_restore_databases", (), ()),
        "lifecycle-test": ("lifecycle_test", (), ()),
    }

    def test_every_command_runs_exactly_its_own_operation_with_the_configuration(self):
        config = object()
        names = [entry[0] for entry in self.COMMANDS.values()]
        for command, (name, extra, _expected) in self.COMMANDS.items():
            with self.subTest(command=command):
                patches = {
                    other: {"side_effect": AssertionError(other)}
                    for other in names
                    if other != name
                }
                patches[name] = {"return_value": {"status": command}}
                patches["load_config"] = {"return_value": config}
                code, out, err = self.run_main([command, *extra], **patches)
                self.assertEqual((code, err), (0, ""))
                self.assertEqual(json.loads(out), {"status": command})

    def test_each_command_receives_the_loaded_configuration_and_its_arguments(self):
        config = object()
        for command, (name, extra, expected) in self.COMMANDS.items():
            with self.subTest(command=command):
                with patch.object(admin, name, return_value={}) as target:
                    self.run_main(
                        [command, *extra], load_config={"return_value": config}
                    )
                target.assert_called_once_with(config, *expected)

    def test_backup_reports_the_path_and_restore_commands_receive_paths(self):
        config = object()
        code, out, _ = self.run_main(
            ["backup"],
            load_config={"return_value": config},
            backup_database={"return_value": Path("backups/x.bak")},
        )
        self.assertEqual(code, 0)
        self.assertEqual(
            json.loads(out),
            {"status": "backup-complete", "path": str(Path("backups/x.bak"))},
        )
        with patch.object(admin, "restore_verify", return_value={"ok": 1}):
            self.run_main(
                ["restore-verify", "a.bak"], load_config={"return_value": config}
            )
        with patch.object(
            admin, "restore_migration", return_value={"ok": 1}
        ) as migrate:
            self.run_main(
                ["restore-migration", "a.bak", "marker.txt", "fingerprint.json"],
                load_config={"return_value": config},
            )
        self.assertEqual(
            migrate.call_args.args[1:],
            (Path("a.bak"), Path("marker.txt"), Path("fingerprint.json")),
        )

    def test_validate_flag_selects_the_backup_restore_check(self):
        config = object()
        with patch.object(
            admin, "validate_environment", return_value={"ok": 1}
        ) as validate:
            self.run_main(["validate"], load_config={"return_value": config})
            self.run_main(
                ["validate", "--with-backup-restore"],
                load_config={"return_value": config},
            )
        self.assertEqual(
            [c.kwargs for c in validate.call_args_list],
            [{"run_backup": False}, {"run_backup": True}],
        )

    def test_failures_are_redacted_on_stderr_and_nothing_is_printed_to_stdout(self):
        def explode(config):
            raise _connection_failed(ADMIN_CREDENTIAL)

        code, out, err = self.run_main(
            ["provision"],
            load_config={"return_value": object()},
            provision_database={"side_effect": explode},
            _redacted_error={
                "side_effect": lambda e: common.redact_text(
                    f"{type(e).__name__}: {e}", (ADMIN_CREDENTIAL,)
                )
            },
        )
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertEqual(err, "RuntimeError: connection failed with <redacted>\n")

    def test_configuration_failures_are_reported_through_the_same_redaction(self):
        code, out, err = self.run_main(
            ["lifecycle-test"],
            load_config={"side_effect": RuntimeError("private state root is missing")},
        )
        self.assertEqual(
            (code, out, err),
            (1, "", "RuntimeError: private state root is missing\n"),
        )

    def test_every_command_refuses_the_administrator_login_sa_before_its_first_step(
        self,
    ):
        commands = {command: entry[1] for command, entry in self.COMMANDS.items()}
        commands |= {"validate": (), "backup": ()}
        for command, extra in commands.items():
            with (
                self.subTest(command=command),
                tempfile.TemporaryDirectory() as folder,
                private_state_with_login_sa(Path(folder)) as files,
                patch.object(admin, "PRIVATE_STATE_ROOT", common.PRIVATE_STATE_ROOT),
                patch.object(common.pyodbc, "connect") as connect,
            ):
                before = files()
                code, out, err = self.run_main([command, *extra])
                self.assertEqual(
                    (code, out, err),
                    (1, "", f"RuntimeError: {ADMINISTRATOR_LOGIN_IS_SA}\n"),
                )
                connect.assert_not_called()
                self.assertEqual(files(), before)

    def test_every_reason_of_a_failed_migration_is_printed_without_a_password(self):
        generated = common.GENERATED_CREDENTIAL_PREFIX + "a" * 96
        refusal = admin.existing_client_login_is_not_ours(
            "OSTV_CLIENT", "change-client-login-OSTV_CLIENT"
        )
        cleanup = admin.cleanup_failed(
            "Restore", (OSError(f"disk {generated}"), RuntimeError("in use"))
        )
        with tempfile.TemporaryDirectory() as folder:
            code, out, err = self.run_main(
                ["restore-migration", "a.bak", "marker.txt", "fingerprint.json"],
                PRIVATE_STATE_ROOT={"new": Path(folder)},
                load_config={"return_value": object()},
                restore_migration={
                    "side_effect": admin.and_deterministic_cleanup_both_failed(
                        "Migration", (refusal, cleanup)
                    )
                },
            )
        self.assertEqual((code, out), (1, ""))
        self.assertEqual(
            err.splitlines(),
            [
                (
                    "ExceptionGroup: Migration and deterministic cleanup both failed. "
                    "(2 sub-exceptions)"
                ),
                f"  RuntimeError: {refusal}",
                "  ExceptionGroup: Restore cleanup failed. (2 sub-exceptions)",
                "    OSError: disk <redacted>",
                "    RuntimeError: in use",
            ],
        )
        self.assertIn(
            "OSTV_CONFIRM_CLIENT_LOGIN_CHANGE=change-client-login-OSTV_CLIENT", err
        )

    def test_a_stored_password_is_hidden_in_every_reason_of_a_group(self):
        for password in HOSTILE_PASSWORDS[1:-1]:
            with (
                self.subTest(password=password),
                tempfile.TemporaryDirectory() as folder,
            ):
                secrets = Path(folder) / "secrets" / "container"
                secrets.mkdir(parents=True)
                (secrets / "client.json").write_text("{}", encoding="utf-8")
                inner = ExceptionGroup("cleanup", [OSError(f"b {password}")])
                error = ExceptionGroup(
                    "migration", [RuntimeError(f"a {password}"), inner]
                )
                with (
                    patch.object(admin, "PRIVATE_STATE_ROOT", Path(folder)),
                    patch.object(
                        admin, "read_secret", return_value=_secret(password=password)
                    ),
                ):
                    text = admin._redacted_error(error)
                self.assertEqual(
                    text.splitlines()[1::2],
                    ["  RuntimeError: a <redacted>", "    OSError: b <redacted>"],
                )

    def test_unknown_or_missing_commands_are_rejected_by_the_parser(self):
        for argv in ([], ["drop-everything"], ["restore-verify"]):
            with self.subTest(argv=argv):
                with (
                    contextlib.redirect_stderr(io.StringIO()),
                    self.assertRaises(SystemExit) as raised,
                ):
                    admin.main(argv)
                self.assertEqual(raised.exception.code, 2)


class _JournalCursor:
    def __init__(self, journal, database):
        self._journal = journal
        self._database = database

    def execute(self, sql, *parameters):
        self._journal.note("execute", self._database, sql, *parameters)

    def close(self):
        self._journal.note("close-cursor", self._database)


class _JournalConnection:
    def __init__(self, journal, database):
        self._journal = journal
        self.database = database

    def cursor(self):
        return _JournalCursor(self._journal, self.database)


_LABEL_LIMIT = 40
_QUOTENAME_LIMIT = 128

_JOURNAL_RESULTS = {
    "validate_environment": {
        "schema_version": 1,
        "schema_checksum": "checksum",
        "client_editability": True,
        "schema_valid": True,
    },
    "database_marker": "marker",
    "_resolve_backup_path": (Path("a.bak"), "/var/opt/mssql/backup/a.bak"),
    "_fingerprint_connection": {"database_sha256": "abc"},
    "_backup": Path("quarantine.bak"),
    "SqlConnectionManager": "manager",
    "_location": "location",
}


class _Journal:
    def __init__(
        self,
        failures=None,
        results=None,
        scalars=None,
        *,
        creates=True,
        creates_login=True,
    ):
        self.events = []
        self.creates = creates
        self.creates_login = creates_login
        self.failures = dict(failures or {})
        self.results = {**_JOURNAL_RESULTS, **(results or {})}
        self.scalars = dict(scalars or {})

    def label(self, value):
        if isinstance(value, _JournalCursor):
            return f"cursor:{value._database}"
        if isinstance(value, _JournalConnection):
            return f"connection:{value.database}"
        if isinstance(value, common.ConnectionSecret):
            return f"secret:{value.username}@{value.database}"
        if isinstance(value, common.DeploymentConfig):
            return "config"
        if isinstance(value, Path):
            return value.name
        text = str(value)
        return text if len(text) <= _LABEL_LIMIT else text[:_LABEL_LIMIT] + "..."

    def note(self, name, *parts):
        self.events.append(tuple(str(self.label(part)) for part in (name, *parts)))

    def record(self, name, *args, **kwargs):
        self.note(
            name, *args, *(f"{key}={self.label(kwargs[key])}" for key in sorted(kwargs))
        )
        failure = self.failures.get(name)
        if failure is not None:
            raise failure
        return self.results.get(name)

    def recorder(self, name):
        return lambda *args, **kwargs: self.record(name, *args, **kwargs)

    @contextlib.contextmanager
    def connect(self, secret, *, database, app=None):
        self.record("connect", secret, database=database, app=app)
        try:
            yield _JournalConnection(self, database)
        finally:
            self.note("disconnect", database)

    def scalar(self, connection, sql, *parameters):
        self.record("scalar", connection, sql, *parameters)
        return self.scalars.get((sql, *parameters))

    def configure_client(self, *args, login_created=None, **kwargs):
        if self.creates_login and login_created is not None:
            login_created()
        return self.record("_configure_client", *args, **kwargs)

    def creator(self, manager):
        self.record("SqlDatabaseCreator", manager)
        journal = self

        class _Creator:
            def create_database(self, *args, progress=None, **kwargs):
                if journal.creates and progress is not None:
                    progress("container created")
                return journal.record("create_database", *args, **kwargs)

        return _Creator()

    def inspector(self):
        journal = self

        class _Inspector:
            def inspect(self, *args):
                journal.record("inspect", *args)
                return "inventory"

        return _Inspector()

    def validator(self, _schema):
        journal = self

        class _Validator:
            def validate(self, inventory):
                journal.record("validate", inventory)
                return "report"

        return _Validator()


_JOURNALED = (
    "read_secret",
    "verify_secret_matches",
    "require_marker",
    "_require_owned_server",
    "database_marker",
    "_backup",
    "set_extended_property",
    "validate_environment",
    "_drop_created_database",
    "_drop_created_client_login",
    "_resolve_backup_path",
    "require_private_file",
    "_require_database_absent",
    "_restore_database_files",
    "_fingerprint_connection",
    "_require_matching_fingerprint",
    "_adopt_restored_database_identity",
    "_require_canonical",
    "_location",
    "SqlConnectionManager",
)


class _FixedClock:
    @staticmethod
    def now(_zone):
        return datetime(2026, 1, 2, 3, 4, 5)


class SqlAdminOperationJournalTests(unittest.TestCase):
    MARKER = "11111111-2222-3333-4444-555555555555"

    def run_journaled(self, operation, journal, *args):
        def secret(path):
            journal.record("read_secret", path)
            role = Path(path).stem
            return _secret(
                username="OSTV_CLIENT" if role == "client" else "OSTV_PROVISIONER",
                ownership_marker="marker",
            )

        with contextlib.ExitStack() as stack:
            for name in _JOURNALED:
                stack.enter_context(patch.object(admin, name, journal.recorder(name)))
            stack.enter_context(patch.object(admin, "read_secret", secret))
            stack.enter_context(patch.object(admin, "connect", journal.connect))
            stack.enter_context(patch.object(admin, "scalar", journal.scalar))
            stack.enter_context(
                patch.object(admin, "_configure_client", journal.configure_client)
            )
            stack.enter_context(
                patch.object(admin, "SqlDatabaseCreator", journal.creator)
            )
            stack.enter_context(
                patch.object(admin, "SqlSchemaInspector", journal.inspector)
            )
            stack.enter_context(
                patch.object(admin, "SqlSchemaValidator", journal.validator)
            )
            stack.enter_context(
                patch.object(
                    admin.uuid,
                    "uuid4",
                    return_value=uuid.UUID("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"),
                )
            )
            stack.enter_context(
                patch.object(
                    admin.secrets,
                    "token_hex",
                    lambda size: ("0badf00d" * size)[: size * 2],
                )
            )
            stack.enter_context(patch.object(admin, "datetime", _FixedClock))
            return operation(*args)

    def provision(self, journal):
        with tempfile.TemporaryDirectory() as folder:
            return self.run_journaled(
                admin.provision_database, journal, _config(Path(folder))
            )

    def migrate(
        self,
        journal,
        *,
        fingerprint_text='{"database_sha256": "abc"}',
        opt_in="restore-migration-OSTVisualizer",
        marker_text=f" {MARKER}\n",
    ):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            marker_path = root / "marker.txt"
            marker_path.write_text(marker_text, encoding="utf-8")
            fingerprint_path = root / "fingerprint.json"
            fingerprint_path.write_text(fingerprint_text, encoding="utf-8")
            with patch.dict(
                os.environ,
                {"OSTV_CONFIRM_DESTRUCTIVE": opt_in},
            ):
                return self.run_journaled(
                    admin.restore_migration,
                    journal,
                    _config(root),
                    root / "a.bak",
                    marker_path,
                    fingerprint_path,
                )

    def test_a_refused_migration_start_cleans_up_nothing_and_keeps_its_reason(self):
        for name in ("_require_owned_server", "_require_database_absent"):
            with self.subTest(name=name):
                journal = _Journal(failures={name: RuntimeError("refused")})
                with self.assertRaisesRegex(RuntimeError, "^refused$"):
                    self.migrate(journal)
                names = [event[0] for event in journal.events]
                self.assertNotIn("_drop_created_database", names)
                self.assertNotIn("_restore_database_files", names)

    P_NEW_EVENTS: ClassVar[list] = [
        ("read_secret", "admin.json"),
        ("read_secret", "client.json"),
        (
            "verify_secret_matches",
            "secret:OSTV_PROVISIONER@OSTVisualizer",
            "config",
            "role=admin",
        ),
        (
            "verify_secret_matches",
            "secret:OSTV_CLIENT@OSTVisualizer",
            "config",
            "role=client",
        ),
        ("require_marker", "marker", "marker", "credential"),
        ("connect", "secret:OSTV_PROVISIONER@master", "app=None", "database=master"),
        (
            "_require_owned_server",
            "connection:master",
            "secret:OSTV_PROVISIONER@OSTVisualizer",
            "config",
        ),
        (
            "scalar",
            "connection:master",
            "SELECT CASE WHEN DB_ID(?) IS NULL THEN 0...",
            "OSTVisualizer",
        ),
        ("disconnect", "master"),
        ("SqlConnectionManager",),
        ("SqlDatabaseCreator", "manager"),
        ("_location", "secret:OSTV_PROVISIONER@OSTVisualizer", "master"),
        (
            "create_database",
            "location",
            "OSTVisualizer",
            "unique-admin-secret",
            "actor=OSTV_PROVISIONER",
            "application_version=container-server",
        ),
        ("connect", "secret:OSTV_PROVISIONER@master", "app=None", "database=master"),
        (
            "_require_owned_server",
            "connection:master",
            "secret:OSTV_PROVISIONER@OSTVisualizer",
            "config",
        ),
        ("scalar", "connection:master", "SELECT DB_ID(?)", "OSTVisualizer"),
        ("disconnect", "master"),
        (
            "connect",
            "secret:OSTV_PROVISIONER@OSTVisualizer",
            "app=None",
            "database=OSTVisualizer",
        ),
        (
            "set_extended_property",
            "cursor:OSTVisualizer",
            "OSTVisualizerDisposableTestRun",
            "provision-aaaaaaaa-bbbb-cccc-dddd-eeeeee...",
        ),
        (
            "set_extended_property",
            "cursor:OSTVisualizer",
            "OSTVisualizerUbuntuDatabase",
            "marker",
        ),
        ("close-cursor", "OSTVisualizer"),
        ("disconnect", "OSTVisualizer"),
        (
            "_configure_client",
            "config",
            "secret:OSTV_PROVISIONER@master",
            "secret:OSTV_PROVISIONER@OSTVisualizer",
            "secret:OSTV_CLIENT@OSTVisualizer",
            "rotate=False",
        ),
        ("validate_environment", "config", "run_backup=False"),
        (
            "connect",
            "secret:OSTV_PROVISIONER@OSTVisualizer",
            "app=None",
            "database=OSTVisualizer",
        ),
        (
            "execute",
            "OSTVisualizer",
            "IF EXISTS (SELECT 1 FROM sys.extended_pr...",
            "OSTVisualizerDisposableTestRun",
            "OSTVisualizerDisposableTestRun",
        ),
        ("close-cursor", "OSTVisualizer"),
        ("disconnect", "OSTVisualizer"),
    ]
    M_SUCCESS_EVENTS: ClassVar[list] = [
        ("_resolve_backup_path", "config", "a.bak"),
        ("require_private_file", "marker.txt", "label=migration validation file"),
        ("require_private_file", "fingerprint.json", "label=migration validation file"),
        ("read_secret", "admin.json"),
        (
            "connect",
            "secret:OSTV_PROVISIONER@master",
            "app=OSTV Container Migration",
            "database=master",
        ),
        (
            "_require_owned_server",
            "connection:master",
            "secret:OSTV_PROVISIONER@OSTVisualizer",
            "config",
        ),
        (
            "_require_database_absent",
            "connection:master",
            "OSTVisualizer",
            "The migration target database already ex...",
        ),
        (
            "_require_database_absent",
            "connection:master",
            "OSTV_MIGRATE_20260102_030405_0badf00d",
            "The unique migration staging database al...",
        ),
        (
            "_restore_database_files",
            "connection:master",
            "/var/opt/mssql/backup/a.bak",
            "OSTV_MIGRATE_20260102_030405_0badf00d",
            "OSTV_MIGRATE_20260102_030405_0badf00d.mdf",
            "OSTV_MIGRATE_20260102_030405_0badf00d_log.ldf",
        ),
        (
            "scalar",
            "connection:master",
            "SELECT DB_ID(?)",
            "OSTV_MIGRATE_20260102_030405_0badf00d",
        ),
        ("disconnect", "master"),
        (
            "connect",
            "secret:OSTV_PROVISIONER@OSTV_MIGRATE_20260102_030405_0badf00d",
            "app=OSTV Migration Validation",
            "database=OSTV_MIGRATE_20260102_030405_0b...",
        ),
        (
            "set_extended_property",
            "cursor:OSTV_MIGRATE_20260102_030405_0badf00d",
            "OSTVisualizerDisposableTestRun",
            "migration-aaaaaaaa-bbbb-cccc-dddd-eeeeee...",
        ),
        ("close-cursor", "OSTV_MIGRATE_20260102_030405_0badf00d"),
        ("database_marker", "connection:OSTV_MIGRATE_20260102_030405_0badf00d"),
        (
            "require_marker",
            "marker",
            "11111111-2222-3333-4444-555555555555",
            "source database",
        ),
        (
            "_fingerprint_connection",
            "OSTVisualizer",
            "connection:OSTV_MIGRATE_20260102_030405_0badf00d",
        ),
        (
            "_require_matching_fingerprint",
            "{'database_sha256': 'abc'}",
            "{'database_sha256': 'abc'}",
        ),
        (
            "_adopt_restored_database_identity",
            "connection:OSTV_MIGRATE_20260102_030405_0badf00d",
        ),
        (
            "_location",
            "secret:OSTV_PROVISIONER@OSTVisualizer",
            "OSTV_MIGRATE_20260102_030405_0badf00d",
        ),
        ("inspect", "location", "unique-admin-secret"),
        ("validate", "inventory"),
        ("_require_canonical", "report", "The adopted migration database is not ca..."),
        (
            "set_extended_property",
            "cursor:OSTV_MIGRATE_20260102_030405_0badf00d",
            "OSTVisualizerUbuntuDatabase",
            "marker",
        ),
        ("close-cursor", "OSTV_MIGRATE_20260102_030405_0badf00d"),
        ("disconnect", "OSTV_MIGRATE_20260102_030405_0badf00d"),
        (
            "connect",
            "secret:OSTV_PROVISIONER@master",
            "app=OSTV Migration Adoption",
            "database=master",
        ),
        (
            "_require_owned_server",
            "connection:master",
            "secret:OSTV_PROVISIONER@OSTVisualizer",
            "config",
        ),
        (
            "_require_database_absent",
            "connection:master",
            "OSTVisualizer",
            "The migration target appeared during val...",
        ),
        ("execute", "master", "ALTER DATABASE [OSTV_MIGRATE_20260102_03..."),
        ("close-cursor", "master"),
        ("execute", "master", "ALTER AUTHORIZATION ON DATABASE::[OSTVis..."),
        ("close-cursor", "master"),
        ("disconnect", "master"),
        ("read_secret", "client.json"),
        (
            "_configure_client",
            "config",
            "secret:OSTV_PROVISIONER@master",
            "secret:OSTV_PROVISIONER@OSTVisualizer",
            "secret:OSTV_CLIENT@OSTVisualizer",
            "migrating=True",
            "rotate=False",
        ),
        ("validate_environment", "config", "run_backup=False"),
        (
            "connect",
            "secret:OSTV_PROVISIONER@OSTVisualizer",
            "app=OSTV Migration Finalization",
            "database=OSTVisualizer",
        ),
        (
            "execute",
            "OSTVisualizer",
            "IF EXISTS (SELECT 1 FROM sys.extended_pr...",
            "OSTVisualizerDisposableTestRun",
            "OSTVisualizerDisposableTestRun",
        ),
        ("close-cursor", "OSTVisualizer"),
        ("disconnect", "OSTVisualizer"),
    ]

    def test_provision_creates_marks_configures_validates_then_clears_the_disposable_mark(
        self,
    ):
        journal = _Journal(scalars={("SELECT DB_ID(?)", "OSTVisualizer"): 5})
        self.assertEqual(
            self.provision(journal),
            {
                "status": "configured",
                "database_created": True,
                "schema_version": 1,
                "schema_checksum": "checksum",
                "client_verified": True,
            },
        )
        self.assertEqual(
            journal.events,
            [
                ("read_secret", "admin.json"),
                ("read_secret", "client.json"),
                (
                    "verify_secret_matches",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                    "config",
                    "role=admin",
                ),
                (
                    "verify_secret_matches",
                    "secret:OSTV_CLIENT@OSTVisualizer",
                    "config",
                    "role=client",
                ),
                ("require_marker", "marker", "marker", "credential"),
                (
                    "connect",
                    "secret:OSTV_PROVISIONER@master",
                    "app=None",
                    "database=master",
                ),
                (
                    "_require_owned_server",
                    "connection:master",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                    "config",
                ),
                (
                    "scalar",
                    "connection:master",
                    "SELECT CASE WHEN DB_ID(?) IS NULL THEN 0...",
                    "OSTVisualizer",
                ),
                ("disconnect", "master"),
                ("SqlConnectionManager",),
                ("SqlDatabaseCreator", "manager"),
                ("_location", "secret:OSTV_PROVISIONER@OSTVisualizer", "master"),
                (
                    "create_database",
                    "location",
                    "OSTVisualizer",
                    "unique-admin-secret",
                    "actor=OSTV_PROVISIONER",
                    "application_version=container-server",
                ),
                (
                    "connect",
                    "secret:OSTV_PROVISIONER@master",
                    "app=None",
                    "database=master",
                ),
                (
                    "_require_owned_server",
                    "connection:master",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                    "config",
                ),
                ("scalar", "connection:master", "SELECT DB_ID(?)", "OSTVisualizer"),
                ("disconnect", "master"),
                (
                    "connect",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                    "app=None",
                    "database=OSTVisualizer",
                ),
                (
                    "set_extended_property",
                    "cursor:OSTVisualizer",
                    "OSTVisualizerDisposableTestRun",
                    "provision-aaaaaaaa-bbbb-cccc-dddd-eeeeee...",
                ),
                (
                    "set_extended_property",
                    "cursor:OSTVisualizer",
                    "OSTVisualizerUbuntuDatabase",
                    "marker",
                ),
                ("close-cursor", "OSTVisualizer"),
                ("disconnect", "OSTVisualizer"),
                (
                    "_configure_client",
                    "config",
                    "secret:OSTV_PROVISIONER@master",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                    "secret:OSTV_CLIENT@OSTVisualizer",
                    "rotate=False",
                ),
                ("validate_environment", "config", "run_backup=False"),
                (
                    "connect",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                    "app=None",
                    "database=OSTVisualizer",
                ),
                (
                    "execute",
                    "OSTVisualizer",
                    "IF EXISTS (SELECT 1 FROM sys.extended_pr...",
                    "OSTVisualizerDisposableTestRun",
                    "OSTVisualizerDisposableTestRun",
                ),
                ("close-cursor", "OSTVisualizer"),
                ("disconnect", "OSTVisualizer"),
            ],
        )

    def test_provision_of_an_owned_existing_database_only_marks_configures_and_validates(
        self,
    ):
        journal = _Journal(
            scalars={
                (
                    "SELECT CASE WHEN DB_ID(?) IS NULL THEN 0 ELSE 1 END",
                    "OSTVisualizer",
                ): 1,
            }
        )
        self.assertEqual(
            self.provision(journal),
            {
                "status": "configured",
                "database_created": False,
                "schema_version": 1,
                "schema_checksum": "checksum",
                "client_verified": True,
            },
        )
        self.assertEqual(
            journal.events,
            [
                ("read_secret", "admin.json"),
                ("read_secret", "client.json"),
                (
                    "verify_secret_matches",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                    "config",
                    "role=admin",
                ),
                (
                    "verify_secret_matches",
                    "secret:OSTV_CLIENT@OSTVisualizer",
                    "config",
                    "role=client",
                ),
                ("require_marker", "marker", "marker", "credential"),
                (
                    "connect",
                    "secret:OSTV_PROVISIONER@master",
                    "app=None",
                    "database=master",
                ),
                (
                    "_require_owned_server",
                    "connection:master",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                    "config",
                ),
                (
                    "scalar",
                    "connection:master",
                    "SELECT CASE WHEN DB_ID(?) IS NULL THEN 0...",
                    "OSTVisualizer",
                ),
                (
                    "connect",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                    "app=None",
                    "database=OSTVisualizer",
                ),
                ("database_marker", "connection:OSTVisualizer"),
                ("require_marker", "marker", "marker", "database"),
                ("disconnect", "OSTVisualizer"),
                ("disconnect", "master"),
                (
                    "connect",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                    "app=None",
                    "database=OSTVisualizer",
                ),
                (
                    "set_extended_property",
                    "cursor:OSTVisualizer",
                    "OSTVisualizerUbuntuDatabase",
                    "marker",
                ),
                ("close-cursor", "OSTVisualizer"),
                ("disconnect", "OSTVisualizer"),
                (
                    "_configure_client",
                    "config",
                    "secret:OSTV_PROVISIONER@master",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                    "secret:OSTV_CLIENT@OSTVisualizer",
                    "rotate=False",
                ),
                ("validate_environment", "config", "run_backup=False"),
            ],
        )

    def test_provision_quarantines_and_refuses_an_existing_unmarked_database(self):
        journal = _Journal(
            scalars={
                (
                    "SELECT CASE WHEN DB_ID(?) IS NULL THEN 0 ELSE 1 END",
                    "OSTVisualizer",
                ): 1
            },
            results={"database_marker": ""},
        )
        with self.assertRaises(RuntimeError) as raised:
            self.provision(journal)
        self.assertEqual(
            str(raised.exception),
            (
                "The configured database already exists without the OST "
                "Visualizer ownership marker. A copy-only backup was created "
                "at quarantine.bak; the database was not modified."
            ),
        )
        self.assertEqual(journal.events[:8], self.P_NEW_EVENTS[:8])
        self.assertEqual(
            journal.events[8:],
            [
                (
                    "connect",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                    "app=None",
                    "database=OSTVisualizer",
                ),
                ("database_marker", "connection:OSTVisualizer"),
                (
                    "_backup",
                    "config",
                    "connection:master",
                    "OSTVisualizer",
                    "prefix=unowned-mismatch",
                ),
                ("disconnect", "OSTVisualizer"),
                ("disconnect", "master"),
            ],
        )

    def test_provision_drops_a_half_created_database_and_no_client_login(self):
        journal = _Journal(
            scalars={("SELECT DB_ID(?)", "OSTVisualizer"): 5},
            failures={"create_database": RuntimeError("create")},
        )
        with self.assertRaises(RuntimeError) as raised:
            self.provision(journal)
        self.assertEqual(str(raised.exception), "create")
        self.assertEqual(journal.events[:12], self.P_NEW_EVENTS[:12])
        self.assertEqual(
            journal.events[12:],
            [
                (
                    "create_database",
                    "location",
                    "OSTVisualizer",
                    "unique-admin-secret",
                    "actor=OSTV_PROVISIONER",
                    "application_version=container-server",
                ),
                (
                    "connect",
                    "secret:OSTV_PROVISIONER@master",
                    "app=None",
                    "database=master",
                ),
                (
                    "_require_owned_server",
                    "connection:master",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                    "config",
                ),
                ("scalar", "connection:master", "SELECT DB_ID(?)", "OSTVisualizer"),
                ("disconnect", "master"),
                (
                    "_drop_created_database",
                    "config",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                    "OSTVisualizer",
                    "allow_configured_name=True",
                    "disposable_marker=None",
                ),
            ],
        )

    def test_provision_failure_before_any_database_exists_drops_nothing(
        self,
    ):
        journal = _Journal(
            failures={"create_database": RuntimeError("create")}, creates=False
        )
        with self.assertRaises(RuntimeError) as raised:
            self.provision(journal)
        self.assertEqual(str(raised.exception), "create")
        self.assertEqual(journal.events[:12], self.P_NEW_EVENTS[:12])
        self.assertEqual(
            journal.events[12:],
            [
                (
                    "create_database",
                    "location",
                    "OSTVisualizer",
                    "unique-admin-secret",
                    "actor=OSTV_PROVISIONER",
                    "application_version=container-server",
                ),
                (
                    "connect",
                    "secret:OSTV_PROVISIONER@master",
                    "app=None",
                    "database=master",
                ),
                (
                    "_require_owned_server",
                    "connection:master",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                    "config",
                ),
                ("scalar", "connection:master", "SELECT DB_ID(?)", "OSTVisualizer"),
                ("disconnect", "master"),
            ],
        )

    def test_provision_never_drops_a_database_that_somebody_else_created_meanwhile(
        self,
    ):
        journal = _Journal(
            scalars={("SELECT DB_ID(?)", "OSTVisualizer"): 5},
            failures={"create_database": RuntimeError("the name already exists")},
            creates=False,
        )
        with self.assertRaises(RuntimeError) as raised:
            self.provision(journal)
        self.assertEqual(str(raised.exception), "the name already exists")
        names = [event[0] for event in journal.events]
        self.assertIn("create_database", names)
        self.assertNotIn("_drop_created_database", names)
        self.assertNotIn("set_extended_property", names)

    def test_a_login_that_somebody_else_created_meanwhile_is_never_dropped(self):
        for operation in (self.provision, self.migrate):
            with self.subTest(operation=operation.__name__):
                journal = _Journal(
                    failures={"_configure_client": RuntimeError("the login exists")},
                    creates_login=False,
                )
                with self.assertRaisesRegex(RuntimeError, "^the login exists$"):
                    operation(journal)
                names = [event[0] for event in journal.events]
                self.assertIn("_configure_client", names)
                self.assertNotIn("_drop_created_client_login", names)

    def test_provision_validation_failure_drops_the_marked_database_and_reports_both_errors(
        self,
    ):
        journal = _Journal(
            scalars={("SELECT DB_ID(?)", "OSTVisualizer"): 5},
            failures={
                "validate_environment": RuntimeError("validate"),
                "_drop_created_client_login": RuntimeError("login"),
            },
        )
        with self.assertRaises(ExceptionGroup) as raised:
            self.provision(journal)
        self.assertEqual(
            str(raised.exception),
            (
                "Database provisioning and deterministic cleanup both failed. "
                "(2 sub-exceptions)"
            ),
        )
        self.assertEqual(
            [str(error) for error in raised.exception.exceptions], ["validate", "login"]
        )
        self.assertEqual(journal.events[:23], self.P_NEW_EVENTS[:23])
        self.assertEqual(
            journal.events[23:],
            [
                ("validate_environment", "config", "run_backup=False"),
                (
                    "_drop_created_database",
                    "config",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                    "OSTVisualizer",
                    "allow_configured_name=True",
                    "disposable_marker=provision-aaaaaaaa-bbb...",
                ),
                (
                    "_drop_created_client_login",
                    "config",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                ),
            ],
        )

    def test_provision_reports_a_database_it_could_not_drop_and_drops_its_login(self):
        journal = _Journal(
            scalars={("SELECT DB_ID(?)", "OSTVisualizer"): 5},
            failures={
                "validate_environment": RuntimeError("validate"),
                "_drop_created_database": RuntimeError("drop"),
            },
        )
        with self.assertRaises(ExceptionGroup) as raised:
            self.provision(journal)
        self.assertEqual(
            [str(error) for error in raised.exception.exceptions], ["validate", "drop"]
        )
        self.assertEqual(journal.events[-1][0], "_drop_created_client_login")

    def test_provision_failure_on_an_existing_database_keeps_the_database_and_login(
        self,
    ):
        journal = _Journal(
            scalars={
                (
                    "SELECT CASE WHEN DB_ID(?) IS NULL THEN 0 ELSE 1 END",
                    "OSTVisualizer",
                ): 1,
            },
            failures={"_configure_client": RuntimeError("client")},
            creates_login=False,
        )
        with self.assertRaises(RuntimeError) as raised:
            self.provision(journal)
        self.assertEqual(str(raised.exception), "client")
        self.assertEqual(
            journal.events,
            [
                ("read_secret", "admin.json"),
                ("read_secret", "client.json"),
                (
                    "verify_secret_matches",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                    "config",
                    "role=admin",
                ),
                (
                    "verify_secret_matches",
                    "secret:OSTV_CLIENT@OSTVisualizer",
                    "config",
                    "role=client",
                ),
                ("require_marker", "marker", "marker", "credential"),
                (
                    "connect",
                    "secret:OSTV_PROVISIONER@master",
                    "app=None",
                    "database=master",
                ),
                (
                    "_require_owned_server",
                    "connection:master",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                    "config",
                ),
                (
                    "scalar",
                    "connection:master",
                    "SELECT CASE WHEN DB_ID(?) IS NULL THEN 0...",
                    "OSTVisualizer",
                ),
                (
                    "connect",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                    "app=None",
                    "database=OSTVisualizer",
                ),
                ("database_marker", "connection:OSTVisualizer"),
                ("require_marker", "marker", "marker", "database"),
                ("disconnect", "OSTVisualizer"),
                ("disconnect", "master"),
                (
                    "connect",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                    "app=None",
                    "database=OSTVisualizer",
                ),
                (
                    "set_extended_property",
                    "cursor:OSTVisualizer",
                    "OSTVisualizerUbuntuDatabase",
                    "marker",
                ),
                ("close-cursor", "OSTVisualizer"),
                ("disconnect", "OSTVisualizer"),
                (
                    "_configure_client",
                    "config",
                    "secret:OSTV_PROVISIONER@master",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                    "secret:OSTV_CLIENT@OSTVisualizer",
                    "rotate=False",
                ),
            ],
        )

    def test_provision_without_a_validation_report_is_refused(self):
        journal = _Journal(
            scalars={
                (
                    "SELECT CASE WHEN DB_ID(?) IS NULL THEN 0 ELSE 1 END",
                    "OSTVisualizer",
                ): 1,
            },
            results={"validate_environment": None},
        )
        with self.assertRaises(RuntimeError) as raised:
            self.provision(journal)
        self.assertEqual(
            str(raised.exception),
            "Database provisioning ended without canonical validation.",
        )
        self.assertEqual(journal.events[:8], self.P_NEW_EVENTS[:8])
        self.assertEqual(
            journal.events[8:],
            [
                (
                    "connect",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                    "app=None",
                    "database=OSTVisualizer",
                ),
                ("database_marker", "connection:OSTVisualizer"),
                ("require_marker", "marker", "marker", "database"),
                ("disconnect", "OSTVisualizer"),
                ("disconnect", "master"),
                (
                    "connect",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                    "app=None",
                    "database=OSTVisualizer",
                ),
                (
                    "set_extended_property",
                    "cursor:OSTVisualizer",
                    "OSTVisualizerUbuntuDatabase",
                    "marker",
                ),
                ("close-cursor", "OSTVisualizer"),
                ("disconnect", "OSTVisualizer"),
                (
                    "_configure_client",
                    "config",
                    "secret:OSTV_PROVISIONER@master",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                    "secret:OSTV_CLIENT@OSTVisualizer",
                    "rotate=False",
                ),
                ("validate_environment", "config", "run_backup=False"),
            ],
        )

    def test_migration_restores_validates_renames_configures_and_clears_the_mark(self):
        journal = _Journal(
            scalars={("SELECT DB_ID(?)", "OSTV_MIGRATE_20260102_030405_0badf00d"): 9}
        )
        self.assertEqual(
            self.migrate(journal),
            {
                "status": "migration-restored",
                "schema_valid": True,
                "data_fingerprint_match": True,
                "database_sha256": "abc",
            },
        )
        self.assertEqual(
            journal.events,
            [
                ("_resolve_backup_path", "config", "a.bak"),
                (
                    "require_private_file",
                    "marker.txt",
                    "label=migration validation file",
                ),
                (
                    "require_private_file",
                    "fingerprint.json",
                    "label=migration validation file",
                ),
                ("read_secret", "admin.json"),
                (
                    "connect",
                    "secret:OSTV_PROVISIONER@master",
                    "app=OSTV Container Migration",
                    "database=master",
                ),
                (
                    "_require_owned_server",
                    "connection:master",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                    "config",
                ),
                (
                    "_require_database_absent",
                    "connection:master",
                    "OSTVisualizer",
                    "The migration target database already ex...",
                ),
                (
                    "_require_database_absent",
                    "connection:master",
                    "OSTV_MIGRATE_20260102_030405_0badf00d",
                    "The unique migration staging database al...",
                ),
                (
                    "_restore_database_files",
                    "connection:master",
                    "/var/opt/mssql/backup/a.bak",
                    "OSTV_MIGRATE_20260102_030405_0badf00d",
                    "OSTV_MIGRATE_20260102_030405_0badf00d.mdf",
                    "OSTV_MIGRATE_20260102_030405_0badf00d_log.ldf",
                ),
                (
                    "scalar",
                    "connection:master",
                    "SELECT DB_ID(?)",
                    "OSTV_MIGRATE_20260102_030405_0badf00d",
                ),
                ("disconnect", "master"),
                (
                    "connect",
                    "secret:OSTV_PROVISIONER@OSTV_MIGRATE_20260102_030405_0badf00d",
                    "app=OSTV Migration Validation",
                    "database=OSTV_MIGRATE_20260102_030405_0b...",
                ),
                (
                    "set_extended_property",
                    "cursor:OSTV_MIGRATE_20260102_030405_0badf00d",
                    "OSTVisualizerDisposableTestRun",
                    "migration-aaaaaaaa-bbbb-cccc-dddd-eeeeee...",
                ),
                ("close-cursor", "OSTV_MIGRATE_20260102_030405_0badf00d"),
                ("database_marker", "connection:OSTV_MIGRATE_20260102_030405_0badf00d"),
                (
                    "require_marker",
                    "marker",
                    "11111111-2222-3333-4444-555555555555",
                    "source database",
                ),
                (
                    "_fingerprint_connection",
                    "OSTVisualizer",
                    "connection:OSTV_MIGRATE_20260102_030405_0badf00d",
                ),
                (
                    "_require_matching_fingerprint",
                    "{'database_sha256': 'abc'}",
                    "{'database_sha256': 'abc'}",
                ),
                (
                    "_adopt_restored_database_identity",
                    "connection:OSTV_MIGRATE_20260102_030405_0badf00d",
                ),
                (
                    "_location",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                    "OSTV_MIGRATE_20260102_030405_0badf00d",
                ),
                ("inspect", "location", "unique-admin-secret"),
                ("validate", "inventory"),
                (
                    "_require_canonical",
                    "report",
                    "The adopted migration database is not ca...",
                ),
                (
                    "set_extended_property",
                    "cursor:OSTV_MIGRATE_20260102_030405_0badf00d",
                    "OSTVisualizerUbuntuDatabase",
                    "marker",
                ),
                ("close-cursor", "OSTV_MIGRATE_20260102_030405_0badf00d"),
                ("disconnect", "OSTV_MIGRATE_20260102_030405_0badf00d"),
                (
                    "connect",
                    "secret:OSTV_PROVISIONER@master",
                    "app=OSTV Migration Adoption",
                    "database=master",
                ),
                (
                    "_require_owned_server",
                    "connection:master",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                    "config",
                ),
                (
                    "_require_database_absent",
                    "connection:master",
                    "OSTVisualizer",
                    "The migration target appeared during val...",
                ),
                ("execute", "master", "ALTER DATABASE [OSTV_MIGRATE_20260102_03..."),
                ("close-cursor", "master"),
                ("execute", "master", "ALTER AUTHORIZATION ON DATABASE::[OSTVis..."),
                ("close-cursor", "master"),
                ("disconnect", "master"),
                ("read_secret", "client.json"),
                (
                    "_configure_client",
                    "config",
                    "secret:OSTV_PROVISIONER@master",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                    "secret:OSTV_CLIENT@OSTVisualizer",
                    "migrating=True",
                    "rotate=False",
                ),
                ("validate_environment", "config", "run_backup=False"),
                (
                    "connect",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                    "app=OSTV Migration Finalization",
                    "database=OSTVisualizer",
                ),
                (
                    "execute",
                    "OSTVisualizer",
                    "IF EXISTS (SELECT 1 FROM sys.extended_pr...",
                    "OSTVisualizerDisposableTestRun",
                    "OSTVisualizerDisposableTestRun",
                ),
                ("close-cursor", "OSTVisualizer"),
                ("disconnect", "OSTVisualizer"),
            ],
        )

    def test_migration_restore_failure_drops_the_unmarked_staging_database(self):
        journal = _Journal(
            scalars={("SELECT DB_ID(?)", "OSTV_MIGRATE_20260102_030405_0badf00d"): 9},
            failures={"_restore_database_files": RuntimeError("restore")},
        )
        with self.assertRaises(RuntimeError) as raised:
            self.migrate(journal)
        self.assertEqual(str(raised.exception), "restore")
        self.assertEqual(journal.events[:8], self.M_SUCCESS_EVENTS[:8])
        self.assertEqual(
            journal.events[8:],
            [
                (
                    "_restore_database_files",
                    "connection:master",
                    "/var/opt/mssql/backup/a.bak",
                    "OSTV_MIGRATE_20260102_030405_0badf00d",
                    "OSTV_MIGRATE_20260102_030405_0badf00d.mdf",
                    "OSTV_MIGRATE_20260102_030405_0badf00d_log.ldf",
                ),
                (
                    "scalar",
                    "connection:master",
                    "SELECT DB_ID(?)",
                    "OSTV_MIGRATE_20260102_030405_0badf00d",
                ),
                ("disconnect", "master"),
                (
                    "_drop_created_database",
                    "config",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                    "OSTV_MIGRATE_20260102_030405_0badf00d",
                    "disposable_marker=None",
                ),
            ],
        )

    def test_migration_restore_failure_without_a_database_keeps_the_existing_login(
        self,
    ):
        journal = _Journal(
            failures={"_restore_database_files": RuntimeError("restore")},
        )
        with self.assertRaises(RuntimeError) as raised:
            self.migrate(journal)
        self.assertEqual(str(raised.exception), "restore")
        self.assertEqual(journal.events[:8], self.M_SUCCESS_EVENTS[:8])
        self.assertEqual(
            journal.events[8:],
            [
                (
                    "_restore_database_files",
                    "connection:master",
                    "/var/opt/mssql/backup/a.bak",
                    "OSTV_MIGRATE_20260102_030405_0badf00d",
                    "OSTV_MIGRATE_20260102_030405_0badf00d.mdf",
                    "OSTV_MIGRATE_20260102_030405_0badf00d_log.ldf",
                ),
                (
                    "scalar",
                    "connection:master",
                    "SELECT DB_ID(?)",
                    "OSTV_MIGRATE_20260102_030405_0badf00d",
                ),
                ("disconnect", "master"),
            ],
        )

    def test_migration_fingerprint_mismatch_drops_the_marked_staging_database(self):
        journal = _Journal(
            scalars={("SELECT DB_ID(?)", "OSTV_MIGRATE_20260102_030405_0badf00d"): 9},
            failures={
                "_require_matching_fingerprint": RuntimeError("mismatch"),
                "_drop_created_database": RuntimeError("drop"),
            },
        )
        with self.assertRaises(ExceptionGroup) as raised:
            self.migrate(journal)
        self.assertEqual(
            str(raised.exception),
            ("Migration and deterministic cleanup both failed. (2 sub-exceptions)"),
        )
        self.assertEqual(
            [str(error) for error in raised.exception.exceptions], ["mismatch", "drop"]
        )
        self.assertEqual(journal.events[:17], self.M_SUCCESS_EVENTS[:17])
        self.assertEqual(
            journal.events[17:],
            [
                (
                    "_require_matching_fingerprint",
                    "{'database_sha256': 'abc'}",
                    "{'database_sha256': 'abc'}",
                ),
                ("disconnect", "OSTV_MIGRATE_20260102_030405_0badf00d"),
                (
                    "_drop_created_database",
                    "config",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                    "OSTV_MIGRATE_20260102_030405_0badf00d",
                    "disposable_marker=migration-aaaaaaaa-bbb...",
                ),
            ],
        )

    def test_migration_mark_failure_drops_the_staging_database_without_a_marker(self):
        journal = _Journal(
            scalars={("SELECT DB_ID(?)", "OSTV_MIGRATE_20260102_030405_0badf00d"): 9},
            failures={"set_extended_property": RuntimeError("mark")},
        )
        with self.assertRaises(RuntimeError) as raised:
            self.migrate(journal)
        self.assertEqual(str(raised.exception), "mark")
        self.assertEqual(journal.events[:12], self.M_SUCCESS_EVENTS[:12])
        self.assertEqual(
            journal.events[12:],
            [
                (
                    "set_extended_property",
                    "cursor:OSTV_MIGRATE_20260102_030405_0badf00d",
                    "OSTVisualizerDisposableTestRun",
                    "migration-aaaaaaaa-bbbb-cccc-dddd-eeeeee...",
                ),
                ("close-cursor", "OSTV_MIGRATE_20260102_030405_0badf00d"),
                ("disconnect", "OSTV_MIGRATE_20260102_030405_0badf00d"),
                (
                    "_drop_created_database",
                    "config",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                    "OSTV_MIGRATE_20260102_030405_0badf00d",
                    "disposable_marker=None",
                ),
            ],
        )

    def test_migration_validation_failure_drops_the_renamed_database_and_keeps_the_login(
        self,
    ):
        journal = _Journal(
            scalars={
                ("SELECT DB_ID(?)", "OSTV_MIGRATE_20260102_030405_0badf00d"): 9,
            },
            failures={"validate_environment": RuntimeError("validate")},
            creates_login=False,
        )
        with self.assertRaises(RuntimeError) as raised:
            self.migrate(journal)
        self.assertEqual(str(raised.exception), "validate")
        self.assertEqual(journal.events[:36], self.M_SUCCESS_EVENTS[:36])
        self.assertEqual(
            journal.events[36:],
            [
                ("validate_environment", "config", "run_backup=False"),
                (
                    "_drop_created_database",
                    "config",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                    "OSTVisualizer",
                    "disposable_marker=migration-aaaaaaaa-bbb...",
                ),
            ],
        )

    def test_migration_reports_the_operation_and_both_cleanup_failures_together(self):
        journal = _Journal(
            scalars={("SELECT DB_ID(?)", "OSTV_MIGRATE_20260102_030405_0badf00d"): 9},
            failures={
                "_configure_client": RuntimeError("client"),
                "_drop_created_database": RuntimeError("drop"),
                "_drop_created_client_login": RuntimeError("login"),
            },
        )
        with self.assertRaises(ExceptionGroup) as raised:
            self.migrate(journal)
        self.assertEqual(
            str(raised.exception),
            ("Migration and deterministic cleanup both failed. (3 sub-exceptions)"),
        )
        self.assertEqual(
            [str(error) for error in raised.exception.exceptions],
            ["client", "drop", "login"],
        )
        self.assertEqual(journal.events[:35], self.M_SUCCESS_EVENTS[:35])
        self.assertEqual(
            journal.events[35:],
            [
                (
                    "_configure_client",
                    "config",
                    "secret:OSTV_PROVISIONER@master",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                    "secret:OSTV_CLIENT@OSTVisualizer",
                    "migrating=True",
                    "rotate=False",
                ),
                (
                    "_drop_created_database",
                    "config",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                    "OSTVisualizer",
                    "disposable_marker=migration-aaaaaaaa-bbb...",
                ),
                (
                    "_drop_created_client_login",
                    "config",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                ),
            ],
        )

    def test_migration_without_a_validated_fingerprint_is_refused(self):
        journal = _Journal(
            scalars={("SELECT DB_ID(?)", "OSTV_MIGRATE_20260102_030405_0badf00d"): 9},
            results={"_fingerprint_connection": None},
        )
        with self.assertRaises(RuntimeError) as raised:
            self.migrate(journal)
        self.assertEqual(
            str(raised.exception), "Migration ended without a validated fingerprint."
        )
        self.assertEqual(journal.events[:16], self.M_SUCCESS_EVENTS[:16])
        self.assertEqual(
            journal.events[16:],
            [
                (
                    "_fingerprint_connection",
                    "OSTVisualizer",
                    "connection:OSTV_MIGRATE_20260102_030405_0badf00d",
                ),
                ("_require_matching_fingerprint", "None", "{'database_sha256': 'abc'}"),
                (
                    "_adopt_restored_database_identity",
                    "connection:OSTV_MIGRATE_20260102_030405_0badf00d",
                ),
                (
                    "_location",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                    "OSTV_MIGRATE_20260102_030405_0badf00d",
                ),
                ("inspect", "location", "unique-admin-secret"),
                ("validate", "inventory"),
                (
                    "_require_canonical",
                    "report",
                    "The adopted migration database is not ca...",
                ),
                (
                    "set_extended_property",
                    "cursor:OSTV_MIGRATE_20260102_030405_0badf00d",
                    "OSTVisualizerUbuntuDatabase",
                    "marker",
                ),
                ("close-cursor", "OSTV_MIGRATE_20260102_030405_0badf00d"),
                ("disconnect", "OSTV_MIGRATE_20260102_030405_0badf00d"),
                (
                    "connect",
                    "secret:OSTV_PROVISIONER@master",
                    "app=OSTV Migration Adoption",
                    "database=master",
                ),
                (
                    "_require_owned_server",
                    "connection:master",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                    "config",
                ),
                (
                    "_require_database_absent",
                    "connection:master",
                    "OSTVisualizer",
                    "The migration target appeared during val...",
                ),
                ("execute", "master", "ALTER DATABASE [OSTV_MIGRATE_20260102_03..."),
                ("close-cursor", "master"),
                ("execute", "master", "ALTER AUTHORIZATION ON DATABASE::[OSTVis..."),
                ("close-cursor", "master"),
                ("disconnect", "master"),
                ("read_secret", "client.json"),
                (
                    "_configure_client",
                    "config",
                    "secret:OSTV_PROVISIONER@master",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                    "secret:OSTV_CLIENT@OSTVisualizer",
                    "migrating=True",
                    "rotate=False",
                ),
                ("validate_environment", "config", "run_backup=False"),
                (
                    "connect",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                    "app=OSTV Migration Finalization",
                    "database=OSTVisualizer",
                ),
                (
                    "execute",
                    "OSTVisualizer",
                    "IF EXISTS (SELECT 1 FROM sys.extended_pr...",
                    "OSTVisualizerDisposableTestRun",
                    "OSTVisualizerDisposableTestRun",
                ),
                ("close-cursor", "OSTVisualizer"),
                ("disconnect", "OSTVisualizer"),
            ],
        )

    def test_migration_without_a_validation_report_is_refused(self):
        journal = _Journal(
            scalars={("SELECT DB_ID(?)", "OSTV_MIGRATE_20260102_030405_0badf00d"): 9},
            results={"validate_environment": None},
        )
        with self.assertRaises(RuntimeError) as raised:
            self.migrate(journal)
        self.assertEqual(
            str(raised.exception), "Migration ended without canonical validation."
        )
        self.assertEqual(journal.events, self.M_SUCCESS_EVENTS)

    def test_migration_requires_the_destructive_opt_in_before_touching_anything(self):
        journal = _Journal()
        with self.assertRaises(RuntimeError) as raised:
            self.migrate(journal, opt_in="restore-migration-Other")
        self.assertEqual(
            str(raised.exception),
            (
                "Set OSTV_CONFIRM_DESTRUCTIVE=restore-migration-OSTVisualizer "
                "for migration restore."
            ),
        )
        self.assertEqual(journal.events, [])

    def test_migration_refuses_a_source_marker_that_is_no_identifier(self):
        journal = _Journal()
        with self.assertRaises(ValueError):
            self.migrate(journal, marker_text="not an identifier")
        self.assertNotIn("connect", [event[0] for event in journal.events])

    def test_migration_refuses_an_unreadable_expected_fingerprint(self):
        journal = _Journal()
        with self.assertRaises(RuntimeError) as raised:
            self.migrate(journal, fingerprint_text="{broken")
        self.assertEqual(
            str(raised.exception), "The expected migration fingerprint is unreadable."
        )
        self.assertEqual(journal.events[:2], self.M_SUCCESS_EVENTS[:2])
        self.assertEqual(
            journal.events[2:],
            [
                (
                    "require_private_file",
                    "fingerprint.json",
                    "label=migration validation file",
                )
            ],
        )

    def test_provision_failure_on_an_existing_database_drops_only_the_new_login(self):
        journal = _Journal(
            scalars={
                (
                    "SELECT CASE WHEN DB_ID(?) IS NULL THEN 0 ELSE 1 END",
                    "OSTVisualizer",
                ): 1
            },
            failures={"_configure_client": RuntimeError("client")},
        )
        with self.assertRaises(RuntimeError) as raised:
            self.provision(journal)
        self.assertEqual(str(raised.exception), "client")
        self.assertEqual(
            journal.events,
            [
                ("read_secret", "admin.json"),
                ("read_secret", "client.json"),
                (
                    "verify_secret_matches",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                    "config",
                    "role=admin",
                ),
                (
                    "verify_secret_matches",
                    "secret:OSTV_CLIENT@OSTVisualizer",
                    "config",
                    "role=client",
                ),
                ("require_marker", "marker", "marker", "credential"),
                (
                    "connect",
                    "secret:OSTV_PROVISIONER@master",
                    "app=None",
                    "database=master",
                ),
                (
                    "_require_owned_server",
                    "connection:master",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                    "config",
                ),
                (
                    "scalar",
                    "connection:master",
                    "SELECT CASE WHEN DB_ID(?) IS NULL THEN 0...",
                    "OSTVisualizer",
                ),
                (
                    "connect",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                    "app=None",
                    "database=OSTVisualizer",
                ),
                ("database_marker", "connection:OSTVisualizer"),
                ("require_marker", "marker", "marker", "database"),
                ("disconnect", "OSTVisualizer"),
                ("disconnect", "master"),
                (
                    "connect",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                    "app=None",
                    "database=OSTVisualizer",
                ),
                (
                    "set_extended_property",
                    "cursor:OSTVisualizer",
                    "OSTVisualizerUbuntuDatabase",
                    "marker",
                ),
                ("close-cursor", "OSTVisualizer"),
                ("disconnect", "OSTVisualizer"),
                (
                    "_configure_client",
                    "config",
                    "secret:OSTV_PROVISIONER@master",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                    "secret:OSTV_CLIENT@OSTVisualizer",
                    "rotate=False",
                ),
                (
                    "_drop_created_client_login",
                    "config",
                    "secret:OSTV_PROVISIONER@OSTVisualizer",
                ),
            ],
        )


class _CreatorCursor:
    def __init__(self, exists, create_error):
        self._exists = exists
        self._create_error = create_error

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def execute(self, sql, *_parameters):
        if sql.startswith("CREATE DATABASE") and self._create_error is not None:
            raise self._create_error

    def fetchone(self):
        return (self._exists,)


class SqlAdminCreatedDatabaseOwnershipTests(unittest.TestCase):
    """The real database creator tells the tool that its own CREATE DATABASE
    worked; a database that is merely there afterwards is not the tool's."""

    def owned_after_a_failed_creation(self, *, exists=0, create_error=None):
        @contextlib.contextmanager
        def connection(_request, *, autocommit):
            del autocommit
            cursor = _CreatorCursor(exists, create_error)
            yield type("Lease", (), {"cursor": lambda _self: cursor})()

        @contextlib.contextmanager
        def connect(_secret_used, *, database):
            yield database

        manager = type("Manager", (), {"connection": staticmethod(connection)})
        progress = admin._ProvisionProgress()
        secret = _secret()
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(admin, "SqlConnectionManager", manager),
            patch.object(
                admin.SqlDatabaseCreator,
                "initialize_blank_database",
                side_effect=ValueError("schema"),
            ),
            patch.object(admin, "connect", connect),
            patch.object(admin, "_require_owned_server"),
            patch.object(admin, "scalar", return_value=5),
            self.assertRaises((RuntimeError, OSError)),
        ):
            admin._create_provisioned_database(
                _config(Path(folder)), secret, secret, progress
            )
        return progress.created

    def test_only_a_database_the_tool_created_is_its_own(self):
        self.assertIs(self.owned_after_a_failed_creation(exists=1), False)
        self.assertIs(
            self.owned_after_a_failed_creation(create_error=OSError("taken")), False
        )
        self.assertIs(self.owned_after_a_failed_creation(), True)


class _LoginServer:
    """The logins of one server; CREATE LOGIN fails for a name that exists."""

    def __init__(self, *, exists=False, appears_after_the_check=False):
        self.exists = exists
        self.appears = appears_after_the_check
        self.password = "somebody-else" if exists or self.appears else None
        self.statements = []

    def login_exists(self, _connection, _sql, _login):
        seen, self.exists = self.exists, self.exists or self.appears
        return int(seen)

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def cursor(self):
        return self

    def close(self):
        pass

    def execute(self, sql, *parameters):
        self.statements.append(sql)
        creates = "CREATE LOGIN" in sql
        if creates and "ALTER LOGIN" in sql:
            creates = not self.exists
        if creates and self.exists:
            raise _login_exists()
        if "LOGIN" in sql and "USER" not in sql.replace("SUSER", ""):
            self.exists, self.password = True, parameters[0]

    def nextset(self):
        return False


class SqlAdminConfigureClientLoginTests(unittest.TestCase):
    def configure(self, server, *, rotate=False):
        created = []
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(admin, "connect", lambda *_a, **_k: server),
            patch.object(admin, "scalar", server.login_exists),
            patch.object(admin, "_require_owned_server"),
            patch.object(admin, "apply_sql_client_permissions"),
            patch.object(admin, "require_sql_client_editability"),
        ):
            try:
                admin._configure_client(
                    _config(Path(folder)),
                    _secret(),
                    _secret(),
                    _secret(password=_NEW_CREDENTIAL),
                    rotate=rotate,
                    login_created=lambda: created.append(True),
                )
            except admin.pyodbc.Error:
                created.append("refused")
        return created

    def test_only_a_login_the_tool_created_is_reported_as_created(self):
        for rotate in (False, True):
            with self.subTest(rotate=rotate):
                server = _LoginServer()
                self.assertEqual(self.configure(server, rotate=rotate), [True])
                self.assertEqual(server.password, "new")

    def test_an_existing_login_is_not_reported_as_created(self):
        for rotate, password in ((False, "somebody-else"), (True, "new")):
            with self.subTest(rotate=rotate):
                server = _LoginServer(exists=True)
                self.assertEqual(self.configure(server, rotate=rotate), [])
                self.assertEqual(server.password, password)

    def test_a_login_created_meanwhile_keeps_its_password_and_is_not_ours(self):
        for rotate in (False, True):
            with self.subTest(rotate=rotate):
                server = _LoginServer(appears_after_the_check=True)
                self.assertEqual(self.configure(server, rotate=rotate), ["refused"])
                self.assertEqual(server.password, "somebody-else")


class _StepConnection:
    def __init__(self, steps):
        self.steps = steps

    def cursor(self):
        return self

    def execute(self, sql, *parameters):
        action = next(
            name
            for name in (
                "CREATE LOGIN",
                "ALTER LOGIN",
                "CREATE USER",
                "sp_addextendedproperty",
            )
            if name in sql
        )
        self.steps.append((action, *parameters))

    def nextset(self):
        return False

    def close(self):
        self.steps.append(("close",))


class SqlAdminConfigureClientStepTests(unittest.TestCase):
    """Which server, database and login every step of the client setup uses."""

    VERIFY = ("connect", "OSTV_CLIENT", "master", "OSTV Client Credential Ver")
    START: ClassVar[list] = [
        ("connect", "OSTV_PROVISIONER", "master", None),
        ("owned", "OSTV_PROVISIONER"),
        ("lookup", "SELECT CASE WHEN SUSER_ID(?)", "OSTV_CLIENT"),
    ]
    USER_AND_PERMISSIONS: ClassVar[list] = [
        ("connect", "OSTV_PROVISIONER", "OSTVisualizer", None),
        ("CREATE USER", *["OSTV_CLIENT"] * 5),
        ("permissions", "OSTV_CLIENT"),
        ("close",),
        ("connect", "OSTV_CLIENT", "OSTVisualizer", "OST Visualizer Permission "),
        ("editability",),
        ("close",),
    ]

    def setUp(self):
        self.steps = []
        self.refused = None

    @contextlib.contextmanager
    def connect(self, secret, *, database, app=None):
        self.steps.append(("connect", secret.username, database, app and app[:26]))
        if app is not None and "Credential" in app and self.refused is not None:
            raise self.refused
        yield _StepConnection(self.steps)

    def configure(self, *, exists, rotate):
        def lookup(_connection, sql, login):
            self.steps.append(("lookup", sql[:28], login))
            return "0x0A" if "SUSER_SID" in sql else int(exists)

        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(admin, "connect", self.connect),
            patch.object(admin, "scalar", lookup),
            patch.object(
                admin,
                "_require_owned_server",
                lambda _connection, secret, _config: self.steps.append(
                    ("owned", secret.username)
                ),
            ),
            patch.object(
                admin,
                "apply_sql_client_permissions",
                lambda _cursor, login: self.steps.append(("permissions", login)),
            ),
            patch.object(
                admin,
                "require_sql_client_editability",
                lambda _cursor: self.steps.append(("editability",)),
            ),
        ):
            admin._configure_client(
                _config(Path(folder)),
                _secret(database="master"),
                _secret(),
                _secret(username="OSTV_CLIENT", password=_NEW_CREDENTIAL),
                rotate=rotate,
            )

    def test_a_missing_login_is_created_and_then_gets_its_user_and_permissions(self):
        for rotate in (False, True):
            with self.subTest(rotate=rotate):
                self.steps.clear()
                self.configure(exists=False, rotate=rotate)
                self.assertEqual(
                    self.steps,
                    [
                        *self.START,
                        ("CREATE LOGIN", "new", "OSTV_CLIENT", "OSTVisualizer"),
                        ("lookup", "SELECT CONVERT(varchar(172),", "OSTV_CLIENT"),
                        (
                            "sp_addextendedproperty",
                            *["OSTVisualizerClientLogin"] * 2,
                            "marker:0x0A",
                            "OSTVisualizerClientLogin",
                            "marker:0x0A",
                        ),
                        ("close",),
                        *self.USER_AND_PERMISSIONS,
                    ],
                )

    def test_a_known_login_is_only_tried_with_the_stored_password(self):
        self.configure(exists=True, rotate=False)
        self.assertEqual(
            self.steps, [*self.START, self.VERIFY, *self.USER_AND_PERMISSIONS]
        )

    def test_a_rotation_changes_the_login_without_trying_the_new_password_first(self):
        self.configure(exists=True, rotate=True)
        self.assertEqual(
            self.steps,
            [
                *self.START,
                ("ALTER LOGIN", "new", "OSTV_CLIENT", "OSTV_CLIENT"),
                ("close",),
                *self.USER_AND_PERMISSIONS,
            ],
        )

    def test_a_stored_password_that_no_longer_works_stops_before_any_change(self):
        self.refused = admin.pyodbc.InterfaceError("28000", "login failed")
        with self.assertRaises(RuntimeError) as raised:
            self.configure(exists=True, rotate=False)
        self.assertIs(raised.exception.__cause__, self.refused)
        self.assertEqual(
            str(raised.exception),
            str(admin.stored_client_credential_no_longer_authenticates()),
        )
        self.assertEqual(self.steps, [*self.START, self.VERIFY])


class _ClientLoginServer:
    """One server with its logins and the properties of its master database."""

    ADMIN = "OSTV_PROVISIONER"
    CLIENT = "OSTV_CLIENT"

    def __init__(self):
        self.logins = {}
        self.properties = {
            common.DEPLOYMENT_PROPERTY: "marker",
            common.DEPLOYMENT_KIND_PROPERTY: "container:ostv-sql-test",
        }
        self.sids = 0
        self.changes = []
        self.tried = []
        self.statements = []
        self.connection_error = None
        self.user_exists = True
        self.late = None

    def add_login(self, password):
        self.sids += 1
        self.logins[self.CLIENT] = {"password": password, "sid": f"0x{self.sids:032X}"}

    @contextlib.contextmanager
    def connect(self, secret, *, database, app=None):
        del app
        if database not in {"master", "OSTVisualizer"}:
            raise _no_such_database()
        if secret.username == self.CLIENT:
            self.tried.append((database, len(self.changes)))
            if self.connection_error is not None:
                raise self.connection_error
            if self.logins[self.CLIENT]["password"] != secret.password:
                raise _login_refused()
            if database != "master" and not self.user_exists:
                raise _no_such_database()
        yield _ClientLoginConnection(self, database)


class _ClientLoginConnection:
    def __init__(self, server, database):
        self.server = server
        self.database = database
        self.row = None
        self._late = None

    def cursor(self):
        return self

    def close(self):
        pass

    def fetchone(self):
        return (self.row,)

    def nextset(self):
        return _next_result(self)

    def execute(self, sql, *parameters):
        server = self.server
        server.statements.append((sql, parameters))
        self._late = server.late if "ALTER LOGIN" in sql else None
        if "extendedproperty" in sql and self.database == "master":
            server.properties[parameters[0]] = parameters[2]
        elif "CREATE LOGIN" in sql:
            server.add_login(parameters[0])
            server.changes.append("CREATE LOGIN")
        elif "ALTER LOGIN" in sql:
            server.logins[server.CLIENT]["password"] = parameters[0]
            server.changes.append("ALTER LOGIN")
        elif "CREATE USER" in sql:
            server.user_exists = True
        elif "extended_properties" in sql:
            self.row = server.properties.get(parameters[0])
        elif "SUSER_SID" in sql:
            self.row = server.logins[parameters[0]]["sid"]
        elif "SUSER_ID" in sql:
            self.row = int(parameters[0] in server.logins)


class SqlAdminMigrationClientLoginTests(unittest.TestCase):
    """A migration tries the stored password first and changes an existing login
    only when this deployment created it or the owner confirms."""

    CONFIRMATION = "OSTV_CONFIRM_CLIENT_LOGIN_CHANGE"
    STORED = "stored-credential"
    OTHER = "somebody-elses-credential"

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.config = _config(Path(folder.name))
        self.server = _ClientLoginServer()

    def configure(
        self,
        *,
        migrating=True,
        rotate=False,
        confirmation=None,
        password=STORED,
        login_created=None,
    ):
        environment = {} if confirmation is None else {self.CONFIRMATION: confirmation}
        with (
            patch.dict(os.environ, environment),
            patch.object(admin, "connect", self.server.connect),
            patch.object(admin, "apply_sql_client_permissions"),
            patch.object(admin, "require_sql_client_editability"),
        ):
            if confirmation is None:
                os.environ.pop(self.CONFIRMATION, None)
            admin._configure_client(
                self.config,
                _secret(database="master"),
                _secret(),
                _secret(username="OSTV_CLIENT", password=password),
                rotate=rotate,
                migrating=migrating,
                login_created=login_created,
            )

    def batch(self, text):
        [batch] = [batch for batch in self.server.statements if text in batch[0]]
        return built_statements(*batch)

    def login_password(self):
        return self.server.logins["OSTV_CLIENT"]["password"]

    def assert_refused(self, **options):
        changes = list(self.server.changes)
        with self.assertRaises(RuntimeError) as raised:
            self.configure(**options)
        self.assertEqual(
            str(raised.exception),
            str(
                admin.existing_client_login_is_not_ours(
                    "OSTV_CLIENT", "change-client-login-OSTV_CLIENT"
                )
            ),
        )
        self.assertEqual(self.server.changes, changes)
        self.assertEqual(self.login_password(), self.OTHER)
        return raised.exception

    def test_a_login_that_accepts_the_stored_password_is_not_changed(self):
        self.server.add_login(self.STORED)
        properties = dict(self.server.properties)
        self.configure()
        self.assertEqual(self.server.changes, [])
        self.assertEqual(self.server.properties, properties)

    def test_the_password_is_tried_where_every_login_may_connect(self):
        self.server.add_login(self.STORED)
        self.configure()
        self.assertEqual(self.server.tried[0], ("master", 0))

    def test_an_unmarked_login_is_not_changed_without_a_confirmation(self):
        self.server.add_login(self.OTHER)
        for confirmation in (
            None,
            "",
            "yes",
            "change-client-login-",
            "change-client-login-OSTV_OTHER",
            "change-client-login-OSTV_CLIENT2",
            "change-client-login-ostv_client",
            " change-client-login-OSTV_CLIENT",
        ):
            with self.subTest(confirmation=confirmation):
                self.assert_refused(confirmation=confirmation)

    def test_an_unmarked_login_gets_the_stored_password_after_a_confirmation(self):
        self.server.add_login(self.OTHER)
        properties = dict(self.server.properties)
        self.configure(confirmation="change-client-login-OSTV_CLIENT")
        self.assertEqual(self.login_password(), self.STORED)
        self.assertEqual(self.server.tried[0], ("master", 0))
        self.assertEqual(self.server.properties, properties)

    def test_a_login_this_deployment_created_gets_the_stored_password(self):
        for migrating in (False, True):
            with self.subTest(created_by_a_migration=migrating):
                self.server = _ClientLoginServer()
                self.configure(migrating=migrating)
                self.server.logins["OSTV_CLIENT"]["password"] = self.OTHER
                self.configure()
                self.assertEqual(self.login_password(), self.STORED)
                self.assertEqual(self.server.changes, ["CREATE LOGIN", "ALTER LOGIN"])

    def test_a_login_recreated_by_somebody_else_does_not_inherit_the_marker(self):
        self.configure()
        self.server.add_login(self.OTHER)
        self.assert_refused()

    def test_a_marker_of_another_deployment_does_not_allow_a_change(self):
        self.configure()
        self.server.logins["OSTV_CLIENT"]["password"] = self.OTHER
        name = common.CLIENT_LOGIN_PROPERTY
        self.server.properties[name] = "x" + self.server.properties[name]
        self.assert_refused()

    def test_no_other_error_is_taken_for_a_wrong_password(self):
        self.configure()
        for error in (
            admin.pyodbc.OperationalError("08001", "server not found"),
            admin.pyodbc.OperationalError("HYT00", "Login timeout expired"),
            admin.pyodbc.InterfaceError("IM002", "Data source name not found"),
            admin.pyodbc.ProgrammingError(
                "42000", "Cannot open database. (4060); [28000] Login failed. (18456)"
            ),
        ):
            for migrating in (True, False):
                with self.subTest(state=error.args[0], migrating=migrating):
                    self.server.connection_error = error
                    with self.assertRaises(admin.pyodbc.Error) as raised:
                        self.configure(
                            migrating=migrating,
                            confirmation="change-client-login-OSTV_CLIENT",
                        )
                    self.assertIs(raised.exception, error)
                    self.assertEqual(self.server.changes, ["CREATE LOGIN"])

    def test_a_late_error_of_a_password_change_is_not_taken_for_a_success(self):
        self.configure()
        self.server.late = RuntimeError("cannot enable the login")
        with self.assertRaisesRegex(RuntimeError, "^cannot enable the login$"):
            self.configure(rotate=True, migrating=False)

    def repair(self):
        self.server.properties[common.DATABASE_PROPERTY] = "marker"
        secrets = {
            "admin.json": _secret(),
            "client.json": _secret(username="OSTV_CLIENT", password=self.STORED),
        }
        with (
            patch.object(admin, "connect", self.server.connect),
            patch.object(admin, "read_secret", lambda path: secrets[path.name]),
            patch.object(admin, "apply_sql_client_permissions"),
            patch.object(admin, "require_sql_client_editability"),
            patch.object(admin, "validate_environment"),
        ):
            return admin.repair_permissions(self.config)

    def test_a_repair_brings_back_a_missing_database_user(self):
        self.server.add_login(self.STORED)
        self.server.user_exists = False
        self.assertEqual(self.repair()["status"], "permissions-repaired")
        self.assertTrue(self.server.user_exists)
        self.assertEqual(self.server.changes, [])

    def test_only_a_wrong_password_advises_a_repair_to_rotate(self):
        self.server.add_login(self.OTHER)
        self.server.user_exists = False
        with self.assertRaises(RuntimeError) as raised:
            self.repair()
        self.assertEqual(
            str(raised.exception),
            str(admin.stored_client_credential_no_longer_authenticates()),
        )
        self.assertEqual(raised.exception.__cause__.args[0], "28000")
        self.assertEqual(self.server.changes, [])
        self.assertFalse(self.server.user_exists)

    def test_a_created_login_is_noted_before_its_marker_is_written(self):
        noted = []
        with (
            patch.object(
                admin, "set_extended_property", side_effect=RuntimeError("marker")
            ),
            self.assertRaisesRegex(RuntimeError, "^marker$"),
        ):
            self.configure(login_created=lambda: noted.append(True))
        self.assertEqual(noted, [True])

    def test_the_client_login_statements_quote_name_and_password(self):
        for password in HOSTILE_PASSWORDS:
            with self.subTest(password=password):
                quoted = password.replace("'", "''")
                self.server = _ClientLoginServer()
                self.configure(password=password)
                self.assertEqual(
                    self.batch("CREATE LOGIN"),
                    [
                        (
                            f"CREATE LOGIN [OSTV_CLIENT] WITH PASSWORD='{quoted}', "
                            "CHECK_POLICY=ON, CHECK_EXPIRATION=OFF, "
                            "DEFAULT_DATABASE=[OSTVisualizer]"
                        ),
                    ],
                )
                self.configure(password=password, rotate=True, migrating=False)
                self.assertEqual(
                    self.batch("ALTER LOGIN"),
                    [
                        f"ALTER LOGIN [OSTV_CLIENT] WITH PASSWORD='{quoted}'",
                        "ALTER LOGIN [OSTV_CLIENT] ENABLE",
                    ],
                )

    def test_the_database_user_is_created_or_mapped_again(self):
        self.configure()
        self.assertEqual(
            self.batch("CREATE USER"),
            [
                (
                    "CREATE USER [OSTV_CLIENT] FOR LOGIN [OSTV_CLIENT] "
                    "WITH DEFAULT_SCHEMA=[dbo]"
                ),
                "ALTER USER [OSTV_CLIENT] WITH LOGIN = [OSTV_CLIENT]",
            ],
        )

    def test_the_marker_of_the_login_is_read_in_full(self):
        self.server.add_login(self.OTHER)
        self.assert_refused()
        [size] = [
            int(re.search(r"nvarchar\((\d+)\), value", sql)[1])
            for sql, parameters in self.server.statements
            if parameters == (common.CLIENT_LOGIN_PROPERTY,)
        ]
        longest = f"{uuid.uuid4()}:0x" + "0" * 170
        self.assertGreaterEqual(size, len(longest))

    def test_no_password_reaches_the_refusal_its_traceback_or_the_output(self):
        self.server.add_login(self.OTHER)
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            refusal = self.assert_refused()
        text = output.getvalue() + "".join(
            traceback.TracebackException.from_exception(
                refusal, capture_locals=True
            ).format()
        )
        self.assertIn("ConnectionSecret(<redacted>)", text)
        self.assertNotIn(self.STORED, text)
        self.assertNotIn(ADMIN_CREDENTIAL, text)


class SqlAdminPasswordRotationTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name).resolve()
        self.root = root
        self.config = _config(root)
        self.client_path = self.config.secrets_directory / "client.json"
        self.on_server = "old-password"
        self.server_failures = []
        self.logins = _ClientLoginServer()
        self.logins.add_login(self.on_server)
        self.mark_login()
        self.configure_client = admin._configure_client
        self.config.secrets_directory.mkdir(parents=True)
        for patcher in (
            patch.object(common, "PRIVATE_STATE_ROOT", root),
            patch.object(common, "require_private_file", lambda *_a, **_k: None),
            windows_safe_replace(),
            patch.object(admin, "_configure_client", self.configure),
            patch.object(admin, "_password", lambda: "new-password"),
            patch.object(admin, "connect", self.logins.connect),
            patch.object(admin, "apply_sql_client_permissions"),
            patch.object(admin, "require_sql_client_editability"),
            patch.dict(os.environ),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        os.environ.pop("OSTV_CONFIRM_CLIENT_LOGIN_CHANGE", None)
        common.write_secret(self.config.secrets_directory / "admin.json", _secret())
        common.write_secret(
            self.client_path,
            _secret(username="OSTV_CLIENT", password=self.on_server),
        )

    def mark_login(self):
        sid = self.logins.logins["OSTV_CLIENT"]["sid"]
        self.logins.properties[common.CLIENT_LOGIN_PROPERTY] = f"marker:{sid}"

    def rotate_on_the_server(self):
        with patch.object(admin, "_configure_client", self.configure_client):
            result = admin.rotate_client_password(self.config)
        self.on_server = self.logins.logins["OSTV_CLIENT"]["password"]
        return result

    def configure(self, _config, admin_master, _admin, client, *, rotate):
        self.assertTrue(rotate)
        self.assertEqual(admin_master.database, "master")
        self.on_server = client.password
        if self.server_failures:
            raise self.server_failures.pop(0)

    def assert_both_sides_have(self, password):
        stored = json.loads(self.client_path.read_text(encoding="utf-8"))
        self.assertEqual((self.on_server, stored["password"]), (password,) * 2)
        self.assertEqual(
            sorted(path.name for path in self.config.secrets_directory.iterdir()),
            ["admin.json", "client.json"],
        )

    def test_a_rotation_gives_the_server_and_the_file_the_new_password(self):
        result = admin.rotate_client_password(self.config)
        self.assertEqual(result["status"], "client-password-rotated")
        self.assertIs(result["client_verified"], True)
        self.assertIs(result["secret_printed"], False)
        self.assertNotIn("new-password", json.dumps(result))
        self.assert_both_sides_have("new-password")

    def test_a_login_this_deployment_created_gets_the_new_password(self):
        self.rotate_on_the_server()
        self.assertEqual(self.logins.changes, ["ALTER LOGIN"])
        self.assert_both_sides_have("new-password")

    def test_a_login_that_is_not_ours_keeps_its_password_without_a_confirmation(self):
        marker = self.logins.properties.pop(common.CLIENT_LOGIN_PROPERTY)
        for recorded in (None, f"x{marker}", f"{marker}0"):
            for confirmation in (
                "",
                "yes",
                "change-client-login-OSTV_OTHER",
                "change-client-login-ostv_client",
            ):
                with (
                    self.subTest(recorded=recorded, confirmation=confirmation),
                    patch.dict(
                        self.logins.properties,
                        {common.CLIENT_LOGIN_PROPERTY: recorded},
                    ),
                    patch.dict(
                        os.environ,
                        {"OSTV_CONFIRM_CLIENT_LOGIN_CHANGE": confirmation},
                    ),
                    patch.object(admin, "_password") as generate,
                ):
                    with self.assertRaises(RuntimeError) as raised:
                        self.rotate_on_the_server()
                    self.assertEqual(
                        str(raised.exception),
                        str(
                            admin.client_login_password_was_not_changed(
                                "OSTV_CLIENT", "change-client-login-OSTV_CLIENT"
                            )
                        ),
                    )
                    generate.assert_not_called()
                    self.assertEqual(self.logins.changes, [])
                    self.assert_both_sides_have("old-password")

    def test_a_confirmed_rotation_changes_a_login_that_is_not_ours(self):
        del self.logins.properties[common.CLIENT_LOGIN_PROPERTY]
        os.environ["OSTV_CONFIRM_CLIENT_LOGIN_CHANGE"] = (
            "change-client-login-OSTV_CLIENT"
        )
        self.rotate_on_the_server()
        self.assertEqual(self.logins.changes, ["ALTER LOGIN"])
        self.assert_both_sides_have("new-password")

    def test_a_rotation_creates_a_login_that_is_gone(self):
        self.logins.logins.clear()
        self.rotate_on_the_server()
        self.assertEqual(self.logins.changes, ["CREATE LOGIN"])
        self.assert_both_sides_have("new-password")

    def test_a_rotation_on_a_server_that_is_not_ours_changes_nothing(self):
        self.logins.properties[common.DEPLOYMENT_PROPERTY] = "foreign"
        with (
            patch.object(admin, "_password") as generate,
            self.assertRaisesRegex(RuntimeError, "ownership marker"),
        ):
            self.rotate_on_the_server()
        generate.assert_not_called()
        self.assertEqual(self.logins.changes, [])
        self.assert_both_sides_have("old-password")

    def test_a_refused_rotation_leaves_the_old_password_on_both_sides(self):
        self.server_failures = [RuntimeError("server")]
        with self.assertRaisesRegex(RuntimeError, "^server$"):
            admin.rotate_client_password(self.config)
        self.assert_both_sides_have("old-password")

    def test_an_abandoned_new_password_is_hidden_in_the_error_text(self):
        def refuse(_config, _admin_master, _admin, client, *, rotate):
            del rotate
            if client.password != self.on_server:
                raise _connection_failed(client.password)

        generated = []

        def generate():
            generated.append(_GENERATE_PASSWORD())
            return generated[-1]

        with (
            patch.object(admin, "PRIVATE_STATE_ROOT", self.root),
            patch.object(admin, "_password", generate),
            patch.object(admin, "_configure_client", refuse),
            self.assertRaises(RuntimeError) as raised,
        ):
            admin.rotate_client_password(self.config)
        [password] = generated
        self.assertIn(password, str(raised.exception))
        for shown in (password, password[:40]):
            with patch.object(admin, "PRIVATE_STATE_ROOT", self.root):
                text = admin._redacted_error(_connection_failed(shown))
            self.assertEqual(text, "RuntimeError: connection failed with <redacted>")

    def test_a_file_that_cannot_be_replaced_puts_the_old_password_back(self):
        replace = os.replace

        def refuse_the_new_file(source, target):
            if Path(target) == self.client_path:
                raise _file_in_use()
            replace(source, target)

        with (
            patch.object(admin.os, "replace", refuse_the_new_file),
            self.assertRaisesRegex(PermissionError, "in use"),
        ):
            admin.rotate_client_password(self.config)
        self.assert_both_sides_have("old-password")

    def test_a_permission_change_refused_on_the_new_file_leaves_both_sides_alike(self):
        restrict = os.chmod

        def chmod(path, mode, **kwargs):
            if Path(path) == self.client_path:
                raise _file_in_use()
            restrict(path, mode, **kwargs)

        with patch.object(admin.os, "chmod", chmod):
            admin.rotate_client_password(self.config)
        self.assert_both_sides_have("new-password")

    def test_a_failed_rollback_reports_both_failures(self):
        self.server_failures = [RuntimeError("rotate"), RuntimeError("rollback")]
        with self.assertRaises(ExceptionGroup) as raised:
            admin.rotate_client_password(self.config)
        self.assertEqual(
            [str(error) for error in raised.exception.exceptions],
            ["rotate", "rollback"],
        )


class _CleanupServer:
    """Databases with their disposable marker, and the client login."""

    def __init__(self, databases, *, login=True, sessions=0):
        self.databases = dict(databases)
        self.login = login
        self.sessions = sessions
        self.late = None
        self.connected = []
        self.statements = []

    @contextlib.contextmanager
    def connect(self, _secret_used, *, database, app=None):
        del app
        self.connected.append(database)
        yield _CleanupConnection(self, database)


class _CleanupConnection:
    def __init__(self, server, database):
        self.server = server
        self.database = database
        self.row = None
        self._late = None

    def cursor(self):
        return self

    def close(self):
        pass

    def fetchone(self):
        return (self.row,)

    def nextset(self):
        return _next_result(self)

    def execute(self, sql, *parameters):
        server = self.server
        self._late = server.late if "DROP DATABASE" in sql else None
        if sql.startswith("SELECT DB_ID"):
            self.row = 7 if parameters[0] in server.databases else None
        elif sql.startswith("SELECT SUSER_ID"):
            self.row = 9 if server.login else None
        elif "dm_exec_sessions" in sql:
            self.row = server.sessions
        elif "extended_properties" in sql:
            self.row = server.databases[self.database]
        else:
            server.statements.append((self.database, sql, *parameters))


class SqlAdminCleanupTargetTests(unittest.TestCase):
    """A cleanup drops exactly what the operation created and nothing else."""

    STAGING = "OSTV_MIGRATE_20260102_030405_0badf00d"

    def run_cleanup(self, server, operation, *args, **kwargs):
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(admin, "connect", server.connect),
            patch.object(admin, "_require_owned_server") as owned,
        ):
            self.owned = owned
            operation(_config(Path(folder)), _secret(), *args, **kwargs)

    def drop(self, server, target, **kwargs):
        self.run_cleanup(server, admin._drop_created_database, target, **kwargs)

    def dropped(self, name):
        return [
            (
                "master",
                (
                    f"ALTER DATABASE [{name}] SET SINGLE_USER "
                    f"WITH ROLLBACK IMMEDIATE; DROP DATABASE [{name}]"
                ),
            )
        ]

    def test_an_unmarked_database_needs_a_temporary_name(self):
        for target in (
            "OSTVisualizer",
            "Customers",
            "OSTV_MIGRATE_20260102_030405_0badf00d_x",
            "OSTV_MIGRATE_2026_030405_0badf00d",
            "XOSTV_RESTORE_20260102_030405_0badf00d",
        ):
            with self.subTest(target=target):
                server = _CleanupServer({target: None})
                with self.assertRaisesRegex(RuntimeError, "unmarked cleanup"):
                    self.drop(server, target, disposable_marker=None)
                self.assertEqual(server.connected, [])

    def test_an_unmarked_temporary_database_is_dropped(self):
        for target in (self.STAGING, self.STAGING.replace("MIGRATE", "RESTORE")):
            with self.subTest(target=target):
                server = _CleanupServer({target: None})
                self.drop(server, target, disposable_marker=None)
                self.assertEqual(server.statements, self.dropped(target))
                self.owned.assert_called_once()

    def test_a_drop_that_fails_late_is_reported(self):
        server = _CleanupServer({self.STAGING: None})
        server.late = RuntimeError("still in use")
        with self.assertRaisesRegex(RuntimeError, "^still in use$"):
            self.drop(server, self.STAGING, disposable_marker=None)

    def test_only_the_configured_name_may_be_allowed_without_a_marker(self):
        server = _CleanupServer({"OSTVisualizer": None, "Customers": None})
        options = {"disposable_marker": None, "allow_configured_name": True}
        with self.assertRaisesRegex(RuntimeError, "unmarked cleanup"):
            self.drop(server, "Customers", **options)
        self.assertEqual(server.connected, [])
        self.drop(server, "OSTVisualizer", **options)
        self.assertEqual(server.statements, self.dropped("OSTVisualizer"))

    def test_a_marked_database_is_dropped_only_with_its_own_marker(self):
        for found in (None, "", "migration-other"):
            with self.subTest(found=found):
                server = _CleanupServer({"OSTVisualizer": found})
                with self.assertRaisesRegex(RuntimeError, "ownership marker"):
                    self.drop(server, "OSTVisualizer", disposable_marker="migration-1")
                self.assertEqual(server.statements, [])
        server = _CleanupServer({"OSTVisualizer": "migration-1"})
        self.drop(server, "OSTVisualizer", disposable_marker="migration-1")
        self.assertEqual(server.statements, self.dropped("OSTVisualizer"))

    def test_a_missing_or_used_database_is_left_alone(self):
        server = _CleanupServer({})
        self.drop(server, self.STAGING, disposable_marker="migration-1")
        self.assertEqual(server.statements, [])
        server = _CleanupServer({self.STAGING: None}, sessions=1)
        with self.assertRaisesRegex(RuntimeError, "sessions are active"):
            self.drop(server, self.STAGING, disposable_marker=None)
        self.assertEqual(server.statements, [])

    def test_only_the_configured_client_login_is_dropped(self):
        server = _CleanupServer({})
        self.run_cleanup(server, admin._drop_created_client_login)
        self.owned.assert_called_once()
        self.assertEqual(
            server.statements,
            [
                (
                    "master",
                    (
                        "DECLARE @sql nvarchar(max)=N'DROP LOGIN ' + QUOTENAME(?); "
                        "EXEC(@sql);"
                    ),
                    "OSTV_CLIENT",
                )
            ],
        )
        server = _CleanupServer({}, login=False)
        self.run_cleanup(server, admin._drop_created_client_login)
        self.assertEqual(server.statements, [])

    def test_the_staging_database_is_renamed_and_given_to_the_administrator(self):
        server = _CleanupServer({self.STAGING: None})
        progress = admin._MigrationProgress(current_name=self.STAGING)
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(admin, "connect", server.connect),
            patch.object(admin, "_require_owned_server"),
        ):
            admin._adopt_migration_staging(
                _config(Path(folder)), _secret(), _secret(), progress
            )
        self.assertEqual(
            server.statements,
            [
                (
                    "master",
                    f"ALTER DATABASE [{self.STAGING}] MODIFY NAME = [OSTVisualizer]",
                ),
                (
                    "master",
                    (
                        "ALTER AUTHORIZATION ON DATABASE::[OSTVisualizer] "
                        "TO [OSTV_PROVISIONER]"
                    ),
                ),
            ],
        )
        self.assertEqual(progress.current_name, "OSTVisualizer")


class _ContainerServer:
    """A server that carries out the drops, backups and restores it is sent.

    Databases are the extended properties by name; everything else is a journal."""

    NAMES = re.compile(r"DROP DATABASE \[(\w+)\]")

    def __init__(self, config):
        self.config = config
        deployment = {
            common.DEPLOYMENT_PROPERTY: "marker",
            common.DEPLOYMENT_KIND_PROPERTY: "container:ostv-sql-test",
            common.CLIENT_LOGIN_PROPERTY: "marker:0x0A",
        }
        owned = {common.DATABASE_PROPERTY: "marker"}
        self.databases = {
            "master": deployment,
            "OSTVisualizer": owned,
            "Customers": {},
        }
        self.logins = {"OSTV_CLIENT", "SOMEBODY"}
        self.sessions = {}
        self.backup_text = "backup"
        self.restored = dict(owned)
        self.failures = {}
        self.journal = []
        self.statements = []
        self.timeouts = []
        self.unread = 0
        self.rows = {}

    @contextlib.contextmanager
    def connect(self, secret, *, database, app=None):
        del app
        if database not in self.databases:
            raise _no_such_database()
        yield _ContainerConnection(self, database, secret.username)

    def did(self, action, name):
        failure = self.failures.get(action)
        if failure is not None:
            raise failure
        self.journal.append((action, name))


class _ContainerConnection:
    def __init__(self, server, database, username):
        self.server = server
        self.database = database
        self.username = username
        self.found = []
        self._late = None

    @property
    def timeout(self):
        return self.server.timeouts[-1]

    @timeout.setter
    def timeout(self, value):
        self.server.timeouts.append(value)

    def cursor(self):
        return self

    def close(self):
        pass

    def fetchone(self):
        return self.found[0]

    def fetchall(self):
        return self.found

    def nextset(self):
        self.server.unread -= 1
        return _next_result(self) or self.server.unread > 0

    def execute(self, sql, *parameters):
        server = self.server
        server.statements.append((sql, *parameters))
        self.found = []
        dropped = server.NAMES.findall(sql)
        for start, rows in server.rows.items():
            if sql.startswith(start):
                self.found = rows
                server.journal.append(("read", self.database, *parameters))
                return
        if sql.startswith("SELECT DB_ID"):
            self.found = [(7 if parameters[0] in server.databases else None,)]
        elif "SUSER_SID" in sql:
            self.found = [("0x0A" if parameters[0] in server.logins else None,)]
        elif sql.startswith("SELECT CASE WHEN SUSER_ID"):
            self.found = [(int(parameters[0] in server.logins),)]
        elif "dm_exec_sessions" in sql:
            self.found = [(server.sessions.get(parameters[0], 0),)]
        elif sql.startswith("SELECT CONVERT(nvarchar("):
            self.found = [(server.databases[self.database].get(parameters[0]),)]
        elif sql.startswith("SELECT name FROM sys.databases"):
            self.found = [
                (name,) for name in server.databases if name.startswith("OSTV_RESTORE_")
            ]
        elif "extendedproperty" in sql:
            server.did("mark", self.database)
            server.databases[self.database][parameters[0]] = parameters[2]
        elif dropped:
            [name] = dropped
            self._late = server.failures.get("drop database")
            if self._late is None:
                server.did("drop database", name)
                del server.databases[name]
        elif "DROP LOGIN" in sql:
            server.did("drop login", parameters[0])
            server.logins.discard(parameters[0])
        elif "BACKUP DATABASE" in sql:
            self.back_up(sql, *parameters)
        elif "FILELISTONLY" in sql:
            self.found = [("data", "", "D"), ("log", "", "L")]
        elif "RESTORE DATABASE" in sql:
            name = re.search(r"RESTORE DATABASE \[(\w+)\]", sql)[1]
            server.databases[name] = dict(server.restored)
            server.did("restore", name)

    def back_up(self, sql, path):
        server = self.server
        server.did("backup", re.search(r"BACKUP DATABASE \[(\w+)\]", sql)[1])
        server.unread = 3
        if server.backup_text is not None:
            name = Path(path).name
            (server.config.backup_host_directory / name).write_text(
                server.backup_text, encoding="utf-8"
            )


class _ContainerServerTests(unittest.TestCase):
    STAMP = "20260102_030405_0badf00d"
    TARGET = f"OSTV_RESTORE_{STAMP}"

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.config = _config(Path(folder.name).resolve())
        self.server = _ContainerServer(self.config)
        self.report = SimpleNamespace(is_valid=True, user_message="no table")

        def secret(path):
            users = {"admin": "OSTV_PROVISIONER", "client": "OSTV_CLIENT"}
            return _secret(username=users[path.stem])

        for name, value in (
            ("connect", self.server.connect),
            ("read_secret", secret),
            ("datetime", _FixedClock),
            ("SqlSchemaInspector", lambda: SimpleNamespace(inspect=self.inspect)),
            (
                "SqlSchemaValidator",
                lambda _schema: SimpleNamespace(validate=lambda _found: self.report),
            ),
            ("_adopt_restored_database_identity", self.adopt),
        ):
            self.patch(admin, name, value)
        self.patch(
            admin.secrets, "token_hex", lambda size: ("0badf00d" * size)[: size * 2]
        )

    def patch(self, target, name, value):
        patcher = patch.object(target, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def inspect(self, location, _password):
        self.server.did("inspect", location.database)

    def adopt(self, connection):
        self.server.did("adopt", connection.database)

    def opt_in(self, value):
        patcher = patch.dict(os.environ, {"OSTV_CONFIRM_DESTRUCTIVE": value})
        patcher.start()
        self.addCleanup(patcher.stop)

    @staticmethod
    def drop_statement(name):
        return (
            (
                f"ALTER DATABASE [{name}] SET SINGLE_USER "
                f"WITH ROLLBACK IMMEDIATE; DROP DATABASE [{name}]"
            ),
        )

    def backups(self):
        folder = self.config.backup_host_directory
        return [path.name for path in folder.iterdir()] if folder.exists() else []

    def refuse(self, operation, message, *args, error=RuntimeError):
        with self.assertRaisesRegex(error, message):
            operation(self.config, *args)


class SqlAdminUninstallTests(_ContainerServerTests):
    BACKUP = "OSTVisualizer_pre-uninstall_20260102T030405Z.bak"

    def setUp(self):
        super().setUp()
        self.confirm_login("")

    def confirm_login(self, value):
        patcher = patch.dict(os.environ, {"OSTV_CONFIRM_CLIENT_LOGIN_CHANGE": value})
        patcher.start()
        self.addCleanup(patcher.stop)

    def assert_nothing_is_removed(self, message):
        self.refuse(admin.uninstall_database, message)
        self.assertIn("OSTVisualizer", self.server.databases)
        self.assertIn("OSTV_CLIENT", self.server.logins)

    def test_only_the_owned_database_and_the_client_login_go_after_a_backup(self):
        self.opt_in("uninstall-OSTVisualizer")
        self.assertEqual(
            admin.uninstall_database(self.config),
            {
                "status": "owned-database-removed",
                "recovery_backup": str(self.config.backup_host_directory / self.BACKUP),
                "client_login": "The SQL login OSTV_CLIENT was removed.",
                "sql_package_removed": False,
            },
        )
        self.assertEqual(
            self.server.journal,
            [
                ("backup", "OSTVisualizer"),
                ("drop database", "OSTVisualizer"),
                ("drop login", "OSTV_CLIENT"),
            ],
        )
        self.assertEqual(set(self.server.databases), {"master", "Customers"})
        self.assertEqual(self.server.logins, {"SOMEBODY"})
        self.assertIn(self.drop_statement("OSTVisualizer"), self.server.statements)
        self.assertEqual(self.backups(), [self.BACKUP])

    def test_a_client_login_that_is_not_ours_stays_and_is_named(self):
        self.opt_in("uninstall-OSTVisualizer")
        databases = dict(self.server.databases)
        for recorded in (None, "marker:0x0B", "foreign:0x0A"):
            for confirmation in ("", "yes", "change-client-login-SOMEBODY"):
                with self.subTest(recorded=recorded, confirmation=confirmation):
                    self.server.databases = dict(databases)
                    self.server.journal.clear()
                    self.confirm_login(confirmation)
                    with patch.dict(
                        databases["master"], {common.CLIENT_LOGIN_PROPERTY: recorded}
                    ):
                        result = admin.uninstall_database(self.config)
                    self.assertEqual(
                        result["client_login"],
                        (
                            "The SQL login OSTV_CLIENT was kept because it is not "
                            "marked as created by this deployment."
                        ),
                    )
                    self.assertEqual(result["status"], "owned-database-removed")
                    self.assertEqual(self.server.logins, {"OSTV_CLIENT", "SOMEBODY"})
                    self.assertNotIn("OSTVisualizer", self.server.databases)

    def test_a_confirmed_uninstall_removes_a_client_login_that_is_not_ours(self):
        self.opt_in("uninstall-OSTVisualizer")
        self.confirm_login("change-client-login-OSTV_CLIENT")
        del self.server.databases["master"][common.CLIENT_LOGIN_PROPERTY]
        result = admin.uninstall_database(self.config)
        self.assertEqual(
            result["client_login"], "The SQL login OSTV_CLIENT was removed."
        )
        self.assertEqual(self.server.logins, {"SOMEBODY"})

    def test_an_uninstall_without_a_client_login_says_so(self):
        self.opt_in("uninstall-OSTVisualizer")
        self.server.logins.discard("OSTV_CLIENT")
        databases = dict(self.server.databases)
        for confirmation in ("", "change-client-login-OSTV_CLIENT"):
            with self.subTest(confirmation=confirmation):
                self.server.databases = dict(databases)
                self.confirm_login(confirmation)
                result = admin.uninstall_database(self.config)
                self.assertEqual(
                    result["client_login"], "The SQL login OSTV_CLIENT did not exist."
                )
                self.assertEqual(
                    self.server.journal[-1], ("drop database", "OSTVisualizer")
                )

    def test_the_exact_confirmation_is_required_before_anything_is_read(self):
        for value in ("", "uninstall-", "uninstall-Customers"):
            with (
                self.subTest(value=value),
                patch.object(admin, "read_secret") as read,
            ):
                self.opt_in(value)
                self.assert_nothing_is_removed("=uninstall-OSTVisualizer for owned")
                read.assert_not_called()

    def test_a_server_or_database_that_is_not_ours_is_left_alone(self):
        self.opt_in("uninstall-OSTVisualizer")
        for database, name, message in (
            ("master", common.DEPLOYMENT_PROPERTY, "ownership marker"),
            ("master", common.DEPLOYMENT_KIND_PROPERTY, "container ownership"),
            ("OSTVisualizer", common.DATABASE_PROPERTY, "ownership marker"),
        ):
            properties = self.server.databases[database]
            for value in (None, "foreign"):
                with (
                    self.subTest(name=name, value=value),
                    patch.dict(properties, {name: value}),
                ):
                    self.assert_nothing_is_removed(message)
        self.assertEqual(self.server.journal, [])

    def test_a_database_in_use_is_left_alone(self):
        self.opt_in("uninstall-OSTVisualizer")
        self.server.sessions["OSTVisualizer"] = 1
        self.assert_nothing_is_removed("sessions")
        self.assertEqual(self.server.journal, [])

    def test_nothing_is_removed_without_a_recovery_backup(self):
        self.opt_in("uninstall-OSTVisualizer")
        for text in (None, ""):
            with self.subTest(text=text):
                self.server.backup_text = text
                self.assert_nothing_is_removed("did not create the expected backup")
        self.server.failures["backup"] = RuntimeError("disk full")
        self.assert_nothing_is_removed("^disk full$")

    def test_a_failure_half_way_keeps_the_backup_and_what_was_not_reached(self):
        self.opt_in("uninstall-OSTVisualizer")
        self.server.failures["drop database"] = RuntimeError("in use")
        self.assert_nothing_is_removed("^in use$")
        self.server.failures = {"drop login": RuntimeError("logged in")}
        self.refuse(admin.uninstall_database, "^logged in$")
        self.assertEqual(set(self.server.databases), {"master", "Customers"})
        self.assertIn("OSTV_CLIENT", self.server.logins)
        self.assertEqual(self.backups(), [self.BACKUP])


_RESTORE_MARKER = f"restore-{uuid.UUID(int=5)}"


class SqlAdminRestoreCleanupTests(_ContainerServerTests):
    FIRST = "OSTV_RESTORE_20260101_000000_00000001"
    SECOND = "OSTV_RESTORE_20260101_000000_00000002"

    def add(self, name, *, owner="marker", disposable=_RESTORE_MARKER):
        self.server.databases[name] = {
            common.DATABASE_PROPERTY: owner,
            common.DISPOSABLE_PROPERTY: disposable,
        }

    def test_only_marked_restore_databases_are_removed(self):
        self.opt_in("cleanup-restore-validation")
        others = set(self.server.databases) | {"OSTV_MIGRATE_20260101_000000_00000003"}
        for name in (*others - set(self.server.databases), self.FIRST, self.SECOND):
            self.add(name)
        self.assertEqual(
            admin.cleanup_restore_databases(self.config),
            {
                "status": "restore-cleanup-complete",
                "removed": [self.FIRST, self.SECOND],
            },
        )
        self.assertEqual(set(self.server.databases), others)
        self.assertIn(
            (("SELECT name FROM sys.databases WHERE name LIKE N'OSTV[_]RESTORE[_]%'"),),
            self.server.statements,
        )
        for name in (self.FIRST, self.SECOND):
            self.assertIn(self.drop_statement(name), self.server.statements)

    def test_the_exact_confirmation_is_required(self):
        self.add(self.FIRST)
        for value in ("", "cleanup", "uninstall-OSTVisualizer"):
            with self.subTest(value=value):
                self.opt_in(value)
                self.refuse(admin.cleanup_restore_databases, "=cleanup-restore")
        self.assertIn(self.FIRST, self.server.databases)

    def test_a_server_that_is_not_ours_is_left_alone(self):
        self.opt_in("cleanup-restore-validation")
        self.add(self.FIRST)
        self.server.databases["master"][common.DEPLOYMENT_PROPERTY] = "foreign"
        self.refuse(admin.cleanup_restore_databases, "ownership marker")
        self.assertIn(self.FIRST, self.server.databases)

    def test_a_doubtful_database_stops_the_cleanup_and_stays(self):
        self.opt_in("cleanup-restore-validation")
        for name, options, error, message in (
            ("OSTV_RESTORE_mine", {}, RuntimeError, "unsafe"),
            (self.SECOND, {"owner": None}, RuntimeError, "ownership marker"),
            (self.SECOND, {"owner": "foreign"}, RuntimeError, "ownership marker"),
            (self.SECOND, {"disposable": None}, RuntimeError, "disposable marker"),
            (
                self.SECOND,
                {"disposable": f"migration-{uuid.UUID(int=5)}"},
                RuntimeError,
                "disposable marker",
            ),
            (self.SECOND, {"disposable": "restore-x"}, ValueError, "UUID"),
        ):
            with self.subTest(name=name, options=options):
                self.server.databases.pop(self.SECOND, None)
                self.server.databases.pop("OSTV_RESTORE_mine", None)
                self.add(self.FIRST)
                self.add(name, **options)
                self.refuse(admin.cleanup_restore_databases, message, error=error)
                self.assertIn(name, self.server.databases)
                self.assertNotIn(self.FIRST, self.server.databases)

    def test_a_restore_database_that_could_not_be_dropped_is_not_reported_removed(self):
        self.opt_in("cleanup-restore-validation")
        self.add(self.FIRST)
        self.server.failures["drop database"] = RuntimeError("in use")
        self.refuse(admin.cleanup_restore_databases, "^in use$")
        self.assertIn(self.FIRST, self.server.databases)

    def test_a_restore_database_in_use_stays(self):
        self.opt_in("cleanup-restore-validation")
        self.add(self.FIRST)
        self.server.sessions[self.FIRST] = 2
        self.refuse(admin.cleanup_restore_databases, self.FIRST)
        self.assertIn(self.FIRST, self.server.databases)


class SqlAdminRestoreVerifyTests(_ContainerServerTests):
    def setUp(self):
        super().setUp()
        self.config.backup_host_directory.mkdir()
        self.backup = self.config.backup_host_directory / "full.bak"
        self.backup.write_text("backup", encoding="utf-8")
        self.others = {
            name: dict(properties) for name, properties in self.server.databases.items()
        }

    def assert_refused(self, message, error=RuntimeError):
        self.refuse(admin.restore_verify, message, self.backup, error=error)

    def test_a_backup_is_restored_to_a_copy_checked_and_the_copy_removed(self):
        self.assertEqual(
            admin.restore_verify(self.config, self.backup),
            {
                "restore_verified": True,
                "restore_schema_valid": True,
                "restore_target_removed": True,
            },
        )
        self.assertEqual(
            self.server.journal,
            [
                (action, self.TARGET)
                for action in ("restore", "mark", "adopt", "inspect", "drop database")
            ],
        )
        self.assertEqual(self.server.databases, self.others)

    def test_the_copy_has_its_own_files_and_a_marker_the_cleanup_accepts(self):
        self.server.failures = {"drop database": RuntimeError("drop failed")}
        with self.assertRaises(ExceptionGroup):
            admin.restore_verify(self.config, self.backup)
        [restore] = [
            statement
            for statement in self.server.statements
            if "RESTORE DATABASE" in statement[0]
        ]
        folder = self.config.data_sql_directory
        self.assertEqual(
            restore[-2:],
            (
                str(folder / f"{self.TARGET}.mdf"),
                str(folder / f"{self.TARGET}_log.ldf"),
            ),
        )
        self.server.failures = {}
        self.opt_in("cleanup-restore-validation")
        self.assertEqual(
            admin.cleanup_restore_databases(self.config)["removed"], [self.TARGET]
        )

    def test_a_copy_that_somebody_replaced_meanwhile_is_not_dropped(self):
        def replace_copy(connection):
            self.server.databases[connection.database] = {}
            raise _file_in_use()

        self.patch(admin, "_adopt_restored_database_identity", replace_copy)
        with self.assertRaises(ExceptionGroup) as raised:
            admin.restore_verify(self.config, self.backup)
        self.assertIn("ownership marker", str(raised.exception.exceptions[1]))
        self.assertIn(self.TARGET, self.server.databases)

    def test_a_database_that_already_has_the_name_is_neither_used_nor_dropped(self):
        self.server.databases[self.TARGET] = {}
        self.assert_refused("already exists")
        self.assertEqual(self.server.journal, [])
        self.assertIn(self.TARGET, self.server.databases)

    def test_a_server_that_is_not_ours_gets_no_restore(self):
        self.server.databases["master"][common.DEPLOYMENT_PROPERTY] = "foreign"
        self.assert_refused("ownership marker")
        self.assertEqual(self.server.journal, [])

    def test_a_failure_at_any_step_removes_the_copy_and_keeps_its_reason(self):
        for step in ("restore", "mark", "adopt", "inspect"):
            with self.subTest(step=step):
                self.server.failures = {step: RuntimeError(f"{step} failed")}
                self.assert_refused(f"^{step} failed$")
                self.assertEqual(self.server.databases, self.others)

    def test_a_foreign_backup_or_an_invalid_schema_is_refused_and_removed(self):
        self.report.is_valid = False
        self.assert_refused("not canonical: no table")
        self.assertEqual(self.server.databases, self.others)
        self.server.restored = {common.DATABASE_PROPERTY: "foreign"}
        self.assert_refused("restored database")
        self.assertEqual(self.server.databases, self.others)

    def test_a_copy_that_cannot_be_removed_is_reported(self):
        self.server.failures = {"drop database": RuntimeError("drop failed")}
        for step, reasons in (
            (None, ["drop failed"]),
            ("adopt", ["no", "drop failed"]),
        ):
            with self.subTest(step=step):
                self.server.databases.pop(self.TARGET, None)
                if step is not None:
                    self.server.failures[step] = RuntimeError("no")
                with self.assertRaises(ExceptionGroup) as raised:
                    admin.restore_verify(self.config, self.backup)
                self.assertIn("Restore verification", str(raised.exception))
                self.assertEqual(
                    [str(error) for error in raised.exception.exceptions], reasons
                )
                self.assertIn(self.TARGET, self.server.databases)


class SqlAdminBackupTests(_ContainerServerTests):
    def test_a_full_backup_is_private_complete_and_named_after_its_time(self):
        modes = []
        with patch.object(admin.os, "chmod", lambda *args: modes.append(args)):
            path = admin.backup_database(self.config)
        self.assertEqual(
            path,
            self.config.backup_host_directory
            / "OSTVisualizer_full_20260102T030405Z.bak",
        )
        self.assertEqual(path.read_text(encoding="utf-8"), "backup")
        self.assertEqual(modes, [(path, 0o600)])
        self.assertEqual(self.server.timeouts, [600])
        self.assertEqual(self.server.unread, 0)
        self.assertEqual(self.server.journal, [("backup", "OSTVisualizer")])
        self.assertEqual(
            self.server.statements[-1],
            (
                (
                    "DECLARE @path nvarchar(4000)=?; BACKUP DATABASE [OSTVisualizer] "
                    "TO DISK=@path WITH COPY_ONLY, CHECKSUM, INIT, STATS=10; "
                    "RESTORE VERIFYONLY FROM DISK=@path WITH CHECKSUM;"
                ),
                str(self.config.backup_sql_directory / path.name),
            ),
        )

    def test_only_an_owned_database_on_an_owned_server_is_backed_up(self):
        for database, name in (
            ("master", common.DEPLOYMENT_PROPERTY),
            ("OSTVisualizer", common.DATABASE_PROPERTY),
        ):
            with (
                self.subTest(name=name),
                patch.dict(self.server.databases[database], {name: "foreign"}),
            ):
                self.refuse(admin.backup_database, "ownership marker")
        self.assertEqual(self.backups(), [])

    def test_the_fingerprint_is_read_only_from_an_owned_database(self):
        read = []

        def fingerprint(name, connection):
            read.append((name, connection.database, connection.username))
            return {"database_sha256": "abc"}

        self.patch(admin, "_fingerprint_connection", fingerprint)
        self.assertEqual(
            admin.database_fingerprint(self.config), {"database_sha256": "abc"}
        )
        self.assertEqual(read, [("OSTVisualizer", "OSTVisualizer", "OSTV_PROVISIONER")])
        self.server.databases["OSTVisualizer"].clear()
        self.refuse(admin.database_fingerprint, "ownership marker")
        self.assertEqual(len(read), 1)

    def test_a_fingerprint_that_differs_is_refused(self):
        admin._require_matching_fingerprint({"a": 1}, {"a": 1})
        with self.assertRaisesRegex(RuntimeError, "does not match the native source"):
            admin._require_matching_fingerprint({"a": 1}, {"a": 2})


class SqlAdminServerChecksTests(_ContainerServerTests):
    def tls(self, major=17, encrypted="TRUE"):
        self.server.rows["SELECT CONVERT(nvarchar(128), SERVERPROPERTY("] = [
            ("17.0.4035", major, encrypted)
        ]
        return admin.validate_tls_connectivity(self.config)

    def test_a_renewed_certificate_is_checked_on_the_owned_server(self):
        self.assertEqual(
            self.tls(),
            {
                "status": "tls-connectivity-valid",
                "server_version": "17.0.4035",
                "connection_encrypted": True,
                "certificate_validated": True,
                "container_ownership_validated": True,
            },
        )
        self.assertEqual(self.server.journal, [("read", "master")])

    def test_a_certificate_check_refuses_a_wrong_server(self):
        for options, message in (
            ({"major": 16}, "major version 17"),
            ({"major": 18}, "major version 17"),
            ({"encrypted": "FALSE"}, "not encrypted"),
        ):
            with (
                self.subTest(options=options),
                self.assertRaisesRegex(RuntimeError, message),
            ):
                self.tls(**options)
        self.server.databases["master"].clear()
        with self.assertRaisesRegex(RuntimeError, "ownership marker"):
            self.tls()
        self.patch(admin, "read_secret", lambda _path: _secret(username="other"))
        with self.assertRaisesRegex(RuntimeError, "admin credential"):
            self.tls()

    def test_permissions_are_repaired_only_on_an_owned_database(self):
        steps = []
        self.patch(
            admin,
            "_configure_client",
            lambda _config, master, owner, client, **options: steps.append(
                (master.database, owner.username, client.username, options)
            ),
        )
        self.patch(
            admin,
            "validate_environment",
            lambda _config, **options: steps.append(options),
        )
        self.assertEqual(
            admin.repair_permissions(self.config),
            {"status": "permissions-repaired", "client_verified": True},
        )
        self.assertEqual(
            steps,
            [
                ("master", "OSTV_PROVISIONER", "OSTV_CLIENT", {"rotate": False}),
                {"run_backup": False},
            ],
        )
        for database, name in (
            ("OSTVisualizer", common.DATABASE_PROPERTY),
            ("master", common.DEPLOYMENT_PROPERTY),
        ):
            with patch.dict(self.server.databases[database], {name: "foreign"}):
                self.refuse(admin.repair_permissions, "ownership marker")
        self.assertEqual(len(steps), 2)

    def test_the_rights_of_the_connected_login_are_read(self):
        self.server.rows = {
            "SELECT r.name FROM sys.server_role_members": [("a",), ("b",)],
            "SELECT r.name FROM sys.database_role_members": [("c",)],
            "SELECT COALESCE(HAS_PERMS_BY_NAME(": [(1, 0, 0, 1)],
        }
        connection = _ContainerConnection(self.server, "OSTVisualizer", "OSTV_CLIENT")
        self.assertEqual(
            admin._permission_inventory(connection),
            {
                "server_roles": ["a", "b"],
                "database_roles": ["c"],
                "elevated": (1, 0, 0, 1),
            },
        )


class SqlAdminRestoredIdentityTests(unittest.TestCase):
    OLD = "AAAAAAAA-0000-0000-0000-000000000001"
    NEW = "BBBBBBBB-0000-0000-0000-000000000002"

    def adopt(self, row, late=None):
        self.statements = []
        cursor = SimpleNamespace(
            execute=lambda *statement: self.statements.append(statement),
            fetchone=lambda: row,
            nextset=lambda: _next_result(cursor),
            _late=late,
            close=lambda: None,
        )
        return admin._adopt_restored_database_identity(
            SimpleNamespace(cursor=lambda: cursor)
        )

    def test_a_database_with_its_own_identity_is_not_changed(self):
        self.assertIs(self.adopt((self.OLD, self.OLD.lower(), 1)), False)
        self.assertEqual(
            self.statements,
            [
                (
                    (
                        "SELECT CONVERT(nvarchar(36), m.[DatabaseGuid]), "
                        "CONVERT(nvarchar(36), r.database_guid), "
                        "(SELECT COUNT_BIG(*) FROM [ostv].[DatabaseMetadata] counted "
                        "WHERE counted.[Product]=N'OST Visualizer') "
                        "FROM [ostv].[DatabaseMetadata] m "
                        "CROSS JOIN sys.database_recovery_status r "
                        "WHERE m.[Product]=N'OST Visualizer' AND r.database_id=DB_ID()"
                    ),
                )
            ],
        )

    def test_anything_but_one_identity_row_is_refused(self):
        for row in (None, (self.OLD, self.NEW, 0), (self.OLD, self.NEW, 2)):
            with (
                self.subTest(row=row),
                self.assertRaisesRegex(RuntimeError, "one OST Visualizer metadata row"),
            ):
                self.adopt(row)
            self.assertEqual(len(self.statements), 1)

    def test_a_move_that_was_rolled_back_is_reported(self):
        with self.assertRaisesRegex(RuntimeError, "^identity disappeared$"):
            self.adopt(
                (self.OLD, self.NEW, 1), late=RuntimeError("identity disappeared")
            )

    def test_every_table_with_the_identity_moves_to_the_new_one_in_a_transaction(self):
        self.assertIs(self.adopt((self.OLD, self.NEW, 1)), True)
        sql, *parameters = self.statements[1]
        self.assertEqual(parameters, [self.OLD, self.NEW])
        keyed = {
            f"[{table.schema}].[{table.name}]"
            for table in admin.SQL_SCHEMA_V1.tables
            if any(column.name == "DatabaseGuid" for column in table.columns)
        }
        moved = re.findall(
            r"UPDATE (\S+) SET \[DatabaseGuid\]=@current WHERE \[DatabaseGuid\]=@old;",
            sql,
        )
        self.assertEqual({*moved, "[ostv].[DatabaseMetadata]"}, keyed)
        order = [
            sql.index(part)
            for part in (
                "SET XACT_ABORT ON",
                "BEGIN TRANSACTION",
                "INSERT INTO [ostv].[DatabaseMetadata]",
                "UPDATE ",
                "DELETE FROM [ostv].[DatabaseMetadata] WHERE [DatabaseGuid]=@old",
                "COMMIT TRANSACTION",
                "ROLLBACK TRANSACTION; THROW;",
            )
        ]
        self.assertEqual(order, sorted(order))


_LOCK = "lock-1"


class SqlAdminLifecycleTests(_ContainerServerTests):
    """The collaboration round trip always ends its own session and lock."""

    def setUp(self):
        super().setUp()
        self.steps = []
        self.step_failures = {}
        self.feed = SimpleNamespace(
            feed_epoch="epoch",
            minimum_valid_version=2,
            high_water_version=5,
            delivered_through_version=5,
        )
        self.left = (0, 0, 0)
        self.guid = str(uuid.UUID(int=9))
        self.patch(
            admin,
            "SqlSchemaInspector",
            lambda: SimpleNamespace(
                inspect=lambda *_args: SimpleNamespace(database_guid=self.guid)
            ),
        )
        self.patch(admin, "SqlRemoteChangeReader", lambda *_args: "reader")
        self.patch(admin, "SqlCollaborationStore", self.store)

    def store(self, registry, credentials, _reader):
        self.registry = registry
        self.credentials = credentials

        def step(name, result=None):
            def run(database_id, *args):
                self.steps.append((name, *args[:2]))
                location = registry.resolve(database_id).location
                self.assertEqual(
                    (location.database_guid, location.username),
                    (self.guid, "OSTV_CLIENT"),
                )
                if name in self.step_failures:
                    raise self.step_failures[name]
                return result

            return run

        session = SimpleNamespace(session_id="session", last_acknowledged_version=4)
        return SimpleNamespace(
            start_session=step("start", session),
            heartbeat=step("heartbeat"),
            acquire_lock=step("lock", SimpleNamespace(lock_token=_LOCK)),
            poll_changes=step("poll", SimpleNamespace(observed_batch=self.feed)),
            release_lock=step("release"),
            close_session=step("close"),
        )

    def run_lifecycle(self):
        self.steps.clear()
        self.server.rows = {"SELECT (SELECT COUNT(*)": [self.left]}
        return admin.lifecycle_test(self.config)

    def names(self):
        return [step[0] for step in self.steps]

    def test_a_clean_round_trip_is_reported(self):
        self.assertEqual(
            self.run_lifecycle(),
            {
                "status": "lifecycle-valid",
                "session_started": True,
                "heartbeat_and_presence": True,
                "lease_acquire_release": True,
                "initial_feed_reconciliation": True,
                "active_sessions_after_close": 0,
                "presence_rows_after_close": 0,
                "locks_after_close": 0,
            },
        )
        self.assertEqual(
            self.names(), ["start", "heartbeat", "lock", "poll", "release", "close"]
        )
        self.assertEqual(self.steps[1], ("heartbeat", "session", 4))
        self.assertEqual(self.steps[3], ("poll", 4, 1))
        self.assertEqual(self.steps[4], ("release", "session", _LOCK))
        self.assertEqual(
            self.steps[5], ("close", "session", "sql-deployment-validation-complete")
        )
        self.assertEqual(
            self.server.journal, [("read", "OSTVisualizer", *["session"] * 3)]
        )

    def test_a_failure_half_way_still_ends_what_was_started(self):
        for failed, ended in (
            ("heartbeat", ["close"]),
            ("lock", ["close"]),
            ("poll", ["release", "close"]),
        ):
            with self.subTest(failed=failed):
                self.step_failures = {failed: RuntimeError("lost")}
                with self.assertRaisesRegex(RuntimeError, "^lost$"):
                    self.run_lifecycle()
                names = self.names()
                self.assertEqual(names[names.index(failed) + 1 :], ended)

    def test_a_feed_without_any_change_yet_is_usable(self):
        with patch.multiple(
            self.feed,
            minimum_valid_version=0,
            high_water_version=0,
            delivered_through_version=0,
        ):
            self.assertIs(self.run_lifecycle()["initial_feed_reconciliation"], True)

    def test_an_unusable_change_feed_is_refused_after_the_cleanup(self):
        for change in (
            {"feed_epoch": ""},
            {"minimum_valid_version": 6},
            {"delivered_through_version": 6},
        ):
            with self.subTest(change=change), patch.multiple(self.feed, **change):
                self.refuse(lambda _config: self.run_lifecycle(), "feed reconciliation")
                self.assertEqual(self.names()[-2:], ["release", "close"])

    def test_anything_left_behind_is_refused(self):
        for left in ((1, 0, 0), (0, 1, 0), (0, 0, 1)):
            with self.subTest(left=left):
                self.left = left
                self.refuse(lambda _config: self.run_lifecycle(), "left an active")

    def test_the_round_trip_uses_the_client_login_and_never_stores_a_password(self):
        self.run_lifecycle()
        self.assertEqual(self.credentials.read_password("x"), ADMIN_CREDENTIAL)
        for change in (
            lambda: self.credentials.write_password("x", "y", "z"),
            lambda: self.credentials.delete_password("x"),
        ):
            with self.assertRaisesRegex(RuntimeError, "read"):
                change()
        self.patch(admin, "read_secret", lambda _path: _secret(username="other"))
        self.refuse(lambda _config: self.run_lifecycle(), "client credential")
        self.assertEqual(self.steps, [])


class _FingerprintConnection:
    def __init__(self, rows):
        self.rows = rows
        self.statements = []
        self.unread = []

    def cursor(self):
        return self

    def close(self):
        pass

    def execute(self, sql):
        self.statements.append(sql)
        table = sql.split(" FROM ")[1].split(" ORDER BY ")[0]
        self.unread = list(self.rows.get(table, ()))

    def fetchmany(self, size):
        rows, self.unread = self.unread[:size], self.unread[size:]
        return rows


class SqlAdminFingerprintTests(unittest.TestCase):
    def test_every_canonical_table_is_read_completely_in_key_order(self):
        keys = {
            ("dbo", table.name): (
                [column.name for column in table.columns],
                [column.name for column in table.columns if column.primary_key],
            )
            for table in admin.SQL_SCHEMA_V1.core_schema.tables
        } | {
            (table.schema, table.name): (
                [column.name for column in table.columns],
                list(table.primary_key),
            )
            for table in admin.SQL_SCHEMA_V1.tables
        }
        expected = []
        for (schema, name), (columns, key) in sorted(keys.items()):
            self.assertTrue(key, name)
            selected, order = (
                ",".join(f"[{column}]" for column in names) for names in (columns, key)
            )
            words = ["SELECT", selected, "FROM", f"[{schema}].[{name}]"]
            expected.append(" ".join([*words, "ORDER BY", order]))
        connection = _FingerprintConnection({"[ostv].[Sessions]": [(1,)] * 600})
        report = admin._fingerprint_connection("OSTVisualizer", connection)
        self.assertEqual(connection.statements, expected)
        self.assertEqual(
            {name: table["rows"] for name, table in report["tables"].items()},
            {
                f"{schema}.{name}": 600 * (name == "Sessions" and schema == "ostv")
                for schema, name in keys
            },
        )

    def test_the_report_has_the_format_a_stored_fingerprint_is_compared_with(self):
        connection = _FingerprintConnection({"[ostv].[Sessions]": [("a", 1)]})
        report = admin._fingerprint_connection("OSTVisualizer", connection)
        row = b"".join(
            len(value).to_bytes(8, "big") + value for value in (b"Sa", b"S1")
        )
        self.assertEqual(
            report["tables"]["ostv.Sessions"],
            {"rows": 1, "sha256": hashlib.sha256(row).hexdigest()},
        )
        tables = json.dumps(report["tables"], sort_keys=True, separators=(",", ":"))
        self.assertEqual(
            report,
            {
                "database": "OSTVisualizer",
                "schema_checksum": admin.SQL_SCHEMA_V1.checksum,
                "database_sha256": hashlib.sha256(tables.encode()).hexdigest(),
                "tables": report["tables"],
            },
        )

    def test_a_changed_value_or_a_lost_row_changes_the_fingerprint(self):
        table = admin.SQL_SCHEMA_V1.tables[0]
        name = f"[{table.schema}].[{table.name}]"
        found = {
            admin._fingerprint_connection("x", _FingerprintConnection({name: rows}))[
                "database_sha256"
            ]
            for rows in ([], [("ab", "c")], [("a", "bc")], [("a", "bc")] * 2)
        }
        self.assertEqual(len(found), 4)


_CLIENT_ROLES = sorted(admin.SQL_CLIENT_DATABASE_ROLES)
_VALID_SERVER = ("17.0.4035", "Express Edition (64-bit)", 17, 1, "TRUE", "SQL")


class _RowCursor:
    def __init__(self, rows, used):
        self._rows = rows
        self._used = used

    def execute(self, sql, *_parameters):
        self._used.append(sql)

    def fetchone(self):
        return self._rows[self._used[-1].split("(", 1)[0]]

    def close(self):
        self._used.append("closed")


class SqlAdminValidateEnvironmentTests(unittest.TestCase):
    """Everything validate_environment refuses and reports, over fake rows."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.config = _config(Path(folder.name))
        self.server = _VALID_SERVER
        self.feed = (41, 7)
        self.permissions = {
            "server_roles": [],
            "database_roles": list(_CLIENT_ROLES),
            "elevated": (0, 0, 0, 0),
        }
        self.valid_schema = True
        self.used = []
        self.connected = []
        self.checks = []

    @contextlib.contextmanager
    def connect(self, secret, *, database, app):
        self.connected.append((secret.username, secret.database, database, app))
        rows = {
            "SELECT CONVERT": self.server,
            "SELECT CHANGE_TRACKING_CURRENT_VERSION": (self.feed),
        }
        yield type("C", (), {"cursor": lambda _self: _RowCursor(rows, self.used)})()

    def validate(self, **options):
        inventory = SimpleNamespace(
            schema_version=1,
            schema_checksum="schema",
            snapshot_isolation_enabled=True,
            change_tracking_enabled=True,
            change_tracking_retention_days=14,
            change_tracking_auto_cleanup=True,
            change_tracking_tables={("ostv", "Pages"), ("dbo", "Bids")},
        )
        report = SimpleNamespace(is_valid=self.valid_schema, user_message="no table")

        def check(name):
            return lambda *args, **kwargs: self.checks.append((name, args, kwargs))

        def secret(path):
            users = {"client": "OSTV_CLIENT", "admin": "OSTV_PROVISIONER"}
            return _secret(username=users[path.stem])

        with contextlib.ExitStack() as stack:
            for name in (
                "verify_secret_matches",
                "require_marker",
                "_require_owned_server",
                "require_sql_client_editability",
            ):
                stack.enter_context(patch.object(admin, name, check(name)))
            for name, value in (
                ("database_marker", lambda _connection: "database-marker"),
                ("_permission_inventory", lambda _cursor: self.permissions),
                ("read_secret", secret),
                ("connect", self.connect),
                ("SqlConnectionManager", object),
                ("backup_database", lambda _config: Path("full.bak")),
                (
                    "restore_verify",
                    lambda _config, path: {"restore_verified": path.name},
                ),
            ):
                stack.enter_context(patch.object(admin, name, value))
            inspector = stack.enter_context(patch.object(admin, "SqlSchemaInspector"))
            inspector.return_value.inspect.return_value = inventory
            validator = stack.enter_context(patch.object(admin, "SqlSchemaValidator"))
            validator.return_value.validate.return_value = report
            return admin.validate_environment(self.config, **options)

    def assert_refused(self, message):
        with self.assertRaises(RuntimeError) as raised:
            self.validate()
        self.assertEqual(str(raised.exception), message)

    def test_a_valid_server_is_reported_with_every_field(self):
        self.assertEqual(
            self.validate(),
            {
                "status": "valid",
                "server_version": "17.0.4035",
                "edition": "Express Edition (64-bit)",
                "schema_version": 1,
                "schema_checksum": "schema",
                "canonical_checksum": admin.SQL_SCHEMA_V1.checksum,
                "schema_valid": True,
                "snapshot_isolation": True,
                "change_tracking": True,
                "change_tracking_retention_days": 14,
                "change_tracking_auto_cleanup": True,
                "tracked_tables": ["dbo.Bids", "ostv.Pages"],
                "client_editability": True,
                "client_server_roles": [],
                "client_database_roles": _CLIENT_ROLES,
                "connection_encrypted": True,
                "certificate_validated": True,
                "feed_current_version": 41,
                "feed_min_valid_version": 7,
                "backup_restore": {"performed": False},
            },
        )
        self.assertEqual(self.used[1], "closed")
        self.assertEqual(self.used[-1], "closed")

    def test_each_part_is_read_with_the_login_it_is_about(self):
        self.validate()
        self.assertEqual(
            self.connected,
            [
                ("OSTV_PROVISIONER", "master", "master", "OSTV SQL Validator"),
                (
                    "OSTV_PROVISIONER",
                    "OSTVisualizer",
                    "OSTVisualizer",
                    "OSTV SQL Schema Validator",
                ),
                (
                    "OSTV_CLIENT",
                    "OSTVisualizer",
                    "OSTVisualizer",
                    "OST Visualizer Client Validator",
                ),
            ],
        )
        self.assertEqual(
            [
                (args[0].username, kwargs)
                for name, args, kwargs in self.checks
                if name == "verify_secret_matches"
            ],
            [
                ("OSTV_PROVISIONER", {"role": "admin"}),
                ("OSTV_CLIENT", {"role": "client"}),
            ],
        )
        self.assertEqual(
            [args for name, args, _kwargs in self.checks if name == "require_marker"],
            [
                ("marker", "marker", "credential"),
                ("database-marker", "marker", "database"),
            ],
        )
        names = [name for name, _args, _kwargs in self.checks]
        self.assertIn("_require_owned_server", names)
        self.assertIn("require_sql_client_editability", names)

    def test_a_requested_backup_is_made_and_its_restore_reported(self):
        self.assertEqual(
            self.validate(run_backup=True)["backup_restore"],
            {"performed": True, "path": "full.bak", "restore_verified": "full.bak"},
        )

    def test_a_server_that_is_not_the_expected_one_is_refused(self):
        for index, value, message in (
            (
                2,
                16,
                "This deployment requires supported SQL Server 2025 (major version 17).",
            ),
            (
                2,
                18,
                "This deployment requires supported SQL Server 2025 (major version 17).",
            ),
            (3, 0, "Dedicated administrator access is not available."),
            (
                1,
                "Developer Edition (64-bit)",
                (
                    "The installed SQL Server edition does not match the private "
                    "configuration."
                ),
            ),
            (4, "FALSE", "The validated administrator connection is not encrypted."),
        ):
            with self.subTest(value=value):
                row = list(_VALID_SERVER)
                row[index] = value
                self.server = tuple(row)
                self.assert_refused(message)

    def test_an_invalid_schema_is_refused_with_its_reason(self):
        self.valid_schema = False
        self.assert_refused("Canonical schema validation failed: no table")

    def test_a_missing_change_feed_version_is_refused(self):
        for feed in ((None, 7), (41, None)):
            with self.subTest(feed=feed):
                self.feed = feed
                self.assert_refused(
                    "Change Tracking collaboration feed versions are unavailable."
                )

    def test_a_client_login_with_the_wrong_rights_is_refused(self):
        for name, value, message in (
            (
                "server_roles",
                ["sysadmin"],
                "The application login has a forbidden server role.",
            ),
            (
                "database_roles",
                [*_CLIENT_ROLES, "db_owner"],
                "The application login has a forbidden database role.",
            ),
            (
                "database_roles",
                [],
                "The application database-role membership is not canonical.",
            ),
            (
                "elevated",
                (0, 0, 1, 0),
                "The application login has forbidden elevated permissions.",
            ),
        ):
            with self.subTest(message):
                allowed = self.permissions
                self.permissions = {**allowed, name: value}
                self.assert_refused(message)
                self.permissions = allowed


class _RestoreCursor:
    """Builds the dynamic RESTORE text as SQL Server does: QUOTENAME gives NULL
    above 128 characters and NULL makes the whole text NULL."""

    def __init__(self, files):
        self.files = files
        self.unread_results = 2
        self.statements = []
        self.restored = []

    def execute(self, sql, *parameters):
        self.statements.append((sql.split("; ", 1)[-1], *parameters))
        if "RESTORE DATABASE" not in sql or not sql.endswith("; EXEC(@sql);"):
            return
        head, rest = sql.split("DECLARE @sql nvarchar(max)=")
        names = [part.split()[0] for part in head.removeprefix("DECLARE ").split(", @")]
        names = [name.lstrip("@") for name in names]
        expression = rest.removesuffix("; EXEC(@sql);")
        for old, new in (
            (" + ", " || "),
            ("(N'", "('"),
            (",N'", ",'"),
            ("NCHAR(39)+NCHAR(39)", "NCHAR(39)||NCHAR(39)"),
        ):
            expression = expression.replace(old, new)
        expression = expression.replace("|| N'", "|| '").removeprefix("N")
        with contextlib.closing(sqlite3.connect(":memory:")) as database:
            database.create_function("NCHAR", 1, chr)
            database.create_function("QUOTENAME", 2, self.quotename)
            [text] = database.execute(
                f"SELECT {expression}", dict(zip(names, parameters, strict=True))
            ).fetchone()
        self.restored.append(text)

    @staticmethod
    def quotename(value, quote):
        if value is None or len(value) > _QUOTENAME_LIMIT:
            return None
        return quote + value.replace(quote, quote * 2) + quote

    def fetchall(self):
        return self.files

    def nextset(self):
        self.unread_results -= 1
        return self.unread_results > 0

    def close(self):
        pass


class SqlAdminRestoreTextTests(unittest.TestCase):
    def restore(self, backup, data, log, files=(("data", "", "D"), ("log", "", "L"))):
        self.cursor = cursor = _RestoreCursor(files)
        connection = type("C", (), {"cursor": lambda _self: cursor})()
        self.connection = connection
        admin._restore_database_files(connection, backup, "OSTV_RESTORE_X", data, log)
        return cursor.restored

    def test_the_backup_is_checked_before_it_is_restored(self):
        self.restore("backup", "data", "log")
        self.assertEqual(
            self.cursor.statements[:2],
            [
                ("RESTORE VERIFYONLY FROM DISK=@path WITH CHECKSUM", "backup"),
                ("RESTORE FILELISTONLY FROM DISK=@path", "backup"),
            ],
        )
        self.assertEqual(len(self.cursor.statements), 3)
        self.assertEqual(self.cursor.unread_results, 0)
        self.assertEqual(self.connection.timeout, 600)

    def test_a_backup_without_exactly_one_data_and_one_log_file_is_refused(self):
        data, log = ("data", "", "D"), ("log", "", "L")
        for files in ((data,), (log,), (data, data, log), (data, log, log)):
            with (
                self.subTest(files=files),
                self.assertRaisesRegex(RuntimeError, "exactly one data"),
            ):
                self.restore("backup", "data", "log", files)
            self.assertEqual(self.cursor.restored, [])

    def test_paths_of_any_length_and_with_quotes_reach_the_restore(self):
        for name in ("short", "x" * 128, "y" * 300, "o'neil" * 40):
            with self.subTest(length=len(name)):
                quoted = name.replace("'", "''")
                self.assertEqual(
                    self.restore(f"b{name}", f"d{name}", f"l{name}"),
                    [
                        (
                            "RESTORE DATABASE [OSTV_RESTORE_X] FROM "
                            f"DISK='b{quoted}' WITH CHECKSUM, RECOVERY, MOVE 'data' "
                            f"TO 'd{quoted}', MOVE 'log' TO 'l{quoted}'"
                        )
                    ],
                )
