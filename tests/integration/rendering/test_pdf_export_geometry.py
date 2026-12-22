import math
import re
import tempfile
import unittest
from itertools import product
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QTransform

from ost_visualizer.application.dtos.annotation_caption_dto import (
    AnnotationCaptionSettingsDto,
)
from ost_visualizer.application.dtos.page_export_data_dto import PageExportData
from ost_visualizer.application.interfaces.i_pdf_exporter import PdfElevationCallouts
from ost_visualizer.domain.entities.annotation import BidAnnotation
from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.entities.config import Config
from ost_visualizer.domain.entities.page import Page
from ost_visualizer.domain.entities.takeoff import Takeoff
from ost_visualizer.domain.services.coordinate_transformation_service import (
    OSTCoordinateSystem,
)
from ost_visualizer.presentation.utils.page_info_builder import build_page_info
from ost_visualizer.presentation.visualization.exporters import ost_pdf_writer
from ost_visualizer.presentation.visualization.exporters.pdf_exporter import PDFExporter
from ost_visualizer.presentation.visualization.pdf.renderers.annotation_renderer import (
    calculate_annotation_geometry,
    canonical_highlight_quads,
)
from ost_visualizer.presentation.visualization.pdf.renderers.page_renderer import (
    PageRenderer,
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


def _expected_a_visible_magenta_source_annotation() -> AssertionError:
    return AssertionError("Expected a visible magenta source annotation")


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
                transform = QTransform()
                transform.translate(source_image.width() / 2, source_image.height() / 2)
                transform.rotate(-user_rotation)
                transform.scale(-1 if flip_x else 1, -1 if flip_y else 1)
                transform.translate(
                    -source_image.width() / 2, -source_image.height() / 2
                )
                expected_image = source_image.transformed(
                    transform, Qt.TransformationMode.FastTransformation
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

    def test_source_annotation_geometry_applies_user_unit_once(self):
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
                [100.0, 640.0, 280.0, 340.0],
            )
            self.assertEqual(
                _pdf_geometry_support__array_values(source_line[0], "Border"),
                [0.0, 0.0, 16.0],
            )
            for key, expected in (("W", 16.0), ("LL", 20.0), ("LLE", 10.0)):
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
        content = (
            b"q\n"
            b"1 0 0 rg 20 30 80 80 re f\n"
            b"0 1 0 rg 310 30 80 80 re f\n"
            b"0 0 1 rg 20 230 80 80 re f\n"
            b"0 0 0 rg 310 230 80 80 re f\n"
            b"Q"
        )
        cases = product(
            (0, 90, 180, 270),
            (0, 90, 180, 270),
            (False, True),
            (False, True),
        )
        for native_rotation, user_rotation, flip_x, flip_y in cases:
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
                    content=content,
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
                transform = QTransform()
                transform.translate(source_image.width() / 2, source_image.height() / 2)
                transform.rotate(-user_rotation)
                transform.scale(-1 if flip_x else 1, -1 if flip_y else 1)
                transform.translate(
                    -source_image.width() / 2, -source_image.height() / 2
                )
                expected_image = source_image.transformed(
                    transform, Qt.TransformationMode.FastTransformation
                )
                self.assertEqual(
                    self._corner_colors(output_image),
                    self._corner_colors(expected_image),
                )

    def test_inherited_user_unit_scales_canonical_page_once(self):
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
                content=(
                    b"q\n"
                    b"1 0 0 rg 20 30 80 80 re f\n"
                    b"0 1 0 rg 310 30 80 80 re f\n"
                    b"0 0 1 rg 20 230 80 80 re f\n"
                    b"0 0 0 rg 310 230 80 80 re f\n"
                    b"Q"
                ),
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
            transform = QTransform()
            transform.translate(source_image.width() / 2, source_image.height() / 2)
            transform.rotate(-90)
            transform.translate(-source_image.width() / 2, -source_image.height() / 2)
            expected_image = source_image.transformed(
                transform, Qt.TransformationMode.FastTransformation
            )
        self.assertEqual((page_info["width"], page_info["height"]), (560.0, 740.0))
        self.assertEqual(
            (page_info["export_width"], page_info["export_height"]),
            (740.0, 560.0),
        )
        self.assertEqual(tuple(output_geometry.visible_box), (0.0, 0.0, 740.0, 560.0))
        self.assertEqual(output_geometry.user_unit, 1.0)
        self.assertEqual(len(set(self._corner_colors(source_image))), 4)
        self.assertEqual(
            self._corner_colors(output_image), self._corner_colors(expected_image)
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
