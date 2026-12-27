import itertools
import math
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QImage, QPainter

from ost_visualizer.application.dtos.annotation_caption_dto import (
    AnnotationCaptionSettingsDto,
)
from ost_visualizer.application.dtos.page_export_data_dto import PageExportData
from ost_visualizer.application.interfaces.i_pdf_exporter import PdfElevationCallouts
from ost_visualizer.domain.entities.config import Config
from ost_visualizer.domain.entities.page import Page
from ost_visualizer.domain.services.coordinate_transformation_service import (
    OSTCoordinateSystem,
)
from ost_visualizer.domain.services.overlay_alignment import (
    OverlayPlacement,
    overlay_storage_for,
    page_overlay_placement,
    solve_overlay_alignment,
)
from ost_visualizer.presentation.utils.image_show_mode import SHOW_BOTH, SHOW_OVERLAY
from ost_visualizer.presentation.visualization.exporters.pdf_exporter import PDFExporter
from ost_visualizer.presentation.visualization.pdf import ost_pdf
from ost_visualizer.presentation.visualization.pdf.page_cache import PageCache
from ost_visualizer.presentation.visualization.pdf.services.composite_renderer import (
    CompositeRenderer,
)
from tests.integration.rendering.pdf_geometry_support import (
    _ColorService,
    _TakeoffService,
    _UomService,
)

_INK_THRESHOLD = 128
_BASE_RED_MIN = 200
_BASE_BLUE_MAX = 150
_MISALIGNED_DISTANCE = 2.0


_WIDTH = 400.0
_HEIGHT = 300.0
_SCALE = 2.0
_TOLERANCE_PTS = 0.5
_MARK = 8.0
_MARKS = ((60.0, 60.0), (340.0, 80.0), (200.0, 250.0))
_TRUE_PLACEMENT = OverlayPlacement(14.0, -9.0, 384.0, 291.0, math.radians(2.0))


def _pdfium_could_not_open(path) -> AssertionError:
    return AssertionError(f"PDFium could not open {path}")


def _picture_not_written(path) -> AssertionError:
    return AssertionError(f"Qt could not write {path}")


def _write_pdf(path, width, height, centers):
    content = b"".join(
        b"0 g %.4f %.4f %.4f %.4f re f\n"
        % (x - _MARK / 2.0, height - y - _MARK / 2.0, _MARK, _MARK)
        for x, y in centers
    )
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %d %d] "
        b"/Resources << >> /Contents 4 0 R >>" % (int(width), int(height)),
        4: b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream",
    }
    data = b"%PDF-1.7\n"
    offsets = {}
    for number in sorted(objects):
        offsets[number] = len(data)
        data += b"%d 0 obj\n" % number + objects[number] + b"\nendobj\n"
    xref = len(data)
    data += b"xref\n0 5\n0000000000 65535 f \n"
    data += b"".join(b"%010d 00000 n \n" % offsets[n] for n in range(1, 5))
    data += b"trailer\n<< /Size 5 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % xref
    Path(path).write_bytes(data)


def _write_tiff(path, width, height, centers):
    image = QImage(
        round(width * _SCALE), round(height * _SCALE), QImage.Format.Format_RGB32
    )
    image.fill(QColor(255, 255, 255))
    painter = QPainter(image)
    size = _MARK * _SCALE
    for x, y in centers:
        painter.fillRect(
            QRectF(x * _SCALE - size / 2.0, y * _SCALE - size / 2.0, size, size),
            QColor(0, 0, 0),
        )
    painter.end()
    if not image.save(str(path)):
        raise _picture_not_written(path)


def _overlay_marks():
    return [
        (u * _WIDTH, v * _HEIGHT)
        for u, v in (_TRUE_PLACEMENT.to_overlay(x, y) for x, y in _MARKS)
    ]


def _shown_with_the_page(point, rotation, flip_x, flip_y, size=(_WIDTH, _HEIGHT)):
    width, height = size
    x, y = point
    x = width - x if flip_x else x
    y = height - y if flip_y else y
    return {
        0: (x, y),
        90: (y, width - x),
        180: (width - x, height - y),
        270: (height - y, x),
    }[rotation]


class _Pixels:
    def __init__(self, width, height, pixel):
        self.width = width
        self.height = height
        self._pixel = pixel

    def ink_centroid(self, center, channel):
        cx, cy = center
        total_x = total_y = count = 0
        radius = int(16 * _SCALE)
        for py in range(int(cy * _SCALE) - radius, int(cy * _SCALE) + radius):
            for px in range(int(cx * _SCALE) - radius, int(cx * _SCALE) + radius):
                if (
                    0 <= px < self.width
                    and 0 <= py < self.height
                    and self._pixel(px, py)[channel] < _INK_THRESHOLD
                ):
                    total_x += px + 0.5
                    total_y += py + 0.5
                    count += 1
        if not count:
            return None
        return (total_x / count / _SCALE, total_y / count / _SCALE)


def _image_pixels(image: QImage):
    image = image.convertToFormat(QImage.Format.Format_RGB32)

    def pixel(x, y):
        color = image.pixelColor(x, y)
        return (color.red(), color.green(), color.blue())

    return _Pixels(image.width(), image.height(), pixel)


def _pdf_pixels(path):
    renderer = ost_pdf.PDFRenderer()
    if not renderer.open(str(path)):
        raise _pdfium_could_not_open(path)
    try:
        page = renderer.render_page(0, _SCALE, 0)
        stride = page.stride
        data = bytes(page.to_bytes())
        width, height = page.width, page.height
    finally:
        renderer.close()

    def pixel(x, y):
        offset = y * stride + x * 4
        blue, green, red = data[offset : offset + 3]
        return (red, green, blue)

    return _Pixels(width, height, pixel)


class _OverlayExportHarness(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="ostv_overlay_align_")
        self.addCleanup(temp.cleanup)
        folder = Path(temp.name)
        self.base = folder / "base.pdf"
        self.overlay = folder / "overlay.pdf"
        self.output = folder / "export.pdf"
        _write_pdf(self.base, _WIDTH, _HEIGHT, _MARKS)
        _write_pdf(self.overlay, _WIDTH, _HEIGHT, _overlay_marks())
        self.page = Page(
            uid="page-1",
            name="Sheet A1",
            image_path=str(self.base),
            overlay_image_path=str(self.overlay),
            width_pts=_WIDTH,
            height_pts=_HEIGHT,
            scale_factor1=1.0,
            scale_factor2=72.0,
            page_index=0,
            image_show_mode=SHOW_BOTH,
            overlay_rect=(0.0, 0.0, _WIDTH, _HEIGHT),
        )

    def _composite(self, page):
        cache = PageCache()
        self.addCleanup(cache.clear)
        image = CompositeRenderer(cache).render_composite(page, None, _SCALE, 0)
        self.assertIsNotNone(image)
        return _image_pixels(image)

    def _export(self, page):
        exporter = PDFExporter(
            OSTCoordinateSystem(),
            _ColorService(),
            _TakeoffService(),
            _UomService(),
            object(),
        )
        result = exporter.export(
            [PageExportData(page)],
            str(self.output),
            "condition",
            False,
            AnnotationCaptionSettingsDto(False, ()),
            PdfElevationCallouts(enabled=False),
            inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
        )
        self.assertTrue(result.success, result.error_message)
        return _pdf_pixels(self.output)


class OverlayAlignmentAgreementTests(_OverlayExportHarness):
    """After a three-point alignment the on-screen composite and the exported
    PDF draw each overlay mark on its drawing mark, within half a point."""

    def _aligned_page(self):
        start = page_overlay_placement(self.page)
        result = solve_overlay_alignment(
            start,
            list(zip(_overlay_marks(), _MARKS, strict=False)),
            (0.0, 0.0, _WIDTH, _HEIGHT),
        )
        self.assertLess(result.max_error, 1e-6)
        storage = overlay_storage_for(self.page, result.placement)
        return replace(
            self.page,
            overlay_rect=storage.rect,
            overlay_rotation=storage.rotation,
            overlay_resized=storage.resized,
        )

    def _visible_base_ink(self, pixels, mark):
        cx, cy = mark
        radius = int(_MARK * _SCALE)
        count = 0
        for py in range(int(cy * _SCALE) - radius, int(cy * _SCALE) + radius):
            for px in range(int(cx * _SCALE) - radius, int(cx * _SCALE) + radius):
                red, _green, blue = pixels._pixel(px, py)
                if red > _BASE_RED_MIN and blue < _BASE_BLUE_MAX:
                    count += 1
        return count

    def test_the_unaligned_overlay_is_visibly_off(self):
        pixels = self._composite(self.page)
        for mark in _MARKS:
            with self.subTest(mark=mark):
                shown = pixels.ink_centroid(mark, channel=0)
                self.assertTrue(
                    shown is None or math.dist(shown, mark) > _MISALIGNED_DISTANCE
                )
                self.assertGreater(self._visible_base_ink(pixels, mark), 40)

    def test_composite_and_export_put_each_aligned_overlay_mark_on_its_drawing_mark(
        self,
    ):
        page = self._aligned_page()
        composite = self._composite(page)
        exported = self._export(page)
        for mark in _MARKS:
            with self.subTest(mark=mark):
                shown = composite.ink_centroid(mark, channel=0)
                printed = exported.ink_centroid(mark, channel=0)
                printed_base = exported.ink_centroid(mark, channel=2)
                self.assertLess(math.dist(shown, mark), _TOLERANCE_PTS)
                self.assertLess(self._visible_base_ink(composite, mark), 10)
                self.assertLess(math.dist(printed, mark), _TOLERANCE_PTS)
                self.assertLess(math.dist(printed_base, mark), _TOLERANCE_PTS)
                self.assertLess(math.dist(shown, printed), _TOLERANCE_PTS)

    def test_an_overlay_alone_fills_the_page_whatever_its_own_proportions(self):
        for width, height in ((_WIDTH, _HEIGHT), (200.0, 300.0), (400.0, 200.0)):
            _write_pdf(
                self.overlay,
                width,
                height,
                [(x / _WIDTH * width, y / _HEIGHT * height) for x, y in _MARKS],
            )
            for rotation, flip_x, flip_y in itertools.product(
                (0, 90, 180, 270), (False, True), (False, True)
            ):
                exported = self._export(
                    replace(
                        self.page,
                        image_show_mode=SHOW_OVERLAY,
                        rotation=rotation,
                        flip_x=flip_x,
                        flip_y=flip_y,
                    )
                )
                for mark in _MARKS:
                    with self.subTest(
                        overlay=(width, height),
                        rotation=rotation,
                        flip_x=flip_x,
                        flip_y=flip_y,
                        mark=mark,
                    ):
                        point = _shown_with_the_page(mark, rotation, flip_x, flip_y)
                        printed = exported.ink_centroid(point, channel=0)
                        self.assertIsNotNone(printed)
                        self.assertLess(math.dist(printed, point), _TOLERANCE_PTS)

    def test_the_rotation_and_size_are_stored_in_the_existing_columns(self):
        page = self._aligned_page()
        self.assertTrue(page.overlay_resized)
        self.assertAlmostEqual(page.overlay_rotation, math.radians(2.0), places=9)
        expected = (14.0, -9.0, 384.0, 291.0)
        for actual, value in zip(page.overlay_rect, expected, strict=False):
            self.assertAlmostEqual(actual, value, places=6)


class OverlayOnADrawingOfAnotherSizeTests(_OverlayExportHarness):
    """The overlay keeps its stored place and size in the exported PDF when the
    drawing file is not as large as the stored page."""

    def setUp(self):
        super().setUp()
        self.scan = self.base.with_suffix(".tif")
        self.overlay_scan = self.overlay.with_suffix(".tif")
        _write_pdf(self.overlay, _WIDTH, _HEIGHT, _MARKS)
        _write_tiff(self.overlay_scan, _WIDTH, _HEIGHT, _MARKS)

    def _assert_overlay_marks_in_place(self, page, size, marks=_MARKS):
        exported = self._export(page)
        turned = page.rotation in (90, 270)
        self.assertEqual(
            (exported.width / _SCALE, exported.height / _SCALE),
            size[::-1] if turned else size,
        )
        for mark in marks:
            point = _shown_with_the_page(
                mark, page.rotation, page.flip_x, page.flip_y, size
            )
            printed = exported.ink_centroid(point, channel=0)
            self.assertIsNotNone(printed, mark)
            self.assertLess(math.dist(printed, point), _TOLERANCE_PTS, mark)

    def _assert_in_place_in_every_turn(self, page, size, *, size_alone=None):
        for overlay, show_mode, rotation, flip_x, flip_y in itertools.product(
            (self.overlay, self.overlay_scan),
            (SHOW_OVERLAY, SHOW_BOTH),
            (0, 90, 180, 270),
            (False, True),
            (False, True),
        ):
            with self.subTest(
                size=size,
                overlay=overlay.suffix,
                show_mode=show_mode,
                rotation=rotation,
                flip_x=flip_x,
                flip_y=flip_y,
            ):
                self._assert_overlay_marks_in_place(
                    replace(
                        page,
                        overlay_image_path=str(overlay),
                        image_show_mode=show_mode,
                        rotation=rotation,
                        flip_x=flip_x,
                        flip_y=flip_y,
                    ),
                    size_alone if size_alone and show_mode == SHOW_OVERLAY else size,
                )

    def test_a_full_page_overlay_keeps_its_stored_size_on_a_larger_drawing(self):
        size = (416.0, 312.0)
        _write_pdf(self.base, *size, _MARKS)
        self._assert_in_place_in_every_turn(self.page, size)

    def test_a_full_page_overlay_keeps_its_stored_size_on_a_smaller_drawing(self):
        size = (384.0, 288.0)
        _write_pdf(self.base, *size, _MARKS)
        self._assert_in_place_in_every_turn(self.page, size)

    def test_a_full_page_overlay_keeps_its_stored_size_on_a_drawing_of_another_shape(
        self,
    ):
        for size in ((416.0, 300.0), (400.0, 330.0)):
            _write_pdf(self.base, *size, _MARKS)
            self._assert_in_place_in_every_turn(self.page, size)

    def test_a_full_page_overlay_keeps_its_stored_size_over_a_scan_of_another_shape(
        self,
    ):
        _write_tiff(self.scan, 400.0, 330.0, ())
        self._assert_in_place_in_every_turn(
            replace(self.page, image_path=str(self.scan)),
            (400.0, 330.0),
            size_alone=(_WIDTH, _HEIGHT),
        )

    def test_an_overlay_as_large_as_the_drawing_keeps_its_place(self):
        size = (416.0, 312.0)
        _write_pdf(self.base, *size, _MARKS)
        _write_pdf(self.overlay, *size, _MARKS)
        _write_tiff(self.overlay_scan, *size, _MARKS)
        self._assert_in_place_in_every_turn(
            replace(self.page, overlay_rect=(0.0, 0.0, *size)), size
        )

    def test_a_moved_overlay_keeps_its_place_on_a_drawing_of_another_size(self):
        size = (416.0, 312.0)
        _write_pdf(self.base, *size, _MARKS)
        page = replace(self.page, overlay_rect=(10.0, 6.0, _WIDTH, _HEIGHT))
        for overlay, show_mode in itertools.product(
            (self.overlay, self.overlay_scan), (SHOW_OVERLAY, SHOW_BOTH)
        ):
            with self.subTest(overlay=overlay.suffix, show_mode=show_mode):
                self._assert_overlay_marks_in_place(
                    replace(
                        page,
                        overlay_image_path=str(overlay),
                        image_show_mode=show_mode,
                    ),
                    size,
                    [(x + 10.0, y + 6.0) for x, y in _MARKS],
                )

    def test_an_overlay_beside_a_larger_drawing_gives_a_blank_page(self):
        size = (416.0, 312.0)
        _write_pdf(self.base, *size, _MARKS)
        exported = self._export(
            replace(
                self.page,
                image_show_mode=SHOW_OVERLAY,
                overlay_rect=(900.0, 0.0, _WIDTH, _HEIGHT),
            )
        )
        self.assertEqual(
            (exported.width / _SCALE, exported.height / _SCALE),
            size,
        )
        self.assertEqual(
            {
                exported._pixel(x, y)
                for x in range(exported.width)
                for y in range(exported.height)
            },
            {(255, 255, 255)},
        )


if __name__ == "__main__":
    unittest.main()
