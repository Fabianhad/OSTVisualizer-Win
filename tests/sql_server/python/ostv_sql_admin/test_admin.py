from __future__ import annotations

import contextlib
import io
import json
import os
import sqlite3
import tempfile
import unittest
import uuid
from datetime import date, datetime, time
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar
from unittest.mock import patch

from sql_server.python.ostv_sql_admin import admin, common
from tests.sql_server.python.ostv_sql_admin.environment_support import (
    windows_safe_replace,
)

_NEW_CREDENTIAL = "new"
_FIXTURE_FOREIGN_CREDENTIAL = "foreign-password"

ADMIN_CREDENTIAL = "unique-admin-secret"


def _connection_failed(admin_credential) -> RuntimeError:
    return RuntimeError(f"connection failed with {admin_credential}")


def _login_exists() -> Exception:
    return admin.pyodbc.ProgrammingError("42000", "The login already exists.")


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
        admin._drain_results(cursor)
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

    def bootstrap(self, *, server_marker="", kind=None, sysadmin=1, verify_marker=""):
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


class _ScriptedCursor:
    def __init__(self, connection):
        self._connection = connection
        self._rows = []
        connection.opened_cursors += 1

    def execute(self, sql, *parameters):
        self._connection.executed.append((sql, parameters))
        self._rows = list(self._connection.reply(sql, parameters))

    def fetchone(self):
        return self._rows.pop(0) if self._rows else None

    def close(self):
        self._connection.closed_cursors += 1


class _ScriptedConnection:
    def __init__(self, reply):
        self.reply = reply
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
                patch.object(admin.secrets, "token_hex", return_value="0badf00d")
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
            "rotate=True",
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
                    "rotate=True",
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
                    "rotate=True",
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
                    "rotate=True",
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
            for name in ("CREATE LOGIN", "ALTER LOGIN", "CREATE USER")
            if name in sql
        )
        self.steps.append((action, *parameters))

    def close(self):
        self.steps.append(("close",))


class SqlAdminConfigureClientStepTests(unittest.TestCase):
    """Which server, database and login every step of the client setup uses."""

    VERIFY = ("connect", "OSTV_CLIENT", "OSTVisualizer", "OSTV Client Credential Ver")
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
            return int(exists)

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


class SqlAdminPasswordRotationTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name).resolve()
        self.config = _config(root)
        self.client_path = self.config.secrets_directory / "client.json"
        self.on_server = "old-password"
        self.server_failures = []
        self.config.secrets_directory.mkdir(parents=True)
        for patcher in (
            patch.object(common, "PRIVATE_STATE_ROOT", root),
            patch.object(common, "require_private_file", lambda *_a, **_k: None),
            windows_safe_replace(),
            patch.object(admin, "_configure_client", self.configure),
            patch.object(admin, "_password", lambda: "new-password"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        common.write_secret(self.config.secrets_directory / "admin.json", _secret())
        common.write_secret(
            self.client_path,
            _secret(username="OSTV_CLIENT", password=self.on_server),
        )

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

    def test_a_refused_rotation_leaves_the_old_password_on_both_sides(self):
        self.server_failures = [RuntimeError("server")]
        with self.assertRaisesRegex(RuntimeError, "^server$"):
            admin.rotate_client_password(self.config)
        self.assert_both_sides_have("old-password")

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
