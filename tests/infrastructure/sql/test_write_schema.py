import os
import unittest

from ost_visualizer.infrastructure.sql.errors import (
    SqlErrorCode,
    SqlInfrastructureError,
)
from ost_visualizer.infrastructure.sql.schema_definition import SQL_SCHEMA_V1
from ost_visualizer.infrastructure.sql.write_schema import CurrentSqlWriteSchema

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from ost_visualizer.infrastructure.mdb.database_creator import (
    get_reference_schema_model,
)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class WriteSchemaSqlCleanupTests(unittest.TestCase):
    def test_sql_write_schema_exposes_columns_to_shared_write_mixins(self):
        schema = CurrentSqlWriteSchema(SQL_SCHEMA_V1.core_schema)
        expected_columns = {
            "Bids": {"UID", "JobName"},
            "BidPages": {"UID", "BidUID"},
            "BidConditions": {"UID", "BidUID", "Name", "Type"},
            "BidTakeoffs": {"UID", "Position"},
        }
        for table, required in expected_columns.items():
            with self.subTest(table=table):
                self.assertTrue(required.issubset(schema.get_columns(table)))
                self.assertTrue(schema.table_exists(table))
                self.assertFalse(schema.optional_table_missing(table))
        mutable = schema.get_columns("Bids")
        mutable.add("Injected")
        self.assertNotIn("Injected", schema.get_columns("Bids"))
        columns, types = schema.table_info("Bids")
        self.assertEqual(columns, schema.get_columns("Bids"))
        self.assertEqual(set(types), columns)
        self.assertEqual(types["UID"], "int")
        self.assertEqual(types["JobName"], "nvarchar")
        # Callers receive copies and cannot corrupt the canonical column set.
        columns.add("Injected")
        self.assertNotIn("Injected", schema.get_columns("Bids"))

    def test_optional_helpers_never_substitute_defaults_for_missing_schema(self):
        schema = CurrentSqlWriteSchema(SQL_SCHEMA_V1.core_schema)
        self.assertEqual(schema.optional_column("Bids", "UID", "NULL"), "[UID]")
        self.assertEqual(
            schema.optional_column("Bids", "UID", "NULL", alias="BidId"),
            "[UID] AS [BidId]",
        )
        self.assertEqual(
            schema.order_by_existing("BidPages", ("BidUID", "UID"), "UID"),
            "[BidUID], [UID]",
        )
        for call in (
            lambda: schema.optional_column("Bids", "Missing", "NULL"),
            lambda: schema.optional_column("Missing", "UID", "NULL"),
            lambda: schema.order_by_existing("Bids", ("UID", "Missing"), "UID"),
            lambda: schema.optional_table_missing("Missing"),
            lambda: schema.table_info("Missing"),
            lambda: schema.get_columns("Missing"),
            lambda: schema.log_optional_write_skip("Bids", "UID", "update"),
        ):
            with self.subTest(call=call):
                with self.assertRaises(SqlInfrastructureError) as raised:
                    call()
                self.assertEqual(
                    raised.exception.details.code, SqlErrorCode.SCHEMA_MISMATCH
                )
                self.assertTrue(raised.exception.read_only_required)


class WriteSchemaDatabaseDescriptorTests(unittest.TestCase):
    def test_current_write_schema_rejects_noncanonical_fields(self):
        schema = CurrentSqlWriteSchema(get_reference_schema_model())
        self.assertIs(schema.column_exists("Bids", "UID"), True)
        self.assertIs(schema.column_exists("Bids", "NotAColumn"), False)
        with self.assertRaisesRegex(
            SqlInfrastructureError, r"does not support dbo\.Bids\.NotAColumn"
        ) as raised:
            schema.require_column("Bids", "NotAColumn")
        self.assertEqual(raised.exception.details.code, SqlErrorCode.SCHEMA_MISMATCH)
        for call in (
            lambda: schema.require_table("NotATable"),
            lambda: schema.column_exists("NotATable", "UID"),
        ):
            with (
                self.subTest(call=call),
                self.assertRaisesRegex(
                    SqlInfrastructureError,
                    r"^The current SQL schema does not support dbo\.NotATable\.$",
                ),
            ):
                call()
        self.assertFalse(schema.table_exists("NotATable"))
        self.assertTrue(schema.table_exists("Bids"))


class WriteSchemaEveryTableTests(unittest.TestCase):
    def test_every_model_table_answers_through_every_helper(self):
        model = SQL_SCHEMA_V1.core_schema
        schema = CurrentSqlWriteSchema(model)
        for table in model.tables:
            names = {column.name for column in table.columns}
            with self.subTest(table=table.name):
                self.assertIs(schema.table_exists(table.name), True)
                self.assertIs(schema.optional_table_missing(table.name), False)
                schema.require_table(table.name)
                self.assertEqual(schema.get_columns(table.name), names)
                columns, types = schema.table_info(table.name)
                self.assertEqual((columns, set(types)), (names, names))
                for column in sorted(names):
                    self.assertIs(schema.column_exists(table.name, column), True)
                    schema.require_column(table.name, column)
                    self.assertEqual(
                        schema.optional_column(table.name, column, "NULL"),
                        f"[{column}]",
                    )
                self.assertEqual(
                    schema.order_by_existing(table.name, tuple(sorted(names)), "x"),
                    ", ".join(f"[{column}]" for column in sorted(names)),
                )
                for absent in ("BidUID", "NotAColumn"):
                    if absent not in names:
                        self.assertIs(schema.column_exists(table.name, absent), False)

    def test_the_six_v1_tables_without_bid_uid_answer_false(self):
        schema = CurrentSqlWriteSchema(SQL_SCHEMA_V1.core_schema)
        for table in (
            "BidPageSettings",
            "BidPercents",
            "BidTimeCards",
            "BidTypAreaCounts",
            "Bids",
            "Employees",
        ):
            with self.subTest(table=table):
                self.assertIs(schema.column_exists(table, "BidUID"), False)


class WriteSchemaAnswerTypeTests(unittest.TestCase):
    """Survivor of the second-pass mutation sweep over write_schema.py."""

    def test_existence_answers_are_real_booleans_and_missing_tables_never_look_optional(
        self,
    ):
        schema = CurrentSqlWriteSchema(SQL_SCHEMA_V1.core_schema)
        self.assertIs(schema.table_exists("Bids"), True)
        self.assertIs(
            schema.table_exists("Sessions"), False
        )  # ostv tables are not write-schema tables
        self.assertIs(schema.optional_table_missing("Bids"), False)
        self.assertIs(schema.column_exists("Bids", "UID"), True)
        with self.assertRaises(SqlInfrastructureError):
            schema.optional_table_missing("Sessions")
