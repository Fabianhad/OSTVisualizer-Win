import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PySide6 import QtWidgets
from shiboken6 import delete

from ost_visualizer.application.services.export_service import ExportService
from ost_visualizer.application.services.page_visualization_metadata_service import (
    PageVisualizationMetadataService,
)
from ost_visualizer.domain.aggregates.ost_aggregate import OstAggregate
from ost_visualizer.domain.entities.bid import Bid
from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.entities.config import Config
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.domain.entities.page import Page
from ost_visualizer.domain.entities.takeoff import Takeoff
from ost_visualizer.domain.services.project_data_service import ProjectDataService
from ost_visualizer.domain.services.takeoff_service_impl import TakeoffDomainService
from ost_visualizer.infrastructure.visualization_provider import VisualizationProvider
from ost_visualizer.presentation.handlers import export_handler
from ost_visualizer.presentation.handlers.export_handler import ExportHandler
from ost_visualizer.presentation.visualization.pdf import ost_pdf
from tests.helpers.file_in_use import OtherProgram
from tests.integration.rendering.test_overlay_alignment_agreement import _write_pdf

_ONE_PAGE = (
    "The drawing of page {} is not in the HTML file, so the page shows its takeoffs "
    "on a blank sheet. Only PDF drawings that can be opened are put in the file."
)
_PAGES = (
    "The drawings of these pages are not in the HTML file, so the pages show their "
    "takeoffs on a blank sheet: {}. Only PDF drawings that can be opened are put in "
    "the file."
)


def _write_three_pages(path, second_page=b""):
    pages = b"".join(
        b"%d 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 300] %s "
        b"/Resources << >> /Contents %d 0 R >>\nendobj\n"
        b"%d 0 obj\n<< /Length 26 >>\nstream\n0 g 10 10 %3d 10 re f      \nendstream\nendobj\n"
        % (
            3 + 2 * i,
            second_page if i == 1 else b"",
            4 + 2 * i,
            4 + 2 * i,
            20 * (i + 1),
        )
        for i in range(3)
    )
    data = (
        b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R 5 0 R 7 0 R] /Count 3 >>\nendobj\n"
        + pages
    )
    offsets = [data.index(b"%d 0 obj" % n) for n in range(1, 9)]
    xref = len(data)
    data += b"xref\n0 9\n0000000000 65535 f \n"
    data += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    data += b"trailer\n<< /Size 9 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % xref
    Path(path).write_bytes(data)
    return data


class HtmlPagesWithoutADrawingTests(unittest.TestCase):
    """The file is written, then the pages without their drawing are named."""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name in ("plan.pdf", "locked.pdf"):
            _write_pdf(self.folder / name, 400.0, 300.0, [(60.0, 60.0)])
        (self.folder / "damaged.pdf").write_bytes(b"%PDF-1.4 damaged")
        (self.folder / "scan.tif").write_bytes(b"II*\x00")
        self.window = QtWidgets.QWidget()
        self.addCleanup(lambda: delete(self.window))
        self.shown = []

    def page(self, name, drawing, **values):
        return Page(
            uid=f"uid-{name}",
            name=name,
            image_path=drawing and str(self.folder / drawing),
            width_pts=400.0,
            height_pts=300.0,
            scale_factor2=96.0,
            **values,
        )

    def export(self, *pages, format_key="html"):
        model = OstAggregate(SimpleNamespace(current_file_path=None))
        model.bid_conditions = {
            "1": Condition(uid="1", name="Slab", condition_type=1, thickness=6.0)
        }
        data = ProjectDataService(model)
        model.set_pages({page.uid: page for page in pages})
        data.add_takeoffs(
            [
                Takeoff(
                    uid=str(number),
                    condition_uid="1",
                    page_uid=page.uid,
                    position=[0.0, 0.0, 96.0, 0.0, 96.0, 96.0, 0.0, 96.0],
                )
                for number, page in enumerate(pages, start=1)
            ]
        )
        bid = Bid(uid="1", name="Bid")
        target = self.folder / f"bid.{format_key}"
        handler = ExportHandler(
            self.window,
            config_model=SimpleNamespace(snapshot=Config),
            export_service=ExportService(
                VisualizationProvider(TakeoffDomainService()),
                data,
                PageVisualizationMetadataService(data),
            ),
            summary_csv_export_service=None,
            project_data_service=data,
            pdf_exporter=None,
            ost_exporter=None,
            osp_exporter=None,
            database_reader=None,
            deferred_persistence_manager=SimpleNamespace(flush=lambda: True),
        )

        def record(kind):
            def show(parent, title, message):
                self.assertIs(parent, self.window)
                self.assertTrue(target.exists())
                self.shown.append((kind, title, message))

            return show

        self.shown.clear()
        target.unlink(missing_ok=True)
        with (
            patch.object(data, "get_current_bid_ref", lambda: BidRef("a.mdb", "1")),
            patch.object(data, "get_current_bid", lambda: bid),
            patch.object(
                export_handler.QtWidgets.QFileDialog,
                "getSaveFileName",
                return_value=(str(target), ""),
            ),
            patch.object(export_handler, "show_info", record("info")),
            patch.object(export_handler, "show_warning", record("warning")),
            patch.object(export_handler, "show_error", record("error")),
        ):
            handler.export_format(format_key, [page.uid for page in pages])
        return target

    def three_pages(self):
        return [self.page(f"P{i + 1}", "set.pdf", page_index=i) for i in range(3)]

    def warnings(self):
        return [shown[2] for shown in self.shown if shown[0] == "warning"]

    def exported(self, target, count):
        pages = "page" if count == 1 else "pages"
        return (
            "info",
            "Export Complete",
            f"Successfully exported {count} {pages} to {target}",
        )

    def test_an_odd_value_of_one_page_leaves_no_drawing_out(self):
        for odd in (b"/CropBox [0 0 0 0]", b"/Rotate 90.0", b"/UserUnit 0"):
            with self.subTest(odd=odd):
                _write_three_pages(self.folder / "set.pdf", odd)
                self.export(*self.three_pages())
                self.assertEqual(self.warnings(), [])

    def test_only_the_used_pages_are_read(self):
        _write_three_pages(self.folder / "set.pdf")
        read = []

        class Renderer(ost_pdf.PDFRenderer):
            def page_size(self, page_index):
                read.append(page_index)
                return super().page_size(page_index)

        with patch.object(ost_pdf, "PDFRenderer", Renderer):
            self.export(self.three_pages()[1])
        self.assertEqual(self.warnings(), [])
        self.assertEqual(read, [1])

    def test_a_damaged_pdf_does_not_decide_for_the_next_pdf(self):
        self.export(self.page("Bad", "damaged.pdf"), self.page("Good", "plan.pdf"))
        self.assertEqual(self.warnings(), [_ONE_PAGE.format("Bad")])

    def test_every_page_whose_drawing_is_not_in_the_file_is_named_once(self):
        other_program = OtherProgram(self.folder / "locked.pdf")
        self.addCleanup(other_program.let_go)
        pages = (
            self.page("Good", "plan.pdf"),
            self.page("Moved", "missing.pdf"),
            self.page("Damaged", "damaged.pdf"),
            self.page("Locked", "locked.pdf"),
            self.page("Past the end", "plan.pdf", page_index=7),
            self.page("Scan", "scan.tif"),
            self.page(
                "Overlay only",
                None,
                overlay_image_path=str(self.folder / "plan.pdf"),
                image_show_mode=1,
            ),
            self.page("", "scan.tif", page_index=4),
            self.page("Never had one", None),
        )
        target = self.export(*pages)
        names = "Moved, Damaged, Locked, Past the end, Scan, Overlay only, Page 5"
        self.assertEqual(
            self.shown,
            [
                self.exported(target, 9),
                ("warning", "Drawing Left Out", _PAGES.format(names)),
            ],
        )
        text = target.read_text(encoding="utf-8")
        self.assertEqual(text.count('"data_base64":'), 1)
        other_program.let_go()
        self.export(pages[0], pages[3])
        self.assertEqual(self.shown, [self.exported(target, 2)])

    def test_a_single_page_is_named(self):
        target = self.export(self.page("A-101", "missing.pdf"))
        self.assertEqual(
            self.shown,
            [
                self.exported(target, 1),
                ("warning", "Drawing Left Out", _ONE_PAGE.format("A-101")),
            ],
        )

    def test_pages_with_their_drawing_or_without_any_give_no_warning(self):
        pages = (self.page("A", "plan.pdf"), self.page("B", None))
        target = self.export(*pages)
        self.assertEqual(self.shown, [self.exported(target, 2)])

    def test_the_formats_that_never_hold_a_drawing_give_no_warning(self):
        for format_key in ("obj", "dxf", "fbx"):
            with self.subTest(format_key=format_key):
                target = self.export(
                    self.page("A", "missing.pdf"), format_key=format_key
                )
                self.assertEqual(self.shown, [self.exported(target, 1)])

    def test_a_whole_file_names_nobody(self):
        _write_three_pages(self.folder / "set.pdf")
        self.export(*self.three_pages())
        self.assertEqual(self.warnings(), [])

    def test_the_pages_of_a_pdf_that_was_cut_off_are_named(self):
        data = _write_three_pages(self.folder / "set.pdf")
        (self.folder / "set.pdf").write_bytes(data[: data.index(b"xref") - 60])
        self.export(*self.three_pages())
        self.assertEqual(self.warnings(), [_PAGES.format("P1, P2, P3")])

    def test_a_page_the_program_cannot_show_is_the_only_one_named(self):
        _write_three_pages(self.folder / "set.pdf", b"/CropBox [500 500 600 600]")
        self.export(*self.three_pages())
        self.assertEqual(self.warnings(), [_ONE_PAGE.format("P2")])

    def test_a_page_never_gets_the_drawing_of_another_page(self):
        data = _write_three_pages(self.folder / "set.pdf")
        start = data.index(b"3 0 obj")
        (self.folder / "set.pdf").write_bytes(
            data[:start] + b"X" * 30 + data[start + 30 :]
        )
        self.export(*self.three_pages())
        self.assertEqual(self.warnings(), [_PAGES.format("P1, P2, P3")])

    def test_no_warning_after_the_window_closed_during_the_success_message(self):
        window = QtWidgets.QWidget()
        handler = ExportHandler.__new__(ExportHandler)
        handler.window = window
        handler.config_model = SimpleNamespace(snapshot=lambda: None)
        handler.export_service = SimpleNamespace(
            export=lambda config, request: SimpleNamespace(
                success=True, page_count=1, pages_without_drawing=("A",)
            )
        )
        with (
            patch.object(export_handler, "show_info", lambda *a: delete(window)),
            patch.object(export_handler, "show_warning") as warning,
        ):
            handler._execute_export(SimpleNamespace(filename="a.html"))
        warning.assert_not_called()


if __name__ == "__main__":
    unittest.main()
