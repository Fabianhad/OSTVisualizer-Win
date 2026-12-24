import math
import unittest

from ost_visualizer.domain.services.plan_tile_pyramid import (
    TILE_OVERLAP_PX,
    TILE_PX,
    TILE_TEXTURE_PX,
    PlanPlane,
    PlanTileGrid,
    PlanTileKey,
    perspective_tile_view,
    select_plan_tiles,
    texels_per_pixel,
    tile_visible,
)

SHEET_W = 3024.0
SHEET_H = 2160.0
PLANE_W = 8064.0
PLANE_H = 5760.0
VIEW_W = 1600
VIEW_H = 900
FOV = 45.0
LOW = 2.0**-0.5
HIGH = 2.0**0.5
CLOSE = 360.0
MID = 1800.0
FIRST_TILE_LEVEL = 4


def sheet_grid(*, flip_u=False, flip_v=False, max_scale=8.0):
    plane = PlanPlane(-PLANE_W / 2, -PLANE_H / 2, PLANE_W, PLANE_H, 0.0, flip_u, flip_v)
    return PlanTileGrid(SHEET_W, SHEET_H, plane, max_scale)


def view(eye, target, *, bias=0.0, max_tiles=256, height=VIEW_H):
    return perspective_tile_view(
        eye, target, FOV, VIEW_W, height, bias=bias, max_tiles=max_tiles
    )


def overhead(x, y, distance, **options):
    return view((x, y - 1e-3, distance), (x, y, 0.0), **options)


def oblique(x, y, distance, degrees, **options):
    angle = math.radians(degrees)
    eye = (x, y - distance * math.sin(angle), distance * math.cos(angle))
    return view(eye, (x, y, 0.0), **options)


def is_ancestor(parent, child):
    if child.level <= parent.level:
        return False
    shift = child.level - parent.level
    return (child.col >> shift, child.row >> shift) == (parent.col, parent.row)


class PlanTileGridTests(unittest.TestCase):
    def test_level_zero_is_one_tile_and_levels_double_the_scale(self):
        grid = sheet_grid()
        self.assertEqual(grid.columns(0), 1)
        self.assertEqual(grid.rows(0), 1)
        self.assertAlmostEqual(grid.level_scale(0), TILE_PX / SHEET_W)
        for level in range(1, grid.max_level + 1):
            self.assertEqual(grid.level_scale(level), grid.level_scale(level - 1) * 2)

    def test_finest_level_reaches_the_requested_scale(self):
        grid = sheet_grid(max_scale=8.0)
        self.assertGreaterEqual(grid.level_scale(grid.max_level), 8.0)
        self.assertLess(grid.level_scale(grid.max_level - 1), 8.0)

    def test_tiles_of_a_level_partition_the_page(self):
        grid = sheet_grid()
        for level in range(grid.max_level + 1):
            area = 0.0
            for key in grid.level_tiles(level):
                s0, t0, s1, t1 = grid.tile_page_rect(key)
                self.assertTrue(0.0 <= s0 < s1 <= 1.0 and 0.0 <= t0 < t1 <= 1.0)
                area += (s1 - s0) * (t1 - t0)
            self.assertAlmostEqual(area, 1.0, places=9)

    def test_children_cover_their_parent_exactly(self):
        grid = sheet_grid()
        for level in range(grid.max_level):
            for key in grid.level_tiles(level):
                s0, t0, s1, t1 = grid.tile_page_rect(key)
                children = grid.children(key)
                self.assertTrue(children)
                area = 0.0
                for child in children:
                    c0, d0, c1, d1 = grid.tile_page_rect(child)
                    self.assertTrue(s0 <= c0 < c1 <= s1 and t0 <= d0 < d1 <= t1)
                    area += (c1 - c0) * (d1 - d0)
                self.assertAlmostEqual(area, (s1 - s0) * (t1 - t0), places=12)

    def test_the_finest_level_is_the_first_that_reaches_the_scale(self):
        for page, scale, level in (
            (512.0, 8.0, 3),
            (512.0, 1.0, 0),
            (512.0, 0.01, 0),
            (512.0, 1.5, 1),
            (1024.0, 8.0, 4),
        ):
            with self.subTest(page=page, scale=scale):
                plane = PlanPlane(0.0, 0.0, 1.0, 1.0, 0.0)
                self.assertEqual(
                    PlanTileGrid(page, page, plane, scale).max_level, level
                )

    def test_children_past_the_page_edge_do_not_exist(self):
        plane = PlanPlane(0.0, 0.0, 1.0, 1.0, 0.0)
        wide = PlanTileGrid(1024.0, 600.0, plane, 8.0)
        self.assertEqual(
            wide.children(PlanTileKey(1, 1, 1)),
            [PlanTileKey(2, 2, 2), PlanTileKey(2, 3, 2)],
        )
        tall = PlanTileGrid(600.0, 1024.0, plane, 8.0)
        self.assertEqual(
            tall.children(PlanTileKey(1, 1, 1)),
            [PlanTileKey(2, 2, 2), PlanTileKey(2, 2, 3)],
        )
        finest = PlanTileKey(wide.max_level, 0, 0)
        self.assertEqual(wide.children(finest), [])

    def test_the_parent_is_the_tile_that_lists_the_child(self):
        grid = sheet_grid()
        self.assertIsNone(grid.parent(PlanTileKey(0, 0, 0)))
        self.assertEqual(grid.parent(PlanTileKey(1, 1, 0)), PlanTileKey(0, 0, 0))
        self.assertEqual(grid.parent(PlanTileKey(3, 5, 2)), PlanTileKey(2, 2, 1))

    def test_the_distance_runs_to_the_closest_point_of_the_tile(self):
        grid = PlanTileGrid(1000.0, 1000.0, PlanPlane(0.0, 0.0, 100.0, 100.0, 5.0), 8.0)
        for eye, distance in (
            ((50.0, 50.0, 15.0), 10.0),
            ((-30.0, 50.0, 45.0), 50.0),
            ((130.0, 50.0, 45.0), 50.0),
            ((50.0, -30.0, 45.0), 50.0),
            ((50.0, 130.0, 45.0), 50.0),
            ((-3.0, 104.0, -7.0), 13.0),
            ((50.0, 50.0, 5.0), 1e-6),
        ):
            with self.subTest(eye=eye):
                self.assertAlmostEqual(
                    grid.tile_distance(PlanTileKey(0, 0, 0), eye), distance, places=9
                )

    def test_render_frame_has_the_overlap_on_every_side(self):
        grid = sheet_grid()
        key = PlanTileKey(3, 2, 1)
        frame = grid.tile_render_frame(key)
        self.assertEqual(frame.size_px, TILE_TEXTURE_PX)
        self.assertEqual(TILE_TEXTURE_PX, TILE_PX + 2 * TILE_OVERLAP_PX)
        self.assertEqual(frame.x_px, 2 * TILE_PX - TILE_OVERLAP_PX)
        self.assertEqual(frame.y_px, 1 * TILE_PX - TILE_OVERLAP_PX)
        self.assertEqual(frame.scale, grid.level_scale(3))

    def test_texture_coordinates_skip_the_overlap(self):
        grid = sheet_grid()
        key = PlanTileKey(3, 2, 1)
        u0, v0, u1, v1 = grid.tile_texture_rect(key)
        self.assertAlmostEqual(u0, TILE_OVERLAP_PX / TILE_TEXTURE_PX)
        self.assertAlmostEqual(v0, TILE_OVERLAP_PX / TILE_TEXTURE_PX)
        self.assertAlmostEqual(u1, (TILE_OVERLAP_PX + TILE_PX) / TILE_TEXTURE_PX)
        self.assertAlmostEqual(v1, (TILE_OVERLAP_PX + TILE_PX) / TILE_TEXTURE_PX)

    def test_edge_tiles_are_clipped_to_the_page_in_both_rects(self):
        grid = sheet_grid()
        level = 2
        key = PlanTileKey(level, grid.columns(level) - 1, grid.rows(level) - 1)
        self.assertEqual(grid.tile_page_rect(key)[2:], (1.0, 1.0))
        u0, v0, u1, v1 = grid.tile_texture_rect(key)
        width_px, height_px = grid.level_size_px(level)
        self.assertAlmostEqual(
            (u1 - u0) * TILE_TEXTURE_PX, width_px - key.col * TILE_PX, places=9
        )
        self.assertAlmostEqual(
            (v1 - v0) * TILE_TEXTURE_PX, height_px - key.row * TILE_PX, places=9
        )

    def test_the_last_column_of_a_tall_page_ends_at_the_page_edge(self):
        plane = PlanPlane(0.0, 0.0, 1.0, 1.0, 0.0)
        grid = PlanTileGrid(600.0, 1024.0, plane, 8.0)
        key = PlanTileKey(2, 2, 0)
        self.assertEqual(grid.tile_page_rect(key), (1024.0 / 1200.0, 0.0, 1.0, 0.25))
        self.assertEqual(
            grid.tile_texture_rect(key),
            (2.0 / 516.0, 2.0 / 516.0, 178.0 / 516.0, 514.0 / 516.0),
        )

    def test_world_corners_follow_the_plane_flips(self):
        plain = sheet_grid()
        mirrored = sheet_grid(flip_u=True, flip_v=True)
        key = PlanTileKey(1, 0, 0)
        x0, y0, x1, _y1 = plain.tile_world_rect(key)
        mx0, _my0, mx1, my1 = mirrored.tile_world_rect(key)
        self.assertAlmostEqual(x0, -PLANE_W / 2)
        self.assertAlmostEqual(y0, -PLANE_H / 2)
        self.assertAlmostEqual(mx1, PLANE_W / 2)
        self.assertAlmostEqual(my1, PLANE_H / 2)
        self.assertAlmostEqual(x1 - x0, mx1 - mx0)
        corners = mirrored.tile_world_corners(key)
        self.assertEqual(corners[0][:2], (mx1, my1))


class PlanTileSelectionTests(unittest.TestCase):
    def test_close_mid_and_far_views_pick_about_one_texel_per_pixel(self):
        grid = sheet_grid(max_scale=64.0)
        for distance in (CLOSE, MID, 5000.0):
            tile_view = overhead(0.0, 0.0, distance)
            selected = select_plan_tiles(grid, tile_view)
            self.assertTrue(selected)
            nearest = min(
                selected, key=lambda key: grid.tile_distance(key, tile_view.eye)
            )
            ratio = texels_per_pixel(grid, nearest, tile_view)
            if nearest.level < grid.max_level:
                self.assertGreaterEqual(ratio, LOW, distance)
            self.assertLess(ratio, HIGH * 2.0, distance)

    def test_every_refinable_selected_tile_is_sharp_enough(self):
        grid = sheet_grid()
        tile_view = oblique(500.0, 300.0, 900.0, 60.0)
        for key in select_plan_tiles(grid, tile_view):
            if key.level < grid.max_level:
                self.assertGreaterEqual(texels_per_pixel(grid, key, tile_view), LOW)

    def test_a_closer_camera_never_selects_coarser_tiles(self):
        grid = sheet_grid()
        far = max(key.level for key in select_plan_tiles(grid, overhead(0, 0, 4000)))
        near = max(key.level for key in select_plan_tiles(grid, overhead(0, 0, 400)))
        self.assertGreater(near, far)

    def test_a_positive_bias_selects_one_level_finer(self):
        grid = sheet_grid(max_scale=64.0)
        plain = select_plan_tiles(grid, overhead(0.0, 0.0, MID))
        sharper = select_plan_tiles(grid, overhead(0.0, 0.0, MID, bias=1.0))
        self.assertEqual(
            max(key.level for key in sharper), max(key.level for key in plain) + 1
        )

    def test_tiles_are_refined_exactly_while_below_the_bias_target(self):
        grid = sheet_grid(max_scale=64.0)
        for bias in (0.0, 1.0):
            target = 2.0 ** (bias - 0.5)
            tile_view = oblique(0.0, 0.0, MID, 50.0, bias=bias)
            selected = select_plan_tiles(grid, tile_view)
            self.assertTrue(any(key.level > 0 for key in selected))
            for key in selected:
                with self.subTest(bias=bias, key=key):
                    parent = grid.parent(key)
                    if parent is not None:
                        ratio = texels_per_pixel(grid, parent, tile_view)
                        self.assertLess(ratio, target)
                    if key.level < grid.max_level:
                        ratio = texels_per_pixel(grid, key, tile_view)
                        self.assertGreaterEqual(ratio, target)

    def test_a_taller_window_selects_finer_tiles(self):

        grid = sheet_grid(max_scale=64.0)
        small = select_plan_tiles(grid, overhead(0.0, 0.0, MID, height=450))
        large = select_plan_tiles(grid, overhead(0.0, 0.0, MID, height=1800))
        self.assertGreater(
            max(key.level for key in large), max(key.level for key in small)
        )

    def test_mirrored_cameras_select_mirrored_tiles(self):
        grid = PlanTileGrid(
            2048.0, 2048.0, PlanPlane(-1000.0, -1000.0, 2000.0, 2000.0, 0.0), 8.0
        )
        left = select_plan_tiles(grid, oblique(-300.0, 0.0, 700.0, 50.0))
        right = select_plan_tiles(grid, oblique(300.0, 0.0, 700.0, 50.0))
        self.assertTrue(left)

        def mirror(key):
            return PlanTileKey(
                key.level, grid.columns(key.level) - 1 - key.col, key.row
            )

        self.assertEqual(sorted(mirror(key) for key in left), sorted(right))

    def test_tiles_outside_the_view_are_culled(self):
        grid = sheet_grid()
        corner = view((-3500.0, -2500.0, 300.0), (-3800.0, -2800.0, 0.0))
        selected = select_plan_tiles(grid, corner)
        self.assertTrue(selected)
        for key in selected:
            self.assertTrue(tile_visible(grid, key, corner))
        fine = [key for key in selected if key.level >= FIRST_TILE_LEVEL]

        self.assertTrue(fine)
        self.assertTrue(
            all(
                grid.tile_world_rect(key)[0] < 0 and grid.tile_world_rect(key)[1] < 0
                for key in fine
            )
        )

    def test_a_camera_looking_away_selects_nothing(self):
        grid = sheet_grid()
        for height in (500.0, 20000.0):
            with self.subTest(height=height):
                away = view((0.0, 0.0, height), (0.0, 0.0, height + 500.0))
                self.assertEqual(select_plan_tiles(grid, away), ())

    def test_a_very_distant_camera_selects_the_whole_page_tile(self):
        self.assertEqual(
            select_plan_tiles(sheet_grid(), overhead(0.0, 0.0, 60000.0)),
            (PlanTileKey(0, 0, 0),),
        )

    def test_the_tile_cap_is_respected_and_the_nearest_tiles_refine_first(self):
        grid = sheet_grid(max_scale=64.0)
        tile_view = oblique(0.0, 0.0, 600.0, 70.0, max_tiles=24)
        selected = select_plan_tiles(grid, tile_view)
        self.assertLessEqual(len(selected), 24)
        nearest = min(selected, key=lambda key: grid.tile_distance(key, tile_view.eye))
        self.assertEqual(nearest.level, max(key.level for key in selected))
        split = {grid.parent(key) for key in selected if key.level > 0}
        unsplit = [
            texels_per_pixel(grid, key, tile_view)
            for key in selected
            if key.level < grid.max_level
        ]
        self.assertLess(min(unsplit), LOW)
        self.assertLessEqual(
            max(texels_per_pixel(grid, key, tile_view) for key in split), min(unsplit)
        )

    def test_a_tile_is_split_only_when_all_visible_parts_fit_the_cap(self):
        plane = PlanPlane(-500.0, -500.0, 1000.0, 1000.0, 0.0)
        grid = PlanTileGrid(1024.0, 1024.0, plane, 8.0)
        root = PlanTileKey(0, 0, 0)
        quarters = (
            PlanTileKey(1, 0, 0),
            PlanTileKey(1, 0, 1),
            PlanTileKey(1, 1, 0),
            PlanTileKey(1, 1, 1),
        )
        for cap, selected in ((0, ()), (1, (root,)), (3, (root,)), (4, quarters)):
            with self.subTest(cap=cap):
                tile_view = overhead(0.0, 0.0, 1300.0, max_tiles=cap)
                self.assertEqual(select_plan_tiles(grid, tile_view), selected)

    def test_the_finest_tiles_stay_when_the_camera_wants_more(self):
        grid = sheet_grid(max_scale=0.01)
        self.assertEqual(
            select_plan_tiles(grid, overhead(0.0, 0.0, CLOSE)), (PlanTileKey(0, 0, 0),)
        )

    def test_a_raised_plan_with_a_raised_camera_selects_the_same_tiles(self):
        ground = sheet_grid()
        plane = PlanPlane(-PLANE_W / 2, -PLANE_H / 2, PLANE_W, PLANE_H, 700.0)
        raised = PlanTileGrid(SHEET_W, SHEET_H, plane, 8.0)
        low = select_plan_tiles(
            ground, view((500.0, -900.0, 600.0), (800.0, 300.0, 0.0))
        )
        high = select_plan_tiles(
            raised, view((500.0, -900.0, 1300.0), (800.0, 300.0, 700.0))
        )
        self.assertGreater(len(low), 10)
        self.assertEqual(high, low)

    def test_a_camera_straight_above_sees_what_an_almost_straight_one_sees(self):
        grid = sheet_grid()
        straight = select_plan_tiles(
            grid, view((200.0, 100.0, MID), (200.0, 100.0, 0.0))
        )
        self.assertGreater(len(straight), 4)
        self.assertEqual(straight, select_plan_tiles(grid, overhead(200.0, 100.0, MID)))

    def test_selected_tiles_never_overlap_and_cover_every_visible_point(self):
        grid = sheet_grid()
        tile_view = oblique(-1200.0, 800.0, 1500.0, 55.0)
        selected = select_plan_tiles(grid, tile_view)
        for first in selected:
            for second in selected:
                self.assertFalse(is_ancestor(first, second), (first, second))
        for i in range(41):
            for j in range(29):
                point = (i / 40.0, j / 28.0)
                if not grid.page_point_visible(point, tile_view):
                    continue
                owners = [
                    key for key in selected if grid.tile_contains_page_point(key, point)
                ]
                self.assertGreaterEqual(len(owners), 1, point)

    def test_selection_is_sorted_coarse_to_fine(self):
        grid = sheet_grid()
        selected = select_plan_tiles(grid, oblique(0.0, 0.0, 800.0, 65.0))
        self.assertEqual(list(selected), sorted(selected))


class PlanSharpnessMeasurementTests(unittest.TestCase):
    def _base_ratio(self, scale, tile_view):
        grid = sheet_grid()
        pts_per_unit = SHEET_W / PLANE_W
        distance = grid.tile_distance(PlanTileKey(0, 0, 0), tile_view.eye)
        return scale * pts_per_unit * distance / tile_view.focal_px

    def test_close_zoom_is_about_one_texel_per_pixel_instead_of_an_eighth(self):
        tile_view = overhead(0.0, 0.0, CLOSE)
        before = self._base_ratio(1.0, tile_view)
        self.assertAlmostEqual(before, 0.124, places=2)
        grid = sheet_grid()
        selected = select_plan_tiles(grid, tile_view)
        nearest = min(selected, key=lambda key: grid.tile_distance(key, tile_view.eye))
        after = texels_per_pixel(grid, nearest, tile_view)
        self.assertGreaterEqual(after, LOW)
        self.assertGreater(after / before, 5.0)

    def test_oblique_close_zoom_is_sharp_where_the_camera_looks(self):
        tile_view = oblique(0.0, 0.0, CLOSE, 60.0)
        grid = sheet_grid()
        selected = select_plan_tiles(grid, tile_view)
        nearest = min(selected, key=lambda key: grid.tile_distance(key, tile_view.eye))
        self.assertGreaterEqual(texels_per_pixel(grid, nearest, tile_view), LOW)


if __name__ == "__main__":
    unittest.main()
