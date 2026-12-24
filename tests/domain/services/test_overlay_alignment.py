import math
import unittest

from ost_visualizer.application.utils.non_cryptographic_random import (
    NonCryptographicRandom,
)
from ost_visualizer.domain.entities.overlay import initial_overlay_placement
from ost_visualizer.domain.entities.page import Page
from ost_visualizer.domain.services.overlay_alignment import (
    AlignmentRejection,
    OverlayAlignmentError,
    OverlayPlacement,
    alignment_error_inches,
    initial_page_overlay_placement,
    overlay_is_at_initial_placement,
    overlay_storage_for,
    page_overlay_placement,
    solve_overlay_alignment,
)

PAGE = (0.0, 0.0, 2592.0, 1728.0)
WIDE_PAGE = (-9000.0, -9000.0, 9000.0, 9000.0)
CURRENT = OverlayPlacement(100.0, 50.0, 2000.0, 1500.0, 0.0)


def _truth(dx=0.0, dy=0.0, angle_deg=0.0, sx=1.0, sy=1.0):
    return OverlayPlacement(
        CURRENT.x + dx,
        CURRENT.y + dy,
        CURRENT.width * sx,
        CURRENT.height * sy,
        math.radians(angle_deg),
    )


def _pairs(truth, overlay_points, current=CURRENT):
    pairs = []
    for point in overlay_points:
        u, v = current.to_overlay(*point)
        pairs.append((point, truth.to_page(u, v)))
    return pairs


THREE = ((300.0, 200.0), (1900.0, 260.0), (420.0, 1400.0))
TWO = THREE[:2]


class OverlayPlacementTests(unittest.TestCase):
    def test_to_page_follows_translate_rotate_scale(self):
        placement = OverlayPlacement(10.0, 20.0, 200.0, 100.0, math.radians(90.0))
        self.assertEqual(_round(placement.to_page(0.0, 0.0)), (10.0, 20.0))
        self.assertEqual(_round(placement.to_page(1.0, 0.0)), (10.0, 220.0))
        self.assertEqual(_round(placement.to_page(0.0, 1.0)), (-90.0, 20.0))

    def test_to_overlay_inverts_to_page(self):
        placement = OverlayPlacement(-35.0, 80.0, 640.0, 410.0, 0.37)
        for u, v in ((0.0, 0.0), (1.0, 1.0), (0.25, 0.8)):
            x, y = placement.to_page(u, v)
            back = placement.to_overlay(x, y)
            self.assertAlmostEqual(back[0], u, places=12)
            self.assertAlmostEqual(back[1], v, places=12)


class ExactSolutionTests(unittest.TestCase):
    def assert_placement(self, actual, expected, places=6):
        for name in ("x", "y", "width", "height", "rotation"):
            self.assertAlmostEqual(
                getattr(actual, name), getattr(expected, name), places=places, msg=name
            )

    def test_identity_keeps_the_placement(self):
        result = solve_overlay_alignment(CURRENT, _pairs(CURRENT, THREE), PAGE)
        self.assert_placement(result.placement, CURRENT)
        self.assertAlmostEqual(result.mean_error, 0.0, places=9)

    def test_one_pair_moves_only(self):
        truth = _truth(dx=37.5, dy=-12.25)
        result = solve_overlay_alignment(CURRENT, _pairs(truth, THREE[:1]), PAGE)
        self.assert_placement(result.placement, truth)

    def test_two_pairs_solve_move_rotation_and_uniform_scale(self):
        truth = _truth(dx=40.0, dy=-25.0, angle_deg=1.5, sx=1.02, sy=1.02)
        result = solve_overlay_alignment(CURRENT, _pairs(truth, TWO), PAGE)
        self.assert_placement(result.placement, truth)
        self.assertAlmostEqual(result.mean_error, 0.0, places=9)

    def test_three_pairs_solve_a_pure_translation(self):
        truth = _truth(dx=-18.0, dy=33.0)
        result = solve_overlay_alignment(CURRENT, _pairs(truth, THREE), PAGE)
        self.assert_placement(result.placement, truth)

    def test_three_pairs_solve_a_rotation(self):
        truth = _truth(angle_deg=-2.75)
        result = solve_overlay_alignment(CURRENT, _pairs(truth, THREE), PAGE)
        self.assert_placement(result.placement, truth)

    def test_three_pairs_solve_a_uniform_scale(self):
        truth = _truth(sx=0.95, sy=0.95)
        result = solve_overlay_alignment(CURRENT, _pairs(truth, THREE), PAGE)
        self.assert_placement(result.placement, truth)

    def test_three_pairs_solve_separate_width_and_height_scales_with_rotation(self):
        truth = _truth(dx=12.0, dy=-7.0, angle_deg=3.0, sx=1.04, sy=0.97)
        result = solve_overlay_alignment(CURRENT, _pairs(truth, THREE), PAGE)
        self.assert_placement(result.placement, truth)
        self.assertAlmostEqual(result.mean_error, 0.0, places=6)

    def test_three_pairs_on_a_rotated_overlay(self):
        current = OverlayPlacement(900.0, 40.0, 1200.0, 800.0, math.radians(90.0))
        truth = OverlayPlacement(905.0, 32.0, 1230.0, 790.0, math.radians(91.0))
        points = [
            current.to_page(u, v) for u, v in ((0.1, 0.1), (0.9, 0.2), (0.2, 0.9))
        ]
        result = solve_overlay_alignment(current, _pairs(truth, points, current), PAGE)
        self.assert_placement(result.placement, truth)

    def test_three_pairs_find_any_turn_whatever_points_are_picked(self):
        for picks in (
            THREE,
            ((1700.0, 1300.0), (400.0, 300.0), (1500.0, 250.0)),
            ((300.0, 1400.0), (1800.0, 1000.0), (900.0, 200.0)),
            ((300.0, 350.0), (500.0, 650.0), (1650.0, 1450.0)),
            ((800.0, 1300.0), (800.0, 350.0), (650.0, 550.0)),
            ((800.0, 350.0), (750.0, 700.0), (1100.0, 100.0)),
        ):
            for degrees in (-170.0, -105.0, -90.0, -45.0, 45.0, 75.0, 90.0, 170.0):
                truth = _truth(dx=12.0, dy=-7.0, angle_deg=degrees, sx=1.0, sy=1.25)
                with self.subTest(picks=picks, degrees=degrees):
                    result = solve_overlay_alignment(
                        CURRENT, _pairs(truth, picks), WIDE_PAGE
                    )
                    self.assert_placement(result.placement, truth, places=5)

    def test_a_skew_cannot_be_stored_and_shows_as_residual(self):
        pairs = _pairs(CURRENT, THREE)
        sheared = [(o, (t[0] + 0.02 * (t[1] - 50.0), t[1])) for o, t in pairs]
        result = solve_overlay_alignment(CURRENT, sheared, PAGE)
        self.assertGreater(result.mean_error, 1.0)
        fitted = [result.placement.to_page(*CURRENT.to_overlay(*o)) for o, _ in sheared]
        errors = [math.dist(f, t) for f, (_, t) in zip(fitted, sheared, strict=False)]
        self.assertAlmostEqual(result.mean_error, sum(errors) / 3.0, places=9)
        self.assertAlmostEqual(result.max_error, max(errors), places=9)
        self.assertEqual(len(result.errors), 3)

    def test_noisy_points_report_a_known_residual_and_stay_close(self):
        rng = NonCryptographicRandom(7)
        truth = _truth(dx=20.0, dy=10.0, angle_deg=0.8, sx=1.01, sy=0.99)
        pairs = [
            (o, (t[0] + rng.uniform(-0.5, 0.5), t[1] + rng.uniform(-0.5, 0.5)))
            for o, t in _pairs(truth, THREE)
        ]
        result = solve_overlay_alignment(CURRENT, pairs, PAGE)
        self.assertLess(result.mean_error, 0.75)
        for u, v in ((0.0, 0.0), (1.0, 1.0)):
            self.assertLess(
                math.dist(result.placement.to_page(u, v), truth.to_page(u, v)), 3.0
            )

    def test_the_three_point_fit_is_the_least_squares_optimum(self):
        pairs = _pairs(CURRENT, THREE)
        sheared = [(o, (t[0] + 0.03 * t[1], t[1] - 0.01 * t[0])) for o, t in pairs]
        result = solve_overlay_alignment(CURRENT, sheared, PAGE)
        best = _sum_squares(result.placement, sheared)
        for name, step in (
            ("x", 0.05),
            ("y", 0.05),
            ("width", 0.05),
            ("height", 0.05),
            ("rotation", 1e-5),
        ):
            for sign in (-1.0, 1.0):
                nudged = result.placement._replace(
                    **{name: getattr(result.placement, name) + sign * step}
                )
                self.assertGreaterEqual(
                    _sum_squares(nudged, sheared), best - 1e-9, name
                )

    def test_a_strong_skew_still_finds_the_best_rotation_of_all(self):
        pairs = [
            ((636.0, 543.0), (1133.0, 584.0)),
            ((682.0, 941.0), (676.0, 983.0)),
            ((1795.0, 810.0), (1976.0, 862.0)),
        ]
        result = solve_overlay_alignment(CURRENT, pairs, PAGE)
        scanned = min(
            _best_cost_at_rotation(index * math.pi / 18000.0 - math.pi, pairs)
            for index in range(36000)
        )
        self.assertLessEqual(_sum_squares(result.placement, pairs), scanned + 1e-6)

    def test_the_rotation_stays_within_half_a_turn(self):
        current = CURRENT._replace(rotation=3.0)
        truth = current._replace(rotation=3.5)
        points = [current.to_page(u, v) for u, v in ((0.8, 0.1), (0.2, 0.9))]
        bounds = (-3000.0, -2000.0, 2592.0, 1728.0)
        result = solve_overlay_alignment(
            current, _pairs(truth, points, current), bounds
        )
        self.assertAlmostEqual(result.placement.rotation, 3.5 - 2.0 * math.pi, places=9)


class RejectedInputTests(unittest.TestCase):
    def assert_rejected(self, pairs, reason, current=CURRENT, bounds=PAGE):
        with self.assertRaises(OverlayAlignmentError) as caught:
            solve_overlay_alignment(current, pairs, bounds)
        self.assertIs(caught.exception.reason, reason)

    def test_no_pairs(self):
        self.assert_rejected([], AlignmentRejection.NO_POINTS)

    def test_more_than_three_pairs(self):
        four = (*THREE, (1000.0, 1000.0))
        self.assert_rejected(_pairs(CURRENT, four), AlignmentRejection.TOO_MANY_POINTS)

    def test_non_finite_points(self):
        self.assert_rejected(
            [((math.nan, 1.0), (2.0, 3.0))], AlignmentRejection.INVALID_POINT
        )
        self.assert_rejected(
            [((1.0, 1.0), (math.inf, 3.0))], AlignmentRejection.INVALID_POINT
        )
        self.assert_rejected(
            [((1.0, math.nan), (2.0, 3.0))], AlignmentRejection.INVALID_POINT
        )

    def test_duplicate_overlay_points(self):
        pairs = _pairs(_truth(dx=5.0), ((300.0, 200.0), (300.0, 200.0)))
        self.assert_rejected(pairs, AlignmentRejection.POINTS_TOO_CLOSE)

    def test_duplicate_page_points(self):
        pairs = [((300.0, 200.0), (500.0, 500.0)), ((900.0, 200.0), (500.0, 500.0))]
        self.assert_rejected(pairs, AlignmentRejection.POINTS_TOO_CLOSE)

    def test_overlay_points_closer_than_the_minimum(self):
        pairs = [((300.0, 200.0), (300.0, 200.0)), ((308.0, 200.0), (420.0, 200.0))]
        self.assert_rejected(pairs, AlignmentRejection.POINTS_TOO_CLOSE)

    def test_points_closer_than_the_minimum(self):
        pairs = _pairs(CURRENT, ((300.0, 200.0), (300.0 + 8.0, 200.0)))
        self.assert_rejected(pairs, AlignmentRejection.POINTS_TOO_CLOSE)

    def test_points_at_the_minimum_are_accepted(self):
        pairs = _pairs(CURRENT, ((300.0, 200.0), (309.0, 200.0)))
        solve_overlay_alignment(CURRENT, pairs, PAGE)

    def test_collinear_overlay_points(self):
        points = ((300.0, 300.0), (900.0, 300.0), (1500.0, 302.0))
        self.assert_rejected(
            _pairs(CURRENT, points), AlignmentRejection.POINTS_IN_A_LINE
        )

    def test_nearly_collinear_points_are_rejected_in_every_pick_order(self):
        first, last, middle = (300.0, 300.0), (1500.0, 300.0), (900.0, 336.0)
        for order in (
            (first, last, middle),
            (middle, first, last),
            (first, middle, last),
        ):
            with self.subTest(order=order):
                self.assert_rejected(
                    _pairs(CURRENT, order), AlignmentRejection.POINTS_IN_A_LINE
                )

    def test_collinear_page_points(self):
        pairs = _pairs(CURRENT, THREE)
        pairs[2] = (pairs[2][0], (1100.0, 251.0))
        pairs[0] = (pairs[0][0], (300.0, 250.0))
        pairs[1] = (pairs[1][0], (1900.0, 252.0))
        self.assert_rejected(pairs, AlignmentRejection.POINTS_IN_A_LINE)

    def test_a_mirrored_pick_order_is_a_reflection(self):
        pairs = _pairs(CURRENT, THREE)
        mirrored = [(o, (2000.0 - t[0], t[1])) for o, t in pairs]
        self.assert_rejected(mirrored, AlignmentRejection.REFLECTION)

    def test_a_mirror_the_fit_would_absorb_with_a_big_error_is_a_reflection(self):
        overlay_points = ((530.0, 510.0), (1650.0, 980.0), (1650.0, 600.0))
        mirrored = [(point, (2200.0 - point[0], point[1])) for point in overlay_points]
        self.assert_rejected(mirrored, AlignmentRejection.REFLECTION)

    def test_a_near_zero_scale(self):
        truth = _truth(sx=0.01, sy=0.01)
        self.assert_rejected(_pairs(truth, TWO), AlignmentRejection.SCALE_OUT_OF_RANGE)

    def test_an_absurd_scale(self):
        for end, target in ((310.0, 2500.0), (400.0, 2060.0)):
            with self.subTest(end=end):
                self.assert_rejected(
                    [((300.0, 200.0), (10.0, 10.0)), ((end, 200.0), (target, 10.0))],
                    AlignmentRejection.SCALE_OUT_OF_RANGE,
                )

    def test_an_absurd_aspect_change(self):
        for sx, sy in (
            (1.0, 0.2),
            (1.0, 0.45),
            (1.6, 0.7),
            (0.45, 1.0),
            (0.04, 0.07),
            (0.07, 0.04),
        ):
            with self.subTest(sx=sx, sy=sy):
                self.assert_rejected(
                    _pairs(_truth(sx=sx, sy=sy), THREE),
                    AlignmentRejection.SCALE_OUT_OF_RANGE,
                    bounds=WIDE_PAGE,
                )

    def test_a_large_scale_change_of_both_sides_keeps_the_aspect(self):
        truth = _truth(sx=2.2, sy=2.2)
        result = solve_overlay_alignment(CURRENT, _pairs(truth, THREE), WIDE_PAGE)
        self.assertAlmostEqual(result.placement.width, 4400.0, places=5)
        self.assertAlmostEqual(result.placement.height, 3300.0, places=5)

    def test_a_page_point_outside_the_page(self):
        pairs = [((300.0, 200.0), (-40.0, 200.0))]
        self.assert_rejected(pairs, AlignmentRejection.POINT_OUTSIDE_PAGE)
        pairs = [((300.0, 200.0), (300.0, 1728.0 + 40.0))]
        self.assert_rejected(pairs, AlignmentRejection.POINT_OUTSIDE_PAGE)

    def test_an_overlay_point_outside_the_overlay(self):
        for point in ((50.0, 200.0), (2150.0, 200.0), (300.0, 20.0), (300.0, 1600.0)):
            with self.subTest(point=point):
                self.assert_rejected(
                    [(point, (300.0, 200.0))], AlignmentRejection.POINT_OUTSIDE_OVERLAY
                )

    def test_points_on_the_edges_are_accepted(self):
        pairs = [((100.0, 50.0), (0.0, 0.0))]
        solve_overlay_alignment(CURRENT, pairs, PAGE)
        pairs = [((2100.0, 1550.0), (2592.0, 1728.0))]
        solve_overlay_alignment(CURRENT, pairs, PAGE)

    def test_a_click_a_fraction_of_a_point_past_an_edge_is_accepted(self):
        solve_overlay_alignment(CURRENT, [((99.7, 49.7), (-0.3, 1728.3))], PAGE)
        self.assert_rejected(
            [((300.0, 200.0), (-0.6, 200.0))], AlignmentRejection.POINT_OUTSIDE_PAGE
        )
        self.assert_rejected(
            [((99.4, 200.0), (300.0, 200.0))], AlignmentRejection.POINT_OUTSIDE_OVERLAY
        )

    def test_an_unusable_current_placement(self):
        for width, height in ((0.0, 100.0), (100.0, 0.0)):
            with self.subTest(width=width, height=height):
                self.assert_rejected(
                    [((10.0, 10.0), (20.0, 20.0))],
                    AlignmentRejection.NO_OVERLAY,
                    OverlayPlacement(0.0, 0.0, width, height, 0.0),
                )


class LargeCoordinateTests(unittest.TestCase):
    def test_a_huge_sheet_far_from_the_origin_stays_accurate(self):
        page = (0.0, 0.0, 14400.0, 14400.0)
        current = OverlayPlacement(10000.0, 9000.0, 4000.0, 5000.0, 0.0)
        truth = OverlayPlacement(10012.0, 8991.0, 4040.0, 4960.0, math.radians(0.4))
        points = ((10500.0, 9400.0), (13600.0, 9500.0), (10700.0, 13600.0))
        result = solve_overlay_alignment(current, _pairs(truth, points, current), page)
        self.assertAlmostEqual(result.placement.x, truth.x, places=5)
        self.assertAlmostEqual(result.placement.rotation, truth.rotation, places=9)
        self.assertLess(result.mean_error, 1e-6)


def _overlay_page(**values):
    base = {
        "uid": "p1",
        "name": "A1",
        "width_pts": 2592.0,
        "height_pts": 1728.0,
        "scale_factor1": 0.125,
        "scale_factor2": 12.0,
        "overlay_image_path": "C:/plans/overlay.pdf",
        "overlay_rect": (96.0 * 10.0, 96.0 * 5.0, 96.0 * 30.0, 96.0 * 20.0),
    }
    base.update(values)
    return Page(**base)


class PageConversionTests(unittest.TestCase):
    def test_the_page_placement_is_in_page_points_with_the_total_rotation(self):
        page = _overlay_page(overlay_rotation=0.25, deskew_rotation_overlay=0.05)
        placement = page_overlay_placement(page)
        self.assertEqual(placement.x, 720.0)
        self.assertEqual(placement.y, 360.0)
        self.assertEqual(placement.width, 2160.0)
        self.assertEqual(placement.height, 1440.0)
        self.assertAlmostEqual(placement.rotation, 0.30, places=12)

    def test_a_rotated_page_uses_its_displayed_size(self):
        page = _overlay_page(
            rotation=90, overlay_rect=(0.0, 0.0, 96.0 * 24.0, 96.0 * 36.0)
        )
        placement = page_overlay_placement(page)
        self.assertEqual((placement.width, placement.height), (1728.0, 2592.0))

    def test_no_placement_without_an_overlay_or_calibration(self):
        self.assertIsNone(
            page_overlay_placement(_overlay_page(overlay_image_path=None))
        )
        self.assertIsNone(page_overlay_placement(_overlay_page(scale_factor1=0.0)))
        for values in (
            {"overlay_rect": (0.0, 0.0, 0.0, 10.0)},
            {"overlay_rect": (0.0, 0.0, 10.0, 0.0)},
            {"overlay_rotation": math.nan},
        ):
            with self.subTest(values=values):
                self.assertIsNone(page_overlay_placement(_overlay_page(**values)))

    def test_storage_round_trips_the_placement_and_keeps_deskew(self):
        page = _overlay_page(deskew_rotation_overlay=0.05)
        placement = OverlayPlacement(700.0, 300.0, 2200.0, 1400.0, 0.12)
        storage = overlay_storage_for(page, placement)
        for actual, points in zip(
            storage.rect, (700.0, 300.0, 2200.0, 1400.0), strict=False
        ):
            self.assertAlmostEqual(actual, points / 72.0 * 96.0, places=9)
        self.assertAlmostEqual(storage.rotation, 0.07, places=12)
        self.assertTrue(storage.resized)
        stored = _overlay_page(
            deskew_rotation_overlay=0.05,
            overlay_rect=storage.rect,
            overlay_rotation=storage.rotation,
        )
        back = page_overlay_placement(stored)
        for name in ("x", "y", "width", "height", "rotation"):
            self.assertAlmostEqual(
                getattr(back, name), getattr(placement, name), places=9
            )

    def test_a_change_of_one_side_alone_is_a_resize(self):
        page = _overlay_page()
        placement = page_overlay_placement(page)
        for change in ({"width": 2200.0}, {"height": 1400.0}):
            with self.subTest(change=change):
                changed = placement._replace(**change)
                self.assertTrue(overlay_storage_for(page, changed).resized)

    def test_a_move_only_placement_keeps_the_resized_flag(self):
        page = _overlay_page()
        moved = page_overlay_placement(page)._replace(x=800.0)
        self.assertFalse(overlay_storage_for(page, moved).resized)
        self.assertTrue(
            overlay_storage_for(_overlay_page(overlay_resized=True), moved).resized
        )

    def test_storage_needs_calibration(self):
        page = _overlay_page(scale_factor2=float("nan"))
        self.assertIsNone(
            overlay_storage_for(page, OverlayPlacement(0.0, 0.0, 10.0, 10.0, 0.0))
        )

    def test_the_error_is_measured_in_real_inches_on_the_page_scale(self):
        page = _overlay_page()
        self.assertAlmostEqual(alignment_error_inches(page, 72.0), 96.0)
        self.assertAlmostEqual(alignment_error_inches(page, 0.75), 1.0)
        self.assertIsNone(alignment_error_inches(_overlay_page(scale_factor1=0.0), 1.0))


class PageInitialOverlayPlacementTests(unittest.TestCase):
    def page(self, **values):
        fields = {
            "uid": "p1",
            "name": "A1",
            "image_path": "a.pdf",
            "overlay_image_path": "b.pdf",
            "width_pts": 36.0 * 72.0,
            "height_pts": 24.0 * 72.0,
            "scale_factor1": 0.125,
            "scale_factor2": 12.0,
        }
        fields.update(values)
        return Page(**fields)

    def test_the_page_uses_its_stored_sheet_size_and_calibration(self):
        self.assertEqual(
            initial_page_overlay_placement(self.page()),
            initial_overlay_placement(36.0, 24.0, 0.125, 12.0),
        )

    def test_a_turned_page_keeps_its_stored_unturned_sheet_size(self):
        self.assertEqual(
            initial_page_overlay_placement(self.page(rotation=90)).rect,
            (0.0, 0.0, 36.0 * 96.0, 24.0 * 96.0),
        )

    def test_no_placement_without_an_overlay_or_a_calibration(self):
        self.assertIsNone(
            initial_page_overlay_placement(self.page(overlay_image_path=None))
        )
        self.assertIsNone(initial_page_overlay_placement(self.page(scale_factor1=0.0)))
        self.assertIsNone(initial_page_overlay_placement(self.page(width_pts=0.0)))

    def test_the_initial_placement_is_recognized(self):
        page = self.page(overlay_rect=(0.0, 0.0, 3456.0, 2304.0))
        self.assertTrue(overlay_is_at_initial_placement(page))
        for changes in (
            {"overlay_rect": (1.0, 0.0, 3456.0, 2304.0)},
            {"overlay_rotation": 0.01},
            {"deskew_rotation_overlay": -0.002},
            {"overlay_resized": True},
        ):
            moved = self.page(**{"overlay_rect": (0.0, 0.0, 3456.0, 2304.0), **changes})
            with self.subTest(changes=changes):
                self.assertFalse(overlay_is_at_initial_placement(moved))


def _round(point):
    return tuple(round(value, 9) + 0.0 for value in point)


def _best_cost_at_rotation(angle, pairs):
    cos_a = math.cos(angle)
    sin_a = math.sin(angle)
    cost = 0.0
    for axis in (0, 1):
        inputs = [CURRENT.to_overlay(*o)[axis] for o, _ in pairs]
        outputs = [
            cos_a * t[0] + sin_a * t[1] if axis == 0 else -sin_a * t[0] + cos_a * t[1]
            for _, t in pairs
        ]
        mean_in = sum(inputs) / len(inputs)
        mean_out = sum(outputs) / len(outputs)
        slope = sum(
            (a - mean_in) * (b - mean_out)
            for a, b in zip(inputs, outputs, strict=False)
        ) / sum((a - mean_in) ** 2 for a in inputs)
        cost += sum(
            (b - mean_out - slope * (a - mean_in)) ** 2
            for a, b in zip(inputs, outputs, strict=False)
        )
    return cost


def _sum_squares(placement, pairs):
    total = 0.0
    for overlay_point, target in pairs:
        fitted = placement.to_page(*CURRENT.to_overlay(*overlay_point))
        total += (fitted[0] - target[0]) ** 2 + (fitted[1] - target[1]) ** 2
    return total


if __name__ == "__main__":
    unittest.main()
