import math

from PySide6.QtCore import QCoreApplication, QEvent, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QTransform
from PySide6.QtWidgets import QGraphicsPathItem, QGraphicsView
from shiboken6 import isValid

from ....modes.cursor import CURSOR_MODE_ANNOTATION_PLACE, CURSOR_MODE_PLACE
from .graphics_items import apply_page_transform

_DISPLAY_ZOOM_RATIO = 0.333
_FIT_IN_VIEW_MARGIN = 2


class ZoomHandlerMixin:
    def get_precise_viewport_scene_center(self) -> QPointF | None:
        viewport = self.viewport()
        if viewport is None or not viewport.size().isValid():
            return None
        inverse, invertible = self.viewportTransform().inverted()
        if not invertible:
            return None
        center = inverse.map(QRectF(viewport.rect()).center())
        if not (math.isfinite(center.x()) and math.isfinite(center.y())):
            return None
        return center

    def _remember_viewport_size(self) -> None:
        if self.viewport().size().isValid():
            self._last_visible_viewport_size = QSize(self.viewport().size())

    def predicted_visible_scene_rect(self) -> QRectF:
        size = self._last_visible_viewport_size
        if (
            self._load_view_applied
            or self._current_page is None
            or not self._load_geometry_ready
            or size.width() <= 0
            or size.height() <= 0
        ):
            return QRectF()
        restored = self._predicted_restore_rect(size)
        if restored is not None:
            return restored
        if self._load_initial_view_mode == "auto_zoom":
            return QRectF()
        return self._predicted_fit_rect(size)

    def _predicted_restore_rect(self, size: QSize) -> QRectF | None:
        if self._load_initial_view_mode != "restore" or self._scene_scale <= 0:
            return None
        zoom_fac, center_x, center_y = self._view_state_to_restore()
        center = self._persisted_coords_to_scene_center(center_x, center_y)
        if center is None or not (
            math.isfinite(center.x()) and math.isfinite(center.y())
        ):
            return None
        scale = zoom_fac / (self._scene_scale * _DISPLAY_ZOOM_RATIO)
        if not math.isfinite(scale) or scale < self.MIN_ZOOM or scale > self.MAX_ZOOM:
            return None
        page_rect = self._page_scene_rect()
        if page_rect.isNull() or not page_rect.isValid():
            return None
        if not page_rect.contains(center):
            return None
        return self._viewport_rect_around(center, size, scale)

    def _predicted_fit_rect(self, size: QSize) -> QRectF:
        target = self._page_reset_scene_rect()
        if target.isNull() or not target.isValid():
            target = self._scene.sceneRect()
        if not target.isValid():
            return QRectF()
        usable_width = max(1, size.width() - 2 * _FIT_IN_VIEW_MARGIN)
        usable_height = max(1, size.height() - 2 * _FIT_IN_VIEW_MARGIN)
        scale = min(usable_width / target.width(), usable_height / target.height())
        return self._viewport_rect_around(target.center(), size, scale)

    @staticmethod
    def _viewport_rect_around(center: QPointF, size: QSize, scale: float) -> QRectF:
        width = size.width() / scale
        height = size.height() / scale
        return QRectF(
            center.x() - width / 2.0, center.y() - height / 2.0, width, height
        )

    def scrollContentsBy(self, dx: int, dy: int) -> None:
        super().scrollContentsBy(dx, dy)
        if dx or dy:
            self._request_crosshair_repaint()
        if (dx or dy) and self._selected_uids:
            self.viewport().update()
        if (
            (dx or dy)
            and self._cursor_mode in (CURSOR_MODE_PLACE, CURSOR_MODE_ANNOTATION_PLACE)
            and self._place_preview_items
        ):
            self.refresh_place_preview_after_view_change()
        if self._paste_backout_active:
            self.refresh_paste_backout_preview_after_view_change()
        if self._uses_dynamic_tile_coverage():
            self._zoom_debouncer.handle_scale_changed(self.transform().m11())

    def fit_to_page(self):
        target_rect = self._page_reset_scene_rect()
        if target_rect.isNull() or not target_rect.isValid():
            target_rect = self._scene.sceneRect()
        if target_rect.isValid():
            self._fit_in_view_with_stable_scrollbars(target_rect)
            self._zoom_debouncer.handle_scale_changed(self.transform().m11())
            self.zoom_changed.emit(
                self.transform().m11() * self._scene_scale * _DISPLAY_ZOOM_RATIO
            )

    def reset_view(self) -> None:
        self._mark_user_view_changed_during_load()
        self.fit_to_page()
        self._publish_current_page_view_state(allow_pending_load=True)

    def _settle_scroll_bars(self) -> None:
        QCoreApplication.sendPostedEvents(self, QEvent.Type.MetaCall)

    def _fit_in_view_with_stable_scrollbars(self, target_rect: QRectF) -> None:
        h_policy = self.horizontalScrollBarPolicy()
        v_policy = self.verticalScrollBarPolicy()
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        try:
            self.fitInView(target_rect, Qt.AspectRatioMode.KeepAspectRatio)
        finally:
            self.setHorizontalScrollBarPolicy(h_policy)
            self.setVerticalScrollBarPolicy(v_policy)

    def _apply_zoom(self, factor: float) -> None:
        current_scale = self.transform().m11()
        tentative = current_scale * factor
        if tentative < self.MIN_ZOOM:
            factor = self.MIN_ZOOM / current_scale
        elif tentative > self.MAX_ZOOM:
            factor = self.MAX_ZOOM / current_scale
        self.scale(factor, factor)
        new_scale = self.transform().m11()
        self._zoom_debouncer.handle_scale_changed(new_scale)
        self.zoom_changed.emit(new_scale * self._scene_scale * _DISPLAY_ZOOM_RATIO)

    def _apply_zoom_centered(self, factor: float) -> None:
        anchor = self.transformationAnchor()
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        try:
            self._apply_zoom(factor)
        finally:
            self.setTransformationAnchor(anchor)

    def set_zoom_percent(self, percent: float) -> None:
        if not math.isfinite(percent) or percent <= 0 or self._scene_scale <= 0:
            return
        target_m11 = (percent / 100.0) / (self._scene_scale * _DISPLAY_ZOOM_RATIO)
        current = self.transform().m11()
        if current == 0:
            return
        self._mark_user_view_changed_during_load()
        self._apply_zoom_centered(target_m11 / current)
        self._publish_current_page_view_state()

    def zoom_in(self) -> None:
        self._mark_user_view_changed_during_load()
        self._apply_zoom_centered(self.ZOOM_FACTOR)
        self._publish_current_page_view_state()

    def zoom_out(self) -> None:
        self._mark_user_view_changed_during_load()
        self._apply_zoom_centered(1.0 / self.ZOOM_FACTOR)
        self._publish_current_page_view_state()

    def _current_page_scene_context(self):
        page = self._current_page
        scene_scale = self._scene_scale
        if page is None or scene_scale <= 0.0:
            return None
        width_pts = float(self._pdf_width_pts or page.width_pts or 0.0)
        height_pts = float(self._pdf_height_pts or page.height_pts or 0.0)
        width = width_pts * scene_scale
        height = height_pts * scene_scale
        if width <= 0.0 or height <= 0.0:
            return None
        return page, width, height

    def _view_state_page_transform(self, width: float, height: float) -> QTransform:
        transform = self._current_page_transform()
        if transform is None:
            return self._get_page_transform(width, height)
        return transform

    def _scene_center_to_persisted_coords(
        self, center_scene: QPointF
    ) -> tuple[float, float]:
        context = self._current_page_scene_context()
        if context is not None:
            page, scene_width, scene_height = context
            transform = self._view_state_page_transform(scene_width, scene_height)
            page_point = transform.inverted()[0].map(center_scene)
            converted = page.canvas_point_to_ost_page_pixels(
                page_point.x(),
                page_point.y(),
                scene_width,
                scene_height,
            )
            if converted is not None:
                return converted
        return center_scene.x(), center_scene.y()

    def _persisted_coords_to_scene_center(
        self, center_x: float, center_y: float
    ) -> QPointF | None:
        context = self._current_page_scene_context()
        if context is not None:
            page, scene_width, scene_height = context
            converted = page.ost_page_pixels_to_canvas_point(
                center_x,
                center_y,
                scene_width,
                scene_height,
            )
            if converted is not None:
                transform = self._view_state_page_transform(scene_width, scene_height)
                return transform.map(QPointF(converted[0], converted[1]))
        return None

    def _restored_view_state_is_valid(self, center: QPointF) -> bool:
        page_rect = self._page_scene_rect()
        if page_rect.isNull() or not page_rect.isValid():
            return False
        if not page_rect.contains(center):
            return False
        viewport = self.viewport()
        if viewport is None or not viewport.size().isValid():
            return False
        visible_rect = self.mapToScene(viewport.rect()).boundingRect()
        return not (visible_rect.isNull() or not visible_rect.isValid())

    def get_view_state(self) -> tuple[float, float, float]:
        m11 = self.transform().m11()
        zoom_fac = m11 * self._scene_scale * _DISPLAY_ZOOM_RATIO
        center = self.get_precise_viewport_scene_center()
        if center is None:
            return 0.0, 0.0, 0.0
        persisted_x, persisted_y = self._scene_center_to_persisted_coords(center)
        return zoom_fac, persisted_x, persisted_y

    def restore_view_state(
        self, zoom_fac: float, center_x: float, center_y: float
    ) -> bool:
        if zoom_fac <= 0 or self._scene_scale <= 0:
            return False
        center = self._persisted_coords_to_scene_center(center_x, center_y)
        if center is None or not (
            math.isfinite(center.x()) and math.isfinite(center.y())
        ):
            return False
        target_m11 = zoom_fac / (self._scene_scale * _DISPLAY_ZOOM_RATIO)
        if (
            not math.isfinite(target_m11)
            or target_m11 < self.MIN_ZOOM
            or target_m11 > self.MAX_ZOOM
        ):
            return False
        current = self.transform().m11()
        if current <= 0:
            return False
        original_transform = self.transform()
        original_h_scroll = self.horizontalScrollBar().value()
        original_v_scroll = self.verticalScrollBar().value()
        factor = target_m11 / current
        self.scale(factor, factor)
        self._settle_scroll_bars()
        self.centerOn(center)
        if not self._restored_view_state_is_valid(center):
            self.setTransform(original_transform)
            self.horizontalScrollBar().setValue(original_h_scroll)
            self.verticalScrollBar().setValue(original_v_scroll)
            return False
        new_scale = self.transform().m11()
        self._zoom_debouncer.handle_scale_changed(new_scale)
        self.zoom_changed.emit(zoom_fac)
        return True

    def zoom_to_rect(
        self,
        min_x: float,
        min_y: float,
        max_x: float,
        max_y: float,
        margin: float = 0.1,
    ) -> None:
        try:
            min_x, min_y, max_x, max_y, margin = (
                float(value) for value in (min_x, min_y, max_x, max_y, margin)
            )
        except (TypeError, ValueError):
            return
        if (
            not all(
                math.isfinite(value) for value in (min_x, min_y, max_x, max_y, margin)
            )
            or margin < 0
        ):
            return
        width = max_x - min_x
        height = max_y - min_y
        if width <= 0 or height <= 0:
            return
        cs = self._scene_builder.get_coordinate_system()
        tl_screen = cs.transform_to_2d(min_x, min_y)
        br_screen = cs.transform_to_2d(max_x, max_y)
        try:
            tl_x, tl_y = (float(value) for value in tl_screen)
            br_x, br_y = (float(value) for value in br_screen)
        except (TypeError, ValueError):
            return
        if not all(math.isfinite(value) for value in (tl_x, tl_y, br_x, br_y)):
            return
        screen_width = abs(br_x - tl_x)
        screen_height = abs(br_y - tl_y)
        margin_x = screen_width * margin
        margin_y = screen_height * margin
        page_local_rect = QRectF(
            min(tl_x, br_x) - margin_x,
            min(tl_y, br_y) - margin_y,
            screen_width + margin_x * 2,
            screen_height + margin_y * 2,
        )
        page_transform = self._current_page_transform()
        if page_transform is not None:
            page_local_rect = page_transform.mapRect(page_local_rect)
        if page_local_rect.isNull() or not page_local_rect.isValid():
            return
        self._mark_user_view_changed_during_load()
        self._fit_in_view_with_stable_scrollbars(page_local_rect)
        new_scale = self.transform().m11()
        self._zoom_debouncer.handle_scale_changed(new_scale)
        self.zoom_changed.emit(new_scale * self._scene_scale * _DISPLAY_ZOOM_RATIO)
        self._publish_current_page_view_state()

    def _get_page_transform(self, width: float, height: float) -> QTransform:
        transform = QTransform()
        transform.translate(width / 2, height / 2)
        if self._current_rotation != 0:
            transform.rotate(-self._current_rotation)
        scale_x = -1.0 if self._current_flip_x else 1.0
        scale_y = -1.0 if self._current_flip_y else 1.0
        transform.scale(scale_x, scale_y)
        transform.translate(-width / 2, -height / 2)
        return transform

    def _get_page_rect_dimensions(self) -> tuple[float, float] | None:
        if self._background_item is not None and isValid(self._background_item):
            rect = self._background_item.boundingRect()
        elif self._white_canvas_item is not None and isValid(self._white_canvas_item):
            rect = self._white_canvas_item.rect()
        else:
            return None
        w, h = rect.width(), rect.height()
        if w == 0 or h == 0:
            return None
        return w, h

    def _apply_page_transform_to_items(self):
        dims = self._get_page_rect_dimensions()
        if dims is None:
            return
        width, height = dims
        transform = self._get_page_transform(width, height)
        for ref_item in (self._background_item, self._white_canvas_item):
            if ref_item is not None and isValid(ref_item):
                ref_item.setTransform(transform)
        if (
            self._visible_frame_item is not None
            and self._visible_frame_kind in ("base", "composite")
            and isValid(self._visible_frame_item)
        ):
            self._visible_frame_item.setTransform(transform)
        for item in self._takeoff_items:
            if isValid(item):
                apply_page_transform(item, transform)
        for item in self._selection_items:
            if isValid(item) and isinstance(item, QGraphicsPathItem):
                item.setTransform(transform)
        for item in self._pdf_text_highlight_items:
            if isValid(item):
                item.setTransform(transform)

    def _current_page_transform(self):
        dims = self._get_page_rect_dimensions()
        if dims is None:
            return None
        return self._get_page_transform(*dims)
