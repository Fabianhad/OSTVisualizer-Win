import logging
import math
import weakref
from typing import Any

from PySide6.QtCore import QEvent, QRectF, Qt
from PySide6.QtGui import QPixmap, QTransform
from PySide6.QtWidgets import QGraphicsPixmapItem
from shiboken6 import isValid

from .....application.dtos.render_result_dto import RenderResult
from .....application.interfaces.i_page_rendering_service import RenderFrame
from .....application.render_quality import (
    CONSTRAINED_RENDER_SCALE_FLOOR,
    INTERACTIVE_PDF_RENDER_SCALE,
    RASTER_NATIVE_RENDER_SCALE,
    RENDER_SCALE_DECIMAL_PLACES,
    ZOOM_PDF_RENDER_SCALE_MIN,
    align_rendered_frame_origin,
    baseline_render_scale,
    quantize_constrained_render_scale,
    quantize_render_frame_coordinate,
)
from .....domain.entities.file_extensions import is_pdf_suffix
from .....domain.entities.page import Page
from ....scene.plan_view_z_order import (
    FOREGROUND_OVERLAY_Z,
    PAGE_IMAGE_Z,
    PAGE_VISIBLE_FRAME_Z,
    overlay_visual_z,
)
from ....texts import (
    PAGE_LOADER_LOG_OVERLAY_RENDER_HAS_NO_VALID_CALIBRATED,
)
from ....utils.image_show_mode import SHOW_BOTH, SHOW_OVERLAY
from ....visualization.pdf.page_cache import PageCache
from ....visualization.pdf.render_priority import RenderPriority
from .graphics_items import CoverablePixmapItem, ImageBackgroundItem, TileGraphicsItem

_RASTER_SCALE_TOLERANCE = 1e-6


logger = logging.getLogger(__name__)
_FRAME_SCALE_LOG_STEP = 0.125
_VISIBLE_FRAME_OVERSCAN_RATIO = 0.25
_BASE_RASTER_SCALE_STEP = 0.25
_BASE_RASTER_MAX_SCALE = 3.0
PLAN_VIEW_RASTER_ROTATION = 0
VISUAL_KIND_BASE = "base"
VISUAL_KIND_COMPOSITE = "composite"
VISUAL_KIND_OVERLAY = "overlay"
VISUAL_KIND_PAGE = "page"
_VISUAL_KIND_LOG_LABELS = {
    VISUAL_KIND_COMPOSITE: "Composite",
    VISUAL_KIND_OVERLAY: "Overlay",
    VISUAL_KIND_PAGE: "Page",
}


def _placement_value(value):
    if isinstance(value, (list, tuple)):
        return tuple(float(part) for part in value)
    return value


class PageLoaderMixin:
    def set_page_visual_reveal_deferred(self, deferred: bool) -> None:
        self._defer_page_visual_reveal = deferred
        if not deferred:
            return
        self._deferred_page_visual_result = None

    def reveal_deferred_page_visual(self) -> None:
        self._defer_page_visual_reveal = False
        deferred = self._deferred_page_visual_result
        self._deferred_page_visual_result = None
        if deferred is None:
            self._set_page_overlay_items_visible(True)
            self._sync_page_image_layer_visibility()
            return
        render_type, data, result = deferred
        if render_type == VISUAL_KIND_COMPOSITE:
            self._apply_composite_result(data, result)
        elif render_type == VISUAL_KIND_PAGE:
            self._apply_page_result(data, result)
        elif render_type == VISUAL_KIND_OVERLAY:
            self._apply_overlay_result(data, result)
        self._set_page_overlay_items_visible(True)
        self._sync_page_image_layer_visibility()

    def _defer_page_visual_result(
        self, render_type: str, data: dict, result: RenderResult
    ) -> bool:
        if not self._defer_page_visual_reveal:
            return False
        self._deferred_page_visual_result = (render_type, data, result)
        if not self._load_geometry_ready:
            self._mark_load_geometry_ready()
        return True

    def _advance_render_generation(self) -> int:
        self._page_render_generation_id += 1
        return self._page_render_generation_id

    def _is_current_async_result(self, load_token: str, render_identity) -> bool:
        return (
            load_token == self._current_load_token
            and render_identity == self._current_render_identity
        )

    def _is_stale_generation(self, generation_id: int) -> bool:
        return generation_id != self._page_render_generation_id

    def load_composite_async(self, page: Page, bid_ref, render_scale: float):
        request_id = self._rendering_service.render_composite_async(
            page=page,
            bid_ref=bid_ref,
            render_scale=render_scale,
            rotation=PLAN_VIEW_RASTER_ROTATION,
            callback=self._on_composite_loaded,
            priority=RenderPriority.REQUIRED_PAGE,
        )
        self._current_render_requests.append(request_id)

    def load_page_async(
        self,
        file_path: str,
        page_index: int,
        scale: float,
        invert: bool,
        bitonal: bool,
        tint_rgb: tuple[int, int, int] | None = None,
    ):
        request_id = self._rendering_service.render_page_async(
            file_path=file_path,
            page_index=page_index,
            scale=scale,
            rotation=PLAN_VIEW_RASTER_ROTATION,
            callback=self._on_page_loaded,
            priority=RenderPriority.REQUIRED_PAGE,
            invert=invert,
            bitonal=bitonal,
            tint_rgb=tint_rgb,
        )
        self._current_render_requests.append(request_id)

    def load_overlay_async(
        self,
        page: Page,
        show_mode: int,
        render_scale: float,
    ):
        if not page.overlay_image_path:
            return
        request_id = self._rendering_service.render_overlay_async(
            page=page,
            show_mode=show_mode,
            rotation=PLAN_VIEW_RASTER_ROTATION,
            callback=self._on_overlay_loaded,
            priority=RenderPriority.REQUIRED_PAGE,
            render_scale=render_scale,
        )
        self._current_render_requests.append(request_id)

    def _resolve_pending_render(
        self, result: RenderResult, render_type: str
    ) -> dict | None:
        if result.request_id in self._current_render_requests:
            self._current_render_requests.remove(result.request_id)
        else:
            return None
        data = self._pending_page_data
        if not result.success or not result.image:
            logger.warning(
                "%s render failed: %s",
                _VISUAL_KIND_LOG_LABELS.get(render_type, render_type),
                result.error,
            )
            if data and self._is_current_async_result(
                data.get("load_token"), data.get("render_identity")
            ):
                self._pending_page_data = None
                self._mark_load_geometry_ready()
                message, tooltip = self._missing_page_file_status_text(
                    data, render_type, result.error
                )
                self._show_missing_page_file_status(message, tooltip)
            return None
        if not data:
            return None
        if not self._is_current_async_result(
            data.get("load_token"), data.get("render_identity")
        ):
            return None
        return data

    def _replace_background_item(self, item: ImageBackgroundItem) -> None:
        self._remove_background_item()
        self._background_item = item
        self._background_item.setZValue(PAGE_IMAGE_Z)
        self._scene.addItem(self._background_item)

    def _remove_background_item(self) -> None:
        if self._background_item is None:
            return
        if not isValid(self._background_item):
            self._background_item = None
            return
        self._background_item.clear_image()
        if self._background_item.scene() is self._scene:
            self._scene.removeItem(self._background_item)
        self._background_item = None

    def _remove_tile_item(self, item: TileGraphicsItem) -> None:
        if not isValid(item):
            return
        item.clear_image()
        if item.scene() is self._scene:
            self._scene.removeItem(item)

    def _remove_overlay_item(self, item: QGraphicsPixmapItem) -> None:
        if not isValid(item):
            return
        item.setPixmap(QPixmap())
        if item.scene() is self._scene:
            self._scene.removeItem(item)

    def _device_pixel_ratio(self) -> float:
        viewport = self.viewport()
        if viewport is not None:
            return max(1.0, float(viewport.devicePixelRatioF()))
        return max(1.0, float(self.devicePixelRatioF()))

    def _max_base_raster_scale(self) -> float:
        raster_width_pts, raster_height_pts = self._active_tile_raster_dimensions()
        if raster_width_pts <= 0 or raster_height_pts <= 0:
            return _BASE_RASTER_MAX_SCALE
        return max(
            0.25,
            PageCache.cacheable_base_render_scale(
                raster_width_pts,
                raster_height_pts,
                _BASE_RASTER_MAX_SCALE,
            ),
        )

    def _cache_aware_base_raster_scale(
        self,
        desired_scale: float,
        pdf_width_pts: float | None = None,
        pdf_height_pts: float | None = None,
    ) -> float:
        width_pts, height_pts = self._rendered_pdf_page_dimensions(
            pdf_width_pts=pdf_width_pts,
            pdf_height_pts=pdf_height_pts,
        )
        return PageCache.cacheable_base_render_scale(
            width_pts,
            height_pts,
            desired_scale,
        )

    def _quantize_base_raster_scale(self, scale: float) -> float:
        max_scale = self._max_base_raster_scale()
        min_scale = min(ZOOM_PDF_RENDER_SCALE_MIN, max_scale)
        clamped = max(min_scale, min(max_scale, scale))
        quantized = (
            math.ceil((clamped - 1e-9) / _BASE_RASTER_SCALE_STEP)
            * _BASE_RASTER_SCALE_STEP
        )
        return round(min(max_scale, quantized), RENDER_SCALE_DECIMAL_PLACES)

    def _target_base_raster_scale(
        self, default_scale: float, view_m11: float | None = None
    ) -> float:
        if not self._can_zoom_rerender:
            return self._cache_aware_base_raster_scale(default_scale)
        if self._disable_high_resolution_images:
            return self._cache_aware_base_raster_scale(INTERACTIVE_PDF_RENDER_SCALE)
        view_transform_scale = (
            view_m11 if view_m11 and view_m11 > 0 else self.transform().m11()
        )
        if view_transform_scale <= 0:
            return self._cache_aware_base_raster_scale(default_scale)
        target_scale = (
            self._scene_scale * view_transform_scale * self._device_pixel_ratio()
        )
        return self._quantize_base_raster_scale(target_scale)

    def _uses_pdf_base_raster(self, data: dict) -> bool:
        page = data["page"]
        return bool(page and page.image_path and is_pdf_suffix(page.image_path))

    def _rendered_pdf_page_dimensions(
        self,
        pdf_width_pts: float | None = None,
        pdf_height_pts: float | None = None,
    ) -> tuple[float, float]:
        width = float(self._pdf_width_pts if pdf_width_pts is None else pdf_width_pts)
        height = float(
            self._pdf_height_pts if pdf_height_pts is None else pdf_height_pts
        )
        return width, height

    def _uses_overlay_pdf_tiles(self) -> bool:
        return (
            self._primary_tiles_use_overlay_pdf() or self._uses_both_overlay_pdf_tiles()
        )

    def _primary_tiles_use_overlay_pdf(self) -> bool:
        page = self._current_page
        return bool(
            page
            and self._loaded_visual_kind == VISUAL_KIND_OVERLAY
            and page.image_show_mode == SHOW_OVERLAY
            and page.overlay_image_path
            and is_pdf_suffix(page.overlay_image_path)
        )

    def _uses_both_overlay_pdf_tiles(self) -> bool:
        page = self._current_page
        return bool(
            page
            and self._loaded_visual_kind == VISUAL_KIND_OVERLAY
            and page.image_show_mode == SHOW_BOTH
            and page.overlay_image_path
            and is_pdf_suffix(page.overlay_image_path)
        )

    def _uses_dynamic_tile_coverage(self) -> bool:
        return self._can_zoom_rerender or self._uses_overlay_pdf_tiles()

    def _page_scene_size(self, view_scale: float) -> tuple[float, float]:
        width, height = self._rendered_pdf_page_dimensions()
        return self._get_page_rect_dimensions() or (
            width * view_scale,
            height * view_scale,
        )

    def _overlay_scene_transform(self, view_scale: float) -> QTransform:
        return self._get_page_transform(*self._page_scene_size(view_scale))

    def _active_tile_raster_dimensions(self) -> tuple[float, float]:
        if self._primary_tiles_use_overlay_pdf():
            return self._overlay_tile_raster_dimensions()
        return self._rendered_pdf_page_dimensions()

    def _overlay_tile_raster_dimensions(self) -> tuple[float, float]:
        width = self._overlay_pdf_width_pts
        height = self._overlay_pdf_height_pts
        if width > 0.0 and height > 0.0:
            return width, height
        return self._rendered_pdf_page_dimensions()

    def _overlay_frame(self, page: Page) -> Page:
        return page.overlay_frame((self._pdf_width_pts, self._pdf_height_pts))

    def _overlay_pdf_tile_transform(self) -> QTransform | None:
        page = self._current_page
        transform = QTransform()
        if page is None:
            return transform
        frame = self._overlay_frame(page)
        rect_x, rect_y, rect_w, rect_h = frame.overlay_rect_page_points()
        if rect_w <= 0.0 or rect_h <= 0.0:
            return None
        source_w = self._overlay_pdf_width_pts
        source_h = self._overlay_pdf_height_pts
        if source_w <= 0.0 or source_h <= 0.0:
            return transform
        transform.translate(
            rect_x * self._scene_scale,
            rect_y * self._scene_scale,
        )
        total_rotation = page.overlay_rotation + page.deskew_rotation_overlay
        if total_rotation != 0:
            transform.rotate(math.degrees(total_rotation))
        transform.scale(rect_w / source_w, rect_h / source_h)
        return transform * self._overlay_scene_transform(self._scene_scale)

    def _logical_page_scene_dimensions(
        self, data: dict, result: RenderResult
    ) -> tuple[float, float]:
        if not self._uses_pdf_base_raster(data):
            canvas = self._white_canvas_item
            if (
                canvas is not None
                and data.get("base_raster_scale", RASTER_NATIVE_RENDER_SCALE)
                < RASTER_NATIVE_RENDER_SCALE
            ):
                return canvas.rect().width(), canvas.rect().height()
            return float(result.image.width()), float(result.image.height())
        width, height = self._rendered_pdf_page_dimensions(
            pdf_width_pts=data["pdf_width_pts"],
            pdf_height_pts=data["pdf_height_pts"],
        )
        return width * self._scene_scale, height * self._scene_scale

    def _complete_page_visual_load(self) -> None:
        self._pending_page_data = None
        self._mark_load_geometry_ready()

    def _clear_overlay_items(self) -> None:
        for item in self._overlay_items:
            self._remove_overlay_item(item)
        self._overlay_items.clear()

    def _ensure_page_canvas(self, width: float, height: float) -> None:
        if width <= 0.0 or height <= 0.0:
            return
        if (
            self._white_canvas_item is not None
            and isValid(self._white_canvas_item)
            and self._white_canvas_item.scene() is self._scene
        ):
            self._white_canvas_item.setRect(0.0, 0.0, width, height)
            return
        self._white_canvas_item = self._scene_builder.create_white_canvas(
            self._scene,
            width,
            height,
            color=self._page_canvas_color(),
        )

    def _on_composite_loaded(self, result: RenderResult):
        data = self._resolve_pending_render(result, VISUAL_KIND_COMPOSITE)
        if data is None:
            return
        if self._defer_page_visual_result(VISUAL_KIND_COMPOSITE, data, result):
            return
        self._apply_composite_result(data, result)

    def _apply_composite_result(self, data: dict, result: RenderResult) -> None:
        self._clear_missing_page_file_status()
        self._clear_overlay_items()
        scene_width, scene_height = self._logical_page_scene_dimensions(data, result)
        self._ensure_page_canvas(scene_width, scene_height)
        background_item = ImageBackgroundItem(
            result.image,
            scene_width,
            scene_height,
        )
        self._replace_background_item(background_item)
        self._loaded_visual_kind = VISUAL_KIND_COMPOSITE
        self._base_raster_scale = data["base_raster_scale"]
        self._apply_page_transform_to_items()
        self._sync_page_image_layer_visibility()
        self._complete_page_visual_load()

    def _on_page_loaded(self, result: RenderResult):
        data = self._resolve_pending_render(result, VISUAL_KIND_PAGE)
        if data is None:
            return
        if self._defer_page_visual_result(VISUAL_KIND_PAGE, data, result):
            return
        self._apply_page_result(data, result)

    def _apply_page_result(self, data: dict, result: RenderResult) -> None:
        self._clear_missing_page_file_status()
        self._clear_overlay_items()
        scene_width, scene_height = self._logical_page_scene_dimensions(data, result)
        self._ensure_page_canvas(scene_width, scene_height)
        background_item = ImageBackgroundItem(
            result.image,
            scene_width,
            scene_height,
        )
        self._replace_background_item(background_item)
        self._loaded_visual_kind = VISUAL_KIND_PAGE
        self._base_raster_scale = data["base_raster_scale"]
        self._apply_page_transform_to_items()
        self._sync_page_image_layer_visibility()
        self._update_scene_rect()
        if self._load_view_applied:
            self._update_tile_coverage(self.transform().m11())
        page = data["page"]
        show_mode = data["show_mode"]
        show_overlay = data["show_overlay"]
        if show_overlay and show_mode != SHOW_OVERLAY and page.has_overlay:
            overlay_render_scale = baseline_render_scale(
                is_pdf=bool(
                    page.overlay_image_path and is_pdf_suffix(page.overlay_image_path)
                )
            )
            data["overlay_render_scale"] = overlay_render_scale
            self.load_overlay_async(
                page,
                show_mode,
                overlay_render_scale,
            )
        else:
            self._complete_page_visual_load()

    def _on_overlay_loaded(self, result: RenderResult):
        data = self._resolve_pending_render(result, VISUAL_KIND_OVERLAY)
        if data is None:
            return
        if self._defer_page_visual_result(VISUAL_KIND_OVERLAY, data, result):
            return
        self._apply_overlay_result(data, result)

    def _apply_overlay_result(self, data: dict, result: RenderResult) -> None:
        self._clear_missing_page_file_status()
        page = data["page"]
        view_scale = data["view_scale"]
        show_mode = data["show_mode"]
        render_scale = data["overlay_render_scale"]
        overlay_pixmap = QPixmap.fromImage(result.image)
        item = self._create_overlay_graphics_item(
            overlay_pixmap, page, view_scale, show_mode
        )
        self._clear_overlay_items()
        self._loaded_visual_kind = VISUAL_KIND_OVERLAY
        self._base_raster_scale = render_scale
        if item is not None:
            self._scene.addItem(item)
            self._overlay_items.append(item)
        else:
            logger.warning(PAGE_LOADER_LOG_OVERLAY_RENDER_HAS_NO_VALID_CALIBRATED)
        self._sync_page_image_layer_visibility()
        self._complete_page_visual_load()

    def _sync_overlay_move_hidden_normal_visuals(self) -> None:
        if self._overlay_move_normal_visuals_hidden:
            self._hide_overlay_move_normal_visuals()
            self._set_overlay_move_preview_items_visible(True)

    def _create_overlay_graphics_item(
        self,
        overlay_pixmap: Any,
        page: Page,
        view_scale: float,
        show_mode: int,
    ):
        item = CoverablePixmapItem(overlay_pixmap)
        item.setZValue(
            overlay_visual_z(
                show_mode,
                primary_z=PAGE_IMAGE_Z,
                foreground_z=FOREGROUND_OVERLAY_Z,
            )
        )
        overlay_width = overlay_pixmap.width()
        overlay_height = overlay_pixmap.height()
        is_pdf = is_pdf_suffix(page.overlay_image_path)
        if is_pdf:
            item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        transform = self._overlay_graphics_transform(
            page, overlay_width, overlay_height, view_scale
        )
        if transform is None:
            return None
        item.setTransform(transform)
        return item

    def _overlay_graphics_transform(
        self,
        page: Page,
        overlay_width: float,
        overlay_height: float,
        view_scale: float,
    ) -> QTransform | None:
        frame = self._overlay_frame(page)
        rect_x, rect_y, rect_w, rect_h = frame.overlay_rect_canvas(
            frame.effective_width_pts * view_scale,
            frame.effective_height_pts * view_scale,
        )
        if overlay_width <= 0 or overlay_height <= 0 or rect_w <= 0.0 or rect_h <= 0.0:
            return None
        transform = QTransform()
        transform.translate(rect_x, rect_y)
        total_rotation = page.overlay_rotation + page.deskew_rotation_overlay
        if total_rotation != 0:
            transform.rotate(math.degrees(total_rotation))
        transform.scale(rect_w / overlay_width, rect_h / overlay_height)
        return transform * self._overlay_scene_transform(view_scale)

    def _compute_frame_scale(self, view_m11: float) -> float:
        display_scale = self._scene_scale * view_m11 * self._device_pixel_ratio()
        max_scale = self._scene_scale * self.MAX_ZOOM * self._device_pixel_ratio()
        return max(CONSTRAINED_RENDER_SCALE_FLOOR, min(max_scale, display_scale))

    def _quantize_frame_scale(self, scale: float) -> float:
        if scale <= ZOOM_PDF_RENDER_SCALE_MIN:
            return ZOOM_PDF_RENDER_SCALE_MIN
        log_scale = math.log2(scale)
        quantized_log = (
            math.ceil((log_scale - 1e-9) / _FRAME_SCALE_LOG_STEP)
            * _FRAME_SCALE_LOG_STEP
        )
        return round(
            max(ZOOM_PDF_RENDER_SCALE_MIN, 2**quantized_log),
            RENDER_SCALE_DECIMAL_PLACES,
        )

    def _clear_tiles(self) -> None:
        self._clear_visible_frame()
        self._sync_page_image_layer_visibility()

    def _set_low_res_base_item_visible(self, visible: bool) -> None:
        if self._background_item is not None and isValid(self._background_item):
            self._background_item.setVisible(visible)

    def _page_image_layer_visible(self) -> bool:
        return bool(self._current_page is None or self._current_page.layer_visible)

    def _has_loaded_page_visual_items(self) -> bool:
        if self._background_item is not None and isValid(self._background_item):
            return True
        if self._visible_frame_item is not None and isValid(self._visible_frame_item):
            return True
        return any(isValid(item) for item in self._overlay_items)

    def _sync_page_image_layer_visibility(self) -> None:
        image_visible = self._page_image_layer_visible()
        self._set_low_res_base_item_visible(image_visible)
        self._set_low_res_overlay_items_visible(image_visible)
        if self._visible_frame_item is not None and isValid(self._visible_frame_item):
            self._visible_frame_item.setVisible(image_visible)
        if self._white_canvas_item is not None and isValid(self._white_canvas_item):
            self._white_canvas_item.setVisible(self._current_page is not None)
        self._sync_overlay_move_hidden_normal_visuals()

    def _low_res_layer_covered_by_frame(self) -> str | None:
        item = self._visible_frame_item
        if item is None or not isValid(item) or not item.isVisible():
            return None
        if self._visible_frame_kind == VISUAL_KIND_OVERLAY:
            if not self._primary_tiles_use_overlay_pdf():
                return None
            layer = VISUAL_KIND_OVERLAY
        else:
            layer = VISUAL_KIND_BASE
        visible = item.mapFromScene(self.mapToScene(self.viewport().rect()))
        bounds = item.boundingRect()
        if all(bounds.contains(visible.at(index)) for index in range(visible.count())):
            return layer
        return None

    def _sync_low_res_layers_under_frame(self) -> None:
        covered = None
        if not (
            self._overlay_move_normal_visuals_hidden
            or self._defer_page_visual_reveal
            or self._current_page is None
        ):
            covered = self._low_res_layer_covered_by_frame()
        viewport = self.viewport()
        self._cover_low_res_item(
            self._background_item, viewport if covered == VISUAL_KIND_BASE else None
        )
        for item in self._overlay_items:
            self._cover_low_res_item(
                item, viewport if covered == VISUAL_KIND_OVERLAY else None
            )

    def _loaded_overlay_placement_is_stale(self) -> bool:
        loaded = self._current_render_identity
        page = self._current_page
        if not loaded or page is None:
            return False
        placement = (
            ("overlay_rect", page.overlay_rect),
            ("overlay_rotation", page.overlay_rotation),
            ("overlay_deskew", page.deskew_rotation_overlay),
            ("overlay_units_per_sheet_inch", page.overlay_units_per_sheet_inch),
        )
        return any(
            _placement_value(loaded.get(key)) != _placement_value(value)
            for key, value in placement
            if key in loaded
        )

    @staticmethod
    def _cover_low_res_item(item, widget) -> None:
        if item is not None and isValid(item):
            item.set_covered_widget(widget)

    def viewportEvent(self, event) -> bool:
        if event.type() == QEvent.Type.Paint:
            self._sync_low_res_layers_under_frame()
        return super().viewportEvent(event)

    def _set_low_res_overlay_items_visible(self, visible: bool) -> None:
        for item in self._overlay_items:
            if isValid(item):
                item.setVisible(visible)

    def _tiles_active(self) -> bool:
        return bool(
            self._visible_frame_item
            or self._visible_frame_request_id
            or self._visible_frame_scale > 0
        )

    def _cancel_high_res_frame_requests(self) -> None:
        self._cancel_visible_frame_request()

    def _cancel_visible_frame_request(self) -> None:
        if self._visible_frame_request_id:
            self._rendering_service.cancel_request(self._visible_frame_request_id)
        self._reset_visible_frame_render_loading()
        self._visible_frame_request_id = None
        self._pending_visible_frame_metadata = None
        self._restore_visible_frame_state_from_current_metadata()

    def _clear_visible_frame(self) -> None:
        self._cancel_visible_frame_request()
        if self._visible_frame_item is not None:
            self._remove_tile_item(self._visible_frame_item)
        self._visible_frame_item = None
        self._visible_frame_key = None
        self._visible_frame_metadata = None
        self._visible_frame_kind = None
        self._visible_frame_scale = 0.0

    def _visible_frame_overlay_state_key(self, page: Page, kind: str):
        if kind not in (VISUAL_KIND_COMPOSITE, VISUAL_KIND_OVERLAY):
            return None
        overlay_rect = self._overlay_rect_tuple(page)
        if overlay_rect is None:
            return None
        return (
            page.overlay_image_path or "",
            tuple(round(value, 6) for value in overlay_rect),
            round(float(page.overlay_rotation or 0.0), 6),
            round(float(page.deskew_rotation_overlay or 0.0), 6),
            page.overlay_units_per_sheet_inch,
        )

    def _visible_frame_render_identity_key(self):
        return tuple(
            sorted(
                (str(key), repr(value))
                for key, value in (self._current_render_identity or {}).items()
            )
        )

    @staticmethod
    def _visible_frame_rect_tuple(context: dict, prefix: str = "frame"):
        return (
            float(context[f"{prefix}_x_pts"]),
            float(context[f"{prefix}_y_pts"]),
            float(context[f"{prefix}_w_pts"]),
            float(context[f"{prefix}_h_pts"]),
        )

    @staticmethod
    def _visible_frame_rect_contains(outer, inner) -> bool:
        epsilon = 1e-3
        outer_x, outer_y, outer_w, outer_h = outer
        inner_x, inner_y, inner_w, inner_h = inner
        return (
            outer_x <= inner_x + epsilon
            and outer_y <= inner_y + epsilon
            and outer_x + outer_w + epsilon >= inner_x + inner_w
            and outer_y + outer_h + epsilon >= inner_y + inner_h
        )

    def _visible_frame_metadata_from_context(self, context: dict) -> dict:
        return {
            "identity": context["identity"],
            "key": context["key"],
            "kind": context["kind"],
            "page_uid": context["page_uid"],
            "file_path": context["file_path"],
            "page_index": context["page_index"],
            "scale": context["scale"],
            "render_scale": context["scale"],
            "rotation": context["rotation"],
            "render_identity": context["render_identity"],
            "overlay_state_key": context["overlay_state_key"],
            "source_dimensions": (
                context["source_w_pts"],
                context["source_h_pts"],
            ),
            "frame_rect": self._visible_frame_rect_tuple(context, "frame"),
            "visible_rect": self._visible_frame_rect_tuple(context, "visible"),
        }

    def _visible_frame_metadata_covers(self, metadata: dict | None, context: dict):
        if not metadata:
            return False
        if metadata.get("identity") != context["identity"]:
            return False
        return self._visible_frame_rect_contains(
            metadata.get("frame_rect", (0.0, 0.0, 0.0, 0.0)),
            self._visible_frame_rect_tuple(context, "visible"),
        )

    def _restore_visible_frame_state_from_current_metadata(self) -> None:
        if self._visible_frame_metadata is None:
            self._visible_frame_key = None
            self._visible_frame_kind = None
            self._visible_frame_scale = 0.0
            return
        self._visible_frame_key = self._visible_frame_metadata.get("key")
        self._visible_frame_kind = self._visible_frame_metadata.get("kind")
        self._visible_frame_scale = self._visible_frame_metadata.get("scale", 0.0)

    def _visible_frame_item_transform(self, context: dict) -> QTransform | None:
        if context["kind"] == VISUAL_KIND_OVERLAY:
            return self._overlay_pdf_tile_transform()
        return self._get_page_transform(
            context["source_w_pts"] * self._scene_scale,
            context["source_h_pts"] * self._scene_scale,
        )

    def _visible_frame_local_rect(self, context: dict, image) -> QRectF:
        scale = context["scale"]
        frame_scene_x = (
            align_rendered_frame_origin(context["frame_x_pts"], scale)
            * self._scene_scale
        )
        frame_scene_y = (
            align_rendered_frame_origin(context["frame_y_pts"], scale)
            * self._scene_scale
        )
        frame_scene_w = float(image.width()) * self._scene_scale / scale
        frame_scene_h = float(image.height()) * self._scene_scale / scale
        return QRectF(
            float(frame_scene_x),
            float(frame_scene_y),
            float(max(1.0, frame_scene_w)),
            float(max(1.0, frame_scene_h)),
        )

    def _build_visible_frame_context(self, frame_scale: float) -> dict | None:
        page = self._current_page
        viewport = self.viewport()
        if (
            page is None
            or viewport is None
            or not viewport.rect().isValid()
            or frame_scale <= 0.0
        ):
            return None
        if self._is_composite_mode:
            kind = VISUAL_KIND_COMPOSITE
            file_path = page.image_path
            page_index = page.page_index
            rotation = PLAN_VIEW_RASTER_ROTATION
            source_w_pts, source_h_pts = self._rendered_pdf_page_dimensions()
            transform = self._get_page_transform(
                source_w_pts * self._scene_scale,
                source_h_pts * self._scene_scale,
            )
        elif (
            self._primary_tiles_use_overlay_pdf() or self._uses_both_overlay_pdf_tiles()
        ):
            kind = VISUAL_KIND_OVERLAY
            file_path = page.overlay_image_path
            page_index = 0
            rotation = PLAN_VIEW_RASTER_ROTATION
            source_w_pts, source_h_pts = self._overlay_tile_raster_dimensions()
            transform = self._overlay_pdf_tile_transform()
            if transform is None:
                return None
        elif self._can_zoom_rerender:
            kind = VISUAL_KIND_BASE
            file_path = page.image_path
            page_index = page.page_index
            rotation = PLAN_VIEW_RASTER_ROTATION
            source_w_pts, source_h_pts = self._rendered_pdf_page_dimensions()
            transform = self._get_page_transform(
                source_w_pts * self._scene_scale,
                source_h_pts * self._scene_scale,
            )
        else:
            return None
        if (
            not file_path
            or source_w_pts <= 0.0
            or source_h_pts <= 0.0
            or self._scene_scale <= 0.0
        ):
            return None
        transform_inv, invertible = transform.inverted()
        viewport_polygon = self.mapToScene(viewport.rect())
        if invertible:
            viewport_local_rect = transform_inv.map(viewport_polygon).boundingRect()
        else:
            viewport_local_rect = viewport_polygon.boundingRect()
        source_local_rect = QRectF(
            0.0,
            0.0,
            source_w_pts * self._scene_scale,
            source_h_pts * self._scene_scale,
        )
        visible_local_rect = viewport_local_rect.intersected(source_local_rect)
        if visible_local_rect.isNull() or visible_local_rect.isEmpty():
            return None
        visible_x_pts = visible_local_rect.left() / self._scene_scale
        visible_y_pts = visible_local_rect.top() / self._scene_scale
        visible_w_pts = visible_local_rect.width() / self._scene_scale
        visible_h_pts = visible_local_rect.height() / self._scene_scale
        if visible_w_pts <= 0.0 or visible_h_pts <= 0.0:
            return None
        buffer_w_pts = visible_w_pts * _VISIBLE_FRAME_OVERSCAN_RATIO
        buffer_h_pts = visible_h_pts * _VISIBLE_FRAME_OVERSCAN_RATIO
        frame_x_pts = max(0.0, visible_x_pts - buffer_w_pts)
        frame_y_pts = max(0.0, visible_y_pts - buffer_h_pts)
        frame_right_pts = min(
            source_w_pts, visible_x_pts + visible_w_pts + buffer_w_pts
        )
        frame_bottom_pts = min(
            source_h_pts, visible_y_pts + visible_h_pts + buffer_h_pts
        )
        frame_w_pts = frame_right_pts - frame_x_pts
        frame_h_pts = frame_bottom_pts - frame_y_pts
        if frame_w_pts <= 0.0 or frame_h_pts <= 0.0:
            return None
        overlay_state_key = self._visible_frame_overlay_state_key(page, kind)
        render_identity = self._visible_frame_render_identity_key()
        quantized_frame_scale = quantize_constrained_render_scale(frame_scale)
        identity = (
            kind,
            page.uid,
            file_path,
            page_index,
            quantized_frame_scale,
            rotation,
            render_identity,
            overlay_state_key,
            quantize_render_frame_coordinate(source_w_pts),
            quantize_render_frame_coordinate(source_h_pts),
        )
        key = (
            kind,
            file_path,
            page_index,
            quantized_frame_scale,
            rotation,
            page.uid,
            quantize_render_frame_coordinate(frame_x_pts),
            quantize_render_frame_coordinate(frame_y_pts),
            quantize_render_frame_coordinate(frame_w_pts),
            quantize_render_frame_coordinate(frame_h_pts),
            overlay_state_key,
        )
        return {
            "kind": kind,
            "page_uid": page.uid,
            "file_path": file_path,
            "page_index": page_index,
            "scale": quantized_frame_scale,
            "rotation": rotation,
            "render_identity": render_identity,
            "overlay_state_key": overlay_state_key,
            "frame_x_pts": frame_x_pts,
            "frame_y_pts": frame_y_pts,
            "frame_w_pts": frame_w_pts,
            "frame_h_pts": frame_h_pts,
            "visible_x_pts": visible_x_pts,
            "visible_y_pts": visible_y_pts,
            "visible_w_pts": visible_w_pts,
            "visible_h_pts": visible_h_pts,
            "source_w_pts": source_w_pts,
            "source_h_pts": source_h_pts,
            "identity": identity,
            "key": key,
        }

    def _request_visible_frame(self, context: dict) -> None:
        if self._visible_frame_item is not None and self._visible_frame_metadata_covers(
            self._visible_frame_metadata, context
        ):
            if (
                self._visible_frame_request_id is not None
                and not self._visible_frame_metadata_covers(
                    self._pending_visible_frame_metadata, context
                )
            ):
                self._cancel_visible_frame_request()
            self._sync_page_image_layer_visibility()
            return
        if (
            self._visible_frame_request_id is not None
            and self._visible_frame_metadata_covers(
                self._pending_visible_frame_metadata, context
            )
        ):
            self._sync_page_image_layer_visibility()
            return
        page = self._current_page
        if page is None:
            return
        self._cancel_visible_frame_request()
        generation_id = self._advance_render_generation()
        metadata = self._visible_frame_metadata_from_context(context)
        key = context["key"]
        self._visible_frame_key = key
        self._visible_frame_kind = context["kind"]
        self._visible_frame_scale = context["scale"]
        self._pending_visible_frame_metadata = metadata
        self._sync_page_image_layer_visibility()
        load_token = self._current_load_token
        render_identity = dict(self._current_render_identity or {})
        loading_token = self._start_visible_frame_render_loading()
        weak_self = weakref.ref(self)

        def on_frame_loaded(result: RenderResult) -> None:
            view = weak_self()
            if view is not None:
                view._on_visible_frame_loaded(
                    result,
                    dict(context),
                    load_token,
                    render_identity,
                    generation_id,
                    loading_token,
                )

        if context["kind"] == VISUAL_KIND_COMPOSITE:
            request_id = self._rendering_service.render_composite_frame_async(
                page=page,
                bid_ref=self._current_bid_ref,
                scale=context["scale"],
                rotation=context["rotation"],
                frame=RenderFrame(
                    context["frame_x_pts"],
                    context["frame_y_pts"],
                    context["frame_w_pts"],
                    context["frame_h_pts"],
                ),
                callback=on_frame_loaded,
                priority=RenderPriority.VISIBLE_FRAME,
            )
        else:
            tint_rgb = None
            if (
                context["kind"] == VISUAL_KIND_BASE
                and page.image_show_mode == SHOW_BOTH
                and page.has_overlay
            ):
                tint_rgb = (255, 80, 80)
            elif (
                context["kind"] == VISUAL_KIND_OVERLAY
                and page.image_show_mode == SHOW_BOTH
            ):
                tint_rgb = (80, 80, 255)
            request_id = self._rendering_service.render_frame_async(
                file_path=context["file_path"],
                page_index=context["page_index"],
                scale=context["scale"],
                rotation=context["rotation"],
                frame=RenderFrame(
                    context["frame_x_pts"],
                    context["frame_y_pts"],
                    context["frame_w_pts"],
                    context["frame_h_pts"],
                ),
                callback=on_frame_loaded,
                priority=RenderPriority.VISIBLE_FRAME,
                invert=page.invert,
                bitonal=page.bitonal,
                tint_rgb=tint_rgb,
            )
        self._visible_frame_request_id = request_id

    def _on_visible_frame_loaded(
        self,
        result: RenderResult,
        context: dict,
        load_token: str,
        render_identity,
        generation_id: int,
        loading_token: str | None = None,
    ) -> None:
        if self._visible_frame_request_id != result.request_id:
            return
        if not self._is_current_async_result(load_token, render_identity):
            self._complete_visible_frame_render_loading(loading_token)
            return
        self._visible_frame_request_id = None
        self._complete_visible_frame_render_loading(loading_token)
        if (
            self._is_stale_generation(generation_id)
            or self._overlay_move_suppresses_normal_tiles()
            or self._visible_frame_key != context["key"]
            or not result.success
            or not result.image
            or (item_transform := self._visible_frame_item_transform(context)) is None
        ):
            self._pending_visible_frame_metadata = None
            self._restore_visible_frame_state_from_current_metadata()
            self._sync_page_image_layer_visibility()
            return
        old_item = self._visible_frame_item
        image = result.image
        scale = context["scale"]
        local_rect = self._visible_frame_local_rect(context, image)
        item = TileGraphicsItem(
            image,
            local_rect,
            QRectF(0.0, 0.0, float(image.width()), float(image.height())),
        )
        if context["kind"] == VISUAL_KIND_OVERLAY:
            item.setZValue(
                overlay_visual_z(
                    self._current_page.image_show_mode,
                    primary_z=PAGE_VISIBLE_FRAME_Z,
                    foreground_z=FOREGROUND_OVERLAY_Z,
                )
            )
        else:
            item.setZValue(PAGE_VISIBLE_FRAME_Z)
        item.setTransform(item_transform)
        self._scene.addItem(item)
        self._visible_frame_item = item
        self._visible_frame_metadata = self._visible_frame_metadata_from_context(
            context
        )
        self._pending_visible_frame_metadata = None
        self._visible_frame_kind = context["kind"]
        self._visible_frame_scale = scale
        if old_item is not None:
            self._remove_tile_item(old_item)
        self._sync_page_image_layer_visibility()

    def _request_optional_base_correction(
        self, base_raster_scale: float, generation_id: int
    ) -> None:
        page = self._current_page
        if not page or not self._current_render_identity:
            return
        if self._tiles_active():
            return
        self._cancel_optional_base_correction()
        load_token = self._current_load_token
        render_identity = dict(self._current_render_identity)
        weak_self = weakref.ref(self)

        def on_base_loaded(
            result: RenderResult, _scale: float = base_raster_scale
        ) -> None:
            view = weak_self()
            if view is not None:
                view._on_optional_base_correction_loaded(
                    result, _scale, load_token, render_identity, generation_id
                )

        request_id = self._rendering_service.render_page_async(
            file_path=page.image_path,
            page_index=page.page_index,
            scale=base_raster_scale,
            rotation=PLAN_VIEW_RASTER_ROTATION,
            callback=on_base_loaded,
            priority=RenderPriority.OPTIONAL_BASE,
            invert=page.invert,
            bitonal=page.bitonal,
            tint_rgb=(
                (255, 80, 80)
                if page.image_show_mode == SHOW_BOTH and page.has_overlay
                else None
            ),
        )
        self._base_raster_request_id = request_id
        self._base_raster_request_scale = base_raster_scale
        self._base_correction_request_generation_id = generation_id

    def _request_optional_overlay_base_correction(
        self, base_raster_scale: float, generation_id: int
    ) -> None:
        page = self._current_page
        if not page or not page.overlay_image_path or not self._current_render_identity:
            return
        if self._tiles_active():
            return
        self._cancel_optional_base_correction()
        load_token = self._current_load_token
        render_identity = dict(self._current_render_identity)
        weak_self = weakref.ref(self)

        def on_base_loaded(
            result: RenderResult, _scale: float = base_raster_scale
        ) -> None:
            view = weak_self()
            if view is not None:
                view._on_optional_overlay_base_correction_loaded(
                    result, _scale, load_token, render_identity, generation_id
                )

        request_id = self._rendering_service.render_overlay_async(
            page=page,
            show_mode=page.image_show_mode,
            rotation=PLAN_VIEW_RASTER_ROTATION,
            callback=on_base_loaded,
            priority=RenderPriority.OPTIONAL_BASE,
            render_scale=base_raster_scale,
        )
        self._base_raster_request_id = request_id
        self._base_raster_request_scale = base_raster_scale
        self._base_correction_request_generation_id = generation_id

    def _cancel_optional_base_correction(self) -> None:
        if not self._base_raster_request_id:
            return
        self._rendering_service.cancel_request(self._base_raster_request_id)
        self._base_raster_request_id = None
        self._base_raster_request_scale = 0.0
        self._base_correction_request_generation_id = 0

    def _on_optional_base_correction_loaded(
        self,
        result: RenderResult,
        base_raster_scale: float,
        load_token: str,
        render_identity: dict,
        generation_id: int,
    ) -> None:
        if result.request_id != self._base_raster_request_id:
            return
        self._base_raster_request_id = None
        self._base_raster_request_scale = 0.0
        self._base_correction_request_generation_id = 0
        if (
            not result.success
            or not result.image
            or not self._is_current_async_result(load_token, render_identity)
            or self._current_page is None
        ):
            return
        if self._is_stale_generation(generation_id):
            return
        data = {
            "page": self._current_page,
            "pdf_width_pts": self._pdf_width_pts,
            "pdf_height_pts": self._pdf_height_pts,
            "rotation": self._current_rotation,
        }
        scene_width, scene_height = self._logical_page_scene_dimensions(data, result)
        background_item = ImageBackgroundItem(result.image, scene_width, scene_height)
        self._replace_background_item(background_item)
        self._base_raster_scale = base_raster_scale
        self._apply_page_transform_to_items()
        self._sync_page_image_layer_visibility()
        self._update_scene_rect()

    def _on_optional_overlay_base_correction_loaded(
        self,
        result: RenderResult,
        base_raster_scale: float,
        load_token: str,
        render_identity: dict,
        generation_id: int,
    ) -> None:
        if result.request_id != self._base_raster_request_id:
            return
        self._base_raster_request_id = None
        self._base_raster_request_scale = 0.0
        self._base_correction_request_generation_id = 0
        if (
            not result.success
            or not result.image
            or not self._is_current_async_result(load_token, render_identity)
            or self._current_page is None
            or self._is_stale_generation(generation_id)
        ):
            return
        data = {
            "page": self._current_page,
            "view_scale": self._scene_scale,
            "show_mode": self._current_page.image_show_mode,
            "overlay_render_scale": base_raster_scale,
        }
        self._apply_overlay_result(data, result)

    def _update_optional_base_coverage(
        self, view_m11: float, generation_id: int
    ) -> None:
        if (
            not self._can_zoom_rerender
            or self._disable_high_resolution_images
            or self._is_composite_mode
            or not self._current_page
            or not self._background_item
            or self._pending_page_data is not None
        ):
            return
        target_scale = self._target_base_raster_scale(
            self._scene_scale, view_m11=view_m11
        )
        active_request_scale = self._base_raster_request_scale
        if (
            active_request_scale
            and abs(active_request_scale - target_scale) < _RASTER_SCALE_TOLERANCE
            and self._base_correction_request_generation_id == generation_id
        ):
            return
        if (
            self._base_raster_scale
            and abs(self._base_raster_scale - target_scale) < _RASTER_SCALE_TOLERANCE
        ):
            return
        self._request_optional_base_correction(target_scale, generation_id)

    def _update_optional_overlay_base_coverage(
        self, view_m11: float, generation_id: int
    ) -> None:
        if (
            not self._primary_tiles_use_overlay_pdf()
            or self._pending_page_data is not None
        ):
            return
        if self._disable_high_resolution_images:
            target_scale = INTERACTIVE_PDF_RENDER_SCALE
        else:
            view_transform_scale = view_m11 if view_m11 and view_m11 > 0 else 1.0
            target_scale = self._quantize_base_raster_scale(
                self._scene_scale * view_transform_scale * self._device_pixel_ratio()
            )
        active_request_scale = self._base_raster_request_scale
        if (
            active_request_scale
            and abs(active_request_scale - target_scale) < _RASTER_SCALE_TOLERANCE
            and self._base_correction_request_generation_id == generation_id
        ):
            return
        if (
            self._base_raster_scale
            and abs(self._base_raster_scale - target_scale) < _RASTER_SCALE_TOLERANCE
        ):
            return
        self._request_optional_overlay_base_correction(target_scale, generation_id)

    def _update_tile_coverage(self, view_m11: float) -> None:
        if not self._current_page:
            return
        if self._loaded_overlay_placement_is_stale():
            self._force_reload_current_page_visuals()
            return
        if self._overlay_move_suppresses_normal_tiles():
            self._clear_tiles()
            return
        overlay_pdf_tiles = self._uses_overlay_pdf_tiles()
        if not (self._can_zoom_rerender or overlay_pdf_tiles):
            return
        if self._disable_high_resolution_images:
            self._clear_tiles()
            self._cancel_optional_base_correction()
            if (
                self._primary_tiles_use_overlay_pdf()
                and abs((self._base_raster_scale or 0.0) - INTERACTIVE_PDF_RENDER_SCALE)
                > _RASTER_SCALE_TOLERANCE
            ):
                self._request_optional_overlay_base_correction(
                    INTERACTIVE_PDF_RENDER_SCALE,
                    self._advance_render_generation(),
                )
            elif (
                self._can_zoom_rerender
                and self._background_item is not None
                and not self._is_composite_mode
                and abs((self._base_raster_scale or 0.0) - INTERACTIVE_PDF_RENDER_SCALE)
                > _RASTER_SCALE_TOLERANCE
            ):
                self._request_optional_base_correction(
                    INTERACTIVE_PDF_RENDER_SCALE,
                    self._advance_render_generation(),
                )
            return
        raw_scale = self._compute_frame_scale(view_m11)
        frame_scale = self._quantize_frame_scale(raw_scale)
        base_scale = self._base_raster_scale or self._scene_scale
        if frame_scale <= base_scale * self._FRAME_ACTIVATE_RATIO:
            self._clear_tiles()
            generation_id = self._advance_render_generation()
            if self._primary_tiles_use_overlay_pdf():
                self._update_optional_overlay_base_coverage(view_m11, generation_id)
            else:
                self._update_optional_base_coverage(view_m11, generation_id)
            return
        self._cancel_optional_base_correction()
        context = self._build_visible_frame_context(frame_scale)
        if context is None:
            self._clear_visible_frame()
            self._sync_page_image_layer_visibility()
            return
        self._request_visible_frame(context)

    def _cancel_pending_renders(self):
        for request_id in self._current_render_requests:
            self._rendering_service.cancel_request(request_id)
        self._current_render_requests.clear()
        self._reset_current_page_render_loading()
        self._cancel_pdf_text_extraction()
        self._pending_page_data = None
        self._deferred_page_visual_result = None
        self._cancel_high_res_frame_requests()
        self._cancel_optional_base_correction()
        if self._visible_frame_item is not None:
            self._remove_tile_item(self._visible_frame_item)
        self._visible_frame_item = None
        self._visible_frame_key = None
        self._visible_frame_metadata = None
        self._pending_visible_frame_metadata = None
        self._visible_frame_kind = None
        self._visible_frame_scale = 0.0
        self._sync_page_image_layer_visibility()
        self._zoom_debouncer.cancel()
