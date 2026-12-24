import errno
import logging
import msvcrt
import os
import tempfile
import unittest
from collections import OrderedDict
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar
from unittest.mock import patch

from ost_visualizer.application.dtos.pdf_metadata_dtos import PdfPageInfoDto
from ost_visualizer.domain.utils import path_probe
from ost_visualizer.infrastructure.pdf_metadata_provider import (
    NativePdfMetadataProvider,
)
from tests.presentation.services.ai_takeoff_pdf_support import write_takeoff_pdf

_MAX_RUN_HEIGHT = 20.0
_MAX_RUN_WIDTH = 60.0


def _failed(file_path) -> RuntimeError:
    return RuntimeError(f"{file_path} failed")


def _close_should_not_be_called_when() -> AssertionError:
    return AssertionError("close should not be called when open fails")


def _could_not_be_parsed(file_path) -> OSError:
    return OSError(f"{file_path} could not be parsed")


def _unopened_document_has_no_pages() -> AssertionError:
    return AssertionError("an unopened document has no pages to count")


class FailingRenderer:
    def open(self, file_path):
        raise _failed(file_path)

    def close(self):
        raise _close_should_not_be_called_when()


class RecordingRenderer:
    page_info_calls: ClassVar[list] = []
    text_run_calls: ClassVar[list] = []
    vector_calls: ClassVar[list] = []

    def open(self, _file_path):
        return True

    def close(self):
        pass

    def page_count(self):
        return 3

    def page_info(self, page_index):
        self.page_info_calls.append(page_index)
        return SimpleNamespace(
            effective_width_pts=100.0 + len(self.page_info_calls),
            effective_height_pts=200.0,
            media_width_pts=100.0,
            media_height_pts=200.0,
            crop_width_pts=100.0,
            crop_height_pts=200.0,
            intrinsic_rotation=0,
        )

    def extract_text_runs(self, page_index):
        self.text_run_calls.append(page_index)
        return []

    def extract_path_segments(self, page_index):
        self.vector_calls.append(page_index)
        return []


class ScriptedRenderer:
    instances: ClassVar[list] = []
    page_total = 3
    fail_in = None

    def __init__(self):
        self.closed = 0
        self.page_info_requests = []
        self.text_requests = []
        self.segment_requests = []
        ScriptedRenderer.instances.append(self)

    def open(self, _file_path):
        return True

    def close(self):
        self.closed += 1

    def page_count(self):
        return ScriptedRenderer.page_total

    def _maybe_fail(self, name):
        if ScriptedRenderer.fail_in == name:
            raise RuntimeError(name)

    def page_info(self, page_index):
        self.page_info_requests.append(page_index)
        self._maybe_fail("page_info")
        return SimpleNamespace(
            effective_width_pts=100.0 + page_index,
            effective_height_pts=200.0,
            media_width_pts=100.0,
            media_height_pts=200.0,
            crop_width_pts=100.0,
            crop_height_pts=200.0,
            intrinsic_rotation=0,
        )

    def extract_text_runs(self, page_index):
        self.text_requests.append(page_index)
        self._maybe_fail("text")
        return [
            SimpleNamespace(
                text=f"page {page_index}", left=1.0, top=2.0, right=3.0, bottom=4.0
            ),
            SimpleNamespace(text=None, left=5.0, top=6.0, right=7.0, bottom=8.0),
        ]

    def extract_path_segments(self, page_index):
        self.segment_requests.append(page_index)
        self._maybe_fail("segments")
        return [(1.0, 2.0, 3.0 + page_index, 4.0)]


class PdfMetadataProviderBehaviourTests(unittest.TestCase):
    def setUp(self):
        ScriptedRenderer.instances = []
        ScriptedRenderer.page_total = 3
        ScriptedRenderer.fail_in = None
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = directory.name
        self.pdf = os.path.join(self.directory, "plan.pdf")
        with open(self.pdf, "wb") as handle:
            handle.write(b"%PDF-1.4")
        self.provider = self.fresh_provider()

    @staticmethod
    def fresh_provider():
        ScriptedRenderer.instances = []
        return NativePdfMetadataProvider(
            logger=logging.getLogger("tests.pdf_metadata_behaviour"),
            renderer_factory=ScriptedRenderer,
            geometry_reader_factory=lambda: SimpleNamespace(
                get_page_geometries=lambda _path: []
            ),
        )

    @staticmethod
    def readers(provider):
        return {
            "page info": (provider.get_page_info, "page_info_requests"),
            "text runs": (provider.get_text_runs, "text_requests"),
            "vector segments": (provider.get_vector_segments, "segment_requests"),
        }

    def test_only_pages_the_document_has_are_read(self):
        cases = ((-5, []), (-1, []), (0, [0]), (2, [2]), (3, []), (99, []), (None, [0]))
        for label in self.readers(self.provider):
            for requested, expected in cases:
                with self.subTest(read=label, requested=requested):
                    provider = self.fresh_provider()
                    read, requests = self.readers(provider)[label]
                    answer = read(self.pdf, requested)
                    self.assertEqual(
                        getattr(ScriptedRenderer.instances[-1], requests), expected
                    )
                    if expected:
                        continue
                    self.assertEqual(
                        answer,
                        PdfPageInfoDto(status="page_not_found", page_count=3)
                        if label == "page info"
                        else [],
                    )

    def test_a_document_without_pages_has_no_page_to_read(self):
        ScriptedRenderer.page_total = 0
        for page_index in (0, 5):
            for label in self.readers(self.provider):
                with self.subTest(read=label, page_index=page_index):
                    read, requests = self.readers(self.fresh_provider())[label]
                    self.assertEqual(
                        read(self.pdf, page_index),
                        PdfPageInfoDto(status="page_not_found")
                        if label == "page info"
                        else [],
                    )
                    self.assertEqual(
                        getattr(ScriptedRenderer.instances[-1], requests), []
                    )

    def test_a_page_the_document_does_not_have_is_looked_up_once(self):
        for label in self.readers(self.provider):
            with self.subTest(read=label):
                read, _requests = self.readers(self.fresh_provider())[label]
                read(self.pdf, 5)
                read(self.pdf, 5)
                self.assertEqual(len(ScriptedRenderer.instances), 1)

    def test_the_default_logger_is_named_after_the_module(self):
        ScriptedRenderer.fail_in = "page_info"
        provider = NativePdfMetadataProvider(renderer_factory=ScriptedRenderer)
        with self.assertLogs(
            "ost_visualizer.infrastructure.pdf_metadata_provider", "WARNING"
        ):
            self.assertEqual(provider.get_page_info(self.pdf, 0).status, "unavailable")

    def test_no_path_at_all_is_not_configured(self):
        self.assertEqual(self.provider.get_page_info(None, 0).status, "not_configured")

    def test_the_second_page_of_a_one_page_document_is_not_found(self):
        ScriptedRenderer.page_total = 1
        self.assertEqual(
            self.provider.get_page_info(self.pdf, 1),
            PdfPageInfoDto(status="page_not_found", page_count=1),
        )
        self.assertEqual(ScriptedRenderer.instances[-1].page_info_requests, [])

    def test_different_pages_of_one_file_are_cached_separately(self):
        first = self.provider.get_page_info(self.pdf, 0)
        second = self.provider.get_page_info(self.pdf, 1)
        self.assertIsNot(first, second)
        self.assertEqual(
            (first.effective_width_pts, second.effective_width_pts), (100.0, 101.0)
        )
        self.assertIs(self.provider.get_page_info(self.pdf, 0), first)
        self.assertEqual(len(ScriptedRenderer.instances), 2)
        runs = [self.provider.get_text_runs(self.pdf, index) for index in (0, 1)]
        self.assertEqual([run[0].text for run in runs], ["page 0", "page 1"])
        segments = [
            self.provider.get_vector_segments(self.pdf, index) for index in (0, 1)
        ]
        self.assertEqual([item[0].x2 for item in segments], [3.0, 4.0])

    def test_cache_hits_return_independent_copies_of_runs_and_segments(self):
        for read in (self.provider.get_text_runs, self.provider.get_vector_segments):
            first = read(self.pdf, 0)
            expected = list(first)
            first.clear()
            again = read(self.pdf, 0)
            self.assertEqual(again, expected)
            self.assertIsNot(again, first)
        self.assertEqual(len(ScriptedRenderer.instances), 2)

    def test_text_runs_keep_their_text_and_a_missing_text_is_empty(self):
        runs = self.provider.get_text_runs(self.pdf, 0)
        self.assertEqual([run.text for run in runs], ["page 0", ""])
        self.assertEqual(
            (runs[0].left, runs[0].top, runs[0].right, runs[0].bottom),
            (1.0, 2.0, 3.0, 4.0),
        )

    def test_the_native_document_is_closed_after_every_read(self):
        for label in self.readers(self.provider):
            with self.subTest(read=label):
                provider = self.fresh_provider()
                self.readers(provider)[label][0](self.pdf, 0)
                self.assertEqual(
                    [item.closed for item in ScriptedRenderer.instances], [1]
                )

    def test_the_native_document_is_closed_when_a_read_fails(self):
        failing = {
            "page info": "page_info",
            "text runs": "text",
            "vector segments": "segments",
        }
        for label, name in failing.items():
            with self.subTest(read=label):
                provider = self.fresh_provider()
                ScriptedRenderer.fail_in = name
                with self.assertLogs("tests.pdf_metadata_behaviour", level="WARNING"):
                    self.readers(provider)[label][0](self.pdf, 0)
                self.assertEqual(
                    [item.closed for item in ScriptedRenderer.instances], [1]
                )

    def test_only_existing_pdf_files_open_the_renderer(self):
        notes = os.path.join(self.directory, "notes.txt")
        with open(notes, "wb") as handle:
            handle.write(b"text")
        folder = os.path.join(self.directory, "folder.pdf")
        os.mkdir(folder)
        cases = {
            "no path": ("", "not_configured"),
            "not a pdf": (notes, "not_pdf"),
            "directory named like a pdf": (folder, "missing"),
            "missing file": (os.path.join(self.directory, "gone.pdf"), "missing"),
        }
        for label, (path, status) in cases.items():
            with self.subTest(case=label):
                self.assertEqual(self.provider.get_page_info(path, 0).status, status)
                self.assertEqual(self.provider.get_text_runs(path, 0), [])
                self.assertEqual(self.provider.get_vector_segments(path, 0), [])
        self.assertEqual(ScriptedRenderer.instances, [])

    def test_a_pdf_the_system_refuses_to_look_up_is_unavailable(self):
        errors = (
            PermissionError(errno.EACCES, "Access is denied", self.pdf),
            OSError(errno.EINVAL, "The network name is gone", self.pdf),
            OSError(None, "The network path was not found", self.pdf, 53),
            OSError(None, "The network name cannot be found", self.pdf, 67),
        )
        for error in errors:
            provider = self.fresh_provider()
            for label, (read, _requests) in self.readers(provider).items():
                expected = (
                    PdfPageInfoDto(status="unavailable") if label == "page info" else []
                )
                with (
                    self.subTest(read=label, error=str(error)),
                    patch.object(path_probe, "_stat_file", side_effect=error),
                    self.assertNoLogs(path_probe.logger, "WARNING"),
                    self.assertLogs("tests.pdf_metadata_behaviour", "WARNING") as logs,
                ):
                    self.assertEqual(read(self.pdf, 0), expected)
                    (record,) = logs.records
                    self.assertTrue(
                        record.getMessage().startswith(
                            "Failed to look up PDF file: Cannot access the file: "
                        )
                    )
                    self.assertNotIn(
                        os.path.basename(self.directory), record.getMessage()
                    )
                    self.assertNotIn(os.path.basename(self.pdf), record.getMessage())
        self.assertEqual(ScriptedRenderer.instances, [])

    def test_a_pdf_is_read_again_once_it_can_be_looked_up(self):
        for winerror in (5, 53, 67):
            lost = OSError(None, "Windows error", self.pdf, winerror)
            with self.subTest(winerror=winerror):
                provider = self.fresh_provider()
                with (
                    patch.object(path_probe, "_stat_file", side_effect=lost),
                    self.assertLogs("tests.pdf_metadata_behaviour", "WARNING"),
                ):
                    for read, _requests in self.readers(provider).values():
                        read(self.pdf, 0)
                self.assertEqual(provider.get_page_info(self.pdf, 0).status, "ok")
                self.assertEqual(len(provider.get_text_runs(self.pdf, 0)), 2)
                self.assertEqual(len(provider.get_vector_segments(self.pdf, 0)), 1)


class PdfMetadataProviderTests(unittest.TestCase):
    def setUp(self):
        RecordingRenderer.page_info_calls = []
        RecordingRenderer.text_run_calls = []
        RecordingRenderer.vector_calls = []

    def test_pdf_failure_logs_do_not_include_source_path(self):
        logger = logging.getLogger("tests.pdf_metadata_provider")
        provider = NativePdfMetadataProvider(
            logger=logger,
            renderer_factory=FailingRenderer,
        )
        with tempfile.NamedTemporaryFile(suffix=".pdf") as pdf_file:
            readers = (
                ("page info", provider.get_page_info),
                ("text runs", provider.get_text_runs),
                ("vector segments", provider.get_vector_segments),
            )
            for label, read in readers:
                with self.subTest(read=label):
                    with self.assertLogs(logger, level="WARNING") as captured:
                        result = read(pdf_file.name, 0)
                    if label == "page info":
                        self.assertEqual(result.status, "unavailable")
                    else:
                        self.assertEqual(result, [])
                    self.assertEqual(len(captured.records), 1)
                    output = "\n".join(captured.output)
                    self.assertIn("RuntimeError", output)
                    self.assertNotIn(pdf_file.name, output)
                    self.assertNotIn(os.path.basename(pdf_file.name), output)
                    self.assertNotIn("failed", captured.records[0].getMessage())

    def test_pdf_metadata_cache_key_includes_file_signature(self):
        provider = NativePdfMetadataProvider(renderer_factory=RecordingRenderer)
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as pdf_file:
            pdf_file.write(b"first")
            path = pdf_file.name
        try:
            first = provider.get_page_info(path, 0)
            first_again = provider.get_page_info(path, 0)
            with open(path, "wb") as handle:
                handle.write(b"second-version")
            os.utime(path, None)
            second = provider.get_page_info(path, 0)
        finally:
            os.unlink(path)
        self.assertIs(first, first_again)
        self.assertNotEqual(first.effective_width_pts, second.effective_width_pts)
        self.assertEqual(RecordingRenderer.page_info_calls, [0, 0])

    def test_pdf_metadata_cache_key_includes_modification_time(self):
        provider = NativePdfMetadataProvider(renderer_factory=RecordingRenderer)
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as pdf_file:
            pdf_file.write(b"same-size")
            path = pdf_file.name
        try:
            first = provider.get_page_info(path, 0)
            original_mtime_ns = os.stat(path).st_mtime_ns
            os.utime(path, ns=(original_mtime_ns, original_mtime_ns + 2_000_000_000))
            second = provider.get_page_info(path, 0)
        finally:
            os.unlink(path)
        self.assertIsNot(first, second)
        self.assertEqual(first.effective_width_pts, 101.0)
        self.assertEqual(second.effective_width_pts, 102.0)
        self.assertEqual(RecordingRenderer.page_info_calls, [0, 0])

    def test_pdf_metadata_caches_are_bounded_lru(self):
        provider = NativePdfMetadataProvider(renderer_factory=RecordingRenderer)
        provider.MAX_CACHE_ENTRIES = 2
        provider._file_signature = lambda _path: (1, 1)
        provider.get_page_info("a.pdf", 0)
        provider.get_page_info("b.pdf", 0)
        provider.get_page_info("a.pdf", 0)
        provider.get_page_info("c.pdf", 0)
        self.assertEqual(
            [key[0] for key in provider._page_info_cache],
            ["a.pdf", "c.pdf"],
        )
        provider.get_text_runs("a.pdf", 0)
        provider.get_text_runs("b.pdf", 0)
        provider.get_text_runs("a.pdf", 0)
        provider.get_text_runs("c.pdf", 0)
        self.assertEqual(
            [key[0] for key in provider._text_runs_cache],
            ["a.pdf", "c.pdf"],
        )
        provider.get_vector_segments("a.pdf", 0)
        provider.get_vector_segments("b.pdf", 0)
        provider.get_vector_segments("a.pdf", 0)
        provider.get_vector_segments("c.pdf", 0)
        self.assertEqual(
            [key[0] for key in provider._segments_cache],
            ["a.pdf", "c.pdf"],
        )

    def test_pdf_metadata_lru_evicts_least_recently_used_file_and_rereads_it(self):
        provider = NativePdfMetadataProvider(renderer_factory=RecordingRenderer)
        provider.MAX_CACHE_ENTRIES = 2
        with tempfile.TemporaryDirectory() as directory:
            paths = []
            for name in ("a.pdf", "b.pdf", "c.pdf"):
                path = os.path.join(directory, name)
                with open(path, "wb") as handle:
                    handle.write(name.encode())
                paths.append(path)
            path_a, path_b, path_c = paths
            info_a = provider.get_page_info(path_a, 0)
            provider.get_page_info(path_b, 0)
            self.assertIs(provider.get_page_info(path_a, 0), info_a)
            provider.get_page_info(path_c, 0)
            self.assertEqual(len(RecordingRenderer.page_info_calls), 3)
            self.assertIs(provider.get_page_info(path_a, 0), info_a)
            self.assertEqual(len(RecordingRenderer.page_info_calls), 3)
            provider.get_page_info(path_b, 0)
            self.assertEqual(len(RecordingRenderer.page_info_calls), 4)
            self.assertEqual(
                [key[0] for key in provider._page_info_cache],
                [path_a, path_b],
            )


class PdfMetadataVisibleBoxOriginTests(unittest.TestCase):
    CASES: ClassVar[dict] = {
        "crop box offset": (
            "/MediaBox [0 0 612 792] /CropBox [100 100 512 692]",
            (100, 200, 300, 200),
            (412.0, 592.0),
        ),
        "media box origin": (
            "/MediaBox [50 50 662 842]",
            (150, 250, 350, 250),
            (612.0, 792.0),
        ),
        "asymmetric crop box": (
            "/MediaBox [0 0 612 792] /CropBox [120 40 520 640]",
            (80, 260, 280, 260),
            (400.0, 600.0),
        ),
        "rotated crop box": (
            "/MediaBox [0 0 612 792] /CropBox [100 100 512 692] /Rotate 90",
            (100, 200, 300, 200),
            (412.0, 592.0),
        ),
    }

    def test_text_and_segments_are_relative_to_the_visible_box_origin(self):

        with tempfile.TemporaryDirectory() as directory:
            for label, (boxes, expected_segment, crop_size) in self.CASES.items():
                with self.subTest(label=label):
                    pdf = write_takeoff_pdf(
                        Path(directory) / f"{label}.pdf",
                        lines=[(200, 300, 400, 300)],
                        texts=[(150, 500, 12, "GRID")],
                        page_boxes=boxes,
                    )
                    provider = NativePdfMetadataProvider()
                    info = provider.get_page_info(str(pdf), 0)
                    self.assertEqual(
                        (info.crop_width_pts, info.crop_height_pts), crop_size
                    )
                    segments = provider.get_vector_segments(str(pdf), 0)
                    self.assertEqual(
                        [
                            tuple(round(v) for v in (s.x1, s.y1, s.x2, s.y2))
                            for s in segments
                        ],
                        [expected_segment],
                    )
                    run = provider.get_text_runs(str(pdf), 0)[0]
                    self.assertAlmostEqual(
                        run.left, expected_segment[0] - 50.0, delta=2.0
                    )
                    self.assertAlmostEqual(
                        run.bottom, expected_segment[1] + 200.0, delta=4.0
                    )
                    self.assertTrue(0.0 <= run.left < run.right <= crop_size[0])
                    self.assertTrue(0.0 <= run.bottom < run.top <= crop_size[1])
                    self.assertTrue(run.top - run.bottom < _MAX_RUN_HEIGHT)
                    self.assertTrue(run.right - run.left < _MAX_RUN_WIDTH)


class UnreadableGeometryReader:
    def get_page_geometries(self, file_path):
        raise _could_not_be_parsed(file_path)


class EmptyGeometryReader:
    def get_page_geometries(self, _file_path):
        return []


class PdfMetadataUnknownOriginTests(unittest.TestCase):
    def write_cropped_pdf(self, directory):

        return str(
            write_takeoff_pdf(
                Path(directory) / "cropped.pdf",
                lines=[(200, 300, 400, 300)],
                texts=[(150, 500, 12, "GRID")],
                page_boxes="/MediaBox [0 0 612 792] /CropBox [100 100 512 692]",
            )
        )

    def assert_page_coordinates_are_unshifted(self, provider, pdf):
        segments = provider.get_vector_segments(pdf, 0)
        self.assertEqual(
            [tuple(round(v) for v in (s.x1, s.y1, s.x2, s.y2)) for s in segments],
            [(200, 300, 400, 300)],
        )
        (run,) = provider.get_text_runs(pdf, 0)
        self.assertAlmostEqual(run.left, 150.0, delta=2.0)
        self.assertAlmostEqual(run.bottom, 500.0, delta=4.0)

    def test_an_unreadable_page_geometry_is_logged_without_the_path(self):
        logger = logging.getLogger("tests.pdf_metadata_provider.geometry")
        provider = NativePdfMetadataProvider(
            logger=logger, geometry_reader_factory=UnreadableGeometryReader
        )
        with tempfile.TemporaryDirectory() as directory:
            pdf = self.write_cropped_pdf(directory)
            with self.assertLogs(logger, level="WARNING") as captured:
                self.assert_page_coordinates_are_unshifted(provider, pdf)
        self.assertEqual(
            [record.getMessage() for record in captured.records],
            ["Failed to read PDF page geometry: OSError"] * 2,
        )

    def test_coordinates_read_without_the_page_geometry_are_not_kept(self):
        logger = logging.getLogger("tests.pdf_metadata_provider.geometry")
        readers = iter([UnreadableGeometryReader] * 2)
        writer = NativePdfMetadataProvider._load_geometry_reader_factory()

        def reader():
            return next(readers, writer)()

        provider = NativePdfMetadataProvider(
            logger=logger, geometry_reader_factory=reader
        )
        with tempfile.TemporaryDirectory() as directory:
            pdf = self.write_cropped_pdf(directory)
            with self.assertLogs(logger, level="WARNING"):
                self.assert_page_coordinates_are_unshifted(provider, pdf)
            with self.assertNoLogs(logger, level="WARNING"):
                (segment,) = provider.get_vector_segments(pdf, 0)
                (run,) = provider.get_text_runs(pdf, 0)
        self.assertEqual((round(segment.x1), round(segment.y1)), (100, 200))
        self.assertAlmostEqual(run.left, 50.0, delta=2.0)
        self.assertAlmostEqual(run.bottom, 400.0, delta=4.0)

    def test_text_is_shifted_as_soon_as_the_page_geometry_can_be_read(self):
        logger = logging.getLogger("tests.pdf_metadata_provider.geometry")
        writer = NativePdfMetadataProvider._load_geometry_reader_factory()

        def texts(*readers):
            queue = iter(readers)

            def read_geometry():
                return next(queue)()

            provider = NativePdfMetadataProvider(
                logger=logger, geometry_reader_factory=read_geometry
            )
            return [provider.get_text_runs(pdf, 0) for _reader in readers]

        with tempfile.TemporaryDirectory() as directory:
            pdf = self.write_cropped_pdf(directory)
            (unshifted,), (shifted,) = texts(EmptyGeometryReader), texts(writer)
            with self.assertLogs(logger, level="WARNING"):
                reads = texts(UnreadableGeometryReader, writer)
        self.assertEqual(len(unshifted), 1)
        self.assertNotEqual(unshifted, shifted)
        self.assertEqual(reads, [unshifted, shifted])

    def test_a_page_missing_from_the_geometry_keeps_page_coordinates(self):
        logger = logging.getLogger("tests.pdf_metadata_provider.geometry")
        provider = NativePdfMetadataProvider(
            logger=logger, geometry_reader_factory=EmptyGeometryReader
        )
        with tempfile.TemporaryDirectory() as directory:
            pdf = self.write_cropped_pdf(directory)
            with self.assertNoLogs(logger, level="WARNING"):
                self.assert_page_coordinates_are_unshifted(provider, pdf)


class _ClosedDocumentRenderer:
    """Renderer whose document cannot be opened (open returns False)."""

    closed = 0

    def open(self, _file_path):
        return False

    def close(self):
        type(self).closed += 1

    def page_count(self):
        raise _unopened_document_has_no_pages()


class _NoPageInfoRenderer(ScriptedRenderer):
    def page_info(self, page_index):
        self.page_info_requests.append(page_index)


class _MalformedRunRenderer(ScriptedRenderer):
    def extract_text_runs(self, page_index):
        self.text_requests.append(page_index)
        return [
            SimpleNamespace(text="no box"),
            SimpleNamespace(text="bad", left="x", top=0, right=0, bottom=0),
            SimpleNamespace(text="good", left=1.0, top=2.0, right=3.0, bottom=4.0),
            SimpleNamespace(text="none", left=None, top=0, right=0, bottom=0),
        ]


class _FractionalRenderer(ScriptedRenderer):
    def page_info(self, page_index):
        return SimpleNamespace(
            effective_width_pts=601.75,
            effective_height_pts=781.5,
            media_width_pts=612.25,
            media_height_pts=792.75,
            crop_width_pts=600.5,
            crop_height_pts=780.25,
            intrinsic_rotation=90,
        )

    def extract_text_runs(self, page_index):
        return [
            SimpleNamespace(
                text="GRID", left=100.75, top=209.75, right=130.5, bottom=7.25
            )
        ]

    def extract_path_segments(self, page_index):
        return [(10.75, 20.75, 50.5, 21.25)]


class _SwitchedRenderer(ScriptedRenderer):
    opens = 0
    failure = ""

    def open(self, file_path):
        type(self).opens += 1
        if self.failure == "raises":
            raise _failed(file_path)
        return self.failure != "will not open"

    def page_info(self, page_index):
        return None if self.failure == "no page" else super().page_info(page_index)


class PdfMetadataRetryTests(unittest.TestCase):
    READS = ("get_page_info", "get_text_runs", "get_vector_segments")

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.pdf = os.path.join(directory.name, "plan.pdf")
        Path(self.pdf).write_bytes(b"%PDF-1.4")
        for name, value in (("opens", 0), ("failure", "")):
            switch = patch.object(_SwitchedRenderer, name, value)
            switch.start()
            self.addCleanup(switch.stop)
        for name, value in (("page_total", 3), ("fail_in", None), ("instances", [])):
            script = patch.object(ScriptedRenderer, name, value)
            script.start()
            self.addCleanup(script.stop)
        logger = logging.getLogger("tests.pdf_metadata_retry")
        disabled = patch.object(logger, "disabled", True)
        disabled.start()
        self.addCleanup(disabled.stop)
        self.provider = NativePdfMetadataProvider(
            logger=logger,
            renderer_factory=_SwitchedRenderer,
            geometry_reader_factory=EmptyGeometryReader,
        )

    def assert_failed(self, name, result):
        if name == "get_page_info":
            self.assertEqual(result.status, "unavailable")
        else:
            self.assertEqual(result, [])

    def assert_read_once(self, name):
        _SwitchedRenderer.failure = ""
        _SwitchedRenderer.opens = 0
        read = getattr(self.provider, name)
        first = read(self.pdf, 0)
        if name == "get_page_info":
            self.assertEqual(first.status, "ok")
        else:
            self.assertTrue(first)
        self.assertEqual(read(self.pdf, 0), first)
        self.assertEqual(_SwitchedRenderer.opens, 1)

    def test_a_denied_pdf_is_read_again_once_it_can_be_opened(self):
        denied = PermissionError(errno.EACCES, "Access is denied")
        cases = [(name, "will not open") for name in self.READS]
        cases += [(name, "raises") for name in self.READS]
        cases.append(("get_page_info", "no page"))
        for name, failure in cases:
            with self.subTest(read=name, failure=failure):
                self.provider = NativePdfMetadataProvider(
                    logger=logging.getLogger("tests.pdf_metadata_retry"),
                    renderer_factory=_SwitchedRenderer,
                    geometry_reader_factory=EmptyGeometryReader,
                )
                _SwitchedRenderer.failure = failure
                with patch.object(Path, "open", side_effect=denied):
                    self.assert_failed(name, getattr(self.provider, name)(self.pdf, 0))
                self.assert_read_once(name)

    def test_a_pdf_whose_content_is_locked_is_read_again_once_released(self):
        for name in self.READS:
            with self.subTest(read=name), open(self.pdf, "r+b") as holder:
                _SwitchedRenderer.failure = "will not open"
                msvcrt.locking(holder.fileno(), msvcrt.LK_NBLCK, 1)
                try:
                    self.assert_failed(name, getattr(self.provider, name)(self.pdf, 0))
                finally:
                    holder.seek(0)
                    msvcrt.locking(holder.fileno(), msvcrt.LK_UNLCK, 1)
                self.assert_read_once(name)

    def test_a_pdf_lost_after_its_signature_was_taken_is_read_again(self):
        gone = OSError(errno.EINVAL, "The network name is gone")
        for name in self.READS:
            with self.subTest(read=name):
                with patch.object(path_probe, "_stat_file", side_effect=gone):
                    self.assert_failed(name, getattr(self.provider, name)(self.pdf, 0))
                self.assertEqual(_SwitchedRenderer.opens, 0)
                self.assert_read_once(name)
                _SwitchedRenderer.opens = 0

    def test_a_damaged_pdf_is_parsed_only_once(self):
        cases = [(name, "will not open") for name in self.READS]
        cases += [(name, "raises") for name in self.READS]
        cases.append(("get_page_info", "no page"))
        ScriptedRenderer.page_total = len(cases)
        for page_index, (name, failure) in enumerate(cases):
            with self.subTest(read=name, failure=failure):
                _SwitchedRenderer.failure = failure
                _SwitchedRenderer.opens = 0
                for _attempt in range(2):
                    self.assert_failed(
                        name, getattr(self.provider, name)(self.pdf, page_index)
                    )
                self.assertEqual(_SwitchedRenderer.opens, 1)

    def test_a_folder_named_like_a_pdf_is_looked_up_only_once(self):
        folder = os.path.join(os.path.dirname(self.pdf), "folder.pdf")
        os.mkdir(folder)
        for name in self.READS:
            with self.subTest(read=name):
                read = getattr(self.provider, name)
                first = read(folder, 0)
                with patch.object(path_probe, "_stat_file", side_effect=AssertionError):
                    self.assertEqual(read(folder, 0), first)
                if name == "get_page_info":
                    self.assertEqual(first.status, "missing")
        self.assertEqual(_SwitchedRenderer.opens, 0)

    def test_a_missing_pdf_is_unavailable_once_its_share_is_down(self):
        gone = os.path.join(os.path.dirname(self.pdf), "gone.pdf")
        self.assertEqual(self.provider.get_page_info(gone, 0).status, "missing")
        down = OSError(errno.ENOENT, "The network path was not found", gone, 53)
        with patch.object(path_probe, "_stat_file", side_effect=down) as looked_up:
            self.assertEqual(self.provider.get_page_info(gone, 0).status, "unavailable")
        looked_up.assert_called_once()
        self.assertEqual(self.provider.get_page_info(gone, 0).status, "missing")

    def test_nothing_read_without_a_file_signature_is_kept(self):
        for name in self.READS:
            with self.subTest(read=name):
                _SwitchedRenderer.opens = 0
                read = getattr(self.provider, name)
                with patch.object(self.provider, "_file_signature", return_value=None):
                    for attempt in (1, 2):
                        self.assertTrue(read(self.pdf, 0))
                        self.assertEqual(_SwitchedRenderer.opens, attempt)
                self.assert_read_once(name)


class PdfMetadataStatusAndBoundsTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.pdf = os.path.join(directory.name, "plan.pdf")
        with open(self.pdf, "wb") as handle:
            handle.write(b"%PDF-1.4")
        saved = (
            ScriptedRenderer.page_total,
            ScriptedRenderer.fail_in,
            ScriptedRenderer.instances,
            _ClosedDocumentRenderer.closed,
        )
        self.addCleanup(self.restore_renderer_state, saved)
        ScriptedRenderer.page_total = 3
        ScriptedRenderer.fail_in = None
        _ClosedDocumentRenderer.closed = 0

    @staticmethod
    def restore_renderer_state(saved):
        (
            ScriptedRenderer.page_total,
            ScriptedRenderer.fail_in,
            ScriptedRenderer.instances,
            _ClosedDocumentRenderer.closed,
        ) = saved

    @staticmethod
    def provider(renderer_factory):
        return NativePdfMetadataProvider(
            logger=logging.getLogger("tests.pdf_metadata_status"),
            renderer_factory=renderer_factory,
            geometry_reader_factory=lambda: SimpleNamespace(
                get_page_geometries=lambda _path: []
            ),
        )

    def test_a_readable_page_reports_ok_with_its_native_geometry(self):
        info = self.provider(ScriptedRenderer).get_page_info(self.pdf, 1)
        self.assertEqual(
            (
                info.status,
                info.page_count,
                info.effective_width_pts,
                info.effective_height_pts,
                info.media_width_pts,
                info.media_height_pts,
                info.crop_width_pts,
                info.crop_height_pts,
                info.intrinsic_rotation,
            ),
            ("ok", 3, 101.0, 200.0, 100.0, 200.0, 100.0, 200.0, 0),
        )

    def test_sizes_rotation_and_fractional_coordinates_are_kept(self):
        provider = NativePdfMetadataProvider(
            renderer_factory=_FractionalRenderer,
            geometry_reader_factory=lambda: SimpleNamespace(
                get_page_geometries=lambda _path: [
                    SimpleNamespace(visible_box=(5.25, 5.5, 607.0, 787.0))
                ]
            ),
        )
        info = provider.get_page_info(self.pdf, 0)
        self.assertEqual(
            (
                info.effective_width_pts,
                info.effective_height_pts,
                info.media_width_pts,
                info.media_height_pts,
                info.crop_width_pts,
                info.crop_height_pts,
                info.intrinsic_rotation,
            ),
            (601.75, 781.5, 612.25, 792.75, 600.5, 780.25, 90),
        )
        (run,) = provider.get_text_runs(self.pdf, 0)
        self.assertEqual(
            (run.left, run.top, run.right, run.bottom), (95.5, 204.25, 125.25, 1.75)
        )
        (segment,) = provider.get_vector_segments(self.pdf, 0)
        self.assertEqual(
            (segment.x1, segment.y1, segment.x2, segment.y2),
            (5.5, 15.25, 45.25, 15.75),
        )

    def test_a_document_that_will_not_open_is_unavailable_and_never_closed(self):
        provider = self.provider(_ClosedDocumentRenderer)
        info = provider.get_page_info(self.pdf, 0)
        self.assertEqual((info.status, info.page_count), ("unavailable", 0))
        self.assertEqual(provider.get_text_runs(self.pdf, 0), [])
        self.assertEqual(provider.get_vector_segments(self.pdf, 0), [])
        self.assertEqual(_ClosedDocumentRenderer.closed, 0)

    def test_a_page_without_native_info_is_unavailable_but_keeps_the_page_count(self):
        ScriptedRenderer.instances = []
        info = self.provider(_NoPageInfoRenderer).get_page_info(self.pdf, 1)
        self.assertEqual((info.status, info.page_count), ("unavailable", 3))
        self.assertEqual(ScriptedRenderer.instances[-1].closed, 1)

    def test_malformed_native_text_runs_are_skipped_not_fatal(self):
        runs = self.provider(_MalformedRunRenderer).get_text_runs(self.pdf, 0)
        self.assertEqual(
            [(run.text, run.left, run.top, run.right, run.bottom) for run in runs],
            [("good", 1.0, 2.0, 3.0, 4.0)],
        )

    def test_the_only_page_of_a_document_is_read(self):
        ScriptedRenderer.page_total = 1
        ScriptedRenderer.instances = []
        provider = self.provider(ScriptedRenderer)
        provider.get_page_info(self.pdf, 0)
        provider.get_text_runs(self.pdf, 0)
        provider.get_vector_segments(self.pdf, 0)
        renderer = ScriptedRenderer.instances
        self.assertEqual([r.page_info_requests for r in renderer], [[0], [], []])
        self.assertEqual([r.text_requests for r in renderer], [[], [0], []])
        self.assertEqual([r.segment_requests for r in renderer], [[], [], [0]])

    def test_the_cache_holds_exactly_the_documented_number_of_entries(self):
        provider = self.provider(ScriptedRenderer)
        limit = NativePdfMetadataProvider.MAX_CACHE_ENTRIES
        self.assertEqual(limit, 512)
        provider._file_signature = lambda _path: (1, 1)
        for index in range(limit + 1):
            provider.get_page_info(f"missing-{index}.pdf", 0)
        keys = [key[0] for key in provider._page_info_cache]
        self.assertEqual(len(keys), limit)
        self.assertEqual(keys[0], "missing-1.pdf")
        self.assertEqual(keys[-1], f"missing-{limit}.pdf")

    def test_restoring_an_existing_key_makes_it_the_most_recent(self):
        provider = self.provider(ScriptedRenderer)

        cache = OrderedDict()
        provider._store_lru(cache, "a", 1)
        provider._store_lru(cache, "b", 2)
        provider._store_lru(cache, "a", 3)
        self.assertEqual(list(cache.items()), [("b", 2), ("a", 3)])


if __name__ == "__main__":
    unittest.main()
