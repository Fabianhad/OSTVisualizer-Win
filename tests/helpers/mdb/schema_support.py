import contextlib
import gc
import json
import shutil
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pyodbc

from ost_visualizer.infrastructure.database.sql_text import bracketed
from ost_visualizer.infrastructure.mdb.connection_manager import MdbConnectionManager
from ost_visualizer.infrastructure.mdb.database_creator import (
    DatabaseCreator,
)
from ost_visualizer.infrastructure.mdb.exporters.ost_exporter import OstExporter
from ost_visualizer.infrastructure.mdb.importers.ost_importer import OstImporter
from ost_visualizer.infrastructure.mdb.mdb_reader import MdbReader
from ost_visualizer.infrastructure.mdb.mdb_writer import MdbWriter
from ost_visualizer.infrastructure.mdb.xml_documents import (
    parse_xml_file,
)
from tests.paths import FIXTURES_ROOT

_FOREIGN_KEY_TYPE = 2


pyodbc.pooling = False

try:
    import win32com.client as _win32_client
except ImportError:
    _win32_client = None
_ACCESS_DRIVER = "Microsoft Access Driver (*.mdb, *.accdb)"
_REFERENCE_SCHEMA_FIXTURE = FIXTURES_ROOT / "reference_mdb_schema.json"
_KEY_TABLES = (
    "Bids",
    "BidPages",
    "BidPageSettings",
    "BidAreas",
    "Employees",
    "PayClasses",
    "BidEmployees",
    "BidTakeoffs",
    "BidConditions",
    "BidConditionFolders",
    "CdnTypes",
    "BidLayers",
    "BidSettings",
    "BidNamedViews",
    "BidHotLinks",
)


_EXTRACT_MDB_METADATA_SELECT_SQL = "SELECT COUNT(*) AS [Count] FROM {table_name}"
_EXTRACT_MDB_METADATA_SELECT_2_SQL = "SELECT MAX([UID]) AS [MaxUID] FROM {table_name}"
_NEXT_TABLE_UID_SQL = "SELECT MAX([UID]) FROM {table_name}"


def _export_did_not_preserve_bids_estimatoruid() -> AssertionError:
    return AssertionError("export did not preserve Bids.EstimatorUID")


def _export_did_not_preserve_employees_uid() -> AssertionError:
    return AssertionError("export did not preserve Employees.UID")


def _export_did_not_preserve_payclasses_name() -> AssertionError:
    return AssertionError("export did not preserve PayClasses.Name")


def _failed_to_create_import_target_mdb() -> AssertionError:
    return AssertionError("failed to create import target MDB")


def _imported_employee_row_was_not_found() -> AssertionError:
    return AssertionError("imported employee row was not found")


def _imported_estimator_does_not_point() -> AssertionError:
    return AssertionError("imported estimator does not point to employee")


def _failed_to_create_app_compatibility_mdb() -> AssertionError:
    return AssertionError("failed to create app compatibility MDB")


def _mdb_is_not_available(label, source_path) -> AssertionError:
    return AssertionError(f"{label} MDB is not available at {source_path}")


def _ost_import_failed() -> AssertionError:
    return AssertionError("OST import failed")


def _imported_bid_row_was_not_found() -> AssertionError:
    return AssertionError("imported bid row was not found")


class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def fetchall(self):
        return self._rows


class _FakeCursor:
    def __init__(self, tables, columns_by_table):
        self._tables = tables
        self._columns_by_table = columns_by_table

    def __enter__(self):
        return self

    def __exit__(self, _exc_type, _exc, _tb):
        return False

    def tables(self, tableType=None):
        self.table_type = tableType
        return _FakeResult(
            [SimpleNamespace(table_name=table_name) for table_name in self._tables]
        )

    def columns(self, table):
        return _FakeResult(
            [
                SimpleNamespace(column_name=column_name)
                for column_name in self._columns_by_table.get(table, set())
            ]
        )


class _FakeConnection:
    def __init__(self, tables, columns_by_table):
        self._tables = set(tables)
        self._columns_by_table = {
            table: set(columns) for table, columns in columns_by_table.items()
        }

    def cursor(self):
        return _FakeCursor(self._tables, self._columns_by_table)


def _access_available() -> bool:
    return _ACCESS_DRIVER in pyodbc.drivers() and _win32_client is not None


def _connect_mdb(path: Path):
    return pyodbc.connect(
        f"DRIVER={{{_ACCESS_DRIVER}}};DBQ={path};",
        autocommit=False,
    )


def _fetch_dicts(cursor, sql: str, *params):
    cursor.execute(sql, *params)
    column_names = [column[0] for column in cursor.description]
    return [
        {column_names[index]: row[index] for index in range(len(column_names))}
        for row in cursor.fetchall()
    ]


def _extract_mdb_metadata(path: Path) -> dict:
    connection = _connect_mdb(path)
    cursor = connection.cursor()
    try:
        table_names = sorted(
            row.table_name
            for row in cursor.tables(tableType="TABLE")
            if not row.table_name.startswith("MSys")
        )
        metadata = {"tables": table_names, "key_tables": {}}
        adox = _win32_client.Dispatch("ADOX.Catalog")
        try:
            adox.ActiveConnection = (
                f"Provider=Microsoft.ACE.OLEDB.12.0;Data Source={path};"
            )
            adox_tables = {
                adox.Tables(index).Name for index in range(adox.Tables.Count)
            }
            for table_name in _KEY_TABLES:
                if table_name not in adox_tables:
                    continue
                table = adox.Tables(table_name)
                columns = [
                    {
                        "name": column.column_name,
                        "type": column.type_name,
                        "nullable": int(column.nullable),
                    }
                    for column in cursor.columns(table=table_name)
                ]
                indexes = []
                for index_number in range(table.Indexes.Count):
                    index = table.Indexes(index_number)
                    index_columns = [
                        index.Columns(column_number).Name
                        for column_number in range(index.Columns.Count)
                    ]
                    indexes.append(
                        {
                            "name": index.Name,
                            "unique": bool(index.Unique),
                            "primary": bool(index.PrimaryKey),
                            "columns": tuple(index_columns),
                        }
                    )
                relationships = []
                for key_number in range(table.Keys.Count):
                    key = table.Keys(key_number)
                    if int(key.Type) != _FOREIGN_KEY_TYPE:
                        continue
                    key_columns = [
                        key.Columns(column_number).Name
                        for column_number in range(key.Columns.Count)
                    ]
                    related_columns = [
                        key.Columns(column_number).RelatedColumn
                        for column_number in range(key.Columns.Count)
                    ]
                    relationships.append(
                        {
                            "name": key.Name,
                            "columns": tuple(key_columns),
                            "related_table": key.RelatedTable,
                            "related_columns": tuple(related_columns),
                            "delete_rule": int(key.DeleteRule),
                            "update_rule": int(key.UpdateRule),
                        }
                    )
                row_count = _fetch_dicts(
                    cursor,
                    _EXTRACT_MDB_METADATA_SELECT_SQL.format(
                        table_name=bracketed(table_name)
                    ),
                )[0]["Count"]
                max_uid = None
                if any(column["name"] == "UID" for column in columns):
                    max_uid = _fetch_dicts(
                        cursor,
                        _EXTRACT_MDB_METADATA_SELECT_2_SQL.format(
                            table_name=bracketed(table_name)
                        ),
                    )[0]["MaxUID"]
                metadata["key_tables"][table_name] = {
                    "columns": columns,
                    "indexes": indexes,
                    "relationships": relationships,
                    "row_count": row_count,
                    "max_uid": max_uid,
                }
        finally:
            with contextlib.suppress(Exception):
                adox.ActiveConnection.Close()
            adox = None
        return metadata
    finally:
        connection.rollback()
        cursor.close()
        connection.close()
        gc.collect()


def _column_names(table_metadata: dict) -> set[str]:
    return {column["name"] for column in table_metadata["columns"]}


def _unique_index_columns(table_metadata: dict) -> set[tuple[str, ...]]:
    return {
        tuple(index["columns"])
        for index in table_metadata["indexes"]
        if index["unique"]
    }


def _primary_index_columns(table_metadata: dict) -> set[tuple[str, ...]]:
    return {
        tuple(index["columns"])
        for index in table_metadata["indexes"]
        if index["primary"]
    }


def _relationship_targets(table_metadata: dict) -> set[tuple[tuple[str, ...], str]]:
    return {
        (tuple(relationship["columns"]), relationship["related_table"])
        for relationship in table_metadata["relationships"]
    }


def _load_reference_schema_fixture() -> dict:
    return json.loads(_REFERENCE_SCHEMA_FIXTURE.read_text(encoding="utf-8"))


def _dao_created_schema_snapshot(path: Path) -> dict:
    engine = _win32_client.Dispatch("DAO.DBEngine.120")
    database = engine.OpenDatabase(str(path))
    try:
        table_names = sorted(
            table_def.Name
            for table_number in range(database.TableDefs.Count)
            for table_def in [database.TableDefs(table_number)]
            if not table_def.Name.startswith("MSys")
        )
        relationships = []
        for relation_number in range(database.Relations.Count):
            relation = database.Relations(relation_number)
            field = relation.Fields(0)
            relationships.append(
                {
                    "name": relation.Name,
                    "child_table": relation.ForeignTable,
                    "child_column": field.ForeignName,
                    "parent_table": relation.Table,
                    "parent_column": field.Name,
                }
            )
        relationship_names = {relationship["name"] for relationship in relationships}
        uid_required_tables = []
        field_defaults = []
        primary_index_definitions = []
        explicit_indexes = []
        total_fields = 0
        total_indexes = 0
        total_primary_indexes = 0
        for table_name in table_names:
            table_def = database.TableDefs(table_name)
            total_fields += table_def.Fields.Count
            uid_field = table_def.Fields("UID")
            if bool(uid_field.Required):
                uid_required_tables.append(table_name)
            for field_number in range(table_def.Fields.Count):
                field = table_def.Fields(field_number)
                default_value = str(field.DefaultValue or "")
                if default_value:
                    field_defaults.append(
                        {
                            "table": table_name,
                            "field": field.Name,
                            "default": default_value,
                        }
                    )
            for index_number in range(table_def.Indexes.Count):
                index = table_def.Indexes(index_number)
                total_indexes += 1
                fields = [
                    index.Fields(field_number).Name
                    for field_number in range(index.Fields.Count)
                ]
                if bool(index.Primary):
                    total_primary_indexes += 1
                    primary_index_definitions.append(
                        {
                            "table": table_name,
                            "fields": fields,
                            "unique": bool(index.Unique),
                            "required": bool(index.Required),
                            "ignore_nulls": bool(index.IgnoreNulls),
                            "foreign": bool(index.Foreign),
                            "clustered": bool(index.Clustered),
                        }
                    )
                elif index.Name not in relationship_names:
                    explicit_indexes.append(
                        {
                            "table": table_name,
                            "name": index.Name,
                            "unique": bool(index.Unique),
                            "fields": fields,
                        }
                    )
        return {
            "table_count": len(table_names),
            "field_count": total_fields,
            "index_count": total_indexes,
            "primary_index_count": total_primary_indexes,
            "relationship_count": len(relationships),
            "uid_required_tables": uid_required_tables,
            "field_defaults": sorted(
                field_defaults,
                key=lambda item: (item["table"], item["field"]),
            ),
            "primary_index_definitions": sorted(
                primary_index_definitions,
                key=lambda item: item["table"],
            ),
            "explicit_indexes": sorted(
                explicit_indexes,
                key=lambda item: (item["table"], item["name"], item["fields"]),
            ),
            "relationships": sorted(
                relationships,
                key=lambda item: item["name"],
            ),
        }
    finally:
        database.Close()


def _next_table_uid(cursor, table_name: str) -> int:
    cursor.execute(_NEXT_TABLE_UID_SQL.format(table_name=bracketed(table_name)))
    row = cursor.fetchone()
    return int(row[0]) + 1000 if row and row[0] is not None else 1000


def _seed_minimal_bid(cursor) -> dict[str, int]:
    bid_uid = _next_table_uid(cursor, "Bids")
    page_uid = _next_table_uid(cursor, "BidPages")
    area_uid = _next_table_uid(cursor, "BidAreas")
    settings_uid = _next_table_uid(cursor, "BidPageSettings") + 5000
    pay_class_uid = _next_table_uid(cursor, "PayClasses")
    employee_uid = _next_table_uid(cursor, "Employees")
    cursor.execute(
        "INSERT INTO [Bids] ([UID], [JobName], [EstimatorUID]) "
        "VALUES (?, 'Compatibility Bid', NULL)",
        bid_uid,
    )
    cursor.execute(
        "INSERT INTO [BidPages] ([UID], [BidUID], [Name], [Sequence]) "
        "VALUES (?, ?, 'Sheet A', 1)",
        page_uid,
        bid_uid,
    )
    cursor.execute(
        "INSERT INTO [BidPages] ([UID], [BidUID], [Name], [Sequence]) "
        "VALUES (?, ?, 'Sheet B', 2)",
        page_uid + 1,
        bid_uid,
    )
    cursor.execute(
        "INSERT INTO [BidAreas] ([UID], [BidUID], [Name], [Sequence]) "
        "VALUES (?, ?, 'Area A', 1)",
        area_uid,
        bid_uid,
    )
    cursor.execute(
        "INSERT INTO [BidAreas] ([UID], [BidUID], [Name], [Sequence]) "
        "VALUES (?, ?, 'Area B', 2)",
        area_uid + 1,
        bid_uid,
    )
    cursor.execute(
        "INSERT INTO [BidPageSettings] "
        "([UID], [BidPageUID], [BidAreaUID], [BidAreaSelected]) "
        "VALUES (?, ?, ?, 2)",
        settings_uid,
        page_uid + 1,
        area_uid + 1,
    )
    cursor.execute(
        "INSERT INTO [PayClasses] ([UID], [Name]) VALUES (?, 'Compat Pay')",
        pay_class_uid,
    )
    cursor.execute(
        "INSERT INTO [Employees] "
        "([UID], [PayClassUID], [EmployeeNo], [FirstName], [LastName]) "
        "VALUES (?, ?, 'C5000', 'Compat', 'Employee')",
        employee_uid,
        pay_class_uid,
    )
    cursor.execute(
        "UPDATE [Bids] SET [EstimatorUID]=? WHERE [UID]=?",
        employee_uid,
        bid_uid,
    )
    return {
        "bid_uid": bid_uid,
        "page_uid": page_uid,
        "area_uid": area_uid,
        "employee_uid": employee_uid,
    }


def _prepare_round_trip_source(
    label: str, source_path_text: str | None, temp_path: Path
) -> Path:
    if source_path_text is None:
        db_path = temp_path / "app_created.mdb"
        if not DatabaseCreator().create_database(db_path, "Compat"):
            raise _failed_to_create_app_compatibility_mdb()
    else:
        source_path = Path(source_path_text)
        if not source_path.exists():
            raise _mdb_is_not_available(label, source_path)
        db_path = temp_path / f"{label}.mdb"
        shutil.copy2(source_path, db_path)
    return db_path


def _seed_round_trip_database(db_path: Path) -> dict:
    connection = _connect_mdb(db_path)
    cursor = connection.cursor()
    try:
        ids = _seed_minimal_bid(cursor)
        connection.commit()
    finally:
        cursor.close()
        connection.close()
    return ids


def _export_round_trip(label: str, db_path: Path, ids: dict, temp_path: Path) -> Path:
    reader = MdbReader()
    try:
        raw_data = reader.get_raw_bid_data(str(db_path), str(ids["bid_uid"]))
    finally:
        reader.close_connection(str(db_path))
    ost_path = temp_path / f"{label}.ost"
    export_result = OstExporter(SimpleNamespace()).export(raw_data, str(ost_path))
    if not export_result.success:
        raise AssertionError(export_result.error_message)
    root = parse_xml_file(ost_path).getroot()
    if root.find("./Bid").get("EstimatorUID") != str(ids["employee_uid"]):
        raise _export_did_not_preserve_bids_estimatoruid()
    if root.find("./Employees/Employee").get("UID") != str(ids["employee_uid"]):
        raise _export_did_not_preserve_employees_uid()
    if root.find("./PayClasses/PayClass").get("Name") != "Compat Pay":
        raise _export_did_not_preserve_payclasses_name()
    return ost_path


def _import_round_trip(label: str, ost_path: Path, temp_path: Path) -> Path:
    imported_path = temp_path / f"{label}_imported.mdb"
    if not DatabaseCreator().create_database(imported_path, "Imported"):
        raise _failed_to_create_import_target_mdb()
    writer = MdbWriter()
    try:
        if not OstImporter(writer).import_ost(str(ost_path), str(imported_path)):
            raise _ost_import_failed()
    finally:
        writer._conn_manager.close()
    return imported_path


def _assert_imported_estimator(imported_path: Path) -> None:
    connection = _connect_mdb(imported_path)
    cursor = connection.cursor()
    try:
        rows = _fetch_dicts(
            cursor,
            "SELECT [EstimatorUID] FROM [Bids] WHERE [JobName]='Compatibility Bid'",
        )
        if len(rows) != 1:
            raise _imported_bid_row_was_not_found()
        estimator_uid = rows[0]["EstimatorUID"]
        employee_rows = _fetch_dicts(
            cursor,
            "SELECT [UID], [PayClassUID] FROM [Employees] WHERE [EmployeeNo]='C5000'",
        )
    finally:
        connection.rollback()
        cursor.close()
        connection.close()
    if len(employee_rows) != 1:
        raise _imported_employee_row_was_not_found()
    if estimator_uid != employee_rows[0]["UID"]:
        raise _imported_estimator_does_not_point()


def _run_employee_estimator_round_trip_for_label(
    label: str, source_path_text: str | None
) -> None:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp_dir:
        temp_path = Path(temp_dir)
        db_path = _prepare_round_trip_source(label, source_path_text, temp_path)
        ids = _seed_round_trip_database(db_path)
        ost_path = _export_round_trip(label, db_path, ids, temp_path)
        imported_path = _import_round_trip(label, ost_path, temp_path)
        _assert_imported_estimator(imported_path)


__all__ = [
    "MdbConnectionManager",
]
