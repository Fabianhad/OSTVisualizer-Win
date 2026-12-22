import math
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from ost_visualizer.presentation.visualization.exporters import ost_pdf_writer
from ost_visualizer.presentation.visualization.pdf import ost_pdf
from tests.helpers import skips
from tests.helpers.child_environment import isolated_child_environment
from tests.integration.rendering.pdf_geometry_support import (
    _write_pdf as _pdf_geometry_support__write_pdf,
)
from tests.paths import REPO_ROOT


def _write_objects(path: Path, bodies) -> Path:
    data = b"%PDF-1.4\n"
    offsets = []
    for number, body in enumerate(bodies, start=1):
        offsets.append(len(data))
        data += f"{number} 0 obj\n{body}\nendobj\n".encode("ascii")
    xref = len(data)
    size = len(offsets) + 1
    data += f"xref\n0 {size}\n0000000000 65535 f \n".encode("ascii")
    for offset in offsets:
        data += f"{offset:010d} 00000 n \n".encode("ascii")
    data += (
        f"trailer\n<< /Size {size} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
    ).encode("ascii")
    path.write_bytes(data)
    return path


def _write_labelled_pdf(path: Path, label_utf16: bytes) -> Path:
    bodies = (
        (
            "<< /Type /Catalog /Pages 2 0 R /PageLabels << /Nums [0 << /P "
            f"<FEFF{label_utf16.hex()}> >>] >> >>"
        ),
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 50] >>",
    )
    return _write_objects(path, bodies)


def _write_mapped_text_pdf(path: Path, first_utf16: bytes, second_utf16: bytes) -> Path:
    content = "BT /F1 12 Tf 10 10 Td (AB) Tj ET"
    unicode_map = (
        "/CIDInit /ProcSet findresource begin 12 dict begin begincmap "
        "/CMapName /X def 1 begincodespacerange <00> <FF> endcodespacerange "
        f"2 beginbfchar <41> <{first_utf16.hex()}> <42> <{second_utf16.hex()}> "
        "endbfchar endcmap end end"
    )
    bodies = (
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 50] /Contents 4 0 R "
            "/Resources << /Font << /F1 5 0 R >> >> >>"
        ),
        f"<< /Length {len(content)} >>\nstream\n{content}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /ToUnicode 6 0 R >>",
        f"<< /Length {len(unicode_map)} >>\nstream\n{unicode_map}\nendstream",
    )
    return _write_objects(path, bodies)


def _pixel(image, x, y):
    offset = y * image.stride + 4 * x
    return tuple(image.to_bytes()[offset : offset + 4])


class PdfRendererPageTests(unittest.TestCase):
    def setUp(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.directory = Path(temp_dir.name)
        path = self.directory / "corner.pdf"
        _pdf_geometry_support__write_pdf(
            path, 100.0, 50.0, content=b"1 0 0 rg 0 40 10 10 re f"
        )
        self.renderer = ost_pdf.PDFRenderer()
        self.assertTrue(self.renderer.open(str(path)))
        self.addCleanup(self.renderer.close)

    def test_page_labels_are_returned_as_unicode_text(self):
        for name, label_utf16, expected in (
            ("ascii", "A-101".encode("utf-16-be"), "A-101"),
            (
                "two bytes",
                "Planta s\u00f3tano".encode("utf-16-be"),
                "Planta s\u00f3tano",
            ),
            ("three bytes", "\u5e73\u9762 1".encode("utf-16-be"), "\u5e73\u9762 1"),
            (
                "surrogate pairs",
                "\U0001f600\U0010ffff 1".encode("utf-16-be"),
                "\U0001f600\U0010ffff 1",
            ),
            ("half a pair", b"\xd8\x3d\x00A", "?A"),
            ("half a pair at the end", b"\x00A\xd8\x3d", "A?"),
            ("second half alone", b"\xde\x00\x00A", "?A"),
            ("control character", b"\x00A\x00\x01\x00B", "A?B"),
        ):
            with self.subTest(name=name):
                path = _write_labelled_pdf(self.directory / "label.pdf", label_utf16)
                renderer = ost_pdf.PDFRenderer()
                self.assertTrue(renderer.open(str(path)))
                try:
                    self.assertEqual(renderer.page_label(0), expected)
                    self.assertEqual(renderer.page_info(0).page_label, expected)
                    self.assertEqual(renderer.page_label(1), "")
                    self.assertEqual(renderer.page_label(-1), "")
                finally:
                    renderer.close()
        self.assertEqual(self.renderer.page_label(0), "")

    def _text_run(self, first_utf16: bytes, second_utf16: bytes):
        path = _write_mapped_text_pdf(
            self.directory / "text.pdf", first_utf16, second_utf16
        )
        renderer = ost_pdf.PDFRenderer()
        self.assertTrue(renderer.open(str(path)))
        try:
            (run,) = renderer.extract_text_runs(0)
        finally:
            renderer.close()
        return run

    def test_text_runs_are_returned_as_unicode_text(self):
        def box(item):
            return (item.left, item.right, item.bottom, item.top)

        plain = self._text_run(b"\x00A", b"\x00B")
        first_box, second_box = (box(char) for char in plain.chars)
        self.assertLess(first_box[1], second_box[0])
        for name, first, second, expected in (
            ("ascii", b"\x00A", b"\x00B", ("A", "B")),
            ("accented", b"\x00\xe9", b"\x00B", ("\u00e9", "B")),
            ("three bytes", b"\x5e\x73", b"\x00B", ("\u5e73", "B")),
            ("last before the surrogates", b"\xd7\xff", b"\x00B", ("\ud7ff", "B")),
            ("first after the surrogates", b"\xe0\x00", b"\x00B", ("\ue000", "B")),
            ("emoji", b"\xd8\x3d\xde\x00", b"\x00B", ("\U0001f600", "B")),
            ("emoji at the end", b"\x00A", b"\xd8\x3d\xde\x00", ("A", "\U0001f600")),
            ("first pair", b"\xd8\x00\xdc\x00", b"\x00B", ("\U00010000", "B")),
            ("last pair", b"\xdb\xff\xdf\xff", b"\x00B", ("\U0010ffff", "B")),
            ("high half alone", b"\xd8\x3d", b"\x00B", ("?", "B")),
            ("high half at the end", b"\x00A", b"\xd8\x3d", ("A", "?")),
            ("low half alone", b"\xde\x00", b"\x00B", ("?", "B")),
            ("halves in the wrong order", b"\xde\x00", b"\xd8\x3d", ("?", "?")),
        ):
            with self.subTest(name=name):
                run = self._text_run(first, second)
                self.assertEqual(run.text, "".join(expected))
                self.assertEqual(tuple(char.text for char in run.chars), expected)
                self.assertEqual(
                    [box(char) for char in run.chars], [first_box, second_box]
                )
                self.assertEqual(box(run), box(plain))
        with self.subTest(name="pair split over two glyphs"):
            run = self._text_run(b"\xd8\x3d", b"\xde\x00")
            self.assertEqual(run.text, "\U0001f600")
            self.assertEqual([char.text for char in run.chars], ["\U0001f600"])
            self.assertEqual(box(run.chars[0]), box(plain))
            self.assertEqual(box(run), box(plain))

    def test_frames_outside_the_page_or_not_finite_are_refused(self):
        for frame in (
            (100.0, 0.0, 10.0, 10.0),
            (0.0, 50.0, 10.0, 10.0),
            (-20.0, 0.0, 10.0, 10.0),
            (0.0, -20.0, 10.0, 10.0),
            (0.0, 0.0, 0.0, 10.0),
            (0.0, 0.0, 10.0, -1.0),
            (math.inf, 0.0, 1.0, 1.0),
            (0.0, math.nan, 1.0, 1.0),
            (0.0, 0.0, 1.0, math.nan),
            (1e308, 0.0, 1e308, 1.0),
        ):
            with self.subTest(frame=frame):
                self.assertIsNone(self.renderer.render_page_frame(0, 1.0, *frame, 0))
        for scale in (0.0, -1.0, math.nan, 1e30):
            with self.subTest(scale=scale):
                self.assertIsNone(
                    self.renderer.render_page_frame(0, scale, 0.0, 0.0, 10.0, 10.0, 0)
                )
        clipped = self.renderer.render_page_frame(0, 1.5, 90.0, 45.5, 50.0, 50.0, 0)
        self.assertEqual((clipped.width, clipped.height, clipped.stride), (15, 7, 60))

    def test_a_page_index_outside_the_file_gives_empty_results(self):
        for index in (-1, 1):
            with self.subTest(index=index):
                self.assertIsNone(self.renderer.render_page(index, 1.0, 0))
                self.assertIsNone(
                    self.renderer.render_page_frame(index, 1.0, 0.0, 0.0, 10.0, 10.0, 0)
                )
                self.assertEqual(self.renderer.page_size(index), (0.0, 0.0))
                self.assertEqual(self.renderer.extract_path_segments(index), [])
                self.assertEqual(self.renderer.extract_text_runs(index), [])

    def test_rotations_outside_one_turn_are_normalized(self):
        red, white = (0, 0, 255, 255), (255, 255, 255, 255)
        for rotation, size, corner in (
            (0, (100, 50), (4, 4)),
            (90, (50, 100), (45, 4)),
            (180, (100, 50), (95, 45)),
            (270, (50, 100), (4, 95)),
            (-90, (50, 100), (4, 95)),
            (450, (50, 100), (45, 4)),
        ):
            with self.subTest(rotation=rotation):
                image = self.renderer.render_page(0, 1.0, rotation)
                self.assertEqual((image.width, image.height), size)
                x, y = corner
                opposite_x, opposite_y = size[0] - 1 - x, size[1] - 1 - y
                self.assertEqual(_pixel(image, x, y), red)
                self.assertEqual(_pixel(image, opposite_x, y), white)
                self.assertEqual(_pixel(image, x, opposite_y), white)

    def test_a_renderer_without_an_open_file_answers_with_nothing(self):
        renderer = ost_pdf.PDFRenderer()
        self.assertFalse(renderer.is_open())
        self.assertFalse(renderer.open(str(self.directory / "missing.pdf")))
        self.assertTrue(self.renderer.is_open())
        self.renderer.close()
        self.renderer.close()
        for name, closed in (("never opened", renderer), ("closed", self.renderer)):
            with self.subTest(name=name):
                self.assertFalse(closed.is_open())
                self.assertEqual(closed.page_count(), 0)
                self.assertEqual(closed.all_page_info(), [])
                self.assertEqual(closed.page_label(0), "")
                self.assertIsNone(closed.render_page(0, 1.0, 0))
                self.assertIsNone(
                    closed.render_page_frame(0, 1.0, 0.0, 0.0, 10.0, 10.0, 0)
                )

    def test_a_reset_cancel_token_lets_the_next_render_finish(self):
        token = ost_pdf.RenderCancelToken()
        token.cancel()
        self.assertTrue(token.is_cancelled())
        self.assertIsNone(self.renderer.render_page_cancellable(0, 1.0, 0, token))
        token.reset()
        self.assertFalse(token.is_cancelled())
        self.assertEqual(
            self.renderer.render_page_cancellable(0, 1.0, 0, token).to_bytes(),
            self.renderer.render_page(0, 1.0, 0).to_bytes(),
        )


class PdfRendererNativeValidationTests(unittest.TestCase):
    def setUp(self):
        source_path = REPO_ROOT / "cpp_extensions" / "src" / "pdf" / "pdf_renderer.cpp"
        binary_path = Path(ost_pdf.__file__)
        if source_path.stat().st_mtime > binary_path.stat().st_mtime:
            skips.skip_now(skips.NATIVE_BUILD_CURRENT)

    def _create_blank_pdf(self, directory: str) -> Path:
        pdf_path = Path(directory) / "blank.pdf"
        writer = ost_pdf_writer.PDFWriter()
        page = ost_pdf_writer.PageExportData()
        page.is_blank = True
        page.page_width = 72.0
        page.page_height = 72.0
        self.assertTrue(writer.merge_pages_with_annotations([page], str(pdf_path)))
        return pdf_path

    def test_render_rejects_invalid_scales_and_frame_values(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            pdf_path = self._create_blank_pdf(temp_dir)
            renderer = ost_pdf.PDFRenderer()
            self.assertTrue(renderer.open(str(pdf_path)))
            for scale in (0.0, -1.0, math.nan, math.inf, 1.0e30):
                with self.subTest(scale=scale):
                    self.assertIsNone(renderer.render_page(0, scale, 0))
            self.assertIsNone(
                renderer.render_page_frame(0, math.inf, 0.0, 0.0, 10.0, 10.0, 0)
            )
            self.assertIsNone(
                renderer.render_page_frame(0, 1.0, math.nan, 0.0, 10.0, 10.0, 0)
            )
            self.assertIsNone(
                renderer.render_page_frame(0, 1.0, 0.0, 0.0, math.inf, 10.0, 0)
            )
            page = renderer.render_page(0, 0.25, 0)
            self.assertIsNotNone(page)
            self.assertEqual((page.width, page.height, page.stride), (18, 18, 72))
            renderer.close()

    def test_pdfium_can_reinitialize_after_explicit_shutdown(self):
        repo = REPO_ROOT
        code = """
import tempfile
from pathlib import Path
from ost_visualizer.presentation.visualization.exporters import ost_pdf_writer
from ost_visualizer.presentation.visualization.pdf import ost_pdf
with tempfile.TemporaryDirectory() as temp_dir:
    path = Path(temp_dir) / "blank.pdf"
    writer = ost_pdf_writer.PDFWriter()
    page = ost_pdf_writer.PageExportData()
    page.is_blank = True
    page.page_width = 72.0
    page.page_height = 72.0
    assert writer.merge_pages_with_annotations([page], str(path))
    renderer = ost_pdf.PDFRenderer()
    assert renderer.open(str(path))
    renderer.close()
    del renderer
    ost_pdf.shutdown()
    ost_pdf.initialize()
    renderer = ost_pdf.PDFRenderer()
    assert renderer.open(str(path))
    assert renderer.page_count() == 1
    renderer.close()
"""
        result = subprocess.run(
            [sys.executable, "-c", code],
            cwd=repo,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
            env=isolated_child_environment(self),
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)


if __name__ == "__main__":
    unittest.main()
