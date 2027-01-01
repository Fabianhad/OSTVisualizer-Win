import itertools
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from ost_visualizer.application.render_quality import PLAN_TEXTURE_QUALITIES
from ost_visualizer.application.services.page_visualization_metadata_service import (
    PageVisualizationMetadataService,
)
from ost_visualizer.application.services.visualization_service import (
    VisualizationService,
)
from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.entities.config import Config
from ost_visualizer.domain.entities.page import Page
from ost_visualizer.domain.entities.takeoff import Takeoff
from ost_visualizer.infrastructure.visualization_provider import _MeshGeneratorAdapter
from ost_visualizer.presentation.utils.image_show_mode import (
    SHOW_BOTH,
    SHOW_ORIGINAL,
    SHOW_OVERLAY,
)
from ost_visualizer.presentation.visualization.factories.coordinate_transformer_factory import (
    CoordinateTransformerFactory,
)
from ost_visualizer.presentation.visualization.native_page_plane import (
    NativePageImagePlaneProvider,
)
from ost_visualizer.presentation.visualization.native_plan_tiles import (
    NativePlanTileController,
    PlanTileRasterizer,
)
from ost_visualizer.presentation.visualization.pdf import ost_pdf
from ost_visualizer.presentation.visualization.pdf.page_cache import PageCache
from tests.integration.rendering.test_overlay_alignment_agreement import (
    _write_pdf,
    _write_tiff,
)
from tests.presentation.visualization.meshing.page_flip_support import (
    _ColorService,
    _TakeoffService,
    _xy_bounds,
)
from tests.presentation.visualization.native_plane_support import FakeProjectData

_STORED_SIZE = (400.0, 300.0)
_MISSING_SIZES = ((0.0, 0.0), (0.0, 300.0), (400.0, 0.0))
_OTHER_SIZES = ((416.0, 312.0), (384.0, 288.0), (416.0, 300.0), (400.0, 330.0))
_DRAWING_MARKS = ((60.0, 60.0), (340.0, 80.0), (200.0, 250.0))
_OVERLAY_MARKS = ((60.0, 120.0), (340.0, 140.0), (100.0, 250.0))
_MARK_HALF = 4.0
_REACH = 1.0
_PAPER_MIN = 200
_ORIENTATIONS = tuple(
    itertools.product((0, 90, 180, 270), (False, True), (False, True))
)
_MARKS_BY_MODE = {
    SHOW_ORIGINAL: _DRAWING_MARKS,
    SHOW_OVERLAY: _OVERLAY_MARKS,
    SHOW_BOTH: _DRAWING_MARKS + _OVERLAY_MARKS,
}


class _ProjectData(FakeProjectData):
    def get_current_bid_ref(self):
        return None


def _is_ink(plane, x, y):
    u = (x - plane.plane_x) / plane.page_width + 0.5
    v = (y - plane.plane_y) / plane.page_height + 0.5
    u = 1.0 - u if plane.flip_u else u
    v = 1.0 - v if plane.flip_v else v
    column, row = int(u * plane.width_px), int(v * plane.height_px)
    if not (0 <= column < plane.width_px and 0 <= row < plane.height_px):
        return False
    start = (row * plane.width_px + column) * 4
    return min(plane.pixels_rgba[start : start + 3]) < _PAPER_MIN


def _tile_shows_ink(plane, grid, frame, pixels, x, y):
    level_width, level_height = grid.level_size_px(0)
    u = 0.5 - (x - plane.plane_x) / plane.page_width
    v = 0.5 + (y - plane.plane_y) / plane.page_height
    column = int(u * level_width - frame.x_px)
    row = int(v * level_height - frame.y_px)
    if not (0 <= column < frame.size_px and 0 <= row < frame.size_px):
        return False
    start = (row * frame.size_px + column) * 4
    return min(pixels[start : start + 3]) < _PAPER_MIN


class NativePlaneAlignmentTests(unittest.TestCase):
    stored_size = _STORED_SIZE

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.cache = PageCache()
        self.addCleanup(self.cache.clear)
        self.overlay = self.directory / "overlay.pdf"
        _write_pdf(self.overlay, *_STORED_SIZE, _OVERLAY_MARKS)

    def page(self, drawing, mode, rotation, flip_x, flip_y):
        return Page(
            uid="page-1",
            name="A1",
            image_path=str(drawing),
            overlay_image_path=str(self.overlay),
            width_pts=self.stored_size[0],
            height_pts=self.stored_size[1],
            scale_factor1=1.0,
            scale_factor2=144.0,
            rotation=rotation,
            flip_x=flip_x,
            flip_y=flip_y,
            image_show_mode=mode,
            overlay_rect=(0.0, 0.0, *(2.0 * side for side in _STORED_SIZE)),
        )

    def plane_and_takeoffs(self, page, marks):
        data = _ProjectData(page)
        plane = NativePageImagePlaneProvider(
            data,
            SimpleNamespace(active_page_uid=page.uid),
            self.cache,
            PageVisualizationMetadataService(data),
        ).build_for_scene([page.uid], {page.uid: 0.0})
        self.assertIsNotNone(plane)
        page_infos = VisualizationService._snapshot_page_render_info(
            SimpleNamespace(project_data=data, _page_size_provider=self.cache),
            [page.uid],
        )
        condition = Condition(
            uid="area", condition_type=Condition.TYPE_AREA, thickness=1.0
        )
        units = page.scale_factor2 / 72.0
        takeoffs = []
        for x, y in marks:
            left, right = (x - _MARK_HALF) * units, (x + _MARK_HALF) * units
            top, bottom = (y - _MARK_HALF) * units, (y + _MARK_HALF) * units
            takeoffs.append(
                Takeoff(
                    uid=f"{x}-{y}",
                    condition_uid=condition.uid,
                    page_uid=page.uid,
                    position=[left, top, right, top, right, bottom, left, bottom],
                )
            )
        meshes, _colors, _bounds = _MeshGeneratorAdapter(
            CoordinateTransformerFactory(), _ColorService(), _TakeoffService()
        ).generate_meshes(
            {condition.uid: condition},
            takeoffs,
            inactive_object_color="#000000",
            page_infos=page_infos,
        )
        return plane, [_xy_bounds(mesh) for mesh in meshes]

    def assert_marks_lie_under_their_takeoffs(self, page, marks):
        plane, boxes = self.plane_and_takeoffs(page, marks)
        for mark, (left, right, low, high) in zip(marks, boxes, strict=True):
            middle_x, middle_y = (left + right) / 2.0, (low + high) / 2.0
            reach = _REACH * (right - left) / (2.0 * _MARK_HALF)
            edges = (
                ((left, middle_y), (1, 0)),
                ((right, middle_y), (-1, 0)),
                ((middle_x, low), (0, 1)),
                ((middle_x, high), (0, -1)),
            )
            seen = [
                (
                    _is_ink(plane, x + dx * reach, y + dy * reach),
                    _is_ink(plane, x - dx * reach, y - dy * reach),
                )
                for (x, y), (dx, dy) in edges
            ]
            self.assertEqual(seen, [(True, False)] * 4, mark)

    def check_every_orientation(self, drawing, modes=tuple(_MARKS_BY_MODE)):
        for mode, orientation in itertools.product(modes, _ORIENTATIONS):
            with self.subTest(mode=mode, orientation=orientation):
                self.assert_marks_lie_under_their_takeoffs(
                    self.page(drawing, mode, *orientation), _MARKS_BY_MODE[mode]
                )

    def test_turned_and_flipped_pages_lie_under_their_takeoffs(self):
        drawing = self.directory / "drawing.pdf"
        _write_pdf(drawing, *_STORED_SIZE, _DRAWING_MARKS)
        self.check_every_orientation(drawing)

    def test_a_pdf_drawing_gives_a_page_without_a_stored_size_its_size(self):
        drawing = self.directory / "drawing.pdf"
        _write_pdf(drawing, *_STORED_SIZE, _DRAWING_MARKS)
        for stored_size in _MISSING_SIZES:
            self.stored_size = stored_size
            with self.subTest(stored_size=stored_size):
                self.check_every_orientation(drawing)

    def test_the_zoom_tiles_of_a_page_without_a_stored_size_lie_under_the_takeoffs(
        self,
    ):
        drawing = self.directory / "drawing.pdf"
        _write_pdf(drawing, *_STORED_SIZE, _DRAWING_MARKS)
        self.stored_size = (0.0, 0.0)
        self.assert_zoom_tiles_show_the_marks_under_their_takeoffs(drawing)

    def test_a_drawing_of_another_size_lies_under_its_takeoffs(self):
        for size in _OTHER_SIZES:
            drawing = self.directory / "{}x{}.pdf".format(*size)
            _write_pdf(drawing, *size, _DRAWING_MARKS)
            with self.subTest(size=size):
                self.check_every_orientation(drawing)

    def assert_zoom_tiles_show_the_marks_under_their_takeoffs(self, drawing):
        rasterizer = PlanTileRasterizer()
        self.addCleanup(rasterizer.close)
        for orientation in _ORIENTATIONS:
            with self.subTest(orientation=orientation):
                page = self.page(drawing, SHOW_ORIGINAL, *orientation)
                plane, boxes = self.plane_and_takeoffs(page, _DRAWING_MARKS)
                controller = NativePlanTileController(
                    Mock(),
                    Mock(),
                    PLAN_TEXTURE_QUALITIES[Config.DEFAULT_PLAN_TEXTURE_QUALITY],
                    worker_factory=lambda _deliver: Mock(),
                )
                controller.set_plane(plane)
                grid = controller._grid
                (key,) = grid.level_tiles(0)
                frame = grid.tile_render_frame(key)
                pixels = rasterizer.render(
                    plane.tile_source, frame, ost_pdf.RenderCancelToken()
                )
                for left, right, low, high in boxes:
                    x, y = (left + right) / 2.0, (low + high) / 2.0
                    reach = right - left
                    seen = [
                        _tile_shows_ink(
                            plane, grid, frame, pixels, x + dx * reach, y + dy * reach
                        )
                        for dx, dy in ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1))
                    ]
                    self.assertEqual(seen, [True, False, False, False, False])

    def test_the_zoom_tiles_of_a_drawing_of_another_size_lie_under_the_takeoffs(self):
        larger = self.directory / "larger.pdf"
        _write_pdf(larger, 480, 390, _DRAWING_MARKS)
        scan = self.directory / "scan.tif"
        _write_tiff(scan, 400, 390, _DRAWING_MARKS)
        for drawing in (larger, scan):
            with self.subTest(drawing=drawing.suffix):
                self.assert_zoom_tiles_show_the_marks_under_their_takeoffs(drawing)

    def test_a_scan_of_another_shape_keeps_the_page_width(self):
        drawing = self.directory / "scan.tif"
        _write_tiff(drawing, 400, 330, _DRAWING_MARKS)
        self.check_every_orientation(drawing)

    def test_a_larger_drawing_reaches_past_the_stored_page_edges(self):
        drawing = self.directory / "larger.pdf"
        _write_pdf(drawing, 416, 312, _DRAWING_MARKS)
        edges = {}
        for mode in _MARKS_BY_MODE:
            page = self.page(drawing, mode, 0, False, False)
            plane, _boxes = self.plane_and_takeoffs(page, _DRAWING_MARKS)
            edges[mode] = (
                plane.plane_x - plane.page_width / 2.0,
                plane.plane_x + plane.page_width / 2.0,
                plane.plane_y - plane.page_height / 2.0,
                plane.plane_y + plane.page_height / 2.0,
            )
        self.assertEqual(
            edges,
            {
                SHOW_ORIGINAL: (-832.0, 0.0, 0.0, 624.0),
                SHOW_OVERLAY: (-800.0, 0.0, 0.0, 600.0),
                SHOW_BOTH: (-832.0, 0.0, 0.0, 624.0),
            },
        )

    def test_turning_a_page_leaves_the_sheet_size_of_the_html_export_unturned(self):
        for rotation in (0, 90, 180, 270):
            with self.subTest(rotation=rotation):
                page = self.page("unused.pdf", SHOW_ORIGINAL, rotation, False, False)
                (entry,) = PageVisualizationMetadataService(
                    _ProjectData(page)
                ).build_pages([page.uid])
                self.assertEqual(
                    (entry["page_width"], entry["page_height"]), (800.0, 600.0)
                )
