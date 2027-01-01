import contextlib
import dataclasses
import itertools
import math
import os
import re
import tempfile
import threading
import time
import types
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar
from unittest import mock

from ost_visualizer.application.dtos.ai_changeset_write_dtos import AppliedChangeset
from ost_visualizer.application.dtos.ai_takeoff_dtos import (
    AiTakeoffRequestError,
    ElementOptions,
    PageSnapshot,
    RegionSearchOptions,
)
from ost_visualizer.application.dtos.pdf_metadata_dtos import (
    PdfPageInfoDto,
    PdfPathStyleDto,
    PdfTextRunDto,
    PdfVectorSegmentDto,
)
from ost_visualizer.application.services import (
    ai_takeoff_proposal_service as module,
    ai_takeoff_tokens,
)
from ost_visualizer.application.services.ai_changeset_store import (
    AiChangesetProposals,
    AiChangesetStore,
)
from ost_visualizer.application.services.ai_takeoff_proposal_service import (
    DASHED_MATCH_SHARE,
    LEAK_GAP_MAX_IN,
    MAX_CACHED_REGIONS,
    MAX_GAP_CLOSE_IN,
    MAX_REGIONS_RETURNED,
    AiTakeoffProposalService,
    RasterResult,
    _RegionRecord,
    _sealed_openings,
)
from ost_visualizer.application.services.ai_takeoff_tokens import (
    ProjectDataTokenReader,
)
from ost_visualizer.application.utils.non_cryptographic_random import (
    NonCryptographicRandom,
)
from ost_visualizer.domain.entities.ai_changeset import (
    ASSUMPTION_ACCEPTED,
    DATABASE_UNRESOLVED_MESSAGE,
    ERROR_ASSUMPTION_UNRESOLVED,
    IMPACT_HIGH,
    IMPACT_NORMAL,
    STATUS_APPLYING,
    STATUS_PENDING_APPROVAL,
    ChangesetError,
    apply_block_for,
    apply_blocked_reason,
)
from ost_visualizer.domain.entities.database_descriptor import (
    DatabaseDescriptor,
    SqlServerDatabaseLocation,
)
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.domain.entities.page import Page
from ost_visualizer.domain.services import (
    ai_dashed_outline as dashed_module,
    ai_planar_regions as planar_module,
)
from ost_visualizer.domain.services.ai_dashed_outline import (
    DashedAnalysisTimeout,
    DashedBoundary,
    style_key,
)
from ost_visualizer.domain.services.ai_linework import (
    KIND_DASHED,
    KIND_SYMBOL,
    KIND_THIN,
    KIND_WALL,
    LineSegment,
    SegmentGrid,
)
from ost_visualizer.domain.services.ai_planar_regions import (
    PlanarRegion,
    RegionGap,
    RegionSearchTimeout,
    RegionTooComplex,
)
from ost_visualizer.shared.texts import (
    AI_TAKEOFF_PROPOSAL_SERVICE_LABEL_DASHED_OUTLINE_IGNORED,
    AI_TAKEOFF_PROPOSAL_SERVICE_LABEL_GAP_IN,
    AI_TAKEOFF_PROPOSAL_SERVICE_LABEL_HOLES_LEFT_OUT,
    AI_TAKEOFF_PROPOSAL_SERVICE_LABEL_IN_OPENING_NOT_CLOSED,
    AI_TAKEOFF_PROPOSAL_SERVICE_LABEL_LEAK_CHECK_SKIPPED,
    AI_TAKEOFF_PROPOSAL_SERVICE_LABEL_MORE_OPENINGS_NOT_CLOSED,
    AI_TAKEOFF_PROPOSAL_SERVICE_LABEL_NO_WALL_WIDTH_FILTER,
    AI_TAKEOFF_PROPOSAL_SERVICE_LABEL_ONE_HOLE_LEFT_OUT,
    AI_TAKEOFF_PROPOSAL_SERVICE_LABEL_ONE_MORE_OPENING_NOT_CLOSED,
    AI_TAKEOFF_PROPOSAL_SERVICE_LABEL_PAGE_SCALE,
    AI_TAKEOFF_PROPOSAL_SERVICE_LABEL_PITS_AND_COLUMNS_NOT_LEFT_OUT,
    AI_TAKEOFF_PROPOSAL_SERVICE_LABEL_SLAB_THICKNESS,
    AI_TAKEOFF_PROPOSAL_SERVICE_LABEL_UP_TO_IN,
    AI_TAKEOFF_PROPOSAL_SERVICE_MESSAGE_NO_STROKE_WIDTH_STANDS_CLEARLY_ABOVE,
    AI_TAKEOFF_PROPOSAL_SERVICE_MESSAGE_ONE_TRACED_HOLE_CROSSED_THE_OUTLINE,
    AI_TAKEOFF_PROPOSAL_SERVICE_MESSAGE_SCALE_PROPOSED_BY_THE_AI_FROM,
    AI_TAKEOFF_PROPOSAL_SERVICE_MESSAGE_THE_FILL_MAY_HAVE_CLOSED_OPENINGS,
    AI_TAKEOFF_PROPOSAL_SERVICE_MESSAGE_THE_OUTLINE_WAS_CLOSED_ACROSS_A,
    AI_TAKEOFF_PROPOSAL_SERVICE_MESSAGE_THE_REGION_RUNS_THROUGH_A,
    AI_TAKEOFF_PROPOSAL_SERVICE_MESSAGE_THE_REGION_RUNS_THROUGH_MORE,
    AI_TAKEOFF_PROPOSAL_SERVICE_MESSAGE_THE_REGION_RUNS_THROUGH_ONE_MORE,
    AI_TAKEOFF_PROPOSAL_SERVICE_MESSAGE_THE_SEED_IS_INSIDE_A_CLOSED,
    AI_TAKEOFF_PROPOSAL_SERVICE_MESSAGE_THE_SLAB_THICKNESS_WAS_NOT_GIVEN,
    AI_TAKEOFF_PROPOSAL_SERVICE_MESSAGE_THE_TOP_ELEVATION_WAS_NOT_GIVEN,
    AI_TAKEOFF_PROPOSAL_SERVICE_MESSAGE_THESE_OUTLINES_WERE_NOT_CHECKED,
    AI_TAKEOFF_PROPOSAL_SERVICE_MESSAGE_TRACED_HOLES_CROSSED_THE_OUTLINE,
)
from tests.application.services.test_ai_takeoff_read_service import (
    ACCESS_PATH,
    ServiceTestCase,
)
from tests.helpers import ai_mat_outline as mat, skips
from tests.helpers.ai_wall_width_page import THIN_WIDTH, WALL_WIDTH, wall_width_page

_EXPECTED_GAP_COUNT = 2
_LATE_TIMEOUT_CALL = 2
_AXIS_EPSILON = 1e-6
_MATCHING_RADIUS = 20.0
_DEADLINE_ARG_INDEX = 4


PRESETS = [
    (0.125, 12.0, '1/8" = 1\' 0"'),
    (0.25, 12.0, '1/4" = 1\' 0"'),
]
PAGE_HEIGHT = 792.0
K = 12.0 / 18.0


def _registry_unavailable() -> LookupError:
    return LookupError("registry unavailable")


def _too_many() -> RegionTooComplex:
    return RegionTooComplex("too many")


def _raw(x1, y1, x2, y2):
    return PdfVectorSegmentDto(x1, PAGE_HEIGHT - y1, x2, PAGE_HEIGHT - y2)


def _rect(x1, y1, x2, y2):
    return [
        _raw(x1, y1, x2, y1),
        _raw(x2, y1, x2, y2),
        _raw(x2, y2, x1, y2),
        _raw(x1, y2, x1, y1),
    ]


class ProposalTestCase(ServiceTestCase):
    def setUp(self):
        super().setUp()
        self.raster_calls = []
        self.raster_result = None
        self.requested = []
        self.store = AiChangesetStore(clock=lambda: 50.0)
        self.proposals = AiChangesetProposals(self.store)
        self.service_m1b = AiTakeoffProposalService(
            read_service=self.service,
            proposals=self.proposals,
            presets=PRESETS,
            raster_fill=self._raster,
            level_uids=lambda: {"L1"},
        )

    def _raster(self, segments, bbox, seed, pen_width_pts):
        self.raster_calls.append((bbox, seed, pen_width_pts))
        return self.raster_result

    def snapshot(self, uid="p1"):
        return self.service.page_snapshot(uid)

    def assert_error(self, code, call):
        with self.assertRaises(AiTakeoffRequestError) as raised:
            call()
        self.assertEqual(raised.exception.code, code)
        return raised.exception


class RegionHelperTests(unittest.TestCase):
    def test_an_opening_end_continues_a_wall_within_fifteen_degrees(self):

        wall = SegmentGrid([(0.0, 0.0, 10.0, 0.0)])
        end = (10.0, 0.0)

        def toward(degrees, length=5.0):
            radians = math.radians(degrees)
            return (
                end[0] + length * math.cos(radians),
                end[1] + length * math.sin(radians),
            )

        continues = module._continues_a_line
        self.assertTrue(continues(end, toward(0.0), wall))
        self.assertTrue(continues(end, toward(14.0), wall))
        self.assertTrue(continues(end, toward(-14.0), wall))
        self.assertFalse(continues(end, toward(16.0), wall))
        self.assertFalse(continues(end, toward(90.0), wall))
        self.assertTrue(continues(end, (end[0] - 5.0, 0.0), wall))
        self.assertFalse(continues(end, end, wall))

    def test_an_opening_end_continues_a_diagonal_wall_only_along_its_direction(self):

        wall = SegmentGrid([(0.0, 0.0, 10.0, 10.0)])
        continues = module._continues_a_line
        self.assertTrue(continues((10.0, 10.0), (20.0, 20.0), wall))
        self.assertTrue(continues((10.0, 10.0), (14.0, 14.5), wall))
        self.assertFalse(continues((10.0, 10.0), (20.0, 0.0), wall))
        self.assertFalse(continues((10.0, 10.0), (0.0, 20.0), wall))
        self.assertTrue(continues((0.0, 0.0), (-5.0, -5.0), wall))

    def test_an_opening_end_must_touch_the_wall_it_continues(self):

        wall = SegmentGrid([(0.0, 0.0, 10.0, 0.0)])
        continues = module._continues_a_line
        self.assertTrue(continues((10.0, 0.5), (20.0, 0.5), wall))
        self.assertFalse(continues((10.0, 0.6), (20.0, 0.6), wall))
        self.assertFalse(continues((10.0, -0.6), (20.0, -0.6), wall))
        self.assertFalse(continues((0.0, 0.0), (5.0, 0.0), SegmentGrid([])))
        crossing = SegmentGrid([(10.0, -5.0, 10.0, 5.0), (0.0, 0.0, 10.0, 0.0)])
        self.assertTrue(continues((10.0, 0.0), (20.0, 0.0), crossing))
        across = SegmentGrid([(10.0, -5.0, 10.0, 5.0)])
        self.assertFalse(continues((10.0, 0.0), (20.0, 0.0), across))
        dot = SegmentGrid([(3.0, 0.0, 3.0, 0.0)])
        self.assertFalse(continues((3.0, 0.0), (9.0, 0.0), dot))

    def test_snapping_prefers_the_end_nearest_the_seed_then_the_one_nearest_the_point(
        self,
    ):

        snap = module._snap_to_linework
        grid = SegmentGrid([(0.0, 0.0, 4.0, 0.0), (0.0, 1.0, 4.0, 1.0)])
        self.assertEqual(snap((0.0, 0.4), grid, 1.0, (0.0, 50.0)), (0.0, 1.0))
        self.assertEqual(snap((0.0, 0.4), grid, 1.0, (0.0, -50.0)), (0.0, 0.0))
        self.assertEqual(snap((0.0, 0.4), grid, 1.0, (0.0, 0.5)), (0.0, 0.0))
        self.assertEqual(snap((0.0, 0.6), grid, 1.0, (0.0, 0.5)), (0.0, 1.0))
        self.assertIsNone(snap((2.0, 0.0), grid, 1.0, (0.0, 0.0)))
        self.assertEqual(snap((1.0, 0.0), grid, 1.0, (9.0, 9.0)), (0.0, 0.0))
        self.assertEqual(snap((0.9, 0.0), grid, 0.9, (9.0, 9.0)), (0.0, 0.0))
        self.assertIsNone(snap((0.91, 0.0), grid, 0.9, (9.0, 9.0)))
        self.assertIsNone(snap((0.0, 0.0), SegmentGrid([]), 1.0, (0.0, 0.0)))

    def test_a_line_touches_a_box_unless_it_lies_wholly_outside_one_side(self):

        def line(x1, y1, x2, y2):
            return SimpleNamespace(x1=x1, y1=y1, x2=x2, y2=y2)

        box = (10.0, 20.0, 30.0, 40.0)
        touches = module._touches_box
        self.assertTrue(touches(line(0, 25, 10, 25), box))
        self.assertTrue(touches(line(30, 25, 50, 25), box))
        self.assertTrue(touches(line(15, 0, 15, 20), box))
        self.assertTrue(touches(line(15, 40, 15, 60), box))
        self.assertTrue(touches(line(50, 25, 0, 25), box))
        self.assertTrue(touches(line(12, 22, 14, 24), box))
        self.assertTrue(touches(line(0, 0, 50, 50), box))
        self.assertFalse(touches(line(0, 25, 9.9, 25), box))
        self.assertFalse(touches(line(30.1, 25, 50, 25), box))
        self.assertFalse(touches(line(15, 0, 15, 19.9), box))
        self.assertFalse(touches(line(15, 40.1, 15, 60), box))

    def filter_lines(self, specs, pieces=frozenset(), **filter_options):

        lines, kinds = [], []
        for index, (kind, extra) in enumerate(specs):
            lines.append(
                LineSegment(
                    float(index),
                    0.0,
                    float(index) + 1.0,
                    0.0,
                    group=f"g{index:d}",
                    **extra,
                )
            )
            kinds.append(kind)
        options = {
            "max_gap_in": 36.0,
            "min_width": None,
            "exclude_dashed": False,
            "exclude_thin_curves": False,
            "colors": None,
            "min_area_sf": 0.0,
            "symbol_max_pts": 0.0,
        }
        options.update(filter_options)
        symbols = {line.group: (0.0, 0.0, 1.0, 1.0) for line in lines}
        return module._filter_linework(
            lines, kinds, symbols, module._RegionFilters(**options), set(pieces)
        )

    def test_linework_is_filtered_in_the_documented_order_and_counted(self):

        specs = [
            (KIND_SYMBOL, {}),
            (KIND_SYMBOL, {}),
            (KIND_DASHED, {"dash": (3.0, 3.0)}),
            (KIND_THIN, {"curve": True, "width": 0.1}),
            (KIND_WALL, {"width": 0.3, "color": "#111111"}),
            (KIND_WALL, {"width": 2.0, "color": "#222222"}),
            (KIND_WALL, {"width": 2.0, "color": "#111111"}),
        ]
        kept, excluded, boxes = self.filter_lines(
            specs,
            exclude_dashed=True,
            exclude_thin_curves=True,
            min_width=1.0,
            colors=("#111111",),
        )
        self.assertEqual(
            excluded, {"dashed": 1, "thin_curve": 1, "thin": 1, "color": 1, "symbol": 2}
        )
        self.assertEqual(kept, [(6.0, 0.0, 7.0, 0.0)])
        self.assertEqual(boxes, [(0.0, 0.0, 1.0, 1.0)] * 2)

    def test_nothing_is_dropped_without_filters_and_unstroked_fills_ignore_the_width(
        self,
    ):

        specs = [
            (KIND_WALL, {"width": 0.1}),
            (KIND_THIN, {"width": None, "stroked": False, "filled": True}),
            (KIND_WALL, {"width": None}),
        ]
        kept, excluded, boxes = self.filter_lines(specs)
        self.assertEqual(len(kept), 3)
        self.assertEqual(sum(excluded.values()), 0)
        self.assertEqual(boxes, [])
        kept, excluded, _boxes = self.filter_lines(specs, min_width=1.0)
        self.assertEqual((len(kept), excluded["thin"]), (1, 2))
        kept, _excluded, _boxes = self.filter_lines(
            [(KIND_WALL, {"width": 1.0})], min_width=1.0
        )
        self.assertEqual(len(kept), 1)

    def test_a_suggested_minimum_width_never_drops_dashed_pieces(self):

        specs = [(KIND_DASHED, {"width": 0.1, "dash": (3.0, 3.0)})]
        kept, excluded, _boxes = self.filter_lines(specs, min_width=1.0)
        self.assertEqual((len(kept), excluded["thin"]), (0, 1))
        kept, excluded, _boxes = self.filter_lines(
            specs, min_width=1.0, min_width_source=module.MIN_WIDTH_SUGGESTED
        )
        self.assertEqual((len(kept), excluded["thin"]), (1, 0))

    def test_boundary_kinds_keep_only_the_chosen_kinds_and_count_the_rest_as_kind(self):

        specs = [
            (KIND_WALL, {"width": 2.0}),
            (KIND_THIN, {"width": 0.1}),
            (KIND_DASHED, {"width": 0.1}),
            (KIND_SYMBOL, {}),
        ]
        kept, excluded, boxes = self.filter_lines(specs, boundary_kinds=(KIND_WALL,))
        self.assertEqual(len(kept), 1)
        self.assertEqual(
            excluded,
            {
                "dashed": 0,
                "thin_curve": 0,
                "thin": 0,
                "color": 0,
                "symbol": 1,
                "kind": 2,
            },
        )
        self.assertEqual(len(boxes), 1)

    def test_dashed_pieces_follow_the_boundary_kinds_and_the_skipped_analysis(self):

        lines = [
            LineSegment(0.0, 0.0, 1.0, 0.0, width=0.1),
            LineSegment(1.0, 0.0, 2.0, 0.0, width=0.1),
        ]
        kinds = [KIND_THIN, KIND_THIN]
        filters = module._RegionFilters(
            36.0,
            None,
            False,
            False,
            None,
            0.0,
            0.0,
            boundary_kinds=(KIND_DASHED, KIND_WALL),
        )
        kept, excluded, _boxes = module._filter_linework(lines, kinds, {}, filters, {0})
        self.assertEqual((kept, excluded["kind"]), ([(0.0, 0.0, 1.0, 0.0)], 1))
        kept, excluded, _boxes = module._filter_linework(
            lines, kinds, {}, filters, {0}, True
        )
        self.assertEqual((kept, excluded["kind"]), ([], 2))

    def test_a_colored_boundary_keeps_only_bridges_between_kept_pieces(self):

        lines = [
            LineSegment(0.0, 0.0, 1.0, 0.0, color="#111111"),
            LineSegment(2.0, 0.0, 3.0, 0.0, color="#111111"),
            LineSegment(4.0, 0.0, 5.0, 0.0, color="#999999"),
        ]
        boundary = DashedBoundary(
            {0: 1.0, 1: 1.0, 2: 1.0},
            ((1.0, 0.0, 2.0, 0.0), (3.0, 0.0, 4.0, 0.0), (5.0, 0.0, 9.0, 0.0)),
            (style_key(lines[0]),) * 3,
        )
        self.assertIs(module._colored(lines, boundary, None), boundary)
        colored = module._colored(lines, boundary, ("#111111",))
        self.assertEqual(colored.pieces, {0: 1.0, 1: 1.0})
        self.assertEqual(colored.bridges, ((1.0, 0.0, 2.0, 0.0),))

    def test_a_dashed_outline_is_ignored_only_when_it_matches_within_half_a_percent(
        self,
    ):

        def square(side):
            return [(0.0, 0.0), (side, 0.0), (side, side), (0.0, side)]

        outline = SimpleNamespace(outer=square(100.0))
        ignored = module._ignored_outline_sf
        self.assertIsNone(ignored(None, square(10.0), 1.0))
        self.assertIsNone(ignored(outline, square(100.0), 1.0))
        self.assertIsNone(ignored(outline, square(100.2), 1.0))
        self.assertAlmostEqual(ignored(outline, square(101.0), 1.0), 10000.0 / 144.0)
        self.assertAlmostEqual(ignored(outline, square(90.0), 2.0), 10000.0 * 4 / 144.0)

    def test_a_dashed_outline_is_found_around_the_seed_only(self):

        sides = (
            (0.0, 0.0, 40.0, 0.0),
            (40.0, 0.0, 40.0, 40.0),
            (40.0, 40.0, 0.0, 40.0),
            (0.0, 40.0, 0.0, 0.0),
        )
        dashes = [LineSegment(*side, dash=(3.0, 3.0)) for side in sides]
        boundary = DashedBoundary({0: 1.0, 1: 1.0, 2: 1.0, 3: 1.0}, ())
        outline = module._dashed_outline(dashes, boundary, (20.0, 20.0))
        self.assertIsNotNone(outline)
        self.assertAlmostEqual(abs(planar_module.ring_area(outline.outer)), 1600.0)
        self.assertIsNone(module._dashed_outline(dashes, boundary, (60.0, 20.0)))
        self.assertIsNone(module._dashed_outline(dashes, boundary, (40.0, 20.0)))
        self.assertIsNone(module._dashed_outline(dashes, boundary, (20.0, 0.0)))


class GapMatchingTests(unittest.TestCase):
    @staticmethod
    def gap(p1, p2):

        return RegionGap(p1, p2, math.dist(p1, p2))

    def test_a_candidate_matches_a_gap_when_both_ends_are_within_reach_in_either_order(
        self,
    ):
        gap = self.gap((0.0, 0.0), (10.0, 0.0))
        same = module._same_gap
        self.assertTrue(same(gap, (0.0, 0.0, 10.0, 0.0), 0.5))
        self.assertTrue(same(gap, (10.0, 0.0, 0.0, 0.0), 0.5))
        self.assertTrue(same(gap, (0.5, 0.0, 10.0, 0.5), 0.5))
        self.assertTrue(same(gap, (10.0, 0.5, 0.5, 0.0), 0.5))
        self.assertFalse(same(gap, (0.6, 0.0, 10.0, 0.0), 0.5))
        self.assertFalse(same(gap, (0.0, 0.0, 10.6, 0.0), 0.5))
        self.assertFalse(same(gap, (10.6, 0.0, 0.0, 0.0), 0.5))
        self.assertFalse(same(gap, (10.0, 0.0, 0.6, 0.0), 0.5))
        self.assertFalse(same(gap, (0.0, 0.0, 0.0, 0.0), 0.5))
        self.assertFalse(same(gap, (10.0, 0.0, 10.0, 0.0), 0.5))
        self.assertFalse(same(gap, (0.0, 5.0, 10.0, 5.0), 0.5))

    def test_a_gap_key_ignores_the_order_of_its_ends(self):
        forward = self.gap((0.0, 0.0), (10.0, 0.0))
        backward = self.gap((10.0, 0.0), (0.0, 0.0))
        self.assertEqual(module._gap_key(forward), ((0.0, 0.0), (10.0, 0.0)))
        self.assertEqual(module._gap_key(forward), module._gap_key(backward))

    def test_the_area_beyond_a_gap_sums_the_regions_joined_by_shared_gaps(self):

        def region(area, *gaps):
            return PlanarRegion([], (), area, tuple(gaps))

        door = self.gap((0.0, 0.0), (1.0, 0.0))
        hall = self.gap((5.0, 0.0), (6.0, 0.0))
        window = self.gap((9.0, 0.0), (9.0, 1.0))
        face = region(100.0, door, window)
        room = region(30.0, door, hall)
        corridor = region(50.0, hall)
        closet = region(7.0, window)
        beyond = module._areas_beyond([face, room, corridor, closet], face)
        self.assertEqual(
            beyond,
            {
                module._gap_key(door): 80.0,
                module._gap_key(hall): 80.0,
                module._gap_key(window): 7.0,
            },
        )
        self.assertEqual(module._areas_beyond([face], face), {})
        lone = region(12.0, door)
        self.assertEqual(
            module._areas_beyond([face, lone], face), {module._gap_key(door): 12.0}
        )
        two_sided = region(12.0, door)
        other_side = region(40.0, door)
        self.assertEqual(
            module._areas_beyond([face, two_sided, other_side], face),
            {module._gap_key(door): 52.0},
        )


class ScaleProposalTests(ProposalTestCase):
    def test_a_measured_distance_matching_a_preset_proposes_it(self):
        result = self.service_m1b.propose_scale(
            "p1", [100, 100], [460, 100], real_in=479.0
        )
        data = result["data"]
        self.assertEqual(data["kind"], "scale")
        self.assertEqual(data["scale"]["sf1_sf2"], [0.125, 12.0])
        self.assertAlmostEqual(
            data["scale"]["error_pct"], abs(4 / 3 - 479 / 360) / (479 / 360) * 100
        )
        (assumption,) = data["assumptions"]
        self.assertEqual(
            (assumption["subject"], assumption["impact"]), ("scale", IMPACT_HIGH)
        )
        self.assertEqual(data["blocking_assumption_ids"], ["a1"])

    def test_a_distance_far_from_any_preset_proposes_a_custom_scale(self):
        data = self.service_m1b.propose_scale("p1", [0, 0], [100, 0], real_in=1000.0)[
            "data"
        ]
        self.assertEqual(data["scale"]["sf1_sf2"], [1.0, 720.0])
        self.assertAlmostEqual(data["scale"]["error_pct"], 0.0)

    def test_a_named_preset_with_a_check_distance(self):
        data = self.service_m1b.propose_scale(
            "p1", [0, 0], [72, 0], preset='1/4" = 1\' 0"', real_in=48.0
        )["data"]
        self.assertEqual(data["scale"]["sf1_sf2"], [0.25, 12.0])
        self.assertAlmostEqual(data["scale"]["error_pct"], 0.0)

    def dimension_text(self, text, x=300.0, y=90.0):
        self.pdf.runs = [
            PdfTextRunDto(
                text,
                left=x,
                top=PAGE_HEIGHT - y,
                right=x + 30,
                bottom=PAGE_HEIGHT - y - 8,
            )
        ]

    def test_a_preset_is_checked_against_a_nearby_dimension(self):
        self.dimension_text("24'-0\"")
        data = self.service_m1b.propose_scale(
            "p1", [100, 100], [532, 100], preset='1/4" = 1\' 0"'
        )["data"]
        check = data["scale"]["dimension_check"]
        self.assertEqual(
            (check["real_in"], check["error_pct"], check["agrees"]), (288.0, 0.0, True)
        )
        self.assertEqual(
            check["text"], {"value": "24'-0\"", "untrusted": True, "truncated": False}
        )
        self.assertNotIn("dimension", data["assumptions"][0]["reason"]["value"])

    def test_a_disagreeing_dimension_is_reported_in_the_assumption(self):
        self.dimension_text("30'-0\"")
        data = self.service_m1b.propose_scale(
            "p1", [100, 100], [532, 100], preset='1/4" = 1\' 0"'
        )["data"]
        check = data["scale"]["dimension_check"]
        self.assertFalse(check["agrees"])
        self.assertAlmostEqual(check["error_pct"], 20.0)
        self.assertIn("dimension", data["assumptions"][0]["reason"]["value"])
        self.assertEqual(data["assumptions"][0]["impact"], IMPACT_HIGH)

    def dimension_check(
        self, y, text="24'-0\"", first=(100, 100), second=(532, 100), x=300.0, **options
    ):
        self.setUp()
        self.dimension_text(text, x=x, y=y)
        return self.service_m1b.propose_scale(
            "p1", list(first), list(second), preset='1/4" = 1\' 0"', **options
        )["data"]

    def test_of_two_equally_near_dimensions_the_first_one_read_is_used(self):
        self.setUp()
        self.pdf.runs = [
            PdfTextRunDto(
                text,
                left=x,
                top=PAGE_HEIGHT - 90,
                right=x + 30,
                bottom=PAGE_HEIGHT - 98,
            )
            for text, x in (("24'-0\"", 200.0), ("20'-0\"", 300.0))
        ]
        data = self.service_m1b.propose_scale(
            "p1", [100, 100], [532, 100], preset='1/4" = 1\' 0"'
        )["data"]
        self.assertEqual(data["scale"]["dimension_check"]["real_in"], 288.0)

    def test_a_dimension_counts_when_within_a_quarter_of_the_measured_distance(self):
        for y, found in (
            (204.0, True),
            (204.01, False),
            (-12.0, True),
            (-12.01, False),
        ):
            with self.subTest(y=y):
                data = self.dimension_check(y)
                self.assertEqual(data["scale"]["dimension_check"] is not None, found)

    def test_a_short_measurement_still_looks_at_dimensions_within_thirty_six_points(
        self,
    ):
        for y, found in ((60.0, True), (59.9, False), (132.0, True), (132.1, False)):
            with self.subTest(y=y):
                data = self.dimension_check(y, second=(180, 100), x=105.0)
                self.assertEqual(data["scale"]["dimension_check"] is not None, found)

    def test_a_dimension_two_percent_off_is_reported_and_quoted_in_inches(self):
        data = self.dimension_check(90.0, text="24'-6\"")
        check = data["scale"]["dimension_check"]
        self.assertEqual((check["real_in"], check["agrees"]), (294.0, False))
        self.assertEqual(check["error_pct"], 2.0408)
        self.assertEqual(
            data["assumptions"][0]["reason"]["value"],
            "Scale proposed by the AI from a measured distance. A dimension near the "
            "measured points reads 294 in, but this scale gives 288 in (2.0% off).",
        )
        near = self.dimension_check(90.0, text="24'-5 1/2\"")
        self.assertTrue(near["scale"]["dimension_check"]["agrees"])
        self.assertNotIn("dimension", near["assumptions"][0]["reason"]["value"])

    def test_a_dimension_exactly_two_percent_off_still_agrees(self):
        # The catalog says a dimension "agrees within 2%". 1:3672 is 51 in per point
        # and 416'-8" over 100 points implies 50, so the error is exactly 2.0 in
        # floating point; one inch less on the dimension tips it over.
        for text, real_in, error_pct, agrees in (
            ("416'-8\"", 5000.0, 2.0, True),
            ("416'-7\"", 4999.0, 2.0204, False),
        ):
            with self.subTest(text=text):
                self.setUp()
                self.dimension_text(text, x=130.0, y=90.0)
                data = self.service_m1b.propose_scale(
                    "p1", [100, 100], [200, 100], preset="1:3672"
                )["data"]
                check = data["scale"]["dimension_check"]
                self.assertEqual(
                    (check["real_in"], check["error_pct"], check["agrees"]),
                    (real_in, error_pct, agrees),
                )
                self.assertEqual(
                    "dimension" in data["assumptions"][0]["reason"]["value"],
                    not agrees,
                )

    def test_a_configured_preset_with_negative_factors_is_out_of_range(self):
        # Two negative factors would give a positive inches-per-point ratio; the
        # guard on the second factor refuses them whichever way the preset is picked.
        service = AiTakeoffProposalService(
            read_service=self.service,
            proposals=self.proposals,
            presets=[(-1.0, -0.5, "mirrored")],
            raster_fill=self._raster,
        )
        for label, call in (
            (
                "by name",
                lambda: service.propose_scale(
                    "p1", [0, 0], [100, 0], preset="mirrored"
                ),
            ),
            (
                "by measured distance",
                lambda: service.propose_scale(
                    "p1", [0, 0], [100, 0], real_in=0.5 / 72.0 * 100.0
                ),
            ),
        ):
            with self.subTest(label):
                error = self.assert_error("invalid_argument", call)
                self.assertEqual(error.message, "The proposed scale is out of range")
        self.assertEqual(self.proposals_count(), 0)

    def test_the_nearest_dimension_is_used(self):
        self.pdf.runs = [
            PdfTextRunDto(
                "30'-0\"",
                left=300,
                top=PAGE_HEIGHT - 130,
                right=330,
                bottom=PAGE_HEIGHT - 138,
            ),
            PdfTextRunDto(
                "24'-0\"",
                left=300,
                top=PAGE_HEIGHT - 90,
                right=330,
                bottom=PAGE_HEIGHT - 98,
            ),
        ]
        data = self.service_m1b.propose_scale(
            "p1", [100, 100], [532, 100], preset='1/4" = 1\' 0"'
        )["data"]
        self.assertEqual(data["scale"]["dimension_check"]["real_in"], 288.0)

    def test_a_dimension_is_found_after_text_that_is_not_one(self):
        self.pdf.runs = [
            PdfTextRunDto(
                text,
                left=300,
                top=PAGE_HEIGHT - y,
                right=330,
                bottom=PAGE_HEIGHT - y - 8,
            )
            for text, y in (("NOTE", 60), ("24'-0\"", 90))
        ]
        data = self.service_m1b.propose_scale(
            "p1", [100, 100], [532, 100], preset='1/4" = 1\' 0"'
        )["data"]
        self.assertEqual(data["scale"]["dimension_check"]["real_in"], 288.0)

    def test_other_text_and_raster_pages_give_no_dimension_check(self):
        self.pdf.runs = [
            PdfTextRunDto(
                "FOUNDATION PLAN",
                left=300,
                top=PAGE_HEIGHT - 90,
                right=400,
                bottom=PAGE_HEIGHT - 98,
            )
        ]
        data = self.service_m1b.propose_scale(
            "p1", [100, 100], [532, 100], preset='1/4" = 1\' 0"'
        )["data"]
        self.assertIsNone(data["scale"]["dimension_check"])
        self.dimension_text("24'-0\"")
        raster = self.service_m1b.propose_scale(
            "p3", [100, 100], [532, 100], preset='1/4" = 1\' 0"'
        )["data"]
        self.assertIsNone(raster["scale"]["dimension_check"])
        self.assertEqual(raster["scale"]["page_uid"], "p3")

    def test_dimensions_far_from_the_measured_points_are_ignored(self):
        self.dimension_text("24'-0\"", x=300.0, y=600.0)
        data = self.service_m1b.propose_scale(
            "p1", [100, 100], [532, 100], preset='1/4" = 1\' 0"'
        )["data"]
        self.assertIsNone(data["scale"]["dimension_check"])

    def test_the_scale_proposal_can_be_split_for_a_worker(self):
        self.dimension_text("24'-0\"")
        finish = self.service_m1b.plan_scale(
            "p1", [100, 100], [532, 100], real_in=288.0
        )
        self.assertEqual(self.proposals_count(), 0)
        data = finish()["data"]
        self.assertEqual(data["scale"]["dimension_check"]["agrees"], True)
        self.assertEqual(self.proposals_count(), 1)

    def proposals_count(self):
        return len(
            self.store.open_for_bid(
                self.project.bid_ref.file_path, self.project.bid_ref.bid_uid
            )
        )

    def test_invalid_scale_requests(self):
        self.assert_error(
            "invalid_argument",
            lambda: self.service_m1b.propose_scale(
                "p1", [0, 0], [0.5, 0], real_in=10.0
            ),
        )
        self.assert_error(
            "invalid_argument",
            lambda: self.service_m1b.propose_scale("p1", [0, 0], [100, 0]),
        )
        self.assert_error(
            "invalid_argument",
            lambda: self.service_m1b.propose_scale(
                "p1", [0, 0], [100, 0], preset="1:0"
            ),
        )
        self.assert_error(
            "invalid_argument",
            lambda: self.service_m1b.propose_scale(
                "p1", [0, 0], [100, 0], real_in=-5.0
            ),
        )
        self.assert_error(
            "not_found",
            lambda: self.service_m1b.propose_scale(
                "nope", [0, 0], [100, 0], real_in=5.0
            ),
        )

    def test_degenerate_or_overflowing_scales_are_invalid_arguments(self):
        propose = self.service_m1b.propose_scale
        for label, call in (
            ("tiny real_in", lambda: propose("p1", [0, 0], [500, 0], real_in=1e-9)),
            ("huge real_in", lambda: propose("p1", [0, 0], [1, 0], real_in=1e308)),
            (
                "integer overflow",
                lambda: propose("p1", [0, 0], [100, 0], real_in=10**400),
            ),
            (
                "infinite distance",
                lambda: propose("p1", [1e308, 0], [-1e308, 0], real_in=1.0),
            ),
            (
                "infinite preset ratio",
                lambda: propose("p1", [0, 0], [100, 0], preset="1e-320:1e308"),
            ),
        ):
            with self.subTest(label):
                self.assert_error("invalid_argument", call)


class FindRegionTests(ProposalTestCase):
    def test_regions_come_back_in_ost_inches_with_ids_and_gaps(self):
        self.pdf.segments = [
            _raw(100, 100, 460, 100),
            _raw(460, 100, 460, 370),
            _raw(460, 370, 100, 370),
            _raw(100, 370, 100, 104.5),
        ]
        result = self.service_m1b.find_regions(
            self.snapshot(),
            [50, 50, 500, 400],
            options=RegionSearchOptions(gap_close_in=6.0),
        )
        (region,) = result["data"]["regions"]
        self.assertTrue(region["id"].startswith("r"))
        self.assertEqual(region["method"], "vector")
        self.assertAlmostEqual(region["area_sf"], 360 * 270 * K * K / 144.0, places=2)
        (gap,) = region["gaps"]
        self.assertEqual(
            result["data"]["coordinate_space"],
            {
                "regions[].polygon_ost": "ost_inches",
                "regions[].holes_ost": "ost_inches",
                "regions[].gaps[].p1_pts": "page_pts_y_down",
                "regions[].gaps[].p2_pts": "page_pts_y_down",
                "regions[].open_gaps[].p1_pts": "page_pts_y_down",
                "regions[].open_gaps[].p2_pts": "page_pts_y_down",
                "suppressed_symbols_pts": "page_pts_y_down",
            },
        )
        self.assertAlmostEqual(gap["length_in"], 4.5 * K)
        self.assertTrue(region["leak_risk"])
        xs = region["polygon_ost"][0::2]
        self.assertAlmostEqual(min(xs), 100 * K)

    def test_a_seed_selects_the_containing_region_and_raster_runs_only_as_fallback(
        self,
    ):
        self.pdf.segments = [*_rect(100, 100, 460, 370), _raw(280, 100, 280, 370)]
        result = self.service_m1b.find_regions(
            self.snapshot(),
            [50, 50, 500, 400],
            options=RegionSearchOptions(seed_pts=[150, 200]),
        )
        (region,) = result["data"]["regions"]
        self.assertAlmostEqual(region["area_sf"], 180 * 270 * K * K / 144.0, places=2)
        self.assertEqual(self.raster_calls, [])
        self.raster_result = RasterResult(
            ((10.0, 10.0), (20.0, 10.0), (20.0, 20.0), (10.0, 20.0)), False
        )
        fallback = self.service_m1b.find_regions(
            self.snapshot(),
            [0, 0, 600, 700],
            options=RegionSearchOptions(seed_pts=[30, 600]),
        )
        (region,) = fallback["data"]["regions"]
        self.assertEqual(region["method"], "raster")
        self.assertEqual(len(self.raster_calls), 1)

    def test_scale_must_be_set_and_boxes_are_required(self):
        self.project.pages[1] = replace(self.project.pages[1], scale_factor1=0.0)
        self.assert_error(
            "scale_unset",
            lambda: self.service_m1b.find_regions(self.snapshot(), [0, 0, 10, 10]),
        )


class ElementProposalTests(ProposalTestCase):
    SQUARE: ClassVar[list] = [0.0, 0.0, 480.0, 0.0, 480.0, 360.0, 0.0, 360.0]

    def test_a_complete_slab_needs_no_assumptions(self):
        data = self.service_m1b.propose_element(
            "slab",
            "p1",
            options=ElementOptions(
                polygon_ost=self.SQUARE,
                thickness_in=8.0,
                top_elev_in=1200.0,
                summary="F1 slab",
            ),
        )["data"]
        self.assertEqual(data["status"], "proposed")
        self.assertEqual(data["assumptions"], [])
        (condition,) = data["conditions"]
        self.assertEqual(
            condition["name"]["value"],
            AI_TAKEOFF_PROPOSAL_SERVICE_LABEL_SLAB_THICKNESS.format(thickness=8.0)
            + " @T 100' - 0\"",
        )
        self.assertTrue(condition["name"]["untrusted"])
        (delta,) = data["quantity_delta"]
        self.assertAlmostEqual(delta["area_sf"], 1200.0)
        self.assertAlmostEqual(delta["volume_cy"], 1200 * 8 / 12 / 27, places=4)
        self.assertEqual(data["summary"]["value"], "F1 slab")

    def test_missing_thickness_and_elevation_become_high_impact_assumptions(self):
        data = self.service_m1b.propose_element(
            "slab", "p1", options=ElementOptions(polygon_ost=self.SQUARE)
        )["data"]
        subjects = {
            (a["subject"], a["impact"], a["status"]) for a in data["assumptions"]
        }
        self.assertEqual(
            subjects,
            {
                ("thickness", IMPACT_HIGH, "open"),
                ("top_elevation", IMPACT_HIGH, "open"),
            },
        )
        self.assertEqual(len(data["blocking_assumption_ids"]), 2)
        self.assertIsNone(data["quantity_delta"][0]["volume_cy"])

    def test_region_gaps_become_closing_segment_assumptions(self):
        self.pdf.segments = [
            _raw(100, 100, 460, 100),
            _raw(460, 100, 460, 370),
            _raw(460, 370, 100, 370),
            _raw(100, 370, 100, 120),
        ]
        region = self.service_m1b.find_regions(
            self.snapshot(),
            [50, 50, 500, 400],
            options=RegionSearchOptions(gap_close_in=20.0),
        )["data"]["regions"][0]
        data = self.service_m1b.propose_element(
            "slab",
            "p1",
            options=ElementOptions(
                region_id=region["id"], thickness_in=8.0, top_elev_in=0.0
            ),
        )["data"]
        (closing,) = data["assumptions"]
        self.assertEqual(closing["subject"], "closing_segment")
        self.assertEqual(closing["impact"], IMPACT_HIGH)
        self.assertIn("13.33", closing["value"]["value"])

    def test_invalid_elements(self):
        call = self.service_m1b.propose_element
        self.assert_error(
            "invalid_argument",
            lambda: call(
                "wall",
                "p1",
                options=ElementOptions(polygon_ost=self.SQUARE, thickness_in=8),
            ),
        )
        self.assert_error(
            "invalid_argument",
            lambda: call("slab", "p1", options=ElementOptions(thickness_in=8)),
        )
        self.assert_error(
            "invalid_argument",
            lambda: call(
                "slab",
                "p1",
                options=ElementOptions(polygon_ost=self.SQUARE, region_id="r1"),
            ),
        )
        self.assert_error(
            "not_found",
            lambda: call(
                "slab", "p1", options=ElementOptions(region_id="r404", thickness_in=8)
            ),
        )
        self.assert_error(
            "invalid_geometry",
            lambda: call(
                "slab",
                "p1",
                options=ElementOptions(polygon_ost=[0, 0, 1, 1, 2, 2], thickness_in=8),
            ),
        )
        self.assert_error(
            "invalid_argument",
            lambda: call(
                "slab",
                "p1",
                options=ElementOptions(polygon_ost=self.SQUARE, thickness_in=-1),
            ),
        )
        self.assert_error(
            "invalid_argument",
            lambda: call(
                "slab",
                "p1",
                options=ElementOptions(
                    polygon_ost=self.SQUARE, thickness_in=8, level_id="L9"
                ),
            ),
        )
        self.assert_error(
            "changeset_too_large",
            lambda: call(
                "slab",
                "p1",
                options=ElementOptions(
                    polygon_ost=[float(v) for v in range(4002)] + [0.0, 0.0],
                    thickness_in=8,
                ),
            ),
        )
        call(
            "slab",
            "p1",
            options=ElementOptions(
                polygon_ost=self.SQUARE, thickness_in=8, level_id="L1"
            ),
        )

    def test_outlines_and_holes_that_touch_themselves_are_refused(self):
        bow_tie = [10, 10, 60, 60, 60, 10, 10, 40]
        for label, polygon, holes in (
            ("outline", bow_tie, []),
            ("hole", self.SQUARE, [bow_tie]),
        ):
            with self.subTest(label):
                refused = self.assert_error(
                    "invalid_geometry",
                    lambda polygon=polygon, holes=holes: (
                        self.service_m1b.propose_element(
                            "slab",
                            "p1",
                            options=ElementOptions(
                                polygon_ost=polygon, holes_ost=holes, thickness_in=8
                            ),
                        )
                    ),
                )
                self.assertEqual(
                    refused.message, "A polygon cannot touch or cross itself."
                )

    def test_an_outline_closed_with_its_first_point_is_accepted(self):
        result = self.service_m1b.propose_element(
            "slab",
            "p1",
            options=ElementOptions(
                polygon_ost=[*self.SQUARE, *self.SQUARE[:2]], thickness_in=8
            ),
        )
        self.assertTrue(result["data"]["changeset_id"])

    def test_malformed_argument_types_are_invalid_arguments(self):
        call = self.service_m1b.propose_element
        for label, arguments in (
            ("holes_ost not a list", {"holes_ost": 5}),
            ("level_id not text", {"level_id": [1]}),
            ("integer overflow", {"thickness_in": 10**400}),
        ):
            with self.subTest(label):
                self.assert_error(
                    "invalid_argument",
                    lambda *, arguments=arguments: call(
                        "slab",
                        "p1",
                        options=ElementOptions(
                            polygon_ost=self.SQUARE, **{"thickness_in": 8, **arguments}
                        ),
                    ),
                )

    def test_an_area_too_large_to_compute_is_invalid_geometry(self):
        self.assert_error(
            "invalid_geometry",
            lambda: self.service_m1b.propose_element(
                "slab",
                "p1",
                options=ElementOptions(
                    polygon_ost=[0, 0, 1e200, 0, 1e200, 1e200, 0, 1e200], thickness_in=8
                ),
            ),
        )

    def test_a_long_untrusted_name_is_cleaned(self):
        data = self.service_m1b.propose_element(
            "slab",
            "p1",
            options=ElementOptions(
                polygon_ost=self.SQUARE,
                thickness_in=8,
                top_elev_in=0,
                name="Slab\n\u202e<b>x</b> @T 1'" + "y" * 300,
            ),
        )["data"]
        name = data["conditions"][0]["name"]["value"]
        self.assertNotIn("\n", name)
        self.assertEqual(name.count("@T"), 1)


class ChangesetLifecycleTests(ProposalTestCase):
    SQUARE: ClassVar[list] = [0.0, 0.0, 480.0, 0.0, 480.0, 360.0, 0.0, 360.0]

    def test_update_assumption_adds_and_revises_but_never_accepts(self):
        uid = self.service_m1b.propose_element(
            "slab", "p1", options=ElementOptions(polygon_ost=self.SQUARE)
        )["data"]["changeset_id"]
        added = self.service_m1b.update_assumption(
            uid,
            "add",
            subject="other",
            target_key="c1",
            value="flat",
            reason="ramp not shown",
            sheet_ref="S-102",
        )["data"]
        self.assertEqual([a["status"] for a in added["assumptions"]], ["open"] * 3)
        self.store.accept_assumption(uid, "a1")
        revised = self.service_m1b.update_assumption(
            uid, "revise", assumption_id="a1", value="9", reason="S-101 note"
        )["data"]
        first = revised["assumptions"][0]
        self.assertEqual((first["value"]["value"], first["status"]), ("9", "open"))
        self.assert_error(
            "invalid_argument",
            lambda: self.service_m1b.update_assumption(
                uid, "accept", assumption_id="a1"
            ),
        )
        self.assert_error(
            "invalid_argument",
            lambda: self.service_m1b.update_assumption(
                uid,
                "add",
                subject="status",
                target_key="c1",
                value="accepted",
                reason="x",
            ),
        )
        self.assertNotEqual(
            self.store.get(uid).assumptions[0].status, ASSUMPTION_ACCEPTED
        )

    def test_the_scale_assumption_can_only_change_through_a_new_proposal(self):
        uid = self.service_m1b.propose_scale(
            "p1", [100, 100], [460, 100], real_in=479.0
        )["data"]["changeset_id"]
        before = self.store.get(uid)
        self.assert_error(
            "invalid_argument",
            lambda: self.service_m1b.update_assumption(
                uid, "revise", assumption_id="a1", value="1:999", reason="x"
            ),
        )
        self.assert_error(
            "invalid_argument",
            lambda: self.service_m1b.update_assumption(
                uid,
                "add",
                subject="scale",
                target_key="p1",
                value="1:999",
                reason="x",
            ),
        )
        self.assertEqual(self.store.get(uid), before)

    def test_apply_only_asks_for_approval_and_discard_closes(self):
        uid = self.service_m1b.propose_element(
            "slab",
            "p1",
            options=ElementOptions(
                polygon_ost=self.SQUARE, thickness_in=8.0, top_elev_in=0.0
            ),
        )["data"]["changeset_id"]
        applied = self.service_m1b.apply_changeset(uid)
        self.assertEqual(applied["status"], STATUS_PENDING_APPROVAL)
        self.assertEqual(applied["data"]["status"], STATUS_PENDING_APPROVAL)
        self.assertEqual(
            applied["data"]["message"],
            "Waiting for the user to approve this changeset in OST Visualizer. Call "
            "apply_changeset again later to see whether it was applied or rejected.",
        )
        discarded = self.service_m1b.discard_changeset(uid)["data"]
        self.assertEqual(discarded["status"], "discarded")
        self.assert_error(
            "invalid_state", lambda: self.service_m1b.apply_changeset(uid)
        )
        self.assert_error("not_found", lambda: self.service_m1b.apply_changeset("nope"))

    def test_impacts_reported_for_normal_assumptions(self):
        uid = self.service_m1b.propose_element(
            "slab",
            "p1",
            options=ElementOptions(
                polygon_ost=self.SQUARE, thickness_in=8, top_elev_in=0
            ),
        )["data"]["changeset_id"]
        data = self.service_m1b.update_assumption(
            uid, "add", subject="other", target_key="c1", value="x", reason="y"
        )["data"]
        self.assertEqual(data["assumptions"][0]["impact"], IMPACT_NORMAL)
        self.assertEqual(data["blocking_assumption_ids"], [])


class RegionScaleTests(ProposalTestCase):
    def test_a_region_found_at_another_scale_is_refused(self):
        self.pdf.segments = _rect(100, 100, 460, 370)
        result = self.service_m1b.find_regions(
            self.snapshot(),
            [50, 50, 500, 400],
            options=RegionSearchOptions(seed_pts=[150, 200]),
        )
        (region,) = result["data"]["regions"]
        page = self.project.pages[1]
        self.project.pages[1] = replace(page, scale_factor1=page.scale_factor1 / 2.0)
        self.assert_error(
            "not_found",
            lambda: self.service_m1b.propose_element(
                "slab",
                "p1",
                options=ElementOptions(
                    region_id=region["id"], thickness_in=8.0, top_elev_in=0.0
                ),
            ),
        )
        self.project.pages[1] = page
        data = self.service_m1b.propose_element(
            "slab",
            "p1",
            options=ElementOptions(
                region_id=region["id"], thickness_in=8.0, top_elev_in=0.0
            ),
        )["data"]
        self.assertAlmostEqual(
            data["quantity_delta"][0]["area_sf"], region["area_sf"], places=3
        )


class UnreadConditionFoldersTests(ProposalTestCase):
    def proposed(self, **options):
        return self.service_m1b.propose_element(
            "slab",
            "p1",
            options=ElementOptions(
                polygon_ost=ElementProposalTests.SQUARE,
                thickness_in=8.0,
                top_elev_in=0.0,
                **options,
            ),
        )["data"]["changeset_id"]

    def apply(self, uid):
        return self.service_m1b.apply_changeset(uid)["status"]

    def assert_refused(self, uid):
        error = self.assert_error(
            "condition_folders_unreadable", lambda: self.apply(uid)
        )
        self.assertEqual(
            error.message,
            "The condition folders could not be read when the bid was opened, so this "
            "changeset cannot create its conditions. Open the bid again in OST "
            "Visualizer, then call apply_changeset again.",
        )

    def test_new_conditions_are_not_sent_for_approval_until_the_folders_are_read(self):
        uid = self.proposed()
        self.project.folders_unread = True
        self.assert_refused(uid)
        self.assertEqual(self.proposals.get(uid).status, "proposed")
        self.project.folders_unread = False
        self.assertEqual(self.apply(uid), "pending_approval")
        self.project.folders_unread = True
        self.assert_refused(uid)
        self.assertEqual(self.proposals.get(uid).status, "pending_approval")

    def test_changesets_without_a_new_condition_do_not_need_the_folders(self):
        self.project.folders_unread = True
        scale = self.service_m1b.propose_scale("p1", [0, 0], [72, 0], real_in=96.0)
        for uid in (
            self.proposed(condition_uid="c1"),
            scale["data"]["changeset_id"],
        ):
            self.assertEqual(self.apply(uid), "pending_approval")

    def failed(self, code):
        uid = self.proposed()
        self.apply(uid)
        self.store.approve(uid, confirmed_outlines=("t1",))
        self.store.mark_failed(uid, code)
        return self.service_m1b.apply_changeset(uid)

    def test_a_change_that_failed_on_unread_folders_says_so_and_stays_failed(self):
        result = self.failed("condition_folders_unreadable")
        self.assertEqual(
            (result["status"], result["data"]["status"]), ("failed", "failed")
        )
        self.assertEqual(
            result["data"]["message"],
            "The condition folders could not be read, so nothing was written. Open "
            "the bid again in OST Visualizer, then propose the change again.",
        )

    def test_a_change_that_failed_for_another_reason_only_says_failed(self):
        for code in ("", "apply_failed", "locked_bid", "uncertain_save"):
            with self.subTest(code):
                result = self.failed(code)
                self.assertEqual(result["status"], "failed")
                self.assertNotIn("message", result["data"])

    def test_unread_folders_of_another_bid_or_database_refuse_nothing(self):
        uid = self.proposed()
        self.project.folders_unread = True
        for other in (
            BidRef(ACCESS_PATH, "{BID-2}"),
            BidRef("sql:srv/ost", "{BID-1}"),
            None,
        ):
            with self.subTest(other):
                self.project.bid_ref = other
                self.assertEqual(self.apply(uid), "pending_approval")

    def test_a_shared_database_is_refused_only_while_its_own_folders_are_unread(self):
        self.project.bid_ref = BidRef("sql:srv/ost", "{BID-1}")
        uid = self.proposed()
        self.assertEqual(self.apply(uid), "pending_approval")
        self.project.folders_unread = True
        self.assert_refused(uid)


class SqlApplyTests(ProposalTestCase):
    def test_sql_bids_keep_proposals_but_cannot_be_applied(self):
        location = SqlServerDatabaseLocation(
            server="srv", database="ost", database_guid="g-1"
        )
        self.descriptors["sql:srv/ost"] = DatabaseDescriptor.for_sql_server(
            location, schema_version=1
        )
        self.project.bid_ref = BidRef("sql:srv/ost", "{BID-1}")
        service = AiTakeoffProposalService(
            read_service=self.service,
            proposals=self.proposals,
            presets=PRESETS,
            raster_fill=self._raster,
            apply_blocked=lambda database_id: apply_blocked_reason(
                self.descriptors.get(database_id)
            ),
        )
        proposed = service.propose_element(
            "slab",
            "p1",
            options=ElementOptions(
                polygon_ost=ElementProposalTests.SQUARE,
                thickness_in=8.0,
                top_elev_in=0.0,
            ),
        )["data"]
        error = self.assert_error(
            "sql_apply_unavailable",
            lambda: service.apply_changeset(proposed["changeset_id"]),
        )
        self.assertIn("SQL Server", error.message)
        self.assertEqual(
            self.proposals.get(proposed["changeset_id"]).status, "proposed"
        )
        self.assertTrue(
            service.propose_scale("p1", [0, 0], [72, 0], real_in=96.0)["success"]
        )
        self.project.bid_ref = BidRef(ACCESS_PATH, "{BID-1}")
        access = service.propose_element(
            "slab",
            "p1",
            options=ElementOptions(
                polygon_ost=ElementProposalTests.SQUARE,
                thickness_in=8.0,
                top_elev_in=0.0,
            ),
        )["data"]
        self.assertEqual(
            service.apply_changeset(access["changeset_id"])["status"],
            "pending_approval",
        )

    def test_a_database_that_cannot_be_resolved_is_never_applied(self):
        def failing_lookup(_database_id):
            raise _registry_unavailable()

        for label, resolve in (
            ("unregistered", {}.get),
            ("missing descriptor", lambda _database_id: None),
            ("lookup raises", failing_lookup),
        ):
            with self.subTest(label):
                service = AiTakeoffProposalService(
                    read_service=self.service,
                    proposals=self.proposals,
                    presets=PRESETS,
                    raster_fill=self._raster,
                    apply_blocked=lambda database_id, resolve=resolve: apply_block_for(
                        resolve, database_id
                    ),
                )
                scale = service.propose_scale("p1", [0, 0], [72, 0], real_in=96.0)
                self.assertTrue(scale["success"])
                element = service.propose_element(
                    "slab",
                    "p1",
                    options=ElementOptions(
                        polygon_ost=ElementProposalTests.SQUARE,
                        thickness_in=8.0,
                        top_elev_in=0.0,
                    ),
                )
                for proposed in (scale["data"], element["data"]):
                    error = self.assert_error(
                        "sql_apply_unavailable",
                        lambda *, proposed=proposed, service=service: (
                            service.apply_changeset(proposed["changeset_id"])
                        ),
                    )
                    self.assertEqual(error.message, DATABASE_UNRESOLVED_MESSAGE)
                    self.assertEqual(
                        self.proposals.get(proposed["changeset_id"]).status, "proposed"
                    )
                    self.proposals.discard(proposed["changeset_id"])


def _grid(cells_x, cells_y, origin=100.0, size=20.0):
    right = origin + cells_x * size
    bottom = origin + cells_y * size
    segments = []
    for column in range(cells_x + 1):
        x = origin + column * size
        segments.append(_raw(x, origin, x, bottom))
    for row in range(cells_y + 1):
        y = origin + row * size
        segments.append(_raw(origin, y, right, y))
    return segments


SQUARE = [0.0, 0.0, 480.0, 0.0, 480.0, 360.0, 0.0, 360.0]


class OutlineAroundAColumnTests(ProposalTestCase):
    def slab(self, segments, max_gap_in):
        self.pdf.segments = segments
        (region,) = self.service_m1b.find_regions(
            self.snapshot(),
            [50, 50, 600, 700],
            options=RegionSearchOptions(
                seed_pts=[150, 200], min_width=0, max_gap_in=max_gap_in
            ),
        )["data"]["regions"]
        data = self.service_m1b.propose_element(
            "slab",
            "p1",
            options=ElementOptions(region_id=region["id"], thickness_in=8),
        )["data"]
        self.assertEqual(len(region["holes_ost"]), 1)
        self.assertAlmostEqual(
            data["quantity_delta"][0]["area_sf"], region["area_sf"], places=3
        )
        return region["area_sf"]

    def test_a_column_linked_to_a_wall_stub_becomes_a_hole(self):
        room = _rect(100, 100, 400, 300)[:2]
        room += [
            _raw(400, 300, 250, 300),
            _raw(230, 300, 100, 300),
            _raw(100, 300, 100, 100),
            _raw(300, 100, 300, 130),
        ]
        area = self.slab([*room, *_rect(300, 145, 310, 155)], 36)
        self.assertAlmostEqual(area, (300 * 200 - 100) * K * K / 144, places=3)

    def test_a_column_that_touches_the_wall_with_one_corner_becomes_a_hole(self):
        corners = [(300, 100), (306, 106), (300, 112), (294, 106)]
        column = [
            _raw(*a, *b)
            for a, b in zip(corners, corners[1:] + corners[:1], strict=True)
        ]
        area = self.slab([*_rect(100, 100, 400, 300), *column], 24)
        self.assertAlmostEqual(area, (300 * 200 - 72) * K * K / 144, places=3)


class ColumnsThatTouchTests(ProposalTestCase):
    ROOM_AND_COLUMN = (
        *_rect(100, 100, 400, 300),
        *_rect(200, 150, 230, 180),
    )

    def assert_two_columns_are_left_out(self, segments):
        self.pdf.segments = [*self.ROOM_AND_COLUMN, *segments]
        (region,) = self.service_m1b.find_regions(
            self.snapshot(),
            [50, 50, 600, 700],
            options=RegionSearchOptions(seed_pts=[120, 120], min_width=0),
        )["data"]["regions"]
        area = round((300 * 200 - 2 * 30 * 30) * K * K / 144, 4)
        self.assertEqual((len(region["holes_ost"]), region["area_sf"]), (2, area))
        data = self.service_m1b.propose_element(
            "slab",
            "p1",
            options=ElementOptions(region_id=region["id"], thickness_in=8),
        )["data"]
        self.assertEqual(data["takeoffs"][0]["hole_count"], 2)
        self.assertEqual(data["geometry"]["holes_dropped"], 0)
        self.assertAlmostEqual(data["quantity_delta"][0]["area_sf"], area, places=3)

    def test_two_columns_that_share_a_corner_are_two_holes(self):
        self.assert_two_columns_are_left_out(_rect(230, 180, 260, 210))

    def test_two_columns_joined_by_a_line_are_two_holes(self):
        self.assert_two_columns_are_left_out(
            [*_rect(300, 150, 330, 180), _raw(230, 165, 300, 165)]
        )

    def test_given_holes_that_touch_themselves_or_overlap_are_refused(self):
        first = [10, 10, 60, 10, 60, 60, 10, 60]
        for label, holes, message in (
            (
                "corner twice",
                [[10, 10, 60, 10, 60, 60, 90, 60, 90, 90, 60, 90, 60, 60, 10, 60]],
                "A polygon cannot touch or cross itself.",
            ),
            (
                "overlap",
                [first, [40, 40, 90, 40, 90, 90, 40, 90]],
                "The holes of a slab must not overlap each other.",
            ),
            (
                "same hole twice",
                [first, first],
                "The holes of a slab must not overlap each other.",
            ),
        ):
            with self.subTest(label):
                refused = self.assert_error(
                    "invalid_geometry",
                    lambda holes=holes: self.service_m1b.propose_element(
                        "slab",
                        "p1",
                        options=ElementOptions(
                            polygon_ost=SQUARE, holes_ost=holes, thickness_in=8
                        ),
                    ),
                )
                self.assertEqual(refused.message, message)


class DrawingSinceTheSearchTests(ProposalTestCase):
    def setUp(self):
        super().setUp()
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.drawing = Path(directory.name) / "S-101.pdf"
        self.drawing.write_bytes(b"first")
        self.use_drawing(self.drawing)
        reader = ProjectDataTokenReader(self.project)
        self.store = AiChangesetStore(
            clock=lambda: 50.0, token_reader=reader.read_or_refuse
        )
        self.service_m1b = AiTakeoffProposalService(
            read_service=self.service,
            proposals=AiChangesetProposals(self.store),
            presets=PRESETS,
            raster_fill=self._raster,
            look_at_drawing=reader.look_at_drawing,
        )
        self.pdf.segments = _rect(100, 100, 300, 300)

    def use_drawing(self, path):
        self.project.pages = [
            replace(page, image_path=str(path)) if page.uid == "p1" else page
            for page in self.project.pages
        ]

    def find(self):
        (region,) = self.service_m1b.find_regions(
            self.snapshot(),
            [50, 50, 600, 700],
            options=RegionSearchOptions(seed_pts=[200, 200], min_width=0),
        )["data"]["regions"]
        return region

    def propose(self, **geometry):
        return self.service_m1b.propose_element(
            "slab", "p1", options=ElementOptions(thickness_in=8, **geometry)
        )["data"]["changeset_id"]

    def assert_replaced(self, uid):
        refused = self.assert_error(
            "stale_changeset", lambda: self.service_m1b.apply_changeset(uid)
        )
        self.assertEqual(
            refused.message,
            "The drawing file changed after the AI read it. Run the AI takeoff again.",
        )

    def test_a_drawing_replaced_between_search_and_proposal_is_refused(self):
        for method in ("vector", "raster"):
            with self.subTest(method):
                self.drawing.write_bytes(b"first")
                if method == "raster":
                    self.pdf.segments = _rect(100, 100, 300, 300)[:3]
                    self.raster_result = RasterResult(
                        ((100.0, 100.0), (300.0, 100.0), (300.0, 300.0)), False
                    )
                region = self.find()
                self.assertEqual(region["method"], method)
                self.drawing.write_bytes(b"another drawing")
                self.assert_replaced(self.propose(region_id=region["id"]))

    def test_a_page_that_got_another_drawing_since_the_search_is_refused(self):
        region = self.find()
        other = self.drawing.with_name("other.pdf")
        other.write_bytes(b"another drawing")
        self.use_drawing(other)
        self.assert_replaced(self.propose(region_id=region["id"]))

    def test_a_drawing_replaced_while_it_is_read_is_refused(self):
        read = self.pdf.get_path_segments

        def replaced_meanwhile(*args):
            self.drawing.write_bytes(b"another drawing")
            return read(*args)

        with mock.patch.object(self.pdf, "get_path_segments", replaced_meanwhile):
            region = self.find()
        self.assert_replaced(self.propose(region_id=region["id"]))

    @contextlib.contextmanager
    def no_answer(self, how):
        real = os.stat
        answer = threading.Event()
        self.addCleanup(answer.set)

        def stat(path, *args, **kwargs):
            if str(path) != str(self.drawing):
                return real(path, *args, **kwargs)
            if how == "down":
                raise OSError(64, "The network name is no longer available")
            result = real(path)
            answer.wait(20.0)
            return result

        with (
            mock.patch.object(ai_takeoff_tokens.os, "stat", stat),
            mock.patch.object(ai_takeoff_tokens, "DRAWING_LOOKUP_TIMEOUT_S", 0.05),
        ):
            yield answer

    @staticmethod
    def wait_for_lookups():
        for thread in threading.enumerate():
            if thread.name == "ai-drawing-lookup":
                thread.join(10.0)

    def apply(self, uid):
        return self.service_m1b.apply_changeset(uid)["status"]

    def assert_unreadable(self, uid):
        refused = self.assert_error("drawing_unreadable", lambda: self.apply(uid))
        self.assertEqual(
            refused.message,
            "The drawing file of this proposal cannot be read. Try again when the "
            "file is available.",
        )

    def test_a_drawing_that_did_not_answer_at_the_search_is_not_called_changed(self):
        for how in ("down", "slow"):
            with self.subTest(how):
                with self.no_answer(how) as answer:
                    region = self.find()
                    answer.set()
                    self.wait_for_lookups()
                uid = self.propose(region_id=region["id"])
                self.assertEqual(self.apply(uid), "pending_approval")
                self.drawing.write_bytes(how.encode() + b" and another drawing")
                self.assert_replaced(uid)

    def test_a_late_answer_from_the_search_still_finds_a_replaced_drawing(self):
        with self.no_answer("slow") as answer:
            region = self.find()
            self.drawing.write_bytes(b"another drawing")
            answer.set()
            self.wait_for_lookups()
        self.assert_replaced(self.propose(region_id=region["id"]))

    def test_a_drawing_that_answers_again_during_the_search_is_looked_at_again(self):
        read = self.pdf.get_path_segments
        real = os.stat

        def answering(*args):
            ai_takeoff_tokens.os.stat = real
            return read(*args)

        with (
            self.no_answer("down"),
            mock.patch.object(self.pdf, "get_path_segments", answering),
        ):
            region = self.find()
        self.drawing.write_bytes(b"another drawing")
        self.assert_replaced(self.propose(region_id=region["id"]))

    def test_a_drawing_is_looked_at_a_second_time_only_without_a_first_answer(self):
        for answers, looks in (
            (("known",), 1),
            (("missing", "known"), 2),
            (("missing", "missing"), 2),
        ):
            with self.subTest(answers=answers):
                looked = []
                given = iter(answers)

                def look(path, looked=looked, given=given):
                    looked.append(path)
                    answer = next(given)
                    return lambda: answer

                self.service_m1b._look_at_drawing = look
                self.find()
                self.assertEqual(looked, [str(self.drawing)] * looks)

    def test_a_drawing_that_never_answers_is_called_unreadable_not_changed(self):
        for how in ("down", "slow"):
            with self.subTest(how):
                with self.no_answer(how) as answer:
                    uid = self.propose(region_id=self.find()["id"])
                    self.assert_unreadable(uid)
                    self.assert_unreadable(uid)
                    answer.set()
                    self.wait_for_lookups()
                self.assertEqual(self.apply(uid), "pending_approval")

    def test_a_drawing_that_did_not_answer_at_the_proposal_is_not_called_changed(self):
        for how in ("down", "slow"):
            with self.subTest(how):
                with self.no_answer(how) as answer:
                    uid = self.propose(polygon_ost=SQUARE)
                    answer.set()
                    self.wait_for_lookups()
                self.assertEqual(self.apply(uid), "pending_approval")
                self.drawing.write_bytes(how.encode() + b" and another drawing")
                self.assert_replaced(uid)

    def test_an_unchanged_drawing_and_an_outline_without_a_search_can_be_applied(self):
        region = self.find()
        uids = [self.propose(region_id=region["id"])]
        self.drawing.write_bytes(b"another drawing")
        uids.append(self.propose(polygon_ost=SQUARE))
        self.assertEqual(
            self.service_m1b.apply_changeset(uids[1])["status"], "pending_approval"
        )
        self.assert_replaced(uids[0])
        self.drawing.write_bytes(b"first")
        uid = self.propose(region_id=self.find()["id"])
        self.assertEqual(
            self.service_m1b.apply_changeset(uid)["status"], "pending_approval"
        )


class ScaleArgumentTests(ProposalTestCase):
    def propose(self, *args, **kwargs):
        return self.service_m1b.propose_scale(*args, **kwargs)["data"]

    def error_message(self, code, call):
        return self.assert_error(code, call).message

    def test_points_must_be_lists_of_two_finite_numbers(self):
        cases = (
            ((0, 0), [100, 0], "p1_pts needs 2 numbers"),
            ([0, 0, 0], [100, 0], "p1_pts needs 2 numbers"),
            ([0, 0], [100], "p2_pts needs 2 numbers"),
            ([0, True], [100, 0], "p1_pts must be a number"),
            (["0", 0], [100, 0], "p1_pts must be a number"),
            ([0, 0], [float("inf"), 0], "p2_pts must be finite"),
            ([0, float("nan")], [100, 0], "p1_pts must be finite"),
        )
        for first, second, message in cases:
            with self.subTest(first=first, second=second):
                self.assertEqual(
                    self.error_message(
                        "invalid_argument",
                        lambda *, first=first, second=second: self.propose(
                            "p1", first, second, real_in=10.0
                        ),
                    ),
                    message,
                )

    def test_the_minimum_distance_is_one_point_inclusive(self):
        for second in ([1, 0], [1.5, 0]):
            with self.subTest(second=second):
                data = self.propose("p1", [0, 0], second, preset="1:12")
                self.assertEqual(data["scale"]["sf1_sf2"], [1.0, 12.0])
        self.assert_error(
            "invalid_argument",
            lambda: self.propose("p1", [0, 0], [0.999, 0], preset="1:12"),
        )

    def test_real_in_must_be_positive(self):
        for real in (0, 0.0, -1.0):
            with self.subTest(real=real):
                self.assertEqual(
                    self.error_message(
                        "invalid_argument",
                        lambda *, real=real: self.propose(
                            "p1", [0, 0], [100, 0], real_in=real
                        ),
                    ),
                    "real_in must be positive",
                )
        data = self.propose("p1", [0, 0], [1, 0], real_in=0.5)
        self.assertEqual(data["scale"]["sf1_sf2"], [1.0, 36.0])

    def test_a_real_distance_that_underflows_is_out_of_range(self):
        self.assertEqual(
            self.error_message(
                "invalid_argument",
                lambda: self.propose("p1", [0, 0], [2, 0], real_in=5e-324),
            ),
            "real_in gives a scale out of range",
        )

    def test_a_preset_alone_has_no_error_estimate(self):
        data = self.propose("p1", [0, 0], [100, 0], preset='1/4" = 1\' 0"')
        self.assertEqual(data["scale"]["sf1_sf2"], [0.25, 12.0])
        self.assertIsNone(data["scale"]["error_pct"])

    def test_a_planned_scale_needs_only_a_preset(self):
        data = self.service_m1b.plan_scale("p1", [0, 0], [100, 0], preset="1:12")()[
            "data"
        ]
        self.assertIsNone(data["scale"]["error_pct"])
        (assumption,) = data["assumptions"]
        self.assertEqual(
            assumption["reason"]["value"],
            AI_TAKEOFF_PROPOSAL_SERVICE_MESSAGE_SCALE_PROPOSED_BY_THE_AI_FROM,
        )
        self.assertEqual(assumption["sheet_ref"]["value"], "")

    def test_a_named_preset_may_have_spaces_around_it(self):
        data = self.propose("p1", [0, 0], [100, 0], preset=' 1/4" = 1\' 0" ')
        self.assertEqual(data["scale"]["sf1_sf2"], [0.25, 12.0])

    def test_custom_presets_parse_sf1_then_sf2(self):
        for preset, expected in (
            ("1:48", [1.0, 48.0]),
            ("2:48", [2.0, 48.0]),
            (" 0.5:12 ", [0.5, 12.0]),
            ("1:0.5", [1.0, 0.5]),
        ):
            with self.subTest(preset=preset):
                data = self.propose("p1", [0, 0], [100, 0], preset=preset)
                self.assertEqual(data["scale"]["sf1_sf2"], expected)
                self.assertEqual(
                    data["summary"]["value"],
                    AI_TAKEOFF_PROPOSAL_SERVICE_LABEL_PAGE_SCALE.format(
                        sf1=expected[0], sf2=expected[1]
                    ),
                )

    def test_invalid_presets_are_refused(self):
        for preset in (
            "abc",
            "a:b",
            "1:2:3",
            "0:48",
            "-1:-48",
            "1:0",
            "1:inf",
            "inf:1",
            "nan:1",
        ):
            with self.subTest(preset=preset):
                self.assertEqual(
                    self.error_message(
                        "invalid_argument",
                        lambda *, preset=preset: self.propose(
                            "p1", [0, 0], [100, 0], preset=preset
                        ),
                    ),
                    "Unknown preset; use a listed scale or sf1:sf2",
                )
        for preset in ("", "   ", 5):
            with self.subTest(preset=preset):
                self.assertEqual(
                    self.error_message(
                        "invalid_argument",
                        lambda *, preset=preset: self.propose(
                            "p1", [0, 0], [100, 0], preset=preset
                        ),
                    ),
                    "preset must be text",
                )

    def test_a_scale_that_underflows_to_zero_is_out_of_range(self):
        self.assertEqual(
            self.error_message(
                "invalid_argument",
                lambda: self.propose("p1", [0, 0], [100, 0], preset="1e10:5e-324"),
            ),
            "The proposed scale is out of range",
        )

    def service_with(self, presets):
        return AiTakeoffProposalService(
            read_service=self.service,
            proposals=self.proposals,
            presets=presets,
            raster_fill=self._raster,
        )

    def test_presets_within_one_percent_inclusive_are_matched(self):
        exact = self.service_with([(1.0, 7272.0, "101")])
        data = exact.propose_scale("p1", [0, 0], [1, 0], real_in=100.0)["data"]
        self.assertEqual(data["scale"]["sf1_sf2"], [1.0, 7272.0])
        self.assertEqual(data["scale"]["error_pct"], 1.0)
        outside = self.service_with([(1.0, 7308.0, "101.5")])
        data = outside.propose_scale("p1", [0, 0], [1, 0], real_in=100.0)["data"]
        self.assertEqual(data["scale"]["sf1_sf2"], [1.0, 7200.0])

    def test_custom_scales_are_rounded_to_six_decimals(self):
        data = self.propose("p1", [0, 0], [7, 0], real_in=10.0)
        self.assertEqual(data["scale"]["sf1_sf2"], [1.0, 102.857143])

    def test_the_previous_scale_and_open_bid_are_recorded(self):
        data = self.propose("p1", [0, 0], [100, 0], preset="1:12")
        self.assertEqual(data["scale"]["previous_sf1_sf2"], [0.25, 12.0])
        stored = self.store.get(data["changeset_id"])
        self.assertEqual((stored.database_id, stored.bid_uid), (ACCESS_PATH, "{BID-1}"))
        self.project.pages.append(
            Page(uid="p5", name="Unscaled", sequence=5, image_path="C:/plans/u.pdf")
        )
        self.project.pages[-1] = replace(
            self.project.pages[-1], scale_factor1=None, scale_factor2=None
        )
        data = self.propose("p5", [0, 0], [100, 0], preset="1:12")
        self.assertEqual(data["scale"]["previous_sf1_sf2"], [0.0, 0.0])

    def test_the_reason_and_sheet_reference_are_kept(self):
        data = self.propose(
            "p1", [0, 0], [100, 0], preset="1:12", reason="per S-101", sheet_ref="S-101"
        )
        (assumption,) = data["assumptions"]
        self.assertEqual(assumption["reason"]["value"], "per S-101")
        self.assertEqual(assumption["sheet_ref"]["value"], "S-101")
        self.assertEqual(assumption["value"]["value"], "1:12")
        default = self.propose("p1", [0, 0], [100, 0], preset="1:12")["assumptions"][0]
        self.assertEqual(
            default["reason"]["value"],
            AI_TAKEOFF_PROPOSAL_SERVICE_MESSAGE_SCALE_PROPOSED_BY_THE_AI_FROM,
        )
        self.assertEqual(default["sheet_ref"]["value"], "")

    def test_raster_results_are_immutable(self):
        result = RasterResult(((0.0, 0.0),), False)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            result.leak = True


class RegionLimitTests(ProposalTestCase):
    def find(self, **kwargs):
        return self.service_m1b.find_regions(
            self.snapshot(),
            kwargs.pop("bbox", [0, 0, 600, 700]),
            options=RegionSearchOptions(**kwargs),
        )

    def test_limits_match_the_plan(self):
        self.assertEqual(
            (MAX_GAP_CLOSE_IN, MAX_REGIONS_RETURNED, MAX_CACHED_REGIONS),
            (48.0, 50, 200),
        )

    def test_region_ids_count_up_from_one(self):
        self.pdf.segments = _rect(100, 100, 460, 370)
        first = self.find()["data"]["regions"][0]["id"]
        second = self.find()["data"]["regions"][0]["id"]
        self.assertEqual((first, second), ("r1", "r2"))

    def test_at_most_fifty_regions_are_returned_without_a_seed(self):
        self.pdf.segments = _grid(7, 7)
        exact = self.find()["data"]
        self.assertEqual(len(exact["regions"]), MAX_REGIONS_RETURNED)
        self.assertFalse(exact["truncated"])
        self.pdf.segments = _grid(8, 8)
        many = self.find()["data"]
        self.assertEqual(len(many["regions"]), MAX_REGIONS_RETURNED)
        self.assertTrue(many["truncated"])
        seeded = self.find(seed_pts=[110, 110])["data"]
        self.assertEqual(len(seeded["regions"]), 1)
        self.assertFalse(seeded["truncated"])
        self.pdf.segments = _rect(100, 100, 460, 370)
        single = self.find()
        self.assertEqual(single["status"], "ok")
        self.assertFalse(single["data"]["truncated"])

    def test_the_region_cache_keeps_the_newest_two_hundred(self):
        self.pdf.segments = _rect(100, 100, 460, 370)
        ids = [
            self.find()["data"]["regions"][0]["id"] for _ in range(MAX_CACHED_REGIONS)
        ]
        self.assertEqual(ids[-1], "r200")

        def propose(region_id):
            return self.service_m1b.propose_element(
                "slab",
                "p1",
                options=ElementOptions(
                    region_id=region_id, thickness_in=8.0, top_elev_in=0.0
                ),
            )

        self.assertTrue(propose("r1")["success"])
        self.assertEqual(self.find()["data"]["regions"][0]["id"], "r201")
        self.assert_error("not_found", lambda: propose("r1"))
        for region_id in ("r2", "r201"):
            self.proposals.discard(propose(region_id)["data"]["changeset_id"])

    def test_gap_close_bounds_are_inclusive(self):
        self.pdf.segments = _rect(100, 100, 460, 370)
        for gap in (0, 0.0, None, 48, 48.0):
            with self.subTest(gap=gap):
                self.assertEqual(self.find(gap_close_in=gap)["status"], "ok")
        for gap in (-0.001, 48.0001, 48.5, 49, float("nan"), True, "6"):
            with self.subTest(gap=gap):
                self.assert_error(
                    "invalid_argument", lambda *, gap=gap: self.find(gap_close_in=gap)
                )

    def test_small_gaps_stay_open_unless_asked_to_close(self):
        self.pdf.segments = [
            _raw(100, 100, 460, 100),
            _raw(460, 100, 460, 370),
            _raw(460, 370, 100, 370),
            _raw(100, 370, 100, 101),
        ]
        for kwargs in ({}, {"gap_close_in": None}, {"gap_close_in": 0.0}):
            with self.subTest(kwargs=kwargs):
                result = self.find(**kwargs)
                self.assertEqual(result["status"], "empty")
                self.assertEqual(result["data"]["regions"], [])
        self.assertEqual(len(self.find(gap_close_in=1.0)["data"]["regions"]), 1)

    def test_a_zero_or_negative_scale_is_unset(self):
        for k in (0.0, -1.0, None):
            with self.subTest(k=k):
                snapshot = PageSnapshot(
                    "p1", "C:/plans/S-101.pdf", 0, 612.0, 792.0, k, True
                )
                self.assert_error(
                    "scale_unset",
                    lambda *, snapshot=snapshot: self.service_m1b.find_regions(
                        snapshot, [0, 0, 10, 10]
                    ),
                )

    def test_unreadable_pages_report_their_status(self):
        self.pdf.info = PdfPageInfoDto(status="missing")
        result = self.find()
        self.assertEqual(result["status"], "missing")
        self.assertEqual(result["data"]["regions"], [])
        self.assertEqual(
            sorted(result["data"]["coordinate_space"]),
            [
                "regions[].gaps[].p1_pts",
                "regions[].gaps[].p2_pts",
                "regions[].holes_ost",
                "regions[].open_gaps[].p1_pts",
                "regions[].open_gaps[].p2_pts",
                "regions[].polygon_ost",
                "suppressed_symbols_pts",
            ],
        )

    def test_too_many_segments_are_refused(self):
        self.pdf.segments = [
            _raw(10, 10 + i * 0.01, 20, 10 + i * 0.01) for i in range(20001)
        ]
        self.assert_error("invalid_argument", self.find)

    def test_region_areas_and_holes_are_in_ost_units(self):
        self.pdf.segments = _rect(100, 100, 461, 370) + _rect(200, 200, 260, 260)
        regions = self.find()["data"]["regions"]
        outer = regions[0]
        self.assertEqual(
            outer["area_sf"], round((361 * 270 - 60 * 60) * K * K / 144.0, 4)
        )
        self.assertEqual(outer["area_sf"], 289.7222)
        (hole,) = outer["holes_ost"]
        self.assertEqual(
            sorted({round(value, 6) for value in hole}),
            sorted({round(200 * K, 6), round(260 * K, 6)}),
        )
        self.pdf.segments = _rect(100, 100, 461, 370)
        self.assertEqual(self.find()["data"]["regions"][0]["area_sf"], 300.8333)


WALL_STYLE = PdfPathStyleDto(2.0, (), 0x000000FF, 0, True, False)
THIN_STYLE = PdfPathStyleDto(0.25, (), 0x000000FF, 0, True, False)
RED_STYLE = PdfPathStyleDto(2.0, (), 0xFF0000FF, 0, True, False)
DASH_STYLE = PdfPathStyleDto(0.5, (6.0, 3.0), 0x000000FF, 0, True, False)
POCHE_STYLE = PdfPathStyleDto(0.0, (), 0, 0x404040FF, False, True)


def _styled(x1, y1, x2, y2, style=WALL_STYLE, group="", closed=False, curve=False):
    return PdfVectorSegmentDto(
        x1,
        PAGE_HEIGHT - y1,
        x2,
        PAGE_HEIGHT - y2,
        group=group,
        closed=closed,
        curve=curve,
        style=style,
    )


def _swing(hinge_x, hinge_y, radius, style=THIN_STYLE, pieces=12):
    points = [
        (
            hinge_x + radius * math.sin(math.radians(90.0 * i / pieces)),
            hinge_y - radius * math.cos(math.radians(90.0 * i / pieces)),
        )
        for i in range(pieces + 1)
    ]
    leaf = [_styled(hinge_x, hinge_y, hinge_x, hinge_y - radius, style=style)]
    return leaf + [
        _styled(*a, *b, style=style, group="77:0", curve=True)
        for a, b in itertools.pairwise(points)
    ]


def _styled_rect(x1, y1, x2, y2, style=WALL_STYLE, group=""):
    corners = [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]
    return [
        _styled(*a, *b, style=style, group=group, closed=bool(group))
        for a, b in zip(corners, corners[1:] + corners[:1], strict=False)
    ]


def _door_room(door_left=200.0, door_right=254.0):
    return [
        _styled(100, 100, 400, 100),
        _styled(400, 100, 400, 300),
        _styled(100, 300, 100, 100),
        _styled(100, 300, door_left, 300),
        _styled(door_right, 300, 400, 300),
        _styled(92, 92, 408, 92),
        _styled(408, 92, 408, 308),
        _styled(92, 308, 92, 92),
        _styled(92, 308, door_left, 308),
        _styled(door_right, 308, 408, 308),
        _styled(door_left, 300, door_left, 308),
        _styled(door_right, 300, door_right, 308),
    ]


class FindRegionFilterTests(ProposalTestCase):
    def find(self, **kwargs):
        return self.service_m1b.find_regions(
            self.snapshot(),
            kwargs.pop("bbox", [0, 0, 600, 700]),
            options=RegionSearchOptions(**kwargs),
        )

    def three_rooms(self):
        return (
            _rect(100, 100, 200, 200)
            + _rect(300, 100, 500, 300)
            + _rect(100, 400, 150, 450)
        )

    def test_regions_are_sorted_by_area_with_a_total_and_a_cursor(self):
        self.pdf.segments = self.three_rooms()
        result = self.find()
        areas = [region["area_sf"] for region in result["data"]["regions"]]
        self.assertEqual(areas, sorted(areas, reverse=True))
        self.assertEqual(len(areas), 3)
        self.assertEqual(result["data"]["total_count"], 3)
        self.assertEqual(result["meta"]["total_count"], 3)
        self.assertIsNone(result["meta"]["next_cursor"])
        first = self.find(limit=2)
        self.assertEqual(first["status"], "truncated")
        self.assertTrue(first["data"]["truncated"])
        self.assertEqual(first["meta"]["next_cursor"], "c:2")
        self.assertEqual([r["area_sf"] for r in first["data"]["regions"]], areas[:2])
        rest = self.find(limit=2, cursor="c:2")
        self.assertEqual(rest["status"], "ok")
        self.assertFalse(rest["data"]["truncated"])
        self.assertEqual([r["area_sf"] for r in rest["data"]["regions"]], areas[2:])
        self.assertEqual(rest["data"]["total_count"], 3)

    def test_dashed_lines_are_left_out_unless_asked_for(self):
        self.pdf.segments = [
            *_styled_rect(100, 100, 300, 300),
            _styled(90, 200, 310, 200, style=DASH_STYLE),
        ]
        result = self.find()
        (region,) = result["data"]["regions"]
        self.assertAlmostEqual(region["area_sf"], 200 * 200 * K * K / 144.0, places=3)
        self.assertEqual(result["data"]["excluded"]["dashed"], 1)
        kept = self.find(exclude_dashed=False)["data"]
        self.assertEqual(len(kept["regions"]), 3)
        self.assertEqual(kept["excluded"]["dashed"], 0)

    def test_exploded_dashes_are_never_bridged_into_a_wall(self):
        dashes = [
            _styled(100 + i * 10, 200, 106 + i * 10, 200, style=THIN_STYLE)
            for i in range(9)
        ]
        dashes.append(_styled(190, 200, 200, 200, style=THIN_STYLE))
        self.pdf.segments = _styled_rect(100, 100, 200, 300) + dashes
        bridged = self.find(gap_close_in=3.0, exclude_dashed=False)["data"]
        self.assertEqual(len(bridged["regions"]), 3)
        self.assertGreaterEqual(
            sum(len(region["gaps"]) for region in bridged["regions"]), 9
        )
        result = self.find(gap_close_in=3.0)["data"]
        (region,) = result["regions"]
        self.assertEqual(region["gaps"], [])
        self.assertEqual(result["excluded"]["dashed"], 10)

    def test_min_width_leaves_out_thin_lines_but_keeps_fills(self):
        self.pdf.segments = [
            *_styled_rect(100, 100, 300, 300),
            _styled(100, 200, 300, 200, style=THIN_STYLE),
            *_styled_rect(400, 100, 450, 150, style=POCHE_STYLE),
        ]
        self.assertEqual(len(self.find()["data"]["regions"]), 4)
        result = self.find(min_width=1.0)["data"]
        self.assertEqual(len(result["regions"]), 2)
        self.assertEqual(result["excluded"]["thin"], 1)
        self.assertEqual(len(self.find(min_width=0.25)["data"]["regions"]), 4)
        self.assertEqual(self.find(min_width=0.2501)["data"]["excluded"]["thin"], 1)

    def test_colors_keep_only_the_listed_colors(self):
        self.pdf.segments = [
            *_styled_rect(100, 100, 300, 300),
            _styled(100, 200, 300, 200, style=RED_STYLE),
        ]
        result = self.find(colors=["#000000"])["data"]
        self.assertEqual(len(result["regions"]), 1)
        self.assertEqual(result["excluded"]["color"], 1)
        self.assertEqual(
            len(self.find(colors=["#000000", "#FF0000"])["data"]["regions"]), 3
        )
        self.pdf.segments = _rect(100, 100, 300, 300)
        self.assertEqual(self.find(colors=["#000000"])["data"]["excluded"]["color"], 4)

    def test_min_area_drops_small_regions_from_the_total(self):
        self.pdf.segments = self.three_rooms()
        small_sf = 50 * 50 * K * K / 144.0
        result = self.find(min_area_sf=small_sf + 0.01)["data"]
        self.assertEqual(result["total_count"], 2)
        self.assertEqual(
            self.find(min_area_sf=small_sf - 0.01)["data"]["total_count"], 3
        )
        self.assertEqual(self.find(min_area_sf=0)["data"]["total_count"], 3)

    def test_small_symbols_are_not_holes_and_are_counted(self):
        self.pdf.segments = (
            _styled_rect(100, 100, 400, 400)
            + _styled_rect(150, 150, 170, 170, style=THIN_STYLE, group="9:0")
            + _rect(200, 150, 210, 160)
            + _styled_rect(250, 250, 310, 310, group="")
        )
        result = self.find(seed_pts=[120, 380])["data"]
        (room,) = result["regions"]
        self.assertEqual(len(room["holes_ost"]), 1)
        self.assertAlmostEqual(
            room["area_sf"], (300 * 300 - 60 * 60) * K * K / 144.0, places=3
        )
        self.assertEqual(result["suppressed_symbol_count"], 2)
        self.assertEqual(
            sorted(result["suppressed_symbols_pts"]),
            [[150.0, 150.0, 170.0, 170.0], [200.0, 150.0, 210.0, 160.0]],
        )
        everything = self.find(seed_pts=[120, 380], symbol_max_pts=0)["data"]
        self.assertEqual(len(everything["regions"][0]["holes_ost"]), 3)
        self.assertEqual(everything["suppressed_symbol_count"], 0)
        self.assertEqual(
            result["coordinate_space"]["suppressed_symbols_pts"], "page_pts_y_down"
        )

    def test_max_gap_in_is_the_same_setting_as_gap_close_in(self):
        self.pdf.segments = [
            _raw(100, 100, 460, 100),
            _raw(460, 100, 460, 370),
            _raw(460, 370, 100, 370),
            _raw(100, 370, 100, 104.5),
        ]
        self.assertEqual(self.find()["data"]["regions"], [])
        for kwargs in (
            {"max_gap_in": 6.0},
            {"gap_close_in": 6.0},
            {"gap_close_in": 6.0, "max_gap_in": 6},
        ):
            with self.subTest(kwargs=kwargs):
                (region,) = self.find(**kwargs)["data"]["regions"]
                self.assertEqual(len(region["gaps"]), 1)
        self.assert_error(
            "invalid_argument", lambda: self.find(gap_close_in=6.0, max_gap_in=8.0)
        )
        for gap in (-1, 48.5, "6", True):
            with self.subTest(gap=gap):
                self.assert_error(
                    "invalid_argument", lambda *, gap=gap: self.find(max_gap_in=gap)
                )

    def test_filters_are_echoed_with_their_defaults(self):
        self.pdf.segments = _rect(100, 100, 300, 300)
        self.assertEqual(
            self.find()["data"]["filters"],
            {
                "max_gap_in": 0.0,
                "min_width": None,
                "exclude_dashed": True,
                "exclude_thin_curves": True,
                "colors": None,
                "min_area_sf": 0.0,
                "symbol_max_pts": 48.0,
                "min_width_source": "none",
                "boundary_kinds": None,
            },
        )
        self.assertEqual(
            self.find(
                max_gap_in=2,
                min_width=1,
                exclude_dashed=False,
                colors=["#ABCDEF"],
                min_area_sf=3,
                symbol_max_pts=10,
            )["data"]["filters"],
            {
                "max_gap_in": 2.0,
                "min_width": 1.0,
                "exclude_dashed": False,
                "exclude_thin_curves": True,
                "colors": ["#abcdef"],
                "min_area_sf": 3.0,
                "symbol_max_pts": 10.0,
                "min_width_source": "given",
                "boundary_kinds": None,
            },
        )

    def test_invalid_filters_are_refused(self):
        self.pdf.segments = _rect(100, 100, 300, 300)
        cases = {
            "min_width": (-1, "1", True, float("inf")),
            "exclude_dashed": ("yes", 1, 0),
            "colors": ("#000000", ["black"], ["#12345"], [1], ["#1234567"]),
            "min_area_sf": (-0.1, "3"),
            "symbol_max_pts": (-1, "48"),
            "limit": (0, 51, 1.5, True),
            "cursor": ("bad", 5),
        }
        for name, values in cases.items():
            for value in values:
                with self.subTest(name=name, value=value):
                    self.assert_error(
                        "invalid_argument",
                        lambda *, name=name, value=value: self.find(**{name: value}),
                    )

    def test_a_door_opening_found_from_a_seed_is_closed_and_recorded(self):
        self.pdf.segments = _door_room()
        self.raster_result = RasterResult(
            ((100.0, 100.0), (400.0, 100.0), (400.0, 300.0), (100.0, 300.0)), False, 4.0
        )
        result = self.find(seed_pts=[250, 200], max_gap_in=40.0)
        (region,) = result["data"]["regions"]
        self.assertEqual(region["method"], "vector")
        self.assertAlmostEqual(region["area_sf"], 300 * 200 * K * K / 144.0, places=3)
        (gap,) = region["gaps"]
        self.assertEqual(
            sorted([gap["p1_pts"], gap["p2_pts"]]), [[200.0, 300.0], [254.0, 300.0]]
        )
        self.assertAlmostEqual(gap["length_in"], 54 * K)
        self.assertTrue(region["leak_risk"])
        self.assertEqual(self.raster_calls[0][2], 40.0 / K)
        data = self.service_m1b.propose_element(
            "slab",
            "p1",
            options=ElementOptions(
                region_id=region["id"], thickness_in=8.0, top_elev_in=0.0
            ),
        )["data"]
        (closing,) = data["assumptions"]
        self.assertEqual(
            (closing["subject"], closing["impact"]), ("closing_segment", IMPACT_HIGH)
        )
        self.assertEqual(closing["value"]["value"], "36.00 in")
        self.assertIn("(200.0, 300.0)", closing["reason"]["value"])
        self.assertIn("(254.0, 300.0)", closing["reason"]["value"])
        self.assertEqual(data["blocking_assumption_ids"], [closing["id"]])

    def test_a_passage_to_an_island_is_not_an_opening(self):
        self.pdf.segments = _door_room() + _styled_rect(180, 120, 200, 140)
        self.raster_result = RasterResult(
            (
                (100.0, 100.0),
                (185.0, 100.0),
                (180.0, 120.0),
                (180.0, 140.0),
                (200.0, 140.0),
                (200.0, 120.0),
                (195.0, 100.0),
                (400.0, 100.0),
                (400.0, 300.0),
                (100.0, 300.0),
            ),
            False,
            4.0,
        )
        (region,) = self.find(seed_pts=[250, 200], max_gap_in=40.0, symbol_max_pts=0)[
            "data"
        ]["regions"]
        self.assertEqual(region["method"], "vector")
        self.assertEqual(
            [sorted([gap["p1_pts"], gap["p2_pts"]]) for gap in region["gaps"]],
            [[[200.0, 300.0], [254.0, 300.0]]],
        )
        self.assertEqual(len(region["holes_ost"]), 1)
        self.assertAlmostEqual(
            region["area_sf"], (300 * 200 - 20 * 20) * K * K / 144.0, places=3
        )

    def test_an_opening_as_wide_as_the_pen_is_still_found(self):
        self.pdf.segments = _door_room()
        self.raster_result = RasterResult(
            ((100.0, 100.0), (400.0, 100.0), (400.0, 300.0), (100.0, 300.0)), False, 4.0
        )
        (region,) = self.find(seed_pts=[250, 200], max_gap_in=51.0 * K)["data"][
            "regions"
        ]
        self.assertEqual(region["method"], "vector")
        self.assertEqual(len(region["gaps"]), 1)

    def test_the_closures_pass_adds_only_the_sealed_openings(self):
        # Step 2 reruns the vector pass with the sealed openings and nothing else: a
        # 0.8 pt break elsewhere in the wall stays open, so the fill outline is
        # reported instead (the gap closing of step 3 cannot span the 54 pt door).
        ring = ((100.0, 100.0), (400.0, 100.0), (400.0, 300.0), (100.0, 300.0))
        self.raster_result = RasterResult(ring, False, 4.0)
        rest = [
            (400.0, 100.0, 400.0, 300.0),
            (100.0, 300.0, 100.0, 100.0),
            (100.0, 300.0, 200.0, 300.0),
            (254.0, 300.0, 400.0, 300.0),
        ]
        for label, top, method in (
            ("whole top wall", [(100.0, 100.0, 400.0, 100.0)], "vector"),
            (
                "top wall broken by 0.8 pt",
                [(100.0, 100.0, 299.6, 100.0), (300.4, 100.0, 400.0, 100.0)],
                "raster",
            ),
        ):
            with self.subTest(label):
                self.pdf.segments = [_styled(*segment) for segment in top + rest]
                (region,) = self.find(seed_pts=[250, 200], max_gap_in=51.0 * K)["data"][
                    "regions"
                ]
                self.assertEqual(region["method"], method)
                (gap,) = region["gaps"]
                self.assertEqual(
                    sorted([gap["p1_pts"], gap["p2_pts"]]),
                    [[200.0, 300.0], [254.0, 300.0]],
                )

    def test_the_closed_vector_region_is_kept_within_a_quarter_of_the_fill_area(self):
        # AGENTS.md: the vector pass with the sealed openings is "kept if its area is
        # within 25% of the raster area". The room is 240 x 200 = 48000; a fill
        # outline pulled in by 24 pt on both sides (inside the 30 pt tolerance of a
        # 0.1 px/pt fill) is 192 x 200 = 38400, so the difference (9600) is exactly
        # 0.25 * 38400.
        self.pdf.segments = [
            _styled(*segment)
            for segment in (
                (100.0, 100.0, 340.0, 100.0),
                (340.0, 100.0, 340.0, 300.0),
                (100.0, 300.0, 100.0, 100.0),
                (100.0, 300.0, 150.0, 300.0),
                (280.0, 300.0, 340.0, 300.0),
            )
        ]
        for inset, method in ((23.0, "vector"), (24.0, "vector"), (24.5, "raster")):
            with self.subTest(inset=inset):
                self.raster_result = RasterResult(
                    (
                        (100.0 + inset, 100.0),
                        (340.0 - inset, 100.0),
                        (340.0 - inset, 300.0),
                        (100.0 + inset, 300.0),
                    ),
                    False,
                    0.1,
                )
                (region,) = self.find(seed_pts=[220, 200], max_gap_in=20.0)["data"][
                    "regions"
                ]
                self.assertEqual(region["method"], method)
                width = 240.0 if method == "vector" else 240.0 - 2 * inset
                area_pts = width * 200.0
                self.assertEqual(region["area_sf"], round(area_pts * K * K / 144.0, 4))
                (gap,) = region["gaps"]
                self.assertEqual(
                    sorted([gap["p1_pts"], gap["p2_pts"]]),
                    [[150.0, 300.0], [280.0, 300.0]],
                )

    def test_a_seeded_search_runs_the_bridged_pass_only_when_a_gap_was_asked_for(self):
        self.pdf.segments = [
            _styled(100, 100, 400, 100),
            _styled(400, 100, 400, 300),
            _styled(100, 300, 100, 100),
        ]
        real = module.find_planar_regions_report
        for max_gap_in, expected in ((None, [0.0]), (30.0, [0.0, 30.0 / K])):
            with self.subTest(max_gap_in=max_gap_in):
                gaps = []

                def counted(segments, snap, gap_close, *args, _gaps=gaps, **kwargs):
                    # One entry per planar pass; a gap of 0 or less bridges nothing.
                    _gaps.append(max(gap_close, 0.0))
                    return real(segments, snap, gap_close, *args, **kwargs)

                options = {} if max_gap_in is None else {"max_gap_in": max_gap_in}
                with mock.patch.object(module, "find_planar_regions_report", counted):
                    result = self.find(seed_pts=[250, 200], **options)
                self.assertEqual(result["data"]["regions"], [])
                self.assertEqual(gaps, expected)

    def test_a_vector_outline_that_disagrees_with_the_fill_is_not_used(self):
        self.pdf.segments = _door_room()
        ring = (
            (100.0, 100.0),
            (250.0, 100.0),
            (250.0, -200.0),
            (400.0, -200.0),
            (400.0, 300.0),
            (100.0, 300.0),
        )
        self.raster_result = RasterResult(ring, False, 4.0)
        (region,) = self.find(seed_pts=[300, 200], max_gap_in=40.0)["data"]["regions"]
        self.assertEqual(region["method"], "raster")
        self.assertAlmostEqual(region["area_sf"], 105000 * K * K / 144.0, places=3)
        (gap,) = region["gaps"]
        self.assertEqual(
            sorted([gap["p1_pts"], gap["p2_pts"]]), [[200.0, 300.0], [254.0, 300.0]]
        )

    def test_an_opening_must_continue_a_drawn_line_at_both_ends(self):
        ring = ((100.0, 100.0), (400.0, 100.0), (400.0, 300.0), (100.0, 300.0))
        raster = RasterResult(ring, False, 4.0)
        frame = [
            (100.0, 100.0, 400.0, 100.0),
            (400.0, 100.0, 400.0, 300.0),
            (100.0, 300.0, 100.0, 100.0),
        ]
        both = [*frame, (100.0, 300.0, 200.0, 300.0), (254.0, 300.0, 400.0, 300.0)]
        self.assertEqual(
            _sealed_openings(raster, both, 60.0, (250.0, 200.0)),
            [(254.0, 300.0, 200.0, 300.0)],
        )
        left_stub = [
            *frame,
            (100.0, 300.9, 199.0, 300.9),
            (200.0, 300.0, 200.0, 330.0),
            (254.0, 300.0, 400.0, 300.0),
        ]
        self.assertEqual(_sealed_openings(raster, left_stub, 60.0, (250.0, 200.0)), [])
        right_stub = [
            *frame,
            (100.0, 300.0, 200.0, 300.0),
            (254.0, 300.0, 254.0, 330.0),
            (255.0, 300.9, 400.0, 300.9),
        ]
        self.assertEqual(_sealed_openings(raster, right_stub, 60.0, (250.0, 200.0)), [])

    def test_lines_left_of_the_box_are_ignored(self):
        self.pdf.segments = _rect(10, 100, 60, 150)
        self.assertEqual(self.find(bbox=[100, 0, 600, 700])["data"]["regions"], [])
        self.assertEqual(len(self.find(bbox=[0, 0, 600, 700])["data"]["regions"]), 1)

    def test_the_minimum_area_is_inclusive(self):
        self.pdf.segments = _rect(100, 100, 160, 160)
        exact = 3600 * K * K / 144.0
        self.assertEqual(exact * 144.0 / (K * K), 3600.0)
        self.assertEqual(self.find(min_area_sf=exact)["data"]["total_count"], 1)

    def test_a_short_opening_closure_is_a_normal_assumption(self):
        self.pdf.segments = _door_room(200.0, 215.0)
        self.raster_result = RasterResult(
            ((100.0, 100.0), (400.0, 100.0), (400.0, 300.0), (100.0, 300.0)), False, 4.0
        )
        (region,) = self.find(seed_pts=[250, 200], max_gap_in=40.0)["data"]["regions"]
        (gap,) = region["gaps"]
        self.assertAlmostEqual(gap["length_in"], 10.0)
        data = self.service_m1b.propose_element(
            "slab",
            "p1",
            options=ElementOptions(
                region_id=region["id"], thickness_in=8.0, top_elev_in=0.0
            ),
        )["data"]
        (closing,) = data["assumptions"]
        self.assertEqual(closing["impact"], IMPACT_NORMAL)
        self.assertEqual(data["blocking_assumption_ids"], [])

    def test_a_sealed_opening_is_recorded_even_when_the_vector_outline_stays_open(self):
        self.pdf.segments = [
            _styled(100, 300, 200, 300),
            _styled(254, 300, 400, 300),
            _styled(100, 300, 100, 500),
            _styled(400, 300, 400, 500),
            _styled(100, 500, 400, 500),
        ]
        self.raster_result = RasterResult(
            ((100.0, 100.0), (400.0, 100.0), (400.0, 300.0), (100.0, 300.0)), False, 4.0
        )
        (region,) = self.find(seed_pts=[250, 200], max_gap_in=40.0)["data"]["regions"]
        self.assertEqual(region["method"], "raster")
        (gap,) = region["gaps"]
        self.assertEqual(
            sorted([gap["p1_pts"], gap["p2_pts"]]), [[200.0, 300.0], [254.0, 300.0]]
        )
        data = self.service_m1b.propose_element(
            "slab",
            "p1",
            options=ElementOptions(
                region_id=region["id"], thickness_in=8.0, top_elev_in=0.0
            ),
        )["data"]
        self.assertEqual(
            [a["subject"] for a in data["assumptions"]], ["closing_segment", "other"]
        )

    def test_a_raster_region_without_openings_keeps_no_gaps(self):
        self.pdf.segments = [
            *_styled_rect(100, 100, 400, 300)[:3],
            _styled(100, 300, 400, 300, style=THIN_STYLE),
        ]
        self.raster_result = RasterResult(
            ((100.0, 100.0), (400.0, 100.0), (400.0, 300.0), (100.0, 300.0)), False, 4.0
        )
        (region,) = self.find(seed_pts=[250, 200], min_width=1.0)["data"]["regions"]
        self.assertEqual((region["method"], region["gaps"]), ("raster", []))

    def test_thin_door_swings_never_close_an_opening_silently(self):
        self.pdf.segments = _door_room() + _swing(200.0, 300.0, 54.0)
        self.raster_result = RasterResult(
            ((100.0, 100.0), (400.0, 100.0), (400.0, 300.0), (100.0, 300.0)), False, 4.0
        )
        result = self.find(seed_pts=[250, 200], max_gap_in=40.0)["data"]
        (region,) = result["regions"]
        self.assertAlmostEqual(region["area_sf"], 300 * 200 * K * K / 144.0, places=3)
        self.assertEqual(len(region["gaps"]), 1)
        self.assertEqual(result["excluded"]["thin_curve"], 12)
        swung = self.find(
            seed_pts=[250, 200], max_gap_in=40.0, exclude_thin_curves=False
        )
        (closed,) = swung["data"]["regions"]
        self.assertEqual(closed["gaps"], [])
        self.assertLess(closed["area_sf"], region["area_sf"] - 5.0)
        self.assertEqual(swung["data"]["excluded"]["thin_curve"], 0)

    def test_heavy_curves_stay_region_edges(self):
        arc = [
            _styled(*a, *b, curve=True)
            for a, b in zip(
                [
                    (
                        300 + 100 * math.cos(math.radians(a)),
                        200 - 100 * math.sin(math.radians(a)),
                    )
                    for a in range(-90, 91, 10)
                ],
                [
                    (
                        300 + 100 * math.cos(math.radians(a)),
                        200 - 100 * math.sin(math.radians(a)),
                    )
                    for a in range(-80, 101, 10)
                ],
                strict=False,
            )
        ][:-1]
        self.pdf.segments = (
            [
                _styled(300, 100, 100, 100),
                _styled(100, 100, 100, 300),
                _styled(100, 300, 300, 300),
            ]
            + arc
            + [_styled(0, 600, 300, 600, style=THIN_STYLE) for _ in range(30)]
        )
        (region,) = self.find()["data"]["regions"]
        expected = (200 * 200 + math.pi * 100 * 100 / 2) * K * K / 144.0
        self.assertAlmostEqual(region["area_sf"], expected, delta=expected * 0.005)

    def dimension_line(self):
        return [
            _styled(92, 332, 408, 332, style=THIN_STYLE),
            _styled(92, 326, 92, 338, style=THIN_STYLE),
            _styled(408, 326, 408, 338, style=THIN_STYLE),
        ]

    def test_a_seed_closes_its_own_openings_before_bridging_nearby_lines(self):
        self.pdf.segments = _door_room() + self.dimension_line()
        self.raster_result = RasterResult(
            ((100.0, 100.0), (400.0, 100.0), (400.0, 300.0), (100.0, 300.0)), False, 4.0
        )
        (region,) = self.find(seed_pts=[250, 200], max_gap_in=40.0)["data"]["regions"]
        self.assertAlmostEqual(region["area_sf"], 300 * 200 * K * K / 144.0, places=3)
        self.assertEqual(len(region["gaps"]), 1)
        listed = self.find(max_gap_in=40.0)["data"]["regions"]
        self.assertTrue(
            any(len(item["gaps"]) == _EXPECTED_GAP_COUNT for item in listed)
        )

    def test_global_gap_closing_is_the_fallback_when_no_opening_is_found(self):
        self.pdf.segments = _door_room() + self.dimension_line()
        (region,) = self.find(seed_pts=[250, 200], max_gap_in=40.0)["data"]["regions"]
        self.assertEqual(region["method"], "vector")
        self.assertEqual(len(region["gaps"]), 2)
        self.assertEqual(len(self.raster_calls), 1)

    def test_the_global_gap_closing_runs_under_the_search_deadline(self):
        self.pdf.segments = _door_room() + self.dimension_line()
        passes = []
        real = module.find_planar_regions_report

        def traced(segments, snap, gap_close, *args, **kwargs):
            passes.append((gap_close, kwargs.get("deadline")))
            return real(segments, snap, gap_close, *args, **kwargs)

        with mock.patch.object(module, "find_planar_regions_report", traced):
            (region,) = self.find(seed_pts=[250, 200], max_gap_in=40.0)["data"][
                "regions"
            ]
        self.assertEqual(len(region["gaps"]), 2)
        self.assertIn(40.0 / K, [gap for gap, _deadline in passes])
        deadlines = {deadline for _gap, deadline in passes}
        self.assertNotIn(None, deadlines)
        self.assertEqual(len(deadlines), 1)

    def test_every_seeded_answer_lists_the_symbols_it_left_out(self):
        symbol = _rect(150, 150, 160, 160)
        closed_room = _rect(100, 100, 300, 300)
        door_ring = ((100.0, 100.0), (400.0, 100.0), (400.0, 300.0), (100.0, 300.0))
        far_ring = ((440.0, 590.0), (460.0, 590.0), (460.0, 610.0), (440.0, 610.0))
        inside = {"seed_pts": [250, 200], "max_gap_in": 40.0}
        outside = {"seed_pts": [450, 600]}
        bridged_page = _door_room() + self.dimension_line()
        cases = {
            "openings sealed": (_door_room(), inside, door_ring, [("vector", 1)]),
            "gaps bridged": (bridged_page, inside, None, [("vector", 2)]),
            "raster fill": (closed_room, outside, far_ring, [("raster", 0)]),
            "nothing found": (closed_room, outside, None, []),
        }
        for name, (page, options, ring, expected) in cases.items():
            with self.subTest(name):
                self.pdf.segments = page + symbol
                self.raster_result = ring and RasterResult(ring, False, 4.0)
                data = self.find(**options)["data"]
                self.assertEqual(
                    [(item["method"], len(item["gaps"])) for item in data["regions"]],
                    expected,
                )
                for item in data["regions"]:
                    self.assertEqual(item["holes_ost"], [])
                self.assertEqual(
                    data["suppressed_symbols_pts"], [[150.0, 150.0, 160.0, 160.0]]
                )
                self.assertEqual(data["suppressed_symbol_count"], 1)

    def test_a_dashed_only_search_lists_no_symbols(self):
        self.pdf.segments = _mat_page()
        data = self.find(
            bbox=MAT_BOX, seed_pts=list(mat.SEED), boundary_kinds=["dashed"]
        )["data"]
        self.assertEqual(len(data["regions"]), 1)
        self.assertEqual(
            (data["suppressed_symbol_count"], data["suppressed_symbols_pts"]), (0, [])
        )

    def test_a_symbol_cut_by_the_box_is_listed_with_its_whole_bounds(self):
        points = [(85, 165), (95, 150), (120, 150), (120, 180), (95, 180)]
        self.pdf.segments = [
            _styled(*a, *b, style=THIN_STYLE, group="9:0", closed=True)
            for a, b in zip(points, points[1:] + points[:1], strict=True)
        ]
        self.assertEqual(
            self.find(bbox=[100, 100, 400, 400])["data"]["suppressed_symbols_pts"],
            [[85.0, 150.0, 120.0, 180.0]],
        )

    def test_at_most_twenty_symbol_boxes_are_listed_but_all_are_counted(self):
        lefts = [60.0 + 20.0 * index for index in range(25)]
        self.pdf.segments = _rect(50, 50, 590, 690) + [
            segment for left in lefts for segment in _rect(left, 100, left + 10.0, 110)
        ]
        data = self.find(seed_pts=[300, 400], exclude_dashed=False)["data"]
        self.assertEqual(data["suppressed_symbol_count"], 25)
        self.assertEqual(
            data["suppressed_symbols_pts"],
            [[left, 100.0, left + 10.0, 110.0] for left in lefts[:20]],
        )

    def test_a_dashed_line_cut_by_the_box_is_still_recognized_from_the_whole_page(self):
        # Pieces of 6 pt every 9 pt from x=20; only 101-107 and 110-116 reach the
        # box, too few to be a dashed line (three or more) on their own.
        self.pdf.segments = _rect(100, 100, 114, 300) + [
            _styled(20 + 9 * i, 200, 26 + 9 * i, 200, style=THIN_STYLE)
            for i in range(40)
        ]
        for box, dashed in (([0, 0, 600, 700], 40), ([99, 90, 115, 310], 2)):
            with self.subTest(box=box):
                data = self.find(bbox=box, symbol_max_pts=0)["data"]
                self.assertEqual(data["excluded"]["dashed"], dashed)
                self.assertEqual(data["segment_count"], 4)

    def test_a_cursor_past_the_end_gives_an_empty_page_with_the_total(self):
        self.pdf.segments = _rect(100, 100, 200, 200)
        result = self.find(cursor="c:5")
        self.assertEqual(result["status"], "empty")
        self.assertEqual(result["data"]["regions"], [])
        self.assertEqual(result["data"]["total_count"], 1)
        self.assertIs(result["data"]["truncated"], False)

    def test_a_raster_fill_that_may_have_closed_unseen_openings_says_so(self):
        self.raster_result = RasterResult(
            ((10.0, 10.0), (20.0, 10.0), (20.0, 20.0), (10.0, 20.0)), False, 4.0
        )
        (region,) = self.find(
            seed_pts=[15, 15], max_gap_in=18.0, bbox=[0, 0, 600, 700]
        )["data"]["regions"]
        self.assertEqual(region["method"], "raster")
        self.assertEqual(
            (region["gaps"], region["unlocated_gaps_up_to_in"]), ([], 18.0)
        )
        self.assertTrue(region["leak_risk"])
        data = self.service_m1b.propose_element(
            "slab",
            "p1",
            options=ElementOptions(
                region_id=region["id"], thickness_in=8.0, top_elev_in=0.0
            ),
        )["data"]
        (closing,) = data["assumptions"]
        self.assertEqual(closing["value"]["value"], "up to 18.00 in")
        self.assertIn("could not be located", closing["reason"]["value"])
        self.assertEqual(closing["impact"], IMPACT_HIGH)
        (small,) = self.find(seed_pts=[15, 15], max_gap_in=K)["data"]["regions"]
        self.assertIsNone(small["unlocated_gaps_up_to_in"])
        (wider,) = self.find(seed_pts=[15, 15], max_gap_in=K * 1.01)["data"]["regions"]
        self.assertAlmostEqual(wider["unlocated_gaps_up_to_in"], K * 1.01)

    def test_a_raster_fill_says_that_pits_and_columns_are_not_left_out(self):
        # The true slab is 547.8 SF: the 641.2 SF room without its 93.4 SF pit.
        right, bottom = 60.0 + 480.0, 60.0 + 432.81
        ring = ((60.0, 60.0), (right, 60.0), (right, bottom), (60.0, bottom))
        self.raster_result = RasterResult(ring, False, 4.0)
        pit = _styled_rect(200.0, 200.0, 374.0, 373.92)
        walls = _styled_rect(60.0, 60.0, right, bottom)
        door = [
            _styled(60.0, bottom, 280.0, bottom),
            _styled(334.0, bottom, right, bottom),
            _styled(right, 60.0, right, bottom - 0.8),
        ]
        said = "pits and columns inside it are not left out of the area"
        for label, segments, max_gap_in, method, area_sf in (
            ("openings not located", walls[:3] + pit, 18.0, "raster", 641.2),
            ("no opening", walls[:3] + pit, K, "raster", 641.2),
            (
                "located opening",
                [walls[0], walls[3], *door, *pit],
                51.0 * K,
                "raster",
                641.2,
            ),
            ("exact search", walls + pit, 18.0, "vector", 547.8),
        ):
            with self.subTest(label):
                self.pdf.segments = segments
                (region,) = self.find(seed_pts=[100, 100], max_gap_in=max_gap_in)[
                    "data"
                ]["regions"]
                self.assertEqual(region["method"], method)
                self.assertAlmostEqual(region["area_sf"], area_sf, delta=0.05)
                data = self.service_m1b.propose_element(
                    "slab",
                    "p1",
                    options=ElementOptions(
                        region_id=region["id"], thickness_in=8.0, top_elev_in=0.0
                    ),
                )["data"]
                reasons = [item["reason"]["value"] for item in data["assumptions"]]
                self.assertEqual(
                    sum(said in reason for reason in reasons), method == "raster"
                )

    def test_the_pits_and_columns_text_joins_the_notice_of_the_fill(self):
        fill = module._GapRecord(18.0, None, None)
        closed = module._GapRecord(36.0, (10.0, 20.0), (30.0, 40.0))
        label = AI_TAKEOFF_PROPOSAL_SERVICE_LABEL_PITS_AND_COLUMNS_NOT_LEFT_OUT
        for gaps, picture_fill, expected in (
            ((fill,), True, []),
            ((closed, fill), True, []),
            ((closed,), True, [label]),
            ((), True, [label]),
            ((closed,), False, []),
            ((), False, []),
        ):
            record = _RegionRecord(
                "p1", (), (), gaps, False, K, picture_fill=picture_fill
            )
            with self.subTest(gaps=gaps, picture_fill=picture_fill):
                self.assertEqual(
                    [value for value, _reason in module._region_notes(record)], expected
                )

    def walled_page(self):
        rooms = []
        for index in range(6):
            left = 50 + index * 90
            rooms += _styled_rect(left, 100, left + 80, 300)
        split = [_styled(50, 200, 130, 200, style=THIN_STYLE)]
        hatch = [_styled(10, 600 + i, 40, 600 + i, style=THIN_STYLE) for i in range(40)]
        return rooms + split + hatch

    def test_a_suggested_wall_width_is_applied_by_default(self):
        self.pdf.segments = self.walled_page()
        data = self.find()["data"]
        self.assertEqual(data["total_count"], 6)
        self.assertEqual(data["filters"]["min_width"], 2.0)
        self.assertEqual(data["filters"]["min_width_source"], "suggested")
        self.assertEqual(data["excluded"]["thin"], 41)
        given = self.find(min_width=0.1)["data"]
        self.assertEqual(given["total_count"], 8)
        self.assertEqual(
            (given["filters"]["min_width"], given["filters"]["min_width_source"]),
            (0.1, "given"),
        )
        off = self.find(min_width=0)["data"]
        self.assertEqual(off["total_count"], 8)
        self.assertEqual(off["excluded"]["thin"], 0)
        self.assertEqual(
            (off["filters"]["min_width"], off["filters"]["min_width_source"]),
            (0.0, "given"),
        )

    def test_a_truncated_page_is_read_again_inside_the_box(self):
        self.pdf.segments = self.three_rooms()
        whole = self.find()["data"]
        self.assertEqual(
            (whole["extraction_scope"], whole["extraction_truncated"]), ("page", False)
        )
        self.pdf.truncated = True
        boxed = self.find(bbox=[90, 90, 210, 210], min_width=0)["data"]
        self.assertEqual(
            (boxed["extraction_scope"], boxed["extraction_truncated"]), ("box", False)
        )
        self.assertEqual(boxed["total_count"], 1)
        self.assertEqual(len(self.pdf.boxes), 1)
        self.pdf.box_truncated = True
        still = self.find(bbox=[90, 90, 210, 210], min_width=0)["data"]
        self.assertEqual(
            (still["extraction_scope"], still["extraction_truncated"]), ("box", True)
        )

    def test_the_suggested_width_keeps_dashed_lines_the_caller_asked_for(self):
        page = self.walled_page()
        page[24] = _styled(50, 200, 130, 200, style=DASH_STYLE)
        self.pdf.segments = page
        kept = self.find(exclude_dashed=False)["data"]
        self.assertEqual(kept["filters"]["min_width_source"], "suggested")
        self.assertEqual(
            (kept["total_count"], kept["excluded"]["thin"], kept["excluded"]["dashed"]),
            (8, 40, 0),
        )
        given = self.find(exclude_dashed=False, min_width=2.0)["data"]
        self.assertEqual((given["total_count"], given["excluded"]["thin"]), (6, 41))
        dropped = self.find()["data"]
        self.assertEqual(
            (dropped["total_count"], dropped["excluded"]["dashed"]), (6, 1)
        )

    def test_no_suggestion_without_two_width_classes(self):
        self.pdf.segments = [*_rect(100, 100, 300, 300), _raw(100, 200, 300, 200)]
        data = self.find()["data"]
        self.assertEqual(data["total_count"], 3)
        self.assertEqual(
            (data["filters"]["min_width"], data["filters"]["min_width_source"]),
            (None, "none"),
        )

    def test_exclude_thin_curves_must_be_true_or_false(self):
        self.pdf.segments = _rect(100, 100, 300, 300)
        for value in ("no", 0, 1):
            with self.subTest(value=value):
                self.assert_error(
                    "invalid_argument",
                    lambda *, value=value: self.find(exclude_thin_curves=value),
                )

    def test_too_many_segments_after_filtering_are_refused_but_filtered_ones_are_not(
        self,
    ):
        crowd = [
            _styled(10, 10 + i * 0.01, 600, 10 + i * 0.01, style=THIN_STYLE)
            for i in range(20001)
        ]
        self.pdf.segments = crowd
        self.assert_error("invalid_argument", self.find)
        self.assertEqual(self.find(min_width=1.0)["data"]["regions"], [])

    def stipple_page(self, clusters, per_cluster):

        rng = NonCryptographicRandom(7)
        page = _styled_rect(100, 100, 500, 500)
        page.append(_styled(120, 520, 480, 520, style=DASH_STYLE))
        for _ in range(clusters):
            cx, cy = rng.uniform(150, 450), rng.uniform(150, 450)
            for _ in range(per_cluster):
                x, y = cx + rng.uniform(-0.6, 0.6), cy + rng.uniform(-0.6, 0.6)
                page.append(
                    _styled(
                        x,
                        y,
                        x + rng.uniform(-0.12, 0.12),
                        y + rng.uniform(-0.12, 0.12),
                        style=THIN_STYLE,
                    )
                )
        return page

    def test_the_dashed_analysis_state_is_reported(self):
        self.pdf.segments = self.stipple_page(1, 20)
        seeded = self.find(seed_pts=[300, 300])["data"]
        self.assertEqual(seeded["dashed_analysis"], "complete")
        self.assertEqual(self.find()["data"]["dashed_analysis"], "not_run")

    def test_a_slow_dashed_analysis_stops_at_its_time_budget(self):
        # The analysis reads a clock that moves by a fixed step at each read: at 1 s a
        # read the 20 s budget ends within 22 reads; a clock that stands still lets
        # the same page finish, which takes more reads than that.
        self.pdf.segments = self.stipple_page(1, 300)
        for step, status in ((1.0, "skipped_time_budget"), (0.0, "complete")):
            with self.subTest(step=step):
                start = time.monotonic()
                clock = mock.Mock(side_effect=itertools.count(start, step))
                with (
                    mock.patch.object(
                        module, "time", SimpleNamespace(monotonic=lambda now=start: now)
                    ),
                    mock.patch.object(
                        dashed_module, "time", SimpleNamespace(monotonic=clock)
                    ),
                ):
                    data = self.find(seed_pts=[300, 300], min_width=1.0)["data"]
                self.assertEqual(data["dashed_analysis"], status)
                self.assertEqual(data["region_search"], "complete")
                self.assertEqual(len(data["regions"]), 1)
                if step:
                    self.assertLessEqual(clock.call_count, 22)
                else:
                    self.assertGreater(clock.call_count, 22)

    def test_non_finite_segments_do_not_count_toward_the_early_cap(self):
        unbounded = float("inf")
        self.pdf.segments = _styled_rect(100, 100, 500, 500) + [
            _styled(150, 150, unbounded, 150) for _ in range(20001)
        ]
        data = self.find(seed_pts=[300, 300], min_width=1.0)["data"]
        self.assertEqual(len(data["regions"]), 1)

    def test_over_the_cap_seeded_calls_are_refused_before_the_dashed_analysis(self):
        crowd = [
            _styled(10, 10 + i * 0.01, 600, 10 + i * 0.01, style=THIN_STYLE)
            for i in range(20001)
        ]
        self.pdf.segments = crowd
        with mock.patch.object(
            module, "dashed_boundary", side_effect=AssertionError("dashed analysis ran")
        ) as dashed:
            with self.assertRaises(module.AiTakeoffRequestError) as raised:
                self.find(seed_pts=[300, 300], min_width=0)
            self.assertEqual(raised.exception.code, "invalid_argument")
            self.assertIn("20000", raised.exception.message)
            self.assertEqual(dashed.call_count, 0)


class RegionSimplificationTests(ProposalTestCase):
    def propose(self, region_id):
        return self.service_m1b.propose_element(
            "slab",
            "p1",
            options=ElementOptions(
                region_id=region_id, thickness_in=8.0, top_elev_in=0.0
            ),
        )

    def test_a_dense_traced_outline_is_simplified_before_the_proposal(self):
        count = 2500
        points = [
            (
                320 + 260 * math.cos(2 * math.pi * i / count),
                370 + 260 * math.sin(2 * math.pi * i / count),
            )
            for i in range(count)
        ]
        self.pdf.segments = [
            _raw(*a, *b) for a, b in zip(points, points[1:] + points[:1], strict=False)
        ]
        (region,) = self.service_m1b.find_regions(
            self.snapshot(),
            [50, 50, 600, 700],
            options=RegionSearchOptions(seed_pts=[320, 370], min_width=0),
        )["data"]["regions"]
        self.assertEqual(len(region["polygon_ost"]) // 2, count)
        data = self.propose(region["id"])["data"]
        geometry = data["geometry"]
        self.assertEqual(geometry["outline_vertices"][0], count)
        self.assertLess(geometry["outline_vertices"][1], 2000)
        self.assertLessEqual(abs(geometry["area_change_pct"]), 0.1)
        self.assertEqual(geometry["area_change_pct"], -0.0401)
        self.assertEqual(geometry["hole_vertices"], [0, 0])
        self.assertEqual(geometry["holes_dropped"], 0)
        self.assertEqual(
            data["takeoffs"][0]["vertex_count"], geometry["outline_vertices"][1]
        )
        self.assertAlmostEqual(
            data["quantity_delta"][0]["area_sf"],
            region["area_sf"],
            delta=region["area_sf"] * 0.001,
        )

    def test_the_element_proposal_can_be_split_for_a_worker(self):
        self.pdf.segments = _rect(100, 100, 300, 300)
        (region,) = self.service_m1b.find_regions(
            self.snapshot(),
            [50, 50, 600, 700],
            options=RegionSearchOptions(seed_pts=[200, 200], min_width=0),
        )["data"]["regions"]
        before = len(
            self.store.open_for_bid(
                self.project.bid_ref.file_path, self.project.bid_ref.bid_uid
            )
        )
        finish = self.service_m1b.plan_element(
            "slab",
            "p1",
            options=ElementOptions(
                region_id=region["id"], thickness_in=8.0, top_elev_in=0.0
            ),
        )
        self.assertEqual(
            len(
                self.store.open_for_bid(
                    self.project.bid_ref.file_path, self.project.bid_ref.bid_uid
                )
            ),
            before,
        )
        data = finish()["data"]
        self.assertEqual(data["geometry"]["holes_dropped"], 0)
        self.assertEqual(
            len(
                self.store.open_for_bid(
                    self.project.bid_ref.file_path, self.project.bid_ref.bid_uid
                )
            ),
            before + 1,
        )
        self.assert_error(
            "not_found",
            lambda: self.service_m1b.plan_element(
                "slab", "p1", options=ElementOptions(region_id="r-missing")
            ),
        )

    def test_a_traced_hole_that_crosses_its_outline_is_left_out_and_recorded(self):
        record = _RegionRecord(
            "p1",
            (0.0, 0.0, 480.0, 0.0, 480.0, 360.0, 0.0, 360.0),
            (
                (100.0, 100.0, 160.0, 100.0, 160.0, 160.0, 100.0, 160.0),
                (-10.0, 200.0, 50.0, 200.0, 50.0, 250.0, -10.0, 250.0),
            ),
            (),
            False,
            K,
        )
        region_id = self.service_m1b._store_region(record)
        data = self.propose(region_id)["data"]
        self.assertEqual(data["takeoffs"][0]["hole_count"], 1)
        self.assertEqual(data["geometry"]["holes_dropped"], 1)
        (other,) = data["assumptions"]
        self.assertEqual((other["subject"], other["impact"]), ("other", IMPACT_NORMAL))
        self.assertIn("1 traced hole", other["reason"]["value"])
        self.assertEqual(data["blocking_assumption_ids"], [])

    def test_given_polygons_are_not_simplified(self):
        noisy = [0.0, 0.0, 240.0, 0.1, 480.0, 0.0, 480.0, 360.0, 0.0, 360.0]
        data = self.service_m1b.propose_element(
            "slab",
            "p1",
            options=ElementOptions(
                polygon_ost=noisy, thickness_in=8.0, top_elev_in=0.0
            ),
        )["data"]
        self.assertEqual(data["takeoffs"][0]["vertex_count"], 5)
        self.assertNotIn("geometry", data)


class RasterRegionTests(ProposalTestCase):
    RING = ((10.0, 10.0), (20.0, 10.0), (20.0, 20.0), (10.0, 20.0))

    def find(self, gap_close_in=0.0):
        return self.service_m1b.find_regions(
            self.snapshot(),
            [0, 0, 600, 700],
            options=RegionSearchOptions(gap_close_in=gap_close_in, seed_pts=[15, 15]),
        )

    def test_raster_regions_scale_to_ost_inches(self):
        self.raster_result = RasterResult(self.RING, False)
        (region,) = self.find()["data"]["regions"]
        self.assertEqual(
            region["polygon_ost"], [value * K for point in self.RING for value in point]
        )
        self.assertEqual(region["area_sf"], 0.3086)
        self.assertEqual((region["holes_ost"], region["gaps"]), ([], []))
        self.assertIsNone(region["unlocated_gaps_up_to_in"])
        self.assertFalse(region["leak_risk"])

    def test_the_raster_pen_covers_the_closing_gap(self):
        self.raster_result = RasterResult(self.RING, False)
        self.find()
        self.find(gap_close_in=6.0)
        self.assertEqual([call[2] for call in self.raster_calls], [1.0, 6.0 / K])
        self.assertEqual(
            self.raster_calls[0][:2], ((0.0, 0.0, 600.0, 700.0), (15.0, 15.0))
        )

    def test_no_raster_fill_means_no_region(self):
        result = self.find()
        self.assertEqual(result["status"], "empty")
        self.assertEqual(result["data"]["regions"], [])
        self.assertEqual(len(self.raster_calls), 1)

    def test_a_leaking_raster_region_cannot_be_proposed(self):
        self.raster_result = RasterResult(self.RING, True)
        (region,) = self.find()["data"]["regions"]
        self.assertTrue(region["leak_risk"])
        self.assert_error(
            "invalid_geometry",
            lambda: self.service_m1b.propose_element(
                "slab",
                "p1",
                options=ElementOptions(
                    region_id=region["id"], thickness_in=8.0, top_elev_in=0.0
                ),
            ),
        )


class ElementArgumentTests(ProposalTestCase):
    def propose(self, **kwargs):
        arguments = {"polygon_ost": SQUARE, "thickness_in": 8.0, "top_elev_in": 0.0}
        arguments.update(kwargs)
        return self.service_m1b.propose_element(
            "slab", "p1", options=ElementOptions(**arguments)
        )

    def test_thickness_bounds(self):
        for thickness in (0.5, 120, 120.0):
            with self.subTest(thickness=thickness):
                data = self.propose(thickness_in=thickness)["data"]
                self.assertEqual(
                    data["conditions"][0]["thickness_in"], float(thickness)
                )
                self.proposals.discard(data["changeset_id"])
        for thickness in (0, 0.0, -0.5, 120.0001, float("nan"), True, "8"):
            with self.subTest(thickness=thickness):
                self.assert_error(
                    "invalid_argument",
                    lambda *, thickness=thickness: self.propose(thickness_in=thickness),
                )

    def test_top_elevation_bounds(self):
        for top in (100000.0, -100000, 0):
            with self.subTest(top=top):
                data = self.propose(top_elev_in=top)["data"]
                self.assertEqual(data["conditions"][0]["top_elev_in"], float(top))
                self.proposals.discard(data["changeset_id"])
        for top in (100000.5, -100001.0, float("nan"), float("inf"), False):
            with self.subTest(top=top):
                self.assert_error(
                    "invalid_argument", lambda *, top=top: self.propose(top_elev_in=top)
                )

    def test_polygons_must_be_lists_of_numbers(self):
        for polygon, message in (
            ("0,0,1,1", "polygon_ost needs a list of numbers"),
            (tuple(SQUARE), "polygon_ost needs a list of numbers"),
            ([0, 0, "1", 0, 1, 1], "polygon_ost must be a number"),
        ):
            with self.subTest(polygon=polygon):
                error = self.assert_error(
                    "invalid_argument",
                    lambda *, polygon=polygon: self.propose(polygon_ost=polygon),
                )
                self.assertEqual(error.message, message)

    def test_unscaled_pages_cannot_take_elements(self):
        self.project.pages[1] = replace(self.project.pages[1], scale_factor2=0.0)
        self.assert_error("scale_unset", self.propose)
        self.assertEqual(self.store.open_for_bid(ACCESS_PATH, "{BID-1}"), ())

    def test_an_existing_condition_needs_no_new_condition_or_assumptions(self):
        data = self.propose(condition_uid="C9", thickness_in=None, top_elev_in=None)[
            "data"
        ]
        self.assertEqual(data["conditions"], [])
        self.assertEqual(data["assumptions"], [])
        self.assertEqual(data["takeoffs"][0]["condition_key"], "existing:C9")
        self.assertEqual(data["summary"]["value"], "Slab on page p1")

    def test_quantity_deltas_are_rounded_to_four_decimals(self):
        data = self.propose(
            polygon_ost=[0.0, 0.0, 100.0, 0.0, 100.0, 100.0, 0.0, 100.0]
        )
        (delta,) = data["data"]["quantity_delta"]
        self.assertEqual((delta["area_sf"], delta["volume_cy"]), (69.4444, 1.7147))

    def test_changesets_record_the_open_bid(self):
        uid = self.propose()["data"]["changeset_id"]
        stored = self.store.get(uid)
        self.assertEqual((stored.database_id, stored.bid_uid), (ACCESS_PATH, "{BID-1}"))

    def test_a_planned_changeset_keeps_the_bid_that_was_open_when_it_was_planned(self):
        plans = {
            "scale": self.service_m1b.plan_scale("p1", [0, 0], [100, 0], preset="1:12"),
            "element": self.service_m1b.plan_element(
                "slab", "p1", options=ElementOptions(polygon_ost=SQUARE)
            ),
        }
        self.project.bid_ref = BidRef("other.mdb", "{BID-2}")
        for name, finish in plans.items():
            with self.subTest(name):
                stored = self.store.get(finish()["data"]["changeset_id"])
                self.assertEqual(
                    (stored.database_id, stored.bid_uid), (ACCESS_PATH, "{BID-1}")
                )

    def test_given_holes_are_stored_and_taken_off_the_area(self):
        hole = [100.0, 50.0, 200.0, 50.0, 200.0, 90.0, 100.0, 90.0]
        data = self.propose(holes_ost=[hole])["data"]
        (takeoff,) = self.store.get(data["changeset_id"]).takeoffs
        self.assertEqual(takeoff.polygon, tuple(SQUARE))
        self.assertEqual(takeoff.holes, (tuple(hole),))
        self.assertEqual(data["takeoffs"][0]["hole_count"], 1)
        self.assertAlmostEqual(
            data["quantity_delta"][0]["area_sf"],
            (480 * 360 - 100 * 40) / 144.0,
            places=3,
        )

    def test_a_service_without_levels_knows_no_level_id(self):
        service = AiTakeoffProposalService(
            read_service=self.service,
            proposals=self.proposals,
            presets=PRESETS,
            raster_fill=self._raster,
        )
        error = self.assert_error(
            "invalid_argument",
            lambda: service.propose_element(
                "slab", "p1", options=ElementOptions(polygon_ost=SQUARE, level_id="L9")
            ),
        )
        self.assertEqual(error.message, "Unknown level_id")


class ChangesetToolArgumentTests(ProposalTestCase):
    def proposed(self):
        return self.service_m1b.propose_element(
            "slab", "p1", options=ElementOptions(polygon_ost=SQUARE)
        )["data"]["changeset_id"]

    def test_changeset_ids_are_required_text(self):
        service = self.service_m1b
        calls = {
            "update": lambda uid: service.update_assumption(
                uid, "add", subject="other", target_key="c1"
            ),
            "apply": service.apply_changeset,
            "discard": service.discard_changeset,
        }
        for name, call in calls.items():
            for uid in ("", "   ", None, 5):
                with self.subTest(call=name, uid=uid):
                    self.assert_error(
                        "invalid_argument", lambda *, call=call, uid=uid: call(uid)
                    )

    def test_unknown_changesets_are_not_found(self):
        service = self.service_m1b
        calls = {
            "add": lambda: service.update_assumption(
                "nope", "add", subject="other", target_key="c1"
            ),
            "revise": lambda: service.update_assumption(
                "nope", "revise", assumption_id="a1"
            ),
            "discard": lambda: service.discard_changeset("nope"),
        }
        for name, call in calls.items():
            with self.subTest(name):
                self.assert_error("not_found", call)

    def test_added_assumptions_default_to_empty_text(self):
        uid = self.proposed()
        data = self.service_m1b.update_assumption(
            uid, "add", subject="other", target_key="c1"
        )["data"]
        added = data["assumptions"][-1]
        self.assertEqual(
            (
                added["value"]["value"],
                added["reason"]["value"],
                added["sheet_ref"]["value"],
            ),
            ("", "", ""),
        )

    def test_target_and_assumption_ids_are_required(self):
        uid = self.proposed()
        self.assert_error(
            "invalid_argument",
            lambda: self.service_m1b.update_assumption(
                uid, "add", subject="other", target_key="  "
            ),
        )
        self.assert_error(
            "invalid_argument",
            lambda: self.service_m1b.update_assumption(uid, "revise", assumption_id=""),
        )
        self.assertEqual(len(self.store.get(uid).assumptions), 2)

    def test_closing_segment_assumptions_use_the_given_length(self):
        uid = self.proposed()
        long_gap = self.service_m1b.update_assumption(
            uid, "add", subject="closing_segment", target_key="c1", length_in=20
        )["data"]["assumptions"][-1]
        short_gap = self.service_m1b.update_assumption(
            uid, "add", subject="closing_segment", target_key="c1", length_in=6.0
        )["data"]["assumptions"][-1]
        self.assertEqual(
            (long_gap["impact"], short_gap["impact"]), (IMPACT_HIGH, IMPACT_NORMAL)
        )
        data = self.service_m1b.update_assumption(
            uid, "add", subject="closing_segment", target_key="c1"
        )["data"]
        unmeasured = data["assumptions"][-1]
        self.assertEqual(unmeasured["impact"], IMPACT_HIGH)
        self.assertEqual(
            data["blocking_assumption_ids"][-2:], [long_gap["id"], unmeasured["id"]]
        )
        self.assert_error(
            "invalid_argument",
            lambda: self.service_m1b.update_assumption(
                uid, "add", subject="closing_segment", target_key="c1", length_in="20"
            ),
        )

    def test_a_closing_length_that_is_not_positive_blocks_accept(self):
        uid = self.proposed()
        for length in (0, -60, -0.5):
            with self.subTest(length=length):
                data = self.service_m1b.update_assumption(
                    uid,
                    "add",
                    subject="closing_segment",
                    target_key="c1",
                    length_in=length,
                )["data"]
                added = data["assumptions"][-1]
                self.assertEqual(added["impact"], IMPACT_HIGH)
                self.assertIn(added["id"], data["blocking_assumption_ids"])

    def test_a_revision_refuses_a_length_and_keeps_the_assumption(self):
        uid = self.proposed()
        added = self.service_m1b.update_assumption(
            uid, "add", subject="closing_segment", target_key="c1", length_in=5
        )["data"]["assumptions"][-1]
        unmeasured = self.service_m1b.update_assumption(
            uid, "add", subject="closing_segment", target_key="c2"
        )["data"]["assumptions"][-1]
        before = self.store.get(uid)
        for item, length in ((added, 96), (unmeasured, 5), (unmeasured, "5")):
            with self.subTest(item=item["id"], length=length):
                refused = self.assert_error(
                    "invalid_argument",
                    lambda item=item, length=length: self.service_m1b.update_assumption(
                        uid,
                        "revise",
                        assumption_id=item["id"],
                        value="Closed across an opening",
                        reason="r",
                        length_in=length,
                    ),
                )
                self.assertEqual(refused.message, "length_in is only for op add")
                self.assertEqual(self.store.get(uid), before)
        revised = self.service_m1b.update_assumption(
            uid, "revise", assumption_id=unmeasured["id"], value="v", reason="r"
        )["data"]
        self.assertIn(unmeasured["id"], revised["blocking_assumption_ids"])

    def test_reported_statuses_are_returned_without_a_new_request(self):
        uid = self.service_m1b.propose_element(
            "slab",
            "p1",
            options=ElementOptions(
                polygon_ost=SQUARE, thickness_in=8.0, top_elev_in=0.0
            ),
        )["data"]["changeset_id"]
        self.service_m1b.apply_changeset(uid)
        self.store.approve(uid, confirmed_outlines=("t1",))
        applying = self.service_m1b.apply_changeset(uid)
        self.assertEqual(
            (applying["status"], applying["data"]["status"]), ("applying", "applying")
        )
        self.assertNotIn("message", applying["data"])
        self.assertNotIn("applied", applying["data"])
        record = AppliedChangeset(
            folder_uid="F1",
            created_folder=True,
            condition_uids=("C1",),
            takeoff_uids=("T1",),
        )
        self.store.mark_applied(uid, record)
        applied = self.service_m1b.apply_changeset(uid)
        self.assertEqual(applied["status"], "applied")
        self.assertEqual(
            applied["data"]["applied"],
            {"takeoff_uids": ["T1"], "condition_uids": ["C1"], "folder_uid": "F1"},
        )
        rejected = self.service_m1b.propose_element(
            "slab",
            "p1",
            options=ElementOptions(
                polygon_ost=SQUARE, thickness_in=8.0, top_elev_in=0.0
            ),
        )["data"]["changeset_id"]
        self.service_m1b.apply_changeset(rejected)
        self.store.reject(rejected)
        self.assertEqual(
            self.service_m1b.apply_changeset(rejected)["status"], "rejected"
        )

    def test_a_failed_or_undone_changeset_reports_its_status_without_a_new_request(
        self,
    ):
        def undo(uid):
            self.store.mark_applied(
                uid,
                AppliedChangeset(
                    folder_uid="F1",
                    created_folder=True,
                    condition_uids=("C1",),
                    takeoff_uids=("T1",),
                ),
            )
            self.store.mark_undone(uid)

        for status, close in (("failed", self.store.mark_failed), ("undone", undo)):
            with self.subTest(status):
                uid = self.service_m1b.propose_element(
                    "slab",
                    "p1",
                    options=ElementOptions(
                        polygon_ost=SQUARE, thickness_in=8.0, top_elev_in=0.0
                    ),
                )["data"]["changeset_id"]
                self.service_m1b.apply_changeset(uid)
                self.store.approve(uid, confirmed_outlines=("t1",))
                close(uid)
                result = self.service_m1b.apply_changeset(uid)
                self.assertEqual(
                    (result["status"], result["data"]["status"]), (status, status)
                )
                self.assertNotIn("message", result["data"])

    def test_omitted_assumption_arguments_are_refused_by_name(self):
        uid = self.proposed()
        for args, kwargs, expected in (
            (("revise",), {}, "assumption_id must be text"),
            (("add",), {"target_key": "c1"}, "Unknown subject"),
            (("add",), {"subject": "other"}, "target_key must be text"),
        ):
            with self.subTest(expected):
                error = self.assert_error(
                    "invalid_argument",
                    lambda *, args=args, kwargs=kwargs: (
                        self.service_m1b.update_assumption(uid, *args, **kwargs)
                    ),
                )
                self.assertEqual(error.message, expected)

    def test_a_finished_changeset_reports_its_status_even_when_applying_is_blocked_now(
        self,
    ):
        blocked = mock.Mock(return_value="")
        service = AiTakeoffProposalService(
            read_service=self.service,
            proposals=self.proposals,
            presets=PRESETS,
            raster_fill=self._raster,
            apply_blocked=blocked,
        )
        uid = service.propose_element(
            "slab",
            "p1",
            options=ElementOptions(
                polygon_ost=SQUARE, thickness_in=8.0, top_elev_in=0.0
            ),
        )["data"]["changeset_id"]
        service.apply_changeset(uid)
        self.store.approve(uid, confirmed_outlines=("t1",))
        self.store.mark_applied(
            uid,
            AppliedChangeset(
                folder_uid="F1",
                created_folder=True,
                condition_uids=("C1",),
                takeoff_uids=("T1",),
            ),
        )
        blocked.return_value = DATABASE_UNRESOLVED_MESSAGE
        result = service.apply_changeset(uid)
        self.assertEqual(
            (result["status"], result["data"]["status"]), ("applied", "applied")
        )


OUTLINE_STYLE = PdfPathStyleDto(mat.OUTLINE_WIDTH, (), 0x000000FF, 0, True, False)
RED_OUTLINE_STYLE = PdfPathStyleDto(mat.OUTLINE_WIDTH, (), 0xFF0000FF, 0, True, False)
MAT_BOX = [80, 80, 210, 290]
ROOM_BOX = [50, 50, 550, 350]
GAP_PTS = 39.0 / K


def _sf(area_pts):
    return area_pts * K * K / 144.0


def _mat_page(skip_on_top=(), style=OUTLINE_STYLE):
    dashes, arcs = mat.outline_segments(skip_on_top=skip_on_top)
    return [_styled(*segment, style=style) for segment in dashes + arcs] + [
        _styled(*segment) for segment in mat.wall_segments()
    ]


def _two_rooms(gap=GAP_PTS):
    return [
        _styled(*segment) for segment in mat.rect_segments((100, 100, 500, 300))
    ] + [
        _styled(300, 100, 300, 150),
        _styled(300, 150 + gap, 300, 300),
    ]


def _diagonal_edges(polygon):
    points = list(zip(polygon[0::2], polygon[1::2], strict=False))
    return [
        (a, b)
        for a, b in zip(points, points[1:] + points[:1], strict=False)
        if abs(a[0] - b[0]) > _AXIS_EPSILON and abs(a[1] - b[1]) > _AXIS_EPSILON
    ]


class DashedBoundaryTests(ProposalTestCase):
    def find(self, bbox=MAT_BOX, seed=mat.SEED, **kwargs):
        return self.service_m1b.find_regions(
            self.snapshot(),
            bbox,
            options=RegionSearchOptions(seed_pts=list(seed), **kwargs),
        )

    def propose(self, region_id):
        return self.service_m1b.propose_element(
            "slab",
            "p1",
            options=ElementOptions(
                region_id=region_id, thickness_in=30.0, top_elev_in=0.0
            ),
        )["data"]

    def test_boundary_kinds_must_be_a_list_of_known_kinds(self):
        self.pdf.segments = _mat_page()
        for bad in (["symbol"], [], "dashed", ("dashed",), [3], ["dashed", "hidden"]):
            with self.subTest(boundary_kinds=bad):
                self.assert_error(
                    "invalid_argument", lambda bad=bad: self.find(boundary_kinds=bad)
                )
        filters = self.find(boundary_kinds=["dashed", "wall", "dashed"])["data"][
            "filters"
        ]
        self.assertEqual(filters["boundary_kinds"], ["wall", "dashed"])
        self.assertEqual(filters["min_width_source"], "none")
        self.assertIsNone(filters["min_width"])

    def test_the_suggested_width_is_not_applied_to_boundary_kinds(self):
        walls = [_styled(400, 300 + i * 5, 450, 300 + i * 5) for i in range(25)]
        thin = [
            _styled(400, 450 + i * 5, 450, 450 + i * 5, style=THIN_STYLE)
            for i in range(25)
        ]
        self.pdf.segments = _mat_page() + walls + thin
        default = self.find()["data"]["filters"]
        self.assertEqual(
            (default["min_width"], default["min_width_source"]),
            (mat.OUTLINE_WIDTH, "suggested"),
        )
        filters = self.find(boundary_kinds=["dashed"])["data"]["filters"]
        self.assertEqual(
            (filters["min_width"], filters["min_width_source"]), (None, "none")
        )

    def test_the_default_call_is_unchanged_and_reports_the_ignored_outline(self):
        self.pdf.segments = _mat_page()
        data = self.find()["data"]
        self.assertIsNone(data["filters"]["boundary_kinds"])
        self.assertNotIn("kind", data["excluded"])
        self.assertEqual(data["dash_bridge_count"], 0)
        (region,) = data["regions"]
        self.assertEqual(region["method"], "vector")
        self.assertAlmostEqual(region["area_sf"], _sf(mat.wall_face_area()), delta=1e-3)
        self.assertFalse(region["leak_risk"])
        self.assertEqual(region["open_gaps"], [])
        self.assertAlmostEqual(
            region["dashed_outline"]["area_sf"],
            _sf(mat.outline_area()),
            delta=_sf(mat.outline_area()) * 0.005,
        )
        proposed = self.propose(region["id"])
        (ignored,) = proposed["assumptions"]
        self.assertEqual(
            (ignored["subject"], ignored["impact"], ignored["value"]["value"]),
            (
                "other",
                IMPACT_HIGH,
                AI_TAKEOFF_PROPOSAL_SERVICE_LABEL_DASHED_OUTLINE_IGNORED,
            ),
        )
        self.assertIn("mat, footing or below-grade", ignored["reason"]["value"])
        self.assertIn(
            f"{region['dashed_outline']['area_sf']:.1f} SF", ignored["reason"]["value"]
        )
        self.assertEqual(proposed["blocking_assumption_ids"], [ignored["id"]])

    def test_a_seed_inside_the_dashed_outline_returns_it_with_rounded_corners(self):
        self.pdf.segments = _mat_page()
        data = self.find(boundary_kinds=["dashed"])["data"]
        (region,) = data["regions"]
        expected = _sf(mat.outline_area())
        self.assertAlmostEqual(region["area_sf"], expected, delta=expected * 0.005)
        self.assertEqual(region["method"], "vector")
        self.assertEqual((region["gaps"], region["open_gaps"]), ([], []))
        self.assertFalse(region["leak_risk"])
        self.assertIsNone(region["dashed_outline"])
        self.assertGreaterEqual(
            len(_diagonal_edges(region["polygon_ost"])), 4 * mat.CORNER_PIECES
        )
        self.assertGreater(data["dash_bridge_count"], 0)
        self.assertEqual(data["excluded"]["kind"], len(mat.wall_segments()))
        self.assertEqual(data["excluded"]["dashed"], 0)
        self.assertEqual(self.propose(region["id"])["assumptions"], [])

    def test_a_crossing_dashed_line_does_not_cut_the_outline(self):
        self.pdf.segments = _mat_page() + [
            _styled(x, 180, x + 6, 180, style=OUTLINE_STYLE) for x in range(60, 230, 9)
        ]
        (region,) = self.find(boundary_kinds=["dashed"], bbox=[50, 80, 240, 290])[
            "data"
        ]["regions"]
        expected = _sf(mat.outline_area())
        self.assertAlmostEqual(region["area_sf"], expected, delta=expected * 0.005)

    def test_a_dashed_line_joined_to_the_outline_does_not_cut_it(self):
        crossing = mat.dash_line((100.0, 182.0), (188.44, 182.0), (5.0, 3.0))
        self.pdf.segments = _mat_page() + [
            _styled(*segment, style=OUTLINE_STYLE) for segment in crossing
        ]
        (region,) = self.find(boundary_kinds=["dashed"])["data"]["regions"]
        expected = _sf(mat.outline_area())
        self.assertAlmostEqual(region["area_sf"], expected, delta=expected * 0.005)
        (default,) = self.find()["data"]["regions"]
        self.assertAlmostEqual(
            default["dashed_outline"]["area_sf"], expected, delta=expected * 0.005
        )

    def test_dashed_corner_curves_stay_in_the_outline(self):
        dashes, arcs = mat.outline_segments()
        self.pdf.segments = [
            _styled(*segment, style=OUTLINE_STYLE) for segment in dashes
        ] + [_styled(*segment, style=OUTLINE_STYLE, curve=True) for segment in arcs]
        data = self.find(boundary_kinds=["wall", "dashed"])["data"]
        (region,) = data["regions"]
        expected = _sf(mat.outline_area())
        self.assertAlmostEqual(region["area_sf"], expected, delta=expected * 0.005)
        self.assertEqual(data["excluded"]["thin_curve"], 0)

    def test_walls_and_dashes_together_follow_the_walls(self):
        self.pdf.segments = _mat_page()
        data = self.find(boundary_kinds=["wall", "dashed"])["data"]
        (region,) = data["regions"]
        self.assertAlmostEqual(region["area_sf"], _sf(mat.wall_face_area()), delta=1e-3)
        self.assertIsNotNone(region["dashed_outline"])
        self.assertGreater(data["dash_bridge_count"], 0)
        self.assertEqual(data["excluded"]["kind"], 0)

    def test_a_given_width_never_drops_dashed_boundary_pieces(self):
        self.pdf.segments = _mat_page()
        (region,) = self.find(boundary_kinds=["dashed"], min_width=1.0)["data"][
            "regions"
        ]
        self.assertAlmostEqual(
            region["area_sf"],
            _sf(mat.outline_area()),
            delta=_sf(mat.outline_area()) * 0.005,
        )
        thin = self.find(boundary_kinds=["wall", "thin"], min_width=1.0)["data"]
        self.assertEqual(thin["excluded"]["kind"], len(_mat_page()) - 8)
        mixed = self.find(boundary_kinds=["wall", "dashed"], min_width=1.0)["data"]
        self.assertEqual((mixed["excluded"]["thin"], mixed["excluded"]["kind"]), (0, 0))

    def test_thin_curves_stay_out_of_thin_boundaries(self):
        swing = [
            _styled(130, 200, 135, 205, style=THIN_STYLE, curve=True),
            _styled(135, 205, 140, 212, style=THIN_STYLE, curve=True),
        ]
        self.pdf.segments = _mat_page() + swing
        data = self.find(boundary_kinds=["thin"])["data"]
        self.assertEqual(data["excluded"]["thin_curve"], 2)

    def test_a_gap_longer_than_the_pattern_gap_is_reported_with_its_end_points(self):
        self.pdf.segments = _mat_page(skip_on_top=(1,))
        box = ((80.0, 80.0), (210.0, 80.0), (210.0, 290.0), (80.0, 290.0))
        self.raster_result = RasterResult(box, True, 4.0)
        (region,) = self.find(boundary_kinds=["dashed"])["data"]["regions"]
        self.assertEqual(region["method"], "raster")
        self.assertTrue(region["leak_risk"])
        self.assertEqual(region["gaps"], [])
        (opening,) = region["open_gaps"]
        left, top = mat.OUTLINE[0] + mat.CORNER_RADIUS, mat.OUTLINE[1]
        self.assertEqual(
            sorted([opening["p1_pts"], opening["p2_pts"]]),
            [[left + 13.44, top], [left + 24.0, top]],
        )
        self.assertAlmostEqual(opening["length_in"], 10.56 * K, places=6)

    def test_colors_choose_the_dashed_outline(self):
        self.pdf.segments = _mat_page(style=RED_OUTLINE_STYLE)
        self.assertEqual(
            self.find(boundary_kinds=["dashed"], colors=["#000000"])["data"]["regions"],
            [],
        )
        (region,) = self.find(boundary_kinds=["dashed"], colors=["#ff0000"])["data"][
            "regions"
        ]
        self.assertAlmostEqual(
            region["area_sf"],
            _sf(mat.outline_area()),
            delta=_sf(mat.outline_area()) * 0.005,
        )

    def test_an_outline_within_half_a_percent_of_the_region_is_not_reported(self):
        outline = (100.0, 100.0, 300.0, 300.0)
        square = 200.0 * 200.0
        found = {}
        for radius in (10.0, 20.0):
            dashes, arcs = mat.outline_segments(outline=outline, radius=radius)
            self.pdf.segments = [
                _styled(*segment, style=OUTLINE_STYLE) for segment in dashes + arcs
            ] + [_styled(*segment) for segment in mat.rect_segments(outline)]
            (region,) = self.find(
                bbox=[80, 80, 320, 320], seed=(200, 200), min_width=1.0
            )["data"]["regions"]
            self.assertAlmostEqual(region["area_sf"], _sf(square), delta=1e-3)
            found[radius] = region["dashed_outline"]
            share = (square - mat.outline_area(outline, radius)) / square
            self.assertEqual(share > DASHED_MATCH_SHARE, radius == _MATCHING_RADIUS)
        self.assertIsNone(found[10.0])
        expected = _sf(mat.outline_area(outline, 20.0))
        self.assertAlmostEqual(found[20.0]["area_sf"], expected, delta=expected * 0.005)

    def test_huge_dash_gaps_neither_fail_nor_bridge_separate_outlines(self):
        for gap in (300.0, math.inf):
            with self.subTest(gap=gap):
                style = PdfPathStyleDto(0.5, (5.0, gap), 0x000000FF, 0, True, False)
                self.pdf.segments = _styled_rect(
                    100, 100, 200, 200, style=style
                ) + _styled_rect(240, 100, 340, 200, style=style)
                (region,) = self.find(
                    bbox=[0, 0, 600, 700], seed=(150, 150), boundary_kinds=["dashed"]
                )["data"]["regions"]
                self.assertAlmostEqual(region["area_sf"], _sf(100 * 100), delta=1e-3)
                self.assertEqual(
                    self.find(bbox=[0, 0, 600, 700], seed=(150, 150))["status"], "empty"
                )

    def test_a_dashed_outline_too_complex_to_trace_is_skipped(self):
        self.pdf.segments = _mat_page()
        real = module.find_planar_regions_report

        def traced(segments, *args, **kwargs):
            if "symbol_max" not in kwargs:
                raise _too_many()
            return real(segments, *args, **kwargs)

        with mock.patch.object(module, "find_planar_regions_report", traced):
            (region,) = self.find()["data"]["regions"]
        self.assertIsNone(region["dashed_outline"])


class LeakGuardTests(ProposalTestCase):
    def find(self, seed=(200, 200), **kwargs):
        return self.service_m1b.find_regions(
            self.snapshot(),
            ROOM_BOX,
            options=RegionSearchOptions(seed_pts=list(seed), **kwargs),
        )

    def test_two_rooms_joined_by_a_39_in_gap_are_never_silently_merged(self):
        self.pdf.segments = _two_rooms()
        for max_gap in (0.0, 36.0, 48.0):
            with self.subTest(max_gap=max_gap):
                (region,) = self.find(max_gap_in=max_gap)["data"]["regions"]
                self.assertTrue(region["leak_risk"], max_gap)
                (opening,) = region["open_gaps"]
                self.assertEqual(
                    sorted([opening["p1_pts"], opening["p2_pts"]]),
                    [[300.0, 150.0], [300.0, 150.0 + GAP_PTS]],
                )
                self.assertAlmostEqual(opening["length_in"], 39.0, places=6)
        data = self.service_m1b.propose_element(
            "slab",
            "p1",
            options=ElementOptions(
                region_id=region["id"], thickness_in=4.0, top_elev_in=0.0
            ),
        )["data"]
        (open_gap,) = data["assumptions"]
        self.assertEqual(
            (open_gap["subject"], open_gap["impact"], open_gap["value"]["value"]),
            (
                "other",
                IMPACT_HIGH,
                AI_TAKEOFF_PROPOSAL_SERVICE_LABEL_IN_OPENING_NOT_CLOSED.format(
                    length_in=39.0
                ),
            ),
        )
        self.assertIn("(300.0, 150.0) to (300.0, 208.5)", open_gap["reason"]["value"])
        self.assertEqual(data["blocking_assumption_ids"], [open_gap["id"]])

    def test_every_planar_pass_of_a_seeded_search_runs_under_its_deadline(self):
        self.pdf.segments = _two_rooms()
        deadlines = []
        real_split = planar_module._split_segments

        def split(*args, **kwargs):
            deadlines.append(
                args[4] if len(args) > _DEADLINE_ARG_INDEX else kwargs.get("deadline")
            )
            return real_split(*args, **kwargs)

        with mock.patch.object(planar_module, "_split_segments", split):
            (region,) = self.find()["data"]["regions"]
        self.assertTrue(region["leak_risk"])
        self.assertEqual(len(deadlines), 3)
        self.assertNotIn(None, deadlines)
        self.assertEqual(len(set(deadlines)), 1)

    def test_an_open_gap_assumption_blocks_approval_until_accepted(self):
        self.pdf.segments = _two_rooms()
        (region,) = self.find(max_gap_in=36.0)["data"]["regions"]
        data = self.service_m1b.propose_element(
            "slab",
            "p1",
            options=ElementOptions(
                region_id=region["id"], thickness_in=4.0, top_elev_in=0.0
            ),
        )["data"]
        changeset_id = data["changeset_id"]
        (open_gap,) = data["assumptions"]
        self.assertEqual(
            self.service_m1b.apply_changeset(changeset_id)["status"],
            STATUS_PENDING_APPROVAL,
        )
        with self.assertRaises(ChangesetError) as refused:
            self.store.approve(changeset_id)
        self.assertEqual(refused.exception.code, ERROR_ASSUMPTION_UNRESOLVED)
        self.store.accept_assumption(changeset_id, open_gap["id"])
        self.assertEqual(self.store.approve(changeset_id).status, STATUS_APPLYING)
        self.assertEqual(
            [item.uid for item in self.store.get(changeset_id).assumptions],
            [open_gap["id"]],
        )

    def test_a_closed_room_has_no_open_gaps(self):
        self.pdf.segments = [
            _styled(*segment) for segment in mat.rect_segments((100, 100, 300, 300))
        ]
        (region,) = self.find()["data"]["regions"]
        self.assertEqual(region["open_gaps"], [])
        self.assertFalse(region["leak_risk"])

    def test_openings_wider_than_the_check_are_not_reported(self):
        self.pdf.segments = _two_rooms(gap=LEAK_GAP_MAX_IN / K + 1.0)
        (region,) = self.find()["data"]["regions"]
        self.assertEqual(region["open_gaps"], [])
        self.pdf.segments = _two_rooms(gap=LEAK_GAP_MAX_IN / K - 1.0)
        (region,) = self.find()["data"]["regions"]
        (opening,) = region["open_gaps"]
        self.assertAlmostEqual(opening["length_in"], LEAK_GAP_MAX_IN - K, places=6)

    def test_only_the_opening_to_a_second_area_is_reported(self):
        self.pdf.segments = [
            *_two_rooms(),
            _styled(120, 100, 120, 115),
            _styled(120, 115, 108, 115),
        ]
        (region,) = self.find()["data"]["regions"]
        (opening,) = region["open_gaps"]
        self.assertAlmostEqual(opening["length_in"], 39.0, places=6)

    def test_only_a_gap_longer_than_one_point_is_an_opening(self):
        # AGENTS.md: the guard looks for openings "longer than 1 pt".
        for gap, reported in ((0.8, False), (1.0, False), (1.2, True), (3.0, True)):
            with self.subTest(gap=gap):
                self.pdf.segments = _two_rooms(gap=gap)
                (region,) = self.find()["data"]["regions"]
                self.assertEqual(len(region["open_gaps"]), int(reported))
                self.assertEqual(region["leak_risk"], reported)
                if reported:
                    self.assertAlmostEqual(
                        region["open_gaps"][0]["length_in"], gap * K, places=6
                    )

    def test_the_opening_check_does_not_bridge_gaps_the_region_was_not_traced_with(
        self,
    ):
        # The wall stub at x=200 ends 0.8 pt short of the floor. Bridging it in the
        # opening check would cut the seed's side off from the opening at x=300, so
        # the check must split the region under the same (unbridged) geometry.
        self.pdf.segments = [
            _styled(100, 100, 500, 100),
            _styled(500, 100, 500, 300),
            _styled(500, 300, 200, 300),
            _styled(200, 300, 100, 300),
            _styled(100, 300, 100, 100),
            _styled(300, 100, 300, 150),
            _styled(300, 150 + GAP_PTS, 300, 300),
            _styled(200, 100, 200, 299.2),
        ]
        (region,) = self.find(seed=(150, 200))["data"]["regions"]
        self.assertAlmostEqual(region["area_sf"], _sf(400 * 200), places=3)
        (opening,) = region["open_gaps"]
        self.assertAlmostEqual(opening["length_in"], 39.0, places=6)

    def test_an_opening_is_reported_when_the_area_beyond_it_is_exactly_five_percent(
        self,
    ):
        # AGENTS.md: reported "when the seed's face shrinks by at least 5% and the
        # area beyond that opening ... is at least 5% of the region". The region is
        # 400 x 200 = 80000, so a partition at x=480 leaves exactly 76000 and 4000.
        for partition, reported in ((478, True), (480, True), (482, False)):
            with self.subTest(partition=partition):
                self.pdf.segments = [
                    _styled(*segment)
                    for segment in mat.rect_segments((100, 100, 500, 300))
                ] + [
                    _styled(partition, 100, partition, 150),
                    _styled(partition, 150 + GAP_PTS, partition, 300),
                ]
                (region,) = self.find()["data"]["regions"]
                self.assertEqual(len(region["open_gaps"]), int(reported))

    def test_an_opening_the_region_closed_is_not_reported_again(self):
        self.pdf.segments = [
            _styled(100, 100, 500, 100),
            _styled(500, 100, 500, 300),
            _styled(500, 300, 100, 300),
            _styled(100, 300, 100, 210),
            _styled(100, 190, 100, 100),
            _styled(300, 100, 300, 150),
            _styled(300, 150 + GAP_PTS, 300, 300),
        ]
        (region,) = self.find(max_gap_in=20.0)["data"]["regions"]
        (door,) = region["gaps"]
        self.assertAlmostEqual(door["length_in"], 20.0 * K, places=6)
        (opening,) = region["open_gaps"]
        self.assertAlmostEqual(opening["length_in"], 39.0, places=6)

    def test_a_raster_region_that_matches_the_room_reports_no_opening(self):
        ring = ((100.0, 100.0), (300.0, 100.0), (300.0, 300.0), (100.0, 300.0))
        self.raster_result = RasterResult(ring, False, 4.0)
        self.pdf.segments = [
            _styled(100, 100, 170, 100),
            _styled(170 + GAP_PTS, 100, 300, 100),
            _styled(300, 100, 300, 300),
            _styled(300, 300, 100, 300),
            _styled(100, 300, 100, 100),
        ]
        (region,) = self.find()["data"]["regions"]
        self.assertEqual(region["method"], "raster")
        self.assertEqual(region["open_gaps"], [])

    def test_open_gaps_keep_the_closures_the_region_was_traced_with(self):
        segments = [
            (100.0, 100.0, 500.0, 100.0),
            (500.0, 100.0, 500.0, 300.0),
            (500.0, 300.0, 100.0, 300.0),
            (100.0, 300.0, 100.0, 220.0),
            (100.0, 180.0, 100.0, 100.0),
            (300.0, 100.0, 300.0, 150.0),
            (300.0, 150.0 + GAP_PTS, 300.0, 300.0),
        ]
        closure = (100.0, 180.0, 100.0, 220.0)
        report = module._planar(segments, 0.0, 48.0, [closure])
        region = module._smallest_containing(report.regions, (200.0, 200.0))
        choice = module._SeedChoice(report, region=region, closures=(closure,))
        (opening,), leak_guard = module._open_gaps(
            segments, choice, (200.0, 200.0), region.outer, K, 48.0
        )
        self.assertEqual(leak_guard, "complete")
        self.assertEqual(
            sorted([opening.p1, opening.p2]), [(300.0, 150.0), (300.0, 150.0 + GAP_PTS)]
        )

    def test_a_capped_double_wall_opening_is_reported(self):
        self.pdf.segments = [
            _styled(*segment) for segment in mat.rect_segments((100, 100, 500, 300))
        ] + [
            _styled(296, 100, 296, 150),
            _styled(296, 150, 304, 150),
            _styled(304, 150, 304, 100),
            _styled(296, 300, 296, 150 + GAP_PTS),
            _styled(296, 150 + GAP_PTS, 304, 150 + GAP_PTS),
            _styled(304, 150 + GAP_PTS, 304, 300),
        ]
        (region,) = self.find(max_gap_in=36.0)["data"]["regions"]
        self.assertTrue(region["leak_risk"])
        self.assertEqual(
            sorted(sorted([g["p1_pts"], g["p2_pts"]]) for g in region["open_gaps"]),
            [[[296.0, 150.0], [296.0, 150.0 + GAP_PTS]]],
        )

    def test_a_small_corner_split_off_by_a_stray_line_is_not_a_leak(self):
        self.pdf.segments = [
            _styled(*segment) for segment in mat.rect_segments((100, 100, 300, 300))
        ] + [_styled(100, 120, 110, 120)]
        (region,) = self.find()["data"]["regions"]
        self.assertEqual(region["open_gaps"], [])
        self.assertFalse(region["leak_risk"])

    def test_an_opening_that_cannot_be_traced_is_skipped(self):
        self.pdf.segments = _two_rooms()
        real = module.find_planar_regions_report

        def traced(segments, *args, **kwargs):
            if kwargs.get("closures"):
                raise _too_many()
            return real(segments, *args, **kwargs)

        with mock.patch.object(module, "find_planar_regions_report", traced):
            data = self.find()["data"]
        (region,) = data["regions"]
        self.assertEqual(region["open_gaps"], [])
        self.assertIsNone(region["open_gap_count"])
        self.assertIsNone(region["leak_risk"])
        self.assertEqual(data["leak_guard"], "skipped_segment_cap")

    def test_a_raster_region_reports_an_opening_to_the_outside(self):
        ring = ((60.0, 60.0), (540.0, 60.0), (540.0, 340.0), (60.0, 340.0))
        self.raster_result = RasterResult(ring, False, 4.0)
        self.pdf.segments = [
            _styled(100, 100, 500, 100),
            _styled(100, 300, 500, 300),
            _styled(100, 100, 100, 300),
            _styled(300, 100, 300, 150),
            _styled(300, 150 + GAP_PTS, 300, 300),
        ]
        (region,) = self.find()["data"]["regions"]
        self.assertEqual(region["method"], "raster")
        self.assertEqual(region["open_gap_count"], 1)
        (opening,) = region["open_gaps"]
        self.assertAlmostEqual(opening["length_in"], 39.0, places=6)
        self.assertTrue(region["leak_risk"])
        data = self.service_m1b.propose_element(
            "slab",
            "p1",
            options=ElementOptions(
                region_id=region["id"], thickness_in=4.0, top_elev_in=0.0
            ),
        )["data"]
        self.assertEqual(
            [item["value"]["value"] for item in data["assumptions"]],
            [
                AI_TAKEOFF_PROPOSAL_SERVICE_LABEL_IN_OPENING_NOT_CLOSED.format(
                    length_in=39.0
                ),
                AI_TAKEOFF_PROPOSAL_SERVICE_LABEL_PITS_AND_COLUMNS_NOT_LEFT_OUT,
            ],
        )

    def test_region_records_default_to_no_warnings(self):
        record = _RegionRecord("p1", (), (), (), False, K)
        self.assertEqual((record.open_gaps, record.dashed_outline_sf), ((), None))
        self.assertEqual(module._region_warnings(record), ())


class DashedAnalysisBudgetTests(ProposalTestCase):
    find = FindRegionFilterTests.find

    def test_skipped_analysis_does_not_use_dashed_edges(self):
        self.pdf.segments = _styled_rect(100, 100, 500, 500, style=DASH_STYLE)
        with mock.patch.object(module, "DASHED_ANALYSIS_BUDGET_S", -1.0):
            data = self.find(boundary_kinds=["dashed"])["data"]
            seeded = self.find(boundary_kinds=["dashed"], seed_pts=[300, 300])["data"]
        self.assertEqual(data["dashed_analysis"], module.DASHED_ANALYSIS_SKIPPED)
        self.assertEqual(data["regions"], [])
        self.assertEqual(data["segment_count"], 0)
        self.assertEqual(data["dash_bridge_count"], 0)
        self.assertEqual(seeded["dashed_analysis"], module.DASHED_ANALYSIS_SKIPPED)
        self.assertEqual(seeded["regions"], [])

    def test_complete_analysis_still_uses_dashed_edges(self):
        self.pdf.segments = _styled_rect(100, 100, 500, 500, style=DASH_STYLE)
        data = self.find(boundary_kinds=["dashed"])["data"]
        self.assertEqual(data["dashed_analysis"], module.DASHED_ANALYSIS_COMPLETE)
        self.assertEqual(len(data["regions"]), 1)

    def test_dashed_outline_time_out_is_reported_as_skipped(self):
        self.pdf.segments = _styled_rect(100, 100, 500, 500)
        with mock.patch.object(
            module, "dashed_components", side_effect=DashedAnalysisTimeout("late")
        ):
            data = self.find(seed_pts=[300, 300])["data"]
        self.assertEqual(data["dashed_analysis"], module.DASHED_ANALYSIS_SKIPPED)
        self.assertEqual(len(data["regions"]), 1)

    def test_dashed_outline_shares_the_analysis_deadline(self):
        self.pdf.segments = _styled_rect(100, 100, 500, 500, style=DASH_STYLE)
        deadlines = {"boundary": [], "components": []}
        real_boundary = module.dashed_boundary
        real_components = module.dashed_components

        def boundary(lines, kinds, deadline=None):
            deadlines["boundary"].append(deadline)
            return real_boundary(lines, kinds, deadline)

        def components(lines, dashed, deadline=None):
            deadlines["components"].append(deadline)
            return real_components(lines, dashed, deadline)

        with (
            mock.patch.object(module, "dashed_boundary", boundary),
            mock.patch.object(module, "dashed_components", components),
        ):
            self.find(boundary_kinds=["dashed"], seed_pts=[300, 300])
        self.assertEqual(len(deadlines["boundary"]), 1)
        self.assertIsNotNone(deadlines["boundary"][0])
        self.assertEqual(len(deadlines["components"]), 2)
        self.assertEqual(set(deadlines["components"]), {deadlines["boundary"][0]})

    def test_non_finite_dashed_lines_are_ignored(self):
        rect = _styled_rect(100, 100, 500, 500)
        broken = [
            _styled(150, 150, float("inf"), 150, style=DASH_STYLE),
            _styled(float("-inf"), 160, 200, 160, style=DASH_STYLE),
        ]
        for options in (
            {},
            {"seed_pts": [300, 300]},
            {"boundary_kinds": ["wall", "dashed"]},
        ):
            with self.subTest(options=options):
                self.pdf.segments = rect
                expected = self.find(**dict(options))["data"]
                self.pdf.segments = rect + broken
                data = self.find(**dict(options))["data"]
                self.assertEqual(
                    [(r["polygon_ost"], r["area_sf"]) for r in data["regions"]],
                    [(r["polygon_ost"], r["area_sf"]) for r in expected["regions"]],
                )


def _pen(width):
    return PdfPathStyleDto(width, (), 0x000000FF, 0, True, False)


class WallWidthSuggestionTests(ProposalTestCase):
    find = FindRegionFilterTests.find

    def test_an_s101_like_sheet_keeps_its_walls(self):
        self.pdf.segments = [
            _styled(x1, y1, x2, y2, style=_pen(width))
            for x1, y1, x2, y2, width in wall_width_page()
        ]
        data = self.find(bbox=[0, 0, 1000, 1000])["data"]
        self.assertEqual(
            (data["filters"]["min_width"], data["filters"]["min_width_source"]),
            (WALL_WIDTH, "suggested"),
        )
        self.assertEqual(
            data["width_suggestion"], {"min_width": WALL_WIDTH, "reason": "suggested"}
        )
        self.assertEqual(data["total_count"], 13)
        self.assertEqual(data["excluded"]["thin"], 1000)

    def test_a_hairline_thin_bulk_keeps_the_walls(self):
        self.pdf.segments = [
            _styled(x1, y1, x2, y2, style=_pen(0.0 if width == THIN_WIDTH else width))
            for x1, y1, x2, y2, width in wall_width_page()
        ]
        data = self.find(bbox=[0, 0, 1000, 1000])["data"]
        self.assertEqual(
            data["width_suggestion"], {"min_width": WALL_WIDTH, "reason": "suggested"}
        )
        self.assertEqual(data["total_count"], 13)
        self.assertEqual(data["excluded"]["thin"], 1000)

    def test_wall_boundaries_keep_s101_walls_lighter_than_the_old_floor(self):
        self.pdf.segments = [
            _styled(x1, y1, x2, y2, style=_pen(width))
            for x1, y1, x2, y2, width in wall_width_page()
        ]
        data = self.find(bbox=[0, 0, 1000, 1000], boundary_kinds=["wall"])["data"]
        self.assertEqual(data["total_count"], 13)
        self.assertEqual(data["excluded"]["kind"], 1000)

    def test_low_confidence_suggests_no_filter_and_records_an_assumption(self):
        self.pdf.segments = _styled_rect(100, 100, 300, 250, style=_pen(0.5)) + [
            _styled(400, 100 + index * 3.0, 600, 100 + index * 3.0, style=_pen(0.6))
            for index in range(10)
        ]
        data = self.find()["data"]
        self.assertEqual(
            (data["filters"]["min_width"], data["filters"]["min_width_source"]),
            (None, "none"),
        )
        self.assertEqual(
            data["width_suggestion"], {"min_width": None, "reason": "no_clear_pen_step"}
        )
        proposal = self.service_m1b.propose_element(
            "slab",
            "p1",
            options=ElementOptions(
                region_id=data["regions"][0]["id"], thickness_in=8.0, top_elev_in=0.0
            ),
        )["data"]
        (note,) = proposal["assumptions"]
        self.assertEqual((note["subject"], note["impact"]), ("other", IMPACT_NORMAL))
        self.assertEqual(
            note["value"]["value"],
            AI_TAKEOFF_PROPOSAL_SERVICE_LABEL_NO_WALL_WIDTH_FILTER,
        )
        self.assertEqual(
            note["reason"]["value"],
            AI_TAKEOFF_PROPOSAL_SERVICE_MESSAGE_NO_STROKE_WIDTH_STANDS_CLEARLY_ABOVE,
        )
        self.assertEqual(proposal["blocking_assumption_ids"], [])

    def test_a_raster_region_also_records_that_no_width_filter_was_used(self):
        self.pdf.segments = _styled_rect(100, 100, 300, 250, style=_pen(0.5)) + [
            _styled(400, 100 + index * 3.0, 600, 100 + index * 3.0, style=_pen(0.6))
            for index in range(10)
        ]
        self.raster_result = RasterResult(
            ((440.0, 590.0), (460.0, 590.0), (460.0, 610.0), (440.0, 610.0)), False, 4.0
        )
        (region,) = self.find(seed_pts=[450, 600])["data"]["regions"]
        self.assertEqual(region["method"], "raster")
        proposal = self.service_m1b.propose_element(
            "slab",
            "p1",
            options=ElementOptions(
                region_id=region["id"], thickness_in=8.0, top_elev_in=0.0
            ),
        )["data"]
        self.assertEqual(
            [note["value"]["value"] for note in proposal["assumptions"]],
            [
                AI_TAKEOFF_PROPOSAL_SERVICE_LABEL_PITS_AND_COLUMNS_NOT_LEFT_OUT,
                AI_TAKEOFF_PROPOSAL_SERVICE_LABEL_NO_WALL_WIDTH_FILTER,
            ],
        )

    def test_walls_dominating_a_few_thin_lines_record_nothing(self):
        self.pdf.segments = _styled_rect(100, 100, 300, 250, style=_pen(2.0)) + [
            _styled(400, 100 + index * 3.0, 420, 100 + index * 3.0, style=_pen(0.25))
            for index in range(5)
        ]
        data = self.find()["data"]
        self.assertEqual(
            data["width_suggestion"],
            {"min_width": None, "reason": "light_pens_too_rare"},
        )
        proposal = self.service_m1b.propose_element(
            "slab",
            "p1",
            options=ElementOptions(
                region_id=data["regions"][0]["id"], thickness_in=8.0, top_elev_in=0.0
            ),
        )["data"]
        self.assertEqual(proposal["assumptions"], [])

    def test_a_given_width_one_pen_or_unstyled_lines_record_nothing(self):
        self.pdf.segments = _styled_rect(100, 100, 300, 250, style=_pen(0.24))
        given = self.find(min_width=0.1)["data"]
        self.assertIsNone(given["width_suggestion"])
        one_pen = self.find()["data"]
        self.assertEqual(
            one_pen["width_suggestion"], {"min_width": None, "reason": "single_pen"}
        )
        self.pdf.segments = _rect(100, 100, 300, 250)
        unstyled = self.find()["data"]
        self.assertEqual(
            unstyled["width_suggestion"],
            {"min_width": None, "reason": "no_stroke_widths"},
        )
        for data in (given, one_pen, unstyled):
            proposal = self.service_m1b.propose_element(
                "slab",
                "p1",
                options=ElementOptions(
                    region_id=data["regions"][0]["id"],
                    thickness_in=8.0,
                    top_elev_in=0.0,
                ),
            )["data"]
            self.assertEqual(proposal["assumptions"], [])


class RegionSearchBudgetTests(ProposalTestCase):
    find = FindRegionFilterTests.find

    def test_the_region_search_reports_complete_within_budget(self):
        self.pdf.segments = _rect(100, 100, 200, 200)
        result = self.find()
        self.assertEqual(result["data"]["region_search"], "complete")
        self.assertEqual(result["data"]["total_count"], 1)

    def test_a_dashed_outline_search_over_budget_reports_a_skip(self):
        self.pdf.segments = _mat_page()

        def timed_out(*_args, **_kwargs):
            msg = "late"
            raise RegionSearchTimeout(msg)

        with mock.patch.object(module, "find_planar_regions_report", timed_out):
            result = self.find(
                bbox=MAT_BOX, seed_pts=list(mat.SEED), boundary_kinds=["dashed"]
            )
        self.assertEqual(result["data"]["dashed_analysis"], "skipped_time_budget")
        self.assertEqual(result["data"]["region_search"], "skipped_time_budget")
        self.assertEqual(result["data"]["regions"], [])

    def sealed_page(self):
        self.pdf.segments = [
            _styled(100, 300, 200, 300),
            _styled(254, 300, 400, 300),
            _styled(100, 300, 100, 500),
            _styled(400, 300, 400, 500),
            _styled(100, 500, 400, 500),
        ]
        self.raster_result = RasterResult(
            ((100.0, 100.0), (400.0, 100.0), (400.0, 300.0), (100.0, 300.0)), False, 4.0
        )

    def test_the_raster_fill_and_sealed_openings_check_the_deadline(self):
        self.sealed_page()
        deadlines = []
        with mock.patch.object(module, "check_deadline", deadlines.append):
            (region,) = self.find(seed_pts=[250, 200], max_gap_in=40.0)["data"][
                "regions"
            ]
        self.assertEqual(region["method"], "raster")
        self.assertGreaterEqual(len(deadlines), 3)
        self.assertNotIn(None, deadlines)
        self.assertEqual(len(set(deadlines)), 1)

    def test_a_search_that_runs_out_of_time_returns_no_regions_and_a_matching_page_size(
        self,
    ):
        self.pdf.segments = _rect(100, 100, 200, 200)

        def expired(*_args, **_kwargs):
            msg = "late"
            raise RegionSearchTimeout(msg)

        with mock.patch.object(module, "_planar", expired):
            seeded = self.find(seed_pts=[150, 150])
            listed = self.find(limit=7)
        for result in (seeded, listed):
            data = result["data"]
            self.assertEqual(data["region_search"], "skipped_time_budget")
            self.assertEqual((data["regions"], data["total_count"]), ([], 0))
            self.assertEqual(result["status"], "empty")
            self.assertIsNone(result["meta"].get("next_cursor"))
        self.assertEqual(seeded["meta"]["limit"], 1)
        self.assertEqual(listed["meta"]["limit"], 7)
        self.assertEqual(seeded["meta"]["returned_count"], 0)
        self.assertEqual(seeded["meta"]["total_count"], 0)

    def test_an_expired_deadline_skips_the_raster_fill(self):
        self.sealed_page()

        def expired(_deadline):
            msg = "late"
            raise RegionSearchTimeout(msg)

        with mock.patch.object(module, "check_deadline", expired):
            result = self.find(seed_pts=[250, 200], max_gap_in=40.0)
        self.assertEqual(self.raster_calls, [])
        self.assertEqual(result["data"]["region_search"], "skipped_time_budget")
        self.assertEqual(result["data"]["regions"], [])

    def test_a_search_over_budget_is_skipped_instead_of_overrunning(self):
        self.pdf.segments = _rect(100, 100, 200, 200) + _rect(300, 100, 400, 200)
        with mock.patch.object(module, "REGION_SEARCH_BUDGET_S", -1.0):
            listed = self.find()
            seeded = self.find(seed_pts=[150, 150])
        for result in (listed, seeded):
            with self.subTest(seeded=result is seeded):
                self.assertEqual(result["status"], "empty")
                self.assertEqual(result["data"]["region_search"], "skipped_time_budget")
                self.assertEqual(result["data"]["regions"], [])
                self.assertEqual(result["data"]["total_count"], 0)
                self.assertIs(result["data"]["truncated"], False)
                self.assertEqual(result["data"]["suppressed_symbol_count"], 0)
                self.assertEqual(result["data"]["suppressed_symbols_pts"], [])


def _scattered(count, columns, left, width):
    pieces = []
    for index in range(count):
        x = left + (index % columns) * 6.0
        y = (index // columns) * 6.0
        angle = math.radians((index * 37) % 180)
        pieces.append(
            _styled(
                x,
                y,
                x + 4.0 * math.cos(angle),
                y + 4.0 * math.sin(angle),
                style=_pen(width),
            )
        )
    return pieces


class SegmentCapTests(ProposalTestCase):
    find = FindRegionFilterTests.find

    def crowded_page(self):
        thin = [
            _styled(0, 1300 + index * 2.0, 2000, 1300 + index * 2.0, style=_pen(0.25))
            for index in range(200)
        ]
        return (
            thin + _scattered(16000, 160, 0.0, 0.5) + _scattered(6000, 60, 1000.0, 1.0)
        )

    def test_a_page_over_the_cap_names_a_min_width_that_would_pass(self):
        self.pdf.segments = self.crowded_page()
        error = self.assert_error(
            "invalid_argument", lambda: self.find(bbox=[0, 0, 2000, 2000])
        )
        self.assertIn("More than 20000 line segments", error.message)
        hint = re.search(
            r"min_width 1 keeps (\d+) line segments and would pass", error.message
        )
        self.assertIsNotNone(hint)
        passed = self.find(bbox=[0, 0, 2000, 2000], min_width=1.0)["data"]
        self.assertEqual(passed["segment_count"], int(hint.group(1)))
        self.assertLessEqual(passed["segment_count"], 20000)

    def test_the_named_min_width_passes_when_widths_differ_past_six_digits(self):
        self.pdf.segments = _scattered(1000, 100, 1000.0, 0.2500001) + _scattered(
            19500, 150, 0.0, 0.2500004
        )
        error = self.assert_error(
            "invalid_argument",
            lambda: self.find(bbox=[0, 0, 2000, 2000], min_width=0.0),
        )
        hint = re.search(
            r"min_width (\S+) keeps (\d+) line segments and would pass", error.message
        )
        self.assertIsNotNone(hint, error.message)
        self.assertEqual(int(hint.group(2)), 19500)
        passed = self.find(bbox=[0, 0, 2000, 2000], min_width=float(hint.group(1)))
        self.assertEqual(passed["data"]["segment_count"], 19500)

    def test_naming_a_passing_min_width_takes_logarithmic_filter_passes(self):
        self.pdf.segments = [
            _styled(
                (index % 150) * 6.0,
                (index // 150) * 6.0,
                (index % 150) * 6.0 + 4.0,
                (index // 150) * 6.0 + 1.0,
                style=_pen(0.3 + index * 1e-5),
            )
            for index in range(20100)
        ]
        calls = []
        real_filter = module._filter_linework

        def counted(*args, **kwargs):
            calls.append(1)
            return real_filter(*args, **kwargs)

        with mock.patch.object(module, "_filter_linework", counted):
            error = self.assert_error(
                "invalid_argument",
                lambda: self.find(bbox=[0, 0, 2000, 2000], min_width=0.0),
            )
        self.assertIn("keeps 20000 line segments and would pass", error.message)
        self.assertLessEqual(len(calls), 1 + math.ceil(math.log2(20100)) + 1)

    def test_no_hint_when_the_only_passing_width_keeps_nothing(self):
        symbol = _styled_rect(1900, 1900, 1904, 1904, style=_pen(2.0), group="tag")
        self.pdf.segments = _scattered(20001, 150, 0.0, 0.5) + symbol
        error = self.assert_error(
            "invalid_argument",
            lambda: self.find(bbox=[0, 0, 2000, 2000], min_width=0.0),
        )
        self.assertEqual(
            error.message, "More than 20000 line segments; use a smaller bounding box."
        )
        self.assertNotIn("min_width", error.message)

    def test_no_hint_when_no_width_would_pass(self):
        self.pdf.segments = _scattered(20001, 150, 0.0, 1.0)
        error = self.assert_error(
            "invalid_argument", lambda: self.find(bbox=[0, 0, 2000, 2000])
        )
        self.assertEqual(
            error.message, "More than 20000 line segments; use a smaller bounding box."
        )
        self.assertNotIn("min_width", error.message)


class SeededSegmentCapTests(ProposalTestCase):
    find = FindRegionFilterTests.find
    sealed_page = RegionSearchBudgetTests.sealed_page
    BOX: ClassVar[list] = [0, 0, 2000, 2000]
    # The real cap is 20000 segments and each find over it takes 15 to 230 s of
    # planar-region work, so the normal suite lowers the cap through the two
    # module globals that carry it (the domain check and the service's hint) and
    # fills the page to exactly that cap. FullSizeSeededSegmentCapTests runs the
    # same scenarios at the real 20000 when OSTV_SLOW_TESTS is set.
    CAP = 300
    LOWER_THE_CAP = True

    def setUp(self):
        super().setUp()
        budget = mock.patch.object(module, "REGION_SEARCH_BUDGET_S", 1e6)
        budget.start()
        self.addCleanup(budget.stop)
        if self.LOWER_THE_CAP:
            for target in (planar_module, module):
                patch = mock.patch.object(target, "MAX_REGION_SEGMENTS", self.CAP)
                patch.start()
                self.addCleanup(patch.stop)
        self.assertEqual(planar_module.MAX_REGION_SEGMENTS, self.CAP)
        self.assertEqual(module.MAX_REGION_SEGMENTS, self.CAP)

    def fill_to(self, total, width=0.5):
        base = list(self.pdf.segments)
        self.pdf.segments = base + _scattered(total - len(base), 150, 1000.0, width)

    def test_a_closures_pass_over_the_cap_keeps_the_raster_region(self):
        for boundary_kinds in (None, ["wall", "thin"]):
            with self.subTest(boundary_kinds=boundary_kinds):
                self.sealed_page()
                self.fill_to(self.CAP)
                result = self.find(
                    bbox=self.BOX,
                    seed_pts=[250, 200],
                    max_gap_in=40.0,
                    min_width=0.0,
                    boundary_kinds=boundary_kinds,
                )
                data = result["data"]
                self.assertEqual(data["region_search"], "complete")
                (region,) = data["regions"]
                self.assertEqual(region["method"], "raster")
                self.assertEqual(data["segment_count"], self.CAP)
                self.assertEqual(data["closures"], "skipped_segment_cap")
                self.assertEqual(result["status"], "ok")

    def test_a_bridged_room_after_a_skipped_closures_pass_keeps_the_status(self):
        self.sealed_page()
        self.raster_result = RasterResult(
            ((100.0, 300.0), (400.0, 300.0), (400.0, 500.0), (100.0, 500.0)), False, 4.0
        )
        self.fill_to(self.CAP)
        result = self.find(
            bbox=self.BOX, seed_pts=[250, 400], max_gap_in=40.0, min_width=0.0
        )
        data = result["data"]
        self.assertEqual(data["region_search"], "complete")
        (region,) = data["regions"]
        self.assertEqual(region["method"], "vector")
        self.assertEqual(len(region["gaps"]), 1)
        self.assertEqual(data["closures"], "skipped_segment_cap")

    def test_the_closures_pass_reports_complete_or_not_run(self):
        self.sealed_page()
        seeded = self.find(seed_pts=[250, 200], max_gap_in=40.0)["data"]
        self.assertEqual(seeded["closures"], "complete")
        listed = self.find(max_gap_in=40.0)["data"]
        self.assertEqual(listed["closures"], "not_run")
        self.pdf.segments = _rect(100, 100, 200, 200)
        plain = self.find(seed_pts=[150, 150])["data"]
        self.assertEqual(plain["closures"], "not_run")

    def test_nothing_found_over_the_cap_is_still_refused_with_the_hint(self):
        self.pdf.segments = _styled_rect(100, 100, 300, 250) + _scattered(
            self.CAP + 1, 150, 1000.0, 0.25
        )
        self.raster_result = None
        error = self.assert_error(
            "invalid_argument",
            lambda: self.find(bbox=self.BOX, seed_pts=[250, 200], min_width=0.0),
        )
        self.assertIn(f"More than {self.CAP} line segments", error.message)
        self.assertIn("min_width 2 keeps 4 line segments and would pass", error.message)
        self.assertEqual(self.raster_calls, [])

    def test_a_leak_check_over_the_cap_is_reported_not_passed(self):
        self.pdf.segments = _two_rooms()
        self.fill_to(self.CAP, width=2.0)
        result = self.service_m1b.find_regions(
            self.snapshot(), self.BOX, options=RegionSearchOptions(seed_pts=[200, 200])
        )
        data = result["data"]
        self.assertEqual(data["region_search"], "complete")
        (region,) = data["regions"]
        self.assertEqual(data["leak_guard"], "skipped_segment_cap")
        self.assertIsNone(region["leak_risk"])
        proposal = self.service_m1b.propose_element(
            "slab",
            "p1",
            options=ElementOptions(
                region_id=region["id"], thickness_in=4.0, top_elev_in=0.0
            ),
        )["data"]
        (note,) = proposal["assumptions"]
        self.assertEqual(
            (note["subject"], note["impact"], note["value"]["value"]),
            (
                "other",
                IMPACT_HIGH,
                AI_TAKEOFF_PROPOSAL_SERVICE_LABEL_LEAK_CHECK_SKIPPED,
            ),
        )
        self.assertEqual(proposal["blocking_assumption_ids"], [note["id"]])

    def test_the_leak_check_reports_complete_or_not_run(self):
        self.pdf.segments = _two_rooms()
        seeded = self.service_m1b.find_regions(
            self.snapshot(), ROOM_BOX, options=RegionSearchOptions(seed_pts=[200, 200])
        )["data"]
        self.assertEqual(seeded["leak_guard"], "complete")
        self.assertIs(seeded["regions"][0]["leak_risk"], True)
        listed = self.service_m1b.find_regions(self.snapshot(), ROOM_BOX)["data"]
        self.assertEqual(listed["leak_guard"], "not_run")
        self.assertTrue(listed["regions"])
        for region in listed["regions"]:
            self.assertIsNone(region["open_gap_count"])
            self.assertIsNone(region["leak_risk"])
            self.assertEqual(region["open_gaps"], [])
        self.pdf.segments = _rect(100, 100, 200, 200)
        closed = self.service_m1b.find_regions(
            self.snapshot(), ROOM_BOX, options=RegionSearchOptions(seed_pts=[150, 150])
        )["data"]
        self.assertEqual(closed["leak_guard"], "complete")
        self.assertIs(closed["regions"][0]["leak_risk"], False)
        self.assertEqual(closed["regions"][0]["open_gap_count"], 0)


@skips.requires_slow_tests
class FullSizeSeededSegmentCapTests(SeededSegmentCapTests):
    CAP = 20000
    LOWER_THE_CAP = False


class ArgumentNameInErrorTests(ProposalTestCase):
    """A rejected argument is named in its message, so a client can fix it."""

    SQUARE: ClassVar[list] = [0.0, 0.0, 480.0, 0.0, 480.0, 360.0, 0.0, 360.0]

    def message(self, call, code="invalid_argument"):
        return self.assert_error(code, call).message

    def changeset(self):
        return self.service_m1b.propose_element(
            "slab", "p1", options=ElementOptions(polygon_ost=self.SQUARE)
        )["data"]["changeset_id"]

    def test_scale_arguments_are_named(self):
        propose = self.service_m1b.propose_scale
        cases = {
            "real_in": (
                lambda: propose("p1", [0, 0], [100, 0], real_in="x"),
                "real_in must be a number",
            ),
            "reason": (
                lambda: propose("p1", [0, 0], [100, 0], real_in=10.0, reason=5),
                "reason must be text",
            ),
            "sheet_ref": (
                lambda: propose("p1", [0, 0], [100, 0], real_in=10.0, sheet_ref=5),
                "sheet_ref must be text",
            ),
            "too close": (
                lambda: propose("p1", [0, 0], [0.5, 0], real_in=10.0),
                "p1_pts and p2_pts must be at least 1 point apart",
            ),
            "neither": (
                lambda: propose("p1", [0, 0], [100, 0]),
                "Give real_in, preset or both",
            ),
        }
        for label, (call, expected) in cases.items():
            with self.subTest(label):
                self.assertEqual(self.message(call), expected)

    def test_find_regions_arguments_are_named(self):
        def find(**kwargs):
            return lambda: self.service_m1b.find_regions(
                self.snapshot(),
                kwargs.pop("bbox", [0, 0, 600, 700]),
                options=RegionSearchOptions(**kwargs),
            )

        cases = {
            "bbox count": (find(bbox=[0, 0, 5]), "bbox_pts needs 4 numbers"),
            "bbox value": (find(bbox=[0, 0, 5, "x"]), "bbox_pts must be a number"),
            "seed": (find(seed_pts=[1]), "seed_pts needs 2 numbers"),
            "gap_close_in": (
                find(gap_close_in="x"),
                "gap_close_in must be a number",
            ),
            "max_gap_in negative": (
                find(max_gap_in=-1),
                "max_gap_in must be 0 or more",
            ),
            "both gaps": (
                find(gap_close_in=1, max_gap_in=2),
                "Give max_gap_in or gap_close_in, not two values",
            ),
            "min_width": (find(min_width="x"), "min_width must be a number"),
            "min_area_sf": (find(min_area_sf="x"), "min_area_sf must be a number"),
            "symbol_max_pts": (
                find(symbol_max_pts="x"),
                "symbol_max_pts must be a number",
            ),
            "exclude_dashed": (
                find(exclude_dashed="x"),
                "exclude_dashed must be true or false",
            ),
            "exclude_thin_curves": (
                find(exclude_thin_curves="x"),
                "exclude_thin_curves must be true or false",
            ),
            "colors": (
                find(colors="red"),
                "colors must be a list of #rrggbb values",
            ),
            "cursor": (find(cursor=5), "cursor must be text"),
            "limit zero": (
                find(limit=0),
                "limit must be a whole number from 1 to 50",
            ),
            "limit above the cap": (
                find(limit=51),
                "limit must be a whole number from 1 to 50",
            ),
            "boundary_kinds": (
                find(boundary_kinds=[]),
                "boundary_kinds must be a non-empty list of "
                + ", ".join(module.BOUNDARY_KINDS),
            ),
        }
        for label, (call, expected) in cases.items():
            with self.subTest(label):
                self.assertEqual(self.message(call), expected)

    def test_the_region_limit_accepts_exactly_one_to_fifty(self):
        self.pdf.segments = _rect(100, 100, 200, 200)
        for limit in (1, 50):
            with self.subTest(limit=limit):
                data = self.service_m1b.find_regions(
                    self.snapshot(),
                    [0, 0, 600, 700],
                    options=RegionSearchOptions(limit=limit),
                )["data"]
                self.assertEqual(data["total_count"], 1)

    def test_a_find_on_an_unscaled_page_says_to_set_the_scale_first(self):
        self.pdf.segments = _rect(100, 100, 200, 200)
        self.project.pages[1] = replace(self.project.pages[1], scale_factor1=0.0)
        self.assertEqual(
            self.message(
                lambda: self.service_m1b.find_regions(self.snapshot(), [0, 0, 5, 5]),
                "scale_unset",
            ),
            "Set the page scale first",
        )

    def test_element_arguments_are_named(self):
        propose = self.service_m1b.propose_element
        square = self.SQUARE
        cases = {
            "kind": (
                lambda: propose(
                    "wall", "p1", options=ElementOptions(polygon_ost=square)
                ),
                "kind must be slab",
            ),
            "geometry source": (
                lambda: propose("slab", "p1"),
                "Give exactly one of polygon_ost or region_id",
            ),
            "holes list": (
                lambda: propose(
                    "slab",
                    "p1",
                    options=ElementOptions(polygon_ost=square, holes_ost="x"),
                ),
                "holes_ost must be a list",
            ),
            "hole numbers": (
                lambda: propose(
                    "slab",
                    "p1",
                    options=ElementOptions(polygon_ost=square, holes_ost=[["x"]]),
                ),
                "holes_ost must be a number",
            ),
            "thickness": (
                lambda: propose(
                    "slab",
                    "p1",
                    options=ElementOptions(polygon_ost=square, thickness_in="x"),
                ),
                "thickness_in must be a number",
            ),
            "elevation": (
                lambda: propose(
                    "slab",
                    "p1",
                    options=ElementOptions(polygon_ost=square, top_elev_in="x"),
                ),
                "top_elev_in must be a number",
            ),
            "elevation range": (
                lambda: propose(
                    "slab",
                    "p1",
                    options=ElementOptions(polygon_ost=square, top_elev_in=10**9),
                ),
                "top_elev_in is out of range",
            ),
            "level": (
                lambda: propose(
                    "slab",
                    "p1",
                    options=ElementOptions(polygon_ost=square, level_id="L9"),
                ),
                "Unknown level_id",
            ),
            "level type": (
                lambda: propose(
                    "slab", "p1", options=ElementOptions(polygon_ost=square, level_id=5)
                ),
                "level_id must be text",
            ),
            "name": (
                lambda: propose(
                    "slab", "p1", options=ElementOptions(polygon_ost=square, name=5)
                ),
                "name must be text",
            ),
            "summary": (
                lambda: propose(
                    "slab", "p1", options=ElementOptions(polygon_ost=square, summary=5)
                ),
                "summary must be text",
            ),
            "condition": (
                lambda: propose(
                    "slab",
                    "p1",
                    options=ElementOptions(polygon_ost=square, condition_uid=5),
                ),
                "condition_uid must be text",
            ),
        }
        for label, (call, expected) in cases.items():
            with self.subTest(label):
                self.assertEqual(self.message(call), expected)

    def test_unscaled_pages_cannot_take_elements_and_say_why(self):
        self.project.pages[1] = replace(self.project.pages[1], scale_factor2=0.0)
        self.assertEqual(
            self.message(
                lambda: self.service_m1b.propose_element(
                    "slab", "p1", options=ElementOptions(polygon_ost=self.SQUARE)
                ),
                "scale_unset",
            ),
            "Set the page scale first",
        )

    def test_assumption_arguments_are_named(self):
        uid = self.changeset()
        update = self.service_m1b.update_assumption
        cases = {
            "op": (lambda: update(uid, "accept"), "op must be add or revise"),
            "subject": (
                lambda: update(uid, "add", subject="colour", target_key="c1"),
                "Unknown subject",
            ),
            "scale subject": (
                lambda: update(uid, "add", subject="scale", target_key="p1"),
                "The scale assumption cannot be added or revised; call propose_scale again",
            ),
            "length": (
                lambda: update(
                    uid,
                    "add",
                    subject="closing_segment",
                    target_key="c1",
                    length_in="x",
                ),
                "length_in must be a number",
            ),
            "target": (
                lambda: update(uid, "add", subject="other", target_key=5),
                "target_key must be text",
            ),
            "add value": (
                lambda: update(uid, "add", subject="other", target_key="c1", value=5),
                "value must be text",
            ),
            "add reason": (
                lambda: update(uid, "add", subject="other", target_key="c1", reason=5),
                "reason must be text",
            ),
            "add sheet": (
                lambda: update(
                    uid, "add", subject="other", target_key="c1", sheet_ref=5
                ),
                "sheet_ref must be text",
            ),
            "assumption id": (
                lambda: update(uid, "revise", assumption_id=5),
                "assumption_id must be text",
            ),
            "revise value": (
                lambda: update(uid, "revise", assumption_id="a1", value=5),
                "value must be text",
            ),
            "revise reason": (
                lambda: update(uid, "revise", assumption_id="a1", reason=5),
                "reason must be text",
            ),
            "changeset id": (
                lambda: update(5, "revise", assumption_id="a1"),
                "changeset_id must be text",
            ),
        }
        for label, (call, expected) in cases.items():
            with self.subTest(label):
                self.assertEqual(self.message(call), expected)

    def test_apply_and_discard_name_their_changeset_argument(self):
        for method in (
            self.service_m1b.apply_changeset,
            self.service_m1b.discard_changeset,
        ):
            for value in (5, "", "  ", None):
                with self.subTest(method=method.__name__, value=value):
                    self.assertEqual(
                        self.message(
                            lambda *, method=method, value=value: method(value)
                        ),
                        "changeset_id must be text",
                    )


class ProposalContractTests(ProposalTestCase):
    SQUARE: ClassVar[list] = [0.0, 0.0, 480.0, 0.0, 480.0, 360.0, 0.0, 360.0]

    def test_the_search_and_leak_limits_match_the_plan(self):
        self.assertEqual(module.MAX_SUPPRESSED_BOXES, 20)
        self.assertEqual(module.MAX_OPEN_GAPS, 20)
        self.assertEqual(module.OPENING_TOLERANCE_MIN_PTS, 1.0)
        self.assertEqual(module.OPENING_TOLERANCE_PX, 3.0)
        self.assertEqual(module.OPENING_SNAP_TOLERANCES, 3.0)
        self.assertEqual(module.OPENING_AREA_MATCH, 0.25)
        self.assertEqual(module.LEAK_SPLIT_SHARE, 0.05)
        self.assertEqual(module.REGION_SEARCH_BUDGET_S, 20.0)
        self.assertEqual(module.DASHED_ANALYSIS_BUDGET_S, 20.0)

    def test_internal_records_are_immutable(self):
        mutable = [
            name
            for name, value in vars(module).items()
            if isinstance(value, type)
            and value.__module__ == module.__name__
            and dataclasses.is_dataclass(value)
            and not value.__dataclass_params__.frozen
        ]
        self.assertEqual(mutable, [])

    def test_an_element_proposal_is_described_with_exactly_these_fields(self):
        data = self.service_m1b.propose_element(
            "slab",
            "p1",
            options=ElementOptions(
                polygon_ost=self.SQUARE,
                thickness_in=8.0,
                top_elev_in=1.0,
                name="N",
                summary="S",
            ),
        )["data"]
        data.pop("changeset_id")

        def text(value):
            return {"value": value, "untrusted": True, "truncated": False}

        self.assertEqual(
            data,
            {
                "status": "proposed",
                "kind": "elements",
                "summary": text("S"),
                "conditions": [
                    {
                        "key": "c1",
                        "name": text("N @T 0' - 1\""),
                        "thickness_in": 8.0,
                        "top_elev_in": 1.0,
                    }
                ],
                "takeoffs": [
                    {
                        "key": "t1",
                        "page_uid": "p1",
                        "condition_key": "c1",
                        "vertex_count": 4,
                        "hole_count": 0,
                    }
                ],
                "assumptions": [],
                "blocking_assumption_ids": [],
                "quantity_delta": [
                    {
                        "key": "c1",
                        "name": text("N @T 0' - 1\""),
                        "takeoff_count": 1,
                        "area_sf": 1200.0,
                        "volume_cy": 29.6296,
                    }
                ],
                "outlines_to_confirm": ["t1"],
                "outline_message": AI_TAKEOFF_PROPOSAL_SERVICE_MESSAGE_THESE_OUTLINES_WERE_NOT_CHECKED,
            },
        )

    def test_a_scale_proposal_is_described_with_exactly_these_fields(self):
        data = self.service_m1b.propose_scale("p1", [0, 0], [100, 0], real_in=10.0)[
            "data"
        ]
        self.assertEqual(
            data["scale"],
            {
                "page_uid": "p1",
                "sf1_sf2": [1.0, 7.2],
                "previous_sf1_sf2": [0.25, 12.0],
                "error_pct": 0.0,
                "dimension_check": None,
            },
        )
        (assumption,) = data["assumptions"]
        self.assertEqual(
            set(assumption),
            {
                "id",
                "subject",
                "target_key",
                "value",
                "reason",
                "sheet_ref",
                "impact",
                "status",
            },
        )
        self.assertEqual(assumption["target_key"], "p1")

    def test_a_find_answers_with_exactly_these_fields_and_one_region(self):
        self.pdf.segments = _rect(100, 100, 200, 200)
        result = self.service_m1b.find_regions(self.snapshot(), [0, 0, 600, 700])
        self.assertEqual(
            list(result["data"]),
            [
                "page_uid",
                "regions",
                "truncated",
                "total_count",
                "filters",
                "segment_count",
                "dash_bridge_count",
                "dashed_analysis",
                "region_search",
                "closures",
                "leak_guard",
                "width_suggestion",
                "excluded",
                "suppressed_symbol_count",
                "suppressed_symbols_pts",
                "extraction_truncated",
                "extraction_scope",
                "coordinate_space",
            ],
        )
        self.assertEqual(result["data"]["page_uid"], "p1")
        self.assertEqual(
            result["meta"],
            {
                "limit": 50,
                "returned_count": 1,
                "total_count": 1,
                "truncated": False,
                "has_more": False,
                "next_cursor": None,
            },
        )

    def test_the_region_cache_is_read_and_written_under_the_lock(self):
        service = self.service_m1b
        locked = []

        class WatchedRegions(type(service._regions)):
            def __setitem__(self, key, value):
                locked.append(("store", service._lock.locked()))
                super().__setitem__(key, value)

            def get(self, key, default=None):
                locked.append(("read", service._lock.locked()))
                return super().get(key, default)

        service._regions = WatchedRegions()
        self.pdf.segments = _rect(100, 100, 200, 200)
        (region,) = service.find_regions(self.snapshot(), [0, 0, 600, 700])["data"][
            "regions"
        ]
        service.propose_element(
            "slab", "p1", options=ElementOptions(region_id=region["id"])
        )
        self.assertEqual(locked, [("store", True), ("read", True)])


class ProposalWordingTests(ProposalTestCase):
    def test_missing_thickness_and_elevation_become_open_assumptions_with_their_reason(
        self,
    ):
        data = self.service_m1b.propose_element(
            "slab",
            "p1",
            options=ElementOptions(
                polygon_ost=[0.0, 0.0, 480.0, 0.0, 480.0, 360.0, 0.0, 360.0]
            ),
        )["data"]
        rows = [
            (
                a["subject"],
                a["target_key"],
                a["value"]["value"],
                a["reason"]["value"],
                a["sheet_ref"]["value"],
            )
            for a in data["assumptions"]
        ]
        self.assertEqual(
            rows,
            [
                (
                    "thickness",
                    "c1",
                    "",
                    AI_TAKEOFF_PROPOSAL_SERVICE_MESSAGE_THE_SLAB_THICKNESS_WAS_NOT_GIVEN,
                    "",
                ),
                (
                    "top_elevation",
                    "c1",
                    "",
                    AI_TAKEOFF_PROPOSAL_SERVICE_MESSAGE_THE_TOP_ELEVATION_WAS_NOT_GIVEN,
                    "",
                ),
            ],
        )

    def test_a_region_found_at_another_page_scale_must_be_found_again(self):
        self.pdf.segments = _rect(100, 100, 200, 200)
        region = self.service_m1b.find_regions(self.snapshot(), [0, 0, 600, 700])[
            "data"
        ]["regions"][0]
        self.project.pages[1] = replace(self.project.pages[1], scale_factor1=0.5)
        error = self.assert_error(
            "not_found",
            lambda: self.service_m1b.propose_element(
                "slab", "p1", options=ElementOptions(region_id=region["id"])
            ),
        )
        self.assertEqual(
            error.message,
            "That region was found at a different page scale; call find_regions again",
        )


class RegionRefusalReasonTests(ProposalTestCase):
    """A stored region is refused for exactly three reasons, each with its own text."""

    def found_region(self):
        self.pdf.segments = _rect(100, 100, 200, 200)
        return self.service_m1b.find_regions(self.snapshot(), [0, 0, 600, 700])["data"][
            "regions"
        ][0]

    def with_scale_error(self, relative):
        page = self.project.pages[1]
        self.project.pages[1] = replace(
            page, scale_factor2=page.scale_factor2 * (1.0 + relative)
        )

    def test_unknown_stale_and_leaking_regions_are_each_refused_with_their_reason(self):
        propose = self.service_m1b.propose_element
        unknown = self.assert_error(
            "not_found",
            lambda: propose("slab", "p1", options=ElementOptions(region_id="r999")),
        )
        self.assertEqual(unknown.message, "Unknown region_id for this page")
        region = self.found_region()
        self.with_scale_error(1.5e-9)
        stale = self.assert_error(
            "not_found",
            lambda: propose(
                "slab", "p1", options=ElementOptions(region_id=region["id"])
            ),
        )
        self.assertEqual(
            stale.message,
            "That region was found at a different page scale; call find_regions again",
        )
        self.setUp()
        propose = self.service_m1b.propose_element
        self.raster_result = RasterResult(
            ((10.0, 10.0), (20.0, 10.0), (20.0, 20.0), (10.0, 20.0)), True
        )
        leaking = self.service_m1b.find_regions(
            self.snapshot(),
            [0, 0, 600, 700],
            options=RegionSearchOptions(seed_pts=[30, 600]),
        )["data"]["regions"][0]
        self.assertEqual(leaking["method"], "raster")
        refused = self.assert_error(
            "invalid_geometry",
            lambda: propose(
                "slab", "p1", options=ElementOptions(region_id=leaking["id"])
            ),
        )
        self.assertEqual(refused.message, "That region leaks outside its outline")

    def test_a_region_id_that_is_not_text_is_an_unknown_region(self):
        for region_id in (["r1"], {}, 5):
            with self.subTest(region_id=region_id):
                error = self.assert_error(
                    "not_found",
                    lambda *, region_id=region_id: self.service_m1b.propose_element(
                        "slab", "p1", options=ElementOptions(region_id=region_id)
                    ),
                )
                self.assertEqual(error.message, "Unknown region_id for this page")

    def test_the_scale_match_tolerates_a_relative_difference_of_under_one_in_a_billion(
        self,
    ):
        region = self.found_region()
        self.with_scale_error(7e-10)
        data = self.service_m1b.propose_element(
            "slab", "p1", options=ElementOptions(region_id=region["id"])
        )["data"]
        self.assertEqual(data["status"], "proposed")
        self.with_scale_error(0.0)
        self.setUp()
        region = self.found_region()
        self.with_scale_error(1.5e-9)
        self.assert_error(
            "not_found",
            lambda: self.service_m1b.propose_element(
                "slab", "p1", options=ElementOptions(region_id=region["id"])
            ),
        )


class FindResultShapeTests(ProposalTestCase):
    def test_a_raster_page_answers_not_pdf_with_only_its_page_and_the_coordinate_spaces(
        self,
    ):
        result = self.service_m1b.find_regions(self.snapshot("p3"), [0, 0, 600, 700])
        self.assertEqual(result["status"], "not_pdf")
        self.assertEqual(
            list(result["data"]), ["page_uid", "regions", "coordinate_space"]
        )
        self.assertEqual(result["data"]["page_uid"], "p3")
        self.assertEqual(result["data"]["regions"], [])

    def test_a_box_must_have_positive_width_and_height(self):
        for box in ([10, 10, 5, 20], [10, 10, 10, 20], [0, 10, 5, 10], [0, 10, 5, 4]):
            with self.subTest(box=box):
                error = self.assert_error(
                    "invalid_argument",
                    lambda *, box=box: self.service_m1b.find_regions(
                        self.snapshot(), box
                    ),
                )
                self.assertEqual(
                    error.message, "bbox_pts must be [left, top, right, bottom]"
                )

    def test_a_seeded_answer_is_one_region_with_a_limit_of_one(self):
        self.raster_result = RasterResult(
            ((10.0, 10.0), (20.0, 10.0), (20.0, 20.0), (10.0, 20.0)), False
        )
        result = self.service_m1b.find_regions(
            self.snapshot(),
            [0, 0, 600, 700],
            options=RegionSearchOptions(seed_pts=[30, 600]),
        )
        self.assertEqual(
            result["meta"],
            {
                "limit": 1,
                "returned_count": 1,
                "total_count": 1,
                "truncated": False,
                "has_more": False,
                "next_cursor": None,
            },
        )
        (region,) = result["data"]["regions"]
        self.assertEqual(
            list(region),
            [
                "id",
                "method",
                "polygon_ost",
                "holes_ost",
                "area_sf",
                "leak_risk",
                "gaps",
                "unlocated_gaps_up_to_in",
                "open_gaps",
                "open_gap_count",
                "dashed_outline",
            ],
        )

    def test_an_ignored_dashed_outline_is_reported_with_its_area_to_four_decimals(self):
        self.assertEqual(module._outline_item(None), None)
        self.assertEqual(module._outline_item(12.345678), {"area_sf": 12.3457})

    def test_a_ring_within_half_a_percent_of_the_dashed_outline_is_not_an_ignored_outline(
        self,
    ):
        outline = types.SimpleNamespace(outer=((0, 0), (200, 0), (200, 200), (0, 200)))
        exactly_half_a_percent = ((0, 0), (199, 0), (199, 200), (0, 200))
        beyond = ((0, 0), (198.9, 0), (198.9, 200), (0, 200))
        self.assertIsNone(
            module._ignored_outline_sf(outline, exactly_half_a_percent, 1.0)
        )
        self.assertAlmostEqual(
            module._ignored_outline_sf(outline, beyond, 1.0), 40000 / 144.0
        )
        self.assertIsNone(module._ignored_outline_sf(None, beyond, 1.0))


class GapBridgingTests(ProposalTestCase):
    def broken_square(self, gap):
        left, right = 150.0 - gap / 2, 150.0 + gap / 2
        self.pdf.segments = [
            _raw(100, 100, left, 100),
            _raw(right, 100, 200, 100),
            _raw(200, 100, 200, 200),
            _raw(200, 200, 100, 200),
            _raw(100, 200, 100, 100),
        ]

    def test_an_unbridged_search_does_not_close_a_gap_wider_than_the_snap_tolerance(
        self,
    ):
        self.broken_square(0.8)
        result = self.service_m1b.find_regions(
            self.snapshot(),
            [0, 0, 600, 700],
            options=RegionSearchOptions(seed_pts=[150, 150]),
        )
        self.assertEqual(result["data"]["regions"], [])
        self.assertEqual(self.raster_calls[0][2], 1.0)

    def test_a_requested_gap_close_bridges_a_gap_of_a_little_under_a_point(self):
        self.broken_square(0.8)
        max_gap_in = 0.9 * K
        result = self.service_m1b.find_regions(
            self.snapshot(),
            [0, 0, 600, 700],
            options=RegionSearchOptions(seed_pts=[150, 150], max_gap_in=max_gap_in),
        )
        (region,) = result["data"]["regions"]
        self.assertEqual(region["method"], "vector")
        self.assertEqual(len(region["gaps"]), 1)


class DashedLoopTests(unittest.TestCase):
    RECTANGLE: ClassVar[list] = [
        (100.0, 100.0, 200.0, 100.0),
        (200.0, 100.0, 200.0, 400.0),
        (200.0, 400.0, 100.0, 400.0),
        (100.0, 400.0, 100.0, 100.0),
    ]

    def outline(self, loops, seed, deadline=None):
        with mock.patch.object(
            module, "dashed_components", lambda lines, boundary, deadline: loops
        ):
            return module._dashed_outline([], None, seed, deadline)

    def test_the_loop_that_contains_the_seed_is_the_outline(self):
        region = self.outline([self.RECTANGLE], (150.0, 200.0))
        self.assertAlmostEqual(abs(module.ring_area(region.outer)), 100.0 * 300.0)

    def test_a_seed_on_or_outside_the_loops_box_has_no_outline(self):
        for seed in (
            (100.0, 200.0),
            (200.0, 200.0),
            (150.0, 100.0),
            (150.0, 400.0),
            (60.0, 200.0),
            (150.0, 450.0),
        ):
            with self.subTest(seed=seed):
                self.assertIsNone(self.outline([self.RECTANGLE], seed))

    def test_a_loop_with_a_gap_wider_than_the_snap_tolerance_is_not_closed(self):
        broken = [
            (100.0, 100.0, 149.6, 100.0),
            (150.4, 100.0, 200.0, 100.0),
            *self.RECTANGLE[1:],
        ]
        self.assertIsNone(self.outline([broken], (150.0, 200.0)))

    def test_the_smallest_of_several_loops_around_the_seed_wins(self):
        inner = [
            (130.0, 130.0, 170.0, 130.0),
            (170.0, 130.0, 170.0, 170.0),
            (170.0, 170.0, 130.0, 170.0),
            (130.0, 170.0, 130.0, 130.0),
        ]
        region = self.outline([self.RECTANGLE, inner], (150.0, 150.0))
        self.assertAlmostEqual(abs(module.ring_area(region.outer)), 40.0 * 40.0)

    def test_a_loop_is_found_whichever_way_its_segments_are_drawn(self):
        # A PDF draws each dash from either end, so no end of a segment is the "first"
        # or the "last" one. The triangle sits far from the origin on both axes and
        # its extreme corners are the start (or the end) of both their segments in
        # some of the eight drawings, so a bounding box built from only some of the
        # coordinates would reject the seed that sits inside the loop.
        a, b, c = (5000.0, 0.0), (5100.0, 40.0), (5040.0, 100.0)
        seed = (5068.0, 30.0)
        edges = [(a, b), (b, c), (c, a)]
        for flips in itertools.product((False, True), repeat=3):
            loop = [
                (q + p) if flip else (p + q)
                for (p, q), flip in zip(edges, flips, strict=False)
            ]
            with self.subTest(flips=flips):
                region = self.outline([loop], seed)
                self.assertIsNotNone(region)
                self.assertAlmostEqual(abs(module.ring_area(region.outer)), 4200.0)

    def test_a_loop_away_from_the_seed_does_not_hide_a_later_one(self):
        away = [
            (0.0, 0.0, 50.0, 0.0),
            (50.0, 0.0, 50.0, 50.0),
            (50.0, 50.0, 0.0, 50.0),
            (0.0, 50.0, 0.0, 0.0),
        ]
        region = self.outline([away, self.RECTANGLE], (150.0, 200.0))
        self.assertIsNotNone(region)
        self.assertAlmostEqual(abs(module.ring_area(region.outer)), 100.0 * 300.0)

    def test_a_loop_too_complex_to_trace_is_passed_over_under_the_same_deadline(self):
        inner = [
            (110.0, 110.0, 190.0, 110.0),
            (190.0, 110.0, 190.0, 390.0),
            (190.0, 390.0, 110.0, 390.0),
            (110.0, 390.0, 110.0, 110.0),
        ]
        deadlines = []
        real = module.find_planar_regions_report

        def traced(segments, *args, **kwargs):
            deadlines.append(kwargs.get("deadline"))
            if segments is inner:
                raise _too_many()
            return real(segments, *args, **kwargs)

        with mock.patch.object(module, "find_planar_regions_report", traced):
            region = self.outline([inner, self.RECTANGLE], (150.0, 200.0), 1e18)
        self.assertIsNotNone(region)
        self.assertAlmostEqual(abs(module.ring_area(region.outer)), 100.0 * 300.0)
        self.assertEqual(deadlines, [1e18, 1e18])


class OpeningGeometryTests(unittest.TestCase):
    RING = ((0.0, 0.0), (100.0, 0.0), (100.0, 100.0), (0.0, 100.0))

    def square_with_bottom_gap(self, first, second):
        return [
            (0, 0, first, 0),
            (second, 0, 100, 0),
            (100, 0, 100, 100),
            (100, 100, 0, 100),
            (0, 100, 0, 0),
        ]

    def test_the_opening_tolerance_follows_the_raster_resolution(self):
        segments = self.square_with_bottom_gap(40, 48)
        closures = {}
        for px_per_pt in (0.0, 0.5, 1.0, 3.0):
            closures[px_per_pt] = module._sealed_openings(
                RasterResult(self.RING, False, px_per_pt), segments, 10.0, (50.0, 50.0)
            )
        self.assertEqual(closures[0.0], [(40.0, 0.0, 48.0, 0.0)])
        self.assertEqual(closures[0.5], [])
        self.assertEqual(closures[1.0], [])
        self.assertEqual(closures[3.0], [(40.0, 0.0, 48.0, 0.0)])

    def test_a_result_without_a_resolution_uses_the_minimum_tolerance(self):
        segments = self.square_with_bottom_gap(40, 48)
        self.assertEqual(
            module._sealed_openings(
                RasterResult(self.RING, False), segments, 10.0, (50.0, 50.0)
            ),
            [(40.0, 0.0, 48.0, 0.0)],
        )

    def test_the_pen_width_sets_how_long_an_opening_may_be_and_how_far_its_ends_snap(
        self,
    ):
        # (gap start, gap end, px per pt, pen): openings found / not found, measured on
        # the current heuristic; the thresholds pin the tolerance and reach formulas.
        cases = (
            (40, 52, 1.0, 1.0, 0),
            (40, 52, 1.0, 2.0, 1),
            (40, 60, 1.0, 10.0, 0),
            (40, 60, 1.0, 14.0, 1),
            (40, 46, 3.0, 1.0, 0),
            (40, 46, 3.0, 2.0, 1),
            (40, 50, 3.0, 4.0, 0),
            (40, 50, 3.0, 6.0, 1),
        )
        for first, second, px_per_pt, pen, expected in cases:
            with self.subTest(gap=(first, second), px=px_per_pt, pen=pen):
                found = module._sealed_openings(
                    RasterResult(self.RING, False, px_per_pt),
                    self.square_with_bottom_gap(first, second),
                    pen,
                    (50.0, 50.0),
                )
                self.assertEqual(len(found), expected)

    def test_a_gap_that_the_pen_cannot_have_closed_is_not_an_opening(self):
        segments = self.square_with_bottom_gap(40, 60)
        self.assertEqual(
            module._sealed_openings(
                RasterResult(self.RING, False, 0.0), segments, 4.0, (50.0, 50.0)
            ),
            [],
        )
        self.assertEqual(
            module._sealed_openings(
                RasterResult(self.RING, False, 0.0),
                self.square_with_bottom_gap(40, 44),
                4.0,
                (50.0, 50.0),
            ),
            [],
        )

    def test_an_outline_rounded_back_from_the_wall_ends_snaps_up_to_half_the_pen(self):
        # A wide pen bridges the door and the grown outline leaves the wall about 11 pt
        # before each wall end. Those ends are 11 pt from the run's ends, beyond the
        # three-tolerance floor, so the half-pen reach finds them; a reach as wide as
        # the whole pen would instead pick the stub end nearer the seed, which no
        # drawn line continues, and a reach of a quarter would find nothing.
        ring = (
            (0.0, 0.0),
            (29.0, 0.0),
            (29.0, 6.0),
            (71.0, 6.0),
            (71.0, 0.0),
            (100.0, 0.0),
            (100.0, 100.0),
            (0.0, 100.0),
        )
        stub = (45.0, 35.0, 45.0, 80.0)
        segments = [*self.square_with_bottom_gap(40, 60), stub]
        self.assertEqual(
            module._sealed_openings(
                RasterResult(ring, False, 0.0), segments, 40.0, (50.0, 50.0)
            ),
            [(40.0, 0.0, 60.0, 0.0)],
        )

    def test_the_reach_is_half_the_pen_but_never_more_than_half_the_opening(self):
        # The outline counts as off the wall from 1 pt above it, so the run ends lie
        # 15.03 pt from the wall ends in the first outline (38 pt wide), and 20.02 and
        # 9.06 pt in the second (41 pt wide). Half of 38 pt reaches the first pair and
        # a third would not. Half of a 40 pt pen just misses the 20.02 pt end, which
        # half of the 41 pt opening alone would reach; a 41 pt pen reaches it.
        def ring(left, right):
            return (
                (0.0, 0.0),
                (left, 0.0),
                (left, 6.0),
                (right, 6.0),
                (right, 0.0),
                (100.0, 0.0),
                (100.0, 100.0),
                (0.0, 100.0),
            )

        for corners, wall_ends, pen, expected in (
            ((31.0, 69.0), (46, 54), 40.0, [(46.0, 0.0, 54.0, 0.0)]),
            ((28.0, 69.0), (48, 60), 40.0, []),
            ((28.0, 69.0), (48, 60), 41.0, [(48.0, 0.0, 60.0, 0.0)]),
        ):
            with self.subTest(corners=corners, pen=pen):
                self.assertEqual(
                    module._sealed_openings(
                        RasterResult(ring(*corners), False, 0.0),
                        self.square_with_bottom_gap(*wall_ends),
                        pen,
                        (50.0, 50.0),
                    ),
                    expected,
                )

    def test_the_angle_limit_itself_still_counts_as_continuing_the_line(self):
        # sin(15 degrees) is not exactly representable, so a drawing cannot hit the
        # limit to the last bit; with the limit at 90 degrees the sine is exactly 1
        # and a perpendicular other end sits exactly on it ("within" is inclusive).

        wall = SegmentGrid([(0.0, 0.0, 10.0, 0.0)])
        self.assertIs(module._continues_a_line((10.0, 0.0), (10.0, 7.0), wall), False)
        with mock.patch.object(module, "OPENING_LINE_ANGLE_DEG", 90.0):
            self.assertIs(
                module._continues_a_line((10.0, 0.0), (10.0, 7.0), wall), True
            )

    def test_a_line_continues_through_a_point_only_when_the_other_end_is_within_fifteen_degrees(
        self,
    ):

        wall = SegmentGrid([(0.0, 0.0, 10.0, 0.0)])
        self.assertIs(module._continues_a_line((10.0, 0.0), (15.0, 0.0), wall), True)
        self.assertIs(module._continues_a_line((10.0, 0.0), (15.0, 5.0), wall), False)
        tiny = SegmentGrid([(0.0, 0.0, 0.5, 0.0)])
        self.assertIs(module._continues_a_line((0.5, 0.0), (1.0, 0.0), tiny), True)
        dot = SegmentGrid([(3.0, 3.0, 3.0, 3.0)])
        self.assertIs(module._continues_a_line((3.0, 3.0), (6.0, 3.0), dot), False)
        far = SegmentGrid([(0.0, 0.0, 10.0, 0.0)])
        self.assertIs(module._continues_a_line((10.0, 0.4), (15.0, 0.4), far), True)
        self.assertIs(module._continues_a_line((10.0, 0.6), (15.0, 0.6), far), False)

    @staticmethod
    def padded_grid(extra):
        """101+ segments over a 1100 x 1100 sheet: 11 grid cells of 100 per side."""

        fillers = [
            (i * 11.0, i * 11.0, i * 11.0 + 1.0, i * 11.0 + 1.0) for i in range(100)
        ]
        fillers.append((1099.0, 1099.0, 1100.0, 1100.0))
        return SegmentGrid(fillers + list(extra))

    def test_the_search_box_around_a_point_reaches_a_line_in_the_neighbouring_grid_cell(
        self,
    ):
        horizontal = self.padded_grid([(150.0, 505.0, 199.9, 505.0)])
        self.assertEqual(
            module._snap_to_linework((200.4, 505.0), horizontal, 1.0, (0.0, 0.0)),
            (199.9, 505.0),
        )
        vertical = self.padded_grid([(505.0, 150.0, 505.0, 199.9)])
        self.assertEqual(
            module._snap_to_linework((505.0, 200.4), vertical, 1.0, (0.0, 0.0)),
            (505.0, 199.9),
        )
        self.assertIs(
            module._continues_a_line((200.3, 505.0), (205.0, 505.0), horizontal), True
        )
        self.assertIs(
            module._continues_a_line((505.0, 200.3), (505.0, 205.0), vertical), True
        )

    def test_a_point_snaps_to_the_nearest_line_end_in_reach_preferring_the_one_closest_to_the_seed(
        self,
    ):

        grid = SegmentGrid([(0.0, 0.0, 10.0, 0.0)])
        self.assertEqual(
            module._snap_to_linework((10.3, 0.2), grid, 1.0, (50.0, 50.0)), (10.0, 0.0)
        )
        self.assertEqual(
            module._snap_to_linework((-0.2, -0.3), grid, 1.0, (50.0, 50.0)), (0.0, 0.0)
        )
        self.assertIsNone(module._snap_to_linework((10.0, 2.0), grid, 1.0, (0.0, 0.0)))
        two = SegmentGrid([(4.0, 0.0, 4.0, -9.0), (6.0, 0.0, 6.0, -9.0)])
        self.assertEqual(
            module._snap_to_linework((5.0, 0.0), two, 1.5, (5.0, 100.0)), (4.0, 0.0)
        )
        self.assertEqual(
            module._snap_to_linework((5.0, 0.0), two, 1.5, (50.0, 100.0)), (6.0, 0.0)
        )


class SegmentCapHintTests(unittest.TestCase):
    """The over-the-cap hint on a tiny cap: the real one needs 20000 segments."""

    CAP = 5

    def hint(self, lines, symbols=None, kinds=None, **options):
        filters = module._RegionFilters(
            max_gap_in=0.0,
            min_width=options.pop("min_width", None),
            exclude_dashed=False,
            exclude_thin_curves=False,
            colors=None,
            min_area_sf=0.0,
            symbol_max_pts=48.0,
            **options,
        )
        kinds = kinds or [module.KIND_WALL] * len(lines)
        with mock.patch.object(module, "MAX_REGION_SEGMENTS", self.CAP):
            return module._segment_cap_hint(lines, kinds, symbols or {}, filters)

    @staticmethod
    def walls(width, count, group=""):
        return [
            LineSegment(
                10.0 * index, 0.0, 10.0 * index + 5.0, 0.0, width=width, group=group
            )
            for index in range(count)
        ]

    def test_the_hint_names_the_smallest_width_that_keeps_the_page_under_the_cap(self):
        lines = self.walls(0.5, 6) + self.walls(1.0, 2) + self.walls(2.0, 1)
        self.assertEqual(
            self.hint(lines), "min_width 1 keeps 3 line segments and would pass."
        )

    def test_there_is_no_hint_when_no_width_passes_or_the_passing_one_keeps_nothing(
        self,
    ):
        self.assertEqual(self.hint(self.walls(0.5, 6)), "")
        symbol = LineSegment(0.0, 0.0, 4.0, 0.0, width=2.0, group="tag")
        self.assertEqual(
            self.hint(
                [*self.walls(0.5, 6), symbol],
                symbols={"tag": (0.0, 0.0, 4.0, 4.0)},
                kinds=[module.KIND_WALL] * 6 + [module.KIND_SYMBOL],
            ),
            "",
        )


class SegmentCapHintSuggestedWidthTests(unittest.TestCase):
    """The hint names the smallest width that passes, also when a width was suggested.
    A suggested min_width exempts dashed pieces from the width filter while the
    same width passed explicitly does not, so the applied width is itself a
    candidate and so is any thinner stroke width that passes once dashed pieces
    are no longer exempt.
    """

    CAP = 5

    def hint(self, lines, kinds, min_width, source):
        filters = module._RegionFilters(
            max_gap_in=0.0,
            min_width=min_width,
            exclude_dashed=False,
            exclude_thin_curves=False,
            colors=None,
            min_area_sf=0.0,
            symbol_max_pts=48.0,
            min_width_source=source,
        )
        with mock.patch.object(module, "MAX_REGION_SEGMENTS", self.CAP):
            return module._segment_cap_hint(lines, kinds, {}, filters)

    @staticmethod
    def strokes(width, count, start):
        return [
            LineSegment(
                10.0 * (start + index),
                0.0,
                10.0 * (start + index) + 5.0,
                0.0,
                width=width,
            )
            for index in range(count)
        ]

    def test_the_applied_suggested_width_is_named_when_given_explicitly_it_passes(self):
        lines = (
            self.strokes(0.25, 4, 0)
            + self.strokes(0.5, 3, 10)
            + self.strokes(1.0, 2, 20)
        )
        kinds = [module.KIND_DASHED] * 4 + [module.KIND_WALL] * 5
        self.assertEqual(
            self.hint(lines, kinds, 0.5, module.MIN_WIDTH_SUGGESTED),
            "min_width 0.5 keeps 5 line segments and would pass.",
        )

    def test_a_given_width_that_is_over_the_cap_is_not_named_again(self):
        lines = (
            self.strokes(0.25, 4, 0)
            + self.strokes(0.5, 3, 10)
            + self.strokes(1.0, 2, 20)
        )
        kinds = [module.KIND_WALL] * 9
        self.assertEqual(
            self.hint(lines, kinds, 0.25, module.MIN_WIDTH_GIVEN),
            "min_width 0.5 keeps 5 line segments and would pass.",
        )
        self.assertEqual(
            self.hint(lines, kinds, 0.5, module.MIN_WIDTH_GIVEN),
            "min_width 1 keeps 2 line segments and would pass.",
        )

    def test_a_count_at_the_cap_passes_and_one_above_it_does_not(self):
        at_cap = self.strokes(0.5, 3, 0) + self.strokes(1.0, 2, 10)
        above_cap = self.strokes(0.5, 4, 0) + self.strokes(1.0, 2, 10)
        self.assertEqual(
            self.hint(at_cap, [module.KIND_WALL] * 5, 0.0, module.MIN_WIDTH_SUGGESTED),
            "min_width 0.5 keeps 5 line segments and would pass.",
        )
        self.assertEqual(
            self.hint(
                above_cap, [module.KIND_WALL] * 6, 0.0, module.MIN_WIDTH_SUGGESTED
            ),
            "min_width 1 keeps 2 line segments and would pass.",
        )

    def test_a_thinner_stroke_width_than_the_suggested_one_can_be_the_smallest(self):
        lines = (
            self.strokes(0.25, 4, 0)
            + self.strokes(0.3, 1, 10)
            + self.strokes(0.5, 2, 20)
            + self.strokes(1.0, 2, 30)
        )
        kinds = [module.KIND_DASHED] * 4 + [module.KIND_WALL] * 5
        self.assertEqual(
            self.hint(lines, kinds, 0.5, module.MIN_WIDTH_SUGGESTED),
            "min_width 0.3 keeps 5 line segments and would pass.",
        )


class WaveSevenTieBoundaryTests(ProposalTestCase):
    """Boundaries that only an exact float tie distinguishes (wave 7 second pass).
    Every expected value is derived by hand from the stated numbers, not read back
    from the code; the inputs are chosen so the compared floats are equal to the last
    bit.
    """

    def dimension_agrees(self, scale_text, distance=10.0):
        # A dimension of 500 in across points `distance` = 10 pt apart implies exactly
        # 50 in per point; the dimension text sits 4 pt from the measured segment.
        self.pdf.runs = [
            PdfTextRunDto(
                "41'-8\"",
                left=90.0,
                top=PAGE_HEIGHT - 100.0,
                right=120.0,
                bottom=PAGE_HEIGHT - 108.0,
            )
        ]
        data = self.service_m1b.propose_scale(
            "p1", [100.0, 100.0], [100.0 + distance, 100.0], preset=scale_text
        )["data"]
        return data["scale"]["dimension_check"]

    def test_a_scale_exactly_two_percent_off_a_nearby_dimension_still_agrees(self):
        # sf1:sf2 = 0.5:1836 gives 1836 / (72 * 0.5) = 51 in per point and 0.5:1764
        # gives 49; against the 50 implied by the dimension both are |+-1| / 50 =
        # 0.02 (the double 0.02 times 100 is exactly 2.0), the stated 2 percent limit.
        for preset, chosen in (("0.5:1836", 51.0), ("0.5:1764", 49.0)):
            with self.subTest(chosen=chosen):
                check = self.dimension_agrees(preset)
                self.assertEqual(check["real_in"], 500.0)
                self.assertEqual(check["error_pct"], 2.0)
                self.assertIs(check["agrees"], True)

    def test_a_scale_a_hair_more_than_two_percent_off_a_dimension_disagrees(self):
        # 1836.0036 / 36 = 51.0001 in per point: |51.0001 - 50| / 50 = 2.0002 percent.
        check = self.dimension_agrees("0.5:1836.0036")
        self.assertEqual(check["error_pct"], 2.0002)
        self.assertIs(check["agrees"], False)

    SQUARE_RING = ((0.0, 0.0), (100.0, 0.0), (100.0, 100.0), (0.0, 100.0))

    def seed_choice(self, segments, max_gap_in=12.0, ring=None):
        """Run the seeded choice on page-point segments around the seed (50, 50)."""
        self.raster_result = RasterResult(ring or self.SQUARE_RING, False, 0.0)
        filters = module._RegionFilters(
            max_gap_in=max_gap_in,
            min_width=None,
            exclude_dashed=False,
            exclude_thin_curves=False,
            colors=None,
            min_area_sf=0.0,
            symbol_max_pts=48.0,
        )
        return self.service_m1b._seed_choice(
            [tuple(float(value) for value in segment) for segment in segments],
            (0.0, 0.0, 200.0, 200.0),
            (50.0, 50.0),
            filters,
            K,
        )

    def room_with_a_door(self, height):
        # 100 wide room, `height` tall, with a 20 pt door (40..60) in its bottom wall.
        return [
            (0, 0, 40, 0),
            (60, 0, 100, 0),
            (100, 0, 100, height),
            (100, height, 0, height),
            (0, height, 0, 0),
        ]

    def test_a_sealed_room_is_kept_when_its_area_is_within_a_quarter_of_the_raster_fill(
        self,
    ):
        # The raster fill is the 100 x 100 square (10000), so a quarter is exactly
        # 2500: a room 125 tall (12500) or 75 tall (7500) differs by exactly 2500 and
        # is the region the openings sealed; 125.01 (12501) or 74.99 (7499) differ
        # by more and the raster fill stays the answer. Both keep the one door
        # closure (40, 0) - (60, 0).
        door = ((40.0, 0.0, 60.0, 0.0),)
        for height, area in ((125.0, 12500.0), (75.0, 7500.0)):
            with self.subTest(height=height):
                choice = self.seed_choice(self.room_with_a_door(height))
                self.assertIsNone(choice.raster)
                self.assertEqual(abs(module.ring_area(choice.region.outer)), area)
                self.assertEqual(choice.closures, door)
                self.assertEqual(choice.closures_status, "complete")
        for height in (125.01, 74.99):
            with self.subTest(height=height):
                choice = self.seed_choice(self.room_with_a_door(height))
                self.assertIsNone(choice.region)
                self.assertEqual(choice.raster.ring, self.SQUARE_RING)
                self.assertEqual(choice.closures, door)
                self.assertEqual(choice.closures_status, "complete")

    def test_sealing_an_opening_does_not_also_bridge_a_sub_point_gap_elsewhere(self):
        # The door is sealed with exactly the traced closure; a 0.8 pt break in the top
        # wall (wider than the 0.5 pt snap) is not bridged, so no room is traced
        # around the seed and the raster fill stays. A 0.4 pt break snaps shut, and
        # then the sealed room (10000, the same as the raster fill) is chosen.
        def room(gap):
            return [
                (0, 0, 40, 0),
                (60, 0, 100, 0),
                (100, 0, 100, 100),
                (100, 100, 50, 100),
                (50 - gap, 100, 0, 100),
                (0, 100, 0, 0),
            ]

        broken = self.seed_choice(room(0.8))
        self.assertIsNone(broken.region)
        self.assertEqual(broken.raster.ring, self.SQUARE_RING)
        self.assertEqual(broken.closures, ((40.0, 0.0, 60.0, 0.0),))
        snapped = self.seed_choice(room(0.4))
        self.assertIsNone(snapped.raster)
        self.assertEqual(abs(module.ring_area(snapped.region.outer)), 10000.0)
        self.assertEqual(snapped.closures, ((40.0, 0.0, 60.0, 0.0),))

    def test_a_line_end_exactly_the_snap_tolerance_from_the_wall_still_continues_it(
        self,
    ):
        # 0.5 pt is the snap tolerance, and "within reach" is inclusive: a point 0.5
        # above the end of the wall, with the other end straight ahead of it, is on
        # the wall's line; 0.5000001 is not.

        wall = SegmentGrid([(0.0, 0.0, 10.0, 0.0)])
        self.assertIs(module._continues_a_line((10.0, 0.5), (15.0, 0.5), wall), True)
        self.assertIs(
            module._continues_a_line((10.0, 0.5000001), (15.0, 0.5000001), wall), False
        )

    def test_walls_and_dashes_together_report_the_dashed_outline_they_do_not_follow(
        self,
    ):
        # Strengthens test_walls_and_dashes_together_follow_the_walls, which only
        # checks that an outline is reported: its area is the mat outline's.
        self.pdf.segments = _mat_page()
        (region,) = self.service_m1b.find_regions(
            self.snapshot(),
            MAT_BOX,
            options=RegionSearchOptions(
                seed_pts=list(mat.SEED), boundary_kinds=["wall", "dashed"]
            ),
        )["data"]["regions"]
        expected = _sf(mat.outline_area())
        self.assertAlmostEqual(
            region["dashed_outline"]["area_sf"], expected, delta=expected * 0.005
        )
        self.assertEqual(set(region["dashed_outline"]), {"area_sf"})


class WaveSevenScaleAndDimensionTests(ProposalTestCase):
    """Wave 7 second pass: scale arguments and the dimension check."""

    def test_points_a_float_overflow_apart_are_refused_even_with_a_preset_alone(self):
        # 1e308 - (-1e308) overflows to an infinite distance; with only a preset no
        # real_in divides by it, so the distance check itself must refuse.
        error = self.assert_error(
            "invalid_argument",
            lambda: self.service_m1b.propose_scale(
                "p1", [-1e308, 0], [1e308, 0], preset="1:12"
            ),
        )
        self.assertEqual(
            error.message, "p1_pts and p2_pts must be at least 1 point apart"
        )

    def test_the_scale_error_is_the_size_of_the_difference_whichever_way_it_goes(self):
        # 100 pt apart, real_in 100 -> 1.0 in per point. The 1/4" scale is 2/3 in per
        # point: |2/3 - 1| / 1 = 33.33.. percent (chosen below measured). Real_in 50
        # -> 0.5 in per point: |2/3 - 0.5| / 0.5 = 33.33.. percent (chosen above).
        for real_in in (100.0, 50.0):
            with self.subTest(real_in=real_in):
                data = self.service_m1b.propose_scale(
                    "p1", [0, 0], [100, 0], real_in=real_in, preset='1/4" = 1\' 0"'
                )["data"]
                self.assertAlmostEqual(
                    data["scale"]["error_pct"], 100.0 / 3.0, places=9
                )

    def test_whole_number_page_scale_factors_are_recorded_as_floats(self):
        page = self.project.pages[1]
        self.project.pages[1] = replace(page, scale_factor1=3, scale_factor2=24)
        data = self.service_m1b.propose_scale(
            "p1", [0, 0], [100, 0], preset='1/4" = 1\' 0"'
        )["data"]
        previous = data["scale"]["previous_sf1_sf2"]
        self.assertEqual(previous, [3.0, 24.0])
        self.assertEqual([type(value) for value in previous], [float, float])

    def test_of_two_dimensions_in_reach_the_nearer_one_wins_even_when_read_later(
        self,
    ):
        # Points (100, 100) - (532, 100): 432 pt apart, so reach is 108 pt. Text is read
        # top to bottom: the 30'-0" line (y = 60, 36 pt from the measured line) comes
        # first, the 24'-0" line (y = 104, 8 pt away) after it, and the nearer wins.
        def run(text, y):
            return PdfTextRunDto(
                text,
                left=300,
                top=PAGE_HEIGHT - y,
                right=330,
                bottom=PAGE_HEIGHT - y - 8,
            )

        self.pdf.runs = [run("30'-0\"", 60), run("24'-0\"", 104)]
        data = self.service_m1b.propose_scale(
            "p1", [100, 100], [532, 100], preset='1/4" = 1\' 0"'
        )["data"]
        self.assertEqual(data["scale"]["dimension_check"]["real_in"], 288.0)

    def test_a_page_whose_text_cannot_be_read_gives_no_dimension_check(self):
        # The status guard of _dimension_check, against a read service that reports a
        # failure but still hands back a line that would otherwise be used.
        line = types.SimpleNamespace(
            text="24'-0\"", left=300.0, right=330.0, top=90.0, bottom=98.0
        )
        for status in ("not_pdf", "empty"):
            with self.subTest(status=status):
                service = AiTakeoffProposalService(
                    read_service=types.SimpleNamespace(
                        page_text_lines=lambda snapshot, status=status: (
                            status,
                            [line],
                        )
                    ),
                    proposals=self.proposals,
                    presets=PRESETS,
                    raster_fill=self._raster,
                )
                self.assertIsNone(
                    service._dimension_check(
                        None, (100.0, 100.0), (532.0, 100.0), 2 / 3
                    )
                )
        ok = AiTakeoffProposalService(
            read_service=types.SimpleNamespace(
                page_text_lines=lambda snapshot: ("ok", [line])
            ),
            proposals=self.proposals,
            presets=PRESETS,
            raster_fill=self._raster,
        )
        check = ok._dimension_check(None, (100.0, 100.0), (532.0, 100.0), 2 / 3)
        self.assertEqual((check.real_in, check.agrees), (288.0, True))


class WaveSevenFindRegionsTests(ProposalTestCase):
    """Wave 7 second pass: find_regions orchestration that no earlier test pinned."""

    find = FindRegionFilterTests.find

    def test_only_a_boundary_kind_list_with_dashes_uses_the_dashed_analysis_edges(
        self,
    ):
        # Without "dashed" among the kinds nothing is bridged and, with no seed, the
        # dashed analysis is not even run; with a seed it still runs (for the
        # ignored-outline warning) but still bridges nothing.
        self.pdf.segments = _mat_page()
        unseeded = self.find(bbox=MAT_BOX, boundary_kinds=["wall"])["data"]
        self.assertEqual(unseeded["dashed_analysis"], "not_run")
        self.assertEqual(unseeded["dash_bridge_count"], 0)
        seeded = self.find(
            bbox=MAT_BOX, boundary_kinds=["wall"], seed_pts=list(mat.SEED)
        )["data"]
        self.assertEqual(seeded["dashed_analysis"], "complete")
        self.assertEqual(seeded["dash_bridge_count"], 0)
        dashed = self.find(bbox=MAT_BOX, boundary_kinds=["wall", "dashed"])["data"]
        self.assertEqual(dashed["dashed_analysis"], "complete")
        self.assertGreater(dashed["dash_bridge_count"], 0)

    def test_the_segment_cap_hint_is_only_offered_without_boundary_kinds(self):
        helper = SegmentCapTests("crowded_page")
        self.pdf.segments = helper.crowded_page()
        default = self.assert_error(
            "invalid_argument", lambda: self.find(bbox=[0, 0, 2000, 2000])
        )
        self.assertRegex(
            default.message,
            r"^More than 20000 line segments; use a smaller bounding box\. "
            r"min_width 1 keeps \d+ line segments and would pass\.$",
        )
        kinds = self.assert_error(
            "invalid_argument",
            lambda: self.find(bbox=[0, 0, 2000, 2000], boundary_kinds=["wall", "thin"]),
        )
        self.assertEqual(
            kinds.message, "More than 20000 line segments; use a smaller bounding box."
        )

    def dashed_room_with_a_raster_ring(self):
        self.pdf.segments = _styled_rect(100, 100, 500, 500, style=DASH_STYLE)
        self.raster_result = RasterResult(
            ((200.0, 200.0), (400.0, 200.0), (400.0, 400.0), (200.0, 400.0)), False, 4.0
        )

    def test_a_dashed_search_that_runs_out_of_time_drops_the_dashes_and_the_outline(
        self,
    ):
        # The first dashed-outline pass finds the 400 x 400 square, the second one
        # (the dashes-only region) runs out of time: everything the dashes gave is
        # dropped, so the raster fill (200 x 200) stands with no outline warning and
        # no bridges were added.
        self.dashed_room_with_a_raster_ring()
        real = module._dashed_outline
        calls = []

        def outline(*args, **kwargs):
            calls.append(1)
            if len(calls) == _LATE_TIMEOUT_CALL:
                msg = "late"
                raise DashedAnalysisTimeout(msg)
            return real(*args, **kwargs)

        with mock.patch.object(module, "_dashed_outline", outline):
            data = self.find(boundary_kinds=["dashed"], seed_pts=[300, 300])["data"]
        self.assertEqual(len(calls), 2)
        self.assertEqual(data["dashed_analysis"], "skipped_time_budget")
        self.assertEqual(data["dash_bridge_count"], 0)
        self.assertEqual(data["segment_count"], 0)
        (region,) = data["regions"]
        self.assertEqual(region["method"], "raster")
        self.assertIsNone(region["dashed_outline"])
        self.assertAlmostEqual(region["area_sf"], _sf(200 * 200), places=3)


class WaveSevenArgumentAndWordingTests(ProposalTestCase):
    """Wave 7 second pass: argument checks and wording that no earlier test pinned."""

    find = FindRegionFilterTests.find

    def test_optional_text_must_be_text_when_given(self):
        error = self.assert_error(
            "invalid_argument",
            lambda: self.service_m1b.propose_scale(
                "p1", [0, 0], [100, 0], preset="1:12", reason=5
            ),
        )
        self.assertEqual(error.message, "reason must be text")

    def test_preset_numbers_given_as_whole_numbers_become_floats(self):
        service = AiTakeoffProposalService(
            read_service=self.service,
            proposals=self.proposals,
            presets=[(1, 12, "whole")],
            raster_fill=self._raster,
        )
        data = service.propose_scale("p1", [0, 0], [100, 0], preset="whole")["data"]
        scale = data["scale"]["sf1_sf2"]
        self.assertEqual(scale, [1.0, 12.0])
        self.assertEqual([type(value) for value in scale], [float, float])

    def test_only_the_scale_assumption_is_protected_among_the_assumptions(self):
        uid = self.service_m1b.propose_scale(
            "p1", [100, 100], [460, 100], real_in=479.0
        )["data"]["changeset_id"]
        added = self.service_m1b.update_assumption(
            uid, "add", subject="other", target_key="p1", value="note", reason="why"
        )["data"]["assumptions"]
        self.assertEqual([item["id"] for item in added], ["a1", "a2"])
        # a1 is the scale: refused although a2 is not a scale assumption ...
        self.assert_error(
            "invalid_argument",
            lambda: self.service_m1b.update_assumption(
                uid, "revise", assumption_id="a1", value="1:999", reason="x"
            ),
        )
        # ... and a2 can be revised although a1 is a scale assumption.
        revised = self.service_m1b.update_assumption(
            uid, "revise", assumption_id="a2", value="new", reason="because"
        )["data"]["assumptions"]
        self.assertEqual(
            [(item["id"], item["value"]["value"]) for item in revised],
            [("a1", "0.125:12"), ("a2", "new")],
        )

    def test_a_filter_color_list_must_be_a_list_of_hex_colors_all_of_them(self):
        self.pdf.segments = _rect(100, 100, 300, 300)
        for colors in (("#000000",), ["#000000", "black"], ["#000000", 5], [5]):
            with self.subTest(colors=colors):
                error = self.assert_error(
                    "invalid_argument",
                    lambda *, colors=colors: self.find(colors=colors),
                )
                self.assertEqual(
                    error.message, "colors must be a list of #rrggbb values"
                )

    def test_the_gap_limit_message_names_the_limit(self):
        self.pdf.segments = _rect(100, 100, 300, 300)
        error = self.assert_error("invalid_argument", lambda: self.find(max_gap_in=49))
        self.assertEqual(error.message, "max_gap_in must be between 0 and 48")

    def test_suppressed_symbol_boxes_are_listed_in_group_order(self):
        self.pdf.segments = (
            _styled_rect(100, 100, 400, 400)
            + _styled_rect(200, 150, 210, 160, style=THIN_STYLE, group="9:1")
            + _styled_rect(150, 150, 170, 170, style=THIN_STYLE, group="9:0")
            + _rect(110, 110, 120, 120)
        )
        result = self.find(seed_pts=[120, 380])["data"]
        self.assertEqual(
            result["suppressed_symbols_pts"],
            [
                [150.0, 150.0, 170.0, 170.0],
                [200.0, 150.0, 210.0, 160.0],
                [110.0, 110.0, 120.0, 120.0],
            ],
        )

    def test_a_skipped_dashed_analysis_still_keeps_the_walls(self):
        self.pdf.segments = _styled_rect(100, 100, 500, 500) + _styled_rect(
            150, 150, 450, 450, style=DASH_STYLE
        )
        with mock.patch.object(module, "DASHED_ANALYSIS_BUDGET_S", -1.0):
            data = self.find(bbox=[0, 0, 600, 700], boundary_kinds=["wall", "dashed"])[
                "data"
            ]
        self.assertEqual(data["dashed_analysis"], "skipped_time_budget")
        self.assertEqual(data["segment_count"], 4)
        self.assertEqual(data["excluded"]["kind"], 4)
        (region,) = data["regions"]
        self.assertAlmostEqual(region["area_sf"], _sf(400 * 400), places=3)

    def test_a_raster_ring_drawn_either_way_round_gives_the_same_positive_area(self):
        ring = ((100.0, 100.0), (300.0, 100.0), (300.0, 300.0), (100.0, 300.0))
        for label, drawn in (("forward", ring), ("reversed", ring[::-1])):
            with self.subTest(label):
                self.raster_result = RasterResult(drawn, False, 4.0)
                (region,) = self.find(seed_pts=[200, 200], bbox=[0, 0, 600, 700])[
                    "data"
                ]["regions"]
                self.assertEqual(region["method"], "raster")
                self.assertAlmostEqual(region["area_sf"], _sf(200 * 200), places=3)

    def test_a_clockwise_raster_ring_still_reports_an_opening_to_the_outside(self):
        ring = ((60.0, 60.0), (540.0, 60.0), (540.0, 340.0), (60.0, 340.0))[::-1]
        self.raster_result = RasterResult(ring, False, 4.0)
        self.pdf.segments = [
            _styled(100, 100, 500, 100),
            _styled(100, 300, 500, 300),
            _styled(100, 100, 100, 300),
            _styled(300, 100, 300, 150),
            _styled(300, 150 + GAP_PTS, 300, 300),
        ]
        (region,) = self.find(seed_pts=[200, 200], bbox=ROOM_BOX)["data"]["regions"]
        self.assertEqual(region["method"], "raster")
        self.assertEqual(region["open_gap_count"], 1)
        (opening,) = region["open_gaps"]
        self.assertAlmostEqual(opening["length_in"], 39.0, places=6)
        self.assertTrue(region["leak_risk"])

    def test_an_ignored_dashed_outline_is_measured_against_a_clockwise_ring_too(self):

        outline = SimpleNamespace(
            outer=[(0.0, 0.0), (100.0, 0.0), (100.0, 100.0), (0.0, 100.0)]
        )

        def clockwise(side):
            return [(0.0, 0.0), (0.0, side), (side, side), (side, 0.0)]

        self.assertIsNone(module._ignored_outline_sf(outline, clockwise(100.0), 1.0))
        self.assertAlmostEqual(
            module._ignored_outline_sf(outline, clockwise(90.0), 2.0),
            10000.0 * 4 / 144.0,
        )

    def test_a_colored_boundary_drops_a_bridge_when_only_its_second_end_is_kept(self):

        lines = [
            LineSegment(0.0, 0.0, 1.0, 0.0, color="#111111"),
            LineSegment(2.0, 0.0, 3.0, 0.0, color="#111111"),
            LineSegment(4.0, 0.0, 5.0, 0.0, color="#999999"),
        ]
        boundary = DashedBoundary(
            {0: 1.0, 1: 1.0, 2: 1.0},
            ((1.0, 0.0, 2.0, 0.0), (5.0, 0.0, 2.0, 0.0), (1.0, 0.0, 5.0, 0.0)),
            (style_key(lines[0]),) * 3,
        )
        colored = module._colored(lines, boundary, ("#111111",))
        self.assertEqual(colored.bridges, ((1.0, 0.0, 2.0, 0.0),))
        self.assertEqual(colored.bridge_styles, (style_key(lines[0]),))

    def test_each_of_two_dashed_outlines_with_a_shared_side_is_reported(self):
        def square(rect, color):
            style = PdfPathStyleDto(mat.OUTLINE_WIDTH, (), color, 0, True, False)
            return [
                _styled(*dash, style=style)
                for x1, y1, x2, y2 in mat.rect_segments(rect)
                for dash in mat.dash_line((x1, y1), (x2, y2), (6.0, 3.0))
            ]

        red = square((100, 100, 250, 250), 0xFF0000FF)
        blue = square((250, 100, 400, 250), 0x0000FFFF)
        walls = [
            _styled(*segment)
            for rect in ((120, 120, 230, 230), (270, 120, 380, 230))
            for segment in mat.rect_segments(rect)
        ]
        for order, dashes in (("red first", red + blue), ("blue first", blue + red)):
            self.pdf.segments = dashes + walls
            for x in (175, 325):
                with self.subTest(order=order, seed=x):
                    found = self.service_m1b.find_regions(
                        self.snapshot(),
                        [80, 80, 420, 270],
                        options=RegionSearchOptions(seed_pts=[x, 175]),
                    )
                    (region,) = found["data"]["regions"]
                    self.assertAlmostEqual(region["area_sf"], _sf(12100.0), delta=0.01)
                    self.assertIsNotNone(region["dashed_outline"])
                    self.assertAlmostEqual(
                        region["dashed_outline"]["area_sf"], _sf(22500.0), delta=0.01
                    )

    def test_a_gap_that_is_only_half_located_is_worded_as_unlocated(self):
        for p1, p2 in (((1.0, 2.0), None), (None, (3.0, 4.0))):
            with self.subTest(p1=p1, p2=p2):
                self.assertEqual(
                    module._gap_assumption_text(module._GapRecord(18.0, p1, p2)),
                    (
                        AI_TAKEOFF_PROPOSAL_SERVICE_LABEL_UP_TO_IN.format(
                            length_in=18.0
                        ),
                        AI_TAKEOFF_PROPOSAL_SERVICE_MESSAGE_THE_FILL_MAY_HAVE_CLOSED_OPENINGS.format(
                            length_in=18.0
                        ),
                    ),
                )

    def test_a_closed_gap_is_worded_with_its_length_and_ends(self):
        self.pdf.segments = _door_room()
        self.raster_result = RasterResult(
            ((100.0, 100.0), (400.0, 100.0), (400.0, 300.0), (100.0, 300.0)), False, 4.0
        )
        (region,) = self.find(seed_pts=[250, 200], max_gap_in=40.0)["data"]["regions"]
        data = self.service_m1b.propose_element(
            "slab",
            "p1",
            options=ElementOptions(
                region_id=region["id"], thickness_in=4.0, top_elev_in=0.0
            ),
        )["data"]
        (closing,) = data["assumptions"]
        # The door is 200 to 254 on the y=300 wall: 54 pt * 2/3 in per pt = 36 in.
        self.assertEqual(
            closing["value"]["value"],
            AI_TAKEOFF_PROPOSAL_SERVICE_LABEL_GAP_IN.format(length_in=36.0),
        )
        self.assertEqual(
            closing["reason"]["value"],
            AI_TAKEOFF_PROPOSAL_SERVICE_MESSAGE_THE_OUTLINE_WAS_CLOSED_ACROSS_A.format(
                length_in=36.0, x1=200.0, y1=300.0, x2=254.0, y2=300.0
            ),
        )

    def test_an_open_gap_and_an_ignored_outline_are_worded_in_full(self):
        self.pdf.segments = _two_rooms()
        (region,) = self.service_m1b.find_regions(
            self.snapshot(), ROOM_BOX, options=RegionSearchOptions(seed_pts=[200, 200])
        )["data"]["regions"]
        data = self.service_m1b.propose_element(
            "slab",
            "p1",
            options=ElementOptions(
                region_id=region["id"], thickness_in=4.0, top_elev_in=0.0
            ),
        )["data"]
        (open_gap,) = data["assumptions"]
        self.assertEqual(
            open_gap["value"]["value"],
            AI_TAKEOFF_PROPOSAL_SERVICE_LABEL_IN_OPENING_NOT_CLOSED.format(
                length_in=39.0
            ),
        )
        self.assertEqual(
            open_gap["reason"]["value"],
            AI_TAKEOFF_PROPOSAL_SERVICE_MESSAGE_THE_REGION_RUNS_THROUGH_A.format(
                length_in=39.0, x1=300.0, y1=150.0, x2=300.0, y2=208.5
            ),
        )
        record = _RegionRecord("p1", (), (), (), False, K, (), 1234.56)
        ((value, reason),) = module._region_warnings(record)
        self.assertEqual(
            value, AI_TAKEOFF_PROPOSAL_SERVICE_LABEL_DASHED_OUTLINE_IGNORED
        )
        self.assertEqual(
            reason,
            AI_TAKEOFF_PROPOSAL_SERVICE_MESSAGE_THE_SEED_IS_INSIDE_A_CLOSED.format(
                area_sf=1234.56
            ),
        )


class WaveSevenElementTests(ProposalTestCase):
    """Wave 7 second pass: element proposals."""

    SQUARE: ClassVar[list] = [0.0, 0.0, 480.0, 0.0, 480.0, 360.0, 0.0, 360.0]

    def test_the_thickness_limit_message_names_the_limit(self):
        for thickness in (0, 120.5):
            with self.subTest(thickness=thickness):
                error = self.assert_error(
                    "invalid_argument",
                    lambda *, thickness=thickness: self.service_m1b.propose_element(
                        "slab",
                        "p1",
                        options=ElementOptions(
                            polygon_ost=self.SQUARE, thickness_in=thickness
                        ),
                    ),
                )
                self.assertEqual(
                    error.message, "thickness_in must be above 0 and at most 120"
                )

    def test_a_dropped_hole_is_recorded_with_its_count_and_reason(self):
        record = _RegionRecord(
            "p1",
            (0.0, 0.0, 480.0, 0.0, 480.0, 360.0, 0.0, 360.0),
            (
                (100.0, 100.0, 160.0, 100.0, 160.0, 160.0, 100.0, 160.0),
                (-10.0, 200.0, 50.0, 200.0, 50.0, 250.0, -10.0, 250.0),
            ),
            (),
            False,
            K,
        )
        region_id = self.service_m1b._store_region(record)
        data = self.service_m1b.propose_element(
            "slab",
            "p1",
            options=ElementOptions(
                region_id=region_id, thickness_in=8.0, top_elev_in=0.0
            ),
        )["data"]
        (other,) = data["assumptions"]
        self.assertEqual(
            other["value"]["value"], AI_TAKEOFF_PROPOSAL_SERVICE_LABEL_ONE_HOLE_LEFT_OUT
        )
        self.assertEqual(
            other["reason"]["value"],
            AI_TAKEOFF_PROPOSAL_SERVICE_MESSAGE_ONE_TRACED_HOLE_CROSSED_THE_OUTLINE,
        )

    def test_several_dropped_holes_are_counted_in_the_plural(self):
        record = _RegionRecord(
            "p1",
            (0.0, 0.0, 480.0, 0.0, 480.0, 360.0, 0.0, 360.0),
            (
                (-10.0, 200.0, 50.0, 200.0, 50.0, 250.0, -10.0, 250.0),
                (-10.0, 50.0, 50.0, 50.0, 50.0, 90.0, -10.0, 90.0),
            ),
            (),
            False,
            K,
        )
        region_id = self.service_m1b._store_region(record)
        data = self.service_m1b.propose_element(
            "slab",
            "p1",
            options=ElementOptions(
                region_id=region_id, thickness_in=8.0, top_elev_in=0.0
            ),
        )["data"]
        (other,) = data["assumptions"]
        self.assertEqual(
            other["value"]["value"],
            AI_TAKEOFF_PROPOSAL_SERVICE_LABEL_HOLES_LEFT_OUT.format(hole_count=2),
        )
        self.assertEqual(
            other["reason"]["value"],
            AI_TAKEOFF_PROPOSAL_SERVICE_MESSAGE_TRACED_HOLES_CROSSED_THE_OUTLINE.format(
                hole_count=2
            ),
        )
        self.assertEqual(other["value"]["value"], "2 holes left out")

    def test_a_region_found_on_one_page_is_unknown_on_another(self):
        self.pdf.segments = _rect(100, 100, 200, 200)
        region = self.service_m1b.find_regions(self.snapshot(), [0, 0, 600, 700])[
            "data"
        ]["regions"][0]
        error = self.assert_error(
            "not_found",
            lambda: self.service_m1b.propose_element(
                "slab",
                "p2",
                options=ElementOptions(region_id=region["id"], thickness_in=8.0),
            ),
        )
        self.assertEqual(error.message, "Unknown region_id for this page")
        proposed = self.service_m1b.propose_element(
            "slab",
            "p1",
            options=ElementOptions(region_id=region["id"], thickness_in=8.0),
        )
        self.assertEqual(proposed["data"]["status"], "proposed")


class WaveSevenSegmentCountTests(unittest.TestCase):
    """Wave 7 second pass: only segments with four finite coordinates are counted."""

    SEGMENTS: ClassVar[list] = [
        (0.0, 0.0, 1.0, 1.0),
        (0.0, 0.0, math.inf, 1.0),
        (math.nan, 0.0, 1.0, 1.0),
        (math.inf, -math.inf, math.nan, math.inf),
        (2.0, 2.0, 3.0, 3.0),
    ]

    def test_a_segment_with_any_non_finite_coordinate_is_not_counted(self):
        self.assertEqual(module._finite_count(self.SEGMENTS), 2)
        self.assertEqual(module._finite_count([]), 0)

    def test_the_cap_check_counts_only_segments_with_four_finite_coordinates(self):
        counted = []
        with mock.patch.object(module, "check_segment_count", counted.append):
            module._check_segment_cap(self.SEGMENTS)
        self.assertEqual(counted, [2])

    def test_a_cap_refusal_from_the_planar_search_is_an_invalid_argument(self):
        with (
            mock.patch.object(
                module,
                "find_planar_regions_report",
                side_effect=RegionTooComplex("too many segments"),
            ),
            self.assertRaises(AiTakeoffRequestError) as raised,
        ):
            module._planar([], 0.0, 48.0)
        self.assertEqual(raised.exception.code, "invalid_argument")
        self.assertEqual(raised.exception.message, "too many segments")
        with mock.patch.object(
            module,
            "find_planar_regions_report",
            side_effect=RegionTooComplex("too many segments"),
        ):
            self.assertIsNone(module._planar_within_cap([], 0.0, 48.0))


class WaveSevenOpeningReachTests(unittest.TestCase):
    def test_a_run_end_up_to_three_tolerances_from_a_wall_end_still_snaps_to_it(self):
        # At 1 px per pt the tolerance is 3 pt and the snap reach 3 * 3 = 9 pt (a pen of
        # 3.5 adds only 1.75). The outline hugs the wall 3 pt above it, swings out at
        # x = 34 (6 pt left of the wall end at (40, 0), 6.7 pt away from it) and
        # comes back at x = 43, straight above the next wall's end at (43, 0): the
        # first end is only reached with the 9 pt reach (an additive 3 + 3 = 6 pt
        # reach would miss it), the second end is the one nearer the seed.
        ring = (
            (0.0, 3.0),
            (34.0, 3.0),
            (34.0, 6.0),
            (43.0, 6.0),
            (43.0, 3.0),
            (100.0, 3.0),
            (100.0, 60.0),
            (0.0, 60.0),
        )
        segments = [(0.0, 0.0, 40.0, 0.0), (43.0, 0.0, 100.0, 0.0)]
        self.assertEqual(
            module._sealed_openings(
                RasterResult(ring, False, 1.0), segments, 3.5, (70.0, 30.0)
            ),
            [(40.0, 0.0, 43.0, 0.0)],
        )


class WaveSevenLeakAndWordingTests(ProposalTestCase):
    """Wave 7 second pass: leak guard without a face, rounding in the wording."""

    find = DashedBoundaryTests.find

    def test_an_empty_optional_text_is_still_text_and_gets_the_default(self):
        data = self.service_m1b.propose_scale(
            "p1", [0, 0], [100, 0], preset="1:12", reason=""
        )["data"]
        self.assertEqual(
            data["assumptions"][0]["reason"]["value"],
            AI_TAKEOFF_PROPOSAL_SERVICE_MESSAGE_SCALE_PROPOSED_BY_THE_AI_FROM,
        )

    def test_a_dashed_search_that_runs_out_of_time_bridges_nothing(self):
        # The mat page's dashed pieces have bridges. The dashes-only region runs out
        # of time after the first outline pass: no bridge may be added to the
        # linework, and no dashed piece is used as a boundary.
        self.pdf.segments = _mat_page()
        real = module._dashed_outline
        calls = []

        def outline(*args, **kwargs):
            calls.append(1)
            if len(calls) == _LATE_TIMEOUT_CALL:
                msg = "late"
                raise DashedAnalysisTimeout(msg)
            return real(*args, **kwargs)

        with mock.patch.object(module, "_dashed_outline", outline):
            data = self.find(boundary_kinds=["dashed"])["data"]
        self.assertEqual(len(calls), 2)
        self.assertEqual(data["dashed_analysis"], "skipped_time_budget")
        self.assertEqual(data["dash_bridge_count"], 0)
        self.assertEqual(data["segment_count"], 0)
        self.assertEqual(data["regions"], [])

    def test_a_closed_gap_and_an_open_gap_are_worded_with_ends_rounded_to_a_tenth(
        self,
    ):
        # Ends (10.26, 20.54) and (30.74, 40.12) read (10.3, 20.5) and (30.7, 40.1).
        closed = module._GapRecord(36.0, (10.26, 20.54), (30.74, 40.12))
        self.assertEqual(
            module._gap_assumption_text(closed),
            (
                AI_TAKEOFF_PROPOSAL_SERVICE_LABEL_GAP_IN.format(length_in=36.0),
                AI_TAKEOFF_PROPOSAL_SERVICE_MESSAGE_THE_OUTLINE_WAS_CLOSED_ACROSS_A.format(
                    length_in=36.0, x1=10.3, y1=20.5, x2=30.7, y2=40.1
                ),
            ),
        )
        record = _RegionRecord("p1", (), (), (), False, K, (closed,))
        ((value, reason),) = module._region_warnings(record)
        self.assertEqual(
            value,
            AI_TAKEOFF_PROPOSAL_SERVICE_LABEL_IN_OPENING_NOT_CLOSED.format(
                length_in=36.0
            ),
        )
        self.assertEqual(
            reason,
            AI_TAKEOFF_PROPOSAL_SERVICE_MESSAGE_THE_REGION_RUNS_THROUGH_A.format(
                length_in=36.0, x1=10.3, y1=20.5, x2=30.7, y2=40.1
            ),
        )

    def test_openings_are_not_reported_when_no_face_holds_the_seed(self):
        # A raster fill around two open-ended walls (no side walls) with one opening
        # in the partition: closing it still leaves no closed face around the seed,
        # so there is nothing to split and nothing is reported. With the left wall
        # drawn the same opening is reported (the control).
        ring = ((60.0, 60.0), (540.0, 60.0), (540.0, 340.0), (60.0, 340.0))
        segments = [
            (100.0, 100.0, 500.0, 100.0),
            (100.0, 300.0, 500.0, 300.0),
            (300.0, 100.0, 300.0, 150.0),
            (300.0, 150.0 + GAP_PTS, 300.0, 300.0),
        ]

        def open_gaps(drawn):
            report = module._planar(drawn, 0.0, 48.0)
            choice = module._SeedChoice(report, raster=RasterResult(ring, False, 0.0))
            return module._open_gaps(drawn, choice, (200.0, 200.0), ring, K, 48.0)

        self.assertEqual(open_gaps(segments), ((), "complete"))
        (opening,), leak_guard = open_gaps([*segments, (100.0, 100.0, 100.0, 300.0)])
        self.assertEqual(leak_guard, "complete")
        self.assertEqual(
            sorted([opening.p1, opening.p2]), [(300.0, 150.0), (300.0, 150.0 + GAP_PTS)]
        )


class WaveSevenRoundTwoCappedSearchTests(ProposalTestCase):
    """Wave 7 round 2: the seeded search with its closures pass over the cap.
    Same scenario and cap handling as SeededSegmentCapTests (a lowered cap through
    the two module globals), kept in its own class so those tests do not run twice.
    """

    find = FindRegionFilterTests.find
    sealed_page = RegionSearchBudgetTests.sealed_page
    fill_to = SeededSegmentCapTests.fill_to
    BOX: ClassVar[list] = [0, 0, 2000, 2000]
    CAP = 300

    def setUp(self):
        super().setUp()
        budget = mock.patch.object(module, "REGION_SEARCH_BUDGET_S", 1e6)
        budget.start()
        self.addCleanup(budget.stop)
        for target in (planar_module, module):
            patch = mock.patch.object(target, "MAX_REGION_SEGMENTS", self.CAP)
            patch.start()
            self.addCleanup(patch.stop)

    def capped_find(self, boundary_kinds=None):
        self.sealed_page()
        self.fill_to(self.CAP)
        return self.find(
            bbox=self.BOX,
            seed_pts=[250, 200],
            max_gap_in=40.0,
            min_width=0.0,
            boundary_kinds=boundary_kinds,
        )["data"]

    def test_a_closures_pass_over_the_cap_leaves_nothing_for_the_leak_check_to_split(
        self,
    ):
        # The door closures were found but their planar pass was over the cap, so the
        # raster region stands. The leak check then has no opening to try (no dangling
        # wall ends face each other beyond the door the fill sealed) and reports
        # "complete" without running its own pass over the cap.
        for boundary_kinds in (None, ["wall", "thin"]):
            with self.subTest(boundary_kinds=boundary_kinds):
                data = self.capped_find(boundary_kinds)
                self.assertEqual(data["closures"], "skipped_segment_cap")
                self.assertEqual(data["leak_guard"], "complete")
                (region,) = data["regions"]
                self.assertEqual(region["method"], "raster")
                self.assertEqual(region["open_gaps"], [])

    def test_the_door_the_fill_sealed_is_listed_from_the_run_start_to_its_end(self):
        # The raster ring runs (100,100) (400,100) (400,300) (100,300): along the y=300
        # wall it comes from x=400, so it reaches the 54 pt door (254 .. 200) at 254
        # first. 54 pt * 2/3 in per pt = 36 in.
        for boundary_kinds in (None, ["wall", "thin"]):
            with self.subTest(boundary_kinds=boundary_kinds):
                (region,) = self.capped_find(boundary_kinds)["regions"]
                self.assertEqual(
                    region["gaps"],
                    [
                        {
                            "p1_pts": [254.0, 300.0],
                            "p2_pts": [200.0, 300.0],
                            "length_in": 36.0,
                        }
                    ],
                )


class WaveSevenRoundTwoTests(ProposalTestCase):
    """Wave 7 round 2: gaps named by the verifier of the first round."""

    find = FindRegionFilterTests.find
    sealed_page = RegionSearchBudgetTests.sealed_page
    dimension_check = ScaleProposalTests.dimension_check
    dimension_text = ScaleProposalTests.dimension_text
    service_with = ScaleArgumentTests.service_with
    SQUARE_RING = WaveSevenTieBoundaryTests.SQUARE_RING
    seed_choice = WaveSevenTieBoundaryTests.seed_choice
    room_with_a_door = WaveSevenTieBoundaryTests.room_with_a_door

    def test_a_search_that_times_out_while_sealing_openings_is_a_skipped_search(self):
        # A deadline raised by the closures pass is not a segment cap: it ends the
        # whole search, with no regions and no pass reported as run.
        self.sealed_page()
        real = module.find_planar_regions_report

        def late_with_closures(segments, snap, gap, *args, **kwargs):
            if kwargs.get("closures"):
                msg = "late"
                raise RegionSearchTimeout(msg)
            return real(segments, snap, gap, *args, **kwargs)

        with mock.patch.object(
            module, "find_planar_regions_report", late_with_closures
        ):
            result = self.find(seed_pts=[250, 200], max_gap_in=40.0)
        data = result["data"]
        self.assertEqual(data["region_search"], "skipped_time_budget")
        self.assertEqual(data["regions"], [])
        self.assertEqual(data["closures"], "not_run")
        self.assertEqual(data["leak_guard"], "not_run")
        self.assertEqual(result["status"], "empty")

    def test_a_clockwise_raster_ring_still_picks_the_region_the_openings_sealed(self):
        # The raster fill is the 100 x 100 square drawn clockwise; the room with the
        # 20 pt door sealed is the same square (10000), so it is the answer.
        # The closure is listed in the direction the ring runs: (40, 0) to (60, 0)
        # counter-clockwise, (60, 0) to (40, 0) clockwise.
        for label, ring, closure in (
            ("counter-clockwise", self.SQUARE_RING, (40.0, 0.0, 60.0, 0.0)),
            ("clockwise", self.SQUARE_RING[::-1], (60.0, 0.0, 40.0, 0.0)),
        ):
            with self.subTest(label):
                choice = self.seed_choice(self.room_with_a_door(100.0), ring=ring)
                self.assertIsNone(choice.raster)
                self.assertEqual(abs(module.ring_area(choice.region.outer)), 10000.0)
                self.assertEqual(choice.closures, (closure,))
                self.assertEqual(choice.closures_status, "complete")

    def test_a_line_touches_a_box_whichever_way_it_is_drawn_on_all_four_sides(self):

        box = (10.0, 20.0, 30.0, 40.0)
        touching = (
            ((0, 25), (10, 25)),
            ((30, 25), (50, 25)),
            ((15, 0), (15, 20)),
            ((15, 40), (15, 60)),
            ((0, 30), (15, 0)),
            ((15, 60), (15, 30)),
            ((15, 0), (15, 30)),
            ((15, 60), (15, 35)),
            ((0, 25), (50, 25)),
            ((15, 0), (15, 60)),
            ((0, 50), (35, 35)),
        )
        apart = (
            ((0, 25), (9.9, 25)),
            ((30.1, 25), (50, 25)),
            ((15, 0), (15, 19.9)),
            ((15, 40.1), (15, 60)),
            ((0, 0), (5, 60)),
            ((50, 0), (35, 60)),
        )

        def line(first, second):
            return SimpleNamespace(x1=first[0], y1=first[1], x2=second[0], y2=second[1])

        for first, second in touching:
            for a, b in ((first, second), (second, first)):
                with self.subTest(a=a, b=b):
                    self.assertTrue(module._touches_box(line(a, b), box))
        for first, second in apart:
            for a, b in ((first, second), (second, first)):
                with self.subTest(a=a, b=b):
                    self.assertFalse(module._touches_box(line(a, b), box))

    def test_the_dimension_text_is_placed_by_the_centre_of_its_box(self):
        # Measured line (100, 100)-(532, 100): 432 pt, reach 108 pt. The centre of a
        # box 500..800 wide is 650, 118 pt past the line's end although its left edge
        # is 32 pt away: no dimension. Its mirror (box -300..140, centre -80) is 180 pt
        # before the line's start. Boxes centred on the line are used (controls).
        def check(left, right):
            self.pdf.runs = [
                PdfTextRunDto(
                    "24'-0\"",
                    left=left,
                    top=PAGE_HEIGHT - 96,
                    right=right,
                    bottom=PAGE_HEIGHT - 104,
                )
            ]
            return self.service_m1b.propose_scale(
                "p1", [100, 100], [532, 100], preset='1/4" = 1\' 0"'
            )["data"]["scale"]["dimension_check"]

        self.assertIsNone(check(500.0, 800.0))
        self.assertIsNone(check(-300.0, 140.0))
        self.assertEqual(check(500.0, 560.0)["real_in"], 288.0)
        self.assertEqual(check(60.0, 140.0)["real_in"], 288.0)

    def test_the_dimension_reach_is_36_points_for_a_short_measured_line(self):
        # (100, 100)-(110, 100): a quarter of 10 pt is 2.5, so the 36 pt minimum is the
        # reach. Text centred 36.05 pt below the line is out of reach, 35.95 is in.
        def check(centre_y):
            self.pdf.runs = [
                PdfTextRunDto(
                    "24'-0\"",
                    left=90.0,
                    top=PAGE_HEIGHT - (centre_y - 4.0),
                    right=120.0,
                    bottom=PAGE_HEIGHT - (centre_y + 4.0),
                )
            ]
            return self.service_m1b.propose_scale(
                "p1", [100, 100], [110, 100], preset='1/4" = 1\' 0"'
            )["data"]["scale"]["dimension_check"]

        self.assertIsNone(check(100.0 + 36.05))
        self.assertEqual(check(100.0 + 35.95)["real_in"], 288.0)

    def test_a_measured_dimension_is_checked_from_the_first_point_with_its_numbers(
        self,
    ):
        # 24'-0" = 288 in over 432 pt is 2/3 in per pt, the 1/4" scale exactly.
        data = self.dimension_check(290.0, first=(100, 300), second=(532, 300), x=150.0)
        check = data["scale"]["dimension_check"]
        self.assertEqual(
            (check["real_in"], check["error_pct"], check["agrees"]), (288.0, 0.0, True)
        )

    def test_the_stated_reason_leads_the_whole_dimension_warning(self):
        # 30'-0" = 360 in over 432 pt is 5/6 in per pt; the 1/4" scale (2/3) gives
        # 432 * 2/3 = 288 in, 20.0 percent below it: |2/3 - 5/6| / (5/6) = 0.2.
        data = self.dimension_check(
            90.0, text="30'-0\"", reason="Read from the title block"
        )
        self.assertEqual(
            data["assumptions"][0]["reason"]["value"],
            "Read from the title block A dimension near the measured points reads "
            "360 in, but this scale gives 288 in (20.0% off).",
        )

    def test_a_preset_a_little_over_one_percent_off_is_not_matched(self):
        # Against the 100 in per pt measured: 7276 / 72 = 101.0556 is 1.0556 percent
        # off and 7272.36 / 72 = 101.005 is 1.005 percent off.
        for sf2 in (7276.0, 7272.36):
            with self.subTest(sf2=sf2):
                service = self.service_with([(1.0, sf2, "101")])
                data = service.propose_scale("p1", [0, 0], [1, 0], real_in=100.0)[
                    "data"
                ]
                self.assertEqual(data["scale"]["sf1_sf2"], [1.0, 7200.0])

    def test_a_line_end_14_5_degrees_off_the_wall_still_continues_it(self):

        wall = SegmentGrid([(0.0, 0.0, 10.0, 0.0)])
        end = (10.0, 0.0)
        for degrees in (14.5, -14.5):
            radians = math.radians(degrees)
            other = (end[0] + 5.0 * math.cos(radians), end[1] + 5.0 * math.sin(radians))
            with self.subTest(degrees=degrees):
                self.assertIs(module._continues_a_line(end, other, wall), True)

    def test_an_opening_is_reported_up_to_72_inches_and_not_beyond(self):
        # 72 in is 108 pt at 2/3 in per pt: a 107 pt break (71.33 in) is an opening, a
        # 109 pt one (72.67 in) is too wide for the check.
        for gap, reported in ((107.0, True), (109.0, False)):
            with self.subTest(gap=gap):
                self.pdf.segments = _two_rooms(gap=gap)
                (region,) = self.service_m1b.find_regions(
                    self.snapshot(),
                    ROOM_BOX,
                    options=RegionSearchOptions(seed_pts=[200, 200]),
                )["data"]["regions"]
                self.assertEqual(len(region["open_gaps"]), int(reported))
                if reported:
                    self.assertAlmostEqual(
                        region["open_gaps"][0]["length_in"], gap * K, places=6
                    )

    def test_a_foreign_error_from_the_store_is_not_turned_into_a_request_error(self):
        # Only ChangesetError is translated; a programming error from the store must
        # surface as itself.
        uid = self.service_m1b.propose_scale("p1", [0, 0], [100, 0], preset="1:12")[
            "data"
        ]["changeset_id"]
        boom = RuntimeError("store broke")
        calls = {
            "add": lambda: self.service_m1b.propose_scale(
                "p1", [0, 0], [100, 0], preset="1:12"
            ),
            "add_assumption": lambda: self.service_m1b.update_assumption(
                uid, "add", subject="other", target_key="p1", value="v", reason="r"
            ),
            "request_apply": lambda: self.service_m1b.apply_changeset(uid),
            "discard": lambda: self.service_m1b.discard_changeset(uid),
        }
        for method, call in calls.items():
            with (
                self.subTest(method),
                mock.patch.object(self.proposals, method, side_effect=boom),
                self.assertRaisesRegex(RuntimeError, "store broke"),
            ):
                call()


class WaveSevenRoundTwoSegmentCapHintTests(unittest.TestCase):
    """Wave 7 round 2: the hint ignores widths that cannot be filtered on."""

    CAP = SegmentCapHintTests.CAP
    hint = SegmentCapHintTests.hint
    walls = staticmethod(SegmentCapHintTests.walls)

    def test_the_hint_runs_only_over_the_widths_of_stroked_lines(self):
        # Cap 5. Stroked: 6 lines of 0.5, 2 of 1.0, 1 of 2.0; an unstroked (filled)
        # line of width 0.75 is always kept and is no width to filter on. Naming 1
        # keeps 3 stroked + 1 unstroked = 4 lines; 0.75 is not a candidate.
        lines = self.walls(0.5, 6) + self.walls(1.0, 2) + self.walls(2.0, 1)
        lines.append(LineSegment(0.0, 5.0, 5.0, 5.0, width=0.75, stroked=False))
        self.assertEqual(
            self.hint(lines), "min_width 1 keeps 4 line segments and would pass."
        )

    def test_an_infinite_stroke_width_is_not_a_width_to_name(self):
        # 6 lines of 0.5 and 6 of 1.0 all stay over the cap of 5 at every finite width;
        # a stroke of infinite width would "pass" at width inf but is no usable width.
        lines = self.walls(0.5, 6) + self.walls(1.0, 6)
        lines.append(LineSegment(0.0, 5.0, 5.0, 5.0, width=math.inf))
        self.assertEqual(self.hint(lines), "")


class WaveSevenRoundTwoListingTests(ProposalTestCase):
    find = FindRegionFilterTests.find

    def test_the_unseeded_listing_bridges_only_the_dimension_line_ends(self):
        # Strengthens the `any(len(gaps) == 2)` of test_a_seed_closes_its_own_openings_
        # before_bridging_nearby_lines. With max_gap_in 40 (60 pt) the unseeded
        # search bridges, from the wall and dimension-line ends of _door_room plus
        # dimension_line: the wall ends (92, 308) / (408, 308) to the ticks' ends
        # (92, 326) / (408, 326) (18 pt = 12 in) and the dimension line's end
        # (92, 338) / (408, 338) to the inner wall's corners (100, 300) / (400, 300)
        # (hypot(8, 38) = 38.83 pt = 25.889 in); every gap of every listed region is
        # one of these four and each of the four is used by some region.
        self.pdf.segments = _door_room() + self.dimension_line()
        listed = self.find(max_gap_in=40.0)["data"]["regions"]
        bridges = {
            ((92.0, 308.0), (92.0, 326.0)): 12.0,
            ((408.0, 308.0), (408.0, 326.0)): 12.0,
            ((92.0, 338.0), (100.0, 300.0)): math.hypot(8.0, 38.0) * K,
            ((400.0, 300.0), (408.0, 338.0)): math.hypot(8.0, 38.0) * K,
        }
        seen = set()
        for region in listed:
            for gap in region["gaps"]:
                key = tuple(sorted((tuple(gap["p1_pts"]), tuple(gap["p2_pts"]))))
                self.assertIn(key, bridges)
                self.assertAlmostEqual(gap["length_in"], bridges[key], places=6)
                seen.add(key)
        self.assertEqual(seen, set(bridges))
        self.assertTrue(
            any(len(region["gaps"]) == _EXPECTED_GAP_COUNT for region in listed)
        )

    dimension_line = FindRegionFilterTests.dimension_line


class WaveSevenRoundTwoDefaultsTests(ProposalTestCase):
    def test_a_filter_record_defaults_to_no_width_source_and_no_boundary_kinds(self):
        filters = module._RegionFilters(
            max_gap_in=0.0,
            min_width=None,
            exclude_dashed=True,
            exclude_thin_curves=True,
            colors=None,
            min_area_sf=0.0,
            symbol_max_pts=48.0,
        )
        data = filters.to_dict()
        self.assertEqual(data["min_width_source"], "none")
        self.assertIsNone(data["boundary_kinds"])

    def test_a_raster_item_defaults_to_a_leak_check_that_did_not_run(self):
        ring = ((10.0, 10.0), (20.0, 10.0), (20.0, 20.0), (10.0, 20.0))
        item = self.service_m1b._raster_item(
            self.snapshot(), RasterResult(ring, False), K
        )
        self.assertIsNone(item["leak_risk"])
        self.assertIsNone(item["open_gap_count"])
        self.assertEqual(item["open_gaps"], [])


def _ring_edges(flat):
    points = [
        (round(x / K, 6), round(y / K, 6))
        for x, y in zip(flat[0::2], flat[1::2], strict=True)
    ]
    return {
        frozenset(edge) for edge in zip(points, points[1:] + points[:1], strict=True)
    }


def _rect_edges(x1, y1, x2, y2):
    return _ring_edges([value * K for value in (x1, y1, x2, y1, x2, y2, x1, y2)])


class RegionGeometryAndGapOrderTests(ProposalTestCase):
    find = FindRegionFilterTests.find

    def propose(self, region_id):
        return self.service_m1b.propose_element(
            "slab",
            "p1",
            options=ElementOptions(
                region_id=region_id, thickness_in=8.0, top_elev_in=0.0
            ),
        )["data"]

    def assumption_values(self, region):
        return [
            item["value"]["value"] for item in self.propose(region["id"])["assumptions"]
        ]

    @staticmethod
    def ends(gaps):
        return [(gap["p1_pts"], gap["p2_pts"]) for gap in gaps]

    def test_the_outline_and_holes_are_x_y_pairs_in_the_reply_and_in_the_changeset(
        self,
    ):
        room = (100, 200, 400, 600)
        holes = ((150, 250, 210, 350), (300, 450, 380, 520))
        self.pdf.segments = _rect(*room) + _rect(*holes[0]) + _rect(*holes[1])
        region = self.find()["data"]["regions"][0]
        (takeoff,) = self.store.get(self.propose(region["id"])["changeset_id"]).takeoffs
        for name, polygon, inner in (
            ("reply", region["polygon_ost"], region["holes_ost"]),
            ("changeset", takeoff.polygon, takeoff.holes),
        ):
            with self.subTest(name):
                self.assertEqual(_ring_edges(polygon), _rect_edges(*room))
                self.assertCountEqual(
                    [_ring_edges(hole) for hole in inner],
                    [_rect_edges(*hole) for hole in holes],
                )

    def test_open_gaps_and_their_assumptions_come_in_coordinate_order(self):
        self.pdf.segments = [
            _styled(*segment) for segment in mat.rect_segments((50, 100, 550, 300))
        ] + [
            _styled(200, 100, 200, 150),
            _styled(200, 195, 200, 300),
            _styled(400, 100, 400, 150),
            _styled(400, 180, 400, 300),
        ]
        (region,) = self.find(seed_pts=[300, 200])["data"]["regions"]
        self.assertEqual(
            self.ends(region["open_gaps"]),
            [([200.0, 150.0], [200.0, 195.0]), ([400.0, 150.0], [400.0, 180.0])],
        )
        self.assertEqual(
            self.assumption_values(region),
            [
                AI_TAKEOFF_PROPOSAL_SERVICE_LABEL_IN_OPENING_NOT_CLOSED.format(
                    length_in=length_in
                )
                for length_in in (30.0, 20.0)
            ],
        )

    def leaking_wall(self, openings):
        # A wall at y=200 with openings of 8 pt over one corridor below it: the
        # stubs under the wall are open too, so every opening leads to all of it.
        starts = [38.0 + 26.0 * index for index in range(openings)]
        segments = [*mat.rect_segments((20, 100, 590, 300)), (20, 200, 38, 200)]
        for start, end in itertools.pairwise([*starts, 590.0]):
            segments.append((start + 8.0, 200, end, 200))
            middle = start + 17.0
            segments += [(middle, 200, middle, 240), (middle, 250, middle, 300)]
        self.pdf.segments = [_styled(*segment) for segment in segments]
        data = self.find(seed_pts=[300, 150], exclude_dashed=False, min_width=0)["data"]
        (region,) = data["regions"]
        return data, region, [([x, 200.0], [x + 8.0, 200.0]) for x in starts]

    def test_every_open_gap_is_counted_and_the_first_twenty_are_listed(self):
        for openings, listed, leak_guard in (
            (19, 19, "complete"),
            (20, 20, "complete"),
            (21, 20, "open_gaps_truncated"),
        ):
            with self.subTest(openings=openings):
                data, region, expected = self.leaking_wall(openings)
                self.assertEqual(self.ends(region["open_gaps"]), expected[:listed])
                self.assertEqual(region["open_gap_count"], openings)
                self.assertEqual(data["leak_guard"], leak_guard)
                self.assertIs(region["leak_risk"], True)

    def test_a_listed_region_says_its_gaps_were_not_checked(self):
        self.leaking_wall(21)
        data = self.find(exclude_dashed=False, min_width=0)["data"]
        self.assertEqual(data["leak_guard"], "not_run")
        self.assertTrue(data["regions"])
        for region in data["regions"]:
            self.assertEqual(
                (region["open_gap_count"], region["leak_risk"], region["open_gaps"]),
                (None, None, []),
            )

    def test_open_gaps_that_are_not_listed_block_accept_too(self):
        for listed_limit, value, reason in (
            (
                20,
                AI_TAKEOFF_PROPOSAL_SERVICE_LABEL_ONE_MORE_OPENING_NOT_CLOSED,
                AI_TAKEOFF_PROPOSAL_SERVICE_MESSAGE_THE_REGION_RUNS_THROUGH_ONE_MORE,
            ),
            (
                19,
                AI_TAKEOFF_PROPOSAL_SERVICE_LABEL_MORE_OPENINGS_NOT_CLOSED.format(
                    gap_count=2
                ),
                AI_TAKEOFF_PROPOSAL_SERVICE_MESSAGE_THE_REGION_RUNS_THROUGH_MORE.format(
                    gap_count=2
                ),
            ),
        ):
            with (
                self.subTest(listed_limit=listed_limit),
                mock.patch.object(module, "MAX_OPEN_GAPS", listed_limit),
            ):
                _data, region, _expected = self.leaking_wall(21)
                data = self.propose(region["id"])
                assumptions = data["assumptions"]
                self.assertEqual(len(assumptions), listed_limit + 1)
                self.assertEqual(
                    data["blocking_assumption_ids"],
                    [item["id"] for item in assumptions],
                )
                rest = assumptions[-1]
                self.assertEqual(
                    (rest["value"]["value"], rest["reason"]["value"]), (value, reason)
                )
                uid = data["changeset_id"]
                for item in assumptions[:-1]:
                    self.store.accept_assumption(uid, item["id"])
                self.assertEqual(
                    [item.uid for item in self.store.get(uid).blocking_assumptions],
                    [rest["id"]],
                )
                self.store.accept_assumption(uid, rest["id"])
                self.assertEqual(self.store.get(uid).blocking_assumptions, ())

    def test_closed_gaps_and_their_assumptions_come_in_coordinate_order(self):
        self.pdf.segments = [
            _raw(100, 100, 200, 100),
            _raw(212, 100, 400, 100),
            _raw(400, 100, 400, 300),
            _raw(400, 300, 256, 300),
            _raw(250, 300, 100, 300),
            _raw(100, 300, 100, 100),
        ]
        (region,) = self.find(max_gap_in=10.0)["data"]["regions"]
        self.assertEqual(
            self.ends(region["gaps"]),
            [([200.0, 100.0], [212.0, 100.0]), ([250.0, 300.0], [256.0, 300.0])],
        )
        self.assertEqual(
            self.assumption_values(region),
            [
                AI_TAKEOFF_PROPOSAL_SERVICE_LABEL_GAP_IN.format(length_in=length_in)
                for length_in in (8.0, 4.0)
            ],
        )

    def test_openings_the_fill_sealed_are_listed_along_its_outline(self):
        # The outline runs along y=300 from x=400 back to x=100, so it meets the
        # opening at 330-300 before the one at 195-150.
        self.pdf.segments = [
            _styled(100, 300, 150, 300),
            _styled(195, 300, 300, 300),
            _styled(330, 300, 400, 300),
            _styled(100, 300, 100, 500),
            _styled(400, 300, 400, 500),
            _styled(100, 500, 400, 500),
        ]
        self.raster_result = RasterResult(
            ((100.0, 100.0), (400.0, 100.0), (400.0, 300.0), (100.0, 300.0)), False, 4.0
        )
        (region,) = self.find(seed_pts=[250, 200], max_gap_in=40.0)["data"]["regions"]
        self.assertEqual(region["method"], "raster")
        self.assertEqual(
            self.ends(region["gaps"]),
            [([330.0, 300.0], [300.0, 300.0]), ([195.0, 300.0], [150.0, 300.0])],
        )
        self.assertEqual(
            self.assumption_values(region),
            [
                AI_TAKEOFF_PROPOSAL_SERVICE_LABEL_GAP_IN.format(length_in=20.0),
                AI_TAKEOFF_PROPOSAL_SERVICE_LABEL_GAP_IN.format(length_in=30.0),
                AI_TAKEOFF_PROPOSAL_SERVICE_LABEL_PITS_AND_COLUMNS_NOT_LEFT_OUT,
            ],
        )


class RegionWithoutGapCheckTests(ProposalTestCase):
    find = FindRegionFilterTests.find

    def propose(self, **options):
        return self.service_m1b.propose_element(
            "slab",
            "p1",
            options=ElementOptions(thickness_in=8.0, top_elev_in=0.0, **options),
        )["data"]

    def unchecked(self, data):
        (takeoff,) = self.store.get(data["changeset_id"]).takeoffs
        self.assertEqual(
            data.get("outlines_to_confirm"), None if takeoff.gaps_checked else ["t1"]
        )
        self.assertEqual("outline_message" in data, not takeoff.gaps_checked)
        self.service_m1b.discard_changeset(data["changeset_id"])
        return not takeoff.gaps_checked

    def test_a_listed_region_must_be_confirmed_and_a_seeded_one_not(self):
        self.pdf.segments = _rect(100, 100, 300, 300)
        (listed,) = self.find()["data"]["regions"]
        (seeded,) = self.find(seed_pts=[200, 200])["data"]["regions"]
        self.assertEqual(seeded["open_gap_count"], 0)
        self.assertTrue(self.unchecked(self.propose(region_id=listed["id"])))
        self.assertFalse(self.unchecked(self.propose(region_id=seeded["id"])))

    def test_known_open_gaps_and_the_segment_cap_do_not_ask_twice(self):
        self.pdf.segments = _two_rooms()
        (leaking,) = self.find(seed_pts=[200, 200], bbox=ROOM_BOX)["data"]["regions"]
        self.assertEqual(leaking["open_gap_count"], 1)
        data = self.propose(region_id=leaking["id"])
        self.assertFalse(self.unchecked(data))
        self.assertEqual(len(data["blocking_assumption_ids"]), 1)
        with mock.patch.object(
            module, "_open_gaps", return_value=((), "skipped_segment_cap")
        ):
            (capped,) = self.find(seed_pts=[200, 200], bbox=ROOM_BOX)["data"]["regions"]
        self.assertIsNone(capped["open_gap_count"])
        data = self.propose(region_id=capped["id"])
        self.assertFalse(self.unchecked(data))
        self.assertEqual(len(data["blocking_assumption_ids"]), 1)

    def test_an_outline_the_ai_gives_must_be_confirmed_even_as_a_copy(self):
        self.pdf.segments = _rect(100, 100, 300, 300)
        (seeded,) = self.find(seed_pts=[200, 200])["data"]["regions"]
        self.assertEqual(seeded["open_gap_count"], 0)
        square = [0.0, 0.0, 120.0, 0.0, 120.0, 120.0, 0.0, 120.0]
        hole = [12.0, 12.0, 24.0, 12.0, 24.0, 24.0, 12.0, 24.0]
        for name, given in (
            ("own outline", {"polygon_ost": square}),
            ("own holes", {"polygon_ost": square, "holes_ost": [hole]}),
            ("copy of a checked region", {"polygon_ost": seeded["polygon_ost"]}),
            (
                "claimed in the summary",
                {"polygon_ost": square, "summary": "region r1, checked for gaps"},
            ),
        ):
            with self.subTest(name):
                self.assertTrue(self.unchecked(self.propose(**given)))
        for region_id in (seeded["id"], "r99"):
            self.assert_error(
                "invalid_argument",
                lambda region_id=region_id: self.propose(
                    polygon_ost=square, region_id=region_id
                ),
            )
        self.assert_error("not_found", lambda: self.propose(region_id="r99"))

    def test_the_store_refuses_an_unconfirmed_outline_of_the_ai(self):
        data = self.propose(polygon_ost=[0.0, 0.0, 120.0, 0.0, 120.0, 120.0])
        uid = data["changeset_id"]
        self.service_m1b.apply_changeset(uid)
        with self.assertRaises(ChangesetError) as raised:
            self.store.approve(uid)
        self.assertEqual(raised.exception.code, "outline_unconfirmed")
        approved = self.store.approve(uid, confirmed_outlines=("t1",))
        self.assertEqual(approved.status, STATUS_APPLYING)

    def test_a_raster_region_without_a_check_must_be_confirmed(self):
        ring = ((10.0, 10.0), (20.0, 10.0), (20.0, 20.0), (10.0, 20.0))
        item = self.service_m1b._raster_item(
            self.snapshot(), RasterResult(ring, False), K
        )
        self.assertTrue(self.unchecked(self.propose(region_id=item["id"])))

    def test_a_filled_region_with_a_gap_check_does_not_ask(self):
        self.pdf.segments = _door_room()
        ring = ((100.0, 100.0), (400.0, 100.0), (400.0, 300.0), (100.0, 300.0))
        self.raster_result = RasterResult(ring, False, 4.0)
        for status, count in (("complete", 0), ("skipped_segment_cap", None)):
            with (
                self.subTest(status),
                mock.patch.object(module, "_planar_within_cap", return_value=None),
                mock.patch.object(module, "_open_gaps", return_value=((), status)),
            ):
                (region,) = self.find(seed_pts=[250, 200], max_gap_in=40.0)["data"][
                    "regions"
                ]
                self.assertEqual(
                    (region["method"], region["open_gap_count"]), ("raster", count)
                )
                data = self.propose(region_id=region["id"])
                capped = [
                    item
                    for item in data["assumptions"]
                    if item["value"]["value"]
                    == AI_TAKEOFF_PROPOSAL_SERVICE_LABEL_LEAK_CHECK_SKIPPED
                ]
                self.assertEqual(
                    [item["impact"] for item in capped], ["high"] * (count is None)
                )
                self.assertFalse(self.unchecked(data))

    def test_the_client_is_told_that_the_user_must_confirm(self):
        self.pdf.segments = _rect(100, 100, 300, 300)
        (listed,) = self.find()["data"]["regions"]
        proposed = self.propose(region_id=listed["id"])
        asked = self.service_m1b.apply_changeset(proposed["changeset_id"])["data"]
        for data in (proposed, asked):
            self.assertEqual(data["outlines_to_confirm"], ["t1"])
            self.assertIn("Only the user can confirm", data["outline_message"])
        self.assertEqual(data["status"], "pending_approval")


if __name__ == "__main__":
    unittest.main()
