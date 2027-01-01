import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import tests.helpers.mdb.schema_support as access
from ost_visualizer.application.dtos.insert_annotation_spec_dto import (
    InsertAnnotationSpec,
)
from ost_visualizer.application.dtos.insert_takeoff_spec_dto import InsertTakeoffSpec
from ost_visualizer.application.dtos.unread_tables import RECORD_KINDS
from ost_visualizer.domain.dtos.raw_bid_data_dto import RawBidData
from ost_visualizer.domain.entities.area import UNASSIGNED_AREA_UID
from ost_visualizer.domain.services import uom_service
from ost_visualizer.infrastructure.database.sql_text import bracketed
from ost_visualizer.infrastructure.mdb.components.constants import (
    PAGE_ANNOTATION_TABLES,
)
from ost_visualizer.infrastructure.mdb.exporters.ost_exporter import OstExporter
from ost_visualizer.infrastructure.mdb.importers import (
    osp_importer as osp_importer_module,
)
from ost_visualizer.infrastructure.mdb.importers.osp_importer import OspImporter
from ost_visualizer.infrastructure.mdb.importers.ost_importer import OstImporter
from ost_visualizer.infrastructure.mdb.raw_bid_integrity import RAW_BID_RELATIONSHIPS
from ost_visualizer.infrastructure.mdb.schema_contract import (
    BID_TAIL_SECTIONS,
    GLOBAL_SECTIONS,
    PAGE_SECTIONS,
    singular,
)
from ost_visualizer.infrastructure.mdb.xml_documents import parse_xml_file
from ost_visualizer.presentation.visualization.exporters import ost_cab
from ost_visualizer.presentation.visualization.exporters.osp_exporter import OspExporter
from ost_visualizer.shared.texts import (
    OST_EXPORTER_MESSAGE_LINK_WAS_REMOVED_FROM_THE_FILE,
)
from tests.helpers import skips
from tests.helpers.mdb.import_export_support import (
    _create_import_schema as _import_export_support__create_import_schema,
    _SqliteMdbWriter as _import_export_support__SqliteMdbWriter,
)
from tests.helpers.sql.sqlite_v1_database import (
    V1_MODEL,
    V1SqliteDatabase,
    bid_owned_tables,
    seed_bid_tree,
    seed_global_rows,
    sql_reader_on,
    sql_writer_on,
)
from tests.integration.ai_takeoff import access_app_support as support

_HIDDEN_UID = 9001
_POSITION_SQL = "UPDATE {table} SET [Position]='1.0;2.0;30.0;40.0;50.0;60.0;'"
_ON_THE_PAGE_SQL = "UPDATE {table} SET [BidPageUID]=1"
_COPY_WITHOUT_BID_SQL = (
    "INSERT INTO {table} ([BidUID], {columns}) "
    "SELECT NULL, {columns} FROM {table} WHERE [UID]=?"
)
_LINK_TO_THE_COPY_SQL = (
    "UPDATE {table} SET {column}=(SELECT [UID] FROM {parent} WHERE [BidUID] IS NULL) "
    "WHERE [UID]=?"
)
_ADD_ROW_WITHOUT_BID_SQL = "INSERT INTO {table} ([UID]) VALUES (?)"
_SET_LINK_SQL = "UPDATE {table} SET {column}=? WHERE [UID]=?"
_ROWS_FOUND_BY_LINK = {
    ("BidTypAreaCounts", "BidAreaUID"),
    ("BidPageSettings", "BidPageUID"),
}
_CLEARED_LINKS = {
    ("BidSettings", "BidPageSelectedUID"),
    ("BidAreas", "ParentUID"),
    ("BidConditionFolders", "ParentUID"),
    ("BidPageFolders", "ParentUID"),
    ("BidConditions", "BidConditionFolderUID"),
    ("BidConditions", "BidLayerUID"),
    ("BidZones", "BidLayerUID"),
    ("BidPages", "BidPageFolderUID"),
    ("BidPages", "MasterPageUID"),
    ("BidTakeoffs", "BidAreaUID"),
    ("BidTakeoffs", "BidTypAreaUID"),
    ("BidTakeoffs", "BidZoneUID"),
    ("BidTakeoffs", "TypGroupTakeoffUID"),
    ("BidTakeoffs", "TypPageTakeoffUID"),
    ("BidTakeoffs", "TypGroupMarkerUID"),
    ("BidPageSettings", "BidAreaUID"),
    ("BidPageSettings", "BidTypAreaUID"),
    ("BidComments", "ParentCommentUID"),
    ("BidDimensions", "BidTakeoffFromUID"),
    ("BidDimensions", "BidTakeoffToUID"),
    ("BidArrows", "BidTakeoffFromUID"),
    ("BidArrows", "BidTakeoffToUID"),
    ("BidALines", "BidTakeoffFromUID"),
    ("BidALines", "BidTakeoffToUID"),
    ("BidTexts", "BidLayerUID"),
    ("BidHighlights", "BidLayerUID"),
    ("BidCallOuts", "BidLayerUID"),
    ("BidAnnotationRects", "BidLayerUID"),
    ("BidAnnotationOvals", "BidLayerUID"),
    ("BidAnnotationPolygons", "BidLayerUID"),
    ("BidAnnotationClouds", "BidLayerUID"),
    ("BidComments", "BidLayerUID"),
    ("BidHotLinks", "BidLayerUID"),
    ("BidHotLinks", "BidPageViewUID"),
}


class OspRoundtripRelationshipTests(unittest.TestCase):
    def test_osp_export_import_preserves_valid_selected_page_reference(self):
        connection = sqlite3.connect(":memory:")
        _import_export_support__create_import_schema(connection)
        # The shared schema stand-in has no drawing column; the roundtrip must
        # show where each imported page's drawing ends up.
        connection.execute("ALTER TABLE BidPages ADD COLUMN ImagePath TEXT")
        writer = _import_export_support__SqliteMdbWriter(connection)
        with tempfile.TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            drawing_paths = []
            for directory_name, content in (
                ("first", b"%PDF-1.4 first"),
                ("second", b"%PDF-1.4 second"),
            ):
                drawing_dir = temp_path / directory_name
                drawing_dir.mkdir()
                drawing_path = drawing_dir / "sheet.pdf"
                drawing_path.write_bytes(content)
                drawing_paths.append(drawing_path)
            raw_data = RawBidData(
                bid_row={"UID": "1", "JobName": "Imported"},
                bid_tables={
                    "BidSettings": [
                        {"UID": "2", "BidUID": "1", "BidPageSelectedUID": "40"}
                    ],
                    "BidPages": [
                        {
                            "UID": "3",
                            "BidUID": "1",
                            "Name": "Sheet One",
                            "Sequence": "1",
                            "ImagePath": str(drawing_paths[0]),
                        },
                        {
                            "UID": "40",
                            "BidUID": "1",
                            "Name": "Sheet Two",
                            "Sequence": "2",
                            "ImagePath": str(drawing_paths[1]),
                        },
                    ],
                },
            )
            osp_path = temp_path / "roundtrip.osp"
            exporter = OspExporter(
                SimpleNamespace(),
                "test",
                lambda _uom_service: OstExporter(SimpleNamespace()),
            )
            result = exporter.export(raw_data, str(osp_path), bid_name="Roundtrip")
            self.assertTrue(result.success, result.error_message)
            archive_names = list(ost_cab.list_cab(str(osp_path)))
            image_members = [
                name for name in archive_names if name.startswith("TempImages!.tmp\\")
            ]
            self.assertEqual(len(image_members), 2)
            self.assertEqual(len(set(image_members)), 2)
            self.assertFalse(any(name.count("\\") > 1 for name in image_members))
            working_dir = temp_path / "working"
            with patch.object(
                osp_importer_module,
                "get_default_working_dir",
                return_value=working_dir,
            ):
                self.assertTrue(
                    OspImporter(OstImporter(writer)).import_osp(
                        str(osp_path), "target.mdb"
                    )
                )
            page_uid = connection.execute(
                "SELECT UID FROM BidPages WHERE Name='Sheet Two'"
            ).fetchone()[0]
            page_drawings = {
                name: Path(image_path)
                for name, image_path in connection.execute(
                    "SELECT Name, ImagePath FROM BidPages"
                )
            }
            self.assertEqual(set(page_drawings), {"Sheet One", "Sheet Two"})
            self.assertEqual(page_drawings["Sheet One"].read_bytes(), b"%PDF-1.4 first")
            self.assertEqual(
                page_drawings["Sheet Two"].read_bytes(), b"%PDF-1.4 second"
            )
            for drawing in page_drawings.values():
                self.assertEqual(drawing.parent, working_dir / "Roundtrip")
            imported_drawings = sorted((working_dir / "Roundtrip").glob("*.pdf"))
            self.assertEqual(len(imported_drawings), 2)
            self.assertEqual(
                {path.read_bytes() for path in imported_drawings},
                {b"%PDF-1.4 first", b"%PDF-1.4 second"},
            )
        selected_uid = connection.execute(
            "SELECT BidPageSelectedUID FROM BidSettings"
        ).fetchone()[0]
        self.assertEqual(selected_uid, page_uid)


class LinksToRowsWithoutABidTests(unittest.TestCase):
    def _database(self):
        database = V1SqliteDatabase()
        self.addCleanup(database.close)
        return database

    def _bid_with_a_link_to_a_row_without_a_bid(self, relationship=None):
        database = self._database()
        rows = seed_bid_tree(database, 1, seed_global_rows(database))
        for table in (*PAGE_ANNOTATION_TABLES, *BID_TAIL_SECTIONS):
            database.connection.execute(_POSITION_SQL.format(table=bracketed(table)))
        for table in PAGE_SECTIONS:
            database.connection.execute(_ON_THE_PAGE_SQL.format(table=bracketed(table)))
        if relationship is not None:
            parent = relationship.parent_table
            columns = ", ".join(
                bracketed(column.name)
                for column in V1_MODEL.table(parent).columns
                if column.name not in {"UID", "BidUID"}
            )
            database.connection.execute(
                _COPY_WITHOUT_BID_SQL.format(table=bracketed(parent), columns=columns),
                (rows[parent],),
            )
            database.connection.execute(
                _LINK_TO_THE_COPY_SQL.format(
                    table=bracketed(relationship.child_table),
                    column=bracketed(relationship.child_column),
                    parent=bracketed(parent),
                ),
                (rows[relationship.child_table],),
            )
        database.connection.commit()
        return database, rows

    def _exported(self, database, path):
        stored = list(database.connection.iterdump())
        result = OstExporter(uom_service).export(
            sql_reader_on(database).get_raw_bid_data("db", "1"), str(path)
        )
        self.assertTrue(result.success, result.error_message)
        self.assertEqual(list(database.connection.iterdump()), stored)
        return parse_xml_file(str(path)).getroot(), result.warnings

    def _imported(self, path):
        target = self._database()
        result = OstImporter(sql_writer_on(target)).import_ost(str(path), "db")
        self.assertTrue(result, result.message)
        return target

    def test_a_shared_bid_is_exported_with_such_links_cleared_and_imports_again(self):
        relationships = [
            relationship
            for relationship in RAW_BID_RELATIONSHIPS
            if relationship.child_column != "BidUID"
            and relationship.parent_table not in GLOBAL_SECTIONS
        ]
        links = {(row.child_table, row.child_column) for row in relationships}
        self.assertLessEqual(_CLEARED_LINKS, links)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bid.ost"
            database, _rows = self._bid_with_a_link_to_a_row_without_a_bid()
            _root, warnings = self._exported(database, path)
            self.assertEqual(warnings, ())
            plain = self._imported(path)
            counts = {table: plain.count(table) for table in bid_owned_tables()}
            for relationship in relationships:
                table, column = relationship.child_table, relationship.child_column
                with self.subTest(table=table, column=column):
                    database, rows = self._bid_with_a_link_to_a_row_without_a_bid(
                        relationship
                    )
                    root, warnings = self._exported(database, path)
                    written = [
                        element.get(column)
                        for element in root.iter(singular(table))
                        if element.get("UID") == str(rows[table])
                    ]
                    target = self._imported(path)
                    if (table, column) in _CLEARED_LINKS:
                        self.assertEqual(written, ["0"])
                        kind = RECORD_KINDS[relationship.parent_table]
                        self.assertEqual(
                            warnings,
                            (
                                OST_EXPORTER_MESSAGE_LINK_WAS_REMOVED_FROM_THE_FILE.format(
                                    kinds=f"{kind} (1)"
                                ),
                            ),
                        )
                        self.assertEqual(
                            {name: target.count(name) for name in counts}, counts
                        )
                        self.assertEqual(
                            target.count(table, f"{bracketed(column)} IS NULL"), 1
                        )
                    else:
                        self.assertEqual(written, [])
                        self.assertEqual(target.count(table), 0)
                        kind = RECORD_KINDS.get(table, "other records")
                        self.assertEqual(
                            [f"{kind} (1)" in warning for warning in warnings],
                            [] if (table, column) in _ROWS_FOUND_BY_LINK else [True],
                        )

    def test_a_package_keeps_a_condition_whose_layer_has_no_bid(self):
        (layer,) = (
            row
            for row in RAW_BID_RELATIONSHIPS
            if (row.child_table, row.child_column) == ("BidConditions", "BidLayerUID")
        )
        database, rows = self._bid_with_a_link_to_a_row_without_a_bid(layer)
        database.connection.execute(
            "UPDATE [BidConditions] SET [Name]='Slab' WHERE [UID]=?",
            (rows["BidConditions"],),
        )
        database.connection.commit()
        target = self._database()
        with tempfile.TemporaryDirectory() as folder:
            package = str(Path(folder) / "bid.osp")
            exported = OspExporter(uom_service, "test", OstExporter).export(
                sql_reader_on(database).get_raw_bid_data("db", "1"),
                package,
                bid_name="Bid",
            )
            self.assertTrue(exported.success, exported.error_message)
            self.assertEqual(
                exported.warnings,
                (
                    OST_EXPORTER_MESSAGE_LINK_WAS_REMOVED_FROM_THE_FILE.format(
                        kinds="layers (1)"
                    ),
                ),
            )
            with patch.object(
                osp_importer_module,
                "get_default_working_dir",
                return_value=Path(folder) / "working",
            ):
                self.assertTrue(
                    OspImporter(OstImporter(sql_writer_on(target))).import_osp(
                        package, "db"
                    )
                )
        conditions, takeoffs, *_ = sql_reader_on(target).get_bid_data("db", "1")
        self.assertEqual(
            [(row.name, row.layer_uid) for row in conditions.values()],
            [("Slab", None)],
        )
        self.assertEqual([row.condition_uid for row in takeoffs], list(conditions))

    @skips.requires_access
    @support.in_access_child
    def test_an_access_bid_is_exported_with_such_links_cleared_and_imports_again(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            source = str(Path(folder) / "source.mdb")
            bid, (page,), condition = support.seed_access_bid(
                Path(source), [("A-101", 42, 30, 1, 48)]
            )
            connections = access.MdbConnectionManager()
            self.addCleanup(connections.close)
            writer = access.MdbWriter(connections)
            reader = access.MdbReader(connections)
            slab, on_hidden_page, cutout, of_hidden_condition = writer.insert_takeoffs(
                source,
                bid,
                [
                    InsertTakeoffSpec(condition, page, None, [x, 1.0, x + 1, 1.0, x, 5])
                    for x in (1.0, 2.0, 3.0, 4.0)
                ],
            )
            shown_note, hidden_note = writer.insert_annotations(
                source,
                bid,
                [
                    InsertAnnotationSpec(page, "rect", [x, 1.0, 9.0, 9.0], "#123456", 1)
                    for x in (1.0, 2.0)
                ],
            )
            with connections.connection(source) as connection:
                for table in (
                    "BidLayers",
                    "BidConditionFolders",
                    "BidAreas",
                    "BidPageFolders",
                    "BidPages",
                    "BidConditions",
                    "BidTakeoffs",
                ):
                    connection.cursor().execute(
                        _ADD_ROW_WITHOUT_BID_SQL.format(table=bracketed(table)),
                        _HIDDEN_UID,
                    )
                for table, column, uid in (
                    ("BidConditions", "BidLayerUID", condition),
                    ("BidConditions", "BidConditionFolderUID", condition),
                    ("BidPages", "BidPageFolderUID", page),
                    ("BidTakeoffs", "BidAreaUID", slab),
                    ("BidTakeoffs", "BidPageUID", on_hidden_page),
                    ("BidTakeoffs", "ParentUID", cutout),
                    ("BidTakeoffs", "BidConditionUID", of_hidden_condition),
                    ("BidAnnotationRects", "BidLayerUID", shown_note),
                    ("BidAnnotationRects", "BidPageUID", hidden_note),
                ):
                    connection.cursor().execute(
                        _SET_LINK_SQL.format(
                            table=bracketed(table), column=bracketed(column)
                        ),
                        _HIDDEN_UID,
                        int(uid),
                    )
                connection.commit()
            stored = reader.get_raw_bid_data(source, bid)
            package = str(Path(folder) / "bid.ost")
            exported = OstExporter(uom_service).export(stored, package)
            self.assertTrue(exported.success, exported.error_message)
            (warning,) = exported.warnings
            self.assertIn(": takeoffs (3), annotations (1). 5 links were", warning)
            self.assertIn(
                ": condition folders (1), page folders (1), layers (2), areas (1).",
                warning,
            )
            self.assertEqual(reader.get_raw_bid_data(source, bid), stored)
            target = str(Path(folder) / "target.mdb")
            self.assertTrue(
                access.DatabaseCreator().create_database(Path(target), "Imported")
            )
            self.assertTrue(OstImporter(writer).import_ost(package, target))
            (imported,) = reader.parse_file(target)[0].orphan_bids
            conditions, takeoffs, _areas, pages, _, _, notes, *_ = reader.get_bid_data(
                target, imported.uid
            )
            self.assertEqual(
                [
                    (row.name, row.layer_uid, row.folder_uid)
                    for row in conditions.values()
                ],
                [("Existing slab", None, None)],
            )
            self.assertEqual(
                [(row.position[0], row.area_uid) for row in takeoffs],
                [(1.0, UNASSIGNED_AREA_UID)],
            )
            self.assertEqual(
                [(row.name, row.folder_uid) for row in pages.values()],
                [("A-101", None)],
            )
            self.assertEqual([row.position[0] for row in notes], [1.0])
            connections.close()
