import math
import os
import re
import tempfile
import unittest
import zlib
from datetime import UTC, datetime
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import (
    QApplication,
)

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
from ost_visualizer.infrastructure.mdb.xml_documents import parse_xml_text
from ost_visualizer.presentation.visualization.exporters import ost_pdf_writer
from ost_visualizer.presentation.visualization.exporters.pdf_exporter import (
    PDFExporter,
    _is_drawn_with_question_marks,
)
from ost_visualizer.presentation.visualization.pdf import ost_pdf
from ost_visualizer.presentation.visualization.pdf.renderers.annotation_renderer import (
    calculate_highlight_quad_path,
    upright_label_angle,
)
from tests.helpers import native_build
from tests.integration.rendering.pdf_geometry_support import (
    _annotation_blocks as _pdf_geometry_support__annotation_blocks,
    _appearance_block as _pdf_geometry_support__appearance_block,
    _ColorService as _pdf_geometry_support__ColorService,
    _TakeoffService as _pdf_geometry_support__TakeoffService,
    _UomService as _pdf_geometry_support__UomService,
    _write_pdf as _pdf_geometry_support__write_pdf,
)

_COLOR = [255, 0, 51]
_INK_LEVEL = 200
_NUMBER = r"-?\d+(?:\.\d+)?"
_EXPONENT = re.compile(r"\d[eE][+-]?\d")
_PDF_STRING = r"\((?:\\.|[^\\()])*\)"
_PDF_TOKEN = re.compile(
    _PDF_STRING + r"|<<|>>|<[0-9A-Fa-f]*>|\[|\]|/[^\s/\[\]()<>]*|[^\s/\[\]()<>]+"
)
_PDF_DATE = r"\(D:\d{14}(?:Z|[+-]\d\d'\d\d')\)"
_COMMON_FIELDS = {
    "/AP": "<< /N REF >>",
    "/CreationDate": "DATE",
    "/F": "4",
    "/M": "DATE",
    "/NM": "NAME",
    "/P": "REF",
    "/T": "(OST Visualizer)",
    "/Type": "/Annot",
}
_RICH_TEXT = (
    '(<?xml version="1.0"?><body '
    'xmlns:xfa="http://www.xfa.org/schema/xfa-data/1.0/" '
    'xfa:contentType="text/html" xfa:APIVersion="BluebeamPDFRevu:2018" '
    'xfa:spec="2.2.0" style="font:Helvetica {style}" '
    'xmlns="http://www.w3.org/1999/xhtml"><p>{text}</p></body>)'
)
_ANNOTATION_FIELDS = {
    "Area Measurement": {
        "/AlignOnSegment": "true",
        "/C": "[ 1 0 0 ]",
        "/Cap": "true",
        "/Contents": "(AB)",
        "/DS": "(font: Helvetica 12pt; text-align:center; line-height:13.8pt; "
        "color:#FF0000)",
        "/Depth": "1",
        "/DepthUnit": "[ << /C 0.001157407 /D 100 /FD true /SS () "
        "/Type /NumberFormat /U (') >> ]",
        "/FillOpacity": "0.5",
        "/IC": "[ 1 0 0 ]",
        "/IT": "/PolygonDimension",
        "/Label": "(Slab)",
        "/Measure": "REF",
        "/MeasurementTypes": "1",
        "/PitchRun": "12",
        "/RC": _RICH_TEXT.format(
            style="12pt; text-align:center; line-height:13.8pt; color:#FF0000",
            text="AB",
        ),
        "/Rect": "[ 24.5 24.5 135.5 105.5 ]",
        "/SlopeType": "1",
        "/Subtype": "/Polygon",
        "/Vertices": "[ 30 30 130 30 130 100 30 100 ]",
    },
    "Arrow": {
        "/BS": "<< /S /S /Type /Border /W 1.5 >>",
        "/C": "[ 1 0 0 ]",
        "/IC": "[ 1 0 0 ]",
        "/IT": "/LineArrow",
        "/L": "[ 10 20 110 80 ]",
        "/LE": "[ /None /ClosedArrow ]",
        "/PitchRun": "12",
        "/Rect": "[ 8 18 112 83.5435 ]",
        "/SlopeType": "0",
        "/Subtype": "/Line",
    },
    "Rectangle": {
        "/BS": "<< /S /S /Type /Border /W 2 >>",
        "/C": "[ 0 0.501961 1 ]",
        "/RD": "[ 2 2 2 2 ]",
        "/Rect": "[ 25 30 125 90 ]",
        "/Subtype": "/Square",
    },
    "Line": {
        "/BS": "<< /S /S /Type /Border /W 1 >>",
        "/C": "[ 1 0 0 ]",
        "/L": "[ 10 20 265 20 ]",
        "/LE": "[ /None /None ]",
        "/PitchRun": "12",
        "/Rect": "[ 4 14 271 26 ]",
        "/SlopeType": "0",
        "/Subtype": "/Line",
    },
    "Length Measurement": {
        "/BS": "<< /S /S /Type /Border /W 1 >>",
        "/C": "[ 1 0 0 ]",
        "/Cap": "true",
        "/Contents": "(16' - 8\")",
        "/DA": "(1 0 0 rg /Helv 10 Tf)",
        "/DS": "(font: Helvetica 10pt; text-align:center; line-height:11.50000pt; "
        "color:#FF0000)",
        "/DepthUnit": "[ << /C 0.3527778 /D 100 /FD true /SS () "
        "/Type /NumberFormat /U (mm) >> ]",
        "/IC": "[ 1 0 0 ]",
        "/IT": "/LineDimension",
        "/L": "[ 10 20 210 20 ]",
        "/LE": "[ /ClosedArrow /ClosedArrow ]",
        "/LL": "10",
        "/LLE": "2",
        "/Label": "()",
        "/Measure": "REF",
        "/MeasurementTypes": "130",
        "/PitchRun": "12",
        "/RC": _RICH_TEXT.format(
            style="10pt; text-align:center; line-height:11.50000pt; color:#FF0000",
            text="16' - 8&quot;",
        ),
        "/Rect": "[ 4 9 216 36.5 ]",
        "/SlopeType": "1",
        "/Subtype": "/Line",
    },
    "Ellipse": {
        "/BS": "<< /S /S /Type /Border /W 1 >>",
        "/C": "[ 0 0.705882 0.352941 ]",
        "/RD": "[ 0.5 0.5 0.5 0.5 ]",
        "/Rect": "[ 34.5 39.5 135.5 100.5 ]",
        "/Subtype": "/Circle",
    },
    "Polygon": {
        "/BS": "<< /S /S /Type /Border /W 1 >>",
        "/C": "[ 0.501961 0.25098 1 ]",
        "/Rect": "[ 25 25 95 100 ]",
        "/Subtype": "/Polygon",
        "/Vertices": "[ 30 30 90 35 70 95 ]",
    },
    "Cloud": {
        "/BE": "<< /I 2 /S /C >>",
        "/BS": "<< /S /S /Type /Border /W 2 >>",
        "/C": "[ 0.501961 0.25098 1 ]",
        "/IT": "/PolygonCloud",
        "/Rect": "[ 5 5 155 155 ]",
        "/Subtype": "/Polygon",
        "/Vertices": "[ 30 30 130 30 130 130 30 130 ]",
    },
    "Pen": {
        "/BS": "<< /S /S /Type /Border /W 1 >>",
        "/C": "[ 0.196078 0.196078 0.196078 ]",
        "/InkList": "[ [ 20 20 40 45 70 30 ] ]",
        "/Rect": "[ 13 13 77 52 ]",
        "/Subtype": "/Ink",
    },
    "Text Box": {
        "/BS": "<< /S /S /Type /Border /W 0 >>",
        "/C": "[ ]",
        "/Contents": "(Note)",
        "/DA": "(0 0 0 rg /Helv 12 Tf)",
        "/DS": "(font: Helvetica 12pt; text-align:center; margin:3pt; "
        "line-height:13.80000pt; color:#000000)",
        "/Q": "1",
        "/RC": _RICH_TEXT.format(
            style="12pt; text-align:center; margin:3pt; line-height:13.80000pt; "
            "color:#000000",
            text="Note",
        ),
        "/Rect": "[ 10 20 170 55 ]",
        "/Subtype": "/FreeText",
    },
    "Highlight": {
        "/BM": "/Multiply",
        "/C": "[ 1 1 0 ]",
        "/CA": "1",
        "/QuadPoints": "[ 10 90 120 90 10 40 120 40 ]",
        "/Rect": "[ 1.16108 40 128.83892 90 ]",
        "/Subtype": "/Highlight",
    },
}
_PLAIN_RESOURCES = "<< /ProcSet [ /PDF ] >>"
_FONT_RESOURCES = "<< /Font << /Helv REF >> /ProcSet [ /PDF ] >>"
_APPEARANCE_RESOURCES = {
    "Area Measurement": "<< /ExtGState << /GS0 << /Type /ExtGState /ca 0.5 >> >> "
    "/Font << /Helv REF >> /ProcSet [ /PDF ] >>",
    "Length Measurement": _FONT_RESOURCES,
    "Text Box": _FONT_RESOURCES,
    "Highlight": "<< /ExtGState << /R0 << /BM /Multiply /CA 1 /Type /ExtGState "
    "/ca 1 >> >> /ProcSet [ /PDF ] >>",
}
_MEASURE_FIELDS = {
    "/A": "[ << /C 1 /D 100 /FD true /SS () /Type /NumberFormat /U (sf) >> ]",
    "/R": "(1 in = 1 ft' in\")",
    "/Subtype": "/RL",
    "/T": "[ << /C 1 /D 100 /FD true /PS () /SS () /Type /NumberFormat /U <b0> >> ]",
    "/TargetUnitConversion": "0.001157407",
    "/Type": "/Measure",
    "/X": "[ << /C 0.0138889 /D 4 /F /F /FD true /SS () /Type /NumberFormat "
    "/U (') >> ]",
}
_AREA_MEASURE_FIELDS = {
    **_MEASURE_FIELDS,
    "/D": "[ << /C 304.8 /D 100 /SS () /Type /NumberFormat /U (mm) >> ]",
    "/V": "[ << /C 0.03703704 /D 100 /FD true /SS () /Type /NumberFormat "
    "/U (cu yd) >> ]",
}
_PAGE_MEASURE_FIELDS = {
    **_MEASURE_FIELDS,
    "/D": "[ << /C 1 /D 4 /F /F /FD true /PS () /SS (-) /Type /NumberFormat /U (') >> "
    '<< /C 12 /D 4 /F /F /FD true /PS () /SS () /Type /NumberFormat /U (") >> ]',
    "/V": "[ << /C 1 /D 100 /FD true /SS () /Type /NumberFormat /U (cu ft) >> ]",
}


class BidDimensionAnnotationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        native_build.require_current_build(ost_pdf_writer)
        native_build.require_current_build(ost_pdf)
        cls.app = QApplication.instance() or QApplication([])

    def test_native_pdf_export_writes_horizontal_line_dimension_annotation(self):
        pdf_text = self._write_native_pdf_with_dimension(
            self._native_dimension(10.0, 20.0, 265.0, 20.0, "21' - 3\"")
        )
        self.assertIn("/Subtype /Line", pdf_text)
        self.assertIn("/IT /LineDimension", pdf_text)
        self.assertIn("/Subj (Length Measurement)", pdf_text)
        self.assertRegex(pdf_text, r"/L \[\s*10\s+20\s+265\s+20\s*\]")
        self.assertIn("/LE [ /ClosedArrow /ClosedArrow ]", pdf_text)
        self.assertIn("/LL 10", pdf_text)
        self.assertIn("/LLE 2", pdf_text)
        self.assertIn("/Cap true", pdf_text)
        self.assertIn("/MeasurementTypes 130", pdf_text)
        self.assertIn("/SlopeType 1", pdf_text)
        self.assertIn("/Label ()", pdf_text)
        self.assertIn("/DepthUnit [", pdf_text)
        self.assertIn("/U (mm)", pdf_text)
        self.assertIn("/C 0.3527778", pdf_text)
        self.assertIn("/Contents (21' - 3\")", pdf_text)
        self.assertIn("/RC (<?xml", pdf_text)
        self.assertIn("/AP <<", pdf_text)
        self.assertRegex(pdf_text, r"/Measure \d+ 0 R")
        self.assertIn("/VP [", pdf_text)
        self.assertIn("/Type /Viewport", pdf_text)

    def test_native_pdf_export_dimension_page_reference_matches_page_object(self):
        pdf_text = self._write_native_pdf_with_dimension(
            self._native_dimension(10.0, 20.0, 265.0, 20.0, "21' - 3\"")
        )
        page_to_annots = self._page_annotation_refs(pdf_text)
        self.assertEqual(len(page_to_annots), 1)
        page_object, annot_objects = next(iter(page_to_annots.items()))
        self.assertEqual(len(annot_objects), 1)
        annot_block = self._object_block(pdf_text, annot_objects[0])
        self.assertIn("/IT /LineDimension", annot_block)
        self.assertRegex(annot_block, rf"/P\s+{page_object}\s+0\s+R")

    def test_native_pdf_export_dimensions_on_multiple_pages_reference_their_pages(self):
        first = self._blank_page(400.0, 300.0)
        first.dimensions = [
            self._native_dimension(10.0, 20.0, 265.0, 20.0, "21' - 3\"")
        ]
        second = self._blank_page(500.0, 350.0)
        second.dimensions = [
            self._native_dimension(20.0, 30.0, 220.0, 30.0, "16' - 8\"")
        ]
        pdf_text = self._write_native_pdf_pages([first, second])
        page_to_annots = self._page_annotation_refs(pdf_text)
        self.assertEqual(len(page_to_annots), 2)
        for page_object, annot_objects in page_to_annots.items():
            self.assertEqual(len(annot_objects), 1)
            annot_block = self._object_block(pdf_text, annot_objects[0])
            self.assertIn("/IT /LineDimension", annot_block)
            self.assertRegex(annot_block, rf"/P\s+{page_object}\s+0\s+R")

    def test_native_pdf_export_supported_annotations_reference_their_pages(self):
        first = self._blank_page(400.0, 300.0)
        first.arrows = [self._native_arrow()]
        first.rects = [self._native_rect()]
        first.lines = [self._native_line()]
        first.texts = [self._native_text("First page", "center")]
        first.highlights = [self._native_highlight()]
        second = self._blank_page(500.0, 350.0)
        second.ovals = [self._native_oval()]
        second.polygons = [self._native_polygon()]
        second.inks = [self._native_ink()]
        second.texts = [self._native_text("Second page", "right")]
        pdf_text = self._write_native_pdf_pages([first, second])
        page_to_annots = self._page_annotation_refs(pdf_text)
        self.assertEqual(len(page_to_annots), 2)
        subjects_by_page = []
        for page_object, annot_objects in sorted(page_to_annots.items()):
            self.assertGreater(len(annot_objects), 0)
            subjects = []
            for annot_object in annot_objects:
                annot_block = self._object_block(pdf_text, annot_object)
                self.assertRegex(annot_block, rf"/P\s+{page_object}\s+0\s+R")
                subjects.append(re.search(r"/Subj \((.*?)\)", annot_block).group(1))
            subjects_by_page.append(sorted(subjects))
        # Each page owns exactly the annotations it was given, no more, no less.
        self.assertEqual(
            subjects_by_page,
            [
                ["Arrow", "Highlight", "Line", "Rectangle", "Text Box"],
                ["Ellipse", "Pen", "Polygon", "Text Box"],
            ],
        )

    def test_native_pdf_export_writes_bluebeam_like_supported_annotation_fields(self):
        pdf_text = self._write_native_pdf(
            arrows=[self._native_arrow()],
            rects=[self._native_rect()],
            lines=[self._native_line()],
            ovals=[self._native_oval()],
            polygons=[self._native_polygon()],
            inks=[self._native_ink()],
            texts=[self._native_text("Centered note", "center")],
        )
        arrow_block = self._annot_block_by_subject(pdf_text, "Arrow")
        self.assertIn("/Subtype /Line", arrow_block)
        self.assertIn("/IT /LineArrow", arrow_block)
        self.assertIn("/LE [ /None /ClosedArrow ]", arrow_block)
        line_block = self._annot_block_by_subject(pdf_text, "Line")
        self.assertIn("/Subtype /Line", line_block)
        self.assertIn("/LE [ /None /None ]", line_block)
        self.assertNotIn("/IT /LineDimension", line_block)
        rect_block = self._annot_block_by_subject(pdf_text, "Rectangle")
        self.assertIn("/Subtype /Square", rect_block)
        self.assertIn("/RD [ 2 2 2 2 ]", rect_block)
        oval_block = self._annot_block_by_subject(pdf_text, "Ellipse")
        self.assertIn("/Subtype /Circle", oval_block)
        self.assertIn("/RD [ 0.5 0.5 0.5 0.5 ]", oval_block)
        polygon_block = self._annot_block_by_subject(pdf_text, "Polygon")
        self.assertIn("/Subtype /Polygon", polygon_block)
        self.assertIn("/Vertices [", polygon_block)
        ink_block = self._annot_block_by_subject(pdf_text, "Pen")
        self.assertIn("/Subtype /Ink", ink_block)
        self.assertIn("/InkList [", ink_block)
        text_block = self._annot_block_by_subject(pdf_text, "Text Box")
        self.assertIn("/Subtype /FreeText", text_block)
        self.assertIn("/Contents (Centered note)", text_block)
        self.assertIn("/RC (<?xml", text_block)
        self.assertIn("/Q 1", text_block)
        self.assertIn("text-align:center", text_block)
        self.assertEqual(pdf_text.count("/AP <<"), 7)

    def test_native_pdf_export_sf_only_caption_preserves_existing_text_and_style(self):
        takeoff = self._native_takeoff(
            1234.5,
            caption_lines=["1,234.50 sf"],
            measurement_types=1,
        )
        pdf_text = self._write_native_pdf(takeoffs=[takeoff])
        self.assertIn("/Contents (1,234.50 sf)", pdf_text)
        self.assertIn("/MeasurementTypes 1", pdf_text)
        self.assertIn(
            "font: Helvetica 12pt; text-align:center; line-height:13.8pt", pdf_text
        )
        self.assertNotIn("<p>cu yd", pdf_text)
        self.assertNotIn("<p>V = ", pdf_text)

    def test_native_pdf_export_disabled_caption_emits_no_caption_text(self):
        pdf_text = self._write_native_pdf(takeoffs=[self._native_takeoff(1234.5)])
        self.assertIn("/Cap false", pdf_text)
        self.assertIn("/Contents ()", pdf_text)
        self.assertIn("/Label ()", pdf_text)
        self.assertIn("/MeasurementTypes 0", pdf_text)
        self.assertNotIn("1,234.50 sf", pdf_text)
        self.assertNotIn("/RC (<?xml", pdf_text)

    def test_native_pdf_export_cy_only_caption_uses_resolved_text(self):
        takeoff = self._native_takeoff(
            1234.5,
            caption_lines=["V = 45.72 cu yd"],
            measurement_types=4,
        )
        pdf_text = self._write_native_pdf(takeoffs=[takeoff])
        self.assertIn("/Contents (V = 45.72 cu yd)", pdf_text)
        self.assertIn("/MeasurementTypes 4", pdf_text)
        self.assertIn("<p>V = 45.72 cu yd</p>", pdf_text)
        self.assertNotIn("1,234.50 sf", pdf_text)

    def test_native_pdf_export_multiple_captions_keep_resolved_order_and_geometry(self):
        takeoff = self._native_takeoff(
            1234.5,
            caption_lines=[
                "01 - Existing takeoff",
                "A = 1,234.50 sf",
                "V = 45.72 cu yd",
            ],
            measurement_types=133,
            caption_label="01 - Existing takeoff",
        )
        pdf_text = self._write_native_pdf(takeoffs=[takeoff])
        self.assertIn(
            "/Contents (01 - Existing takeoff\\rA = 1,234.50 sf\\rV = 45.72 cu yd)",
            pdf_text,
        )
        self.assertIn("/Label (01 - Existing takeoff)", pdf_text)
        self.assertLess(
            pdf_text.index("<p>01 - Existing takeoff</p>"),
            pdf_text.index("<p>A = 1,234.50 sf</p>"),
        )
        self.assertLess(
            pdf_text.index("<p>A = 1,234.50 sf</p>"),
            pdf_text.index("<p>V = 45.72 cu yd</p>"),
        )
        block = self._annot_block_by_subject(pdf_text, "Area Measurement")
        self.assertIn("/Vertices [ 30 30 130 30 130 100 30 100 ]", block)
        self.assertIn("/IC [ 1 0 0 ]", block)
        self.assertIn("/FillOpacity 0.5", block)

    def test_native_pdf_export_writes_cloud_appearance_as_curves(self):
        pdf_text = self._write_native_pdf(polygons=[self._native_cloud()])
        cloud_block = self._annot_block_by_subject(pdf_text, "Cloud")
        self.assertIn("/Subtype /Polygon", cloud_block)
        self.assertIn("/IT /PolygonCloud", cloud_block)
        self.assertRegex(cloud_block, r"/BE\s+<<[^>]*?/S\s+/C")
        self.assertRegex(cloud_block, r"/BE\s+<<[^>]*?/I\s+2")
        self.assertRegex(cloud_block, r"/BS\s+<<[^>]*?/W\s+2")
        rect = self._array_values(cloud_block, "Rect")
        ap_block = self._ap_block_for_annotation(pdf_text, cloud_block)
        bbox = self._array_values(ap_block, "BBox")
        self._assert_ap_rect_bbox_and_matrix_match(rect, bbox, ap_block)
        stream_text = self._stream_text(ap_block)
        self.assertIn(" c ", stream_text)
        self.assertIn("1 j 1 J", stream_text)
        self.assertNotIn(" l ", stream_text)

    def test_native_pdf_export_keeps_regular_polygon_appearance_straight(self):
        pdf_text = self._write_native_pdf(polygons=[self._native_polygon()])
        polygon_block = self._annot_block_by_subject(pdf_text, "Polygon")
        self.assertIn("/Subtype /Polygon", polygon_block)
        self.assertNotIn("/IT /PolygonCloud", polygon_block)
        self.assertNotIn("/BE <<", polygon_block)
        ap_block = self._ap_block_for_annotation(pdf_text, polygon_block)
        stream_text = self._stream_text(ap_block)
        self.assertIn(" l ", stream_text)
        self.assertNotIn(" c ", stream_text)

    def test_native_pdf_export_writes_highlight_annotation_fields(self):
        pdf_text = self._write_native_pdf(highlights=[self._native_highlight()])
        highlight_block = self._annot_block_by_subject(pdf_text, "Highlight")
        self.assertIn("/Subtype /Highlight", highlight_block)
        self.assertIn("/BM /Multiply", highlight_block)
        self.assertIn("/QuadPoints [ 10 90 120 90 10 40 120 40 ]", highlight_block)
        self.assertIn("/C [ 1 1 0 ]", highlight_block)
        self.assertIn("/CA 1", highlight_block)
        self.assertIn("/NM (", highlight_block)
        self.assertIn("/AP <<", highlight_block)
        self.assertNotIn("/InkList", highlight_block)
        self.assertNotIn("/BS <<", highlight_block)
        rect = self._array_values(highlight_block, "Rect")
        ap_block = self._ap_block_for_annotation(pdf_text, highlight_block)
        bbox = self._array_values(ap_block, "BBox")
        self._assert_ap_rect_bbox_and_matrix_match(rect, bbox, ap_block)
        self.assertIn("/BM /Multiply", ap_block)
        self.assertIn("/CA 1", ap_block)
        self.assertIn("/ca 1", ap_block)
        stream_text = self._stream_text(ap_block)
        self.assertIn("/R0 gs", stream_text)
        self.assertIn("1 1 0 rg", stream_text)
        self.assertIn("10 90 m 120 90 l", stream_text)
        self.assertEqual(stream_text.count(" c "), 2)
        self.assertIn(" c f ", stream_text)
        self.assertNotIn(" S", stream_text)

    def test_native_pdf_export_highlights_on_multiple_pages_reference_their_pages(self):
        first = self._blank_page(400.0, 300.0)
        first.highlights = [self._native_highlight()]
        second = self._blank_page(500.0, 350.0)
        second_highlight = self._native_highlight()
        second_highlight.paths = [
            calculate_highlight_quad_path(
                ((20.0, 120.0), (140.0, 120.0), (20.0, 80.0), (140.0, 80.0))
            )
        ]
        second.highlights = [second_highlight]
        pdf_text = self._write_native_pdf_pages([first, second])
        page_to_annots = self._page_annotation_refs(pdf_text)
        self.assertEqual(len(page_to_annots), 2)
        for page_object, annot_objects in page_to_annots.items():
            self.assertEqual(len(annot_objects), 1)
            annot_block = self._object_block(pdf_text, annot_objects[0])
            self.assertIn("/Subtype /Highlight", annot_block)
            self.assertIn("/BM /Multiply", annot_block)
            self.assertRegex(annot_block, rf"/P\s+{page_object}\s+0\s+R")

    def test_native_pdf_export_arrow_ap_bounds_include_drawn_arrowhead(self):
        arrow = self._native_arrow()
        arrow.x1 = 10.0
        arrow.y1 = 20.0
        arrow.x2 = 265.0
        arrow.y2 = 20.0
        arrow.width = 4.0
        pdf_text = self._write_native_pdf(arrows=[arrow])
        arrow_block = self._annot_block_by_subject(pdf_text, "Arrow")
        rect = self._array_values(arrow_block, "Rect")
        ap_block = self._ap_block_for_annotation(pdf_text, arrow_block)
        bbox = self._array_values(ap_block, "BBox")
        self._assert_ap_rect_bbox_and_matrix_match(rect, bbox, ap_block)
        self.assertEqual(rect, [6.0, -8.0, 269.0, 48.0])

    def test_native_pdf_export_line_ap_bounds_match_rect_and_drawn_line(self):
        line = self._native_line()
        line.x1 = 10.0
        line.y1 = 20.0
        line.x2 = 265.0
        line.y2 = 20.0
        line.width = 4.0
        pdf_text = self._write_native_pdf(lines=[line])
        line_block = self._annot_block_by_subject(pdf_text, "Line")
        rect = self._array_values(line_block, "Rect")
        ap_block = self._ap_block_for_annotation(pdf_text, line_block)
        bbox = self._array_values(ap_block, "BBox")
        self._assert_ap_rect_bbox_and_matrix_match(rect, bbox, ap_block)
        self.assertEqual(rect, [1.0, 11.0, 274.0, 29.0])
        self.assertIn("/LE [ /None /None ]", line_block)

    def test_native_pdf_export_dimension_ap_bounds_match_rect_and_ticks(self):
        dimension = self._native_dimension(10.0, 20.0, 265.0, 20.0, "21' - 3\"")
        dimension.width = 4.0
        dimension.font_size = 12.0
        pdf_text = self._write_native_pdf_with_dimension(dimension)
        dimension_block = self._annot_block_by_subject(pdf_text, "Length Measurement")
        rect = self._array_values(dimension_block, "Rect")
        ap_block = self._ap_block_for_annotation(pdf_text, dimension_block)
        bbox = self._array_values(ap_block, "BBox")
        self._assert_ap_rect_bbox_and_matrix_match(rect, bbox, ap_block)
        self.assertEqual(rect, [3.0, 8.0, 272.0, 39.0])

    def test_native_pdf_export_writes_bluebeam_style_dimension_measure_scale(self):
        dimension = self._native_dimension(10.0, 20.0, 265.0, 20.0, "21' - 3\"")
        dimension.scale_factor1 = 0.09375
        dimension.scale_factor2 = 12.0
        pdf_text = self._write_native_pdf_with_dimension(dimension)
        self.assertIn("/R (0,09375 in = 1 ft' in\")", pdf_text)
        self.assertRegex(pdf_text, r"/X\s*\[\s*<<[^>]+/C\s+0\.148148")

    def test_native_pdf_export_omits_measure_when_scale_is_invalid(self):
        dimension = self._native_dimension(10.0, 20.0, 265.0, 20.0, "21' - 3\"")
        dimension.scale_factor1 = 0.0
        dimension.scale_factor2 = 0.0
        pdf_text = self._write_native_pdf_with_dimension(dimension)
        self.assertIn("/IT /LineDimension", pdf_text)
        self.assertNotRegex(pdf_text, r"/Measure \d+ 0 R")
        self.assertNotIn("/VP [", pdf_text)

    def test_native_pdf_export_writes_vertical_line_dimension_annotation(self):
        pdf_text = self._write_native_pdf_with_dimension(
            self._native_dimension(100.0, 25.0, 100.0, 145.0, "10' - 0\"")
        )
        self.assertRegex(pdf_text, r"/L \[\s*100\s+25\s+100\s+145\s*\]")
        self.assertIn("/IT /LineDimension", pdf_text)
        self.assertIn("/Contents (10' - 0\")", pdf_text)

    def test_native_pdf_export_writes_angled_dimension_with_sane_rect(self):
        pdf_text = self._write_native_pdf_with_dimension(
            self._native_dimension(25.0, 50.0, 85.0, 130.0, "8' - 4\"")
        )
        self.assertIn("/IT /LineDimension", pdf_text)
        self.assertEqual(self._first_rect(pdf_text), [15.0, 41.0, 95.0, 139.0])

    def test_native_pdf_export_leaves_bid_aline_as_plain_line_annotation(self):
        pdf_text = self._write_native_pdf(lines=[self._native_line()])
        self.assertIn("/Subtype /Line", pdf_text)
        self.assertIn("/Subj (Line)", pdf_text)
        self.assertIn("/LE [ /None /None ]", pdf_text)
        self.assertNotIn("/IT /LineDimension", pdf_text)

    def test_native_pdf_export_leaves_text_annotation_unchanged(self):
        pdf_text = self._write_native_pdf(texts=[self._native_text("Note", "left")])
        self.assertIn("/Subtype /FreeText", pdf_text)
        self.assertIn("/Subj (Text Box)", pdf_text)
        self.assertIn("/Q 0", pdf_text)
        self.assertNotIn("/IT /LineDimension", pdf_text)

    def test_native_pdf_export_text_appearance_wraps_inside_textbox(self):
        text = self._native_text(
            "Alpha beta gamma delta epsilon zeta eta theta iota", "left"
        )
        text.max_x = 90.0
        text.max_y = 110.0
        pdf_text = self._write_native_pdf(texts=[text])
        text_block = self._annot_block_by_subject(pdf_text, "Text Box")
        ap_block = self._ap_block_for_annotation(pdf_text, text_block)
        rect = self._array_values(text_block, "Rect")
        bbox = self._array_values(ap_block, "BBox")
        self._assert_ap_rect_bbox_and_matrix_match(rect, bbox, ap_block)
        stream_text = self._stream_text(ap_block)
        self.assertTrue(
            stream_text.startswith(
                "q 1 0 0 1 0 0 cm 10 20 80 90 re W n 1 1 1 rg 0 0 0 RG 0 w "
                "BT 0 0 0 rg /Helv 12 Tf 1 0 0 1 "
            ),
            stream_text,
        )
        self.assertEqual(
            self._drawn_lines(stream_text),
            [
                (13.0, 95.0, "Alpha beta"),
                (13.0, 81.2, "gamma delta"),
                (13.0, 67.4, "epsilon"),
                (13.0, 53.6, "zeta eta"),
                (13.0, 39.8, "theta iota"),
            ],
        )

    def test_native_pdf_export_keeps_special_characters_of_every_exported_text(self):
        for content in (
            "1) first",
            "typ. (see A1",
            ":-)",
            "back\\slash",
            '(a) <b> & "c"',
        ):
            text = self._native_text(content, "left")
            dimension = self._native_dimension(10.0, 20.0, 265.0, 20.0, content)
            takeoff = self._native_takeoff(
                1234.5,
                caption_lines=[content, "second"],
                measurement_types=129,
                caption_label=content,
            )
            for family, annotations, lines in (
                ("text", {"texts": [text]}, [content]),
                ("dimension", {"dimensions": [dimension]}, [content]),
                ("takeoff", {"takeoffs": [takeoff]}, [content, "second"]),
            ):
                with self.subTest(family=family, content=content):
                    fields, _appearance, stream = self._export_single(**annotations)
                    self.assertEqual(
                        self._decoded_string(fields["/Contents"]), "\r".join(lines)
                    )
                    body = parse_xml_text(self._decoded_string(fields["/RC"]))
                    self.assertEqual([line.text for line in body], lines)
                    self.assertEqual(
                        [line for _x, _y, line in self._drawn_lines(stream)], lines
                    )
                    if family == "takeoff":
                        self.assertEqual(
                            self._decoded_string(fields["/Label"]), content
                        )

    def test_native_pdf_export_writes_text_outside_ascii(self):
        for content, drawn in (
            ("Techo 20 \u20ac", b"Techo 20 \xa0"),
            (
                "Caf\u00e9 \u00d1and\u00fa \u00d812 \u00bd",
                b"Caf\xe9 \xd1and\xfa \xd812 \xbd",
            ),
            ("\u201cA\u201d \u2013 \u2022", b"\x8dA\x8e \x85 \x80"),
            ("10\u2032 6\u2033 (\u00a0x)", b"10' 6\" ( x)"),
            ("\u03a9 \U0001f600 \u4e2d", b"? ? ?"),
        ):
            text = self._native_text(content, "left")
            dimension = self._native_dimension(10.0, 20.0, 265.0, 20.0, content)
            takeoff = self._native_takeoff(
                10.0,
                caption_lines=[content, "second"],
                measurement_types=1,
                caption_label=content,
            )
            for family, annotations, extra in (
                ("text", {"texts": [text]}, []),
                ("dimension", {"dimensions": [dimension]}, []),
                ("takeoff", {"takeoffs": [takeoff]}, ["second"]),
            ):
                with self.subTest(family=family, content=ascii(content)):
                    fields, _appearance, stream = self._export_single(**annotations)
                    lines = [content, *extra]
                    self.assertEqual(
                        self._decoded_string(fields["/Contents"]), "\r".join(lines)
                    )
                    body = parse_xml_text(self._decoded_string(fields["/RC"]))
                    self.assertEqual([line.text for line in body], lines)
                    self.assertEqual(
                        [
                            line.encode("latin-1")
                            for _x, _y, line in self._drawn_lines(stream)
                        ],
                        [drawn, *(line.encode("ascii") for line in extra)],
                    )
                    if family == "takeoff":
                        self.assertEqual(
                            self._decoded_string(fields["/Label"]), content
                        )
        highlight = self._native_highlight()
        highlight.content = "Revisi\u00f3n \u4e2d"
        fields, _appearance, _stream = self._export_single(highlights=[highlight])
        self.assertEqual(
            self._decoded_string(fields["/Contents"]), "Revisi\u00f3n \u4e2d"
        )

    def test_the_exporter_knows_which_characters_are_drawn_as_question_marks(self):
        characters = [
            chr(code)
            for code in (*range(1, 0xD800), *range(0xE000, 0x10000), 0x1F600)
            if chr(code) not in "?\r\n"
        ]
        takeoff = self._native_takeoff(
            10.0, caption_lines=["\u00e9" + "".join(characters)], measurement_types=1
        )
        _fields, _appearance, stream = self._export_single(takeoffs=[takeoff])
        drawn = self._decoded_string(stream[stream.index("Tm (") + 3 :])[1:]
        self.assertGreaterEqual(len(drawn), len(characters))
        differences = [
            hex(ord(character))
            for character, glyph in zip(characters, drawn, strict=False)
            if (glyph == "?") != _is_drawn_with_question_marks("\u00e9" + character)
        ]
        self.assertEqual(differences, [])

    def test_control_characters_in_plain_ascii_text_are_not_question_marks(self):
        text = "a\x18\x1f\x7fb"
        takeoff = self._native_takeoff(10.0, caption_lines=[text], measurement_types=1)
        _fields, _appearance, stream = self._export_single(takeoffs=[takeoff])
        drawn = self._decoded_string(stream[stream.index("Tm (") + 3 :])
        self.assertNotIn("?", drawn)
        self.assertFalse(_is_drawn_with_question_marks(text))
        self.assertTrue(_is_drawn_with_question_marks("\u00e9" + text))

    def test_native_pdf_export_lays_out_accented_text_like_plain_text(self):
        for plain, accented in (
            (
                "aaa bbbb ccccccccccccc dddd",
                "\u00e1\u00e1\u00e1 bbbb \u00f1\u00f1\u00f1cccccccccc dddd",
            ),
            ("abcd 20 X", "\u00e1\u00e9\u00ed\u00f3 20 \u20ac"),
        ):
            with self.subTest(accented=ascii(accented)):
                layouts = []
                for content in (plain, accented):
                    takeoff = self._native_takeoff(10.0, [content], 1)
                    dimension = self._native_dimension(10.0, 20.0, 265.0, 20.0, content)
                    streams = [
                        self._export_single(**annotations)[2]
                        for annotations in (
                            {"texts": [self._boxed_text(content, "center")]},
                            {"takeoffs": [takeoff]},
                            {"dimensions": [dimension]},
                        )
                    ]
                    layouts.append(
                        [
                            (x, y, len(line))
                            for stream in streams
                            for x, y, line in self._drawn_lines(stream)
                        ]
                    )
                self.assertEqual(*layouts)

    def test_native_pdf_export_draws_the_accented_letters(self):
        ink = {}
        for content in ("", "e", "\u00e9", "\u20ac", "?"):
            dimension = self._native_dimension(40.0, 150.0, 260.0, 150.0, content)
            dimension.font_size = 60.0
            ink[content] = self._rendered_ink(dimension)
        for content in ("\u00e9", "\u20ac"):
            self.assertGreater(ink[content], ink["e"], ascii(content))
            self.assertNotEqual(ink[content], ink["?"], ascii(content))

    def test_native_pdf_export_keeps_the_real_width_of_thick_rectangle_borders(self):
        for width, inset in ((3.0, 2.0), (4.0, 2.0), (6.0, 3.0), (20.0, 10.0)):
            with self.subTest(width=width):
                rect = self._native_rect()
                rect.width = width
                fields, appearance, stream = self._export_single(rects=[rect])
                self.assertEqual(self._numbers(fields["/Rect"]), [25, 30, 125, 90])
                self.assertEqual(self._numbers(appearance["/BBox"]), [25, 30, 125, 90])
                self.assertEqual(self._numbers(fields["/RD"]), [inset] * 4)
                drawn = self._numbers(
                    re.search(rf" w ((?:{_NUMBER} ){{4}})re S$", stream).group(1)
                )
                self.assertEqual(
                    drawn,
                    [25 + inset, 30 + inset, 100 - 2 * inset, 60 - 2 * inset],
                )
                self.assertIn(f" {width:g} w ", stream)

    def test_native_pdf_export_fills_a_rectangle_smaller_than_its_border(self):
        rect = self._native_rect()
        rect.max_x, rect.max_y, rect.width = 125.0, 38.0, 20.0
        fields, _appearance, stream = self._export_single(rects=[rect])
        self.assertEqual(self._numbers(fields["/RD"]), [10.0, 4.0, 10.0, 4.0])
        self.assertTrue(stream.endswith(" 20 w 35 34 80 0 re S"), stream)

    def test_native_pdf_export_ignores_empty_ink_strokes(self):
        stroke = [[20.0, 20.0], [40.0, 45.0]]
        for strokes in ([[], stroke], [stroke, []], [[], stroke, []]):
            with self.subTest(strokes=strokes):
                ink = self._native_ink()
                ink.strokes = strokes
                fields, appearance, stream = self._export_single(inks=[ink])
                self.assertEqual(fields["/InkList"], "[ [ 20 20 40 45 ] ]")
                self.assertTrue(stream.endswith(" 1 w 20 20 m 40 45 l S"), stream)
                for bounds in (fields["/Rect"], appearance["/BBox"]):
                    self.assertEqual(self._numbers(bounds), [13, 13, 47, 52])

    def test_native_pdf_export_draws_highlights_under_every_other_mark(self):
        pdf_text = self._write_native_pdf(
            takeoffs=[self._native_takeoff(10.0)],
            rects=[self._native_rect()],
            texts=[self._native_text("Note", "left")],
            highlights=[self._native_highlight(), self._native_highlight()],
        )
        ((_page, annotations),) = self._page_annotation_refs(pdf_text).items()
        self.assertEqual(
            [
                self._fields(self._object_block(pdf_text, number))["/Subj"]
                for number in annotations
            ],
            [
                "(Highlight)",
                "(Highlight)",
                "(Area Measurement)",
                "(Rectangle)",
                "(Text Box)",
            ],
        )

    def test_native_pdf_export_leaves_a_takeoff_without_area_invisible(self):
        pdf_text = self._write_native_pdf(takeoffs=[self._native_takeoff(0.0)])
        (block,) = self._annotation_blocks(pdf_text)
        fields = self._fields(block)
        self.assertEqual(fields["/Subj"], "(Area Measurement)")
        self.assertNotIn("/AP", fields)
        self.assertNotIn("/Measure", fields)

    def test_native_pdf_export_draws_dimension_labels_in_every_direction(self):
        for name, points, matrix in (
            ("left to right", (40.0, 150.0, 160.0, 150.0), [1, 0, 0, 1, 56, 150]),
            ("right to left", (160.0, 150.0, 40.0, 150.0), [1, 0, 0, 1, 56, 136]),
            ("upwards", (150.0, 100.0, 150.0, 220.0), [0, 1, -1, 0, 150, 116]),
            ("downwards", (150.0, 220.0, 150.0, 100.0), [0, -1, 1, 0, 150, 204]),
        ):
            with self.subTest(direction=name):
                labelled = self._native_dimension(*points, "10' - 0\"")
                labelled.font_size = 20.0
                unlabelled = self._native_dimension(*points, "")
                unlabelled.font_size = 20.0
                self.assertGreater(
                    self._rendered_ink(labelled) - self._rendered_ink(unlabelled), 100
                )
                _fields, _appearance, stream = self._export_single(
                    dimensions=[labelled]
                )
                written = re.search(r" Tf (.*?) Tm", stream).group(1).split()
                for value in written:
                    self.assertRegex(value, rf"^{_NUMBER}$")
                for actual, expected in zip(written, matrix, strict=True):
                    self.assertAlmostEqual(float(actual), expected, places=9)

    def test_native_pdf_export_keeps_sloped_dimension_labels_upright(self):
        lower, upper = (40.0, 100.0), (160.0, 150.0)
        left_top, right_bottom = (40.0, 150.0), (160.0, 100.0)
        for name, start, end, rise, side in (
            ("towards the upper right", lower, upper, 5.0, 1.0),
            ("towards the lower left", upper, lower, 5.0, -1.0),
            ("towards the lower right", left_top, right_bottom, -5.0, 1.0),
            ("towards the upper left", right_bottom, left_top, -5.0, -1.0),
        ):
            with self.subTest(direction=name):
                dimension = self._native_dimension(*start, *end, "10' - 0\"")
                dimension.font_size = 20.0
                _fields, _appearance, stream = self._export_single(
                    dimensions=[dimension]
                )
                written = re.search(r"/Helv 20 Tf (.*?) Tm", stream).group(1)
                cos, sin = 12.0 / 13.0, rise / 13.0
                half_width = 8 * 20.0 * 0.55 / 2.0
                lift = (side - 1.0) * 7.0
                expected = (
                    *(cos, sin, -sin, cos),
                    100.0 - cos * half_width - sin * lift,
                    125.0 - sin * half_width + cos * lift,
                )
                for actual, value in zip(self._numbers(written), expected, strict=True):
                    self.assertAlmostEqual(actual, value, delta=0.001)

    def test_native_pdf_export_turns_a_text_box_about_its_centre(self):
        for angle, turn, bounds, matrix in (
            (0.0, None, [10, 20, 90, 110], [1, 0, 0, 1, 0, 0]),
            (90.0, "90", [5, 25, 95, 105], [0, 1, -1, 0, 115, 15]),
            (-180.0, "180", [10, 20, 90, 110], [-1, 0, 0, -1, 100, 130]),
            (270.0, "270", [5, 25, 95, 105], [0, -1, 1, 0, -15, 115]),
            (359.9995, None, [10, 20, 90, 110], [1, 0, 0, 1, 0, 0]),
            (89.9995, "90", [5, 25, 95, 105], [0, 1, -1, 0, 115, 15]),
            (
                math.degrees(math.atan2(3.0, 4.0)),
                None,
                [-9, 5, 109, 125],
                [0.8, 0.6, -0.6, 0.8, 49, -17],
            ),
        ):
            with self.subTest(angle=angle):
                text = self._boxed_text("Note", "left")
                text.angle = angle
                fields, appearance, stream = self._export_single(texts=[text])
                self.assertEqual(fields.get("/Rotate"), turn)
                for values, expected in (
                    (fields["/Rect"], bounds),
                    (appearance["/BBox"], bounds),
                    (re.match(r"q (.*?) cm 10 20 80 90 re W n ", stream)[1], matrix),
                ):
                    for actual, value in zip(
                        self._numbers(values), expected, strict=True
                    ):
                        self.assertAlmostEqual(actual, value, places=4)
                self.assertEqual(self._drawn_lines(stream), [(13.0, 95.0, "Note")])

    def test_native_pdf_export_centers_the_caption_on_a_given_point(self):
        takeoff = self._native_takeoff(10.0, caption_lines=["AB"], measurement_types=1)
        self.assertIsNone(takeoff.caption.center)
        takeoff.caption.center = [50.0, 45.0]
        _fields, _appearance, stream = self._export_single(takeoffs=[takeoff])
        self.assertEqual(self._drawn_lines(stream), [(44.0, 39.0, "AB")])

    def test_native_pdf_export_puts_a_mirrored_label_on_the_other_side(self):
        for angle, is_mirrored, x, y in (
            (0.0, False, 88.0, 20.5),
            (0.0, True, 88.0, 12.5),
            (180.0, False, 132.0, 27.5),
            (180.0, True, 132.0, 19.5),
        ):
            with self.subTest(angle=angle, is_mirrored=is_mirrored):
                dimension = self._native_dimension(10.0, 20.0, 210.0, 20.0, "16' - 8\"")
                dimension.label_angle = angle
                dimension.is_mirrored = is_mirrored
                _fields, _appearance, stream = self._export_single(
                    dimensions=[dimension]
                )
                written = self._numbers(
                    re.search(r"/Helv 10 Tf (.*?) Tm", stream).group(1)
                )
                direction = -1.0 if angle else 1.0
                self.assertEqual(written, [direction, 0.0, 0.0, direction, x, y])

    def test_native_pdf_export_draws_a_text_box_with_its_color_and_font_size(self):
        text = self._native_text("Note", "left")
        text.color = _COLOR
        text.font_size = 20.0
        fields, _appearance, stream = self._export_single(texts=[text])
        self.assertIn("BT 1 0 0.2 rg /Helv 20 Tf ", stream)
        self.assertEqual(fields["/DA"], "(1 0 0.2 rg /Helv 20 Tf)")
        for style in (fields["/DS"], fields["/RC"]):
            self.assertRegex(style, r"Helvetica 20pt;.*color:#FF0033\b")

    def test_native_pdf_export_dates_are_the_local_time_of_the_export(self):
        before = datetime.now(UTC).replace(microsecond=0)
        pdf_text = self._write_native_pdf(rects=[self._native_rect()])
        after = datetime.now(UTC)
        dates = re.findall(rf"/(CreationDate|M|ModDate) ({_PDF_DATE})", pdf_text)
        self.assertEqual(
            {key for key, _date in dates}, {"CreationDate", "M", "ModDate"}
        )
        for key, date in dates:
            with self.subTest(key=key):
                written = datetime.strptime(
                    date.strip("()").replace("'", ""), "D:%Y%m%d%H%M%S%z"
                )
                self.assertLessEqual(before, written)
                self.assertLessEqual(written, after)
                local = datetime.fromtimestamp(written.timestamp(), UTC).astimezone()
                self.assertEqual(written.utcoffset(), local.utcoffset())

    def test_native_pdf_export_writes_tiny_and_huge_values_as_plain_decimals(self):
        for value in (-2.5e-07, 3.0e-05, 1234567.5, -2500000.0, 1.0e20):
            corners = [[10.0, value], [90.0, value], [90.0, 60.0], [10.0, 60.0]]
            arrow, line = self._native_arrow(), self._native_line()
            arrow.y2 = line.y2 = value
            rect, text = self._native_rect(), self._native_text("Note", "left")
            for box in (rect, text):
                box.min_y, box.max_y = min(value, 60.0), max(value, 60.0)
            polygon, cloud = self._native_polygon(), self._native_cloud()
            polygon.vertices = corners
            ink = self._native_ink()
            ink.strokes = [corners]
            takeoff = self._native_takeoff(10.0, ["AB"], 1)
            takeoff.vertices = corners
            takeoff.holes = [corners]
            takeoff.depth = abs(value)
            highlight = self._native_highlight()
            highlight.paths = [
                calculate_highlight_quad_path(
                    ((10.0, value), (120.0, value), (10.0, 40.0), (120.0, 40.0))
                )
            ]
            dimension = self._native_dimension(value, value, 90.0, value, "AB")
            marks = {
                "arrows": arrow,
                "lines": line,
                "rects": rect,
                "texts": text,
                "polygons": polygon,
                "inks": ink,
                "takeoffs": takeoff,
                "highlights": highlight,
                "dimensions": dimension,
            }
            outlines = {
                "arrows": ("/L", [[10.0, 20.0], [110.0, value]]),
                "lines": ("/L", [[10.0, 20.0], [265.0, value]]),
                "polygons": ("/Vertices", corners),
                "takeoffs": ("/Vertices", corners),
                "inks": ("/InkList", corners),
                "dimensions": ("/L", [[value, value], [90.0, value]]),
            }
            if abs(value) < 1.0:
                cloud.vertices = [[x, y - 30.0 + value] for x, y in cloud.vertices]
                marks["clouds"] = cloud
            for family, mark in marks.items():
                with self.subTest(family=family, value=value):
                    if family not in ("texts", "takeoffs", "highlights"):
                        mark.width = 3.0e-05
                    argument = "polygons" if family == "clouds" else family
                    fields, _appearance, stream = self._export_single(
                        **{argument: [mark]}
                    )
                    for written in (*fields.values(), stream):
                        self.assertNotRegex(written, _EXPONENT)
                    if family in outlines:
                        key, points = outlines[family]
                        expected = [number for point in points for number in point]
                        for actual, number in zip(
                            self._numbers(fields[key]), expected, strict=True
                        ):
                            self.assertAlmostEqual(actual, number, places=9)

    def test_native_pdf_export_keeps_the_bluebeam_fields_change_detector(self):
        pdf_text = self._write_native_pdf(
            takeoffs=[
                self._native_takeoff(
                    10.0,
                    caption_lines=["AB"],
                    measurement_types=1,
                    caption_label="Slab",
                )
            ],
            dimensions=[self._native_dimension(10.0, 20.0, 210.0, 20.0, "16' - 8\"")],
            arrows=[self._native_arrow()],
            rects=[self._native_rect()],
            lines=[self._native_line()],
            ovals=[self._native_oval()],
            polygons=[self._native_polygon(), self._native_cloud()],
            inks=[self._native_ink()],
            texts=[self._native_text("Note", "center")],
            highlights=[self._native_highlight()],
        )
        self.assertEqual(
            len(self._annotation_blocks(pdf_text)), len(_ANNOTATION_FIELDS)
        )
        ((page_object, _annotations),) = self._page_annotation_refs(pdf_text).items()
        names = set()
        for subject, expected in _ANNOTATION_FIELDS.items():
            with self.subTest(subject=subject):
                block = self._annot_block_by_subject(pdf_text, subject)
                self.assertRegex(block, rf"/P {page_object} 0 R\b")
                names.add(re.search(r"/NM \(([A-Z]{16})\)", block).group(1))
                self.assertEqual(
                    self._masked_fields(block),
                    {**_COMMON_FIELDS, "/Subj": f"({subject})", **expected},
                )
                appearance = self._masked_fields(
                    self._ap_block_for_annotation(pdf_text, block)
                )
                for geometry in ("/BBox", "/Matrix", "/Length"):
                    appearance.pop(geometry)
                self.assertEqual(
                    appearance,
                    {
                        "/Filter": "/FlateDecode",
                        "/FormType": "1",
                        "/Resources": _APPEARANCE_RESOURCES.get(
                            subject, _PLAIN_RESOURCES
                        ),
                        "/Subtype": "/Form",
                        "/Type": "/XObject",
                    },
                )
        self.assertEqual(len(names), len(_ANNOTATION_FIELDS))
        area = self._annot_block_by_subject(pdf_text, "Area Measurement")
        length = self._annot_block_by_subject(pdf_text, "Length Measurement")
        viewport = self._block_of_type(pdf_text, "Viewport")
        self.assertEqual(
            self._masked_fields(viewport),
            {
                "/BBox": "[ 0 0 400 300 ]",
                "/Measure": "REF",
                "/NM": "NAME",
                "/Type": "/Viewport",
            },
        )
        for owner, expected in (
            (area, _AREA_MEASURE_FIELDS),
            (length, _PAGE_MEASURE_FIELDS),
            (viewport, _PAGE_MEASURE_FIELDS),
        ):
            self.assertEqual(
                self._masked_fields(self._referenced_block(pdf_text, owner, "Measure")),
                expected,
            )
        for owner in (area, length):
            font = self._masked_fields(
                self._referenced_block(
                    pdf_text, self._ap_block_for_annotation(pdf_text, owner), "Helv"
                )
            )
            encoding = font.pop("/Encoding")
            self.assertEqual(
                font,
                {
                    "/BaseFont": "/Helvetica",
                    "/Name": "/Helv",
                    "/Subtype": "/Type1",
                    "/Type": "/Font",
                },
            )
            self.assertIn(" 39 /quotesingle 96 /grave 127 ", encoding)
        catalog = self._masked_fields(self._block_of_type(pdf_text, "Catalog"))
        self.assertEqual(catalog["/Version"], "/1.7")
        self.assertRegex(pdf_text, rf"/ModDate {_PDF_DATE}")

    def test_native_pdf_export_draws_shapes_with_their_exact_outline_and_bounds(self):
        ring = "30 30 m 130 30 l 130 100 l 30 100 l h"
        cases = (
            (
                "arrow",
                {"arrows": [self._native_arrow()]},
                {"x1": 10.0, "y1": 20.0, "x2": 110.0, "y2": 20.0, "width": 2.0},
                [8, 6, 112, 34],
                (
                    "1 0 0.2 RG 1 0 0.2 rg 2 w 10 20 m 110 20 l S "
                    "94 32 m 110 20 l 94 8 l b"
                ),
            ),
            (
                "sloped arrow",
                {"arrows": [self._native_arrow()]},
                {"x1": 10.0, "y1": 20.0, "x2": 70.0, "y2": 100.0, "width": 1.5},
                [8, 18, 72, 102],
                (
                    "1 0 0.2 RG 1 0 0.2 rg 1.5 w 10 20 m 70 100 l S "
                    "55.6 95.8 m 70 100 l 70 85 l b"
                ),
            ),
            (
                "rectangle",
                {"rects": [self._native_rect()]},
                {"width": 3.0},
                [25, 30, 125, 90],
                "1 0 0.2 RG 3 w 27 32 96 56 re S",
            ),
            (
                "line drawn backwards",
                {"lines": [self._native_line()]},
                {"x1": 200.0, "y1": 80.0, "x2": 10.0, "y2": 20.0, "width": 4.0},
                [1, 11, 209, 89],
                "1 0 0.2 RG 4 w 200 80 m 10 20 l S",
            ),
            (
                "ink with an empty stroke",
                {"inks": [self._native_ink()]},
                {
                    "strokes": [
                        [[20.0, 20.0], [40.0, 45.0], [70.0, 30.0]],
                        [],
                        [[5.0, 90.0], [80.0, 10.0]],
                    ],
                    "width": 3.0,
                },
                [-2, 3, 87, 97],
                "1 0 0.2 RG 3 w 20 20 m 40 45 l 70 30 l S 5 90 m 80 10 l S",
            ),
            (
                "polygon",
                {"polygons": [self._native_polygon()]},
                {"width": 3.0},
                [25, 25, 95, 100],
                "1 0 0.2 RG 3 w 30 30 m 90 35 l 70 95 l h S",
            ),
            (
                "takeoff",
                {"takeoffs": [self._native_takeoff(10.0)]},
                {"fill_opacity": 0.25},
                [24.5, 24.5, 135.5, 105.5],
                f"q /GS0 gs 1 0 0.2 rg 1 0 0.2 RG 1 w {ring} b Q",
            ),
            (
                "takeoff with a hole",
                {"takeoffs": [self._native_takeoff(10.0)]},
                {"holes": [[[50.0, 50.0], [60.0, 50.0], [60.0, 60.0]]]},
                [24.5, 24.5, 135.5, 105.5],
                (
                    f"q /GS0 gs 1 0 0.2 rg 1 0 0.2 RG 1 w {ring} "
                    "50 50 m 60 50 l 60 60 l h B* Q"
                ),
            ),
            (
                "takeoff without fill",
                {"takeoffs": [self._native_takeoff(10.0)]},
                {"fill_opacity": 0.0},
                [24.5, 24.5, 135.5, 105.5],
                f"1 0 0.2 RG 1 w {ring} S",
            ),
            (
                "takeoff with a hole and without fill",
                {"takeoffs": [self._native_takeoff(10.0)]},
                {
                    "fill_opacity": 0.0,
                    "holes": [[[50.0, 50.0], [60.0, 50.0], [60.0, 60.0]]],
                },
                [24.5, 24.5, 135.5, 105.5],
                f"1 0 0.2 RG 1 w {ring} 50 50 m 60 50 l 60 60 l h S",
            ),
        )
        for name, annotations, changes, rect, stream in cases:
            with self.subTest(shape=name):
                ((annotation,),) = annotations.values()
                annotation.color = _COLOR
                for field, value in changes.items():
                    setattr(annotation, field, value)
                fields, appearance, drawn = self._export_single(**annotations)
                self.assertEqual(self._numbers(fields["/Rect"]), rect)
                self.assertEqual(self._numbers(appearance["/BBox"]), rect)
                self.assertEqual(
                    self._numbers(appearance["/Matrix"]),
                    [1, 0, 0, 1, -rect[0], -rect[1]],
                )
                self.assertEqual(self._numbers(fields["/C"]), [1.0, 0.0, 0.2])
                self.assertEqual(drawn, stream)

    def test_native_pdf_export_writes_takeoff_holes_depth_and_opacity(self):
        filled = self._native_takeoff(10.0)
        filled.holes = [[[50.0, 50.0], [60.0, 50.0], [60.0, 60.0]]]
        filled.depth = 0.5
        filled.fill_opacity = 0.25
        fields, appearance, _stream = self._export_single(takeoffs=[filled])
        self.assertEqual(fields["/Cutouts"], "[ [ 50 50 60 50 60 60 ] ]")
        self.assertEqual(fields["/Depth"], "0.5")
        self.assertEqual(fields["/FillOpacity"], "0.25")
        self.assertIn("/ca 0.25 ", appearance["/Resources"])
        outlined = self._native_takeoff(10.0)
        outlined.depth = 0.0
        outlined.fill_opacity = 0.0
        fields, appearance, _stream = self._export_single(takeoffs=[outlined])
        self.assertNotIn("/Cutouts", fields)
        self.assertNotIn("/Depth", fields)
        self.assertNotIn("/ExtGState", appearance["/Resources"])

    def test_native_pdf_export_centers_takeoff_caption_lines(self):
        takeoff = self._native_takeoff(
            10.0, caption_lines=["AB", "CDEF"], measurement_types=1
        )
        _fields, _appearance, stream = self._export_single(takeoffs=[takeoff])
        self.assertEqual(
            self._drawn_lines(stream), [(74.0, 65.9, "AB"), (68.0, 52.1, "CDEF")]
        )
        self.assertIn(" b Q q 1 0 0 1 0 0 cm BT 1 0 0 rg /Helv 12 Tf ", stream)

    def test_native_pdf_export_keeps_the_takeoff_caption_centered_beside_a_hole(self):
        takeoff = self._native_takeoff(10.0, caption_lines=["AB"], measurement_types=1)
        takeoff.holes = [[[50.0, 50.0], [60.0, 50.0], [60.0, 60.0]]]
        _fields, _appearance, stream = self._export_single(takeoffs=[takeoff])
        self.assertEqual(self._drawn_lines(stream), [(74.0, 59.0, "AB")])

    def test_native_pdf_export_draws_the_dimension_line_ticks_and_label(self):
        dimension = self._native_dimension(10.0, 20.0, 210.0, 20.0, "16' - 8\"")
        dimension.color = _COLOR
        _fields, _appearance, stream = self._export_single(dimensions=[dimension])
        line, label = stream.split(" q BT ")
        self.assertEqual(
            line,
            "1 0 0.2 RG 1 0 0.2 rg 1 w 10 20 m 210 20 l S "
            "10 25 m 10 15 l S 210 25 m 210 15 l S",
        )
        self.assertTrue(label.startswith("1 0 0.2 rg /Helv 10 Tf "), label)
        self.assertEqual(self._drawn_lines(label), [(88.0, 20.5, "16' - 8\"")])

    def test_native_pdf_export_dimension_ticks_follow_the_slope_and_font_size(self):
        for name, points, font_size, drawn in (
            (
                "sloped",
                (25.0, 50.0, 85.0, 130.0),
                10.0,
                "25 50 m 85 130 l S 21 53 m 29 47 l S 81 133 m 89 127 l S",
            ),
            (
                "large font",
                (10.0, 20.0, 210.0, 20.0),
                20.0,
                "10 20 m 210 20 l S 10 28 m 10 12 l S 210 28 m 210 12 l S",
            ),
        ):
            with self.subTest(dimension=name):
                dimension = self._native_dimension(*points, "8' - 4\"")
                dimension.font_size = font_size
                _fields, _appearance, stream = self._export_single(
                    dimensions=[dimension]
                )
                self.assertEqual(
                    stream.split(" q BT ")[0], f"1 0 0 RG 1 0 0 rg 1 w {drawn}"
                )

    def test_native_pdf_export_dimension_bounds_include_a_label_wider_than_the_line(
        self,
    ):
        for name, end, expected in (
            ("horizontal", (110.0, 100.0), [66.0, 89.0, 144.0, 116.5]),
            ("sloped", (106.0, 108.0), [68.8, 70.1, 130.8, 142.7]),
        ):
            with self.subTest(dimension=name):
                fields, appearance, _stream = self._export_single(
                    dimensions=[
                        self._native_dimension(100.0, 100.0, *end, "0' - 10 1/2\"")
                    ]
                )
                for bounds in (fields["/Rect"], appearance["/BBox"]):
                    self.assertEqual(self._numbers(bounds), expected)

    def test_native_pdf_export_gives_a_dimension_without_length_an_empty_drawing(self):
        fields, _appearance, stream = self._export_single(
            dimensions=[self._native_dimension(50.0, 60.0, 50.0, 60.0, "16' - 8\"")]
        )
        self.assertEqual(stream, "")
        self.assertEqual(self._numbers(fields["/Rect"]), [22.0, 44.0, 78.0, 76.0])

    def test_native_pdf_export_viewport_uses_the_first_valid_dimension_scale(self):
        dimensions = []
        for index, scale in enumerate((0.0, 0.25, 0.5)):
            y = 20.0 + 30.0 * index
            dimension = self._native_dimension(10.0, y, 210.0, y, "16' - 8\"")
            dimension.scale_factor1 = scale
            dimension.scale_factor2 = 12.0
            dimensions.append(dimension)
        pdf_text = self._write_native_pdf(dimensions=dimensions)
        first, second, third = self._annotation_blocks(pdf_text)
        self.assertNotIn("/Measure", self._fields(first))
        viewport = self._block_of_type(pdf_text, "Viewport")
        for owner, scale in ((second, "0,25"), (third, "0,5"), (viewport, "0,25")):
            measure = self._fields(self._referenced_block(pdf_text, owner, "Measure"))
            self.assertEqual(measure["/R"], f"({scale} in = 1 ft' in\")")

    def test_native_pdf_export_measures_use_the_scale_of_each_annotation(self):
        takeoff = self._native_takeoff(10.0)
        takeoff.scale_factor1 = 0.25
        takeoff.scale_factor2 = 12.0
        dimension = self._native_dimension(10.0, 20.0, 210.0, 20.0, "16' - 8\"")
        dimension.scale_factor1 = 0.5
        dimension.scale_factor2 = 12.0
        pdf_text = self._write_native_pdf(takeoffs=[takeoff], dimensions=[dimension])
        for name, owner, scale, factor in (
            (
                "area",
                self._annot_block_by_subject(pdf_text, "Area Measurement"),
                "0,25",
                1.0 / (0.25 * 72.0),
            ),
            (
                "length",
                self._annot_block_by_subject(pdf_text, "Length Measurement"),
                "0,5",
                1.0 / (0.5 * 72.0),
            ),
            (
                "viewport",
                self._block_of_type(pdf_text, "Viewport"),
                "0,25",
                1.0 / (0.25 * 72.0),
            ),
        ):
            with self.subTest(owner=name):
                measure = self._fields(
                    self._referenced_block(pdf_text, owner, "Measure")
                )
                self.assertEqual(measure["/R"], f"({scale} in = 1 ft' in\")")
                written = re.search(rf"/C ({_NUMBER})", measure["/X"]).group(1)
                self.assertAlmostEqual(float(written), factor, places=6)

    def test_native_pdf_export_cloud_arcs_bulge_outwards_from_the_outline(self):
        ring = [[30.0, 30.0], [130.0, 30.0], [130.0, 130.0], [30.0, 130.0]]
        for name, vertices in (
            ("counterclockwise", ring),
            ("clockwise", list(reversed(ring))),
        ):
            with self.subTest(direction=name):
                cloud = self._native_cloud()
                cloud.vertices = vertices
                fields, _appearance, stream = self._export_single(polygons=[cloud])
                start = self._numbers(
                    re.search(rf"1 J ({_NUMBER} {_NUMBER}) m ", stream).group(1)
                )
                curves = [
                    self._numbers(match)
                    for match in re.findall(rf"((?:{_NUMBER} ){{6}})c", stream)
                ]
                self.assertTrue(
                    stream.startswith("0.501961 0.25098 1 RG 2 w 1 j 1 J "), stream
                )
                self.assertEqual(len(curves), 20)
                self.assertTrue(stream.endswith(" c h S"), stream)
                joints = [start, *(curve[4:] for curve in curves[1::2])]
                self.assertLess(math.dist(joints[-1], start), 0.001)
                for x, y in joints:
                    self.assertAlmostEqual(
                        max(abs(x - 80.0), abs(y - 80.0)), 50.0, places=3
                    )
                for index in range(10):
                    before, after = joints[index], joints[index + 1]
                    center = [(a + b) / 2.0 for a, b in zip(before, after, strict=True)]
                    radius = math.dist(before, after) / 2.0
                    top = curves[2 * index][4:]
                    self.assertGreater(
                        math.dist(top, (80.0, 80.0)), math.dist(center, (80.0, 80.0))
                    )
                    for origin, curve in (
                        (before, curves[2 * index]),
                        (top, curves[2 * index + 1]),
                    ):
                        middle = [
                            (
                                origin[axis]
                                + 3.0 * curve[axis]
                                + 3.0 * curve[axis + 2]
                                + curve[axis + 4]
                            )
                            / 8.0
                            for axis in (0, 1)
                        ]
                        for point in (middle, curve[4:]):
                            self.assertAlmostEqual(
                                math.dist(point, center), radius, delta=0.02
                            )
                points = [
                    start,
                    *(curve[i : i + 2] for curve in curves for i in (0, 2, 4)),
                ]
                xs, ys = zip(*points, strict=True)
                expected = (
                    min(xs) - 5.0,
                    min(ys) - 5.0,
                    max(xs) + 5.0,
                    max(ys) + 5.0,
                )
                for actual, bound in zip(
                    self._numbers(fields["/Rect"]), expected, strict=True
                ):
                    self.assertAlmostEqual(actual, bound, places=2)

    def test_native_pdf_export_cloud_scallops_and_bounds_follow_shape_and_width(self):
        ring = [[30.0, 30.0], [130.0, 30.0], [130.0, 130.0], [30.0, 130.0]]
        for name, vertices, width, scallop_count, bounds in (
            (
                "medium square",
                [[50.0, 50.0], [90.0, 50.0], [90.0, 90.0], [50.0, 90.0]],
                2.0,
                8,
                [35.0, 35.0, 105.0, 105.0],
            ),
            (
                "small square",
                [[50.0, 50.0], [60.0, 50.0], [60.0, 60.0], [50.0, 60.0]],
                2.0,
                6,
                [42.96796, 42.96796, 67.03204, 67.03204],
            ),
            (
                "triangle",
                [[30.0, 30.0], [190.0, 60.0], [90.0, 200.0]],
                2.0,
                13,
                [9.26963, 7.16199, 201.89943, 205.0],
            ),
            ("wide border", ring, 12.0, 10, [2.0, 2.0, 158.0, 158.0]),
        ):
            with self.subTest(shape=name):
                cloud = self._native_cloud()
                cloud.vertices = vertices
                cloud.width = width
                fields, appearance, stream = self._export_single(polygons=[cloud])
                curve_ends = [
                    self._numbers(match)[4:]
                    for match in re.findall(rf"((?:{_NUMBER} ){{6}})c", stream)
                ]
                for point in self._evenly_spaced_points(vertices, scallop_count):
                    self.assertLess(
                        min(math.dist(point, end) for end in curve_ends), 0.001
                    )
                for written in (fields["/Rect"], appearance["/BBox"]):
                    for actual, expected in zip(
                        self._numbers(written), bounds, strict=True
                    ):
                        self.assertAlmostEqual(actual, expected, delta=0.001)

    def test_native_pdf_export_cloud_scallop_shorter_than_a_half_circle_stays_round(
        self,
    ):
        cloud = self._native_cloud()
        cloud.vertices = [[50.0, 50.0], [60.0, 50.0], [60.0, 60.0], [50.0, 60.0]]
        _fields, _appearance, stream = self._export_single(polygons=[cloud])
        radius, half_chord = 3.75, 10.0 / 3.0
        center = (50.0 + half_chord, 50.0 + math.sqrt(radius**2 - half_chord**2))
        origin = (50.0, 50.0)
        curves = [
            self._numbers(match)
            for match in re.findall(rf"((?:{_NUMBER} ){{6}})c", stream)
        ]
        for x1, y1, x2, y2, x3, y3 in curves[:2]:
            middle = (
                (origin[0] + 3.0 * (x1 + x2) + x3) / 8.0,
                (origin[1] + 3.0 * (y1 + y2) + y3) / 8.0,
            )
            for point in (middle, (x3, y3)):
                self.assertAlmostEqual(math.dist(point, center), radius, delta=0.001)
            origin = (x3, y3)
        self.assertAlmostEqual(math.dist(origin, (50.0 + 2 * half_chord, 50.0)), 0, 3)

    def test_native_pdf_export_aligns_text_inside_the_box(self):
        for align, quadding, x in (
            ("left", "0", 13.0),
            ("center", "1", 36.8),
            ("right", "2", 60.6),
            ("", "0", 13.0),
        ):
            with self.subTest(align=align):
                fields, _appearance, stream = self._export_single(
                    texts=[self._boxed_text("Note", align)]
                )
                self.assertEqual(fields["/Q"], quadding)
                self.assertEqual(self._drawn_lines(stream), [(x, 95.0, "Note")])

    def test_native_pdf_export_splits_long_words_and_drops_lines_below_the_box(self):
        for content, min_y, expected in (
            (
                "ab\r\n\nabcdefghijklmnopqrstuvw xyz",
                20.0,
                ["ab", "", "abcdefghijk", "lmnopqrstuv", "w xyz"],
            ),
            ("a\nb\nc\nd\ne", 54.0, ["a", "b", "c"]),
            ("", 20.0, [""]),
        ):
            with self.subTest(content=content):
                text = self._boxed_text(content, "left")
                text.min_y = min_y
                _fields, _appearance, stream = self._export_single(texts=[text])
                self.assertEqual(
                    self._drawn_lines(stream),
                    [
                        (13.0, round(95.0 - 13.8 * index, 3), line)
                        for index, line in enumerate(expected)
                    ],
                )

    def test_native_pdf_export_highlight_bounds_cover_every_line(self):
        highlight = self._native_highlight()
        (first,) = highlight.paths
        second = [(x, y + 100.0) for x, y in first]
        highlight.paths = [first, second]
        fields, appearance, stream = self._export_single(highlights=[highlight])
        bulge = 0.75 * (first[2][0] - first[1][0])
        expected = (10.0 - bulge, 40.0, 120.0 + bulge, 190.0)
        for bounds in (fields["/Rect"], appearance["/BBox"]):
            for actual, value in zip(self._numbers(bounds), expected, strict=True):
                self.assertAlmostEqual(actual, value, places=4)
        self.assertEqual(
            re.findall(rf"({_NUMBER} {_NUMBER}) m ", stream), ["10 90", "10 190"]
        )

    def test_native_pdf_export_highlight_follows_its_path_and_clamps_opacity(self):
        for opacity, written in ((0.4, "0.4"), (1.7, "1"), (-1.0, "0")):
            with self.subTest(opacity=opacity):
                highlight = self._native_highlight()
                highlight.color = _COLOR
                highlight.opacity = opacity
                highlight.content = "Check (this"
                fields, appearance, stream = self._export_single(highlights=[highlight])
                self.assertEqual(fields["/CA"], written)
                self.assertIn(f"/ca {written} ", appearance["/Resources"])
                self.assertEqual(
                    self._decoded_string(fields["/Contents"]), "Check (this"
                )
                color, outline = stream.split(" rg ")
                self.assertEqual(color, "/R0 gs 1 0 0.2")
                (path,) = highlight.paths
                self.assertEqual(
                    re.sub(_NUMBER, "", outline).split(), ["m", "l", "c", "l", "c", "f"]
                )
                drawn = self._numbers(" ".join(re.findall(_NUMBER, outline)))
                expected = [value for point in (*path, path[0]) for value in point]
                for actual, value in zip(drawn, expected, strict=True):
                    self.assertAlmostEqual(actual, value, places=5)
                left, bottom, right, top = self._numbers(fields["/Rect"])
                self.assertEqual((bottom, top), (40.0, 90.0))
                bulge = 0.75 * (path[2][0] - path[1][0])
                self.assertAlmostEqual(left, 10.0 - bulge, places=4)
                self.assertAlmostEqual(right, 120.0 + bulge, places=4)

    def _native_dimension(self, x1, y1, x2, y2, content):
        dimension = ost_pdf_writer.DimensionAnnotationData()
        dimension.x1 = x1
        dimension.y1 = y1
        dimension.x2 = x2
        dimension.y2 = y2
        dimension.color = [255, 0, 0]
        dimension.width = 1.0
        dimension.content = content
        dimension.font_size = 10.0
        dimension.scale_factor1 = 1.0
        dimension.scale_factor2 = 72.0
        dimension.label_angle = -upright_label_angle(x2 - x1, y1 - y2)
        return dimension

    def _native_arrow(self):
        arrow = ost_pdf_writer.ArrowAnnotationData()
        arrow.x1 = 10.0
        arrow.y1 = 20.0
        arrow.x2 = 110.0
        arrow.y2 = 80.0
        arrow.color = [255, 0, 0]
        arrow.width = 1.5
        return arrow

    def _native_rect(self):
        rect = ost_pdf_writer.RectAnnotationData()
        rect.min_x = 25.0
        rect.min_y = 30.0
        rect.max_x = 125.0
        rect.max_y = 90.0
        rect.color = [0, 128, 255]
        rect.width = 2.0
        return rect

    def _native_line(self):
        line = ost_pdf_writer.LineAnnotationData()
        line.x1 = 10.0
        line.y1 = 20.0
        line.x2 = 265.0
        line.y2 = 20.0
        line.color = [255, 0, 0]
        line.width = 1.0
        return line

    def _native_oval(self):
        oval = ost_pdf_writer.OvalAnnotationData()
        oval.center_x = 85.0
        oval.center_y = 70.0
        oval.x_axis_dx = 50.0
        oval.x_axis_dy = 0.0
        oval.y_axis_dx = 0.0
        oval.y_axis_dy = 30.0
        oval.color = [0, 180, 90]
        oval.width = 1.0
        return oval

    def _native_polygon(self):
        polygon = ost_pdf_writer.PolygonAnnotationAnnotData()
        polygon.vertices = [[30.0, 30.0], [90.0, 35.0], [70.0, 95.0]]
        polygon.color = [128, 64, 255]
        polygon.width = 1.0
        polygon.is_cloud = False
        return polygon

    def _native_cloud(self):
        cloud = ost_pdf_writer.PolygonAnnotationAnnotData()
        cloud.vertices = [
            [30.0, 30.0],
            [130.0, 30.0],
            [130.0, 130.0],
            [30.0, 130.0],
        ]
        cloud.color = [128, 64, 255]
        cloud.width = 2.0
        cloud.is_cloud = True
        return cloud

    def _native_ink(self):
        ink = ost_pdf_writer.InkAnnotationData()
        ink.strokes = [[[20.0, 20.0], [40.0, 45.0], [70.0, 30.0]]]
        ink.color = [50, 50, 50]
        ink.width = 1.0
        return ink

    def _native_text(self, content, align):
        text = ost_pdf_writer.TextAnnotationData()
        text.min_x = 10.0
        text.min_y = 20.0
        text.max_x = 170.0
        text.max_y = 55.0
        text.content = content
        text.font_size = 12.0
        text.color = [0, 0, 0]
        text.text_align = align
        return text

    def _boxed_text(self, content, align):
        text = self._native_text(content, align)
        text.max_x = 90.0
        text.max_y = 110.0
        return text

    def _native_highlight(self):
        highlight = ost_pdf_writer.HighlightAnnotationData()
        highlight.paths = [
            calculate_highlight_quad_path(
                ((10.0, 90.0), (120.0, 90.0), (10.0, 40.0), (120.0, 40.0))
            )
        ]
        highlight.color = [255, 255, 0]
        highlight.opacity = 1.0
        highlight.content = ""
        return highlight

    def _native_takeoff(
        self,
        area_sf,
        caption_lines=None,
        measurement_types=0,
        caption_label="",
    ):
        takeoff = ost_pdf_writer.PolygonAnnotationData()
        takeoff.vertices = [
            [30.0, 30.0],
            [130.0, 30.0],
            [130.0, 100.0],
            [30.0, 100.0],
        ]
        takeoff.holes = []
        takeoff.color = [255, 0, 0]
        takeoff.fill_opacity = 0.5
        takeoff.area_sf = area_sf
        takeoff.scale_factor1 = 1.0
        takeoff.scale_factor2 = 1.0
        takeoff.depth = 1.0
        caption = ost_pdf_writer.AnnotationCaptionData()
        caption.lines = [] if caption_lines is None else caption_lines
        caption.label = caption_label
        caption.measurement_types = measurement_types
        takeoff.caption = caption
        return takeoff

    def _write_native_pdf_with_dimension(self, dimension):
        return self._write_native_pdf(dimensions=[dimension])

    def _write_native_pdf(
        self,
        *,
        takeoffs=None,
        dimensions=None,
        arrows=None,
        rects=None,
        lines=None,
        ovals=None,
        polygons=None,
        inks=None,
        texts=None,
        highlights=None,
    ):
        with tempfile.TemporaryDirectory() as temp_dir:
            output_path = Path(temp_dir) / "dimension_export.pdf"
            page = self._blank_page(400.0, 300.0)
            page.takeoffs = takeoffs or []
            page.dimensions = dimensions or []
            page.arrows = arrows or []
            page.rects = rects or []
            page.lines = lines or []
            page.ovals = ovals or []
            page.polygons = polygons or []
            page.inks = inks or []
            page.texts = texts or []
            page.highlights = highlights or []
            writer = ost_pdf_writer.PDFWriter()
            self.assertTrue(
                writer.merge_pages_with_annotations([page], str(output_path)),
                writer.get_last_error(),
            )
            return output_path.read_bytes().decode("latin-1", errors="ignore")

    def _blank_page(self, width, height):
        page = ost_pdf_writer.PageExportData()
        page.is_blank = True
        page.page_width = width
        page.page_height = height
        return page

    def _write_native_pdf_pages(self, pages):
        with tempfile.TemporaryDirectory() as temp_dir:
            output_path = Path(temp_dir) / "dimension_export.pdf"
            writer = ost_pdf_writer.PDFWriter()
            self.assertTrue(
                writer.merge_pages_with_annotations(pages, str(output_path)),
                writer.get_last_error(),
            )
            return output_path.read_bytes().decode("latin-1", errors="ignore")

    def _first_rect(self, pdf_text):
        match = re.search(r"/Rect \[\s*([^\]]+)\]", pdf_text)
        self.assertIsNotNone(match)
        return [float(value) for value in match.group(1).split()]

    def _object_block(self, pdf_text, object_number):
        match = re.search(
            rf"{object_number}\s+0\s+obj\s*(.*?)\s*endobj",
            pdf_text,
            re.DOTALL,
        )
        self.assertIsNotNone(match)
        return match.group(1)

    def _ap_block_for_annotation(self, pdf_text, annot_block):
        match = re.search(r"/AP\s+<<\s*/N\s+(\d+)\s+0\s+R\s*>>", annot_block)
        self.assertIsNotNone(match)
        return self._object_block(pdf_text, int(match.group(1)))

    def _stream_text(self, object_block):
        match = re.search(r"stream\r?\n(.*?)endstream", object_block, re.DOTALL)
        self.assertIsNotNone(match)
        stream_data = match.group(1).encode("latin-1")
        if "/FlateDecode" in object_block:
            stream_data = zlib.decompressobj().decompress(stream_data)
        return stream_data.decode("latin-1")

    def _export_single(self, **annotations):
        pdf_text = self._write_native_pdf(**annotations)
        (annotation,) = self._annotation_blocks(pdf_text)
        appearance = self._ap_block_for_annotation(pdf_text, annotation)
        return (
            self._fields(annotation),
            self._fields(appearance),
            self._stream_text(appearance).strip(),
        )

    def _rendered_ink(self, dimension):
        page = self._blank_page(300.0, 300.0)
        page.dimensions = [dimension]
        with tempfile.TemporaryDirectory() as temp_dir:
            output_path = Path(temp_dir) / "rendered.pdf"
            writer = ost_pdf_writer.PDFWriter()
            self.assertTrue(
                writer.merge_pages_with_annotations([page], str(output_path)),
                writer.get_last_error(),
            )
            renderer = ost_pdf.PDFRenderer()
            self.assertTrue(renderer.open(str(output_path)))
            image = renderer.render_page(0, 1.0, 0)
            renderer.close()
        return sum(green < _INK_LEVEL for green in image.to_bytes()[1::4])

    def _fields(self, object_block):
        tokens = _PDF_TOKEN.findall(
            re.sub(r">>\s*stream\r?\n.*", ">>", object_block, flags=re.DOTALL)
        )
        self.assertEqual((tokens[0], tokens[-1]), ("<<", ">>"))
        fields = {}
        index = 1
        while index < len(tokens) - 1:
            key = tokens[index]
            start = index = index + 1
            depth = 0
            while True:
                depth += tokens[index] in ("<<", "[")
                depth -= tokens[index] in (">>", "]")
                index += 1
                if depth == 0:
                    break
            if tokens[index : index + 2] == ["0", "R"]:
                index += 2
            fields[key] = " ".join(tokens[start:index])
        return fields

    def _masked_fields(self, object_block):
        fields = {}
        for key, value in self._fields(object_block).items():
            masked = re.sub(r"(?<!\S)\d+ 0 R(?!\S)", "REF", value)
            if key in ("/CreationDate", "/M"):
                masked = re.sub(rf"^{_PDF_DATE}$", "DATE", masked)
            if key == "/NM":
                masked = re.sub(r"^\([A-Z]{16}\)$", "NAME", masked)
            fields[key] = masked
        return fields

    @staticmethod
    def _evenly_spaced_points(vertices, count):
        edges = list(zip(vertices, [*vertices[1:], vertices[0]], strict=True))
        step = sum(math.dist(start, end) for start, end in edges) / count
        points = []
        for index in range(count):
            distance = index * step
            for start, end in edges:
                length = math.dist(start, end)
                if distance <= length:
                    part = distance / length
                    points.append(
                        [a + (b - a) * part for a, b in zip(start, end, strict=True)]
                    )
                    break
                distance -= length
        return points

    def _numbers(self, value):
        return [float(number) for number in value.strip("[] ").split()]

    def _decoded_string(self, value):
        if value.startswith("<"):
            data = bytes.fromhex(value[1:-1])
            if data.startswith(b"\xfe\xff"):
                return data[2:].decode("utf-16-be")
            return data.decode("latin-1")
        controls = {"n": "\n", "r": "\r", "t": "\t", "b": "\b", "f": "\f"}
        return re.sub(
            r"\\(\d{3}|.)",
            lambda match: (
                chr(int(match.group(1), 8))
                if match.group(1)[0].isdigit()
                else controls.get(match.group(1), match.group(1))
            ),
            value[1:-1],
        )

    def _drawn_lines(self, stream):
        return [
            (float(x), float(y), self._decoded_string(text))
            for x, y, text in re.findall(
                rf"1 0 -?0 1 ({_NUMBER}) ({_NUMBER}) Tm ({_PDF_STRING}) Tj", stream
            )
        ]

    def _block_of_type(self, pdf_text, name):
        blocks = [
            block
            for block in re.findall(
                r"\d+\s+0\s+obj\s*(.*?)\s*endobj", pdf_text, re.DOTALL
            )
            if re.search(rf"/Type /{name}\b", block)
        ]
        self.assertEqual(len(blocks), 1)
        return blocks[0]

    def _referenced_block(self, pdf_text, object_block, key):
        match = re.search(rf"/{key}\s+(\d+)\s+0\s+R", object_block)
        self.assertIsNotNone(match)
        return self._object_block(pdf_text, int(match.group(1)))

    def _array_values(self, object_block, key):
        match = re.search(rf"/{key}\s+\[\s*([^\]]+)\]", object_block)
        self.assertIsNotNone(match)
        return [float(value) for value in match.group(1).split()]

    def _assert_ap_rect_bbox_and_matrix_match(self, rect, bbox, ap_block):
        self.assertEqual(rect, bbox)
        matrix = self._array_values(ap_block, "Matrix")
        self.assertEqual(matrix[:4], [1.0, 0.0, 0.0, 1.0])
        self.assertAlmostEqual(matrix[4], -rect[0])
        self.assertAlmostEqual(matrix[5], -rect[1])

    def _annot_block_by_subject(self, pdf_text, subject):
        for annot_block in self._annotation_blocks(pdf_text):
            if f"/Subj ({subject})" in annot_block:
                return annot_block
        self.fail(f"Annotation with subject {subject!r} was not found")
        return None

    def _annotation_blocks(self, pdf_text):
        blocks = []
        for match in re.finditer(
            r"\d+\s+0\s+obj\s*(.*?)\s*endobj", pdf_text, re.DOTALL
        ):
            object_body = match.group(1)
            if "/Type /Annot" in object_body:
                blocks.append(object_body)
        return blocks

    def _page_annotation_refs(self, pdf_text):
        page_to_annots = {}
        for match in re.finditer(
            r"(\d+)\s+0\s+obj\s*(.*?)\s*endobj", pdf_text, re.DOTALL
        ):
            object_number = int(match.group(1))
            object_body = match.group(2)
            if "/Type /Page" not in object_body or "/Type /Pages" in object_body:
                continue
            annots_match = re.search(r"/Annots\s+\[\s*([^\]]*)\]", object_body)
            if annots_match is None:
                continue
            refs = [
                int(ref) for ref in re.findall(r"(\d+)\s+0\s+R", annots_match.group(1))
            ]
            page_to_annots[object_number] = refs
        return page_to_annots


class MarksOnThePageEdgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        native_build.require_current_build(ost_pdf_writer)

    # At this scale and height the bottom edge converts to -2.5e-07 pt, not to 0.
    PAGE_WIDTH = 3575.91
    PAGE_HEIGHT = 2383.94
    EDGE_Y = 3178.586667

    def _export(self, kind, bottom, directory):
        left, top, right = (self.EDGE_Y * part for part in (0.2, 0.5, 0.8))
        source = directory / "source.pdf"
        _pdf_geometry_support__write_pdf(source, self.PAGE_WIDTH, self.PAGE_HEIGHT)
        page = Page(
            uid="page",
            name="A1",
            image_path=str(source),
            width_pts=self.PAGE_WIDTH,
            height_pts=self.PAGE_HEIGHT,
            scale_factor1=0.125,
            scale_factor2=12.0,
        )
        takeoffs, conditions, annotations = [], {}, []
        if kind == "area":
            conditions["condition"] = Condition(
                uid="condition", name="Area", condition_type=Condition.TYPE_AREA
            )
            takeoffs.append(
                Takeoff(
                    uid="1",
                    condition_uid="condition",
                    page_uid="page",
                    position=[left, top, right, top, right, bottom, left, bottom],
                )
            )
        else:
            position = [left, top, right, bottom]
            annotations.append(
                BidAnnotation(
                    uid="1",
                    annotation_type=kind,
                    page_uid="page",
                    position=[0.0, *position] if kind == "ink" else position,
                    color="#ff0000",
                    width=8.0,
                )
            )
        exporter = PDFExporter(
            OSTCoordinateSystem(),
            _pdf_geometry_support__ColorService(),
            _pdf_geometry_support__TakeoffService(),
            _pdf_geometry_support__UomService(),
            object(),
        )
        output = directory / "output.pdf"
        result = exporter.export(
            [PageExportData(page, takeoffs, conditions)],
            str(output),
            "condition",
            False,
            AnnotationCaptionSettingsDto(False, ()),
            PdfElevationCallouts(enabled=False),
            inactive_object_color=Config.DEFAULT_INACTIVE_OBJECT_COLOR,
            bid_annotations=annotations,
        )
        self.assertTrue(result.success, result.error_message)
        renderer = ost_pdf.PDFRenderer()
        self.assertTrue(renderer.open(str(output)))
        image = renderer.render_page(0, 0.5, 0)
        renderer.close()
        ink = sum(blue < _INK_LEVEL for blue in image.to_bytes()[0::4])
        return output.read_bytes().decode("latin-1"), ink

    def test_marks_that_end_on_the_page_edge_are_exported_and_drawn(self):
        for kind, subtype, points in (
            ("line", "Line", "L"),
            ("ink", "Ink", "InkList"),
            ("area", "Polygon", "Vertices"),
            ("rect", "Square", None),
            ("highlight", "Highlight", "QuadPoints"),
        ):
            with (
                self.subTest(kind=kind),
                tempfile.TemporaryDirectory() as temp_dir,
            ):
                directory = Path(temp_dir)
                pdf_text, edge_ink = self._export(kind, self.EDGE_Y, directory)
                _inside, inside_ink = self._export(kind, self.EDGE_Y * 0.99, directory)
                with self.subTest(check="numbers"):
                    (block,) = _pdf_geometry_support__annotation_blocks(
                        pdf_text, subtype
                    )
                    for key in filter(None, ("Rect", points)):
                        values = re.search(rf"/{key} \[[\s\[]*([^\]]*)\]", block).group(
                            1
                        )
                        self.assertGreaterEqual(len(values.split()), 4)
                        for value in values.split():
                            self.assertRegex(value, rf"^{_NUMBER}$")
                    appearance = _pdf_geometry_support__appearance_block(
                        pdf_text, block
                    )
                    stream = re.search(
                        r"stream\r?\n(.*?)endstream", appearance, re.DOTALL
                    ).group(1)
                    self.assertNotRegex(
                        zlib.decompressobj()
                        .decompress(stream.encode("latin-1"))
                        .decode("latin-1"),
                        _EXPONENT,
                    )
                with self.subTest(check="ink"):
                    self.assertGreater(edge_ink, 0.85 * inside_ink)
