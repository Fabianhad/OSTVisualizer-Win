import math
import unittest
from typing import ClassVar

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QPainterPath

from ost_visualizer.domain.entities import shape as shapes
from ost_visualizer.domain.entities.annotation import BidAnnotation
from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.presentation.components.plan_view.components import geometry_utils
from ost_visualizer.presentation.components.plan_view.components.geometry_utils import (
    BoxTurn,
    annotation_box_turn,
    attachment_fits_area,
    closed_polygon_path,
    cursor_for_direction,
    mirror_points_around,
    mirror_position_coords,
    path_fits_inside_excluding,
    path_intersects_any,
    path_is_inside,
    polygon_centroid,
    position_polygon_path,
    resize_cursor_for_edge,
    rotate_points_around,
    rotate_position_coords,
    signed_area,
)


class TakeoffLifecyclePrecisionTests(unittest.TestCase):
    def test_native_winding_and_concave_rotation_pivot_preserve_translation(self):
        offset = 1e8
        points = [(0, 0), (4, 0), (4, 1), (1, 1), (1, 3), (0, 3)]
        position = [coordinate + offset for point in points for coordinate in point]
        reversed_position = [
            coordinate + offset for point in reversed(points) for coordinate in point
        ]
        with self.subTest(operation="winding"):
            self.assertEqual(signed_area(position), 12)
        with self.subTest(operation="reversed winding"):
            self.assertEqual(signed_area(reversed_position), -12)
        with self.subTest(operation="rotation pivot"):
            self.assertEqual(polygon_centroid(position, 6), (offset + 1.5, offset + 1))
        with self.subTest(operation="rotation pivot reversed winding"):
            self.assertEqual(
                polygon_centroid(reversed_position, 6), (offset + 1.5, offset + 1)
            )
        with self.subTest(operation="area rotation about centroid"):
            rotated = rotate_position_coords(position, 180.0, is_area=True)
            # A half turn about the centroid (1.5, 1) maps p to (3, 2) - p, which
            # differs from the bounding-box pivot (2, 1.5) for this concave shape.
            expected = [
                coordinate
                for x, y in points
                for coordinate in (offset + 3 - x, offset + 2 - y)
            ]
            self.assertEqual(len(rotated), len(expected))
            for actual_value, expected_value in zip(rotated, expected, strict=False):
                self.assertAlmostEqual(actual_value, expected_value, delta=1e-6)


class _ScalingCoordinates:
    """Minimal coordinate system: scales every coordinate and records calls."""

    def __init__(self, factor=1.0):
        self.factor = factor
        self.calls = []

    def transform_vertices_to_2d(self, position):
        self.calls.append(list(position))
        return [value * self.factor for value in position]


class _CurvedGeometry:
    """Returns a fixed processed curve and records the arguments it received."""

    def __init__(self, processed):
        self.processed = processed
        self.calls = []

    def proc_curved_pos(self, *args):
        self.calls.append(args)
        return self.processed


def _rect_path(left, top, right, bottom):
    return closed_polygon_path([left, top, right, top, right, bottom, left, bottom])


class PolygonPathHelperTests(unittest.TestCase):
    def test_closed_polygon_path_keeps_point_order_and_closes_the_subpath(self):
        path = closed_polygon_path([0.0, 0.0, 10.0, 0.0, 10.0, 4.0])
        self.assertEqual(path.boundingRect(), QRectF(0.0, 0.0, 10.0, 4.0))
        # (9, 1) is inside the (0,0)-(10,0)-(10,4) triangle; x/y swapped it is not.
        self.assertTrue(path.contains(QPointF(9.0, 1.0)))
        self.assertFalse(path.contains(QPointF(1.0, 3.0)))
        # moveTo + two lineTo + the closing line back to the first vertex.
        self.assertEqual(path.elementCount(), 4)
        closing = path.elementAt(3)
        self.assertEqual((closing.x, closing.y), (0.0, 0.0))

    def test_closed_polygon_path_rejects_short_or_odd_coordinate_lists(self):
        for points in (
            [],
            [0.0, 0.0],
            [0.0, 0.0, 1.0, 1.0],
            [0.0, 0.0, 1.0, 0.0, 1.0, 1.0, 5.0],
        ):
            with self.subTest(points=points):
                self.assertTrue(closed_polygon_path(points).isEmpty())
        self.assertFalse(closed_polygon_path([0.0, 0.0, 1.0, 0.0, 1.0, 1.0]).isEmpty())

    def test_position_polygon_path_transforms_before_building_the_path(self):
        coordinates = _ScalingCoordinates(2.0)
        path = position_polygon_path(
            coordinates, [1.0, 1.0, 6.0, 1.0, 6.0, 3.0, 1.0, 3.0]
        )
        self.assertEqual(path.boundingRect(), QRectF(2.0, 2.0, 10.0, 4.0))
        self.assertEqual(coordinates.calls, [[1.0, 1.0, 6.0, 1.0, 6.0, 3.0, 1.0, 3.0]])

    def test_position_polygon_path_rejects_invalid_positions_without_transforming(self):
        coordinates = _ScalingCoordinates()
        for position in (
            [],
            [0.0, 0.0, 1.0, 1.0],
            [0.0, 0.0, 1.0, 0.0, 1.0, 1.0, 5.0],
        ):
            with self.subTest(position=position):
                self.assertTrue(position_polygon_path(coordinates, position).isEmpty())
        self.assertEqual(coordinates.calls, [])
        self.assertFalse(
            position_polygon_path(coordinates, [0.0, 0.0, 1.0, 0.0, 1.0, 1.0]).isEmpty()
        )

    def test_path_is_inside_requires_two_non_empty_paths_and_full_containment(self):
        parent = _rect_path(0, 0, 100, 100)
        self.assertTrue(path_is_inside(_rect_path(10, 10, 20, 20), parent))
        self.assertTrue(path_is_inside(parent, parent))
        self.assertFalse(path_is_inside(_rect_path(90, 90, 110, 110), parent))
        self.assertFalse(path_is_inside(_rect_path(200, 200, 210, 210), parent))
        self.assertFalse(path_is_inside(QPainterPath(), parent))
        self.assertFalse(path_is_inside(_rect_path(10, 10, 20, 20), QPainterPath()))
        self.assertFalse(path_is_inside(QPainterPath(), QPainterPath()))

    def test_path_intersects_any_ignores_empty_paths_and_accepts_generators(self):
        candidate = _rect_path(0, 0, 10, 10)
        near = _rect_path(5, 5, 15, 15)
        far = _rect_path(50, 50, 60, 60)
        self.assertTrue(path_intersects_any(candidate, [far, near]))
        self.assertTrue(path_intersects_any(candidate, (path for path in [far, near])))
        self.assertIs(path_intersects_any(candidate, [far]), False)
        self.assertIs(path_intersects_any(candidate, []), False)
        self.assertIs(path_intersects_any(candidate, [QPainterPath()]), False)
        self.assertIs(path_intersects_any(QPainterPath(), [near]), False)

    def test_path_fits_inside_excluding_needs_containment_and_no_exclusion_hit(self):
        parent = _rect_path(0, 0, 100, 100)
        candidate = _rect_path(10, 10, 20, 20)
        hole = _rect_path(15, 15, 30, 30)
        elsewhere = _rect_path(60, 60, 70, 70)
        self.assertTrue(path_fits_inside_excluding(candidate, parent, []))
        self.assertTrue(path_fits_inside_excluding(candidate, parent, [elsewhere]))
        self.assertFalse(
            path_fits_inside_excluding(candidate, parent, [elsewhere, hole])
        )
        self.assertFalse(
            path_fits_inside_excluding(_rect_path(90, 90, 110, 110), parent, [])
        )


class AttachmentFitTests(unittest.TestCase):
    PARENT: ClassVar[list] = [0.0, 0.0, 100.0, 0.0, 100.0, 100.0, 0.0, 100.0]

    @staticmethod
    def _condition(condition_type=Condition.TYPE_ATTACHMENT):
        return Condition(
            uid="attachment",
            condition_type=condition_type,
            shape=shapes.RECTANGLE,
            width=10.0,
            depth=4.0,
        )

    def _footprint(self, coordinates, position, rotation=0.0, condition=None):
        # attachment_fits_area exposes the footprint only through its verdict, so the
        # private builder is exercised directly for the exact footprint geometry.
        return geometry_utils._attachment_footprint_path(
            coordinates, condition or self._condition(), position, rotation
        )

    def test_footprint_is_the_condition_rectangle_centred_on_the_position(self):
        coordinates = _ScalingCoordinates()
        path = self._footprint(coordinates, [50.0, 30.0])
        self.assertEqual(path.boundingRect(), QRectF(45.0, 28.0, 10.0, 4.0))
        self.assertEqual(
            coordinates.calls,
            [[45.0, 28.0, 55.0, 28.0, 55.0, 32.0, 45.0, 32.0]],
        )

    def test_footprint_rotation_is_in_radians_and_swaps_the_extents(self):
        path = self._footprint(_ScalingCoordinates(), [50.0, 30.0], math.pi / 2)
        rect = path.boundingRect()
        self.assertAlmostEqual(rect.x(), 48.0, places=6)
        self.assertAlmostEqual(rect.y(), 25.0, places=6)
        self.assertAlmostEqual(rect.width(), 4.0, places=6)
        self.assertAlmostEqual(rect.height(), 10.0, places=6)

    def test_footprint_goes_through_the_coordinate_system(self):
        path = self._footprint(_ScalingCoordinates(2.0), [50.0, 30.0])
        self.assertEqual(path.boundingRect(), QRectF(90.0, 56.0, 20.0, 8.0))

    def test_footprint_is_empty_for_non_attachments_or_malformed_positions(self):
        coordinates = _ScalingCoordinates()
        for condition_type in (
            Condition.TYPE_LINEAR,
            Condition.TYPE_AREA,
            Condition.TYPE_COUNT,
        ):
            with self.subTest(condition_type=condition_type):
                path = self._footprint(
                    coordinates,
                    [50.0, 30.0],
                    condition=self._condition(condition_type),
                )
                self.assertTrue(path.isEmpty())
        for position in ([], [50.0], [50.0, 30.0, 1.0]):
            with self.subTest(position=position):
                self.assertTrue(self._footprint(coordinates, position).isEmpty())
        self.assertEqual(coordinates.calls, [])

    def test_attachment_fits_area_checks_containment_and_backout_exclusions(self):
        coordinates = _ScalingCoordinates()
        condition = self._condition()
        backout = [40.0, 20.0, 60.0, 20.0, 60.0, 40.0, 40.0, 40.0]
        far_backout = [80.0, 80.0, 90.0, 80.0, 90.0, 90.0, 80.0, 90.0]
        cases = [
            ("inside, no backouts", [50.0, 60.0], [], True),
            ("inside, distant backout", [50.0, 60.0], [far_backout], True),
            ("overlaps a backout", [50.0, 30.0], [far_backout, backout], False),
            ("overlaps generator backout", [50.0, 30.0], (b for b in [backout]), False),
            ("sticks out of the area", [97.0, 60.0], [], False),
            ("entirely outside", [300.0, 300.0], [], False),
        ]
        for label, position, backouts, expected in cases:
            with self.subTest(label):
                self.assertIs(
                    attachment_fits_area(
                        coordinates, condition, position, 0.0, self.PARENT, backouts
                    ),
                    expected,
                )

    def test_attachment_fits_area_is_false_for_non_attachment_or_empty_parent(self):
        coordinates = _ScalingCoordinates()
        self.assertFalse(
            attachment_fits_area(
                coordinates,
                self._condition(Condition.TYPE_AREA),
                [50.0, 60.0],
                0.0,
                self.PARENT,
                [],
            )
        )
        self.assertFalse(
            attachment_fits_area(
                coordinates, self._condition(), [50.0, 60.0], 0.0, [0.0, 0.0], []
            )
        )


class ResizeCursorTests(unittest.TestCase):
    H = Qt.CursorShape.SizeHorCursor
    F = Qt.CursorShape.SizeFDiagCursor
    V = Qt.CursorShape.SizeVerCursor
    B = Qt.CursorShape.SizeBDiagCursor
    ALL = Qt.CursorShape.SizeAllCursor

    @staticmethod
    def _vector(degrees):
        return math.cos(math.radians(degrees)), math.sin(math.radians(degrees))

    def test_cursor_for_direction_bands_follow_the_direction_angle(self):
        H, F, V, B = self.H, self.F, self.V, self.B
        table = [
            (0, H),
            (10, H),
            (22, H),
            (23, F),
            (45, F),
            (67, F),
            (68, V),
            (90, V),
            (112, V),
            (113, B),
            (135, B),
            (157, B),
            (158, H),
            (170, H),
            (180, H),
            (-10, H),
            (-22, H),
            (-23, B),
            (-45, B),
            (-67, B),
            (-68, V),
            (-90, V),
            (-112, V),
            (-113, F),
            (-135, F),
            (-157, F),
            (-158, H),
        ]
        for degrees, expected in table:
            with self.subTest(degrees=degrees):
                self.assertEqual(cursor_for_direction(*self._vector(degrees)), expected)

    def test_resize_cursor_for_edge_uses_the_edge_perpendicular(self):
        H, F, V, B = self.H, self.F, self.V, self.B
        # Edge direction angle -> cursor for the perpendicular (edge angle + 90).
        table = [
            (0, V),
            (10, V),
            (20, V),
            (25, B),
            (45, B),
            (60, B),
            (70, H),
            (90, H),
            (110, H),
            (115, F),
            (135, F),
            (150, F),
            (160, V),
            (180, V),
            (-20, V),
            (-25, F),
            (-45, F),
            (-65, F),
            (-70, H),
            (-90, H),
            (112.6, F),
            (-112, H),
        ]
        for degrees, expected in table:
            with self.subTest(degrees=degrees):
                self.assertEqual(
                    resize_cursor_for_edge(*self._vector(degrees)), expected
                )

    def test_zero_length_vectors_use_the_move_cursor_below_a_nanounit_threshold(self):
        for function in (cursor_for_direction, resize_cursor_for_edge):
            with self.subTest(function=function.__name__):
                self.assertEqual(function(0.0, 0.0), self.ALL)
                self.assertEqual(function(5e-10, -5e-10), self.ALL)
                self.assertNotEqual(function(1.5e-9, 0.0), self.ALL)
                self.assertNotEqual(function(0.0, 1.5e-9), self.ALL)
                self.assertNotEqual(function(5e-10, 1.0), self.ALL)
                self.assertNotEqual(function(1.0, 5e-10), self.ALL)
                # The threshold is strict: a component of exactly 1e-9 is a direction.
                self.assertNotEqual(function(1e-9, 0.0), self.ALL)
                self.assertNotEqual(function(0.0, 1e-9), self.ALL)


class PolygonCentroidTests(unittest.TestCase):
    def test_centroid_of_trapezoid_with_unit_area_differs_from_vertex_mean(self):
        # Area exactly 1.0; centroid y = 5/12 while the vertex mean y is 0.5.
        pos = [0.0, 0.0, 1.5, 0.0, 1.0, 1.0, 0.5, 1.0]
        x, y = polygon_centroid(pos, 4)
        self.assertAlmostEqual(x, 0.75, places=9)
        self.assertAlmostEqual(y, 5.0 / 12.0, places=9)

    def test_centroid_is_independent_of_winding(self):
        clockwise = [0.0, 0.0, 6.0, 0.0, 6.0, 2.0, 0.0, 2.0]
        counter = [0.0, 2.0, 6.0, 2.0, 6.0, 0.0, 0.0, 0.0]
        self.assertEqual(polygon_centroid(clockwise, 4), (3.0, 1.0))
        self.assertEqual(polygon_centroid(counter, 4), (3.0, 1.0))

    def test_degenerate_polygon_falls_back_to_the_vertex_mean(self):
        # Collinear vertices have zero area; the mean of (0,0),(1,2),(5,10) is (2,4).
        self.assertEqual(
            polygon_centroid([0.0, 0.0, 1.0, 2.0, 5.0, 10.0], 3), (2.0, 4.0)
        )

    def test_degenerate_fallback_averages_only_the_first_n_vertices(self):
        pos = [0.0, 0.0, 1.0, 2.0, 5.0, 10.0, 100.0, 100.0]
        self.assertEqual(polygon_centroid(pos, 3), (2.0, 4.0))

    def test_only_the_first_n_vertices_are_used(self):
        pos = [0.0, 0.0, 4.0, 0.0, 4.0, 4.0, 0.0, 4.0, 999.0, 999.0]
        self.assertEqual(polygon_centroid(pos, 4), (2.0, 2.0))


def _box(left, top, width, height):
    right, bottom = left + width, top + height
    return geometry_utils.closed_polygon_path(
        [left, top, right, top, right, bottom, left, bottom]
    )


class VisibleAreaAnchorTests(unittest.TestCase):
    def _anchor(self, path, *cutouts):
        for cutout in cutouts:
            path = path.subtracted(cutout)
        return geometry_utils.visible_area_anchor(path)

    def _assert_point(self, point, expected, places=6):
        self.assertAlmostEqual(point[0], expected[0], places=places)
        self.assertAlmostEqual(point[1], expected[1], places=places)

    def test_the_centre_does_not_depend_on_where_the_page_is_or_how_it_is_mirrored(
        self,
    ):
        for offset_x, offset_y in ((0.0, 0.0), (250000.0, -90000.0)):
            for mirrored in (False, True):
                with self.subTest(offset=(offset_x, offset_y), mirrored=mirrored):
                    left = 10.0 if mirrored else 60.0
                    anchor = self._anchor(
                        _box(offset_x, offset_y, 100.0, 100.0),
                        _box(offset_x + left, offset_y + 10.0, 30.0, 60.0),
                    )
                    x = (500000.0 - 1800.0 * (left + 15.0)) / 8200.0
                    y = (500000.0 - 1800.0 * 40.0) / 8200.0
                    self._assert_point(anchor, (offset_x + x, offset_y + y), places=5)

    def test_rounding_noise_does_not_choose_another_place(self):
        shown = []
        for offset in (0.0, 0.1):
            anchor = self._anchor(
                _box(offset, offset, 120.0, 100.0),
                _box(offset + 40.0, offset + 20.0, 20.0, 20.0),
            )
            shown.append((anchor[0] - offset, anchor[1] - offset))
        self._assert_point(shown[1], shown[0])

    def test_an_island_inside_a_cutout_counts_as_visible(self):
        path = QPainterPath()
        for box in (
            _box(0.0, 0.0, 100.0, 100.0),
            _box(60.0, 20.0, 30.0, 60.0),
            _box(70.0, 30.0, 10.0, 10.0),
        ):
            path.addPath(box)
        area = 10000.0 - 1800.0 + 100.0
        self._assert_point(
            geometry_utils.visible_area_anchor(path),
            (
                (500000.0 - 1800.0 * 75.0 + 100.0 * 75.0) / area,
                (500000.0 - 1800.0 * 50.0 + 100.0 * 35.0) / area,
            ),
        )

    def test_a_shape_without_any_area_has_no_anchor(self):
        self.assertIsNone(geometry_utils.visible_area_anchor(QPainterPath()))
        line = QPainterPath()
        line.moveTo(0.0, 0.0)
        line.lineTo(10.0, 0.0)
        self.assertIsNone(geometry_utils.visible_area_anchor(line))
        flat = geometry_utils.closed_polygon_path([0.0, 0.0, 5.0, 0.0, 9.0, 0.0])
        self.assertIsNone(geometry_utils.visible_area_anchor(flat))
        covered = _box(0.0, 0.0, 10.0, 10.0)
        covered.addPath(_box(0.0, 0.0, 10.0, 10.0))
        self.assertIsNone(geometry_utils.visible_area_anchor(covered))

    def test_a_flat_remainder_beside_the_shape_changes_nothing(self):
        path = _box(0.0, 0.0, 100.0, 40.0)
        path.moveTo(300.0, 0.0)
        path.lineTo(400.0, 0.0)
        path.moveTo(500.0, 0.0)
        path.lineTo(600.0, 0.0)
        path.lineTo(550.0, 0.0)
        path.closeSubpath()
        self._assert_point(geometry_utils.visible_area_anchor(path), (50.0, 20.0))

    def test_the_centre_stays_until_it_is_too_close_to_an_edge(self):
        wide = _box(0.0, 0.0, 200.0, 60.0)
        cases = {
            "far enough": (120.0, (997500.0 / 10500.0, 30.0)),
            "too close": (100.5, (50.25, 30.0)),
            "inside the cutout": (85.0, (157.5, 30.0)),
        }
        for label, (left, expected) in cases.items():
            with self.subTest(label):
                cutout = _box(left, 5.0, 30.0, 50.0)
                self._assert_point(self._anchor(wide, cutout), expected)

    def test_the_centre_is_kept_exactly_at_the_limit(self):
        path = QPainterPath()
        for left, size in ((0.0, 100.0), (19.0, 62.0), (41.0, 18.0)):
            path.addPath(_box(left, left, size, size))
        self._assert_point(geometry_utils.visible_area_anchor(path), (50.0, 50.0))

    def test_a_stray_line_across_the_shape_changes_nothing(self):
        path = _box(0.0, 0.0, 100.0, 40.0)
        path.moveTo(0.0, 20.0)
        path.lineTo(100.0, 20.0)
        self._assert_point(geometry_utils.visible_area_anchor(path), (50.0, 20.0))

    def test_an_outline_that_is_not_closed_counts(self):
        path = QPainterPath()
        path.moveTo(0.0, 0.0)
        path.lineTo(30.0, 0.0)
        path.lineTo(0.0, 30.0)
        self._assert_point(geometry_utils.visible_area_anchor(path), (10.0, 10.0))

    def test_an_open_outline_is_searched_as_if_it_were_closed(self):
        path = QPainterPath()
        path.moveTo(0.0, 0.0)
        for corner in ((100.0, 0.0), (100.0, 60.0), (0.0, 60.0)):
            path.lineTo(*corner)
        path.addPath(_box(35.0, 6.0, 35.0, 40.0))
        self._assert_point(geometry_utils.visible_area_anchor(path), (17.5, 30.0))

    def test_an_extremely_thin_remainder_still_gets_a_place_on_it(self):
        thin = 1e-7
        path = QPainterPath()
        path.addPath(_box(0.0, 0.0, thin, thin))
        path.addPath(_box(10.0, 0.0, thin, thin))
        x, _y = geometry_utils.visible_area_anchor(path)
        self.assertLess(min(x, abs(x - 10.0)), 1e-6)

    def test_a_place_that_is_only_as_good_as_the_centre_does_not_replace_it(self):
        corners = [(0, 0), (1, 0), (1, 1), (3, 1), (3, 0), (4, 0), (4, 2), (2, 2)]
        corners += [(2, 3), (0, 3)]
        path = geometry_utils.closed_polygon_path(
            [value / 10.0 for corner in corners for value in corner]
        )
        self._assert_point(geometry_utils.visible_area_anchor(path), (0.175, 0.15))

    def test_the_first_corner_of_a_flush_cutout_makes_no_difference(self):
        corners = [(20.0, 60.0), (30.0, 60.0), (30.0, 140.0), (20.0, 140.0)]
        turned = [(y, x) for x, y in corners]
        for label, ring in (("side", corners), ("top", turned)):
            for step in (1, -1):
                for first in range(len(ring)):
                    with self.subTest(label, step=step, first=first):
                        drawn = (ring[first:] + ring[:first])[::step]
                        path = _box(20.0, 20.0, 130.0, 130.0)
                        path.addPath(
                            geometry_utils.closed_polygon_path(
                                [value for corner in drawn for value in corner]
                            )
                        )
                        along = (16900.0 * 85.0 - 800.0 * 25.0) / 16100.0
                        across = (16900.0 * 85.0 - 800.0 * 100.0) / 16100.0
                        expected = (
                            (along, across) if label == "side" else (across, along)
                        )
                        self._assert_point(
                            geometry_utils.visible_area_anchor(path), expected
                        )

    def test_a_cutout_along_an_edge_is_subtracted_whatever_way_it_is_drawn(self):
        sides = {
            "left": ((20.0, 60.0, 10.0, 80.0), (25.0, 100.0)),
            "right": ((110.0, 60.0, 10.0, 80.0), (115.0, 100.0)),
            "top": ((30.0, 50.0, 80.0, 10.0), (70.0, 55.0)),
            "bottom": ((30.0, 140.0, 80.0, 10.0), (70.0, 145.0)),
        }
        for side, (box, (cut_x, cut_y)) in sides.items():
            for reverse_outline in (False, True):
                for reverse_cutout in (False, True):
                    with self.subTest(
                        side, outline=reverse_outline, cutout=reverse_cutout
                    ):
                        outline = _box(20.0, 50.0, 100.0, 100.0)
                        cutout = _box(*box)
                        path = QPainterPath()
                        path.addPath(
                            outline.toReversed() if reverse_outline else outline
                        )
                        path.addPath(cutout.toReversed() if reverse_cutout else cutout)
                        self._assert_point(
                            geometry_utils.visible_area_anchor(path),
                            (
                                (700000.0 - 800.0 * cut_x) / 9200.0,
                                (1000000.0 - 800.0 * cut_y) / 9200.0,
                            ),
                        )

    def test_the_widest_place_wins_in_either_direction(self):
        for turned in (False, True):
            for offset in (0.0, -500.0):
                with self.subTest(turned=turned, offset=offset):
                    outer = (offset, offset, 100.0, 60.0)
                    cutout = (offset + 30.0, offset + 6.0, 35.0, 40.0)
                    if turned:
                        outer = (offset, offset, 60.0, 100.0)
                        cutout = (offset + 6.0, offset + 30.0, 40.0, 35.0)
                    anchor = self._anchor(_box(*outer), _box(*cutout))
                    along, across = anchor[::-1] if turned else anchor
                    self.assertAlmostEqual(along, offset + 82.5)
                    self.assertAlmostEqual(across, offset + 30.0)

    def test_a_very_small_shape_follows_the_same_rule(self):
        path = self._anchor(_box(0.0, 0.0, 0.1, 0.06), _box(0.03, 0.006, 0.035, 0.04))
        self._assert_point(path, (0.0825, 0.03), places=5)

    def test_equally_wide_places_choose_the_one_nearest_to_the_centre(self):
        cutouts = ((20.0, 60.0), (100.0, 30.0), (150.0, 70.0))
        for turned in (False, True):
            with self.subTest(turned=turned):
                if turned:
                    path = self._anchor(
                        _box(0.0, 0.0, 20.0, 240.0),
                        *(_box(-5.0, start, 30.0, size) for start, size in cutouts),
                    )
                else:
                    path = self._anchor(
                        _box(0.0, 0.0, 240.0, 20.0),
                        *(_box(start, -5.0, size, 30.0) for start, size in cutouts),
                    )
                self._assert_point(path, (10.0, 140.0) if turned else (140.0, 10.0))

    def test_two_places_that_are_equal_in_every_way_give_a_fixed_choice(self):
        path = _box(0.0, 0.0, 100.0, 60.0)
        self._assert_point(
            self._anchor(path, _box(30.0, 5.0, 40.0, 50.0)), (85.0, 30.0)
        )

    def test_the_place_is_measured_to_sloping_edges(self):
        path = QPainterPath()
        path.addPath(
            geometry_utils.closed_polygon_path(
                [10.0, 20.0, 130.0, 20.0, 70.0, 100.0, 40.0, 100.0]
            )
        )
        path.addPath(_box(45.0, 25.0, 40.0, 55.0))
        self._assert_point(geometry_utils.visible_area_anchor(path), (33.59375, 52.5))

    def test_the_tallest_bands_are_searched_when_there_are_many(self):
        steps = 20
        size = 200.0
        corners = []
        for index in range(steps):
            corners += [index, steps - index, index + 1, steps - index]
        corners += [size - steps, 0.0]
        for index in range(steps):
            corners += [size - steps + index, index + 1, size - steps + index + 1]
            corners += [index + 1]
        for index in range(steps):
            corners += [size - index, size - steps + index]
            corners += [size - index - 1, size - steps + index]
        corners += [steps, size]
        for index in range(steps):
            corners += [steps - index, size - index - 1, steps - index - 1]
            corners += [size - index - 1]
        path = geometry_utils.closed_polygon_path(corners).subtracted(
            _box(60.0, 25.0, 100.0, 150.0)
        )
        self._assert_point(geometry_utils.visible_area_anchor(path), (30.0, 100.0))

    def test_corners_that_are_almost_level_do_not_disturb_the_search(self):
        almost = math.nextafter(100.0, 200.0)
        path = geometry_utils.closed_polygon_path(
            [0.0, 0.0, 100.0, 0.0, 100.0, 100.0, 50.0, 100.0, 50.0, almost, 0.0, almost]
        )
        path.addPath(_box(20.0, 20.0, 50.0, 60.0))
        self._assert_point(geometry_utils.visible_area_anchor(path), (85.0, 50.0))

    def test_an_outline_with_many_corners_keeps_the_anchor_on_the_shape(self):
        def circle(radius, count):
            return geometry_utils.closed_polygon_path(
                [
                    value
                    for index in range(count)
                    for value in (
                        radius * math.cos(2.0 * math.pi * index / count),
                        radius * math.sin(2.0 * math.pi * index / count),
                    )
                ]
            )

        path = circle(100.0, 90).subtracted(circle(60.0, 45))
        anchor = geometry_utils.visible_area_anchor(path)
        self.assertTrue(path.contains(QPointF(*anchor)))
        self.assertAlmostEqual(math.hypot(*anchor), 80.0, delta=2.0)


class RotatePositionCoordsTests(unittest.TestCase):
    def assertCoords(self, actual, expected):
        self.assertEqual(len(actual), len(expected), msg=repr(actual))
        for index, (a, e) in enumerate(zip(actual, expected, strict=False)):
            self.assertAlmostEqual(
                a, e, places=9, msg=f"index {index:d}: {actual!r} vs {expected!r}"
            )

    def test_empty_position_returns_an_empty_copy(self):
        pos = []
        result = rotate_position_coords(pos, 45.0)
        self.assertEqual(result, [])
        self.assertIsNot(result, pos)

    def test_points_rotate_about_the_bounding_box_centre_by_default(self):
        pos = [0.0, 0.0, 4.0, 0.0, 4.0, 2.0]
        self.assertCoords(
            rotate_position_coords(pos, 90.0), [3.0, -1.0, 3.0, 3.0, 1.0, 3.0]
        )
        self.assertCoords(
            rotate_position_coords(pos, 180.0), [4.0, 2.0, 0.0, 2.0, 0.0, 0.0]
        )

    def test_rotation_follows_the_standard_matrix_for_an_oblique_angle(self):
        root3 = math.sqrt(3.0)
        pos = [0.0, 0.0, 4.0, 0.0, 4.0, 2.0]
        expected = [
            2.5 - root3,
            -root3 / 2.0,
            2.5 + root3,
            2.0 - root3 / 2.0,
            1.5 + root3,
            2.0 + root3 / 2.0,
        ]
        self.assertCoords(rotate_position_coords(pos, 30.0), expected)

    def test_trailing_values_beyond_complete_points_are_preserved(self):
        pos = [0.0, 0.0, 4.0, 0.0, 4.0, 2.0, 9.5]
        result = rotate_position_coords(pos, 90.0)
        self.assertCoords(result, [3.0, -1.0, 3.0, 3.0, 1.0, 3.0, 9.5])
        self.assertEqual(pos, [0.0, 0.0, 4.0, 0.0, 4.0, 2.0, 9.5])

    def test_linear_rotation_moves_only_the_two_end_points_about_their_midpoint(self):
        pos = [0.0, 0.0, 4.0, 0.0, 100.0, 100.0]
        self.assertCoords(
            rotate_position_coords(pos, 90.0, is_linear=True),
            [2.0, -2.0, 2.0, 2.0, 100.0, 100.0],
        )
        self.assertCoords(
            rotate_position_coords([0.0, 0.0, 4.0, 0.0], 90.0, is_linear=True),
            [2.0, -2.0, 2.0, 2.0],
        )
        # Midpoint (3, 5) with every coordinate distinct, so an x/y mix-up shows.
        self.assertCoords(
            rotate_position_coords(
                [1.0, 2.0, 5.0, 8.0, 100.0, 100.0], 90.0, is_linear=True
            ),
            [6.0, 3.0, 0.0, 7.0, 100.0, 100.0],
        )

    def test_single_point_linear_rotation_falls_back_to_the_bounding_box(self):
        self.assertCoords(
            rotate_position_coords([3.0, 4.0], 90.0, is_linear=True), [3.0, 4.0]
        )

    def test_area_rotation_pivots_on_the_centroid_but_other_shapes_on_the_box(self):
        triangle = [0.0, 0.0, 6.0, 0.0, 0.0, 3.0]
        # centroid (2, 1) vs bounding-box centre (3, 1.5): half turn maps p to 2*c - p.
        self.assertCoords(
            rotate_position_coords(triangle, 180.0, is_area=True),
            [4.0, 2.0, -2.0, 2.0, 4.0, -1.0],
        )
        self.assertCoords(
            rotate_position_coords(triangle, 180.0),
            [6.0, 3.0, 0.0, 3.0, 6.0, 0.0],
        )

    def test_two_point_area_rotates_like_a_segment_about_its_midpoint(self):
        self.assertCoords(
            rotate_position_coords([0.0, 0.0, 4.0, 0.0], 180.0, is_area=True),
            [4.0, 0.0, 0.0, 0.0],
        )

    def test_curved_rotation_pivots_on_the_processed_curve_centre_and_moves_two_points(
        self,
    ):
        geometry = _CurvedGeometry((10.0, 20.0, 30.0, 40.0, 3.0, 6.0))
        pos = [1.0, 2.0, 7.0, 4.0, 5.0, 9.0, 0.5]
        result = rotate_position_coords(pos, 90.0, is_curved=True, linear_geom=geometry)
        self.assertEqual(geometry.calls, [(pos, 1.0, 2.0, 7.0, 4.0, 5.0, 9.0)])
        # Only the first two points rotate about the processed centre (3, 6); the
        # control point (5, 9) and the trailing bulge value are untouched.
        self.assertCoords(result, [7.0, 4.0, 5.0, 10.0, 5.0, 9.0, 0.5])

    def test_curved_rotation_uses_the_full_rotation_matrix(self):
        root3 = math.sqrt(3.0)
        geometry = _CurvedGeometry((10.0, 20.0, 30.0, 40.0, 3.0, 6.0))
        pos = [1.0, 2.0, 7.0, 4.0, 5.0, 9.0]
        result = rotate_position_coords(pos, 30.0, is_curved=True, linear_geom=geometry)
        self.assertCoords(
            result,
            [5.0 - root3, 5.0 - 2.0 * root3, 4.0 + 2.0 * root3, 8.0 - root3, 5.0, 9.0],
        )

    def test_curved_rotation_requires_the_curved_flag(self):
        geometry = _CurvedGeometry((10.0, 20.0, 30.0, 40.0, 3.0, 6.0))
        pos = [1.0, 2.0, 7.0, 4.0, 5.0, 9.0]
        result = rotate_position_coords(pos, 180.0, linear_geom=geometry)
        self.assertEqual(geometry.calls, [])
        # Bounding-box pivot (4, 5.5), not the processed curve centre.
        self.assertCoords(result, [7.0, 9.0, 1.0, 7.0, 3.0, 2.0])
        self.assertCoords(
            rotate_position_coords(pos, 180.0, is_curved=False, linear_geom=geometry),
            [7.0, 9.0, 1.0, 7.0, 3.0, 2.0],
        )

    def test_curved_rotation_takes_precedence_over_linear(self):
        geometry = _CurvedGeometry((0.0, 0.0, 0.0, 0.0, 2.0, 3.0))
        pos = [0.0, 0.0, 4.0, 0.0, 2.0, 3.0]
        result = rotate_position_coords(
            pos, 90.0, is_curved=True, is_linear=True, linear_geom=geometry
        )
        self.assertCoords(result, [5.0, 1.0, 5.0, 5.0, 2.0, 3.0])

    def test_curved_flag_without_geometry_or_enough_values_is_ignored(self):
        geometry = _CurvedGeometry((0.0, 0.0, 0.0, 0.0, 9.0, 9.0))
        four = [0.0, 0.0, 4.0, 0.0]
        five = [0.0, 0.0, 4.0, 0.0, 7.0]
        self.assertCoords(
            rotate_position_coords(four, 180.0, is_curved=True, linear_geom=geometry),
            [4.0, 0.0, 0.0, 0.0],
        )
        self.assertCoords(
            rotate_position_coords(five, 180.0, is_curved=True, linear_geom=geometry),
            [4.0, 0.0, 0.0, 0.0, 7.0],
        )
        self.assertEqual(geometry.calls, [])
        triangle = [0.0, 0.0, 4.0, 0.0, 2.0, 3.0]
        self.assertCoords(
            rotate_position_coords(triangle, 180.0, is_curved=True, linear_geom=None),
            [4.0, 3.0, 0.0, 3.0, 2.0, 0.0],
        )


class RotateAndMirrorPointsTests(unittest.TestCase):
    def test_rotate_points_around_an_explicit_centre(self):
        result = rotate_points_around([3.0, 2.0, 1.0, 0.0, 7.0], 90.0, 1.0, 1.0)
        self.assertEqual(len(result), 5)
        for actual, expected in zip(result, [0.0, 3.0, 2.0, 1.0, 7.0], strict=False):
            self.assertAlmostEqual(actual, expected, places=9)

    def test_rotate_points_around_oblique_angle_uses_both_trig_terms(self):
        root3 = math.sqrt(3.0)
        result = rotate_points_around([3.0, 1.0], 30.0, 1.0, 0.0)
        self.assertAlmostEqual(result[0], 0.5 + root3, places=9)
        self.assertAlmostEqual(result[1], 1.0 + root3 / 2.0, places=9)

    def test_rotate_points_around_empty_input_returns_an_empty_copy(self):
        pos = []
        result = rotate_points_around(pos, 90.0, 0.0, 0.0)
        self.assertEqual(result, [])
        self.assertIsNot(result, pos)

    def test_mirror_points_around_reflects_only_the_requested_axis(self):
        pos = [1.0, 2.0, 5.0, 6.0, 9.0]
        self.assertEqual(
            mirror_points_around(pos, 3.0, 4.0, True), [5.0, 2.0, 1.0, 6.0, 9.0]
        )
        self.assertEqual(
            mirror_points_around(pos, 3.0, 4.0, False), [1.0, 6.0, 5.0, 2.0, 9.0]
        )
        self.assertEqual(pos, [1.0, 2.0, 5.0, 6.0, 9.0])

    def test_mirror_points_around_empty_input_returns_an_empty_copy(self):
        pos = []
        result = mirror_points_around(pos, 3.0, 4.0, True)
        self.assertEqual(result, [])
        self.assertIsNot(result, pos)

    def test_mirror_position_coords_negates_the_curve_bulge_only_when_curved(self):
        pos = [0.0, 0.0, 2.0, 0.0, 1.0, 1.0, 0.5]
        self.assertEqual(
            mirror_position_coords(pos, 1.0, 0.0, True, is_curved=True),
            [2.0, 0.0, 0.0, 0.0, 1.0, 1.0, -0.5],
        )
        self.assertEqual(
            mirror_position_coords(pos, 1.0, 0.0, True),
            [2.0, 0.0, 0.0, 0.0, 1.0, 1.0, 0.5],
        )
        self.assertEqual(
            mirror_position_coords(pos, 1.0, 0.0, False, is_curved=True),
            [0.0, 0.0, 2.0, 0.0, 1.0, -1.0, -0.5],
        )

    def test_mirror_position_coords_curved_without_a_bulge_value_is_just_a_mirror(self):
        pos = [0.0, 0.0, 2.0, 0.0, 1.0, 1.0]
        self.assertEqual(
            mirror_position_coords(pos, 1.0, 0.0, True, is_curved=True),
            [2.0, 0.0, 0.0, 0.0, 1.0, 1.0],
        )


class AnnotationBoxTurnTests(unittest.TestCase):
    CORNERS: ClassVar[list] = [0.0, 0.0, 10.0, 4.0]

    def _turn(self, kind, position):
        return annotation_box_turn(BidAnnotation("a", kind), position)

    def test_a_turned_box_turns_around_its_centre(self):
        turned = BoxTurn(180.0, 5.0, 2.0)
        for kind, position in (
            ("text", [5.0, 2.0, 10.0, 4.0, math.pi]),
            ("oval", [*self.CORNERS, math.pi]),
            ("rect", [*self.CORNERS, *self.CORNERS, math.pi]),
            ("highlight", [*self.CORNERS, *self.CORNERS, math.pi]),
        ):
            with self.subTest(kind=kind):
                self.assertEqual(self._turn(kind, position), turned)

    def test_a_box_drawn_straight_has_no_turn(self):
        for kind, position in (
            ("text", [5.0, 2.0, 10.0, 4.0]),
            ("text", [5.0, 2.0, 10.0, 4.0, 0.0]),
            ("oval", self.CORNERS),
            ("rect", [*self.CORNERS, math.pi]),
            ("highlight", [*self.CORNERS, math.pi]),
            ("namedview", [*self.CORNERS, *self.CORNERS, math.pi]),
        ):
            with self.subTest(kind=kind, position=position):
                self.assertEqual(self._turn(kind, position), BoxTurn())


class MirrorSinglePointTests(unittest.TestCase):
    def test_mirror_points_around_mirrors_a_lone_point_on_each_axis(self):
        # One complete point is still mirrored; only an empty list is returned as-is.
        pos = [1.0, 2.0]
        self.assertEqual(mirror_points_around(pos, 3.0, 4.0, True), [5.0, 2.0])
        self.assertEqual(mirror_points_around(pos, 3.0, 4.0, False), [1.0, 6.0])
        self.assertEqual(pos, [1.0, 2.0])
        # A dangling coordinate without its partner is not a point and stays put.
        self.assertEqual(mirror_points_around([1.0], 3.0, 4.0, True), [1.0])
