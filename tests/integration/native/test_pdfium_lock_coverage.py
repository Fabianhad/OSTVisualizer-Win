import gc
import logging
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from ost_visualizer.infrastructure import providers
from ost_visualizer.infrastructure.pdf_metadata_provider import (
    NativePdfMetadataProvider,
)
from ost_visualizer.presentation.components.plan_view.components import placement_mode
from ost_visualizer.presentation.services.ai_takeoff_pdf_source import (
    PageCachePdfSource,
)
from ost_visualizer.presentation.visualization.pdf import ost_pdf
from ost_visualizer.presentation.visualization.pdf.page_cache import PageCache
from ost_visualizer.presentation.visualization.pdf.pdfium_lock import pdfium_lock
from ost_visualizer.presentation.visualization.pdf.renderers.page_renderer import (
    PageRenderer,
)
from tests.helpers import native_build
from tests.helpers.child_environment import isolated_child_environment
from tests.paths import REPO_ROOT
from tests.presentation.services.ai_takeoff_pdf_support import write_content_pdf

_CONTENT = (
    "0 0 0 RG 1 w 10 10 m 190 90 l S\n"
    "0 0 1 rg 20 20 30 30 re f\n"
    "BT /F1 12 Tf 40 60 Td (A1) Tj ET\n"
)


class _PdfiumEntries:
    def __enter__(self):
        self._start = ost_pdf.pdfium_entry_counts()
        return self

    def __exit__(self, _exc_type, _exc, _tb):
        end = ost_pdf.pdfium_entry_counts()
        self.entries = end[0] - self._start[0]
        self.unlocked = end[1] - self._start[1]


class _LockThatReportsAWait:
    def __init__(self, waiting: threading.Event):
        self._waiting = waiting
        self._owner = None

    def __enter__(self):
        if not pdfium_lock.acquire(blocking=False):
            self._waiting.set()
            pdfium_lock.acquire()
        self._owner = threading.get_ident()

    def __exit__(self, _exc_type, _exc, _tb):
        self._owner = None
        pdfium_lock.release()

    def held_by_this_thread(self):
        return self._owner == threading.get_ident()


class _RendererWithOpenHook:
    def __init__(self, renderer, lock, after_open):
        self._renderer = renderer
        self._lock = lock
        self._after_open = after_open
        self.calls = []
        self.calls_without_the_lock = []

    def is_open(self):
        return self._renderer.is_open()

    def open(self, path):
        opened = self.__getattr__("open")(path)
        self._after_open()
        return opened

    def __getattr__(self, name):
        method = getattr(self._renderer, name)

        def call(*args):
            self.calls.append(name)
            if not self._lock.held_by_this_thread():
                self.calls_without_the_lock.append(name)
            return method(*args)

        return call


class _PdfiumLockCase(unittest.TestCase):
    def setUp(self):
        native_build.require_current_build(ost_pdf)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.pdf_path = str(
            write_content_pdf(Path(directory.name) / "sheet.pdf", _CONTENT, 200, 100)
        )

    def assertLockedEntries(self, probe):
        self.assertGreater(probe.entries, 0, "path never reached PDFium")
        self.assertEqual(probe.unlocked, 0, "PDFium entered without the lock")

    def assertPageEntries(self, probe):
        self.assertGreaterEqual(probe.entries, 2, "call never reached the page")
        self.assertEqual(probe.unlocked, 0, "PDFium entered without the lock")

    def assertEntryCount(self, probe, entries):
        self.assertEqual((probe.entries, probe.unlocked), (entries, 0))


class RendererMethodLockTests(_PdfiumLockCase):
    def test_every_renderer_method_enters_pdfium_under_the_lock(self):
        token = ost_pdf.RenderCancelToken()
        calls = {
            "page_size": lambda r: r.page_size(0),
            "page_label": lambda r: r.page_label(0),
            "page_info": lambda r: r.page_info(0),
            "all_page_info": lambda r: r.all_page_info(),
            "extract_path_segments": lambda r: r.extract_path_segments(0),
            "extract_path_items": lambda r: r.extract_path_items(0, 100).items,
            "extract_text_runs": lambda r: r.extract_text_runs(0),
            "render_page": lambda r: r.render_page(0, 0.5, 0),
            "render_page_cancellable": lambda r: r.render_page_cancellable(
                0, 0.5, 0, token
            ),
            "render_page_frame": lambda r: r.render_page_frame(
                0, 0.5, 0.0, 0.0, 50.0, 50.0, 0
            ),
            "render_page_frame_cancellable": (
                lambda r: r.render_page_frame_cancellable(
                    0, 0.5, 0.0, 0.0, 50.0, 50.0, 0, token
                )
            ),
        }
        for name, call in calls.items():
            with self.subTest(method=name):
                renderer = ost_pdf.PDFRenderer()
                self.assertTrue(renderer.open(self.pdf_path))
                with _PdfiumEntries() as probe:
                    result = call(renderer)
                renderer.close()
                if name == "page_label":
                    self.assertEqual(result, "")
                else:
                    self.assertTrue(result)
                self.assertPageEntries(probe)

    def test_page_count_enters_pdfium_under_the_lock(self):
        renderer = ost_pdf.PDFRenderer()
        self.assertTrue(renderer.open(self.pdf_path))
        with _PdfiumEntries() as probe:
            page_count = renderer.page_count()
        renderer.close()
        self.assertEqual(page_count, 1)
        self.assertLockedEntries(probe)

    def test_open_and_close_enter_pdfium_under_the_lock(self):
        renderer = ost_pdf.PDFRenderer()
        with _PdfiumEntries() as opened:
            self.assertTrue(renderer.open(self.pdf_path))
        renderer.page_size(0)
        with _PdfiumEntries() as closed:
            renderer.close()
        self.assertEntryCount(opened, 1)
        # The parsed page and the document.
        self.assertEntryCount(closed, 2)

    def test_reopening_releases_the_parsed_pages_under_the_lock(self):
        renderer = ost_pdf.PDFRenderer()
        self.assertTrue(renderer.open(self.pdf_path))
        renderer.render_page(0, 0.5, 0)
        with _PdfiumEntries() as reopened:
            self.assertTrue(renderer.open(self.pdf_path))
        renderer.close()
        # The old page and document are released before the new load.
        self.assertEntryCount(reopened, 3)

    def test_dropping_an_open_renderer_releases_pdfium_under_the_lock(self):
        renderer = ost_pdf.PDFRenderer()
        self.assertTrue(renderer.open(self.pdf_path))
        renderer.render_page(0, 0.5, 0)
        with _PdfiumEntries() as dropped:
            del renderer
            gc.collect()
        self.assertEntryCount(dropped, 2)

    def test_explicit_shutdown_and_initialize_hold_the_lock(self):
        code = f"""
from ost_visualizer.presentation.visualization.pdf import ost_pdf
renderer = ost_pdf.PDFRenderer()
assert renderer.open({self.pdf_path!r})
renderer.close()
del renderer
start = ost_pdf.pdfium_entry_counts()
ost_pdf.shutdown()
ost_pdf.initialize()
end = ost_pdf.pdfium_entry_counts()
print(end[0] - start[0], end[1] - start[1])
"""
        result = subprocess.run(
            [sys.executable, "-c", code],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
            env=isolated_child_environment(self),
        )
        self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
        entries, unlocked = (int(value) for value in result.stdout.split())
        self.assertEqual((entries, unlocked), (2, 0))


class PythonCallerLockTests(_PdfiumLockCase):
    def test_provider_page_size_read_holds_the_lock(self):

        service_provider = providers.InfrastructureServiceProvider(
            logger=logging.getLogger("test"),
            callback_bridge_factory=lambda: None,
            database_session_registry=object(),
        )
        with _PdfiumEntries() as probe:
            sizes = service_provider.get_pdf_page_sizes(self.pdf_path)
        self.assertEqual(sizes, [(200.0 / 72.0, 100.0 / 72.0, "")])
        self.assertLockedEntries(probe)

    def test_mcp_metadata_reads_hold_the_lock(self):

        provider = NativePdfMetadataProvider(logger=logging.getLogger("test"))
        reads = {
            "page_info": provider.get_page_info,
            "text_runs": provider.get_text_runs,
            "vector_segments": provider.get_vector_segments,
        }
        for name, read in reads.items():
            with self.subTest(read=name):
                with _PdfiumEntries() as probe:
                    self.assertTrue(read(self.pdf_path, 0))
                self.assertLockedEntries(probe)

    def test_page_renderer_calls_hold_the_lock(self):

        renderer = PageRenderer()
        calls = {
            "render": lambda: renderer.render(self.pdf_path, 0, 0.5, 0),
            "render_frame": lambda: renderer.render_frame(
                self.pdf_path, 0, 0.5, 0.0, 0.0, 50.0, 50.0, 0
            ),
            "page_size": lambda: renderer.get_page_size(self.pdf_path, 0),
            "page_info": lambda: renderer.get_page_info(self.pdf_path, 0),
            "text_runs": lambda: renderer.extract_text_runs(self.pdf_path, 0),
            "close": renderer.close,
        }
        for name, call in calls.items():
            with self.subTest(call=name):
                with _PdfiumEntries() as probe:
                    result = call()
                if name != "close":
                    self.assertTrue(result)
                self.assertPageEntries(probe)

    def test_page_renderer_page_count_holds_the_lock(self):
        renderer = PageRenderer()
        self.addCleanup(renderer.close)
        with _PdfiumEntries() as probe:
            page_count = renderer.get_page_count(self.pdf_path)
        self.assertEqual(page_count, 1)
        self.assertLockedEntries(probe)

    def _read_while_another_thread_closes(self, read):
        page_renderer = PageRenderer()
        closed_or_waiting = threading.Event()
        closed = threading.Event()

        def close():
            page_renderer.close()
            closed.set()
            closed_or_waiting.set()

        closer = threading.Thread(target=close, daemon=True)

        def close_from_another_thread():
            closer.start()
            self.assertTrue(closed_or_waiting.wait(10.0))

        lock = _LockThatReportsAWait(closed_or_waiting)
        native = _RendererWithOpenHook(
            ost_pdf.PDFRenderer(), lock, close_from_another_thread
        )
        with (
            mock.patch.object(ost_pdf, "PDFRenderer", return_value=native),
            mock.patch.object(PageRenderer, "_pdfium_lock", lock),
        ):
            result = read(page_renderer)
            self.assertTrue(closed.wait(10.0))
            closer.join(10.0)
        self.assertFalse(native.is_open())
        self.assertGreaterEqual(len(native.calls), 3)
        self.assertEqual(native.calls_without_the_lock, [])
        return result

    def test_a_close_from_another_thread_waits_for_the_running_read(self):
        reads = {
            "render": lambda r: r.render(self.pdf_path, 0, 0.5, 0),
            "render_frame": lambda r: r.render_frame(
                self.pdf_path, 0, 0.5, 0.0, 0.0, 50.0, 50.0, 0
            ),
            "page_count": lambda r: r.get_page_count(self.pdf_path),
            "page_size": lambda r: r.get_page_size(self.pdf_path, 0),
            "page_info": lambda r: r.get_page_info(self.pdf_path, 0),
            "text_runs": lambda r: [
                run.text for run in r.extract_text_runs(self.pdf_path, 0)
            ],
        }
        undisturbed = PageRenderer()
        self.addCleanup(undisturbed.close)
        for name, read in reads.items():
            with self.subTest(read=name):
                expected = read(undisturbed)
                self.assertTrue(expected)
                self.assertEqual(self._read_while_another_thread_closes(read), expected)

    def test_worker_page_cache_dropped_without_clear_releases_under_the_lock(self):

        cache = PageCache()
        sizes = []
        worker = threading.Thread(
            target=lambda shared: sizes.append(shared.get_page_size(self.pdf_path, 0)),
            args=(cache,),
        )
        with _PdfiumEntries() as opened:
            worker.start()
            worker.join()
        self.assertEqual(sizes, [(200.0, 100.0)])
        self.assertEntryCount(opened, 3)
        with _PdfiumEntries() as dropped:
            del cache
            gc.collect()
        self.assertEntryCount(dropped, 2)

    def test_snap_vector_extraction_holds_the_lock(self):

        source = placement_mode.PdfSnapSource(
            cache_key=("sheet",),
            layer="base",
            file_path=self.pdf_path,
            page_index=0,
            fallback_width_pts=200.0,
            fallback_height_pts=100.0,
            overlay_rect=(0.0, 0.0, 0.0, 0.0),
            overlay_rotation=0.0,
            point_to_ost=1.0,
        )
        with _PdfiumEntries() as probe:
            segments = placement_mode.extract_pdf_snap_segments(source)
        self.assertTrue(segments)
        self.assertLockedEntries(probe)

    def test_ai_takeoff_path_extraction_holds_the_lock(self):

        source = PageCachePdfSource(PageCache())
        with _PdfiumEntries() as probe:
            extraction = source.get_path_segments(self.pdf_path, 0)
            source.release()
        self.assertTrue(extraction.segments)
        self.assertLockedEntries(probe)


if __name__ == "__main__":
    unittest.main()
