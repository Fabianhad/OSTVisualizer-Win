from __future__ import annotations

import math
import os
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from PySide6 import QtGui

from ...application.dtos.mesh_geometry_dto import normalize_scene_page_uids
from ...application.render_quality import (
    CONSTRAINED_RENDER_SCALE_FLOOR,
    PLAN_BASE_MAX_RENDER_SCALE,
    PLAN_TEXTURE_QUALITIES,
    RASTER_NATIVE_RENDER_SCALE,
)
from ...domain.entities.config import Config
from ...domain.entities.file_extensions import is_pdf_suffix
from ...domain.services.page_image_plane_transform import native_page_plane_transform
from ..utils.image_show_mode import mode_to_flags
from .native_plan_tiles import PlanTileSourceSpec
from .pdf.services.composite_renderer import CompositeRenderer
from .utils.image_effects import apply_page_image_effects

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from ...domain.entities.page import Page
    from .pdf.page_cache import PageCache


NATIVE_PLAN_TEXTURE_MAX_DIMENSION = 4096
NATIVE_PLAN_TEXTURE_DIMENSION_CEILING = 16384
NATIVE_PLAN_TEXTURE_OPACITY = 1.0
FULL_TURN_DEGREES = 360
QUARTER_TURN_DEGREES = 90
PDF_POINTS_PER_INCH = 72.0


@dataclass(frozen=True)
class PlanTextureLimits:
    max_texture_size: int = NATIVE_PLAN_TEXTURE_MAX_DIMENSION
    base_max_pixels: int = PLAN_TEXTURE_QUALITIES[
        Config.DEFAULT_PLAN_TEXTURE_QUALITY
    ].base_max_pixels

    @property
    def max_dimension(self) -> int:
        return max(
            1,
            min(int(self.max_texture_size), NATIVE_PLAN_TEXTURE_DIMENSION_CEILING),
        )


DEFAULT_PLAN_TEXTURE_LIMITS = PlanTextureLimits()


@dataclass(frozen=True)
class NativePageImagePlaneData:
    page_uid: str
    pixels_rgba: bytes
    width_px: int
    height_px: int
    page_width: float
    page_height: float
    plane_x: float
    plane_y: float
    plane_z: float
    opacity: float
    visible: bool
    flip_u: bool
    flip_v: bool
    tile_source: PlanTileSourceSpec | None = None


class NativePageImagePlaneProvider:
    def __init__(
        self,
        project_data_service,
        ui_state_manager,
        page_cache: PageCache,
        page_metadata_service,
    ):
        self._project_data = project_data_service
        self._ui_state = ui_state_manager
        self._page_cache = page_cache
        self._composite_renderer = CompositeRenderer(page_cache)
        self._page_metadata = page_metadata_service

    def build_for_scene(
        self,
        scene_page_uids: Sequence[str],
        page_floor_elevations: Mapping[str, float],
        limits: PlanTextureLimits = DEFAULT_PLAN_TEXTURE_LIMITS,
    ) -> NativePageImagePlaneData | None:
        rendered_page_uid = self._rendered_page_uid(scene_page_uids)
        if rendered_page_uid not in page_floor_elevations:
            return None
        page = self._project_data.get_page(rendered_page_uid)
        if not page:
            return None
        page = self._page_with_size(page)
        show_original, show_overlay = mode_to_flags(page.image_show_mode)
        source_path = (
            page.image_path
            if show_original and page.image_path
            else page.overlay_image_path
            if show_overlay
            else None
        )
        if (
            page.width_pts <= 0.0
            or page.height_pts <= 0.0
            or not source_path
            or not os.path.isfile(source_path)
        ):
            return None
        page_entries = self._page_metadata.build_pages([rendered_page_uid])
        if not page_entries:
            return None
        page_entry = page_entries[0]
        shown = page
        if show_original and page.image_path:
            drawing_width, drawing_height = self._drawing_size_pts(page)
            shown = replace(page, width_pts=drawing_width, height_pts=drawing_height)
        left, top = _drawing_corner_on_page(page, shown)
        units_per_point = page_entry["scale_ratio"] / PDF_POINTS_PER_INCH
        transform = native_page_plane_transform(
            shown.effective_width_pts * units_per_point,
            shown.effective_height_pts * units_per_point,
            page_floor_elevations[rendered_page_uid],
        )
        if transform is None:
            return None
        render_scale = native_plan_texture_render_scale(
            shown.width_pts,
            shown.height_pts,
            limits,
            vector=is_pdf_suffix(os.path.splitext(source_path)[1]),
        )
        unrotated_page = replace(page, rotation=0, flip_x=False, flip_y=False)
        tile_source = None
        if show_original and page.image_path:
            if show_overlay and page.overlay_image_path:
                image = self._composite_renderer.render_composite(
                    unrotated_page,
                    self._project_data.get_current_bid_ref(),
                    render_scale,
                    0,
                )
            else:
                image = self._page_cache.get_page(
                    page.image_path, page.page_index, render_scale, 0
                )
                tile_source = self._tile_source(page, render_scale)
        elif show_overlay and page.overlay_image_path:
            image = self._composite_renderer.render_overlay_only(
                unrotated_page,
                render_scale,
                tint_rgb=(80, 80, 255) if show_original else None,
            )
        else:
            return None
        if image is not None and not image.isNull():
            image = apply_page_image_effects(
                image, invert=page.invert, bitonal=page.bitonal
            )
            transform_image = QtGui.QTransform()
            transform_image.rotate(-int(page.rotation or 0))
            transform_image.scale(-1 if page.flip_x else 1, -1 if page.flip_y else 1)
            image = image.transformed(transform_image)
        rgba = qimage_to_rgba_bytes(image)
        if rgba is None:
            return None
        pixels_rgba, width_px, height_px = rgba
        visible = self._page_metadata.image_layer_visible([rendered_page_uid])
        return NativePageImagePlaneData(
            page_uid=rendered_page_uid,
            pixels_rgba=pixels_rgba,
            width_px=width_px,
            height_px=height_px,
            page_width=transform.plane_width,
            page_height=transform.plane_height,
            plane_x=transform.plane_x - left * units_per_point,
            plane_y=transform.plane_y + top * units_per_point,
            plane_z=transform.plane_z,
            opacity=NATIVE_PLAN_TEXTURE_OPACITY,
            visible=visible,
            flip_u=transform.flip_u,
            flip_v=transform.flip_v,
            tile_source=tile_source,
        )

    def _page_with_size(self, page: Page) -> Page:
        if not page.takes_size_from_drawing:
            return page
        width, height = self._page_cache.get_page_size(page.image_path, page.page_index)
        return replace(page, width_pts=width, height_pts=height)

    def _drawing_size_pts(self, page: Page) -> tuple[float, float]:
        width, height = self._page_cache.get_page_size(page.image_path, page.page_index)
        if width <= 0.0 or height <= 0.0:
            return page.width_pts, page.height_pts
        if is_pdf_suffix(page.image_path):
            return width, height
        return page.width_pts, page.width_pts * height / width

    def _tile_source(self, page, render_scale: float) -> PlanTileSourceSpec | None:
        rotation = int(page.rotation or 0) % FULL_TURN_DEGREES
        if rotation % QUARTER_TURN_DEGREES:
            return None
        width, height = self._page_cache.get_page_size(page.image_path, page.page_index)
        if width <= 0.0 or height <= 0.0:
            return None
        return PlanTileSourceSpec(
            source_path=page.image_path,
            page_index=int(page.page_index or 0),
            vector=is_pdf_suffix(os.path.splitext(page.image_path)[1]),
            unrotated_width_pts=float(width),
            unrotated_height_pts=float(height),
            rotation=rotation,
            flip_x=bool(page.flip_x),
            flip_y=bool(page.flip_y),
            invert=bool(page.invert),
            bitonal=bool(page.bitonal),
            base_scale=float(render_scale),
            source_signature=self._page_cache.file_signature(page.image_path),
        )

    def _rendered_page_uid(self, scene_page_uids: Sequence[str]) -> str:
        selected = normalize_scene_page_uids(scene_page_uids)
        active_uid = self._ui_state.active_page_uid
        if active_uid and active_uid in selected:
            return str(active_uid)
        return str(selected[0]) if selected else ""


def _drawing_corner_on_page(page: Page, drawing: Page) -> tuple[float, float]:
    spare_width = page.width_pts - drawing.width_pts
    spare_height = page.height_pts - drawing.height_pts
    left = spare_width if page.flip_x else 0.0
    top = spare_height if page.flip_y else 0.0
    margins = (left, top, spare_width - left, spare_height - top)
    quarter_turns = int(page.rotation or 0) // QUARTER_TURN_DEGREES
    return margins[quarter_turns % 4], margins[(quarter_turns + 1) % 4]


def native_plan_texture_render_scale(
    page_width_pts: float,
    page_height_pts: float,
    limits: PlanTextureLimits = DEFAULT_PLAN_TEXTURE_LIMITS,
    *,
    vector: bool = True,
) -> float:
    page_width_pts = max(0.0, float(page_width_pts or 0.0))
    page_height_pts = max(0.0, float(page_height_pts or 0.0))
    if page_width_pts <= 0.0 or page_height_pts <= 0.0:
        return RASTER_NATIVE_RENDER_SCALE
    max_dimension_scale = limits.max_dimension / max(page_width_pts, page_height_pts)
    max_pixels_scale = math.sqrt(
        max(1, int(limits.base_max_pixels)) / (page_width_pts * page_height_pts)
    )
    ceiling = PLAN_BASE_MAX_RENDER_SCALE if vector else RASTER_NATIVE_RENDER_SCALE
    return max(
        CONSTRAINED_RENDER_SCALE_FLOOR,
        min(ceiling, max_dimension_scale, max_pixels_scale),
    )


def qimage_to_rgba_bytes(
    image: QtGui.QImage | None,
) -> tuple[bytes, int, int] | None:
    if image is None or image.isNull():
        return None
    rgba_image = image.convertToFormat(QtGui.QImage.Format.Format_RGBA8888).copy()
    width = int(rgba_image.width())
    height = int(rgba_image.height())
    if width <= 0 or height <= 0:
        return None
    bytes_per_line = int(rgba_image.bytesPerLine())
    row_bytes = width * 4
    data = memoryview(rgba_image.constBits())[: rgba_image.sizeInBytes()]
    if bytes_per_line == row_bytes:
        pixels = bytes(data[: row_bytes * height])
    else:
        pixels = b"".join(
            bytes(data[row * bytes_per_line : row * bytes_per_line + row_bytes])
            for row in range(height)
        )
    return pixels, width, height
