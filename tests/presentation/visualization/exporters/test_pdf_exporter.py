import logging
import math
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar
from unittest import mock
from unittest.mock import patch

from PySide6.QtGui import QColor, QImage

from ost_visualizer.application.dtos.annotation_caption_dto import (
    AnnotationCaptionSettingsDto,
)
from ost_visualizer.application.dtos.color_dtos import ColorWithOpacity
from ost_visualizer.application.dtos.export_dto import ExportErrorCode
from ost_visualizer.application.dtos.page_export_data_dto import (
    PageExportData,
    PageExportData as PageExportDto,
)
from ost_visualizer.application.interfaces.i_pdf_exporter import PdfElevationCallouts
from ost_visualizer.application.render_quality import (
    INTERACTIVE_PDF_RENDER_SCALE,
    RASTER_NATIVE_RENDER_SCALE,
)
from ost_visualizer.application.services.annotation_caption_resolver import (
    AnnotationCaptionResolver,
)
from ost_visualizer.domain.entities import shape as shapes
from ost_visualizer.domain.entities.annotation import (
    ANNOTATION_TYPE_ARROW,
    ANNOTATION_TYPE_CLOUD,
    ANNOTATION_TYPE_DIMENSION,
    ANNOTATION_TYPE_HIGHLIGHT,
    ANNOTATION_TYPE_INK,
    ANNOTATION_TYPE_LINE,
    ANNOTATION_TYPE_OVAL,
    ANNOTATION_TYPE_POLYGON,
    ANNOTATION_TYPE_RECT,
    ANNOTATION_TYPE_TEXT,
    BidAnnotation,
)
from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.entities.config import Config
from ost_visualizer.domain.entities.elevation_callout import (
    ElevationCalloutSettings,
)
from ost_visualizer.domain.entities.page import Page
from ost_visualizer.domain.entities.takeoff import Takeoff
from ost_visualizer.domain.services.coordinate_transformation_service import (
    OSTCoordinateSystem,
)
from ost_visualizer.domain.services.takeoff_service_impl import TakeoffDomainService
from ost_visualizer.domain.services.uom_service_impl import UOMDomainService
from ost_visualizer.presentation.texts import (
    EXPORT_HANDLER_MESSAGE_CANNOT_SAVE_OVER_A_SELECTED_BASE,
    PDF_EXPORTER_MESSAGE_PAGE_HAS_NO_VALID_SIZE,
    PDF_EXPORTER_MESSAGE_PAGES_HAVE_NO_VALID_SIZE,
    PDF_EXPORTER_MESSAGE_SOME_CHARACTERS_ON_PAGE_WERE_DRAWN_AS,
    PDF_EXPORTER_MESSAGE_THE_DRAWING_FILE_FOR_PAGE_IS_MISSING,
    PDF_EXPORTER_MESSAGE_THE_DRAWING_FOR_PAGE_HAS_NO_VISIBLE,
    PDF_EXPORTER_MESSAGE_THE_OVERLAY_FOR_PAGE_CANNOT_BE_OPENED,
    PDF_EXPORTER_MESSAGE_THE_OVERLAY_FOR_PAGE_HAS_NO_SIZE,
    PDF_EXPORTER_MESSAGE_THE_OVERLAY_FOR_PAGE_HAS_NO_VALID_SCALE,
    PDF_EXPORTER_MESSAGE_THE_OVERLAY_ON_PAGE_WAS_LEFT_OUT_NO_SCALE,
    PDF_EXPORTER_MESSAGE_THE_OVERLAY_ON_PAGE_WAS_LEFT_OUT_NO_SIZE,
    PDF_EXPORTER_MESSAGE_THE_OVERLAY_ON_PAGE_WAS_LEFT_OUT_STORED_ANGLE,
)
from ost_visualizer.presentation.utils.image_show_mode import (
    SHOW_BOTH,
    SHOW_ORIGINAL,
    SHOW_OVERLAY,
)
from ost_visualizer.presentation.utils.page_info_builder import build_page_info
from ost_visualizer.presentation.visualization.exporters import ost_pdf_writer
from ost_visualizer.presentation.visualization.exporters.pdf_exporter import (
    PDFExporter,
    _SourcePageUnavailable,
)
from ost_visualizer.presentation.visualization.pdf.renderers.annotation_renderer import (
    calculate_annotation_geometry,
)
from ost_visualizer.presentation.visualization.services.color_service import (
    ColorService,
)
from tests.domain.services.elevation_support import (
    _EXPECTED_PDF_CALLOUT_LINES as _elevation_support__EXPECTED_PDF_CALLOUT_LINES,
    _area_condition as _elevation_support__area_condition,
    _area_takeoff as _elevation_support__area_takeoff,
    _CapturingPdfWriter as _elevation_support__CapturingPdfWriter,
)
from tests.helpers.denied_folder import no_new_files
from tests.integration.rendering.pdf_geometry_support import (
    _ColorService as _pdf_geometry_support__ColorService,
    _TakeoffService as _pdf_geometry_support__TakeoffService,
    _UomService as _pdf_geometry_support__UomService,
    _write_pdf as _pdf_geometry_support__write_pdf,
)
from tests.presentation.visualization.exporters.oval_support import (
    _ColorService as _oval_support__ColorService,
    _oval_axis_points as _oval_support__oval_axis_points,
    _page_info as _oval_support__page_info,
    _rotated_oval_position as _oval_support__rotated_oval_position,
)
from tests.presentation.visualization.exporters.overlay_export_support import (
    _DISABLED_CAPTION_SETTINGS as _overlay_export_support__DISABLED_CAPTION_SETTINGS,
    _Clearable as _overlay_export_support__Clearable,
    _ExplodingPainter as _overlay_export_support__ExplodingPainter,
    _export_single_page as _overlay_export_support__export_single_page,
    _FailingClearable as _overlay_export_support__FailingClearable,
    _FakeWriter as _overlay_export_support__FakeWriter,
    _geometry as _overlay_export_support__geometry,
    _ImageCache as _overlay_export_support__ImageCache,
    _make_exporter as _overlay_export_support__make_exporter,
    _near as _overlay_export_support__near,
    _page as _overlay_export_support__page,
    _read_pdf_stream_text as _overlay_export_support__read_pdf_stream_text,
    _read_pdf_text as _overlay_export_support__read_pdf_text,
    _RecordingImageCache as _overlay_export_support__RecordingImageCache,
    _render_pdf_page as _overlay_export_support__render_pdf_page,
)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import (
    QApplication,
)

from ost_visualizer.domain.entities.annotation_caption import AnnotationCaptionId
from ost_visualizer.shared.texts import (
    EXPORT_SERVICE_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_EXPORT,
    EXPORT_SERVICE_MESSAGE_THE_FILE_COULD_NOT_BE_WRITTEN,
)
from tests.integration.annotations.dimension_support import (
    _ColorService as _dimension_support__ColorService,
    _page_info as _dimension_support__page_info,
)

_SHORT_HOLE_POINT_COUNT = 3
_FULL_CHANNEL = 255


os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _inactive_painter_must_not_draw() -> AssertionError:
    return AssertionError("an inactive painter must not draw")


def _inactive_painter_must_not_be_ended() -> AssertionError:
    return AssertionError("an inactive painter must not be ended")


def _writer_exploded() -> OSError:
    return OSError("writer exploded")


class PDFOverlayExportTests(unittest.TestCase):
    def test_pdf_export_rejects_missing_native_geometry_instead_of_using_stored_size(
        self,
    ):
        writer = _overlay_export_support__FakeWriter()
        writer.get_page_geometries = lambda _path: []
        exporter = _overlay_export_support__make_exporter(writer)
        with self.assertLogs(
            "ost_visualizer.presentation.visualization.exporters.pdf_exporter",
            level="ERROR",
        ):
            result = _overlay_export_support__export_single_page(
                exporter, _overlay_export_support__page()
            )
        self.assertFalse(result.success)
        self.assertEqual(
            result.error_message,
            (
                "The drawing file for page Page 1 is missing or no longer has that page. "
                "Check the page's drawing file, then try again."
            ),
        )
        self.assertEqual(result.error_code, ExportErrorCode.UNEXPECTED)
        self.assertEqual(writer.merge_calls, 0)

    def test_main_only_export_uses_main_pdf_source(self):
        writer = _overlay_export_support__FakeWriter()
        exporter = _overlay_export_support__make_exporter(writer)
        result = _overlay_export_support__export_single_page(
            exporter, _overlay_export_support__page()
        )
        self.assertTrue(result.success)
        exported_page = writer.pages[0]
        self.assertEqual(exported_page.source_pdf, "main.pdf")
        self.assertEqual(exported_page.page_index, 2)
        self.assertFalse(exported_page.is_blank)
        self.assertEqual(
            (exported_page.page_width, exported_page.page_height), (612.0, 792.0)
        )
        self.assertEqual(
            (exported_page.source_width, exported_page.source_height), (612.0, 792.0)
        )
        self.assertEqual(exported_page.rotation, 0)
        self.assertFalse(exported_page.flip_x)
        self.assertFalse(exported_page.flip_y)

    def test_overlay_only_pdf_export_uses_overlay_source_directly(self):
        writer = _overlay_export_support__FakeWriter()
        exporter = _overlay_export_support__make_exporter(writer)
        exporter._create_composite_background_pdf = (
            lambda _page, _page_info, _temp_dir: self.fail(
                "overlay-only export should not use comparison rendering"
            )
        )
        result = _overlay_export_support__export_single_page(
            exporter,
            _overlay_export_support__page(
                overlay_image_path="overlay.pdf", image_show_mode=SHOW_OVERLAY
            ),
        )
        self.assertTrue(result.success)
        exported_page = writer.pages[0]
        self.assertEqual(exported_page.source_pdf, "overlay.pdf")
        self.assertEqual(exported_page.page_index, 0)
        self.assertFalse(exported_page.is_blank)

    def test_overlay_only_pdf_export_uses_overlay_source_for_nearly_full_page_rect(
        self,
    ):
        writer = _overlay_export_support__FakeWriter()
        writer.get_page_geometries = lambda _path: (
            [_overlay_export_support__geometry((0.0, 0.0, 42.0 * 72.0, 30.0 * 72.0))]
            * 3
        )
        exporter = _overlay_export_support__make_exporter(writer)
        exporter._create_overlay_rect_background_pdf = (
            lambda _page, _page_info, _temp_dir: self.fail(
                "near full-page overlay-only export should not rasterize"
            )
        )
        result = _overlay_export_support__export_single_page(
            exporter,
            _overlay_export_support__page(
                overlay_image_path="overlay.pdf",
                image_show_mode=SHOW_OVERLAY,
                width_pts=42.0 * 72.0,
                height_pts=30.0 * 72.0,
                overlay_rect=(-1.103146, 0.0, 2686.161423, 1919.474692),
            ),
        )
        self.assertTrue(result.success)
        exported_page = writer.pages[0]
        self.assertEqual(exported_page.source_pdf, "overlay.pdf")
        self.assertEqual(exported_page.page_index, 0)

    def test_overlay_only_pdf_export_places_moved_overlay_rect_as_vector(self):
        writer = _overlay_export_support__FakeWriter()
        exporter = _overlay_export_support__make_exporter(writer)
        exporter._create_overlay_rect_background_pdf = lambda *_args: self.fail(
            "a PDF overlay must not be rasterized"
        )
        result = _overlay_export_support__export_single_page(
            exporter,
            _overlay_export_support__page(
                overlay_image_path="overlay.pdf",
                image_show_mode=SHOW_OVERLAY,
                overlay_rect=(64.0, 0.0, 544.0, 704.0),
            ),
        )
        self.assertTrue(result.success)
        exported_page = writer.pages[0]
        self.assertEqual(exported_page.source_pdf, "")
        self.assertEqual(exported_page.overlay_pdf, "overlay.pdf")
        self.assertEqual(
            (exported_page.overlay_width, exported_page.overlay_height),
            (612.0, 792.0),
        )
        for got, expected in zip(
            exported_page.overlay_matrix, (1.0, 0.0, 0.0, 1.0, 72.0, 0.0), strict=False
        ):
            self.assertAlmostEqual(got, expected)
        self.assertFalse(exported_page.tint_layers)
        self.assertEqual(exported_page.overlay_blend_mode, "Normal")
        self.assertFalse(exported_page.is_blank)

    def test_overlay_only_pdf_export_rasterizes_rotated_overlay_rect(self):
        writer = _overlay_export_support__FakeWriter()
        exporter = _overlay_export_support__make_exporter(writer)
        calls = []
        exporter._create_overlay_rect_background_pdf = (
            lambda page, _page_info, temp_dir: (
                calls.append(page.overlay_rotation)
                or os.path.join(temp_dir, "rotated-overlay.pdf")
            )
        )
        result = _overlay_export_support__export_single_page(
            exporter,
            _overlay_export_support__page(
                overlay_image_path="overlay.pdf",
                image_show_mode=SHOW_OVERLAY,
                overlay_rotation=0.01,
            ),
        )
        self.assertTrue(result.success)
        exported_page = writer.pages[0]
        self.assertEqual(calls, [0.01])
        self.assertTrue(exported_page.source_pdf.endswith("rotated-overlay.pdf"))
        self.assertEqual(exported_page.page_index, 0)
        self.assertFalse(exported_page.is_blank)

    def test_positioned_overlay_export_clips_to_page_size(self):
        writer = _overlay_export_support__FakeWriter()
        exporter = _overlay_export_support__make_exporter(writer)
        overlay = QImage(10, 10, QImage.Format.Format_ARGB32)
        overlay.fill(QColor(80, 80, 255).rgba())
        exporter._export_page_cache = _overlay_export_support__ImageCache(overlay)
        image = exporter._render_positioned_overlay_background(
            _overlay_export_support__page(
                overlay_image_path="overlay.pdf",
                image_show_mode=SHOW_OVERLAY,
                width_pts=72.0,
                height_pts=72.0,
                overlay_rect=(-32.0, -32.0, 64.0, 64.0),
            ),
            {"width": 72.0, "height": 72.0},
        )
        self.assertIsNotNone(image)
        expected_size = round(72 * INTERACTIVE_PDF_RENDER_SCALE)
        self.assertEqual(
            (image.width(), image.height()), (expected_size, expected_size)
        )
        # The overlay rectangle spans -36..36 pt on a 72 pt page, so it covers
        # exactly the top-left quadrant of the canvas; the rest stays white paper.
        half = expected_size // 2
        blue = QColor(80, 80, 255).name()
        white = QColor(255, 255, 255).name()
        for x, y in ((10, 10), (half - 10, half - 10), (10, half - 10)):
            self.assertEqual(image.pixelColor(x, y).name(), blue, (x, y))
        for x, y in (
            (half + 10, half + 10),
            (expected_size - 10, 10),
            (10, expected_size - 10),
            (expected_size - 10, expected_size - 10),
        ):
            self.assertEqual(image.pixelColor(x, y).name(), white, (x, y))

    def test_positioned_overlay_without_calibration_or_image_is_not_rendered(self):
        exporter = _overlay_export_support__make_exporter(
            _overlay_export_support__FakeWriter()
        )
        overlay = QImage(10, 10, QImage.Format.Format_ARGB32)
        overlay.fill(QColor(80, 80, 255).rgba())
        cache = _overlay_export_support__RecordingImageCache(overlay)
        exporter._export_page_cache = cache
        page_info = {"width": 72.0, "height": 72.0}
        self.assertIsNone(
            exporter._render_positioned_overlay_background(
                _overlay_export_support__page(
                    overlay_image_path="", overlay_rect=(0.0, 0.0, 64.0, 64.0)
                ),
                page_info,
            )
        )
        self.assertIsNone(
            exporter._render_positioned_overlay_background(
                _overlay_export_support__page(
                    overlay_image_path="overlay.pdf",
                    scale_factor1=0.0,
                    overlay_rect=(0.0, 0.0, 64.0, 64.0),
                ),
                page_info,
            )
        )
        self.assertEqual(cache.requests, [])
        cache.image = None
        self.assertIsNone(
            exporter._render_positioned_overlay_background(
                _overlay_export_support__page(
                    overlay_image_path="overlay.pdf",
                    width_pts=72.0,
                    height_pts=72.0,
                    overlay_rect=(0.0, 0.0, 64.0, 64.0),
                ),
                page_info,
            )
        )
        self.assertEqual(len(cache.requests), 1)

    def test_positioned_raster_overlay_loads_native_pixels(self):
        exporter = _overlay_export_support__make_exporter(
            _overlay_export_support__FakeWriter()
        )
        cache = _overlay_export_support__RecordingImageCache(
            QImage(10, 10, QImage.Format.Format_ARGB32)
        )
        exporter._export_page_cache = cache
        image = exporter._render_positioned_overlay_background(
            _overlay_export_support__page(
                overlay_image_path="overlay.tif",
                image_show_mode=SHOW_OVERLAY,
                width_pts=72.0,
                height_pts=72.0,
                overlay_rect=(0.0, 0.0, 64.0, 64.0),
            ),
            {"width": 72.0, "height": 72.0},
        )
        self.assertIsNotNone(image)
        self.assertEqual(
            cache.requests, [("overlay.tif", 0, RASTER_NATIVE_RENDER_SCALE, 0)]
        )
        expected_size = round(72 * INTERACTIVE_PDF_RENDER_SCALE)
        self.assertEqual(
            (image.width(), image.height()), (expected_size, expected_size)
        )

    def test_raster_source_background_loads_native_pixels(self):
        exporter = _overlay_export_support__make_exporter(
            _overlay_export_support__FakeWriter()
        )
        source = QImage(10, 7, QImage.Format.Format_ARGB32)
        cache = _overlay_export_support__RecordingImageCache(source)
        exporter._export_page_cache = cache
        written_images = []
        forwarded = []
        exporter._write_raster_background_pdf = lambda image, *args: (
            written_images.append(image) or forwarded.append(args) or "image.pdf"
        )
        result = exporter._create_image_source_background_pdf(
            "main.tif",
            0,
            {"width": 72.0, "height": 72.0},
            "unused",
            "image",
        )
        self.assertEqual(result, "image.pdf")
        self.assertEqual(
            cache.requests, [("main.tif", 0, RASTER_NATIVE_RENDER_SCALE, 0)]
        )
        self.assertEqual(len(written_images), 1)
        self.assertIs(written_images[0], source)
        self.assertEqual(
            forwarded, [({"width": 72.0, "height": 72.0}, "unused", "image")]
        )
        self.assertEqual(
            (written_images[0].width(), written_images[0].height()), (10, 7)
        )

    def test_raster_background_pixel_density_does_not_change_pdf_page_geometry(self):
        exporter = _overlay_export_support__make_exporter(
            _overlay_export_support__FakeWriter()
        )
        page_info = {"width": 72.0, "height": 36.0}
        with tempfile.TemporaryDirectory() as temp_dir:
            paths = []
            for width, height, prefix in ((16, 8, "native"), (32, 16, "upsampled")):
                image = QImage(width, height, QImage.Format.Format_ARGB32)
                image.fill(QColor(255, 0, 0))
                paths.append(
                    exporter._write_raster_background_pdf(
                        image, page_info, temp_dir, prefix
                    )
                )
            pdf_texts = [_overlay_export_support__read_pdf_text(path) for path in paths]
        for pdf_text in pdf_texts:
            self.assertIn("/MediaBox [0 0 72.000000 36.000000]", pdf_text)

    def test_composite_export_selects_scale_from_base_source_type(self):
        exporter = _overlay_export_support__make_exporter(
            _overlay_export_support__FakeWriter()
        )
        calls = []
        image = QImage(10, 10, QImage.Format.Format_ARGB32)
        exporter._export_composite_renderer = SimpleNamespace(
            render_composite=lambda _page, **kwargs: calls.append(kwargs) or image
        )
        exporter._write_raster_background_pdf = lambda *_args: "composite.pdf"
        for path, expected in (
            ("main.pdf", INTERACTIVE_PDF_RENDER_SCALE),
            ("main.tif", RASTER_NATIVE_RENDER_SCALE),
        ):
            with self.subTest(path=path):
                self.assertEqual(
                    exporter._create_composite_background_pdf(
                        _overlay_export_support__page(image_path=path),
                        {"width": 72.0, "height": 72.0},
                        "unused",
                    ),
                    "composite.pdf",
                )
                self.assertEqual(calls[-1]["render_scale"], expected)
                self.assertIsNone(calls[-1]["bid_ref"])
                self.assertEqual(calls[-1]["raster_rotation"], 0)

    def test_composite_export_renders_an_unrotated_unflipped_page(self):
        exporter = _overlay_export_support__make_exporter(
            _overlay_export_support__FakeWriter()
        )
        captured_pages = []
        exporter._export_composite_renderer = SimpleNamespace(
            render_composite=lambda page, **_kwargs: (
                captured_pages.append(page)
                or QImage(10, 10, QImage.Format.Format_ARGB32)
            )
        )
        exporter._write_raster_background_pdf = lambda *_args: "composite.pdf"
        page = _overlay_export_support__page(rotation=90, flip_x=True, flip_y=True)
        exporter._create_composite_background_pdf(
            page, {"width": 612.0, "height": 792.0}, "unused"
        )
        self.assertEqual(len(captured_pages), 1)
        rendered = captured_pages[0]
        self.assertEqual(
            (rendered.rotation, rendered.flip_x, rendered.flip_y), (0, False, False)
        )
        # User rotation and flips are applied once, by the native writer.
        self.assertEqual((page.rotation, page.flip_x, page.flip_y), (90, True, True))

    def test_composite_export_uses_native_page_geometry_not_stored_dimensions(self):
        exporter = _overlay_export_support__make_exporter(
            _overlay_export_support__FakeWriter()
        )
        image = QImage(20, 10, QImage.Format.Format_ARGB32)
        captured_pages = []
        exporter._export_composite_renderer = SimpleNamespace(
            render_composite=lambda page, **_kwargs: (
                captured_pages.append(page) or image
            )
        )
        exporter._write_raster_background_pdf = (
            lambda rendered, _page_info, _temp_dir, _prefix: (
                "composite.pdf" if rendered is image else None
            )
        )
        page = _overlay_export_support__page(
            width_pts=42.0 * 72.0, height_pts=30.0 * 72.0
        )
        result = exporter._create_composite_background_pdf(
            page,
            {"width": 36.0 * 72.0, "height": 24.0 * 72.0},
            "unused",
        )
        self.assertEqual(result, "composite.pdf")
        self.assertEqual(len(captured_pages), 1)
        self.assertEqual(captured_pages[0].width_pts, 36.0 * 72.0)
        self.assertEqual(captured_pages[0].height_pts, 24.0 * 72.0)
        self.assertEqual(page.width_pts, 42.0 * 72.0)
        self.assertEqual(page.height_pts, 30.0 * 72.0)

    def test_overlay_only_raster_export_uses_single_image_source_path(self):
        writer = _overlay_export_support__FakeWriter()
        exporter = _overlay_export_support__make_exporter(writer)
        calls = []
        exporter._create_image_source_background_pdf = (
            lambda source_path, page_index, _page_info, temp_dir, prefix: (
                calls.append((source_path, page_index, prefix))
                or os.path.join(temp_dir, "overlay-image.pdf")
            )
        )
        result = _overlay_export_support__export_single_page(
            exporter,
            _overlay_export_support__page(
                overlay_image_path="overlay.tif", image_show_mode=SHOW_OVERLAY
            ),
        )
        self.assertTrue(result.success)
        exported_page = writer.pages[0]
        self.assertEqual(calls, [("overlay.tif", 0, "overlay")])
        self.assertTrue(exported_page.source_pdf.endswith("overlay-image.pdf"))
        self.assertEqual(exported_page.page_index, 0)
        self.assertFalse(exported_page.is_blank)

    def test_overlay_only_raster_export_does_not_use_comparison_rendering(self):
        writer = _overlay_export_support__FakeWriter()
        exporter = _overlay_export_support__make_exporter(writer)
        exporter._create_composite_background_pdf = (
            lambda _page, _page_info, _temp_dir: self.fail(
                "overlay-only raster export should not use comparison rendering"
            )
        )
        exporter._create_image_source_background_pdf = (
            lambda _source_path, _page_index, _page_info, temp_dir, _prefix: (
                os.path.join(temp_dir, "overlay-image.pdf")
            )
        )
        result = _overlay_export_support__export_single_page(
            exporter,
            _overlay_export_support__page(
                overlay_image_path="overlay.tif", image_show_mode=SHOW_OVERLAY
            ),
        )
        self.assertTrue(result.success)

    def test_main_and_overlay_export_layers_both_sources_as_vector(self):
        writer = _overlay_export_support__FakeWriter()
        exporter = _overlay_export_support__make_exporter(writer)
        exporter._create_composite_background_pdf = lambda *_args: self.fail(
            "vector sources must not be rasterized"
        )
        result = _overlay_export_support__export_single_page(
            exporter,
            _overlay_export_support__page(
                overlay_image_path="overlay.pdf",
                image_show_mode=SHOW_BOTH,
                overlay_rect=(0.0, 0.0, 544.0, 704.0),
            ),
        )
        self.assertTrue(result.success)
        self.assertEqual(result.warnings, ())
        exported_page = writer.pages[0]
        self.assertEqual(
            (exported_page.source_pdf, exported_page.page_index), ("main.pdf", 2)
        )
        self.assertEqual(
            (exported_page.overlay_pdf, exported_page.overlay_page_index),
            ("overlay.pdf", 0),
        )
        self.assertTrue(exported_page.tint_layers)
        self.assertEqual(list(exported_page.base_tint_rgb), [255, 0, 0])
        self.assertEqual(list(exported_page.overlay_tint_rgb), [0, 0, 255])
        self.assertEqual(exported_page.overlay_blend_mode, "Darken")
        self.assertEqual(
            (exported_page.base_layer_name, exported_page.overlay_layer_name),
            ("Original", "Overlay"),
        )
        for got, expected in zip(
            exported_page.overlay_matrix, (1.0, 0.0, 0.0, 1.0, 0.0, 0.0), strict=False
        ):
            self.assertAlmostEqual(got, expected)
        self.assertFalse(exported_page.is_blank)

    def test_a_picture_base_drawing_becomes_its_own_pdf_under_the_overlay(self):
        writer = _overlay_export_support__FakeWriter()
        exporter = _overlay_export_support__make_exporter(writer)
        calls = []

        def make_pdf(image_path, page_index, _page_info, temp_dir, prefix):
            calls.append((image_path, page_index, prefix))
            return os.path.join(temp_dir, "base-image.pdf")

        exporter._create_image_source_background_pdf = make_pdf
        exporter._export_page_cache.get_page_size = lambda *_args: (612.0, 792.0)
        result = _overlay_export_support__export_single_page(
            exporter,
            _overlay_export_support__page(
                image_path="main.png",
                overlay_image_path="overlay.pdf",
                image_show_mode=SHOW_BOTH,
                overlay_rect=(0.0, 0.0, 544.0, 704.0),
            ),
        )
        self.assertTrue(result.success)
        exported_page = writer.pages[0]
        self.assertEqual(calls, [("main.png", 2, "image")])
        self.assertEqual(Path(exported_page.source_pdf).name, "base-image.pdf")
        self.assertEqual(exported_page.page_index, 0)
        self.assertTrue(exported_page.tint_layers)
        self.assertEqual(
            (exported_page.overlay_pdf, exported_page.overlay_page_index),
            ("overlay.pdf", 0),
        )

    def test_an_unreadable_picture_base_drawing_stops_the_export_with_a_plain_message(
        self,
    ):
        writer = _overlay_export_support__FakeWriter()
        exporter = _overlay_export_support__make_exporter(writer)
        exporter._create_image_source_background_pdf = lambda *_args: ""
        exporter._export_page_cache.get_page_size = lambda *_args: (0.0, 0.0)
        with self.assertLogs(
            "ost_visualizer.presentation.visualization.exporters.pdf_exporter",
            level="ERROR",
        ) as logs:
            result = _overlay_export_support__export_single_page(
                exporter,
                _overlay_export_support__page(
                    image_path="main.png",
                    overlay_image_path="overlay.pdf",
                    image_show_mode=SHOW_BOTH,
                    overlay_rect=(0.0, 0.0, 544.0, 704.0),
                ),
            )
        self.assertFalse(result.success)
        self.assertEqual(result.error_code, ExportErrorCode.UNEXPECTED)
        self.assertEqual(
            result.error_message,
            PDF_EXPORTER_MESSAGE_THE_DRAWING_FILE_FOR_PAGE_IS_MISSING.format(
                page_name="Page 1"
            ),
        )
        self.assertEqual(
            [record.getMessage() for record in logs.records],
            ["PDF export stopped: Base drawing could not be read: main.png"],
        )
        self.assertEqual(writer.pages, [])

    def test_the_message_names_the_page_or_its_number_when_it_has_no_name(self):
        for name, page_index, expected in (
            ("Ground floor", 2, "Ground floor"),
            ("", 0, "Page 1"),
            ("", 2, "Page 3"),
        ):
            with self.subTest(name=name, page_index=page_index):
                exporter = _overlay_export_support__make_exporter(
                    _overlay_export_support__FakeWriter()
                )
                exporter._export_page_cache = _overlay_export_support__ImageCache(None)
                with self.assertLogs(
                    "ost_visualizer.presentation.visualization.exporters.pdf_exporter",
                    level="ERROR",
                ):
                    result = _overlay_export_support__export_single_page(
                        exporter,
                        _overlay_export_support__page(
                            name=name,
                            page_index=page_index,
                            overlay_image_path="overlay.png",
                            image_show_mode=SHOW_BOTH,
                            overlay_rect=(0.0, 0.0, 544.0, 704.0),
                        ),
                    )
                self.assertEqual(
                    result.error_message,
                    PDF_EXPORTER_MESSAGE_THE_OVERLAY_FOR_PAGE_CANNOT_BE_OPENED.format(
                        page_name=expected
                    ),
                )

    def test_an_overlay_without_a_size_is_not_opened(self):
        for size in ((0.0, 0.0), (0.0, 704.0), (544.0, 0.0)):
            with self.subTest(size=size):
                writer = _overlay_export_support__FakeWriter()
                opened = []
                writer.get_page_geometries = lambda path, opened=opened: (
                    opened.append(path) or [_overlay_export_support__geometry()] * 3
                )
                result = _overlay_export_support__export_single_page(
                    _overlay_export_support__make_exporter(writer),
                    _overlay_export_support__page(
                        overlay_image_path="overlay.pdf",
                        image_show_mode=SHOW_BOTH,
                        overlay_rect=(0.0, 0.0, *size),
                    ),
                )
                self.assertTrue(result.success)
                self.assertEqual(set(opened), {"main.pdf"})
                self.assertEqual(
                    (writer.pages[0].source_pdf, writer.pages[0].overlay_pdf),
                    ("main.pdf", ""),
                )

    def test_an_overlay_is_sized_by_its_first_page(self):
        writer = _overlay_export_support__FakeWriter()
        writer.get_page_geometries = lambda path: [
            _overlay_export_support__geometry((0.0, 0.0, *size))
            for size in (
                ((400.0, 300.0), (300.0, 900.0))
                if path == "overlay.pdf"
                else ((612.0, 792.0),) * 3
            )
        ]
        result = _overlay_export_support__export_single_page(
            _overlay_export_support__make_exporter(writer),
            _overlay_export_support__page(
                overlay_image_path="overlay.pdf",
                image_show_mode=SHOW_BOTH,
                overlay_rect=(0.0, 0.0, 544.0, 704.0),
            ),
        )
        self.assertTrue(result.success)
        exported_page = writer.pages[0]
        self.assertEqual(exported_page.overlay_page_index, 0)
        self.assertEqual(
            (exported_page.overlay_width, exported_page.overlay_height), (400.0, 300.0)
        )

    def test_a_turned_overlay_page_is_sized_as_it_is_displayed(self):
        for rotation, size in (
            (0, (400.0, 300.0)),
            (90, (300.0, 400.0)),
            (180, (400.0, 300.0)),
            (270, (300.0, 400.0)),
        ):
            with self.subTest(rotation=rotation):
                writer = _overlay_export_support__FakeWriter()
                writer.get_page_geometries = lambda path, rotation=rotation: (
                    [
                        _overlay_export_support__geometry(
                            (0.0, 0.0, 400.0, 300.0), rotation=rotation
                        )
                    ]
                    if path == "overlay.pdf"
                    else [_overlay_export_support__geometry()] * 3
                )
                result = _overlay_export_support__export_single_page(
                    _overlay_export_support__make_exporter(writer),
                    _overlay_export_support__page(
                        overlay_image_path="overlay.pdf",
                        image_show_mode=SHOW_BOTH,
                        overlay_rect=(0.0, 0.0, 544.0, 704.0),
                    ),
                )
                self.assertTrue(result.success)
                self.assertEqual(
                    (writer.pages[0].overlay_width, writer.pages[0].overlay_height),
                    size,
                )

    def test_the_deskew_of_an_overlay_adds_to_its_rotation(self):
        def exported_matrix(rotation, deskew):
            writer = _overlay_export_support__FakeWriter()
            result = _overlay_export_support__export_single_page(
                _overlay_export_support__make_exporter(writer),
                _overlay_export_support__page(
                    overlay_image_path="overlay.pdf",
                    image_show_mode=SHOW_BOTH,
                    overlay_rect=(0.0, 0.0, 544.0, 704.0),
                    overlay_rotation=rotation,
                    deskew_rotation_overlay=deskew,
                ),
            )
            self.assertTrue(result.success)
            return list(writer.pages[0].overlay_matrix)

        turned = exported_matrix(0.2, 0.1)
        for got, expected in zip(turned, exported_matrix(0.3, 0.0), strict=True):
            self.assertAlmostEqual(got, expected)
        self.assertAlmostEqual(abs(turned[1]), math.sin(0.3))

    def test_an_overlay_pdf_without_pages_stops_the_export_with_a_plain_message(self):
        writer = _overlay_export_support__FakeWriter()
        writer.last_error = "not a pdf"
        writer.get_page_geometries = lambda path: (
            [] if path == "overlay.pdf" else [_overlay_export_support__geometry()] * 3
        )
        with self.assertLogs(
            "ost_visualizer.presentation.visualization.exporters.pdf_exporter",
            level="ERROR",
        ):
            result = _overlay_export_support__export_single_page(
                _overlay_export_support__make_exporter(writer),
                _overlay_export_support__page(
                    overlay_image_path="overlay.pdf",
                    image_show_mode=SHOW_BOTH,
                    overlay_rect=(0.0, 0.0, 544.0, 704.0),
                ),
            )
        self.assertFalse(result.success)
        self.assertEqual(
            result.error_message,
            PDF_EXPORTER_MESSAGE_THE_OVERLAY_FOR_PAGE_CANNOT_BE_OPENED.format(
                page_name="Page 1"
            ),
        )
        self.assertEqual(writer.pages, [])

    def test_a_refused_layer_merge_is_repeated_with_the_picture_of_the_page(self):
        for mode, rect, creator, unused in (
            (
                SHOW_BOTH,
                (0.0, 0.0, 544.0, 704.0),
                "_create_composite_background_pdf",
                "_create_overlay_rect_background_pdf",
            ),
            (
                SHOW_OVERLAY,
                (64.0, 64.0, 272.0, 352.0),
                "_create_overlay_rect_background_pdf",
                "_create_composite_background_pdf",
            ),
            (
                SHOW_OVERLAY,
                (0.0, 0.0, 544.0, 704.0),
                "_create_overlay_rect_background_pdf",
                "_create_composite_background_pdf",
            ),
        ):
            with self.subTest(mode=mode, rect=rect):
                writer = _overlay_export_support__FakeWriter()
                writer.get_page_geometries = lambda path: (
                    [_overlay_export_support__geometry((0.0, 0.0, 792.0, 612.0))]
                    if path == "overlay.pdf"
                    else [_overlay_export_support__geometry()] * 3
                )
                merge = writer.merge_pages_with_annotations
                refused = []

                def refuse_layers(pages, output_path, *, merge=merge, refused=refused):
                    if any(page.overlay_pdf for page in pages):
                        refused.append(len(pages))
                        return False
                    return merge(pages, output_path)

                writer.merge_pages_with_annotations = refuse_layers
                exporter = _overlay_export_support__make_exporter(writer)
                setattr(exporter, creator, lambda *_args: "picture.pdf")
                setattr(
                    exporter, unused, lambda *_args: self.fail("wrong picture source")
                )
                with self.assertLogs(
                    "ost_visualizer.presentation.visualization.exporters.pdf_exporter",
                    level="WARNING",
                ):
                    result = _overlay_export_support__export_single_page(
                        exporter,
                        _overlay_export_support__page(
                            overlay_image_path="overlay.pdf",
                            image_show_mode=mode,
                            overlay_rect=rect,
                        ),
                    )
                self.assertTrue(result.success)
                self.assertEqual(refused, [1])
                self.assertEqual(len(result.warnings), 1)
                exported_page = writer.pages[0]
                self.assertEqual(
                    (
                        exported_page.source_pdf,
                        exported_page.page_index,
                        exported_page.overlay_pdf,
                    ),
                    ("picture.pdf", 0, ""),
                )
                self.assertFalse(exported_page.tint_layers)
                self.assertFalse(exported_page.is_blank)

    def test_an_overlay_picture_is_shrunk_evenly_to_the_largest_pdf_page(self):
        for pixels, points in (
            ((200, 150), (200.0, 150.0)),
            ((14400, 7), (14400.0, 7.0)),
            ((28800, 7200), (14400.0, 3600.0)),
            ((7200, 28800), (3600.0, 14400.0)),
        ):
            with self.subTest(pixels=pixels):
                self.assertEqual(PDFExporter._raster_layer_size(*pixels), points)

    def test_main_and_overlay_falls_back_to_main_when_composite_render_fails(self):
        writer = _overlay_export_support__FakeWriter()
        merge = writer.merge_pages_with_annotations

        def fail_layered_merge(pages, output_path):
            if any(page.overlay_pdf for page in pages):
                writer.last_error = "layered merge failed"
                return False
            return merge(pages, output_path)

        writer.merge_pages_with_annotations = fail_layered_merge
        exporter = _overlay_export_support__make_exporter(writer)
        exporter._create_composite_background_pdf = (
            lambda _page, _page_info, _temp_dir: None
        )
        with self.assertLogs(
            "ost_visualizer.presentation.visualization.exporters.pdf_exporter",
            level="WARNING",
        ):
            result = _overlay_export_support__export_single_page(
                exporter,
                _overlay_export_support__page(
                    overlay_image_path="overlay.pdf",
                    image_show_mode=SHOW_BOTH,
                    overlay_rect=(0.0, 0.0, 544.0, 704.0),
                ),
            )
        self.assertTrue(result.success)
        self.assertEqual(len(result.warnings), 1)
        exported_page = writer.pages[0]
        self.assertEqual(exported_page.source_pdf, "main.pdf")
        self.assertEqual(exported_page.page_index, 2)
        self.assertEqual(exported_page.overlay_pdf, "")
        self.assertFalse(exported_page.tint_layers)

    def test_missing_main_with_overlay_enabled_exports_overlay(self):
        writer = _overlay_export_support__FakeWriter()
        exporter = _overlay_export_support__make_exporter(writer)
        exporter._create_composite_background_pdf = (
            lambda _page, _page_info, _temp_dir: self.fail(
                "a missing main source should not trigger comparison rendering"
            )
        )
        result = _overlay_export_support__export_single_page(
            exporter,
            _overlay_export_support__page(
                image_path="",
                overlay_image_path="overlay.pdf",
                image_show_mode=SHOW_BOTH,
            ),
        )
        self.assertTrue(result.success)
        self.assertEqual(writer.pages[0].source_pdf, "overlay.pdf")

    def test_hidden_main_with_overlay_enabled_exports_overlay_directly(self):
        writer = _overlay_export_support__FakeWriter()
        exporter = _overlay_export_support__make_exporter(writer)
        exporter._create_composite_background_pdf = (
            lambda _page, _page_info, _temp_dir: self.fail(
                "hidden main layer should not trigger comparison rendering"
            )
        )
        result = _overlay_export_support__export_single_page(
            exporter,
            _overlay_export_support__page(
                layer_visible=False,
                overlay_image_path="overlay.pdf",
                image_show_mode=SHOW_BOTH,
            ),
        )
        self.assertTrue(result.success)
        self.assertEqual(writer.pages[0].source_pdf, "overlay.pdf")

    def test_blank_page_export_remains_blank(self):
        writer = _overlay_export_support__FakeWriter()
        exporter = _overlay_export_support__make_exporter(writer)
        result = _overlay_export_support__export_single_page(
            exporter,
            _overlay_export_support__page(
                image_path="", overlay_image_path="", image_show_mode=SHOW_ORIGINAL
            ),
        )
        self.assertTrue(result.success)
        exported_page = writer.pages[0]
        self.assertTrue(exported_page.is_blank)
        self.assertEqual(exported_page.source_pdf, "")
        self.assertEqual(exported_page.page_width, 612.0)
        self.assertEqual(exported_page.page_height, 792.0)
        self.assertEqual(writer.merge_calls, 1)

    def test_annotations_are_exported_over_composite_background(self):
        writer = _overlay_export_support__FakeWriter()
        exporter = _overlay_export_support__make_exporter(writer)
        dimension = ost_pdf_writer.DimensionAnnotationData()
        dimension.content = "10' - 0\""
        exporter._collect_dimensions = lambda _uid, _annotations, _page_info: [
            dimension
        ]
        result = _overlay_export_support__export_single_page(
            exporter,
            _overlay_export_support__page(
                overlay_image_path="overlay.pdf",
                image_show_mode=SHOW_BOTH,
                overlay_rect=(0.0, 0.0, 544.0, 704.0),
            ),
        )
        self.assertTrue(result.success)
        exported_page = writer.pages[0]
        self.assertEqual(exported_page.overlay_pdf, "overlay.pdf")
        self.assertEqual(exported_page.dimensions[0].content, "10' - 0\"")

    def test_raster_background_pdf_draws_scaled_image_to_full_page_points(self):
        writer = _overlay_export_support__FakeWriter()
        exporter = _overlay_export_support__make_exporter(writer)
        rendered_image = QImage(1224, 1584, QImage.Format.Format_ARGB32)
        rendered_image.fill(QColor(255, 0, 0))
        with tempfile.TemporaryDirectory() as temp_dir:
            output_path = exporter._write_raster_background_pdf(
                rendered_image,
                {"width": 612.0, "height": 792.0},
                temp_dir,
                "composite",
            )
            self.assertIsNotNone(output_path)
            pdf_text = _overlay_export_support__read_pdf_text(output_path)
            stream_text = _overlay_export_support__read_pdf_stream_text(output_path)
        self.assertIn("/MediaBox [0 0 612.000000 792.000000]", pdf_text)
        self.assertIn("1 0 0 -1 0 792 cm", stream_text)
        self.assertIn("0.500000000 0 0 0.500000000 0 0 cm", stream_text)
        self.assertNotIn("0.060000000 0 0 -0.060000000", stream_text)

    def test_raster_background_pdf_ends_painter_when_drawing_fails(self):
        exporter = _overlay_export_support__make_exporter(
            _overlay_export_support__FakeWriter()
        )
        rendered_image = QImage(10, 10, QImage.Format.Format_ARGB32)
        rendered_image.fill(QColor(255, 0, 0))
        _overlay_export_support__ExplodingPainter.last_instance = None
        with (
            tempfile.TemporaryDirectory() as temp_dir,
            patch(
                "ost_visualizer.presentation.visualization.exporters.pdf_exporter.QPainter",
                _overlay_export_support__ExplodingPainter,
            ),
            self.assertRaisesRegex(RuntimeError, "draw failed"),
        ):
            exporter._write_raster_background_pdf(
                rendered_image,
                {"width": 612.0, "height": 792.0},
                temp_dir,
                "composite",
            )
        self.assertIsNotNone(_overlay_export_support__ExplodingPainter.last_instance)
        self.assertTrue(_overlay_export_support__ExplodingPainter.last_instance.ended)

    def test_annotations_are_exported_over_overlay_only_source(self):
        writer = _overlay_export_support__FakeWriter()
        exporter = _overlay_export_support__make_exporter(writer)
        dimension = ost_pdf_writer.DimensionAnnotationData()
        dimension.content = "6' - 0\""
        exporter._collect_dimensions = lambda _uid, _annotations, _page_info: [
            dimension
        ]
        result = _overlay_export_support__export_single_page(
            exporter,
            _overlay_export_support__page(
                overlay_image_path="overlay.pdf", image_show_mode=SHOW_OVERLAY
            ),
        )
        self.assertTrue(result.success)
        exported_page = writer.pages[0]
        self.assertEqual(exported_page.source_pdf, "overlay.pdf")
        self.assertEqual(exported_page.dimensions[0].content, "6' - 0\"")

    def test_single_page_export_merges_once(self):
        writer = _overlay_export_support__FakeWriter()
        exporter = _overlay_export_support__make_exporter(writer)
        progress_calls = []
        with tempfile.TemporaryDirectory() as temp_dir:
            output_path = os.path.join(temp_dir, "out.pdf")
            result = exporter.export(
                [PageExportDto(page=_overlay_export_support__page())],
                output_path,
                display_mode="color",
                grayscale_enabled=False,
                caption_settings=_overlay_export_support__DISABLED_CAPTION_SETTINGS,
                elevation_callouts=PdfElevationCallouts(enabled=False),
                inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
                on_progress=lambda current, total, name: progress_calls.append(
                    (current, total, name)
                ),
            )
        self.assertTrue(result.success)
        self.assertEqual(result.page_count, 1)
        self.assertEqual(result.format_name, "PDF")
        self.assertEqual(writer.merge_calls, 1)
        self.assertEqual(
            [os.path.dirname(path) for path in writer.output_paths], [temp_dir]
        )
        self.assertEqual(progress_calls, [(1, 1, "Page 1")])

    def test_multi_page_export_keeps_page_order_and_reports_progress(self):
        writer = _overlay_export_support__FakeWriter()
        exporter = _overlay_export_support__make_exporter(writer)
        progress_calls = []
        pages = [
            _overlay_export_support__page(
                uid="a", name="First", image_path="a.pdf", page_index=0
            ),
            _overlay_export_support__page(
                uid="b", name="", image_path="b.pdf", page_index=1
            ),
            _overlay_export_support__page(
                uid="c", name="Third", image_path="c.pdf", page_index=2
            ),
        ]
        with tempfile.TemporaryDirectory() as temp_dir:
            result = exporter.export(
                [PageExportDto(page=page) for page in pages],
                os.path.join(temp_dir, "out.pdf"),
                display_mode="color",
                grayscale_enabled=False,
                caption_settings=_overlay_export_support__DISABLED_CAPTION_SETTINGS,
                elevation_callouts=PdfElevationCallouts(enabled=False),
                inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
                on_progress=lambda current, total, name: progress_calls.append(
                    (current, total, name)
                ),
            )
        self.assertTrue(result.success)
        self.assertEqual(result.page_count, 3)
        self.assertEqual(writer.merge_calls, 1)
        self.assertEqual(
            [(page.source_pdf, page.page_index) for page in writer.pages],
            [("a.pdf", 0), ("b.pdf", 1), ("c.pdf", 2)],
        )
        self.assertEqual(
            progress_calls,
            [(1, 3, "First"), (2, 3, "Page 2"), (3, 3, "Third")],
        )

    def test_export_without_pages_reports_no_data_and_does_not_write(self):
        writer = _overlay_export_support__FakeWriter()
        exporter = _overlay_export_support__make_exporter(writer)
        page_cache = _overlay_export_support__Clearable()
        exporter._export_page_cache = page_cache
        with (
            tempfile.TemporaryDirectory() as temp_dir,
            self.assertLogs(
                "ost_visualizer.presentation.visualization.exporters.pdf_exporter",
                level="ERROR",
            ) as logs,
        ):
            result = exporter.export(
                [],
                os.path.join(temp_dir, "out.pdf"),
                display_mode="color",
                grayscale_enabled=False,
                caption_settings=_overlay_export_support__DISABLED_CAPTION_SETTINGS,
                elevation_callouts=PdfElevationCallouts(enabled=False),
                inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
            )
        self.assertFalse(result.success)
        self.assertEqual(result.error_code, ExportErrorCode.NO_DATA)
        self.assertEqual(result.error_message, "No valid pages selected for export.")
        self.assertEqual(
            [record.getMessage() for record in logs.records],
            ["No valid pages to export"],
        )
        self.assertEqual(writer.merge_calls, 0)
        self.assertEqual(page_cache.clear_calls, 1)

    def test_native_merge_failure_shows_the_user_text_and_logs_the_writer_error(self):
        for last_error, expected in (
            ("disk full", EXPORT_SERVICE_MESSAGE_THE_FILE_COULD_NOT_BE_WRITTEN),
            ("", EXPORT_SERVICE_MESSAGE_THE_FILE_COULD_NOT_BE_WRITTEN),
        ):
            with self.subTest(last_error=last_error):
                writer = _overlay_export_support__FakeWriter()
                writer.merge_result = False
                writer.last_error = last_error
                exporter = _overlay_export_support__make_exporter(writer)
                page_cache = _overlay_export_support__Clearable()
                exporter._export_page_cache = page_cache
                with self.assertLogs(
                    "ost_visualizer.presentation.visualization.exporters.pdf_exporter",
                    level="ERROR",
                ) as logs:
                    result = _overlay_export_support__export_single_page(
                        exporter, _overlay_export_support__page()
                    )
                self.assertFalse(result.success)
                self.assertEqual(result.error_code, ExportErrorCode.WRITE_FAILED)
                self.assertEqual(result.error_message, expected)
                self.assertIn(last_error, "\n".join(logs.output))
                self.assertIn("write permissions", result.error_message)
                self.assertEqual(writer.merge_calls, 1)
                self.assertEqual(page_cache.clear_calls, 1)

    def test_unexpected_exception_is_reported_and_resources_are_still_cleared(self):
        for error, code, message in (
            (
                RuntimeError("writer exploded"),
                ExportErrorCode.UNEXPECTED,
                EXPORT_SERVICE_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_EXPORT,
            ),
            (
                OSError("writer exploded"),
                ExportErrorCode.WRITE_FAILED,
                EXPORT_SERVICE_MESSAGE_THE_FILE_COULD_NOT_BE_WRITTEN,
            ),
        ):
            with self.subTest(error=type(error).__name__):
                self._assert_merge_exception_result(error, code, message)

    def _assert_merge_exception_result(self, error, code, message):
        writer = _overlay_export_support__FakeWriter()

        def exploding_merge(_pages, _output_path):
            raise error

        writer.merge_pages_with_annotations = exploding_merge
        exporter = _overlay_export_support__make_exporter(writer)
        page_cache = _overlay_export_support__Clearable()
        composite_renderer = _overlay_export_support__Clearable()
        exporter._export_page_cache = page_cache
        exporter._export_composite_renderer = composite_renderer
        with self.assertLogs(
            "ost_visualizer.presentation.visualization.exporters.pdf_exporter",
            level="ERROR",
        ) as logs:
            result = _overlay_export_support__export_single_page(
                exporter, _overlay_export_support__page()
            )
        self.assertIs(logs.records[0].exc_info[1], error)
        self.assertFalse(result.success)
        self.assertEqual(result.format_name, "PDF")
        self.assertEqual(result.error_code, code)
        self.assertEqual(result.error_message, message)
        self.assertEqual(page_cache.clear_calls, 1)
        self.assertEqual(composite_renderer.clear_calls, 1)

    def test_export_geometry_follows_native_unit_rotation_and_user_rotation(self):
        # Visible box is 300 x 400 units at UserUnit 2: the export keeps both.
        box = (10.0, 20.0, 310.0, 420.0)
        cases = (
            # native rotation, user rotation, (source w, h), (export w, h), stored rotation
            (0, 0, (300.0, 400.0), (300.0, 400.0), 0),
            (90, 0, (400.0, 300.0), (400.0, 300.0), 0),
            (270, 0, (400.0, 300.0), (400.0, 300.0), 0),
            (0, 90, (300.0, 400.0), (400.0, 300.0), 90),
            (90, 90, (400.0, 300.0), (300.0, 400.0), 90),
            (0, 180, (300.0, 400.0), (300.0, 400.0), 180),
            (0, -90, (300.0, 400.0), (400.0, 300.0), 270),
            (0, 450, (300.0, 400.0), (400.0, 300.0), 90),
        )
        for native, user, source, export, stored in cases:
            with self.subTest(native_rotation=native, user_rotation=user):
                writer = _overlay_export_support__FakeWriter()
                geometry = _overlay_export_support__geometry(box, 2.0, native)
                writer.get_page_geometries = lambda _path, g=geometry: [g, g, g]
                exporter = _overlay_export_support__make_exporter(writer)
                result = _overlay_export_support__export_single_page(
                    exporter,
                    _overlay_export_support__page(
                        rotation=user, flip_x=user == 0 and native == 0
                    ),
                )
                self.assertTrue(result.success, result.error_message)
                exported = writer.pages[0]
                self.assertEqual(
                    (exported.source_width, exported.source_height), source
                )
                self.assertEqual((exported.page_width, exported.page_height), export)
                self.assertEqual(exported.user_unit, 2.0)
                self.assertEqual(exported.rotation, stored)
                self.assertEqual(exported.flip_x, user == 0 and native == 0)
                self.assertFalse(exported.flip_y)

    def test_blank_page_export_rotates_stored_dimensions_once(self):
        writer = _overlay_export_support__FakeWriter()
        exporter = _overlay_export_support__make_exporter(writer)
        result = _overlay_export_support__export_single_page(
            exporter,
            _overlay_export_support__page(
                image_path="",
                image_show_mode=SHOW_ORIGINAL,
                rotation=90,
                flip_y=True,
            ),
        )
        self.assertTrue(result.success)
        exported = writer.pages[0]
        self.assertTrue(exported.is_blank)
        self.assertEqual(
            (exported.source_width, exported.source_height), (612.0, 792.0)
        )
        self.assertEqual((exported.page_width, exported.page_height), (792.0, 612.0))
        self.assertEqual(exported.rotation, 90)
        self.assertTrue(exported.flip_y)

    def test_invalid_native_page_geometry_fails_the_export_without_writing(self):
        cases = {
            "page index beyond the native pages": (
                [_overlay_export_support__geometry()],
                "Native PDF page geometry is unavailable for page 2",
                (
                    "The drawing file for page Page 1 is missing or no longer has that "
                    "page. Check the page's drawing file, then try again."
                ),
            ),
            "empty visible box": (
                [_overlay_export_support__geometry((5.0, 5.0, 5.0, 100.0))] * 3,
                "Native PDF page geometry is invalid for page 2",
                (
                    "The drawing for page Page 1 has no visible page area. Check the "
                    "page's drawing file, then try again."
                ),
            ),
        }
        for name, (geometries, message, shown) in cases.items():
            with self.subTest(case=name):
                writer = _overlay_export_support__FakeWriter()
                writer.get_page_geometries = lambda _path, g=geometries: list(g)
                exporter = _overlay_export_support__make_exporter(writer)
                with self.assertLogs(
                    "ost_visualizer.presentation.visualization.exporters.pdf_exporter",
                    level="ERROR",
                ) as logs:
                    result = _overlay_export_support__export_single_page(
                        exporter, _overlay_export_support__page()
                    )
                self.assertFalse(result.success)
                self.assertEqual(result.error_message, shown)
                self.assertIn(message, "\n".join(logs.output))
                self.assertEqual(writer.merge_calls, 0)

    def test_export_clears_background_render_resources_after_run(self):
        writer = _overlay_export_support__FakeWriter()
        exporter = _overlay_export_support__make_exporter(writer)
        page_cache = _overlay_export_support__Clearable()
        composite_renderer = _overlay_export_support__Clearable()
        exporter._export_page_cache = page_cache
        exporter._export_composite_renderer = composite_renderer
        result = _overlay_export_support__export_single_page(
            exporter, _overlay_export_support__page()
        )
        self.assertTrue(result.success)
        self.assertEqual(page_cache.clear_calls, 1)
        self.assertEqual(composite_renderer.clear_calls, 1)

    def test_cleanup_failure_preserves_result_and_clears_remaining_resources(self):
        writer = _overlay_export_support__FakeWriter()
        exporter = _overlay_export_support__make_exporter(writer)
        page_cache = _overlay_export_support__Clearable()
        composite_renderer = _overlay_export_support__FailingClearable()
        exporter._export_page_cache = page_cache
        exporter._export_composite_renderer = composite_renderer
        with self.assertLogs(
            "ost_visualizer.presentation.visualization.exporters.pdf_exporter",
            level="ERROR",
        ) as captured:
            result = _overlay_export_support__export_single_page(
                exporter, _overlay_export_support__page()
            )
        self.assertTrue(result.success)
        self.assertEqual(composite_renderer.clear_calls, 1)
        self.assertEqual(page_cache.clear_calls, 1)
        self.assertEqual(
            [record.getMessage() for record in captured.records],
            ["Failed to clear PDF export composite renderer cache"],
        )

    def test_page_cache_cleanup_failure_is_logged_by_name_and_does_not_stop_the_rest(
        self,
    ):
        exporter = _overlay_export_support__make_exporter(
            _overlay_export_support__FakeWriter()
        )
        page_cache = _overlay_export_support__FailingClearable()
        composite_renderer = _overlay_export_support__Clearable()
        exporter._export_page_cache = page_cache
        exporter._export_composite_renderer = composite_renderer
        with self.assertLogs(
            "ost_visualizer.presentation.visualization.exporters.pdf_exporter",
            level="ERROR",
        ) as captured:
            result = _overlay_export_support__export_single_page(
                exporter, _overlay_export_support__page()
            )
        self.assertTrue(result.success)
        self.assertEqual(
            (composite_renderer.clear_calls, page_cache.clear_calls), (1, 1)
        )
        self.assertEqual(
            [record.getMessage() for record in captured.records],
            ["Failed to clear PDF export page cache"],
        )

    def test_every_export_outcome_reports_the_pdf_format_name(self):
        logger_name = "ost_visualizer.presentation.visualization.exporters.pdf_exporter"
        outcomes = []
        writer = _overlay_export_support__FakeWriter()
        exporter = _overlay_export_support__make_exporter(writer)
        outcomes.append(
            _overlay_export_support__export_single_page(
                exporter, _overlay_export_support__page()
            )
        )
        with self.assertLogs(logger_name, level="ERROR"):
            outcomes.append(
                exporter.export(
                    [],
                    "unused.pdf",
                    display_mode="color",
                    grayscale_enabled=False,
                    caption_settings=_overlay_export_support__DISABLED_CAPTION_SETTINGS,
                    elevation_callouts=PdfElevationCallouts(enabled=False),
                    inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
                )
            )
        writer.merge_result = False
        with self.assertLogs(logger_name, level="ERROR"):
            outcomes.append(
                _overlay_export_support__export_single_page(
                    exporter, _overlay_export_support__page()
                )
            )
        writer.get_page_geometries = lambda _path: []
        with self.assertLogs(logger_name, level="ERROR"):
            outcomes.append(
                _overlay_export_support__export_single_page(
                    exporter, _overlay_export_support__page()
                )
            )
        self.assertEqual(
            [outcome.success for outcome in outcomes], [True, False, False, False]
        )
        self.assertEqual({outcome.format_name for outcome in outcomes}, {"PDF"})

    def test_the_temporary_export_directory_exists_only_during_the_export(self):
        logger_name = "ost_visualizer.presentation.visualization.exporters.pdf_exporter"
        for outcome in ("success", "merge failure", "exception"):
            with self.subTest(outcome=outcome):
                writer = _overlay_export_support__FakeWriter()
                writer.merge_result = outcome != "merge failure"
                if outcome == "exception":

                    def exploding_merge(_pages, _output_path):
                        raise _writer_exploded()

                    writer.merge_pages_with_annotations = exploding_merge
                exporter = _overlay_export_support__make_exporter(writer)
                seen = []

                def background(_data, _page, _info, temp_dir, seen=seen):
                    seen.append(temp_dir)
                    marker = os.path.join(temp_dir, "marker.pdf")
                    with open(marker, "wb") as handle:
                        handle.write(b"%PDF-")
                    self.assertTrue(os.path.isdir(temp_dir))

                exporter._configure_page_background = background
                if outcome == "success":
                    result = _overlay_export_support__export_single_page(
                        exporter, _overlay_export_support__page()
                    )
                else:
                    with self.assertLogs(logger_name, level="ERROR"):
                        result = _overlay_export_support__export_single_page(
                            exporter, _overlay_export_support__page()
                        )
                self.assertEqual(result.success, outcome == "success")
                self.assertEqual(len(seen), 1)
                self.assertRegex(os.path.basename(seen[0]), r"^ost_pdf_export_\w{8}$")
                self.assertEqual(
                    os.path.dirname(seen[0]), os.path.normpath(tempfile.gettempdir())
                )
                self.assertFalse(os.path.exists(seen[0]))


class PdfOvalCollectionTests(unittest.TestCase):
    GEOMETRY_FIELDS = (
        "center_x",
        "center_y",
        "x_axis_dx",
        "x_axis_dy",
        "y_axis_dx",
        "y_axis_dy",
    )

    def setUp(self):
        self.exporter = PDFExporter.__new__(PDFExporter)
        self.exporter._coord_system = OSTCoordinateSystem()
        self.exporter._color_service = _oval_support__ColorService()

    @staticmethod
    def _annotation(position, *, width=2.0, annotation_type="oval"):
        return BidAnnotation(
            uid="annotation",
            annotation_type=annotation_type,
            page_uid="page",
            position=position,
            color="#123456",
            width=width,
        )

    def _collect(self, position, page_info=None, *, width=2.0):
        result = self.exporter._collect_ovals(
            "page",
            [self._annotation(position, width=width)],
            page_info or _oval_support__page_info(),
        )
        self.assertEqual(len(result), 1)
        return result[0]

    def assertOvalGeometry(self, oval, *, center, x_axis, y_axis, stroke_width=2.0):
        self.assertAlmostEqual(oval.center_x, center[0])
        self.assertAlmostEqual(oval.center_y, center[1])
        self.assertAlmostEqual(oval.x_axis_dx, x_axis[0])
        self.assertAlmostEqual(oval.x_axis_dy, x_axis[1])
        self.assertAlmostEqual(oval.y_axis_dx, y_axis[0])
        self.assertAlmostEqual(oval.y_axis_dy, y_axis[1])
        self.assertAlmostEqual(oval.width, stroke_width)

    def assertSameGeometry(self, first, second):
        for field in self.GEOMETRY_FIELDS:
            self.assertAlmostEqual(getattr(first, field), getattr(second, field))

    def test_circle_wide_tall_small_and_large_ovals_preserve_independent_radii(self):
        cases = (
            ("circle", [10.0, 20.0, 70.0, 80.0], (30.0, 30.0)),
            ("wide", [10.0, 20.0, 130.0, 60.0], (60.0, 20.0)),
            ("tall", [10.0, 20.0, 50.0, 140.0], (20.0, 60.0)),
            ("small", [10.0, 20.0, 18.0, 26.0], (4.0, 3.0)),
            ("large", [10.0, 20.0, 450.0, 320.0], (220.0, 150.0)),
            ("reversed", [130.0, 60.0, 10.0, 20.0], (60.0, 20.0)),
        )
        for name, position, (radius_x, radius_y) in cases:
            with self.subTest(name=name):
                oval = self._collect(position)
                self.assertOvalGeometry(
                    oval,
                    center=(
                        (position[0] + position[2]) / 2.0,
                        400.0 - (position[1] + position[3]) / 2.0,
                    ),
                    x_axis=(radius_x, 0.0),
                    y_axis=(0.0, -radius_y),
                )

    def test_rotated_oval_matches_canonical_plan_view_dimensions(self):
        position = _oval_support__rotated_oval_position(200.0, 150.0, 120.0, 40.0, 30.0)
        screen = calculate_annotation_geometry(
            self._annotation(position), lambda values: values
        )["oval"]
        oval = self._collect(position)
        self.assertAlmostEqual(screen["w"], 120.0)
        self.assertAlmostEqual(screen["h"], 40.0)
        self.assertAlmostEqual(screen["rotation_deg"], 30.0)
        self.assertOvalGeometry(
            oval,
            center=(200.0, 250.0),
            x_axis=(60.0 * math.cos(math.radians(30.0)), -30.0),
            y_axis=(-10.0, -20.0 * math.cos(math.radians(30.0))),
        )

    def test_stroke_width_changes_only_stroke_not_ellipse_geometry(self):
        position = _oval_support__rotated_oval_position(200.0, 150.0, 120.0, 40.0, 30.0)
        thin = self._collect(position, width=0.25)
        thick = self._collect(position, width=12.0)
        self.assertSameGeometry(thin, thick)
        self.assertAlmostEqual(thin.width, 0.25)
        self.assertAlmostEqual(thick.width, 12.0)

    def test_export_geometry_is_independent_of_gui_zoom(self):
        position = _oval_support__rotated_oval_position(200.0, 150.0, 120.0, 40.0, 30.0)
        low_zoom = self._collect(position, _oval_support__page_info(view_scale=0.125))
        high_zoom = self._collect(position, _oval_support__page_info(view_scale=8.0))
        self.assertSameGeometry(low_zoom, high_zoom)

    def test_degenerate_nonfinite_and_invalid_stroke_ovals_are_not_collected(self):
        cases = (
            ("zero width", [10.0, 20.0, 10.0, 80.0], 2.0),
            ("zero height", [10.0, 20.0, 70.0, 20.0], 2.0),
            ("nonfinite coordinate", [10.0, 20.0, math.inf, 80.0], 2.0),
            ("nonfinite rotation", [10.0, 20.0, 70.0, 80.0, math.nan], 2.0),
            ("negative stroke", [10.0, 20.0, 70.0, 80.0], -1.0),
            ("nonfinite stroke", [10.0, 20.0, 70.0, 80.0], math.nan),
        )
        for name, position, stroke_width in cases:
            with self.subTest(name=name):
                result = self.exporter._collect_ovals(
                    "page",
                    [self._annotation(position, width=stroke_width)],
                    _oval_support__page_info(),
                )
                self.assertEqual(result, [])
        self.assertAlmostEqual(
            self._collect([10.0, 20.0, 70.0, 80.0], width=0).width, 0
        )

    def test_plan_scale_is_applied_exactly_once(self):
        position = [20.0, 40.0, 140.0, 80.0]
        oval = self._collect(
            position, _oval_support__page_info(scale_factor1=1.0, scale_factor2=144.0)
        )
        self.assertOvalGeometry(
            oval,
            center=(40.0, 370.0),
            x_axis=(30.0, 0.0),
            y_axis=(0.0, -10.0),
        )

    def test_page_rotations_preserve_transformed_center_and_radius_vectors(self):
        position = _oval_support__rotated_oval_position(200.0, 150.0, 120.0, 40.0, 30.0)
        ost_points = _oval_support__oval_axis_points(self._annotation(position))
        for page_rotation in (0, 90, 180, 270, -90, 360, 450):
            with self.subTest(page_rotation=page_rotation):
                page_info = _oval_support__page_info(rotation=page_rotation)
                expected = OSTCoordinateSystem.ost_to_pdf_coordinates(
                    ost_points, page_info
                )
                oval = self._collect(position, page_info)
                self.assertOvalGeometry(
                    oval,
                    center=expected[0],
                    x_axis=(
                        expected[1][0] - expected[0][0],
                        expected[1][1] - expected[0][1],
                    ),
                    y_axis=(
                        expected[2][0] - expected[0][0],
                        expected[2][1] - expected[0][1],
                    ),
                )

    def test_page_flips_preserve_affine_radius_vectors(self):
        position = _oval_support__rotated_oval_position(200.0, 150.0, 120.0, 40.0, 30.0)
        ost_points = _oval_support__oval_axis_points(self._annotation(position))
        for flip_x, flip_y in ((True, False), (False, True), (True, True)):
            with self.subTest(flip_x=flip_x, flip_y=flip_y):
                page_info = _oval_support__page_info(flip_x=flip_x, flip_y=flip_y)
                expected = OSTCoordinateSystem.ost_to_pdf_coordinates(
                    ost_points, page_info
                )
                oval = self._collect(position, page_info)
                self.assertOvalGeometry(
                    oval,
                    center=expected[0],
                    x_axis=(
                        expected[1][0] - expected[0][0],
                        expected[1][1] - expected[0][1],
                    ),
                    y_axis=(
                        expected[2][0] - expected[0][0],
                        expected[2][1] - expected[0][1],
                    ),
                )

    def test_axis_aligned_oval_vectors_mirror_with_flips_and_half_turn(self):
        # Circle of radius 30 centred at OST (40, 50) on a 500 x 400 page.
        position = [10.0, 20.0, 70.0, 80.0]
        cases = (
            ("identity", {}, (40.0, 350.0), (30.0, 0.0), (0.0, -30.0)),
            ("flip_x", {"flip_x": True}, (460.0, 350.0), (-30.0, 0.0), (0.0, -30.0)),
            ("flip_y", {"flip_y": True}, (40.0, 50.0), (30.0, 0.0), (0.0, 30.0)),
            ("half turn", {"rotation": 180}, (460.0, 50.0), (-30.0, 0.0), (0.0, 30.0)),
        )
        for name, overrides, center, x_axis, y_axis in cases:
            with self.subTest(case=name):
                oval = self._collect(position, _oval_support__page_info(**overrides))
                self.assertOvalGeometry(
                    oval, center=center, x_axis=x_axis, y_axis=y_axis
                )

    def test_oval_collection_ignores_other_pages_hidden_and_other_annotation_types(
        self,
    ):
        position = [10.0, 20.0, 70.0, 80.0]
        valid = self._annotation(position)
        other_page = self._annotation(position)
        other_page.page_uid = "elsewhere"
        hidden = self._annotation(position)
        hidden.visible = False
        rectangle = self._annotation(position, annotation_type="rect")
        result = self.exporter._collect_ovals(
            "page", [other_page, hidden, rectangle, valid], _oval_support__page_info()
        )
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0].color, [0x12, 0x34, 0x56])

    def test_rectangle_and_line_collection_remain_unchanged(self):
        rectangle = self._annotation([10.0, 20.0, 130.0, 60.0], annotation_type="rect")
        line = self._annotation([10.0, 20.0, 130.0, 60.0], annotation_type="line")
        rects = self.exporter._collect_rects(
            "page", [rectangle], _oval_support__page_info()
        )
        lines = self.exporter._collect_lines("page", [line], _oval_support__page_info())
        self.assertEqual(len(rects), 1)
        self.assertEqual(
            [rects[0].min_x, rects[0].min_y, rects[0].max_x, rects[0].max_y],
            [10.0, 340.0, 130.0, 380.0],
        )
        self.assertEqual(len(lines), 1)
        self.assertEqual(
            [lines[0].x1, lines[0].y1, lines[0].x2, lines[0].y2],
            [10.0, 380.0, 130.0, 340.0],
        )
        self.assertEqual(rects[0].color, [0x12, 0x34, 0x56])
        self.assertEqual((rects[0].width, lines[0].width), (2.0, 2.0))

    def test_rotated_rectangle_uses_the_extent_of_all_eight_coordinates(self):
        rectangle = self._annotation(
            [10.0, 20.0, 130.0, 20.0, 130.0, 60.0, 10.0, 60.0], annotation_type="rect"
        )
        short = self._annotation([10.0, 20.0, 130.0], annotation_type="rect")
        line = self._annotation([10.0, 20.0, 130.0, 60.0], annotation_type="line")
        rects = self.exporter._collect_rects(
            "page", [short, line, rectangle], _oval_support__page_info()
        )
        self.assertEqual(len(rects), 1)
        self.assertEqual(
            [rects[0].min_x, rects[0].min_y, rects[0].max_x, rects[0].max_y],
            [10.0, 340.0, 130.0, 380.0],
        )

    def test_the_stored_rotation_after_the_corners_is_not_a_coordinate(self):
        corners = [10.0, 20.0, 130.0, 60.0, 10.0, 60.0, 130.0, 20.0]
        cases = (
            ("four corners and a zero rotation", [*corners, 0.0]),
            ("four corners and a turned rotation", [*corners, 0.5]),
            ("two corners and a zero rotation", [10.0, 20.0, 130.0, 60.0, 0.0]),
        )
        for name, position in cases:
            with self.subTest(name):
                rectangle = self._annotation(position, annotation_type="rect")
                rects = self.exporter._collect_rects(
                    "page", [rectangle], _oval_support__page_info()
                )
                self.assertEqual(len(rects), 1)
                self.assertEqual(
                    [rects[0].min_x, rects[0].min_y, rects[0].max_x, rects[0].max_y],
                    [10.0, 340.0, 130.0, 380.0],
                )
        # Only the odd trailing value is a rotation; the stored list is untouched.
        stored = self._annotation([*corners, 0.0], annotation_type="rect")
        self.exporter._collect_rects("page", [stored], _oval_support__page_info())
        self.assertEqual(stored.position, [*corners, 0.0])

    TURNED_RING = ((40.0, 20.0), (120.0, 80.0), (90.0, 120.0), (10.0, 60.0))

    def _turned_rectangle(self, order, *rotation):
        position = [value for index in order for value in self.TURNED_RING[index]]
        return self._annotation([*position, *rotation], annotation_type="rect")

    def test_a_turned_rectangle_is_collected_as_its_outline(self):
        outline = [(x, 400.0 - y) for x, y in self.TURNED_RING]
        for name, order, rotation in (
            ("stored order", (0, 2, 3, 1), (0.6435,)),
            ("stored order without a rotation", (0, 2, 3, 1), ()),
            ("around the outline", (0, 1, 2, 3), (0.6435,)),
            ("other opposite corner first", (1, 3, 0, 2), (0.6435,)),
        ):
            with self.subTest(name):
                rectangle = self._turned_rectangle(order, *rotation)
                arguments = ("page", [rectangle], _oval_support__page_info())
                self.assertEqual(self.exporter._collect_rects(*arguments), [])
                (polygon,) = self.exporter._collect_polygons(*arguments)
                ring = [tuple(vertex) for vertex in polygon.vertices]
                start = ring.index(outline[0])
                ring = ring[start:] + ring[:start]
                if ring[1] != outline[1]:
                    ring = [ring[0], *reversed(ring[1:])]
                self.assertEqual(ring, outline)
                self.assertEqual(
                    (polygon.color, polygon.width, polygon.is_cloud),
                    ([0x12, 0x34, 0x56], 2.0, False),
                )

    def test_rectangles_after_a_turned_one_are_still_collected(self):
        straight = self._annotation([10.0, 20.0, 130.0, 60.0], annotation_type="rect")
        turned = self._turned_rectangle((0, 2, 3, 1), 0.6435)
        arguments = (
            "page",
            [straight, turned, straight, turned],
            _oval_support__page_info(),
        )
        self.assertEqual(
            (
                len(self.exporter._collect_rects(*arguments)),
                len(self.exporter._collect_polygons(*arguments)),
            ),
            (2, 2),
        )

    def test_a_rectangle_with_an_incomplete_outline_keeps_its_first_two_corners(self):
        rectangle = self._annotation(
            [10.0, 20.0, 130.0, 60.0, 300.0, 5.0], annotation_type="rect"
        )
        arguments = ("page", [rectangle], _oval_support__page_info())
        (exported,) = self.exporter._collect_rects(*arguments)
        self.assertEqual(
            (exported.min_x, exported.min_y, exported.max_x, exported.max_y),
            (10.0, 340.0, 130.0, 380.0),
        )
        self.assertEqual(self.exporter._collect_polygons(*arguments), [])

    def test_only_a_visibly_turned_rectangle_becomes_an_outline(self):
        corners = [10.0, 20.0, 130.0, 60.0, 10.0, 60.0, 130.0, 20.0]
        for name, index, offset, is_turned in (
            ("rounded x", 0, 0.004, False),
            ("rounded y", 1, -0.004, False),
            ("shifted x", 0, 0.5, True),
            ("shifted y", 1, 0.5, True),
        ):
            with self.subTest(name):
                position = [*corners, math.pi / 2.0]
                position[index] += offset
                rectangle = self._annotation(position, annotation_type="rect")
                arguments = ("page", [rectangle], _oval_support__page_info())
                self.assertEqual(
                    (
                        len(self.exporter._collect_rects(*arguments)),
                        len(self.exporter._collect_polygons(*arguments)),
                    ),
                    (0, 1) if is_turned else (1, 0),
                )

    def test_arrow_and_polygon_collection_convert_to_native_page_coordinates(self):
        arrow = self._annotation([10.0, 20.0, 130.0, 60.0], annotation_type="arrow")
        arrow.width = 3.0
        arrows = self.exporter._collect_arrows(
            "page", [arrow], _oval_support__page_info()
        )
        self.assertEqual(len(arrows), 1)
        self.assertEqual(
            [arrows[0].x1, arrows[0].y1, arrows[0].x2, arrows[0].y2],
            [10.0, 380.0, 130.0, 340.0],
        )
        self.assertEqual((arrows[0].color, arrows[0].width), ([0x12, 0x34, 0x56], 3.0))
        triangle = [0.0, 0.0, 100.0, 0.0, 100.0, 50.0]
        polygon = self._annotation(triangle, annotation_type="polygon")
        cloud = self._annotation(triangle, annotation_type="cloud")
        too_short = self._annotation(triangle[:4], annotation_type="polygon")
        polygons = self.exporter._collect_polygons(
            "page", [polygon, cloud, too_short], _oval_support__page_info()
        )
        self.assertEqual(len(polygons), 2)
        for exported in polygons:
            self.assertEqual(
                [tuple(vertex) for vertex in exported.vertices],
                [(0.0, 400.0), (100.0, 400.0), (100.0, 350.0)],
            )
        self.assertEqual([item.is_cloud for item in polygons], [False, True])


class PdfExportPhysicalGeometryTests(unittest.TestCase):
    @staticmethod
    def _exporter():
        return PDFExporter(
            OSTCoordinateSystem(),
            _pdf_geometry_support__ColorService(),
            _pdf_geometry_support__TakeoffService(),
            _pdf_geometry_support__UomService(),
            object(),
        )

    def test_ink_calibration_matches_plan_geometry_without_mutating_position(self):
        exporter = self._exporter()
        page_info = {
            "width": 400.0,
            "height": 300.0,
            "rotation": 0,
            "flip_x": False,
            "flip_y": False,
            "scale_factor1": 1.0,
            "scale_factor2": 144.0,
        }
        for position in (
            [0.0, 20.0, 40.0, 80.0, 100.0],
            [math.pi / 2, 20.0, 40.0, 80.0, 100.0],
            [20.0, 40.0, 80.0, 100.0],
        ):
            with self.subTest(position=position):
                ink = BidAnnotation(
                    uid="ink",
                    annotation_type="ink",
                    page_uid="page",
                    position=list(position),
                    color="#112233",
                    width=3.0,
                )
                exported = exporter._collect_inks("page", [ink], page_info)
                self.assertEqual(len(exported), 1)
                self.assertEqual(exported[0].color, [0x11, 0x22, 0x33])
                self.assertEqual(exported[0].width, 3.0)
                self.assertEqual(
                    [tuple(point) for point in exported[0].strokes[0]],
                    [(10.0, 280.0), (40.0, 250.0)],
                )
                rendered = calculate_annotation_geometry(ink, lambda coords: coords)
                self.assertEqual(rendered["points"], [(20.0, 40.0), (80.0, 100.0)])
                self.assertEqual(ink.position, position)

    def test_rotated_ellipse_takeoff_exports_rotated_physical_footprint(self):
        exporter = self._exporter()
        takeoff = Takeoff(
            uid="ellipse",
            condition_uid="ellipse-condition",
            page_uid="page",
            position=[100.0, 200.0],
            rotation=math.pi / 2.0,
        )
        condition = Condition(
            uid="ellipse-condition",
            condition_type=Condition.TYPE_COUNT,
            shape=shapes.ELLIPSE,
            width=20.0,
            depth=2.0,
            display_size=100.0,
        )
        polygons, callouts = exporter._collect_takeoffs(
            [takeoff],
            {condition.uid: condition},
            {
                "scale_factor1": 1.0,
                "scale_factor2": 72.0,
                "rotation": 0,
                "flip_x": False,
                "flip_y": False,
                "width": 612.0,
                "height": 792.0,
                "view_scale": 1.0,
            },
            inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
            caption_settings=AnnotationCaptionSettingsDto(False, ()),
            elevation_callouts_enabled=False,
        )
        self.assertEqual(callouts, [])
        self.assertEqual(len(polygons), 1)
        vertices = polygons[0].vertices
        self.assertAlmostEqual(
            max(x for x, _y in vertices) - min(x for x, _y in vertices), 2.0
        )
        self.assertAlmostEqual(
            max(y for _x, y in vertices) - min(y for _x, y in vertices), 20.0
        )

    def test_parented_non_area_takeoffs_are_not_lost_from_pdf_export(self):
        for family, position in (
            (Condition.TYPE_COUNT, [100, 200]),
            (Condition.TYPE_LINEAR, [100, 200, 120, 200]),
        ):
            with self.subTest(family=family):
                takeoff = Takeoff(
                    uid="child",
                    condition_uid="condition",
                    page_uid="page",
                    parent_uid="parent",
                    position=position,
                )
                condition = Condition(
                    uid="condition", condition_type=family, width=5, depth=5
                )
                exporter = self._exporter()
                exporter._takeoff_service = TakeoffDomainService()
                polygons, _callouts = exporter._collect_takeoffs(
                    [takeoff],
                    {condition.uid: condition},
                    {
                        "scale_factor1": 1,
                        "scale_factor2": 72,
                        "rotation": 0,
                        "flip_x": False,
                        "flip_y": False,
                        "width": 612,
                        "height": 792,
                        "view_scale": 1,
                    },
                    inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
                    caption_settings=AnnotationCaptionSettingsDto(False, ()),
                    elevation_callouts_enabled=False,
                )
                self.assertEqual(len(polygons), 1)


class PdfExportQuantityDataTests(unittest.TestCase):
    PAGE_INFO: ClassVar[dict] = {
        "scale_factor1": 0.25,
        "scale_factor2": 8.0,
        "rotation": 0,
        "flip_x": False,
        "flip_y": False,
        "width": 612.0,
        "height": 792.0,
        "view_scale": 1.0,
    }

    class Resolver:
        def __init__(self):
            self.calls = []

        def resolve(self, condition, takeoff, hole_positions, settings, label):
            self.calls.append((takeoff.uid, hole_positions, label))
            return SimpleNamespace(
                lines=(f"line {label}",), label=label, measurement_types=3
            )

    def setUp(self):
        self.resolver = self.Resolver()
        self.exporter = PDFExporter(
            OSTCoordinateSystem(),
            ColorService(),
            TakeoffDomainService(),
            UOMDomainService(),
            self.resolver,
        )

    def collect(
        self,
        takeoffs,
        conditions,
        *,
        captions=False,
        callouts=False,
        page_info=None,
        color_map=None,
        area_selections=None,
        inactive_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
    ):
        return self.exporter._collect_takeoffs(
            takeoffs,
            {condition.uid: condition for condition in conditions},
            page_info or self.PAGE_INFO,
            color_map,
            area_selections,
            inactive_object_color=inactive_color,
            caption_settings=AnnotationCaptionSettingsDto(captions, ()),
            elevation_callouts_enabled=callouts,
        )

    @staticmethod
    def area_condition(**overrides):
        values = {"uid": "c", "condition_type": Condition.TYPE_AREA, "name": "Slab"}
        values.update(overrides)
        return Condition(**values)

    @staticmethod
    def square(side, offset=0.0):
        low, high = offset, offset + side
        return [low, low, high, low, high, high, low, high]

    def test_an_area_takeoff_is_exported_with_its_net_area_depth_and_scale(self):
        parent = Takeoff(uid="a", condition_uid="c", position=self.square(120.0))
        hole = Takeoff(
            uid="h",
            condition_uid="c",
            position=self.square(60.0, 30.0),
            parent_uid="a",
            is_negative=True,
        )
        polygons, callouts = self.collect(
            [parent, hole], [self.area_condition(thickness=6.0)]
        )
        self.assertEqual(callouts, [])
        self.assertEqual(len(polygons), 1)
        polygon = polygons[0]
        self.assertAlmostEqual(polygon.area_sf, 75.0)
        self.assertAlmostEqual(polygon.depth, 0.5)
        self.assertEqual((polygon.scale_factor1, polygon.scale_factor2), (0.25, 8.0))
        self.assertEqual(len(polygon.vertices), 4)
        self.assertEqual([len(ring) for ring in polygon.holes], [4])

    def test_an_unusable_cutout_does_not_drop_the_next_one(self):
        cutouts = [
            Takeoff(uid=uid, condition_uid="c", position=position, parent_uid="a")
            for uid, position in (
                ("short", [10.0, 10.0, 20.0, 10.0]),
                ("usable", self.square(60.0, 30.0)),
            )
        ]
        parent = Takeoff(uid="a", condition_uid="c", position=self.square(120.0))
        ((polygon,), _callouts) = self.collect(
            [parent, *cutouts], [self.area_condition()]
        )
        self.assertEqual([len(ring) for ring in polygon.holes], [4])

    def test_missing_scale_factors_in_the_page_information_default_to_one(self):
        takeoff = Takeoff(uid="a", condition_uid="c", position=self.square(12.0))
        info = {k: v for k, v in self.PAGE_INFO.items() if not k.startswith("scale")}
        polygons, _callouts = self.collect(
            [takeoff], [self.area_condition()], page_info=info
        )
        self.assertEqual(
            (polygons[0].scale_factor1, polygons[0].scale_factor2), (1.0, 1.0)
        )

    def test_area_depth_comes_from_a_positive_thickness_only(self):
        takeoff = Takeoff(uid="a", condition_uid="c", position=self.square(12.0))
        for thickness, depth in ((24.0, 2.0), (None, 0.0), (0.0, 0.0), (-6.0, 0.0)):
            with self.subTest(thickness=thickness):
                polygons, _callouts = self.collect(
                    [takeoff], [self.area_condition(thickness=thickness)]
                )
                self.assertAlmostEqual(polygons[0].depth, depth)

    def test_takeoffs_that_cannot_be_drawn_are_left_out(self):
        visible = self.area_condition(uid="v")
        hidden = self.area_condition(uid="x", layer_visible=False)
        takeoffs = [
            Takeoff(uid="1", condition_uid="v", position=self.square(12.0)),
            Takeoff(uid="2", condition_uid="x", position=self.square(12.0)),
            Takeoff(uid="3", condition_uid="unknown", position=self.square(12.0)),
            Takeoff(uid="4", condition_uid="v", position=[0.0, 0.0, 1.0, 1.0]),
            Takeoff(uid="5", condition_uid="v", position=[]),
        ]
        polygons, _callouts = self.collect(takeoffs, [visible, hidden], captions=True)
        self.assertEqual([call[0] for call in self.resolver.calls], ["1"])
        self.assertEqual(len(polygons), 1)

    def test_holes_with_too_few_points_are_ignored_and_the_rest_are_kept(self):
        parent = Takeoff(uid="a", condition_uid="c", position=self.square(120.0))
        good = Takeoff(
            uid="h1",
            condition_uid="c",
            position=self.square(30.0, 10.0),
            parent_uid="a",
            is_negative=True,
        )
        short = Takeoff(
            uid="h2",
            condition_uid="c",
            position=[1.0, 1.0, 2.0, 2.0],
            parent_uid="a",
            is_negative=True,
        )
        polygons, _callouts = self.collect(
            [parent, good, short], [self.area_condition()]
        )
        self.assertEqual([len(ring) for ring in polygons[0].holes], [4])

    def test_captions_carry_the_reference_number_name_and_hole_positions(self):
        parent = Takeoff(uid="a", condition_uid="c", position=self.square(120.0))
        hole = Takeoff(
            uid="h",
            condition_uid="c",
            position=self.square(30.0, 10.0),
            parent_uid="a",
            is_negative=True,
        )
        for condition, label in (
            (self.area_condition(ref_no="R1", name="Slab"), "R1 - Slab"),
            (self.area_condition(ref_no="", name="Slab"), "Slab"),
            (self.area_condition(ref_no="R2", name=""), "R2 - Takeoff"),
            (self.area_condition(ref_no="", name=""), "Takeoff"),
        ):
            with self.subTest(label=label):
                self.resolver.calls.clear()
                polygons, _callouts = self.collect(
                    [parent, hole], [condition], captions=True
                )
                self.assertEqual(
                    self.resolver.calls,
                    [("a", [self.square(30.0, 10.0)], label)],
                )
                caption = polygons[0].caption
                self.assertEqual(
                    (list(caption.lines), caption.label, caption.measurement_types),
                    ([f"line {label}"], label, 3),
                )
        polygons, _callouts = self.collect(
            [parent], [self.area_condition()], captions=False
        )
        self.assertFalse(hasattr(polygons[0], "caption") and polygons[0].caption.lines)

    def test_a_linear_takeoff_is_measured_along_its_length_and_thickness(self):
        condition = Condition(
            uid="c", condition_type=Condition.TYPE_LINEAR, thickness=6.0, height=24.0
        )
        takeoff = Takeoff(uid="t", condition_uid="c", position=[0.0, 0.0, 30.0, 40.0])
        polygons, _callouts = self.collect([takeoff], [condition])
        self.assertAlmostEqual(polygons[0].area_sf, 50.0 * 6.0 / 144.0)
        self.assertAlmostEqual(polygons[0].depth, 2.0)
        self.assertEqual(
            (polygons[0].scale_factor1, polygons[0].scale_factor2), (0.25, 8.0)
        )

    def test_a_linear_takeoff_without_a_usable_thickness_counts_as_one_inch(self):
        takeoff = Takeoff(uid="t", condition_uid="c", position=[0.0, 0.0, 144.0, 0.0])
        for thickness in (None, 0.0, -4.0):
            with self.subTest(thickness=thickness):
                condition = Condition(
                    uid="c", condition_type=Condition.TYPE_LINEAR, thickness=thickness
                )
                polygons, _callouts = self.collect([takeoff], [condition])
                self.assertAlmostEqual(polygons[0].area_sf, 1.0)
                self.assertEqual(polygons[0].depth, 0.0)

    def test_a_linear_takeoff_needs_both_end_points(self):
        condition = Condition(
            uid="c", condition_type=Condition.TYPE_LINEAR, thickness=6.0
        )
        short = Takeoff(uid="t", condition_uid="c", position=[0.0, 0.0, 30.0])
        polygons, _callouts = self.collect([short], [condition])
        self.assertEqual(polygons, [])

    def test_a_count_takeoff_is_sized_from_its_footprint_and_height(self):
        condition = Condition(
            uid="c",
            condition_type=Condition.TYPE_COUNT,
            shape=shapes.SQUARE,
            width=24.0,
            display_size=100.0,
            height=36.0,
        )
        takeoff = Takeoff(uid="t", condition_uid="c", position=[100.0, 200.0])
        polygons, _callouts = self.collect([takeoff], [condition])
        self.assertAlmostEqual(polygons[0].area_sf, 24.0 * 24.0 / 144.0)
        self.assertAlmostEqual(polygons[0].depth, 3.0)
        without_height = Condition(
            uid="c",
            condition_type=Condition.TYPE_COUNT,
            shape=shapes.SQUARE,
            width=24.0,
            display_size=100.0,
        )
        polygons, _callouts = self.collect([takeoff], [without_height])
        self.assertEqual(polygons[0].depth, 0.0)

    def test_a_count_takeoff_without_drawable_vertices_is_left_out(self):
        condition = Condition(
            uid="c",
            condition_type=Condition.TYPE_ATTACHMENT,
            shape=shapes.SQUARE,
            width=24.0,
            display_size=100.0,
        )
        takeoff = Takeoff(uid="t", condition_uid="c", position=[100.0, 200.0])
        with mock.patch(
            "ost_visualizer.presentation.visualization.exporters.pdf_exporter."
            "compute_count_vertices",
            return_value=[],
        ) as vertices:
            polygons, callouts = self.collect([takeoff], [condition], callouts=True)
        self.assertEqual((polygons, callouts), ([], []))
        vertices.assert_called_once()
        polygons, _callouts = self.collect([takeoff], [condition])
        self.assertEqual(len(polygons), 1)

    def test_elevation_callouts_are_collected_for_every_family_when_enabled(self):
        conditions = [
            self.area_condition(uid="area"),
            Condition(uid="line", condition_type=Condition.TYPE_LINEAR, thickness=6.0),
            Condition(
                uid="count",
                condition_type=Condition.TYPE_COUNT,
                shape=shapes.SQUARE,
                width=12.0,
                display_size=100.0,
            ),
        ]
        takeoffs = [
            Takeoff(uid="a", condition_uid="area", position=self.square(12.0)),
            Takeoff(uid="l", condition_uid="line", position=[0.0, 0.0, 30.0, 40.0]),
            Takeoff(uid="n", condition_uid="count", position=[100.0, 200.0]),
        ]
        with mock.patch.object(
            self.exporter, "_build_elevation_callout_text", return_value="callout"
        ) as build:
            _polygons, callouts = self.collect(takeoffs, conditions, callouts=True)
            self.assertEqual(callouts, ["callout"] * 3)
            self.assertEqual(build.call_count, 3)
            build.reset_mock()
            _polygons, callouts = self.collect(takeoffs, conditions, callouts=False)
        self.assertEqual(callouts, [])
        build.assert_not_called()

    def test_triangles_are_the_smallest_exported_area_and_hole(self):
        triangle = [0.0, 0.0, 12.0, 0.0, 6.0, 12.0]
        parent = Takeoff(uid="a", condition_uid="c", position=self.square(120.0))
        hole = Takeoff(
            uid="h",
            condition_uid="c",
            position=triangle,
            parent_uid="a",
            is_negative=True,
        )
        for takeoffs, rings in (
            ([Takeoff(uid="t", condition_uid="c", position=triangle)], None),
            ([parent, hole], [3]),
        ):
            with self.subTest(takeoffs=len(takeoffs)):
                polygons, _callouts = self.collect(takeoffs, [self.area_condition()])
                self.assertEqual(len(polygons), 1)
                self.assertEqual(len(polygons[0].vertices), 3 if rings is None else 4)
                if rings is not None:
                    self.assertEqual([len(ring) for ring in polygons[0].holes], rings)
        two_points = Takeoff(
            uid="t", condition_uid="c", position=[0.0, 0.0, 12.0, 0.0, 6.0]
        )
        polygons, _callouts = self.collect([two_points], [self.area_condition()])
        self.assertEqual(polygons, [])

    def test_fractional_depths_and_thicknesses_are_not_rounded_away(self):
        area = Takeoff(uid="a", condition_uid="c", position=self.square(12.0))
        polygons, _callouts = self.collect([area], [self.area_condition(thickness=0.6)])
        self.assertAlmostEqual(polygons[0].depth, 0.05)
        line = Takeoff(uid="t", condition_uid="c", position=[5.0, 7.0, 125.0, 7.0])
        condition = Condition(
            uid="c", condition_type=Condition.TYPE_LINEAR, thickness=0.5, height=0.6
        )
        polygons, _callouts = self.collect([line], [condition])
        self.assertAlmostEqual(polygons[0].area_sf, 120.0 * 0.5 / 144.0)
        self.assertAlmostEqual(polygons[0].depth, 0.05)

    def test_linear_measurements_use_the_end_points_in_order(self):
        condition = Condition(
            uid="c", condition_type=Condition.TYPE_LINEAR, thickness=6.0
        )
        forward = Takeoff(uid="t", condition_uid="c", position=[5.0, 7.0, 35.0, 47.0])
        reverse = Takeoff(uid="t", condition_uid="c", position=[35.0, 47.0, 5.0, 7.0])
        for takeoff in (forward, reverse):
            polygons, _callouts = self.collect([takeoff], [condition])
            self.assertAlmostEqual(polygons[0].area_sf, 50.0 * 6.0 / 144.0)
        polygons, _callouts = self.collect([forward], [condition])
        # The outline is the 6 inch band (offset 2.4, 1.8 either side) between them.
        expected = OSTCoordinateSystem.ost_to_pdf_coordinates(
            [2.6, 8.8, 7.4, 5.2, 37.4, 45.2, 32.6, 48.8], self.PAGE_INFO
        )
        self.assertEqual(len(polygons[0].vertices), 4)
        for actual, wanted in zip(polygons[0].vertices, expected, strict=False):
            self.assertAlmostEqual(actual[0], wanted[0], places=6)
            self.assertAlmostEqual(actual[1], wanted[1], places=6)

    def test_a_curved_linear_takeoff_exports_its_thick_arc_outline(self):
        condition = Condition(
            uid="c", condition_type=Condition.TYPE_LINEAR, thickness=6.0, height=12.0
        )
        control = [0.0, 0.0, 120.0, 0.0, 60.0, 40.0]
        curved, _callouts = self.collect(
            [Takeoff(uid="t", condition_uid="c", position=control, curve=0)],
            [condition],
        )
        self.assertEqual(len(curved), 1)
        # 25 sampled points on the inner and the outer edge of the arc.
        self.assertEqual(len(curved[0].vertices), 50)
        chord_y = OSTCoordinateSystem.ost_to_pdf_coordinates(
            [0.0, 0.0], self.PAGE_INFO
        )[0][1]
        bulge = max(abs(vertex[1] - chord_y) for vertex in curved[0].vertices)
        self.assertGreater(bulge, 50.0)
        self.assertAlmostEqual(curved[0].depth, 1.0)
        for curve, position in (
            (-1, control),
            (0, control[:4]),
            (-1, control[:4]),
        ):
            with self.subTest(curve=curve, coordinates=len(position)):
                straight, _callouts = self.collect(
                    [
                        Takeoff(
                            uid="t",
                            condition_uid="c",
                            position=position,
                            curve=curve,
                        )
                    ],
                    [condition],
                )
                self.assertEqual(len(straight[0].vertices), 4)
        other_curve, _callouts = self.collect(
            [Takeoff(uid="t", condition_uid="c", position=control, curve=3)],
            [condition],
        )
        self.assertEqual(len(other_curve[0].vertices), 50)

    def test_a_curved_arc_starts_and_ends_at_the_end_points_and_passes_the_control(
        self,
    ):
        condition = Condition(
            uid="c", condition_type=Condition.TYPE_LINEAR, thickness=6.0
        )

        def centre_line(position):
            polygons, _callouts = self.collect(
                [Takeoff(uid="t", condition_uid="c", position=position, curve=0)],
                [condition],
            )
            vertices = polygons[0].vertices
            count = len(vertices) // 2
            return [
                (
                    (vertices[i][0] + vertices[len(vertices) - 1 - i][0]) / 2.0,
                    (vertices[i][1] + vertices[len(vertices) - 1 - i][1]) / 2.0,
                )
                for i in range(count)
            ]

        def pdf(x, y):
            return OSTCoordinateSystem.ost_to_pdf_coordinates([x, y], self.PAGE_INFO)[0]

        start, end = pdf(10.0, 20.0), pdf(130.0, 50.0)
        # Six values: the sixth pair is a point the arc passes through.
        line = centre_line([10.0, 20.0, 130.0, 50.0, 80.0, 90.0])
        self.assertAlmostEqual(line[0][0], start[0], places=6)
        self.assertAlmostEqual(line[0][1], start[1], places=6)
        self.assertAlmostEqual(line[-1][0], end[0], places=6)
        self.assertAlmostEqual(line[-1][1], end[1], places=6)
        control = pdf(80.0, 90.0)
        self.assertLess(min(math.dist(point, control) for point in line), 3.0)
        # Seven values: the last one is a sagitta that replaces the control pair
        # (junk control coordinates must not matter), measured to the left of the
        # direction of travel: chord mid (70, 35), unit normal (-0.2425, 0.9701).
        junk_a = centre_line([10.0, 20.0, 130.0, 50.0, 999.0, 999.0, 15.0])
        junk_b = centre_line([10.0, 20.0, 130.0, 50.0, -5.0, 7.0, 15.0])
        self.assertEqual(junk_a, junk_b)
        apex = pdf(70.0 + 15.0 * 0.24253563, 35.0 - 15.0 * 0.97014250)
        self.assertLess(min(math.dist(point, apex) for point in junk_a), 0.5)
        opposite = centre_line([10.0, 20.0, 130.0, 50.0, -5.0, 7.0, -15.0])
        mirrored = pdf(70.0 - 15.0 * 0.24253563, 35.0 + 15.0 * 0.97014250)
        self.assertLess(min(math.dist(point, mirrored) for point in opposite), 0.5)

    def test_triangular_count_markers_keep_all_three_vertices(self):
        condition = Condition(
            uid="c",
            condition_type=Condition.TYPE_COUNT,
            shape=shapes.TRIANGLE,
            width=24.0,
            depth=24.0,
            display_size=100.0,
        )
        polygons, _callouts = self.collect(
            [Takeoff(uid="t", condition_uid="c", position=[100.0, 200.0])],
            [condition],
        )
        self.assertEqual([len(polygon.vertices) for polygon in polygons], [3])

    def test_degenerate_linear_and_unsupported_takeoffs_are_left_out(self):
        linear = Condition(uid="l", condition_type=Condition.TYPE_LINEAR, thickness=6.0)
        count = Condition(
            uid="n",
            condition_type=Condition.TYPE_COUNT,
            shape=shapes.SQUARE,
            width=12.0,
            display_size=100.0,
        )
        unsupported = [
            Condition(uid=f"u{kind}", condition_type=kind, width=12.0)
            for kind in (4, 5, -1)
        ]
        takeoffs = [
            Takeoff(uid="zero", condition_uid="l", position=[5.0, 5.0, 5.0, 5.0]),
            Takeoff(uid="point", condition_uid="n", position=[3.0]),
            Takeoff(uid="line-point", condition_uid="l", position=[3.0, 4.0]),
            Takeoff(uid="short-line", condition_uid="l", position=[3.0]),
        ] + [
            Takeoff(
                uid=f"x{kind.condition_type}",
                condition_uid=kind.uid,
                position=[1.0, 2.0, 3.0, 4.0],
            )
            for kind in unsupported
        ]
        polygons, _callouts = self.collect(takeoffs, [linear, count, *unsupported])
        self.assertEqual(polygons, [])

    def test_a_count_takeoff_is_drawn_around_its_own_position(self):
        condition = Condition(
            uid="c",
            condition_type=Condition.TYPE_COUNT,
            shape=shapes.SQUARE,
            width=24.0,
            display_size=100.0,
        )
        for kind in (Condition.TYPE_COUNT, Condition.TYPE_ATTACHMENT):
            with self.subTest(kind=kind):
                condition.condition_type = kind
                polygons, _callouts = self.collect(
                    [Takeoff(uid="t", condition_uid="c", position=[100.0, 200.0])],
                    [condition],
                )
                self.assertEqual(len(polygons), 1)
                vertices = polygons[0].vertices
                centre = OSTCoordinateSystem.ost_to_pdf_coordinates(
                    [100.0, 200.0], self.PAGE_INFO
                )[0]
                self.assertAlmostEqual(
                    sum(vertex[0] for vertex in vertices) / len(vertices), centre[0]
                )
                self.assertAlmostEqual(
                    sum(vertex[1] for vertex in vertices) / len(vertices), centre[1]
                )

    def test_a_condition_without_a_type_is_a_linear_condition(self):
        condition = Condition(uid="c", condition_type=None, thickness=6.0)
        takeoff = Takeoff(
            uid="t", condition_uid="c", position=[0.0, 0.0, 30.0, 40.0, 60.0, 80.0]
        )
        polygons, _callouts = self.collect([takeoff], [condition])
        self.assertEqual(len(polygons), 1)
        self.assertEqual(len(polygons[0].vertices), 4)
        self.assertAlmostEqual(polygons[0].area_sf, 50.0 * 6.0 / 144.0)

    def test_non_area_captions_carry_the_resolved_label(self):
        takeoffs = {
            "linear": Takeoff(
                uid="l", condition_uid="linear", position=[0.0, 0.0, 30.0, 40.0]
            ),
            "count": Takeoff(uid="n", condition_uid="count", position=[100.0, 200.0]),
        }
        for ref_no, name, label in (
            ("R1", "Wall", "R1 - Wall"),
            ("", "Wall", "Wall"),
            ("R2", "", "R2 - Takeoff"),
            ("", "", "Takeoff"),
        ):
            conditions = [
                Condition(
                    uid="linear",
                    condition_type=Condition.TYPE_LINEAR,
                    thickness=6.0,
                    ref_no=ref_no,
                    name=name,
                ),
                Condition(
                    uid="count",
                    condition_type=Condition.TYPE_COUNT,
                    shape=shapes.SQUARE,
                    width=12.0,
                    display_size=100.0,
                    ref_no=ref_no,
                    name=name,
                ),
            ]
            with self.subTest(label=label):
                self.resolver.calls.clear()
                polygons, _callouts = self.collect(
                    list(takeoffs.values()), conditions, captions=True
                )
                self.assertEqual(
                    self.resolver.calls,
                    [("l", [], label), ("n", [], label)],
                )
                for polygon in polygons:
                    self.assertEqual(
                        (list(polygon.caption.lines), polygon.caption.label),
                        ([f"line {label}"], label),
                    )
        self.resolver.calls.clear()
        polygons, _callouts = self.collect(
            list(takeoffs.values()), conditions, captions=False
        )
        self.assertEqual(self.resolver.calls, [])
        self.assertEqual(len(polygons), 2)
        self.assertEqual([list(p.caption.lines) for p in polygons], [[], []])

    def test_takeoff_colours_come_from_the_colour_map_or_the_condition_fill(self):
        condition = self.area_condition(color_fill=0x00FF0000)
        takeoff = Takeoff(uid="a", condition_uid="c", position=self.square(12.0))
        mapped = {"c": ColorWithOpacity("#336699", 0.25)}
        polygons, _callouts = self.collect([takeoff], [condition], color_map=mapped)
        self.assertEqual(polygons[0].color, [0x33, 0x66, 0x99])
        self.assertEqual(polygons[0].fill_opacity, 0.25)
        # The Condition's own fill (BGR integer) at the default 50 % opacity is
        # the fallback when the map is absent, empty, or lacks the Condition.
        for color_map in (
            None,
            {},
            {"other": ColorWithOpacity("#336699", 0.25)},
        ):
            with self.subTest(color_map=color_map):
                polygons, _callouts = self.collect(
                    [takeoff], [condition], color_map=color_map
                )
                self.assertEqual(polygons[0].color, [0, 0, 255])
                self.assertEqual(polygons[0].fill_opacity, 0.5)
        linear = Condition(
            uid="c",
            condition_type=Condition.TYPE_LINEAR,
            thickness=6.0,
            color_fill=0x0000FF00,
        )
        line = Takeoff(uid="t", condition_uid="c", position=[0.0, 0.0, 30.0, 40.0])
        polygons, _callouts = self.collect([line], [linear])
        self.assertEqual(
            (polygons[0].color, polygons[0].fill_opacity), ([0, 255, 0], 0.5)
        )

    def test_takeoffs_outside_the_selected_page_area_use_the_inactive_colour(self):
        condition = self.area_condition(color_fill=0x00FF0000)
        mapped = {"c": ColorWithOpacity("#336699", 0.25)}
        inside = Takeoff(
            uid="in",
            condition_uid="c",
            position=self.square(12.0),
            page_uid="p",
            area_uid="selected",
        )
        outside = Takeoff(
            uid="out",
            condition_uid="c",
            position=self.square(12.0),
            page_uid="p",
            area_uid="other",
        )
        polygons, _callouts = self.collect(
            [inside, outside],
            [condition],
            color_map=mapped,
            area_selections={"p": "selected"},
            inactive_color="#0a0b0c",
        )
        self.assertEqual(
            [(polygon.color, polygon.fill_opacity) for polygon in polygons],
            [([0x33, 0x66, 0x99], 0.25), ([0x0A, 0x0B, 0x0C], 0.25)],
        )

    def test_takeoffs_whose_outline_cannot_be_converted_are_left_out(self):
        class NoCoordinates:
            @staticmethod
            def parse_position(position):
                return list(position)

            @staticmethod
            def ost_to_pdf_coordinates(_position, _page_info):
                return [(1.0, 1.0), (2.0, 2.0)]

        self.exporter._coord_system = NoCoordinates()
        conditions = [
            self.area_condition(uid="a"),
            Condition(uid="l", condition_type=Condition.TYPE_LINEAR, thickness=6.0),
            Condition(
                uid="n",
                condition_type=Condition.TYPE_COUNT,
                shape=shapes.SQUARE,
                width=12.0,
                display_size=100.0,
            ),
        ]
        takeoffs = [
            Takeoff(uid="a", condition_uid="a", position=self.square(12.0)),
            Takeoff(uid="l", condition_uid="l", position=[0.0, 0.0, 30.0, 40.0]),
            Takeoff(uid="n", condition_uid="n", position=[100.0, 200.0]),
        ]
        polygons, callouts = self.collect(takeoffs, conditions, callouts=True)
        self.assertEqual((polygons, callouts), ([], []))
        hole = Takeoff(
            uid="h",
            condition_uid="a",
            position=self.square(3.0),
            parent_uid="a",
            is_negative=True,
        )
        polygons, _callouts = self.collect([takeoffs[0], hole], conditions[:1])
        self.assertEqual(polygons, [])

    def test_a_hole_whose_outline_comes_back_short_is_dropped_but_the_area_is_kept(
        self,
    ):
        class ShortHoles:
            @staticmethod
            def parse_position(position):
                return list(position)

            @staticmethod
            def ost_to_pdf_coordinates(position, _page_info):
                points = [
                    (position[i], position[i + 1]) for i in range(0, len(position), 2)
                ]
                return points[:2] if len(points) == _SHORT_HOLE_POINT_COUNT else points

        self.exporter._coord_system = ShortHoles()
        parent = Takeoff(uid="a", condition_uid="c", position=self.square(120.0))
        hole = Takeoff(
            uid="h",
            condition_uid="c",
            position=[10.0, 10.0, 30.0, 10.0, 20.0, 30.0],
            parent_uid="a",
            is_negative=True,
        )
        polygons, _callouts = self.collect([parent, hole], [self.area_condition()])
        self.assertEqual(len(polygons), 1)
        self.assertEqual(len(polygons[0].vertices), 4)
        self.assertEqual(polygons[0].holes, [])

    def test_the_elevation_callout_is_a_fixed_size_box_centred_on_the_takeoff(self):
        exporter = self.exporter
        condition = Condition(uid="c", condition_type=Condition.TYPE_AREA)
        takeoff = Takeoff(uid="t", condition_uid="c", position=self.square(12.0))
        resolved = SimpleNamespace(x=300.0, y=400.0, lines=("A", "B"))
        with mock.patch(
            "ost_visualizer.presentation.visualization.exporters.pdf_exporter."
            "resolve_elevation_callout",
            return_value=resolved,
        ) as resolve:
            box = exporter._build_elevation_callout_text(
                condition, takeoff, [], [(0, 0), (4, 0), (4, 4)], color="#102030"
            )
        resolve.assert_called_once()
        self.assertEqual((box.min_x, box.max_x), (210.0, 390.0))
        self.assertEqual((box.min_y, box.max_y), (374.0, 426.0))
        self.assertEqual(box.content, "A\nB")
        self.assertEqual(box.color, [0x10, 0x20, 0x30])
        self.assertEqual(box.font_size, 10.0)
        with mock.patch(
            "ost_visualizer.presentation.visualization.exporters.pdf_exporter."
            "resolve_elevation_callout",
            return_value=None,
        ):
            self.assertIsNone(
                exporter._build_elevation_callout_text(
                    condition, takeoff, [], [(0, 0), (4, 0), (4, 4)]
                )
            )


class PdfExportOverlayPlacementTests(unittest.TestCase):
    @staticmethod
    def page(**overrides):
        values = {
            "uid": "p",
            "name": "P",
            "width_pts": 612.0,
            "height_pts": 792.0,
            "scale_factor1": 0.125,
            "scale_factor2": 9.0,
            "overlay_image_path": "overlay.png",
            "overlay_rect": (0.0, 0.0, 612.0, 792.0),
        }
        values.update(overrides)
        return Page(**values)

    def matches(self, **overrides):
        return PDFExporter._overlay_rect_matches_page(self.page(**overrides))

    def test_an_overlay_covering_the_page_within_three_points_is_used_directly(self):
        self.assertTrue(self.matches())
        self.assertTrue(self.matches(overlay_rect=(3.0, 0.0, 612.0, 792.0)))
        self.assertFalse(self.matches(overlay_rect=(3.01, 0.0, 612.0, 792.0)))
        self.assertTrue(self.matches(overlay_rect=(-3.0, 0.0, 612.0, 792.0)))
        self.assertFalse(self.matches(overlay_rect=(-3.01, 0.0, 612.0, 792.0)))
        self.assertTrue(self.matches(overlay_rect=(0.0, 3.0, 612.0, 792.0)))
        self.assertFalse(self.matches(overlay_rect=(0.0, 3.01, 612.0, 792.0)))
        self.assertTrue(self.matches(overlay_rect=(0.0, 0.0, 615.0, 792.0)))
        self.assertFalse(self.matches(overlay_rect=(0.0, 0.0, 615.01, 792.0)))
        self.assertFalse(self.matches(overlay_rect=(0.0, 0.0, 608.99, 792.0)))
        self.assertTrue(self.matches(overlay_rect=(0.0, 0.0, 612.0, 795.0)))
        self.assertFalse(self.matches(overlay_rect=(0.0, 0.0, 612.0, 795.01)))
        self.assertFalse(self.matches(overlay_rect=(0.0, 0.0, 612.0, 788.99)))

    def test_a_turned_page_is_compared_unturned(self):
        for rotation in (0, 90, 180, 270):
            with self.subTest(rotation=rotation):
                self.assertTrue(self.matches(rotation=rotation))
                self.assertFalse(
                    self.matches(
                        rotation=rotation, overlay_rect=(0.0, 0.0, 792.0, 612.0)
                    )
                )

    def used_directly(self, size, drawing=(612.0, 792.0), **overrides):
        exporter = PDFExporter(
            OSTCoordinateSystem(),
            ColorService(),
            TakeoffDomainService(),
            UOMDomainService(),
            object(),
        )
        geometry = SimpleNamespace(
            visible_box=(0.0, 0.0, *size),
            user_unit=1.0,
            rotation=0,
        )
        exporter._writer = SimpleNamespace(get_page_geometries=lambda _path: [geometry])
        return exporter._overlay_is_used_directly(
            self.page(**{"overlay_image_path": "overlay.pdf", **overrides}),
            {"width": drawing[0], "height": drawing[1]},
        )

    def test_an_overlay_pdf_is_used_directly_only_with_the_proportions_of_the_page(
        self,
    ):
        for size, direct in (
            ((612.0, 792.0), True),
            ((306.0, 396.0), True),
            ((612.0, 789.0), True),
            ((612.0, 788.9), False),
            ((609.0, 792.0), True),
            ((608.9, 792.0), False),
            ((792.0, 612.0), False),
        ):
            for shown in ({}, {"rotation": 90}, {"rotation": 90, "flip_x": True}):
                with self.subTest(size=size, shown=shown):
                    self.assertIs(self.used_directly(size, **shown), direct)
        self.assertTrue(
            self.used_directly((792.0, 612.0), overlay_image_path="overlay.tif")
        )
        self.assertTrue(
            self.used_directly((792.0, 612.0), overlay_rect=(0.0, 0.0, 0.0, 0.0))
        )
        self.assertFalse(
            self.used_directly((612.0, 792.0), overlay_rect=(9.0, 0.0, 612.0, 792.0))
        )

    def test_the_drawing_not_the_stored_page_decides_if_the_overlay_fills_it(self):
        stored = (0.0, 0.0, 612.0, 792.0)
        for drawing, rect, direct in (
            ((615.0, 792.0), stored, True),
            ((615.1, 792.0), stored, False),
            ((612.0, 789.0), stored, True),
            ((612.0, 788.9), stored, False),
            ((637.5, 825.0), stored, False),
            ((637.5, 825.0), (0.0, 0.0, 637.5, 825.0), True),
        ):
            for overlay in ("overlay.pdf", "overlay.tif"):
                for rotation in (0, 90):
                    with self.subTest(
                        drawing=drawing, rect=rect, overlay=overlay, rotation=rotation
                    ):
                        self.assertIs(
                            self.used_directly(
                                rect[2:],
                                drawing,
                                overlay_image_path=overlay,
                                overlay_rect=rect,
                                rotation=rotation,
                            ),
                            direct,
                        )

    def test_the_overlay_pdf_is_measured_against_the_drawing_it_fills(self):
        drawing = (637.5, 825.0)
        rect = (0.0, 0.0, *drawing)
        self.assertTrue(self.used_directly((306.0, 396.0), drawing, overlay_rect=rect))
        self.assertFalse(self.used_directly((612.0, 825.0), drawing, overlay_rect=rect))

    def test_an_overlay_without_a_size_yet_counts_as_matching(self):
        for rect in (
            (10.0, 10.0, 0.0, 792.0),
            (10.0, 10.0, 612.0, 0.0),
            (10.0, 10.0, 0.0, 0.0),
        ):
            with self.subTest(rect=rect):
                self.assertTrue(self.matches(overlay_rect=rect))

    def test_a_rotated_or_unscaled_overlay_needs_the_rendered_path(self):
        self.assertTrue(self.matches(overlay_rotation=1e-6))
        self.assertFalse(self.matches(overlay_rotation=2e-6))
        self.assertFalse(self.matches(overlay_rotation=-2e-6))
        self.assertFalse(self.matches(deskew_rotation_overlay=2e-6))
        self.assertFalse(
            self.matches(overlay_rotation=1e-6, deskew_rotation_overlay=1e-6)
        )
        self.assertTrue(
            self.matches(overlay_rotation=1e-6, deskew_rotation_overlay=-1e-6)
        )
        self.assertFalse(self.matches(scale_factor1=0.0))


class PdfElevationCalloutTests(unittest.TestCase):
    def setUp(self):
        uom_service = UOMDomainService()
        self.exporter = PDFExporter(
            OSTCoordinateSystem(),
            ColorService(),
            TakeoffDomainService(),
            uom_service,
            AnnotationCaptionResolver(uom_service),
        )
        self.condition = _elevation_support__area_condition(layer_uid="layer-1")
        self.takeoff = _elevation_support__area_takeoff()
        self.page_info = {
            "scale_factor1": 1.0,
            "scale_factor2": 1.0,
            "rotation": 0,
            "flip_x": False,
            "flip_y": False,
            "width": 612.0,
            "height": 792.0,
            "view_scale": 2.0,
        }

    def test_disabled_pdf_callouts_add_no_text_and_skip_resolution(self):
        with mock.patch.object(
            self.exporter, "_build_elevation_callout_text", autospec=True
        ) as callout_adapter:
            polygons, callouts = self.exporter._collect_takeoffs(
                [self.takeoff],
                {self.condition.uid: self.condition},
                self.page_info,
                inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
                caption_settings=AnnotationCaptionSettingsDto(False, ()),
                elevation_callouts_enabled=False,
            )
        self.assertEqual(len(polygons), 1)
        self.assertEqual(callouts, [])
        callout_adapter.assert_not_called()

    def test_enabled_pdf_callout_uses_existing_textbox_data_with_shared_lines(self):
        polygons, callouts = self.exporter._collect_takeoffs(
            [self.takeoff],
            {self.condition.uid: self.condition},
            self.page_info,
            inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
            caption_settings=AnnotationCaptionSettingsDto(False, ()),
            elevation_callouts_enabled=True,
            elevation_callout_color="#abcdef",
        )
        self.assertEqual(len(polygons), 1)
        self.assertEqual(len(callouts), 1)
        callout = callouts[0]
        self.assertIsInstance(callout, ost_pdf_writer.TextAnnotationData)
        self.assertEqual(
            callout.content.splitlines(),
            _elevation_support__EXPECTED_PDF_CALLOUT_LINES,
        )
        self.assertEqual(callout.text_align, "center")
        self.assertEqual(callout.font_size, 10.0)
        self.assertEqual(callout.color, [171, 205, 239])
        vertices = polygons[0].vertices
        center_x = (
            min(point[0] for point in vertices) + max(point[0] for point in vertices)
        ) / 2.0
        center_y = (
            min(point[1] for point in vertices) + max(point[1] for point in vertices)
        ) / 2.0
        self.assertEqual((callout.min_x + callout.max_x) / 2.0, center_x)
        self.assertEqual((callout.min_y + callout.max_y) / 2.0, center_y)

    def test_export_adds_resolved_callout_to_existing_page_text_pipeline(self):
        writer = _elevation_support__CapturingPdfWriter()
        self.exporter._writer = writer
        page = Page(
            uid="page-1",
            name="Page 1",
            width_pts=612.0,
            height_pts=792.0,
        )
        result = self.exporter.export(
            [
                PageExportData(
                    page=page,
                    bid_takeoffs=[self.takeoff],
                    bid_conditions={self.condition.uid: self.condition},
                )
            ],
            os.path.join(self.enterContext(tempfile.TemporaryDirectory()), "out.pdf"),
            Config.DISPLAY_MODE_ORIGINAL,
            False,
            AnnotationCaptionSettingsDto(False, ()),
            PdfElevationCallouts(enabled=True),
            inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
        )
        self.assertTrue(result.success)
        self.assertEqual(len(writer.pages), 1)
        self.assertEqual(len(writer.pages[0].texts), 1)
        self.assertEqual(
            writer.pages[0].texts[0].content.splitlines(),
            _elevation_support__EXPECTED_PDF_CALLOUT_LINES,
        )

    def export_page(
        self,
        takeoffs,
        conditions,
        callouts,
        captions=_overlay_export_support__DISABLED_CAPTION_SETTINGS,
        **options,
    ):
        writer = _elevation_support__CapturingPdfWriter()
        self.exporter._writer = writer
        page = Page(uid="page-1", name="A1", width_pts=612.0, height_pts=792.0)
        result = self.exporter.export(
            [
                PageExportData(
                    page=page,
                    bid_takeoffs=takeoffs,
                    bid_conditions={item.uid: item for item in conditions},
                )
            ],
            os.path.join(self.enterContext(tempfile.TemporaryDirectory()), "out.pdf"),
            Config.DISPLAY_MODE_ORIGINAL,
            False,
            captions,
            callouts,
            **{
                "inactive_object_color": Config.DEFAULT_INACTIVE_OBJECT_COLOR,
                **options,
            },
        )
        self.assertTrue(result.success, result.error_message)
        return result, writer.pages[0]

    def test_export_uses_the_selected_area_and_the_callout_settings_and_color(self):
        self.condition.color_fill = 0x00FF0000
        outside = _elevation_support__area_takeoff(uid="outside", area_uid="area-2")
        _result, page = self.export_page(
            [self.takeoff, outside],
            [self.condition],
            PdfElevationCallouts(
                enabled=True,
                settings=ElevationCalloutSettings(
                    include_condition=True,
                    include_top=False,
                    include_bottom=False,
                    include_cubic_yards=False,
                ),
                color="#abcdef",
            ),
            page_area_selections={"page-1": "area-1"},
            inactive_object_color="#0a0b0c",
        )
        self.assertEqual(page.takeoffs[1].color, [0x0A, 0x0B, 0x0C])
        self.assertNotEqual(page.takeoffs[0].color, page.takeoffs[1].color)
        self.assertEqual(
            [(text.content, text.color) for text in page.texts],
            [("F9", [0xAB, 0xCD, 0xEF])] * 2,
        )

    def test_captions_leave_out_every_number_that_needs_an_invalid_size(self):
        linear, area, count, attachment = (
            Condition.TYPE_LINEAR,
            Condition.TYPE_AREA,
            Condition.TYPE_COUNT,
            Condition.TYPE_ATTACHMENT,
        )
        sloped = {"L", "A", "V", "WA", "Slope"}
        lines = {
            area: ["L", "A", "V", "D", "WA", "W", "H", "Slope"],
            linear: ["L", "A", "V", "D", "WA", "W", "H", "Slope"],
            count: ["A", "V", "D", "WA", "W", "H"],
            attachment: ["A", "V", "D", "WA", "W", "H"],
        }
        no_callout, no_volume, whole_callout = 4, 1, 0
        cases = [
            (area, "thickness", {"V", "D", "WA"}, no_callout),
            (area, "height", set(), whole_callout),
            (linear, "height", {"V", "D", "WA"}, no_callout),
            (linear, "depth", set(), whole_callout),
        ]
        for condition_type in (area, linear):
            cases += [
                (condition_type, "rise", sloped, no_volume),
                (condition_type, "run", sloped, no_volume),
            ]
        for condition_type in (count, attachment):
            cases += [
                (condition_type, "height", {"V", "D", "WA"}, no_callout),
                (condition_type, "depth", {"A", "V", "WA", "H"}, no_volume),
                (condition_type, "rise", set(), whole_callout),
            ]
        cases += [
            (condition_type, "round_up", set(), no_volume) for condition_type in lines
        ]
        good = {
            "thickness": 6.0,
            "height": 24.0,
            "width": 36.0,
            "depth": 48.0,
            "rise": 5.0,
            "run": 12.0,
            "round_up": 0.0,
        }
        settings = AnnotationCaptionSettingsDto(True, tuple(AnnotationCaptionId))

        def texts(condition_type, sizes):
            condition = Condition(
                uid="c",
                name="Mark @B 10'",
                condition_type=condition_type,
                round_quantity=True,
                **sizes,
            )
            takeoff = Takeoff(
                uid="t",
                condition_uid="c",
                page_uid="page-1",
                position={
                    linear: [0.0, 0.0, 120.0, 50.0],
                    area: [0.0, 0.0, 120.0, 0.0, 120.0, 60.0, 0.0, 60.0],
                }.get(condition_type, [60.0, 60.0]),
            )
            result, page = self.export_page(
                [takeoff],
                [condition],
                PdfElevationCallouts(enabled=True),
                captions=settings,
            )
            self.assertEqual(result.warnings, ())
            caption = list(page.takeoffs[0].caption.lines)
            callout = page.texts[0].content.splitlines() if page.texts else []
            return caption, callout, page.takeoffs[0].depth

        def name(line):
            return line.split(" = ")[0]

        for condition_type, field, missing, missing_callout_lines in cases:
            caption, callout, depth = texts(condition_type, good)
            self.assertEqual(
                [name(line) for line in caption],
                ["Mark @B 10'", *lines[condition_type]],
            )
            self.assertEqual(len(callout), 4)
            for value in (math.nan, math.inf, -math.inf, 1.0e200):
                with self.subTest(
                    condition_type=condition_type, field=field, value=value
                ):
                    actual = texts(condition_type, {**good, field: value})
                    self.assertEqual(
                        actual[0],
                        [line for line in caption if name(line) not in missing],
                    )
                    self.assertEqual(actual[1], callout[: 4 - missing_callout_lines])
                    self.assertEqual(actual[2], 0.0 if "D" in missing else depth)

    def test_a_rounding_step_that_is_not_used_changes_nothing(self):
        callouts = PdfElevationCallouts(enabled=True)
        _result, expected = self.export_page([self.takeoff], [self.condition], callouts)
        self.condition.round_up = math.nan
        _result, page = self.export_page([self.takeoff], [self.condition], callouts)
        self.assertEqual(page.texts[0].content, expected.texts[0].content)

    def test_marks_without_a_stored_size_are_exported(self):
        self.condition.thickness = None
        count = Condition(
            uid="count",
            condition_type=Condition.TYPE_COUNT,
            shape=shapes.RECTANGLE,
            width=None,
            depth=None,
        )
        marker = Takeoff(
            uid="marker",
            condition_uid="count",
            page_uid="page-1",
            position=[60.0, 60.0],
        )
        note = BidAnnotation(
            uid="note",
            annotation_type=ANNOTATION_TYPE_TEXT,
            page_uid="page-1",
            position=[60.0, 70.0, 30.0, 20.0],
            color="#0000ff",
            width=None,
            properties={"Text": "Note"},
        )
        result, page = self.export_page(
            [self.takeoff, marker],
            [self.condition, count],
            PdfElevationCallouts(enabled=False),
            bid_annotations=[note],
        )
        self.assertEqual(result.warnings, ())
        self.assertEqual([item.depth for item in page.takeoffs], [0.0, 0.0])
        self.assertEqual([item.content for item in page.texts], ["Note"])

    def note(self, text):
        return BidAnnotation(
            uid="note",
            annotation_type=ANNOTATION_TYPE_TEXT,
            page_uid="page-1",
            position=[60.0, 70.0, 30.0, 20.0],
            color="#0000ff",
            properties={"Text": text},
        )

    def test_characters_drawn_as_a_question_mark_give_one_warning_per_page(self):
        captions = AnnotationCaptionSettingsDto(True, tuple(AnnotationCaptionId))
        warning = PDF_EXPORTER_MESSAGE_SOME_CHARACTERS_ON_PAGE_WERE_DRAWN_AS.format(
            page_name="A1"
        )
        for name, condition_name, note, warnings in (
            ("plain text", "Slab?", "Why?", ()),
            ("letters of the font", "Losa \u00f1", "\u20ac 5\u2032", ()),
            ("a note", "Slab", "\u03a9", (warning,)),
            ("a takeoff label", "\u4e2d", "Note", (warning,)),
            ("both", "\u4e2d", "\u03a9 \u03a9", (warning,)),
        ):
            with self.subTest(name):
                self.condition.name = condition_name
                result, _page = self.export_page(
                    [self.takeoff],
                    [self.condition],
                    PdfElevationCallouts(enabled=False),
                    captions,
                    bid_annotations=[self.note(note)],
                )
                self.assertEqual(result.warnings, warnings)

    def test_every_label_and_note_of_a_page_is_checked_for_question_marks(self):
        captions = AnnotationCaptionSettingsDto(True, tuple(AnnotationCaptionId))
        plain = _elevation_support__area_condition(layer_uid="layer-1")
        plain.uid, plain.name = "plain", "Slab"
        self.condition.name = "\u4e2d"
        plain_takeoff = _elevation_support__area_takeoff(uid="plain-takeoff")
        plain_takeoff.condition_uid = plain.uid
        warning = PDF_EXPORTER_MESSAGE_SOME_CHARACTERS_ON_PAGE_WERE_DRAWN_AS.format(
            page_name="A1"
        )
        for name, takeoffs, notes in (
            ("first label", [self.takeoff, plain_takeoff], []),
            ("last label", [plain_takeoff, self.takeoff], []),
            ("first note", [], ["\u03a9", "Note"]),
            ("last note", [], ["Note", "\u03a9"]),
        ):
            with self.subTest(name):
                result, page = self.export_page(
                    takeoffs,
                    [self.condition, plain],
                    PdfElevationCallouts(enabled=False),
                    captions,
                    bid_annotations=[self.note(text) for text in notes],
                )
                self.assertEqual(
                    (len(page.takeoffs), [text.content for text in page.texts]),
                    (len(takeoffs), notes),
                )
                self.assertEqual(result.warnings, (warning,))

    def test_characters_that_are_not_drawn_give_no_warning(self):
        highlight = self.note("\u03a9")
        highlight.annotation_type = ANNOTATION_TYPE_HIGHLIGHT
        self.condition.name = "\u4e2d"
        result, page = self.export_page(
            [self.takeoff],
            [self.condition],
            PdfElevationCallouts(enabled=False),
            bid_annotations=[highlight],
        )
        self.assertEqual((len(page.takeoffs), len(page.highlights)), (1, 1))
        self.assertEqual(result.warnings, ())

    def test_the_text_of_an_elevation_callout_is_checked_too(self):
        self.condition.name = "\u4e2d @T 10' 0\""
        result, page = self.export_page(
            [self.takeoff], [self.condition], PdfElevationCallouts(enabled=True)
        )
        self.assertIn("\u4e2d", page.texts[0].content)
        self.assertEqual(len(result.warnings), 1)

    def test_marks_on_a_page_with_a_scale_of_zero_are_exported_at_scale_one(self):
        def exported(scale):
            writer = _elevation_support__CapturingPdfWriter()
            self.exporter._writer = writer
            page = Page(
                uid="page-1",
                name="A1",
                width_pts=612.0,
                height_pts=792.0,
                scale_factor1=scale,
                scale_factor2=scale,
            )
            result = self.exporter.export(
                [
                    PageExportData(
                        page=page,
                        bid_takeoffs=[self.takeoff],
                        bid_conditions={self.condition.uid: self.condition},
                    )
                ],
                os.path.join(
                    self.enterContext(tempfile.TemporaryDirectory()), "out.pdf"
                ),
                Config.DISPLAY_MODE_ORIGINAL,
                False,
                AnnotationCaptionSettingsDto(False, ()),
                PdfElevationCallouts(enabled=False),
                inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
                bid_annotations=[self.note("Note")],
            )
            (page_data,) = writer.pages
            (note,) = page_data.texts
            (area,) = page_data.takeoffs
            return (
                result.warnings,
                [tuple(vertex) for vertex in area.vertices],
                (note.min_x, note.min_y, note.max_x, note.max_y),
            )

        self.assertEqual(exported(0.0), exported(1.0))
        self.assertEqual(exported(0.0)[0], ())

    def test_cutouts_go_with_their_area_and_a_lost_cutout_has_its_own_warning(self):
        def square(start, side):
            end = start + side
            return [start, start, end, start, end, end, start, end]

        def takeoff(uid, start, side, parent="0", condition="condition-1"):
            return Takeoff(
                uid=uid,
                condition_uid=condition,
                page_uid="page-1",
                position=[*square(start, side)[:-1], math.nan]
                if uid.startswith("bad")
                else square(start, side),
                parent_uid=parent,
            )

        def line(uid, parent):
            return Takeoff(
                uid=uid,
                condition_uid="line",
                page_uid="page-1",
                position=[0.0, 0.0, 12.0, 0.0],
                parent_uid=parent,
            )

        conditions = [
            self.condition,
            _elevation_support__area_condition(uid="hidden", layer_visible=False),
            Condition(uid="line", condition_type=Condition.TYPE_LINEAR, thickness=12.0),
        ]
        one_mark = (
            "One takeoff or annotation on page A1 was left out of the PDF because its "
            "position or size is not valid."
        )
        one_cutout = (
            "A cutout on page A1 was left out, so the area around it is shown larger "
            "than it is."
        )
        two_cutouts = (
            "2 cutouts on page A1 were left out, so the areas around them are shown "
            "larger than they are."
        )
        area = takeoff("area", 0.0, 120.0)
        other = takeoff("other", 200.0, 24.0)
        for name, takeoffs, polygons, warnings, logged in (
            (
                "valid cutout",
                [area, takeoff("cutout", 12.0, 12.0, "area")],
                [(99.0, 1)],
                (),
                "",
            ),
            (
                "cutouts of an invalid area, at every depth and in any order",
                [
                    takeoff("inner", 14.0, 2.0, "cutout"),
                    takeoff("cutout", 12.0, 12.0, "bad"),
                    takeoff("second", 48.0, 12.0, "bad"),
                    takeoff("bad", 0.0, 120.0),
                    other,
                ],
                [(4.0, 0)],
                (one_mark,),
                "bad",
            ),
            (
                "invalid cutout of an invalid area",
                [
                    takeoff("bad", 0.0, 120.0),
                    takeoff("bad cutout", 12.0, 12.0, "bad"),
                    other,
                ],
                [(4.0, 0)],
                (one_mark,),
                "bad",
            ),
            (
                "invalid cutout with a cutout of its own",
                [
                    area,
                    takeoff("bad cutout", 12.0, 12.0, "area"),
                    takeoff("inner", 14.0, 2.0, "bad cutout"),
                ],
                [(100.0, 0)],
                (one_cutout,),
                "bad cutout",
            ),
            (
                "invalid cutouts beside a valid one and an invalid area",
                [
                    area,
                    takeoff("bad 1", 12.0, 12.0, "area"),
                    takeoff("cutout", 48.0, 12.0, "area"),
                    takeoff("bad 2", 72.0, 12.0, "area"),
                    takeoff("bad area", 200.0, 24.0),
                ],
                [(99.0, 1)],
                (one_mark, two_cutouts),
                "bad 1, bad 2, bad area",
            ),
            (
                "invalid cutout on a hidden condition",
                [area, takeoff("bad", 12.0, 12.0, "area", "hidden")],
                [(100.0, 0)],
                (one_cutout,),
                "bad",
            ),
            (
                "invalid cutout of a hidden area",
                [
                    takeoff("not shown", 0.0, 120.0, condition="hidden"),
                    takeoff("bad", 12.0, 12.0, "not shown"),
                    other,
                ],
                [(4.0, 0)],
                (),
                "",
            ),
            (
                "invalid areas after a hidden one",
                [
                    takeoff("not shown", 0.0, 120.0, condition="hidden"),
                    takeoff("bad 1", 0.0, 120.0),
                    takeoff("bad 2", 0.0, 120.0),
                    other,
                ],
                [(4.0, 0)],
                (
                    (
                        "2 takeoffs or annotations on page A1 were left out of the PDF "
                        "because their positions or sizes are not valid."
                    ),
                ),
                "bad 1, bad 2",
            ),
            (
                "line placed on an invalid area",
                [takeoff("bad", 0.0, 120.0), line("line", "bad")],
                [(1.0, 0)],
                (one_mark,),
                "bad",
            ),
        ):
            logger_name = (
                "ost_visualizer.presentation.visualization.exporters.pdf_exporter"
            )
            with (
                self.subTest(case=name),
                self.assertLogs(logger_name, "WARNING") as logs,
            ):
                logging.getLogger(logger_name).warning("start")
                result, page = self.export_page(
                    takeoffs, conditions, PdfElevationCallouts(enabled=False)
                )
                self.assertEqual(
                    [
                        (round(item.area_sf, 6), len(item.holes))
                        for item in page.takeoffs
                    ],
                    polygons,
                )
                self.assertEqual(result.warnings, warnings)
                self.assertEqual(
                    [record.getMessage() for record in logs.records[1:]],
                    [
                        (
                            "PDF export left out marks with an invalid position or "
                            f"size on page page-1: {logged}"
                        )
                    ]
                    if logged
                    else [],
                )

    def test_configured_pdf_callout_lines_only_create_selected_text(self):
        _polygons, callouts = self.exporter._collect_takeoffs(
            [self.takeoff],
            {self.condition.uid: self.condition},
            self.page_info,
            inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
            caption_settings=AnnotationCaptionSettingsDto(False, ()),
            elevation_callouts_enabled=True,
            elevation_callout_settings=ElevationCalloutSettings(
                include_condition=True,
                include_top=False,
                include_bottom=False,
                include_cubic_yards=False,
            ),
        )
        self.assertEqual(len(callouts), 1)
        self.assertEqual(callouts[0].content, "F9")

    def test_empty_pdf_callout_selection_creates_no_textbox(self):
        _polygons, callouts = self.exporter._collect_takeoffs(
            [self.takeoff],
            {self.condition.uid: self.condition},
            self.page_info,
            inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
            caption_settings=AnnotationCaptionSettingsDto(False, ()),
            elevation_callouts_enabled=True,
            elevation_callout_settings=ElevationCalloutSettings(
                include_condition=False,
                include_top=False,
                include_bottom=False,
                include_cubic_yards=False,
            ),
        )
        self.assertEqual(callouts, [])


class BidDimensionAnnotationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_pdf_export_collects_dimensions_as_native_dimension_data(self):
        exporter = PDFExporter.__new__(PDFExporter)
        exporter._coord_system = OSTCoordinateSystem()
        exporter._color_service = _dimension_support__ColorService()
        annotation = BidAnnotation(
            uid="d6",
            annotation_type="dimension",
            page_uid="p1",
            position=[0.0, 0.0, 255.0, 0.0],
            color="#ff0000",
            properties={"FontName": "Arial", "FontSize": 10},
        )
        lines = exporter._collect_lines(
            "p1", [annotation], _dimension_support__page_info()
        )
        dimensions = exporter._collect_dimensions(
            "p1", [annotation], _dimension_support__page_info()
        )
        texts = exporter._collect_texts(
            "p1", [annotation], _dimension_support__page_info()
        )
        expected_coords = OSTCoordinateSystem.ost_to_pdf_coordinates(
            [0.0, 0.0, 255.0, 0.0], _dimension_support__page_info()
        )
        self.assertEqual(len(lines), 0)
        self.assertEqual(len(texts), 0)
        self.assertEqual(len(dimensions), 1)
        self.assertEqual(dimensions[0].content, "21' - 3\"")
        actual_coords = [
            [dimensions[0].x1, dimensions[0].y1],
            [dimensions[0].x2, dimensions[0].y2],
        ]
        self.assertEqual(actual_coords, expected_coords)
        self.assertEqual(dimensions[0].color, [255, 0, 0])
        self.assertEqual(dimensions[0].font_size, 10.0)
        self.assertEqual(
            (dimensions[0].scale_factor1, dimensions[0].scale_factor2), (1.0, 72.0)
        )

    def test_pdf_export_skips_zero_length_dimensions(self):
        exporter = PDFExporter.__new__(PDFExporter)
        exporter._coord_system = OSTCoordinateSystem()
        exporter._color_service = _dimension_support__ColorService()
        degenerate = BidAnnotation(
            uid="d0",
            annotation_type="dimension",
            page_uid="p1",
            position=[5.0, 5.0, 5.0, 5.0],
            color="#ff0000",
        )
        valid = BidAnnotation(
            uid="d1",
            annotation_type="dimension",
            page_uid="p1",
            position=[0.0, 0.0, 255.0, 0.0],
            color="#ff0000",
        )
        dimensions = exporter._collect_dimensions(
            "p1", [degenerate, valid], _dimension_support__page_info()
        )
        self.assertEqual([dimension.content for dimension in dimensions], ["21' - 3\""])

    def test_text_alignment_values_map_to_native_alignment(self):
        cases = (
            (0, "left"),
            (1, "center"),
            (2, "right"),
            (5, "left"),
            (1.0, "center"),
            (None, "left"),
            ("center", "center"),
            (" Right ", "right"),
            ("1", "center"),
            ("2", "right"),
            ("0", "left"),
            ("left", "left"),
            ("justified", "left"),
            ("", "left"),
        )
        for raw, expected in cases:
            with self.subTest(raw=raw):
                self.assertEqual(PDFExporter._text_align_to_pdf_value(raw), expected)

    def test_pdf_export_collects_text_alignment_from_ost_numeric_values(self):
        exporter = PDFExporter.__new__(PDFExporter)
        exporter._coord_system = OSTCoordinateSystem()
        exporter._color_service = _dimension_support__ColorService()

        def annotation(uid, align):
            return BidAnnotation(
                uid=uid,
                annotation_type="text",
                page_uid="p1",
                position=[60.0, 80.0, 40.0, 20.0],
                color="#000000",
                properties={"Text": uid, "TextAlign": align},
            )

        texts = exporter._collect_texts(
            "p1",
            [
                annotation("left", 0),
                annotation("center", 1),
                annotation("right", 2),
            ],
            _dimension_support__page_info(),
        )
        self.assertEqual(
            [text.text_align for text in texts], ["left", "center", "right"]
        )

    def test_pdf_export_skips_invisible_text_annotations(self):
        exporter = PDFExporter.__new__(PDFExporter)
        exporter._coord_system = OSTCoordinateSystem()
        exporter._color_service = _dimension_support__ColorService()
        hidden = BidAnnotation(
            uid="hidden",
            annotation_type="text",
            page_uid="p1",
            position=[60.0, 80.0, 40.0, 20.0],
            color="#000000",
            properties={"Text": "Hidden"},
            visible=False,
        )
        shown = BidAnnotation(
            uid="shown",
            annotation_type="text",
            page_uid="p1",
            position=[60.0, 80.0, 40.0, 20.0],
            color="#000000",
            properties={"Text": "Shown"},
        )
        self.assertEqual(
            exporter._collect_texts("p1", [hidden], _dimension_support__page_info()), []
        )
        texts = exporter._collect_texts(
            "p1", [hidden, shown], _dimension_support__page_info()
        )
        self.assertEqual([text.content for text in texts], ["Shown"])
        self.assertEqual(texts[0].font_size, 12.0)

    def test_pdf_export_skips_takeoffs_on_hidden_conditions(self):
        exporter = PDFExporter.__new__(PDFExporter)
        exporter._coord_system = OSTCoordinateSystem()
        exporter._takeoff_service = SimpleNamespace(
            group_area_takeoffs_with_holes=lambda takeoffs, _conditions: (takeoffs, {})
        )
        takeoff = Takeoff(
            uid="t1",
            condition_uid="c1",
            page_uid="p1",
            position=[10.0, 20.0],
        )
        condition = Condition(
            uid="c1",
            condition_type=Condition.TYPE_COUNT,
            width=12.0,
            layer_visible=False,
        )
        takeoffs, callouts = exporter._collect_takeoffs(
            [takeoff],
            {"c1": condition},
            _dimension_support__page_info(),
            inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
            caption_settings=AnnotationCaptionSettingsDto(False, ()),
            elevation_callouts_enabled=False,
        )
        self.assertEqual(takeoffs, [])
        self.assertEqual(callouts, [])
        exporter._color_service = _dimension_support__ColorService()
        exporter._color_service.get_condition_color = lambda _condition: [255, 0, 0]
        condition.layer_visible = True
        takeoffs, callouts = exporter._collect_takeoffs(
            [takeoff],
            {"c1": condition},
            _dimension_support__page_info(),
            inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
            caption_settings=AnnotationCaptionSettingsDto(False, ()),
            elevation_callouts_enabled=False,
        )
        self.assertEqual(len(takeoffs), 1)
        self.assertEqual(takeoffs[0].color, [255, 0, 0])
        self.assertEqual(callouts, [])

    def test_pdf_export_passes_structured_resolved_caption_to_native_boundary(self):
        exporter = PDFExporter.__new__(PDFExporter)
        exporter._coord_system = OSTCoordinateSystem()
        exporter._color_service = _dimension_support__ColorService()
        exporter._color_service.get_condition_color = lambda _condition: [255, 0, 0]
        exporter._takeoff_service = SimpleNamespace(
            group_area_takeoffs_with_holes=lambda takeoffs, _conditions: (takeoffs, {})
        )
        exporter._uom_service = UOMDomainService()
        exporter._annotation_caption_resolver = AnnotationCaptionResolver(
            exporter._uom_service
        )
        takeoff = Takeoff(
            uid="t-caption",
            condition_uid="c-caption",
            page_uid="p1",
            position=[0.0, 0.0, 144.0, 0.0, 144.0, 144.0, 0.0, 144.0],
        )
        condition = Condition(
            uid="c-caption",
            name="Slab",
            condition_type=Condition.TYPE_AREA,
            thickness=12.0,
        )
        polygons, callouts = exporter._collect_takeoffs(
            [takeoff],
            {condition.uid: condition},
            _dimension_support__page_info(),
            inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
            caption_settings=AnnotationCaptionSettingsDto(
                enabled=True,
                selected_ids=(AnnotationCaptionId.AREA, AnnotationCaptionId.VOLUME),
            ),
            elevation_callouts_enabled=False,
        )
        self.assertEqual(len(polygons), 1)
        self.assertEqual(callouts, [])
        self.assertEqual(polygons[0].color, [255, 0, 0])
        self.assertEqual(polygons[0].fill_opacity, 0.5)
        self.assertEqual(
            polygons[0].caption.lines,
            ["A = 144.00 sf", "V = 5.33 cu yd"],
        )
        self.assertEqual(polygons[0].caption.measurement_types, 5)
        self.assertEqual(
            polygons[0].vertices,
            OSTCoordinateSystem.ost_to_pdf_coordinates(
                takeoff.position, _dimension_support__page_info()
            ),
        )

    def test_disabled_caption_settings_leave_the_native_caption_empty(self):
        exporter = PDFExporter.__new__(PDFExporter)
        exporter._coord_system = OSTCoordinateSystem()
        exporter._color_service = _dimension_support__ColorService()
        exporter._color_service.get_condition_color = lambda _condition: [255, 0, 0]
        exporter._takeoff_service = SimpleNamespace(
            group_area_takeoffs_with_holes=lambda takeoffs, _conditions: (takeoffs, {})
        )
        exporter._uom_service = UOMDomainService()
        resolved_calls = []
        exporter._annotation_caption_resolver = SimpleNamespace(
            resolve=lambda *args: resolved_calls.append(args)
        )
        takeoff = Takeoff(
            uid="t-caption",
            condition_uid="c-caption",
            page_uid="p1",
            position=[0.0, 0.0, 144.0, 0.0, 144.0, 144.0, 0.0, 144.0],
        )
        condition = Condition(
            uid="c-caption", name="Slab", condition_type=Condition.TYPE_AREA
        )
        polygons, _callouts = exporter._collect_takeoffs(
            [takeoff],
            {condition.uid: condition},
            _dimension_support__page_info(),
            inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
            caption_settings=AnnotationCaptionSettingsDto(
                enabled=False, selected_ids=(AnnotationCaptionId.AREA,)
            ),
            elevation_callouts_enabled=False,
        )
        self.assertEqual(len(polygons), 1)
        self.assertEqual(resolved_calls, [])
        self.assertEqual(list(polygons[0].caption.lines), [])
        self.assertEqual(polygons[0].caption.measurement_types, 0)

    def test_pdf_export_collects_highlights_as_native_highlight_data(self):
        exporter = PDFExporter.__new__(PDFExporter)
        exporter._coord_system = OSTCoordinateSystem()
        exporter._color_service = _dimension_support__ColorService()
        annotation = BidAnnotation(
            uid="h1",
            annotation_type="highlight",
            page_uid="p1",
            position=[10.0, 20.0, 110.0, 60.0],
            color="#ffff00",
        )
        highlights = exporter._collect_highlights(
            "p1", [annotation], _dimension_support__page_info()
        )
        self.assertEqual(len(highlights), 1)
        self.assertEqual(
            [highlights[0].paths[0][index] for index in (0, 1, 5, 4)],
            [[10.0, 772.0], [110.0, 772.0], [10.0, 732.0], [110.0, 732.0]],
        )
        self.assertEqual(len(highlights[0].paths[0]), 8)
        self.assertEqual(highlights[0].color, [255, 255, 0])
        self.assertAlmostEqual(highlights[0].opacity, 1.0)

    def test_pdf_export_collects_rotated_highlight_corners_in_pdf_quad_order(self):
        exporter = PDFExporter.__new__(PDFExporter)
        exporter._coord_system = OSTCoordinateSystem()
        exporter._color_service = _dimension_support__ColorService()
        annotation = BidAnnotation(
            uid="h2",
            annotation_type="highlight",
            page_uid="p1",
            position=[110.0, 60.0, 10.0, 20.0, 110.0, 20.0, 10.0, 60.0],
            color="#00ff00",
        )
        highlights = exporter._collect_highlights(
            "p1", [annotation], _dimension_support__page_info()
        )
        self.assertEqual(len(highlights), 1)
        self.assertEqual(
            [highlights[0].paths[0][index] for index in (0, 1, 5, 4)],
            [[10.0, 772.0], [110.0, 772.0], [10.0, 732.0], [110.0, 732.0]],
        )


class PdfExportBackgroundChoiceTests(unittest.TestCase):
    def setUp(self):
        self.exporter = PDFExporter(
            OSTCoordinateSystem(),
            ColorService(),
            TakeoffDomainService(),
            UOMDomainService(),
            object(),
        )
        self.calls = []

    def configure(
        self, page, *, composite="c.pdf", main=True, overlay=True, raster=False
    ):
        calls = self.calls
        exporter = self.exporter
        exporter._create_composite_background_pdf = lambda *_args: (
            calls.append("composite") or composite
        )
        exporter._try_main_background = lambda *_args: calls.append("main") or main
        exporter._try_overlay_background = lambda *_args: (
            calls.append("overlay") or overlay
        )
        export_data = SimpleNamespace(source_pdf=None, page_index=None, is_blank=None)
        page_info = {"width": page.width_pts, "height": page.height_pts}
        configure = (
            exporter._configure_raster_page_background
            if raster
            else exporter._configure_page_background
        )
        configure(export_data, page, page_info, "tmp")
        return export_data

    @staticmethod
    def page(mode, *, main="m.pdf", overlay="o.png", layer_visible=True):
        return _overlay_export_support__page(
            image_path=main,
            overlay_image_path=overlay,
            image_show_mode=mode,
            layer_visible=layer_visible,
        )

    def test_both_images_visible_build_vector_layers_before_any_picture(self):
        layered = []
        self.exporter._configure_layered_background = lambda *_args, with_base: (
            layered.append(with_base) or True
        )
        data = self.configure(self.page(SHOW_BOTH))
        self.assertEqual(layered, [True])
        self.assertEqual(self.calls, [])
        self.assertIsNone(data.is_blank)
        layered.clear()
        self.exporter._configure_layered_background = lambda *_args, with_base: (
            layered.append(with_base) and False
        )
        self.configure(self.page(SHOW_BOTH))
        self.assertEqual(layered, [True])
        self.assertEqual(self.calls, ["composite"])

    def test_the_raster_fallback_prefers_the_composite_then_each_source_in_turn(self):
        page = self.page(SHOW_BOTH)
        data = self.configure(page, raster=True)
        self.assertEqual(self.calls, ["composite"])
        self.assertEqual(
            (data.source_pdf, data.page_index, data.is_blank), ("c.pdf", 0, False)
        )
        for main, overlay, expected in (
            (True, True, ["composite", "main"]),
            (False, True, ["composite", "main", "overlay"]),
        ):
            with self.subTest(main=main, overlay=overlay):
                self.calls.clear()
                data = self.configure(
                    page, composite=None, main=main, overlay=overlay, raster=True
                )
                self.assertEqual(self.calls, expected)
                self.assertIsNone(data.is_blank)
        self.calls.clear()
        with self.assertRaises(_SourcePageUnavailable):
            self.configure(page, composite=None, main=False, overlay=False, raster=True)
        self.assertEqual(self.calls, ["composite", "main", "overlay"])

    def test_a_single_visible_image_is_tried_alone_and_stops_when_it_fails(self):
        cases = (
            (self.page(SHOW_OVERLAY), ["overlay"]),
            (self.page(SHOW_ORIGINAL), ["main"]),
            (self.page(SHOW_BOTH, layer_visible=False), ["overlay"]),
            (self.page(SHOW_BOTH, overlay=""), ["main"]),
            (self.page(SHOW_BOTH, main=""), ["overlay"]),
            (self.page(SHOW_ORIGINAL, main="", overlay="o.png"), []),
            (self.page(SHOW_OVERLAY, overlay=""), []),
            (self.page(SHOW_BOTH, main="", overlay=""), []),
        )
        for page, expected in cases:
            with self.subTest(
                mode=page.image_show_mode,
                main=page.image_path,
                overlay=page.overlay_image_path,
                visible=page.layer_visible,
            ):
                self.calls.clear()
                if expected:
                    with self.assertRaises(_SourcePageUnavailable):
                        self.configure(page, main=False, overlay=False)
                    self.assertEqual(self.calls, expected)
                else:
                    data = self.configure(page, main=False, overlay=False)
                    self.assertEqual(self.calls, expected)
                    self.assertIs(data.is_blank, True)
                self.calls.clear()
                data = self.configure(page, main=True, overlay=True)
                self.assertEqual(self.calls, expected)
                self.assertIs(data.is_blank, True if not expected else None)

    def test_source_pdfs_and_blank_backgrounds_update_the_export_data(self):
        data = SimpleNamespace(source_pdf=None, page_index=None, is_blank=True)
        PDFExporter._use_source_pdf(data, "x.pdf", 4)
        self.assertEqual(
            (data.source_pdf, data.page_index, data.is_blank), ("x.pdf", 4, False)
        )
        PDFExporter._use_blank_background(data)
        self.assertIs(data.is_blank, True)

    def test_only_visible_annotations_of_the_page_and_type_are_exported(self):
        def annotation(**overrides):
            values = {
                "uid": "a",
                "annotation_type": ANNOTATION_TYPE_TEXT,
                "page_uid": "p",
                "visible": True,
            }
            values.update(overrides)
            return BidAnnotation(**values)

        exportable = PDFExporter._is_annotation_exportable
        self.assertTrue(exportable(annotation(), "p", ANNOTATION_TYPE_TEXT))
        self.assertTrue(
            exportable(annotation(), "p", (ANNOTATION_TYPE_LINE, ANNOTATION_TYPE_TEXT))
        )
        self.assertFalse(exportable(annotation(), "p", ANNOTATION_TYPE_LINE))
        self.assertFalse(
            exportable(annotation(), "p", (ANNOTATION_TYPE_LINE, ANNOTATION_TYPE_RECT))
        )
        self.assertFalse(exportable(annotation(), "other", ANNOTATION_TYPE_TEXT))
        self.assertFalse(
            exportable(annotation(visible=False), "p", ANNOTATION_TYPE_TEXT)
        )


class PdfExportPageInfoTests(unittest.TestCase):
    class Writer:
        def __init__(self, geometries):
            self.geometries = geometries
            self.paths = []

        def get_page_geometries(self, path):
            self.paths.append(path)
            return self.geometries

    @staticmethod
    def geometry(box=(10.0, 20.0, 310.0, 420.0), unit=2.0, rotation=0):
        return SimpleNamespace(visible_box=box, user_unit=unit, rotation=rotation)

    def exporter(self, geometries):
        exporter = PDFExporter(
            OSTCoordinateSystem(),
            ColorService(),
            TakeoffDomainService(),
            UOMDomainService(),
            object(),
        )
        exporter._writer = self.Writer(geometries)
        return exporter

    @staticmethod
    def page(**overrides):
        values = {
            "uid": "p",
            "name": "P",
            "image_path": "a.pdf",
            "width_pts": 1.0,
            "height_pts": 2.0,
            "scale_factor1": 0.25,
            "scale_factor2": 8.0,
        }
        values.update(overrides)
        return Page(**values)

    def test_pdf_pages_take_their_size_from_the_visible_box_and_keep_the_user_unit(
        self,
    ):
        exporter = self.exporter([self.geometry(), self.geometry(box=(0, 0, 50, 60))])
        info = exporter._build_page_info(self.page())
        self.assertEqual(
            info,
            {
                "scale_factor1": 0.25,
                "scale_factor2": 8.0,
                "rotation": 0,
                "flip_x": False,
                "flip_y": False,
                "width": 300.0,
                "height": 400.0,
                "export_width": 300.0,
                "export_height": 400.0,
                "view_scale": INTERACTIVE_PDF_RENDER_SCALE,
                "user_unit": 2.0,
            },
        )
        self.assertEqual(exporter._writer.paths, ["a.pdf"])
        info = exporter._build_page_info(self.page(page_index=1))
        self.assertEqual((info["width"], info["height"]), (50.0, 60.0))
        info = exporter._build_page_info(self.page(page_index=None))
        self.assertEqual((info["width"], info["height"]), (300.0, 400.0))
        exporter = self.exporter([self.geometry(box=(0.0, 0.0, 1.0, 0.5))])
        info = exporter._build_page_info(self.page())
        self.assertEqual((info["width"], info["height"]), (1.0, 0.5))

    def test_a_stored_scale_of_zero_is_read_as_one_like_the_plan(self):
        for stored, used in (
            ((0.0, 0.0), (1.0, 1.0)),
            ((0.0, 12.0), (1.0, 12.0)),
            ((0.125, 0.0), (0.125, 1.0)),
            ((-0.125, 12.0), (-0.125, 12.0)),
        ):
            with self.subTest(stored=stored):
                page = self.page(scale_factor1=stored[0], scale_factor2=stored[1])
                info = self.exporter([self.geometry()])._build_page_info(page)
                self.assertEqual((info["scale_factor1"], info["scale_factor2"]), used)
                plan = build_page_info(page, 300.0, 400.0, 1.0, 0)
                self.assertEqual((plan["scale_factor1"], plan["scale_factor2"]), used)

    def test_native_and_user_rotations_swap_the_page_and_export_sizes_independently(
        self,
    ):
        for native, user, size, export in (
            (90, 0, (400.0, 300.0), (400.0, 300.0)),
            (270, 0, (400.0, 300.0), (400.0, 300.0)),
            (180, 0, (300.0, 400.0), (300.0, 400.0)),
            (0, 90, (300.0, 400.0), (400.0, 300.0)),
            (0, 270, (300.0, 400.0), (400.0, 300.0)),
            (0, 180, (300.0, 400.0), (300.0, 400.0)),
            (90, 90, (400.0, 300.0), (300.0, 400.0)),
            (0, 450, (300.0, 400.0), (400.0, 300.0)),
        ):
            with self.subTest(native=native, user=user):
                info = self.exporter([self.geometry(rotation=native)])._build_page_info(
                    self.page(rotation=user, flip_x=True, flip_y=True)
                )
                self.assertEqual((info["width"], info["height"]), size)
                self.assertEqual((info["export_width"], info["export_height"]), export)
                self.assertEqual(
                    (info["rotation"], info["flip_x"], info["flip_y"]),
                    (user % 360, True, True),
                )

    def test_missing_or_empty_native_geometry_is_refused(self):
        for index in (-1, 1, 5):
            with (
                self.subTest(index=index),
                self.assertRaisesRegex(ValueError, "geometry is unavailable"),
            ):
                self.exporter([self.geometry()])._build_page_info(
                    self.page(page_index=index)
                )
        for box in ((0, 0, 0, 10), (0, 0, 10, 0), (5, 5, 5, 9), (0, 0, -3, 10)):
            with (
                self.subTest(box=box),
                self.assertRaisesRegex(ValueError, "geometry is invalid"),
            ):
                self.exporter([self.geometry(box=box)])._build_page_info(self.page())

    def test_the_message_for_a_missing_or_empty_drawing_names_the_page(self):
        empty = self.geometry(box=(0, 0, 0, 10))
        for geometries, template in (
            (
                [self.geometry()] * 2,
                PDF_EXPORTER_MESSAGE_THE_DRAWING_FILE_FOR_PAGE_IS_MISSING,
            ),
            ([empty] * 3, PDF_EXPORTER_MESSAGE_THE_DRAWING_FOR_PAGE_HAS_NO_VISIBLE),
        ):
            for name, shown in (("Plan", "Plan"), ("", "Page 3")):
                with (
                    self.subTest(message=template, name=name),
                    self.assertRaises(ValueError) as raised,
                ):
                    self.exporter(geometries)._build_page_info(
                        self.page(name=name, page_index=2)
                    )
                self.assertEqual(
                    raised.exception.user_message, template.format(page_name=shown)
                )

    def test_a_page_without_a_drawing_keeps_its_own_size(self):
        exporter = self.exporter([])
        info = exporter._build_page_info(self.page(image_path=None))
        self.assertEqual((info["width"], info["height"]), (1.0, 2.0))
        self.assertEqual(exporter._writer.paths, [])

    def test_image_pages_keep_their_own_size_and_never_touch_the_pdf_writer(self):
        exporter = self.exporter([])
        info = exporter._build_page_info(
            self.page(
                image_path="scan.png", width_pts=300.0, height_pts=200.0, rotation=90
            )
        )
        self.assertEqual((info["width"], info["height"]), (300.0, 200.0))
        self.assertEqual((info["export_width"], info["export_height"]), (200.0, 300.0))
        self.assertEqual(info["user_unit"], 1.0)
        self.assertEqual(exporter._writer.paths, [])

    def test_a_scan_keeps_the_page_width_and_its_own_proportions_when_it_is_shown(
        self,
    ):
        overlay = {"overlay_image_path": "overlay.pdf"}
        for pixels, changes, height in (
            ((800.0, 660.0), {}, 330.0),
            ((800.0, 540.0), {}, 270.0),
            ((1000.0, 750.0), {}, 300.0),
            ((800.0, 660.0), {**overlay, "image_show_mode": SHOW_BOTH}, 330.0),
            ((800.0, 660.0), {**overlay, "image_show_mode": SHOW_OVERLAY}, 300.0),
            ((800.0, 660.0), {"layer_visible": False}, 330.0),
            ((0.0, 0.0), {}, 300.0),
            ((800.0, 0.0), {}, 300.0),
            ((0.0, 660.0), {}, 300.0),
        ):
            with self.subTest(pixels=pixels, changes=changes):
                exporter = self.exporter([])
                exporter._export_page_cache = SimpleNamespace(
                    get_page_size=lambda path, index, size=pixels: {
                        ("scan.tif", 3): size
                    }[path, index]
                )
                info = exporter._build_page_info(
                    self.page(
                        image_path="scan.tif",
                        page_index=3,
                        width_pts=400.0,
                        height_pts=300.0,
                        rotation=90,
                        **changes,
                    )
                )
                self.assertEqual((info["width"], info["height"]), (400.0, height))
                self.assertEqual(
                    (info["export_width"], info["export_height"]), (height, 400.0)
                )


_UPRIGHT_PAGE = {
    "scale_factor1": 1.0,
    "scale_factor2": 72.0,
    "rotation": 0,
    "flip_x": False,
    "flip_y": False,
}


class PdfExportTextGeometryTests(unittest.TestCase):
    class Coordinates:
        def ost_to_pdf_coordinates(self, flat, _page_info):
            return [(flat[index], flat[index + 1]) for index in range(0, len(flat), 2)]

    def exporter(self):
        return PDFExporter(
            self.Coordinates(),
            ColorService(),
            TakeoffDomainService(),
            UOMDomainService(),
            object(),
        )

    @staticmethod
    def text(position, **properties):
        return BidAnnotation(
            uid="t",
            annotation_type=ANNOTATION_TYPE_TEXT,
            page_uid="p",
            position=position,
            color="#102030",
            properties=properties,
        )

    def test_a_text_box_is_exported_around_its_centre_with_style_defaults(self):
        texts = self.exporter()._collect_texts(
            "p", [self.text([100.0, 200.0, 40.0, 20.0])], _UPRIGHT_PAGE
        )
        self.assertEqual(len(texts), 1)
        box = texts[0]
        self.assertEqual(
            (box.min_x, box.min_y, box.max_x, box.max_y), (80.0, 190.0, 120.0, 210.0)
        )
        self.assertEqual(box.font_size, 12.0)
        self.assertEqual(box.text_align, "left")
        self.assertEqual(box.color, [0x10, 0x20, 0x30])

    def test_a_text_box_is_as_large_as_the_page_scale_makes_it(self):
        (box,) = self.exporter()._collect_texts(
            "p",
            [self.text([100.0, 200.0, 40.0, -20.0])],
            {**_UPRIGHT_PAGE, "scale_factor1": 0.5},
        )
        self.assertEqual(
            (box.min_x, box.min_y, box.max_x, box.max_y), (90.0, 195.0, 110.0, 205.0)
        )

    def test_text_style_properties_override_the_defaults(self):
        annotation = self.text([0.0, 0.0, 10.0, 6.0], FontSize=18, TextAlign="Right")
        box = self.exporter()._collect_texts("p", [annotation], _UPRIGHT_PAGE)[0]
        self.assertEqual((box.font_size, box.text_align), (18.0, "right"))
        for raw, expected in (
            (1, "center"),
            ("2", "right"),
            ("CENTER", "center"),
            (7, "left"),
            (None, "left"),
            ("x", "left"),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(PDFExporter._text_align_to_pdf_value(raw), expected)

    def test_text_boxes_without_a_full_box_are_skipped(self):
        texts = self.exporter()._collect_texts(
            "p", [self.text([1.0, 2.0, 3.0])], _UPRIGHT_PAGE
        )
        self.assertEqual(texts, [])


class PdfExportAnnotationDegenerateInputTests(unittest.TestCase):
    """Annotations that cannot produce native data are left out, not half-built."""

    class Coordinates:
        """Converter whose output length can be forced (default: pass-through)."""

        def __init__(self, count=None):
            self.count = count

        def ost_to_pdf_coordinates(self, flat, _page_info):
            points = [(flat[i], flat[i + 1]) for i in range(0, len(flat) - 1, 2)]
            return points if self.count is None else points[: self.count]

    def exporter(self, count=None):
        return PDFExporter(
            self.Coordinates(count),
            ColorService(),
            TakeoffDomainService(),
            UOMDomainService(),
            object(),
        )

    @staticmethod
    def annotation(kind, position, **properties):
        return BidAnnotation(
            uid="a",
            annotation_type=kind,
            page_uid="p",
            position=position,
            color="#102030",
            width=2.0,
            properties=properties,
        )

    # (collector, annotation type, valid position, converted points needed)
    FAMILIES = (
        ("_collect_arrows", ANNOTATION_TYPE_ARROW, [1.0, 2.0, 30.0, 40.0], 2),
        ("_collect_lines", ANNOTATION_TYPE_LINE, [1.0, 2.0, 30.0, 40.0], 2),
        ("_collect_rects", ANNOTATION_TYPE_RECT, [1.0, 2.0, 30.0, 40.0], 2),
        ("_collect_dimensions", ANNOTATION_TYPE_DIMENSION, [0.0, 0.0, 30.0, 0.0], 2),
        ("_collect_texts", ANNOTATION_TYPE_TEXT, [20.0, 20.0, 10.0, 10.0], 1),
        ("_collect_ovals", ANNOTATION_TYPE_OVAL, [0.0, 0.0, 20.0, 10.0], 3),
        (
            "_collect_polygons",
            ANNOTATION_TYPE_POLYGON,
            [0.0, 0.0, 10.0, 0.0, 10.0, 10.0],
            3,
        ),
        ("_collect_inks", ANNOTATION_TYPE_INK, [0.0, 0.0, 10.0, 10.0], 2),
        ("_collect_highlights", ANNOTATION_TYPE_HIGHLIGHT, [0.0, 0.0, 40.0, 10.0], 4),
    )

    def test_a_coordinate_conversion_that_comes_up_short_drops_the_annotation(self):
        for method, kind, position, needed in self.FAMILIES:
            with self.subTest(method=method):
                short = getattr(self.exporter(needed - 1), method)(
                    "p", [self.annotation(kind, position)], _UPRIGHT_PAGE
                )
                self.assertEqual(short, [])
                enough = getattr(self.exporter(needed), method)(
                    "p", [self.annotation(kind, position)], _UPRIGHT_PAGE
                )
                self.assertEqual(len(enough), 1)

    def test_annotations_with_too_few_coordinates_are_dropped(self):
        for method, kind, position in (
            ("_collect_arrows", ANNOTATION_TYPE_ARROW, [1.0, 2.0, 3.0]),
            ("_collect_lines", ANNOTATION_TYPE_LINE, [1.0, 2.0, 3.0]),
            ("_collect_rects", ANNOTATION_TYPE_RECT, [1.0, 2.0, 3.0]),
            ("_collect_dimensions", ANNOTATION_TYPE_DIMENSION, [1.0, 2.0, 3.0]),
            ("_collect_ovals", ANNOTATION_TYPE_OVAL, [1.0, 2.0, 3.0]),
            (
                "_collect_polygons",
                ANNOTATION_TYPE_POLYGON,
                [0.0, 0.0, 10.0, 0.0, 10.0],
            ),
            ("_collect_inks", ANNOTATION_TYPE_INK, [1.0, 2.0, 3.0]),
            ("_collect_highlights", ANNOTATION_TYPE_HIGHLIGHT, [1.0, 2.0, 3.0]),
        ):
            with self.subTest(method=method):
                self.assertEqual(
                    getattr(self.exporter(), method)(
                        "p", [self.annotation(kind, position)], _UPRIGHT_PAGE
                    ),
                    [],
                )

    def test_a_dropped_annotation_does_not_drop_the_next_one(self):
        for method, kind, position, _needed in self.FAMILIES:
            elsewhere = self.annotation(kind, position)
            elsewhere.page_uid = "other"
            dropped = {
                "on another page": elsewhere,
                "too few coordinates": self.annotation(kind, [1.0, 2.0]),
            }
            if kind == ANNOTATION_TYPE_DIMENSION:
                for length in (0.0, 0.01):
                    dropped[f"{length} long"] = self.annotation(
                        kind, [0.0, 0.0, length, 0.0]
                    )
            for reason, invalid in dropped.items():
                with self.subTest(method=method, dropped=reason):
                    marks = getattr(self.exporter(), method)(
                        "p", [invalid, self.annotation(kind, position)], _UPRIGHT_PAGE
                    )
                    self.assertEqual(len(marks), 1)

    def test_a_failed_conversion_drops_only_its_own_annotation(self):
        for method, kind, position, _needed in self.FAMILIES:
            with self.subTest(method=method):
                marks = getattr(self.exporter_failing_once(), method)(
                    "p", [self.annotation(kind, position)] * 2, _UPRIGHT_PAGE
                )
                self.assertEqual(len(marks), 1)

    def test_a_failed_conversion_drops_only_its_own_highlight_line(self):
        first = [0.0, 0.0, 40.0, 0.0, 0.0, 10.0, 40.0, 10.0]
        second = [0.0, 20.0, 40.0, 20.0, 0.0, 30.0, 40.0, 30.0]
        (partial,), (complete,) = (
            exporter._collect_highlights(
                "p",
                [self.annotation(ANNOTATION_TYPE_HIGHLIGHT, position)],
                _UPRIGHT_PAGE,
            )
            for exporter, position in (
                (self.exporter_failing_once(), [*first, *second]),
                (self.exporter(), second),
            )
        )
        self.assertEqual(partial.paths, complete.paths)

    def exporter_failing_once(self):
        exporter = self.exporter()
        coordinates = exporter._coord_system
        convert = coordinates.ost_to_pdf_coordinates

        def fail_once(_flat, _page_info):
            coordinates.ost_to_pdf_coordinates = convert
            return []

        coordinates.ost_to_pdf_coordinates = fail_once
        return exporter

    def test_annotations_keep_their_color_and_width(self):
        for method, kind, position, _needed in self.FAMILIES:
            with self.subTest(method=method):
                (mark,) = getattr(self.exporter(), method)(
                    "p", [self.annotation(kind, position)], _UPRIGHT_PAGE
                )
                self.assertEqual(mark.color, [0x10, 0x20, 0x30])
                if kind not in (ANNOTATION_TYPE_TEXT, ANNOTATION_TYPE_HIGHLIGHT):
                    self.assertEqual(mark.width, 2.0)

    def test_a_highlight_keeps_its_text(self):
        (highlight,) = self.exporter()._collect_highlights(
            "p",
            [
                self.annotation(
                    ANNOTATION_TYPE_HIGHLIGHT, [0.0, 0.0, 40.0, 10.0], Text="note"
                )
            ],
            _UPRIGHT_PAGE,
        )
        self.assertEqual(highlight.content, "note")

    def test_a_dimension_too_short_to_label_is_dropped(self):
        for length in (0.0, 1e-12, 0.01):
            with self.subTest(length=length):
                self.assertEqual(
                    self.exporter()._collect_dimensions(
                        "p",
                        [
                            self.annotation(
                                ANNOTATION_TYPE_DIMENSION, [0.0, 0.0, length, 0.0]
                            )
                        ],
                        _UPRIGHT_PAGE,
                    ),
                    [],
                )
        kept = self.exporter()._collect_dimensions(
            "p",
            [self.annotation(ANNOTATION_TYPE_DIMENSION, [0.0, 0.0, 0.5, 0.0])],
            _UPRIGHT_PAGE,
        )
        self.assertEqual([dimension.content for dimension in kept], ['1/2"'])

    def test_dimension_font_size_defaults_to_ten_and_follows_the_property(self):
        for properties, expected in (
            ({}, 10.0),
            ({"FontSize": 0}, 10.0),
            ({"FontSize": 14}, 14.0),
            ({"FontSize": "9.5"}, 9.5),
        ):
            with self.subTest(properties=properties):
                dimension = self.exporter()._collect_dimensions(
                    "p",
                    [
                        self.annotation(
                            ANNOTATION_TYPE_DIMENSION,
                            [0.0, 0.0, 30.0, 0.0],
                            **properties,
                        )
                    ],
                    {**_UPRIGHT_PAGE, "scale_factor1": 2.0, "scale_factor2": 5.0},
                )[0]
                self.assertEqual(dimension.font_size, expected)
                self.assertEqual(
                    (dimension.scale_factor1, dimension.scale_factor2), (2.0, 5.0)
                )
        missing_scale = self.exporter()._collect_dimensions(
            "p",
            [self.annotation(ANNOTATION_TYPE_DIMENSION, [0.0, 0.0, 30.0, 0.0])],
            {"flip_x": False, "flip_y": False},
        )[0]
        self.assertEqual(
            (missing_scale.scale_factor1, missing_scale.scale_factor2), (0.0, 0.0)
        )

    def test_an_ink_with_an_odd_coordinate_count_ignores_its_leading_value(self):
        ink = self.exporter()._collect_inks(
            "p",
            [self.annotation(ANNOTATION_TYPE_INK, [99.0, 1.0, 2.0, 3.0, 4.0])],
            {},
        )[0]
        self.assertEqual(ink.strokes, [[[1.0, 2.0], [3.0, 4.0]]])
        even = self.exporter()._collect_inks(
            "p", [self.annotation(ANNOTATION_TYPE_INK, [1.0, 2.0, 3.0, 4.0])], {}
        )[0]
        self.assertEqual(even.strokes, [[[1.0, 2.0], [3.0, 4.0]]])

    def test_a_rectangle_uses_the_extent_of_its_corners_and_orders_them(self):
        rect = self.exporter()._collect_rects(
            "p",
            [self.annotation(ANNOTATION_TYPE_RECT, [50.0, 40.0, 10.0, 20.0])],
            {},
        )[0]
        self.assertEqual(
            (rect.min_x, rect.min_y, rect.max_x, rect.max_y), (10.0, 20.0, 50.0, 40.0)
        )
        self.assertEqual((rect.color, rect.width), ([0x10, 0x20, 0x30], 2.0))

    def test_an_oval_with_an_invalid_stroke_is_dropped_but_zero_is_kept(self):
        for width, kept in ((0.0, 1), (-1.0, 0), (math.inf, 0), (math.nan, 0)):
            with self.subTest(width=width):
                annotation = self.annotation(
                    ANNOTATION_TYPE_OVAL, [0.0, 0.0, 20.0, 10.0]
                )
                annotation.width = width
                self.assertEqual(
                    len(self.exporter()._collect_ovals("p", [annotation], {})), kept
                )


class PdfExportAnnotationRoutingTests(unittest.TestCase):
    def test_export_routes_each_annotation_family_to_its_native_field(self):
        writer = _overlay_export_support__FakeWriter()
        exporter = _overlay_export_support__make_exporter(writer)
        exporter._coord_system = OSTCoordinateSystem()
        families = (
            (ANNOTATION_TYPE_ARROW, 1, [10.0, 20.0, 130.0, 60.0], {}),
            (ANNOTATION_TYPE_RECT, 2, [10.0, 20.0, 130.0, 60.0], {}),
            (ANNOTATION_TYPE_LINE, 3, [10.0, 20.0, 130.0, 60.0], {}),
            (ANNOTATION_TYPE_DIMENSION, 4, [0.0, 0.0, 255.0, 0.0], {}),
            (ANNOTATION_TYPE_OVAL, 5, [10.0, 20.0, 70.0, 80.0], {}),
            (ANNOTATION_TYPE_POLYGON, 6, [0.0, 0.0, 100.0, 0.0, 100.0, 50.0], {}),
            (ANNOTATION_TYPE_INK, 7, [20.0, 40.0, 80.0, 100.0], {}),
            (ANNOTATION_TYPE_TEXT, 8, [60.0, 80.0, 40.0, 20.0], {"Text": "note"}),
            (ANNOTATION_TYPE_HIGHLIGHT, 9, [10.0, 20.0, 110.0, 60.0], {}),
        )
        annotations = []
        for annotation_type, count, position, properties in families:
            annotations.extend(
                BidAnnotation(
                    uid=f"{annotation_type}-{index}",
                    annotation_type=annotation_type,
                    page_uid="page-1",
                    position=list(position),
                    color="#102030",
                    width=2.0,
                    properties=dict(properties),
                )
                for index in range(count)
            )
            annotations.extend(
                BidAnnotation(
                    uid=f"{annotation_type}-{distractor}",
                    annotation_type=annotation_type,
                    page_uid=("elsewhere" if distractor == "other-page" else "page-1"),
                    position=list(position),
                    color="#102030",
                    width=2.0,
                    properties=dict(properties),
                    visible=distractor != "hidden",
                )
                for distractor in ("other-page", "hidden")
            )
        annotations.append(
            BidAnnotation(
                uid="cloud",
                annotation_type=ANNOTATION_TYPE_CLOUD,
                page_uid="page-1",
                position=[0.0, 0.0, 100.0, 0.0, 100.0, 50.0],
                color="#102030",
                width=2.0,
            )
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            result = exporter.export(
                [PageExportDto(page=_overlay_export_support__page())],
                os.path.join(temp_dir, "out.pdf"),
                display_mode="color",
                grayscale_enabled=False,
                caption_settings=_overlay_export_support__DISABLED_CAPTION_SETTINGS,
                elevation_callouts=PdfElevationCallouts(enabled=False),
                inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
                bid_annotations=annotations,
            )
        self.assertTrue(result.success, result.error_message)
        exported = writer.pages[0]
        self.assertEqual(
            {
                "arrows": len(exported.arrows),
                "rects": len(exported.rects),
                "lines": len(exported.lines),
                "dimensions": len(exported.dimensions),
                "ovals": len(exported.ovals),
                "polygons": len(exported.polygons),
                "inks": len(exported.inks),
                "texts": len(exported.texts),
                "highlights": len(exported.highlights),
                "takeoffs": len(exported.takeoffs),
            },
            {
                "arrows": 1,
                "rects": 2,
                "lines": 3,
                "dimensions": 4,
                "ovals": 5,
                "polygons": 7,
                "inks": 7,
                "texts": 8,
                "highlights": 9,
                "takeoffs": 0,
            },
        )
        self.assertEqual(
            [polygon.is_cloud for polygon in exported.polygons],
            [False] * 6 + [True],
        )
        self.assertEqual(exported.texts[0].content, "note")


_RED = (255, 0, 0)
_GREEN = (0, 255, 0)
_BLUE = (0, 0, 255)
_YELLOW = (255, 255, 0)
_WHITE = (255, 255, 255)
_BLACK = (0, 0, 0)


def _quadrant_image(width, height):
    """Top-left red, top-right green, bottom-left blue, bottom-right yellow."""
    image = QImage(width, height, QImage.Format.Format_ARGB32)
    for x in range(width):
        for y in range(height):
            top = y < height // 2
            left = x < width // 2
            colour = (_RED if left else _GREEN) if top else (_BLUE if left else _YELLOW)
            image.setPixelColor(x, y, QColor(*colour))
    return image


def _rgb(image, x, y):
    colour = image.pixelColor(x, y)
    return colour.red(), colour.green(), colour.blue()


class PdfPositionedOverlayPixelTests(unittest.TestCase):
    """Pixels of the raster overlay canvas (page cache faked, QPainter real).
    The sheet is 72 pt square with a calibration of 64 overlay units per sheet
    inch, so one overlay unit is 3.375 canvas pixels on the 216 px canvas.
    """

    def render(self, overlay, *, page_info=None, **page_overrides):
        exporter = _overlay_export_support__make_exporter(
            _overlay_export_support__FakeWriter()
        )
        self.cache = _overlay_export_support__RecordingImageCache(overlay)
        exporter._export_page_cache = self.cache
        values = {
            "overlay_image_path": "overlay.pdf",
            "image_show_mode": SHOW_OVERLAY,
            "width_pts": 72.0,
            "height_pts": 72.0,
        }
        values.update(page_overrides)
        return exporter._render_positioned_overlay_background(
            _overlay_export_support__page(**values),
            page_info or {"width": 72.0, "height": 72.0},
        )

    def assertColours(self, image, expected):
        for (x, y), colour in expected.items():
            self.assertEqual(_rgb(image, x, y), colour, (x, y))

    def test_a_non_square_overlay_is_stretched_into_its_rect_with_corners_in_place(
        self,
    ):
        # Rect 16..48 x 16..32 units is canvas x 54..162, y 54..108.
        image = self.render(
            _quadrant_image(20, 10), overlay_rect=(16.0, 16.0, 32.0, 16.0)
        )
        self.assertColours(
            image,
            {
                (56, 56): _RED,
                (98, 56): _RED,
                (118, 56): _GREEN,
                (160, 56): _GREEN,
                (56, 106): _BLUE,
                (98, 106): _BLUE,
                (118, 106): _YELLOW,
                (160, 106): _YELLOW,
                (56, 72): _RED,
                (56, 90): _BLUE,
                (53, 56): _WHITE,
                (163, 56): _WHITE,
                (56, 53): _WHITE,
                (56, 109): _WHITE,
                (100, 150): _WHITE,
            },
        )

    def test_a_one_pixel_wide_or_tall_overlay_is_still_drawn(self):
        # A 1 px wide overlay (red over blue) and a 2x1 one are not "empty".
        tall = QImage(1, 2, QImage.Format.Format_ARGB32)
        tall.setPixelColor(0, 0, QColor(*_RED))
        tall.setPixelColor(0, 1, QColor(*_BLUE))
        image = self.render(tall, overlay_rect=(16.0, 16.0, 32.0, 16.0))
        self.assertEqual(_rgb(image, 100, 60), _RED)
        self.assertEqual(_rgb(image, 100, 100), _BLUE)
        wide = QImage(2, 1, QImage.Format.Format_ARGB32)
        wide.setPixelColor(0, 0, QColor(*_RED))
        wide.setPixelColor(1, 0, QColor(*_BLUE))
        image = self.render(wide, overlay_rect=(16.0, 16.0, 32.0, 16.0))
        self.assertEqual(_rgb(image, 60, 80), _RED)
        self.assertEqual(_rgb(image, 160, 80), _BLUE)

    def test_an_overlay_rotates_about_its_rect_origin(self):
        # Quarter turn clockwise about canvas (135, 54): the image's x axis runs
        # down the canvas and its y axis runs toward the left.
        image = self.render(
            _quadrant_image(20, 10),
            overlay_rect=(40.0, 16.0, 32.0, 16.0),
            overlay_rotation=math.pi / 2,
        )
        self.assertColours(
            image,
            {
                (130, 60): _RED,
                (130, 150): _GREEN,
                (90, 60): _BLUE,
                (90, 150): _YELLOW,
                (140, 100): _WHITE,
                (70, 100): _WHITE,
                (130, 160): _GREEN,
                (130, 165): _WHITE,
            },
        )

    def test_a_half_turn_overlay_extends_up_and_left_of_the_rect_origin(self):
        image = self.render(
            _quadrant_image(20, 10),
            overlay_rect=(48.0, 32.0, 32.0, 16.0),
            overlay_rotation=math.pi,
        )
        # Origin canvas (162, 108): the rotated image covers x 54..162, y 54..108.
        self.assertColours(
            image,
            {
                (160, 106): _RED,
                (56, 106): _GREEN,
                (160, 56): _BLUE,
                (56, 56): _YELLOW,
                (164, 106): _WHITE,
                (160, 110): _WHITE,
            },
        )

    def test_deskew_rotation_adds_to_the_overlay_rotation(self):
        quarter = self.render(
            _quadrant_image(20, 10),
            overlay_rect=(40.0, 16.0, 32.0, 16.0),
            overlay_rotation=math.pi / 2,
        )
        for label, rotation, deskew in (
            ("deskew only", 0.0, math.pi / 2),
            ("split", math.pi / 4, math.pi / 4),
        ):
            with self.subTest(label):
                image = self.render(
                    _quadrant_image(20, 10),
                    overlay_rect=(40.0, 16.0, 32.0, 16.0),
                    overlay_rotation=rotation,
                    deskew_rotation_overlay=deskew,
                )
                for x, y in ((130, 60), (130, 150), (90, 60), (90, 150), (140, 100)):
                    self.assertEqual(_rgb(image, x, y), _rgb(quarter, x, y), (x, y))
        # A quarter turn plus a quarter turn is a half turn, not a cancellation.
        opposed = self.render(
            _quadrant_image(20, 10),
            overlay_rect=(48.0, 32.0, 32.0, 16.0),
            overlay_rotation=math.pi / 2,
            deskew_rotation_overlay=math.pi / 2,
        )
        self.assertEqual(_rgb(opposed, 160, 106), _RED)
        self.assertEqual(_rgb(opposed, 56, 56), _YELLOW)

    def test_a_rect_without_size_gives_no_picture(self):
        for rect in (
            (0.0, 0.0, 0.0, 0.0),
            (16.0, 16.0, 0.0, 16.0),
            (16.0, 16.0, 16.0, 0.0),
        ):
            with self.subTest(rect=rect):
                self.assertIsNone(
                    self.render(_quadrant_image(20, 10), overlay_rect=rect)
                )

    def test_the_canvas_follows_the_native_page_size_not_the_stored_dimensions(self):
        for width, height, expected in (
            (72.4, 10.0, (217, 30)),
            (72.6, 10.0, (218, 30)),
            (100.0, 40.0, (300, 120)),
            (0.1, 0.1, (1, 1)),
        ):
            with self.subTest(width=width, height=height):
                image = self.render(
                    _quadrant_image(4, 4),
                    page_info={"width": width, "height": height},
                    width_pts=5.0,
                    height_pts=5.0,
                    rotation=90,
                    overlay_rect=(0.0, 0.0, 64.0, 64.0),
                )
                self.assertEqual((image.width(), image.height()), expected)

    def test_overlays_are_requested_at_the_scale_of_their_source_type(self):
        self.render(_quadrant_image(4, 4), overlay_rect=(0.0, 0.0, 64.0, 64.0))
        self.assertEqual(
            self.cache.requests,
            [("overlay.pdf", 0, INTERACTIVE_PDF_RENDER_SCALE, 0)],
        )
        self.render(
            _quadrant_image(4, 4),
            overlay_image_path="overlay.tif",
            overlay_rect=(0.0, 0.0, 64.0, 64.0),
        )
        self.assertEqual(
            self.cache.requests,
            [("overlay.tif", 0, RASTER_NATIVE_RENDER_SCALE, 0)],
        )

    def test_a_null_or_missing_overlay_image_yields_no_canvas(self):
        self.assertIsNone(self.render(QImage(), overlay_rect=(0.0, 0.0, 64.0, 64.0)))
        self.assertIsNone(self.render(None, overlay_rect=(0.0, 0.0, 64.0, 64.0)))

    def test_upscaled_overlay_pixels_are_smoothly_interpolated(self):
        overlay = QImage(2, 1, QImage.Format.Format_ARGB32)
        overlay.setPixelColor(0, 0, QColor(*_RED))
        overlay.setPixelColor(1, 0, QColor(*_BLUE))
        image = self.render(overlay, overlay_rect=(0.0, 0.0, 64.0, 64.0))
        row = [_rgb(image, x, 100) for x in range(60, 160)]
        blended = [
            (r, g, b)
            for r, g, b in row
            if 0 < r < _FULL_CHANNEL and 0 < b < _FULL_CHANNEL
        ]
        self.assertGreater(len(blended), 20)
        reds = [r for r, _g, _b in row]
        self.assertEqual(reds, sorted(reds, reverse=True))
        self.assertTrue(all(g == 0 for _r, g, _b in row))

    def test_a_rotation_of_exactly_one_radian_is_applied(self):
        # Local (27, 13.5) is the centre of the red quadrant of a 108 x 54 px
        # placement at canvas (54, 54); one radian clockwise moves it to
        # (57.2, 84.0), where an unrotated overlay would show the blue quadrant.
        for rotation, deskew in ((1.0, 0.0), (0.0, 1.0), (0.5, 0.5)):
            with self.subTest(rotation=rotation, deskew=deskew):
                image = self.render(
                    _quadrant_image(20, 10),
                    overlay_rect=(16.0, 16.0, 32.0, 16.0),
                    overlay_rotation=rotation,
                    deskew_rotation_overlay=deskew,
                )
                self.assertEqual(_rgb(image, 57, 84), _RED)

    def test_the_overlay_is_clipped_to_the_page_canvas_when_the_rect_overhangs(self):
        image = self.render(
            _quadrant_image(8, 8), overlay_rect=(-32.0, -32.0, 160.0, 160.0)
        )
        self.assertEqual((image.width(), image.height()), (216, 216))
        # The rect spans -108..432 px, so its quadrant seams sit at canvas 162.
        self.assertColours(
            image,
            {
                (5, 5): _RED,
                (120, 120): _RED,
                (210, 5): _GREEN,
                (5, 210): _BLUE,
                (210, 210): _YELLOW,
            },
        )


class PdfRasterBackgroundFileTests(unittest.TestCase):
    """The Qt-written raster background PDF, read back through PDFium."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp_dir = temp.name
        self.exporter = _overlay_export_support__make_exporter(
            _overlay_export_support__FakeWriter()
        )

    def test_the_image_is_stretched_over_the_whole_page_without_flipping(self):
        output = self.exporter._write_raster_background_pdf(
            _quadrant_image(40, 20),
            {"width": 144.0, "height": 72.0},
            self.temp_dir,
            "composite",
        )
        page = _overlay_export_support__render_pdf_page(output, 1.0)
        self.assertEqual((page.width, page.height), (144, 72))
        for (x, y), colour in {
            (5, 5): _RED,
            (60, 10): _RED,
            (85, 10): _GREEN,
            (138, 5): _GREEN,
            (5, 66): _BLUE,
            (60, 60): _BLUE,
            (85, 60): _YELLOW,
            (138, 66): _YELLOW,
            (20, 24): _RED,
            (20, 48): _BLUE,
        }.items():
            self.assertTrue(
                _overlay_export_support__near(page.rgb(x, y), colour),
                (x, y, page.rgb(x, y)),
            )

    def test_the_page_size_comes_from_the_page_info_not_the_pixel_count(self):
        output = self.exporter._write_raster_background_pdf(
            _quadrant_image(8, 8),
            {"width": 100.0, "height": 50.0},
            self.temp_dir,
            "image",
        )
        page = _overlay_export_support__render_pdf_page(output, 2.0)
        self.assertEqual((page.width, page.height), (200, 100))
        self.assertTrue(_overlay_export_support__near(page.rgb(10, 10), _RED))
        self.assertTrue(_overlay_export_support__near(page.rgb(190, 90), _YELLOW))

    def test_the_file_is_created_in_the_given_directory_with_the_prefix(self):
        output = self.exporter._write_raster_background_pdf(
            _quadrant_image(4, 4),
            {"width": 72.0, "height": 72.0},
            self.temp_dir,
            "overlay",
        )
        path = Path(output)
        self.assertEqual(path.parent, Path(self.temp_dir))
        self.assertTrue(path.name.startswith("overlay_"), path.name)
        self.assertEqual(path.suffix, ".pdf")
        self.assertTrue(path.read_bytes().startswith(b"%PDF-"))

    def test_a_missing_or_null_image_writes_no_file(self):
        for image in (None, QImage()):
            with self.subTest(image=image):
                self.assertIsNone(
                    self.exporter._write_raster_background_pdf(
                        image,
                        {"width": 72.0, "height": 72.0},
                        self.temp_dir,
                        "image",
                    )
                )
        self.assertEqual(os.listdir(self.temp_dir), [])

    def test_an_inactive_pdf_painter_yields_no_background(self):
        class InactivePainter:
            def __init__(self, _target):
                pass

            @staticmethod
            def isActive():
                return False

            def drawImage(self, *_args):
                raise _inactive_painter_must_not_draw()

            def end(self):
                raise _inactive_painter_must_not_be_ended()

        with patch(
            "ost_visualizer.presentation.visualization.exporters.pdf_exporter.QPainter",
            InactivePainter,
        ):
            self.assertIsNone(
                self.exporter._write_raster_background_pdf(
                    _quadrant_image(4, 4),
                    {"width": 72.0, "height": 72.0},
                    self.temp_dir,
                    "image",
                )
            )

    def test_pixel_density_does_not_change_the_rendered_picture(self):
        pages = []
        for size in (8, 64):
            output = self.exporter._write_raster_background_pdf(
                _quadrant_image(size, size),
                {"width": 72.0, "height": 72.0},
                self.temp_dir,
                f"density{size}",
            )
            self.assertIn(
                "/MediaBox [0 0 72.000000 72.000000]",
                _overlay_export_support__read_pdf_text(output),
            )
            pages.append(_overlay_export_support__render_pdf_page(output, 1.0))
        for x, y in ((10, 10), (60, 10), (10, 60), (60, 60)):
            self.assertTrue(
                _overlay_export_support__near(pages[0].rgb(x, y), pages[1].rgb(x, y)),
                (x, y),
            )


class PdfRealExportRasterBackgroundTests(unittest.TestCase):
    """Whole export: real PDFExporter, page cache, Qt writer and native merge.
    The exported PDF is rendered back with PDFium and its pixels are checked.
    The sheet is 144 x 72 pt at 1 overlay unit per point (scale 1 : 72), so an
    overlay rect is expressed in points and a 2x render has 2 px per point.
    """

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        self.exporter = PDFExporter(
            OSTCoordinateSystem(),
            ColorService(),
            TakeoffDomainService(),
            UOMDomainService(),
            object(),
        )
        _pdf_geometry_support__write_pdf(
            self.dir / "main.pdf", 144, 72, content=b"0 0.5 0 rg 0 0 72 72 re f"
        )
        _quadrant_image(40, 20).save(str(self.dir / "main.tif"))
        _quadrant_image(20, 10).save(str(self.dir / "overlay.tif"))

    def run_export(self, **overrides):
        values = {
            "uid": "p",
            "name": "A",
            "width_pts": 144.0,
            "height_pts": 72.0,
            "scale_factor1": 1.0,
            "scale_factor2": 72.0,
        }
        for key, value in overrides.items():
            values[key] = str(self.dir / value) if key.endswith("_path") else value
        return self.exporter.export(
            [PageExportData(page=Page(**values))],
            str(self.dir / "out.pdf"),
            display_mode="color",
            grayscale_enabled=False,
            caption_settings=_overlay_export_support__DISABLED_CAPTION_SETTINGS,
            elevation_callouts=PdfElevationCallouts(enabled=False),
            inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
        )

    def export(self, **overrides):
        result = self.run_export(**overrides)
        self.assertTrue(result.success, result.error_message)
        return _overlay_export_support__render_pdf_page(self.dir / "out.pdf", 2.0)

    def assertPixels(self, page, expected):
        self.assertEqual((page.width, page.height), (288, 144))
        for (x, y), colour in expected.items():
            self.assertTrue(
                _overlay_export_support__near(page.rgb(x, y), colour),
                (x, y, page.rgb(x, y)),
            )

    def test_a_raster_main_image_is_exported_as_a_full_page_picture(self):
        page = self.export(image_path="main.tif", image_show_mode=SHOW_ORIGINAL)
        self.assertPixels(
            page,
            {
                (20, 20): _RED,
                (120, 30): _RED,
                (170, 30): _GREEN,
                (280, 20): _GREEN,
                (20, 130): _BLUE,
                (120, 110): _BLUE,
                (170, 110): _YELLOW,
                (280, 130): _YELLOW,
            },
        )

    def test_a_moved_raster_overlay_lands_where_its_rect_places_it(self):
        page = self.export(
            image_path="main.pdf",
            overlay_image_path="overlay.tif",
            overlay_rect=(72.0, 0.0, 72.0, 72.0),
            image_show_mode=SHOW_OVERLAY,
        )
        # Rect = right half of the sheet (x 144..288 px); the left half is paper.
        self.assertPixels(
            page,
            {
                (20, 20): _WHITE,
                (100, 130): _WHITE,
                (150, 10): _RED,
                (180, 30): _RED,
                (250, 30): _GREEN,
                (280, 10): _GREEN,
                (150, 135): _BLUE,
                (180, 110): _BLUE,
                (250, 110): _YELLOW,
                (280, 135): _YELLOW,
            },
        )

    def test_a_rotated_raster_overlay_is_exported_rotated_about_its_rect_origin(self):
        page = self.export(
            image_path="main.pdf",
            overlay_image_path="overlay.tif",
            overlay_rect=(72.0, 0.0, 72.0, 72.0),
            overlay_rotation=math.pi / 2,
            image_show_mode=SHOW_OVERLAY,
        )
        # Quarter turn about the rect origin (144 px, 0): the image fills
        # x 72..144 px (its y axis runs left) and y 0..144 px (its x axis runs down).
        self.assertPixels(
            page,
            {
                (110, 30): _RED,
                (110, 110): _GREEN,
                (30, 30): _BLUE,
                (30, 110): _YELLOW,
                (200, 70): _WHITE,
                (270, 130): _WHITE,
            },
        )

    def test_a_pdf_overlay_fills_its_rect_with_the_page_as_it_is_displayed(self):
        # Every overlay shows as 100 x 50 pt with one black quarter; the rect is
        # the right half of the sheet (x 144..288 px, y 0..144 px).
        left, right = (180, 108), (252, 108)
        for case, size, options, black, white in (
            (
                "user unit",
                (50, 25),
                {"user_unit": 2.0, "content": b"0 g 0 0 25 12.5 re f"},
                left,
                right,
            ),
            (
                "crop box",
                (200, 100),
                {
                    "crop_box": (100, 50, 200, 100),
                    "content": b"0 g 100 50 50 25 re f",
                },
                left,
                right,
            ),
            (
                "turned by 270 degrees",
                (50, 100),
                {"rotation": 270, "content": b"0 g 0 0 25 50 re f"},
                right,
                left,
            ),
        ):
            with self.subTest(case):
                _pdf_geometry_support__write_pdf(
                    self.dir / "overlay.pdf", *size, **options
                )
                page = self.export(
                    image_path="main.pdf",
                    overlay_image_path="overlay.pdf",
                    overlay_rect=(72.0, 0.0, 72.0, 72.0),
                    image_show_mode=SHOW_OVERLAY,
                )
                corners = [(-32, -32), (32, -32), (-32, 32), (32, 32)]
                self.assertPixels(
                    page,
                    {
                        **{(black[0] + x, black[1] + y): _BLACK for x, y in corners},
                        **{(white[0] + x, white[1] + y): _WHITE for x, y in corners},
                        (180, 68): _WHITE,
                        (252, 68): _WHITE,
                        (140, 108): _WHITE,
                    },
                )

    def test_an_unreadable_overlay_picture_stops_the_export_with_a_plain_message(self):
        (self.dir / "broken.png").write_bytes(b"not a picture")
        with self.assertLogs(
            "ost_visualizer.presentation.visualization.exporters.pdf_exporter",
            level="ERROR",
        ):
            result = self.run_export(
                image_path="main.pdf",
                overlay_image_path="broken.png",
                overlay_rect=(72.0, 0.0, 72.0, 72.0),
                image_show_mode=SHOW_BOTH,
            )
        self.assertFalse(result.success)
        self.assertEqual(
            result.error_message,
            PDF_EXPORTER_MESSAGE_THE_OVERLAY_FOR_PAGE_CANNOT_BE_OPENED.format(
                page_name="A"
            ),
        )

    def test_an_unreadable_overlay_shown_alone_stops_the_export_with_the_same_message(
        self,
    ):
        for name in ("broken.pdf", "broken.png", "broken.tif"):
            (self.dir / name).write_bytes(b"not a drawing")
        full = (0.0, 0.0, 144.0, 72.0)
        for name in ("broken.pdf", "broken.png", "broken.tif", "missing.pdf"):
            for rect in (full, (72.0, 0.0, 72.0, 72.0), (0.0, 0.0, 0.0, 0.0)):
                for shown in ({}, {"rotation": 90, "flip_x": True}):
                    with (
                        self.subTest(name=name, rect=rect, shown=shown),
                        self.assertLogs(
                            "ost_visualizer.presentation.visualization.exporters."
                            "pdf_exporter",
                            level="ERROR",
                        ),
                    ):
                        result = self.run_export(
                            image_path="main.pdf",
                            overlay_image_path=name,
                            overlay_rect=rect,
                            image_show_mode=SHOW_OVERLAY,
                            **shown,
                        )
                        self.assertFalse(result.success)
                        self.assertEqual(
                            result.error_message,
                            PDF_EXPORTER_MESSAGE_THE_OVERLAY_FOR_PAGE_CANNOT_BE_OPENED.format(
                                page_name="A"
                            ),
                        )

    def test_an_overlay_shown_alone_that_cannot_be_placed_stops_the_export(self):
        full = (0.0, 0.0, 144.0, 72.0)
        no_size = (0.0, 0.0, 0.0, 0.0)
        scale = PDF_EXPORTER_MESSAGE_THE_OVERLAY_FOR_PAGE_HAS_NO_VALID_SCALE
        size = PDF_EXPORTER_MESSAGE_THE_OVERLAY_FOR_PAGE_HAS_NO_SIZE
        cases = (
            ({"scale_factor1": 0.0, "scale_factor2": 0.0, "overlay_rect": full}, scale),
            ({"scale_factor1": 0.0, "overlay_rect": no_size}, scale),
            ({"scale_factor2": -1.0, "overlay_rect": full}, scale),
            ({"overlay_rotation": 0.1, "overlay_rect": no_size}, size),
            ({"deskew_rotation_overlay": 0.01, "overlay_rect": no_size}, size),
            ({"overlay_rotation": 0.1, "overlay_rect": (5.0, 5.0, 9.0, 0.0)}, size),
        )
        for name in ("main.pdf", "overlay.tif"):
            for values, message in cases:
                for shown in (
                    {"image_show_mode": SHOW_OVERLAY},
                    {"image_show_mode": SHOW_BOTH, "layer_visible": False},
                    {"image_show_mode": SHOW_OVERLAY, "rotation": 90, "flip_x": True},
                ):
                    with (
                        self.subTest(name=name, values=values, shown=shown),
                        self.assertLogs(
                            "ost_visualizer.presentation.visualization.exporters."
                            "pdf_exporter",
                            level="ERROR",
                        ),
                    ):
                        result = self.run_export(
                            image_path="main.pdf",
                            overlay_image_path=name,
                            **values,
                            **shown,
                        )
                        self.assertFalse(result.success)
                        self.assertEqual(
                            result.error_message, message.format(page_name="A")
                        )
                        self.assertFalse((self.dir / "out.pdf").exists())

    def test_only_an_export_of_both_drawings_has_pdf_layers(self):
        for mode, layered in ((SHOW_BOTH, True), (SHOW_OVERLAY, False)):
            with self.subTest(mode=mode):
                self.export(
                    image_path="main.pdf",
                    overlay_image_path="overlay.tif",
                    overlay_rect=(72.0, 0.0, 72.0, 72.0),
                    image_show_mode=mode,
                )
                output = self.dir / "out.pdf"
                text = _overlay_export_support__read_pdf_text(
                    output
                ) + _overlay_export_support__read_pdf_stream_text(output)
                self.assertEqual("/OCG" in text, layered)

    def test_main_and_overlay_are_flattened_into_one_tinted_picture(self):
        page = self.export(
            image_path="main.pdf",
            overlay_image_path="overlay.tif",
            overlay_rect=(72.0, 0.0, 72.0, 72.0),
            image_show_mode=SHOW_BOTH,
        )
        self.assertEqual((page.width, page.height), (288, 144))
        main_only = page.rgb(20, 20)
        # The comparison tint is a pink for the main drawing, never the raw colour
        # of either source, and the overlay area is distinguishable from it.
        self.assertNotIn(main_only, (_WHITE, (0, 128, 0)))
        self.assertGreater(main_only[0], main_only[2])
        overlay_samples = [
            page.rgb(x, y) for x, y in ((180, 30), (250, 30), (180, 110), (250, 110))
        ]
        self.assertTrue(all(sample != main_only for sample in overlay_samples))
        self.assertTrue(any(sample[2] > sample[0] for sample in overlay_samples))
        # Orientation survives the flattening: the yellow quadrant is brighter
        # than the blue one once tinted.
        self.assertGreater(sum(page.rgb(250, 110)), sum(page.rgb(180, 110)))

    def test_an_overlay_left_out_of_both_drawings_is_named_with_its_reason(self):
        size = PDF_EXPORTER_MESSAGE_THE_OVERLAY_ON_PAGE_WAS_LEFT_OUT_NO_SIZE
        scale = PDF_EXPORTER_MESSAGE_THE_OVERLAY_ON_PAGE_WAS_LEFT_OUT_NO_SCALE
        placed = (72.0, 0.0, 72.0, 72.0)
        for drawing, changes, message in (
            ("main.pdf", {"overlay_rect": (0.0, 0.0, 0.0, 0.0)}, size),
            ("main.tif", {"overlay_rect": (5.0, 5.0, 0.0, 9.0)}, size),
            ("main.pdf", {"overlay_rect": (5.0, 5.0, 9.0, 0.0)}, size),
            ("main.pdf", {"overlay_rect": placed, "scale_factor1": 0.0}, scale),
            ("main.tif", {"overlay_rect": placed, "scale_factor2": 0.0}, scale),
            ("main.pdf", {"overlay_rect": placed}, None),
        ):
            with self.subTest(drawing=drawing, changes=changes):
                result = self.run_export(
                    image_path=drawing,
                    overlay_image_path="overlay.tif",
                    image_show_mode=SHOW_BOTH,
                    **changes,
                )
                self.assertTrue(result.success, result.error_message)
                self.assertEqual(
                    result.left_out_overlays,
                    (message.format(page_name="A"),) if message else (),
                )
                self.assertEqual(result.warnings, ())
                page = _overlay_export_support__render_pdf_page(
                    self.dir / "out.pdf", 2.0
                )
                self.assertFalse(
                    _overlay_export_support__near(page.rgb(20, 20), _WHITE)
                )

    def test_an_overlay_with_a_damaged_angle_is_left_out_with_that_reason(self):
        angle = PDF_EXPORTER_MESSAGE_THE_OVERLAY_ON_PAGE_WAS_LEFT_OUT_STORED_ANGLE
        scale = PDF_EXPORTER_MESSAGE_THE_OVERLAY_ON_PAGE_WAS_LEFT_OUT_NO_SCALE
        placed = (72.0, 0.0, 72.0, 72.0)
        no_size = (0.0, 0.0, 0.0, 0.0)
        for overlay in ("overlay.tif", "main.pdf"):
            for changes, message in (
                ({"overlay_rotation": math.nan}, angle),
                ({"overlay_rotation": -math.inf}, angle),
                ({"deskew_rotation_overlay": math.nan}, angle),
                ({"deskew_rotation_overlay": math.inf}, angle),
                ({"overlay_rotation": math.nan, "overlay_rect": no_size}, angle),
                ({"overlay_rotation": math.nan, "scale_factor1": 0.0}, scale),
            ):
                with self.subTest(overlay=overlay, changes=changes):
                    result = self.run_export(
                        image_path="main.pdf",
                        overlay_image_path=overlay,
                        image_show_mode=SHOW_BOTH,
                        **{"overlay_rect": placed, **changes},
                    )
                    self.assertTrue(result.success, result.error_message)
                    self.assertEqual(
                        result.left_out_overlays, (message.format(page_name="A"),)
                    )
                    self.assertEqual(result.warnings, ())
                    page = _overlay_export_support__render_pdf_page(
                        self.dir / "out.pdf", 2.0
                    )
                    self.assertFalse(
                        _overlay_export_support__near(page.rgb(20, 20), _WHITE)
                    )
                    self.assertTrue(
                        _overlay_export_support__near(page.rgb(180, 30), _WHITE)
                    )

    def test_an_overlay_that_is_not_shown_with_the_drawing_is_not_reported(self):
        for changes in (
            {"image_show_mode": SHOW_ORIGINAL},
            {"image_show_mode": SHOW_OVERLAY},
        ):
            with self.subTest(changes=changes):
                result = self.run_export(
                    image_path="main.pdf",
                    overlay_image_path="overlay.tif",
                    overlay_rect=(0.0, 0.0, 0.0, 0.0),
                    **changes,
                )
                self.assertTrue(result.success, result.error_message)
                self.assertEqual(result.left_out_overlays, ())

    def test_a_picture_overlay_that_covers_the_page_is_exported_alone(self):
        for rect in ((0.0, 0.0, 144.0, 72.0), (0.0, 0.0, 0.0, 0.0)):
            with self.subTest(rect=rect):
                page = self.export(
                    image_path="main.pdf",
                    overlay_image_path="overlay.tif",
                    overlay_rect=rect,
                    image_show_mode=SHOW_OVERLAY,
                )
                self.assertPixels(page, {(20, 20): _RED, (280, 130): _YELLOW})

    def test_an_overlay_without_a_width_or_a_height_has_no_size(self):
        _pdf_geometry_support__write_pdf(
            self.dir / "square.pdf", 72, 72, content=b"1 0 0 rg 0 0 72 72 re f"
        )
        for rect in ((5.0, 5.0, 0.0, 9.0), (5.0, 5.0, 9.0, 0.0)):
            values = {
                "image_path": "main.pdf",
                "overlay_image_path": "square.pdf",
                "overlay_rect": rect,
                "image_show_mode": SHOW_OVERLAY,
            }
            with self.subTest(rect=rect):
                self.assertTrue(self.run_export(**values).success)
                result = self.run_export(**values, overlay_rotation=0.1)
                self.assertEqual(
                    result.error_message,
                    PDF_EXPORTER_MESSAGE_THE_OVERLAY_FOR_PAGE_HAS_NO_SIZE.format(
                        page_name="A"
                    ),
                )

    def test_an_overlay_with_a_size_that_cannot_be_drawn_at_all_cannot_be_opened(self):
        self.exporter._writer = SimpleNamespace(
            get_page_geometries=self.exporter._writer.get_page_geometries,
            get_last_error=lambda: "damaged",
            merge_pages_with_annotations=lambda *_arguments: False,
        )
        self.exporter._export_page_cache = SimpleNamespace(
            get_page=lambda *_arguments: None, clear=lambda: None
        )
        result = self.run_export(
            image_path="main.pdf",
            overlay_image_path="main.pdf",
            overlay_rect=(72.0, 0.0, 36.0, 36.0),
            image_show_mode=SHOW_OVERLAY,
        )
        self.assertEqual(
            result.error_message,
            PDF_EXPORTER_MESSAGE_THE_OVERLAY_FOR_PAGE_CANNOT_BE_OPENED.format(
                page_name="A"
            ),
        )
        without_a_stored_size = self.run_export(
            image_path="main.pdf",
            overlay_image_path="main.pdf",
            overlay_rect=(72.0, 0.0, 36.0, 36.0),
            image_show_mode=SHOW_OVERLAY,
            width_pts=0.0,
            height_pts=0.0,
        )
        self.assertEqual(without_a_stored_size.error_message, result.error_message)

    def test_a_picture_drawing_that_cannot_be_opened_stops_the_export(self):
        output = self.dir / "out.pdf"
        for extension in (".tif", ".tiff", ".TIF", ".png"):
            (self.dir / f"broken{extension}").write_bytes(b"not a picture")
            for name in (f"missing{extension}", f"broken{extension}"):
                for mode in (SHOW_ORIGINAL, SHOW_BOTH):
                    with self.subTest(name=name, mode=mode):
                        output.write_bytes(b"older file")
                        result = self.run_export(image_path=name, image_show_mode=mode)
                        self.assertFalse(result.success)
                        self.assertEqual(
                            result.error_message,
                            PDF_EXPORTER_MESSAGE_THE_DRAWING_FILE_FOR_PAGE_IS_MISSING.format(
                                page_name="A"
                            ),
                        )
                        self.assertEqual(output.read_bytes(), b"older file")

    def test_a_missing_picture_drawing_that_is_not_shown_does_not_stop_the_export(self):
        hidden = self.export(
            image_path="missing.tif",
            image_show_mode=SHOW_ORIGINAL,
            layer_visible=False,
        )
        self.assertPixels(hidden, {(20, 20): _WHITE, (280, 130): _WHITE})
        overlay = self.export(
            image_path="missing.tif",
            overlay_image_path="overlay.tif",
            overlay_rect=(0.0, 0.0, 144.0, 72.0),
            image_show_mode=SHOW_OVERLAY,
        )
        self.assertPixels(overlay, {(20, 20): _RED, (280, 130): _YELLOW})

    def test_a_page_without_a_stored_size_gets_its_own_message(self):
        turned = {
            "overlay_image_path": "overlay.tif",
            "overlay_rect": (0.0, 0.0, 72.0, 72.0),
            "overlay_rotation": 0.1,
        }
        drawing = {"image_path": "main.tif"}
        for width, height in ((0.0, 72.0), (144.0, 0.0), (0.0, 0.0)):
            size = {"width_pts": width, "height_pts": height}
            for shown in (
                {**turned, **drawing, "image_show_mode": SHOW_OVERLAY},
                {**turned, **drawing, "image_show_mode": SHOW_BOTH},
                {**turned, "image_show_mode": SHOW_OVERLAY},
                {**drawing, "image_show_mode": SHOW_ORIGINAL},
                {},
            ):
                with self.subTest(size=size, shown=shown):
                    result = self.run_export(**size, **shown)
                    self.assertFalse(result.success)
                    self.assertEqual(
                        result.error_message,
                        PDF_EXPORTER_MESSAGE_PAGE_HAS_NO_VALID_SIZE.format(
                            page_name="A"
                        ),
                    )
            with self.subTest(size=size, drawing="pdf"):
                self.export(
                    **size,
                    **turned,
                    image_path="main.pdf",
                    image_show_mode=SHOW_OVERLAY,
                )

    def test_the_export_leaves_no_temporary_files_behind(self):
        # A private temp root, so concurrent processes cannot disturb the listing.
        private = self.dir / "private-temp"
        private.mkdir()
        with patch.object(tempfile, "tempdir", str(private)):
            self.export(
                image_path="main.pdf",
                overlay_image_path="overlay.tif",
                overlay_rect=(72.0, 0.0, 72.0, 72.0),
                image_show_mode=SHOW_OVERLAY,
            )
        self.assertEqual(os.listdir(private), [])


class PdfTurnedRectangleExportTests(unittest.TestCase):
    """The drawing holds the same rectangle as a wide gray band, so the exported
    border must lie inside that band however the page is turned."""

    WIDTH, HEIGHT, SCALE = 240.0, 180.0, 2.0
    SIDES = (120.0, 40.0)

    def corners(self, degrees):
        angle = math.radians(degrees)
        across, down = (side / 2.0 for side in self.SIDES)
        return [
            (
                110.0 + x * math.cos(angle) - y * math.sin(angle),
                80.0 + x * math.sin(angle) + y * math.cos(angle),
            )
            for x, y in (
                (-across, -down),
                (across, -down),
                (across, down),
                (-across, down),
            )
        ]

    def export(self, degrees, **page_values):
        ring = self.corners(degrees)
        band = " ".join(
            f"{x:.4f} {self.HEIGHT - y:.4f} {'l' if index else 'm'}"
            for index, (x, y) in enumerate(ring)
        )
        rectangle = BidAnnotation(
            uid="rectangle",
            annotation_type=ANNOTATION_TYPE_RECT,
            page_uid="p",
            position=[
                *(value for index in (0, 2, 3, 1) for value in ring[index]),
                math.radians(degrees),
            ],
            color="#ff0000",
            width=2.0,
        )
        exporter = PDFExporter(
            OSTCoordinateSystem(),
            ColorService(),
            TakeoffDomainService(),
            UOMDomainService(),
            object(),
        )
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source.pdf"
            _pdf_geometry_support__write_pdf(
                source,
                self.WIDTH,
                self.HEIGHT,
                content=f"0.7 G 12 w {band} h S".encode("ascii"),
            )
            output = Path(directory) / "out.pdf"
            page = Page(
                uid="p",
                name="A",
                image_path=str(source),
                scale_factor1=1.0,
                scale_factor2=72.0,
                **page_values,
            )
            result = exporter.export(
                [PageExportData(page=page)],
                str(output),
                display_mode="color",
                grayscale_enabled=False,
                caption_settings=_overlay_export_support__DISABLED_CAPTION_SETTINGS,
                elevation_callouts=PdfElevationCallouts(enabled=False),
                inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
                bid_annotations=[rectangle],
            )
            self.assertTrue(result.success, result.error_message)
            return _overlay_export_support__render_pdf_page(output, self.SCALE)

    def assertBorderInsideTheBand(self, image):
        red = {
            (x, y)
            for x in range(image.width)
            for y in range(image.height)
            if _overlay_export_support__near(image.rgb(x, y), _RED, 60)
        }
        outside = [
            (x, y)
            for x, y in red
            if any(
                _overlay_export_support__near(image.rgb(x + dx, y + dy), _WHITE)
                for dx, dy in ((-2, 0), (2, 0), (0, -2), (0, 2))
            )
        ]
        self.assertEqual(outside, [])
        drawn = 2.0 * sum(self.SIDES) * 2.0 * self.SCALE**2
        self.assertGreater(len(red), 0.7 * drawn)
        self.assertLess(len(red), 1.2 * drawn)

    def test_a_turned_rectangle_covers_its_place_on_every_turned_page(self):
        for rotation in (0, 90, 180, 270):
            for flip_x, flip_y in (
                (False, False),
                (True, False),
                (False, True),
                (True, True),
            ):
                with self.subTest(rotation=rotation, flip_x=flip_x, flip_y=flip_y):
                    self.assertBorderInsideTheBand(
                        self.export(
                            37.0, rotation=rotation, flip_x=flip_x, flip_y=flip_y
                        )
                    )

    def test_a_rectangle_covers_its_place_at_every_angle(self):
        for degrees in (0.0, 1.0, 45.0, 90.0, 127.0, 180.0, 270.0, 300.0):
            with self.subTest(degrees=degrees):
                self.assertBorderInsideTheBand(self.export(degrees))


class PdfRasterBackgroundSourceTests(unittest.TestCase):
    """Fallbacks of the single-source background helpers (faked page cache)."""

    def setUp(self):
        self.exporter = _overlay_export_support__make_exporter(
            _overlay_export_support__FakeWriter()
        )
        self.page_info = {"width": 72.0, "height": 72.0}

    def test_an_absent_main_or_overlay_path_is_never_requested_from_the_cache(self):
        cache = _overlay_export_support__RecordingImageCache(_quadrant_image(4, 4))
        self.exporter._export_page_cache = cache
        data = type("Data", (), {})()
        self.assertFalse(
            self.exporter._try_main_background(
                data,
                _overlay_export_support__page(image_path=None),
                self.page_info,
                "unused",
            )
        )
        # A calibrated overlay without a size yet counts as full page, which is
        # the direct-source branch; an empty path must stop there.
        self.assertFalse(
            self.exporter._try_overlay_background(
                data,
                _overlay_export_support__page(
                    overlay_image_path=None, overlay_rect=(0.0, 0.0, 0.0, 0.0)
                ),
                self.page_info,
                "unused",
            )
        )
        self.assertFalse(
            self.exporter._try_overlay_background(
                data,
                _overlay_export_support__page(
                    overlay_image_path=None,
                    scale_factor1=0.0,
                    overlay_rect=(0.0, 0.0, 1.0, 1.0),
                ),
                self.page_info,
                "unused",
            )
        )
        self.assertEqual(cache.requests, [])
        self.assertFalse(hasattr(data, "source_pdf"))

    def test_a_raster_source_that_cannot_be_drawn_is_not_used(self):
        self.exporter._export_page_cache = _overlay_export_support__ImageCache(None)
        data = type("Data", (), {})()
        with tempfile.TemporaryDirectory() as temp_dir:
            self.assertFalse(
                self.exporter._try_single_source_background(
                    data, "main.tif", 0, self.page_info, temp_dir, "image"
                )
            )
            self.assertEqual(os.listdir(temp_dir), [])
        self.assertFalse(hasattr(data, "source_pdf"))

    def test_raster_sources_are_written_with_their_role_as_file_prefix(self):
        self.exporter._export_page_cache = _overlay_export_support__ImageCache(
            _quadrant_image(4, 4)
        )
        prefixes = []
        self.exporter._write_raster_background_pdf = (
            lambda _image, _page_info, temp_dir, prefix: (
                prefixes.append(prefix) or f"{temp_dir}/{prefix}.pdf"
            )
        )
        data = type("Data", (), {})()
        self.assertTrue(
            self.exporter._try_main_background(
                data,
                _overlay_export_support__page(image_path="main.tif"),
                self.page_info,
                "tmp",
            )
        )
        self.assertEqual(data.source_pdf, "tmp/image.pdf")
        self.assertTrue(
            self.exporter._try_overlay_background(
                data,
                _overlay_export_support__page(
                    overlay_image_path="overlay.tif", overlay_rect=(0.0, 0.0, 0.0, 0.0)
                ),
                self.page_info,
                "tmp",
            )
        )
        self.assertEqual(data.source_pdf, "tmp/overlay.pdf")
        self.assertEqual(prefixes, ["image", "overlay"])

    def test_a_pdf_source_is_used_directly_with_its_page_index(self):
        cache = _overlay_export_support__RecordingImageCache(_quadrant_image(4, 4))
        self.exporter._export_page_cache = cache
        data = type("Data", (), {})()
        self.assertTrue(
            self.exporter._try_single_source_background(
                data, "main.pdf", 3, self.page_info, "unused", "image"
            )
        )
        self.assertEqual(
            (data.source_pdf, data.page_index, data.is_blank), ("main.pdf", 3, False)
        )
        self.assertEqual(cache.requests, [])

    def test_a_rasterized_overlay_is_written_with_the_overlay_prefix(self):
        self.exporter._export_page_cache = _overlay_export_support__ImageCache(
            _quadrant_image(4, 4)
        )
        calls = []
        self.exporter._write_raster_background_pdf = (
            lambda image, page_info, temp_dir, prefix: (
                calls.append(
                    (image.width(), image.height(), page_info, temp_dir, prefix)
                )
                or "written.pdf"
            )
        )
        result = self.exporter._create_overlay_rect_background_pdf(
            _overlay_export_support__page(
                overlay_image_path="overlay.pdf",
                image_show_mode=SHOW_OVERLAY,
                width_pts=72.0,
                height_pts=72.0,
                overlay_rect=(16.0, 16.0, 32.0, 32.0),
            ),
            self.page_info,
            "tmp",
        )
        self.assertEqual(result, "written.pdf")
        self.assertEqual(calls, [(216, 216, self.page_info, "tmp", "overlay")])

    def test_a_composite_background_is_written_with_the_composite_prefix(self):
        prefixes = []
        self.exporter._export_composite_renderer = type(
            "Renderer",
            (),
            {
                "render_composite": staticmethod(
                    lambda *_a, **_k: QImage(4, 4, QImage.Format.Format_ARGB32)
                )
            },
        )()
        self.exporter._write_raster_background_pdf = (
            lambda _image, _page_info, _temp_dir, prefix: (
                prefixes.append(prefix) or "composite.pdf"
            )
        )
        self.assertEqual(
            self.exporter._create_composite_background_pdf(
                _overlay_export_support__page(), self.page_info, "tmp"
            ),
            "composite.pdf",
        )
        self.assertEqual(prefixes, ["composite"])


class _ChangedMergeWriter:
    """The native writer; the merge of the export is followed by one more step."""

    def __init__(self, after_merge):
        self._writer = ost_pdf_writer.PDFWriter()
        self._after_merge = after_merge

    def __getattr__(self, name):
        return getattr(self._writer, name)

    def merge_pages_with_annotations(self, pages, output_path):
        merged = self._writer.merge_pages_with_annotations(pages, output_path)
        return self._after_merge(output_path) if merged else False


def _cut_off(path):
    os.truncate(path, 100)
    return False


def _cut_off_and_raise(path):
    os.truncate(path, 100)
    raise MemoryError


def _remove(path):
    os.remove(path)
    return True


def _empty(path):
    os.truncate(path, 0)
    return True


class PdfExportReplacesTheOldFileTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.folder = self.root / "Jos\u00e9"
        self.folder.mkdir()
        self.source = self.root / "drawing.pdf"
        pages = []
        for width in (300.0, 400.0, 500.0):
            page = ost_pdf_writer.PageExportData()
            page.is_blank = True
            page.page_width = width
            page.page_height = 200.0
            pages.append(page)
        writer = ost_pdf_writer.PDFWriter()
        self.assertTrue(
            writer.merge_pages_with_annotations(pages, str(self.source)),
            writer.get_last_error(),
        )
        self.enterContext(
            self.assertLogs(
                "ost_visualizer.presentation.visualization.exporters.pdf_exporter"
            )
        )
        logging.getLogger(
            "ost_visualizer.presentation.visualization.exporters.pdf_exporter"
        ).info("the logs of each export are kept off the screen")

    def _pages(self, *indexes):
        return [
            PageExportDto(
                page=_overlay_export_support__page(
                    uid=f"page-{index}",
                    image_path=str(self.source),
                    page_index=index,
                    width_pts=300.0 + 100.0 * index,
                    height_pts=200.0,
                )
            )
            for index in indexes
        ]

    def _export(self, path, writer=None, pages=None, on_progress=None):
        exporter = _overlay_export_support__make_exporter(
            writer or ost_pdf_writer.PDFWriter()
        )
        return exporter.export(
            pages or self._pages(0),
            str(path),
            display_mode="color",
            grayscale_enabled=False,
            caption_settings=_overlay_export_support__DISABLED_CAPTION_SETTINGS,
            elevation_callouts=PdfElevationCallouts(enabled=False),
            inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
            on_progress=on_progress,
        )

    def _without_a_size(self, *names, width=0.0, height=0.0, **drawing):
        return [
            PageExportDto(
                page=_overlay_export_support__page(
                    uid=name,
                    name=name,
                    width_pts=width,
                    height_pts=height,
                    **{"image_path": None, **drawing},
                )
            )
            for name in names
        ]

    def test_every_page_without_a_size_is_named_before_any_page_is_drawn(self):
        output = self.folder / "export.pdf"
        progress = []
        usable, damaged = self._pages(0), self._pages(9)
        for size in ({"width": 612.0}, {"height": 792.0}, {}, {"width": -1.0}):
            for names in (("A1",), ("A1", "A2"), ("A1", "A2", "A3", "A4", "A5")):
                pages = [
                    *usable,
                    *damaged,
                    *self._without_a_size(*names, **size),
                    *usable,
                ]
                message = (
                    PDF_EXPORTER_MESSAGE_PAGE_HAS_NO_VALID_SIZE.format(page_name="A1")
                    if len(names) == 1
                    else PDF_EXPORTER_MESSAGE_PAGES_HAVE_NO_VALID_SIZE.format(
                        page_names=", ".join(names)
                    )
                )
                for old in (None, b"older file"):
                    with self.subTest(size=size, names=names, old=old):
                        if old:
                            output.write_bytes(old)
                        else:
                            output.unlink(missing_ok=True)
                        result = self._export(
                            output,
                            pages=pages,
                            on_progress=lambda *step: progress.append(step),
                        )
                        self.assertFalse(result.success)
                        self.assertEqual(result.error_message, message)
                        self.assertEqual(result.error_code, ExportErrorCode.UNEXPECTED)
                        self.assertEqual(
                            [path.read_bytes() for path in self.folder.iterdir()],
                            [old] if old else [],
                        )
        self.assertEqual(progress, [])

    def test_only_a_pdf_drawing_gives_a_page_its_size(self):
        source = str(self.source)
        for drawing in (
            {},
            {"image_path": "scan.tif"},
            {"overlay_image_path": source, "image_show_mode": SHOW_OVERLAY},
            {"image_path": "scan.tif", "overlay_image_path": source},
        ):
            with self.subTest(drawing=drawing):
                result = self._export(
                    self.folder / "export.pdf",
                    pages=self._without_a_size("A1", **drawing),
                )
                self.assertEqual(
                    result.error_message,
                    PDF_EXPORTER_MESSAGE_PAGE_HAS_NO_VALID_SIZE.format(page_name="A1"),
                )
                self.assertEqual(os.listdir(self.folder), [])

    def test_a_page_smaller_than_a_point_still_has_a_size(self):
        output = self.folder / "export.pdf"
        result = self._export(
            output, pages=self._without_a_size("A1", width=0.5, height=0.5)
        )
        self.assertTrue(result.success, result.error_message)
        self.assertEqual(self._page_widths(output), [0.5])

    def test_a_page_without_a_stored_size_takes_it_from_its_own_page_of_the_pdf(self):
        output = self.folder / "export.pdf"
        for size in ({"width": 612.0}, {"height": 792.0}, {}):
            pages = [
                page
                for index in (2, 0, 1)
                for page in self._without_a_size(
                    f"A{index}", image_path=str(self.source), page_index=index, **size
                )
            ]
            with self.subTest(size=size):
                result = self._export(output, pages=pages)
                self.assertTrue(result.success, result.error_message)
                self.assertEqual(result.page_count, 3)
                self.assertEqual(self._page_widths(output), [500.0, 300.0, 400.0])

    def test_a_page_without_a_stored_size_whose_pdf_cannot_be_read_stops_the_export(
        self,
    ):
        output = self.folder / "export.pdf"
        damaged = self.root / "damaged.pdf"
        damaged.write_bytes(b"not a PDF")
        for path, index in (
            (self.root / "missing.pdf", 0),
            (damaged, 0),
            (self.source, 3),
        ):
            with self.subTest(path=path.name, index=index):
                output.write_bytes(b"older file")
                result = self._export(
                    output,
                    pages=[
                        *self._pages(0),
                        *self._without_a_size(
                            "A1", image_path=str(path), page_index=index
                        ),
                    ],
                )
                self.assertFalse(result.success)
                self.assertEqual(
                    result.error_message,
                    PDF_EXPORTER_MESSAGE_THE_DRAWING_FILE_FOR_PAGE_IS_MISSING.format(
                        page_name="A1"
                    ),
                )
                self.assertEqual(output.read_bytes(), b"older file")

    def _page_widths(self, path):
        return [
            geometry.media_box[2]
            for geometry in ost_pdf_writer.PDFWriter().get_page_geometries(str(path))
        ]

    def _assert_failure_keeps_the_old_file(self, export):
        for name in ("out.pdf", "\u00c1rea \u2265 6.pdf"):
            path = self.folder / name
            path.write_bytes(b"old\r\n")
            with self.subTest(name=name):
                result = export(path)
                if result is not None:
                    self.assertFalse(result.success)
                self.assertEqual(path.read_bytes(), b"old\r\n")
                self.assertEqual(list(self.folder.iterdir()), [path])
            path.unlink()

    def test_a_merge_that_stops_after_it_began_keeps_the_old_file(self):
        for after_merge in (_cut_off, _cut_off_and_raise, _remove, _empty):
            with self.subTest(after_merge=after_merge.__name__):
                self._assert_failure_keeps_the_old_file(
                    lambda path, step=after_merge: self._export(
                        path, _ChangedMergeWriter(step)
                    )
                )

    def test_a_merge_that_stops_after_it_began_leaves_no_new_file(self):
        for after_merge in (_cut_off, _cut_off_and_raise, _remove, _empty):
            with self.subTest(after_merge=after_merge.__name__):
                result = self._export(
                    self.folder / "out.pdf", _ChangedMergeWriter(after_merge)
                )
                self.assertFalse(result.success)
                self.assertEqual(list(self.folder.iterdir()), [])

    def test_a_missing_or_empty_output_is_a_write_failure(self):
        for after_merge in (_remove, _empty):
            with self.subTest(after_merge=after_merge.__name__):
                result = self._export(
                    self.folder / "out.pdf", _ChangedMergeWriter(after_merge)
                )
                self.assertEqual(result.error_code, ExportErrorCode.WRITE_FAILED)
                self.assertEqual(
                    result.error_message,
                    EXPORT_SERVICE_MESSAGE_THE_FILE_COULD_NOT_BE_WRITTEN,
                )

    def test_an_interrupted_merge_keeps_the_old_file(self):
        def interrupt(path):
            os.truncate(path, 100)
            raise KeyboardInterrupt

        def export(path):
            with self.assertRaises(KeyboardInterrupt):
                self._export(path, _ChangedMergeWriter(interrupt))

        self._assert_failure_keeps_the_old_file(export)

    def test_an_export_stopped_between_two_pages_keeps_the_old_file(self):
        def stop_at_the_second_page(current, _total, _name):
            if current > 1:
                raise KeyboardInterrupt

        def export(path):
            with self.assertRaises(KeyboardInterrupt):
                self._export(
                    path,
                    pages=self._pages(0, 1),
                    on_progress=stop_at_the_second_page,
                )

        self._assert_failure_keeps_the_old_file(export)

    def test_a_chosen_file_that_another_program_holds_is_kept(self):
        def export(path):
            with open(path, "rb"):
                result = self._export(path)
            self.assertEqual(result.error_code, ExportErrorCode.WRITE_FAILED)
            return result

        self._assert_failure_keeps_the_old_file(export)

    def test_a_folder_that_refuses_new_files_keeps_the_old_file(self):
        def export(path):
            with no_new_files(self, self.folder):
                result = self._export(path)
            self.assertEqual(result.error_code, ExportErrorCode.WRITE_FAILED)
            return result

        self._assert_failure_keeps_the_old_file(export)

    def test_a_finished_export_replaces_the_old_file(self):
        path = self.folder / "\u00c1rea.pdf"
        for indexes, widths in (((1,), [400.0]), ((2, 0, 1), [500.0, 300.0, 400.0])):
            with self.subTest(pages=len(indexes)):
                path.write_bytes(b"old")
                progress = []
                result = self._export(
                    path,
                    pages=self._pages(*indexes),
                    on_progress=lambda *step, seen=progress: seen.append(step[:2]),
                )
                self.assertTrue(result.success, result.error_message)
                self.assertEqual(self._page_widths(path), widths)
                self.assertEqual(
                    progress,
                    [(step, len(indexes)) for step in range(1, len(indexes) + 1)],
                )
                self.assertEqual(list(self.folder.iterdir()), [path])

    def test_a_drawing_of_the_exported_pages_is_never_replaced(self):
        drawing = self.source.read_bytes()
        link = self.folder / "other name.pdf"
        os.link(self.source, link)
        base = self._pages(0)
        overlay = self._pages(0)
        overlay[0].page.overlay_image_path = str(self.source)
        overlay[0].page.image_path = ""
        for pages in (base, overlay):
            for path in (self.source, link):
                with self.subTest(path=path.name, base=pages[0].page.image_path != ""):
                    result = self._export(path, pages=pages)
                    self.assertFalse(result.success)
                    self.assertEqual(result.error_code, ExportErrorCode.WRITE_FAILED)
                    self.assertEqual(
                        result.error_message,
                        EXPORT_HANDLER_MESSAGE_CANNOT_SAVE_OVER_A_SELECTED_BASE,
                    )
                    self.assertEqual(path.read_bytes(), drawing)
                    self.assertTrue(os.path.samefile(link, self.source))
        self.assertEqual(list(self.folder.iterdir()), [link])
