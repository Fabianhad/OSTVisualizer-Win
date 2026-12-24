import math
import unittest
from dataclasses import FrozenInstanceError

from ost_visualizer.application.dtos.ai_takeoff_dtos import (
    LINE_KIND_NAMES,
    SYMBOL_MAX_PTS_DEFAULT,
)
from ost_visualizer.application.utils.non_cryptographic_random import (
    NonCryptographicRandom,
)
from ost_visualizer.domain.services.ai_linework import (
    DASH_GAP_MAX_PTS,
    DASH_GAP_MIN_PTS,
    DASH_MIN_PIECES,
    DASH_NEIGHBOUR_LIMIT,
    DASH_PIECE_MAX_PTS,
    HEAVY_MIN_WIDTH_PTS,
    HEAVY_WIDTH_RATIO,
    KIND_DASHED,
    KIND_SYMBOL,
    KIND_THIN,
    KIND_WALL,
    LINE_KINDS,
    SYMBOL_MAX_PTS,
    WIDTH_HEAVY_PENS_TOO_RARE,
    WIDTH_LIGHT_PENS_TOO_RARE,
    WIDTH_NO_CLEAR_PEN_STEP,
    WIDTH_NO_STROKE_WIDTHS,
    WIDTH_SINGLE_PEN,
    WIDTH_SUGGESTED,
    WIDTH_TOO_FEW_HEAVY_LINES,
    LineSegment,
    SegmentGrid,
    classify_linework,
    collinear_gap,
    heavy_width_threshold,
    is_symbol_box,
    point_segment_distance,
    rgba_hex,
    suggested_min_width,
    symbol_groups,
    uncovered_runs,
    width_suggestion,
)
from tests.helpers.ai_mat_outline import random_dash_rows, tick_crowd
from tests.helpers.ai_wall_width_page import (
    HEAVY_WIDTH,
    THIN_WIDTH,
    WALL_WIDTH,
    wall_width_page,
)

_EXTRA_PEN_PROBABILITY = 0.5


def _line(x1, y1, x2, y2, **kwargs):
    return LineSegment(x1, y1, x2, y2, **kwargs)


def _closed(points, group, **kwargs):
    return [
        _line(*a, *b, closed=True, group=group, **kwargs)
        for a, b in zip(points, points[1:] + points[:1], strict=False)
    ]


def _square(x, y, side, group, **kwargs):
    return _closed(
        [(x, y), (x + side, y), (x + side, y + side), (x, y + side)], group, **kwargs
    )


def _exploded(x0, y, count, dash=6.0, gap=4.0, **kwargs):
    return [
        _line(x0 + i * (dash + gap), y, x0 + i * (dash + gap) + dash, y, **kwargs)
        for i in range(count)
    ]


class ConstantsTests(unittest.TestCase):
    def test_thresholds(self):
        self.assertEqual(
            (
                SYMBOL_MAX_PTS,
                HEAVY_MIN_WIDTH_PTS,
                HEAVY_WIDTH_RATIO,
                DASH_PIECE_MAX_PTS,
                DASH_GAP_MAX_PTS,
                DASH_MIN_PIECES,
            ),
            (48.0, 0.95, 1.5, 18.0, 18.0, 3),
        )

    def test_segments_are_frozen_with_neutral_defaults(self):
        segment = _line(0, 0, 1, 0)
        self.assertEqual(
            (
                segment.width,
                segment.dash,
                segment.color,
                segment.stroked,
                segment.filled,
            ),
            (None, (), "", True, False),
        )
        self.assertEqual(
            (segment.closed, segment.curve, segment.group), (False, False, "")
        )
        self.assertEqual(segment.length, 1.0)
        self.assertEqual(segment.points, (0.0, 0.0, 1.0, 0.0))
        with self.assertRaises(FrozenInstanceError):
            segment.width = 2.0

    def test_kind_names_and_defaults_match_the_tool_catalog_constants(self):
        self.assertEqual(LINE_KINDS, LINE_KIND_NAMES)
        self.assertEqual(SYMBOL_MAX_PTS, SYMBOL_MAX_PTS_DEFAULT)

    def test_rgba_hex_drops_alpha(self):
        self.assertEqual(rgba_hex(0xFF8000FF), "#ff8000")
        self.assertEqual(rgba_hex(0x00000000), "#000000")
        self.assertEqual(rgba_hex(None), "")


def _reference_exploded(lines):
    short = [
        index
        for index, line in enumerate(lines)
        if 0.0 < line.length <= DASH_PIECE_MAX_PTS
    ]
    linked = {index: {index} for index in short}
    solid = set()
    for position, index in enumerate(short):
        for other in short[position + 1 :]:
            gap = collinear_gap(lines[index], lines[other])
            if gap is None or gap > DASH_GAP_MAX_PTS:
                continue
            if gap < DASH_GAP_MIN_PTS:
                solid.update((index, other))
            merged = linked[index] | linked[other]
            for member in merged:
                linked[member] = merged
    return {
        index
        for index in short
        if len(linked[index]) >= DASH_MIN_PIECES and not linked[index] & solid
    }


class ClassificationTests(unittest.TestCase):
    def test_exploded_dashes_equal_a_check_of_every_pair_on_random_pages(self):
        rng = NonCryptographicRandom(8)
        found = 0
        for _ in range(300):
            lines = [
                _line(*points, width=0.5, color=color)
                for points, color in random_dash_rows(rng)
            ]
            expected = _reference_exploded(lines)
            kinds = classify_linework(lines)
            self.assertEqual(
                {index for index, kind in enumerate(kinds) if kind == KIND_DASHED},
                expected,
                lines,
            )
            found += 0 < len(expected) < len(lines)
        self.assertGreater(found, 60)

    def test_heavy_lines_are_walls_and_light_lines_are_thin(self):
        segments = [_line(0, i * 10, 100, i * 10, width=0.5) for i in range(5)]
        segments += [
            _line(0, 100, 100, 100, width=2.0),
            _line(0, 110, 100, 110, width=0.95),
        ]
        kinds = classify_linework(segments)
        self.assertEqual(kinds[:5], [KIND_THIN] * 5)
        self.assertEqual(kinds[5:], [KIND_WALL, KIND_WALL])

    def test_walls_start_at_the_pen_step_above_the_light_bulk(self):
        segments = [_line(0, i * 10, 100, i * 10, width=1.0) for i in range(5)]
        segments.append(_line(0, 100, 100, 100, width=1.29))
        segments.append(_line(0, 110, 100, 110, width=1.49))
        segments.append(_line(0, 120, 100, 120, width=1.5))
        kinds = classify_linework(segments)
        self.assertEqual(kinds[:6], [KIND_THIN] * 6)
        self.assertEqual(kinds[6:], [KIND_WALL, KIND_WALL])

    def test_hairlines_and_unknown_widths_are_thin(self):
        kinds = classify_linework(
            [
                _line(0, 0, 100, 0, width=0.0),
                _line(0, 10, 100, 10),
                _line(0, 20, 100, 20, width=3.0),
            ]
        )
        self.assertEqual(kinds, [KIND_THIN, KIND_THIN, KIND_WALL])

    def test_dash_arrays_make_dashed_lines(self):
        context = [_line(0, 50 + i * 10, 300, 50 + i * 10, width=0.5) for i in range(3)]
        kinds = classify_linework(
            [
                _line(0, 0, 300, 0, width=3.0, dash=(6.0, 3.0)),
                _line(0, 10, 300, 10, width=3.0, dash=(0.0, 0.0)),
                *context,
            ]
        )
        self.assertEqual(kinds, [KIND_DASHED, KIND_WALL] + [KIND_THIN] * 3)

    def test_exploded_dashes_are_dashed(self):
        dashes = _exploded(0, 50, 5, width=0.5)
        solid = [_line(0, 0, 300, 0, width=0.5)]
        kinds = classify_linework(solid + dashes)
        self.assertEqual(kinds, [KIND_THIN] + [KIND_DASHED] * 5)

    def test_exploded_dash_chains_need_three_pieces_with_real_gaps(self):
        self.assertEqual(
            classify_linework(_exploded(0, 0, 2, width=0.5)), [KIND_THIN] * 2
        )
        touching = [_line(i * 6.0, 0, i * 6.0 + 6.0, 0, width=0.5) for i in range(6)]
        self.assertEqual(classify_linework(touching), [KIND_THIN] * 6)
        far = _exploded(0, 0, 4, dash=6.0, gap=18.5, width=0.5)
        self.assertEqual(classify_linework(far), [KIND_THIN] * 4)
        near = _exploded(0, 0, 4, dash=6.0, gap=18.0, width=0.5)
        self.assertEqual(classify_linework(near), [KIND_DASHED] * 4)
        long_pieces = _exploded(0, 0, 4, dash=18.5, gap=4.0, width=0.5)
        self.assertEqual(classify_linework(long_pieces), [KIND_THIN] * 4)

    def test_the_smallest_dash_gap_is_a_fifth_of_a_point(self):
        for gap, kind in ((0.1, KIND_THIN), (0.3, KIND_DASHED)):
            with self.subTest(gap=gap):
                row = [
                    _line(x, 100, x + 6, 100, width=0.5)
                    for x in (index * (6 + gap) for index in range(5))
                ]
                self.assertEqual(classify_linework(row), [kind] * 5)

    def test_exploded_dashes_follow_slanted_lines_and_ignore_parallel_neighbours(self):
        angle = math.radians(33.0)
        ux, uy = math.cos(angle), math.sin(angle)
        dashes = [
            _line(
                100 + ux * i * 10,
                100 + uy * i * 10,
                100 + ux * (i * 10 + 6),
                100 + uy * (i * 10 + 6),
                width=0.5,
            )
            for i in range(4)
        ]
        self.assertEqual(classify_linework(dashes), [KIND_DASHED] * 4)
        hatch = [_line(0, i * 3.0, 10, i * 3.0, width=0.5) for i in range(6)]
        self.assertEqual(classify_linework(hatch), [KIND_THIN] * 6)
        offset = [
            _line(i * 10.0, i * 1.0, i * 10.0 + 6.0, i * 1.0, width=0.5)
            for i in range(4)
        ]
        self.assertEqual(classify_linework(offset), [KIND_THIN] * 4)

    def test_a_cross_tick_on_the_line_does_not_extend_a_chain(self):
        dashes = _exploded(0, 0, 2, width=0.5)
        tick = _line(20.0, -0.4, 20.0, 0.4, width=0.5)
        self.assertEqual(classify_linework([*dashes, tick]), [KIND_THIN] * 3)

    def test_three_dashes_alone_are_dashed_and_other_lines_do_not_count(self):
        row = _exploded(0, 0, 3, width=0.5)
        self.assertEqual(classify_linework(row), [KIND_DASHED] * 3)
        point = _line(12.0, 0, 12.0, 0, width=0.5)
        self.assertEqual(
            classify_linework([*row, point]), [KIND_DASHED] * 3 + [KIND_THIN]
        )
        own = _line(20, 0, 26, 0, width=0.5, dash=(2.0, 1.0))
        self.assertEqual(
            classify_linework([*row[:2], own]), [KIND_THIN, KIND_THIN, KIND_DASHED]
        )

    def test_a_crowd_counts_in_the_cell_of_a_dash_and_the_eight_around_it(self):
        row = [_line(x, 100, x + 2.0, 100, width=0.5) for x in (95.0, 100.0, 105.0)]

        def crowd(column, line, count):
            return [_line(*tick, width=0.5) for tick in tick_crowd(column, line, count)]

        around = [(dx, dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)]
        cases = [(offset, 125, KIND_DASHED) for offset in around]
        cases += [(offset, 126, KIND_THIN) for offset in around]
        cases += [
            (offset, 190, KIND_DASHED) for offset in ((2, 0), (-2, 0), (0, 2), (0, -2))
        ]
        for (dx, dy), count, kind in cases:
            with self.subTest(dx=dx, dy=dy, count=count):
                kinds = classify_linework(row + crowd(5 + dx, 5 + dy, count))
                self.assertEqual(kinds[:3], [kind] * 3)

        reaching = [_line(x, 100, x + 2.0, 100, width=0.5) for x in (45, 60, 75)]
        self.assertEqual(classify_linework(reaching), [KIND_DASHED] * 3)
        self.assertEqual(
            classify_linework(reaching + crowd(5, 5, 190))[:3], [KIND_THIN] * 3
        )

    def test_the_gap_runs_along_the_line_in_every_direction(self):
        for first, second, gap in (
            ((0, 0, 10, 0), (13, 0, 18, 0), 3.0),
            ((0, 0, 0, 10), (0, 13, 0, 18), 3.0),
            ((0, 0, 6, 8), (9, 12, 15, 20), 5.0),
            ((0, 0, 6, 8), (3, 4, 15, 20), -5.0),
        ):
            for one in (first, first[2:] + first[:2]):
                for two in (second, second[2:] + second[:2]):
                    for pair in ((one, two), (two, one)):
                        with self.subTest(pair=pair):
                            self.assertAlmostEqual(
                                collinear_gap(_line(*pair[0]), _line(*pair[1])), gap
                            )

    def test_dashes_turned_more_than_two_degrees_are_not_in_line(self):
        first = _line(0, 0, 10, 0)
        for degrees, in_line in ((1.5, True), (-1.5, True), (2.5, False)):
            with self.subTest(degrees=degrees):
                angle = math.radians(degrees)
                second = _line(13, 0, 13 + 5 * math.cos(angle), 5 * math.sin(angle))
                gap = collinear_gap(first, second)
                self.assertEqual(
                    None if gap is None else round(gap, 9), 3.0 if in_line else None
                )

    def test_two_pieces_are_not_a_dash_line_even_with_other_short_pieces(self):
        pieces = [*_exploded(0, 0, 2, width=0.5), _line(500, 500, 505, 505, width=0.5)]
        self.assertEqual(classify_linework(pieces), [KIND_THIN] * 3)

    def test_edges_of_closed_shapes_never_form_dashes(self):
        squares = []
        for i in range(3):
            squares += _square(i * 8.0, 0, 4, f"o{i}:0", width=0.5)
        self.assertNotIn(KIND_DASHED, classify_linework(squares, symbol_max=0.0))

    def test_a_dash_line_in_a_crowd_of_separate_short_pieces_is_not_dashed(self):
        dashes = _exploded(0, 0, 5, width=0.5)
        crowd = [
            _line(
                2.0 + col * 1.5,
                5.0 + row * 1.5,
                2.0 + col * 1.5,
                5.6 + row * 1.5,
                width=0.5,
            )
            for col in range(13)
            for row in range(10)
        ]
        kinds = classify_linework(dashes + crowd)
        self.assertEqual(kinds[:5], [KIND_THIN] * 5)
        self.assertEqual(classify_linework(dashes), [KIND_DASHED] * 5)

    def test_crowded_short_lines_are_not_dashes(self):
        self.assertEqual(DASH_NEIGHBOUR_LIMIT, 128)
        stack = [
            _line(10, 10 + i * 0.1, 20, 10 + i * 0.1, width=0.5) for i in range(200)
        ]
        dashes = _exploded(0, 100, 5, width=0.5)
        kinds = classify_linework(stack + dashes)
        self.assertEqual(set(kinds[:200]), {KIND_THIN})
        self.assertEqual(kinds[200:], [KIND_DASHED] * 5)
        crowded = _exploded(0, 300, 5, width=0.5) + [
            _line(0, 300.05 + i * 0.001, 0.5, 300.05 + i * 0.001, width=0.5)
            for i in range(130)
        ]
        self.assertNotIn(KIND_DASHED, classify_linework(crowded))

    def test_small_compact_closed_shapes_are_symbols(self):
        bubble = _square(100, 100, 30, "o7:0", width=0.5)
        large = _square(200, 200, 48, "o8:0", width=0.5)
        kinds = classify_linework(bubble + large)
        self.assertEqual(kinds[:4], [KIND_SYMBOL] * 4)
        self.assertEqual(kinds[4:], [KIND_THIN] * 4)

    def test_long_thin_closed_shapes_are_not_symbols_but_tiny_ones_are(self):
        pier = _closed([(0, 0), (40, 0), (40, 6), (0, 6)], "o1:0", width=2.0)
        glyph = _closed(
            [(0, 50), (2, 50), (2, 61), (0, 61)],
            "o2:0",
            width=0.0,
            filled=True,
            stroked=False,
        )
        context = [
            _line(0, 100 + i * 10, 300, 100 + i * 10, width=0.5) for i in range(5)
        ]
        kinds = classify_linework(pier + glyph + context)
        self.assertEqual(kinds[:4], [KIND_WALL] * 4)
        self.assertEqual(kinds[4:8], [KIND_SYMBOL] * 4)

    def test_symbol_detection_needs_a_closed_group_and_can_be_disabled(self):
        open_square = [
            _line(*a, *b, group="o3:0", width=0.5)
            for a, b in (((0, 0), (10, 0)), ((10, 0), (10, 10)), ((10, 10), (0, 10)))
        ]
        self.assertEqual(classify_linework(open_square), [KIND_THIN] * 3)
        bubble = _square(100, 100, 30, "o7:0", width=0.5)
        self.assertEqual(classify_linework(bubble, symbol_max=0.0), [KIND_THIN] * 4)
        self.assertEqual(classify_linework(bubble, symbol_max=30.0), [KIND_THIN] * 4)
        self.assertEqual(
            classify_linework(bubble, symbol_max=30.001), [KIND_SYMBOL] * 4
        )

    def test_fill_only_shapes_are_walls_unless_symbols(self):
        poche = _closed(
            [(0, 0), (200, 0), (200, 8), (0, 8)],
            "o4:0",
            stroked=False,
            filled=True,
            width=0.0,
        )
        self.assertEqual(classify_linework(poche), [KIND_WALL] * 4)

    def test_open_or_ungrouped_pieces_never_form_symbols(self):
        open_shape = [
            _line(*a, *b, group="o5:0", width=0.5)
            for a, b in (
                ((0, 0), (10, 0)),
                ((10, 0), (10, 10)),
                ((10, 10), (0, 10)),
                ((0, 10), (0, 0)),
            )
        ]
        ungrouped = _square(100, 100, 10, "", width=0.5)
        self.assertEqual(symbol_groups(open_shape + ungrouped), {})
        self.assertEqual(classify_linework(open_shape + ungrouped), [KIND_THIN] * 8)
        bubble = _square(200, 200, 20, "o9:0", width=0.5)
        stray = _line(205, 205, 210, 205, group="o9:0", width=0.5)
        self.assertEqual(
            classify_linework([*bubble, stray]), [KIND_SYMBOL] * 4 + [KIND_THIN]
        )

    def test_the_heavy_threshold_ignores_fills_and_has_a_floor(self):
        self.assertEqual(heavy_width_threshold([]), HEAVY_MIN_WIDTH_PTS)
        fills = [
            _line(0, i, 10, i, width=0.0, stroked=False, filled=True) for i in range(9)
        ]
        strokes = [_line(0, 50 + i, 100, 50 + i, width=2.0) for i in range(3)]
        self.assertEqual(heavy_width_threshold(fills + strokes), 3.0)
        self.assertEqual(heavy_width_threshold(fills), HEAVY_MIN_WIDTH_PTS)

    def test_symbol_groups_report_one_box_per_shape(self):
        segments = (
            _square(100, 100, 30, "o7:0")
            + _square(10, 10, 5, "o9:1")
            + [_line(0, 0, 1, 1)]
        )
        groups = symbol_groups(segments)
        self.assertEqual(
            groups,
            {"o7:0": (100.0, 100.0, 130.0, 130.0), "o9:1": (10.0, 10.0, 15.0, 15.0)},
        )
        self.assertEqual(symbol_groups(segments, symbol_max=0.0), {})

    def test_the_box_of_a_shape_does_not_depend_on_its_first_edge(self):
        edges = [
            _line(*points, closed=True, group="g")
            for points in (
                (20, 30, 5, 30),
                (5, 30, 5, 4),
                (5, 4, 20, 4),
                (20, 4, 20, 30),
            )
        ]
        for first in range(4):
            with self.subTest(first=first):
                segments = [_line(0, 0, 1, 1), *edges[first:], *edges[:first]]
                self.assertEqual(symbol_groups(segments), {"g": (5.0, 4.0, 20.0, 30.0)})

    def test_symbol_boxes(self):
        self.assertTrue(is_symbol_box((0, 0, 30, 30), 48.0))
        self.assertFalse(is_symbol_box((0, 0, 48, 30), 48.0))
        self.assertTrue(is_symbol_box((0, 0, 11.9, 0.5), 48.0))
        self.assertFalse(is_symbol_box((0, 0, 12.0, 2.9), 48.0))
        self.assertTrue(is_symbol_box((0, 0, 12.0, 3.0), 48.0))
        self.assertFalse(is_symbol_box((0, 0, 1, 1), 0.0))
        self.assertTrue(is_symbol_box((30, 30, 0, 0), 48.0))
        self.assertTrue(is_symbol_box((0, 0, 0.5, 0.5), 1.0))

    def test_classification_is_empty_for_no_segments(self):
        self.assertEqual(classify_linework([]), [])


class SuggestedMinWidthTests(unittest.TestCase):
    def page(self, widths):
        segments = []
        for width, count in widths:
            segments.extend(
                _line(
                    0,
                    index * 3.0 + width * 1000,
                    100,
                    index * 3.0 + width * 1000,
                    width=width,
                )
                for index in range(count)
            )
        return segments

    def test_the_lightest_pen_above_the_light_bulk_is_suggested(self):
        segments = self.page([(0.25, 200), (0.5, 80), (1.0199999, 40), (2.0, 30)])
        self.assertEqual(suggested_min_width(segments), 0.5)

    def test_every_pen_above_the_light_bulk_is_kept(self):
        segments = self.page([(1.0, 200), (1.4, 30), (2.0, 30)])
        self.assertEqual(suggested_min_width(segments), 1.4)

    def test_too_few_heavy_lines_steps_down_to_a_lighter_class(self):
        segments = self.page([(0.25, 300), (0.7, 60), (2.0, 5)])
        self.assertEqual(suggested_min_width(segments), 0.7)

    def test_no_suggestion_for_one_width_or_no_widths(self):
        self.assertIsNone(suggested_min_width(self.page([(1.0, 100)])))
        self.assertIsNone(suggested_min_width([_line(0, 0, 10, 0)] * 30))
        self.assertIsNone(suggested_min_width([]))
        self.assertIsNone(suggested_min_width(self.page([(0.25, 300), (2.0, 5)])))

    def test_a_class_is_suggested_at_its_thinnest_member(self):
        segments = self.page([(0.25, 200), (1.016, 20), (1.024, 20)])
        self.assertEqual(suggested_min_width(segments), 1.016)

    def test_heavy_dashed_lines_do_not_become_the_suggestion(self):
        segments = self.page([(0.25, 200), (0.5, 30)])
        segments += [
            _line(0, 900 + i, 100, 900 + i, width=5.0, dash=(4.0, 2.0))
            for i in range(50)
        ]
        self.assertEqual(suggested_min_width(segments), 0.5)

    def test_dashed_and_fill_only_lines_do_not_count(self):
        segments = self.page([(0.25, 200), (2.0, 30)])
        segments += [
            _line(0, 900 + i, 100, 900 + i, width=5.0, dash=(4.0, 2.0))
            for i in range(50)
        ]
        segments += [
            _line(0, 950 + i, 100, 950 + i, width=0.0, stroked=False, filled=True)
            for i in range(50)
        ]
        self.assertEqual(suggested_min_width(segments), 2.0)


def _styled_lines(rows):
    return [_line(x1, y1, x2, y2, width=width) for x1, y1, x2, y2, width in rows]


def _pens(widths_and_lengths, per_line=50.0):
    segments = []
    y = 0.0
    for width, total in widths_and_lengths:
        count = max(1, round(total / per_line))
        for _ in range(count):
            segments.append(_line(0.0, y, total / count, y, width=width))
            y += 2.0
    return segments


class WidthSuggestionTests(unittest.TestCase):
    def test_lines_without_a_usable_pen_never_change_the_suggestion(self):
        page = [_line(0, i * 3, 100, i * 3, width=0.25) for i in range(200)]
        page += [_line(0, 900 + i, 100, 900 + i, width=2.0) for i in range(30)]
        for name, unusable in (
            ("not a number", _line(0, 0, 1e6, 0, width=math.nan)),
            ("endless width", _line(0, 0, 1e6, 0, width=math.inf)),
            ("negative", _line(0, 0, 1e6, 0, width=-1.0)),
            ("endless", _line(0, 0, math.inf, 0, width=0.1)),
            ("point", _line(3, 3, 3, 3, width=0.7)),
            ("no width", _line(0, 0, 1e6, 0)),
            ("fill only", _line(0, 0, 1e6, 0, width=0.1, stroked=False)),
            ("dash array", _line(0, 0, 1e6, 0, width=0.1, dash=(6.0, 3.0))),
        ):
            for segments in ([unusable, *page], [*page, unusable]):
                with self.subTest(name):
                    self.assertEqual(width_suggestion(segments).width, 2.0)

    def test_twenty_heavy_lines_are_enough(self):
        thin = [_line(0, i * 3, 100, i * 3, width=0.25) for i in range(100)]
        for count, reason in ((19, WIDTH_TOO_FEW_HEAVY_LINES), (20, WIDTH_SUGGESTED)):
            with self.subTest(count=count):
                heavy = [
                    _line(0, 900 + i, 100, 900 + i, width=2.0) for i in range(count)
                ]
                self.assertEqual(width_suggestion(thin + heavy).reason, reason)

    def test_lines_shorter_than_a_point_count_as_a_pen(self):
        long = [_line(0, 3 * i, 200, 3 * i, width=0.25) for i in range(20)]
        short = [_line(300, 2 * i, 300.9, 2 * i, width=1.0) for i in range(500)]
        suggestion = width_suggestion(long + short)
        self.assertEqual((suggestion.width, suggestion.reason), (1.0, WIDTH_SUGGESTED))

    def test_widths_that_differ_by_thousandths_are_one_pen(self):
        segments = [
            _line(0, i * 3, 100, i * 3, width=width)
            for i, width in enumerate((0.501, 0.504) * 20)
        ]
        self.assertEqual(width_suggestion(segments).reason, WIDTH_SINGLE_PEN)

    def test_an_s101_like_sheet_keeps_its_walls(self):
        lines = _styled_lines(wall_width_page())
        suggestion = width_suggestion(lines)
        self.assertEqual(suggestion.reason, WIDTH_SUGGESTED)
        self.assertEqual(suggestion.width, WALL_WIDTH)
        self.assertLess(suggestion.width, HEAVY_WIDTH)

    def test_the_suggestion_never_exceeds_the_pens_it_keeps(self):
        rng = NonCryptographicRandom(20261010)
        for page in range(300):
            thin = rng.choice((0.1, 0.18, 0.24, 0.25, 0.3))
            wall = thin * rng.uniform(1.6, 4.0)
            heavy = wall * rng.uniform(1.2, 2.5)
            thin_length = rng.uniform(20000.0, 200000.0)
            wall_length = thin_length * rng.uniform(0.15, 0.8)
            heavy_length = wall_length * rng.uniform(0.0, 1.2)
            pens = [(thin, thin_length), (wall, wall_length)]
            if heavy_length > 0.0:
                pens.append((heavy, heavy_length))
            if rng.random() < _EXTRA_PEN_PROBABILITY:
                pens.append((thin * rng.uniform(1.05, 1.3), thin_length * 0.05))
            suggestion = width_suggestion(_pens(pens))
            with self.subTest(page=page, pens=pens):
                if suggestion.width is not None:
                    self.assertLessEqual(suggestion.width, wall)

    def test_a_single_pen_gets_no_suggestion(self):
        suggestion = width_suggestion(_pens([(0.24, 50000.0)]))
        self.assertEqual(
            (suggestion.width, suggestion.reason), (None, WIDTH_SINGLE_PEN)
        )

    def test_pens_without_a_clear_step_get_no_suggestion(self):
        suggestion = width_suggestion(_pens([(0.5, 30000.0), (0.6, 20000.0)]))
        self.assertEqual(
            (suggestion.width, suggestion.reason), (None, WIDTH_NO_CLEAR_PEN_STEP)
        )

    def test_a_rare_light_pen_gets_no_suggestion(self):
        suggestion = width_suggestion(_pens([(0.25, 3000.0), (0.7, 40000.0)]))
        self.assertEqual(
            (suggestion.width, suggestion.reason), (None, WIDTH_LIGHT_PENS_TOO_RARE)
        )

    def test_a_rare_heavy_pen_gets_no_suggestion(self):
        suggestion = width_suggestion(_pens([(0.25, 60000.0), (2.0, 2000.0)]))
        self.assertEqual(
            (suggestion.width, suggestion.reason), (None, WIDTH_HEAVY_PENS_TOO_RARE)
        )

    def test_a_long_but_tiny_heavy_family_gets_no_suggestion(self):
        suggestion = width_suggestion(_pens([(0.25, 10000.0), (2.0, 8000.0)], 1000.0))
        self.assertEqual(
            (suggestion.width, suggestion.reason), (None, WIDTH_TOO_FEW_HEAVY_LINES)
        )

    def test_no_stroke_widths_get_no_suggestion(self):
        for lines in ([], [_line(0, 0, 10, 0)] * 30):
            suggestion = width_suggestion(lines)
            self.assertEqual(
                (suggestion.width, suggestion.reason), (None, WIDTH_NO_STROKE_WIDTHS)
            )

    def test_s101_walls_are_classified_as_walls(self):
        lines = _styled_lines(wall_width_page())
        kinds = classify_linework(lines)
        by_width = {}
        for line, kind in zip(lines, kinds, strict=False):
            by_width.setdefault(line.width, set()).add(kind)
        self.assertEqual(
            by_width,
            {WALL_WIDTH: {KIND_WALL}, HEAVY_WIDTH: {KIND_WALL}, 0.25: {KIND_THIN}},
        )

    def test_classification_keeps_the_old_threshold_without_a_pen_step(self):
        for width, kind in ((0.5, KIND_THIN), (1.2, KIND_THIN)):
            with self.subTest(width=width):
                kinds = classify_linework(_pens([(width, 50000.0)]))
                self.assertEqual(set(kinds), {kind})

    def test_a_split_classifies_walls_even_when_the_filter_is_withheld(self):
        lines = _pens([(0.25, 10000.0), (0.6, 8000.0)], 1000.0)
        self.assertEqual(width_suggestion(lines).reason, WIDTH_TOO_FEW_HEAVY_LINES)
        kinds = classify_linework(lines)
        self.assertEqual(
            {line.width: kind for line, kind in zip(lines, kinds, strict=False)},
            {0.25: KIND_THIN, 0.6: KIND_WALL},
        )

    def test_curves_above_the_bulk_keep_the_old_threshold(self):
        lines = _styled_lines(wall_width_page())
        swing = _line(100.0, 100.0, 130.0, 130.0, width=WALL_WIDTH, curve=True)
        heavy_arc = _line(100.0, 140.0, 130.0, 170.0, width=3.0, curve=True)
        kinds = classify_linework([*lines, swing, heavy_arc])
        self.assertEqual(kinds[-2:], [KIND_THIN, KIND_WALL])
        self.assertEqual(kinds[: len(lines)], classify_linework(lines))

    def test_the_legacy_helper_returns_the_same_width(self):
        lines = _styled_lines(wall_width_page())
        self.assertEqual(suggested_min_width(lines), width_suggestion(lines).width)


class SegmentGridTests(unittest.TestCase):
    def test_box_queries_return_every_overlapping_segment_once(self):
        rng = NonCryptographicRandom(3)
        segments = []
        for _ in range(2000):
            x, y = rng.uniform(0, 1000), rng.uniform(0, 1000)
            segments.append((x, y, x + rng.uniform(-40, 40), y + rng.uniform(-40, 40)))
        segments.append((-50.0, -50.0, 1050.0, 1050.0))
        grid = SegmentGrid(segments)
        for _ in range(200):
            left, top = rng.uniform(-60, 1000), rng.uniform(-60, 1000)
            box = (left, top, left + rng.uniform(0, 80), top + rng.uniform(0, 80))
            expected = [
                index
                for index, (x1, y1, x2, y2) in enumerate(segments)
                if min(x1, x2) <= box[2]
                and max(x1, x2) >= box[0]
                and min(y1, y2) <= box[3]
                and max(y1, y2) >= box[1]
            ]
            found = grid.query(*box)
            self.assertEqual(found, sorted(set(found)))
            self.assertTrue(set(expected) <= set(found))
            self.assertLess(len(found), len(segments) / 4)
            for index in found:
                self.assertEqual(grid.segment(index), segments[index])

    def test_segments_spanning_many_cells_are_still_found(self):
        rng = NonCryptographicRandom(5)
        segments = [
            (x, y, x + 1.0, y)
            for x, y in (
                (rng.uniform(0, 1000), rng.uniform(0, 1000)) for _ in range(5000)
            )
        ]
        segments.insert(0, (0.0, 0.0, 1000.0, 1000.0))
        grid = SegmentGrid(segments)

        self.assertIn(0, grid.query(400.0, 400.0, 401.0, 401.0))
        self.assertEqual(len(grid.query(-1.0, -1.0, 1001.0, 1001.0)), 5001)
        for point in ((600.0, 590.0), (250.0, 262.0), (900.0, 880.0)):
            nearest = min(
                point_segment_distance(*point, *segment) for segment in segments
            )
            self.assertAlmostEqual(grid.distance(point, 20.0), nearest, places=9)

    def test_point_distance_to_a_degenerate_segment(self):

        self.assertEqual(point_segment_distance(3.0, 4.0, 0.0, 0.0, 0.0, 0.0), 5.0)
        self.assertEqual(point_segment_distance(5.0, 7.0, 2.0, 3.0, 2.0, 3.0), 5.0)
        self.assertEqual(point_segment_distance(5.0, 1.0, 0.0, 0.0, 10.0, 0.0), 1.0)

    def test_nearest_distance(self):
        grid = SegmentGrid([(0.0, 0.0, 10.0, 0.0), (20.0, 0.0, 20.0, 10.0)])
        self.assertAlmostEqual(grid.distance((5.0, 3.0), 10.0), 3.0)
        self.assertAlmostEqual(grid.distance((25.0, 5.0), 10.0), 5.0)
        self.assertAlmostEqual(grid.distance((-3.0, 4.0), 10.0), 5.0)
        self.assertEqual(grid.distance((100.0, 100.0), 10.0), math.inf)
        self.assertEqual(SegmentGrid([]).distance((0.0, 0.0), 10.0), math.inf)
        self.assertEqual(SegmentGrid([]).query(0, 0, 1, 1), [])


class UncoveredRunTests(unittest.TestCase):
    def test_a_ring_crossing_an_opening_reports_one_run(self):
        walls = [
            (0.0, 0.0, 40.0, 0.0),
            (76.0, 0.0, 200.0, 0.0),
            (200.0, 0.0, 200.0, 100.0),
            (200.0, 100.0, 0.0, 100.0),
            (0.0, 100.0, 0.0, 0.0),
        ]
        ring = ((0.0, 0.0), (200.0, 0.0), (200.0, 100.0), (0.0, 100.0))
        grid = SegmentGrid(walls)
        (run,) = uncovered_runs(ring, grid, tolerance=1.0, max_chord=48.0)
        self.assertLessEqual(grid.distance(run[0], 1.0), 1.0)
        self.assertLessEqual(grid.distance(run[1], 1.0), 1.0)
        start, end = sorted((run[0], run[1]))
        self.assertAlmostEqual(start[0], 40.0, delta=1.5)
        self.assertAlmostEqual(end[0], 76.0, delta=1.5)
        self.assertAlmostEqual(start[1], 0.0)

    def test_a_run_starts_and_ends_at_the_last_covered_half_tolerance_steps(self):
        walls = [
            (0.0, 0.0, 40.4, 0.0),
            (59.6, 0.0, 100.0, 0.0),
            (100.0, 0.0, 0.0, 100.0),
            (0.0, 100.0, 0.0, 0.0),
        ]
        triangle = ((0.0, 0.0), (100.0, 0.0), (0.0, 100.0))
        self.assertEqual(
            uncovered_runs(triangle, SegmentGrid(walls), 1.0, 48.0),
            [((41.0, 0.0), (59.0, 0.0), 18.0)],
        )
        self.assertEqual(
            uncovered_runs(triangle[:2], SegmentGrid(walls), 1.0, 48.0), []
        )

    def test_fully_covered_rings_and_rings_with_nothing_near_give_no_runs(self):
        walls = [
            (0.0, 0.0, 10.0, 0.0),
            (10.0, 0.0, 10.0, 10.0),
            (10.0, 10.0, 0.0, 10.0),
            (0.0, 10.0, 0.0, 0.0),
        ]
        ring = ((0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0))
        self.assertEqual(uncovered_runs(ring, SegmentGrid(walls), 1.0, 48.0), [])
        self.assertEqual(uncovered_runs(ring, SegmentGrid([]), 1.0, 48.0), [])
        self.assertEqual(uncovered_runs(ring[:2], SegmentGrid([]), 1.0, 48.0), [])
        self.assertEqual(uncovered_runs(ring, SegmentGrid([]), 0.0, 48.0), [])

    def test_runs_no_longer_than_twice_the_tolerance_are_noise(self):
        walls = [
            (0.0, 0.0, 40.0, 0.0),
            (43.0, 0.0, 200.0, 0.0),
            (200.0, 0.0, 200.0, 100.0),
            (200.0, 100.0, 0.0, 100.0),
            (0.0, 100.0, 0.0, 0.0),
        ]
        ring = ((0.0, 0.0), (200.0, 0.0), (200.0, 100.0), (0.0, 100.0))
        self.assertEqual(uncovered_runs(ring, SegmentGrid(walls), 1.0, 48.0), [])
        wider = [(0.0, 0.0, 40.0, 0.0), (45.0, 0.0, 200.0, 0.0), *walls[2:]]
        self.assertEqual(len(uncovered_runs(ring, SegmentGrid(wider), 1.0, 48.0)), 1)
        coarse = [(0.0, 0.0, 40.0, 0.0), (47.5, 0.0, 200.0, 0.0), *walls[2:]]
        self.assertEqual(uncovered_runs(ring, SegmentGrid(coarse), 2.0, 48.0), [])

    def test_runs_longer_than_the_closing_distance_are_dropped(self):
        walls = [
            (0.0, 0.0, 40.0, 0.0),
            (140.0, 0.0, 200.0, 0.0),
            (200.0, 0.0, 200.0, 100.0),
            (200.0, 100.0, 0.0, 100.0),
            (0.0, 100.0, 0.0, 0.0),
        ]
        ring = ((0.0, 0.0), (200.0, 0.0), (200.0, 100.0), (0.0, 100.0))
        self.assertEqual(uncovered_runs(ring, SegmentGrid(walls), 1.0, 48.0), [])
        self.assertEqual(len(uncovered_runs(ring, SegmentGrid(walls), 1.0, 101.0)), 1)

    def test_a_run_that_wraps_past_the_first_vertex_is_joined(self):
        walls = [
            (20.0, 0.0, 200.0, 0.0),
            (200.0, 0.0, 200.0, 100.0),
            (200.0, 100.0, 0.0, 100.0),
            (0.0, 100.0, 0.0, 20.0),
        ]
        ring = ((0.0, 0.0), (200.0, 0.0), (200.0, 100.0), (0.0, 100.0))
        (run,) = uncovered_runs(ring, SegmentGrid(walls), 1.0, 48.0)
        ends = sorted((run[0], run[1]))
        self.assertAlmostEqual(ends[0][0], 0.0, delta=1.5)
        self.assertAlmostEqual(ends[0][1], 20.0, delta=1.5)
        self.assertAlmostEqual(ends[1][0], 20.0, delta=1.5)
        self.assertAlmostEqual(ends[1][1], 0.0, delta=1.5)


def _hairline_page(thin_width, with_frames=True):
    page = wall_width_page()
    if not with_frames:
        page = [line for line in page if line[4] != HEAVY_WIDTH]
    return [
        LineSegment(x1, y1, x2, y2, thin_width if width == THIN_WIDTH else width)
        for x1, y1, x2, y2, width in page
    ]


class HairlinePenTests(unittest.TestCase):
    def test_a_hairline_bulk_suggests_what_a_light_bulk_suggests(self):
        for with_frames in (True, False):
            light = width_suggestion(_hairline_page(THIN_WIDTH, with_frames))
            hairline = width_suggestion(_hairline_page(0.0, with_frames))
            with self.subTest(with_frames=with_frames):
                self.assertEqual(hairline, light)
        self.assertEqual(width_suggestion(_hairline_page(0.0)).width, WALL_WIDTH)

    def test_walls_above_a_hairline_bulk_stay_walls(self):
        segments = _hairline_page(0.0)
        kinds = classify_linework(segments, 0.0)
        by_width = {}
        for segment, kind in zip(segments, kinds, strict=False):
            by_width.setdefault(segment.width, set()).add(kind)
        self.assertEqual(
            by_width,
            {0.0: {KIND_THIN}, WALL_WIDTH: {KIND_WALL}, HEAVY_WIDTH: {KIND_WALL}},
        )

    def test_hairlines_alone_are_a_single_pen(self):
        segments = [
            LineSegment(0.0, index * 3.0, 50.0, index * 3.0, 0.0) for index in range(30)
        ]
        self.assertEqual(width_suggestion(segments).reason, WIDTH_SINGLE_PEN)
        self.assertEqual(set(classify_linework(segments, 0.0)), {KIND_THIN})


if __name__ == "__main__":
    unittest.main()
