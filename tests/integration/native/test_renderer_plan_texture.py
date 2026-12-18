"""Real ost_renderer checks of the flat plan texture: mipmapped, anisotropic
filtering, and a fine checker plan that stays calm (no moire, no shimmer) at
oblique angles. They need a native Windows GL window, so they skip under the
offscreen Qt platform the normal test runs use."""

import ctypes
import importlib
import math
import unittest

from PySide6 import QtCore, QtWidgets

from tests.helpers import skips

WIDTH = 640
HEIGHT = 400
PLANE = 1000.0
TEXELS = 1024
GL_LINEAR = 0x2601
GL_LINEAR_MIPMAP_LINEAR = 0x2703
BACKGROUND = (1.0, 0.0, 0.0, 1.0)
FAR_ROWS = 0.35
MAX_FAR_DEVIATION = 24.0
MAX_SHIMMER = 12.0
MIN_PLANE_PIXELS = 2000
EYE_HEIGHT = 120.0
EYE_BACK = 260.0
SHIMMER_STEP = 0.37
MAX_ANISOTROPY_USED = 16.0


def checker_rgba(texels):
    row_even = bytes((0, 0, 0, 255, 255, 255, 255, 255)) * (texels // 2)
    row_odd = bytes((255, 255, 255, 255, 0, 0, 0, 255)) * (texels // 2)
    return b"".join(row_even if y % 2 == 0 else row_odd for y in range(texels))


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
class NativePlanTextureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        cls.ost_renderer = importlib.import_module(
            "ost_visualizer.presentation.components.ost_renderer"
        )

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

    def _set_checker_plan(self):
        self.renderer.set_plan_texture(
            checker_rgba(TEXELS),
            TEXELS,
            TEXELS,
            PLANE,
            PLANE,
            PLANE / 2.0,
            PLANE / 2.0,
            0.0,
            1.0,
            True,
            False,
            False,
        )

    def _frame(self, eye_x=PLANE / 2.0):
        r = self.ost_renderer
        bounds = r.Box3()
        bounds.min = r.Vec3(0.0, 0.0, 0.0)
        bounds.max = r.Vec3(PLANE, PLANE, 1.0)
        self.renderer.camera.restore_state(
            r.Vec3(eye_x, -EYE_BACK, EYE_HEIGHT),
            r.Vec3(eye_x, PLANE * 0.6, 0.0),
            45.0,
            bounds,
        )
        self.renderer.render()
        self.app.processEvents()
        self.renderer.render()
        gl = ctypes.WinDLL("opengl32")
        data = (ctypes.c_ubyte * (WIDTH * HEIGHT * 4))()
        gl.glReadBuffer(0x0404)
        gl.glReadPixels(0, 0, WIDTH, HEIGHT, 0x1908, 0x1401, data)
        raw = bytes(data)
        return [tuple(raw[i * 4 : i * 4 + 3]) for i in range(WIDTH * HEIGHT)]

    def _far_plane_pixels(self, frame):
        rows = [
            y
            for y in range(HEIGHT)
            if any(not is_background(frame[y * WIDTH + x]) for x in range(0, WIDTH, 8))
        ]
        self.assertTrue(rows)
        top = max(rows)
        bottom = min(rows)
        first_far_row = top - int((top - bottom) * FAR_ROWS)
        return [
            y * WIDTH + x
            for y in range(first_far_row, top - 2)
            for x in range(WIDTH)
            if not is_background(frame[y * WIDTH + x])
        ]

    def test_plan_texture_is_mipmapped_with_the_largest_safe_anisotropy(self):
        self._set_checker_plan()
        state = self.renderer.plan_texture_state()
        self.assertEqual(state["min_filter"], GL_LINEAR_MIPMAP_LINEAR)
        self.assertEqual(state["mag_filter"], GL_LINEAR)
        self.assertEqual(state["mip_levels"], int(math.log2(TEXELS)) + 1)
        self.assertGreaterEqual(state["max_anisotropy"], 1.0)
        self.assertEqual(
            state["anisotropy"], min(state["max_anisotropy"], MAX_ANISOTROPY_USED)
        )
        self.assertGreaterEqual(state["max_texture_size"], TEXELS)
        self.assertEqual(self.renderer.max_texture_size(), state["max_texture_size"])

    def test_fine_checker_far_away_averages_to_grey_without_moire(self):
        self._set_checker_plan()
        frame = self._frame()
        far = self._far_plane_pixels(frame)
        self.assertGreater(len(far), MIN_PLANE_PIXELS)
        deviation = sum(abs(sum(frame[i]) / 3.0 - 127.5) for i in far) / len(far)
        self.assertLess(deviation, MAX_FAR_DEVIATION)

    def test_fine_checker_far_away_does_not_shimmer_when_the_camera_moves(self):
        self._set_checker_plan()
        first = self._frame()
        second = self._frame(PLANE / 2.0 + SHIMMER_STEP)
        far = self._far_plane_pixels(first)
        self.assertGreater(len(far), MIN_PLANE_PIXELS)
        change = sum(abs(sum(first[i]) - sum(second[i])) / 3.0 for i in far) / len(far)
        self.assertLess(change, MAX_SHIMMER)

    def test_a_cleared_plan_reports_no_texture(self):
        self._set_checker_plan()
        self.renderer.clear_plan_texture()
        state = self.renderer.plan_texture_state()
        self.assertFalse(state["ready"])
        self.assertEqual(state["mip_levels"], 0)


if __name__ == "__main__":
    unittest.main()
