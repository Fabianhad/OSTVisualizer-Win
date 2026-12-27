import logging
import math
import re
import tempfile
import unittest
from itertools import product
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication, QImage, QPainter, QTransform
from PySide6.QtWidgets import QApplication, QGraphicsTextItem

from ost_visualizer.application.dtos.annotation_caption_dto import (
    AnnotationCaptionSettingsDto,
)
from ost_visualizer.application.dtos.color_dtos import ColorWithOpacity
from ost_visualizer.application.dtos.page_export_data_dto import PageExportData
from ost_visualizer.application.interfaces.i_pdf_exporter import PdfElevationCallouts
from ost_visualizer.application.render_quality import INTERACTIVE_PDF_RENDER_SCALE
from ost_visualizer.application.services.annotation_caption_resolver import (
    AnnotationCaptionResolver,
)
from ost_visualizer.application.services.page_load_strategy_service import (
    PageLoadStrategyService,
)
from ost_visualizer.domain.entities import shape as shapes
from ost_visualizer.domain.entities.annotation import BidAnnotation
from ost_visualizer.domain.entities.annotation_caption import AnnotationCaptionId
from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.entities.config import Config
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.domain.entities.page import Page
from ost_visualizer.domain.entities.takeoff import Takeoff
from ost_visualizer.domain.services.coordinate_transformation_service import (
    OSTCoordinateSystem,
)
from ost_visualizer.domain.services.takeoff_service_impl import TakeoffDomainService
from ost_visualizer.domain.services.uom_service_impl import UOMDomainService
from ost_visualizer.presentation.handlers import export_handler
from ost_visualizer.presentation.texts import (
    EXPORT_HANDLER_TITLE_EXPORT_COMPLETE,
    EXPORT_HANDLER_TITLE_EXPORT_ERROR,
    PDF_EXPORTER_MESSAGE_ONE_TAKEOFF_OR_ANNOTATION_ON_PAGE_WAS_LEFT_OUT,
    PDF_EXPORTER_MESSAGE_PAGES_HAVE_NO_VALID_SIZE,
    PDF_EXPORTER_MESSAGE_TAKEOFFS_OR_ANNOTATIONS_ON_PAGE_WERE_LEFT_OUT,
)
from ost_visualizer.presentation.utils.image_show_mode import (
    SHOW_BOTH,
    SHOW_ORIGINAL,
    SHOW_OVERLAY,
)
from ost_visualizer.presentation.utils.page_info_builder import build_page_info
from ost_visualizer.presentation.visualization.exporters import ost_pdf_writer
from ost_visualizer.presentation.visualization.exporters.pdf_exporter import PDFExporter
from ost_visualizer.presentation.visualization.pdf.page_cache import PageCache
from ost_visualizer.presentation.visualization.pdf.renderers.annotation_item_renderer import (
    DIMENSION_FONT_SIZE_ADJUSTMENT,
    create_dimension_text_item,
)
from ost_visualizer.presentation.visualization.pdf.renderers.annotation_renderer import (
    calculate_annotation_geometry,
    canonical_highlight_quads,
)
from ost_visualizer.presentation.visualization.pdf.renderers.page_renderer import (
    PageRenderer,
)
from ost_visualizer.presentation.visualization.pdf.renderers.takeoff_renderer import (
    TakeoffRenderer,
)
from ost_visualizer.presentation.visualization.services.color_service import (
    ColorService,
)
from tests.integration.rendering.pdf_geometry_support import (
    _annotation_blocks as _pdf_geometry_support__annotation_blocks,
    _appearance_block as _pdf_geometry_support__appearance_block,
    _appearance_stream as _pdf_geometry_support__appearance_stream,
    _array_values as _pdf_geometry_support__array_values,
    _ColorService as _pdf_geometry_support__ColorService,
    _TakeoffService as _pdf_geometry_support__TakeoffService,
    _UomService as _pdf_geometry_support__UomService,
    _write_pdf as _pdf_geometry_support__write_pdf,
)

_QUARTER_TURN_DEGREES = 90
_HALF_TURN_DEGREES = 180
_THREE_QUARTER_TURN_DEGREES = 270
_MAGENTA_CHANNEL_MIN = 150
_MAGENTA_GREEN_MAX = 100
_SIZE_WITH_AN_INFINITE_AREA = 1.0e200
_PAGE_WIDTH = 600.0
_PAGE_HEIGHT = 800.0
_INK_LEVEL = 200
_SCAN_WIDTH = 400
_SCAN_MARK = (60, 190, 100, 230)
_SCAN_PIXELS_PER_POINT = 2
_NOT_BLACK_BITS = 0x00C0C0C0


# Sheet 00008 of bid 41 (A101D.pdf): an unrotated, unflipped 3024 x 2160 pt page at
# 1/8" = 1'. Each rectangle is stored as four corners (x1 y1, x2 y2, x1 y2, x2 y1)
# followed by its rotation, so nine values.
SHEET_00008_RECTANGLES = (
    (1948.454, 1492.01, 1980.928, 1519.072),
    (1559.064, 2232.603, 1616.194, 2282.216),
    (2648.0, 1872.0, 2709.641, 1950.178),
    (2179.983, 2149.914, 2201.031, 2172.466),
    (702.857, 1591.137, 746.707, 1614.941),
    (1795.771, 759.027, 1808.3, 771.555),
    (2694.701, 908.326, 2704.097, 939.648),
    (2397.146, 768.423, 2412.807, 784.084),
    (2156.289, 1586.907, 2169.278, 1619.381),
    (2381.443, 1749.278, 2422.577, 1779.588),
    (1692.236, 1761.115, 1713.262, 1787.941),
)


COLORED_BLOCKS_CONTENT = (
    b"q\n"
    b"1 0 0 rg 20 30 80 80 re f\n"
    b"0 1 0 rg 310 30 80 80 re f\n"
    b"0 0 1 rg 20 230 80 80 re f\n"
    b"0 0 0 rg 310 230 80 80 re f\n"
    b"Q"
)
BLOCK_COLORS = {
    "red": 0xFFFF0000,
    "green": 0xFF00FF00,
    "blue": 0xFF0000FF,
    "black": 0xFF000000,
}
PAGE_ORIENTATIONS = tuple(
    product((0, 90, 180, 270), (0, 90, 180, 270), (False, True), (False, True))
)


def _expected_a_visible_magenta_source_annotation() -> AssertionError:
    return AssertionError("Expected a visible magenta source annotation")


def _scan_not_written(path) -> AssertionError:
    return AssertionError(f"Qt could not write {path}")


def _drawing_tokens(stream) -> list[str | float]:
    return [
        round(float(token), 3) if re.fullmatch(r"-?[\d.]+", token) else token
        for token in stream.split()
    ]


class NativePdfExportGeometryTests(unittest.TestCase):
    def test_rectangles_stored_with_a_rotation_export_at_their_own_size(self):
        width, height = 3024.0, 2160.0
        with tempfile.TemporaryDirectory() as temp_dir:
            source_path = Path(temp_dir) / "A101D.pdf"
            output_path = Path(temp_dir) / "export.pdf"
            _pdf_geometry_support__write_pdf(source_path, width, height)
            page = Page(
                uid="24911",
                name="A101D.pdf",
                image_path=str(source_path),
                width_pts=width,
                height_pts=height,
                scale_factor1=0.125,
                scale_factor2=12.0,
            )
            annotations = [
                BidAnnotation(
                    uid=str(27481 + index),
                    annotation_type="rect",
                    page_uid=page.uid,
                    position=[x1, y1, x2, y2, x1, y2, x2, y1, 0.0],
                    color="#408000",
                    width=7.0,
                )
                for index, (x1, y1, x2, y2) in enumerate(SHEET_00008_RECTANGLES)
            ]
            result = self._exporter().export(
                [PageExportData(page, [], {})],
                str(output_path),
                "condition",
                False,
                AnnotationCaptionSettingsDto(False, ()),
                PdfElevationCallouts(enabled=False),
                inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
                bid_annotations=annotations,
            )
            self.assertTrue(result.success, result.error_message)
            pdf_text = output_path.read_bytes().decode("latin-1", errors="ignore")
        squares = _pdf_geometry_support__annotation_blocks(pdf_text, "Square")
        exported = sorted(
            _pdf_geometry_support__array_values(block, "Rect") for block in squares
        )
        # OST units are 1/96 in and the PDF is in points (x 0.75); PDF y runs up.
        expected = sorted(
            [x1 * 0.75, height - y2 * 0.75, x2 * 0.75, height - y1 * 0.75]
            for x1, y1, x2, y2 in SHEET_00008_RECTANGLES
        )
        self.assertEqual(len(exported), len(expected))
        for got, want in zip(exported, expected, strict=False):
            for got_value, want_value in zip(got, want, strict=False):
                self.assertAlmostEqual(got_value, want_value, delta=0.006)

    def _export_annotations(self, page, annotations) -> str:
        with tempfile.TemporaryDirectory() as temp_dir:
            output_path = Path(temp_dir) / "export.pdf"
            result = self._exporter().export(
                [PageExportData(page)],
                str(output_path),
                "condition",
                False,
                AnnotationCaptionSettingsDto(False, ()),
                PdfElevationCallouts(enabled=False),
                inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
                bid_annotations=annotations,
            )
            self.assertTrue(result.success, result.error_message)
            return output_path.read_bytes().decode("latin-1", errors="ignore")

    @staticmethod
    def _drawing(pdf_text, block) -> list[str | float]:
        stream = _pdf_geometry_support__appearance_stream(
            _pdf_geometry_support__appearance_block(pdf_text, block)
        )
        return _drawing_tokens(stream)

    def _assert_array(self, block, key, expected):
        actual = _pdf_geometry_support__array_values(block, key)
        self.assertEqual([round(value, 3) for value in actual], expected, key)

    @staticmethod
    def _exporter():
        return PDFExporter(
            OSTCoordinateSystem(),
            _pdf_geometry_support__ColorService(),
            _pdf_geometry_support__TakeoffService(),
            _pdf_geometry_support__UomService(),
            object(),
        )

    @staticmethod
    def _page(path: Path, *, stored_width=3024.0, stored_height=2160.0):
        return Page(
            uid="page",
            name="A1",
            image_path=str(path),
            width_pts=stored_width,
            height_pts=stored_height,
            scale_factor1=1.0,
            scale_factor2=72.0,
        )

    def test_mismatched_metadata_uses_native_geometry_for_every_export_overlay(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            source_path = Path(temp_dir) / "native-36x24.pdf"
            output_path = Path(temp_dir) / "export.pdf"
            _pdf_geometry_support__write_pdf(source_path, 36.0 * 72.0, 24.0 * 72.0)
            page = self._page(source_path)
            takeoff = Takeoff(
                uid="1",
                condition_uid="condition",
                page_uid=page.uid,
                position=[360.0, 240.0, 720.0, 240.0, 720.0, 480.0, 360.0, 480.0],
            )
            condition = Condition(
                uid="condition", name="Area", condition_type=Condition.TYPE_AREA
            )
            rectangle = BidAnnotation(
                uid="rect",
                annotation_type="rect",
                page_uid=page.uid,
                position=[360.0, 240.0, 720.0, 480.0],
                color="#336699",
                width=2.0,
            )
            highlight = BidAnnotation(
                uid="highlight",
                annotation_type="highlight",
                page_uid=page.uid,
                position=[360.0, 600.0, 720.0, 660.0],
                color="#ffff00",
            )
            line = BidAnnotation(
                uid="line",
                annotation_type="line",
                page_uid=page.uid,
                position=[60.0, 70.0, 180.0, 130.0],
                color="#884422",
                width=2.0,
            )
            exporter = self._exporter()
            page_info = exporter._build_page_info(page)
            result = exporter.export(
                [PageExportData(page, [takeoff], {condition.uid: condition})],
                str(output_path),
                "condition",
                False,
                AnnotationCaptionSettingsDto(False, ()),
                PdfElevationCallouts(enabled=False),
                inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
                bid_annotations=[rectangle, highlight, line],
            )
            self.assertTrue(result.success, result.error_message)
            self.assertEqual(
                (page_info["width"], page_info["height"]), (2592.0, 1728.0)
            )
            plan_coordinates = OSTCoordinateSystem(
                build_page_info(page, 2592.0, 1728.0, 1.0, 0)
            )
            plan_points = calculate_annotation_geometry(
                highlight, plan_coordinates.transform_vertices_to_2d
            )["highlight"]["points"]
            plan_quad = canonical_highlight_quads(plan_points)[0]
            exported_path = exporter._collect_highlights(
                page.uid, [highlight], page_info
            )[0].paths[0]
            exported_quad = [exported_path[index] for index in (0, 1, 5, 4)]
            export_as_plan_points = [
                (point[0], page_info["height"] - point[1]) for point in exported_quad
            ]
            self.assertEqual(export_as_plan_points, list(plan_quad))
            pdf_text = output_path.read_bytes().decode("latin-1", errors="ignore")
            square = _pdf_geometry_support__annotation_blocks(pdf_text, "Square")[0]
            self.assertEqual(
                _pdf_geometry_support__array_values(square, "Rect"),
                [360.0, 1248.0, 720.0, 1488.0],
            )
            self._assert_array(square, "C", [0.2, 0.4, 0.6])
            self.assertRegex(square, r"/W 2\b(?!\.)")
            self.assertEqual(
                self._drawing(pdf_text, square),
                _drawing_tokens("0.2 0.4 0.6 RG 2 w 362 1250 356 236 re S"),
            )
            polygon = _pdf_geometry_support__annotation_blocks(pdf_text, "Polygon")[0]
            self.assertEqual(
                _pdf_geometry_support__array_values(polygon, "Vertices"),
                [360.0, 1488.0, 720.0, 1488.0, 720.0, 1248.0, 360.0, 1248.0],
            )
            self._assert_array(polygon, "Rect", [354.5, 1242.5, 725.5, 1493.5])
            self._assert_array(polygon, "C", [1.0, 0.0, 0.0])
            self.assertRegex(polygon, r"/FillOpacity 0\.50*\b")
            self.assertRegex(
                _pdf_geometry_support__appearance_block(pdf_text, polygon),
                r"/ca 0\.50*\b",
            )
            self.assertEqual(
                self._drawing(pdf_text, polygon),
                _drawing_tokens(
                    "q /GS0 gs 1 0 0 rg 1 0 0 RG 1 w 360 1488 m 720 1488 l "
                    "720 1248 l 360 1248 l h b Q"
                ),
            )
            line_block = _pdf_geometry_support__annotation_blocks(pdf_text, "Line")[0]
            self._assert_array(line_block, "Rect", [53.0, 1591.0, 187.0, 1665.0])
            self._assert_array(line_block, "C", [0.533, 0.267, 0.133])
            self.assertEqual(
                self._drawing(pdf_text, line_block),
                _drawing_tokens(
                    "0.533 0.267 0.133 RG 2 w 60 1658 m 180 1598 l S",
                ),
            )
            highlight_block = _pdf_geometry_support__annotation_blocks(
                pdf_text, "Highlight"
            )[0]
            self.assertEqual(
                _pdf_geometry_support__array_values(highlight_block, "QuadPoints"),
                [360.0, 1128.0, 720.0, 1128.0, 360.0, 1068.0, 720.0, 1068.0],
            )
            self._assert_array(
                highlight_block, "Rect", [349.393, 1068.0, 730.607, 1128.0]
            )
            self.assertEqual(
                self._drawing(pdf_text, highlight_block),
                _drawing_tokens(
                    "/R0 gs 1 1 0 rg 360 1128 m 720 1128 l "
                    "734.142 1113.858 734.142 1082.142 720 1068 c 360 1068 l "
                    "345.858 1082.142 345.858 1113.858 360 1128 c f"
                ),
            )
            old_scaled_x = 360.0 * (36.0 / 42.0)
            old_scaled_y = (2160.0 - 600.0) * (24.0 / 30.0)
            self.assertNotIn(
                old_scaled_x,
                _pdf_geometry_support__array_values(highlight_block, "QuadPoints"),
            )
            self.assertNotIn(
                old_scaled_y,
                _pdf_geometry_support__array_values(highlight_block, "QuadPoints"),
            )
            output_geometry = ost_pdf_writer.PDFWriter().get_page_geometries(
                str(output_path)
            )[0]
            self.assertEqual(
                tuple(output_geometry.visible_box), (0.0, 0.0, 2592.0, 1728.0)
            )
            renderer = PageRenderer()
            try:
                rendered = renderer.render(str(output_path), 0, 0.25, 0)
            finally:
                renderer.close()
            self.assertIsNotNone(rendered)
            self.assertEqual((rendered.width(), rendered.height()), (648, 432))
            highlight_pixel = rendered.pixelColor(135, 157)
            self.assertGreaterEqual(highlight_pixel.red(), 240)
            self.assertGreaterEqual(highlight_pixel.green(), 240)
            self.assertLessEqual(highlight_pixel.blue(), 20)

    def test_native_geometry_projects_to_canonical_export_coordinates(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            normal_path = Path(temp_dir) / "normal.pdf"
            crop_path = Path(temp_dir) / "crop.pdf"
            rotated_path = Path(temp_dir) / "rotated.pdf"
            _pdf_geometry_support__write_pdf(normal_path, 2592.0, 1728.0)
            _pdf_geometry_support__write_pdf(
                crop_path,
                2612.0,
                1748.0,
                origin=(10.0, 20.0),
                crop_box=(20.0, 30.0, 2612.0, 1758.0),
            )
            _pdf_geometry_support__write_pdf(rotated_path, 800.0, 600.0, rotation=90)
            exporter = self._exporter()
            normal = exporter._build_page_info(
                self._page(normal_path, stored_width=2592.0, stored_height=1728.0)
            )
            cropped = exporter._build_page_info(self._page(crop_path))
            rotated = exporter._build_page_info(
                self._page(rotated_path, stored_width=600.0, stored_height=800.0)
            )
        self.assertEqual((normal["width"], normal["height"]), (2592.0, 1728.0))
        self.assertEqual((cropped["width"], cropped["height"]), (2592.0, 1728.0))
        self.assertEqual(
            OSTCoordinateSystem.ost_to_pdf_coordinates([0.0, 0.0], cropped),
            [[0.0, 1728.0]],
        )
        self.assertEqual(
            (rotated["width"], rotated["height"], rotated["rotation"]),
            (600.0, 800.0, 0),
        )
        self.assertEqual(
            OSTCoordinateSystem.ost_to_pdf_coordinates([100.0, 200.0], rotated),
            [[100.0, 600.0]],
        )

    def test_source_annotation_appearance_stays_aligned_during_normalization(self):
        cases = (
            (0, 0, False, False, [50.0, 50.0, 200.0, 140.0]),
            (90, 0, False, False, [50.0, 320.0, 140.0, 170.0]),
            (180, 90, True, False, [50.0, 50.0, 140.0, 200.0]),
            (270, 270, True, True, [320.0, 230.0, 170.0, 140.0]),
        )
        for native_rotation, user_rotation, flip_x, flip_y, expected_line in cases:
            with (
                self.subTest(
                    native_rotation=native_rotation,
                    user_rotation=user_rotation,
                    flip_x=flip_x,
                    flip_y=flip_y,
                ),
                tempfile.TemporaryDirectory() as temp_dir,
            ):
                source_path = Path(temp_dir) / "annotated-source.pdf"
                output_path = Path(temp_dir) / "annotated-export.pdf"
                _pdf_geometry_support__write_pdf(
                    source_path,
                    400.0,
                    300.0,
                    origin=(10.0, 20.0),
                    crop_box=(20.0, 30.0, 390.0, 310.0),
                    rotation=native_rotation,
                    inherited=True,
                    content=b"q\n0.85 0.85 0.85 rg 20 30 370 280 re f\nQ",
                    source_line_annotation=True,
                )
                page = self._page(source_path, stored_width=999.0, stored_height=888.0)
                page.rotation = user_rotation
                page.flip_x = flip_x
                page.flip_y = flip_y
                result = self._exporter().export(
                    [PageExportData(page)],
                    str(output_path),
                    "condition",
                    False,
                    AnnotationCaptionSettingsDto(False, ()),
                    PdfElevationCallouts(enabled=False),
                    inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
                )
                self.assertTrue(result.success, result.error_message)
                pdf_text = output_path.read_bytes().decode("latin-1", errors="ignore")
                source_line = _pdf_geometry_support__annotation_blocks(pdf_text, "Line")
                self.assertEqual(len(source_line), 1)
                self.assertEqual(
                    _pdf_geometry_support__array_values(source_line[0], "L"),
                    expected_line,
                )
                renderer = PageRenderer()
                try:
                    source_image = renderer.render(str(source_path), 0, 1.0, 0)
                    output_image = renderer.render(str(output_path), 0, 1.0, 0)
                finally:
                    renderer.close()
                expected_image = self._oriented_image(
                    source_image, user_rotation, flip_x=flip_x, flip_y=flip_y
                )
                self.assertEqual(
                    self._magenta_bounds(output_image),
                    self._magenta_bounds(expected_image),
                )

    def test_source_annotation_coordinate_keys_follow_the_page(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            source_path = Path(temp_dir) / "annotated-source.pdf"
            _pdf_geometry_support__write_pdf(
                source_path,
                400.0,
                300.0,
                origin=(10.0, 20.0),
                crop_box=(20.0, 30.0, 390.0, 310.0),
                rotation=90,
                inherited=True,
                source_line_annotation=(
                    b"/QuadPoints [70 80 220 80 70 170 220 170] "
                    b"/Vertices [70 80 220 170] "
                    b"/InkList [[70 80 220 170] [220 170 70 80]] "
                    b"/CL [70 80 220 170] "
                    b"/Path [[70 80] [220 170]] "
                ),
            )
            pdf_text = self._export_annotations(self._page(source_path), [])
        (block,) = _pdf_geometry_support__annotation_blocks(pdf_text, "Line")
        for key, expected in (
            ("QuadPoints", [50.0, 320.0, 50.0, 170.0, 140.0, 320.0, 140.0, 170.0]),
            ("Vertices", [50.0, 320.0, 140.0, 170.0]),
            ("CL", [50.0, 320.0, 140.0, 170.0]),
        ):
            with self.subTest(key=key):
                self._assert_array(block, key, expected)
        for key, expected in (
            ("InkList", [[50.0, 320.0, 140.0, 170.0], [140.0, 170.0, 50.0, 320.0]]),
            ("Path", [[50.0, 320.0], [140.0, 170.0]]),
        ):
            with self.subTest(key=key):
                nested = re.search(rf"/{key} \[((?:\s*\[[^\]]*\])+)\s*\]", block)
                self.assertIsNotNone(nested, block)
                self.assertEqual(
                    [
                        [float(value) for value in points.split()]
                        for points in re.findall(r"\[([^\]]*)\]", nested.group(1))
                    ],
                    expected,
                )

    def test_source_annotation_geometry_keeps_the_units_of_a_user_unit_page(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            source_path = Path(temp_dir) / "annotated-user-unit.pdf"
            output_path = Path(temp_dir) / "annotated-user-unit-export.pdf"
            _pdf_geometry_support__write_pdf(
                source_path,
                400.0,
                300.0,
                origin=(10.0, 20.0),
                crop_box=(20.0, 30.0, 390.0, 310.0),
                rotation=90,
                user_unit=2.0,
                inherited=True,
                source_line_annotation=b"/BS << /W 8 /S /S >> /LL 10 /LLE 5 ",
            )
            page = self._page(source_path, stored_width=999.0, stored_height=888.0)
            result = self._exporter().export(
                [PageExportData(page)],
                str(output_path),
                "condition",
                False,
                AnnotationCaptionSettingsDto(False, ()),
                PdfElevationCallouts(enabled=False),
                inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
            )
            self.assertTrue(result.success, result.error_message)
            pdf_text = output_path.read_bytes().decode("latin-1", errors="ignore")
            source_line = _pdf_geometry_support__annotation_blocks(pdf_text, "Line")
            self.assertEqual(len(source_line), 1)
            self.assertEqual(
                _pdf_geometry_support__array_values(source_line[0], "L"),
                [50.0, 320.0, 140.0, 170.0],
            )
            self.assertEqual(
                _pdf_geometry_support__array_values(source_line[0], "Border"),
                [0.0, 0.0, 8.0],
            )
            for key, expected in (("W", 8.0), ("LL", 10.0), ("LLE", 5.0)):
                with self.subTest(key=key):
                    length = re.search(rf"/{key} ([\d.]+)", source_line[0])
                    self.assertIsNotNone(length, source_line[0])
                    self.assertEqual(float(length.group(1)), expected)

    def test_rotated_and_multi_quad_highlights_have_native_pdf_appearances(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            source_path = Path(temp_dir) / "source.pdf"
            output_path = Path(temp_dir) / "export.pdf"
            _pdf_geometry_support__write_pdf(source_path, 600.0, 800.0)
            page = self._page(source_path, stored_width=600.0, stored_height=800.0)
            rotated = BidAnnotation(
                uid="rotated",
                annotation_type="highlight",
                page_uid=page.uid,
                position=[100.0, 100.0, 300.0, 140.0, 290.0, 190.0, 90.0, 150.0],
                color="#00ff00",
            )
            multiple = BidAnnotation(
                uid="multiple",
                annotation_type="highlight",
                page_uid=page.uid,
                position=[
                    50.0,
                    300.0,
                    250.0,
                    300.0,
                    250.0,
                    340.0,
                    50.0,
                    340.0,
                    300.0,
                    400.0,
                    550.0,
                    400.0,
                    550.0,
                    450.0,
                    300.0,
                    450.0,
                ],
                color="#ffff00",
            )
            exporter = self._exporter()
            result = exporter.export(
                [PageExportData(page)],
                str(output_path),
                "condition",
                False,
                AnnotationCaptionSettingsDto(False, ()),
                PdfElevationCallouts(enabled=False),
                inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
                bid_annotations=[rotated, multiple],
            )
            self.assertTrue(result.success, result.error_message)
            pdf_text = output_path.read_bytes().decode("latin-1", errors="ignore")
        blocks = _pdf_geometry_support__annotation_blocks(pdf_text, "Highlight")
        self.assertEqual(len(blocks), 2)
        quad_lengths = sorted(
            len(_pdf_geometry_support__array_values(block, "QuadPoints"))
            for block in blocks
        )
        self.assertEqual(quad_lengths, [8, 16])
        rotated_block = min(
            blocks,
            key=lambda block: len(
                _pdf_geometry_support__array_values(block, "QuadPoints")
            ),
        )
        self._assert_array(
            rotated_block,
            "QuadPoints",
            [100.0, 700.0, 300.0, 660.0, 90.0, 650.0, 290.0, 610.0],
        )
        self._assert_array(rotated_block, "Rect", [85.255, 610.0, 304.745, 700.0])
        for block in blocks:
            self.assertIn("/BM /Multiply", block)
            self.assertIn("/CA 1", block)
            self.assertNotIn("/InkList", block)
            self.assertNotIn("/BS <<", block)
            appearance = _pdf_geometry_support__appearance_block(pdf_text, block)
            self.assertEqual(
                _pdf_geometry_support__array_values(block, "Rect"),
                _pdf_geometry_support__array_values(appearance, "BBox"),
            )
            stream = _pdf_geometry_support__appearance_stream(appearance)
            quad_count = (
                len(_pdf_geometry_support__array_values(block, "QuadPoints")) // 8
            )
            self.assertEqual(stream.count(" c "), quad_count * 2)
            self.assertEqual(stream.count(" c f "), quad_count)
            self.assertNotIn(" S", stream)

    def test_an_ink_without_a_stroke_does_not_drop_the_next_one(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            source_path = Path(temp_dir) / "source.pdf"
            _pdf_geometry_support__write_pdf(source_path, 600.0, 800.0)
            page = self._page(source_path, stored_width=600.0, stored_height=800.0)
            inks = [
                BidAnnotation(
                    uid=uid,
                    annotation_type="ink",
                    page_uid=page.uid,
                    position=position,
                    color="#ff0000",
                    width=2.0,
                )
                for uid, position in (
                    ("broken", [5.0, 5.0]),
                    ("valid", [0.0, 10.0, 20.0, 30.0, 40.0]),
                )
            ]
            pdf_text = self._export_annotations(page, inks)
        (block,) = _pdf_geometry_support__annotation_blocks(pdf_text, "Ink")
        self.assertEqual(
            self._drawing(pdf_text, block),
            _drawing_tokens("1 0 0 RG 2 w 10 780 m 30 760 l S"),
        )

    def test_vector_geometry_matrix_keeps_source_and_takeoffs_in_one_space(self):
        for native_rotation, user_rotation, flip_x, flip_y in PAGE_ORIENTATIONS:
            with (
                self.subTest(
                    native_rotation=native_rotation,
                    user_rotation=user_rotation,
                    flip_x=flip_x,
                    flip_y=flip_y,
                ),
                tempfile.TemporaryDirectory() as temp_dir,
            ):
                source_path = Path(temp_dir) / "geometry-source.pdf"
                output_path = Path(temp_dir) / "geometry-export.pdf"
                _pdf_geometry_support__write_pdf(
                    source_path,
                    400.0,
                    300.0,
                    origin=(10.0, 20.0),
                    crop_box=(20.0, 30.0, 390.0, 310.0),
                    rotation=native_rotation,
                    inherited=True,
                    content=COLORED_BLOCKS_CONTENT,
                )
                page = self._page(source_path, stored_width=999.0, stored_height=888.0)
                page.rotation = user_rotation
                page.flip_x = flip_x
                page.flip_y = flip_y
                takeoff = Takeoff(
                    uid="matrix-takeoff",
                    condition_uid="condition",
                    page_uid=page.uid,
                    position=[
                        40.0,
                        50.0,
                        140.0,
                        50.0,
                        140.0,
                        120.0,
                        40.0,
                        120.0,
                    ],
                )
                line = BidAnnotation(
                    uid="matrix-line",
                    annotation_type="line",
                    page_uid=page.uid,
                    position=[60.0, 70.0, 180.0, 130.0],
                    color="#884422",
                    width=2.0,
                )
                condition = Condition(
                    uid="condition",
                    name="Area",
                    condition_type=Condition.TYPE_AREA,
                )
                # Ink coordinates are already Page-space x/y pairs. An odd
                # position has one leading annotation-rotation metadata value.
                ink_positions = [
                    [0.0, *takeoff.position],
                    [math.pi / 2, *takeoff.position],
                    list(takeoff.position),
                    [0.0, 50.0, 140.0, 50.0, 140.0, 120.0],
                ]
                inks = [
                    BidAnnotation(
                        uid=f"matrix-ink-{index}",
                        annotation_type="ink",
                        page_uid=page.uid,
                        position=list(position),
                        color="#884422",
                        width=2.0,
                    )
                    for index, position in enumerate(ink_positions)
                ]
                exporter = self._exporter()
                page_info = exporter._build_page_info(page)
                result = exporter.export(
                    [
                        PageExportData(
                            page,
                            [takeoff],
                            {condition.uid: condition},
                        )
                    ],
                    str(output_path),
                    "condition",
                    False,
                    AnnotationCaptionSettingsDto(False, ()),
                    PdfElevationCallouts(enabled=False),
                    inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
                    bid_annotations=[line, *inks],
                )
                self.assertTrue(result.success, result.error_message)
                output_geometry = ost_pdf_writer.PDFWriter().get_page_geometries(
                    str(output_path)
                )[0]
                self.assertEqual(output_geometry.rotation, 0)
                self.assertEqual(output_geometry.user_unit, 1.0)
                self.assertEqual(
                    tuple(output_geometry.visible_box),
                    (
                        0.0,
                        0.0,
                        page_info["export_width"],
                        page_info["export_height"],
                    ),
                )
                pdf_text = output_path.read_bytes().decode("latin-1", errors="ignore")
                polygon = _pdf_geometry_support__annotation_blocks(pdf_text, "Polygon")[
                    0
                ]
                actual_vertices = _pdf_geometry_support__array_values(
                    polygon, "Vertices"
                )
                expected_vertices = self._canonical_pdf_points(
                    takeoff.position,
                    page_info["width"],
                    page_info["height"],
                    user_rotation,
                    flip_x,
                    flip_y,
                )
                self.assertEqual(actual_vertices, expected_vertices)
                ink_blocks = _pdf_geometry_support__annotation_blocks(pdf_text, "Ink")
                self.assertEqual(len(ink_blocks), len(inks))
                for ink, block, original in zip(
                    inks, ink_blocks, ink_positions, strict=False
                ):
                    coordinates = original[1:] if len(original) % 2 else original
                    expected_ink = self._canonical_pdf_points(
                        coordinates,
                        page_info["width"],
                        page_info["height"],
                        user_rotation,
                        flip_x,
                        flip_y,
                    )
                    stroke = re.search(r"/InkList\s*\[\s*\[([^\]]*)\]", block)
                    self.assertIsNotNone(stroke)
                    self.assertEqual(
                        [float(value) for value in stroke.group(1).split()],
                        expected_ink,
                    )
                    appearance = _pdf_geometry_support__appearance_stream(
                        _pdf_geometry_support__appearance_block(pdf_text, block)
                    )
                    drawn_points = re.findall(
                        r"([-\d.]+)\s+([-\d.]+)\s+[ml]\b", appearance
                    )
                    self.assertEqual(
                        [float(value) for point in drawn_points for value in point],
                        expected_ink,
                    )
                    self.assertIn("2 w", appearance)
                    self.assertEqual(
                        _pdf_geometry_support__array_values(block, "C"),
                        [0.533333, 0.266667, 0.133333],
                    )
                    self.assertEqual(ink.position, original)
                line_block = _pdf_geometry_support__annotation_blocks(pdf_text, "Line")[
                    0
                ]
                self.assertEqual(
                    _pdf_geometry_support__array_values(line_block, "L"),
                    self._canonical_pdf_points(
                        line.position,
                        page_info["width"],
                        page_info["height"],
                        user_rotation,
                        flip_x,
                        flip_y,
                    ),
                )
                renderer = PageRenderer()
                try:
                    source_image = renderer.render(str(source_path), 0, 0.25, 0)
                    output_image = renderer.render(str(output_path), 0, 0.25, 0)
                finally:
                    renderer.close()
                self.assertIsNotNone(source_image)
                self.assertIsNotNone(output_image)
                self.assertEqual(len(set(self._corner_colors(source_image))), 4)
                expected_image = self._oriented_image(
                    source_image, user_rotation, flip_x=flip_x, flip_y=flip_y
                )
                self.assertEqual(
                    self._corner_colors(output_image),
                    self._corner_colors(expected_image),
                )

    def test_exported_drawing_keeps_its_position_and_size_in_every_orientation(self):
        for native_rotation, user_rotation, flip_x, flip_y in PAGE_ORIENTATIONS:
            with (
                self.subTest(
                    native_rotation=native_rotation,
                    user_rotation=user_rotation,
                    flip_x=flip_x,
                    flip_y=flip_y,
                ),
                tempfile.TemporaryDirectory() as temp_dir,
            ):
                source_path = Path(temp_dir) / "source.pdf"
                output_path = Path(temp_dir) / "export.pdf"
                _pdf_geometry_support__write_pdf(
                    source_path,
                    400.0,
                    300.0,
                    origin=(10.0, 20.0),
                    crop_box=(20.0, 30.0, 390.0, 310.0),
                    rotation=native_rotation,
                    inherited=True,
                    content=COLORED_BLOCKS_CONTENT,
                )
                page = self._page(source_path, stored_width=999.0, stored_height=888.0)
                page.rotation = user_rotation
                page.flip_x = flip_x
                page.flip_y = flip_y
                self._export_page(PageExportData(page), output_path)
                renderer = PageRenderer()
                try:
                    source_image = renderer.render(str(source_path), 0, 1.0, 0)
                    output_image = renderer.render(str(output_path), 0, 1.0, 0)
                finally:
                    renderer.close()
                expected = self._block_bounds(
                    self._oriented_image(
                        source_image, user_rotation, flip_x=flip_x, flip_y=flip_y
                    )
                )
                actual = self._block_bounds(output_image)
                for color, bounds in expected.items():
                    for actual_edge, expected_edge in zip(
                        actual[color], bounds, strict=True
                    ):
                        self.assertAlmostEqual(
                            actual_edge, expected_edge, delta=1, msg=color
                        )

    def test_a_page_without_a_stored_size_is_exported_as_the_plan_shows_it(self):
        outline = [200.0, 50.0, 260.0, 50.0, 260.0, 90.0, 200.0, 90.0]
        condition = Condition(
            uid="condition", name="Area", condition_type=Condition.TYPE_AREA
        )
        cache = PageCache()
        plan = PageLoadStrategyService(cache)
        for native_rotation, rotation, flip_x, flip_y in PAGE_ORIENTATIONS:
            with (
                self.subTest(
                    native_rotation=native_rotation,
                    rotation=rotation,
                    flip_x=flip_x,
                    flip_y=flip_y,
                ),
                tempfile.TemporaryDirectory() as temp_dir,
            ):
                source_path = Path(temp_dir) / "source.pdf"
                output_path = Path(temp_dir) / "export.pdf"
                _pdf_geometry_support__write_pdf(
                    source_path,
                    400.0,
                    300.0,
                    rotation=native_rotation,
                    content=COLORED_BLOCKS_CONTENT,
                )
                page = self._page(source_path, stored_width=0.0, stored_height=0.0)
                page.rotation = rotation
                page.flip_x = flip_x
                page.flip_y = flip_y
                shown = plan.determine_load_strategy(page)
                cache.clear()
                size = (shown.pdf_width_pts, shown.pdf_height_pts)
                takeoff = Takeoff(
                    uid="1",
                    condition_uid=condition.uid,
                    page_uid=page.uid,
                    position=list(outline),
                )
                self._export_page(
                    PageExportData(page, [takeoff], {condition.uid: condition}),
                    output_path,
                )
                polygon = _pdf_geometry_support__annotation_blocks(
                    output_path.read_bytes().decode("latin-1"), "Polygon"
                )[0]
                self.assertEqual(
                    _pdf_geometry_support__array_values(polygon, "Vertices"),
                    self._canonical_pdf_points(
                        outline, *size, rotation, flip_x, flip_y
                    ),
                )
                geometry = ost_pdf_writer.PDFWriter().get_page_geometries(
                    str(output_path)
                )[0]
                turned = size[::-1] if rotation in (90, 270) else size
                self.assertEqual(tuple(geometry.visible_box), (0.0, 0.0, *turned))

    def test_a_scan_of_another_shape_lies_under_its_marks_and_overlay_like_the_plan(
        self,
    ):
        left, top, right, bottom = _SCAN_MARK
        outline = [200.0, 50.0, 260.0, 50.0, 260.0, 90.0, 200.0, 90.0]
        condition = Condition(
            uid="condition", name="Area", condition_type=Condition.TYPE_AREA
        )
        for scan_height, show_mode, rotation, flip_x, flip_y in product(
            (330, 270),
            (SHOW_ORIGINAL, SHOW_BOTH, SHOW_OVERLAY),
            (0, 90, 180, 270),
            (False, True),
            (False, True),
        ):
            with (
                self.subTest(
                    scan_height=scan_height,
                    show_mode=show_mode,
                    rotation=rotation,
                    flip_x=flip_x,
                    flip_y=flip_y,
                ),
                tempfile.TemporaryDirectory() as temp_dir,
            ):
                scan_path = Path(temp_dir) / "scan.tif"
                overlay_path = Path(temp_dir) / "overlay.pdf"
                output_path = Path(temp_dir) / "export.pdf"
                self._write_scan(scan_path, scan_height)
                _pdf_geometry_support__write_pdf(
                    overlay_path,
                    _SCAN_WIDTH,
                    300,
                    content=b"0 g %d %d %d %d re f"
                    % (left, 300 - bottom, right - left, bottom - top),
                )
                page = self._page(scan_path, stored_width=400.0, stored_height=300.0)
                page.overlay_image_path = str(overlay_path)
                page.overlay_rect = (0.0, 0.0, 400.0, 300.0)
                page.image_show_mode = show_mode
                page.rotation = rotation
                page.flip_x = flip_x
                page.flip_y = flip_y
                takeoff = Takeoff(
                    uid="1",
                    condition_uid=condition.uid,
                    page_uid=page.uid,
                    position=list(outline),
                )
                self._export_page(
                    PageExportData(page, [takeoff], {condition.uid: condition}),
                    output_path,
                )
                height = 300 if show_mode == SHOW_OVERLAY else scan_height
                size = (_SCAN_WIDTH, height)
                if rotation in (90, 270):
                    size = size[::-1]
                geometry = ost_pdf_writer.PDFWriter().get_page_geometries(
                    str(output_path)
                )[0]
                self.assertEqual(tuple(geometry.visible_box), (0.0, 0.0, *size))
                turned = (_SCAN_WIDTH, height, rotation, flip_x, flip_y)
                polygon = _pdf_geometry_support__annotation_blocks(
                    output_path.read_bytes().decode("latin-1"), "Polygon"
                )[0]
                self.assertEqual(
                    _pdf_geometry_support__array_values(polygon, "Vertices"),
                    self._canonical_pdf_points(outline, *turned),
                )
                x1, y1, x2, y2 = self._canonical_pdf_points(_SCAN_MARK, *turned)
                expected = (
                    min(x1, x2),
                    size[1] - max(y1, y2),
                    max(x1, x2),
                    size[1] - min(y1, y2),
                )
                renderer = PageRenderer()
                try:
                    image = renderer.render(str(output_path), 0, 1.0, 0)
                finally:
                    renderer.close()
                for actual_edge, expected_edge in zip(
                    self._black_bounds(image), expected, strict=True
                ):
                    self.assertAlmostEqual(actual_edge, expected_edge, delta=1)

    def test_a_scan_almost_as_large_as_a_paper_size_keeps_its_place(self):
        for stored, pixels in (
            ((595.0, 842.0), (1190, 1678)),
            ((612.0, 792.0), (1224, 1578)),
            ((1224.0, 792.0), (2448, 1590)),
        ):
            with (
                self.subTest(stored=stored),
                tempfile.TemporaryDirectory() as temp_dir,
            ):
                scan_path = Path(temp_dir) / "scan.tif"
                output_path = Path(temp_dir) / "export.pdf"
                width, height = pixels
                image = QImage(width, height, QImage.Format.Format_RGB32)
                image.fill(Qt.GlobalColor.white)
                painter = QPainter(image)
                painter.fillRect(100, height - 40, 200, 40, Qt.GlobalColor.black)
                painter.end()
                self.assertTrue(image.save(str(scan_path)))
                page = self._page(
                    scan_path, stored_width=stored[0], stored_height=stored[1]
                )
                self._export_page(PageExportData(page), output_path)
                renderer = PageRenderer()
                try:
                    exported = renderer.render(str(output_path), 0, 2.0, 0)
                finally:
                    renderer.close()
                self.assertEqual((exported.width(), exported.height()), pixels)
                for actual, expected in zip(
                    self._black_bounds(exported),
                    (100, height - 40, 300, height),
                    strict=True,
                ):
                    self.assertAlmostEqual(actual, expected, delta=1)

    @staticmethod
    def _write_scan(path, height):
        image = QImage(
            _SCAN_WIDTH * _SCAN_PIXELS_PER_POINT,
            height * _SCAN_PIXELS_PER_POINT,
            QImage.Format.Format_RGB32,
        )
        image.fill(Qt.GlobalColor.white)
        painter = QPainter(image)
        left, top, right, bottom = (
            edge * _SCAN_PIXELS_PER_POINT for edge in _SCAN_MARK
        )
        painter.fillRect(left, top, right - left, bottom - top, Qt.GlobalColor.black)
        painter.end()
        if not image.save(str(path)):
            raise _scan_not_written(path)

    def _black_bounds(self, image) -> tuple[int, int, int, int]:
        opaque = image.convertToFormat(QImage.Format.Format_RGB32)
        pixels = memoryview(opaque.constBits()).cast("B").cast("I").tolist()
        points = [
            divmod(index, opaque.width())[::-1]
            for index, pixel in enumerate(pixels)
            if not pixel & _NOT_BLACK_BITS
        ]
        self.assertTrue(points, "no black mark")
        xs, ys = zip(*points, strict=True)
        return min(xs), min(ys), max(xs) + 1, max(ys) + 1

    def test_marks_are_stacked_source_highlights_takeoffs_then_annotations(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            source_path = Path(temp_dir) / "source.pdf"
            output_path = Path(temp_dir) / "export.pdf"
            _pdf_geometry_support__write_pdf(
                source_path, 600.0, 800.0, source_line_annotation=True
            )
            page = self._page(source_path, stored_width=600.0, stored_height=800.0)
            takeoff = Takeoff(
                uid="1",
                condition_uid="condition",
                page_uid=page.uid,
                position=[40.0, 50.0, 240.0, 50.0, 240.0, 220.0, 40.0, 220.0],
            )
            condition = Condition(
                uid="condition", name="Area", condition_type=Condition.TYPE_AREA
            )
            annotations = [
                BidAnnotation(
                    uid=annotation_type,
                    annotation_type=annotation_type,
                    page_uid=page.uid,
                    position=[60.0, 70.0, 180.0, 130.0],
                    color="#0000ff",
                    width=2.0,
                )
                for annotation_type in ("line", "rect", "ink", "highlight")
            ]
            self._export_page(
                PageExportData(page, [takeoff], {condition.uid: condition}),
                output_path,
                annotations,
            )
            pdf_text = output_path.read_bytes().decode("latin-1", errors="ignore")
        subtypes = self._page_mark_subtypes(pdf_text)
        self.assertEqual(subtypes[:3], ["Line", "Highlight", "Polygon"])
        self.assertCountEqual(subtypes[3:], ["Line", "Square", "Ink"])

    def _export_page(self, page_data, output_path, annotations=()):
        result = self._exporter().export(
            [page_data],
            str(output_path),
            "condition",
            False,
            AnnotationCaptionSettingsDto(False, ()),
            PdfElevationCallouts(enabled=False),
            inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
            bid_annotations=list(annotations),
        )
        self.assertTrue(result.success, result.error_message)

    def _page_mark_subtypes(self, pdf_text) -> list[str]:
        references = re.search(r"/Annots\s*\[([^\]]*)\]", pdf_text)
        self.assertIsNotNone(references)
        subtypes = []
        for number in re.findall(r"(\d+) 0 R", references.group(1)):
            mark = re.search(
                rf"^{number} 0 obj\b(.*?)\bendobj", pdf_text, re.DOTALL | re.MULTILINE
            )
            self.assertIsNotNone(mark)
            subtypes.append(re.search(r"/Subtype\s*/(\w+)", mark.group(1)).group(1))
        return subtypes

    @staticmethod
    def _oriented_image(image, rotation, *, flip_x=False, flip_y=False) -> QImage:
        transform = QTransform()
        transform.translate(image.width() / 2, image.height() / 2)
        transform.rotate(-rotation)
        transform.scale(-1 if flip_x else 1, -1 if flip_y else 1)
        transform.translate(-image.width() / 2, -image.height() / 2)
        return image.transformed(transform, Qt.TransformationMode.FastTransformation)

    def _block_bounds(self, image) -> dict[str, tuple[int, int, int, int]]:
        opaque = image.convertToFormat(QImage.Format.Format_RGB32)
        pixels = memoryview(opaque.constBits()).cast("B").cast("I").tolist()
        width = opaque.width()
        rows = [pixels[start : start + width] for start in range(0, len(pixels), width)]
        columns = list(zip(*rows, strict=True))
        bounds = {}
        for name, color in BLOCK_COLORS.items():
            ys = [y for y, row in enumerate(rows) if color in row]
            xs = [x for x, column in enumerate(columns) if color in column]
            self.assertTrue(xs and ys, f"{name} block is missing")
            bounds[name] = (xs[0], ys[0], xs[-1], ys[-1])
        return bounds

    def test_an_inherited_user_unit_is_kept_on_the_exported_page(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            source_path = Path(temp_dir) / "inherited-user-unit.pdf"
            output_path = Path(temp_dir) / "export.pdf"
            _pdf_geometry_support__write_pdf(
                source_path,
                400.0,
                300.0,
                origin=(10.0, 20.0),
                crop_box=(20.0, 30.0, 390.0, 310.0),
                rotation=90,
                user_unit=2.0,
                inherited=True,
                content=COLORED_BLOCKS_CONTENT,
            )
            page = self._page(source_path, stored_width=3024.0, stored_height=2160.0)
            page.rotation = 90
            exporter = self._exporter()
            page_info = exporter._build_page_info(page)
            result = exporter.export(
                [PageExportData(page)],
                str(output_path),
                "condition",
                False,
                AnnotationCaptionSettingsDto(False, ()),
                PdfElevationCallouts(enabled=False),
                inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
            )
            self.assertTrue(result.success, result.error_message)
            output_geometry = ost_pdf_writer.PDFWriter().get_page_geometries(
                str(output_path)
            )[0]
            renderer = PageRenderer()
            try:
                source_image = renderer.render(str(source_path), 0, 0.25, 0)
                output_image = renderer.render(str(output_path), 0, 0.25, 0)
            finally:
                renderer.close()
            expected_image = self._oriented_image(source_image, 90)
        self.assertEqual((page_info["width"], page_info["height"]), (280.0, 370.0))
        self.assertEqual(
            (page_info["export_width"], page_info["export_height"]),
            (370.0, 280.0),
        )
        self.assertEqual(tuple(output_geometry.visible_box), (0.0, 0.0, 370.0, 280.0))
        self.assertEqual(output_geometry.user_unit, 2.0)
        self.assertEqual(len(set(self._corner_colors(source_image))), 4)
        self.assertEqual(
            self._corner_colors(output_image), self._corner_colors(expected_image)
        )

    def test_marks_on_a_user_unit_page_match_the_same_page_without_one(self):
        marks, geometries, images = [], [], []
        annotations = [
            BidAnnotation(
                uid=annotation_type,
                annotation_type=annotation_type,
                page_uid="page",
                position=position,
                color="#0000ff",
                width=3.0,
                properties={"Text": "Note", "FontSize": 14},
            )
            for annotation_type, position in (
                ("arrow", [30.0, 40.0, 200.0, 90.0]),
                ("rect", [60.0, 100.0, 180.0, 160.0]),
                ("dimension", [40.0, 260.0, 340.0, 260.0]),
                ("text", [200.0, 200.0, 120.0, 40.0]),
                ("ink", [0.0, 210.0, 20.0, 300.0, 60.0]),
                ("highlight", [220.0, 110.0, 330.0, 150.0]),
            )
        ]
        for user_unit in (1.0, 2.0):
            with tempfile.TemporaryDirectory() as temp_dir:
                source_path = Path(temp_dir) / "source.pdf"
                output_path = Path(temp_dir) / "export.pdf"
                _pdf_geometry_support__write_pdf(
                    source_path,
                    400.0,
                    320.0,
                    user_unit=user_unit,
                    content=COLORED_BLOCKS_CONTENT,
                )
                page = self._page(source_path, stored_width=400.0, stored_height=320.0)
                page.rotation = 90
                condition = Condition(
                    uid="condition", name="Area", condition_type=Condition.TYPE_AREA
                )
                takeoff = Takeoff(
                    uid="1",
                    condition_uid="condition",
                    page_uid=page.uid,
                    position=[20.0, 10.0, 100.0, 10.0, 100.0, 90.0, 20.0, 90.0],
                )
                self._export_page(
                    PageExportData(page, [takeoff], {condition.uid: condition}),
                    output_path,
                    annotations,
                )
                pdf_text = output_path.read_bytes().decode("latin-1", errors="ignore")
                geometries.append(
                    ost_pdf_writer.PDFWriter().get_page_geometries(str(output_path))[0]
                )
                renderer = PageRenderer()
                try:
                    images.append(renderer.render(str(output_path), 0, 1.0, 0))
                finally:
                    renderer.close()
            blocks = [
                block
                for subtype in (
                    "Polygon",
                    "Line",
                    "Square",
                    "FreeText",
                    "Ink",
                    "Highlight",
                )
                for block in _pdf_geometry_support__annotation_blocks(pdf_text, subtype)
            ]
            self.assertEqual(len(blocks), 7)
            marks.append(
                [
                    (
                        _pdf_geometry_support__array_values(block, "Rect"),
                        self._drawing(pdf_text, block),
                    )
                    for block in blocks
                ]
            )
        self.assertEqual(marks[0], marks[1])
        self.assertEqual(images[0], images[1])
        self.assertEqual([item.user_unit for item in geometries], [1.0, 2.0])
        for geometry in geometries:
            self.assertEqual(tuple(geometry.visible_box), (0.0, 0.0, 320.0, 400.0))

    def test_marks_with_an_invalid_position_are_left_out_with_a_warning(self):
        def annotation(uid, annotation_type="line", **changes):
            values = {
                "position": [60.0, 70.0, 180.0, 130.0],
                "color": "#0000ff",
                "width": 2.0,
                "page_uid": "page",
                **changes,
            }
            return BidAnnotation(uid=uid, annotation_type=annotation_type, **values)

        def takeoff(uid, position, condition_uid="condition"):
            return Takeoff(
                uid=uid,
                condition_uid=condition_uid,
                page_uid="page",
                position=position,
            )

        nan_line = [60.0, math.nan, 180.0, 130.0]
        area = [40.0, 50.0, 240.0, 50.0, 240.0, 220.0, 40.0, 220.0]
        conditions = {
            uid: Condition(
                uid=uid,
                name="Area",
                condition_type=Condition.TYPE_AREA,
                layer_visible=uid == "condition",
            )
            for uid in ("condition", "hidden")
        }
        one = PDF_EXPORTER_MESSAGE_ONE_TAKEOFF_OR_ANNOTATION_ON_PAGE_WAS_LEFT_OUT
        several = PDF_EXPORTER_MESSAGE_TAKEOFFS_OR_ANNOTATIONS_ON_PAGE_WERE_LEFT_OUT
        kinds = (
            "arrow",
            "rect",
            "line",
            "dimension",
            "oval",
            "polygon",
            "cloud",
            "ink",
            "text",
            "highlight",
        )
        cases = (
            ("nothing invalid", [], [], ()),
            ("takeoff", [takeoff("bad", [math.nan, *area[1:]])], [], ("bad",)),
            (
                "infinite takeoff",
                [takeoff("bad", [*area[:-1], math.inf])],
                [],
                ("bad",),
            ),
            (
                "too large for a page",
                [],
                [annotation("bad", position=[60.0, 70.0, 1.0e308, 130.0])],
                ("bad",),
            ),
            (
                "takeoff too large for a page",
                [takeoff("bad", [40.0, 50.0, 1.0e308, 50.0, 1.0e308, 220.0])],
                [],
                ("bad",),
            ),
            ("width", [], [annotation("bad", width=math.nan)], ("bad",)),
            (
                "font size",
                [],
                [annotation("bad", "text", properties={"FontSize": math.inf})],
                ("bad",),
            ),
            (
                "every kind",
                [],
                [
                    annotation(
                        kind,
                        kind,
                        position=(
                            [*nan_line, 180.0, 90.0]
                            if kind in ("polygon", "cloud")
                            else nan_line
                        ),
                    )
                    for kind in kinds
                ],
                kinds,
            ),
            (
                "not exported anyway",
                [takeoff("hidden", [math.nan, *area[1:]], "hidden")],
                [
                    annotation("other page", position=nan_line, page_uid="other"),
                    annotation("hidden", position=nan_line, visible=False),
                    annotation("named view", "namedview", position=nan_line),
                ],
                (),
            ),
        )
        logger_name = "ost_visualizer.presentation.visualization.exporters.pdf_exporter"
        for name, takeoffs, annotations, left_out in cases:
            with (
                self.subTest(case=name),
                tempfile.TemporaryDirectory() as temp_dir,
            ):
                source_path = Path(temp_dir) / "source.pdf"
                output_path = Path(temp_dir) / "export.pdf"
                _pdf_geometry_support__write_pdf(source_path, 600.0, 800.0)
                page = self._page(source_path, stored_width=600.0, stored_height=800.0)
                page.scale_factor1, page.scale_factor2 = 2.0, 72.0
                with self.assertLogs(logger_name, "WARNING") as logs:
                    logging.getLogger(logger_name).warning("start")
                    result = self._exporter().export(
                        [
                            PageExportData(
                                page, [takeoff("ok", area), *takeoffs], conditions
                            )
                        ],
                        str(output_path),
                        "condition",
                        False,
                        AnnotationCaptionSettingsDto(False, ()),
                        PdfElevationCallouts(enabled=False),
                        inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
                        bid_annotations=[annotation("ok"), *annotations],
                    )
                self.assertTrue(result.success, result.error_message)
                expected = ()
                if len(left_out) == 1:
                    expected = (one.format(page_name="A1"),)
                elif left_out:
                    expected = (
                        several.format(mark_count=len(left_out), page_name="A1"),
                    )
                self.assertEqual(result.warnings, expected)
                self.assertEqual(
                    [record.getMessage() for record in logs.records[1:]],
                    [
                        (
                            "PDF export left out marks with an invalid position or "
                            f"size on page page: {', '.join(left_out)}"
                        )
                    ]
                    if left_out
                    else [],
                )
                pdf_text = output_path.read_bytes().decode("latin-1", errors="ignore")
                self.assertEqual(
                    self._page_mark_subtypes(pdf_text), ["Polygon", "Line"]
                )

    def test_only_an_invalid_size_the_drawing_needs_leaves_a_takeoff_out(self):
        linear, area, count, attachment = (
            Condition.TYPE_LINEAR,
            Condition.TYPE_AREA,
            Condition.TYPE_COUNT,
            Condition.TYPE_ATTACHMENT,
        )
        needed_depth, unused_depth = ("depth",), ()
        shape_rows = [
            (condition_type, shape, ("width", "rotation", *extra, *depth))
            for condition_type, extra in (
                (count, ("display_size",)),
                (attachment, ()),
            )
            for shape, depth in (
                (shapes.RECTANGLE, needed_depth),
                (shapes.TRIANGLE, needed_depth),
                (shapes.ELLIPSE, needed_depth),
                (shapes.SQUARE, unused_depth),
                (shapes.CIRCLE, unused_depth),
                (shapes.RHOMBUS, unused_depth),
                (shapes.HEXAGON, unused_depth),
                (shapes.OCTAGON, unused_depth),
            )
            if condition_type == count or shape in (shapes.RECTANGLE, shapes.SQUARE)
        ]
        good = {
            "thickness": 4.0,
            "height": 5.0,
            "width": 6.0,
            "depth": 7.0,
            "rise": 1.0,
            "run": 12.0,
            "display_size": 100.0,
            "rotation": 0.25,
        }
        message = PDF_EXPORTER_MESSAGE_ONE_TAKEOFF_OR_ANNOTATION_ON_PAGE_WAS_LEFT_OUT
        for condition_type, shape, needed in (
            (linear, shapes.SQUARE, ("thickness",)),
            (area, shapes.SQUARE, ()),
            *shape_rows,
        ):
            valid = {
                captions: self._export_one_takeoff(
                    condition_type, shape, good, captions
                )
                for captions in (False, True)
            }
            for captions, (result, pdf_text) in valid.items():
                self.assertEqual(result.warnings, ())
                self.assertEqual("/FreeText" in pdf_text, captions)
            for field, value, captions in product(
                good,
                (math.nan, math.inf, _SIZE_WITH_AN_INFINITE_AREA),
                (False, True),
            ):
                if field not in needed and value == _SIZE_WITH_AN_INFINITE_AREA:
                    continue
                with self.subTest(
                    condition_type=condition_type,
                    shape=shape,
                    field=field,
                    value=value,
                    captions=captions,
                ):
                    result, pdf_text = self._export_one_takeoff(
                        condition_type, shape, {**good, field: value}, captions
                    )
                    outlines = re.findall(r"/Vertices \[[^\]]*\]", pdf_text)
                    self.assertNotRegex(pdf_text, r"\b(?:nan|inf)\b")
                    if field in needed:
                        self.assertEqual(
                            result.warnings, (message.format(page_name="A1"),)
                        )
                        self.assertEqual(outlines, [])
                    else:
                        self.assertEqual(result.warnings, ())
                        self.assertEqual(len(outlines), 1)
                        self.assertEqual(
                            outlines,
                            re.findall(r"/Vertices \[[^\]]*\]", valid[captions][1]),
                        )

    def _export_one_takeoff(self, condition_type, shape, sizes, captions):
        sizes = dict(sizes)
        takeoff = Takeoff(
            uid="1",
            condition_uid="condition",
            page_uid="page",
            position={
                Condition.TYPE_LINEAR: [60.0, 70.0, 180.0, 130.0],
                Condition.TYPE_AREA: [40.0, 50.0, 240.0, 50.0, 240.0, 220.0],
            }.get(condition_type, [60.0, 70.0]),
            rotation=sizes.pop("rotation"),
        )
        condition = Condition(
            uid="condition",
            name="Mark @B 10'",
            condition_type=condition_type,
            shape=shape,
            **sizes,
        )
        uom_service = UOMDomainService()
        exporter = PDFExporter(
            OSTCoordinateSystem(),
            ColorService(),
            TakeoffDomainService(),
            uom_service,
            AnnotationCaptionResolver(uom_service),
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            output_path = Path(temp_dir) / "export.pdf"
            result = exporter.export(
                [
                    PageExportData(
                        self._blank_page(), [takeoff], {"condition": condition}
                    )
                ],
                str(output_path),
                Config.DISPLAY_MODE_ORIGINAL,
                False,
                AnnotationCaptionSettingsDto(captions, tuple(AnnotationCaptionId)),
                PdfElevationCallouts(enabled=captions),
                inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
            )
            self.assertTrue(result.success, result.error_message)
            return result, output_path.read_bytes().decode("latin-1", errors="ignore")

    def test_marks_on_a_page_without_a_usable_scale_are_left_out_with_a_warning(self):
        condition = Condition(
            uid="condition", name="Area", condition_type=Condition.TYPE_AREA
        )
        takeoff = Takeoff(
            uid="1",
            condition_uid="condition",
            page_uid="page",
            position=[40.0, 50.0, 240.0, 50.0, 240.0, 220.0],
        )
        dimension = BidAnnotation(
            uid="dimension",
            annotation_type="dimension",
            page_uid="page",
            position=[60.0, 70.0, 180.0, 130.0],
            color="#0000ff",
            width=2.0,
        )
        message = PDF_EXPORTER_MESSAGE_TAKEOFFS_OR_ANNOTATIONS_ON_PAGE_WERE_LEFT_OUT
        for scale_factor1, scale_factor2 in (
            (1.0, -12.0),
            (-1.0, 12.0),
            (math.nan, 12.0),
            (1.0, math.nan),
            (math.inf, 12.0),
            (1.0, math.inf),
            (1.0, 1.0e-310),
        ):
            page = self._blank_page()
            page.scale_factor1, page.scale_factor2 = scale_factor1, scale_factor2
            for takeoffs, annotations, warnings in (
                ([], [], ()),
                (
                    [takeoff],
                    [dimension],
                    (message.format(mark_count=2, page_name="A1"),),
                ),
            ):
                with (
                    self.subTest(
                        scale=(scale_factor1, scale_factor2), marks=len(takeoffs)
                    ),
                    tempfile.TemporaryDirectory() as temp_dir,
                ):
                    output_path = Path(temp_dir) / "export.pdf"
                    result = self._exporter().export(
                        [PageExportData(page, takeoffs, {"condition": condition})],
                        str(output_path),
                        "condition",
                        False,
                        AnnotationCaptionSettingsDto(False, ()),
                        PdfElevationCallouts(enabled=False),
                        inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
                        bid_annotations=annotations,
                    )
                    self.assertTrue(result.success, result.error_message)
                    self.assertEqual(result.warnings, warnings)
                    self.assertNotIn(b"/Subtype /Polygon", output_path.read_bytes())
                    self.assertNotIn(b"/Subtype /Line", output_path.read_bytes())

    @staticmethod
    def _blank_page():
        return Page(
            uid="page",
            name="A1",
            width_pts=_PAGE_WIDTH,
            height_pts=_PAGE_HEIGHT,
            scale_factor1=1.0,
            scale_factor2=72.0,
        )

    @staticmethod
    def _canonical_pdf_points(
        position, width, height, rotation, flip_x, flip_y
    ) -> list[float]:
        output_height = width if rotation in (90, 270) else height
        result = []
        for point_x, point_y in zip(position[::2], position[1::2], strict=False):
            x, y = point_x, point_y
            if flip_x:
                x = width - x
            if flip_y:
                y = height - y
            if rotation == _QUARTER_TURN_DEGREES:
                x, y = y, width - x
            elif rotation == _HALF_TURN_DEGREES:
                x, y = width - x, height - y
            elif rotation == _THREE_QUARTER_TURN_DEGREES:
                x, y = height - y, x
            result.extend((x, output_height - y))
        return result

    @staticmethod
    def _corner_colors(image) -> list[tuple[int, int, int]]:
        colors = []
        for x_fraction, y_fraction in ((0.1, 0.1), (0.9, 0.1), (0.1, 0.9), (0.9, 0.9)):
            x = min(image.width() - 1, int(image.width() * x_fraction))
            y = min(image.height() - 1, int(image.height() * y_fraction))
            colors.append(image.pixelColor(x, y).getRgb()[:3])
        return colors

    @staticmethod
    def _magenta_bounds(image) -> tuple[int, int, int, int]:
        points = []
        for y in range(image.height()):
            for x in range(image.width()):
                color = image.pixelColor(x, y)
                if (
                    color.red() > _MAGENTA_CHANNEL_MIN
                    and color.blue() > _MAGENTA_CHANNEL_MIN
                    and color.green() < _MAGENTA_GREEN_MAX
                ):
                    points.append((x, y))
        if not points:
            raise _expected_a_visible_magenta_source_annotation()
        return (
            min(x for x, _y in points),
            min(y for _x, y in points),
            max(x for x, _y in points),
            max(y for _x, y in points),
        )


class PagesWithoutAStoredSizeTests(unittest.TestCase):
    """The menu command with the real exporter; only the dialogs are replaced."""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.output = self.root / "export.pdf"
        self.drawing = self.root / "drawing.pdf"
        _pdf_geometry_support__write_pdf(self.drawing, 400.0, 300.0)

    def _export(self, *pages):
        by_uid = {page.uid: page for page in pages}
        bid = SimpleNamespace(name="Bid")
        handler = export_handler.ExportHandler(
            None,
            config_model=SimpleNamespace(snapshot=Config),
            export_service=None,
            summary_csv_export_service=None,
            project_data_service=SimpleNamespace(
                get_current_bid_ref=lambda: BidRef("bid.mdb", "1"),
                get_current_bid=lambda: bid,
                get_page=by_uid.get,
                get_unread_tables=frozenset,
                get_bid_conditions=dict,
                get_page_takeoffs=lambda _uid: [],
                get_all_annotations=list,
                get_page_area_selections=dict,
            ),
            pdf_exporter=NativePdfExportGeometryTests._exporter(),
            ost_exporter=None,
            osp_exporter=None,
            database_reader=None,
            deferred_persistence_manager=SimpleNamespace(flush=lambda: True),
        )
        shown = []

        def tell(_window, *texts, **_details):
            shown.append(texts)

        def dialog(_filename, run, **_options):
            return SimpleNamespace(
                exec=lambda: None, result=run(), error=None, cleanup=lambda: None
            )

        with (
            patch.object(
                export_handler.QtWidgets.QFileDialog,
                "getSaveFileName",
                return_value=(str(self.output), ""),
            ),
            patch.multiple(
                export_handler,
                ProgressDialog=dialog,
                delete_later_if_valid=lambda _dialog: None,
                isValid=lambda _window: True,
                show_info=tell,
                show_warning=tell,
                show_error=tell,
            ),
        ):
            handler.export_as_pdf(list(by_uid))
        return shown

    def _page(self, name, size, drawing=None) -> Page:
        return Page(
            uid=name,
            name=name,
            width_pts=size[0],
            height_pts=size[1],
            image_path=str(drawing) if drawing else None,
        )

    def test_pages_without_a_size_stop_the_export_and_are_named(self):
        pages = (
            self._page("A1", (400.0, 300.0), self.drawing),
            self._page("A2", (0.0, 300.0)),
            self._page("A3", (400.0, 0.0), self.root / "scan.tif"),
            self._page("A4", (0.0, 0.0), self.drawing),
        )
        message = PDF_EXPORTER_MESSAGE_PAGES_HAVE_NO_VALID_SIZE.format(
            page_names="A2, A3"
        )
        for old in (None, b"older file"):
            with self.subTest(old=old):
                if old:
                    self.output.write_bytes(old)
                self.assertEqual(
                    self._export(*pages), [(EXPORT_HANDLER_TITLE_EXPORT_ERROR, message)]
                )
                self.assertEqual(self.output.exists(), old is not None)
                if old:
                    self.assertEqual(self.output.read_bytes(), old)

    def test_a_pdf_drawing_gives_the_missing_size_and_the_page_is_counted(self):
        shown = self._export(
            self._page("A1", (600.0, 200.0)),
            self._page("A2", (0.0, 0.0), self.drawing),
            self._page("A3", (0.0, 300.0), self.drawing),
        )
        self.assertEqual(
            shown,
            [
                (
                    EXPORT_HANDLER_TITLE_EXPORT_COMPLETE,
                    f"Successfully exported 3 pages to {self.output}",
                )
            ],
        )
        self.assertEqual(
            [
                tuple(geometry.visible_box)[2:]
                for geometry in ost_pdf_writer.PDFWriter().get_page_geometries(
                    str(self.output)
                )
            ],
            [(600.0, 200.0), (400.0, 300.0), (400.0, 300.0)],
        )


class MarkTextOnTurnedPagesTests(unittest.TestCase):
    ORIENTATIONS = tuple(product((0, 90, 180, 270), (False, True), (False, True)))

    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QApplication([])

    def _export(self, orientation=(0, False, False), **marks) -> str:
        rotation, flip_x, flip_y = orientation
        page = Page(
            uid="page",
            name="A1",
            width_pts=_PAGE_WIDTH,
            height_pts=_PAGE_HEIGHT,
            scale_factor1=1.0,
            scale_factor2=72.0,
            rotation=rotation,
            flip_x=flip_x,
            flip_y=flip_y,
        )
        uom_service = UOMDomainService()
        exporter = PDFExporter(
            OSTCoordinateSystem(),
            ColorService(),
            TakeoffDomainService(),
            uom_service,
            AnnotationCaptionResolver(uom_service),
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            output_path = Path(temp_dir) / "export.pdf"
            result = exporter.export(
                [
                    PageExportData(
                        page, marks.get("takeoffs", []), marks.get("conditions", {})
                    )
                ],
                str(output_path),
                Config.DISPLAY_MODE_ORIGINAL,
                False,
                AnnotationCaptionSettingsDto(True, (AnnotationCaptionId.AREA,)),
                PdfElevationCallouts(enabled=False),
                inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
                bid_annotations=marks.get("annotations", []),
            )
            self.assertEqual((result.success, result.warnings), (True, ()))
            if "render" in marks:
                renderer = PageRenderer()
                try:
                    marks["render"].append(renderer.render(str(output_path), 0, 1.0, 0))
                finally:
                    renderer.close()
            return output_path.read_bytes().decode("latin-1", errors="ignore")

    @staticmethod
    def _on_page(orientation, x, y) -> tuple[float, float]:
        rotation, flip_x, flip_y = orientation
        across, down = x - _PAGE_WIDTH / 2.0, y - _PAGE_HEIGHT / 2.0
        across = -across if flip_x else across
        down = -down if flip_y else down
        for _quarter_turn in range(rotation // 90):
            across, down = down, -across
        width, height = _PAGE_WIDTH, _PAGE_HEIGHT
        if rotation in (90, 270):
            width, height = height, width
        return width / 2.0 + across, height / 2.0 - down

    def _direction(self, orientation, x, y) -> tuple[float, float]:
        start = self._on_page(orientation, 0.0, 0.0)
        end = self._on_page(orientation, x, y)
        return end[0] - start[0], end[1] - start[1]

    def _drawn(self, pdf_text, subtype) -> tuple[str, str]:
        (block,) = _pdf_geometry_support__annotation_blocks(pdf_text, subtype)
        return block, _pdf_geometry_support__appearance_stream(
            _pdf_geometry_support__appearance_block(pdf_text, block)
        )

    @staticmethod
    def _text_matrices(stream) -> list[tuple[float, ...]]:
        return [
            tuple(float(value) for value in match.split())
            for match in re.findall(r"((?:-?[\d.]+ ){6})Tm", stream)
        ]

    def _assert_close(self, actual, expected, delta=0.002):
        for got, want in zip(actual, expected, strict=True):
            self.assertAlmostEqual(got, want, delta=delta, msg=(actual, expected))

    def _area(self, position, *cutouts, attachments=(), **changes):
        conditions = {
            "area": Condition(
                uid="area",
                name="Slab",
                condition_type=Condition.TYPE_AREA,
                display_dimension=True,
                uom1=1,
                calc_type1=1,
            ),
            "attachment": Condition(
                uid="attachment",
                name="Drain",
                condition_type=Condition.TYPE_ATTACHMENT,
                width=5.0,
                depth=5.0,
            ),
        }
        area = Takeoff(
            uid="1", condition_uid="area", page_uid="page", position=position, **changes
        )
        children = [
            Takeoff(
                uid=str(index),
                condition_uid=condition_uid,
                page_uid="page",
                position=child,
                parent_uid="1",
            )
            for index, (condition_uid, child) in enumerate(
                [
                    *(("area", cutout) for cutout in cutouts),
                    *(("attachment", attachment) for attachment in attachments),
                ],
                start=2,
            )
        ]
        return {"takeoffs": [area, *children], "conditions": conditions}

    @staticmethod
    def _box(left, top, right, bottom) -> list[float]:
        return [left, top, right, top, right, bottom, left, bottom]

    def _caption_center(self, pdf_text) -> tuple[float, float]:
        stream = next(
            _pdf_geometry_support__appearance_stream(
                _pdf_geometry_support__appearance_block(pdf_text, block)
            )
            for block in _pdf_geometry_support__annotation_blocks(pdf_text, "Polygon")
            if " sf)" in block
        )
        ((*turn, x, y),) = self._text_matrices(stream)
        self.assertEqual(turn, [1.0, 0.0, 0.0, 1.0])
        text = re.search(r"\(([^)]*)\) Tj", stream).group(1)
        return x + len(text) * 12.0 / 4.0, y + 12.0 / 2.0

    def test_area_captions_stay_upright_on_the_visible_part_in_every_orientation(self):
        marks = self._area(
            self._box(100.0, 200.0, 200.0, 300.0),
            self._box(160.0, 220.0, 190.0, 280.0),
        )
        center_x = 100.0 + (10000.0 * 50.0 - 1800.0 * 75.0) / 8200.0
        for orientation in self.ORIENTATIONS:
            with self.subTest(orientation=orientation):
                self._assert_close(
                    self._caption_center(self._export(orientation, **marks)),
                    self._on_page(orientation, center_x, 250.0),
                )

    def test_area_captions_sit_where_the_plan_puts_its_label(self):
        square = self._box(100.0, 200.0, 200.0, 300.0)
        u_shape = [100, 200, 140, 200, 140, 260, 260, 260, 260, 200, 300, 200]
        u_shape = [float(value) for value in (*u_shape, 300, 300, 100, 300)]
        for name, marks in (
            ("a frame", (square, self._box(110.0, 205.0, 180.0, 290.0))),
            (
                "two cutouts",
                (
                    square,
                    self._box(120.0, 210.0, 190.0, 240.0),
                    self._box(130.0, 230.0, 170.0, 295.0),
                ),
            ),
            (
                "a cutout across the edge",
                (square, self._box(150.0, 180.0, 260.0, 260.0)),
            ),
            (
                "a triangular cutout",
                (square, [120.0, 220.0, 190.0, 220.0, 190.0, 290.0]),
            ),
            ("a bent outline", (u_shape, self._box(110.0, 210.0, 120.0, 230.0))),
        ):
            data = self._area(*marks)
            label = self._plan_label_center(data)
            for orientation in self.ORIENTATIONS:
                with self.subTest(shape=name, orientation=orientation):
                    self._assert_close(
                        self._caption_center(self._export(orientation, **data)),
                        self._on_page(orientation, *label),
                    )

    def _plan_label_center(self, data) -> tuple[float, float]:
        items = dict(
            TakeoffRenderer(
                OSTCoordinateSystem(), ColorService()
            ).create_all_path_items(
                data["takeoffs"],
                data["conditions"],
                {"area": ColorWithOpacity("#ff0000", 0.5)},
                page_info={
                    "scale_factor1": 1.0,
                    "scale_factor2": 72.0,
                    "view_scale": INTERACTIVE_PDF_RENDER_SCALE,
                },
                inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
            )
        )["1"]
        (label,) = (item for item in items if isinstance(item, QGraphicsTextItem))
        center = label.mapToScene(label.boundingRect().center())
        return (
            center.x() / INTERACTIVE_PDF_RENDER_SCALE,
            center.y() / INTERACTIVE_PDF_RENDER_SCALE,
        )

    def test_captions_without_a_cutout_stay_on_the_middle_of_the_outline(self):
        corner = [100.0, 200.0, 300.0, 200.0, 100.0, 320.0]
        for name, marks in (
            ("alone", self._area(corner)),
            ("with an attachment", self._area(corner, attachments=[[120.0, 220.0]])),
            (
                "with an unusable cutout",
                self._area(corner, [110.0, 210.0, 150.0, 210.0]),
            ),
            (
                "with an uneven cutout",
                self._area(corner, [110.0, 210.0, 150.0, 210.0, 110.0, 250.0, 9.0]),
            ),
            (
                "with an uneven outline",
                self._area([*corner, 9.0], [110.0, 210.0, 150.0, 210.0, 110.0, 250.0]),
            ),
        ):
            for orientation in self.ORIENTATIONS:
                with self.subTest(area=name, orientation=orientation):
                    self._assert_close(
                        self._caption_center(self._export(orientation, **marks)),
                        self._on_page(orientation, 200.0, 260.0),
                    )

    def test_a_completely_cut_out_area_does_not_stop_the_export(self):
        square = self._box(100.0, 200.0, 200.0, 300.0)
        pdf_text = self._export(**self._area(square, square))
        (block,) = _pdf_geometry_support__annotation_blocks(pdf_text, "Polygon")
        self.assertIn("/Contents (0.00 sf)", block)

    def test_a_negative_area_shows_a_minus_sign_in_its_caption(self):
        square = self._box(100.0, 200.0, 220.0, 320.0)
        for is_negative, text in ((False, "(100.00 sf)"), (True, "(-100.00 sf)")):
            with self.subTest(is_negative=is_negative):
                block, stream = self._drawn(
                    self._export(**self._area(square, is_negative=is_negative)),
                    "Polygon",
                )
                self.assertIn(f"{text} Tj", stream)
                self.assertIn(f"/Contents {text}", block)

    def _dimension(self, line) -> BidAnnotation:
        return BidAnnotation(
            uid="dimension",
            annotation_type="dimension",
            page_uid="page",
            position=list(line),
            color="#0000ff",
            width=2.0,
            properties={"FontSize": 20.0},
        )

    def test_dimension_labels_follow_the_drawing_but_are_never_upside_down(self):
        directions = (
            *((200.0, 0.0), (-200.0, 0.0), (0.0, 200.0), (0.0, -200.0)),
            *((200.0, 80.0), (-200.0, 80.0), (200.0, -80.0), (-200.0, -80.0)),
        )
        for (across, down), orientation in product(directions, self.ORIENTATIONS):
            with self.subTest(direction=(across, down), orientation=orientation):
                line = (300.0, 400.0, 300.0 + across, 400.0 + down)
                item = create_dimension_text_item(
                    {
                        **dict(zip(("x1", "y1", "x2", "y2"), line, strict=True)),
                        "label": "16' - 8\"",
                    },
                    "#ff0000",
                    OSTCoordinateSystem(),
                    DIMENSION_FONT_SIZE_ADJUSTMENT,
                )
                plan_center = item.mapToScene(item.transformOriginPoint())
                middle = (line[0] + across / 2.0, line[1] + down / 2.0)
                side = self._direction(
                    orientation,
                    plan_center.x() - middle[0],
                    plan_center.y() - middle[1],
                )
                block, stream = self._drawn(
                    self._export(orientation, annotations=[self._dimension(line)]),
                    "Line",
                )
                self.assertIn(" RG 0 0 1 rg 2 w ", stream)
                ((cos, sin, slant, rise, x, y),) = self._text_matrices(stream)
                self._assert_close((slant, rise), (-sin, cos), 1e-5)
                text = re.search(r"\(((?:\\.|[^\\)])*)\) Tj", stream).group(1)
                half_width = len(text.replace("\\", "")) * 20.0 * 0.55 / 2.0
                label_center = (
                    x + cos * half_width - sin * 20.0 * 0.35,
                    y + sin * half_width + cos * 20.0 * 0.35,
                )
                page_middle = self._on_page(orientation, *middle)
                distance = 7.0 / math.hypot(*side)
                self._assert_close(
                    label_center,
                    (
                        page_middle[0] + side[0] * distance,
                        page_middle[1] + side[1] * distance,
                    ),
                    0.01,
                )
                run, climb = self._direction(orientation, across, down)
                length = math.hypot(run, climb)
                if run < 0.0:
                    run, climb = -run, -climb
                self._assert_close((cos, sin), (run / length, climb / length), 1e-5)
                left, bottom, right, top = _pdf_geometry_support__array_values(
                    block, "Rect"
                )
                for end in (-half_width, half_width):
                    self.assertTrue(left < label_center[0] + cos * end < right)
                    self.assertTrue(bottom < label_center[1] + sin * end < top)

    @staticmethod
    def _note(rotation=None, align=0) -> BidAnnotation:
        return BidAnnotation(
            uid="note",
            annotation_type="text",
            page_uid="page",
            position=[250.0, 300.0, 160.0, 60.0]
            + ([] if rotation is None else [rotation]),
            color="#000000",
            properties={"Text": "Note LLLL", "FontSize": 20, "TextAlign": align},
        )

    def test_text_notes_turn_with_the_drawing_and_are_never_mirrored(self):
        for degrees, orientation in product((None, 0, 30, 90), self.ORIENTATIONS):
            with self.subTest(degrees=degrees, orientation=orientation):
                angle = math.radians(degrees or 0)
                along = (math.cos(angle), math.sin(angle))
                up = self._direction(orientation, along[1], -along[0])
                right = (up[1], -up[0])
                center = self._on_page(orientation, 250.0, 300.0)
                note = self._note(None if degrees is None else angle)
                block, stream = self._drawn(
                    self._export(orientation, annotations=[note]), "FreeText"
                )
                box = re.match(
                    r"q ((?:\S+ ){6})cm ((?:\S+ ){4})re W n ", stream
                ).groups()
                a, b, c, d, e, f = (float(value) for value in box[0].split())
                left, bottom, width, height = (float(value) for value in box[1].split())
                self._assert_close((a, b, c, d), (*right, *up), 1e-5)
                self._assert_close((width, height), (160.0, 60.0))

                def placed(x, y, turn=(a, b, c, d, e, f)):
                    return (
                        turn[0] * x + turn[2] * y + turn[4],
                        turn[1] * x + turn[3] * y + turn[5],
                    )

                self._assert_close(
                    placed(left + 80.0, bottom + 30.0), center, delta=0.01
                )
                ((*letters, x, y),) = self._text_matrices(stream)
                self.assertEqual(letters, [1.0, 0.0, 0.0, 1.0])
                self._assert_close(
                    placed(x, y),
                    (
                        center[0] - right[0] * 77.0 + up[0] * 7.0,
                        center[1] - right[1] * 77.0 + up[1] * 7.0,
                    ),
                    delta=0.01,
                )
                half_width = 80.0 * abs(right[0]) + 30.0 * abs(up[0])
                half_height = 80.0 * abs(right[1]) + 30.0 * abs(up[1])
                bounds = (
                    center[0] - half_width,
                    center[1] - half_height,
                    center[0] + half_width,
                    center[1] + half_height,
                )
                self._assert_close(
                    _pdf_geometry_support__array_values(block, "Rect"), bounds, 0.01
                )
                turns = re.findall(r"/Rotate (\S+)", block)
                quarter_turns = {(0, 1): ["90"], (-1, 0): ["180"], (0, -1): ["270"]}
                self.assertEqual(
                    turns,
                    quarter_turns.get((round(right[0], 6), round(right[1], 6)), []),
                )

    def test_a_turned_note_is_drawn_like_the_turned_picture_of_the_note(self):
        for align, (rotation, is_flipped) in product(
            (0, 1, 2), product((0, 90, 180, 270), (False, True))
        ):
            with self.subTest(align=align, rotation=rotation, is_flipped=is_flipped):
                images = []
                note = self._note(align=align)
                self._export(annotations=[note], render=images)
                self._export(
                    (rotation, is_flipped, is_flipped),
                    annotations=[note],
                    render=images,
                )
                upright, turned = images
                turn = QTransform().rotate(-rotation + 180 * is_flipped)
                self._assert_close(
                    self._ink_bounds(turned),
                    self._ink_bounds(upright.transformed(turn)),
                    delta=1,
                )

    def _ink_bounds(self, image) -> tuple[int, int, int, int]:
        gray = image.convertToFormat(QImage.Format.Format_Grayscale8)
        stride = gray.bytesPerLine()
        pixels = bytes(gray.constBits())
        rows = [
            pixels[start : start + gray.width()]
            for start in range(0, stride * gray.height(), stride)
        ]
        ys = [y for y, row in enumerate(rows) if min(row) < _INK_LEVEL]
        self.assertTrue(ys, "nothing was drawn")
        inked = [row for row in rows if min(row) < _INK_LEVEL]
        xs = [
            x
            for x, column in enumerate(zip(*inked, strict=True))
            if min(column) < _INK_LEVEL
        ]
        return xs[0], ys[0], xs[-1], ys[-1]
