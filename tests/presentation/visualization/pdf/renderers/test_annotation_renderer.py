import math
import os
import unittest
from typing import ClassVar

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import (
    QApplication,
)

from ost_visualizer.domain.entities.annotation import BidAnnotation
from ost_visualizer.domain.entities.named_view import named_view_position_from_bounds
from ost_visualizer.presentation.utils.annotation_defaults import (
    get_annotation_style_for_tool,
    set_annotation_style_for_tool,
)
from ost_visualizer.presentation.visualization.pdf.renderers.annotation_renderer import (
    CLOUD_SCALLOP_SIZE_SCALE,
    _arc_to_bezier,
    _compute_centers_from_samples,
    _ensure_clockwise,
    _length,
    _midpoint,
    _normalize,
    _polygon_perimeter_edges,
    _sample_along_perimeter,
    calculate_annotation_geometry,
    calculate_cloud_scallop_radius,
    calculate_dimension_geometry,
    calculate_dimension_segments,
    calculate_highlight_quad_path,
    canonical_highlight_quads,
    create_cloud_path_points,
    format_dimension_distance,
    highlight_position_coordinates,
    text_angle_on_page,
    upright_label_angle,
)

_SIDE_EPSILON = 1e-6
_OUTLINE_EPSILON = 1e-9


class BidDimensionAnnotationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_dimension_distance_uses_existing_feet_inches_rounding(self):
        self.assertEqual(format_dimension_distance(255.0), "21' - 3\"")
        self.assertEqual(format_dimension_distance(18.0), "1' - 6\"")
        self.assertEqual(format_dimension_distance(6.0), '6"')
        self.assertEqual(format_dimension_distance(12.0), "1' - 0\"")
        self.assertEqual(format_dimension_distance(255.5), "21' - 3 1/2\"")
        self.assertEqual(format_dimension_distance(0.4), '3/8"')
        self.assertEqual(format_dimension_distance(0.0), "")

    def test_cloud_scallop_radius_is_quarter_of_legacy_size(self):
        self.assertEqual(CLOUD_SCALLOP_SIZE_SCALE, 0.25)
        self.assertAlmostEqual(calculate_cloud_scallop_radius(30.0, 2.0), 5.0)
        self.assertAlmostEqual(calculate_cloud_scallop_radius(300.0, 2.0), 12.5)
        # Legacy radius is clamped to [15, 50] before the quarter scale is applied.
        self.assertAlmostEqual(calculate_cloud_scallop_radius(1.0, 2.0), 3.75)

    def test_cloud_path_uses_quarter_size_scallop_density(self):
        segments = create_cloud_path_points(
            [(0.0, 0.0), (400.0, 0.0), (400.0, 400.0), (0.0, 400.0)]
        )
        self.assertEqual(len(segments), 80)
        # The scalloped outline starts on the first polygon vertex. Each scallop is
        # two curves, and no curve after the first scallop carries a start point.
        self.assertEqual(segments[0][0], (0.0, 0.0))
        self.assertTrue(all(segment[0] is None for segment in segments[2:]))
        # Closed rings and open rings yield the same cloud.
        closed = create_cloud_path_points(
            [(0.0, 0.0), (400.0, 0.0), (400.0, 400.0), (0.0, 400.0), (0.0, 0.0)]
        )
        self.assertEqual(closed, segments)

    def test_renderer_uses_annotation_color_not_global_default_style(self):

        annotation = BidAnnotation(
            uid="a1",
            annotation_type="rect",
            position=[1.0, 2.0, 13.0, 14.0],
            color="#336699",
            width=4.0,
        )
        previous_style = get_annotation_style_for_tool("rect")
        set_annotation_style_for_tool("rect", color="#ff0000", line_width=9.0)
        self.addCleanup(
            set_annotation_style_for_tool,
            "rect",
            color=previous_style.color,
            line_width=previous_style.line_width,
        )

        def call_list(position):
            return list(position)

        geometry = calculate_annotation_geometry(
            annotation,
            call_list,
        )
        self.assertEqual(get_annotation_style_for_tool("rect").line_width, 9.0)
        self.assertEqual(geometry["color"], "#336699")
        self.assertEqual(geometry["width"], 4.0)

    def test_renderer_ignores_unpaired_polygon_coordinate(self):
        annotation = BidAnnotation(
            uid="polygon-1",
            annotation_type="polygon",
            position=[0.0, 0.0, 10.0, 0.0, 5.0],
        )

        def call_list(position):
            return list(position)

        geometry = calculate_annotation_geometry(
            annotation,
            call_list,
        )
        self.assertEqual(geometry["type"], "polygon")
        self.assertEqual(geometry["points"], [(0.0, 0.0), (10.0, 0.0)])

    def test_dimension_geometry_is_ignored_when_position_is_invalid(self):
        geometry = calculate_annotation_geometry(
            BidAnnotation(uid="bad", annotation_type="dimension", position=[0.0, 0.0]),
            lambda values: values,
        )
        self.assertEqual(geometry["type"], "dimension")
        self.assertNotIn("dimension", geometry)

    def test_dimension_geometry_reports_label_and_transformed_endpoints(self):
        geometry = calculate_annotation_geometry(
            BidAnnotation(
                uid="dimension",
                annotation_type="dimension",
                position=[0.0, 0.0, 255.0, 0.0],
            ),
            lambda values: [value * 2.0 for value in values],
        )
        dimension = geometry["dimension"]
        self.assertEqual(
            (dimension["x1"], dimension["y1"], dimension["x2"], dimension["y2"]),
            (0.0, 0.0, 510.0, 0.0),
        )
        self.assertEqual(dimension["label"], "21' - 3\"")


def _scale2(values):
    return [value * 2.0 for value in values]


def _identity(values):
    return list(values)


def _bezier_midpoint(start, cp1, cp2, end):
    return tuple(
        (start[axis] + 3.0 * cp1[axis] + 3.0 * cp2[axis] + end[axis]) / 8.0
        for axis in (0, 1)
    )


def _outside_distance(point, side):
    # Distance beyond the nearest edge of an axis-aligned [0, side] square.
    return max(-point[0], point[0] - side, -point[1], point[1] - side)


def _distance_to_polygon(point, polygon):
    best = float("inf")
    for index, (ax, ay) in enumerate(polygon):
        bx, by = polygon[(index + 1) % len(polygon)]
        dx, dy = bx - ax, by - ay
        t = ((point[0] - ax) * dx + (point[1] - ay) * dy) / (dx * dx + dy * dy)
        t = max(0.0, min(1.0, t))
        best = min(best, math.hypot(point[0] - ax - t * dx, point[1] - ay - t * dy))
    return best


def _enclosed_area(points):
    following = [*points[1:], points[0]]
    return 0.5 * abs(
        sum(
            ax * by - bx * ay
            for (ax, ay), (bx, by) in zip(points, following, strict=True)
        )
    )


def _perimeter_position(point, side):
    x, y = point
    if abs(y) < _SIDE_EPSILON:
        return x
    if abs(x - side) < _SIDE_EPSILON:
        return side + y
    if abs(y - side) < _SIDE_EPSILON:
        return 3 * side - x
    return 4 * side - y


class HighlightQuadGeometryTests(unittest.TestCase):
    def test_coordinates_drop_a_trailing_unpaired_value_and_short_lists(self):
        self.assertEqual(highlight_position_coordinates([1, 2, 3, 4]), [1, 2, 3, 4])
        self.assertEqual(highlight_position_coordinates([1, 2, 3, 4, 5]), [1, 2, 3, 4])
        self.assertEqual(
            highlight_position_coordinates([1, 2, 3, 4, 5, 6]), [1, 2, 3, 4, 5, 6]
        )
        self.assertEqual(highlight_position_coordinates([1, 2, 3]), [])
        self.assertEqual(highlight_position_coordinates([]), [])

    def test_two_points_become_their_axis_aligned_bounds_in_any_order(self):
        expected = [((1, 2), (5, 2), (1, 6), (5, 6))]
        self.assertEqual(canonical_highlight_quads([(5, 6), (1, 2)]), expected)
        self.assertEqual(canonical_highlight_quads([(1, 6), (5, 2)]), expected)
        self.assertEqual(canonical_highlight_quads([(1, 2), (5, 6)]), expected)

    def test_point_counts_that_are_not_a_whole_number_of_quads_yield_nothing(self):
        self.assertEqual(canonical_highlight_quads([]), [])
        self.assertEqual(canonical_highlight_quads([(1, 1)]), [])
        self.assertEqual(canonical_highlight_quads([(1, 1), (2, 2), (3, 3)]), [])
        self.assertEqual(canonical_highlight_quads([(0, 0)] * 5), [])
        self.assertEqual(canonical_highlight_quads([(0, 0)] * 6), [])

    def test_wide_rectangle_is_ordered_top_left_top_right_bottom_left_bottom_right(
        self,
    ):
        corners = [(0, 0), (80, 0), (80, 40), (0, 40)]
        expected = [((0, 0), (80, 0), (0, 40), (80, 40))]
        self.assertEqual(canonical_highlight_quads(corners), expected)
        # The result does not depend on the order the corners were stored in.
        self.assertEqual(canonical_highlight_quads(corners[2:] + corners[:2]), expected)
        self.assertEqual(canonical_highlight_quads(corners[::-1]), expected)

    def test_tall_rectangle_starts_along_its_long_axis(self):
        corners = [(0, 0), (40, 0), (40, 80), (0, 80)]
        expected = [((40, 0), (40, 80), (0, 0), (0, 80))]
        self.assertEqual(canonical_highlight_quads(corners), expected)
        self.assertEqual(canonical_highlight_quads(corners[::-1]), expected)

    def test_skewed_quad_keeps_its_corners_with_the_long_edges_first(self):
        corners = [(30.0, 20.0), (100.0, 40.0), (90.0, 70.0), (20.0, 50.0)]
        expected = [((30.0, 20.0), (100.0, 40.0), (20.0, 50.0), (90.0, 70.0))]
        self.assertEqual(canonical_highlight_quads(corners), expected)
        self.assertEqual(canonical_highlight_quads(corners[::-1]), expected)

    def test_each_group_of_four_points_is_ordered_independently(self):
        first = [(0, 0), (80, 0), (80, 40), (0, 40)]
        second = [(100, 0), (140, 0), (140, 80), (100, 80)]
        self.assertEqual(
            canonical_highlight_quads(first + second),
            [
                ((0, 0), (80, 0), (0, 40), (80, 40)),
                ((140, 0), (140, 80), (100, 0), (100, 80)),
            ],
        )

    def test_quad_path_places_bluebeam_controls_a_fixed_fraction_beyond_each_corner(
        self,
    ):
        quad = ((0.0, 0.0), (80.0, 0.0), (0.0, 40.0), (80.0, 40.0))
        c = 40.0 / 4.2426  # short-edge length over Bluebeam's curve divisor
        path = calculate_highlight_quad_path(quad)
        expected = [
            (0.0, 0.0),
            (80.0, 0.0),
            (80.0 + c, -c),
            (80.0 + c, 40.0 + c),
            (80.0, 40.0),
            (0.0, 40.0),
            (-c, 40.0 + c),
            (-c, -c),
        ]
        self.assertEqual(len(path), 8)
        for actual, wanted in zip(path, expected, strict=False):
            self.assertAlmostEqual(actual[0], wanted[0], places=9)
            self.assertAlmostEqual(actual[1], wanted[1], places=9)

    def test_quad_path_controls_rotate_with_the_quad(self):
        quad = ((0.0, 0.0), (80.0, 0.0), (0.0, 40.0), (80.0, 40.0))
        rotated = tuple((-y, x) for x, y in quad)  # 90 degrees about the origin
        base = calculate_highlight_quad_path(quad)
        turned = calculate_highlight_quad_path(rotated)
        for actual, original in zip(turned, base, strict=False):
            self.assertAlmostEqual(actual[0], -original[1], places=9)
            self.assertAlmostEqual(actual[1], original[0], places=9)

    def test_quad_path_handles_coincident_corners_without_dividing_by_zero(self):
        quad = ((5.0, 5.0), (5.0, 5.0), (5.0, 45.0), (5.0, 45.0))
        self.assertEqual(
            calculate_highlight_quad_path(quad),
            (
                (5.0, 5.0),
                (5.0, 5.0),
                (5.0, 5.0),
                (5.0, 45.0),
                (5.0, 45.0),
                (5.0, 45.0),
                (5.0, 45.0),
                (5.0, 5.0),
            ),
        )


class DimensionSegmentTests(unittest.TestCase):
    def test_segments_are_the_line_then_a_centred_perpendicular_tick_at_each_end(self):
        self.assertEqual(
            calculate_dimension_segments(0.0, 0.0, 3.0, 4.0, 10.0),
            [
                (0.0, 0.0, 3.0, 4.0),
                (4.0, -3.0, -4.0, 3.0),
                (7.0, 1.0, -1.0, 7.0),
            ],
        )

    def test_tick_length_is_the_full_tick_and_ticks_stay_perpendicular(self):
        for tick_length in (2.0, 7.5, 24.0):
            line, tick1, tick2 = calculate_dimension_segments(
                10.0, -5.0, 10.0, 25.0, tick_length
            )
            self.assertEqual(line, (10.0, -5.0, 10.0, 25.0))
            for tick, anchor in ((tick1, (10.0, -5.0)), (tick2, (10.0, 25.0))):
                self.assertAlmostEqual(
                    math.hypot(tick[2] - tick[0], tick[3] - tick[1]), tick_length
                )
                self.assertAlmostEqual((tick[0] + tick[2]) / 2.0, anchor[0])
                self.assertAlmostEqual((tick[1] + tick[3]) / 2.0, anchor[1])
                self.assertAlmostEqual(tick[1], tick[3])

    def test_reversed_direction_flips_the_tick_orientation(self):
        _line, tick1, _tick2 = calculate_dimension_segments(0.0, 0.0, 10.0, 0.0, 4.0)
        _line, rtick1, _rtick2 = calculate_dimension_segments(10.0, 0.0, 0.0, 0.0, 4.0)
        self.assertEqual(tick1, (0.0, -2.0, 0.0, 2.0))
        self.assertEqual(rtick1, (10.0, 2.0, 10.0, -2.0))

    def test_zero_and_tiny_lengths_have_no_segments(self):
        self.assertEqual(calculate_dimension_segments(3.0, 3.0, 3.0, 3.0, 10.0), [])
        self.assertEqual(calculate_dimension_segments(0.0, 0.0, 1e-10, 0.0, 10.0), [])
        self.assertEqual(
            len(calculate_dimension_segments(0.0, 0.0, 1e-8, 0.0, 10.0)), 3
        )


class TextAngleTests(unittest.TestCase):
    def test_a_label_reads_along_its_line_unless_that_is_upside_down(self):
        for direction, angle in (
            ((1.0, 0.0), 0.0),
            ((-1.0, 0.0), 0.0),
            ((0.0, 1.0), 90.0),
            ((0.0, -1.0), 270.0),
            ((1.0, 1.0), 45.0),
            ((-1.0, -1.0), 45.0),
            ((1.0, -1.0), 315.0),
            ((-1.0, 1.0), 315.0),
            ((1.0, 1000.0), 89.9427),
            ((-1.0, 1000.0), 270.0573),
            ((-1.0, -1000.0), 89.9427),
        ):
            with self.subTest(direction=direction):
                self.assertAlmostEqual(
                    upright_label_angle(*direction) % 360.0, angle, places=4
                )

    def test_a_note_turns_against_the_clock_with_its_page_and_is_never_mirrored(self):
        for page_rotation, flip_x, flip_y, plain, turned in (
            (0, False, False, 0.0, 30.0),
            (90, False, False, 270.0, 300.0),
            (180, False, False, 180.0, 210.0),
            (270, False, False, 90.0, 120.0),
            (0, True, False, 0.0, 330.0),
            (90, True, False, 270.0, 240.0),
            (180, True, False, 180.0, 150.0),
            (270, True, False, 90.0, 60.0),
            (0, False, True, 180.0, 150.0),
            (90, False, True, 90.0, 60.0),
            (0, True, True, 180.0, 210.0),
            (90, True, True, 90.0, 120.0),
        ):
            with self.subTest(rotation=page_rotation, flip_x=flip_x, flip_y=flip_y):
                for angle, expected in ((0.0, plain), (30.0, turned)):
                    self.assertEqual(
                        text_angle_on_page(
                            angle, page_rotation, flip_x=flip_x, flip_y=flip_y
                        ),
                        expected,
                    )


class DimensionGeometryTests(unittest.TestCase):
    def _annotation(self, position, **properties):
        return BidAnnotation(
            uid="d",
            annotation_type="dimension",
            position=position,
            properties=properties,
        )

    def test_too_short_positions_and_transforms_give_no_dimension(self):
        self.assertIsNone(
            calculate_dimension_geometry(
                self._annotation([1, 2, 3]), [1, 2, 3], _identity
            )
        )
        self.assertIsNone(
            calculate_dimension_geometry(
                self._annotation([1, 2, 3, 4]), [1, 2, 3, 4], lambda _values: [1, 2, 3]
            )
        )

    def test_label_measures_the_untransformed_distance_and_endpoints_are_transformed(
        self,
    ):
        annotation = self._annotation([0.0, 0.0, 30.0, 40.0])
        geometry = calculate_dimension_geometry(
            annotation, annotation.position, _scale2
        )
        self.assertEqual(
            (geometry["x1"], geometry["y1"], geometry["x2"], geometry["y2"]),
            (0.0, 0.0, 60.0, 80.0),
        )
        self.assertEqual(geometry["label"], "4' - 2\"")  # 50 inches, not 100

    def test_font_properties_default_and_are_read_from_the_annotation(self):
        annotation = self._annotation([0.0, 0.0, 6.0, 0.0])
        defaults = calculate_dimension_geometry(
            annotation, annotation.position, _identity
        )
        self.assertEqual(
            {key: defaults[key] for key in defaults if key.startswith("font")},
            {
                "font_name": "Arial",
                "font_size": 10,
                "font_bold": False,
                "font_italic": False,
                "font_underline": False,
            },
        )
        styled = self._annotation(
            [0.0, 0.0, 6.0, 0.0],
            FontName="Courier",
            FontSize=14,
            FontBold=True,
            FontItalic=True,
            FontUnderline=True,
        )
        geometry = calculate_dimension_geometry(styled, styled.position, _identity)
        self.assertEqual(
            {key: geometry[key] for key in geometry if key.startswith("font")},
            {
                "font_name": "Courier",
                "font_size": 14,
                "font_bold": True,
                "font_italic": True,
                "font_underline": True,
            },
        )
        self.assertEqual(geometry["label"], '6"')


class AnnotationGeometryTests(unittest.TestCase):
    def _geometry(self, annotation_type, position, transform=_scale2, **kwargs):
        annotation = BidAnnotation(
            uid="g1",
            annotation_type=annotation_type,
            position=position,
            color="#123456",
            width=2.5,
            **kwargs,
        )
        return calculate_annotation_geometry(annotation, transform)

    def test_annotations_without_a_position_have_no_geometry(self):
        self.assertIsNone(self._geometry("rect", []))

    def test_every_geometry_carries_type_style_and_transformed_position(self):
        geometry = self._geometry("rect", [1.0, 2.0, 3.0, 4.0])
        self.assertEqual(geometry["type"], "rect")
        self.assertEqual(geometry["color"], "#123456")
        self.assertEqual(geometry["width"], 2.5)
        self.assertEqual(geometry["transformed_position"], [2.0, 4.0, 6.0, 8.0])

    def test_unrecognised_types_report_only_the_common_fields(self):
        geometry = self._geometry("mystery", [1.0, 2.0, 3.0, 4.0])
        self.assertEqual(
            sorted(geometry), ["color", "transformed_position", "type", "width"]
        )

    def test_polygon_and_cloud_points_are_the_transformed_coordinate_pairs(self):
        for kind in ("polygon", "cloud"):
            geometry = self._geometry(kind, [0.0, 0.0, 10.0, 0.0, 10.0, 5.0, 7.0])
            self.assertEqual(
                geometry["points"], [(0.0, 0.0), (20.0, 0.0), (20.0, 10.0)], kind
            )

    def test_ink_with_an_odd_count_skips_the_leading_angle_value(self):
        transformed = []

        def spy(values):
            transformed.append(list(values))
            return _scale2(values)

        geometry = self._geometry("ink", [99.0, 1.0, 2.0, 3.0, 4.0], spy)
        self.assertEqual(geometry["points"], [(2.0, 4.0), (6.0, 8.0)])
        self.assertIn([1.0, 2.0, 3.0, 4.0], transformed)

    def test_ink_with_an_even_count_uses_every_value(self):
        geometry = self._geometry("ink", [1.0, 2.0, 3.0, 4.0])
        self.assertEqual(geometry["points"], [(2.0, 4.0), (6.0, 8.0)])

    def test_highlight_points_are_the_transformed_coordinates(self):
        geometry = self._geometry(
            "highlight", [0.0, 0.0, 10.0, 0.0, 10.0, 5.0, 0.0, 5.0, 3.0]
        )
        self.assertEqual(
            geometry["highlight"]["points"],
            [(0.0, 0.0), (20.0, 0.0), (20.0, 10.0), (0.0, 10.0)],
        )

    def test_highlight_needs_two_points(self):
        self.assertNotIn("highlight", self._geometry("highlight", [1.0, 2.0, 3.0]))
        geometry = self._geometry("highlight", [1.0, 2.0, 3.0, 4.0])
        self.assertEqual(geometry["highlight"]["points"], [(2.0, 4.0), (6.0, 8.0)])

    def test_unrotated_oval_is_centred_between_its_corners(self):
        oval = self._geometry("oval", [0.0, 0.0, 10.0, 4.0])["oval"]
        self.assertEqual(
            oval, {"cx": 10.0, "cy": 4.0, "w": 20.0, "h": 8.0, "rotation_deg": 0.0}
        )

    def test_rotated_oval_unrotates_its_corners_to_find_width_and_height(self):
        # Stored corners p0=(0,0), p1=(10,4) with a 90 degree rotation. About the
        # centre (5, 2) the unrotated corners are (3, 7) and (7, -3).
        oval = self._geometry("oval", [0.0, 0.0, 10.0, 4.0, math.pi / 2], _identity)[
            "oval"
        ]
        self.assertAlmostEqual(oval["cx"], 5.0)
        self.assertAlmostEqual(oval["cy"], 2.0)
        self.assertAlmostEqual(oval["w"], 4.0)
        self.assertAlmostEqual(oval["h"], 10.0)
        self.assertAlmostEqual(oval["rotation_deg"], 90.0)

    def test_rotation_value_is_not_passed_through_the_transform(self):
        seen = []

        def spy(values):
            seen.append(len(values))
            return _scale2(values)

        self._geometry("oval", [0.0, 0.0, 10.0, 4.0, 0.5], spy)
        self.assertEqual(seen[-1], 4)

    def test_oval_needs_two_points(self):
        geometry = self._geometry("oval", [0.0, 0.0, 10.0])
        self.assertNotIn("oval", geometry)
        self.assertNotIn("bounds", geometry)

    def test_rect_with_two_points_reports_bounds_in_any_corner_order(self):
        geometry = self._geometry("rect", [10.0, 8.0, 2.0, 1.0])
        self.assertEqual(
            geometry["bounds"],
            {"min_x": 4.0, "max_x": 20.0, "min_y": 2.0, "max_y": 16.0},
        )
        self.assertNotIn("shape", geometry)

    def test_rect_with_a_trailing_rotation_and_two_points_still_reports_bounds(self):
        geometry = self._geometry("rect", [1.0, 2.0, 3.0, 4.0, 0.5])
        self.assertEqual(
            geometry["bounds"],
            {"min_x": 2.0, "max_x": 6.0, "min_y": 4.0, "max_y": 8.0},
        )

    def test_rect_with_four_points_reports_corners_and_rotation_in_degrees(self):
        corners = [1.0, 2.0, 5.0, 2.0, 5.0, 4.0, 1.0, 4.0]
        flat = self._geometry("rect", corners)["shape"]
        self.assertEqual(
            flat,
            {
                "corners": [(2.0, 4.0), (10.0, 4.0), (10.0, 8.0), (2.0, 8.0)],
                "rotation": 0.0,
            },
        )
        turned = self._geometry("rect", [*corners, math.pi / 3])["shape"]
        self.assertEqual(turned["corners"], flat["corners"])
        self.assertAlmostEqual(turned["rotation"], 60.0)

    def test_rect_with_three_points_falls_back_to_bounds(self):
        geometry = self._geometry("rect", [1.0, 2.0, 3.0, 4.0, 9.0, 1.0])
        self.assertNotIn("shape", geometry)
        self.assertEqual(
            geometry["bounds"],
            {"min_x": 2.0, "max_x": 18.0, "min_y": 2.0, "max_y": 8.0},
        )

    def test_rect_needs_at_least_two_points(self):
        geometry = self._geometry("rect", [1.0, 2.0, 3.0])
        self.assertNotIn("bounds", geometry)
        self.assertNotIn("shape", geometry)

    def test_line_and_arrow_report_transformed_end_points(self):
        for kind in ("line", "arrow"):
            geometry = self._geometry(kind, [1.0, 2.0, 3.0, 4.0])
            self.assertEqual(
                geometry["line"], {"x1": 2.0, "y1": 4.0, "x2": 6.0, "y2": 8.0}, kind
            )
            self.assertNotIn("line", self._geometry(kind, [1.0, 2.0, 3.0]), kind)

    def test_dimension_geometry_is_embedded_only_when_valid(self):
        geometry = self._geometry("dimension", [0.0, 0.0, 6.0, 0.0])
        self.assertEqual(geometry["dimension"]["x2"], 12.0)
        self.assertEqual(geometry["dimension"]["label"], '6"')
        self.assertNotIn("dimension", self._geometry("dimension", [0.0, 0.0, 6.0]))

    def test_text_geometry_keeps_the_stored_box_and_text_properties(self):
        text = self._geometry(
            "text",
            [60.0, 80.0, 40.0, 20.0, math.pi / 2],
            properties={
                "Text": "Hello",
                "FontName": "Courier",
                "FontSize": 9,
                "FontBold": True,
                "FontItalic": True,
                "FontUnderline": True,
                "TextAlign": 2,
            },
        )["text"]
        self.assertEqual(text["content"], "Hello")
        self.assertEqual(
            (text["center_x"], text["center_y"], text["box_width"], text["box_height"]),
            (60.0, 80.0, 40.0, 20.0),
        )
        self.assertAlmostEqual(text["rotation"], 90.0)
        self.assertEqual(
            (
                text["font_name"],
                text["font_size"],
                text["font_bold"],
                text["font_italic"],
                text["font_underline"],
                text["text_align"],
            ),
            ("Courier", 9, True, True, True, 2),
        )

    def test_text_geometry_defaults_and_requires_a_box(self):
        text = self._geometry("text", [1.0, 2.0, 3.0, 4.0])["text"]
        self.assertEqual(
            text,
            {
                "content": "",
                "center_x": 1.0,
                "center_y": 2.0,
                "box_width": 3.0,
                "box_height": 4.0,
                "rotation": 0,
                "font_name": "Arial",
                "font_size": 12,
                "font_bold": False,
                "font_italic": False,
                "font_underline": False,
                "text_align": 0,
            },
        )
        self.assertNotIn("text", self._geometry("text", [1.0, 2.0, 3.0]))

    def test_named_view_geometry_is_the_bounding_box_of_its_four_corners(self):
        position = [10.0, 5.0, 30.0, 5.0, 30.0, 25.0, 10.0, 25.0]
        view = self._geometry("namedview", position, properties={"Text": "Roof"})[
            "namedview"
        ]
        self.assertEqual(
            view,
            {
                "content": "Roof",
                "min_x": 20.0,
                "min_y": 10.0,
                "max_x": 60.0,
                "max_y": 50.0,
                "width": 40.0,
                "height": 40.0,
            },
        )
        self.assertNotIn("namedview", self._geometry("namedview", position[:6]))
        self.assertEqual(
            self._geometry("namedview", position, _identity)["namedview"]["content"],
            "",
        )

    def test_hotlink_geometry_uses_the_transformed_centre_and_the_annotation_ids(self):
        annotation = BidAnnotation(
            uid="hl1",
            annotation_type="hotlink",
            page_uid="page-7",
            position=[3.0, 4.0],
            color="#abcdef",
            width=3.0,
            properties={"BidPageViewUID": "view-9"},
        )
        geometry = calculate_annotation_geometry(annotation, _scale2)
        self.assertEqual(
            geometry["hotlink"],
            {
                "uid": "hl1",
                "bid_page_uid": "page-7",
                "center_x": 6.0,
                "center_y": 8.0,
                "target_view_uid": "view-9",
                "color": "#abcdef",
                "width": 3.0,
            },
        )

    def test_hotlink_needs_a_point(self):
        annotation = BidAnnotation(uid="hl2", annotation_type="hotlink", position=[3.0])
        self.assertNotIn("hotlink", calculate_annotation_geometry(annotation, _scale2))


class CloudPathGeometryTests(unittest.TestCase):
    SQUARE_400: ClassVar[list] = [
        (0.0, 0.0),
        (400.0, 0.0),
        (400.0, 400.0),
        (0.0, 400.0),
    ]

    def test_each_scallop_is_two_quarter_arcs_that_bulge_outward_by_the_radius(self):
        # side 400 -> radius 12.5, 40 scallops of chord 40: half circles of radius 20
        # whose apex sits 20 outside the edge (they start and end on the outline).
        segments = create_cloud_path_points(self.SQUARE_400)
        self.assertEqual(len(segments), 80)
        for index, segment in enumerate(segments):
            end = segment[3]
            if index % 2 == 0:
                self.assertAlmostEqual(_outside_distance(end, 400.0), 20.0, places=6)
            else:
                self.assertAlmostEqual(_outside_distance(end, 400.0), 0.0, places=6)
                self.assertAlmostEqual(
                    _perimeter_position(end, 400.0),
                    (40.0 * (index // 2 + 1)) % 1600.0,
                    places=6,
                )
        self.assertEqual(segments[0][0], (0.0, 0.0))

    def test_scallop_orientation_does_not_depend_on_vertex_winding(self):
        for polygon in (self.SQUARE_400, self.SQUARE_400[::-1]):
            segments = create_cloud_path_points(polygon)
            self.assertEqual(len(segments), 80)
            for segment in segments[0::2]:
                self.assertAlmostEqual(
                    _outside_distance(segment[3], 400.0), 20.0, places=6
                )

    def test_intensity_scales_the_scallop_size_through_the_clamped_radius(self):
        square = [(0.0, 0.0), (30.0, 0.0), (30.0, 30.0), (0.0, 30.0)]
        # intensity 2 -> radius 5 -> step 16.25 -> 8 scallops of 2 curves each;
        # intensity 1 -> legacy radius clamped to 15 -> 3.75 -> step 12.19 -> 10.
        self.assertEqual(len(create_cloud_path_points(square)), 16)
        self.assertEqual(len(create_cloud_path_points(square, 2.0)), 16)
        self.assertEqual(len(create_cloud_path_points(square, 1.0)), 20)

    def test_a_small_shape_gets_six_minor_scallops_bulging_away_from_its_centre(self):
        square = [(0.0, 0.0), (4.0, 0.0), (4.0, 4.0), (0.0, 4.0)]
        radius = 3.75
        for polygon in (square, square[::-1]):
            segments = create_cloud_path_points(polygon)
            self.assertEqual(len(segments), 6)
            self.assertEqual(segments[0][0], polygon[0])
            for segment in segments:
                self.assertLess(_distance_to_polygon(segment[3], polygon), 1e-9)
            self.assertAlmostEqual(segments[-1][3][0], polygon[0][0], places=9)
            self.assertAlmostEqual(segments[-1][3][1], polygon[0][1], places=9)
            for index, segment in enumerate(segments):
                start = segments[index - 1][3] if index else segment[0]
                end = segment[3]
                chord = math.hypot(end[0] - start[0], end[1] - start[1])
                mid = ((start[0] + end[0]) / 2.0, (start[1] + end[1]) / 2.0)
                apex = _bezier_midpoint(start, segment[1], segment[2], end)
                sagitta = radius - math.sqrt(radius * radius - (chord / 2.0) ** 2)
                self.assertAlmostEqual(
                    math.hypot(apex[0] - mid[0], apex[1] - mid[1]), sagitta, places=3
                )
                outward = (mid[0] - 2.0, mid[1] - 2.0)
                self.assertGreater(
                    (apex[0] - mid[0]) * outward[0] + (apex[1] - mid[1]) * outward[1],
                    0.0,
                )

    def test_each_curve_leaves_and_arrives_along_its_own_control_points(self):
        # On the large square the 40 unit chords are longer than the 12.5 radius
        # allows, so the arcs are half circles of radius 20 in two quarter turns. On
        # the small one the chords fit the 3.75 radius and give one shallow arc each.
        small = [(0.0, 0.0), (4.0, 0.0), (4.0, 4.0), (0.0, 4.0)]
        for polygon, radius in ((self.SQUARE_400, 20.0), (small, 3.75)):
            segments = create_cloud_path_points(polygon)
            start = polygon[0]
            for index, (_start, cp1, cp2, end) in enumerate(segments):
                with self.subTest(radius=radius, index=index):
                    sweep = 2.0 * math.asin(math.dist(start, end) / (2.0 * radius))
                    handle = 4.0 / 3.0 * math.tan(sweep / 4.0) * radius
                    self.assertAlmostEqual(math.dist(start, cp1), handle, places=6)
                    self.assertAlmostEqual(math.dist(cp2, end), handle, places=6)
                start = end

    def test_scallops_of_an_uneven_outline_add_area_in_either_winding(self):
        ring = [(730.0, 278.0), (707.0, 222.0), (885.0, 152.0)]
        for polygon in (ring, ring[::-1]):
            with self.subTest(first=polygon[0]):
                ends = [segment[3] for segment in create_cloud_path_points(polygon)]
                self.assertGreater(_enclosed_area(ends), _enclosed_area(ring))

    def test_unequal_edges_use_the_average_edge_length_for_the_radius(self):
        triangle = [(0.0, 0.0), (60.0, 0.0), (0.0, 30.0)]
        perimeter = 60.0 + 30.0 + math.hypot(60.0, 30.0)
        radius = calculate_cloud_scallop_radius(perimeter / 3.0, 2.0)
        expected_samples = math.ceil(perimeter / (3.25 * radius))
        segments = create_cloud_path_points(triangle)
        # Every scallop ends on the outline; apexes are off it.
        on_outline = [
            segment
            for segment in segments
            if _distance_to_polygon(segment[3], triangle) < _OUTLINE_EPSILON
        ]
        self.assertEqual(expected_samples, 6)
        self.assertEqual(len(on_outline), expected_samples)
        self.assertEqual(len(segments), 12)

    def test_degenerate_inputs_give_no_cloud(self):
        self.assertEqual(create_cloud_path_points([]), [])
        self.assertEqual(create_cloud_path_points([(1.0, 1.0)]), [])
        self.assertEqual(create_cloud_path_points([(1.0, 1.0), (1.0, 1.0)]), [])

    def test_a_two_point_cloud_wraps_a_scalloped_loop_around_the_segment(self):
        segments = create_cloud_path_points([(0.0, 0.0), (10.0, 0.0)])
        self.assertEqual(len(segments), 6)
        ys = [segment[1][1] for segment in segments]
        self.assertTrue(all(y < 0.0 for y in ys[:3]))
        self.assertTrue(all(y > 0.0 for y in ys[3:]))


class ArcBezierTests(unittest.TestCase):
    def test_a_quarter_arc_is_one_curve_with_the_standard_circle_constant(self):
        ((cp1, cp2, end),) = _arc_to_bezier((0.0, 0.0), 10.0, 0.0, math.pi / 2)
        self.assertAlmostEqual(cp1[0], 10.0)
        self.assertAlmostEqual(cp1[1], 5.522847498, places=8)
        self.assertAlmostEqual(cp2[0], 5.522847498, places=8)
        self.assertAlmostEqual(cp2[1], 10.0)
        self.assertAlmostEqual(end[0], 0.0)
        self.assertAlmostEqual(end[1], 10.0)

    def test_arcs_split_into_quarter_turns_and_end_where_asked(self):
        for span, count in ((math.pi, 2), (3 * math.pi / 2, 3), (2 * math.pi, 4)):
            segments = _arc_to_bezier((3.0, -2.0), 5.0, 0.3, 0.3 + span)
            self.assertEqual(len(segments), count)
            self.assertAlmostEqual(segments[-1][2][0], 3.0 + 5.0 * math.cos(0.3 + span))
            self.assertAlmostEqual(
                segments[-1][2][1], -2.0 + 5.0 * math.sin(0.3 + span)
            )

    def test_every_curve_follows_the_circle_for_any_sweep(self):
        # A cubic with 4/3*tan(phi/4) handles stays within ~3e-4 of the radius at
        # its midpoint for sweeps up to 90 degrees.
        center = (1.0, 2.0)
        radius = 8.0
        for span in (0.2, 0.7, 1.2, math.pi / 2, 2.0, 3.0):
            start_angle = 0.4
            previous = (
                center[0] + radius * math.cos(start_angle),
                center[1] + radius * math.sin(start_angle),
            )
            for cp1, cp2, end in _arc_to_bezier(
                center, radius, start_angle, start_angle + span
            ):
                mid = _bezier_midpoint(previous, cp1, cp2, end)
                self.assertAlmostEqual(
                    math.hypot(mid[0] - center[0], mid[1] - center[1]),
                    radius,
                    delta=radius * 5e-4,
                    msg=f"span {span}",
                )
                self.assertAlmostEqual(
                    math.hypot(end[0] - center[0], end[1] - center[1]), radius
                )
                self.assertAlmostEqual(
                    math.hypot(cp1[0] - previous[0], cp1[1] - previous[1]),
                    math.hypot(cp2[0] - end[0], cp2[1] - end[1]),
                )
                previous = end

    def test_handle_length_follows_four_thirds_tan_quarter_sweep(self):
        radius = 6.0
        for sweep in (0.5, 1.0):
            ((cp1, _cp2, _end),) = _arc_to_bezier((0.0, 0.0), radius, 0.0, sweep)
            handle = math.hypot(cp1[0] - radius, cp1[1])
            self.assertAlmostEqual(
                handle, 4.0 / 3.0 * math.tan(sweep / 4.0) * radius, places=6
            )

    def test_an_end_angle_before_the_start_wraps_forward(self):
        segments = _arc_to_bezier((0.0, 0.0), 10.0, 3 * math.pi / 2, 0.0)
        self.assertEqual(len(segments), 1)
        self.assertAlmostEqual(segments[0][2][0], 10.0)
        self.assertAlmostEqual(segments[0][2][1], 0.0)
        self.assertAlmostEqual(segments[0][0][0], 5.522847498, places=8)
        self.assertAlmostEqual(segments[0][0][1], -10.0)

    def test_a_zero_sweep_is_one_degenerate_curve_at_the_start_point(self):
        ((cp1, cp2, end),) = _arc_to_bezier((0.0, 0.0), 4.0, 1.0, 1.0)
        for point in (cp1, cp2, end):
            self.assertAlmostEqual(point[0], 4.0 * math.cos(1.0))
            self.assertAlmostEqual(point[1], 4.0 * math.sin(1.0))


class CloudHelperTests(unittest.TestCase):
    def test_normalize_returns_a_unit_vector_or_zero(self):
        self.assertEqual(_normalize(3.0, 4.0), (0.6, 0.8))
        self.assertEqual(_normalize(0.0, -2.0), (0.0, -1.0))
        self.assertEqual(_normalize(0.0, 0.0), (0.0, 0.0))

    def test_midpoint_and_length(self):
        self.assertEqual(_midpoint((0.0, 2.0), (4.0, -6.0)), (2.0, -2.0))
        self.assertEqual(_length((1.0, 1.0), (4.0, 5.0)), 5.0)

    def test_ensure_clockwise_reverses_only_negative_area_rings(self):
        ring = [(0.0, 0.0), (4.0, 0.0), (4.0, 4.0), (0.0, 4.0)]
        self.assertEqual(_ensure_clockwise(ring), ring)
        self.assertEqual(_ensure_clockwise(ring[::-1]), ring)
        short = [(0.0, 0.0), (1.0, 1.0)]
        self.assertIs(_ensure_clockwise(short), short)
        degenerate = [(0.0, 0.0), (1.0, 1.0), (2.0, 2.0)]
        self.assertEqual(_ensure_clockwise(degenerate), degenerate)

    def test_perimeter_edges_close_the_ring_and_skip_zero_length_edges(self):
        ring = [(0.0, 0.0), (3.0, 0.0), (3.0, 4.0)]
        self.assertEqual(
            _polygon_perimeter_edges(ring),
            [
                ((0.0, 0.0), (3.0, 0.0), 3.0),
                ((3.0, 0.0), (3.0, 4.0), 4.0),
                ((3.0, 4.0), (0.0, 0.0), 5.0),
            ],
        )
        repeated = [(0.0, 0.0), (0.0, 0.0), (3.0, 0.0), (3.0, 0.0)]
        self.assertEqual(
            [edge[2] for edge in _polygon_perimeter_edges(repeated)], [3.0, 3.0]
        )
        self.assertEqual(_polygon_perimeter_edges([(1.0, 1.0)]), [])
        self.assertEqual(_polygon_perimeter_edges([(1.0, 1.0), (1.0, 1.0)]), [])

    def test_perimeter_samples_are_evenly_spaced_from_the_first_vertex(self):
        ring = [(0.0, 0.0), (4.0, 0.0), (4.0, 4.0), (0.0, 4.0)]
        samples = _sample_along_perimeter(ring, 8)
        self.assertEqual(len(samples), 8)
        expected = [(0, 0), (2, 0), (4, 0), (4, 2), (4, 4), (2, 4), (0, 4), (0, 2)]
        for actual, wanted in zip(samples, expected, strict=False):
            self.assertAlmostEqual(actual[0], wanted[0])
            self.assertAlmostEqual(actual[1], wanted[1])
        self.assertEqual(_sample_along_perimeter([(1.0, 1.0)], 5), [])

    def test_arc_centres_sit_on_the_inner_normal_of_each_chord(self):
        samples = [(0.0, 0.0), (6.0, 0.0), (6.0, 6.0), (0.0, 6.0)]
        # chord half-length 3, radius 5 -> centre 4 units off the chord.
        centers = _compute_centers_from_samples(samples, 5.0, invert=False)
        # Entry i+1 holds the centre of chord i -> i+1.
        self.assertEqual(centers[1], (3.0, 4.0))
        self.assertEqual(centers[2], (2.0, 3.0))
        self.assertEqual(centers[3], (3.0, 2.0))
        self.assertEqual(centers[0], (4.0, 3.0))
        inverted = _compute_centers_from_samples(samples, 5.0, invert=True)
        self.assertEqual(inverted[1], (3.0, -4.0))
        self.assertEqual(inverted[2], (10.0, 3.0))
        # A chord longer than the diameter puts the centre on the chord itself.
        flat = _compute_centers_from_samples([(0.0, 0.0), (20.0, 0.0)], 5.0, False)
        self.assertEqual(flat[1], (10.0, 0.0))


def _rotate(point, degrees, origin=(0.0, 0.0)):
    cos_a, sin_a = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    dx, dy = point[0] - origin[0], point[1] - origin[1]
    return (origin[0] + dx * cos_a - dy * sin_a, origin[1] + dx * sin_a + dy * cos_a)


def _assert_points_close(testcase, actual, expected, places=9):
    testcase.assertEqual(len(actual), len(expected))
    for got, wanted in zip(actual, expected, strict=False):
        testcase.assertAlmostEqual(got[0], wanted[0], places=places)
        testcase.assertAlmostEqual(got[1], wanted[1], places=places)


class HighlightQuadOffCentreTests(unittest.TestCase):
    def test_a_square_keeps_the_top_left_first_order(self):
        self.assertEqual(
            canonical_highlight_quads([(0, 0), (40, 0), (40, 40), (0, 40)]),
            [((0, 0), (40, 0), (0, 40), (40, 40))],
        )
        self.assertEqual(
            canonical_highlight_quads([(0, 40), (40, 40), (40, 0), (0, 0)]),
            [((0, 0), (40, 0), (0, 40), (40, 40))],
        )

    def test_a_rectangle_far_from_the_origin_is_ordered_by_its_own_centre(self):
        self.assertEqual(
            canonical_highlight_quads([(100, 10), (180, 10), (180, 50), (100, 50)]),
            [((100, 10), (180, 10), (100, 50), (180, 50))],
        )
        self.assertEqual(
            canonical_highlight_quads([(10, 100), (50, 100), (50, 180), (10, 180)]),
            [((50, 100), (50, 180), (10, 100), (10, 180))],
        )

    def test_the_longer_pair_of_edges_decides_even_by_a_hair(self):
        self.assertEqual(
            canonical_highlight_quads([(100, 10), (141, 10), (141, 50), (100, 50)]),
            [((100, 10), (141, 10), (100, 50), (141, 50))],
        )
        self.assertEqual(
            canonical_highlight_quads([(100, 10), (140, 10), (140, 51), (100, 51)]),
            [((140, 10), (140, 51), (100, 10), (100, 51))],
        )

    def test_a_rotated_quad_is_ordered_along_its_long_axis(self):
        wide = [_rotate(p, 30.0) for p in [(0, 0), (100, 0), (100, 20), (0, 20)]]
        wide = [(200.0 + x, 300.0 + y) for x, y in wide]
        corners = [wide[0], wide[3], wide[2], wide[1]]
        for ring in (wide, corners, wide[2:] + wide[:2]):
            (quad,) = canonical_highlight_quads(ring)
            _assert_points_close(self, quad, (wide[0], wide[1], wide[3], wide[2]))
        tall = [_rotate(p, 30.0) for p in [(0, 0), (20, 0), (20, 100), (0, 100)]]
        tall = [(200.0 + x, 300.0 + y) for x, y in tall]
        for ring in (tall, tall[::-1]):
            (quad,) = canonical_highlight_quads(ring)
            _assert_points_close(self, quad, (tall[1], tall[2], tall[0], tall[3]))

    def test_a_rotated_quad_far_along_x_is_ordered_by_its_own_centre(self):
        ring = [(2000, 100), (2060, 180), (2020, 210), (1960, 130)]
        expected = [((2000, 100), (2060, 180), (1960, 130), (2020, 210))]
        for corners in (ring, ring[::-1], ring[2:] + ring[:2]):
            with self.subTest(first=corners[0]):
                self.assertEqual(canonical_highlight_quads(corners), expected)

    def test_skewed_quads_pair_the_edges_that_are_longer_by_a_few_percent(self):
        # |(58, 22)| = 62.03 against |(48, 37)| = 60.6: the (58, 22) edges win.
        self.assertEqual(
            canonical_highlight_quads([(58, 35), (116, 57), (68, 20), (10, -2)]),
            [((10, -2), (68, 20), (58, 35), (116, 57))],
        )
        # |(57, 58)| = 81.3 against |(57, -23)| = 61.5.
        self.assertEqual(
            canonical_highlight_quads([(57, 20), (0, -38), (-57, -15), (0, 43)]),
            [((0, -38), (57, 20), (-57, -15), (0, 43))],
        )
        # |(-37, 52)| = 63.82 against |(48, 42)| = 63.78: a near tie still has a winner.
        self.assertEqual(
            canonical_highlight_quads([(8, 36), (56, 78), (93, 26), (45, -16)]),
            [((93, 26), (56, 78), (45, -16), (8, 36))],
        )

    def test_trapezoids_start_along_their_longer_edges(self):
        self.assertEqual(
            canonical_highlight_quads([(0, 0), (100, 0), (80, 30), (20, 30)]),
            [((0, 0), (100, 0), (20, 30), (80, 30))],
        )
        self.assertEqual(
            canonical_highlight_quads([(0, 0), (30, 0), (30, 100), (0, 70)]),
            [((30, 0), (30, 100), (0, 0), (0, 70))],
        )

    def test_quad_path_moves_with_the_quad(self):
        quad = ((0.0, 0.0), (80.0, 0.0), (0.0, 40.0), (80.0, 40.0))
        base = calculate_highlight_quad_path(quad)
        moved = calculate_highlight_quad_path(
            tuple((x + 37.0, y - 11.0) for x, y in quad)
        )
        _assert_points_close(self, moved, [(x + 37.0, y - 11.0) for x, y in base])
        c = 40.0 / 4.2426
        self.assertAlmostEqual(moved[2][0], 117.0 + c)
        self.assertAlmostEqual(moved[2][1], -11.0 - c)

    def test_quad_path_controls_follow_an_arbitrary_rotation(self):
        quad = ((10.0, 20.0), (90.0, 20.0), (10.0, 60.0), (90.0, 60.0))
        base = calculate_highlight_quad_path(quad)
        origin = (10.0, 20.0)
        for degrees in (30.0, 135.0, -70.0):
            turned = calculate_highlight_quad_path(
                tuple(_rotate(p, degrees, origin) for p in quad)
            )
            _assert_points_close(
                self, turned, [_rotate(p, degrees, origin) for p in base], places=7
            )

    def test_quad_path_curve_depth_is_the_left_edge_over_the_divisor(self):
        quad = ((0.0, 0.0), (100.0, 0.0), (30.0, 40.0), (130.0, 40.0))
        path = calculate_highlight_quad_path(quad)
        c = math.hypot(30.0, 40.0) / 4.2426
        self.assertAlmostEqual(
            math.hypot(path[2][0] - quad[1][0], path[2][1] - quad[1][1]),
            c * math.sqrt(2.0),
            places=9,
        )
        self.assertAlmostEqual(
            math.hypot(path[3][0] - quad[3][0], path[3][1] - quad[3][1]),
            c * math.sqrt(2.0),
            places=9,
        )


class DimensionOffOriginTests(unittest.TestCase):
    def test_a_length_of_exactly_the_tolerance_has_no_segments(self):
        self.assertEqual(calculate_dimension_segments(0.0, 0.0, 1e-9, 0.0, 10.0), [])
        self.assertEqual(
            len(calculate_dimension_segments(0.0, 0.0, 2e-9, 0.0, 10.0)), 3
        )

    def test_the_label_measures_the_span_between_the_end_points_not_their_sum(self):
        annotation = BidAnnotation(
            uid="d", annotation_type="dimension", position=[100.0, 200.0, 130.0, 240.0]
        )
        geometry = calculate_dimension_geometry(
            annotation, annotation.position, _identity
        )
        self.assertEqual(geometry["label"], "4' - 2\"")
        self.assertEqual(
            (geometry["x1"], geometry["y1"], geometry["x2"], geometry["y2"]),
            (100.0, 200.0, 130.0, 240.0),
        )
        annotation = BidAnnotation(
            uid="d", annotation_type="dimension", position=[130.0, 240.0, 100.0, 200.0]
        )
        reverse = calculate_dimension_geometry(
            annotation, annotation.position, _identity
        )
        self.assertEqual(reverse["label"], "4' - 2\"")
        self.assertEqual((reverse["x1"], reverse["y1"]), (130.0, 240.0))

    def test_a_span_that_rounds_to_nothing_has_an_empty_label(self):
        self.assertEqual(format_dimension_distance(0.05), "")
        self.assertEqual(format_dimension_distance(0.07), '1/8"')
        self.assertEqual(format_dimension_distance(11.99), "1' - 0\"")
        self.assertEqual(format_dimension_distance(24.5), "2' - 0 1/2\"")


class AnnotationGeometryExtrasTests(unittest.TestCase):
    def _geometry(self, annotation_type, position, transform=_identity, **kwargs):
        annotation = BidAnnotation(
            uid="g1", annotation_type=annotation_type, position=position, **kwargs
        )
        return calculate_annotation_geometry(annotation, transform)

    def test_polygon_and_cloud_keep_every_pair_of_an_even_coordinate_list(self):
        for kind in ("polygon", "cloud"):
            geometry = self._geometry(kind, [0.0, 0.0, 10.0, 0.0, 10.0, 5.0])
            self.assertEqual(
                geometry["points"], [(0.0, 0.0), (10.0, 0.0), (10.0, 5.0)], kind
            )
            self.assertEqual(
                self._geometry(kind, [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0])[
                    "points"
                ],
                [(1.0, 2.0), (3.0, 4.0), (5.0, 6.0), (7.0, 8.0)],
            )

    def test_oval_centre_is_the_midpoint_of_its_corners(self):
        oval = self._geometry("oval", [100.0, 30.0, 140.0, 90.0])["oval"]
        self.assertEqual(
            oval, {"cx": 120.0, "cy": 60.0, "w": 40.0, "h": 60.0, "rotation_deg": 0.0}
        )

    def test_a_rotated_oval_recovers_its_size_and_centre_at_any_angle(self):
        for degrees in (30.0, 45.0, 120.0, -60.0):
            with self.subTest(degrees=degrees):
                centre = (200.0, 150.0)
                half_w, half_h = 60.0, 20.0
                p0 = _rotate((centre[0] - half_w, centre[1] - half_h), degrees, centre)
                p1 = _rotate((centre[0] + half_w, centre[1] + half_h), degrees, centre)
                oval = self._geometry(
                    "oval", [p0[0], p0[1], p1[0], p1[1], math.radians(degrees)]
                )["oval"]
                self.assertAlmostEqual(oval["cx"], 200.0)
                self.assertAlmostEqual(oval["cy"], 150.0)
                self.assertAlmostEqual(oval["w"], 120.0)
                self.assertAlmostEqual(oval["h"], 40.0)
                self.assertAlmostEqual(oval["rotation_deg"], degrees)

    def test_an_oval_with_extra_points_still_uses_the_first_two(self):
        oval = self._geometry("oval", [0.0, 0.0, 10.0, 4.0, 500.0, 900.0])["oval"]
        self.assertEqual(
            oval, {"cx": 5.0, "cy": 2.0, "w": 10.0, "h": 4.0, "rotation_deg": 0.0}
        )

    def test_a_rect_with_more_than_four_points_keeps_only_the_first_four_corners(self):
        shape = self._geometry(
            "rect", [1.0, 2.0, 5.0, 2.0, 5.0, 4.0, 1.0, 4.0, 99.0, 98.0]
        )["shape"]
        self.assertEqual(
            shape["corners"], [(1.0, 2.0), (5.0, 2.0), (5.0, 4.0), (1.0, 4.0)]
        )
        self.assertEqual(shape["rotation"], 0.0)

    def test_named_view_bounds_of_a_tilted_view_cover_every_corner(self):
        position = [20.0, 5.0, 60.0, 15.0, 50.0, 55.0, 10.0, 45.0]
        view = self._geometry("namedview", position, properties={"Text": "Tilt"})[
            "namedview"
        ]
        self.assertEqual(
            view,
            {
                "content": "Tilt",
                "min_x": 10.0,
                "min_y": 5.0,
                "max_x": 60.0,
                "max_y": 55.0,
                "width": 50.0,
                "height": 50.0,
            },
        )

    def test_named_view_bounds_ignore_the_rotation_stored_after_the_corners(self):
        position = named_view_position_from_bounds(10.0, 5.0, 30.0, 25.0)
        self.assertEqual(len(position), 9)
        view = self._geometry("namedview", position)["namedview"]
        self.assertEqual(
            (view["min_x"], view["min_y"], view["max_x"], view["max_y"]),
            (10.0, 5.0, 30.0, 25.0),
        )
        self.assertEqual((view["width"], view["height"]), (20.0, 20.0))

    def test_each_font_property_sets_only_its_own_flag(self):
        flags = {
            "FontBold": "font_bold",
            "FontItalic": "font_italic",
            "FontUnderline": "font_underline",
        }
        for kind in ("text", "dimension"):
            for name, flag in flags.items():
                with self.subTest(kind=kind, name=name):
                    entry = self._geometry(
                        kind, [0.0, 0.0, 6.0, 8.0], properties={name: True}
                    )[kind]
                    self.assertEqual(
                        {key: entry[key] for key in flags.values()},
                        {key: key == flag for key in flags.values()},
                    )


class RingHelperExtrasTests(unittest.TestCase):
    def test_ensure_clockwise_orients_lopsided_rings_by_signed_area(self):
        triangle = [(0.0, 0.0), (60.0, 0.0), (0.0, 30.0)]
        self.assertEqual(_ensure_clockwise(triangle), triangle)
        self.assertEqual(_ensure_clockwise(triangle[::-1]), triangle)
        wide_l = [
            (0.0, 0.0),
            (90.0, 0.0),
            (90.0, 10.0),
            (10.0, 10.0),
            (10.0, 50.0),
            (0.0, 50.0),
        ]
        self.assertEqual(_ensure_clockwise(wide_l), wide_l)
        self.assertEqual(_ensure_clockwise(wide_l[::-1]), wide_l)
        offset = [(100.0, 200.0), (160.0, 200.0), (100.0, 230.0)]
        self.assertEqual(_ensure_clockwise(offset), offset)
        self.assertEqual(_ensure_clockwise(offset[::-1]), offset)

    def test_two_points_make_an_out_and_back_pair_of_edges(self):
        self.assertEqual(
            _polygon_perimeter_edges([(0.0, 0.0), (10.0, 0.0)]),
            [((0.0, 0.0), (10.0, 0.0), 10.0), ((10.0, 0.0), (0.0, 0.0), 10.0)],
        )

    def test_an_edge_of_exactly_the_tolerance_is_not_an_edge(self):
        ring = [(0.0, 0.0), (1e-9, 0.0), (3.0, 0.0), (3.0, 4.0)]
        self.assertEqual(
            [round(edge[2], 6) for edge in _polygon_perimeter_edges(ring)],
            [3.0, 4.0, 5.0],
        )


class CloudClosingTests(unittest.TestCase):
    SQUARE: ClassVar[list] = [
        (100.0, 200.0),
        (500.0, 200.0),
        (500.0, 600.0),
        (100.0, 600.0),
    ]

    def test_an_open_or_closed_ring_away_from_the_origin_gives_the_same_cloud(self):
        open_ring = create_cloud_path_points(self.SQUARE)
        closed = create_cloud_path_points([*self.SQUARE, self.SQUARE[0]])
        self.assertEqual(len(open_ring), 80)
        self.assertEqual(open_ring, closed)
        self.assertEqual(open_ring[0][0], (100.0, 200.0))

    def test_a_ring_whose_last_point_shares_only_one_coordinate_is_still_closed(self):
        for last in ((100.0, 600.0), (500.0, 200.0)):
            ring = [(100.0, 200.0), (500.0, 200.0), (500.0, 600.0), last]
            closed = create_cloud_path_points(ring)
            self.assertEqual(closed[0][0], (100.0, 200.0))
            self.assertGreater(len(closed), 6)

    def test_a_last_point_within_the_tolerance_of_the_first_counts_as_closed(self):
        square = [(0.0, 0.0), (400.0, 0.0), (400.0, 400.0), (0.0, 400.0)]
        near_closed = create_cloud_path_points([*square, (1e-07, 0.0)])
        self.assertEqual(len(near_closed), 80)
        self.assertEqual(near_closed[0][0], (0.0, 0.0))

    def test_a_counter_clockwise_open_ring_still_starts_on_its_first_vertex(self):
        rings = (
            [(100.0, 600.0), (500.0, 600.0), (500.0, 200.0), (100.0, 200.0)],
            [(100.0, 200.0), (100.0, 600.0), (500.0, 600.0), (500.0, 200.0)],
            [(300.0, 500.0), (100.0, 400.0), (300.0, 100.0), (500.0, 400.0)],
            # last point level with the first one and above the second one
            [(100.0, 200.0), (500.0, 400.0), (300.0, 500.0), (500.0, 200.0)],
        )
        for ring in rings:
            with self.subTest(first=ring[0]):
                segments = create_cloud_path_points(ring)
                self.assertEqual(segments[0][0], ring[0])

    def test_the_closing_tolerance_is_one_millionth_in_each_axis(self):
        # A last point 1e-6 from the first one (not more) already closes the ring,
        # so a counter-clockwise ring is reversed starting from that last point.
        ring_x = [(0.0, 200.0), (0.0, 600.0), (400.0, 600.0), (400.0, 200.0)]
        near = create_cloud_path_points([*ring_x, (1e-06, 200.0)])
        self.assertEqual(near[0][0], (1e-6, 200.0))
        far = create_cloud_path_points([*ring_x, (2e-06, 200.0)])
        self.assertEqual(far[0][0], (0.0, 200.0))
        ring_y = [(200.0, 0.0), (600.0, 0.0), (600.0, 400.0), (200.0, 400.0)]
        ccw_y = [ring_y[0], ring_y[3], ring_y[2], ring_y[1]]
        near_y = create_cloud_path_points([*ccw_y, (200.0, 1e-06)])
        self.assertEqual(near_y[0][0], (200.0, 1e-6))
        far_y = create_cloud_path_points([*ccw_y, (200.0, 2e-06)])
        self.assertEqual(far_y[0][0], (200.0, 0.0))


class ArcBezierSixtyDegreeTests(unittest.TestCase):
    def test_sixty_degree_pieces_use_the_tangent_handle_not_the_quarter_circle_one(
        self,
    ):
        # A 60 degree piece needs handles of 4/3 * tan(15 degrees) * r = 0.357 r, well
        # short of the 0.552 r of a quarter turn.
        for sweep, count in ((math.pi / 3.0, 1), (2.0 * math.pi / 3.0, 2)):
            with self.subTest(sweep=sweep):
                segments = _arc_to_bezier((0.0, 0.0), 10.0, 0.0, sweep)
                self.assertEqual(len(segments), count)
                start = (10.0, 0.0)
                for cp1, cp2, end in segments:
                    self.assertAlmostEqual(
                        math.hypot(cp1[0] - start[0], cp1[1] - start[1]),
                        4.0 / 3.0 * math.tan(math.pi / 12.0) * 10.0,
                        places=6,
                    )
                    self.assertAlmostEqual(
                        math.hypot(cp2[0] - end[0], cp2[1] - end[1]),
                        4.0 / 3.0 * math.tan(math.pi / 12.0) * 10.0,
                        places=6,
                    )
                    start = end


_GEOMETRY_BRANCH_CASES = {
    "cloud": ("cloud", [0, 0, 10, 0, 10, 10], {}, ["points"], [6]),
    "polygon odd": ("polygon", [0, 0, 10, 0, 10], {}, ["points"], [5]),
    "ink odd": ("ink", [7, 0, 0, 10, 0, 10, 10], {}, ["points"], [7, 6]),
    "ink even": ("ink", [0, 0, 10, 0], {}, ["points"], [4, 4]),
    "highlight": (
        "highlight",
        [0, 0, 10, 0, 10, 5, 0, 5, 9],
        {},
        ["highlight"],
        [9, 8],
    ),
    "highlight short": ("highlight", [0, 0, 10], {}, [], [3]),
    "oval rotated": ("oval", [0, 0, 20, 10, math.pi / 6], {}, ["oval"], [5, 4]),
    "oval plain": ("oval", [0, 0, 20, 10], {}, ["oval"], [4, 4]),
    "oval short": ("oval", [0, 0, 20], {}, [], [3]),
    "rect corners": ("rect", [0, 0, 20, 0, 20, 10, 0, 10, 0.5], {}, ["shape"], [9, 8]),
    "rect bounds": ("rect", [5, 7, 1, 2], {}, ["bounds"], [4, 4]),
    "rect six": ("rect", [5, 7, 1, 2, 3, 9], {}, ["bounds"], [6, 6]),
    "rect short": ("rect", [5, 7, 1], {}, [], [3]),
    "line": ("line", [1, 2, 3, 4], {}, ["line"], [4]),
    "arrow short": ("arrow", [1, 2, 3], {}, [], [3]),
    "dimension": ("dimension", [0, 0, 120, 0], {}, ["dimension"], [4, 4]),
    "text": ("text", [5, 6, 40, 20, math.pi / 2], {"Text": "Hi"}, ["text"], [5]),
    "text short": ("text", [5, 6, 40], {}, [], [3]),
    "namedview": ("namedview", [0, 0, 10, 0, 10, 5, 0, 5], {}, ["namedview"], [8]),
    "namedview short": ("namedview", [0, 0, 10, 0, 10, 5, 0], {}, [], [7]),
    "hotlink": ("hotlink", [3, 4], {"BidPageViewUID": "v1"}, ["hotlink"], [2]),
    "hotlink short": ("hotlink", [3], {}, [], [1]),
    "callout": ("callout", [1, 2, 3, 4], {}, [], [4]),
}


class AnnotationGeometryBranchTests(unittest.TestCase):
    @staticmethod
    def _geometry(kind, position, properties):
        transformed = []

        def transform(coords):
            transformed.append(len(coords))
            return [value * 2 + 1 for value in coords]

        annotation = BidAnnotation(
            uid="geometry",
            annotation_type=kind,
            position=list(position),
            color="#123456",
            width=2.0,
            properties=dict(properties),
            page_uid="page",
        )
        return calculate_annotation_geometry(annotation, transform), transformed

    def test_each_type_adds_only_its_own_entry_and_transforms_in_order(self):
        common = {"type", "color", "width", "transformed_position"}
        for name, case in _GEOMETRY_BRANCH_CASES.items():
            kind, position, properties, entries, transform_sizes = case
            with self.subTest(case=name):
                geometry, transformed = self._geometry(kind, position, properties)
                self.assertEqual(
                    list(geometry)[:4],
                    ["type", "color", "width", "transformed_position"],
                )
                self.assertEqual(sorted(set(geometry) - common), entries)
                self.assertEqual(transformed, transform_sizes)
                self.assertEqual(
                    geometry["transformed_position"],
                    [value * 2 + 1 for value in position],
                )

    def test_box_and_view_entries_keep_their_values(self):
        oval, _ = self._geometry("oval", [0, 0, 20, 10, math.pi / 6], {})
        self.assertAlmostEqual(oval["oval"]["cx"], 21.0)
        self.assertAlmostEqual(oval["oval"]["cy"], 11.0)
        self.assertAlmostEqual(oval["oval"]["rotation_deg"], 30.0)
        rect, _ = self._geometry("rect", [0, 0, 20, 0, 20, 10, 0, 10, 0.5], {})
        self.assertEqual(rect["shape"]["corners"], [(1, 1), (41, 1), (41, 21), (1, 21)])
        self.assertAlmostEqual(rect["shape"]["rotation"], math.degrees(0.5))
        bounds, _ = self._geometry("rect", [5, 7, 1, 2], {})
        self.assertEqual(
            bounds["bounds"], {"min_x": 3, "max_x": 11, "min_y": 5, "max_y": 15}
        )
        ink, _ = self._geometry("ink", [7, 0, 0, 10, 0, 10, 10], {})
        self.assertEqual(ink["points"], [(1, 1), (21, 1), (21, 21)])
        view, _ = self._geometry("namedview", [0, 0, 10, 0, 10, 5, 0, 5], {"Text": "V"})
        self.assertEqual(
            view["namedview"],
            {
                "content": "V",
                "min_x": 1,
                "min_y": 1,
                "max_x": 21,
                "max_y": 11,
                "width": 20,
                "height": 10,
            },
        )
        hotlink, _ = self._geometry("hotlink", [3, 4], {"BidPageViewUID": "v1"})
        self.assertEqual(
            hotlink["hotlink"],
            {
                "uid": "geometry",
                "bid_page_uid": "page",
                "center_x": 7,
                "center_y": 9,
                "target_view_uid": "v1",
                "color": "#123456",
                "width": 2.0,
            },
        )
