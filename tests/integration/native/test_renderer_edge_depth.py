"""Real ost_renderer checks that hidden edges and faces stay hidden under a covering
slab at every camera distance. They need a native Windows GL window, so they skip
under the offscreen Qt platform the normal test runs use."""

import ctypes
import importlib
import math
import unittest

from PySide6 import QtCore, QtWidgets

from tests.helpers import skips

WIDTH = 640
HEIGHT = 400
SLAB = 1200.0
TOP = 300.0
COVER = 4.0
UPPER_COLOR = (1.0, 1.0, 0.0, 1.0)
LOWER_COLOR = (0.0, 0.0, 1.0, 1.0)
VIEW_DIRECTION = (0.0, 1.0, 1.5)
DISTANCES = (1500.0, 3000.0, 6000.0)
SUBPIXEL_DISTANCE = 12000.0
FAR_DISTANCES = (12000.0, 16000.0)
MASK_EROSION = 2
LOWER_KINDS = (
    "area",
    "thin_area",
    "wall",
    "beam",
    "footing",
    "column",
    "count",
    "linear",
    "mixed",
)
_BOX_FACES = (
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
)


def _box_triangles(low, high):
    (x0, y0, z0), (x1, y1, z1) = low, high
    corners = (
        (x0, y0, z0),
        (x1, y0, z0),
        (x1, y1, z0),
        (x0, y1, z0),
        (x0, y0, z1),
        (x1, y0, z1),
        (x1, y1, z1),
        (x0, y1, z1),
    )
    for face in _BOX_FACES:
        a, b, c = (corners[index] for index in face)
        u = tuple(b[k] - a[k] for k in range(3))
        v = tuple(c[k] - a[k] for k in range(3))
        normal = (
            u[1] * v[2] - u[2] * v[1],
            u[2] * v[0] - u[0] * v[2],
            u[0] * v[1] - u[1] * v[0],
        )
        length = math.sqrt(sum(n * n for n in normal)) or 1.0
        yield (a, b, c), tuple(n / length for n in normal)


def _grid(count, half_width, depth, cells=6):
    step = SLAB / cells
    return [
        (
            (i * step - half_width, j * step - half_width, TOP - depth),
            (i * step + half_width, j * step + half_width, TOP),
        )
        for i in range(1, cells)
        for j in range(1, cells)
    ][:count]


def _tiles(depth):
    step = SLAB / 6
    return [
        ((i * step, j * step, TOP - depth), ((i + 1) * step, (j + 1) * step, TOP))
        for i in range(6)
        for j in range(6)
    ]


def _walls():
    step = SLAB / 6
    boxes = []
    for k in range(1, 6):
        boxes.append(((k * step - 4, 0, TOP - 120), (k * step + 4, SLAB, TOP)))
        boxes.append(((0, k * step - 4, TOP - 120), (SLAB, k * step + 4, TOP)))
    return boxes


def _beams():
    step = SLAB / 6
    return [
        ((k * step - 6, 0, TOP - 24), (k * step + 6, SLAB, TOP)) for k in range(1, 6)
    ]


def _linears():
    return [
        ((0, k * SLAB / 12 - 1, TOP - 1), (SLAB, k * SLAB / 12 + 1, TOP))
        for k in range(1, 12)
    ]


def _lower_boxes(kind):
    builders = {
        "area": lambda: _tiles(6.0),
        "thin_area": lambda: _tiles(1.0),
        "wall": _walls,
        "beam": _beams,
        "footing": lambda: _grid(25, 30.0, 24.0),
        "column": lambda: _grid(25, 8.0, 120.0),
        "count": lambda: _grid(121, 3.0, 6.0, cells=12),
        "linear": _linears,
        "mixed": lambda: (
            _tiles(6.0)[:12] + _walls()[:4] + _grid(9, 8.0, 120.0) + _linears()[:4]
        ),
    }
    return builders[kind]()


DARK = 32
LIT = 80
OWN_EDGE_MAX = 150
NO_BLUE = 40
SOLID_BLUE = 64


def _is_lower(pixel):
    red, green, blue = pixel
    return blue > max(red, green)


def _is_solid_lower(pixel):
    red, green, blue = pixel
    return red < DARK and green < DARK and blue > SOLID_BLUE


def _is_own_edge(pixel):
    red, green, blue = pixel
    return (
        LIT <= red <= OWN_EDGE_MAX and LIT <= green <= OWN_EDGE_MAX and blue < NO_BLUE
    )


def _is_upper(pixel):
    red, green, blue = pixel
    return red > LIT and green > LIT and blue < NO_BLUE


@skips.requires_native_windows_qt
class NativeEdgeDepthTests(unittest.TestCase):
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
        self.renderer.set_background_color(1.0, 1.0, 1.0, 1.0)
        self.renderer.resume()

    def tearDown(self):
        self.renderer.shutdown()
        self.widget.close()

    def _mesh(self, boxes, color):
        r = self.ost_renderer
        flat, normals, indices = [], [], []
        for low, high in boxes:
            for triangle, normal in _box_triangles(low, high):
                for point in triangle:
                    indices.append(len(flat) // 3)
                    flat.extend(float(c) for c in point)
                    normals.extend(normal)
        mesh = r.MeshData()
        mesh.set_vertices(flat)
        mesh.set_normals(normals)
        mesh.indices = indices
        mesh.color = r.Color(*color)
        return mesh

    def _render(self, kind, distance, edges):
        r = self.ost_renderer
        scene = self.renderer.scene
        scene.clear()
        if kind is not None:
            scene.add_mesh(self._mesh(_lower_boxes(kind), LOWER_COLOR))
        upper = ((0.0, 0.0, TOP), (SLAB, SLAB, TOP + COVER))
        scene.add_mesh(self._mesh([upper], UPPER_COLOR))
        centre = SLAB / 2.0
        length = math.sqrt(sum(c * c for c in VIEW_DIRECTION))
        offset = [c / length * distance for c in VIEW_DIRECTION]
        self.renderer.camera.restore_state(
            r.Vec3(centre + offset[0], centre + offset[1], TOP + offset[2]),
            r.Vec3(centre, centre, TOP),
            45.0,
            scene.get_bounds(),
        )
        self.renderer.set_edges_visible(edges)
        self.renderer.render()
        self.app.processEvents()
        self.renderer.render()
        gl = ctypes.WinDLL("opengl32")
        data = (ctypes.c_ubyte * (WIDTH * HEIGHT * 4))()
        gl.glReadBuffer(0x0404)
        gl.glReadPixels(0, 0, WIDTH, HEIGHT, 0x1908, 0x1401, data)
        raw = bytes(data)
        return [tuple(raw[i * 4 : i * 4 + 3]) for i in range(WIDTH * HEIGHT)]

    def _upper_face_mask(self, distance, edges):
        frame = self._render(None, distance, edges)
        upper = {i for i, pixel in enumerate(frame) if _is_upper(pixel)}
        k = MASK_EROSION
        return {
            i
            for i in upper
            if all(
                (i // WIDTH + dy) * WIDTH + (i % WIDTH + dx) in upper
                for dx in range(-k, k + 1)
                for dy in range(-k, k + 1)
            )
        }

    def _lower_pixels_over_the_face(self, kind, distance, edges, shows=_is_lower):
        mask = self._upper_face_mask(distance, edges)
        self.assertGreater(len(mask), 100, (kind, distance))
        frame = self._render(kind, distance, edges)
        return sum(1 for i in mask if shows(frame[i]))

    def test_hidden_edges_stay_hidden_for_every_element_type_and_distance(self):
        leaks = {
            (kind, distance): self._lower_pixels_over_the_face(kind, distance, True)
            for kind in LOWER_KINDS
            for distance in DISTANCES
        }
        self.assertEqual({key: n for key, n in leaks.items() if n}, {})

    def test_hidden_edges_never_show_at_full_strength_below_pixel_size(self):
        leaks = {
            kind: self._lower_pixels_over_the_face(
                kind, SUBPIXEL_DISTANCE, True, _is_solid_lower
            )
            for kind in LOWER_KINDS
        }
        self.assertEqual({kind: n for kind, n in leaks.items() if n}, {})

    def test_hidden_faces_stay_hidden_far_away(self):
        for distance in FAR_DISTANCES:
            with self.subTest(distance=distance):
                self.assertEqual(
                    self._lower_pixels_over_the_face("area", distance, False), 0
                )

    def test_close_up_keeps_own_edges_and_the_face_unchanged(self):
        distance = DISTANCES[0]
        mask = self._upper_face_mask(distance, False)
        with_edges = self._render("area", distance, True)
        without_edges = self._render("area", distance, False)
        own_edges = sum(1 for pixel in with_edges if _is_own_edge(pixel))
        self.assertGreater(own_edges, 200)
        self.assertEqual(
            [i for i in mask if with_edges[i] != without_edges[i]],
            [],
        )


if __name__ == "__main__":
    unittest.main()
