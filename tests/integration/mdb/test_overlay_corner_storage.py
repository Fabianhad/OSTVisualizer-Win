import math
import tempfile
import unittest
from pathlib import Path

import pyodbc

import tests.helpers.mdb.schema_support as access
from ost_visualizer.domain.entities.page import build_pages_from_bid_data
from tests.helpers import skips

_CASES = {
    "On-Screen Takeoff, moved, unturned": (
        0,
        "1093.701352,390.605962,4029.781568,2876.751582",
        (1093.701352, 390.605962, 2936.080216, 2486.14562),
    ),
    "On-Screen Takeoff, untouched, unturned": (
        0,
        "0.000000,-1.663824,4029.781568,2876.751582",
        (0.0, -1.663824, 4029.781568, 2878.415406),
    ),
    "On-Screen Takeoff, untouched, turned 90": (
        90,
        "4029.116039,-1.996589,0.000000,2877.084347",
        (0.0, -1.996589, 4029.116039, 2879.080936),
    ),
    "corners in the other order, turned 90": (
        90,
        "0.000000,0.000000,4032.000000,2880.000000",
        (0.0, 0.0, 4032.0, 2880.0),
    ),
}
_FIRST_CORNER_IS_RIGHT_AND_BOTTOM = {
    (0, False, False): (False, False),
    (90, False, False): (True, False),
    (180, False, False): (True, True),
    (270, False, False): (False, True),
    (0, True, False): (True, False),
    (90, True, False): (False, False),
    (180, True, False): (False, True),
    (270, True, False): (True, True),
    (0, False, True): (False, True),
    (90, False, True): (True, True),
    (180, False, True): (True, False),
    (270, False, True): (False, False),
    (0, True, True): (True, True),
    (90, True, True): (False, True),
    (180, True, True): (False, False),
    (270, True, True): (True, False),
}


def _corners(shown, rect):
    x, y, width, height = rect
    right, bottom = _FIRST_CORNER_IS_RIGHT_AND_BOTTOM[shown]
    left_to_right = (x + width, x) if right else (x, x + width)
    top_to_bottom = (y + height, y) if bottom else (y, y + height)
    return (
        left_to_right[0],
        top_to_bottom[0],
        left_to_right[1],
        top_to_bottom[1],
    )


@skips.requires_access
class OverlayCornerStorageTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(directory.cleanup)
        self.path = str(Path(directory.name) / "overlay.mdb")
        access.DatabaseCreator().create_database(Path(self.path), "Overlay")
        connections = self.connections = access.MdbConnectionManager()
        self.addCleanup(connections.close)
        self.writer = access.MdbWriter(connections)
        self.reader = access.MdbReader(connections)
        self.bid = self.writer.create_bid(
            self.path,
            None,
            {
                "job_name": "Overlay",
                "pages": [
                    {
                        "name": "S101",
                        "width": 42,
                        "height": 30,
                        "scale_factor1": 0.125,
                        "scale_factor2": 12,
                    }
                ],
            },
        )
        (self.page_uid,) = self.reader.get_bid_data(self.path, self.bid)[3]

    def page(self):
        infos = self.reader.get_bid_data(self.path, self.bid)[3]
        return build_pages_from_bid_data(infos, [])[self.page_uid]

    def execute(self, sql, *values):
        self.connections.close()
        connection = pyodbc.connect(
            "Driver={Microsoft Access Driver (*.mdb, *.accdb)};DBQ=" + self.path
        )
        try:
            cursor = connection.execute(sql, *values)
            row = cursor.fetchone() if cursor.description else None
            connection.commit()
        finally:
            connection.close()
        return row

    def stored(self):
        text, x, y = self.execute(
            "SELECT OverlayRect, OverlayOffsetX, OverlayOffsetY FROM BidPages"
        )
        values = tuple(float(value) for value in text.split(","))
        self.assertEqual((x, y), values[:2])
        return values

    def turn(self, rotation, flip_x=False, flip_y=False):
        self.assertTrue(
            self.writer.save_page_image_adjustments(
                self.path, [self.page_uid], rotation, flip_x, flip_y, False, False
            )
        )

    def add_overlay(self):
        self.assertTrue(
            self.writer.save_page_overlay_image(
                self.path, self.page_uid, "C:\\Plans\\overlay.pdf"
            )
        )

    def move(self, rect):
        self.assertTrue(
            self.writer.save_page_overlay_rect(self.path, self.page_uid, rect)
        )

    def assert_rect(self, actual, expected):
        self.assertEqual(len(actual), len(expected))
        for value, target in zip(actual, expected, strict=True):
            self.assertAlmostEqual(value, target, places=4)

    def test_stored_corners_are_read_as_position_and_size(self):
        for name, (turned, text, expected) in _CASES.items():
            with self.subTest(name):
                self.execute(
                    "UPDATE BidPages SET Rotation=?, OverlayRect=?",
                    turned,
                    text,
                )
                self.assert_rect(self.page().overlay_rect, expected)
                settings = self.writer.read_page_settings(self.path, (self.page_uid,))
                self.assert_rect(settings[self.page_uid]["overlay_rect"], expected)

    def test_a_moved_overlay_keeps_its_size_in_on_screen_takeoff(self):
        self.add_overlay()
        self.move((1093.0, 390.0, 4032.0, 2880.0))
        self.assertEqual(self.stored(), (1093.0, 390.0, 5125.0, 3270.0))
        self.assertEqual(self.page().overlay_rect, (1093.0, 390.0, 4032.0, 2880.0))

    def test_a_new_overlay_covers_the_page_as_it_is_shown(self):
        full = (0.0, 0.0, 4032.0, 2880.0)
        for shown in _FIRST_CORNER_IS_RIGHT_AND_BOTTOM:
            with self.subTest(shown=shown):
                self.writer.save_page_overlay_image(self.path, self.page_uid, "")
                self.turn(*shown)
                self.add_overlay()
                self.assertEqual(self.stored(), _corners(shown, full))
                page = self.page()
                self.assertEqual(page.overlay_rect, full)
                self.assertEqual(
                    page.overlay_frame().overlay_rect_page_points(),
                    (0.0, 0.0, 3024.0, 2160.0),
                )

    def test_a_moved_overlay_stores_the_corner_shown_at_the_top_left_first(self):
        rect = (2014.285714, 11.936508, 4032.0, 2880.0)
        self.add_overlay()
        for shown in _FIRST_CORNER_IS_RIGHT_AND_BOTTOM:
            with self.subTest(shown=shown):
                self.turn(*shown)
                self.move(rect)
                self.assert_rect(self.stored(), _corners(shown, rect))
                self.assert_rect(self.page().overlay_rect, rect)

    def test_turning_and_mirroring_the_page_carry_the_overlay_along(self):
        self.add_overlay()
        rect = (100.0, 50.0, 2000.0, 1000.0)
        self.move(rect)
        flips = ((False, False), (True, False), (True, True), (False, True))
        for number, rotation in enumerate((0, 90, 180, 270, 0)):
            for flip in flips if number % 2 == 0 else flips[::-1]:
                shown = (rotation, *flip)
                with self.subTest(shown=shown):
                    self.turn(*shown)
                    self.assertEqual(self.stored(), _corners(shown, rect))
                    self.assertEqual(self.page().overlay_rect, rect)

    def test_an_overlay_replacing_an_angled_one_covers_the_page(self):
        full = (0.0, 0.0, 4032.0, 2880.0)
        self.add_overlay()
        for number, shown in enumerate(((90, False, False), (0, True, False))):
            for cover_sheet in (False, True):
                with self.subTest(shown=shown, cover_sheet=cover_sheet):
                    self.turn(*shown)
                    self.assertTrue(
                        self.writer.save_page_overlay_placement(
                            self.path, self.page_uid, full, 0.3, True, 0.1
                        )
                    )
                    path = f"C:\\Plans\\other{number}{cover_sheet}.pdf"
                    if cover_sheet:
                        page = {"uid": self.page_uid, "overlay_path": path}
                        saved = self.writer.save_cover_sheet(
                            self.path, self.bid, {"pages": [page]}
                        )
                    else:
                        saved = self.writer.save_page_overlay_image(
                            self.path, self.page_uid, path
                        )
                    self.assertTrue(saved)
                    self.assertEqual(self.stored(), _corners(shown, full))
                    self.assertEqual(self.page().overlay_rect, full)

    def test_an_aligned_overlay_keeps_its_angle_and_place_when_the_page_turns(self):
        self.add_overlay()
        rect = (100.0, 50.0, 2000.0, 1000.0)
        self.turn(90)
        self.assertTrue(
            self.writer.save_page_overlay_placement(
                self.path, self.page_uid, rect, 0.02, True, 0.01
            )
        )
        for shown in _FIRST_CORNER_IS_RIGHT_AND_BOTTOM:
            with self.subTest(shown=shown):
                self.turn(*shown)
                page = self.page()
                self.assert_rect(page.overlay_rect, rect)
                self.assertAlmostEqual(page.overlay_rotation, 0.02)

    def test_a_scale_change_keeps_the_overlay_on_the_drawing(self):
        self.add_overlay()
        for shown in ((90, False, False), (0, True, False), (270, False, True)):
            with self.subTest(shown=shown):
                self.writer.save_page_scale(self.path, self.page_uid, 0.125, 12.0)
                self.turn(*shown)
                self.move((100.0, 50.0, 2000.0, 1000.0))
                before = self.page().overlay_frame().overlay_rect_page_points()
                self.assertTrue(
                    self.writer.save_page_scale(self.path, self.page_uid, 0.25, 12.0)
                )
                page = self.page()
                scaled = (50.0, 25.0, 1000.0, 500.0)
                self.assert_rect(page.overlay_rect, scaled)
                self.assert_rect(self.stored(), _corners(shown, scaled))
                self.assert_rect(
                    page.overlay_frame().overlay_rect_page_points(), before
                )

    def test_turning_a_page_without_an_overlay_stores_no_position(self):
        self.turn(90)
        self.assertFalse(self.execute("SELECT OverlayRect FROM BidPages")[0])
        self.execute("UPDATE BidPages SET OverlayRect='broken'")
        self.turn(180)
        self.assertEqual(
            tuple(self.execute("SELECT Rotation, OverlayRect FROM BidPages")),
            (180.0, "broken"),
        )

    def test_an_angled_overlay_stores_the_corners_as_the_page_is_shown(self):
        self.add_overlay()
        angle = math.atan2(0.6, 0.8)
        for shown, stored in (
            ((0, False, False), (100.0, 50.0, 2100.0, 1050.0)),
            ((90, False, False), (1700.0, 1250.0, -300.0, 2250.0)),
            ((180, False, False), (1100.0, 2050.0, -900.0, 1050.0)),
            ((270, False, False), (-500.0, 850.0, 1500.0, -150.0)),
            ((0, True, False), (1700.0, 1250.0, -300.0, 2250.0)),
            ((0, False, True), (-500.0, 850.0, 1500.0, -150.0)),
            ((90, True, False), (100.0, 50.0, 2100.0, 1050.0)),
        ):
            with self.subTest(shown=shown):
                self.turn(*shown)
                self.assertTrue(
                    self.writer.save_page_overlay_placement(
                        self.path,
                        self.page_uid,
                        (100.0, 50.0, 2000.0, 1000.0),
                        angle - 0.1,
                        True,
                        0.1,
                    )
                )
                self.assert_rect(self.stored(), stored)

    def test_the_settings_of_an_angled_overlay_follow_the_turn_of_the_page(self):
        self.add_overlay()
        rect = (100.0, 50.0, 2000.0, 1000.0)
        for shown in ((90, False, False), (180, False, False), (0, True, False)):
            with self.subTest(shown=shown):
                self.turn(*shown)
                self.assertTrue(
                    self.writer.save_page_overlay_placement(
                        self.path, self.page_uid, rect, 0.3, True, 0.1
                    )
                )
                settings = self.writer.read_page_settings(self.path, (self.page_uid,))
                self.assert_rect(settings[self.page_uid]["overlay_rect"], rect)

    def test_the_cover_sheet_replaces_the_overlay_of_a_turned_or_mirrored_page(self):
        self.add_overlay()
        for number, shown in enumerate(
            ((90, False, False), (0, True, False), (90, False, True))
        ):
            with self.subTest(shown=shown):
                self.turn(*shown)
                self.assertTrue(
                    self.writer.save_cover_sheet(
                        self.path,
                        self.bid,
                        {
                            "pages": [
                                {
                                    "uid": self.page_uid,
                                    "overlay_path": f"C:\\Plans\\new{number}.pdf",
                                }
                            ]
                        },
                    )
                )
                self.assertEqual(
                    self.stored(), _corners(shown, (0.0, 0.0, 4032.0, 2880.0))
                )

    def test_a_scale_change_leaves_an_overlay_without_a_size_alone(self):
        self.turn(0, flip_x=True)
        self.execute("UPDATE BidPages SET OverlayRect='5,5,5,100'")
        self.assertTrue(
            self.writer.save_page_scale(self.path, self.page_uid, 0.25, 12.0)
        )
        self.assertEqual(
            self.execute("SELECT OverlayRect FROM BidPages")[0], "5,5,5,100"
        )


if __name__ == "__main__":
    unittest.main()
