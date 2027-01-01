import logging
import math
import os
import re
import tempfile
import unittest
import zlib
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import contextlib

from PySide6.QtGui import QColor, QImage, QPainter, QTransform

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
from ost_visualizer.presentation import texts
from ost_visualizer.presentation.utils.image_show_mode import (
    SHOW_BOTH,
    SHOW_ORIGINAL,
    SHOW_OVERLAY,
)
from ost_visualizer.presentation.visualization.exporters import ost_pdf_writer
from ost_visualizer.presentation.visualization.exporters.pdf_exporter import PDFExporter
from ost_visualizer.presentation.visualization.pdf import ost_pdf
from tests.integration.rendering.pdf_geometry_support import (
    _ColorService,
    _TakeoffService,
    _UomService,
)

_RED_INK_MIN = 200
_RED_INK_OTHER_MAX = 120


_LOGGER_NAME = "ost_visualizer.presentation.visualization.exporters.pdf_exporter"
_RED = (255, 0, 0)
_BLUE = (0, 0, 255)
_BLACK = (0, 0, 0)
_WHITE = (255, 255, 255)

_BASE_CONTENT = (
    b"0 G 8 w 20 250 m 380 250 l S\n"
    b"0 G 8 w 200 20 m 200 280 l S\n"
    b"BT /F1 20 Tf 0 g 30 150 Td (BASEMARK) Tj ET\n"
)
_OVERLAY_CONTENT = (
    b"0 G 8 w 20 50 m 380 50 l S\n"
    b"0 G 8 w 200 20 m 200 280 l S\n"
    b"BT /F1 20 Tf 0 g 220 100 Td (OVERLAYMARK) Tj ET\n"
)


def _pdfium_could_not_open(path) -> AssertionError:
    return AssertionError(f"PDFium could not open {path}")


def _gray_image(width, height, value=0):
    return bytes([value]) * (width * height)


def _write_pdf(
    path,
    width,
    height,
    content=b"",
    *,
    rotation=0,
    crop_box=None,
    user_unit=1.0,
    image=None,
    line_annotation=False,
):
    objects = {}
    objects[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objects[2] = b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>"
    objects[5] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    xobjects = b""
    if image is not None:
        image_width, image_height, pixels = image
        objects[6] = (
            b"<< /Type /XObject /Subtype /Image /Width %d /Height %d "
            b"/ColorSpace /DeviceGray /BitsPerComponent 8 /Length %d >>\nstream\n"
            % (image_width, image_height, len(pixels))
            + pixels
            + b"\nendstream"
        )
        xobjects = b"/XObject << /Im1 6 0 R >> "
    annots = b""
    if line_annotation:
        appearance = b"q 1 0 1 RG 10 w 40 100 m 360 100 l S Q"
        objects[7] = (
            b"<< /Type /Annot /Subtype /Line /P 3 0 R /Rect [30 90 370 110] "
            b"/L [40 100 360 100] /C [1 0 1] /Border [0 0 10] /AP << /N 8 0 R >> >>"
        )
        objects[8] = (
            b"<< /Type /XObject /Subtype /Form /BBox [30 90 370 110] "
            b"/Resources << >> /Length %d >>\nstream\n"
            % len(appearance)
            + appearance
            + b"\nendstream"
        )
        annots = b"/Annots [7 0 R] "
    page = b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %s %s] " % (
        str(width).encode(),
        str(height).encode(),
    )
    if crop_box is not None:
        page += b"/CropBox [" + " ".join(str(v) for v in crop_box).encode() + b"] "
    if rotation:
        page += b"/Rotate %d " % rotation
    if user_unit != 1.0:
        page += b"/UserUnit " + str(user_unit).encode() + b" "
    page += (
        annots
        + b"/Resources << /Font << /F1 5 0 R >> "
        + xobjects
        + b">> /Contents 4 0 R >>"
    )
    objects[3] = page
    objects[4] = b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream"
    data = b"%PDF-1.7\n"
    offsets = {}
    for number in sorted(objects):
        offsets[number] = len(data)
        data += b"%d 0 obj\n" % number + objects[number] + b"\nendobj\n"
    size = max(objects) + 1
    xref = len(data)
    data += b"xref\n0 %d\n0000000000 65535 f \n" % size
    for number in range(1, size):
        if number in offsets:
            data += b"%010d 00000 n \n" % offsets[number]
        else:
            data += b"0000000000 65535 f \n"
    data += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        size,
        xref,
    )
    Path(path).write_bytes(data)


class _Rendered:
    def __init__(self, page):
        self.width = page.width
        self.height = page.height
        self._stride = page.stride
        self._data = bytes(page.to_bytes())

    def rgb(self, x, y):
        offset = int(y) * self._stride + int(x) * 4
        blue, green, red = self._data[offset : offset + 3]
        return red, green, blue

    def dark_pixels(self, threshold=96):
        found = set()
        for y in range(self.height):
            for x in range(self.width):
                if sum(self.rgb(x, y)) / 3 < threshold:
                    found.add((x, y))
        return found


def _render(path, scale=1.0):
    renderer = ost_pdf.PDFRenderer()
    if not renderer.open(str(path)):
        raise _pdfium_could_not_open(path)
    try:
        return _Rendered(renderer.render_page(0, scale, 0))
    finally:
        renderer.close()


def _render_page(path, page_index, scale=1.0):
    renderer = ost_pdf.PDFRenderer()
    if not renderer.open(str(path)):
        raise _pdfium_could_not_open(path)
    try:
        return _Rendered(renderer.render_page(page_index, scale, 0))
    finally:
        renderer.close()


def _text(path, page_index=0):
    renderer = ost_pdf.PDFRenderer()
    if not renderer.open(str(path)):
        raise _pdfium_could_not_open(path)
    try:
        return "".join(run.text for run in renderer.extract_text_runs(page_index))
    finally:
        renderer.close()


def _page_count(path):
    renderer = ost_pdf.PDFRenderer()
    if not renderer.open(str(path)):
        raise _pdfium_could_not_open(path)
    try:
        return renderer.page_count()
    finally:
        renderer.close()


def _pdf_text(path):
    data = Path(path).read_bytes()
    parts = [data.decode("latin-1", errors="ignore")]
    for match in re.finditer(rb"stream\r?\n(.*?)endstream", data, re.DOTALL):
        with contextlib.suppress(zlib.error):
            parts.append(zlib.decompress(match.group(1)).decode("latin-1", "ignore"))
    return "\n".join(parts)


def _image_count(path):
    return len(re.findall(r"/Subtype\s*/Image\b", _pdf_text(path)))


def _near(rgb, expected, tolerance=10):
    return all(abs(a - b) <= tolerance for a, b in zip(rgb, expected, strict=False))


def _media_box_size(path):
    match = re.search(
        r"/MediaBox\s*\[\s*([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)",
        _pdf_text(path),
    )
    x0, y0, x1, y1 = (float(value) for value in match.groups())
    return x1 - x0, y1 - y0


def _encrypt_with_unknown_password(path):
    data = Path(path).read_bytes()
    encrypt = (
        b"/Encrypt << /Filter /Standard /V 1 /R 2 /O <"
        + b"11" * 32
        + b"> /U <"
        + b"22" * 32
        + b"> /P -4 >> /ID [<"
        + b"33" * 16
        + b"> <"
        + b"33" * 16
        + b">] "
    )
    Path(path).write_bytes(data.replace(b"trailer\n<< ", b"trailer\n<< " + encrypt))


def _page(base, overlay, *, show=SHOW_BOTH, rect=(0.0, 0.0, 400.0, 300.0), **extra):
    data = {
        "uid": "page-1",
        "name": "Sheet A1",
        "image_path": str(base),
        "overlay_image_path": str(overlay),
        "width_pts": 400.0,
        "height_pts": 300.0,
        "scale_factor1": 1.0,
        "scale_factor2": 72.0,
        "page_index": 0,
        "image_show_mode": show,
        "overlay_rect": rect,
    }
    data.update(extra)
    return Page(**data)


def _exporter():
    return PDFExporter(
        OSTCoordinateSystem(),
        _ColorService(),
        _TakeoffService(),
        _UomService(),
        object(),
    )


def _export(exporter, pages, output):
    return exporter.export(
        [PageExportData(page) for page in pages],
        str(output),
        "condition",
        False,
        AnnotationCaptionSettingsDto(False, ()),
        PdfElevationCallouts(enabled=False),
        inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
    )


class _FailLayeredMerge:
    def __init__(self, writer):
        self._writer = writer
        self._error = ""

    def get_page_geometries(self, path):
        return self._writer.get_page_geometries(path)

    def merge_pages_with_annotations(self, pages, output_path):
        if any(page.overlay_pdf or page.tint_layers for page in pages):
            self._error = "simulated native composite failure"
            return False
        self._error = ""
        return self._writer.merge_pages_with_annotations(pages, output_path)

    def get_last_error(self):
        return self._error or self._writer.get_last_error()


class _OverlayExportCase(unittest.TestCase):
    def setUp(self):
        self._temp = tempfile.TemporaryDirectory(prefix="ostv_overlay_export_")
        self.addCleanup(self._temp.cleanup)
        self.dir = Path(self._temp.name)
        self.base = self.dir / "base.pdf"
        self.overlay = self.dir / "overlay.pdf"
        self.output = self.dir / "export.pdf"
        _write_pdf(self.base, 400, 300, _BASE_CONTENT)
        _write_pdf(self.overlay, 400, 300, _OVERLAY_CONTENT)

    def export(self, *pages, exporter=None):
        result = _export(exporter or _exporter(), pages, self.output)
        self.assertTrue(result.success, result.error_message)
        return result


class VectorCompositeExportTests(_OverlayExportCase):
    def test_both_drawings_export_without_a_page_picture(self):
        self.export(_page(self.base, self.overlay))
        self.assertEqual(_image_count(self.output), 0)

    def test_text_of_both_drawings_stays_searchable(self):
        self.export(_page(self.base, self.overlay))
        text = _text(self.output)
        self.assertIn("BASEMARK", text)
        self.assertIn("OVERLAYMARK", text)

    def test_base_ink_is_red_overlay_ink_is_blue_and_shared_ink_is_black(self):
        self.export(_page(self.base, self.overlay))
        rendered = _render(self.output)
        self.assertTrue(_near(rendered.rgb(100, 50), _RED), rendered.rgb(100, 50))
        self.assertTrue(_near(rendered.rgb(100, 250), _BLUE), rendered.rgb(100, 250))
        self.assertTrue(_near(rendered.rgb(200, 150), _BLACK), rendered.rgb(200, 150))
        self.assertTrue(_near(rendered.rgb(350, 20), _WHITE), rendered.rgb(350, 20))

    def test_the_two_drawings_are_layers_named_original_and_overlay(self):
        self.export(_page(self.base, self.overlay))
        text = _pdf_text(self.output)
        self.assertIn("/OCProperties", text)
        names = re.findall(r"/Type\s*/OCG\b[^>]*?/Name\s*\(([^)]*)\)", text)
        names += re.findall(r"/Name\s*\(([^)]*)\)[^>]*?/Type\s*/OCG\b", text)
        self.assertEqual(sorted(set(names)), ["Original", "Overlay"])

    def test_mid_gray_base_ink_is_a_lighter_red(self):
        _write_pdf(self.base, 400, 300, b"0.5 g 50 50 100 100 re f\n")
        _write_pdf(self.overlay, 400, 300, b"")
        self.export(_page(self.base, self.overlay))
        self.assertTrue(
            _near(_render(self.output).rgb(100, 200), (255, 128, 128), tolerance=6)
        )

    def test_the_page_keeps_the_base_drawing_size(self):
        self.export(_page(self.base, self.overlay))
        self.assertEqual(_media_box_size(self.output), (400.0, 300.0))

    def test_the_overlay_lands_where_the_on_screen_composite_draws_it(self):
        _write_pdf(self.overlay, 200, 100, b"0 g 10 60 20 20 re f\n")
        rect = (150.0, 100.0, 100.0, 50.0)
        rotation = math.radians(90.0)
        self.export(
            _page(self.base, self.overlay, rect=rect, overlay_rotation=rotation)
        )
        transform = QTransform()
        transform.translate(rect[0], rect[1])
        transform.rotate(90.0)
        transform.scale(rect[2] / 200.0, rect[3] / 100.0)
        center_x, center_y = transform.map(20.0, 30.0)
        rendered = _render(self.output)
        self.assertTrue(
            _near(rendered.rgb(center_x, center_y), _BLUE),
            rendered.rgb(center_x, center_y),
        )
        self.assertTrue(_near(rendered.rgb(160, 115), _WHITE))

    def test_deskew_adds_to_the_overlay_rotation(self):
        _write_pdf(self.overlay, 200, 100, b"0 g 10 60 20 20 re f\n")
        rect = (150.0, 100.0, 100.0, 50.0)
        self.export(
            _page(
                self.base,
                self.overlay,
                rect=rect,
                overlay_rotation=math.radians(60.0),
                deskew_rotation_overlay=math.radians(30.0),
            )
        )
        transform = QTransform()
        transform.translate(rect[0], rect[1])
        transform.rotate(90.0)
        transform.scale(0.5, 0.5)
        center_x, center_y = transform.map(20.0, 30.0)
        self.assertTrue(_near(_render(self.output).rgb(center_x, center_y), _BLUE))

    def test_a_rotated_base_page_keeps_its_displayed_size_and_ink_positions(self):
        _write_pdf(self.base, 300, 400, b"0 g 10 350 20 20 re f\n", rotation=90)
        _write_pdf(self.overlay, 400, 300, b"")
        self.export(_page(self.base, self.overlay))
        self.assertEqual(_media_box_size(self.output), (400.0, 300.0))
        source = _render(self.base)
        exported = _render(self.output)
        ink = source.dark_pixels()
        self.assertTrue(ink)
        for x, y in sorted(ink)[:: max(1, len(ink) // 20)]:
            self.assertTrue(_near(exported.rgb(x, y), _RED), (x, y, exported.rgb(x, y)))

    def test_a_cropped_base_page_exports_its_visible_area(self):
        _write_pdf(
            self.base,
            500,
            400,
            b"0 g 60 60 20 20 re f\n",
            crop_box=(50, 50, 450, 350),
        )
        _write_pdf(self.overlay, 400, 300, b"")
        self.export(_page(self.base, self.overlay))
        self.assertEqual(_media_box_size(self.output), (400.0, 300.0))
        self.assertTrue(_near(_render(self.output).rgb(20, 280), _RED))
        self.assertTrue(_near(_render(self.output).rgb(5, 295), _WHITE))

    def test_user_rotation_turns_the_composite_page(self):
        self.export(_page(self.base, self.overlay, rotation=90))
        self.assertEqual(_media_box_size(self.output), (300.0, 400.0))
        self.assertIn("BASEMARK", _text(self.output))

    def test_a_base_page_with_a_user_unit_keeps_its_true_size(self):
        _write_pdf(self.base, 200, 150, _BASE_CONTENT, user_unit=2.0)
        self.export(_page(self.base, self.overlay))
        self.assertIn("BASEMARK", _text(self.output))
        self.assertIn("OVERLAYMARK", _text(self.output))

    def test_an_overlay_of_another_size_is_stretched_into_its_rect(self):
        _write_pdf(self.overlay, 800, 600, b"0 g 760 560 40 40 re f\n")
        self.export(_page(self.base, self.overlay))
        rendered = _render(self.output)
        self.assertTrue(_near(rendered.rgb(390, 10), _BLUE), rendered.rgb(390, 10))
        self.assertTrue(_near(rendered.rgb(370, 30), _WHITE), rendered.rgb(370, 30))

    def test_a_rotated_overlay_page_is_placed_as_it_is_displayed(self):
        _write_pdf(self.base, 400, 300, b"")
        _write_pdf(self.overlay, 150, 200, b"0 g 10 170 30 20 re f\n", rotation=90)
        self.export(_page(self.base, self.overlay))
        source = _render(self.overlay)
        self.assertEqual((source.width, source.height), (200, 150))
        exported = _render(self.output)
        ink = source.dark_pixels()
        self.assertTrue(ink)
        for x, y in sorted(ink)[:: max(1, len(ink) // 20)]:
            self.assertTrue(
                _near(exported.rgb(2 * x + 1, 2 * y + 1), _BLUE),
                (x, y, exported.rgb(2 * x + 1, 2 * y + 1)),
            )

    def test_an_overlay_without_a_rect_leaves_only_the_red_base(self):
        self.export(_page(self.base, self.overlay, rect=(0.0, 0.0, 0.0, 0.0)))
        rendered = _render(self.output)
        self.assertTrue(_near(rendered.rgb(100, 50), _RED))
        self.assertTrue(_near(rendered.rgb(100, 250), _WHITE))
        self.assertNotIn("OVERLAYMARK", _text(self.output))

    def test_an_empty_overlay_page_leaves_only_the_red_base(self):
        _write_pdf(self.overlay, 400, 300, b"")
        self.export(_page(self.base, self.overlay))
        rendered = _render(self.output)
        self.assertTrue(_near(rendered.rgb(100, 50), _RED))
        self.assertTrue(_near(rendered.rgb(100, 250), _WHITE))

    def test_an_empty_base_page_leaves_only_the_blue_overlay(self):
        _write_pdf(self.base, 400, 300, b"")
        self.export(_page(self.base, self.overlay))
        rendered = _render(self.output)
        self.assertTrue(_near(rendered.rgb(100, 50), _WHITE))
        self.assertTrue(_near(rendered.rgb(100, 250), _BLUE))

    def test_a_hairline_still_prints_in_the_layer_color(self):
        _write_pdf(self.base, 400, 300, b"0 G 0 w 20 150.25 m 380 150.25 l S\n")
        _write_pdf(self.overlay, 400, 300, b"")
        self.export(_page(self.base, self.overlay))
        rendered = _render(self.output, scale=2.0)
        column = [rendered.rgb(400, y) for y in range(290, 312)]
        self.assertTrue(
            any(
                red > _RED_INK_MIN
                and green < _RED_INK_OTHER_MAX
                and blue < _RED_INK_OTHER_MAX
                for red, green, blue in column
            ),
            column,
        )

    def test_a_clipped_overlay_keeps_its_clip(self):
        _write_pdf(
            self.overlay, 400, 300, b"q 100 100 50 50 re W n 0 g 0 0 400 300 re f Q\n"
        )
        _write_pdf(self.base, 400, 300, b"")
        self.export(_page(self.base, self.overlay))
        rendered = _render(self.output)
        self.assertTrue(_near(rendered.rgb(125, 175), _BLUE), rendered.rgb(125, 175))
        self.assertTrue(_near(rendered.rgb(300, 100), _WHITE), rendered.rgb(300, 100))

    def test_a_half_transparent_overlay_fill_is_a_lighter_blue(self):
        _write_pdf(self.overlay, 400, 300, b"/GS1 gs 0 g 100 100 100 100 re f\n")
        self.overlay.write_bytes(
            self.overlay.read_bytes().replace(
                b"/Resources << /Font << /F1 5 0 R >> ",
                b"/Resources << /Font << /F1 5 0 R >> "
                b"/ExtGState << /GS1 << /ca 0.5 /BM /Multiply >> >> ",
            )
        )
        _write_pdf(self.base, 400, 300, b"")
        self.export(_page(self.base, self.overlay))
        self.assertTrue(
            _near(_render(self.output).rgb(150, 150), (128, 128, 255), tolerance=6)
        )

    def test_a_huge_page_stays_vector_at_full_size(self):
        _write_pdf(self.base, 14400, 14400, b"0 G 50 w 100 7200 m 14300 7200 l S\n")
        _write_pdf(self.overlay, 14400, 14400, b"0 G 50 w 7200 100 m 7200 14300 l S\n")
        self.export(_page(self.base, self.overlay, rect=(0.0, 0.0, 14400.0, 14400.0)))
        self.assertEqual(_media_box_size(self.output), (14400.0, 14400.0))
        self.assertEqual(_image_count(self.output), 0)
        rendered = _render(self.output, scale=0.05)
        self.assertTrue(_near(rendered.rgb(125, 360), _RED), rendered.rgb(125, 360))
        self.assertTrue(_near(rendered.rgb(360, 125), _BLUE), rendered.rgb(360, 125))

    def test_an_embedded_image_stays_an_image_and_is_tinted(self):
        _write_pdf(
            self.overlay,
            400,
            300,
            b"q 40 0 0 40 100 100 cm /Im1 Do Q\n",
            image=(20, 20, _gray_image(20, 20)),
        )
        self.export(_page(self.base, self.overlay))
        self.assertEqual(_image_count(self.output), 1)
        self.assertTrue(_near(_render(self.output).rgb(120, 180), _BLUE))

    def test_a_scanned_page_is_tinted_without_a_warning(self):
        pixels = bytearray(_gray_image(40, 30, 255))
        for y in range(10, 20):
            for x in range(5, 15):
                pixels[y * 40 + x] = 0
        _write_pdf(
            self.overlay,
            400,
            300,
            b"q 400 0 0 300 0 0 cm /Im1 Do Q\n",
            image=(40, 30, bytes(pixels)),
        )
        with self.assertNoLogs(_LOGGER_NAME, level="WARNING"):
            result = self.export(_page(self.base, self.overlay))
        self.assertEqual(result.warnings, ())
        rendered = _render(self.output)
        self.assertTrue(_near(rendered.rgb(100, 150), _BLUE), rendered.rgb(100, 150))
        self.assertTrue(_near(rendered.rgb(300, 20), _WHITE), rendered.rgb(300, 20))

    def test_a_tiff_overlay_scan_is_tinted_blue(self):
        image = QImage(200, 150, QImage.Format.Format_ARGB32)
        image.fill(QColor(255, 255, 255))
        painter = QPainter(image)
        painter.fillRect(20, 20, 30, 30, QColor(0, 0, 0))
        painter.end()
        overlay = self.dir / "overlay.tif"
        self.assertTrue(image.save(str(overlay)))
        _write_pdf(
            self.base, 400, 300, b"BT /F1 20 Tf 0 g 30 150 Td (BASEMARK) Tj ET\n"
        )
        with self.assertNoLogs(_LOGGER_NAME, level="WARNING"):
            self.export(_page(self.base, overlay))
        rendered = _render(self.output)
        self.assertTrue(_near(rendered.rgb(70, 70), _BLUE), rendered.rgb(70, 70))
        self.assertTrue(_near(rendered.rgb(150, 70), _WHITE), rendered.rgb(150, 70))
        self.assertIn("BASEMARK", _text(self.output))

    def test_source_page_markups_are_drawn_into_their_tinted_layer(self):
        _write_pdf(self.base, 400, 300, b"", line_annotation=True)
        _write_pdf(self.overlay, 400, 300, b"")
        self.export(_page(self.base, self.overlay))
        red, green, blue = _render(self.output).rgb(200, 200)
        self.assertGreater(red, 200)
        self.assertLess(green, 160)
        self.assertEqual(green, blue)
        self.assertNotRegex(_pdf_text(self.output), r"/Subtype\s*/Line\b")

    def test_visualizer_annotations_are_still_written_over_the_composite(self):
        exporter = _exporter()
        line = ost_pdf_writer.LineAnnotationData()
        line.x1, line.y1, line.x2, line.y2 = 10.0, 10.0, 100.0, 100.0
        line.color = [0, 128, 0]
        line.width = 2.0
        exporter._collect_lines = lambda _uid, _annotations, _page_info: [line]
        self.export(_page(self.base, self.overlay), exporter=exporter)
        self.assertRegex(_pdf_text(self.output), r"/Subtype\s*/Line\b")

    def test_every_page_of_a_multi_page_export_is_a_vector_composite(self):
        second = _page(self.base, self.overlay, uid="page-2", name="Sheet A2")
        result = self.export(_page(self.base, self.overlay), second)
        self.assertEqual(result.page_count, 2)
        self.assertEqual(_page_count(self.output), 2)
        self.assertEqual(_image_count(self.output), 0)
        for index in range(2):
            self.assertIn("OVERLAYMARK", _text(self.output, index))
            self.assertTrue(
                _near(_render_page(self.output, index).rgb(100, 250), _BLUE)
            )


class VectorOverlayOnlyExportTests(_OverlayExportCase):
    def test_a_moved_overlay_exports_as_untinted_vector(self):
        rect = (50.0, 40.0, 200.0, 150.0)
        self.export(_page(self.base, self.overlay, show=SHOW_OVERLAY, rect=rect))
        self.assertEqual(_image_count(self.output), 0)
        self.assertIn("OVERLAYMARK", _text(self.output))
        self.assertNotIn("BASEMARK", _text(self.output))
        rendered = _render(self.output)
        self.assertTrue(_near(rendered.rgb(100, 165), _BLACK), rendered.rgb(100, 165))
        self.assertTrue(_near(rendered.rgb(100, 250), _WHITE), rendered.rgb(100, 250))


class OverlayExportFailureTests(_OverlayExportCase):
    def test_a_damaged_overlay_stops_the_export_with_a_plain_message(self):
        self.overlay.write_bytes(b"%PDF-1.7\nthis is not a pdf\n")
        with self.assertLogs(_LOGGER_NAME, level="ERROR"):
            result = _export(_exporter(), [_page(self.base, self.overlay)], self.output)
        self.assertFalse(result.success)
        self.assertEqual(
            result.error_message,
            texts.PDF_EXPORTER_MESSAGE_THE_OVERLAY_FOR_PAGE_CANNOT_BE_OPENED.format(
                page_name="Sheet A1"
            ),
        )

    def test_a_missing_overlay_stops_the_export_with_a_plain_message(self):
        missing = self.dir / "gone.pdf"
        with self.assertLogs(_LOGGER_NAME, level="ERROR"):
            result = _export(_exporter(), [_page(self.base, missing)], self.output)
        self.assertFalse(result.success)
        self.assertEqual(
            result.error_message,
            texts.PDF_EXPORTER_MESSAGE_THE_OVERLAY_FOR_PAGE_CANNOT_BE_OPENED.format(
                page_name="Sheet A1"
            ),
        )

    def test_a_password_protected_overlay_stops_the_export_with_a_plain_message(self):
        _encrypt_with_unknown_password(self.overlay)
        with self.assertLogs(_LOGGER_NAME, level="ERROR") as logs:
            result = _export(_exporter(), [_page(self.base, self.overlay)], self.output)
        self.assertIn("invalid password", logs.output[0])
        self.assertFalse(result.success)
        self.assertEqual(
            result.error_message,
            texts.PDF_EXPORTER_MESSAGE_THE_OVERLAY_FOR_PAGE_CANNOT_BE_OPENED.format(
                page_name="Sheet A1"
            ),
        )

    def test_a_native_failure_falls_back_to_a_picture_with_one_warning(self):
        exporter = _exporter()
        exporter._writer = _FailLayeredMerge(exporter._writer)
        with self.assertLogs(_LOGGER_NAME, level="WARNING") as logs:
            result = self.export(_page(self.base, self.overlay), exporter=exporter)
        warnings = [r for r in logs.records if r.levelno == logging.WARNING]
        self.assertEqual(len(warnings), 1)
        self.assertIn("simulated native composite failure", warnings[0].getMessage())
        self.assertEqual(
            result.warnings,
            (
                texts.PDF_EXPORTER_MESSAGE_PAGE_WAS_EXPORTED_AS_A_PICTURE_BECAUSE_OVERLAY.format(
                    page_name="Sheet A1"
                ),
            ),
        )
        self.assertEqual(_image_count(self.output), 1)

    def test_the_notice_names_each_page_that_became_a_picture_and_no_other(self):
        exporter = _exporter()
        exporter._writer = _FailLayeredMerge(exporter._writer)
        with self.assertLogs(_LOGGER_NAME, level="WARNING"):
            result = self.export(
                _page(self.base, self.overlay),
                _page(
                    self.base, self.overlay, uid="page-2", name="A2", show=SHOW_ORIGINAL
                ),
                _page(self.base, self.overlay, uid="page-3", name="Sheet A3"),
                exporter=exporter,
            )
        self.assertEqual(result.page_count, 3)
        notice = (
            texts.PDF_EXPORTER_MESSAGE_PAGE_WAS_EXPORTED_AS_A_PICTURE_BECAUSE_OVERLAY
        )
        self.assertEqual(
            result.warnings,
            tuple(notice.format(page_name=name) for name in ("Sheet A1", "Sheet A3")),
        )
        self.assertIn("Page Sheet A1 ", result.warnings[0])
        self.assertEqual(_image_count(self.output), 2)

    def test_an_overlay_alone_keeps_its_stored_size_in_the_picture_too(self):
        _write_pdf(self.base, 416, 312, _BASE_CONTENT)
        exporter = _exporter()
        exporter._writer = _FailLayeredMerge(exporter._writer)
        with self.assertLogs(_LOGGER_NAME, level="WARNING"):
            self.export(
                _page(self.base, self.overlay, show=SHOW_OVERLAY), exporter=exporter
            )
        self.assertEqual(_image_count(self.output), 1)
        self.assertEqual(_media_box_size(self.output), (416.0, 312.0))
        rendered = _render(self.output)
        self.assertTrue(_near(rendered.rgb(100, 250), _BLACK), rendered.rgb(100, 250))
        self.assertTrue(_near(rendered.rgb(390, 250), _WHITE), rendered.rgb(390, 250))


if __name__ == "__main__":
    unittest.main()
