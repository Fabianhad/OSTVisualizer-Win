import math
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import tests.helpers.mdb.schema_support as access
from ost_visualizer.domain.entities.page import build_pages_from_bid_data
from ost_visualizer.domain.services import uom_service
from ost_visualizer.domain.services.overlay_alignment import (
    initial_page_overlay_placement,
    page_overlay_placement,
)
from ost_visualizer.infrastructure.mdb.exporters.ost_exporter import OstExporter
from ost_visualizer.infrastructure.mdb.importers.ost_importer import OstImporter
from tests.helpers import skips
from tests.helpers.child_environment import isolated_child_environment

_RECT = (12.5, -7.25, 3010.0, 2155.5)
_ROTATION = math.radians(1.75)
_DESKEW = -0.004


class OverlayPlacementMdbRoundTripTests(unittest.TestCase):
    """An aligned placement lives in the existing BidPages columns: it survives a
    reload and an .ost export and import, and an older placement saved before
    alignment existed loads unchanged."""

    @skips.requires_access
    def run_in_child(self):
        if os.environ.get("OSTV_OVERLAY_PLACEMENT_ACCESS_CHILD") != "1":
            result = subprocess.run(
                [
                    sys.executable,
                    "-X",
                    "faulthandler",
                    "-m",
                    "unittest",
                    "tests." + self.id().removeprefix("tests."),
                ],
                capture_output=True,
                text=True,
                timeout=120,
                env=isolated_child_environment(
                    self, OSTV_OVERLAY_PLACEMENT_ACCESS_CHILD="1"
                ),
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return False
        return True

    def test_aligned_and_older_placements_survive_reload_and_ost_round_trip(self):
        if not self.run_in_child():
            return
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            source = str(Path(directory) / "aligned.mdb")
            self.assertTrue(
                access.DatabaseCreator().create_database(Path(source), "Aligned")
            )
            connections = access.MdbConnectionManager()
            self.addCleanup(connections.close)
            writer = access.MdbWriter(connections)
            reader = access.MdbReader(connections)
            bid = writer.create_bid(
                source,
                None,
                {
                    "job_name": "Overlay alignment",
                    "pages": [
                        {
                            "name": name,
                            "width": 42,
                            "height": 30,
                            "scale_factor1": 1,
                            "scale_factor2": 48,
                        }
                        for name in ("Aligned", "Older")
                    ],
                },
            )
            self.assertIsNotNone(bid)
            pages = reader.get_bid_data(source, bid)[3]
            aligned, older = sorted(pages, key=lambda uid: pages[uid].name)
            for page_uid in (aligned, older):
                self.assertTrue(
                    writer.save_page_overlay_image(
                        source, page_uid, str(Path(directory) / "overlay.pdf")
                    )
                )
            older_before = reader.get_bid_data(source, bid)[3][older]
            self.assertTrue(
                writer.save_page_overlay_rect(
                    source, older, (40.0, 30.0, 3000.0, 2100.0)
                )
            )
            self.assertTrue(
                writer.save_page_overlay_placement(
                    source, aligned, _RECT, _ROTATION, True, _DESKEW
                )
            )

            def check(path, bid_uid):
                infos = reader.get_bid_data(path, bid_uid)[3]
                by_name = {info.name: info for info in infos.values()}
                aligned_info = by_name["Aligned"]
                for actual, expected in zip(
                    aligned_info.overlay_rect, _RECT, strict=False
                ):
                    self.assertAlmostEqual(actual, expected, places=5)
                self.assertAlmostEqual(
                    aligned_info.overlay_rotation, _ROTATION, places=12
                )
                self.assertTrue(aligned_info.overlay_resized)
                self.assertAlmostEqual(
                    aligned_info.deskew_rotation_overlay, _DESKEW, places=12
                )
                older_info = by_name["Older"]
                self.assertEqual(
                    tuple(older_info.overlay_rect), (40.0, 30.0, 3000.0, 2100.0)
                )
                self.assertEqual(older_info.overlay_rotation, 0.0)
                self.assertEqual(
                    older_info.overlay_resized, older_before.overlay_resized
                )
                built = build_pages_from_bid_data(infos, [])
                older_page = next(p for p in built.values() if p.name == "Older")
                placement = page_overlay_placement(older_page)
                self.assertIsNotNone(placement)
                self.assertEqual(placement.rotation, 0.0)
                self.assertAlmostEqual(placement.x, 40.0 / 48.0 * 72.0)
                return by_name

            check(source, bid)
            ost = str(Path(directory) / "aligned.ost")
            exported = OstExporter(uom_service).export(
                reader.get_raw_bid_data(source, bid), ost
            )
            self.assertTrue(exported.success, exported.error_message)
            target = str(Path(directory) / "imported.mdb")
            self.assertTrue(
                access.DatabaseCreator().create_database(Path(target), "Imported")
            )
            self.assertTrue(OstImporter(writer).import_ost(ost, target))
            hierarchy, _ = reader.parse_file(target)
            imported_bid = next(
                b.uid for b in hierarchy.orphan_bids if b.name == "Overlay alignment"
            )
            check(target, imported_bid)
            connections.close()

    def test_a_reset_after_reopening_stores_what_adding_the_overlay_stored(self):
        if not self.run_in_child():
            return
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            source = str(Path(directory) / "reset.mdb")
            self.assertTrue(
                access.DatabaseCreator().create_database(Path(source), "Reset")
            )
            connections = access.MdbConnectionManager()
            writer = access.MdbWriter(connections)
            reader = access.MdbReader(connections)
            bid = writer.create_bid(
                source,
                None,
                {
                    "job_name": "Overlay reset",
                    "pages": [
                        {
                            "name": "Sheet",
                            "width": 42,
                            "height": 30,
                            "scale_factor1": 1,
                            "scale_factor2": 48,
                        }
                    ],
                },
            )
            (page_uid,) = reader.get_bid_data(source, bid)[3]
            self.assertTrue(
                writer.save_page_overlay_image(
                    source, page_uid, str(Path(directory) / "overlay.pdf")
                )
            )

            def stored():
                info = reader.get_bid_data(source, bid)[3][page_uid]
                return (
                    tuple(info.overlay_rect),
                    info.overlay_offset_x,
                    info.overlay_offset_y,
                    info.overlay_rotation,
                    info.overlay_resized,
                    info.deskew_rotation_overlay,
                )

            added = stored()
            self.assertTrue(
                writer.save_page_overlay_placement(
                    source, page_uid, _RECT, _ROTATION, True, _DESKEW
                )
            )
            self.assertNotEqual(stored(), added)
            connections.close()
            connections = access.MdbConnectionManager()
            self.addCleanup(connections.close)
            writer = access.MdbWriter(connections)
            reader = access.MdbReader(connections)
            infos = reader.get_bid_data(source, bid)[3]
            page = build_pages_from_bid_data(infos, [])[page_uid]
            initial = initial_page_overlay_placement(page)
            self.assertTrue(
                writer.save_page_overlay_placement(
                    source,
                    page_uid,
                    initial.rect,
                    initial.rotation,
                    initial.resized,
                    initial.deskew,
                )
            )
            self.assertEqual(stored(), added)
            connections.close()


if __name__ == "__main__":
    unittest.main()
