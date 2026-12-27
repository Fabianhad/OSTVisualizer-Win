import math
import unittest
from collections import Counter

from ost_visualizer.presentation.visualization.core.geometry.area import (
    calc_area_faces,
    calc_area_mesh_verts,
    get_area_mesh_edges,
)
from ost_visualizer.presentation.visualization.utils.mesh import signed_volume

_L_SHAPE = [(0, 0), (6, 0), (6, 3), (3, 3), (3, 5), (0, 5)]
_SMALL_TRIANGLE = [(0, 0), (1, 0), (0, 1)]
_SQUARE_HOLE = [(1, 1), (2, 1), (2, 2), (1, 2)]
_TRIANGLE_HOLE = [(4, 0.5), (5, 0.75), (5, 2.5)]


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

    def test_a_slab_without_a_rise_or_a_run_is_flat(self):
        for rise, run in ((None, None), (1, None), (None, 1), (1, 0), (0, 1)):
            with self.subTest(rise=rise, run=run):
                bottom, top, bottom_holes, top_holes, _ = calc_area_mesh_verts(
                    _L_SHAPE, 2, 5, [_SQUARE_HOLE], rise, run, rotation=0.3
                )
                self.assertEqual(bottom, [[x, y, 5] for x, y in _L_SHAPE])
                self.assertEqual(top, [[x, y, 7] for x, y in _L_SHAPE])
                self.assertEqual(bottom_holes, [[[x, y, 5] for x, y in _SQUARE_HOLE]])
                self.assertEqual(top_holes, [[[x, y, 7] for x, y in _SQUARE_HOLE]])

    def test_an_oblique_slope_rises_along_its_own_direction(self):
        _, top, _, _, _ = calc_area_mesh_verts(
            [(2, 0), (6, 1), (5, 5), (0, 3)],
            2,
            5,
            rise=1,
            run=2,
            rotation=-math.atan2(3, 4),
        )
        for x, y, z in top:
            self.assertAlmostEqual(z, 7 + (0.8 * x + 0.6 * y - 1.6) / 2)

    def test_a_sloped_slab_with_little_or_no_length_along_the_slope(self):
        for vertices, heights in (
            ([(5, 0), (5, 10), (5, 20)], [7, 7, 7]),
            ([(0, 0), (0.5, 0), (0.5, 4), (0, 4)], [7, 7.25, 7.25, 7]),
        ):
            with self.subTest(vertices=vertices):
                _, top, _, _, _ = calc_area_mesh_verts(vertices, 2, 5, rise=1, run=2)
                self.assertEqual([z for _, _, z in top], heights)


class AreaMeshShellTests(unittest.TestCase):
    def test_fewer_than_three_points_make_no_area_and_three_make_a_triangle(self):
        for vertices in ([], [(0, 0), (1, 0)]):
            with self.subTest(vertices=vertices):
                self.assertEqual(
                    calc_area_mesh_verts(vertices, 1), ([], [], [], [], False)
                )
        bottom, _, _, _, _ = calc_area_mesh_verts(_SMALL_TRIANGLE, 1)
        self.assertEqual(bottom, [[x, y, 0] for x, y in _SMALL_TRIANGLE])

    def test_the_shell_is_closed_and_faces_one_way_for_every_winding(self):
        square, triangle = _SQUARE_HOLE, _TRIANGLE_HOLE
        for outline, holes, area in (
            (_SMALL_TRIANGLE, None, 0.5),
            (_L_SHAPE, None, 24.0),
            (_L_SHAPE, [square], 23.0),
            (_L_SHAPE, [square, triangle], 22.125),
            (_L_SHAPE, [square[::-1], triangle], 22.125),
            (_L_SHAPE, [square[::-1], triangle[::-1]], 22.125),
        ):
            for outer in (outline, outline[::-1]):
                with self.subTest(outer=outer, holes=holes):
                    bottom, top, bottom_holes, top_holes, _ = calc_area_mesh_verts(
                        outer, 2, 5, holes
                    )
                    vertices, faces = calc_area_faces(
                        bottom, top, bottom_holes, top_holes
                    )
                    directed = Counter(
                        (face[k], face[(k + 1) % 3]) for face in faces for k in range(3)
                    )
                    self.assertEqual(set(directed.values()), {1})
                    self.assertEqual({(b, a) for a, b in directed}, set(directed))
                    self.assertAlmostEqual(signed_volume(vertices, faces), -2 * area)

    def test_edges_are_the_rings_and_uprights_of_the_outline_and_each_hole(self):
        rings = (_L_SHAPE, _SQUARE_HOLE, _TRIANGLE_HOLE)
        bottom, _, bottom_holes, top_holes, _ = calc_area_mesh_verts(
            _L_SHAPE, 2, 5, [_SQUARE_HOLE, _TRIANGLE_HOLE]
        )
        expected = []
        start = 0
        for ring in rings:
            count = len(ring)
            for base in (start, start + count):
                expected += [
                    [base + index, base + (index + 1) % count] for index in range(count)
                ]
            expected += [
                [start + index, start + count + index] for index in range(count)
            ]
            start += 2 * count
        self.assertEqual(get_area_mesh_edges(bottom, bottom_holes, top_holes), expected)
        self.assertEqual(get_area_mesh_edges(bottom), expected[: 3 * len(_L_SHAPE)])
