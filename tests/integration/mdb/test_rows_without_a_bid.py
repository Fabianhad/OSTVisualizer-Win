import tempfile
import unittest
from pathlib import Path

import tests.helpers.mdb.schema_support as access
from ost_visualizer.application.dtos.create_condition_spec_dto import (
    CreateConditionSpec,
)
from ost_visualizer.application.dtos.insert_annotation_spec_dto import (
    InsertAnnotationSpec,
)
from ost_visualizer.application.dtos.insert_takeoff_spec_dto import InsertTakeoffSpec
from ost_visualizer.domain.entities.area import BidArea, BidAreaChangeset
from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.services import uom_service
from ost_visualizer.infrastructure.database.sql_text import bracketed
from ost_visualizer.infrastructure.mdb.exporters.ost_exporter import OstExporter
from ost_visualizer.infrastructure.mdb.importers.ost_importer import OstImporter
from tests.helpers import skips
from tests.integration.ai_takeoff import access_app_support as support

_LOSE_THE_BID_SQL = "UPDATE {table} SET [BidUID]=NULL WHERE [UID]=?"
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
