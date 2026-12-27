import unittest
from unittest.mock import patch

import pyodbc

from ost_visualizer.application.services.export_service import ExportService
from ost_visualizer.application.services.page_visualization_metadata_service import (
    PageVisualizationMetadataService,
)
from ost_visualizer.domain.services.takeoff_service_impl import TakeoffDomainService
from ost_visualizer.infrastructure.visualization_provider import VisualizationProvider
from tests.integration.import_export import test_unread_tables as opened

_FORMATS_3D = ("obj", "fbx", "dxf")


class UnreadTables3dAndHtmlTests(unittest.TestCase):
    """Real files of a bid that was opened while a table could not be read."""

    def setUp(self):
        self.bid = opened.OpenBidExportTests("open_bid")
        self.addCleanup(self.bid.doCleanups)
        self.bid.setUp()
        execute = self.bid.database.connection.execute
        execute("UPDATE BidConditions SET Thickness=10")
        execute("UPDATE BidLayers SET Show=1")
        execute("UPDATE BidAreas SET Name='East wing'")
        execute(
            "UPDATE BidTakeoffs SET BidAreaUID=? WHERE UID=?",
            (self.bid.rows["BidAreas"], self.bid.rows["BidTakeoffs"]),
        )
        self.bid.database.connection.commit()
        self.bid.handler.export_service = ExportService(
            VisualizationProvider(TakeoffDomainService()),
            self.bid.data,
            PageVisualizationMetadataService(self.bid.data),
        )
        self.folder = self.bid.target.parent

    def export(self, extension):
        self.bid.target = self.folder / f"bid.{extension}"
        self.bid.target.write_text(opened.OLDER_FILE)
        pages = [str(self.bid.rows["BidPages"])]
        return self.bid.run_export(
            self.bid.handler, lambda each: each.export_format(extension, pages)
        )

    def assert_stopped(self, extension, kinds):
        self.bid.assert_stopped(self.export(extension), extension.upper(), kinds)
        self.assertEqual(self.bid.target.read_text(), opened.OLDER_FILE)
        self.assertEqual(list(self.folder.iterdir()), [self.bid.target])
        self.bid.target.unlink()

    def assert_exported(self, extension):
        self.bid.assert_exported(self.export(extension))
        written = self.bid.target.read_bytes()
        self.assertNotEqual(written, opened.OLDER_FILE.encode())
        for path in self.folder.iterdir():
            path.unlink()
        return written

    def open_without_layers(self):
        with patch.object(
            self.bid.reader,
            "get_bid_layers_for_sidebar",
            side_effect=pyodbc.Error("HY000"),
        ):
            self.bid.open_bid()

    def test_layers_that_were_not_read_stop_every_format(self):
        self.open_without_layers()
        for extension in (*_FORMATS_3D, "html"):
            with self.subTest(extension):
                self.assert_stopped(extension, "layers")
        self.bid.open_bid()
        for extension in (*_FORMATS_3D, "html"):
            with self.subTest(extension, read_again=True):
                self.assert_exported(extension)

    def test_areas_that_were_not_read_stop_the_html_file_that_lists_them(self):
        for problem in ("unreadable", "unreadable_columns"):
            with self.subTest(problem):
                self.bid.open_bid(**{problem: "BidAreas"})
                self.assert_stopped("html", "areas")
                for extension in _FORMATS_3D:
                    self.assert_exported(extension)
        self.bid.open_bid()
        self.assertIn(b"East wing", self.assert_exported("html"))

    def test_tables_that_are_not_part_of_the_file_stop_nothing(self):
        for table in ("BidTexts", "BidNamedViews", "BidConditionFolders"):
            with self.subTest(table):
                self.bid.open_bid(unreadable=table)
                for extension in (*_FORMATS_3D, "html"):
                    self.assert_exported(extension)

    def test_a_table_an_older_database_does_not_have_counts_as_empty(self):
        self.bid.database.connection.execute("UPDATE BidTakeoffs SET BidAreaUID=NULL")
        self.bid.database.connection.commit()
        self.bid.open_bid(dropped={"BidAreas", "BidNamedViews"})
        for extension in (*_FORMATS_3D, "html"):
            with self.subTest(extension):
                self.assert_exported(extension)


if __name__ == "__main__":
    unittest.main()
