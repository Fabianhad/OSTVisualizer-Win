"""Corpus worker on synthetic PDFs only (no client drawings)."""

import json
import subprocess
import sys
import tempfile
import types
import unittest
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar
from unittest import mock

import tests.helpers.mdb.schema_support as access
from ost_visualizer.application.dtos.ai_takeoff_dtos import (
    AiTakeoffRequestError,
    ElementOptions,
    RegionSearchOptions,
)
from ost_visualizer.domain.services.ai_linework import LineSegment
from ost_visualizer.domain.services.ai_sheet_text import PlanScale, ScaleCandidate
from ost_visualizer.presentation.services import ai_takeoff_pdf_source
from ost_visualizer.presentation.visualization.pdf import ost_pdf
from ost_visualizer.presentation.visualization.pdf.page_cache import PageCache
from tests.helpers import skips
from tests.helpers.child_environment import isolated_child_environment
from tests.integration.ai_takeoff import s101_fixture as fx
from tests.paths import REPO_ROOT
from tests.presentation.services.ai_takeoff_pdf_support import write_content_pdf
from tools import ai_takeoff_corpus as corpus, ai_takeoff_corpus_worker as worker
from tools.ai_takeoff_corpus import RUN_COLUMNS, TextRun

PLAN_TITLE = "BT /F1 14 Tf 450 60 Td (FOUNDATION PLAN) Tj ET\n"
SHEET_NUMBER = "BT /F1 20 Tf 520 20 Td (S-101) Tj ET\n"
TITLE = (
    PLAN_TITLE + 'BT /F1 9 Tf 450 45 Td (SCALE: 1/8" = 1\'-0") Tj ET\n' + SHEET_NUMBER
)
TWO_PLANS = (
    "BT /F1 14 Tf 60 400 Td (FRAMING PLAN) Tj ET\n"
    'BT /F1 9 Tf 60 385 Td (SCALE: 1/8" = 1\'-0") Tj ET\n'
    "BT /F1 14 Tf 330 400 Td (ROOF PLAN) Tj ET\n"
    'BT /F1 9 Tf 330 385 Td (SCALE: 1/4" = 1\'-0") Tj ET\n'
    "BT /F1 20 Tf 520 20 Td (S-102) Tj ET\n"
)


def _page_runs_keeps_asking_for_pages() -> AssertionError:
    return AssertionError("page_runs keeps asking for pages")


def _sheets_keeps_asking_for_pages() -> AssertionError:
    return AssertionError("sheets keeps asking for pages")


def _landscape_text(text, size, left, top):
    """Text that reads left to right once a portrait page is turned by /Rotate 90."""
    return f"BT /F1 {size} Tf 0 1 -1 0 {top} {left} Tm ({text}) Tj ET\n"


def _pages_pdf(path, contents, boxes=None):
    boxes = boxes or {}
    count = len(contents)
    font = 3 + 2 * count
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        (
            "<< /Type /Pages /Kids ["
            + " ".join(f"{3 + 2 * i} 0 R" for i in range(count))
            + f"] /Count {count} >>"
        ).encode("latin-1"),
    ]
    for index, content in enumerate(contents):
        data = content.encode("latin-1")
        objects.append(
            (
                f"<< /Type /Page /Parent 2 0 R "
                f"{boxes.get(index, '/MediaBox [0 0 612 792]')} "
                f"/Resources << /Font << /F1 {font} 0 R >> >> /Contents {4 + 2 * index} 0 R >>"
            ).encode("latin-1")
        )
        objects.append(
            f"<< /Length {len(data)} >>\nstream\n".encode("latin-1")
            + data
            + b"endstream"
        )
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    output = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(output))
        output += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(output)
    output += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        output += f"{offset:010d} 00000 n \n".encode()
    output += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
    ).encode()
    Path(path).write_bytes(bytes(output))
    return Path(path)


def _prepare_in_child(owner, pdf, prepared):
    # Access databases are created in a child process: every in-process DAO
    # engine stays alive until the test process ends and exhausts Jet's
    # "client tasks" when the whole suite shares one process.
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "tools.ai_takeoff_corpus_worker",
            "prepare",
            str(pdf),
            str(prepared.parent),
            str(prepared),
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=300,
        env=isolated_child_environment(owner, QT_QPA_PLATFORM="offscreen"),
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(completed.stderr[-2000:])
    return json.loads(prepared.read_text(encoding="utf-8"))


class WorkerHelperTests(unittest.TestCase):
    def test_content_classes(self):
        self.assertEqual(
            [worker._content(s, r) for s, r in ((5, 5), (5, 0), (0, 5), (0, 0))],
            ["vector_and_text", "vector", "text_only", "raster_only"],
        )

    def test_page_size_classes(self):
        self.assertEqual(worker._size_class(2592, 1728), "ARCH D 24x36")
        self.assertEqual(worker._size_class(1728, 2592), "ARCH D 24x36")
        self.assertEqual(worker._size_class(3024, 2160), "ARCH E1 30x42")
        self.assertEqual(worker._size_class(612, 792), "Letter")
        self.assertEqual(worker._size_class(1000, 700), "other 14x10")

    def test_interior_points_fall_inside_the_region(self):
        for name, ring, k, expected in (
            (
                "L-shaped room",
                [0, 0, 300, 0, 300, 60, 60, 60, 60, 300, 0, 300],
                2.0,
                [71.25, 26.25],
            ),
            (
                "strip along the right edge",
                [0, 0, 1000, 0, 1000, 1000, 960, 1000, 960, 1, 0, 1],
                1.0,
                [975.0, 475.0],
            ),
            (
                "strip along the left edge",
                [0, 0, 1000, 0, 1000, 1, 40, 1, 40, 1000, 0, 1000],
                1.0,
                [25.0, 475.0],
            ),
        ):
            with self.subTest(name):
                self.assertEqual(worker._interior_point(ring, k), expected)

    def test_a_ring_without_inside_samples_has_no_interior_point(self):
        self.assertIsNone(worker._interior_point([0, 0, 100, 100, 0, 0.001], 1.0))

    def test_timed_calls_report_error_codes_without_their_messages(self):

        def refuse():
            msg = "invalid_argument"
            raise AiTakeoffRequestError(msg, "SECRET drawing text")

        def crash():
            msg = "SECRET"
            raise ZeroDivisionError(msg)

        for call, status in (
            (refuse, "invalid_argument"),
            (crash, "exception:ZeroDivisionError"),
        ):
            timing, result = worker._timed(call)
            self.assertEqual((timing["status"], result), (status, None))
            self.assertGreaterEqual(timing["seconds"], 0.0)
            self.assertNotIn("SECRET", json.dumps(timing))
        timing, result = worker._timed(lambda: {"status": "ok", "data": {}})
        self.assertEqual((timing["status"], result["status"]), ("ok", "ok"))

    def test_the_wall_profile_finds_the_dominant_and_heaviest_long_classes(self):

        lines = [LineSegment(0, i, 200, i, width=2.0) for i in range(30)]
        lines += [LineSegment(0, 300 + i, 200, 300 + i, width=0.7) for i in range(10)]
        lines += [LineSegment(0, 400 + i, 10, 400 + i, width=0.25) for i in range(200)]
        lines += [LineSegment(0, 700 + i, 300, 700 + i, width=4.0) for i in range(5)]
        lines += [
            LineSegment(0, 800 + i, 300, 800 + i, width=6.0, dash=(6.0, 3.0))
            for i in range(9)
        ]
        lines += [LineSegment(0, 900, 500, 900, width=9.0)]
        profile = worker.wall_profile(lines)
        self.assertEqual(profile["dominant_wall_width"], 2.0)
        self.assertEqual(profile["heaviest_long_width"], 4.0)
        self.assertEqual(
            json.loads(profile["long_width_histogram"]),
            {"0.7": 2000.0, "2.0": 6000.0, "4.0": 1500.0, "9.0": 500.0},
        )
        self.assertEqual(
            worker.wall_profile([]),
            {
                "dominant_wall_width": None,
                "heaviest_long_width": None,
                "long_width_histogram": "{}",
            },
        )
        self.assertTrue(worker.removes_dominant(2.5, 2.0))
        self.assertFalse(worker.removes_dominant(2.0, 2.0))
        self.assertFalse(worker.removes_dominant(None, 2.0))
        self.assertFalse(worker.removes_dominant(3.0, None))

    def test_annotation_linework_is_never_the_dominant_wall_weight(self):

        walls = [LineSegment(0, i, 200, i, width=2.0) for i in range(10)]
        grid = [LineSegment(0, 300 + i, 2000, 300 + i, width=0.24) for i in range(100)]
        profile = worker.wall_profile(walls + grid)
        self.assertEqual(profile["dominant_wall_width"], 2.0)
        self.assertEqual(worker.wall_profile(grid)["dominant_wall_width"], None)

    def test_the_auto_seed_skips_frame_sized_regions(self):
        k = 1.0
        frame = {"polygon_ost": [10, 10, 600, 10, 600, 780, 10, 780]}
        room = {"polygon_ost": [100, 100, 300, 100, 300, 300, 100, 300]}
        closet = {"polygon_ost": [400, 400, 420, 400, 420, 420, 400, 420]}
        self.assertIs(worker.seed_region([frame, room, closet], k, 612.0, 792.0), room)
        self.assertIsNone(worker.seed_region([frame], k, 612.0, 792.0))
        self.assertIsNone(worker.seed_region([], k, 612.0, 792.0))

    def test_region_shapes_against_the_search_box(self):
        k = 2.0
        inner = [20, 20, 200, 20, 200, 200, 20, 200]
        self.assertEqual(
            worker.region_shape(inner, k, 612.0, 792.0),
            (False, round(8100.0 / (612.0 * 792.0), 4)),
        )
        edge = [0, 0, 1224, 0, 1224, 1584, 0, 1584]
        self.assertEqual(worker.region_shape(edge, k, 612.0, 792.0), (True, 1.0))
        near = [0.4, 40, 100, 40, 100, 100, 0.4, 100]
        self.assertTrue(worker.region_shape(near, k, 612.0, 792.0)[0])
        self.assertEqual(worker.region_shape([], k, 612.0, 792.0), (False, 0.0))

    def test_wall_filter_failures(self):
        self.assertFalse(worker.wall_filter_failure(False, 0.2, 50))
        self.assertTrue(worker.wall_filter_failure(True, 0.2, 50))
        self.assertTrue(worker.wall_filter_failure(False, 0.81, 50))
        self.assertFalse(worker.wall_filter_failure(False, 0.8, 50))
        self.assertTrue(worker.wall_filter_failure(False, 0.2, 0))

    def test_drawing_text_leaves_out_the_title_block(self):

        runs = [
            TextRun('4" SLAB', 100, 100, 140, 108),
            TextRun("S-101", 2400, 1650, 2450, 1670),
            TextRun("FOUNDATION PLAN", 100, 1500, 300, 1514),
            TextRun("NOTE", 2000, 100, 2040, 108),
        ]
        self.assertEqual(worker.drawing_text_runs(runs, 2592.0, 1728.0), 1)
        self.assertEqual(worker.drawing_text_runs([], 2592.0, 1728.0), 0)

    def test_quadrants_tile_the_page(self):
        self.assertEqual(
            worker.quadrants(200.0, 100.0),
            [
                (0.0, 0.0, 100.0, 50.0),
                (100.0, 0.0, 200.0, 50.0),
                (0.0, 50.0, 100.0, 100.0),
                (100.0, 50.0, 200.0, 100.0),
            ],
        )

    def test_sheet_hint_rows_keep_metrics_and_the_sheet_number_only(self):
        hints = {
            "text_extractable": True,
            "reason": None,
            "sheet_number": {"value": "S-101", "untrusted": True, "truncated": False},
            "sheet_number_source": "label",
            "sheet_number_bbox_pts": [1, 2, 3, 4],
            "scale_candidates": [
                {"view_kind": "plan", "view_title": {"value": "SECRET"}},
                {"view_kind": None, "view_title": {"value": ""}},
            ],
            "plan_scale": {
                "status": "resolved",
                "label": '1/4"=1\'-0"',
                "sf1_sf2": [0.25, 12.0],
            },
            "title_block_crop_pts": [0, 0, 10, 10],
        }
        row = worker.sheet_hint_row(2, hints)
        self.assertEqual(
            row,
            {
                "index": 2,
                "sheet_number": "S-101",
                "sheet_number_source": "label",
                "text_extractable": True,
                "text_reason": "",
                "plan_scale_status": "resolved",
                "plan_scale_label": '1/4"=1\'-0"',
                "scale_candidates": 2,
                "scale_views": '{"none": 1, "plan": 1}',
                "title_block_crop": True,
            },
        )
        empty = dict(
            hints, sheet_number=None, sheet_number_source=None, reason="no_text"
        )
        self.assertEqual(
            (
                worker.sheet_hint_row(0, empty)["sheet_number"],
                worker.sheet_hint_row(0, empty)["text_reason"],
            ),
            ("", "no_text"),
        )

    def test_long_lines_count_from_exactly_72_points_and_four_per_width(self):

        def lines(length, count, **kwargs):
            return [
                LineSegment(0, i, length, i, **dict({"width": 2.0}, **kwargs))
                for i in range(count)
            ]

        def histogram(items):
            return json.loads(worker.wall_profile(items)["long_width_histogram"])

        self.assertEqual(histogram(lines(72.0, 4)), {"2.0": 288.0})
        self.assertEqual(histogram(lines(71.9, 4)), {})
        target = "ost_visualizer.domain.services.ai_linework.heavy_width_threshold"
        with mock.patch(target, return_value=0.0):
            few = worker.wall_profile(lines(100.0, 3))
            enough = worker.wall_profile(lines(100.0, 4))
        self.assertEqual(
            (few["dominant_wall_width"], few["heaviest_long_width"]), (None, None)
        )
        self.assertEqual(
            (enough["dominant_wall_width"], enough["heaviest_long_width"]), (2.0, 2.0)
        )
        self.assertEqual(histogram(lines(100.0, 4, width=None)), {})
        self.assertEqual(histogram(lines(100.0, 4, stroked=False)), {})
        self.assertEqual(histogram(lines(100.0, 4, dash=(3.0, 3.0))), {})
        self.assertEqual(histogram(lines(100.0, 4, width=2.004)), {"2.0": 400.0})

    def test_a_wall_exactly_as_heavy_as_the_threshold_is_dominant(self):

        items = [LineSegment(0, i, 100, i, width=2.0) for i in range(4)]
        items += [LineSegment(0, 50 + i, 100, 50 + i, width=1.0) for i in range(8)]
        target = "ost_visualizer.domain.services.ai_linework.heavy_width_threshold"
        for threshold, dominant in ((2.0, 2.0), (2.0 + 1e-6, None), (1.0, 1.0)):
            with self.subTest(threshold=threshold):
                with mock.patch(target, return_value=threshold):
                    profile = worker.wall_profile(items)
                self.assertEqual(profile["dominant_wall_width"], dominant)
        with mock.patch(target, return_value=1.5):
            self.assertEqual(worker.wall_profile(items)["dominant_wall_width"], 2.0)

    def test_region_shape_reads_triangles_and_ignores_empty_search_boxes(self):
        triangle = [10, 10, 50, 10, 10, 50]
        touches, share = worker.region_shape(triangle, 1.0, 100.0, 100.0)
        self.assertEqual((touches, share), (False, round(800.0 / 10000.0, 4)))
        self.assertEqual(
            worker.region_shape([10, 10, 50, 10], 1.0, 100.0, 100.0), (False, 0.0)
        )
        self.assertEqual(
            worker.region_shape([0, 0, 50, 0], 1.0, 100.0, 100.0), (False, 0.0)
        )
        small = [0, 0, 0.5, 0, 0.5, 0.5, 0, 0.5]
        self.assertEqual(worker.region_shape(small, 1.0, 0.5, 0.5), (True, 1.0))
        for width, height in ((0.0, 100.0), (100.0, 0.0), (-5.0, 100.0), (100.0, -5.0)):
            with self.subTest(width=width, height=height):
                self.assertEqual(
                    worker.region_shape(triangle, 1.0, width, height), (False, 0.0)
                )

    def test_a_region_within_one_point_of_the_search_box_edge_touches_it(self):
        def touches(low_x, low_y, high_x, high_y):
            polygon = [low_x, low_y, high_x, low_y, high_x, high_y, low_x, high_y]
            return worker.region_shape(polygon, 1.0, 200.0, 100.0)[0]

        self.assertFalse(touches(1.5, 20, 150, 60))
        self.assertTrue(touches(1.0, 20, 150, 60))
        self.assertFalse(touches(20, 1.5, 150, 60))
        self.assertTrue(touches(20, 1.0, 150, 60))
        self.assertFalse(touches(20, 20, 198.5, 60))
        self.assertTrue(touches(20, 20, 199.0, 60))
        self.assertFalse(touches(20, 20, 150, 98.5))
        self.assertTrue(touches(20, 20, 150, 99.0))

    def test_the_auto_seed_accepts_a_region_of_exactly_half_the_search_box(self):
        half = {"polygon_ost": [20, 0, 70, 0, 70, 200, 20, 200]}
        larger = {"polygon_ost": [20, 0, 70, 0, 70, 201, 20, 201]}
        self.assertIs(worker.seed_region([larger, half], 1.0, 100.0, 200.0), half)
        self.assertIsNone(worker.seed_region([larger], 1.0, 100.0, 200.0))

    def test_title_block_text_starts_at_seventy_and_eighty_percent_of_the_page(self):

        def count(left, right, top, bottom):
            return worker.drawing_text_runs(
                [TextRun("X", left, top, right, bottom)], 100.0, 100.0
            )

        self.assertEqual(count(60, 79, 10, 20), 1)
        self.assertEqual(count(60, 80, 10, 20), 0)
        self.assertEqual(count(10, 20, 70, 89), 1)
        self.assertEqual(count(10, 20, 70, 90), 0)

    def test_page_sizes_match_within_a_little_over_half_an_inch(self):
        label = worker._size_class
        self.assertEqual(label(36 * 72 + 30, 24 * 72), "ARCH D 24x36")
        self.assertEqual(label(36 * 72, 24 * 72 - 30), "ARCH D 24x36")
        self.assertEqual(label(36 * 72 + 65, 24 * 72), "other 37x24")
        self.assertEqual(label(36 * 72, 24 * 72 + 65), "other 36x25")
        self.assertEqual(label(36 * 72, 20 * 72), "other 36x20")
        self.assertEqual(label(40 * 72, 24 * 72), "other 40x24")
        self.assertEqual(label(48 * 72, 36.2 * 72), "ARCH E 36x48")
        self.assertEqual(label(11 * 72, 8.5 * 72), "Letter")

    def test_interior_points_start_at_the_centre_of_the_region(self):
        square = [0, 0, 200, 0, 200, 100, 0, 100]
        self.assertEqual(worker._interior_point(square, 2.0), [47.5, 23.75])
        offset = [100, 40, 300, 40, 300, 140, 100, 140]
        self.assertEqual(worker._interior_point(offset, 2.0), [97.5, 43.75])
        self.assertIsNone(worker._interior_point([0, 0, 1, 0, 2, 0], 1.0))

    def test_region_summaries_count_leaks_gaps_and_pass_the_exclusions_through(self):
        timing = {"status": "ok", "seconds": 0.5}
        result = {
            "data": {
                "regions": [
                    {"leak_risk": True, "gaps": [1, 2]},
                    {"leak_risk": False, "gaps": []},
                    {"leak_risk": True, "gaps": [3]},
                ],
                "total_count": 7,
                "suppressed_symbol_count": 4,
                "excluded": {"thin": 2, "dashed": 1},
            }
        }
        self.assertEqual(
            worker._region_summary("list", timing, result),
            {
                "list_status": "ok",
                "list_seconds": 0.5,
                "list_regions": 7,
                "list_leaks": 2,
                "list_gaps": 3,
                "list_suppressed": 4,
                "list_excluded": '{"dashed": 1, "thin": 2}',
            },
        )
        bare = {"data": {"regions": [{"leak_risk": False, "gaps": []}]}}
        self.assertEqual(
            worker._region_summary("x", timing, bare),
            {
                "x_status": "ok",
                "x_seconds": 0.5,
                "x_regions": 1,
                "x_leaks": 0,
                "x_gaps": 0,
                "x_suppressed": "",
                "x_excluded": "{}",
            },
        )
        failed = {"status": "invalid_argument", "seconds": 0.25}
        self.assertEqual(
            worker._region_summary("y", failed, None),
            {
                "y_status": "invalid_argument",
                "y_seconds": 0.25,
                "y_regions": 0,
                "y_leaks": 0,
                "y_gaps": 0,
                "y_suppressed": "",
                "y_excluded": "{}",
            },
        )

    def test_a_seeded_variant_records_the_region_it_found_and_why_it_found_none(self):
        class Proposal:
            def __init__(self, outcome):
                self.outcome = outcome
                self.calls = []

            def find_regions(self, snapshot, whole, **kwargs):
                self.calls.append((snapshot, whole, kwargs))
                if isinstance(self.outcome, Exception):
                    raise self.outcome
                return self.outcome

        def variant(outcome, min_width=1.5):
            proposal = Proposal(outcome)
            row = worker._seeded_variant(
                "v",
                proposal,
                "snap",
                [0.0, 0.0, 200.0, 100.0],
                [5.0, 6.0],
                min_width,
                1.0,
            )
            self.assertEqual(
                proposal.calls,
                [
                    (
                        "snap",
                        [0.0, 0.0, 200.0, 100.0],
                        {
                            "options": RegionSearchOptions(
                                seed_pts=[5.0, 6.0],
                                min_width=min_width,
                                max_gap_in=36.0,
                            )
                        },
                    )
                ],
            )
            return {key: value for key, value in row.items() if key != "v_seconds"}

        region = {
            "polygon_ost": [20, 20, 80, 20, 80, 60, 20, 60],
            "method": "vector",
            "area_sf": 12.5,
            "leak_risk": True,
            "open_gaps": [1, 2],
            "dashed_outline": {"x": 1},
        }
        self.assertEqual(
            variant(
                {"status": "ok", "data": {"regions": [region], "segment_count": 9}}
            ),
            {
                "v_status": "ok",
                "v_min_width": 1.5,
                "v_found": True,
                "v_segments": 9,
                "v_method": "vector",
                "v_area_sf": 12.5,
                "v_touches_edge": False,
                "v_box_ratio": round(2400.0 / 20000.0, 4),
                "v_leak": True,
                "v_open_gaps": 2,
                "v_dashed_outline": True,
                "v_wall_failure": False,
            },
        )
        plain = dict(region, open_gaps=None, dashed_outline=None, leak_risk=False)
        found = variant(
            {"status": "ok", "data": {"regions": [plain], "segment_count": 0}}
        )
        self.assertEqual(
            (found["v_open_gaps"], found["v_dashed_outline"], found["v_wall_failure"]),
            (0, False, True),
        )
        self.assertEqual(
            variant(
                {"status": "ok", "data": {"regions": [], "segment_count": 0}}, None
            ),
            {
                "v_status": "ok",
                "v_min_width": None,
                "v_found": False,
                "v_segments": 0,
                "v_wall_failure": True,
            },
        )
        self.assertEqual(
            variant({"status": "ok", "data": {"regions": [], "segment_count": 5}}),
            {
                "v_status": "ok",
                "v_min_width": 1.5,
                "v_found": False,
                "v_segments": 5,
                "v_wall_failure": False,
            },
        )
        self.assertEqual(
            variant({"status": "ok", "data": {"regions": []}})["v_segments"], 0
        )
        self.assertEqual(
            variant(RuntimeError("SECRET")),
            {
                "v_status": "exception:RuntimeError",
                "v_min_width": 1.5,
                "v_found": False,
            },
        )

    def test_sheet_hint_rows_report_the_sheet_number_source_and_a_missing_title_block(
        self,
    ):
        hints = {
            "text_extractable": False,
            "reason": None,
            "sheet_number": None,
            "sheet_number_source": None,
            "scale_candidates": [],
            "plan_scale": {"status": "none", "label": None},
            "title_block_crop_pts": None,
        }
        self.assertEqual(
            worker.sheet_hint_row(4, hints),
            {
                "index": 4,
                "sheet_number": "",
                "sheet_number_source": "",
                "text_extractable": False,
                "text_reason": "",
                "plan_scale_status": "none",
                "plan_scale_label": "",
                "scale_candidates": 0,
                "scale_views": "{}",
                "title_block_crop": False,
            },
        )

    def test_peak_memory_converts_the_working_set_to_megabytes_with_one_decimal(self):

        calls = []
        header = []

        def memory_info(handle, reference, size):
            calls.append((handle, size))
            header.append(int.from_bytes(bytes(reference._obj)[:4], "little"))
            reference._obj.PeakWorkingSetSize = int(1000.25 * 1024 * 1024)

        libraries = {
            "psapi": SimpleNamespace(GetProcessMemoryInfo=memory_info),
            "kernel32": SimpleNamespace(GetCurrentProcess=lambda: 77),
        }
        with mock.patch.object(worker.ctypes, "WinDLL", lambda name: libraries[name]):
            self.assertEqual(worker.peak_mb(), 1000.2)
        self.assertEqual(calls, [(77, worker.ctypes.sizeof(worker._Counters))])
        self.assertEqual(header, [worker.ctypes.sizeof(worker._Counters)])

    def test_long_line_lengths_are_summed_to_a_tenth_of_a_point(self):

        items = [LineSegment(0, i, 72.28, i, width=2.04) for i in range(4)]
        histogram = json.loads(worker.wall_profile(items)["long_width_histogram"])
        self.assertEqual(histogram, {"2.04": 289.1})

    def test_peak_memory_is_reported_in_megabytes(self):
        value = worker.peak_mb()
        self.assertGreater(value, 1.0)
        self.assertLess(value, 100000.0)


@skips.requires_access
class WorkerProcessTests(unittest.TestCase):
    # Pages of the shared bid that differ from the standard synthetic plan.
    (
        NO_SCALE_LABEL,
        QUARTER_SCALE,
        CROPPED,
        FRACTIONAL_SIZE,
        GENERAL_NOTES,
        TITLE_ONLY,
        OPEN_LINE,
        LANDSCAPE,
    ) = range(8)
    VARIANTS: ClassVar[list] = [
        fx.s101_content() + PLAN_TITLE + SHEET_NUMBER,
        fx.s101_content()
        + PLAN_TITLE
        + 'BT /F1 9 Tf 450 45 Td (SCALE: 1/4" = 1\'-0") Tj ET\n'
        + SHEET_NUMBER,
        fx.s101_content() + TITLE,
        fx.s101_content() + TITLE,
        "BT /F1 14 Tf 450 60 Td (GENERAL NOTES) Tj ET\n0 0 m 100 100 l S\n",
        TITLE,
        "2 w 100 100 m 400 100 l S\n" + TITLE,
        _landscape_text("FRAMING PLAN", 14, left=100, top=500)
        + _landscape_text("S-101", 10, left=300, top=540)
        + _landscape_text("SECTION A", 9, left=100, top=100)
        + _landscape_text("SECTION B", 9, left=100, top=200)
        + _landscape_text("SEE S-501", 20, left=100, top=300)
        + "2 w 100 100 m 100 400 l S\n",
    ]
    VARIANT_BOXES: ClassVar[dict] = {
        CROPPED: "/MediaBox [0 0 700 900] /CropBox [36 36 648 828]",
        FRACTIONAL_SIZE: "/MediaBox [0 0 612.34 791.66]",
        LANDSCAPE: "/MediaBox [0 0 612 792] /Rotate 90",
    }

    @classmethod
    def setUpClass(cls):
        # Two prepared scratch bids shared by the tests that only read them
        # (measure_page and sheets never write to the bid): the standard synthetic
        # plan alone, and one page for each variant.
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        work = Path(directory.name)
        cls.plan_path = work / "plan.json"
        cls.plan = _prepare_in_child(
            cls,
            write_content_pdf(work / "plan.pdf", fx.s101_content() + TITLE),
            cls.plan_path,
        )
        cls.plan_uid = cls.plan["pages"][0]["uid"]
        cls.variants = _prepare_in_child(
            cls,
            _pages_pdf(work / "variants.pdf", cls.VARIANTS, cls.VARIANT_BOXES),
            work / "variants.json",
        )

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.work = Path(directory.name)

    def call(self, *args):
        completed = subprocess.run(
            [sys.executable, "-m", "tools.ai_takeoff_corpus_worker", *args],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=300,
            env=isolated_child_environment(self, QT_QPA_PLATFORM="offscreen"),
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr[-2000:])

    def test_a_synthetic_plan_is_measured_against_a_scratch_access_bid(self):
        pdf = write_content_pdf(self.work / "plan.pdf", fx.s101_content() + TITLE)
        prepared = self.work / "plan.json"
        self.call("prepare", str(pdf), str(self.work), str(prepared))
        bid = json.loads(prepared.read_text(encoding="utf-8"))
        self.assertTrue(Path(bid["db"]).is_file())
        self.assertEqual([page["index"] for page in bid["pages"]], [0])
        out = self.work / "p1.json"
        seeds = [{"seed_pts": fx.SEED_PTS, "expected_sf": round(fx.ROOM_AREA_SF, 2)}]
        self.call(
            "page", str(prepared), bid["pages"][0]["uid"], json.dumps(seeds), str(out)
        )
        row = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(
            {
                key: row[key]
                for key in (
                    "status",
                    "kind",
                    "title",
                    "sheet_number_legacy",
                    "scale_status",
                    "plan_scale_status",
                    "content",
                )
            },
            {
                "status": "ok",
                "kind": "plan",
                "title": "FOUNDATION PLAN",
                "sheet_number_legacy": "S-101",
                "scale_status": "single",
                "plan_scale_status": "resolved",
                "content": "vector_and_text",
            },
        )
        self.assertNotIn("sheet_number", row)
        self.assertEqual(row["list_min_width_source"], "suggested")
        self.assertEqual(row["list_extraction_scope"], "page")
        self.assertEqual(row["box_quadrants_truncated"], "")
        self.assertEqual(row["proposal_holes_dropped"], 0)
        self.assertGreaterEqual(row["proposal_outline_vertices"], 4)
        self.assertLessEqual(abs(row["proposal_area_change_pct"]), 0.1)
        self.assertEqual(row["scale_used"], '1/8"=1\'-0"')
        self.assertEqual(
            (row["seed_source"], row["seed_method"], row["seed_gaps"]),
            ("hand", "vector", 1),
        )
        self.assertLess(abs(row["hand_error_pct"]), 0.5)
        self.assertEqual(
            (row["proposal_status"], row["proposal_assumptions"]), ("ok", 1)
        )
        self.assertEqual(row["kinds_dashed"], 1 + fx.EXPLODED_DASHES)
        self.assertGreater(row["peak_mb"], 1.0)
        self.assertEqual(set(row) - set(RUN_COLUMNS), set())
        text = out.read_text(encoding="utf-8")
        self.assertNotIn("IGNORE", text)
        self.assertNotIn("OFFICE", text)

    def test_sheet_hints_come_from_list_sheets_for_the_whole_pdf(self):
        pdf = _pages_pdf(
            self.work / "set.pdf",
            [TITLE, TWO_PLANS, "0 0 m 100 100 l S\n"],
        )
        prepared = self.work / "set.json"
        self.call("prepare", str(pdf), str(self.work), str(prepared))
        out = self.work / "set_sheets.json"
        self.call("sheets", str(prepared), str(out))
        hints = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual([hint["index"] for hint in hints], [0, 1, 2])
        self.assertEqual(
            [
                (h["sheet_number"], h["text_extractable"], h["text_reason"])
                for h in hints
            ],
            [("S-101", True, ""), ("S-102", True, ""), ("", False, "no_text")],
        )
        self.assertEqual(
            [(h["plan_scale_status"], h["scale_candidates"]) for h in hints],
            [("resolved", 1), ("ambiguous", 2), ("none", 0)],
        )
        self.assertEqual(hints[0]["plan_scale_label"], '1/8"=1\'-0"')
        self.assertEqual(json.loads(hints[1]["scale_views"]), {"plan": 2})
        self.assertTrue(all(hint["title_block_crop"] for hint in hints))
        self.assertEqual([hint["kind"] for hint in hints], ["plan", "plan", "unknown"])
        columns = set(RUN_COLUMNS)
        self.assertEqual(set(hints[0]) - {"index"} - columns, set())
        in_process = self.work / "in_process.json"
        self.assertEqual(worker.main(["sheets", str(prepared), str(in_process)]), 0)
        self.assertEqual(json.loads(in_process.read_text(encoding="utf-8")), hints)

    def test_prepare_refuses_unreadable_pdfs_and_replaces_an_old_scratch_bid(self):
        bad = self.work / "bad.pdf"
        bad.write_bytes(b"not a pdf")
        with self.assertRaisesRegex(RuntimeError, "PDF did not open"):
            worker.prepare(bad, self.work, self.work / "bad.json")
        pdf = write_content_pdf(self.work / "plan.pdf", fx.s101_content() + TITLE)
        stale = self.work / "plan.mdb"
        stale.write_bytes(b"stale scratch file")
        self.call("prepare", str(pdf), str(self.work), str(self.work / "plan.json"))
        self.assertNotEqual(stale.read_bytes()[:18], b"stale scratch file")
        self.assertEqual(len(list(self.work.glob("*.mdb"))), 1)
        with (
            mock.patch.object(
                access.DatabaseCreator, "create_database", return_value=False
            ),
            self.assertRaisesRegex(RuntimeError, "not created"),
        ):
            worker.prepare(pdf, self.work / "other", self.work / "other.json")

    def test_wall_width_variants_and_callouts_are_measured(self):

        row = worker.measure_page(self.plan, self.plan_uid, [])
        self.assertEqual(
            (row["dominant_wall_width"], row["suggestion_removes_dominant"]),
            (2.0, False),
        )
        self.assertEqual(row["suggested_min_width"], row["list_min_width"])
        for prefix, segments in (("default", 24), ("zero", 28), ("heavy", 24)):
            with self.subTest(prefix=prefix):
                self.assertEqual(row[f"{prefix}_status"], "ok")
                self.assertTrue(row[f"{prefix}_found"])
                self.assertFalse(row[f"{prefix}_touches_edge"])
                self.assertEqual(row[f"{prefix}_box_ratio"], 0.0081)
                self.assertEqual(row[f"{prefix}_segments"], segments)
                self.assertFalse(row[f"{prefix}_wall_failure"])
                self.assertEqual(row[f"{prefix}_open_gaps"], 0)
                self.assertIs(row[f"{prefix}_dashed_outline"], False)
        self.assertEqual(row["zero_min_width"], 0.0)
        self.assertEqual(row["heavy_min_width"], row["heaviest_long_width"])
        self.assertEqual(
            row["drawing_text_runs"],
            len(["OFFICE", "101"]) + len(fx.INJECTED.split()),
        )
        self.assertFalse(row["callouts_as_lines"])
        self.assertEqual(row["proposal_status"], "ok")
        self.assertEqual(
            sum(json.loads(row["proposal_subjects"]).values()),
            row["proposal_assumptions"],
        )
        self.assertEqual(set(row) - set(RUN_COLUMNS), set())

    def test_in_process_measurement_of_truncated_and_unseeded_pages(self):

        prepared, uid = self.plan, self.plan_uid
        row = worker.measure_page(prepared, uid, [])
        self.assertEqual(
            (row["extraction_truncated"], row["box_quadrants_truncated"]), (False, "")
        )
        self.assertEqual(row["seed_source"], "largest_region")
        self.assertEqual(
            (row["seed_status"], row["seed_method"], row["seed_area_sf"]),
            ("ok", "vector", 48.6667),
        )
        with mock.patch.object(ai_takeoff_pdf_source, "MAX_PAGE_PATH_ITEMS", 8):
            truncated = worker.measure_page(prepared, uid, [])
        self.assertTrue(truncated["extraction_truncated"])
        self.assertEqual(truncated["box_quadrants_truncated"], 3)
        self.assertEqual(truncated["list_extraction_scope"], "box")

    def test_plans_without_regions_skip_seeding_and_a_missed_hand_seed_stops(self):
        unseeded = self.measure_variant(self.OPEN_LINE)
        self.assertEqual(
            (unseeded["kind"], unseeded["seed_status"]), ("plan", "skipped")
        )
        missed = self.measure_variant(
            self.OPEN_LINE, [{"seed_pts": [-500.0, -500.0], "expected_sf": 5.0}]
        )
        self.assertEqual(missed["seed_source"], "hand")
        self.assertNotIn("hand_error_pct", missed)
        self.assertNotIn("proposal_status", missed)

    def measure_variant(self, index, seeds=()):
        uid = self.variants["pages"][index]["uid"]
        return worker.measure_page(self.variants, uid, list(seeds))

    def test_the_measured_row_reports_the_page_text_and_linework_counts(self):
        prepared, uid = self.plan, self.plan_uid
        seeds = [{"seed_pts": fx.SEED_PTS, "expected_sf": round(fx.ROOM_AREA_SF, 2)}]
        row = worker.measure_page(prepared, uid, seeds)
        label = '1/8"=1\'-0"'
        expected = {
            "status": "ok",
            "width_pts": 612.0,
            "height_pts": 792.0,
            "rotation": 0,
            "visible_offset": "no",
            "page_size_class": "Letter",
            "text_runs": 16,
            "segments": 143,
            "curves": 88,
            "extraction_truncated": False,
            "content": "vector_and_text",
            "outlined_text": False,
            "kind": "plan",
            "title": "FOUNDATION PLAN",
            "sheet_number_legacy": "S-101",
            "scale_status": "single",
            "scale_label": label,
            "scale_hits": 1,
            "plan_scale_status": "resolved",
            "plan_scale_label": label,
            "scale_used": label,
            "kinds_wall": 24,
            "kinds_dashed": 20,
            "kinds_thin": 28,
            "kinds_symbol": 71,
            "dash_arrays": 1,
            "dominant_wall_width": 2.0,
            "heaviest_long_width": 2.0,
            "drawing_text_runs": 9,
            "callouts_as_lines": False,
            "seed_source": "hand",
            "list_status": "ok",
            "list_extraction_scope": "page",
            "filtered_status": "ok",
            "seed_status": "ok",
            "seed_method": "vector",
            "seed_gaps": 1,
            "proposal_status": "ok",
            "proposal_assumptions": 1,
            "proposal_subjects": '{"closing_segment": 1}',
            # The region ring now starts at its lowest-left corner, so the simplified
            # outline of the gap-closed room is the plain 4-corner rectangle (it kept
            # one collinear gap vertex when the ring happened to start there).
            "proposal_outline_vertices": 4,
            "proposal_hole_vertices": 0,
            "proposal_holes_dropped": 0,
            "hand_expected_sf": 333.33,
        }
        self.assertEqual({key: row[key] for key in expected}, expected)
        self.assertEqual(json.loads(row["widths"])["fill"], 12)
        self.assertEqual(sum(json.loads(row["widths"]).values()), 143)
        self.assertGreater(row["heavy_threshold"], 0.0)
        self.assertGreater(row["list_regions"], 0)
        self.assertGreater(row["filtered_regions"], 0)
        self.assertEqual(row["list_gaps"], 0)
        self.assertAlmostEqual(row["seed_area_sf"], fx.ROOM_AREA_SF, delta=0.1)
        self.assertAlmostEqual(row["hand_error_pct"], 0.0, delta=0.5)
        for key in ("default_area_sf", "zero_area_sf", "heavy_area_sf"):
            self.assertAlmostEqual(row[key], fx.ROOM_AREA_SF, delta=0.1)

    def test_a_page_without_a_scale_label_is_measured_at_the_default_scale(self):
        seeds = [{"seed_pts": fx.SEED_PTS, "expected_sf": round(fx.ROOM_AREA_SF, 2)}]
        row = self.measure_variant(self.NO_SCALE_LABEL, seeds)
        self.assertEqual(
            (row["scale_status"], row["plan_scale_status"], row["plan_scale_label"]),
            ("none", "none", ""),
        )
        self.assertEqual(row["scale_used"], "default 1/8")
        self.assertEqual(row["scale_label"], "")
        self.assertAlmostEqual(row["seed_area_sf"], fx.ROOM_AREA_SF, delta=0.1)

    def test_a_page_with_its_own_scale_label_is_measured_again_at_that_scale(self):
        seeds = [{"seed_pts": fx.SEED_PTS, "expected_sf": round(fx.ROOM_AREA_SF, 2)}]
        row = self.measure_variant(self.QUARTER_SCALE, seeds)
        self.assertEqual(
            (row["plan_scale_status"], row["scale_used"]),
            ("resolved", '1/4"=1\'-0"'),
        )
        self.assertAlmostEqual(row["seed_area_sf"], fx.ROOM_AREA_SF / 4, delta=0.1)
        self.assertAlmostEqual(row["default_area_sf"], fx.ROOM_AREA_SF / 4, delta=0.1)
        self.assertEqual(row["proposal_status"], "ok")

    def test_a_cropped_page_reports_that_its_visible_area_is_offset(self):
        row = self.measure_variant(self.CROPPED)
        self.assertEqual(
            (row["visible_offset"], row["width_pts"], row["height_pts"]),
            ("yes", 612.0, 792.0),
        )

    def test_a_rotated_landscape_page_is_read_in_its_displayed_orientation(self):
        row = self.measure_variant(self.LANDSCAPE)
        expected = {
            "rotation": 90,
            "width_pts": 792.0,
            "height_pts": 612.0,
            "page_size_class": "Letter",
            "kind": "plan",
            "title": "FRAMING PLAN",
            "sheet_number_legacy": "S-101",
        }
        self.assertEqual({key: row[key] for key in expected}, expected)
        out = self.work / "sheets.json"
        worker.sheets(self.variants, out)
        hints = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(
            [hint["kind"] for hint in hints if hint["index"] == self.LANDSCAPE],
            ["plan"],
        )

    def test_measuring_and_listing_remove_their_temporary_folders_and_clear_the_cache(
        self,
    ):

        prepared, uid = self.plan, self.plan_uid
        created = []
        original = worker.tempfile.TemporaryDirectory

        def tracked(*args, **kwargs):
            directory = original(*args, **kwargs)
            created.append(directory)
            return directory

        with (
            mock.patch.object(worker.tempfile, "TemporaryDirectory", tracked),
            mock.patch.object(
                PageCache, "clear", autospec=True, side_effect=PageCache.clear
            ) as cleared,
        ):
            worker.measure_page(prepared, uid, [])
            self.assertEqual(cleared.call_count, 1)
            worker.sheets(prepared, self.work / "sheets.json")
            self.assertEqual(cleared.call_count, 2)
            with self.assertRaises(AiTakeoffRequestError):
                worker.measure_page(prepared, "missing-page", [])
            self.assertEqual(cleared.call_count, 3)
            with self.assertRaises(KeyError):
                worker.sheets(dict(prepared, pages=[]), self.work / "failed.json")
            self.assertEqual(cleared.call_count, 4)
        self.assertFalse((self.work / "failed.json").exists())
        self.assertEqual(len(created), 4)
        self.assertFalse(any(Path(directory.name).exists() for directory in created))

    def test_main_dispatches_each_command_and_adds_the_peak_memory(self):
        prepared, prepared_path = self.plan, self.plan_path
        sheets_path = self.work / "sheets.json"
        self.assertEqual(
            worker.main(["sheets", str(prepared_path), str(sheets_path)]), 0
        )
        self.assertEqual(
            [row["sheet_number"] for row in json.loads(sheets_path.read_text("utf-8"))],
            ["S-101"],
        )
        out = self.work / "page.json"
        self.assertEqual(
            worker.main(
                [
                    "page",
                    str(prepared_path),
                    prepared["pages"][0]["uid"],
                    "[]",
                    str(out),
                ]
            ),
            0,
        )
        row = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(row["kind"], "plan")
        self.assertGreater(row["peak_mb"], 1.0)

    def test_prepare_creates_one_named_page_per_pdf_page_in_order(self):
        pdf = _pages_pdf(self.work / "set.pdf", [TITLE, TWO_PLANS, "0 0 m 9 9 l S\n"])
        prepared_path = self.work / "set.json"
        # The reference-metadata step needs a DAO engine; skipping it keeps this
        # in-process creation from using up the process's Jet client tasks.
        with mock.patch.object(
            access.DatabaseCreator,
            "_apply_reference_schema_metadata",
            lambda *a, **k: None,
        ):
            self.assertEqual(worker.prepare(pdf, self.work, prepared_path), 0)
        prepared = json.loads(prepared_path.read_text(encoding="utf-8"))
        self.assertEqual([page["index"] for page in prepared["pages"]], [0, 1, 2])
        self.assertEqual(prepared["pdf"], str(pdf))
        self.assertEqual(prepared["db"], str(self.work / "set.mdb"))
        connections = access.MdbConnectionManager()
        try:
            stored = access.MdbReader(connections).get_bid_data(
                prepared["db"], prepared["bid_uid"]
            )[3]
        finally:
            connections.close()
        by_uid = {str(uid): page for uid, page in stored.items()}
        self.assertEqual(
            [by_uid[page["uid"]].name for page in prepared["pages"]],
            ["Page 1", "Page 2", "Page 3"],
        )
        for page in prepared["pages"]:
            stored_page = by_uid[page["uid"]]
            self.assertEqual(
                (
                    stored_page.width_pts,
                    stored_page.height_pts,
                    stored_page.scale_factor1,
                    stored_page.scale_factor2,
                    stored_page.image_path,
                ),
                (612.0, 792.0, 0.125, 12.0, str(pdf)),
            )
        pdf.unlink()
        Path(prepared["db"]).unlink()
        self.assertFalse(pdf.exists() or Path(prepared["db"]).exists())

    def test_pages_without_a_plan_or_without_linework_are_not_traced_in_process(self):
        for index, kind, segments in (
            (self.GENERAL_NOTES, "general_notes", 1),
            (self.TITLE_ONLY, "plan", 0),
        ):
            with self.subTest(kind=kind):
                row = self.measure_variant(index)
                self.assertEqual((row["kind"], row["segments"]), (kind, segments))
                self.assertEqual(
                    (row["list_status"], row["filtered_status"], row["seed_status"]),
                    ("skipped",) * 3,
                )
                self.assertNotIn("dominant_wall_width", row)

    def test_page_dimensions_are_reported_to_a_tenth_of_a_point(self):
        row = self.measure_variant(self.FRACTIONAL_SIZE)
        self.assertEqual((row["width_pts"], row["height_pts"]), (612.3, 791.7))

    def test_truncated_pages_count_only_the_quadrants_that_are_still_truncated(self):

        prepared, uid = self.plan, self.plan_uid
        for cap, quadrants in ((8, 3), (20, 2), (40, 1)):
            with self.subTest(cap=cap):
                with mock.patch.object(
                    ai_takeoff_pdf_source, "MAX_PAGE_PATH_ITEMS", cap
                ):
                    row = worker.measure_page(prepared, uid, [])
                self.assertTrue(row["extraction_truncated"])
                self.assertEqual(row["box_quadrants_truncated"], quadrants)

    def test_the_hand_seed_error_is_reported_in_percent_of_the_expected_area(self):
        prepared, uid = self.plan, self.plan_uid
        row = worker.measure_page(
            prepared, uid, [{"seed_pts": fx.SEED_PTS, "expected_sf": 300.0}]
        )
        self.assertAlmostEqual(row["hand_error_pct"], 11.111, places=2)
        self.assertEqual(row["hand_expected_sf"], 300.0)
        self.assertEqual(row["hand_error_pct"], round(row["hand_error_pct"], 3))

    def test_main_reads_the_command_line_when_no_arguments_are_passed(self):
        out = self.work / "sheets.json"
        command = ["worker", "sheets", str(self.plan_path), str(out)]
        with mock.patch.object(sys, "argv", command):
            self.assertEqual(worker.main(), 0)
        self.assertEqual(
            [
                row["sheet_number"]
                for row in json.loads(out.read_text(encoding="utf-8"))
            ],
            ["S-101"],
        )


class WorkerSupportTests(unittest.TestCase):
    """Small seams of the worker that need no PDF and no Access database."""

    def test_text_runs_are_collected_page_by_page_until_there_is_no_cursor(self):
        calls = []
        pages = {
            None: ("c1", [("A", [1, 2, 3, 4])]),
            "c1": ("c2", [("B", [5, 6, 7, 8]), ("C", [9, 10, 11, 12])]),
            "c2": (None, [("D", [13, 14, 15, 16])]),
        }

        class Read:
            def list_text(self, snapshot, cursor=None, limit=None):
                calls.append((snapshot, cursor, limit))
                if len(calls) > len(pages):
                    raise _page_runs_keeps_asking_for_pages()
                following, items = pages[cursor]
                meta = {"next_cursor": following} if following else {}
                return {
                    "data": {
                        "runs": [
                            {"text": {"value": text}, "bbox_pts": box}
                            for text, box in items
                        ]
                    },
                    "meta": meta,
                }

        runs = worker.page_runs(Read(), "snap")
        self.assertEqual(
            runs,
            [
                TextRun("A", 1, 2, 3, 4),
                TextRun("B", 5, 6, 7, 8),
                TextRun("C", 9, 10, 11, 12),
                TextRun("D", 13, 14, 15, 16),
            ],
        )
        self.assertEqual(
            calls, [("snap", None, 500), ("snap", "c1", 500), ("snap", "c2", 500)]
        )

    def test_the_peak_memory_is_read_after_the_page_was_measured(self):
        events = []

        def measure(prepared, uid, seeds):
            events.append(("measure", prepared, uid, seeds))
            return {"status": "ok"}

        def peak():
            events.append(("peak",))
            return 12.5

        with (
            tempfile.TemporaryDirectory() as directory,
            mock.patch.object(worker, "measure_page", measure),
            mock.patch.object(worker, "peak_mb", peak),
        ):
            prepared = Path(directory) / "prepared.json"
            prepared.write_text('{"pages": []}', encoding="utf-8")
            out = Path(directory) / "page.json"
            self.assertEqual(
                worker.main(["page", str(prepared), "u0", "[]", str(out)]), 0
            )
            row = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(events, [("measure", {"pages": []}, "u0", []), ("peak",)])
        self.assertEqual(row, {"status": "ok", "peak_mb": 12.5})

    def test_the_page_kind_is_read_from_the_pages_title_block_text(self):
        class Read:
            def list_text(self, snapshot, cursor=None, limit=None):
                return {
                    "data": {
                        "runs": [
                            {
                                "text": {"value": "FRAMING PLAN"},
                                "bbox_pts": [500, 700, 590, 712],
                            }
                        ]
                    },
                    "meta": {},
                }

        snapshot = types.SimpleNamespace(width_pts=612.0, height_pts=792.0)
        self.assertEqual(worker.page_kind(Read(), snapshot), "plan")

    def test_the_scratch_project_exposes_the_bid_and_its_pages_read_only(self):
        pages = [types.SimpleNamespace(uid="a"), types.SimpleNamespace(uid="b")]
        project = worker._ScratchProject("ref", "bid", pages)
        self.assertEqual(
            (project.get_current_bid_ref(), project.get_current_bid()), ("ref", "bid")
        )
        listed = project.get_all_pages()
        self.assertEqual(listed, pages)
        listed.clear()
        self.assertEqual(len(project.get_all_pages()), 2)
        self.assertIs(project.get_page("b"), pages[1])
        self.assertIsNone(project.get_page("missing"))
        self.assertEqual(project.get_page_takeoffs("a"), [])

    def test_the_scratch_read_service_reads_the_bid_once_and_always_closes_the_connection(
        self,
    ):
        events = []
        record = types.SimpleNamespace(page_index=0)

        class Connections:
            def close(self):
                events.append("close")

        class Reader:
            def __init__(self, connections):
                events.append("reader")

            def get_bid_data(self, db, bid_uid):
                events.append((db, bid_uid))
                if self.fail:
                    msg = "unreadable"
                    raise RuntimeError(msg)
                return (None, None, None, {"p": record})

            fail = False

        prepared = {"db": "x.mdb", "bid_uid": "bid-1", "pages": []}
        built = []

        def build(records, others):
            built.append((records, others))
            return {"p": types.SimpleNamespace(uid="p")}

        patches = (
            mock.patch(
                "ost_visualizer.infrastructure.mdb.connection_manager.MdbConnectionManager",
                Connections,
            ),
            mock.patch(
                "ost_visualizer.infrastructure.mdb.mdb_reader.MdbReader", Reader
            ),
            mock.patch(
                "ost_visualizer.domain.entities.page.build_pages_from_bid_data", build
            ),
        )
        with (
            tempfile.TemporaryDirectory() as sidecars,
            patches[0],
            patches[1],
            patches[2],
        ):
            _service, pages = worker._scratch_read_service(prepared, sidecars, object())
            self.assertEqual([page.uid for page in pages], ["p"])
            self.assertEqual(built, [({"p": record}, [])])
            self.assertEqual(events, ["reader", ("x.mdb", "bid-1"), "close"])
            events.clear()
            Reader.fail = True
            with self.assertRaises(RuntimeError):
                worker._scratch_read_service(prepared, sidecars, object())
            self.assertEqual(events[-1], "close")
            events.clear()
            worker._scratch_read_service(prepared, sidecars, object(), pages=pages)
            self.assertEqual(events, [])
            pages_for_service = []
            listed = worker._scratch_read_service(
                prepared, sidecars, object(), pages=pages_for_service
            )[0].list_sheets()["data"]
            self.assertEqual(
                (listed["bid_uid"], listed["bid_name"]["value"], listed["sheets"]),
                ("bid-1", "Corpus scratch", []),
            )

    def test_a_worker_that_cannot_open_the_pdf_fails_with_an_error_the_harness_classifies(
        self,
    ):
        # The harness classifies a failed worker from its exit code and the last
        # stderr line, so the uncaught RuntimeError must cross the process boundary
        # as exit 1 with the exception name at the start of that line, and must not
        # leave a prepared file or a scratch database behind.
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            bad = work / "bad.pdf"
            bad.write_bytes(b"not a pdf")
            prepared = work / "bad.json"
            command = [
                sys.executable,
                "-m",
                "tools.ai_takeoff_corpus_worker",
                "prepare",
                str(bad),
                str(work),
                str(prepared),
            ]
            done = subprocess.run(
                command,
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                timeout=120,
                env=isolated_child_environment(self, QT_QPA_PLATFORM="offscreen"),
                check=False,
            )
            last = [line for line in done.stderr.splitlines() if line.strip()][-1]
            self.assertEqual(done.returncode, 1)
            self.assertEqual(last, "RuntimeError: PDF did not open")
            self.assertEqual(corpus._exception_name(last), "RuntimeError")
            self.assertEqual(
                corpus._run_child(command, 120),
                {"status": "error", "error": "exit 1: RuntimeError"},
            )
            self.assertEqual(sorted(path.name for path in work.iterdir()), ["bad.pdf"])

    def test_the_memory_counters_structure_has_the_win32_layout(self):
        word = worker.ctypes.sizeof(worker.ctypes.c_size_t)
        names = (
            "cb",
            "PageFaultCount",
            "PeakWorkingSetSize",
            "WorkingSetSize",
            "QuotaPeakPagedPoolUsage",
            "QuotaPagedPoolUsage",
            "QuotaPeakNonPagedPoolUsage",
            "QuotaNonPagedPoolUsage",
            "PagefileUsage",
            "PeakPagefileUsage",
        )
        offsets = [0, 4] + [8 + index * word for index in range(len(names) - 2)]
        self.assertEqual(
            [(name, getattr(worker._Counters, name).offset) for name in names],
            list(zip(names, offsets, strict=False)),
        )
        self.assertEqual(worker.ctypes.sizeof(worker._Counters), 8 + 8 * word)

    def test_every_standard_sheet_size_has_its_label(self):
        label = worker._size_class
        for name, long_side, short_side in (
            ("ARCH E1 30x42", 42, 30),
            ("ARCH D 24x36", 36, 24),
            ("ARCH E 36x48", 48, 36),
            ("ANSI D 22x34", 34, 22),
            ("Tabloid 11x17", 17, 11),
            ("Letter", 11, 8.5),
        ):
            with self.subTest(name=name):
                self.assertEqual(label(long_side * 72, short_side * 72), name)
                self.assertEqual(label(short_side * 72, long_side * 72), name)

    def test_importing_the_worker_selects_the_offscreen_qt_platform_without_overriding_a_choice(
        self,
    ):
        def platform(choice):
            environment = isolated_child_environment(self, remove=("QT_QPA_PLATFORM",))
            if choice:
                environment["QT_QPA_PLATFORM"] = choice
            done = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    (
                        "import os, tools.ai_takeoff_corpus_worker; "
                        "print(os.environ['QT_QPA_PLATFORM'])"
                    ),
                ],
                cwd=REPO_ROOT,
                env=environment,
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
            self.assertEqual(done.returncode, 0, done.stderr)
            return done.stdout.strip()

        self.assertEqual(platform(None), "offscreen")
        self.assertEqual(platform("windows"), "windows")


class PrepareTests(unittest.TestCase):
    """The order and the cleanup of prepare, with a fake renderer and database."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.work = Path(directory.name)
        self.pdf = self.work / "set.pdf"
        self.out = self.work / "set.json"
        self.events = []
        self.bids = []

    def prepare(self, *, infos=None, bid=None):
        events, bids = self.events, self.bids

        class Renderer:
            def open(self, path):
                return True

            all_page_info = mock.Mock(
                side_effect=infos,
                return_value=[
                    SimpleNamespace(
                        effective_width_pts=720.0, effective_height_pts=360.0
                    )
                ],
            )

            def close(self):
                events.append("renderer closed")

        class Creator:
            def create_database(self, db, name):
                events.append(f"database created, old file present: {db.exists()}")
                return True

        class Connections:
            def close(self):
                events.append("connections closed")

        class Writer:
            def __init__(self, connections):
                pass

            def create_bid(self, db, project, data):
                events.append("bid created")
                bids.append((db, project, data))
                if isinstance(bid, Exception):
                    raise bid
                return bid

        class Reader:
            def __init__(self, connections):
                pass

            def get_bid_data(self, db, bid_uid):
                events.append("bid read")
                pages = {
                    "p2": SimpleNamespace(page_index=1),
                    "p1": SimpleNamespace(page_index=0),
                }
                return (None, None, None, pages if bid_uid else {})

        with (
            mock.patch.object(ost_pdf, "PDFRenderer", Renderer),
            mock.patch.multiple(
                access,
                DatabaseCreator=Creator,
                MdbConnectionManager=Connections,
                MdbWriter=Writer,
                MdbReader=Reader,
            ),
            mock.patch.object(worker, "DEFAULT_SCALE", (0.25, 24.0)),
        ):
            return worker.prepare(self.pdf, self.work, self.out)

    def test_the_bid_gets_every_page_at_the_default_scale_and_all_files_are_closed(
        self,
    ):
        db = self.work / "set.mdb"
        db.write_bytes(b"old scratch bid")
        self.assertEqual(self.prepare(bid="7"), 0)
        self.assertEqual(
            self.events,
            [
                "renderer closed",
                "database created, old file present: False",
                "bid created",
                "bid read",
                "connections closed",
            ],
        )
        page = {
            "name": "Page 1",
            "width": 10.0,
            "height": 5.0,
            "scale_factor1": 0.25,
            "scale_factor2": 24.0,
            "image_path": str(self.pdf),
            "index": 1,
        }
        self.assertEqual(
            self.bids,
            [(str(db), None, {"job_name": "Corpus scratch", "pages": [page]})],
        )
        self.assertEqual(
            json.loads(self.out.read_text(encoding="utf-8")),
            {
                "db": str(db),
                "bid_uid": "7",
                "pdf": str(self.pdf),
                "pages": [{"uid": "p1", "index": 0}, {"uid": "p2", "index": 1}],
            },
        )

    def test_a_pdf_whose_pages_cannot_be_read_is_closed(self):
        with self.assertRaises(ZeroDivisionError):
            self.prepare(infos=ZeroDivisionError())
        self.assertEqual(self.events, ["renderer closed"])
        self.assertFalse(self.out.exists())

    def test_a_bid_that_cannot_be_written_closes_the_connections(self):
        with self.assertRaises(ZeroDivisionError):
            self.prepare(bid=ZeroDivisionError())
        self.assertEqual(self.events[-2:], ["bid created", "connections closed"])
        self.assertFalse(self.out.exists())

    def test_a_bid_that_was_not_created_fails_instead_of_preparing_no_pages(self):
        with self.assertRaisesRegex(RuntimeError, "bid was not created"):
            self.prepare(bid=None)
        self.assertEqual(self.events[-2:], ["bid created", "connections closed"])
        self.assertFalse(self.out.exists())

    def test_main_passes_the_pdf_the_work_folder_and_the_output_to_prepare(self):
        with mock.patch.object(worker, "prepare", return_value=0) as prepare:
            self.assertEqual(
                worker.main(["prepare", str(self.pdf), str(self.work), str(self.out)]),
                0,
            )
        prepare.assert_called_once_with(self.pdf, self.work, self.out)


class SheetPagingTests(unittest.TestCase):
    def test_sheets_are_read_page_by_page_until_there_is_no_cursor(self):
        calls = []
        hints = {
            "text_extractable": True,
            "reason": None,
            "sheet_number": None,
            "sheet_number_source": None,
            "scale_candidates": [],
            "plan_scale": {"status": "none", "label": None},
            "title_block_crop_pts": None,
        }
        listings = {
            None: {
                "data": {"sheets": [{"page_uid": "b"}]},
                "meta": {"next_cursor": "c1"},
            },
            "c1": {"data": {"sheets": [{"page_uid": "a"}]}, "meta": {}},
        }

        class Read:
            def list_sheets(self, cursor=None, text_hints=False):
                calls.append((cursor, text_hints))
                if len(calls) > len(listings):
                    raise _sheets_keeps_asking_for_pages()
                return listings[cursor]

            def sheet_hint_snapshots(self, listed):
                return "snapshots"

            def sheet_text_hints(self, listed, snapshots):
                sheets = listed["data"]["sheets"]
                return {"data": {"sheets": [dict(s, text_hints=hints) for s in sheets]}}

            def page_snapshot(self, page_uid):
                return SimpleNamespace(is_pdf=False)

        prepared = {"pages": [{"uid": "a", "index": 0}, {"uid": "b", "index": 1}]}
        with (
            tempfile.TemporaryDirectory() as directory,
            mock.patch.object(
                worker, "_scratch_read_service", return_value=(Read(), [])
            ),
        ):
            out = Path(directory) / "sheets.json"
            self.assertEqual(worker.sheets(prepared, out), 0)
            rows = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(calls, [(None, True), ("c1", True)])
        self.assertEqual([(r["index"], r["kind"]) for r in rows], [(0, ""), (1, "")])


@dataclass
class _ScaledPage:
    uid: str
    scale_factor1: float = 0.125
    scale_factor2: float = 12.0


class _RecordingProposal:
    """Answers the region searches in order and records every request."""

    def __init__(self, searches, proposed):
        self.searches = list(searches)
        self.proposed = proposed
        self.calls = []
        self.elements = []

    def find_regions(self, snapshot, whole, options=None):
        self.calls.append((whole, options))
        return self.answer(self.searches.pop(0))

    def propose_element(self, kind, page_uid, options=None):
        self.elements.append((kind, page_uid, options))
        return self.answer(self.proposed)

    @staticmethod
    def answer(outcome):
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def _found_regions(*regions):
    return {
        "status": "ok",
        "data": {
            "regions": list(regions),
            "segment_count": 9,
            "filters": {"min_width": 0.5, "min_width_source": "suggested"},
            "extraction_scope": "page",
        },
    }


class PlanPageMeasurementTests(unittest.TestCase):
    """The searches and the proposal one plan page asks for, and what it records."""

    WHOLE: ClassVar[list] = [0.0, 0.0, 200.0, 100.0]
    SEEDS: ClassVar[list] = [
        {"seed_pts": [5.0, 6.0], "expected_sf": 10.0},
        {"seed_pts": [7.0, 8.0], "expected_sf": 99.0},
    ]
    REGION: ClassVar[dict] = {
        "id": "r1",
        "polygon_ost": [20, 20, 80, 20, 80, 60, 20, 60],
        "method": "vector",
        "area_sf": 10.01234,
        "leak_risk": True,
        "gaps": [1, 2],
        "unlocated_gaps_up_to_in": 7.5,
    }
    PROPOSED: ClassVar[dict] = {
        "status": "ok",
        "data": {
            "geometry": {
                "outline_vertices": [9, 4],
                "hole_vertices": [6, 3],
                "area_change_pct": 0.05,
                "holes_dropped": 2,
            },
            "assumptions": [{"subject": "zeta"}, {"subject": "alpha"}],
        },
    }

    def measure(self, searches, seeds=(), *, length=100, scale=None, proposed=None):
        proposal = _RecordingProposal(searches, proposed or self.PROPOSED)
        snapshot = SimpleNamespace(ost_per_page_point=1.0)
        self.rescaled = []

        def service(pages):
            self.rescaled.append(pages)
            return SimpleNamespace(page_snapshot=lambda page_uid: snapshot)

        deps = SimpleNamespace(
            suggested_min_width=lambda lines: 1.0,
            heavy_width_threshold=lambda lines: 1.75,
            AiTakeoffProposalService=lambda *args: proposal,
            AiChangesetProposals=lambda store: store,
            AiChangesetStore=lambda: None,
            raster_fill_region=None,
        )
        page = worker._MeasuredPage(
            read=None,
            snapshot=snapshot,
            page_list=[_ScaledPage("a"), _ScaledPage("b")],
            width=200.0,
            height=100.0,
            runs=[],
            line_items=[LineSegment(0, i, length, i, width=2.0) for i in range(5)],
            kind="plan",
            scale=scale,
            truncated=False,
        )
        row = {}
        worker._measure_plan_page(row, deps, page, "a", service, list(seeds))
        return row, proposal

    def test_a_seeded_page_is_searched_six_times_with_the_first_hand_seed(self):
        row, proposal = self.measure([_found_regions()] * 6, self.SEEDS)
        seeded = [
            RegionSearchOptions(
                seed_pts=[5.0, 6.0], min_width=min_width, max_gap_in=36.0
            )
            for min_width in (None, 0.0, 2.0, 1.75)
        ]
        self.assertEqual(
            proposal.calls,
            [
                (self.WHOLE, options)
                for options in (
                    RegionSearchOptions(limit=50),
                    RegionSearchOptions(min_width=1.75, max_gap_in=36.0, limit=50),
                    *seeded,
                )
            ],
        )
        self.assertEqual(
            (
                row["list_min_width"],
                row["list_min_width_source"],
                row["list_extraction_scope"],
            ),
            (0.5, "suggested", "page"),
        )

    def test_refused_searches_are_recorded_and_leave_the_page_unseeded(self):
        row, proposal = self.measure([RuntimeError(), RuntimeError()])
        self.assertEqual(
            (row["list_status"], row["filtered_status"], row["seed_status"]),
            ("exception:RuntimeError", "exception:RuntimeError", "skipped"),
        )
        self.assertNotIn("list_min_width", row)
        self.assertEqual(len(proposal.calls), 2)

    def test_a_page_without_long_lines_has_no_heavy_search_and_a_refused_seed_stops(
        self,
    ):
        row, proposal = self.measure(
            [_found_regions()] * 4 + [RuntimeError()], self.SEEDS, length=10
        )
        self.assertEqual(len(proposal.calls), 5)
        self.assertNotIn("heavy_status", row)
        self.assertEqual(row["seed_status"], "exception:RuntimeError")
        self.assertNotIn("seed_method", row)
        self.assertEqual(proposal.elements, [])

    def test_the_seeded_region_and_its_slab_proposal_are_recorded(self):
        row, proposal = self.measure(
            [_found_regions()] * 5 + [_found_regions(self.REGION)], self.SEEDS
        )
        expected = {
            "seed_status": "ok",
            "seed_method": "vector",
            "seed_area_sf": 10.01234,
            "seed_gaps": 2,
            "seed_leak": True,
            "seed_unlocated": 7.5,
            "hand_expected_sf": 10.0,
            "hand_error_pct": 0.123,
            "proposal_status": "ok",
            "proposal_subjects": '{"alpha": 1, "zeta": 1}',
            "proposal_assumptions": 2,
            "proposal_outline_vertices": 4,
            "proposal_hole_vertices": 3,
            "proposal_area_change_pct": 0.05,
            "proposal_holes_dropped": 2,
        }
        self.assertEqual({key: row.get(key) for key in expected}, expected)
        self.assertGreaterEqual(row["seed_seconds"], 0.0)
        self.assertEqual(
            proposal.elements,
            [
                (
                    "slab",
                    "a",
                    ElementOptions(region_id="r1", thickness_in=4.0, top_elev_in=0.0),
                )
            ],
        )

    def test_a_refused_proposal_is_recorded_without_its_geometry(self):
        row, _proposal = self.measure(
            [_found_regions()] * 5 + [_found_regions(self.REGION)],
            self.SEEDS,
            proposed=RuntimeError(),
        )
        self.assertEqual(row["proposal_status"], "exception:RuntimeError")
        self.assertNotIn("proposal_subjects", row)

    def test_the_page_scale_replaces_both_factors_of_the_measured_page_only(self):
        scale = ScaleCandidate("1\"=10'", 1.0, 120.0, (0, 0, 1, 1), "", "plan", None)
        row, _proposal = self.measure([_found_regions()] * 2, scale=scale)
        self.assertEqual(
            self.rescaled, [[_ScaledPage("a", 1.0, 120.0), _ScaledPage("b")]]
        )
        self.assertEqual(row["scale_used"], "1\"=10'")


def _synthetic_lines(count, y0=100):
    return "".join(
        f"{10 + i % 50} {y0 + i} m {40 + i % 50} {y0 + i} l S\n" for i in range(count)
    )


def _synthetic_texts(count):
    return "".join(
        f"BT /F1 9 Tf {50 + 30 * (i % 5)} {300 + 20 * (i // 5)} Td (T{i}) Tj ET\n"
        for i in range(count)
    )


@skips.requires_access
class MeasurementBoundaryTests(unittest.TestCase):
    """One prepared bid with a page per boundary; measure_page runs in process."""

    LONG_TITLE = "FOUNDATION PLAN " + "X" * 64
    PAGES: ClassVar[list] = [
        _synthetic_lines(499) + TITLE,
        _synthetic_lines(500) + TITLE,
        _synthetic_lines(500) + _synthetic_texts(9) + TITLE,
        _synthetic_lines(500) + _synthetic_texts(10) + TITLE,
        "6 w 0 100 m 300 100 l S\n0.1 w 0 120 m 20 120 l S\n" + TITLE,
        _synthetic_lines(10),
        f"BT /F1 6 Tf 40 60 Td ({LONG_TITLE}) Tj ET\n" + _synthetic_lines(3),
        fx.s101_content() + TITLE,
    ]
    (
        FEWER_SEGMENTS,
        CALLOUTS_AT_CAP,
        FEWEST_RUNS,
        ENOUGH_RUNS,
        WIDTH_ORDER,
        NO_TEXT,
        LONG_TITLE_PAGE,
        ROOM,
    ) = range(8)

    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        work = Path(directory.name)
        cls.prepared = _prepare_in_child(
            cls,
            _pages_pdf(work / "boundaries.pdf", cls.PAGES),
            work / "boundaries.json",
        )
        # The worker imports the app's modules on first use. Without this unpatched
        # measurement, a module first imported inside a test's mock.patch would keep
        # the patched function for the rest of the process.
        cls.room = worker.measure_page(
            cls.prepared, cls.prepared["pages"][cls.ROOM]["uid"], []
        )

    def measure(self, index):
        return worker.measure_page(
            self.prepared, self.prepared["pages"][index]["uid"], []
        )

    def test_callouts_need_fewer_than_ten_drawing_runs_and_at_least_500_segments(self):
        rows = [
            self.measure(index)
            for index in (
                self.FEWER_SEGMENTS,
                self.CALLOUTS_AT_CAP,
                self.FEWEST_RUNS,
                self.ENOUGH_RUNS,
            )
        ]
        self.assertEqual(
            [
                (r["segments"], r["drawing_text_runs"], r["callouts_as_lines"])
                for r in rows
            ],
            [(499, 0, False), (500, 0, True), (500, 9, True), (500, 10, False)],
        )

    def test_width_buckets_are_listed_in_sorted_order(self):
        self.assertEqual(
            self.measure(self.WIDTH_ORDER)["widths"], '{"<0.25": 1, ">=2": 1}'
        )

    def test_a_title_of_exactly_80_characters_is_kept_whole(self):
        row = self.measure(self.LONG_TITLE_PAGE)
        self.assertEqual(len(self.LONG_TITLE), 80)
        self.assertEqual(row["title"], self.LONG_TITLE)

    def test_outlined_text_needs_no_text_runs_and_at_least_30_percent_symbols(self):
        def symbols(count):
            return lambda items: ["symbol"] * count + ["wall"] * (len(items) - count)

        target = "ost_visualizer.domain.services.ai_linework.classify_linework"
        for count, expected in ((2, False), (3, True), (4, True)):
            with self.subTest(symbols=count):
                with mock.patch(target, symbols(count)):
                    row = self.measure(self.NO_TEXT)
                self.assertEqual((row["segments"], row["text_runs"]), (10, 0))
                self.assertIs(row["outlined_text"], expected)
        with mock.patch(target, symbols(3)):
            row = self.measure(self.LONG_TITLE_PAGE)
        self.assertGreater(row["text_runs"], 0)
        self.assertIs(row["outlined_text"], False)

    def test_the_visible_area_is_offset_by_more_than_a_hundredth_of_a_point(self):
        target = (
            "ost_visualizer.presentation.visualization.pdf.pdf_visible_origin."
            "read_visible_box_origin"
        )
        for origin, expected in (
            ((0.0, 0.0), "no"),
            ((0.01, 0.0), "no"),
            ((0.0, -0.01), "no"),
            ((0.011, 0.0), "yes"),
            ((0.0, -0.011), "yes"),
        ):
            with self.subTest(origin=origin):
                with mock.patch(target, lambda *args, value=origin: value):
                    row = self.measure(self.NO_TEXT)
                self.assertEqual(row["visible_offset"], expected)

    def test_a_scale_found_only_on_the_sheet_is_reported_but_not_used(self):
        candidate = ScaleCandidate(
            '1/4"=1\'-0"', 0.25, 12.0, (0, 0, 1, 1), "", "plan", None
        )
        target = "ost_visualizer.domain.services.ai_sheet_text.plan_scale"
        self.assertEqual(self.room["scale_used"], '1/8"=1\'-0"')
        with mock.patch(target, return_value=PlanScale("sheet", candidate)):
            row = self.measure(self.ROOM)
        self.assertEqual(
            (row["plan_scale_status"], row["plan_scale_label"], row["scale_used"]),
            ("sheet", "", "default 1/8"),
        )

    def test_the_heavy_threshold_is_rounded_to_three_decimals(self):
        target = "ost_visualizer.domain.services.ai_linework.heavy_width_threshold"
        with mock.patch(target, return_value=1.23456):
            row = self.measure(self.NO_TEXT)
        self.assertEqual(row["heavy_threshold"], 1.235)


class WorkerToleranceTests(unittest.TestCase):
    """Float tolerances of the wall profile and the wall-width suggestion check."""

    def walls(self):

        items = [LineSegment(0, i, 100, i, width=2.0) for i in range(4)]
        items += [LineSegment(0, 50 + i, 100, 50 + i, width=1.0) for i in range(8)]
        return items

    def dominant(self, threshold):
        target = "ost_visualizer.domain.services.ai_linework.heavy_width_threshold"
        with mock.patch(target, return_value=threshold):
            return worker.wall_profile(self.walls())["dominant_wall_width"]

    def test_a_wall_up_to_a_billionth_below_the_threshold_still_counts_as_heavy(self):
        self.assertEqual(self.dominant(2.0 + 0.75e-9), 2.0)
        self.assertIsNone(self.dominant(2.0 + 1.5e-9))
        # (2.0 + 1e-9) - 1e-9 is exactly 2.0: the boundary itself is inclusive.
        self.assertEqual((2.0 + 1e-9) - 1e-9, 2.0)
        self.assertEqual(self.dominant(2.0 + 1e-9), 2.0)

    def test_a_suggestion_must_exceed_the_dominant_wall_by_more_than_a_billionth(self):
        self.assertTrue(worker.removes_dominant(2.0 + 1.5e-9, 2.0))
        self.assertFalse(worker.removes_dominant(2.0 + 0.75e-9, 2.0))
        self.assertFalse(worker.removes_dominant(2.0 + 1e-9, 2.0))

    def test_the_histogram_keys_are_written_in_sorted_text_order(self):

        items = [LineSegment(0, i, 100, i, width=9.0) for i in range(5)]
        items += [LineSegment(0, 20 + i, 100, 20 + i, width=10.0) for i in range(5)]
        self.assertEqual(
            worker.wall_profile(items)["long_width_histogram"],
            '{"10.0": 500.0, "9.0": 500.0}',
        )

    def test_a_timed_call_reports_its_duration_to_a_thousandth_of_a_second(self):
        readings = iter([10.0, 10.12345, 20.0, 20.12345])
        clock = types.SimpleNamespace(perf_counter=lambda: next(readings))
        with mock.patch.object(worker, "time", clock):
            ok_timing, _result = worker._timed(lambda: {"status": "ok"})
            failed_timing, _none = worker._timed(lambda: 1 / 0)
        self.assertEqual(ok_timing, {"status": "ok", "seconds": 0.123})
        self.assertEqual(
            failed_timing, {"status": "exception:ZeroDivisionError", "seconds": 0.123}
        )


if __name__ == "__main__":
    unittest.main()
