import os
import shutil
import tempfile
import time
import unittest
from collections import OrderedDict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtGui import QColor

from ost_visualizer.application.dtos.pdf_metadata_dtos import (
    PdfPageInfoDto,
    PdfVectorSegmentsDto,
)
from ost_visualizer.domain.utils import path_probe
from ost_visualizer.presentation.services import ai_takeoff_pdf_source
from ost_visualizer.presentation.services.ai_takeoff_pdf_source import (
    MAX_PAGE_PATH_ITEMS,
    PATH_CACHE_PAGES,
    PageCachePdfSource,
)
from ost_visualizer.presentation.visualization.pdf import ost_pdf
from ost_visualizer.presentation.visualization.pdf.page_cache import PageCache
from ost_visualizer.presentation.visualization.pdf.pdfium_lock import pdfium_lock
from ost_visualizer.presentation.visualization.pdf.renderers.page_renderer import (
    PageRenderer,
)
from tests.presentation.services.ai_takeoff_pdf_support import (
    write_content_pdf,
    write_takeoff_pdf,
)

_MAX_RUN_HEIGHT = 20.0
_MAX_RUN_WIDTH = 60.0
_RED = 0xFF0000FF
_GREEN = 0x00FF00FF
_BLUE = 0x0000FFFF
_RED_PIXEL = "#ff0000"
_PROBE_LOGGER = "ost_visualizer.domain.utils.path_probe"
_PDF_WITHOUT_PAGES = (
    b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
    b"2 0 obj\n<< /Type /Pages /Kids [] /Count 0 >>\nendobj\n"
    b"xref\n0 3\n0000000000 65535 f \n0000000009 00000 n \n0000000058 00000 n \n"
    b"trailer << /Size 3 /Root 1 0 R >>\nstartxref\n110\n%%EOF"
)


OFFSET_BOXES = {
    "crop box offset": "/MediaBox [0 0 612 792] /CropBox [100 100 512 692]",
    "media box origin": "/MediaBox [100 100 712 892]",
    "rotated crop box offset": (
        "/MediaBox [0 0 612 792] /CropBox [100 100 512 692] /Rotate 90"
    ),
}


def _write_two_page_pdf(path, first, second):
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [4 0 R 6 0 R] /Count 2 >>",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for boxes, content in (first, second):
        objects.append(
            f"<< /Type /Page /Parent 2 0 R {boxes} "
            "/Resources << /Font << /F1 3 0 R >> >> "
            f"/Contents {len(objects) + 2} 0 R >>"
        )
        objects.append(f"<< /Length {len(content)} >>\nstream\n{content}\nendstream")
    output = "%PDF-1.4\n"
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(output))
        output += f"{number} 0 obj\n{body}\nendobj\n"
    xref_offset = len(output)
    output += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n"
    output += "".join(f"{offset:010d} 00000 n \n" for offset in offsets)
    output += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref_offset}\n%%EOF\n"
    )
    path.write_bytes(output.encode("ascii"))
    return path


def _windows_error(winerror) -> OSError:
    return OSError(None, "Windows error", None, winerror)


def _no_geometry() -> OSError:
    return OSError("no geometry")


class _RecordingRenderer:
    def __init__(self, calls, open_result=None, open_error=None):
        self._calls = calls
        self._open_result = open_result
        self._open_error = open_error
        self._real = ost_pdf.PDFRenderer()

    def open(self, file_path):
        self._calls.append("open")
        if self._open_error is not None:
            raise self._open_error
        if self._open_result is not None:
            return self._open_result
        return self._real.open(file_path)

    def extract_path_items(self, page_index, max_items, box=None):
        self._calls.append("extract")
        return self._real.extract_path_items(page_index, max_items, box)

    def close(self):
        self._calls.append("close")
        self._real.close()


class _LockRecordingRenderer(_RecordingRenderer):
    def __init__(self, calls, held):
        super().__init__(calls)
        self._held = held

    def open(self, file_path):
        self._held.append(("open", pdfium_lock.locked()))
        return super().open(file_path)

    def extract_path_items(self, page_index, max_items, box=None):
        self._held.append(("extract", pdfium_lock.locked()))
        return super().extract_path_items(page_index, max_items, box)

    def close(self):
        self._held.append(("close", pdfium_lock.locked()))
        super().close()


class _LockRecordingPaths(OrderedDict):
    def __init__(self, lock):
        super().__init__()
        self._lock = lock
        self.held = []

    def _record(self):
        self.held.append(self._lock.locked())

    def get(self, key, default=None):
        self._record()
        return super().get(key, default)

    def move_to_end(self, key, last=True):
        self._record()
        super().move_to_end(key, last)

    def __setitem__(self, key, value):
        self._record()
        super().__setitem__(key, value)

    def __len__(self):
        self._record()
        return super().__len__()

    def popitem(self, last=True):
        self._record()
        return super().popitem(last)

    def clear(self):
        self._record()
        super().clear()


class _PartialInfoPageCache(PageCache):
    def __init__(self, info):
        super().__init__()
        self._info = info

    def get_page_info(self, file_path, page_index=0):
        return dict(self._info)


class _RecordingPageCache(PageCache):
    def __init__(self):
        super().__init__()
        self.requests = []

    def get_text_runs(self, file_path, page_index=0):
        self.requests.append(("text_runs", file_path))
        return super().get_text_runs(file_path, page_index)

    def get_frame(self, file_path, *args, **kwargs):
        self.requests.append(("frame", file_path))
        return super().get_frame(file_path, *args, **kwargs)


class PageCachePdfSourceTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.pdf = write_takeoff_pdf(
            self.directory / "S-101.pdf",
            lines=[(72, 720, 272, 720), (72, 720, 72, 520)],
            texts=[(100, 700, 12, "SLAB 8 IN")],
        )
        self.cache = PageCache()
        self.addCleanup(self.cache.clear)
        self.source = PageCachePdfSource(self.cache)

    def test_page_info_for_a_real_pdf(self):
        info = self.source.get_page_info(str(self.pdf), 0)
        self.assertEqual(info.status, "ok")
        self.assertEqual(
            (info.effective_width_pts, info.effective_height_pts), (612.0, 792.0)
        )
        self.assertEqual((info.crop_width_pts, info.crop_height_pts), (612.0, 792.0))
        self.assertEqual(info.intrinsic_rotation, 0)

    def test_page_info_status_for_missing_and_non_pdf_files(self):
        self.assertEqual(
            self.source.get_page_info(str(self.directory / "missing.pdf"), 0).status,
            "missing",
        )
        raster = self.directory / "scan.tif"
        raster.write_bytes(b"not an image")
        self.assertEqual(self.source.get_page_info(str(raster), 0).status, "not_pdf")
        self.assertEqual(self.source.get_page_info("", 0).status, "not_configured")

    def test_page_info_status_looks_at_the_suffix_before_the_file(self):
        (self.directory / "folder.pdf").mkdir()
        write_content_pdf(self.directory / "UPPER.PDF", "")
        for name, status in (
            ("folder.pdf", "missing"),
            ("missing.tif", "not_pdf"),
            ("UPPER.PDF", "ok"),
        ):
            with self.subTest(name=name):
                info = self.source.get_page_info(str(self.directory / name), 0)
                self.assertEqual(info.status, status)

    def test_text_runs_are_extracted_in_raw_pdf_space(self):
        runs = self.source.get_text_runs(str(self.pdf), 0)
        texts = [run.text for run in runs]
        self.assertIn("SLAB", texts)
        slab = runs[texts.index("SLAB")]
        self.assertAlmostEqual(slab.left, 100.0, delta=2.0)
        self.assertGreater(slab.top, slab.bottom)
        self.assertAlmostEqual(slab.bottom, 700.0, delta=4.0)

    def test_vector_segments_are_extracted(self):
        segments = self.source.get_vector_segments(str(self.pdf), 0)
        coordinates = {
            tuple(round(value) for value in (s.x1, s.y1, s.x2, s.y2)) for s in segments
        }
        self.assertIn((72, 720, 272, 720), coordinates)
        self.assertIn((72, 720, 72, 520), coordinates)

    def test_raw_coordinates_start_at_the_visible_box_origin(self):
        for label, boxes in OFFSET_BOXES.items():
            with self.subTest(label=label):
                pdf = write_takeoff_pdf(
                    self.directory / f"{label}.pdf",
                    lines=[(150, 600, 350, 600)],
                    texts=[(150, 500, 12, "GRID")],
                    page_boxes=boxes,
                )
                segments = self.source.get_vector_segments(str(pdf), 0)
                self.assertEqual(
                    [
                        tuple(round(v) for v in (s.x1, s.y1, s.x2, s.y2))
                        for s in segments
                    ],
                    [(50, 500, 250, 500)],
                )
                run = self.source.get_text_runs(str(pdf), 0)[0]
                self.assertAlmostEqual(run.left, 50.0, delta=2.0)
                self.assertAlmostEqual(run.bottom, 400.0, delta=4.0)
                self.assertTrue(0.0 < run.top - run.bottom < _MAX_RUN_HEIGHT)
                self.assertTrue(0.0 < run.right - run.left < _MAX_RUN_WIDTH)

    def test_each_axis_is_shifted_by_its_own_visible_box_origin(self):
        texts = [(150, 500, 12, "GRID")]
        cropped = write_takeoff_pdf(
            self.directory / "cropped.pdf",
            lines=[(150, 600, 350, 620)],
            texts=texts,
            page_boxes="/MediaBox [0 0 612 792] /CropBox [100 40 512 692]",
        )
        plain = write_takeoff_pdf(self.directory / "plain.pdf", texts=texts)
        path = str(cropped)
        line = [(50.0, 560.0, 250.0, 580.0)]
        for label, box, expected in (
            ("whole page", None, line),
            ("around the start", (40.0, 550.0, 60.0, 565.0), line),
            ("below the line", (100.0, 500.0, 120.0, 520.0), []),
            ("right of the line", (260.0, 550.0, 300.0, 590.0), []),
        ):
            with self.subTest(label=label):
                segments = self.source.get_path_segments(path, 0, box).segments
                self.assertEqual([(s.x1, s.y1, s.x2, s.y2) for s in segments], expected)
        (shifted,) = self.source.get_text_runs(path, 0)
        (raw,) = self.source.get_text_runs(str(plain), 0)
        self.assertEqual(shifted.text, "GRID")
        for edge, offset in (
            ("left", 100.0),
            ("top", 40.0),
            ("right", 100.0),
            ("bottom", 40.0),
        ):
            with self.subTest(edge=edge):
                self.assertAlmostEqual(
                    getattr(shifted, edge), getattr(raw, edge) - offset, places=3
                )

    def test_every_read_uses_the_requested_page(self):
        pdf = _write_two_page_pdf(
            self.directory / "two.pdf",
            (
                "/MediaBox [0 0 612 792]",
                "10 10 m 50 10 l S BT /F1 12 Tf 100 700 Td (FIRST) Tj ET",
            ),
            (
                "/MediaBox [0 0 400 300] /CropBox [20 10 400 300]",
                "1 0 0 rg 20 200 100 100 re f BT /F1 12 Tf 100 100 Td (SECOND) Tj ET",
            ),
        )
        path = str(pdf)
        for page_index, size, text, left, corner, count in (
            (0, (612.0, 792.0), "FIRST", 100.0, (10.0, 10.0), 1),
            (1, (380.0, 290.0), "SECOND", 80.0, (0.0, 190.0), 4),
        ):
            with self.subTest(page_index=page_index):
                info = self.source.get_page_info(path, page_index)
                self.assertEqual(
                    (info.effective_width_pts, info.effective_height_pts), size
                )
                (run,) = self.source.get_text_runs(path, page_index)
                self.assertEqual(run.text, text)
                self.assertAlmostEqual(run.left, left, delta=2.0)
                segments = self.source.get_vector_segments(path, page_index)
                self.assertEqual(len(segments), count)
                self.assertEqual(min((s.x1, s.y1) for s in segments), corner)
        for label, box, count in (
            ("on the bottom edge", (90.0, 185.0, 95.0, 195.0), 1),
            ("right of the rectangle", (105.0, 200.0, 115.0, 210.0), 0),
        ):
            with self.subTest(label=label):
                boxed = self.source.get_path_segments(path, 1, box).segments
                self.assertEqual(len(boxed), count)
        image = self.source.render_frame(path, 1, 1.0, (0.0, 0.0, 50.0, 50.0))
        self.assertEqual(QColor(image.pixel(25, 25)).name(), _RED_PIXEL)

    def test_a_page_the_pdf_does_not_have_is_an_error_and_never_another_page(self):
        path = str(
            _write_two_page_pdf(
                self.directory / "two.pdf",
                ("/MediaBox [0 0 612 792]", "10 10 m 50 10 l S"),
                (
                    "/MediaBox [0 0 400 300]",
                    "20 20 m 60 20 l S BT /F1 12 Tf 100 100 Td (LAST) Tj ET",
                ),
            )
        )
        frame = (0.0, 0.0, 50.0, 50.0)
        for page_index in (2, 99, -1):
            with self.subTest(page_index=page_index):
                self.assertEqual(
                    self.source.get_page_info(path, page_index),
                    PdfPageInfoDto(status="page_not_found"),
                )
                self.assertEqual(self.source.get_text_runs(path, page_index), [])
                self.assertEqual(
                    self.source.get_path_segments(path, page_index),
                    PdfVectorSegmentsDto(),
                )
                self.assertIsNone(
                    self.source.render_frame(path, page_index, 1.0, frame)
                )
        self.assertEqual(self.source.get_page_info(path, 1).status, "ok")
        self.assertIsNotNone(self.source.render_frame(path, 1, 1.0, frame))

    def test_a_page_count_that_cannot_be_read_is_unavailable_until_it_can(self):
        path = str(
            _write_two_page_pdf(
                self.directory / "two.pdf",
                ("/MediaBox [0 0 612 792]", "10 10 m 50 10 l S"),
                (
                    "/MediaBox [0 0 400 300]",
                    "20 20 m 60 20 l S BT /F1 12 Tf 100 100 Td (LAST) Tj ET",
                ),
            )
        )
        frame = (0.0, 0.0, 50.0, 50.0)
        with patch.object(PageRenderer, "_ensure_pdf_open_locked", return_value=None):
            for page_index in (0, 1, 5):
                with self.subTest(page_index=page_index):
                    self.assertEqual(
                        self.source.get_page_info(path, page_index).status,
                        "unavailable",
                    )
                    self.assertEqual(self.source.get_text_runs(path, page_index), [])
                    self.assertIsNone(
                        self.source.render_frame(path, page_index, 1.0, frame)
                    )
        self.assertEqual(self.source.get_page_info(path, 1).status, "ok")
        self.assertEqual(self.source.get_text_runs(path, 1)[0].text, "LAST")
        self.assertIsNotNone(self.source.render_frame(path, 1, 1.0, frame))
        self.assertEqual(self.source.get_page_info(path, 5).status, "page_not_found")

    def test_one_failed_open_does_not_hide_a_page(self):
        path = str(
            _write_two_page_pdf(
                self.directory / "two.pdf",
                ("/MediaBox [0 0 612 792]", "10 10 m 50 10 l S"),
                ("/MediaBox [0 0 400 300]", "20 20 m 60 20 l S"),
            )
        )
        real_open = PageRenderer._ensure_pdf_open_locked
        opens = []

        def flaky_open(renderer, file_path):
            opens.append(file_path)
            return None if len(opens) == 1 else real_open(renderer, file_path)

        with patch.object(PageRenderer, "_ensure_pdf_open_locked", flaky_open):
            statuses = [self.source.get_page_info(path, 1).status for _ in range(3)]
        self.assertNotIn("page_not_found", statuses)
        self.assertEqual(statuses[1:], ["ok", "ok"])

    def test_a_pdf_without_pages_has_no_first_page(self):
        empty = self.directory / "empty.pdf"
        empty.write_bytes(_PDF_WITHOUT_PAGES)
        self.assertEqual(
            self.source.get_page_info(str(empty), 0),
            PdfPageInfoDto(status="page_not_found"),
        )
        self.assertEqual(self.source.get_text_runs(str(empty), 0), [])
        self.assertEqual(self.source.get_vector_segments(str(empty), 0), [])

    def test_a_box_is_read_unshifted_when_the_page_geometry_cannot_be_read(self):
        renderer = Mock()
        renderer.open.return_value = True
        renderer.extract_path_items.return_value = SimpleNamespace(
            items=[], truncated=False
        )
        source = PageCachePdfSource(
            self.cache,
            renderer_factory=lambda: renderer,
            geometry_reader_factory=Mock(side_effect=_no_geometry()),
        )
        with self.assertLogs(
            "ost_visualizer.presentation.visualization.pdf.pdf_visible_origin",
            "WARNING",
        ):
            source.get_path_segments(str(self.pdf), 0, (1.0, 2.0, 3.0, 4.0))
        self.assertEqual(
            renderer.extract_path_items.call_args.args[2], (1.0, 2.0, 3.0, 4.0)
        )

    def test_a_damaged_pdf_is_unavailable_on_every_page(self):
        damaged = self.directory / "damaged.pdf"
        damaged.write_bytes(b"not a pdf")
        for page_index in (0, 3):
            with self.subTest(page_index=page_index):
                self.assertEqual(
                    self.source.get_page_info(str(damaged), page_index).status,
                    "unavailable",
                )

    def test_segments_read_without_the_page_geometry_are_not_kept(self):
        pdf = str(
            write_takeoff_pdf(
                self.directory / "cropped.pdf",
                lines=[(150, 600, 350, 600)],
                page_boxes=OFFSET_BOXES["crop box offset"],
            )
        )
        around = (40.0, 490.0, 260.0, 510.0)
        for label, box, failing_reads in (
            ("whole page", None, (1,)),
            ("box lookup", around, (1,)),
            ("shift after a box", around, (2,)),
        ):
            with self.subTest(label=label):
                reads = []

                def reader(reads=reads, failing_reads=failing_reads):
                    reads.append(1)
                    if len(reads) in failing_reads:
                        raise _no_geometry()
                    return ai_takeoff_pdf_source.ost_pdf_writer.PDFWriter()

                source = PageCachePdfSource(self.cache, geometry_reader_factory=reader)
                with self.assertLogs(
                    "ost_visualizer.presentation.visualization.pdf.pdf_visible_origin",
                    "WARNING",
                ):
                    source.get_path_segments(pdf, 0, box)
                self.assertEqual(len(source._paths), 0)
                (segment,) = source.get_path_segments(pdf, 0, box).segments
                self.assertEqual((segment.x1, segment.y1), (50.0, 500.0))
                self.assertEqual(len(source._paths), 1)

    def test_path_segments_carry_widths_dashes_colors_ids_and_groups(self):
        pdf = write_content_pdf(
            self.directory / "styled.pdf",
            "2 0 0 2 0 0 cm 0.75 w [3 1] 0 d 1 0 0 RG 10 10 m 50 10 l S "
            "[] 0 d 0 0 1 rg 60 60 10 10 re f",
            page_boxes="/MediaBox [0 0 612 792] /CropBox [5 5 607 787]",
        )
        result = self.source.get_path_segments(str(pdf), 0)
        self.assertFalse(result.truncated)
        dashed = result.segments[0]
        self.assertEqual(
            (dashed.x1, dashed.y1, dashed.x2, dashed.y2), (15.0, 15.0, 95.0, 15.0)
        )
        self.assertEqual(dashed.segment_id, "o0s0")
        self.assertEqual(dashed.group, "0:0")
        self.assertAlmostEqual(dashed.style.width_pts, 1.5, places=5)
        self.assertEqual(tuple(round(v, 5) for v in dashed.style.dash_pts), (6.0, 2.0))
        self.assertEqual(dashed.style.stroke_rgba, 0xFF0000FF)
        self.assertTrue(dashed.style.stroked)
        self.assertFalse(dashed.style.filled)
        self.assertFalse(dashed.closed)
        fills = result.segments[1:]
        self.assertEqual(
            [s.segment_id for s in fills], ["o1s0", "o1s1", "o1s2", "o1s3"]
        )
        self.assertTrue(all(s.closed and s.group == "1:0" for s in fills))
        self.assertTrue(all(s.style.filled and not s.style.stroked for s in fills))
        self.assertEqual(fills[0].style.fill_rgba, 0x0000FFFF)
        self.assertIs(fills[0].style, fills[1].style)

    def test_paths_that_differ_in_one_property_keep_their_own_style(self):
        pdf = write_content_pdf(
            self.directory / "styles.pdf",
            "1 w 1 0 0 RG 0 0 m 10 0 l S "
            "0 1 0 RG 0 10 m 10 10 l S "
            "2 w 0 20 m 10 20 l S "
            "[3 1] 0 d 0 30 m 10 30 l S "
            "[] 0 d 1 0 0 rg 0 40 5 5 re f "
            "0 0 1 rg 0 50 5 5 re f",
        )
        styles = {
            s.group: s.style
            for s in self.source.get_path_segments(str(pdf), 0).segments
        }
        self.assertEqual(
            [
                (style.stroke_rgba, style.width_pts, style.dash_pts)
                for style in (styles[f"{path}:0"] for path in range(4))
            ],
            [
                (_RED, 1.0, ()),
                (_GREEN, 1.0, ()),
                (_GREEN, 2.0, ()),
                (_GREEN, 2.0, (3.0, 1.0)),
            ],
        )
        self.assertEqual(
            [styles[f"{path}:0"].fill_rgba for path in (4, 5)], [_RED, _BLUE]
        )

    def test_paths_painted_differently_in_the_same_colors_keep_their_own_style(self):
        pdf = write_content_pdf(
            self.directory / "painted.pdf",
            "1 w 1 0 0 RG 0 0 1 rg "
            "0 0 5 5 re S 0 10 5 5 re B 0 20 5 5 re f 0 30 5 5 re S",
        )
        painted = {
            s.group: (s.style.stroked, s.style.filled)
            for s in self.source.get_path_segments(str(pdf), 0).segments
        }
        self.assertEqual(
            painted,
            {
                "0:0": (True, False),
                "1:0": (True, True),
                "2:0": (False, True),
                "3:0": (True, False),
            },
        )

    def test_segments_tell_curves_from_lines_and_closed_paths_from_open_ones(self):
        for label, content, curve, closed in (
            ("open line", "10 10 m 50 10 l S", False, False),
            ("closed lines", "10 10 m 50 10 l 50 50 l h S", False, True),
            ("open curve", "10 10 m 10 50 50 50 50 10 c S", True, False),
            ("closed curve", "10 10 m 10 50 50 50 10 10 c h S", True, True),
        ):
            with self.subTest(label=label):
                pdf = write_content_pdf(self.directory / f"{label}.pdf", content)
                segments = self.source.get_path_segments(str(pdf), 0).segments
                self.assertEqual(
                    {(s.curve, s.closed) for s in segments}, {(curve, closed)}
                )

    def test_each_subpath_of_a_path_is_its_own_group(self):
        pdf = write_content_pdf(
            self.directory / "subpaths.pdf", "0 60 m 10 60 l 0 70 m 10 70 l S"
        )
        segments = self.source.get_path_segments(str(pdf), 0).segments
        self.assertEqual(
            [(s.y1, s.group) for s in segments], [(60.0, "0:0"), (70.0, "0:1")]
        )

    def test_path_segments_include_curves_and_form_xobjects(self):
        pdf = write_content_pdf(
            self.directory / "forms.pdf",
            "q 1 0 0 1 100 100 cm /X1 Do Q 10 10 m 10 50 50 50 50 10 c S",
            forms=(("X1", "1 0 0 1 0 0", "0 0 m 20 0 l S"),),
        )
        segments = self.source.get_path_segments(str(pdf), 0).segments
        self.assertEqual(segments[0].segment_id, "o0.0s0")
        self.assertEqual((segments[0].x1, segments[0].x2), (100.0, 120.0))
        curve = segments[1:]
        self.assertGreater(len(curve), 2)
        self.assertTrue(all(s.curve for s in curve))
        self.assertEqual((curve[0].x1, curve[-1].x2), (10.0, 50.0))
        self.assertEqual(
            [s.segment_id for s in self.source.get_vector_segments(str(pdf), 0)],
            [s.segment_id for s in segments],
        )

    def test_path_extraction_is_capped_and_reports_truncation(self):
        self.assertEqual(MAX_PAGE_PATH_ITEMS, 250000)
        with patch.object(ai_takeoff_pdf_source, "MAX_PAGE_PATH_ITEMS", 1):
            result = PageCachePdfSource(self.cache).get_path_segments(str(self.pdf), 0)
        self.assertTrue(result.truncated)
        self.assertEqual(len(result.segments), 1)
        self.assertFalse(self.source.get_path_segments(str(self.pdf), 0).truncated)

    def test_path_segments_are_cached_until_the_file_changes_or_is_released(self):
        calls = []
        source = PageCachePdfSource(
            self.cache, renderer_factory=lambda: _RecordingRenderer(calls)
        )
        first = source.get_path_segments(str(self.pdf), 0)
        self.assertIs(source.get_path_segments(str(self.pdf), 0), first)
        self.assertEqual(calls, ["open", "extract", "close"])
        source.get_path_segments(str(self.pdf), 1)
        self.assertEqual(calls.count("open"), 2)
        self.assertIs(source.get_path_segments(str(self.pdf), 0), first)
        self.assertEqual(calls.count("open"), 2)
        stamp = self.pdf.stat().st_mtime_ns + 5_000_000_000
        os.utime(self.pdf, ns=(stamp, stamp))
        source.get_path_segments(str(self.pdf), 0)
        self.assertEqual(calls.count("open"), 3)
        source.release()
        source.get_path_segments(str(self.pdf), 0)
        self.assertEqual(calls.count("open"), 4)

    def test_cached_segments_belong_to_one_file_and_one_file_size(self):
        first = write_content_pdf(self.directory / "one.pdf", "10 10 m 50 10 l S")
        second = write_content_pdf(self.directory / "two.pdf", "20 10 m 50 10 l S")
        stamp = first.stat().st_mtime_ns
        os.utime(second, ns=(stamp, stamp))
        self.assertEqual(first.stat().st_size, second.stat().st_size)

        def start(pdf):
            return self.source.get_vector_segments(str(pdf), 0)[0].x1

        self.assertEqual((start(first), start(second)), (10.0, 20.0))
        write_content_pdf(first, "100 10 m 50 10 l S")
        os.utime(first, ns=(stamp, stamp))
        self.assertEqual(start(first), 100.0)

    def test_a_page_without_linework_is_cached(self):
        pdf = write_content_pdf(self.directory / "empty.pdf", "")
        first = self.source.get_path_segments(str(pdf), 0)
        self.assertEqual(first.segments, ())
        self.assertIs(self.source.get_path_segments(str(pdf), 0), first)

    def test_open_extract_and_close_each_run_under_the_pdfium_lock(self):
        held = []
        source = PageCachePdfSource(
            self.cache, renderer_factory=lambda: _LockRecordingRenderer([], held)
        )
        self.assertEqual(len(source.get_path_segments(str(self.pdf), 0).segments), 2)
        self.assertEqual(held, [("open", True), ("extract", True), ("close", True)])

    def test_the_path_cache_is_only_touched_under_its_lock(self):
        paths = _LockRecordingPaths(self.source._paths_lock)
        self.source._paths = paths
        path = str(self.pdf)
        boxes = [(0.0, 0.0, 10.0 + step, 10.0) for step in range(PATH_CACHE_PAGES)]

        def fill_past_the_limit():
            for box in boxes:
                self.source.get_path_segments(path, 0, box)

        for label, action in (
            ("first read", lambda: self.source.get_path_segments(path, 0)),
            ("cached read", lambda: self.source.get_path_segments(path, 0)),
            ("eviction", fill_past_the_limit),
            ("release", self.source.release),
        ):
            with self.subTest(label=label):
                paths.held.clear()
                action()
                self.assertEqual(set(paths.held), {True})

    def test_a_box_extracts_only_the_pieces_inside_it(self):
        pdf = write_content_pdf(
            self.directory / "boxed.pdf",
            "10 10 m 50 10 l S 300 300 m 340 300 l S",
            page_boxes="/MediaBox [0 0 612 792] /CropBox [5 5 607 787]",
        )
        boxed = self.source.get_path_segments(str(pdf), 0, (280.0, 280.0, 350.0, 310.0))
        self.assertEqual([(s.x1, s.x2) for s in boxed.segments], [(295.0, 335.0)])
        self.assertFalse(boxed.truncated)
        beyond = self.source.get_path_segments(
            str(pdf), 0, (336.0, 290.0, 400.0, 300.0)
        )
        self.assertEqual(list(beyond.segments), [])
        self.assertEqual(len(self.source.get_path_segments(str(pdf), 0).segments), 2)
        with patch.object(ai_takeoff_pdf_source, "MAX_PAGE_PATH_ITEMS", 1):
            source = PageCachePdfSource(self.cache)
            self.assertTrue(source.get_path_segments(str(pdf), 0).truncated)
            self.assertFalse(
                source.get_path_segments(
                    str(pdf), 0, (280.0, 280.0, 350.0, 310.0)
                ).truncated
            )

    def test_failed_extractions_are_not_cached(self):
        calls = []
        source = PageCachePdfSource(
            self.cache,
            renderer_factory=lambda: _RecordingRenderer(calls, open_result=False),
        )
        self.assertEqual(source.get_path_segments(str(self.pdf), 0).segments, ())
        self.assertEqual(source.get_path_segments(str(self.pdf), 0).segments, ())
        self.assertEqual(calls, ["open", "open"])

    def test_a_large_page_extracts_quickly(self):
        lines = "\n".join(
            f"{x} {y} m {x + 3} {y} l S"
            for x in range(0, 600, 4)
            for y in range(0, 780, 4)
        )
        pdf = write_content_pdf(self.directory / "dense.pdf", lines)
        started = time.perf_counter()
        result = self.source.get_path_segments(str(pdf), 0)
        self.assertEqual(len(result.segments), 150 * 195)
        self.assertLess(time.perf_counter() - started, 10.0)

    def test_release_closes_cached_pdfs_so_the_file_can_be_removed(self):
        self.source.get_text_runs(str(self.pdf), 0)
        self.source.release()
        self.pdf.unlink()
        self.assertFalse(self.pdf.exists())

    def test_missing_pdfs_give_no_runs_or_segments(self):
        missing = str(self.directory / "missing.pdf")
        self.assertEqual(self.source.get_text_runs(missing, 0), [])
        self.assertEqual(self.source.get_vector_segments(missing, 0), [])

    def test_a_pdf_that_disappears_after_the_status_check_gives_no_segments(self):
        def stat_then_vanish(path):
            found = os.stat(path)
            os.unlink(path)
            return found

        for label, box in (("page", None), ("box", (0.0, 0.0, 100.0, 100.0))):
            with self.subTest(label=label):
                pdf = write_content_pdf(
                    self.directory / f"{label}.pdf", "10 10 m 50 10 l S"
                )
                with patch.object(path_probe, "_stat_file", stat_then_vanish):
                    result = self.source.get_path_segments(str(pdf), 0, box)
                self.assertFalse(pdf.exists())
                self.assertEqual(result, PdfVectorSegmentsDto())

    def test_a_pdf_whose_file_details_cannot_be_read_gives_no_segments(self):
        for error in (PermissionError("denied"), OSError("network name is gone")):
            with (
                self.subTest(error=type(error).__name__),
                patch.object(ai_takeoff_pdf_source.Path, "stat", side_effect=error),
            ):
                result = self.source.get_path_segments(str(self.pdf), 0)
                self.assertEqual(result, PdfVectorSegmentsDto())

    def test_a_pdf_saved_under_a_raster_suffix_is_never_read(self):
        disguised = self.directory / "S-101.tif"
        shutil.copyfile(self.pdf, disguised)
        cache = _RecordingPageCache()
        self.addCleanup(cache.clear)
        source = PageCachePdfSource(cache)
        self.assertEqual(source.get_text_runs(str(disguised), 0), [])
        self.assertEqual(source.get_vector_segments(str(disguised), 0), [])
        self.assertIsNone(
            source.render_frame(str(disguised), 0, 1.0, (0.0, 0.0, 100.0, 50.0))
        )
        self.assertEqual(cache.requests, [])

    def test_page_info_reports_media_size_and_intrinsic_rotation(self):
        pdf = write_takeoff_pdf(
            self.directory / "rotated.pdf",
            page_boxes=OFFSET_BOXES["rotated crop box offset"],
        )
        info = self.source.get_page_info(str(pdf), 0)
        self.assertEqual(info.status, "ok")
        self.assertEqual(
            (info.effective_width_pts, info.effective_height_pts), (592.0, 412.0)
        )
        self.assertEqual((info.media_width_pts, info.media_height_pts), (592.0, 412.0))
        self.assertEqual((info.crop_width_pts, info.crop_height_pts), (412.0, 592.0))
        self.assertEqual(info.intrinsic_rotation, 90)

    def test_page_info_accepts_sub_point_pages_and_rejects_unreadable_ones(self):
        tiny = write_takeoff_pdf(
            self.directory / "tiny.pdf", page_boxes="/MediaBox [0 0 0.5 0.5]"
        )
        info = self.source.get_page_info(str(tiny), 0)
        self.assertEqual(info.status, "ok")
        self.assertEqual((info.effective_width_pts, info.media_height_pts), (0.5, 0.5))
        corrupt = self.directory / "corrupt.pdf"
        corrupt.write_bytes(b"not a pdf at all")
        self.assertEqual(
            self.source.get_page_info(str(corrupt), 0).status, "unavailable"
        )

    def test_page_info_with_partial_metadata(self):
        cases = {
            "no width": ({"pdf_height": 792.0}, "unavailable"),
            "no height": ({"pdf_width": 612.0}, "unavailable"),
            "only the page size": ({"pdf_width": 612.0, "pdf_height": 792.0}, "ok"),
        }
        for label, (info, status) in cases.items():
            with self.subTest(label=label):
                source = PageCachePdfSource(_PartialInfoPageCache(info))
                result = source.get_page_info(str(self.pdf), 0)
                self.assertEqual(result.status, status)
                if status == "ok":
                    self.assertEqual(
                        (
                            result.media_width_pts,
                            result.media_height_pts,
                            result.crop_width_pts,
                            result.crop_height_pts,
                            result.intrinsic_rotation,
                        ),
                        (0.0, 0.0, 0.0, 0.0, 0),
                    )

    def test_vector_extraction_closes_the_renderer_it_opened(self):
        calls = []
        source = PageCachePdfSource(
            self.cache, renderer_factory=lambda: _RecordingRenderer(calls)
        )
        self.assertEqual(len(source.get_vector_segments(str(self.pdf), 0)), 2)
        self.assertEqual(calls, ["open", "extract", "close"])

    def test_a_pdf_the_renderer_cannot_open_gives_no_segments(self):
        calls = []
        source = PageCachePdfSource(
            self.cache,
            renderer_factory=lambda: _RecordingRenderer(calls, open_result=False),
        )
        self.assertEqual(source.get_vector_segments(str(self.pdf), 0), [])
        self.assertEqual(calls, ["open"])

    def test_a_renderer_failure_is_logged_and_gives_no_segments(self):
        calls = []
        source = PageCachePdfSource(
            self.cache,
            renderer_factory=lambda: _RecordingRenderer(
                calls, open_error=OSError("locked")
            ),
        )
        with self.assertLogs(
            "ost_visualizer.presentation.services.ai_takeoff_pdf_source", "WARNING"
        ) as logs:
            self.assertEqual(source.get_vector_segments(str(self.pdf), 0), [])
        self.assertEqual(
            logs.output,
            [
                (
                    "WARNING:ost_visualizer.presentation.services.ai_takeoff_pdf_source:"
                    "PDF vector extraction failed: OSError"
                )
            ],
        )
        self.assertEqual(calls, ["open"])

    def test_render_frame_returns_the_unrotated_cached_frame(self):
        image = self.source.render_frame(
            str(self.pdf), 0, 2.0, (72.0, 72.0, 100.0, 50.0)
        )
        self.assertEqual((image.width(), image.height()), (200, 100))
        cached = self.cache.get_frame(str(self.pdf), 0, 2.0, 72.0, 72.0, 100.0, 50.0, 0)
        self.assertIs(cached, image)

    def test_render_frame_places_the_frame_by_left_then_top(self):
        pdf = write_takeoff_pdf(
            self.directory / "frame.pdf", rectangles=[(1, 0, 0, 200, 642, 100, 50)]
        )
        image = self.source.render_frame(str(pdf), 0, 1.0, (200.0, 100.0, 100.0, 50.0))
        self.assertEqual(
            {
                QColor(image.pixel(x, y)).name()
                for x, y in ((5, 5), (95, 5), (5, 45), (95, 45))
            },
            {_RED_PIXEL},
        )


class FileLookupTests(unittest.TestCase):
    def setUp(self):
        path_probe._inaccessible_reasons.clear()
        self.addCleanup(path_probe._inaccessible_reasons.clear)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.path = self.write("one.pdf")
        cache = PageCache()
        self.addCleanup(cache.clear)
        self.source = PageCachePdfSource(cache)

    def write(self, name):
        return str(write_content_pdf(self.directory / name, "10 10 m 50 10 l S"))

    def lookup_fails_with(self, winerror):
        return patch.object(
            path_probe, "_stat_file", side_effect=_windows_error(winerror)
        )

    def assert_nothing_is_read(self, status):
        self.assertEqual(
            self.source.get_page_info(self.path, 0), PdfPageInfoDto(status=status)
        )
        self.assertEqual(self.source.get_text_runs(self.path, 0), [])
        self.assertEqual(self.source.get_vector_segments(self.path, 0), [])
        self.assertEqual(
            self.source.get_path_segments(self.path, 0), PdfVectorSegmentsDto()
        )
        self.assertIsNone(
            self.source.render_frame(self.path, 0, 1.0, (0.0, 0.0, 100.0, 50.0))
        )

    def test_a_pdf_the_system_refuses_to_look_up_is_unavailable(self):
        for winerror in (5, 53, 59, 64, 67, 1326):
            with self.subTest(winerror=winerror):
                path_probe._inaccessible_reasons.clear()
                with (
                    self.lookup_fails_with(winerror),
                    self.assertLogs(_PROBE_LOGGER, "WARNING") as logs,
                ):
                    self.assert_nothing_is_read("unavailable")
                self.assertEqual(len(logs.records), 1)
                self.assertIn(f"WinError {winerror})", logs.records[0].getMessage())
        self.assertEqual(self.source.get_page_info(self.path, 0).status, "ok")
        self.assertEqual(len(self.source.get_vector_segments(self.path, 0)), 1)

    def test_a_pdf_that_is_not_there_is_missing_without_a_warning(self):
        for winerror in (2, 3):
            with (
                self.subTest(winerror=winerror),
                self.lookup_fails_with(winerror),
                self.assertNoLogs(_PROBE_LOGGER, "WARNING"),
            ):
                self.assert_nothing_is_read("missing")

    def test_each_unreachable_pdf_is_reported_once(self):
        paths = (self.path, self.write("two.pdf"))
        with (
            self.lookup_fails_with(5),
            self.assertLogs(_PROBE_LOGGER, "WARNING") as logs,
        ):
            for path in paths * 2:
                self.assertEqual(
                    self.source.get_page_info(path, 0).status, "unavailable"
                )
        self.assertEqual(len(logs.records), 2)
        for path, record in zip(paths, logs.records, strict=True):
            self.assertIn(path, record.getMessage())


class PathCacheEvictionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.pdf = write_content_pdf(
            Path(directory.name) / "boxed.pdf",
            "10 10 m 50 10 l S 300 300 m 340 300 l S",
            page_boxes="/MediaBox [0 0 612 792] /CropBox [5 5 607 787]",
        )
        self.cache = PageCache()
        self.addCleanup(self.cache.clear)

    def test_only_the_two_most_recently_used_extractions_are_kept(self):
        self.assertEqual(PATH_CACHE_PAGES, 2)
        calls = []
        source = PageCachePdfSource(
            self.cache, renderer_factory=lambda: _RecordingRenderer(calls)
        )
        path = str(self.pdf)
        box_a, box_b, box_c = (
            (0.0, 0.0, 100.0, 100.0),
            (1.0, 1.0, 101.0, 101.0),
            (
                2.0,
                2.0,
                102.0,
                102.0,
            ),
        )
        first_a = source.get_path_segments(path, 0, box_a)
        source.get_path_segments(path, 0, box_b)
        self.assertEqual(calls.count("open"), 2)
        # Reading A again makes it the most recently used entry.
        self.assertIs(source.get_path_segments(path, 0, box_a), first_a)
        self.assertEqual(calls.count("open"), 2)
        # C pushes out B, the least recently used one, and C itself is kept.
        third = source.get_path_segments(path, 0, box_c)
        self.assertEqual(calls.count("open"), 3)
        self.assertIs(source.get_path_segments(path, 0, box_c), third)
        self.assertIs(source.get_path_segments(path, 0, box_a), first_a)
        self.assertEqual(calls.count("open"), 3)
        source.get_path_segments(path, 0, box_b)
        self.assertEqual(calls.count("open"), 4)


class PathBoxEdgeTests(unittest.TestCase):
    def test_each_edge_of_the_box_is_shifted_by_the_visible_box_origin(self):
        with tempfile.TemporaryDirectory() as directory:
            pdf = write_content_pdf(
                Path(directory) / "boxed.pdf",
                "10 10 m 50 10 l S 300 300 m 340 300 l S",
                page_boxes="/MediaBox [0 0 612 792] /CropBox [5 5 607 787]",
            )
            cache = PageCache()
            self.addCleanup(cache.clear)
            source = PageCachePdfSource(cache)

            def found(box):
                result = source.get_path_segments(str(pdf), 0, box)
                return [(s.x1, s.y1, s.x2, s.y2) for s in result.segments]

            hit = [(295.0, 295.0, 335.0, 295.0)]
            self.assertEqual(found((334.0, 290.0, 400.0, 300.0)), hit)
            self.assertEqual(found((336.0, 290.0, 400.0, 300.0)), [])
            self.assertEqual(found((290.0, 294.0, 340.0, 310.0)), hit)
            self.assertEqual(found((290.0, 296.0, 340.0, 310.0)), [])
            self.assertEqual(found((290.0, 290.0, 296.0, 300.0)), hit)
            self.assertEqual(found((290.0, 290.0, 294.0, 300.0)), [])
            self.assertEqual(found((290.0, 290.0, 340.0, 296.0)), hit)
            self.assertEqual(found((290.0, 290.0, 340.0, 294.0)), [])


class FractionalCoordinateTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = str(
            write_content_pdf(
                Path(directory.name) / "fractional.pdf",
                "[1.5 0.5] 0 d 10.75 20.5 m 50.25 20.75 l S "
                "[] 0 d 300.5 300.75 m 340.5 300.75 l S "
                "BT /F1 12 Tf 100.3 200.7 Td (GRID) Tj ET",
                page_boxes="/MediaBox [0 0 612 792] /CropBox [5.25 5.5 607 787]",
            )
        )
        self.cache = PageCache()
        self.addCleanup(self.cache.clear)
        self.source = PageCachePdfSource(self.cache)

    def test_page_sizes_keep_their_fractions(self):
        info = self.source.get_page_info(self.path, 0)
        for name, expected in (
            ("effective_width_pts", 601.75),
            ("effective_height_pts", 781.5),
            ("media_width_pts", 601.75),
            ("media_height_pts", 781.5),
            ("crop_width_pts", 601.75),
            ("crop_height_pts", 781.5),
        ):
            with self.subTest(name=name):
                self.assertEqual(getattr(info, name), expected)

    def test_lines_and_dashes_keep_their_fractions(self):
        dashed, solid = self.source.get_path_segments(self.path, 0).segments
        self.assertEqual(
            [(s.x1, s.y1, s.x2, s.y2) for s in (dashed, solid)],
            [(5.5, 15.0, 45.0, 15.25), (295.25, 295.25, 335.25, 295.25)],
        )
        self.assertEqual(dashed.style.dash_pts, (1.5, 0.5))

    def test_text_edges_keep_their_fractions(self):
        (native,) = self.cache.get_text_runs(self.path, 0)
        (run,) = self.source.get_text_runs(self.path, 0)
        for edge, origin in (
            ("left", 5.25),
            ("top", 5.5),
            ("right", 5.25),
            ("bottom", 5.5),
        ):
            with self.subTest(edge=edge):
                value = getattr(native, edge)
                self.assertNotAlmostEqual(value, int(value), places=2)
                self.assertAlmostEqual(getattr(run, edge), value - origin, places=6)

    def test_a_box_edge_decides_by_less_than_one_point(self):
        for label, box, count in (
            ("left edge before the end", (335.0, 290.0, 400.0, 300.0), 1),
            ("left edge past the end", (335.5, 290.0, 400.0, 300.0), 0),
            ("bottom edge below the line", (290.0, 295.0, 340.0, 310.0), 1),
            ("bottom edge above the line", (290.0, 295.5, 340.0, 310.0), 0),
            ("right edge past the start", (290.0, 290.0, 295.5, 300.0), 1),
            ("right edge before the start", (290.0, 290.0, 295.0, 300.0), 0),
            ("top edge above the line", (290.0, 290.0, 340.0, 295.5), 1),
            ("top edge below the line", (290.0, 290.0, 340.0, 295.0), 0),
        ):
            with self.subTest(label=label):
                segments = self.source.get_path_segments(self.path, 0, box).segments
                self.assertEqual(len(segments), count)


class _FailingExtractRenderer(_RecordingRenderer):
    def __init__(self, calls, error):
        super().__init__(calls)
        self._error = error

    def extract_path_items(self, page_index, max_items, box=None):
        self._calls.append("extract")
        raise self._error


class ExtractionFailureCleanupTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.pdf = write_content_pdf(
            Path(directory.name) / "one.pdf", "10 10 m 50 10 l S"
        )
        self.cache = PageCache()
        self.addCleanup(self.cache.clear)

    def test_an_extraction_that_fails_after_opening_still_closes_the_renderer(self):
        for error in (
            OSError("io"),
            RuntimeError("rt"),
            TypeError("ty"),
            ValueError("va"),
        ):
            with self.subTest(error=type(error).__name__):
                calls = []
                source = PageCachePdfSource(
                    self.cache,
                    renderer_factory=lambda *, calls=calls, error=error: (
                        _FailingExtractRenderer(calls, error)
                    ),
                )
                with self.assertLogs(
                    "ost_visualizer.presentation.services.ai_takeoff_pdf_source",
                    "WARNING",
                ) as logs:
                    result = source.get_path_segments(str(self.pdf), 0)
                self.assertEqual(result.segments, ())
                self.assertFalse(result.truncated)
                self.assertEqual(calls, ["open", "extract", "close"])
                self.assertEqual(
                    logs.output,
                    [
                        "WARNING:ost_visualizer.presentation.services."
                        "ai_takeoff_pdf_source:PDF vector extraction failed: "
                        + type(error).__name__
                    ],
                )
                self.assertTrue(pdfium_lock.acquire(blocking=False))
                pdfium_lock.release()

    def test_an_unexpected_error_propagates_but_releases_the_renderer_and_lock(self):
        calls = []
        source = PageCachePdfSource(
            self.cache,
            renderer_factory=lambda: _FailingExtractRenderer(calls, KeyError("boom")),
        )
        with self.assertRaises(KeyError):
            source.get_path_segments(str(self.pdf), 0)
        self.assertEqual(calls, ["open", "extract", "close"])
        self.assertTrue(pdfium_lock.acquire(blocking=False))
        pdfium_lock.release()

    def test_a_failed_extraction_is_not_cached(self):
        calls = []
        source = PageCachePdfSource(
            self.cache,
            renderer_factory=lambda: _FailingExtractRenderer(calls, OSError("io")),
        )
        with self.assertLogs(
            "ost_visualizer.presentation.services.ai_takeoff_pdf_source", "WARNING"
        ):
            source.get_path_segments(str(self.pdf), 0)
            source.get_path_segments(str(self.pdf), 0)
        self.assertEqual(calls.count("open"), 2)


class VisibleOriginFallbackTests(unittest.TestCase):
    def test_an_unreadable_page_geometry_leaves_coordinates_unshifted(self):
        with tempfile.TemporaryDirectory() as directory:
            pdf = write_content_pdf(
                Path(directory) / "offset.pdf",
                "300 300 m 340 300 l S",
                page_boxes="/MediaBox [0 0 612 792] /CropBox [5 5 607 787]",
            )
            cache = PageCache()
            self.addCleanup(cache.clear)

            def broken_reader():
                raise _no_geometry()

            shifted = PageCachePdfSource(cache).get_path_segments(str(pdf), 0).segments
            self.assertEqual((shifted[0].x1, shifted[0].y1), (295.0, 295.0))
            with self.assertLogs(
                "ost_visualizer.presentation.visualization.pdf.pdf_visible_origin",
                "WARNING",
            ):
                raw = (
                    PageCachePdfSource(cache, geometry_reader_factory=broken_reader)
                    .get_path_segments(str(pdf), 0)
                    .segments
                )
            self.assertEqual((raw[0].x1, raw[0].y1, raw[0].x2), (300.0, 300.0, 340.0))

    def test_an_unreadable_page_geometry_leaves_text_unshifted(self):
        cache = Mock()
        cache.get_page_count.return_value = 1
        cache.get_text_runs.return_value = [
            SimpleNamespace(text="A", left=10.0, top=40.0, right=20.0, bottom=30.0)
        ]
        with tempfile.TemporaryDirectory() as directory:
            pdf = write_content_pdf(Path(directory) / "page.pdf", "")
            source = PageCachePdfSource(
                cache, geometry_reader_factory=Mock(side_effect=_no_geometry())
            )
            with self.assertLogs(
                "ost_visualizer.presentation.visualization.pdf.pdf_visible_origin",
                "WARNING",
            ):
                (run,) = source.get_text_runs(str(pdf), 0)
        self.assertEqual(
            (run.left, run.top, run.right, run.bottom), (10.0, 40.0, 20.0, 30.0)
        )


if __name__ == "__main__":
    unittest.main()
