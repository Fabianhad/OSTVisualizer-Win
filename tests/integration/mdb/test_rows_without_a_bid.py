import copy
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

import tests.helpers.mdb.schema_support as access
from ost_visualizer.application.dtos.create_condition_spec_dto import (
    CreateConditionSpec,
)
from ost_visualizer.application.dtos.insert_annotation_spec_dto import (
    InsertAnnotationSpec,
)
from ost_visualizer.application.dtos.insert_takeoff_spec_dto import InsertTakeoffSpec
from ost_visualizer.application.dtos.left_out_notes_dto import LeftOutNotes
from ost_visualizer.domain.entities.area import BidArea, BidAreaChangeset
from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.services import uom_service
from ost_visualizer.infrastructure.database.sql_text import bracketed
from ost_visualizer.infrastructure.mdb.exporters.ost_exporter import OstExporter
from ost_visualizer.infrastructure.mdb.importers.ost_importer import OstImporter
from ost_visualizer.infrastructure.mdb.xml_documents import parse_xml_file
from tests.helpers import skips
from tests.integration.ai_takeoff import access_app_support as support

_LOSE_THE_BID_SQL = "UPDATE {table} SET [BidUID]=NULL WHERE [UID]=?"
_LINK_SQL = "UPDATE {table} SET {column}=? WHERE [UID]=?"
_LINKS_OF_THE_BID_SQL = "SELECT {column} FROM {table} WHERE [BidUID]=? ORDER BY [UID]"
_LEGEND_LOSES_THE_BID_SQL = "UPDATE [BidLegends] SET [BidUID]=NULL WHERE [BidPageUID]=?"


class RowsWithoutABidTests(unittest.TestCase):
    @staticmethod
    def _add_items(writer, database, bid, page, number):
        name = f"Item {number}"
        condition = writer.insert_condition(
            database,
            bid,
            CreateConditionSpec(name=name, condition_type=Condition.TYPE_COUNT),
        )
        area = writer.save_bid_areas(
            database,
            bid,
            BidAreaChangeset(
                new=[BidArea("draft", bid, "0", name, number)],
                updated=[],
                deleted_uids=[],
            ),
        )["draft"]
        position = [float(number), 5.0]
        (takeoff,) = writer.insert_takeoffs(
            database, bid, [InsertTakeoffSpec(condition, page, None, position)]
        )
        (note,) = writer.insert_annotations(
            database,
            bid,
            [InsertAnnotationSpec(page, "rect", [*position, 9.0, 9.0], "#123456", 1)],
        )
        return {
            "BidConditions": condition,
            "BidAreas": area,
            "BidTakeoffs": takeoff,
            "BidAnnotationRects": note,
        }

    @staticmethod
    def _shown(reader, database, bid):
        conditions, takeoffs, areas, pages, _, _, notes, *_ = reader.get_bid_data(
            database, bid
        )
        return {
            "conditions": sorted(row.name for row in conditions.values()),
            "takeoffs": sorted(row.position[0] for row in takeoffs),
            "areas": sorted(row.name for row in areas.values()),
            "pages": sorted(row.name for row in pages.values()),
            "notes": sorted(row.position[0] for row in notes),
        }

    @skips.requires_access
    @support.in_access_child
    def test_rows_that_belong_to_no_bid_are_not_shown_exported_or_duplicated(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            database = str(Path(folder) / "source.mdb")
            bid, pages, _condition = support.seed_access_bid(
                Path(database), [("Kept page", 42, 30, 1, 48), ("Lost", 42, 30, 1, 48)]
            )
            connections = access.MdbConnectionManager()
            self.addCleanup(connections.close)
            writer = access.MdbWriter(connections)
            reader = access.MdbReader(connections)
            stored = reader.get_bid_data(database, bid)[3]
            kept_page, lost_page = sorted(pages, key=lambda uid: stored[uid].name)
            self._add_items(writer, database, bid, kept_page, 1)
            lost = self._add_items(writer, database, bid, kept_page, 2)
            with connections.connection(database) as connection:
                for table, uid in {**lost, "BidPages": lost_page}.items():
                    connection.cursor().execute(
                        _LOSE_THE_BID_SQL.format(table=bracketed(table)), int(uid)
                    )
                connection.cursor().execute(_LEGEND_LOSES_THE_BID_SQL, int(lost_page))
                connection.commit()
            connections.close()
            expected = {
                "conditions": ["Existing slab", "Item 1"],
                "takeoffs": [1.0],
                "areas": ["Item 1"],
                "pages": ["Kept page"],
                "notes": [1.0],
            }
            self.assertEqual(self._shown(reader, database, bid), expected)

            copy = writer.duplicate_bid(database, bid)
            self.assertEqual(self._shown(reader, database, copy), expected)

            package = str(Path(folder) / "bid.ost")
            exported = OstExporter(uom_service).export(
                reader.get_raw_bid_data(database, bid), package
            )
            self.assertTrue(exported.success, exported.error_message)
            exported_text = Path(package).read_text(encoding="utf-8")
            self.assertIn("Item 1", exported_text)
            self.assertNotIn("Item 2", exported_text)
            target = str(Path(folder) / "target.mdb")
            self.assertTrue(
                access.DatabaseCreator().create_database(Path(target), "Imported")
            )
            self.assertTrue(OstImporter(writer).import_ost(package, target))
            (imported,) = reader.parse_file(target)[0].orphan_bids
            self.assertEqual(self._shown(reader, target, imported.uid), expected)
            connections.close()

    @skips.requires_access
    @support.in_access_child
    def test_a_duplicate_has_no_link_to_and_no_note_on_a_row_without_a_bid(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            database = str(Path(folder) / "source.mdb")
            bid, pages, _condition = support.seed_access_bid(
                Path(database), [("Kept page", 42, 30, 1, 48), ("Lost", 42, 30, 1, 48)]
            )
            connections = access.MdbConnectionManager()
            self.addCleanup(connections.close)
            writer = access.MdbWriter(connections)
            reader = access.MdbReader(connections)
            stored = reader.get_bid_data(database, bid)[3]
            kept_page, lost_page = sorted(pages, key=lambda uid: stored[uid].name)
            items = self._add_items(writer, database, bid, kept_page, 1)
            layer = writer.insert_layer(database, bid, "Walls", 1)
            condition_folder = writer.insert_condition_folder(database, bid, "Slabs")
            writer.insert_annotations(
                database,
                bid,
                [
                    InsertAnnotationSpec(lost_page, "rect", [7.0] * 4, "#123456", 1)
                    for _number in range(2)
                ],
            )
            links = (
                ("BidConditions", "BidLayerUID", layer),
                ("BidConditions", "BidConditionFolderUID", condition_folder),
                ("BidTakeoffs", "BidAreaUID", items["BidAreas"]),
                ("BidAnnotationRects", "BidLayerUID", layer),
            )

            def run(sql, *values):
                with connections.connection(database) as connection:
                    connection.cursor().execute(sql, *map(int, values))
                    connection.commit()

            def links_of(bid_uid):
                found = {}
                with connections.connection(database) as connection:
                    for table, column, _target in links:
                        cursor = connection.cursor()
                        cursor.execute(
                            _LINKS_OF_THE_BID_SQL.format(
                                table=bracketed(table), column=bracketed(column)
                            ),
                            int(bid_uid),
                        )
                        found[table, column] = [row[0] for row in cursor.fetchall()]
                return found

            for table, column, target in links:
                run(
                    _LINK_SQL.format(table=bracketed(table), column=bracketed(column)),
                    target,
                    items[table],
                )
            for table, uid in (
                ("BidLayers", layer),
                ("BidConditionFolders", condition_folder),
                ("BidAreas", items["BidAreas"]),
                ("BidPages", lost_page),
            ):
                run(_LOSE_THE_BID_SQL.format(table=bracketed(table)), uid)
            original = links_of(bid)

            notes = LeftOutNotes()
            copy = writer.duplicate_bid(database, bid, notes)
            self.assertIsNotNone(copy)
            self.assertEqual(notes.count, 2)
            self.assertEqual(
                self._shown(reader, database, copy),
                {
                    "conditions": ["Existing slab", "Item 1"],
                    "takeoffs": [1.0],
                    "areas": [],
                    "pages": ["Kept page"],
                    "notes": [1.0],
                },
            )
            copied = links_of(copy)
            self.assertEqual(copied["BidTakeoffs", "BidAreaUID"], [None])
            self.assertEqual(copied["BidAnnotationRects", "BidLayerUID"], [None])
            self.assertEqual(copied["BidConditions", "BidLayerUID"][1], None)
            self.assertEqual(copied["BidConditions", "BidConditionFolderUID"][1], None)
            self.assertEqual(links_of(bid), original)
            self.assertEqual(len(original["BidAnnotationRects", "BidLayerUID"]), 3)
            connections.close()

    @skips.requires_access
    @support.in_access_child
    def test_imported_rows_without_a_bid_stay_hidden_unless_a_takeoff_needs_them(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            source = str(Path(folder) / "source.mdb")
            bid, (page,), _condition = support.seed_access_bid(
                Path(source), [("Kept page", 42, 30, 1, 48)]
            )
            connections = access.MdbConnectionManager()
            self.addCleanup(connections.close)
            writer = access.MdbWriter(connections)
            reader = access.MdbReader(connections)
            self._add_items(writer, source, bid, page, 1)
            lost = self._add_items(writer, source, bid, page, 2)
            package = str(Path(folder) / "bid.ost")
            exported = OstExporter(uom_service).export(
                reader.get_raw_bid_data(source, bid), package
            )
            self.assertTrue(exported.success, exported.error_message)
            tree = parse_xml_file(package)

            def lose_the_bid(table):
                (row,) = tree.getroot().findall(
                    f".//{table}/{table[:-1]}[@UID='{lost[table]}']"
                )
                del row.attrib["BidUID"]
                tree.write(package, encoding="utf-8")

            target = str(Path(folder) / "target.mdb")
            self.assertTrue(
                access.DatabaseCreator().create_database(Path(target), "Imported")
            )
            for table in ("BidAreas", "BidAnnotationRects", "BidConditions"):
                lose_the_bid(table)
            refused = OstImporter(writer).import_ost(package, target)
            self.assertFalse(refused)
            self.assertIn('the condition "Item 2"', refused.message)
            self.assertEqual(reader.parse_file(target)[0].orphan_bids, [])
            lose_the_bid("BidTakeoffs")
            self.assertTrue(OstImporter(writer).import_ost(package, target))
            (imported,) = reader.parse_file(target)[0].orphan_bids
            expected = {
                "conditions": ["Existing slab", "Item 1"],
                "takeoffs": [1.0],
                "areas": ["Item 1"],
                "pages": ["Kept page"],
                "notes": [1.0],
            }
            self.assertEqual(self._shown(reader, target, imported.uid), expected)
            copied = writer.duplicate_bid(target, imported.uid)
            self.assertEqual(self._shown(reader, target, copied), expected)
            connections.close()

    @skips.requires_access
    @support.in_access_child
    def test_an_import_is_refused_only_for_rows_that_would_keep_the_bid_closed(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            source = str(Path(folder) / "source.mdb")
            bid, (page,), _condition = support.seed_access_bid(
                Path(source), [("A-101", 42, 30, 1, 48)]
            )
            connections = access.MdbConnectionManager()
            self.addCleanup(connections.close)
            writer = access.MdbWriter(connections)
            reader = access.MdbReader(connections)
            rows = self._add_items(writer, source, bid, page, 1)
            package = str(Path(folder) / "bid.ost")
            exported = OstExporter(uom_service).export(
                reader.get_raw_bid_data(source, bid), package
            )
            self.assertTrue(exported.success, exported.error_message)
            root = parse_xml_file(package).getroot()

            def row(table, uid):
                return root.find(f".//{table}/{table[:-1]}[@UID='{uid}']")

            def add(table, uid, like, **values):
                added = copy.deepcopy(row(table, like))
                added.attrib.update({"UID": uid, **values})
                root.find(f".//{table}").append(added)
                return added

            def import_into(name):
                ET.ElementTree(root).write(package, encoding="utf-8")
                target = str(Path(folder) / name)
                self.assertTrue(
                    access.DatabaseCreator().create_database(Path(target), "Imported")
                )
                result = OstImporter(writer).import_ost(package, target)
                return target, result, reader.parse_file(target)[0].orphan_bids

            area, takeoff = rows["BidAreas"], rows["BidTakeoffs"]
            add("BidTakeoffs", "9001", takeoff, ParentUID=takeoff)
            add("BidAreas", "9002", area, ParentUID=area, Name="Inner")
            for number, (table, uid, named) in enumerate(
                (
                    ("BidPages", page, 'the page "A-101"'),
                    ("BidTakeoffs", takeoff, '"Item 1" on the page "A-101"'),
                    ("BidAreas", area, 'the area "Item 1"'),
                )
            ):
                with self.subTest(table):
                    owner = row(table, uid).attrib.pop("BidUID")
                    _target, result, bids = import_into(f"refused{number}.mdb")
                    self.assertFalse(result)
                    self.assertIn(named, result.message)
                    self.assertEqual(bids, [])
                    row(table, uid).set("BidUID", owner)

            hidden_page = add("BidPages", "9003", page, BidUID="0")
            for section in list(hidden_page):
                hidden_page.remove(section)
            add("BidAreas", "9004", area, BidUID="0")
            row("BidTakeoffs", takeoff).set("BidAreaUID", "9004")
            row("BidAnnotationRects", rows["BidAnnotationRects"]).set(
                "BidPageUID", "9003"
            )
            target, result, bids = import_into("opened.mdb")
            self.assertTrue(result, result.message)
            self.assertEqual(
                self._shown(reader, target, bids[0].uid),
                {
                    "conditions": ["Existing slab", "Item 1"],
                    "takeoffs": [1.0, 1.0],
                    "areas": ["Inner", "Item 1"],
                    "pages": ["A-101"],
                    "notes": [1.0],
                },
            )
            connections.close()
