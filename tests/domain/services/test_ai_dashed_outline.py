import math
import time
import unittest
from unittest import mock

from ost_visualizer.application.utils.non_cryptographic_random import (
    NonCryptographicRandom,
)
from ost_visualizer.domain.services import (
    ai_dashed_outline as dashed,
    ai_dashed_outline as dashed_module,
)
from ost_visualizer.domain.services.ai_dashed_outline import (
    DASH_BRIDGE_TOLERANCE_PTS,
    DASH_JOIN_PTS,
    DashedAnalysisTimeout,
    DashedBoundary,
    _corner_chains,
    _pattern_gap,
    _touching_chains,
    bridge_limit,
    dash_bridges,
    dash_pattern_gap,
    dashed_boundary,
    dashed_components,
    dashed_pieces,
    style_key,
)
from ost_visualizer.domain.services.ai_linework import (
    DASH_GAP_MAX_PTS,
    DASH_GAP_MIN_PTS,
    DASH_MIN_PIECES,
    KIND_DASHED,
    KIND_SYMBOL,
    KIND_THIN,
    LineSegment,
    classify_linework,
    collinear_gap,
    point_segment_distance,
)
from ost_visualizer.domain.services.ai_planar_regions import (
    find_planar_regions,
    ring_area,
)
from tests.helpers import ai_mat_outline as mat

_MIDDLE_HATCH_X_MIN = 120.0
_MIDDLE_HATCH_X_MAX = 170.0
_MIDDLE_HATCH_Y_MIN = 150.0
_MIDDLE_HATCH_Y_MAX = 220.0
_INNER_HATCH_MIN = 40.0
_INNER_HATCH_MAX = 80.0
_AXIS_EPSILON = 1e-6
_REVERSE_PROBABILITY = 0.5
_DASHED_PROBABILITY = 0.25


OUTLINE = {"width": mat.OUTLINE_WIDTH, "color": "#000000"}
HATCH = {"width": 0.24, "color": "#ababab"}


def _line(segment, **style):
    return LineSegment(*segment, **{**OUTLINE, **style})


def _outline(**options):
    dashes, arcs = mat.outline_segments(**options)
    return [_line(segment) for segment in dashes + arcs], len(dashes)


def _boundary(lines):
    return dashed_boundary(lines, classify_linework(lines))


def _bridges(lines, pieces):
    return [bridge for bridge, _style in dash_bridges(lines, pieces)]


def _hatch(left, top, right, bottom, step=3.0, dash=1.5, gap=1.5):
    rows = []
    y = top
    while y <= bottom:
        x = left
        while x + dash <= right:
            rows.append(LineSegment(x, y, x + dash, y, **HATCH))
            x += dash + gap
        y += step
    return rows


class DashPatternTests(unittest.TestCase):
    def test_the_gap_is_the_longest_off_length_of_the_dash_array(self):
        self.assertEqual(dash_pattern_gap((6.0, 3.0)), 3.0)
        self.assertEqual(dash_pattern_gap((13.44, 4.56, 1.44, 3.0)), 4.56)
        self.assertEqual(dash_pattern_gap((4.0,)), 4.0)
        self.assertEqual(dash_pattern_gap((5.0, 1.0, 2.0)), 5.0)
        self.assertEqual(dash_pattern_gap(()), 0.0)

    def test_the_pattern_gap_never_exceeds_the_longest_dash_gap(self):
        self.assertEqual(dash_pattern_gap((5.0, 300.0)), DASH_GAP_MAX_PTS)
        self.assertEqual(dash_pattern_gap((5.0, math.inf)), DASH_GAP_MAX_PTS)
        self.assertEqual(dash_pattern_gap((5.0, DASH_GAP_MAX_PTS)), DASH_GAP_MAX_PTS)

    def test_the_bridge_limit_adds_a_small_tolerance(self):
        self.assertAlmostEqual(bridge_limit(4.56), 4.56 + DASH_BRIDGE_TOLERANCE_PTS)
        self.assertAlmostEqual(bridge_limit(10.0), 11.0)
        self.assertAlmostEqual(bridge_limit(0.0), DASH_BRIDGE_TOLERANCE_PTS)

    def test_a_pattern_gap_needs_a_gap_in_range(self):
        overlapping = [LineSegment(0, 0, 10, 0), LineSegment(1, 0.4, 9, 0.4)]
        self.assertEqual(_pattern_gap(overlapping), 0.0)
        spaced = [LineSegment(0, 0, 4, 0), LineSegment(6, 0, 9, 0)]
        self.assertEqual(_pattern_gap(spaced), 2.0)
        far = [LineSegment(0, 0, 4, 0), LineSegment(22.5, 0, 26, 0)]
        self.assertEqual(_pattern_gap(far), 0.0)


class DashedPieceTests(unittest.TestCase):
    def test_exploded_dashes_and_their_corner_arcs_are_pieces(self):
        lines, dash_count = _outline()
        pieces = dashed_pieces(lines, classify_linework(lines))
        self.assertEqual(set(pieces), set(range(len(lines))))
        for index in range(dash_count):
            self.assertAlmostEqual(pieces[index], mat.PATTERN_GAP, places=6)
        for index in range(dash_count, len(lines)):
            self.assertAlmostEqual(pieces[index], mat.PATTERN_GAP, places=6)

    def test_a_crowd_of_another_style_does_not_hide_the_outline(self):
        lines, _dash_count = _outline()
        hatch = _hatch(80.0, 80.0, 210.0, 285.0)
        page = lines + hatch
        kinds = classify_linework(page)
        self.assertNotIn(KIND_THIN, kinds[: len(lines)])
        self.assertEqual(set(kinds[len(lines) :]), {KIND_THIN})
        pieces = dashed_pieces(page, kinds)
        self.assertTrue(set(range(len(lines))) <= set(pieces))
        middle = [
            len(lines) + position
            for position, piece in enumerate(hatch)
            if _MIDDLE_HATCH_X_MIN < piece.x1 < _MIDDLE_HATCH_X_MAX
            and _MIDDLE_HATCH_Y_MIN < piece.y1 < _MIDDLE_HATCH_Y_MAX
        ]
        self.assertTrue(middle)
        self.assertFalse(set(middle) & set(pieces))

    def test_a_crowd_of_the_same_style_is_not_dashed(self):
        hatch = [
            LineSegment(*segment.points, **OUTLINE)
            for segment in _hatch(0.0, 0.0, 120.0, 120.0)
        ]
        pieces = dashed_pieces(hatch, classify_linework(hatch))
        middle = [
            position
            for position, piece in enumerate(hatch)
            if _INNER_HATCH_MIN < piece.x1 < _INNER_HATCH_MAX
            and _INNER_HATCH_MIN < piece.y1 < _INNER_HATCH_MAX
        ]
        self.assertTrue(middle)
        self.assertFalse(set(middle) & set(pieces))

    def test_abutting_pieces_form_one_dash(self):
        lines = [
            _line((0, 0, 2, 0)),
            _line((2, 0, 6, 0)),
            _line((9, 0, 15, 0)),
            _line((18, 0, 24, 0)),
        ]
        pieces = dashed_pieces(lines, classify_linework(lines))
        self.assertEqual(set(pieces), {0, 1, 2, 3})
        self.assertEqual(pieces[0], 3.0)

    def test_runs_longer_than_a_dash_are_solid(self):
        lines = [
            _line((0, 0, 10, 0)),
            _line((10, 0, 20, 0)),
            _line((23, 0, 29, 0)),
            _line((32, 0, 38, 0)),
        ]
        self.assertEqual(dashed_pieces(lines, classify_linework(lines)), {})

    def test_two_dashes_are_not_a_pattern(self):
        lines = [_line((0, 0, 6, 0)), _line((9, 0, 15, 0))]
        self.assertEqual(dashed_pieces(lines, classify_linework(lines)), {})
        far = [*lines, _line((40, 0, 46, 0)), _line((80, 0, 86, 0))]
        self.assertEqual(dashed_pieces(far, classify_linework(far)), {})
        three = [*lines, _line((33, 0, 39, 0))]
        self.assertEqual(
            dashed_pieces(three, classify_linework(three)), {0: 10.5, 1: 10.5, 2: 10.5}
        )

    def test_dash_arrays_and_symbols(self):
        lines = [
            LineSegment(0, 0, 100, 0, width=0.5, dash=(6.0, 3.0)),
            LineSegment(
                0, 50, 10, 50, width=0.5, dash=(2.0, 1.0), closed=True, group="g"
            ),
            LineSegment(10, 50, 10, 60, width=0.5, closed=True, group="g"),
            LineSegment(10, 60, 0, 50, width=0.5, closed=True, group="g"),
        ]
        self.assertEqual(dashed_pieces(lines, classify_linework(lines)), {0: 3.0})

    def test_closed_and_unstroked_pieces_never_join_a_pattern(self):
        lines = [
            _line((0, 0, 6, 0), closed=True, group="big"),
            _line((9, 0, 15, 0), stroked=False),
            _line((18, 0, 24, 0)),
            _line((27, 0, 33, 0)),
        ]
        self.assertEqual(dashed_pieces(lines, ["wall"] * 4), {})

    def test_classified_dashes_of_mixed_styles_get_their_nearest_gap(self):
        lines = [
            LineSegment(0, 0, 6, 0, width=0.3),
            LineSegment(10, 0, 16, 0, width=0.6),
            LineSegment(19, 0, 25, 0, width=0.9),
            LineSegment(200, 0, 206, 0, width=0.4),
        ]
        kinds = [KIND_DASHED, KIND_DASHED, KIND_DASHED, KIND_DASHED]
        self.assertEqual(dashed_pieces(lines, kinds), {0: 4.0, 1: 3.0, 2: 3.0, 3: 0.0})

    def test_corner_chains_must_touch_a_dash_and_stay_short(self):
        dashes = [_line((x, 0, x + 6, 0)) for x in (0, 9, 18)]
        corner = [_line((24, 0, 26, 1)), _line((26, 1, 27, 3))]
        far = [_line((60, 60, 62, 61)), _line((62, 61, 63, 63))]
        long_curve = [
            _line((-1.5 * i, 0.4 * i * i, -1.5 * (i + 1), 0.4 * (i + 1) ** 2))
            for i in range(30)
        ]
        lines = dashes + corner + far + long_curve
        pieces = dashed_pieces(lines, classify_linework(lines))
        self.assertEqual(set(pieces), {0, 1, 2, 3, 4})
        self.assertEqual(pieces[3], 3.0)

    def test_a_corner_chain_may_be_as_long_as_two_dashes(self):
        dashes = [_line((x, 0, x + 6, 0)) for x in (0, 9, 18)]
        for last, found in ((12.0, {0, 1, 2, 3, 4, 5}), (12.5, {0, 1, 2})):
            with self.subTest(last=last):
                chain = [
                    _line((24, 0, 24, 12)),
                    _line((24, 12, 36, 12)),
                    _line((36, 12, 36, 12 + last)),
                ]
                self.assertEqual(
                    set(dashed_pieces(dashes + chain, [KIND_THIN] * 6)), found
                )

    def test_loose_pieces_a_little_too_far_apart_are_no_chain(self):
        dashes = [_line((x, 0, x + 6, 0)) for x in (0, 9, 18)]
        for left in range(12):
            start = 30.0 + left * 0.06
            with self.subTest(start=start):
                chain = [
                    _line((24, 0, start, 5)),
                    _line((start + 0.55, 5, start + 0.55, 12)),
                ]
                self.assertEqual(
                    set(dashed_pieces(dashes + chain, [KIND_THIN] * 5)), {0, 1, 2, 3}
                )

    def test_pieces_within_half_a_point_touch(self):
        dashes = [_line((x, 0, x + 6, 0)) for x in (0, 9, 18)]
        near = [*dashes, _line((24.3, 0, 26, 1))]
        self.assertIn(3, dashed_pieces(near, classify_linework(near)))
        apart = [*dashes, _line((24.6, 0, 26, 1))]
        self.assertNotIn(3, dashed_pieces(apart, classify_linework(apart)))
        shifted = [_line((x, 0, x + 5.8, 0)) for x in (0.1, 9.1, 18.1)]
        across = [*shifted, _line((24.2, 0, 26, 1)), _line((26, 1, 26.5, 2.5))]
        self.assertEqual(set(dashed_pieces(across, [KIND_THIN] * 5)), {0, 1, 2, 3, 4})

    def test_gaps_just_over_the_dash_limit_are_not_a_pattern(self):
        lines = [_line((x, 0, x + 6, 0)) for x in (0.0, 24.3, 48.6)]
        self.assertEqual(dashed_pieces(lines, [KIND_THIN] * 3), {})

    def test_a_solid_line_split_with_a_small_offset_is_not_a_dash(self):
        lines = [
            _line((0, 0, 10, 0)),
            _line((10, -0.45, 19, -0.45)),
            _line((22, 0, 28, 0)),
            _line((31, 0, 37, 0)),
            _line((40, 0, 46, 0)),
        ]
        self.assertEqual(set(dashed_pieces(lines, [KIND_THIN] * 5)), {2, 3, 4})

    def test_a_long_solid_piece_touching_a_dash_is_not_a_corner(self):
        dashes = [_line((x, 0, x + 6, 0)) for x in (0, 9, 18)]
        lines = [*dashes, _line((24, 0, 24, 25))]
        self.assertEqual(set(dashed_pieces(lines, classify_linework(lines))), {0, 1, 2})

    def test_unstroked_pieces_are_never_dashes(self):
        lines = [_line((x, 0, x + 6, 0), stroked=False) for x in (0, 9, 18, 27)]
        self.assertEqual(dashed_pieces(lines, ["wall"] * 4), {})

    def test_a_dash_abutting_a_solid_line_still_starts_a_pattern(self):
        lines = [
            _line((0, 0, 30, 0)),
            _line((30, 0, 35, 0)),
            _line((38, 0, 44, 0)),
            _line((47, 0, 53, 0)),
        ]
        self.assertEqual(set(dashed_pieces(lines, [KIND_THIN] * 4)), {1, 2, 3})

    def test_a_crowd_counts_in_the_cell_of_a_dash_and_the_eight_around_it(self):
        row = [_line((x, 100, x + 2, 100)) for x in (95, 100, 105)]
        around = [(dx, dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)]
        cases = [(offset, 125, {0, 1, 2}) for offset in around]
        cases += [(offset, 126, set()) for offset in around]
        cases += [
            (offset, 190, {0, 1, 2}) for offset in ((2, 0), (-2, 0), (0, 2), (0, -2))
        ]
        for (dx, dy), count, found in cases:
            with self.subTest(dx=dx, dy=dy, count=count):
                ticks = [_line(tick) for tick in mat.tick_crowd(5 + dx, 5 + dy, count)]
                pieces = dashed_pieces(row + ticks, [KIND_THIN] * (3 + count))
                self.assertEqual({0, 1, 2} & set(pieces), found)

    def test_a_crowd_drawn_first_does_not_stop_the_search(self):
        ticks = [_line(tick) for tick in mat.tick_crowd(0, 0, 190)]
        row = [_line((x, 100, x + 6, 100)) for x in (95, 104, 113)]
        pieces = dashed_pieces(ticks + row, [KIND_THIN] * 193)
        self.assertEqual(set(pieces), {190, 191, 192})

    def test_a_crowded_dash_is_not_pulled_into_a_pattern(self):
        starts = (0, 9, 18, 27, 36)
        ticks = [
            _line(
                (
                    56 + 1.3 * column,
                    -8 + 1.6 * line,
                    56.8 + 1.3 * column,
                    -8 + 1.6 * line,
                )
            )
            for column in range(14)
            for line in range(10)
        ]
        for order in (starts, starts[::-1]):
            with self.subTest(order=order):
                lines = [_line((x, 5, x + 6, 5)) for x in order] + ticks
                pieces = dashed_pieces(lines, classify_linework(lines))
                found = {x for index, x in enumerate(order) if index in pieces}
                self.assertEqual(found, {0, 9, 18, 27})


class DashStyleTests(unittest.TestCase):
    def test_dashes_of_another_width_or_an_unknown_one_are_told_apart(self):
        for widths, found in (
            ((0.5, 0.5, 0.501), {0, 1, 2}),
            ((0.5, 0.5, 0.52), set()),
            ((None, None, 0.0), {0, 1, 2}),
            ((None, None, 1.0), set()),
        ):
            with self.subTest(widths=widths):
                lines = [
                    _line((x, 0, x + 6, 0), width=width)
                    for x, width in zip((0, 9, 18), widths, strict=True)
                ]
                self.assertEqual(set(dashed_pieces(lines, [KIND_THIN] * 3)), found)

    def test_symbols_and_points_are_never_pieces(self):
        row = [_line((x, 0, x + 6, 0)) for x in (0, 9, 18)]
        self.assertEqual(dashed_pieces(row, [KIND_THIN, KIND_THIN, KIND_SYMBOL]), {})
        point = _line((12, 0, 12, 0))
        self.assertEqual(set(dashed_pieces([*row, point], [KIND_THIN] * 4)), {0, 1, 2})
        self.assertEqual(
            dashed_pieces([point, _line((5, 5, 9, 9))], [KIND_DASHED] * 2), {1: 0.0}
        )

    def test_a_line_with_its_own_dash_array_is_no_exploded_dash(self):
        row = [_line((x, 0, x + 6, 0)) for x in (0, 9)]
        own = _line((18, 0, 24, 0), dash=(2.0, 1.0))
        self.assertEqual(dashed_pieces([*row, own], [KIND_THIN] * 3), {2: 1.0})


class DashBridgeTests(unittest.TestCase):
    def test_the_outline_closes_into_one_face_with_its_rounded_corners(self):
        lines, _dash_count = _outline()
        boundary = _boundary(lines)
        segments = [line.points for line in lines] + list(boundary.bridges)
        (region,) = find_planar_regions(segments, 0.5, 0.0)
        self.assertAlmostEqual(
            abs(ring_area(region.outer)),
            mat.outline_area(),
            delta=mat.outline_area() * 0.005,
        )
        diagonal = [
            (a, b)
            for a, b in zip(
                region.outer, region.outer[1:] + region.outer[:1], strict=False
            )
            if abs(a[0] - b[0]) > _AXIS_EPSILON and abs(a[1] - b[1]) > _AXIS_EPSILON
        ]
        self.assertGreaterEqual(len(diagonal), 4 * mat.CORNER_PIECES)
        for x1, y1, x2, y2 in boundary.bridges:
            self.assertLessEqual(
                math.dist((x1, y1), (x2, y2)), bridge_limit(mat.PATTERN_GAP)
            )

    def test_a_gap_longer_than_the_pattern_gap_stays_open(self):
        lines, _dash_count = _outline(skip_on_top=(1,))
        boundary = _boundary(lines)
        segments = [line.points for line in lines] + list(boundary.bridges)
        self.assertEqual(find_planar_regions(segments, 0.5, 0.0), [])

    def test_bridges_join_only_aligned_ends_of_the_same_style(self):
        pieces = {0: 3.0, 1: 3.0, 2: 3.0, 3: 3.0, 4: 3.0}
        lines = [
            _line((0, 0, 6, 0)),
            _line((9, 0, 15, 0)),
            _line((15, 3, 15, 9)),
            _line((18, 0, 24, 0), color="#ff0000"),
            _line((-3, 2, -9, 2)),
        ]
        self.assertEqual(_bridges(lines, pieces), [(6.0, 0.0, 9.0, 0.0)])

    def test_each_end_is_bridged_once_to_its_nearest_partner(self):
        lines = [
            _line((0, 0, 6, 0)),
            _line((8, 0, 14, 0)),
            _line((8.6, 1.0, 14.6, 1.0)),
        ]
        bridges = _bridges(lines, {0: 3.0, 1: 3.0, 2: 3.0})
        self.assertEqual(bridges, [(6.0, 0.0, 8.0, 0.0)])

    def test_bridges_need_ends_within_thirty_degrees(self):
        steep = [_line((0, 0, 6, 0)), _line((8, 2, 12, 6))]
        self.assertEqual(_bridges(steep, {0: 3.0, 1: 3.0}), [])
        shallow = [_line((0, 0, 6, 0)), _line((8, 1, 14, 1))]
        self.assertEqual(_bridges(shallow, {0: 3.0, 1: 3.0}), [(6.0, 0.0, 8.0, 1.0)])

    def test_a_partner_that_points_away_is_not_bridged(self):
        lines = [_line((0, 0, 6, 0)), _line((8, 0, 8, 5))]
        self.assertEqual(_bridges(lines, {0: 3.0, 1: 3.0}), [])

    def test_the_larger_pattern_gap_of_two_ends_sets_the_reach(self):
        lines = [_line((0, 0, 6, 0)), _line((10, 0, 16, 0))]
        self.assertEqual(_bridges(lines, {0: 1.0, 1: 4.0}), [(6.0, 0.0, 10.0, 0.0)])
        self.assertEqual(_bridges(lines, {0: 1.0, 1: 1.0}), [])

    def test_an_end_continued_by_a_corner_is_not_bridged_past_it(self):
        lines = [_line((0, 0, 6, 0)), _line((6, 0, 8, 1)), _line((8, 0, 14, 0))]
        self.assertEqual(_bridges(lines, {0: 3.0, 1: 3.0, 2: 3.0}), [])

    def test_an_end_continued_by_another_piece_is_not_bridged(self):
        lines = [
            _line((0, 0, 6, 0)),
            _line((6, 0, 8, 1)),
            _line((10, 1, 16, 1)),
        ]
        bridges = _bridges(lines, {0: 3.0, 1: 3.0, 2: 3.0})
        self.assertEqual(bridges, [(8.0, 1.0, 10.0, 1.0)])

    def test_an_end_touched_from_the_side_is_still_bridged(self):
        lines = [
            _line((0, 0, 6, 0)),
            _line((6, -4, 6, 4)),
            _line((9, 0, 15, 0)),
        ]
        bridges = _bridges(lines, {0: 3.0, 1: 0.0, 2: 3.0})
        self.assertIn((6.0, 0.0, 9.0, 0.0), bridges)

    def test_ends_meeting_at_a_sharp_corner_are_never_bridged(self):
        lines = [_line((0, 0, 6, 0)), _line((6, 0, 6, 6))]
        self.assertEqual(_bridges(lines, {0: 3.0, 1: 3.0}), [])

    def test_nothing_to_bridge(self):
        self.assertEqual(_bridges([], {}), [])
        self.assertEqual(_bridges([_line((0, 0, 0, 0))], {0: 3.0}), [])


class DashedComponentTests(unittest.TestCase):
    def test_components_follow_touching_pieces_and_bridges_of_one_style(self):
        lines = [
            _line((0, 0, 6, 0)),
            _line((9, 0, 15, 0)),
            _line((15, 0, 15, 6)),
            _line((15, 6, 15, 9), color="#ff0000"),
            _line((50, 50, 56, 50)),
            _line((60, 60, 60, 60)),
        ]
        boundary = DashedBoundary(
            {0: 3.0, 1: 3.0, 2: 3.0, 3: 3.0, 4: 3.0, 5: 3.0},
            ((6.0, 0.0, 9.0, 0.0),),
            (style_key(lines[0]),),
        )
        components = sorted(dashed_components(lines, boundary), key=len)
        self.assertEqual(
            components,
            [
                [(15.0, 6.0, 15.0, 9.0)],
                [(50.0, 50.0, 56.0, 50.0)],
                [
                    (0.0, 0.0, 6.0, 0.0),
                    (9.0, 0.0, 15.0, 0.0),
                    (15.0, 0.0, 15.0, 6.0),
                    (6.0, 0.0, 9.0, 0.0),
                ],
            ],
        )

    def test_a_bridge_stays_with_its_own_style_where_two_styles_share_an_end(self):
        red = [
            LineSegment(x, 0.0, x + 6.0, 0.0, 1.0, (6.0, 3.0), "#ff0000")
            for x in (0.0, 9.0)
        ]
        blue = [LineSegment(6.0, 0.0, 6.0, 6.0, 1.0, (6.0, 3.0), "#0000ff")]
        for name, lines in (("red first", red + blue), ("blue first", blue + red)):
            with self.subTest(name):
                boundary = _boundary(lines)
                self.assertEqual(boundary.bridges, ((6.0, 0.0, 9.0, 0.0),))
                self.assertEqual(
                    sorted(sorted(part) for part in dashed_components(lines, boundary)),
                    [
                        [
                            (0.0, 0.0, 6.0, 0.0),
                            (6.0, 0.0, 9.0, 0.0),
                            (9.0, 0.0, 15.0, 0.0),
                        ],
                        [(6.0, 0.0, 6.0, 6.0)],
                    ],
                )

    def test_a_bridge_whose_own_dashes_are_left_out_joins_nothing(self):
        lines = [
            _line((6.0, 0.0, 6.0, 6.0), color="#ff0000"),
            _line((9.0, 0.0, 9.0, 6.0), color="#0000ff"),
        ]
        boundary = DashedBoundary(
            {0: 3.0, 1: 3.0}, ((6.0, 0.0, 9.0, 0.0),), (style_key(lines[0]),)
        )
        self.assertEqual(
            dashed_components(lines, boundary),
            [[(6.0, 0.0, 6.0, 6.0)], [(9.0, 0.0, 9.0, 6.0)]],
        )


class SharedSideTests(unittest.TestCase):
    LEFT = (0, 0, 150, 150)
    RIGHT = (150, 0, 300, 150)

    def square(self, rect, **style):
        return [
            _line(dash, **style)
            for x1, y1, x2, y2 in mat.rect_segments(rect)
            for dash in mat.dash_line((x1, y1), (x2, y2), (6.0, 3.0))
        ]

    def outline_areas(self, lines):
        areas = []
        for segments in dashed_components(lines, _boundary(lines)):
            regions = find_planar_regions(segments, 0.5, 0.0)
            areas.append([round(abs(ring_area(region.outer))) for region in regions])
        return areas

    def test_two_outlines_with_one_shared_side_are_both_found_in_any_order(self):
        styles = {
            "color": ({"color": "#ff0000"}, {"color": "#0000ff"}),
            "width": ({"width": 0.6}, {"width": 0.9}),
        }
        for name, (first, second) in styles.items():
            left = self.square(self.LEFT, **first)
            right = self.square(self.RIGHT, **second)
            mixed = [line for pair in zip(left, right, strict=True) for line in pair]
            for order, lines in (
                ("left first", left + right),
                ("right first", right + left),
                ("mixed", mixed),
                ("mixed backwards", mixed[::-1]),
            ):
                with self.subTest(difference=name, order=order):
                    self.assertEqual(self.outline_areas(lines), [[22500], [22500]])

    def test_an_opening_at_a_dash_gap_of_the_other_style_stays_open(self):
        red = self.square(self.LEFT, color="#ff0000")
        blue = [
            _line(segment, color="#0000ff", dash=(5.0, 1.0))
            for segment in ((150, 6, 300, 6), (300, 6, 300, 9), (300, 9, 150, 9))
        ]
        for order, lines in (("red first", red + blue), ("blue first", blue + red)):
            with self.subTest(order=order):
                self.assertEqual(sorted(self.outline_areas(lines)), [[], [22500]])


def _reference_corner_chains(lines, members, pieces):

    chosen = [index for index in members if index in pieces]
    loose = [
        index
        for index in members
        if index not in pieces and lines[index].length <= dashed.DASH_PIECE_MAX_PTS
    ]
    if not chosen or not loose:
        return {}

    def touches(first, second):
        return any(
            math.dist(a, b) <= dashed.DASH_JOIN_PTS
            for a in ((first.x1, first.y1), (first.x2, first.y2))
            for b in ((second.x1, second.y1), (second.x2, second.y2))
        )

    parent = list(range(len(loose)))

    def find(item):
        while parent[item] != item:
            item = parent[item]
        return item

    for position in range(len(loose)):
        for other in range(position + 1, len(loose)):
            if touches(lines[loose[position]], lines[loose[other]]):
                parent[find(other)] = find(position)
    groups = {}
    for position in range(len(loose)):
        groups.setdefault(find(position), []).append(loose[position])
    found = {}
    for indices in groups.values():
        if sum(lines[index].length for index in indices) > dashed.DASH_CORNER_MAX_PTS:
            continue
        touched = {
            other
            for index in indices
            for other in chosen
            if touches(lines[index], lines[other])
        }
        if touched:
            gap = max(pieces[index] for index in touched)
            for index in indices:
                found[index] = gap
    return found


def _reference_groups(count, linked):
    groups = [{index} for index in range(count)]
    for first in range(count):
        for second in range(first + 1, count):
            if groups[first] is not groups[second] and linked(first, second):
                groups[first] |= groups[second]
                for member in groups[second]:
                    groups[member] = groups[first]
    return [sorted(group) for index, group in enumerate(groups) if min(group) == index]


def _reference_exploded_runs(lines):
    short = [line for line in lines if line.length <= dashed.DASH_PIECE_MAX_PTS]

    def abut(first, second):
        gap = collinear_gap(short[first], short[second])
        return gap is not None and gap < DASH_GAP_MIN_PTS

    runs = []
    for group in _reference_groups(len(short), abut):
        origin = short[group[0]]
        ux = (origin.x2 - origin.x1) / origin.length
        uy = (origin.y2 - origin.y1) / origin.length
        along = [
            (x - origin.x1) * ux + (y - origin.y1) * uy
            for index in group
            for x, y in (short[index].points[:2], short[index].points[2:])
        ]
        run = LineSegment(
            origin.x1 + ux * min(along),
            origin.y1 + uy * min(along),
            origin.x1 + ux * max(along),
            origin.y1 + uy * max(along),
        )
        if run.length <= dashed.DASH_PIECE_MAX_PTS:
            runs.append((run, [short[index] for index in group]))

    def apart(first, second):
        gap = collinear_gap(runs[first][0], runs[second][0])
        return gap is not None and DASH_GAP_MIN_PTS <= gap <= DASH_GAP_MAX_PTS

    return {
        piece.points
        for group in _reference_groups(len(runs), apart)
        if len(group) >= DASH_MIN_PIECES
        for index in group
        for piece in runs[index][1]
    }


def _reference_nearest_gaps(lines, pieces):
    found = {}
    for index, line in enumerate(lines):
        if index in pieces:
            continue
        gaps = [collinear_gap(line, other) for other in lines]
        real = [gap for gap in gaps if gap is not None and gap >= DASH_GAP_MIN_PTS]
        nearest = min(real, default=math.inf)
        found[index] = nearest if nearest <= DASH_GAP_MAX_PTS else 0.0
    return found


def _reference_bridges(lines, pieces):
    cosine = math.cos(math.radians(30.0))

    def reaches(direction, start, end):
        away = math.dist(start, end)
        ahead = direction[0] * (end[0] - start[0]) + direction[1] * (end[1] - start[1])
        return ahead >= cosine * away

    loose = []
    for index in sorted(pieces):
        line = lines[index]
        for end, back in (
            (line.points[:2], line.points[2:]),
            (line.points[2:], line.points[:2]),
        ):
            outward = (
                (end[0] - back[0]) / line.length,
                (end[1] - back[1]) / line.length,
            )
            if not any(
                point_segment_distance(*end, *lines[other].points) <= DASH_JOIN_PTS
                and any(
                    math.dist(end, far) > DASH_JOIN_PTS and reaches(outward, end, far)
                    for far in (lines[other].points[:2], lines[other].points[2:])
                )
                for other in pieces
            ):
                loose.append((end, outward, pieces[index], line.color))
    pairs = []
    for first, (start, out, gap, color) in enumerate(loose):
        for second in range(first + 1, len(loose)):
            end, back, other_gap, other_color = loose[second]
            longest = max(gap, other_gap)
            if (
                color == other_color
                and 0.0 < math.dist(start, end) <= longest + max(0.5, 0.1 * longest)
                and reaches(out, start, end)
                and reaches(back, end, start)
            ):
                pairs.append((math.dist(start, end), first, second))
    used = set()
    bridges = []
    for _distance, first, second in sorted(pairs):
        if used.isdisjoint((first, second)):
            used.update((first, second))
            bridges.append(loose[first][0] + loose[second][0])
    return bridges


class RandomDashPageTests(unittest.TestCase):
    def pages(self, seed, count):
        rng = NonCryptographicRandom(seed)
        for _ in range(count):
            yield (
                rng,
                [
                    LineSegment(*points, width=0.5, color=color)
                    for points, color in mat.random_dash_rows(rng)
                ],
            )

    def test_exploded_runs_equal_a_check_of_every_pair(self):
        found = 0
        for _rng, lines in self.pages(3, 300):
            runs = dashed._exploded_runs(lines, list(range(len(lines))))
            expected = _reference_exploded_runs(lines)
            self.assertEqual({lines[index].points for index in runs}, expected, lines)
            found += 0 < len(expected) < len(lines)
        self.assertGreater(found, 60)

    def test_the_gap_of_classified_dashes_is_the_nearest_one(self):
        for _rng, lines in self.pages(4, 150):
            pieces = dict.fromkeys(range(0, len(lines), 7), 1.0)
            gaps = dashed._classified_gaps(lines, [KIND_DASHED] * len(lines), pieces)
            expected = _reference_nearest_gaps(lines, pieces)
            self.assertEqual(set(gaps), set(expected))
            for index, gap in expected.items():
                self.assertAlmostEqual(gaps[index], gap, places=9)

    def test_bridges_equal_a_check_of_every_pair_of_ends(self):
        found = 0
        for rng, lines in self.pages(6, 150):
            pieces = {
                index: rng.choice((0.0, 3.0, 9.0, 17.0))
                for index in range(len(lines))
                if index % 10
            }
            expected = _reference_bridges(lines, pieces)
            self.assertEqual(_bridges(lines, pieces), expected, lines)
            found += bool(expected)
        self.assertGreater(found, 60)

    def test_components_equal_a_check_of_every_pair(self):
        for _rng, lines in self.pages(7, 100):

            def touch(first, second, lines=lines):
                one, two = lines[first], lines[second]
                return one.color == two.color and any(
                    point_segment_distance(*end, *line.points) <= DASH_JOIN_PTS
                    for line, other in ((one, two), (two, one))
                    for end in (other.points[:2], other.points[2:])
                )

            boundary = DashedBoundary(dict.fromkeys(range(len(lines)), 3.0), ())
            self.assertEqual(
                sorted(sorted(part) for part in dashed_components(lines, boundary)),
                sorted(
                    sorted(lines[index].points for index in group)
                    for group in _reference_groups(len(lines), touch)
                ),
            )


class CornerChainScalingTests(unittest.TestCase):
    def random_page(self, rng):

        anchors = [
            (rng.uniform(0, 60), rng.uniform(0, 60)) for _ in range(rng.randint(3, 12))
        ]
        lines = []
        pieces = {}
        for _ in range(rng.randint(5, 220)):
            ax, ay = rng.choice(anchors)
            jitter = rng.choice((0.0, 0.0, 0.1, 0.3, 0.49, 0.5, 0.51, 0.7, 2.0))
            start = (
                ax + rng.uniform(-jitter, jitter),
                ay + rng.uniform(-jitter, jitter),
            )
            angle = rng.uniform(0, 2 * math.pi)
            length = rng.choice((0.3, 1.0, 3.0, 8.0, 17.9, 18.0, 25.0))
            end = (
                start[0] + length * math.cos(angle),
                start[1] + length * math.sin(angle),
            )
            if rng.random() < _REVERSE_PROBABILITY:
                start, end = end, start
            lines.append(LineSegment(start[0], start[1], end[0], end[1], width=0.5))
            if rng.random() < _DASHED_PROBABILITY:
                pieces[len(lines) - 1] = rng.choice((3.0, 4.5, 6.0))
        return lines, list(range(len(lines))), pieces

    def test_corner_chains_match_a_brute_force_reference_on_random_pages(self):

        rng = NonCryptographicRandom(29)
        compared = 0
        for _ in range(400):
            lines, members, pieces = self.random_page(rng)
            expected = _reference_corner_chains(lines, members, pieces)
            self.assertEqual(_corner_chains(lines, members, pieces), expected)
            compared += bool(expected)
        self.assertGreater(compared, 100)

    def fan(self, count):

        lines = [
            LineSegment(
                300.0,
                300.0,
                300.0 + 3.0 * math.cos(2 * math.pi * i / count),
                300.0 + 3.0 * math.sin(2 * math.pi * i / count),
                width=0.5,
            )
            for i in range(count)
        ]
        lines.append(
            LineSegment(100.0, 100.0, 500.0, 100.0, width=0.5, dash=(6.0, 3.0))
        )
        return lines, classify_linework(lines)

    def test_an_expired_deadline_stops_the_analysis(self):

        lines, kinds = self.fan(600)
        started = time.perf_counter()
        with self.assertRaises(DashedAnalysisTimeout):
            dashed_boundary(lines, kinds, deadline=time.monotonic() - 1.0)
        self.assertLess(time.perf_counter() - started, 0.5)
        unlimited = dashed_boundary(lines, kinds)
        self.assertEqual(
            dashed_boundary(lines, kinds, deadline=time.monotonic() + 600.0), unlimited
        )

    def test_corner_pieces_exactly_at_the_join_distance_are_chained(self):

        lines = [
            LineSegment(0.0, 0.0, 3.0, 0.0, width=0.5),
            LineSegment(3.0, 0.0, 3.0, 2.0, width=0.5),
            LineSegment(3.0, 2.0 + DASH_JOIN_PTS, 3.0, 5.0, width=0.5),
            LineSegment(3.0, 5.0 + DASH_JOIN_PTS + 0.01, 3.0, 6.0, width=0.5),
        ]
        expected = {1: 3.0, 2: 3.0}
        self.assertEqual(
            _reference_corner_chains(lines, [0, 1, 2, 3], {0: 3.0}), expected
        )
        self.assertEqual(_corner_chains(lines, [0, 1, 2, 3], {0: 3.0}), expected)

    def test_each_stage_honours_an_expired_deadline(self):

        lines, _kinds = self.fan(50)
        expired = time.monotonic() - 1.0
        stages = (
            lambda: dashed._exploded_runs(lines, list(range(len(lines))), expired),
            lambda: dashed._classified_gaps(
                lines, [KIND_DASHED] * len(lines), {}, expired
            ),
            lambda: dashed._touching_chains(lines, expired),
            lambda: dashed._corner_chains(
                lines, list(range(len(lines))), {0: 3.0}, expired
            ),
            lambda: dashed.dash_bridges(lines, {0: 3.0}, expired),
        )
        for stage in stages:
            with (
                self.subTest(stage=stage),
                self.assertRaises(dashed.DashedAnalysisTimeout),
            ):
                stage()

    def test_thousands_of_ends_sharing_cells_join_in_near_linear_time(self):

        timings = {}
        for count in (2000, 8000):
            lines = [
                LineSegment(
                    300.0,
                    300.0,
                    300.0 + 3.0 * math.cos(2 * math.pi * i / count),
                    300.0 + 3.0 * math.sin(2 * math.pi * i / count),
                    width=0.5,
                )
                for i in range(count)
            ]
            lines.append(LineSegment(296.5, 300.0, 299.9, 300.0, width=0.5))
            started = time.perf_counter()
            found = _corner_chains(lines, list(range(len(lines))), {count: 4.5})
            timings[count] = time.perf_counter() - started
            self.assertEqual(found, {})
        self.assertLess(timings[8000], 1.0)


class _CountingClock:
    def __init__(self):
        self.calls = 0

    def monotonic(self):
        self.calls += 1
        return float(self.calls)


class DashedDeadlineTests(unittest.TestCase):
    def test_dashed_components_stops_at_the_deadline(self):
        lines, _dash_count = _outline()
        boundary = _boundary(lines)
        self.assertTrue(dashed_components(lines, boundary))
        with self.assertRaises(DashedAnalysisTimeout):
            dashed_components(lines, boundary, time.monotonic() - 1.0)

    def test_dashed_components_skip_lines_that_are_already_joined(self):
        count = 400
        lines = []
        for index in range(count):
            angle = 2.0 * math.pi * index / count
            lines.append(
                LineSegment(
                    100.0,
                    100.0,
                    100.0 + 50.0 * math.cos(angle),
                    100.0 + 50.0 * math.sin(angle),
                    **OUTLINE,
                )
            )
        boundary = DashedBoundary(dict.fromkeys(range(count), 3.0), ())
        calls = []
        original = dashed_module.point_segment_distance

        def counted(*args):
            calls.append(1)
            return original(*args)

        with mock.patch.object(dashed_module, "point_segment_distance", counted):
            components = dashed_components(lines, boundary)
        self.assertEqual(len(components), 1)
        self.assertLess(len(calls), 4 * count)

    def test_touching_chains_checks_the_deadline_inside_crowded_cell_pairs(self):
        segments = [LineSegment(0.01, 0.01, 0.02, 0.01, **OUTLINE) for _ in range(300)]
        segments += [LineSegment(1.05, 0.01, 1.04, 0.01, **OUTLINE) for _ in range(300)]
        clock = _CountingClock()
        with (
            mock.patch.object(dashed_module, "time", clock),
            self.assertRaises(DashedAnalysisTimeout),
        ):
            _touching_chains(segments, 50.0)
        self.assertLessEqual(clock.calls, 60)


if __name__ == "__main__":
    unittest.main()
