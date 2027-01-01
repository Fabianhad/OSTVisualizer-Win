import copy
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from ost_visualizer.application.dtos.left_out_notes_dto import LeftOutNotes
from ost_visualizer.domain.services import uom_service
from ost_visualizer.infrastructure.database.bid_owned_identity import (
    DanglingBidOwnedReferenceError,
)
from ost_visualizer.infrastructure.mdb.exporters.ost_exporter import OstExporter
from ost_visualizer.infrastructure.mdb.importers.ost_importer import OstImporter
from ost_visualizer.infrastructure.mdb.schema_contract import (
    PAGE_SECTIONS,
    RAW_BID_TABLES,
    singular,
)
from ost_visualizer.infrastructure.mdb.xml_documents import parse_xml_file
from tests.helpers.sql.sqlite_v1_database import (
    V1_MODEL,
    V1SqliteDatabase,
    bid_owned_tables,
    seed_bid_tree,
    seed_global_rows,
    sql_reader_on,
    sql_writer_on,
)

_BID_COLUMN_TABLES = tuple(
    table
    for table in bid_owned_tables()
    if "BidUID" in {column.name for column in V1_MODEL.table(table).columns}
)
_NOTE_TABLES = (
    "BidAnnotationClouds",
    "BidAnnotationOvals",
    "BidAnnotationPolygons",
    "BidAnnotationRects",
    "BidAnnoInk",
    "BidALines",
    "BidDimensions",
    "BidArrows",
    "BidTexts",
    "BidHighlights",
    "BidCallOuts",
    "BidHotLinks",
    "BidNamedViews",
)
_PAGE_TABLES_WITHOUT_A_LINK = (
    "BidAnnotationClouds",
    "BidAnnotationOvals",
    "BidAnnotationPolygons",
    "BidAnnotationRects",
    "BidAreaTranslations",
    "BidComments",
    "BidMarkedPages",
)
_IMPORTED_BID_COLUMN_TABLES = tuple(
    table for table in (*RAW_BID_TABLES, *PAGE_SECTIONS) if table in _BID_COLUMN_TABLES
)
_NO_BID_SPELLINGS = (None, "", "0", "NULL")
_ON_THE_PAGE_SQL = "UPDATE [{table}] SET [BidPageUID]=1 WHERE [BidUID]=1"
_POSITION_SQL = "UPDATE [{table}] SET [Position]='1.0;2.0;30.0;40.0;50.0;60.0;'"
_COPY_WITHOUT_BID_SQL = (
    "INSERT INTO [{table}] ([BidUID], {columns}) "
    "SELECT NULL, {columns} FROM [{table}] WHERE [BidUID]=1"
)
_SET_PARENT_SQL = "UPDATE [{table}] SET [{column}]=? WHERE [BidUID] IS NULL"
_UNOWNED_PARENT_SQL = "(SELECT MAX([UID]) FROM [{table}] WHERE [BidUID] IS NULL)"
_ADD_CHILD_SQL = (
    "INSERT INTO [{table}] ({columns}) SELECT {values} FROM [{table}] LIMIT 1"
)
_MISSING_UID = 999999
_COPY_FOR_OWNER_SQL = (
    "INSERT INTO [{table}] ([BidUID], {columns}) "
    "SELECT ?, {columns} FROM [{table}] WHERE [UID]=?"
)
_SET_LINK_SQL = "UPDATE [{table}] SET [{column}]=? WHERE [UID]=?"
_NEWEST_SQL = "SELECT MAX([UID]) FROM [{table}]"
_CLEARED_LINKS = (
    ("BidAreas", "ParentUID", "BidAreas"),
    ("BidConditionFolders", "ParentUID", "BidConditionFolders"),
    ("BidPageFolders", "ParentUID", "BidPageFolders"),
    ("BidSettings", "BidPageSelectedUID", "BidPages"),
    ("BidConditions", "BidConditionFolderUID", "BidConditionFolders"),
    ("BidConditions", "BidLayerUID", "BidLayers"),
    ("BidZones", "BidLayerUID", "BidLayers"),
    ("BidPages", "BidPageFolderUID", "BidPageFolders"),
    ("BidPages", "MasterPageUID", "BidPages"),
    ("BidTakeoffs", "BidZoneUID", "BidZones"),
    ("BidTakeoffs", "BidAreaUID", "BidAreas"),
    ("BidTakeoffs", "BidTypAreaUID", "BidTypAreas"),
    ("BidTakeoffs", "TypGroupTakeoffUID", "BidTakeoffs"),
    ("BidTakeoffs", "TypPageTakeoffUID", "BidTakeoffs"),
    ("BidTakeoffs", "TypGroupMarkerUID", "BidTakeoffs"),
    ("BidDimensions", "BidTakeoffFromUID", "BidTakeoffs"),
    ("BidDimensions", "BidTakeoffToUID", "BidTakeoffs"),
    ("BidArrows", "BidTakeoffFromUID", "BidTakeoffs"),
    ("BidArrows", "BidTakeoffToUID", "BidTakeoffs"),
    ("BidALines", "BidTakeoffFromUID", "BidTakeoffs"),
    ("BidALines", "BidTakeoffToUID", "BidTakeoffs"),
    ("BidHighlights", "BidLayerUID", "BidLayers"),
    ("BidTexts", "BidLayerUID", "BidLayers"),
    ("BidCallOuts", "BidLayerUID", "BidLayers"),
    ("BidAnnotationRects", "BidLayerUID", "BidLayers"),
    ("BidAnnotationOvals", "BidLayerUID", "BidLayers"),
    ("BidAnnotationPolygons", "BidLayerUID", "BidLayers"),
    ("BidAnnotationClouds", "BidLayerUID", "BidLayers"),
    ("BidComments", "BidLayerUID", "BidLayers"),
    ("BidComments", "ParentCommentUID", "BidComments"),
    ("BidHotLinks", "BidLayerUID", "BidLayers"),
    ("BidHotLinks", "BidPageViewUID", "BidNamedViews"),
    ("BidPageSettings", "BidAreaUID", "BidAreas"),
    ("BidPageSettings", "BidTypAreaUID", "BidTypAreas"),
)
_LINKS_THAT_ARE_THE_ROW = (
    ("BidTypAreaCounts", "BidTypAreaUID", "BidTypAreas", ()),
    ("BidConditionUser", "ConditionUID", "BidConditions", ()),
    ("BidLaborActivity", "BidConditionUID", "BidConditions", ()),
    ("BidLaborActivity", "BidLaborCostCodeUID", "BidLaborCostCodes", ()),
    ("BidAreaTranslations", "MasterAreaUID", "BidAreas", ()),
    ("BidAreaTranslations", "TranslateAreaUID", "BidAreas", ()),
    (
        "BidTypGroupViews",
        "BidConditionUID",
        "BidConditions",
        ("AffectDPCTypGroupViews",),
    ),
    ("BidTypGroupViews", "BidPageUID", "BidPages", ("AffectDPCTypGroupViews",)),
)
_NEEDED_LINKS = (
    ("BidTakeoffs", "BidPageUID", "BidPages"),
    ("BidTakeoffs", "BidConditionUID", "BidConditions"),
    ("BidTakeoffs", "ParentUID", "BidTakeoffs"),
)
_COUNTED_NOTE_TABLES = (*_NOTE_TABLES, "BidComments")
_OST_LOGGER = "ost_visualizer.infrastructure.mdb.importers.ost_importer"
_PARENT_COLUMNS = {
    table: {
        key.child_column: key.parent_table
        for key in V1_MODEL.foreign_keys
        if key.child_table == table and key.parent_table in _BID_COLUMN_TABLES
    }
    for table in bid_owned_tables()
}
_READS = {
    "bid": lambda reader: reader.get_bid_data("db", "1"),
    "raw rows": lambda reader: reader.get_raw_bid_data("db", "1"),
    "conditions": lambda reader: reader.get_condition_family("db", "1"),
    "areas": lambda reader: reader.get_area_family("db", "1"),
    "cover sheet": lambda reader: reader.get_cover_sheet_data("db", "1"),
    "layers": lambda reader: reader.get_bid_layers_for_sidebar("db", "1"),
    "layers in use": lambda reader: sorted(reader.get_layer_uids_in_use("db", "1")),
    "pages with takeoffs": lambda reader: reader.get_pages_with_takeoffs("db", "1"),
}


class SqlRowsWithoutABidTests(unittest.TestCase):
    def setUp(self):
        self.plain = self._database()
        self.mixed = self._database()
        for table in _BID_COLUMN_TABLES:
            columns = ", ".join(
                f"[{column.name}]"
                for column in V1_MODEL.table(table).columns
                if column.name not in {"UID", "BidUID"}
            )
            self.mixed.connection.execute(
                _COPY_WITHOUT_BID_SQL.format(table=table, columns=columns)
            )
        self.mixed.connection.commit()

    def _database(self):
        database = V1SqliteDatabase()
        self.addCleanup(database.close)
        shared = seed_global_rows(database)
        for uid in (1, 2):
            seed_bid_tree(database, uid, shared)
        for table in _NOTE_TABLES:
            database.connection.execute(_POSITION_SQL.format(table=table))
        database.connection.commit()
        return database

    def _both(self, action):
        return action(self.mixed), action(self.plain)

    def test_no_read_shows_a_row_that_belongs_to_no_bid(self):
        notes = sql_reader_on(self.plain).get_bid_data("db", "1")[6]
        self.assertGreaterEqual(len(notes), len(_NOTE_TABLES))
        for name, read in _READS.items():
            with self.subTest(read=name):
                mixed, plain = self._both(
                    lambda database, read=read: repr(read(sql_reader_on(database)))
                )
                self.assertEqual(mixed, plain)

    def test_the_project_list_does_not_count_a_row_that_belongs_to_no_bid(self):
        def project_list(database):
            with database.lease() as connection:
                return repr(sql_reader_on(database)._parse_hierarchy(connection, "db"))

        mixed, plain = self._both(project_list)
        self.assertEqual(mixed, plain)

    def test_unowned_rows_with_missing_parents_or_children_of_their_own_change_nothing(
        self,
    ):
        connection = self.mixed.connection
        connection.execute("PRAGMA foreign_keys=OFF")
        for table, parents in _PARENT_COLUMNS.items():
            if table in _BID_COLUMN_TABLES:
                for column in parents:
                    connection.execute(
                        _SET_PARENT_SQL.format(table=table, column=column),
                        (_MISSING_UID,),
                    )
                continue
            if parents:
                names = [
                    column.name
                    for column in V1_MODEL.table(table).columns
                    if column.name != "UID"
                ]
                values = [
                    _UNOWNED_PARENT_SQL.format(table=parents[name])
                    if name in parents
                    else f"[{name}]"
                    for name in names
                ]
                listed = ", ".join(f"[{name}]" for name in names)
                connection.execute(
                    _ADD_CHILD_SQL.format(
                        table=table, columns=listed, values=", ".join(values)
                    )
                )
        connection.commit()
        for name, read in _READS.items():
            with self.subTest(read=name):
                mixed, plain = self._both(
                    lambda database, read=read: repr(read(sql_reader_on(database)))
                )
                self.assertEqual(mixed, plain)
        before = {table: self.mixed.count(table) for table in bid_owned_tables()}
        plain = {table: self.plain.count(table) for table in bid_owned_tables()}
        for database in (self.mixed, self.plain):
            self.assertEqual(sql_writer_on(database).duplicate_bid("db", "1"), "3")
        self.assertEqual(
            {table: self.mixed.count(table) - n for table, n in before.items()},
            {table: self.plain.count(table) - n for table, n in plain.items()},
        )

    def test_an_export_leaves_out_rows_that_belong_to_no_bid_without_a_word(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bid.ost"

            def export(database):
                result = OstExporter(uom_service).export(
                    sql_reader_on(database).get_raw_bid_data("db", "1"), str(path)
                )
                self.assertTrue(result.success, result.error_message)
                return path.read_text(encoding="utf-8"), result.warnings

            mixed, plain = self._both(export)
        self.assertEqual(mixed, plain)

    def test_duplicate_bid_skips_rows_that_belong_to_no_bid_and_keeps_them(self):
        def unowned(database):
            return {
                table: database.rows(table, "[BidUID] IS NULL")
                for table in _BID_COLUMN_TABLES
            }

        def added(database):
            before = {table: database.count(table) for table in bid_owned_tables()}
            self.assertEqual(sql_writer_on(database).duplicate_bid("db", "1"), "3")
            return {
                table: database.count(table) - count for table, count in before.items()
            }

        stored = unowned(self.mixed)
        mixed, plain = self._both(added)
        self.assertEqual(mixed, plain)
        self.assertEqual(unowned(self.mixed), stored)


class SqlDuplicateBidWithLinksToRowsWithoutABidTests(unittest.TestCase):
    def setUp(self):
        self.database, self.rows = self._database()

    def _database(self):
        database = V1SqliteDatabase()
        self.addCleanup(database.close)
        shared = seed_global_rows(database)
        rows = seed_bid_tree(database, 1, shared)
        self.other_rows = seed_bid_tree(database, 2, shared)
        for table in _NOTE_TABLES:
            database.connection.execute(_POSITION_SQL.format(table=table))
        for table in _PAGE_TABLES_WITHOUT_A_LINK:
            database.connection.execute(_ON_THE_PAGE_SQL.format(table=table))
        database.connection.commit()
        return database, rows

    @staticmethod
    def _add_copy(database, table, uid, owner):
        columns = ", ".join(
            f"[{column.name}]"
            for column in V1_MODEL.table(table).columns
            if column.name not in {"UID", "BidUID"}
        )
        database.connection.execute(
            _COPY_FOR_OWNER_SQL.format(table=table, columns=columns), (owner, uid)
        )
        (newest,) = database.connection.execute(
            _NEWEST_SQL.format(table=table)
        ).fetchone()
        return newest

    @staticmethod
    def _link(database, table, column, uid, target):
        database.connection.execute(
            _SET_LINK_SQL.format(table=table, column=column), (target, uid)
        )
        database.connection.commit()

    @staticmethod
    def _stored(database):
        stored = {}
        for table in bid_owned_tables():
            names = [column.name for column in V1_MODEL.table(table).columns]
            rows = [dict(zip(names, row, strict=True)) for row in database.rows(table)]
            stored[table] = {row["UID"]: row for row in rows}
        return stored

    def _duplicate(self, database):
        """The rows the copy added, by table; every stored row stays as it was."""
        before = self._stored(database)
        notes = LeftOutNotes()
        self.assertEqual(sql_writer_on(database).duplicate_bid("db", "1", notes), "3")
        after = self._stored(database)
        for table, stored in before.items():
            kept = {uid: after[table].get(uid) for uid in stored}
            self.assertEqual(kept, stored, table)
        sql_reader_on(database).get_bid_data("db", "3")
        copied = {
            table: [row for uid, row in rows.items() if uid not in before[table]]
            for table, rows in after.items()
        }
        return copied, notes.count

    @staticmethod
    def _empty_cells(copied):
        return {
            (table, column)
            for table, rows in copied.items()
            for row in rows
            for column, value in row.items()
            if value is None
        }

    def test_a_link_to_a_row_without_a_bid_is_empty_in_the_copy_only(self):
        plain, _notes = self._duplicate(self._database()[0])
        for table, column, parent in _CLEARED_LINKS:
            with self.subTest(table=table, column=column):
                database, rows = self._database()
                hidden = self._add_copy(database, parent, rows[parent], None)
                self._link(database, table, column, rows[table], hidden)
                copied, notes = self._duplicate(database)
                self.assertEqual(
                    {name: len(added) for name, added in copied.items()},
                    {name: len(added) for name, added in plain.items()},
                )
                self.assertEqual(
                    self._empty_cells(copied),
                    self._empty_cells(plain) | {(table, column)},
                )
                self.assertEqual(notes, 0)

    def test_a_row_that_only_describes_a_row_without_a_bid_is_not_copied(self):
        plain, _notes = self._duplicate(self._database()[0])
        for table, column, parent, dependents in _LINKS_THAT_ARE_THE_ROW:
            with self.subTest(table=table, column=column):
                database, rows = self._database()
                hidden = self._add_copy(database, parent, rows[parent], None)
                self._link(database, table, column, rows[table], hidden)
                for name in dependents:
                    self._link(
                        database, name, "BidTypGroupViewUID", rows[name], rows[table]
                    )
                copied, notes = self._duplicate(database)
                self.assertEqual(
                    {name for name, added in copied.items() if not added},
                    {name for name, added in plain.items() if not added}
                    | {table, *dependents},
                )
                self.assertEqual(notes, 0)

    def test_a_bid_number_of_zero_counts_as_no_bid_number(self):
        self.database.connection.execute("PRAGMA foreign_keys=OFF")
        hidden = self._add_copy(self.database, "BidLayers", self.rows["BidLayers"], 0)
        self._link(
            self.database,
            "BidConditions",
            "BidLayerUID",
            self.rows["BidConditions"],
            hidden,
        )
        copied, _notes = self._duplicate(self.database)
        self.assertIsNone(copied["BidConditions"][0]["BidLayerUID"])

    def test_only_the_link_to_the_row_without_a_bid_is_empty_in_the_copy(self):
        database = self.database
        condition = self.rows["BidConditions"]
        self._add_copy(database, "BidConditions", condition, 1)
        hidden = self._add_copy(database, "BidLayers", self.rows["BidLayers"], None)
        self._link(database, "BidConditions", "BidLayerUID", condition, hidden)
        copied, _notes = self._duplicate(database)
        (layer,) = copied["BidLayers"]
        self.assertEqual(
            [row["BidLayerUID"] for row in copied["BidConditions"]],
            [None, layer["UID"]],
        )

    def test_a_link_to_a_missing_row_or_a_row_of_another_bid_still_stops_the_copy(self):
        for target in ("missing", "another bid"):
            for table, column, parent in (
                *_CLEARED_LINKS,
                *(link[:3] for link in _LINKS_THAT_ARE_THE_ROW),
            ):
                with self.subTest(target=target, table=table, column=column):
                    database, rows = self._database()
                    database.connection.execute("PRAGMA foreign_keys=OFF")
                    self._add_copy(database, parent, rows[parent], None)
                    uid = (
                        _MISSING_UID if target == "missing" else self.other_rows[parent]
                    )
                    self._link(database, table, column, rows[table], uid)
                    self._assert_refused(database, table, column, uid)

    def test_a_takeoff_that_needs_a_row_without_a_bid_still_stops_the_copy(self):
        for table, column, parent in _NEEDED_LINKS:
            with self.subTest(column=column):
                database, rows = self._database()
                hidden = self._add_copy(database, parent, rows[parent], None)
                self._link(database, table, column, rows[table], hidden)
                self._assert_refused(database, table, column, hidden)

    def _assert_refused(self, database, table, column, uid):
        stored = list(database.connection.iterdump())
        with self.assertRaisesRegex(
            DanglingBidOwnedReferenceError,
            rf"^{table}\.UID=\d+ references missing \w+\.UID={uid} through {column}\.$",
        ):
            sql_writer_on(database).duplicate_bid("db", "1")
        self.assertEqual(list(database.connection.iterdump()), stored)

    def test_notes_on_a_page_without_a_bid_are_left_out_of_the_copy_and_counted(self):
        for tables in (*((table,) for table in _COUNTED_NOTE_TABLES), _NOTE_TABLES):
            with self.subTest(tables=tables):
                database, rows = self._database()
                hidden = self._add_copy(database, "BidPages", rows["BidPages"], None)
                for table in tables:
                    kept = self._add_copy(database, table, rows[table], 1)
                    self._link(database, table, "BidPageUID", kept, rows["BidPages"])
                    self._link(database, table, "BidPageUID", rows[table], hidden)
                copied, notes = self._duplicate(database)
                (page,) = copied["BidPages"]
                for table in tables:
                    self.assertEqual(
                        [row["BidPageUID"] for row in copied[table]],
                        [page["UID"]],
                        table,
                    )
                self.assertEqual(notes, len(tables))

    def test_what_the_user_never_drew_on_a_page_without_a_bid_is_not_counted(self):
        for table in ("BidLegends", "BidAreaTranslations", "BidMarkedPages"):
            with self.subTest(table=table):
                database, rows = self._database()
                hidden = self._add_copy(database, "BidPages", rows["BidPages"], None)
                self._link(database, table, "BidPageUID", rows[table], hidden)
                copied, notes = self._duplicate(database)
                self.assertEqual((copied[table], notes), ([], 0))

    def test_a_link_to_a_note_that_is_left_out_is_empty_in_the_copy(self):
        for table, column, parent in (
            ("BidHotLinks", "BidPageViewUID", "BidNamedViews"),
            ("BidComments", "ParentCommentUID", "BidComments"),
        ):
            with self.subTest(table=table):
                database, rows = self._database()
                hidden = self._add_copy(database, "BidPages", rows["BidPages"], None)
                lost = self._add_copy(database, parent, rows[parent], 1)
                self._link(database, parent, "BidPageUID", lost, hidden)
                self._link(database, table, column, rows[table], lost)
                copied, notes = self._duplicate(database)
                self.assertEqual([row[column] for row in copied[table]], [None])
                self.assertEqual(notes, 1)


class SqlImportedRowsWithoutABidTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "bid.ost"
        source = self._database()
        seed_bid_tree(source, 1, seed_global_rows(source))
        for table in _NOTE_TABLES:
            source.connection.execute(_POSITION_SQL.format(table=table))
        for table in _PAGE_TABLES_WITHOUT_A_LINK:
            source.connection.execute(_ON_THE_PAGE_SQL.format(table=table))
        source.connection.commit()
        self._export(source)
        self.root = parse_xml_file(str(self.path)).getroot()

    def _database(self):
        database = V1SqliteDatabase()
        self.addCleanup(database.close)
        return database

    def _export(self, database):
        result = OstExporter(uom_service).export(
            sql_reader_on(database).get_raw_bid_data("db", "1"), str(self.path)
        )
        self.assertTrue(result.success, result.error_message)
        return self.path.read_text(encoding="utf-8"), result.warnings

    def _import(self, root):
        ET.ElementTree(root).write(self.path, encoding="utf-8")
        database = self._database()
        result = OstImporter(sql_writer_on(database)).import_ost(str(self.path), "db")
        self.assertTrue(result, result.message)
        return database

    def _with_a_row_without_a_bid_in_every_table(self, bid_uid):
        root = copy.deepcopy(self.root)
        for number, table in enumerate(_IMPORTED_BID_COLUMN_TABLES, start=9001):
            section = root.find(f".//{table}")
            row = section.find(singular(table))
            self.assertEqual(row.get("BidUID"), "1", table)
            lost = ET.SubElement(section, row.tag, {**row.attrib, "UID": str(number)})
            if bid_uid is None:
                del lost.attrib["BidUID"]
            else:
                lost.set("BidUID", bid_uid)
        return root

    def test_an_imported_row_without_a_bid_is_kept_but_never_shown_or_copied(self):
        plain = self._import(self.root)
        shown = {
            name: repr(read(sql_reader_on(plain))) for name, read in _READS.items()
        }
        exported = self._export(plain)
        counts = {table: plain.count(table) for table in _IMPORTED_BID_COLUMN_TABLES}
        for spelling in _NO_BID_SPELLINGS:
            with self.subTest(bid_uid=spelling):
                mixed = self._import(
                    self._with_a_row_without_a_bid_in_every_table(spelling)
                )
                for table in _IMPORTED_BID_COLUMN_TABLES:
                    self.assertEqual(
                        (
                            mixed.count(table, "[BidUID]=1"),
                            mixed.count(table, "[BidUID] IS NULL"),
                        ),
                        (counts[table], 1),
                        table,
                    )
                for name, read in _READS.items():
                    self.assertEqual(
                        repr(read(sql_reader_on(mixed))), shown[name], name
                    )
                self.assertEqual(self._export(mixed), exported)
                self.assertEqual(sql_writer_on(mixed).duplicate_bid("db", "1"), "2")
                for table in _IMPORTED_BID_COLUMN_TABLES:
                    self.assertEqual(mixed.count(table, "[BidUID] IS NULL"), 1, table)

    def test_a_takeoff_of_a_condition_without_a_bid_refuses_the_import(self):
        condition = self.root.find(".//BidCondition")
        condition.set("Name", "Slab 4 in")
        del condition.attrib["BidUID"]
        ET.ElementTree(self.root).write(self.path, encoding="utf-8")
        database = self._database()
        before = list(database.connection.iterdump())
        with self.assertLogs(_OST_LOGGER, level="ERROR"):
            result = OstImporter(sql_writer_on(database)).import_ost(
                str(self.path), "db"
            )
        self.assertFalse(result)
        self.assertIn('"Slab 4 in"', result.message)
        self.assertEqual(list(database.connection.iterdump()), before)

    def _add_row(self, table, uid, **values):
        section = self.root.find(f".//{table}")
        row = section.find(singular(table))
        return ET.SubElement(section, row.tag, {**row.attrib, "UID": uid, **values})

    def test_a_row_that_needs_a_page_takeoff_or_area_without_a_bid_refuses_the_import(
        self,
    ):
        self.root.find(".//BidCondition").set("Name", "Slab 4 in")
        self.root.find(".//BidPage").set("Name", "A-101")
        area = self.root.find(".//BidArea")
        area.set("Name", "Floor 1")
        takeoff = self.root.find(".//BidTakeoff")
        self._add_row("BidTakeoffs", "9001", ParentUID=takeoff.get("UID"))
        self._add_row("BidAreas", "9002", ParentUID=area.get("UID"))
        opened = sql_reader_on(self._import(self.root)).get_bid_data("db", "1")
        self.assertEqual((len(opened[1]), len(opened[2])), (2, 2))
        for path, named in (
            (".//BidPage", 'the page "A-101"'),
            (".//BidTakeoff", 'the condition "Slab 4 in" on the page "A-101"'),
            (".//BidArea", 'the area "Floor 1"'),
        ):
            with self.subTest(path):
                root = copy.deepcopy(self.root)
                del root.find(path).attrib["BidUID"]
                ET.ElementTree(root).write(self.path, encoding="utf-8")
                database = self._database()
                before = list(database.connection.iterdump())
                with self.assertLogs(_OST_LOGGER, level="ERROR"):
                    result = OstImporter(sql_writer_on(database)).import_ost(
                        str(self.path), "db"
                    )
                self.assertFalse(result)
                self.assertIn(named, result.message)
                self.assertEqual(list(database.connection.iterdump()), before)

    def test_other_links_to_a_row_without_a_bid_are_imported_and_the_bid_opens(self):
        self._add_row("BidPages", "9001", BidUID="0")
        for table, column, parent, uid in (
            ("BidTakeoffs", "BidAreaUID", "BidAreas", "9002"),
            ("BidConditions", "BidLayerUID", "BidLayers", "9003"),
            ("BidConditions", "BidConditionFolderUID", "BidConditionFolders", "9004"),
            ("BidTexts", "BidLayerUID", "BidLayers", "9005"),
            ("BidHighlights", "BidPageUID", "BidPages", "9001"),
        ):
            if uid != "9001":
                self._add_row(parent, uid, BidUID="0")
            self.root.find(f".//{singular(table)}").set(column, uid)
        database = self._import(self.root)
        opened = sql_reader_on(database).get_bid_data("db", "1")
        self.assertEqual([len(opened[index]) for index in (0, 1, 3)], [1, 1, 1])
        for table in ("BidAreas", "BidConditionFolders", "BidPages"):
            self.assertEqual(database.count(table, "[BidUID] IS NULL"), 1, table)
        self.assertEqual(database.count("BidLayers", "[BidUID] IS NULL"), 2)


if __name__ == "__main__":
    unittest.main()
