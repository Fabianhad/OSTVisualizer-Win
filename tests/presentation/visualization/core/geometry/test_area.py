import math
import unittest

from ost_visualizer.presentation.visualization.core.geometry.area import (
    calc_area_mesh_verts,
)


class AreaSlopeBehaviorTests(unittest.TestCase):
    def test_area_mesh_slope_direction_uses_rotation_not_rise_run_signs(self):
        vertices = [(0, 0), (10, 0), (10, 10), (0, 10)]
        _bv, top_positive, _bh, _th, has_slope = calc_area_mesh_verts(
            vertices,
            thickness=1,
            rise=1,
            run=1,
            rotation=0,
        )
        _bv, top_negative, _bh, _th, _has_slope = calc_area_mesh_verts(
            vertices,
            thickness=1,
            rise=-1,
            run=1,
            rotation=0,
        )
        _bv, top_rotated, _bh, _th, _has_slope = calc_area_mesh_verts(
            vertices,
            thickness=1,
            rise=1,
            run=1,
            rotation=math.pi,
        )
        _bv, top_quarter_turn, _bh, _th, _has_slope = calc_area_mesh_verts(
            vertices,
            thickness=1,
            rise=1,
            run=1,
            rotation=math.pi / 2,
        )
        self.assertTrue(has_slope)
        # Slope = abs(rise) / abs(run) = 1 over a 10 unit span starting at thickness 1.
        self.assertEqual(
            [point[2] for point in top_positive],
            [1.0, 11.0, 11.0, 1.0],
        )
        self.assertEqual(
            [point[2] for point in top_negative],
            [point[2] for point in top_positive],
        )
        self.assertLess(top_positive[0][2], top_positive[1][2])
        self.assertGreater(top_rotated[0][2], top_rotated[1][2])
        self.assertEqual(
            [round(point[2], 9) for point in top_rotated], [11.0, 1.0, 1.0, 11.0]
        )
        self.assertEqual(
            [point[:2] for point in top_rotated],
            [[0, 0], [10, 0], [10, 10], [0, 10]],
        )
        self.assertEqual(
            [round(point[2], 9) for point in top_quarter_turn], [11.0, 11.0, 1.0, 1.0]
        )

    def test_a_slope_of_six_in_twelve_rises_half_the_length_of_the_slab(self):
        slab = [(100, 40), (124, 40), (124, 50), (100, 50)]
        hole = [(106, 42), (112, 42), (112, 46), (106, 46)]
        for name, holes in (("plain", None), ("with a hole", [hole])):
            with self.subTest(slab=name):
                bottom, top, bottom_holes, top_holes, has_slope = calc_area_mesh_verts(
                    slab, thickness=4, z_offset=5, holes=holes, rise=6, run=12
                )
                self.assertTrue(has_slope)
                self.assertEqual([point[2] for point in bottom], [5, 5, 5, 5])
                self.assertEqual([point[2] for point in top], [9, 21, 21, 9])
                if holes:
                    self.assertEqual(bottom_holes, [[[x, y, 5] for x, y in hole]])
                    self.assertEqual(
                        top_holes,
                        [[[106, 42, 12], [112, 42, 15], [112, 46, 15], [106, 46, 12]]],
                    )
