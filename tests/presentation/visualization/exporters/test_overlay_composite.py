import math
import unittest
from itertools import product

from PySide6.QtGui import QTransform

from ost_visualizer.presentation.visualization.exporters.overlay_composite import (
    COMPARE_BASE_LAYER_RGB,
    COMPARE_OVERLAY_BLEND_MODE,
    COMPARE_OVERLAY_LAYER_RGB,
    overlay_placement_matrix,
)


def _apply(matrix, u, v):
    a, b, c, d, e, f = matrix
    return a * u + c * v + e, b * u + d * v + f


def _on_screen_point(rect, rotation_radians, overlay_size, page_height, u, v):
    rect_x, rect_y, rect_w, rect_h = rect
    overlay_w, overlay_h = overlay_size
    transform = QTransform()
    transform.translate(rect_x, rect_y)
    transform.rotate(math.degrees(rotation_radians))
    transform.scale(rect_w / overlay_w, rect_h / overlay_h)
    mapped_x, mapped_y = transform.map(u, overlay_h - v)
    return mapped_x, page_height - mapped_y


class CompareLayerStyleTests(unittest.TestCase):
    def test_the_base_drawing_is_red_and_the_overlay_drawing_is_blue(self):
        self.assertEqual(COMPARE_BASE_LAYER_RGB, (255, 0, 0))
        self.assertEqual(COMPARE_OVERLAY_LAYER_RGB, (0, 0, 255))

    def test_the_overlay_drawing_darkens_the_base_drawing(self):
        self.assertEqual(COMPARE_OVERLAY_BLEND_MODE, "Darken")


class OverlayPlacementMatrixTests(unittest.TestCase):
    def test_every_corner_lands_where_the_on_screen_composite_draws_it(self):
        cases = [
            ((0.0, 0.0, 612.0, 792.0), 0.0, (612.0, 792.0), 792.0),
            ((64.0, 32.0, 300.0, 200.0), 0.0, (1224.0, 792.0), 792.0),
            ((100.0, 50.0, 400.0, 250.0), math.radians(90.0), (800.0, 500.0), 600.0),
            ((300.0, 400.0, 200.0, 120.0), math.radians(180.0), (40.0, 30.0), 792.0),
            ((10.0, 20.0, 500.0, 300.0), 0.0123, (2592.0, 1728.0), 1224.0),
            ((5.0, 7.0, 90.0, 60.0), -0.4, (3.0, 2.0), 100.0),
        ]
        for rect, rotation, size, page_height in cases:
            matrix = overlay_placement_matrix(rect, rotation, size, page_height)
            self.assertIsNotNone(matrix)
            for u, v in product((0.0, size[0]), (0.0, size[1])):
                with self.subTest(rect=rect, rotation=rotation, corner=(u, v)):
                    got = _apply(matrix, u, v)
                    expected = _on_screen_point(rect, rotation, size, page_height, u, v)
                    self.assertAlmostEqual(got[0], expected[0], places=6)
                    self.assertAlmostEqual(got[1], expected[1], places=6)

    def test_an_unrotated_full_page_overlay_is_a_pure_scale(self):
        matrix = overlay_placement_matrix(
            (0.0, 0.0, 612.0, 792.0), 0.0, (1224.0, 1584.0), 792.0
        )
        for got, expected in zip(matrix, (0.5, 0.0, 0.0, 0.5, 0.0, 0.0), strict=False):
            self.assertAlmostEqual(got, expected, places=12)

    def test_the_top_left_of_the_overlay_is_the_rect_origin(self):
        matrix = overlay_placement_matrix(
            (64.0, 32.0, 300.0, 200.0), 0.7, (50.0, 40.0), 792.0
        )
        x, y = _apply(matrix, 0.0, 40.0)
        self.assertAlmostEqual(x, 64.0, places=9)
        self.assertAlmostEqual(y, 792.0 - 32.0, places=9)

    def test_an_empty_rect_or_overlay_has_no_placement(self):
        for rect, size in (
            ((0.0, 0.0, 0.0, 100.0), (10.0, 10.0)),
            ((0.0, 0.0, 100.0, 0.0), (10.0, 10.0)),
            ((0.0, 0.0, -5.0, 100.0), (10.0, 10.0)),
            ((0.0, 0.0, 100.0, 100.0), (0.0, 10.0)),
            ((0.0, 0.0, 100.0, 100.0), (10.0, -1.0)),
        ):
            with self.subTest(rect=rect, size=size):
                self.assertIsNone(overlay_placement_matrix(rect, 0.0, size, 792.0))

    def test_a_non_finite_input_has_no_placement(self):
        nan = float("nan")
        inf = float("inf")
        for rect, rotation, size, page_height in (
            ((nan, 0.0, 100.0, 100.0), 0.0, (10.0, 10.0), 792.0),
            ((0.0, 0.0, inf, 100.0), 0.0, (10.0, 10.0), 792.0),
            ((0.0, 0.0, 100.0, 100.0), nan, (10.0, 10.0), 792.0),
            ((0.0, 0.0, 100.0, 100.0), 0.0, (inf, 10.0), 792.0),
            ((0.0, 0.0, 100.0, 100.0), 0.0, (10.0, 10.0), nan),
        ):
            with self.subTest(rect=rect, rotation=rotation, size=size):
                self.assertIsNone(
                    overlay_placement_matrix(rect, rotation, size, page_height)
                )


if __name__ == "__main__":
    unittest.main()
