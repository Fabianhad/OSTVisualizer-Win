"""Real ost_renderer checks of the plan tile pyramid: tiles cut from one generated
image line up with that image drawn as a single texture (no seams at tile edges,
close up and oblique), a missing tile shows the coarser plan under it (no holes),
finer tiles cover coarser ones, tiles do not change the plan's depth, and tile
memory is released. They need a native Windows GL window, so they skip under the
offscreen Qt platform the normal test runs use."""

import ctypes
import importlib
import math
import unittest

from PySide6 import QtCore, QtWidgets

from ost_visualizer.domain.services.plan_tile_pyramid import (
    PlanPlane,
    PlanTileGrid,
    PlanTileKey,
)
from tests.helpers import skips

WIDTH = 640
HEIGHT = 400
IMAGE_W = 2048
IMAGE_H = 1024
PLANE_W = 2048.0
PLANE_H = 1024.0
BACKGROUND = (1.0, 0.0, 0.0, 1.0)
LINE_EVERY_X = 37
LINE_EVERY_Y = 29
BASE_GREY = 90
SEAM_DIFFERENCE = 16
MAX_SEAM_PIXEL_SHARE = 1e-4
MAX_MEAN_DIFFERENCE = 2.0
MAX_MESH_EDGE_SHARE = 0.02
MESH_COLOR = (0.0, 0.0, 1.0, 1.0)
MESH_DIFFERENCE = 100
VIEWS = (
    ((1024.0, 512.0, 420.0), (1024.0, 512.4, 0.0)),
    ((1050.0, 120.0, 260.0), (1020.0, 520.0, 0.0)),
    ((300.0, 300.0, 300.0), (600.0, 520.0, 0.0)),
)


def pattern_rgba():
    rows = []
    for y in range(IMAGE_H):
        green = y * 255 // (IMAGE_H - 1)
        line_row = y % LINE_EVERY_Y == 0
        row = bytearray(IMAGE_W * 4)
        for x in range(IMAGE_W):
            blue = 255 if line_row or x % LINE_EVERY_X == 0 else 0
            row[x * 4 : x * 4 + 4] = bytes((x * 255 // (IMAGE_W - 1), green, blue, 255))
        rows.append(bytes(row))
    return rows


def grid():
    plane = PlanPlane(0.0, 0.0, PLANE_W, PLANE_H, 0.0)
    return PlanTileGrid(IMAGE_W, IMAGE_H, plane, 1.0)


def tile_pixels(rows, tile_grid, key):
    frame = tile_grid.tile_render_frame(key)
    scale = round(1.0 / tile_grid.level_scale(key.level))
    out = bytearray()
    for y in range(frame.size_px):
        source_y = min(max((frame.y_px + y) * scale, 0), IMAGE_H - 1)
        row = rows[source_y]
        for x in range(frame.size_px):
            source_x = min(max((frame.x_px + x) * scale, 0), IMAGE_W - 1)
            out += row[source_x * 4 : source_x * 4 + 4]
    return bytes(out)


def flat_corners(tile_grid, key):
    return [value for corner in tile_grid.tile_world_corners(key) for value in corner]


def flat_texcoords(tile_grid, key):
    u0, v0, u1, v1 = tile_grid.tile_texture_rect(key)
    return [u0, v0, u1, v0, u1, v1, u0, v1]


BACKGROUND_MIN_RED = 200
BACKGROUND_MAX_OTHER = 40


def is_background(pixel):
    red, green, blue = pixel
    return (
        red > BACKGROUND_MIN_RED
        and green < BACKGROUND_MAX_OTHER
        and blue < BACKGROUND_MAX_OTHER
    )


@skips.requires_native_windows_qt
class NativePlanTileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        cls.ost_renderer = importlib.import_module(
            "ost_visualizer.presentation.components.ost_renderer"
        )
        cls.rows = pattern_rgba()
        cls.full = b"".join(cls.rows)
        cls.grid = grid()

    def setUp(self):
        self.widget = QtWidgets.QWidget()
        self.widget.setAttribute(QtCore.Qt.WA_NativeWindow)
        self.widget.setAttribute(QtCore.Qt.WA_PaintOnScreen)
        self.widget.resize(WIDTH, HEIGHT)
        self.widget.show()
        self.app.processEvents()
        self.renderer = self.ost_renderer.Renderer(int(self.widget.winId()))
        self.renderer.resize(WIDTH, HEIGHT)
        self.renderer.set_background_color(*BACKGROUND)
        self.renderer.resume()

    def tearDown(self):
        self.renderer.shutdown()
        self.widget.close()

    def _set_base(self, pixels, width, height):
        self.renderer.set_plan_texture(
            pixels,
            width,
            height,
            PLANE_W,
            PLANE_H,
            PLANE_W / 2.0,
            PLANE_H / 2.0,
            0.0,
            1.0,
            True,
            False,
            False,
        )

    def _grey_base(self):
        self._set_base(bytes((BASE_GREY, BASE_GREY, BASE_GREY, 255)) * 64, 8, 8)

    def _upload(self, key, tile_id, pixels=None):
        self.renderer.upload_plan_tile(
            tile_id,
            pixels if pixels is not None else tile_pixels(self.rows, self.grid, key),
            516,
            516,
            flat_corners(self.grid, key),
            flat_texcoords(self.grid, key),
        )

    def _frame(self, eye, target):
        r = self.ost_renderer
        bounds = r.Box3()
        bounds.min = r.Vec3(0.0, 0.0, -10.0)
        bounds.max = r.Vec3(PLANE_W, PLANE_H, 10.0)
        self.renderer.camera.restore_state(r.Vec3(*eye), r.Vec3(*target), 45.0, bounds)
        self.renderer.render()
        self.app.processEvents()
        self.renderer.render()
        gl = ctypes.WinDLL("opengl32")
        data = (ctypes.c_ubyte * (WIDTH * HEIGHT * 4))()
        gl.glReadBuffer(0x0404)
        gl.glReadPixels(0, 0, WIDTH, HEIGHT, 0x1908, 0x1401, data)
        raw = bytes(data)
        return [tuple(raw[i * 4 : i * 4 + 3]) for i in range(WIDTH * HEIGHT)]

    def _finest_tiles(self):
        return self.grid.level_tiles(self.grid.max_level)

    def _show_finest_tiles(self):
        ids = []
        for index, key in enumerate(self._finest_tiles(), start=1):
            self._upload(key, index)
            ids.append(index)
        self.renderer.set_plan_tile_draw_list(ids)
        return ids

    def test_tiles_match_the_single_texture_without_seams(self):
        self.assertEqual(self.grid.max_level, 2)
        for eye, target in VIEWS:
            with self.subTest(eye=eye):
                self.renderer.clear_plan_texture()
                self._set_base(self.full, IMAGE_W, IMAGE_H)
                reference = self._frame(eye, target)
                self._grey_base()
                self._show_finest_tiles()
                tiled = self._frame(eye, target)
                plan = [
                    i for i, pixel in enumerate(reference) if not is_background(pixel)
                ]
                self.assertGreater(len(plan), WIDTH * HEIGHT // 4)
                differences = [
                    max(abs(a - b) for a, b in zip(reference[i], tiled[i], strict=True))
                    for i in plan
                ]
                seams = sum(1 for value in differences if value > SEAM_DIFFERENCE)
                self.assertLessEqual(seams, len(plan) * MAX_SEAM_PIXEL_SHARE)
                self.assertLess(
                    sum(differences) / len(differences), MAX_MEAN_DIFFERENCE
                )

    def test_missing_tiles_show_the_coarser_plan_and_never_a_hole(self):
        self._grey_base()
        reference = self._frame(*VIEWS[0])
        plan = [i for i, pixel in enumerate(reference) if not is_background(pixel)]
        tiles = self._finest_tiles()
        self._upload(tiles[0], 1)
        self.renderer.set_plan_tile_draw_list([1, 2, 99])
        frame = self._frame(*VIEWS[0])
        self.assertEqual([i for i in plan if is_background(frame[i])], [])
        self.assertTrue(any(frame[i] == (BASE_GREY,) * 3 for i in plan))

    def test_finer_tiles_are_drawn_over_their_parent(self):
        self._grey_base()
        parent = PlanTileKey(1, 0, 0)
        child = PlanTileKey(2, 1, 0)
        self._upload(parent, 1, bytes((0, 0, 255, 255)) * (516 * 516))
        self._upload(child, 2, bytes((0, 255, 0, 255)) * (516 * 516))
        self.renderer.set_plan_tile_draw_list([1, 2])
        frame = self._frame((512.0, 256.0, 700.0), (512.0, 256.4, 0.0))
        greens = sum(1 for pixel in frame if pixel == (0, 255, 0))
        blues = sum(1 for pixel in frame if pixel == (0, 0, 255))
        self.assertGreater(greens, 1000)
        self.assertGreater(blues, 1000)
        self.renderer.set_plan_tile_draw_list([2, 1])
        frame = self._frame((512.0, 256.0, 700.0), (512.0, 256.4, 0.0))
        self.assertEqual(sum(1 for pixel in frame if pixel == (0, 255, 0)), 0)

    def _box(self, z_low, z_high):
        r = self.ost_renderer
        x0, y0, x1, y1 = 900.0, 400.0, 1150.0, 620.0
        corners = [
            (x0, y0, z_low),
            (x1, y0, z_low),
            (x1, y1, z_low),
            (x0, y1, z_low),
            (x0, y0, z_high),
            (x1, y0, z_high),
            (x1, y1, z_high),
            (x0, y1, z_high),
        ]
        faces = [
            (0, 2, 1),
            (0, 3, 2),
            (4, 5, 6),
            (4, 6, 7),
            (0, 1, 5),
            (0, 5, 4),
            (1, 2, 6),
            (1, 6, 5),
            (2, 3, 7),
            (2, 7, 6),
            (3, 0, 4),
            (3, 4, 7),
        ]
        flat, normals, indices = [], [], []
        for face in faces:
            for index in face:
                indices.append(len(flat) // 3)
                flat.extend(corners[index])
                normals.extend((0.0, 0.0, 1.0))
        mesh = r.MeshData()
        mesh.set_vertices(flat)
        mesh.set_normals(normals)
        mesh.indices = indices
        mesh.color = r.Color(*MESH_COLOR)
        return mesh

    def test_tiles_keep_the_plan_depth_for_meshes_above_and_below(self):
        view = ((1024.0, -400.0, 700.0), (1024.0, 512.0, 0.0))

        def mesh_pixels(z_low, z_high):
            self.renderer.scene.clear()
            plan_only = self._frame(*view)
            self.renderer.scene.add_mesh(self._box(z_low, z_high))
            with_meshes = self._frame(*view)
            return {
                i
                for i in range(WIDTH * HEIGHT)
                if max(
                    abs(a - b)
                    for a, b in zip(plan_only[i], with_meshes[i], strict=True)
                )
                > MESH_DIFFERENCE
            }

        self._set_base(self.full, IMAGE_W, IMAGE_H)
        self.assertEqual(mesh_pixels(-30.0, -5.0), set())
        above = mesh_pixels(5.0, 30.0)
        self._show_finest_tiles()
        self.assertEqual(mesh_pixels(-30.0, -5.0), set())
        above_with_tiles = mesh_pixels(5.0, 30.0)
        self.assertGreater(len(above), 500)
        self.assertLessEqual(
            len(above ^ above_with_tiles), len(above) * MAX_MESH_EDGE_SHARE
        )

    def test_tile_memory_is_reported_and_released(self):
        self._grey_base()
        ids = self._show_finest_tiles()
        state = self.renderer.plan_texture_state()
        self.assertEqual(state["tile_count"], len(ids))
        self.assertEqual(state["drawn_tiles"], len(ids))
        level_bytes = sum((516 >> level) ** 2 * 4 for level in range(10))
        self.assertEqual(state["tile_bytes"], len(ids) * level_bytes)

        self.renderer.remove_plan_tile(ids[0])
        self.assertEqual(self.renderer.plan_texture_state()["tile_count"], len(ids) - 1)
        self.renderer.clear_plan_tiles()
        state = self.renderer.plan_texture_state()
        self.assertEqual((state["tile_count"], state["tile_bytes"]), (0, 0))
        self._show_finest_tiles()
        self.renderer.clear_plan_texture()
        self.assertEqual(self.renderer.plan_texture_state()["tile_count"], 0)

    def test_tiles_are_hidden_with_the_plan(self):
        self._grey_base()
        self._show_finest_tiles()
        self.renderer.set_plan_texture_visibility(False)
        frame = self._frame(*VIEWS[0])
        self.assertTrue(all(is_background(pixel) for pixel in frame[:: WIDTH * 7]))

    def test_view_state_projects_the_camera_target_to_the_screen_centre(self):
        self._grey_base()
        eye, target = VIEWS[1]
        self._frame(eye, target)
        state = self.renderer.plan_view_state()
        matrix = state["view_projection"]
        self.assertEqual(len(matrix), 16)
        clip = [
            matrix[row] * target[0]
            + matrix[4 + row] * target[1]
            + matrix[8 + row] * target[2]
            + matrix[12 + row]
            for row in range(4)
        ]
        self.assertAlmostEqual(clip[0] / clip[3], 0.0, places=3)
        self.assertAlmostEqual(clip[1] / clip[3], 0.0, places=3)
        self.assertEqual(state["viewport"], (WIDTH, HEIGHT))
        for actual, expected in zip(state["eye"], eye, strict=True):
            self.assertAlmostEqual(actual, expected, places=2)
        self.assertAlmostEqual(
            state["focal_px"], HEIGHT / (2.0 * math.tan(math.radians(22.5))), places=2
        )

    def test_rejects_malformed_tiles(self):

        key = PlanTileKey(2, 0, 0)
        with self.assertRaises(ValueError):
            self.renderer.upload_plan_tile(
                1,
                b"\0" * 10,
                516,
                516,
                flat_corners(self.grid, key),
                flat_texcoords(self.grid, key),
            )
        with self.assertRaises(ValueError):
            self.renderer.upload_plan_tile(
                1,
                b"\0" * (516 * 516 * 4),
                516,
                516,
                [0.0] * 3,
                flat_texcoords(self.grid, key),
            )
        self.assertTrue(math.isfinite(self.renderer.plan_texture_state()["anisotropy"]))


if __name__ == "__main__":
    unittest.main()
