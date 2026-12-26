import os
import unittest

from ost_visualizer.application.dtos.collaboration_resource_catalog import (
    COLLABORATION_RESOURCE_CATALOG_CHECKSUM,
)
from ost_visualizer.infrastructure.sql.client_permissions import (
    SQL_CLIENT_DATABASE_ROLES,
    SQL_CLIENT_DIRECT_WRITE_TABLES,
    SQL_CLIENT_PROTECTED_OSTV_TABLES,
    _sql_integer_values_match,
    apply_sql_client_permissions,
    require_sql_client_editability,
)
from ost_visualizer.infrastructure.sql.errors import (
    SqlErrorCode,
    SqlInfrastructureError,
)
from tests.helpers.sql.cleanup_support import (
    _CreationCursor as _cleanup_support__CreationCursor,
)
from tests.helpers.sql.creation_handoff_support import (
    _Lease as _creation_handoff_support__Lease,
    _snapshot as _creation_handoff_support__snapshot,
)
from tests.helpers.sql.sqlite_permissions import (
    BOSS_SID,
    CLIENT_SID,
    SqlitePermissionServer,
)
from tests.helpers.sql.strict_sql_fakes import (
    EXPECTED_DATABASE_METADATA_PREDICATE,
    MAX_PARAMETERS,
    strict_cursor,
)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class ClientPermissionsSqlCleanupTests(unittest.TestCase):
    def test_canonical_sql_client_permissions_use_built_in_roles_and_protect_ledgers(
        self,
    ):
        cursor = _cleanup_support__CreationCursor()
        apply_sql_client_permissions(cursor, "OSTV_CLIENT")
        permission_sql = " ".join(cursor.executed)
        self.assertEqual(len(cursor.executed), 1)
        self.assertEqual(cursor._last_params, ("OSTV_CLIENT",))
        self.assertNotIn("OSTV_CLIENT", permission_sql)
        self.assertEqual(SQL_CLIENT_DATABASE_ROLES, ("db_datareader", "db_datawriter"))
        self.assertIn("ALTER USER", permission_sql)
        self.assertIn("WITH DEFAULT_SCHEMA=[dbo]", permission_sql)
        self.assertIn("ALTER ROLE [db_datareader] ADD MEMBER", permission_sql)
        self.assertIn("ALTER ROLE [db_datawriter] ADD MEMBER", permission_sql)
        self.assertIn("GRANT VIEW DEFINITION ON SCHEMA::[dbo]", permission_sql)
        self.assertIn("GRANT VIEW DEFINITION ON SCHEMA::[ostv]", permission_sql)
        self.assertEqual(
            SQL_CLIENT_PROTECTED_OSTV_TABLES,
            (
                "DatabaseMetadata",
                "SchemaMigrations",
                "ChangeFeedState",
                "ExternalAdapterState",
            ),
        )
        for table in SQL_CLIENT_PROTECTED_OSTV_TABLES:
            self.assertIn(
                f"DENY INSERT, UPDATE, DELETE ON [ostv].[{table}]", permission_sql
            )
        for table in SQL_CLIENT_DIRECT_WRITE_TABLES:
            self.assertNotIn(
                f"DENY INSERT, UPDATE, DELETE ON [ostv].[{table}]", permission_sql
            )
        self.assertIn(
            "DENY UPDATE, DELETE ON [ostv].[ChangeTransactions]", permission_sql
        )
        self.assertIn(
            "GRANT VIEW CHANGE TRACKING ON OBJECT::[ostv].[ChangeTransactions]",
            permission_sql,
        )
        self.assertNotIn("ostv_client_editor", permission_sql)

    def test_permission_contract_rejects_noncanonical_coercible_values(self):
        self.assertTrue(_sql_integer_values_match((1, 1), (1, 1)))
        self.assertFalse(_sql_integer_values_match(("1", 1), (1, 1)))
        self.assertFalse(_sql_integer_values_match((True, 1), (1, 1)))
        self.assertFalse(_sql_integer_values_match((1.0, 1), (1, 1)))
        self.assertFalse(_sql_integer_values_match((None, 1), (1, 1)))
        self.assertFalse(_sql_integer_values_match((1, 0), (1, 1)))
        self.assertFalse(_sql_integer_values_match((1,), (1, 1)))
        self.assertFalse(_sql_integer_values_match(None, (1, 1)))


class ClientPermissionsRuntimeProvisioningTests(unittest.TestCase):
    def test_production_gate_rejects_every_noncanonical_permission_snapshot_field(
        self,
    ):
        permission_denied = SqlErrorCode.PERMISSION_DENIED
        schema_mismatch = SqlErrorCode.SCHEMA_MISMATCH
        writable_count = len(SQL_CLIENT_DIRECT_WRITE_TABLES)
        cases = (
            *((index, 0, permission_denied) for index in range(5)),
            (0, True, permission_denied),
            (4, "1", permission_denied),
            (5, 0, schema_mismatch),
            (6, "not-the-schema-checksum", schema_mismatch),
            (7, "READ_ONLY", schema_mismatch),
            (8, "unknown_writer", schema_mismatch),
            *((index, 0, schema_mismatch) for index in range(11, 15)),
            (11, True, schema_mismatch),
            (14, "1", schema_mismatch),
            (15, writable_count - 1, permission_denied),
            (16, 1, permission_denied),
            (17, 1, permission_denied),
            (18, 0, permission_denied),
            (19, 0, permission_denied),
            (20, 1, permission_denied),
            (21, 1, permission_denied),
            (22, 0, permission_denied),
        )
        for index, value, expected_code in cases:
            with self.subTest(index=index, value=value):
                snapshot = _creation_handoff_support__snapshot()
                snapshot[index] = value
                with self.assertRaises(SqlInfrastructureError) as raised:
                    require_sql_client_editability(
                        strict_cursor(_creation_handoff_support__Lease([snapshot]))
                    )
                self.assertEqual(raised.exception.details.code, expected_code)
        for malformed in (None, tuple(_creation_handoff_support__snapshot()[:-1])):
            with self.subTest(malformed=malformed):
                with self.assertRaises(SqlInfrastructureError) as raised:
                    require_sql_client_editability(
                        strict_cursor(_creation_handoff_support__Lease([malformed]))
                    )
                self.assertEqual(raised.exception.details.code, schema_mismatch)
        lease = _creation_handoff_support__Lease(
            [_creation_handoff_support__snapshot()]
        )
        require_sql_client_editability(lease)
        self.assertEqual(len(lease.statements), 1)

    def test_snapshot_query_binds_every_placeholder_and_session_context(self):
        lease = _creation_handoff_support__Lease(
            [
                _creation_handoff_support__snapshot(),
                _creation_handoff_support__snapshot(),
            ]
        )
        require_sql_client_editability(lease)
        sql, parameters = lease.statements[0]
        self.assertEqual(sql.count("?"), len(parameters))
        self.assertEqual(parameters[:2], SQL_CLIENT_DATABASE_ROLES)
        self.assertNotIn("sp_set_session_context", sql)
        require_sql_client_editability(lease, session_id="session", transaction_id="tx")
        sql, parameters = lease.statements[1]
        self.assertEqual(sql.count("?"), len(parameters))
        self.assertEqual(parameters[:2], ("session", "tx"))
        self.assertEqual(parameters[2:4], SQL_CLIENT_DATABASE_ROLES)
        self.assertIn("ostv_session_id", sql)
        self.assertIn("ostv_transaction_id", sql)

    def test_mutation_context_requires_both_session_identities(self):
        for session_id, transaction_id in (("session", ""), ("", "tx")):
            lease = _creation_handoff_support__Lease(
                [_creation_handoff_support__snapshot()]
            )
            with self.subTest(session_id=session_id, transaction_id=transaction_id):
                with self.assertRaisesRegex(ValueError, "both session identities"):
                    require_sql_client_editability(
                        lease, session_id=session_id, transaction_id=transaction_id
                    )
                self.assertEqual(lease.statements, [])


class ClientPermissionsStrictStatementTests(unittest.TestCase):
    def test_permission_snapshot_reads_only_the_single_row_identity_of_this_database(
        self,
    ):
        lease = _creation_handoff_support__Lease(
            [_creation_handoff_support__snapshot()]
        )
        require_sql_client_editability(strict_cursor(lease))
        sql, parameters = lease.statements[0]
        self.assertTrue(
            sql.endswith("permissions WHERE " + EXPECTED_DATABASE_METADATA_PREDICATE)
        )
        self.assertIn(
            "JOIN [ostv].[SchemaMigrations] sm ON sm.[Version]=m.[SchemaVersion]", sql
        )
        # 2 roles + 2 schemas + 5 marker names + (7+7+P+7+P) table names (P=4 protected)
        self.assertEqual(
            len(parameters),
            2
            + 2
            + 5
            + 3 * len(SQL_CLIENT_DIRECT_WRITE_TABLES)
            + 2 * len(SQL_CLIENT_PROTECTED_OSTV_TABLES),
        )
        self.assertLess(len(parameters), MAX_PARAMETERS)

    def test_session_context_binds_the_identities_before_the_snapshot_in_one_batch(
        self,
    ):
        lease = _creation_handoff_support__Lease(
            [_creation_handoff_support__snapshot()]
        )
        require_sql_client_editability(
            strict_cursor(lease), session_id="session-1", transaction_id="operation-1"
        )
        sql, parameters = lease.statements[0]
        self.assertTrue(sql.startswith("EXEC sys.sp_set_session_context"))
        self.assertLess(sql.index("ostv_session_id"), sql.index("ostv_transaction_id"))
        self.assertLess(
            sql.index("ostv_transaction_id"), sql.index("ostv_permission_snapshot")
        )
        self.assertEqual(parameters[:2], ("session-1", "operation-1"))
        # the context values are bound parameters, never interpolated text
        self.assertNotIn("session-1", sql)
        self.assertNotIn("operation-1", sql)

    def test_an_error_in_the_middle_of_the_permission_batch_is_not_lost(self):
        results = iter((True, True, RuntimeError("the role is missing")))

        class Cursor(_cleanup_support__CreationCursor):
            def nextset(self):
                result = next(results)
                if isinstance(result, Exception):
                    raise result
                return result

        with self.assertRaisesRegex(RuntimeError, "^the role is missing$"):
            apply_sql_client_permissions(Cursor(), "OSTV_CLIENT")

    def test_applying_permissions_binds_the_user_and_never_removes_privileges(self):
        cursor = _cleanup_support__CreationCursor()
        apply_sql_client_permissions(strict_cursor(cursor), "client];--'")
        sql = cursor.executed[0]
        self.assertEqual(cursor._last_params, ("client];--'",))
        self.assertNotIn("client]", sql)
        for forbidden in (
            "DROP ",
            "REVOKE",
            "ALTER SERVER ROLE",
            "DROP MEMBER",
            "ALTER AUTHORIZATION",
            "db_owner",
            "sysadmin",
            "dbcreator",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, sql)
        # dbo and the connecting creator's own login are never re-permissioned
        self.assertIn("IF @database_user=N'dbo' RETURN", sql)
        self.assertIn("SUSER_SID(@database_user)=SUSER_SID(ORIGINAL_LOGIN())", sql)
        self.assertIn(
            "THROW 51000, 'A dedicated SQL database user is required.', 1", sql
        )


class ClientPermissionsWriterModeTests(unittest.TestCase):
    """Survivors of the second-pass mutation sweep over client_permissions.py."""

    def _editable(self, **changes):
        snapshot = _creation_handoff_support__snapshot()
        for index, value in changes.items():
            snapshot[int(index.lstrip("i"))] = value
        require_sql_client_editability(_creation_handoff_support__Lease([snapshot]))

    def test_integer_match_helper_answers_with_real_booleans(self):
        self.assertIs(_sql_integer_values_match((1, 1), (1, 1)), True)
        self.assertIs(_sql_integer_values_match((1, 0), (1, 1)), False)
        self.assertIs(_sql_integer_values_match(None, (1, 1)), False)
        self.assertIs(_sql_integer_values_match(("1", 1), (1, 1)), False)

    def test_writer_mode_must_be_exactly_the_ost_only_mode_or_a_fully_validated_mixed_mode(
        self,
    ):

        # indexes 8/9/10 of the snapshot are WriterMode / AdapterState / catalog checksum
        accepted = (
            ("ost_visualizer_only", "disabled", None),
            ("mixed_application", "validated", COLLABORATION_RESOURCE_CATALOG_CHECKSUM),
        )
        for mode, state, checksum in accepted:
            with self.subTest(accepted=mode):
                self._editable(i8=mode, i9=state, i10=checksum)
        rejected = (
            ("foreign_mode", "validated", COLLABORATION_RESOURCE_CATALOG_CHECKSUM),
            ("mixed_application", "disabled", COLLABORATION_RESOURCE_CATALOG_CHECKSUM),
            ("mixed_application", "validated", "0" * 64),
            ("mixed_application", "validated", None),
            ("", "validated", COLLABORATION_RESOURCE_CATALOG_CHECKSUM),
        )
        for mode, state, checksum in rejected:
            with self.subTest(rejected=(mode, state, checksum)):
                with self.assertRaises(SqlInfrastructureError) as raised:
                    self._editable(i8=mode, i9=state, i10=checksum)
                self.assertEqual(
                    raised.exception.details.code, SqlErrorCode.SCHEMA_MISMATCH
                )

    def test_updateability_comparison_is_case_insensitive_read_write_only(self):
        self._editable(i7="read_write")
        self._editable(i7="READ_WRITE")
        for value in ("READ_ONLY", "", None):
            with (
                self.subTest(value=value),
                self.assertRaises(SqlInfrastructureError),
            ):
                self._editable(i7=value)


class ClientPermissionsOnRowsTests(unittest.TestCase):
    """The grants change the rights of a user and the check reads them back."""

    def setUp(self):
        self.server = SqlitePermissionServer()
        patched = self.server.patched()
        patched.__enter__()
        self.addCleanup(patched.__exit__, None, None, None)
        self.manager = self.server.manager()

    def run_as(self, login, action, *args, **kwargs):
        request = self.server.request(login)
        with (
            self.manager.connection(request, autocommit=True) as lease,
            lease.cursor() as cursor,
        ):
            action(cursor, *args, **kwargs)

    def set_up_client(self):
        self.server.add_user("client", CLIENT_SID)
        self.run_as("boss", apply_sql_client_permissions, "client")

    def test_the_grants_give_exactly_the_rights_of_an_editor(self):
        self.set_up_client()
        users, members, _rights = self.server.principals()
        self.assertEqual(
            users, [("dbo", BOSS_SID, "dbo"), ("client", CLIENT_SID, "dbo")]
        )
        self.assertEqual(
            members, [("db_datareader", "client"), ("db_datawriter", "client")]
        )
        self.assertEqual(
            {
                schema: self.server.rights("client", schema)
                for schema in ("dbo", "ostv")
            },
            {"dbo": {"VIEW DEFINITION"}, "ostv": {"VIEW DEFINITION"}},
        )
        everything = {"SELECT", "INSERT", "UPDATE", "DELETE"}
        self.assertEqual(
            {
                name: self.server.rights("client", f"ostv.[{name}]")
                for (name,) in self.server.rows(
                    "SELECT name FROM sys.tables WHERE schema_id=2"
                )
            },
            {
                "DatabaseMetadata": {"SELECT"},
                "SchemaMigrations": {"SELECT"},
                "ChangeFeedState": {"SELECT"},
                "ExternalAdapterState": {"SELECT"},
                "ChangeTransactions": {"SELECT", "INSERT", "VIEW CHANGE TRACKING"},
                "Sessions": everything,
                "Presence": everything,
                "Locks": everything,
                "EntityVersions": everything,
                "ChangeLog": everything,
                "UserBidWorkspaceState": everything,
                "UserPageWorkspaceState": everything,
            },
        )

    def test_a_second_run_changes_nothing_and_no_name_means_the_connected_user(self):
        self.set_up_client()
        before = self.server.principals()
        self.run_as("client", apply_sql_client_permissions, " ")
        self.assertEqual(self.server.principals(), before)

    def test_the_owner_keeps_the_rights_and_an_unknown_user_is_refused(self):
        for name, refusal in (
            ("dbo", None),
            ("boss", None),
            ("", None),
            ("guest", "A dedicated SQL database user is required"),
            ("INFORMATION_SCHEMA", "A dedicated SQL database user is required"),
            ("sys", "A dedicated SQL database user is required"),
            ("client", "The configured SQL database user does not exist"),
        ):
            with self.subTest(name=name):
                if refusal is None:
                    self.run_as("boss", apply_sql_client_permissions, name)
                else:
                    with self.assertRaises(SqlInfrastructureError):
                        self.run_as("boss", apply_sql_client_permissions, name)
                    self.assertIn(refusal, self.server.last_refusal)
                self.assertEqual(
                    self.server.principals(), ([("dbo", BOSS_SID, "dbo")], [], [])
                )

    def test_editing_needs_every_right_and_the_state_of_this_database(self):
        def sql(text, *params):
            return lambda server: server.rows(text, *params)

        def right(kind, permission, table):
            return lambda server: server.set_right(
                kind, [permission], f"ostv.[{table}]", "client"
            )

        def schema_right(schema):
            return lambda server: server.set_right(
                "DENY", ["VIEW DEFINITION"], schema, "client"
            )

        denied = SqlErrorCode.PERMISSION_DENIED
        mismatch = SqlErrorCode.SCHEMA_MISMATCH
        tracking = "UPDATE sys.change_tracking_databases SET "
        cases = (
            ("nothing", lambda _server: None, None),
            *(
                (
                    f"not in {role}",
                    sql("DELETE FROM sys.role_members WHERE role=?", role),
                    denied,
                )
                for role in ("db_datareader", "db_datawriter")
            ),
            ("dbo hidden", schema_right("dbo"), denied),
            ("ostv hidden", schema_right("ostv"), denied),
            (
                "other default schema",
                sql("UPDATE sys.database_principals SET default_schema_name='ostv'"),
                denied,
            ),
            *(
                (
                    f"{table} without {permission}",
                    right("DENY", permission, table),
                    denied,
                )
                for table in ("Sessions", "UserPageWorkspaceState")
                for permission in ("SELECT", "INSERT", "UPDATE", "DELETE")
            ),
            *(
                (
                    f"{table} with {permission}",
                    right("GRANT", permission, table),
                    denied,
                )
                for table in ("DatabaseMetadata", "ExternalAdapterState")
                for permission in ("INSERT", "UPDATE", "DELETE")
            ),
            *(
                (
                    f"marker {kind} {permission}",
                    right(kind, permission, "ChangeTransactions"),
                    denied,
                )
                for kind, permission in (
                    ("DENY", "SELECT"),
                    ("DENY", "INSERT"),
                    ("GRANT", "UPDATE"),
                    ("GRANT", "DELETE"),
                    ("DENY", "VIEW CHANGE TRACKING"),
                )
            ),
            (
                "a missing table",
                sql("DELETE FROM sys.tables WHERE schema_id=2 AND name='Locks'"),
                denied,
            ),
            (
                "read-only",
                lambda server: setattr(server, "updateability", "READ_ONLY"),
                mismatch,
            ),
            (
                "schema of another version",
                sql("UPDATE ostv.DatabaseMetadata SET SchemaVersion=2"),
                mismatch,
            ),
            (
                "metadata of another database",
                sql("UPDATE ostv.DatabaseMetadata SET DatabaseGuid='other'"),
                mismatch,
            ),
            (
                "tracking only in another database",
                sql(tracking + "database_id=4"),
                mismatch,
            ),
            ("14 days", sql(tracking + "retention_period=14"), mismatch),
            (
                "7 hours",
                sql(tracking + "retention_period_units_desc='HOURS'"),
                mismatch,
            ),
            ("no cleanup", sql(tracking + "is_auto_cleanup_on=0"), mismatch),
            (
                "another table tracked",
                sql("UPDATE sys.change_tracking_tables SET object_id='ostv.Locks'"),
                mismatch,
            ),
            (
                "snapshot only in another database",
                sql(
                    "UPDATE sys.databases SET snapshot_isolation_state=(database_id=4)"
                ),
                mismatch,
            ),
        )
        for name, change, expected in cases:
            with self.subTest(name):
                self.doCleanups()
                self.setUp()
                self.set_up_client()
                change(self.server)
                if expected is None:
                    self.run_as("client", require_sql_client_editability)
                    continue
                with self.assertRaises(SqlInfrastructureError) as raised:
                    self.run_as("client", require_sql_client_editability)
                self.assertEqual(raised.exception.details.code, expected)

    def test_a_checked_save_names_its_session_and_transaction_to_the_server(self):
        self.set_up_client()
        self.run_as(
            "client",
            require_sql_client_editability,
            session_id="session-1",
            transaction_id="operation-1",
        )
        self.assertEqual(
            self.server.session_context,
            {"ostv_session_id": "session-1", "ostv_transaction_id": "operation-1"},
        )
