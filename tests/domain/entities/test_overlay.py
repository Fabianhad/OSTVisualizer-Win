import unittest

from ost_visualizer.domain.entities.overlay import (
    InitialOverlayPlacement,
    initial_overlay_placement,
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


if __name__ == "__main__":
    unittest.main()
