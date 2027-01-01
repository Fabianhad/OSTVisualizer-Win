import math
from collections.abc import Callable
from dataclasses import replace

from PySide6 import QtCore
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPalette, QPen, QPixmap, QRegion
from PySide6.QtWidgets import QGraphicsItem, QLabel, QWidget
from shiboken6 import isValid

from .....domain.entities.page import Page
from .....domain.services.dimension_format_service import inches_to_display
from .....domain.services.overlay_alignment import (
    MAX_ALIGNMENT_POINTS,
    AlignmentRejection,
    AlignmentResult,
    OverlayAlignmentError,
    OverlayPlacement,
    alignment_error_inches,
    overlay_storage_for,
    page_overlay_placement,
    solve_overlay_alignment,
)
from ....modes.cursor import CURSOR_MODE_ALIGN_OVERLAY, CURSOR_MODE_SELECT
from ....texts import (
    PLAN_VIEW_ALIGN_AVERAGE_ERROR,
    PLAN_VIEW_ALIGN_AVERAGE_ERROR_BELOW_A_SIXTEENTH,
    PLAN_VIEW_ALIGN_HINT,
    PLAN_VIEW_ALIGN_MESSAGE_CLICK_A_POINT_ON_THE_OVERLAY,
    PLAN_VIEW_ALIGN_MESSAGE_POINT_OUTSIDE_THE_DRAWING,
    PLAN_VIEW_ALIGN_MESSAGE_POINT_OUTSIDE_THE_OVERLAY,
    PLAN_VIEW_ALIGN_MESSAGE_POINTS_IN_A_DIFFERENT_ORDER,
    PLAN_VIEW_ALIGN_MESSAGE_POINTS_IN_A_LINE,
    PLAN_VIEW_ALIGN_MESSAGE_POINTS_TOO_CLOSE,
    PLAN_VIEW_ALIGN_MESSAGE_THE_POINT_COULD_NOT_BE_READ,
    PLAN_VIEW_ALIGN_MESSAGE_THESE_POINTS_WOULD_STRETCH_THE_OVERLAY,
    PLAN_VIEW_ALIGN_MESSAGE_THIS_PAGE_HAS_NO_OVERLAY_IMAGE,
    PLAN_VIEW_ALIGN_MESSAGE_USE_UP_TO_THREE_PAIRS_OF_POINTS,
    PLAN_VIEW_ALIGN_STEP_ALL_POINTS,
    PLAN_VIEW_ALIGN_STEP_DRAWING_POINT,
    PLAN_VIEW_ALIGN_STEP_OVERLAY_POINT,
    PLAN_VIEW_ALIGN_STEP_READY,
    PLAN_VIEW_VIEW_MESSAGE_THE_OVERLAY_ALIGNMENT_COULD_NOT_BE_SAVED,
    PLAN_VIEW_VIEW_MESSAGE_THE_OVERLAY_ALIGNMENT_WAS_QUEUED_FOR,
    PLAN_VIEW_VIEW_TITLE_ALIGN_OVERLAY_IMAGE,
)
from ....utils.image_show_mode import SHOW_BOTH
from ....utils.messagebox import show_warning

ALIGN_SIDE_OVERLAY = "overlay"
ALIGN_SIDE_DRAWING = "drawing"
ALIGN_MARKER_Z = 40.0
_OVERLAY_MARKER_RGB = (40, 40, 230)
_DRAWING_MARKER_RGB = (220, 30, 30)
_MARKER_ARM_PX = 7.0
_MAGNIFIER_SOURCE_PX = 32
_MAGNIFIER_ZOOM = 4
_MAGNIFIER_OFFSET_PX = 24
_BANNER_MARGIN_PX = 8
_SIXTEENTH_INCH = 1.0 / 16.0
_REJECTION_MESSAGES = {
    AlignmentRejection.NO_POINTS: PLAN_VIEW_ALIGN_MESSAGE_CLICK_A_POINT_ON_THE_OVERLAY,
    AlignmentRejection.TOO_MANY_POINTS: PLAN_VIEW_ALIGN_MESSAGE_USE_UP_TO_THREE_PAIRS_OF_POINTS,
    AlignmentRejection.INVALID_POINT: (
        PLAN_VIEW_ALIGN_MESSAGE_THE_POINT_COULD_NOT_BE_READ
    ),
    AlignmentRejection.NO_OVERLAY: PLAN_VIEW_ALIGN_MESSAGE_THIS_PAGE_HAS_NO_OVERLAY_IMAGE,
    AlignmentRejection.POINT_OUTSIDE_PAGE: (
        PLAN_VIEW_ALIGN_MESSAGE_POINT_OUTSIDE_THE_DRAWING
    ),
    AlignmentRejection.POINT_OUTSIDE_OVERLAY: (
        PLAN_VIEW_ALIGN_MESSAGE_POINT_OUTSIDE_THE_OVERLAY
    ),
    AlignmentRejection.POINTS_TOO_CLOSE: PLAN_VIEW_ALIGN_MESSAGE_POINTS_TOO_CLOSE,
    AlignmentRejection.POINTS_IN_A_LINE: PLAN_VIEW_ALIGN_MESSAGE_POINTS_IN_A_LINE,
    AlignmentRejection.REFLECTION: (
        PLAN_VIEW_ALIGN_MESSAGE_POINTS_IN_A_DIFFERENT_ORDER
    ),
    AlignmentRejection.SCALE_OUT_OF_RANGE: (
        PLAN_VIEW_ALIGN_MESSAGE_THESE_POINTS_WOULD_STRETCH_THE_OVERLAY
    ),
}
Point = tuple[float, float]
OverlayPlacementSaveHandler = Callable[
    [tuple[float, float, float, float], float, bool], bool
]


class AlignmentMarkerItem(QGraphicsItem):
    def __init__(self, side: str, number: int, rgb: tuple[int, int, int]) -> None:
        super().__init__()
        self.side = side
        self.number = number
        self.color = QColor(*rgb)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations)
        self.setZValue(ALIGN_MARKER_Z)
        self._font = QFont()
        self._font.setBold(True)

    def boundingRect(self) -> QtCore.QRectF:
        return QtCore.QRectF(-10.0, -24.0, 36.0, 34.0)

    def paint(self, painter: QPainter, _option, _widget=None) -> None:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        arm = _MARKER_ARM_PX
        for color, width in ((QColor(255, 255, 255), 4.0), (self.color, 2.0)):
            pen = QPen(color)
            pen.setWidthF(width)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.drawLine(QtCore.QPointF(-arm, -arm), QtCore.QPointF(arm, arm))
            painter.drawLine(QtCore.QPointF(-arm, arm), QtCore.QPointF(arm, -arm))
        painter.setFont(self._font)
        label_rect = QtCore.QRectF(6.0, -24.0, 20.0, 16.0)
        painter.setPen(QPen(QColor(255, 255, 255)))
        for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            painter.drawText(
                label_rect.translated(dx, dy),
                Qt.AlignmentFlag.AlignCenter,
                str(self.number),
            )
        painter.setPen(QPen(self.color))
        painter.drawText(label_rect, Qt.AlignmentFlag.AlignCenter, str(self.number))


class OverlayAlignModeMixin:
    def _init_overlay_align_state(self) -> None:
        self._overlay_placement_save_handler: OverlayPlacementSaveHandler | None = None
        self._overlay_align_active: bool = False
        self._overlay_align_start: OverlayPlacement | None = None
        self._overlay_align_placement: OverlayPlacement | None = None
        self._overlay_align_pairs: list[list[Point | None]] = []
        self._overlay_align_result: AlignmentResult | None = None
        self._overlay_align_message: str = ""
        self._overlay_align_marker_items: list[AlignmentMarkerItem] = []
        self._overlay_align_banner: QLabel | None = None
        self._overlay_align_magnifier: QLabel | None = None
        self._overlay_move_preview_rotation: float | None = None

    def set_overlay_placement_save_handler(
        self, handler: OverlayPlacementSaveHandler | None
    ) -> None:
        self._overlay_placement_save_handler = handler

    def overlay_alignment_active(self) -> bool:
        return self._overlay_align_active

    def can_align_overlay_image(self) -> bool:
        page = self._current_page
        if page is None or not self.can_move_overlay_image():
            return False
        if page.overlay_units_per_sheet_inch is None:
            return False
        return page_overlay_placement(self._overlay_frame(page)) is not None

    def start_overlay_alignment(self) -> bool:
        if not self._editing_enabled:
            return False
        self.cancel_overlay_move_mode(restore_preview=True)
        if not self.can_align_overlay_image():
            return False
        page = self._current_page
        rect = self._overlay_rect_tuple(page)
        start = page_overlay_placement(self._overlay_frame(page))
        if rect is None or start is None:
            return False
        self._leave_other_tools_for_overlay_edit()
        self._overlay_move_original_rect = rect
        self._overlay_move_preview_rect = rect
        self._overlay_move_preview_rotation = float(page.overlay_rotation)
        self._overlay_align_active = True
        self._overlay_align_start = start
        self._overlay_align_placement = start
        self._overlay_align_pairs = []
        self._overlay_align_result = None
        self._overlay_align_message = ""
        self._start_overlay_move_preview_setup(rect)
        self._apply_cursor_mode(CURSOR_MODE_ALIGN_OVERLAY)
        self.cursor_mode_change_requested.emit(CURSOR_MODE_ALIGN_OVERLAY)
        self._refresh_overlay_align_banner()
        self._update_cursor()
        return True

    def overlay_alignment_status_text(self) -> str:
        if not self._overlay_align_active:
            return ""
        lines = [self._overlay_align_step_text()]
        if self._overlay_align_message:
            lines.append(self._overlay_align_message)
        elif self._overlay_align_result is not None:
            lines.append(self._overlay_align_error_text(self._overlay_align_result))
        lines.append(PLAN_VIEW_ALIGN_HINT)
        return "\n".join(lines)

    def add_overlay_alignment_point(self, page_point: Point) -> bool:
        if not self._overlay_align_active or self._overlay_align_start is None:
            return False
        try:
            point = (float(page_point[0]), float(page_point[1]))
        except (TypeError, ValueError, IndexError):
            return self._reject_overlay_align_point(AlignmentRejection.INVALID_POINT)
        if not (math.isfinite(point[0]) and math.isfinite(point[1])):
            return self._reject_overlay_align_point(AlignmentRejection.INVALID_POINT)
        if self._overlay_align_expects_overlay_point():
            return self._add_overlay_align_overlay_point(point)
        return self._add_overlay_align_drawing_point(point)

    def remove_last_overlay_alignment_point(self) -> bool:
        if not self._overlay_align_active or not self._overlay_align_pairs:
            return False
        last = self._overlay_align_pairs[-1]
        if last[1] is not None:
            last[1] = None
        else:
            self._overlay_align_pairs.pop()
        self._overlay_align_message = ""
        self._solve_overlay_alignment_preview()
        return True

    def apply_overlay_alignment(self) -> bool:
        if not self._overlay_align_active:
            return False
        if not self._editing_enabled:
            self.cancel_overlay_move_mode(restore_preview=True)
            return False
        result = self._overlay_align_result
        page = self._current_page
        if result is None or page is None:
            show_warning(
                self,
                PLAN_VIEW_VIEW_TITLE_ALIGN_OVERLAY_IMAGE,
                PLAN_VIEW_ALIGN_MESSAGE_CLICK_A_POINT_ON_THE_OVERLAY,
                validation=True,
            )
            return False
        storage = overlay_storage_for(self._overlay_frame(page), result.placement)
        handler = self._overlay_placement_save_handler
        saved = bool(
            storage is not None
            and handler is not None
            and handler(storage.rect, storage.rotation, storage.resized)
        )
        if not saved:
            self.cancel_overlay_move_mode(restore_preview=True)
            show_warning(
                self,
                PLAN_VIEW_VIEW_TITLE_ALIGN_OVERLAY_IMAGE,
                PLAN_VIEW_VIEW_MESSAGE_THE_OVERLAY_ALIGNMENT_COULD_NOT_BE_SAVED,
            )
            return False
        self._accept_overlay_placement(storage.rect, storage.rotation, storage.resized)
        self._clear_overlay_align_state()
        self._apply_cursor_mode(CURSOR_MODE_SELECT)
        self.cursor_mode_change_requested.emit(CURSOR_MODE_SELECT)
        self._update_cursor()
        reloaded = self._force_reload_current_page_visuals()
        self.overlay_placement_changed.emit(page.uid)
        if not reloaded:
            show_warning(
                self,
                PLAN_VIEW_VIEW_TITLE_ALIGN_OVERLAY_IMAGE,
                PLAN_VIEW_VIEW_MESSAGE_THE_OVERLAY_ALIGNMENT_WAS_QUEUED_FOR,
            )
        return True

    def project_overlay_placement(
        self,
        page_uid: str,
        overlay_rect: tuple[float, float, float, float],
        overlay_rotation: float,
        overlay_deskew: float | None = None,
    ) -> bool:
        page = self._current_page
        if page is None or page.uid != page_uid:
            return False
        if overlay_deskew is not None:
            page.deskew_rotation_overlay = float(overlay_deskew)
        self._accept_overlay_placement(
            overlay_rect, overlay_rotation, bool(page.overlay_resized)
        )
        return self._force_reload_current_page_visuals()

    def _accept_overlay_placement(
        self,
        overlay_rect: tuple[float, float, float, float],
        overlay_rotation: float,
        overlay_resized: bool,
    ) -> None:
        page = self._current_page
        if page is None:
            return
        page.overlay_rotation = float(overlay_rotation)
        page.overlay_resized = bool(overlay_resized)
        self._accept_overlay_move_preview_rect(overlay_rect)

    def _overlay_preview_page(
        self, overlay_rect: tuple[float, float, float, float]
    ) -> Page:
        page = self._current_page
        changes = {"overlay_rect": tuple(float(value) for value in overlay_rect)}
        if self._overlay_move_preview_rotation is not None:
            changes["overlay_rotation"] = self._overlay_move_preview_rotation
        if self._overlay_align_active:
            changes["image_show_mode"] = SHOW_BOTH
        return replace(page, **changes)

    def _overlay_preview_show_mode(self) -> int:
        if self._overlay_align_active:
            return SHOW_BOTH
        page = self._current_page
        return page.image_show_mode if page is not None else SHOW_BOTH

    def _clear_overlay_align_state(self) -> None:
        self._overlay_align_active = False
        self._overlay_align_start = None
        self._overlay_align_placement = None
        self._overlay_align_pairs = []
        self._overlay_align_result = None
        self._overlay_align_message = ""
        self._overlay_move_preview_rotation = None
        self._remove_overlay_align_markers()
        for widget in (self._overlay_align_banner, self._overlay_align_magnifier):
            if widget is not None and isValid(widget):
                widget.hide()

    def _overlay_align_expects_overlay_point(self) -> bool:
        pairs = self._overlay_align_pairs
        return not pairs or pairs[-1][1] is not None

    def _complete_overlay_align_pairs(self) -> list[list[Point]]:
        return [pair for pair in self._overlay_align_pairs if pair[1] is not None]

    def _overlay_align_page_bounds(self) -> tuple[float, float, float, float]:
        scale = self._scene_scale or 1.0
        width, height = self._page_scene_size(scale)
        drawing = self._overlay_move_preview_base_item
        if drawing is not None and isValid(drawing):
            shown = drawing.boundingRect()
            width = max(width, shown.width())
            height = max(height, shown.height())
        return (0.0, 0.0, width / scale, height / scale)

    def _overlay_page_point(self, scene_pos: QtCore.QPointF) -> Point:
        scale = self._scene_scale or 1.0
        transform = self._overlay_scene_transform(scale)
        point = transform.inverted()[0].map(scene_pos)
        return (point.x() / scale, point.y() / scale)

    def _overlay_scene_point(self, page_point: Point) -> QtCore.QPointF:
        scale = self._scene_scale or 1.0
        transform = self._overlay_scene_transform(scale)
        return transform.map(
            QtCore.QPointF(page_point[0] * scale, page_point[1] * scale)
        )

    def _add_overlay_align_overlay_point(self, point: Point) -> bool:
        if len(self._overlay_align_pairs) >= MAX_ALIGNMENT_POINTS:
            return self._reject_overlay_align_point(AlignmentRejection.TOO_MANY_POINTS)
        normalized = self._overlay_align_placement.to_overlay(*point)
        start = self._overlay_align_start
        tolerance = (0.5 / start.width, 0.5 / start.height)
        if not all(
            -margin <= value <= 1.0 + margin
            for value, margin in zip(normalized, tolerance, strict=False)
        ):
            return self._reject_overlay_align_point(
                AlignmentRejection.POINT_OUTSIDE_OVERLAY
            )
        self._overlay_align_pairs.append([normalized, None])
        self._overlay_align_message = ""
        self._sync_overlay_align_markers()
        self._refresh_overlay_align_banner()
        return True

    def _add_overlay_align_drawing_point(self, point: Point) -> bool:
        left, top, right, bottom = self._overlay_align_page_bounds()
        if not (left - 0.5 <= point[0] <= right + 0.5) or not (
            top - 0.5 <= point[1] <= bottom + 0.5
        ):
            return self._reject_overlay_align_point(
                AlignmentRejection.POINT_OUTSIDE_PAGE
            )
        self._overlay_align_pairs[-1][1] = point
        try:
            result = self._solve_overlay_alignment_pairs()
        except OverlayAlignmentError as error:
            self._overlay_align_pairs.pop()
            return self._reject_overlay_align_point(error.reason)
        self._overlay_align_message = ""
        self._show_overlay_align_result(result)
        return True

    def _reject_overlay_align_point(self, reason: AlignmentRejection) -> bool:
        self._overlay_align_message = _REJECTION_MESSAGES[reason]
        self._sync_overlay_align_markers()
        self._refresh_overlay_align_banner()
        return False

    def _solve_overlay_alignment_pairs(self) -> AlignmentResult | None:
        pairs = self._complete_overlay_align_pairs()
        if not pairs:
            return None
        start = self._overlay_align_start
        return solve_overlay_alignment(
            start,
            [(start.to_page(*normalized), target) for normalized, target in pairs],
            self._overlay_align_page_bounds(),
        )

    def _solve_overlay_alignment_preview(self) -> None:
        try:
            result = self._solve_overlay_alignment_pairs()
        except OverlayAlignmentError as error:
            result = None
            self._overlay_align_message = _REJECTION_MESSAGES[error.reason]
        self._show_overlay_align_result(result)

    def _show_overlay_align_result(self, result: AlignmentResult | None) -> None:
        self._overlay_align_result = result
        placement = result.placement if result is not None else None
        self._set_overlay_align_preview(placement or self._overlay_align_start)
        self._sync_overlay_align_markers()
        self._refresh_overlay_align_banner()

    def _set_overlay_align_preview(self, placement: OverlayPlacement) -> None:
        page = self._current_page
        if page is None:
            return
        self._overlay_align_placement = placement
        if placement == self._overlay_align_start:
            self._overlay_move_preview_rect = self._overlay_move_original_rect
            self._overlay_move_preview_rotation = float(page.overlay_rotation)
        else:
            storage = overlay_storage_for(self._overlay_frame(page), placement)
            if storage is None:
                return
            self._overlay_move_preview_rect = storage.rect
            self._overlay_move_preview_rotation = storage.rotation
        self._apply_overlay_move_preview_rect_to_visuals()

    def _overlay_align_step_text(self) -> str:
        pairs = self._overlay_align_pairs
        complete = len(self._complete_overlay_align_pairs())
        if not self._overlay_align_expects_overlay_point():
            return PLAN_VIEW_ALIGN_STEP_DRAWING_POINT.format(number=len(pairs))
        if complete >= MAX_ALIGNMENT_POINTS:
            return PLAN_VIEW_ALIGN_STEP_ALL_POINTS
        if complete:
            return PLAN_VIEW_ALIGN_STEP_READY.format(number=complete + 1)
        return PLAN_VIEW_ALIGN_STEP_OVERLAY_POINT.format(number=1)

    def _overlay_align_error_text(self, result: AlignmentResult) -> str:
        inches = alignment_error_inches(self._current_page, result.mean_error)
        if inches is None or inches < _SIXTEENTH_INCH:
            return PLAN_VIEW_ALIGN_AVERAGE_ERROR_BELOW_A_SIXTEENTH
        length = inches_to_display(inches) or inches_to_display(0.125)
        return PLAN_VIEW_ALIGN_AVERAGE_ERROR.format(length=length)

    def _overlay_align_marker_positions(self) -> list[tuple[str, int, Point]]:
        placement = self._overlay_align_placement
        positions = []
        for number, (normalized, target) in enumerate(self._overlay_align_pairs, 1):
            positions.append(
                (ALIGN_SIDE_OVERLAY, number, placement.to_page(*normalized))
            )
            if target is not None:
                positions.append((ALIGN_SIDE_DRAWING, number, target))
        return positions

    def _sync_overlay_align_markers(self) -> None:
        positions = self._overlay_align_marker_positions()
        items = [item for item in self._overlay_align_marker_items if isValid(item)]
        kept = []
        for side, number, point in positions:
            item = next(
                (
                    candidate
                    for candidate in items
                    if candidate.side == side and candidate.number == number
                ),
                None,
            )
            if item is None:
                rgb = (
                    _OVERLAY_MARKER_RGB
                    if side == ALIGN_SIDE_OVERLAY
                    else _DRAWING_MARKER_RGB
                )
                item = AlignmentMarkerItem(side, number, rgb)
                self._scene.addItem(item)
            else:
                items.remove(item)
            item.setPos(self._overlay_scene_point(point))
            kept.append(item)
        for item in items:
            if item.scene() is self._scene:
                self._scene.removeItem(item)
        self._overlay_align_marker_items = kept
        self.viewport().update()

    def _remove_overlay_align_markers(self) -> None:
        for item in self._overlay_align_marker_items:
            if isValid(item) and item.scene() is self._scene:
                self._scene.removeItem(item)
        self._overlay_align_marker_items = []

    def _ensure_overlay_align_banner(self) -> QLabel:
        banner = self._overlay_align_banner
        if banner is None or not isValid(banner):
            banner = QLabel(self.viewport())
            banner.setAutoFillBackground(True)
            banner.setBackgroundRole(QPalette.ColorRole.ToolTipBase)
            banner.setForegroundRole(QPalette.ColorRole.ToolTipText)
            banner.setMargin(6)
            banner.setWordWrap(True)
            banner.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            self._overlay_align_banner = banner
        return banner

    def _refresh_overlay_align_banner(self) -> None:
        if not self._overlay_align_active:
            return
        banner = self._ensure_overlay_align_banner()
        banner.setText(self.overlay_alignment_status_text())
        width = max(120, min(460, self.viewport().width() - 2 * _BANNER_MARGIN_PX))
        banner.setFixedWidth(width)
        banner.adjustSize()
        banner.move(_BANNER_MARGIN_PX, _BANNER_MARGIN_PX)
        banner.show()
        banner.raise_()

    def _ensure_overlay_align_magnifier(self) -> QLabel:
        magnifier = self._overlay_align_magnifier
        if magnifier is None or not isValid(magnifier):
            magnifier = QLabel(self.viewport())
            size = _MAGNIFIER_SOURCE_PX * _MAGNIFIER_ZOOM
            magnifier.setFixedSize(size, size)
            magnifier.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            self._overlay_align_magnifier = magnifier
        return magnifier

    def _overlay_align_page_point(self, scene_pos: QtCore.QPointF) -> Point:
        if self._overlay_align_expects_overlay_point():
            return self._overlay_align_overlay_snap(scene_pos)
        hit = None
        cursor_ost = self._scene_pos_to_ost(scene_pos)
        hit = self._query_takeoff_snap(
            float(cursor_ost.x()),
            float(cursor_ost.y()),
            int(self._snap_to_takeoffs_threshold_px),
        )
        if hit is None and self._overlay_align_pdf_layer_is(main=True):
            hit = self._query_pdf_line_snap(
                float(cursor_ost.x()),
                float(cursor_ost.y()),
                int(self._snap_to_pdf_lines_threshold_px),
            )
        if hit is not None:
            return self._overlay_page_point(
                self._ost_to_scene_pos(float(hit[0]), float(hit[1]))
            )
        return self._overlay_page_point(scene_pos)

    def _overlay_align_overlay_snap(self, scene_pos: QtCore.QPointF) -> Point:
        displayed = self._overlay_align_placement
        start = self._overlay_align_start
        point = self._overlay_page_point(scene_pos)
        if not self._overlay_align_pdf_layer_is(main=False):
            return point
        at_start = start.to_page(*displayed.to_overlay(*point))
        cursor_ost = self._scene_pos_to_ost(self._overlay_scene_point(at_start))
        hit = self._query_pdf_line_snap(
            float(cursor_ost.x()),
            float(cursor_ost.y()),
            int(self._snap_to_pdf_lines_threshold_px),
        )
        if hit is None:
            return point
        snapped = self._ost_to_scene_pos(float(hit[0]), float(hit[1]))
        at_start = self._overlay_page_point(snapped)
        return displayed.to_page(*start.to_overlay(*at_start))

    def _overlay_align_pdf_layer_is(self, *, main: bool) -> bool:
        source = self._pdf_intelligence_source()
        if source is None:
            return False
        return (source[0] == "main") is main

    def _handle_overlay_align_press(self, vp_pos: QtCore.QPoint) -> None:
        point = self._overlay_align_page_point(self.mapToScene(vp_pos))
        self.add_overlay_alignment_point(point)
        self._update_overlay_align_magnifier(vp_pos)

    def _update_overlay_align_magnifier(self, vp_pos: QtCore.QPoint | None) -> None:
        viewport = self.viewport()
        if not self._overlay_align_active or vp_pos is None or not viewport.isVisible():
            return
        if not viewport.rect().contains(vp_pos):
            if self._overlay_align_magnifier is not None:
                self._overlay_align_magnifier.hide()
            return
        magnifier = self._ensure_overlay_align_magnifier()
        half = _MAGNIFIER_SOURCE_PX // 2
        source = QtCore.QRect(
            vp_pos.x() - half,
            vp_pos.y() - half,
            _MAGNIFIER_SOURCE_PX,
            _MAGNIFIER_SOURCE_PX,
        )
        size = _MAGNIFIER_SOURCE_PX * _MAGNIFIER_ZOOM
        pixmap = QPixmap(size, size)
        pixmap.fill(self.palette().color(QPalette.ColorRole.Base))
        painter = QPainter(pixmap)
        captured = self._overlay_align_magnifier_source(source)
        painter.drawPixmap(
            QtCore.QRectF(0, 0, size, size),
            captured,
            QtCore.QRectF(0, 0, captured.width(), captured.height()),
        )
        snapped_scene = self._overlay_align_snapped_scene(self.mapToScene(vp_pos))
        snapped_vp = self.mapFromScene(snapped_scene)
        center_x = (snapped_vp.x() - source.x()) * _MAGNIFIER_ZOOM
        center_y = (snapped_vp.y() - source.y()) * _MAGNIFIER_ZOOM
        rgb = (
            _OVERLAY_MARKER_RGB
            if self._overlay_align_expects_overlay_point()
            else _DRAWING_MARKER_RGB
        )
        pen = QPen(QColor(*rgb))
        pen.setWidth(1)
        painter.setPen(pen)
        painter.drawLine(center_x, 0, center_x, size)
        painter.drawLine(0, center_y, size, center_y)
        painter.setPen(QPen(self.palette().color(QPalette.ColorRole.Mid)))
        painter.drawRect(0, 0, size - 1, size - 1)
        painter.end()
        magnifier.setPixmap(pixmap)
        x = vp_pos.x() + _MAGNIFIER_OFFSET_PX
        y = vp_pos.y() + _MAGNIFIER_OFFSET_PX
        if x + size > viewport.width():
            x = vp_pos.x() - _MAGNIFIER_OFFSET_PX - size
        if y + size > viewport.height():
            y = vp_pos.y() - _MAGNIFIER_OFFSET_PX - size
        magnifier.move(x, y)
        magnifier.show()
        magnifier.raise_()

    def _overlay_align_magnifier_source(self, source: QtCore.QRect) -> QPixmap:
        viewport = self.viewport()
        ratio = viewport.devicePixelRatioF()
        captured = QPixmap(
            max(1, round(source.width() * ratio)),
            max(1, round(source.height() * ratio)),
        )
        captured.setDevicePixelRatio(ratio)
        captured.fill(self.palette().color(QPalette.ColorRole.Base))
        viewport.render(
            captured,
            QtCore.QPoint(0, 0),
            QRegion(source),
            QWidget.RenderFlag.DrawWindowBackground,
        )
        return captured

    def _overlay_align_snapped_scene(self, scene_pos: QtCore.QPointF) -> QtCore.QPointF:
        return self._overlay_scene_point(self._overlay_align_page_point(scene_pos))
