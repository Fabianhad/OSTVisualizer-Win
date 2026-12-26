import dataclasses
import unittest

from ost_visualizer.domain.entities.overlay import (
    OST_PAGE_COORDINATE_DPI,
    InitialOverlayPlacement,
    initial_overlay_placement,
    overlay_units_per_sheet_inch,
)


class InitialOverlayPlacementTests(unittest.TestCase):
    def test_a_new_overlay_covers_the_whole_sheet_with_no_turn(self):
        self.assertEqual(
            initial_overlay_placement(42.0, 30.0, 0.1875, 12.0),
            InitialOverlayPlacement(
                rect=(0.0, 0.0, 2688.0, 1920.0),
                rotation=0.0,
                resized=False,
                deskew=0.0,
            ),
        )

    def test_the_sheet_size_is_used_as_given_in_any_calibration(self):
        placement = initial_overlay_placement(10.0, 5.0, 0.3, 15.0)
        self.assertEqual(placement.rect, (0.0, 0.0, 500.0, 250.0))

    def test_bad_calibration_or_sheet_size_is_refused(self):
        for values in (
            (42.0, 30.0, 0.0, 12.0),
            (42.0, 30.0, 0.125, float("nan")),
            (0.0, 30.0, 0.125, 12.0),
            (42.0, -1.0, 0.125, 12.0),
            (float("inf"), 30.0, 0.125, 12.0),
        ):
            with self.subTest(values=values), self.assertRaises(ValueError):
                initial_overlay_placement(*values)


class OverlayInputTests(unittest.TestCase):
    def test_a_calibration_that_gives_no_scale_has_no_units(self):
        self.assertEqual(overlay_units_per_sheet_inch("0.5", "12"), 24.0)
        self.assertEqual(overlay_units_per_sheet_inch(2.0, 1.0), 0.5)
        for values in (
            (None, 12.0),
            (0.125, "wide"),
            (float("inf"), 12.0),
            (float("nan"), 12.0),
            (-0.125, 12.0),
            (-0.125, -12.0),
            (0.125, 0.0),
            (0.125, -12.0),
            (0.125, float("inf")),
        ):
            with self.subTest(values=values):
                self.assertIsNone(overlay_units_per_sheet_inch(*values))

    def test_a_sheet_size_is_refused_by_what_is_wrong_with_it(self):
        for width, height, message in (
            (float("nan"), 30.0, "finite"),
            (42.0, float("inf"), "finite"),
            (10**400, 30.0, "finite"),
            (42.0, 0.0, "positive"),
            (0.0, 30.0, "positive"),
            (None, 30.0, "^Page dimensions must be numeric$"),
            (42.0, "wide", "^Page dimensions must be numeric$"),
        ):
            with (
                self.subTest(width=width, height=height),
                self.assertRaisesRegex(ValueError, message),
            ):
                initial_overlay_placement(width, height, 0.125, 12.0)

    def test_a_sheet_smaller_than_an_inch_is_kept(self):
        placement = initial_overlay_placement(0.5, 0.25, 1.0, 8.0)
        self.assertEqual(placement.rect, (0.0, 0.0, 4.0, 2.0))

    def test_a_placement_cannot_be_changed(self):
        placement = initial_overlay_placement(1.0, 1.0, 1.0, 1.0)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            placement.rotation = 90.0

    def test_plan_coordinates_have_ninety_six_units_per_inch(self):
        self.assertEqual(OST_PAGE_COORDINATE_DPI, 96.0)


if __name__ == "__main__":
    unittest.main()
