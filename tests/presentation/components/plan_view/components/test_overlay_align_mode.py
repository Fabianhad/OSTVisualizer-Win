import math
import unittest
from unittest.mock import Mock, patch

from PySide6 import QtCore
from PySide6.QtGui import (
    QColor,
    QImage,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPalette,
    QPixmap,
)
from PySide6.QtWidgets import (
    QApplication,
    QGraphicsItem,
    QGraphicsPixmapItem,
    QLabel,
)
from shiboken6 import delete

from ost_visualizer.domain.entities.page import Page
from ost_visualizer.domain.services.dimension_format_service import inches_to_display
from ost_visualizer.domain.services.overlay_alignment import (
    initial_page_overlay_placement,
    overlay_is_at_initial_placement,
    overlay_storage_for,
    page_overlay_placement,
    solve_overlay_alignment,
)
from ost_visualizer.presentation import texts
from ost_visualizer.presentation.components.plan_view.components.graphics_items import (
    ImageBackgroundItem,
)
from ost_visualizer.presentation.components.plan_view.components.overlay_align_mode import (
    AlignmentMarkerItem,
)
from ost_visualizer.presentation.components.plan_view.view import TakeoffPlanView
from ost_visualizer.presentation.managers.shortcut_registry import (
    KEY_APPLY_OVERLAY_ALIGNMENT,
    KEY_APPLY_OVERLAY_ALIGNMENT_KEYPAD,
    KEY_CANCEL,
    KEY_REMOVE_ALIGNMENT_POINT,
)
from ost_visualizer.presentation.modes.cursor import (
    CURSOR_MODE_ALIGN_OVERLAY,
    CURSOR_MODE_SELECT,
)
from ost_visualizer.presentation.scene.plan_view_z_order import FOREGROUND_OVERLAY_Z
from ost_visualizer.presentation.utils.image_show_mode import (
    SHOW_ORIGINAL,
    SHOW_OVERLAY,
)
from tests.presentation.components.plan_view.overlay_support import (
    FakeAnnotationRenderer,
    FakeColorService,
    FakeLinearGeometry,
    FakeLoadCoordinator,
    FakeRenderingService,
    FakeTakeoffRenderer,
)

_WARNING = (
    "ost_visualizer.presentation.components.plan_view.components."
    "overlay_align_mode.show_warning"
)
_RECT = (0.0, 0.0, 768.0, 960.0)
_PAGE_BOUNDS = (0.0, 0.0, 612.0, 792.0)
_DRAWING_TINT = (255, 80, 80)
_OVERLAY_MARKER_COLOR = (40, 40, 230)
_DRAWING_MARKER_COLOR = (220, 30, 30)
_HALF_BRIGHT = 128


def _page(**changes):
    values = {
        "uid": "p1",
        "name": "P1",
        "width_pts": 612.0,
        "height_pts": 792.0,
        "scale_factor1": 0.125,
        "scale_factor2": 12.0,
        "overlay_image_path": "overlay.pdf",
        "overlay_rect": _RECT,
    }
    values.update(changes)
    return Page(**values)


def _key_event(key):
    return QKeyEvent(
        QtCore.QEvent.Type.KeyPress, key, QtCore.Qt.KeyboardModifier.NoModifier
    )


def _mouse_event(kind, x, y, button, buttons):
    return QMouseEvent(
        kind,
        QtCore.QPointF(x, y),
        QtCore.QPointF(x, y),
        button,
        buttons,
        QtCore.Qt.KeyboardModifier.NoModifier,
    )


class _AlignFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _view(self, page=None, *, editing=True):
        view = TakeoffPlanView(
            color_service=FakeColorService(),
            rendering_service=FakeRenderingService(),
            load_coordinator=FakeLoadCoordinator(),
            takeoff_renderer=FakeTakeoffRenderer(),
            annotation_renderer=FakeAnnotationRenderer(),
            linear_geometry=FakeLinearGeometry(),
        )
        owned = [view]

        def clear():
            return owned.clear()

        view.destroyed.connect(clear)

        def release_view():
            if owned:
                view.cleanup()
                delete(owned[0])

        self.addCleanup(release_view)
        view.set_editing_enabled(editing)
        view.resize(400, 300)
        page = page or _page()
        view._current_page = page
        view._current_bid_page_uid = page.uid
        view._scene_scale = 2.0
        self.saved = []
        view.set_overlay_placement_save_handler(
            lambda rect, rotation, resized: (
                self.saved.append((rect, rotation, resized)) or True
            )
        )
        return view, page

    def _start(self, page=None):
        view, page = self._view(page)
        self.assertTrue(view.start_overlay_alignment())
        return view, page

    def _start_with_a_pair(self):
        view, page = self._start()
        view.add_overlay_alignment_point((100.0, 100.0))
        view.add_overlay_alignment_point((130.0, 90.0))
        return view, page

    def _expected(self, page, pairs):
        start = page_overlay_placement(page)
        return solve_overlay_alignment(start, pairs, _PAGE_BOUNDS)

    def _pick_pairs(self, view, page, pairs):
        start = page_overlay_placement(page)
        for feature, drawing_point in pairs:
            shown = view._overlay_align_placement.to_page(*start.to_overlay(*feature))
            view.add_overlay_alignment_point(shown)
            view.add_overlay_alignment_point(drawing_point)

    def _preview(self, view):
        return (
            view._overlay_move_preview_rect,
            view._overlay_move_preview_rotation,
        )

    def _assert_preview(self, view, page, placement):
        storage = overlay_storage_for(page, placement)
        rect, rotation = self._preview(view)
        for actual, expected in zip(rect, storage.rect, strict=False):
            self.assertAlmostEqual(actual, expected, places=6)
        self.assertAlmostEqual(rotation, storage.rotation, places=9)


class StartTests(_AlignFixture):
    def test_start_needs_editing_rights(self):
        view, _ = self._view(editing=False)
        self.assertFalse(view.start_overlay_alignment())
        self.assertNotEqual(view._cursor_mode, CURSOR_MODE_ALIGN_OVERLAY)

    def test_start_needs_an_overlay_with_a_calibrated_scale(self):
        for page in (
            _page(overlay_image_path=""),
            _page(scale_factor1=0.0),
            _page(overlay_rect=(0.0, 0.0, 0.0, 960.0)),
        ):
            with self.subTest(page=page):
                view, _ = self._view(page)
                self.assertFalse(view.can_align_overlay_image())
                self.assertFalse(view.start_overlay_alignment())
                self.assertNotEqual(view._cursor_mode, CURSOR_MODE_ALIGN_OVERLAY)

    def test_start_enters_align_mode_and_asks_for_the_first_overlay_point(self):
        view, _ = self._start()
        modes = []
        view.cursor_mode_change_requested.connect(modes.append)
        self.assertEqual(view._cursor_mode, CURSOR_MODE_ALIGN_OVERLAY)
        self.assertIn(
            texts.PLAN_VIEW_ALIGN_STEP_OVERLAY_POINT.format(number=1),
            view.overlay_alignment_status_text(),
        )
        self.assertIn(texts.PLAN_VIEW_ALIGN_HINT, view.overlay_alignment_status_text())
        self.assertEqual(self._preview(view), (_RECT, 0.0))
        self.assertTrue(view._overlay_move_suppresses_normal_tiles())
        self.assertEqual(
            view._rendering_service.overlay_requests[-1][1]["page"].image_show_mode,
            2,
        )

    def test_the_status_banner_follows_the_tooltip_palette(self):
        view, _ = self._start()
        banner = view._overlay_align_banner
        self.assertTrue(banner.isVisible() or not view.isVisible())
        self.assertEqual(banner.backgroundRole(), QPalette.ColorRole.ToolTipBase)
        self.assertEqual(banner.foregroundRole(), QPalette.ColorRole.ToolTipText)
        self.assertTrue(banner.autoFillBackground())

    def test_start_leaves_the_other_tools(self):
        view, _ = self._view()
        view._selected_uids.add("t1")
        view.start_overlay_alignment()
        self.assertEqual(set(view._selected_uids), set())

    def test_the_drawing_is_tinted_only_during_an_alignment(self):
        for show_mode in (SHOW_ORIGINAL, SHOW_OVERLAY):
            with self.subTest(show_mode):
                view, _ = self._start(
                    _page(image_path="base.pdf", image_show_mode=show_mode)
                )
                requests = view._rendering_service.page_requests
                self.assertEqual(requests[-1][1]["tint_rgb"], _DRAWING_TINT)
                view.cancel_overlay_move_mode()
                view.show_overlay_move_handle()
                view._start_overlay_move_preview_setup(_RECT)
                self.assertIsNone(requests[-1][1]["tint_rgb"])


class PointOrderTests(_AlignFixture):
    def test_points_alternate_between_the_overlay_and_the_drawing(self):
        view, page = self._start()
        self.assertTrue(view.add_overlay_alignment_point((100.0, 100.0)))
        self.assertIn(
            texts.PLAN_VIEW_ALIGN_STEP_DRAWING_POINT.format(number=1),
            view.overlay_alignment_status_text(),
        )
        self.assertEqual(
            [(m.side, m.number) for m in view._overlay_align_marker_items],
            [("overlay", 1)],
        )
        self.assertEqual(self._preview(view), (_RECT, 0.0))
        self.assertTrue(view.add_overlay_alignment_point((130.0, 90.0)))
        self.assertEqual(
            [(m.side, m.number) for m in view._overlay_align_marker_items],
            [("overlay", 1), ("drawing", 1)],
        )
        self.assertIn(
            texts.PLAN_VIEW_ALIGN_STEP_READY.format(number=2),
            view.overlay_alignment_status_text(),
        )
        rect, rotation = self._preview(view)
        for actual, expected in zip(
            rect, (40.0, -40.0 / 3.0, 768.0, 960.0), strict=False
        ):
            self.assertAlmostEqual(actual, expected, places=9)
        self.assertAlmostEqual(rotation, 0.0, places=12)
        self.assertEqual(page.overlay_rect, _RECT)
        self.assertEqual(self.saved, [])

    def test_two_pairs_preview_the_exact_similarity(self):
        view, page = self._start()
        pairs = [((100.0, 100.0), (120.0, 110.0)), ((500.0, 100.0), (515.0, 150.0))]
        self._pick_pairs(view, page, pairs)
        self._assert_preview(view, page, self._expected(page, pairs).placement)

    def test_three_pairs_preview_the_fit_and_show_the_average_error(self):
        view, page = self._start()
        pairs = [
            ((100.0, 100.0), (110.0, 105.0)),
            ((500.0, 120.0), (512.0, 128.0)),
            ((300.0, 600.0), (318.0, 600.0)),
        ]
        self._pick_pairs(view, page, pairs)
        result = self._expected(page, pairs)
        self._assert_preview(view, page, result.placement)
        self.assertGreater(result.mean_error, 0.5)
        inches = result.mean_error / 72.0 * 96.0
        self.assertIn(
            texts.PLAN_VIEW_ALIGN_AVERAGE_ERROR.format(
                length=inches_to_display(inches)
            ),
            view.overlay_alignment_status_text().split("\n"),
        )
        self.assertIn(
            texts.PLAN_VIEW_ALIGN_STEP_ALL_POINTS, view.overlay_alignment_status_text()
        )
        self.assertGreater(inches, 1.0)
        self.assertFalse(view.add_overlay_alignment_point((50.0, 50.0)))
        self.assertEqual(len(view._overlay_align_marker_items), 6)

    def test_an_exact_fit_reports_less_than_a_sixteenth(self):
        view, _ = self._start()
        view.add_overlay_alignment_point((100.0, 100.0))
        view.add_overlay_alignment_point((130.0, 90.0))
        self.assertIn(
            texts.PLAN_VIEW_ALIGN_AVERAGE_ERROR_BELOW_A_SIXTEENTH,
            view.overlay_alignment_status_text(),
        )

    def test_overlay_points_after_a_preview_are_read_on_the_moved_overlay(self):
        view, page = self._start()
        view.add_overlay_alignment_point((100.0, 100.0))
        view.add_overlay_alignment_point((130.0, 90.0))
        view.add_overlay_alignment_point((530.0, 90.0))
        view.add_overlay_alignment_point((530.0, 90.0))
        self.assertEqual(view.overlay_alignment_status_text().count("error"), 1)
        expected = self._expected(
            page,
            [((100.0, 100.0), (130.0, 90.0)), ((500.0, 100.0), (530.0, 90.0))],
        )
        self._assert_preview(view, page, expected.placement)
        self.assertAlmostEqual(expected.placement.rotation, 0.0, places=12)

    def test_markers_on_the_overlay_follow_the_preview(self):
        view, _ = self._start()
        view.add_overlay_alignment_point((100.0, 100.0))
        marker = view._overlay_align_marker_items[0]
        self.assertAlmostEqual(marker.pos().x(), 200.0)
        self.assertAlmostEqual(marker.pos().y(), 200.0)
        view.add_overlay_alignment_point((130.0, 90.0))
        self.assertAlmostEqual(marker.pos().x(), 260.0)
        self.assertAlmostEqual(marker.pos().y(), 180.0)
        drawing = view._overlay_align_marker_items[1]
        self.assertAlmostEqual(drawing.pos().x(), 260.0)
        self.assertAlmostEqual(drawing.pos().y(), 180.0)
        self.assertNotEqual(marker.color, drawing.color)

    def test_the_banner_shows_the_current_step_after_every_point(self):
        view, _ = self._start()
        banner = view._overlay_align_banner
        self.assertEqual(banner.text(), view.overlay_alignment_status_text())
        for point in (
            (100.0, 100.0),
            (130.0, 90.0),
            (600.0, 780.0),
            (530.0, 90.0),
            (900.0, 100.0),
            (530.0, 95.0),
        ):
            with self.subTest(point):
                view.add_overlay_alignment_point(point)
                self.assertEqual(banner.text(), view.overlay_alignment_status_text())
        view.remove_last_overlay_alignment_point()
        self.assertEqual(banner.text(), view.overlay_alignment_status_text())

    def test_the_whole_banner_text_fits_after_every_step(self):
        view, _ = self._view()
        view.show()
        self.assertTrue(view.start_overlay_alignment())
        banner = view._overlay_align_banner
        for point in (None, (100.0, 100.0), (130.0, 90.0), (600.0, 780.0)):
            with self.subTest(point):
                if point is not None:
                    view.add_overlay_alignment_point(point)
                self.assertTrue(banner.wordWrap())
                self.assertGreaterEqual(
                    banner.height(), banner.heightForWidth(banner.width())
                )

    def test_markers_lie_above_the_drawing_in_the_color_of_their_side(self):
        view, _ = self._start_with_a_pair()
        view.add_overlay_alignment_point((530.0, 90.0))
        items = view._overlay_align_marker_items
        self.assertEqual(
            [(item.side, item.number, item.color) for item in items],
            [
                ("overlay", 1, QColor(*_OVERLAY_MARKER_COLOR)),
                ("drawing", 1, QColor(*_DRAWING_MARKER_COLOR)),
                ("overlay", 2, QColor(*_OVERLAY_MARKER_COLOR)),
            ],
        )
        for item in items:
            self.assertIs(item.scene(), view._scene)
            self.assertGreater(item.zValue(), FOREGROUND_OVERLAY_Z)
            self.assertTrue(
                item.flags() & QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations
            )

    def test_a_marker_paints_a_cross_and_its_number_inside_its_bounds(self):
        item = AlignmentMarkerItem("drawing", 2, _DRAWING_MARKER_COLOR)
        black = QColor(0, 0, 0)
        image = QImage(100, 100, QImage.Format.Format_RGB32)
        image.fill(black)
        painter = QPainter(image)
        painter.translate(50, 50)
        item.paint(painter, None)
        painter.end()
        painted = [
            QtCore.QPointF(x - 50, y - 50)
            for x in range(100)
            for y in range(100)
            if image.pixelColor(x, y) != black
        ]
        for arm in ((0, 0), (-6, -6), (6, 6), (-6, 6), (6, -6)):
            self.assertIn(QtCore.QPointF(*arm), painted)
        bounds = item.boundingRect()
        self.assertTrue(all(bounds.contains(point) for point in painted))
        recorder = Mock()
        item.paint(recorder, None)
        self.assertEqual(
            {call.args[-1] for call in recorder.drawText.call_args_list}, {"2"}
        )

    def test_the_preview_picture_follows_the_fit(self):
        view, page = self._start()
        picture = QGraphicsPixmapItem(QPixmap(100, 100))
        view._scene.addItem(picture)
        view._overlay_move_preview_overlay_item = picture
        pairs = [((100.0, 100.0), (120.0, 110.0)), ((500.0, 100.0), (515.0, 150.0))]
        self._pick_pairs(view, page, pairs)
        placement = self._expected(page, pairs).placement
        self.assertGreater(abs(placement.rotation), 0.05)
        for across, down in ((0.0, 0.0), (1.0, 0.0), (0.0, 1.0)):
            with self.subTest(corner=(across, down)):
                shown = picture.transform().map(
                    QtCore.QPointF(across * 100, down * 100)
                )
                x, y = placement.to_page(across, down)
                self.assertAlmostEqual(shown.x(), x * 2.0, places=4)
                self.assertAlmostEqual(shown.y(), y * 2.0, places=4)

    def test_a_marker_number_is_drawn_in_its_color_on_white_paper(self):
        item = AlignmentMarkerItem("drawing", 2, _DRAWING_MARKER_COLOR)
        image = QImage(100, 100, QImage.Format.Format_RGB32)
        image.fill(QColor(255, 255, 255))
        painter = QPainter(image)
        painter.translate(50, 50)
        item.paint(painter, None)
        painter.end()
        number = [image.pixelColor(x, y) for x in range(58, 78) for y in range(24, 41)]
        self.assertTrue(any(color.green() < _HALF_BRIGHT for color in number))


class RejectionTests(_AlignFixture):
    def test_an_overlay_point_outside_the_overlay_is_not_added(self):
        view, _ = self._start()
        self.assertFalse(view.add_overlay_alignment_point((600.0, 760.0)))
        self.assertEqual(view._overlay_align_marker_items, [])
        self.assertIn(
            texts.PLAN_VIEW_ALIGN_MESSAGE_POINT_OUTSIDE_THE_OVERLAY,
            view.overlay_alignment_status_text(),
        )

    def test_a_drawing_point_outside_the_page_is_not_added(self):
        view, _ = self._start()
        view.add_overlay_alignment_point((100.0, 100.0))
        self.assertFalse(view.add_overlay_alignment_point((700.0, 100.0)))
        self.assertEqual(len(view._overlay_align_marker_items), 1)
        self.assertIn(
            texts.PLAN_VIEW_ALIGN_MESSAGE_POINT_OUTSIDE_THE_DRAWING,
            view.overlay_alignment_status_text(),
        )

    def test_the_drawing_not_its_stored_size_decides_what_is_outside_the_page(self):
        for width, height, inside, outside in (
            (650.0, 830.0, (640.0, 820.0), (651.0, 820.0)),
            (650.0, 830.0, (640.0, 820.0), (640.0, 831.0)),
            (650.0, 830.0, (640.0, 820.0), (-1.0, 820.0)),
            (650.0, 830.0, (640.0, 820.0), (640.0, -1.0)),
            (580.0, 760.0, (570.0, 750.0), (600.0, 750.0)),
            (580.0, 760.0, (570.0, 750.0), (570.0, 780.0)),
        ):
            with self.subTest(size=(width, height), outside=outside):
                view, _ = self._view()
                view._ensure_page_canvas(width * 2.0, height * 2.0)
                self.assertTrue(view.start_overlay_alignment())
                view.add_overlay_alignment_point((500.0, 700.0))
                self.assertFalse(view.add_overlay_alignment_point(outside))
                self.assertIn(
                    texts.PLAN_VIEW_ALIGN_MESSAGE_POINT_OUTSIDE_THE_DRAWING,
                    view.overlay_alignment_status_text(),
                )
                self.assertTrue(view.add_overlay_alignment_point(inside))
                self.assertEqual(len(view._complete_overlay_align_pairs()), 1)

    def test_the_whole_drawing_shown_for_an_overlay_alone_takes_points(self):
        for width, height, inside, outside in (
            (612.0, 900.0, (600.0, 890.0), (600.0, 902.0)),
            (612.0, 900.0, (600.0, 890.0), (614.0, 890.0)),
            (700.0, 792.0, (690.0, 780.0), (702.0, 780.0)),
            (612.0, 600.0, (600.0, 780.0), (600.0, 794.0)),
        ):
            with self.subTest(size=(width, height), outside=outside):
                view, _ = self._view(_page(image_show_mode=SHOW_OVERLAY))
                view._ensure_page_canvas(612.0 * 2.0, 792.0 * 2.0)
                self.assertTrue(view.start_overlay_alignment())
                view._overlay_move_preview_base_item = ImageBackgroundItem(
                    QImage(1, 1, QImage.Format.Format_RGB32), width * 2.0, height * 2.0
                )
                view.add_overlay_alignment_point((500.0, 700.0))
                self.assertFalse(view.add_overlay_alignment_point(outside))
                self.assertIn(
                    texts.PLAN_VIEW_ALIGN_MESSAGE_POINT_OUTSIDE_THE_DRAWING,
                    view.overlay_alignment_status_text(),
                )
                self.assertTrue(view.add_overlay_alignment_point(inside))
                self.assertEqual(len(view._complete_overlay_align_pairs()), 1)

    def test_a_deleted_drawing_leaves_the_page_to_take_points(self):
        view, _ = self._start(_page(image_show_mode=SHOW_OVERLAY))
        drawing = ImageBackgroundItem(
            QImage(1, 1, QImage.Format.Format_RGB32), 1224.0, 1800.0
        )
        view._overlay_move_preview_base_item = drawing
        delete(drawing)
        view.add_overlay_alignment_point((500.0, 700.0))
        self.assertFalse(view.add_overlay_alignment_point((600.0, 890.0)))
        self.assertTrue(view.add_overlay_alignment_point((600.0, 780.0)))

    def test_a_rejected_pair_is_dropped_and_the_last_good_preview_stays(self):
        view, _ = self._start()
        view.add_overlay_alignment_point((100.0, 100.0))
        view.add_overlay_alignment_point((130.0, 90.0))
        good = self._preview(view)
        view.add_overlay_alignment_point((133.0, 90.0))
        self.assertFalse(view.add_overlay_alignment_point((300.0, 300.0)))
        self.assertIn(
            texts.PLAN_VIEW_ALIGN_MESSAGE_POINTS_TOO_CLOSE,
            view.overlay_alignment_status_text(),
        )
        self.assertEqual(len(view._overlay_align_marker_items), 2)
        self.assertEqual(self._preview(view), good)
        self.assertIn(
            texts.PLAN_VIEW_ALIGN_STEP_READY.format(number=2),
            view.overlay_alignment_status_text(),
        )

    def test_each_rejection_has_a_plain_message(self):
        view, _ = self._start()
        cases = [
            (
                [
                    ((100.0, 100.0), (100.0, 100.0)),
                    ((500.0, 100.0), (500.0, 100.0)),
                    ((300.0, 101.0), (300.0, 101.0)),
                ],
                texts.PLAN_VIEW_ALIGN_MESSAGE_POINTS_IN_A_LINE,
            ),
            (
                [
                    ((100.0, 100.0), (100.0, 100.0)),
                    ((500.0, 100.0), (500.0, 100.0)),
                    ((300.0, 600.0), (300.0, 50.0)),
                ],
                texts.PLAN_VIEW_ALIGN_MESSAGE_POINTS_IN_A_DIFFERENT_ORDER,
            ),
            (
                [((100.0, 100.0), (100.0, 100.0)), ((120.0, 100.0), (600.0, 100.0))],
                texts.PLAN_VIEW_ALIGN_MESSAGE_THESE_POINTS_WOULD_STRETCH_THE_OVERLAY,
            ),
        ]
        for pairs, message in cases:
            with self.subTest(message=message):
                view.cancel_overlay_move_mode(restore_preview=True)
                self.assertTrue(view.start_overlay_alignment())
                accepted = []
                for overlay_point, drawing_point in pairs:
                    accepted.append(view.add_overlay_alignment_point(overlay_point))
                    accepted.append(view.add_overlay_alignment_point(drawing_point))
                self.assertFalse(accepted[-1])
                self.assertIn(message, view.overlay_alignment_status_text())
                self.assertEqual(
                    len(view._overlay_align_marker_items), 2 * len(pairs) - 2
                )

    def test_points_on_an_edge_are_added_and_points_past_it_are_not(self):
        start = page_overlay_placement(_page())
        for side, width, height in (
            ("overlay", start.width, start.height),
            ("drawing", 612.0, 792.0),
        ):
            for point, past in (
                ((0.0, 100.0), (-1, 0)),
                ((width, 100.0), (1, 0)),
                ((100.0, 0.0), (0, -1)),
                ((100.0, height), (0, 1)),
            ):
                for distance, added in ((0.4, True), (2.0, False)):
                    with self.subTest(side=side, past=past, distance=distance):
                        view, _ = self._start()
                        if side == "drawing":
                            view.add_overlay_alignment_point((100.0, 100.0))
                        count = len(view._overlay_align_marker_items)
                        x = point[0] + past[0] * distance
                        y = point[1] + past[1] * distance
                        self.assertEqual(
                            view.add_overlay_alignment_point((x, y)), added
                        )
                        self.assertEqual(
                            len(view._overlay_align_marker_items), count + added
                        )

    def test_a_point_that_is_not_a_position_is_not_added(self):
        view, _ = self._start()
        for point in ((math.nan, 1.0), (1.0, math.inf), (None, 1.0), (1.0,)):
            with self.subTest(point):
                self.assertFalse(view.add_overlay_alignment_point(point))
                self.assertIn(
                    texts.PLAN_VIEW_ALIGN_MESSAGE_THE_POINT_COULD_NOT_BE_READ,
                    view.overlay_alignment_status_text(),
                )

    def test_a_refusal_goes_away_with_the_next_good_step(self):
        view, _ = self._start()
        outside_overlay = texts.PLAN_VIEW_ALIGN_MESSAGE_POINT_OUTSIDE_THE_OVERLAY
        outside_drawing = texts.PLAN_VIEW_ALIGN_MESSAGE_POINT_OUTSIDE_THE_DRAWING
        view.add_overlay_alignment_point((600.0, 780.0))
        self.assertIn(outside_overlay, view.overlay_alignment_status_text())
        view.add_overlay_alignment_point((100.0, 100.0))
        self.assertNotIn(outside_overlay, view.overlay_alignment_status_text())
        view.add_overlay_alignment_point((900.0, 100.0))
        self.assertIn(outside_drawing, view.overlay_alignment_status_text())
        view.add_overlay_alignment_point((130.0, 90.0))
        self.assertNotIn(outside_drawing, view.overlay_alignment_status_text())
        view.add_overlay_alignment_point((530.0, 90.0))
        view.add_overlay_alignment_point((900.0, 100.0))
        self.assertIn(outside_drawing, view.overlay_alignment_status_text())
        view.remove_last_overlay_alignment_point()
        self.assertNotIn(outside_drawing, view.overlay_alignment_status_text())

    def test_a_refusal_after_a_fit_replaces_the_error_line(self):
        view, _ = self._start_with_a_pair()
        view.add_overlay_alignment_point((600.0, 780.0))
        self.assertEqual(
            view.overlay_alignment_status_text().split("\n"),
            [
                texts.PLAN_VIEW_ALIGN_STEP_READY.format(number=2),
                texts.PLAN_VIEW_ALIGN_MESSAGE_POINT_OUTSIDE_THE_OVERLAY,
                *texts.PLAN_VIEW_ALIGN_HINT.split("\n"),
            ],
        )


class RemoveAndCancelTests(_AlignFixture):
    def test_backspace_removes_the_last_point_and_restores_the_preview(self):
        view, _ = self._start()
        view.add_overlay_alignment_point((100.0, 100.0))
        view.add_overlay_alignment_point((130.0, 90.0))
        view.keyPressEvent(_key_event(KEY_REMOVE_ALIGNMENT_POINT))
        self.assertEqual(len(view._overlay_align_marker_items), 1)
        self.assertEqual(self._preview(view), (_RECT, 0.0))
        self.assertIn(
            texts.PLAN_VIEW_ALIGN_STEP_DRAWING_POINT.format(number=1),
            view.overlay_alignment_status_text(),
        )
        self.assertTrue(view.remove_last_overlay_alignment_point())
        self.assertEqual(view._overlay_align_marker_items, [])
        self.assertFalse(view.remove_last_overlay_alignment_point())
        self.assertTrue(view.add_overlay_alignment_point((100.0, 100.0)))
        self.assertTrue(view.add_overlay_alignment_point((110.0, 100.0)))

    def test_backspace_before_the_mouse_was_over_the_page_removes_the_point(self):
        view, _ = self._start()
        view.show()
        view.add_overlay_alignment_point((100.0, 100.0))
        self.assertIsNone(view._last_mouse_vp_pos)
        view.keyPressEvent(_key_event(KEY_REMOVE_ALIGNMENT_POINT))
        self.assertEqual(view._overlay_align_marker_items, [])

    def test_backspace_after_two_pairs_shows_the_first_pair_again(self):
        view, _ = self._start_with_a_pair()
        first_preview = self._preview(view)
        view.add_overlay_alignment_point((530.0, 90.0))
        view.add_overlay_alignment_point((530.0, 95.0))
        removed = view._overlay_align_marker_items[-1]
        self.assertNotEqual(self._preview(view), first_preview)
        self.assertTrue(view.remove_last_overlay_alignment_point())
        self.assertEqual(self._preview(view), first_preview)
        self.assertIn(
            texts.PLAN_VIEW_ALIGN_AVERAGE_ERROR_BELOW_A_SIXTEENTH,
            view.overlay_alignment_status_text(),
        )
        items = view._overlay_align_marker_items
        self.assertEqual(
            [(item.side, item.number) for item in items],
            [("overlay", 1), ("drawing", 1), ("overlay", 2)],
        )
        self.assertTrue(all(item.scene() is view._scene for item in items))
        self.assertIsNone(removed.scene())

    def test_a_reset_during_an_alignment_ends_it_and_shows_the_added_placement(self):
        view, page = self._start()
        page.deskew_rotation_overlay = 0.003
        view.add_overlay_alignment_point((100.0, 100.0))
        view.add_overlay_alignment_point((130.0, 90.0))
        scene_items = list(view._overlay_align_marker_items)
        view._force_reload_current_page_visuals = lambda: True
        initial = initial_page_overlay_placement(page)
        view.cancel_overlay_move_mode()
        self.assertTrue(
            view.project_overlay_placement(
                page.uid, initial.rect, initial.rotation, initial.deskew
            )
        )
        self.assertFalse(view.overlay_alignment_active())
        self.assertEqual(view._cursor_mode, CURSOR_MODE_SELECT)
        self.assertTrue(all(item.scene() is None for item in scene_items))
        self.assertFalse(view._overlay_align_banner.isVisible())
        self.assertTrue(overlay_is_at_initial_placement(page))
        self.assertEqual(self.saved, [])

    def test_escape_cancels_and_keeps_the_saved_placement(self):
        view, page = self._start()
        view.add_overlay_alignment_point((100.0, 100.0))
        view.add_overlay_alignment_point((130.0, 90.0))
        scene_items = list(view._overlay_align_marker_items)
        view.keyPressEvent(_key_event(KEY_CANCEL))
        self.assertEqual(view._cursor_mode, CURSOR_MODE_SELECT)
        self.assertEqual(page.overlay_rect, _RECT)
        self.assertEqual(page.overlay_rotation, 0.0)
        self.assertEqual(self.saved, [])
        self.assertEqual(view._overlay_align_marker_items, [])
        self.assertTrue(all(item.scene() is None for item in scene_items))
        self.assertFalse(view._overlay_align_banner.isVisible())
        self.assertIsNone(view._overlay_move_preview_rotation)
        self.assertFalse(view._overlay_move_suppresses_normal_tiles())

    def test_leaving_editing_or_another_tool_cancels_the_flow(self):
        for leave in (
            lambda view: view.set_editing_enabled(False),
            lambda view: view.set_cursor_mode(CURSOR_MODE_SELECT),
            lambda view: view.prepare_for_authoritative_refresh(),
        ):
            with self.subTest(leave=leave):
                view, _ = self._start()
                view.add_overlay_alignment_point((100.0, 100.0))
                leave(view)
                self.assertNotEqual(view._cursor_mode, CURSOR_MODE_ALIGN_OVERLAY)
                self.assertEqual(view._overlay_align_marker_items, [])
                self.assertFalse(view.overlay_alignment_active())

    def test_restarting_starts_from_an_empty_point_list(self):
        view, _ = self._start()
        view.add_overlay_alignment_point((100.0, 100.0))
        self.assertTrue(view.start_overlay_alignment())
        self.assertEqual(view._overlay_align_marker_items, [])

    def test_removing_the_only_drawing_point_leaves_no_message(self):
        view, _ = self._start_with_a_pair()
        view.remove_last_overlay_alignment_point()
        self.assertEqual(
            view.overlay_alignment_status_text().split("\n"),
            [
                texts.PLAN_VIEW_ALIGN_STEP_DRAWING_POINT.format(number=1),
                *texts.PLAN_VIEW_ALIGN_HINT.split("\n"),
            ],
        )


class ApplyTests(_AlignFixture):
    def test_enter_without_a_pair_shows_a_validation_warning(self):
        view, _ = self._start()
        view.add_overlay_alignment_point((100.0, 100.0))
        with patch(_WARNING) as warning:
            view.keyPressEvent(_key_event(KEY_APPLY_OVERLAY_ALIGNMENT))
        warning.assert_called_once()
        args, kwargs = warning.call_args
        self.assertEqual(args[1], texts.PLAN_VIEW_VIEW_TITLE_ALIGN_OVERLAY_IMAGE)
        self.assertEqual(
            args[2], texts.PLAN_VIEW_ALIGN_MESSAGE_CLICK_A_POINT_ON_THE_OVERLAY
        )
        self.assertTrue(kwargs.get("validation"))
        self.assertEqual(view._cursor_mode, CURSOR_MODE_ALIGN_OVERLAY)
        self.assertEqual(self.saved, [])

    def test_enter_saves_the_fitted_placement_and_leaves_the_mode(self):
        for key in (KEY_APPLY_OVERLAY_ALIGNMENT, KEY_APPLY_OVERLAY_ALIGNMENT_KEYPAD):
            with self.subTest(key=key):
                view, page = self._start()
                pairs = [
                    ((100.0, 100.0), (120.0, 110.0)),
                    ((500.0, 100.0), (515.0, 150.0)),
                ]
                self._pick_pairs(view, page, pairs)
                view.add_overlay_alignment_point((300.0, 500.0))
                storage = overlay_storage_for(
                    page, self._expected(page, pairs).placement
                )
                view._force_reload_current_page_visuals = lambda: True
                view.keyPressEvent(_key_event(key))
                self.assertEqual(len(self.saved), 1)
                rect, rotation, resized = self.saved[0]
                for actual, expected in zip(rect, storage.rect, strict=False):
                    self.assertAlmostEqual(actual, expected, places=6)
                self.assertAlmostEqual(rotation, storage.rotation, places=9)
                self.assertTrue(resized)
                self.assertEqual(page.overlay_rect, rect)
                self.assertEqual(page.overlay_rotation, rotation)
                self.assertTrue(page.overlay_resized)
                self.assertEqual(view._cursor_mode, CURSOR_MODE_SELECT)
                self.assertFalse(view.overlay_alignment_active())

    def test_the_mode_change_is_announced_on_start_and_on_apply(self):
        view, _ = self._view()
        modes = []
        view.cursor_mode_change_requested.connect(modes.append)
        view.start_overlay_alignment()
        self.assertEqual(modes, [CURSOR_MODE_ALIGN_OVERLAY])
        view.add_overlay_alignment_point((100.0, 100.0))
        view.add_overlay_alignment_point((130.0, 90.0))
        view._force_reload_current_page_visuals = lambda: True
        view.apply_overlay_alignment()
        self.assertEqual(modes, [CURSOR_MODE_ALIGN_OVERLAY, CURSOR_MODE_SELECT])

    def test_an_aligned_overlay_is_announced_after_the_view_has_taken_it(self):
        for saved, reloaded in ((True, True), (True, False), (False, True)):
            with self.subTest(saved=saved, reloaded=reloaded):
                view, page = self._start()
                view.set_overlay_placement_save_handler(
                    lambda *_args, saved=saved: saved
                )
                view.add_overlay_alignment_point((100.0, 100.0))
                view.add_overlay_alignment_point((130.0, 90.0))
                steps = []

                def reload_visuals(*, steps=steps, reloaded=reloaded):
                    steps.append("reloaded")
                    return reloaded

                view._force_reload_current_page_visuals = reload_visuals
                announced = []
                view.overlay_placement_changed.connect(
                    lambda uid, page=page, steps=steps, announced=announced: (
                        announced.append((uid, page.overlay_rect != _RECT, steps[-1]))
                    )
                )
                with patch(_WARNING):
                    self.assertEqual(view.apply_overlay_alignment(), saved)
                self.assertEqual(
                    announced, [(page.uid, True, "reloaded")] if saved else []
                )

    def test_a_translation_only_alignment_keeps_the_size_flag(self):
        view, _ = self._start()
        view.add_overlay_alignment_point((100.0, 100.0))
        view.add_overlay_alignment_point((130.0, 90.0))
        view._force_reload_current_page_visuals = lambda: True
        self.assertTrue(view.apply_overlay_alignment())
        self.assertFalse(self.saved[0][2])

    def test_a_failed_save_rolls_back_and_warns(self):
        view, page = self._start()
        view.set_overlay_placement_save_handler(lambda *_args: False)
        view.add_overlay_alignment_point((100.0, 100.0))
        view.add_overlay_alignment_point((130.0, 90.0))
        with patch(_WARNING) as warning:
            self.assertFalse(view.apply_overlay_alignment())
        warning.assert_called_once()
        self.assertEqual(
            warning.call_args[0][2],
            texts.PLAN_VIEW_VIEW_MESSAGE_THE_OVERLAY_ALIGNMENT_COULD_NOT_BE_SAVED,
        )
        self.assertEqual(page.overlay_rect, _RECT)
        self.assertEqual(page.overlay_rotation, 0.0)
        self.assertEqual(view._cursor_mode, CURSOR_MODE_SELECT)

    def test_a_refresh_failure_after_saving_warns_that_it_was_queued(self):
        view, _ = self._start()
        view.add_overlay_alignment_point((100.0, 100.0))
        view.add_overlay_alignment_point((130.0, 90.0))
        view._force_reload_current_page_visuals = lambda: False
        with patch(_WARNING) as warning:
            self.assertTrue(view.apply_overlay_alignment())
        self.assertEqual(
            warning.call_args[0][2],
            texts.PLAN_VIEW_VIEW_MESSAGE_THE_OVERLAY_ALIGNMENT_WAS_QUEUED_FOR,
        )

    def test_losing_editing_rights_before_apply_saves_nothing(self):
        view, page = self._start()
        view.add_overlay_alignment_point((100.0, 100.0))
        view.add_overlay_alignment_point((130.0, 90.0))
        view._editing_enabled = False
        self.assertFalse(view.apply_overlay_alignment())
        self.assertEqual(self.saved, [])
        self.assertEqual(page.overlay_rect, _RECT)

    def test_move_overlay_after_an_alignment_keeps_the_rotation(self):
        view, page = self._start()
        pairs = [((100.0, 100.0), (120.0, 110.0)), ((500.0, 100.0), (515.0, 150.0))]
        self._pick_pairs(view, page, pairs)
        view._force_reload_current_page_visuals = lambda: True
        view.apply_overlay_alignment()
        rotation = page.overlay_rotation
        self.assertNotEqual(rotation, 0.0)
        self.assertTrue(view.show_overlay_move_handle())
        moved = view._overlay_move_page_for_rect((1.0, 2.0, 3.0, 4.0))
        self.assertEqual(moved.overlay_rotation, rotation)
        self.assertEqual(moved.image_show_mode, page.image_show_mode)

    def test_project_overlay_placement_updates_the_current_page_only(self):
        view, page = self._view()
        view._force_reload_current_page_visuals = lambda: True
        self.assertFalse(view.project_overlay_placement("other", (1, 2, 3, 4), 0.5))
        self.assertTrue(view.project_overlay_placement("p1", (1, 2, 3, 4), 0.5))
        self.assertEqual(page.overlay_rect, (1.0, 2.0, 3.0, 4.0))
        self.assertEqual(page.overlay_rotation, 0.5)

    def test_a_projected_reset_also_clears_the_deskew(self):
        view, page = self._view()
        page.deskew_rotation_overlay = 0.004
        view._force_reload_current_page_visuals = lambda: True
        self.assertTrue(view.project_overlay_placement("p1", (0, 0, 3, 4), 0.0, 0.0))
        self.assertEqual(page.deskew_rotation_overlay, 0.0)
        self.assertTrue(view.project_overlay_placement("p1", (0, 0, 3, 4), 0.1))
        self.assertEqual(page.deskew_rotation_overlay, 0.0)

    def test_a_scale_removed_during_an_alignment_ends_it_with_a_warning(self):
        view, page = self._start_with_a_pair()
        page.scale_factor1 = 0.0
        self.assertIn(
            texts.PLAN_VIEW_ALIGN_AVERAGE_ERROR_BELOW_A_SIXTEENTH,
            view.overlay_alignment_status_text(),
        )
        with patch(_WARNING) as warning:
            self.assertFalse(view.apply_overlay_alignment())
        self.assertEqual(
            warning.call_args[0][2],
            texts.PLAN_VIEW_VIEW_MESSAGE_THE_OVERLAY_ALIGNMENT_COULD_NOT_BE_SAVED,
        )
        self.assertEqual(self.saved, [])
        self.assertEqual(page.overlay_rect, _RECT)
        self.assertEqual(view._cursor_mode, CURSOR_MODE_SELECT)


class MouseTests(_AlignFixture):
    def test_left_clicks_pick_points_at_the_cursor(self):
        view, page = self._start()
        view._snap_to_takeoffs_enabled = False
        view._snap_to_pdf_lines_enabled = False
        overlay_vp = view.mapFromScene(QtCore.QPointF(200.0, 200.0))
        drawing_vp = view.mapFromScene(QtCore.QPointF(260.0, 180.0))
        for vp in (overlay_vp, drawing_vp):
            press = _mouse_event(
                QtCore.QEvent.Type.MouseButtonPress,
                vp.x(),
                vp.y(),
                QtCore.Qt.MouseButton.LeftButton,
                QtCore.Qt.MouseButton.LeftButton,
            )
            view.mousePressEvent(press)
            self.assertTrue(press.isAccepted())
        scene_overlay = view.mapToScene(overlay_vp)
        scene_drawing = view.mapToScene(drawing_vp)
        expected = self._expected(
            page,
            [
                (
                    (scene_overlay.x() / 2.0, scene_overlay.y() / 2.0),
                    (scene_drawing.x() / 2.0, scene_drawing.y() / 2.0),
                )
            ],
        )
        self._assert_preview(view, page, expected.placement)

    def test_hover_shows_the_magnifier_near_the_cursor(self):
        view, _ = self._start()
        view.show()
        QApplication.processEvents()
        move = _mouse_event(
            QtCore.QEvent.Type.MouseMove,
            120.0,
            100.0,
            QtCore.Qt.MouseButton.NoButton,
            QtCore.Qt.MouseButton.NoButton,
        )
        view.mouseMoveEvent(move)
        magnifier = view._overlay_align_magnifier
        self.assertTrue(magnifier.isVisible())
        self.assertFalse(magnifier.geometry().contains(QtCore.QPoint(120, 100)))
        self.assertFalse(magnifier.pixmap().isNull())
        view.keyPressEvent(_key_event(KEY_CANCEL))
        self.assertFalse(magnifier.isVisible())

    def test_drawing_points_snap_to_takeoff_snap_hits(self):
        view, _ = self._start()
        view.add_overlay_alignment_point((100.0, 100.0))
        scene = QtCore.QPointF(261.0, 181.0)
        snapped_scene = QtCore.QPointF(260.0, 180.0)
        snapped_ost = view._scene_pos_to_ost(snapped_scene)
        calls = []

        def takeoff_snap(x, y, threshold):
            calls.append((x, y))
            return (snapped_ost.x(), snapped_ost.y(), 1, 0)

        view._query_takeoff_snap = takeoff_snap
        point = view._overlay_align_page_point(scene)
        self.assertEqual(len(calls), 1)
        self.assertAlmostEqual(point[0], 130.0, places=6)
        self.assertAlmostEqual(point[1], 90.0, places=6)

    def test_overlay_points_never_snap_to_takeoffs(self):
        view, _ = self._start()
        view._query_takeoff_snap = lambda *_args: self.fail("takeoff snap used")
        point = view._overlay_align_page_point(QtCore.QPointF(201.0, 201.0))
        self.assertAlmostEqual(point[0], 100.5)
        self.assertAlmostEqual(point[1], 100.5)

    def _snap_to_line(self, view, layer, hit):
        calls = []

        def line_snap(x, y, threshold):
            calls.append((x, y))
            return hit

        view._pdf_intelligence_source = lambda: layer and (layer, "x.pdf", 0)
        view._query_takeoff_snap = lambda *_args: None
        view._query_pdf_line_snap = line_snap
        return calls

    def _ost_hit(self, view, x, y):
        ost = view._scene_pos_to_ost(QtCore.QPointF(x, y))
        return ost.x(), ost.y(), 1

    def _assert_point(self, point, expected):
        self.assertAlmostEqual(point[0], expected[0], places=6)
        self.assertAlmostEqual(point[1], expected[1], places=6)

    def test_drawing_points_snap_to_lines_of_the_drawing_only(self):
        for layer, near, expected in (
            ("main", True, (130.0, 90.0)),
            ("main", False, (131.0, 91.5)),
            ("overlay", True, (131.0, 91.5)),
            (None, True, (131.0, 91.5)),
        ):
            with self.subTest(layer=layer, near=near):
                view, _ = self._start()
                view.add_overlay_alignment_point((100.0, 100.0))
                hit = self._ost_hit(view, 260.0, 180.0) if near else None
                calls = self._snap_to_line(view, layer, hit)
                point = view._overlay_align_page_point(QtCore.QPointF(262.0, 183.0))
                self.assertEqual(len(calls), int(layer == "main"))
                self._assert_point(point, expected)

    def test_a_takeoff_hit_wins_over_a_line(self):
        view, _ = self._start()
        view.add_overlay_alignment_point((100.0, 100.0))
        calls = self._snap_to_line(view, "main", (0.0, 0.0, 1))
        hit = self._ost_hit(view, 260.0, 180.0)
        view._query_takeoff_snap = lambda *_args: (*hit, 0)
        point = view._overlay_align_page_point(QtCore.QPointF(262.0, 183.0))
        self.assertEqual(calls, [])
        self._assert_point(point, (130.0, 90.0))

    def test_overlay_points_snap_to_lines_of_the_moved_overlay(self):
        for layer, near, expected in (
            ("overlay", True, (430.0, 140.0)),
            ("overlay", False, (432.0, 141.0)),
            ("main", True, (432.0, 141.0)),
            (None, True, (432.0, 141.0)),
        ):
            with self.subTest(layer=layer, near=near):
                view, _ = self._start_with_a_pair()
                hit = self._ost_hit(view, 800.0, 300.0) if near else None
                calls = self._snap_to_line(view, layer, hit)
                point = view._overlay_align_page_point(QtCore.QPointF(864.0, 282.0))
                self.assertEqual(len(calls), int(layer == "overlay"))
                for asked in calls:
                    unmoved = view._ost_to_scene_pos(*asked)
                    self._assert_point((unmoved.x(), unmoved.y()), (804.0, 302.0))
                self._assert_point(point, expected)

    def test_points_snap_to_the_shown_place_on_a_turned_page(self):
        view, _ = self._view(_page(rotation=90))
        view._current_rotation = 90
        self.assertTrue(view.start_overlay_alignment())
        view.add_overlay_alignment_point((100.0, 100.0))
        self._snap_to_line(view, "main", self._ost_hit(view, 0.0, 1144.0))
        cursor = QtCore.QPointF(3.0, 1142.0)
        self._assert_point(view._overlay_align_page_point(cursor), (130.0, 90.0))
        shown = view._overlay_align_snapped_scene(cursor)
        self._assert_point((shown.x(), shown.y()), (0.0, 1144.0))
        view.add_overlay_alignment_point((130.0, 90.0))
        calls = self._snap_to_line(view, "overlay", self._ost_hit(view, 120.0, 604.0))
        point = view._overlay_align_page_point(QtCore.QPointF(102.0, 540.0))
        ((x, y),) = calls
        unmoved = view._ost_to_scene_pos(x, y)
        self._assert_point((unmoved.x(), unmoved.y()), (122.0, 600.0))
        self._assert_point(point, (430.0, 140.0))

    def test_banner_and_magnifier_appear_once_and_let_clicks_through(self):
        view, _ = self._view()
        view.show()
        QApplication.processEvents()
        view.start_overlay_alignment()
        banner = view._overlay_align_banner
        self.assertTrue(banner.isVisible())
        self.assertTrue(view.viewport().rect().contains(banner.geometry()))
        for x in (40, 60):
            view.mousePressEvent(
                _mouse_event(
                    QtCore.QEvent.Type.MouseButtonPress,
                    x,
                    60,
                    QtCore.Qt.MouseButton.LeftButton,
                    QtCore.Qt.MouseButton.LeftButton,
                )
            )
        magnifier = view._overlay_align_magnifier
        labels = view.viewport().findChildren(
            QLabel, options=QtCore.Qt.FindChildOption.FindDirectChildrenOnly
        )
        self.assertCountEqual(
            [label for label in labels if label.isVisible()], [banner, magnifier]
        )
        for label in (banner, magnifier):
            self.assertTrue(
                label.testAttribute(
                    QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents
                )
            )

    def test_the_magnifier_stays_in_the_window_beside_the_cursor(self):
        view, _ = self._start()
        view.show()
        QApplication.processEvents()
        area = view.viewport().rect()
        right, bottom = area.width() - 10, area.height() - 10
        for x, y in ((40, 40), (right, 40), (40, bottom), (right, bottom)):
            with self.subTest(x=x, y=y):
                cursor = QtCore.QPoint(x, y)
                view._update_overlay_align_magnifier(cursor)
                geometry = view._overlay_align_magnifier.geometry()
                self.assertTrue(area.contains(geometry))
                self.assertFalse(geometry.contains(cursor))
        view._update_overlay_align_magnifier(QtCore.QPoint(-5, 40))
        self.assertFalse(view._overlay_align_magnifier.isVisible())

    def test_the_magnifier_marks_the_snapped_point_in_the_color_of_the_side(self):
        view, _ = self._start()
        view.show()
        QApplication.processEvents()
        snapped = view.mapToScene(QtCore.QPoint(44, 37))
        view._overlay_align_page_point = lambda _scene: (
            snapped.x() / 2.0,
            snapped.y() / 2.0,
        )
        for color in (_OVERLAY_MARKER_COLOR, _DRAWING_MARKER_COLOR):
            with self.subTest(color):
                view._update_overlay_align_magnifier(QtCore.QPoint(40, 40))
                image = view._overlay_align_magnifier.pixmap().toImage()
                self.assertEqual(image.pixelColor(80, 20), QColor(*color))
                self.assertEqual(image.pixelColor(20, 52), QColor(*color))
                self.assertNotEqual(image.pixelColor(64, 20), QColor(*color))
                view.add_overlay_alignment_point((100.0, 100.0))

    def test_the_magnifier_enlarges_what_is_under_the_cursor(self):
        view, _ = self._start()
        view.show()
        no_pen = QtCore.Qt.PenStyle.NoPen
        background, spot = QColor(0, 200, 0), QColor(200, 0, 200)
        view._scene.addRect(
            QtCore.QRectF(-5000.0, -5000.0, 10000.0, 10000.0), no_pen, background
        ).setZValue(1000.0)
        QApplication.processEvents()
        view._scene.addRect(
            QtCore.QRectF(
                view.mapToScene(QtCore.QPoint(300, 200)),
                view.mapToScene(QtCore.QPoint(308, 208)),
            ),
            no_pen,
            spot,
        ).setZValue(1001.0)
        viewport = view.viewport()
        for ratio in (1.0, 2.0):
            with (
                self.subTest(screen_scale=ratio),
                patch.object(viewport, "devicePixelRatioF", lambda ratio=ratio: ratio),
            ):
                view._update_overlay_align_magnifier(QtCore.QPoint(300, 200))
                magnifier = view._overlay_align_magnifier
                self.assertEqual(magnifier.size(), QtCore.QSize(128, 128))
                image = magnifier.pixmap().toImage()
                self.assertEqual(
                    [image.pixelColor(at, at) for at in (50, 80, 90, 110)],
                    [background, spot, spot, background],
                )


class EdgeCaseTests(_AlignFixture):
    def test_nothing_happens_without_an_alignment(self):
        view, _ = self._view()
        with patch(_WARNING) as warning:
            self.assertFalse(view.apply_overlay_alignment())
        warning.assert_not_called()
        self.assertFalse(view.add_overlay_alignment_point((100.0, 100.0)))
        self.assertFalse(view.remove_last_overlay_alignment_point())
        self.assertEqual(view.overlay_alignment_status_text(), "")
        self.assertEqual(view._overlay_align_marker_items, [])
        view._current_page = None
        self.assertFalse(view.can_align_overlay_image())

    def test_clicks_in_a_zoomed_view_pick_the_same_page_points(self):
        view, _ = self._start()
        view._snap_to_takeoffs_enabled = False
        view._snap_to_pdf_lines_enabled = False
        view.scale(3.0, 3.0)
        overlay_vp = view.mapFromScene(QtCore.QPointF(200.0, 200.0))
        view.mousePressEvent(
            _mouse_event(
                QtCore.QEvent.Type.MouseButtonPress,
                overlay_vp.x(),
                overlay_vp.y(),
                QtCore.Qt.MouseButton.LeftButton,
                QtCore.Qt.MouseButton.LeftButton,
            )
        )
        scene = view.mapToScene(overlay_vp)
        marker = view._overlay_align_marker_items[0]
        self.assertAlmostEqual(marker.pos().x(), scene.x(), places=6)
        self.assertAlmostEqual(marker.pos().y(), scene.y(), places=6)
        self.assertLess(abs(scene.x() - 200.0), 1.0)

    def test_switching_pages_mid_flow_cancels_it(self):
        view, page = self._start()
        view.add_overlay_alignment_point((100.0, 100.0))
        view.load_page(_page(uid="p2", name="P2"), [], {}, {})
        self.assertFalse(view.overlay_alignment_active())
        self.assertEqual(view._overlay_align_marker_items, [])
        self.assertNotEqual(view._cursor_mode, CURSOR_MODE_ALIGN_OVERLAY)
        self.assertEqual(page.overlay_rect, _RECT)

    def test_closing_the_bid_mid_flow_cancels_it(self):
        view, _ = self._start()
        view.add_overlay_alignment_point((100.0, 100.0))
        view.clear()
        self.assertFalse(view.overlay_alignment_active())
        self.assertEqual(view._overlay_align_marker_items, [])
        self.assertFalse(view._overlay_align_banner.isVisible())

    def test_a_second_alignment_starts_from_the_first_result(self):
        view, page = self._start()
        view.add_overlay_alignment_point((100.0, 100.0))
        view.add_overlay_alignment_point((130.0, 90.0))
        view._force_reload_current_page_visuals = lambda: True
        self.assertTrue(view.apply_overlay_alignment())
        first = page_overlay_placement(page)
        self.assertAlmostEqual(first.x, 30.0)
        self.assertTrue(view.start_overlay_alignment())
        self.assertEqual(view._overlay_align_start, first)
        view.add_overlay_alignment_point((130.0, 90.0))
        view.add_overlay_alignment_point((135.0, 95.0))
        self.assertTrue(view.apply_overlay_alignment())
        second = page_overlay_placement(page)
        self.assertAlmostEqual(second.x, 35.0)
        self.assertAlmostEqual(second.y, -5.0)

    def test_a_theme_switch_mid_flow_keeps_the_banner_readable(self):
        view, _ = self._start()
        view.show()
        QApplication.processEvents()
        original = QApplication.palette()
        self.addCleanup(QApplication.setPalette, original)
        dark = QPalette(original)
        dark.setColor(QPalette.ColorRole.ToolTipBase, QColor(30, 30, 30))
        dark.setColor(QPalette.ColorRole.ToolTipText, QColor(240, 240, 240))
        QApplication.setPalette(dark)
        QApplication.processEvents()
        banner = view._overlay_align_banner
        self.assertTrue(view.overlay_alignment_active())
        self.assertEqual(
            banner.palette().color(banner.backgroundRole()), QColor(30, 30, 30)
        )
        self.assertEqual(
            banner.palette().color(banner.foregroundRole()), QColor(240, 240, 240)
        )
        self.assertTrue(view.add_overlay_alignment_point((100.0, 100.0)))

    def test_without_a_page_nothing_starts_or_changes(self):
        view, _ = self._view()
        view._current_page = None
        self.assertFalse(view.start_overlay_alignment())
        self.assertFalse(view.project_overlay_placement("p1", _RECT, 0.0))
        self.assertFalse(view.overlay_alignment_active())


class RotatedPageTests(_AlignFixture):
    def test_points_on_a_rotated_page_use_the_unturned_page(self):
        page = _page(rotation=90)
        view, page = self._start(page)
        self.assertTrue(view.add_overlay_alignment_point((100.0, 100.0)))
        self.assertFalse(view.add_overlay_alignment_point((700.0, 120.0)))
        self.assertTrue(view.add_overlay_alignment_point((120.0, 700.0)))
        start = page_overlay_placement(page)
        expected = solve_overlay_alignment(
            start, [((100.0, 100.0), (120.0, 700.0))], (0.0, 0.0, 612.0, 792.0)
        )
        self._assert_preview(view, page, expected.placement)


if __name__ == "__main__":
    unittest.main()
