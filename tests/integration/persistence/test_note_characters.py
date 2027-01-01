"""Bid, condition and zone notes and bid comments use the bytes On-Screen Takeoff
stores (Windows-1252), on Access and shared databases."""

import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import tests.helpers.mdb.schema_support as access
from ost_visualizer.application.dtos.create_condition_spec_dto import (
    CreateConditionSpec,
)
from ost_visualizer.application.dtos.import_result import ImportStatus
from ost_visualizer.application.dtos.insert_annotation_spec_dto import (
    InsertAnnotationSpec,
)
from ost_visualizer.application.dtos.update_condition_dto import UpdateConditionDto
from ost_visualizer.application.utils.user_text import shared_user_text
from ost_visualizer.domain.services import uom_service
from ost_visualizer.infrastructure.database.sql_text import bracketed
from ost_visualizer.infrastructure.mdb.exporters.ost_exporter import OstExporter
from ost_visualizer.infrastructure.mdb.importers.ost_importer import OstImporter
from tests.helpers import skips
from tests.helpers.sql.sqlite_v1_database import (
    V1SqliteDatabase,
    sql_reader_on,
    sql_writer_on,
)

_NOTE = "Cost 5 € and “quoted” text\u2019s é"
_NOTE_BYTES = b"Cost 5 \x80 and \x93quoted\x94 text\x92s \xe9"
_UNASSIGNED_BYTES = b"a\x81b\x8dc\x8fd\x90e\x9d"
_OHM = "10 \u03a9"
_FIELDS = (
    ("Bids", "Notes"),
    ("BidConditions", "Notes"),
    ("BidZones", "Notes"),
    ("BidComments", "Comment"),
)
_SELECT_SQL = "SELECT {column} FROM {table} ORDER BY [UID]"
_UPDATE_SQL = "UPDATE {table} SET {column}=?"
_ZONE_SQL = "INSERT INTO [BidZones] ([UID],[BidUID],[Name]) VALUES (901,?,'Zone')"
_COMMENT_SQL = (
    "INSERT INTO [BidComments] ([UID],[BidUID],[BidPageUID],[UserName]) "
    "SELECT 902,?,[UID],'Me' FROM [BidPages]"
)


class _NoteCharacters:
    def setUp(self):
        directory = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.open_backend()
        self.source = self.database("source")
        self.bid = self.writer(self.source).create_bid(
            self.source,
            None,
            {
                "job_name": "Source",
                "notes": "plain",
                "pages": [{"name": "Page", "width": 42.0, "height": 30.0}],
            },
        )
        self.condition = self.writer(self.source).insert_condition(
            self.source,
            self.bid,
            CreateConditionSpec(name="Wall", condition_type=0),
        )
        for statement in (_ZONE_SQL, _COMMENT_SQL):
            self.execute(self.source, statement, int(self.bid))

    def store(self, data, fields=_FIELDS):
        for table, column in fields:
            self.execute(
                self.source,
                _UPDATE_SQL.format(table=bracketed(table), column=bracketed(column)),
                data,
            )

    def stored(self, database, table, column):
        rows = self.execute(
            database,
            _SELECT_SQL.format(table=bracketed(table), column=bracketed(column)),
        )
        return [None if row[0] is None else bytes(row[0]) for row in rows]

    def stored_fields(self, database):
        return {field: self.stored(database, *field) for field in _FIELDS}

    def export(self):
        path = self.directory / "exported.ost"
        result = OstExporter(uom_service).export(
            self.reader(self.source).get_raw_bid_data(self.source, self.bid),
            str(path),
        )
        self.assertTrue(result.success, result.error_message)
        return path

    def test_bid_and_condition_notes_are_read_as_typed(self):
        self.store(_NOTE_BYTES)
        reader = self.reader(self.source)
        hierarchy = self.hierarchy(self.source)
        self.assertEqual([bid.notes for bid in hierarchy.orphan_bids], [_NOTE])
        self.assertEqual(
            reader.get_cover_sheet_data(self.source, self.bid).notes, _NOTE
        )
        conditions = reader.get_bid_data(self.source, self.bid)[0]
        self.assertEqual([c.notes for c in conditions.values()], [_NOTE])

    def test_the_cover_sheet_stores_the_bytes_of_on_screen_takeoff(self):
        self.assertTrue(
            self.writer(self.source).save_cover_sheet(
                self.source, self.bid, {"notes": _NOTE}
            )
        )
        self.assertEqual(self.stored(self.source, "Bids", "Notes"), [_NOTE_BYTES])

    def test_a_new_bid_stores_the_bytes_of_on_screen_takeoff(self):
        self.writer(self.source).create_bid(
            self.source, None, {"job_name": "Second", "notes": _NOTE}
        )
        self.assertEqual(
            self.stored(self.source, "Bids", "Notes"), [b"plain", _NOTE_BYTES]
        )

    def test_new_and_changed_conditions_store_the_bytes_of_on_screen_takeoff(self):
        writer = self.writer(self.source)
        changes = UpdateConditionDto()
        changes.set("notes", _NOTE)
        self.assertTrue(
            writer.update_condition(self.source, self.bid, self.condition, changes)
        )
        writer.insert_condition(
            self.source,
            self.bid,
            CreateConditionSpec(name="Slab", condition_type=2, notes=_NOTE),
        )
        self.assertEqual(
            self.stored(self.source, "BidConditions", "Notes"), [_NOTE_BYTES] * 2
        )

    def test_a_bid_is_exported_whichever_field_holds_the_characters(self):
        for field in _FIELDS:
            with self.subTest(field=field):
                self.store(None)
                self.store(_NOTE_BYTES, (field,))
                self.assertEqual(
                    self.export().read_text(encoding="utf-8").count(_NOTE), 1
                )

    def test_export_and_import_keep_every_stored_byte(self):
        for number, data in enumerate((_NOTE_BYTES, _UNASSIGNED_BYTES)):
            with self.subTest(data=data):
                self.store(data)
                target = self.database(f"target{number}")
                self.import_file(self.export(), target)
                self.assertEqual(
                    self.stored_fields(target), {field: [data] for field in _FIELDS}
                )

    def test_duplicate_bid_keeps_every_stored_byte(self):
        for data in (_NOTE_BYTES, _UNASSIGNED_BYTES):
            with self.subTest(data=data):
                self.store(data)
                before = {
                    field: len(rows)
                    for field, rows in self.stored_fields(self.source).items()
                }
                self.assertTrue(
                    self.writer(self.source).duplicate_bid(self.source, self.bid)
                )
                self.assertEqual(
                    self.stored_fields(self.source),
                    {field: [data] * (count + 1) for field, count in before.items()},
                )

    def test_an_import_with_a_character_that_cannot_be_stored_is_refused(self):
        self.store(b"ohm sign here")
        exported = self.export().read_text(encoding="utf-8")
        self.assertEqual(exported.count("ohm sign here"), len(_FIELDS))
        target = self.database("target")
        for number, field in enumerate(_FIELDS):
            with self.subTest(field=field):
                self.store(b"plain")
                self.store(b"ohm sign here", (field,))
                path = self.export()
                path.write_text(
                    path.read_text(encoding="utf-8").replace("ohm sign here", _OHM),
                    encoding="utf-8",
                )
                message = self.refused_import(path, target)
                self.assertIn('"\u03a9" (U+03A9)', message)
                self.assertEqual(self.stored(target, "Bids", "Notes"), [], number)

    def test_an_import_with_a_text_or_callout_that_cannot_be_stored_is_refused(self):
        ((page,),) = self.execute(self.source, "SELECT [UID] FROM [BidPages]")
        target = self.database("target")
        for kind, table, position in (
            ("text", "BidTexts", [1.0, 2.0, 80.0, 24.0, 0.0]),
            ("callout", "BidCallOuts", [1.0, 2.0, 80.0, 24.0, 5.0, 6.0]),
        ):
            with self.subTest(kind=kind):
                self.execute(self.source, "DELETE FROM [BidTexts]")
                self.writer(self.source).insert_annotations(
                    self.source,
                    self.bid,
                    [
                        InsertAnnotationSpec(
                            page_uid=str(page),
                            annotation_type=kind,
                            position=position,
                            color="#123456",
                            width=1,
                            properties={"Text": "ohm sign here"},
                        )
                    ],
                )
                path = self.export()
                exported = path.read_text(encoding="utf-8")
                self.assertEqual(exported.count("ohm sign here"), 1)
                path.write_text(
                    exported.replace("ohm sign here", _OHM), encoding="utf-8"
                )
                self.assertIn('"\u03a9" (U+03A9)', self.refused_import(path, target))
                self.assertEqual(self.stored(target, table, "Name"), [])


@skips.requires_access
class AccessNoteCharactersTests(_NoteCharacters, unittest.TestCase):
    def open_backend(self):
        self.connections = access.MdbConnectionManager()
        self.addCleanup(self.connections.close)

    def database(self, name):
        path = self.directory / f"{name}.mdb"
        self.assertTrue(access.DatabaseCreator().create_database(path, name))
        return str(path)

    def writer(self, _database):
        return access.MdbWriter(self.connections)

    def reader(self, _database):
        return access.MdbReader(self.connections)

    def hierarchy(self, database):
        return self.reader(database).parse_file(database)[0]

    def execute(self, database, statement, *values):
        self.connections.close_database(database)
        with closing(access._connect_mdb(Path(database))) as connection:
            cursor = connection.cursor().execute(statement, *values)
            rows = cursor.fetchall() if cursor.description else []
            connection.commit()
            return rows

    def import_file(self, path, target):
        self.assertTrue(OstImporter(self.writer(target)).import_ost(str(path), target))

    def refused_import(self, path, target):
        with self.assertLogs("ost_visualizer", level="ERROR"):
            result = OstImporter(self.writer(target)).import_ost(str(path), target)
        self.assertIs(result.status, ImportStatus.UNEXPECTED)
        return result.message


class SharedDatabaseNoteCharactersTests(_NoteCharacters, unittest.TestCase):
    def open_backend(self):
        self.databases = {}

    def database(self, name):
        database = self.databases[name] = V1SqliteDatabase()
        self.addCleanup(database.close)
        database.insert("Settings", NextBidNo=1)
        return name

    def writer(self, database):
        return sql_writer_on(self.databases[database])

    def reader(self, database):
        return sql_reader_on(self.databases[database])

    def hierarchy(self, database):
        reader = self.reader(database)
        with reader._connection(database) as lease:
            return reader._parse_hierarchy(lease, database)

    def execute(self, database, statement, *values):
        connection = self.databases[database].connection
        rows = connection.execute(statement, values).fetchall()
        connection.commit()
        return rows

    def _import(self, path, target):
        recorder = SimpleNamespace(record=lambda *_args, **_kwargs: None)
        return OstImporter(self.writer(target)).import_ost_mutation(
            str(path), target, None, recorder
        )

    def export(self):
        # sqlite gives a stored date back as text; SQL Server gives a datetime.
        self.execute(self.source, "UPDATE [Bids] SET [CreateDateTime]=NULL")
        return super().export()

    def import_file(self, path, target):
        self.assertEqual(len(self._import(path, target)["bid_uids"]), 1)

    def refused_import(self, path, target):
        with self.assertRaises(ValueError) as caught:
            self._import(path, target)
        return shared_user_text(caught.exception)


if __name__ == "__main__":
    unittest.main()
