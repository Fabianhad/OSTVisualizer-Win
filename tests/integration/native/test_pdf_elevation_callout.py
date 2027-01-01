import re
import tempfile
import unittest
import zlib
from pathlib import Path

from ost_visualizer.application.dtos.annotation_caption_dto import (
    AnnotationCaptionSettingsDto,
)
from ost_visualizer.application.services.annotation_caption_resolver import (
    AnnotationCaptionResolver,
)
from ost_visualizer.domain.entities.config import Config
from ost_visualizer.domain.services.coordinate_transformation_service import (
    OSTCoordinateSystem,
)
from ost_visualizer.domain.services.takeoff_service_impl import TakeoffDomainService
from ost_visualizer.domain.services.uom_service_impl import UOMDomainService
from ost_visualizer.presentation.visualization.exporters import ost_pdf_writer
from ost_visualizer.presentation.visualization.exporters.pdf_exporter import PDFExporter
from ost_visualizer.presentation.visualization.services.color_service import (
    ColorService,
)
from tests.domain.services.elevation_support import (
    _EXPECTED_PDF_CALLOUT_LINES as _elevation_support__EXPECTED_PDF_CALLOUT_LINES,
    _area_condition as _elevation_support__area_condition,
    _area_takeoff as _elevation_support__area_takeoff,
)
from tests.helpers import native_build


class PdfElevationCalloutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        native_build.require_current_build(ost_pdf_writer)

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
        self.takeoff = _elevation_support__area_takeoff(
            position=[250.0, 250.0, 350.0, 250.0, 350.0, 350.0, 250.0, 350.0]
        )
        self.page_info = {
            "scale_factor1": 1.0,
            "scale_factor2": 72.0,
            "rotation": 0,
            "flip_x": False,
            "flip_y": False,
            "width": 612.0,
            "height": 792.0,
            "view_scale": 2.0,
        }

    def collect_callouts(self, *takeoffs):
        _polygons, callouts = self.exporter._collect_takeoffs(
            takeoffs,
            {self.condition.uid: self.condition},
            self.page_info,
            inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
            caption_settings=AnnotationCaptionSettingsDto(False, ()),
            elevation_callouts_enabled=True,
            elevation_callout_color="#ff0033",
        )
        self.assertEqual(len(callouts), 1)
        return callouts

    def test_a_hole_is_left_out_of_the_cubic_yards(self):
        hole = _elevation_support__area_takeoff(
            uid="hole-1",
            parent_uid=self.takeoff.uid,
            position=[275.0, 275.0, 325.0, 275.0, 325.0, 325.0, 275.0, 325.0],
        )
        (callout,) = self.collect_callouts(self.takeoff, hole)
        self.assertEqual(
            callout.content.split("\n"),
            [*_elevation_support__EXPECTED_PDF_CALLOUT_LINES[:-1], "3.86 CY"],
        )

    def test_native_textbox_pipeline_writes_all_four_callout_lines(self):
        callouts = self.collect_callouts(self.takeoff)
        page = ost_pdf_writer.PageExportData()
        page.is_blank = True
        page.page_width = 612.0
        page.page_height = 792.0
        page.rotation = 0
        page.texts = callouts
        with tempfile.TemporaryDirectory() as temp_dir:
            output_path = str(Path(temp_dir) / "callout.pdf")
            writer = ost_pdf_writer.PDFWriter()
            self.assertTrue(writer.merge_pages_with_annotations([page], output_path))
            pdf_bytes = Path(output_path).read_bytes()
        self.assertIn(b"/Subtype /FreeText", pdf_bytes)
        appearance_streams = []
        for match in re.finditer(rb"stream\r?\n(.*?)endstream", pdf_bytes, re.DOTALL):
            stream = match.group(1)
            stream = zlib.decompressobj().decompress(stream)
            if b"F9" in stream:
                appearance_streams.append(stream)
        self.assertEqual(len(appearance_streams), 1)
        # The four lines are separate text-show operators in the given order,
        # not one joined string.
        shown_lines = [
            (float(x), float(y), text.decode("ascii"))
            for x, y, text in re.findall(
                rb"1 0 0 1 (\S+) (\S+) Tm \((.*?)\) Tj", appearance_streams[0]
            )
        ]
        # Every line is centered on x = 300 and the lines are 11.5 pt apart.
        self.assertEqual(
            shown_lines,
            list(
                zip(
                    (294.5, 280.5, 283.25, 282.0),
                    (505.0, 493.5, 482.0, 470.5),
                    _elevation_support__EXPECTED_PDF_CALLOUT_LINES,
                    strict=True,
                )
            ),
        )
        self.assertIn(b"/DA (1 0 0.2 rg /Helv 10 Tf)", pdf_bytes)
        # Centered 180 x 52 pt callout box (_ELEVATION_CALLOUT_BOX_WIDTH/HEIGHT).
        self.assertIn(b"/Q 1", pdf_bytes)
        rect = [
            float(value)
            for value in re.search(rb"/Rect \[\s*([^\]]+)\]", pdf_bytes)
            .group(1)
            .split()
        ]
        self.assertEqual(rect, [210.0, 466.0, 390.0, 518.0])
