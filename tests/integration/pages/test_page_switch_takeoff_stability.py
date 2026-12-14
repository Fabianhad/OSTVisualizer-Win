import os
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtCore, QtWidgets
from shiboken6 import delete, isValid

from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.entities.page import Page
from ost_visualizer.domain.entities.takeoff import Takeoff
from ost_visualizer.domain.services.coordinate_transformation_service import (
    OSTCoordinateSystem,
)
from ost_visualizer.infrastructure.providers import (
    AnnotationItemRenderer,
    ColorService,
    LinearGeometry,
    PageCache,
    PageLoadStrategyService,
    PDFRenderingService,
    TakeoffRenderer,
)
from ost_visualizer.presentation.components.plan_view.view import TakeoffPlanView

CONDITIONS = {
    "lin": Condition(
        uid="lin", name="Wall", ref_no=1, condition_type=Condition.TYPE_LINEAR
    ),
    "area": Condition(
        uid="area", name="Slab", ref_no=2, condition_type=Condition.TYPE_AREA
    ),
}
COLORS = dict.fromkeys(CONDITIONS, "#ff0000")


def _write_pdf(path, media_box, page_extra="", content=b""):
    lines = content or b"0 0 0 RG 4 w 100 100 m 900 700 l S 300 900 m 1500 200 l S\n"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [{media_box}] {page_extra} "
            "/Resources << >> /Contents 4 0 R >>"
        ).encode("ascii"),
        b"<< /Length "
        + str(len(lines)).encode("ascii")
        + b" >>\nstream\n"
        + lines
        + b"endstream",
    ]
    pdf = bytearray(b"%PDF-1.7\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(pdf))
        pdf.extend(f"{number} 0 obj\n".encode("ascii") + body + b"\nendobj\n")
    xref = len(pdf)
    pdf.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for offset in offsets:
        pdf.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    pdf.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode(
            "ascii"
        )
    )
    Path(path).write_bytes(bytes(pdf))


def _takeoffs(page_uid):
    return [
        Takeoff(
            uid="101",
            condition_uid="lin",
            page_uid=page_uid,
            position=[500.0, 400.0, 1500.0, 400.0],
        ),
        Takeoff(
            uid="102",
            condition_uid="lin",
            page_uid=page_uid,
            position=[1200.0, 900.0, 1200.0, 1700.0],
        ),
        Takeoff(
            uid="103",
            condition_uid="area",
            page_uid=page_uid,
            position=[2000.0, 600.0, 2600.0, 600.0, 2600.0, 1300.0, 2000.0, 1300.0],
        ),
    ]


class PageSwitchTakeoffStabilityTests(unittest.TestCase):
    """Switching from a page without takeoffs to a page with takeoffs: every
    takeoff keeps its scene and viewport position from the first painted frame
    (white placeholder) through the PDF frame and after the view settles."""

    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def _view(self, width, height):
        coordinates = OSTCoordinateSystem()
        colors = ColorService()
        cache = PageCache()
        view = TakeoffPlanView(
            colors,
            PDFRenderingService(cache, num_workers=1),
            PageLoadStrategyService(cache),
            TakeoffRenderer(coordinates, colors),
            AnnotationItemRenderer(coordinates),
            LinearGeometry(),
        )
        view.resize(width, height)
        view.show()
        self.app.processEvents()
        return view

    def _release(self, view):
        if isValid(view):
            view.cleanup()
            view.close()
            delete(view)
        self.app.processEvents()

    def _pump(self, view, seconds=30.0):
        deadline = time.time() + seconds
        while view._pending_page_data is not None and time.time() < deadline:
            self.app.processEvents()
            time.sleep(0.005)
        self.assertIsNone(view._pending_page_data, "the page render did not finish")
        for _ in range(20):
            self.app.processEvents()

    def _page(self, uid, name, pdf_kwargs, **page_values):
        path = self.folder / f"{name}.pdf"
        _write_pdf(path, **pdf_kwargs)
        values = {
            "uid": uid,
            "name": name,
            "image_path": str(path),
            "width_pts": 3024.0,
            "height_pts": 2160.0,
            "scale_factor1": 0.125,
            "scale_factor2": 12.0,
        }
        values.update(page_values)
        return Page(**values)

    def _switch_positions(self, start, target, view_size=(1900, 1200)):
        view = self._view(*view_size)
        try:
            return self._measure_switch(view, start, target)
        finally:
            self._release(view)

    def _measure_switch(self, view, start, target):
        view.load_page(start, [], CONDITIONS, COLORS)
        self._pump(view)
        takeoffs = _takeoffs(target.uid)
        frames = []

        def positions(label):
            result = {}
            for takeoff in takeoffs:
                items = [
                    item
                    for item in view._uid_to_items.get(takeoff.uid, [])
                    if item.scene() is view._scene
                ]
                center = items[0].sceneBoundingRect().center()
                point = view.mapFromScene(center)
                result[takeoff.uid] = (
                    round(center.x(), 6),
                    round(center.y(), 6),
                    point.x(),
                    point.y(),
                )
            frames.append((label, result))

        class Probe(QtCore.QObject):
            def eventFilter(self, _obj, event):
                if (
                    event.type() == QtCore.QEvent.Type.Paint
                    and view.current_page_uid == target.uid
                ):
                    positions(
                        "paint with pdf"
                        if view._background_item is not None
                        else "paint with placeholder"
                    )
                return False

        probe = Probe()
        view.viewport().installEventFilter(probe)
        try:
            view.load_page(target, takeoffs, CONDITIONS, COLORS)
            positions("placeholder")
            self._pump(view)
            positions("settled")
        finally:
            view.viewport().removeEventFilter(probe)
        labels = {label for label, _ in frames}
        self.assertIn("paint with placeholder", labels)
        self.assertIn("paint with pdf", labels)
        return frames

    def _assert_stable(self, frames, label=""):
        first_label, first = frames[0]
        for frame_label, frame in frames[1:]:
            for uid, expected in first.items():
                self.assertEqual(
                    frame[uid],
                    expected,
                    f"{label}: takeoff {uid} at {frame_label} vs {first_label}",
                )

    def _real_pages(self, **target_values):
        start = self._page(
            "p2",
            "S102",
            {"media_box": "0 0 3024 2160"},
            zoom_fac=0.1487872340425532,
            current_x=2017.2698412698412,
            current_y=1441.3333333333333,
        )
        target = self._page(
            "p1",
            "S101",
            target_values.pop("pdf", {"media_box": "0 0 3024 2160"}),
            zoom_fac=0.3126915479456018,
            current_x=1654.2180413843057,
            current_y=1407.1502824136023,
        )
        return start, replace(target, **target_values)

    def test_takeoffs_do_not_move_when_the_pdf_replaces_the_placeholder(self):
        start, target = self._real_pages()
        self._assert_stable(self._switch_positions(start, target), "real page")

    def test_takeoffs_do_not_move_at_other_zoom_levels(self):
        for zoom_fac in (0.2, 0.45, 0.9, 2.5):
            with self.subTest(zoom_fac=zoom_fac):
                start, target = self._real_pages(zoom_fac=zoom_fac)
                self._assert_stable(
                    self._switch_positions(start, target), f"zoom {zoom_fac}"
                )

    def test_takeoffs_do_not_move_for_other_page_geometry(self):
        cases = {
            "cropbox offset": {
                "pdf": {
                    "media_box": "0 0 3100 2240",
                    "page_extra": "/CropBox [40 40 3064 2200]",
                }
            },
            "mediabox origin": {"pdf": {"media_box": "50 70 3074 2230"}},
            "pdf rotate 90": {
                "pdf": {"media_box": "0 0 2160 3024", "page_extra": "/Rotate 90"}
            },
            "pdf rotate 180": {
                "pdf": {"media_box": "0 0 3024 2160", "page_extra": "/Rotate 180"}
            },
            "pdf rotate 270": {
                "pdf": {"media_box": "0 0 2160 3024", "page_extra": "/Rotate 270"}
            },
            "user unit 2": {
                "pdf": {"media_box": "0 0 1512 1080", "page_extra": "/UserUnit 2"}
            },
            "stored rotation 90": {"rotation": 90},
            "stored rotation 180": {"rotation": 180},
            "stored rotation 270": {"rotation": 270},
            "flip x": {"flip_x": True},
            "flip y": {"flip_y": True},
            "stored size differs": {"width_pts": 2592.0, "height_pts": 1728.0},
            "small page": {"pdf": {"media_box": "0 0 612 792"}},
            "large page": {"pdf": {"media_box": "0 0 5184 3456"}},
        }
        for label, values in cases.items():
            with self.subTest(case=label):
                start, target = self._real_pages(**dict(values))
                self._assert_stable(self._switch_positions(start, target), label)

    def _frames_for_load(self, view, page, takeoffs, before_load=None):
        frames = []

        def positions(label):
            result = {}
            for takeoff in takeoffs:
                items = [
                    item
                    for item in view._uid_to_items.get(takeoff.uid, [])
                    if item.scene() is view._scene
                ]
                center = items[0].sceneBoundingRect().center()
                point = view.mapFromScene(center)
                result[takeoff.uid] = (
                    round(center.x(), 6),
                    round(center.y(), 6),
                    point.x(),
                    point.y(),
                )
            frames.append((label, result))

        class Probe(QtCore.QObject):
            def eventFilter(self, _obj, event):
                if (
                    event.type() == QtCore.QEvent.Type.Paint
                    and view.current_page_uid == page.uid
                ):
                    positions("paint")
                return False

        probe = Probe()
        view.viewport().installEventFilter(probe)
        try:
            if before_load is not None:
                before_load()
            view.load_page(page, takeoffs, CONDITIONS, COLORS)
            positions("after load_page")
            self._pump(view)
            positions("settled")
        finally:
            view.viewport().removeEventFilter(probe)
        return frames

    def test_the_first_open_of_a_page_keeps_every_frame_stable(self):
        _start, target = self._real_pages()
        view = self._view(1900, 1200)
        try:
            frames = self._frames_for_load(view, target, _takeoffs(target.uid))
        finally:
            self._release(view)
        self._assert_stable(frames, "first open")

    def test_switching_back_and_forth_keeps_every_frame_stable(self):
        start, target = self._real_pages()
        view = self._view(1900, 1200)
        try:
            for round_number in range(3):
                view.load_page(start, [], CONDITIONS, COLORS)
                self._pump(view)
                frames = self._frames_for_load(view, target, _takeoffs(target.uid))
                with self.subTest(round=round_number):
                    self._assert_stable(frames, f"round {round_number}")
        finally:
            self._release(view)

    def test_a_named_view_jump_keeps_every_frame_stable(self):
        start, target = self._real_pages()
        view = self._view(1900, 1200)
        try:
            view.load_page(start, [], CONDITIONS, COLORS)
            self._pump(view)
            frames = self._frames_for_load(
                view,
                target,
                _takeoffs(target.uid),
                before_load=lambda: view.set_view_state_for_next_load(
                    (0.75, 1500.0, 1100.0)
                ),
            )
        finally:
            self._release(view)
        self.assertGreater(len(frames), 2)
        self._assert_stable(frames, "named view")

    def test_rotating_flipping_or_rescaling_the_open_page_keeps_every_frame_stable(
        self,
    ):
        cases = {
            "rotate 90": {"rotation": 90},
            "rotate 270": {"rotation": 270},
            "flip x": {"flip_x": True},
            "flip y": {"flip_y": True},
            "page scale": {"scale_factor1": 0.25, "scale_factor2": 12.0},
        }
        for label, values in cases.items():
            with self.subTest(case=label):
                _start, target = self._real_pages()
                view = self._view(1900, 1200)
                try:
                    view.load_page(target, _takeoffs(target.uid), CONDITIONS, COLORS)
                    self._pump(view)
                    frames = self._frames_for_load(
                        view, replace(target, **values), _takeoffs(target.uid)
                    )
                finally:
                    self._release(view)
                self._assert_stable(frames, label)

    def test_a_bid_reload_of_the_open_page_keeps_every_frame_stable(self):
        _start, target = self._real_pages()
        view = self._view(1900, 1200)
        try:
            view.load_page(target, _takeoffs(target.uid), CONDITIONS, COLORS)
            self._pump(view)
            before = view.transform().m11()
            frames = self._frames_for_load(view, replace(target), _takeoffs(target.uid))
            self.assertEqual(view.transform().m11(), before)
        finally:
            self._release(view)
        self._assert_stable(frames, "reload")

    def test_a_page_opened_at_the_default_auto_zoom_keeps_every_frame_stable(self):
        start, target = self._real_pages(zoom_fac=0.0, current_x=0.0, current_y=0.0)
        view = self._view(1900, 1200)
        try:
            view.load_page(start, [], CONDITIONS, COLORS)
            self._pump(view)
            view.set_default_auto_zoom_level(40)
            frames = self._frames_for_load(view, target, _takeoffs(target.uid))
            self.assertTrue(view.horizontalScrollBar().isVisible())
        finally:
            self._release(view)
        self._assert_stable(frames, "auto zoom")

    def test_a_small_viewport_where_both_pages_need_scroll_bars_stays_stable(self):
        start, target = self._real_pages()
        self._assert_stable(
            self._switch_positions(start, target, view_size=(640, 480)),
            "small viewport",
        )


if __name__ == "__main__":
    unittest.main()
