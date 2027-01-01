import logging
import math
import os
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from typing import Any, TypedDict

from PySide6.QtCore import QMarginsF, QRectF, QSizeF
from PySide6.QtGui import (
    QImage,
    QPageLayout,
    QPageSize,
    QPainter,
    QPainterPath,
    QPdfWriter,
    QTransform,
)

from ....application.dtos.annotation_caption_dto import AnnotationCaptionSettingsDto
from ....application.dtos.color_dtos import ColorWithOpacity
from ....application.dtos.export_dto import (
    ExportErrorCode,
    ExportProgressCallback,
    ExportResultDto,
)
from ....application.dtos.page_export_data_dto import PageExportData
from ....application.interfaces.i_annotation_caption_resolver import (
    IAnnotationCaptionResolver,
)
from ....application.interfaces.i_color_service import IColorService
from ....application.interfaces.i_coordinate_transformer import ICoordinateTransformer
from ....application.interfaces.i_pdf_exporter import PdfElevationCallouts
from ....application.interfaces.i_takeoff_domain_service import ITakeoffDomainService
from ....application.interfaces.i_uom_service import IUOMService
from ....application.render_quality import (
    INTERACTIVE_PDF_RENDER_SCALE,
    RASTER_NATIVE_RENDER_SCALE,
    baseline_render_scale,
)
from ....domain.dtos.page_render_info_dto import PageRenderInfo
from ....domain.entities import shape as shapes
from ....domain.entities.annotation import (
    ANNOTATION_TYPE_ARROW,
    ANNOTATION_TYPE_CLOUD,
    ANNOTATION_TYPE_DIMENSION,
    ANNOTATION_TYPE_HIGHLIGHT,
    ANNOTATION_TYPE_INK,
    ANNOTATION_TYPE_LINE,
    ANNOTATION_TYPE_OVAL,
    ANNOTATION_TYPE_POLYGON,
    ANNOTATION_TYPE_RECT,
    ANNOTATION_TYPE_TEXT,
    BidAnnotation,
    annotation_rotation_index,
)
from ....domain.entities.annotation_caption import AnnotationCaptionId
from ....domain.entities.condition import Condition
from ....domain.entities.config import Config
from ....domain.entities.elevation_callout import (
    DEFAULT_ELEVATION_CALLOUT_SETTINGS,
    ElevationCalloutSettings,
)
from ....domain.entities.file_extensions import is_pdf_suffix
from ....domain.entities.page import Page
from ....domain.entities.takeoff import Takeoff
from ....domain.services.elevation_callout_service import resolve_elevation_callout
from ....domain.services.file_error_reasons import describe_write_failure
from ....shared.texts import (
    EXPORT_SERVICE_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_EXPORT,
    EXPORT_SERVICE_MESSAGE_THE_FILE_COULD_NOT_BE_WRITTEN,
    EXPORT_SERVICE_MESSAGE_THE_FILE_COULD_NOT_BE_WRITTEN_REASON,
    PAGE_LABEL_PAGE,
)
from ...components.plan_view.components.geometry_utils import visible_area_anchor
from ...texts import (
    EXPORT_HANDLER_MESSAGE_CANNOT_SAVE_OVER_A_SELECTED_BASE,
    EXPORT_HANDLER_MESSAGE_NO_VALID_PAGES_SELECTED_FOR_EXPORT,
    IMAGE_SHOW_MODE_ITEM_ORIGINAL,
    IMAGE_SHOW_MODE_ITEM_OVERLAY,
    PDF_EXPORTER_LABEL_TAKEOFF,
    PDF_EXPORTER_MESSAGE_A_CUTOUT_ON_PAGE_WAS_LEFT_OUT,
    PDF_EXPORTER_MESSAGE_CUTOUTS_ON_PAGE_WERE_LEFT_OUT,
    PDF_EXPORTER_MESSAGE_ONE_TAKEOFF_OR_ANNOTATION_ON_PAGE_WAS_LEFT_OUT,
    PDF_EXPORTER_MESSAGE_PAGE_HAS_NO_VALID_SIZE,
    PDF_EXPORTER_MESSAGE_PAGE_WAS_EXPORTED_AS_A_PICTURE_BECAUSE_OVERLAY,
    PDF_EXPORTER_MESSAGE_PAGES_HAVE_NO_VALID_SIZE,
    PDF_EXPORTER_MESSAGE_SOME_CHARACTERS_ON_PAGE_WERE_DRAWN_AS,
    PDF_EXPORTER_MESSAGE_TAKEOFFS_OR_ANNOTATIONS_ON_PAGE_WERE_LEFT_OUT,
    PDF_EXPORTER_MESSAGE_THE_DRAWING_FILE_FOR_PAGE_IS_MISSING,
    PDF_EXPORTER_MESSAGE_THE_DRAWING_FOR_PAGE_HAS_NO_VISIBLE,
    PDF_EXPORTER_MESSAGE_THE_OVERLAY_FOR_PAGE_CANNOT_BE_OPENED,
    PDF_EXPORTER_MESSAGE_THE_OVERLAY_FOR_PAGE_HAS_NO_SIZE,
    PDF_EXPORTER_MESSAGE_THE_OVERLAY_FOR_PAGE_HAS_NO_VALID_SCALE,
    PDF_EXPORTER_MESSAGE_THE_OVERLAY_ON_PAGE_WAS_LEFT_OUT_NO_SCALE,
    PDF_EXPORTER_MESSAGE_THE_OVERLAY_ON_PAGE_WAS_LEFT_OUT_NO_SIZE,
    PDF_EXPORTER_MESSAGE_THE_OVERLAY_ON_PAGE_WAS_LEFT_OUT_STORED_ANGLE,
)
from ...utils.image_show_mode import mode_to_flags
from ..core.geometry.ost_linear_geom import (
    gen_curve_pts,
    gen_thick_curve_offsets,
    proc_curved_pos,
)
from ..core.geometry.takeoff_geometry import (
    compute_count_vertices,
    compute_curved_linear_vertices,
    compute_straight_linear_vertices,
    resolve_point_takeoff_shape,
)
from ..pdf.page_cache import PageCache
from ..pdf.renderers.annotation_renderer import (
    HIGHLIGHT_OPACITY,
    calculate_highlight_quad_path,
    canonical_highlight_quads,
    format_dimension_distance,
    highlight_position_coordinates,
    text_angle_on_page,
    upright_label_angle,
)
from ..pdf.services.composite_renderer import CompositeRenderer
from ..utils.replaced_files import files_replaced_on_success
from . import ost_pdf_writer
from .overlay_composite import (
    COMPARE_BASE_LAYER_RGB,
    COMPARE_OVERLAY_BLEND_MODE,
    COMPARE_OVERLAY_LAYER_RGB,
    overlay_placement_matrix,
)

_MIN_AREA_POSITION_LENGTH = 6
_CURVED_POSITION_LENGTH = 6
_MIN_POLYGON_POINTS = 3
_POINT_COORDINATE_COUNT = 2
_TWO_POINT_POSITION_LENGTH = 4
_QUAD_CORNER_COUNT = 4
_MIN_SEGMENT_POINTS = 2
_QUAD_POSITION_LENGTH = 8
_TEXT_POSITION_WITH_ROTATION_LENGTH = 5
_MIN_DIMENSION_DISTANCE = 1e-9
_STRAIGHT_RECT_TOLERANCE_POINTS = 0.01
_PDF_FONT_CHARACTERS = frozenset(
    map(
        chr, (*range(0x18), *range(0x20, 0x7F), *range(0xA0, 0xAD), *range(0xAE, 0x100))
    )
) | frozenset(
    "\u0131\u0141\u0142\u0152\u0153\u0160\u0161\u0178\u017d\u017e\u0192\u02c6\u02c7"
    "\u02d8\u02d9\u02da\u02db\u02dc\u02dd\u2013\u2014\u2018\u2019\u201a\u201c\u201d"
    "\u201e\u2020\u2021\u2022\u2026\u202f\u2030\u2032\u2033\u2039\u203a\u2044\u20ac"
    "\u2122\u2212\ufb01\ufb02\ufffd"
)
_EXPORTED_ANNOTATION_TYPES = (
    ANNOTATION_TYPE_ARROW,
    ANNOTATION_TYPE_CLOUD,
    ANNOTATION_TYPE_DIMENSION,
    ANNOTATION_TYPE_HIGHLIGHT,
    ANNOTATION_TYPE_INK,
    ANNOTATION_TYPE_LINE,
    ANNOTATION_TYPE_OVAL,
    ANNOTATION_TYPE_POLYGON,
    ANNOTATION_TYPE_RECT,
    ANNOTATION_TYPE_TEXT,
)
_SHAPES_DRAWN_WITHOUT_DEPTH = (
    shapes.SQUARE,
    shapes.CIRCLE,
    shapes.RHOMBUS,
    shapes.HEXAGON,
    shapes.OCTAGON,
)
_CALCULATED_CAPTION_IDS = (
    AnnotationCaptionId.LENGTH,
    AnnotationCaptionId.AREA,
    AnnotationCaptionId.VOLUME,
    AnnotationCaptionId.WALL_AREA,
)


logger = logging.getLogger(__name__)


class _SourcePageUnavailable(ValueError):
    def __init__(
        self,
        detail: str,
        user_message: str,
        error_code: ExportErrorCode = ExportErrorCode.UNEXPECTED,
    ) -> None:
        super().__init__(detail)
        self.user_message = user_message
        self.error_code = error_code


def _base_drawing_could_not_be_read(image_path, format_value) -> _SourcePageUnavailable:
    return _SourcePageUnavailable(
        f"Base drawing could not be read: {image_path}", format_value
    )


def _overlay_drawing_could_not_be_read(
    overlay_path, get_last_error, format_value
) -> _SourcePageUnavailable:
    return _SourcePageUnavailable(
        f"Overlay drawing could not be read: {overlay_path} ({get_last_error})",
        format_value,
    )


def _overlay_drawing_cannot_be_placed(overlay_path, message) -> _SourcePageUnavailable:
    return _SourcePageUnavailable(
        f"Overlay drawing could not be placed: {overlay_path}", message
    )


def _native_pdf_page_geometry_is_unavailable(
    page_idx, format_value
) -> _SourcePageUnavailable:
    return _SourcePageUnavailable(
        f"Native PDF page geometry is unavailable for page {page_idx}",
        format_value,
    )


def _pages_have_no_valid_size(page_uids, message) -> _SourcePageUnavailable:
    return _SourcePageUnavailable(
        f"Pages without a valid size: {', '.join(page_uids)}", message
    )


def _native_pdf_page_geometry_is_invalid(
    page_idx, format_value
) -> _SourcePageUnavailable:
    return _SourcePageUnavailable(
        f"Native PDF page geometry is invalid for page {page_idx}",
        format_value,
    )


_DEFAULT_FILL_OPACITY = 0.5
_INCHES_TO_FEET = 1.0 / 12.0
_PDF_POINTS_PER_INCH = 72
_OVERLAY_DIRECT_FULL_PAGE_TOLERANCE_POINTS = 3.0
_OVERLAY_DIRECT_ROTATION_TOLERANCE_RADIANS = 1e-6
_RASTER_LAYER_MAX_POINTS = 14400.0
_ELEVATION_CALLOUT_BOX_WIDTH = 180.0
_ELEVATION_CALLOUT_BOX_HEIGHT = 52.0
_ELEVATION_CALLOUT_FONT_SIZE = 10.0


class _PDFExportPageInfo(TypedDict):
    scale_factor1: float
    scale_factor2: float
    rotation: int
    flip_x: bool
    flip_y: bool
    width: float
    height: float
    view_scale: float
    export_width: float
    export_height: float
    user_unit: float


def _chosen_file_is_a_drawing() -> _SourcePageUnavailable:
    return _SourcePageUnavailable(
        "The chosen file is a drawing of an exported page",
        EXPORT_HANDLER_MESSAGE_CANNOT_SAVE_OVER_A_SELECTED_BASE,
        ExportErrorCode.WRITE_FAILED,
    )


class _MergeRefused(Exception):
    """The writer did not finish the PDF file."""


def _has_content(path: str) -> bool:
    return os.path.isfile(path) and os.path.getsize(path) > 0


def _is_same_file(first: str, second: str) -> bool:
    try:
        return os.path.samefile(first, second)
    except OSError:
        return False


def _refuse_a_drawing_as_output(path: str, pages_data: list[PageExportData]) -> None:
    if any(
        _is_same_file(path, drawing)
        for page_data in pages_data
        for drawing in (page_data.page.image_path, page_data.page.overlay_image_path)
        if drawing
    ):
        raise _chosen_file_is_a_drawing()


def _log_stopped_export(error: _SourcePageUnavailable) -> None:
    logger.error("PDF export stopped: %s", error)


@dataclass
class _TakeoffCollection:
    page_info: PageRenderInfo
    scale_factor1: float
    scale_factor2: float
    color_map: dict[str, Any] | None
    page_area_selections: dict[str, str | None] | None
    inactive_object_color: str
    caption_settings: AnnotationCaptionSettingsDto
    elevation_callouts_enabled: bool
    elevation_callout_settings: ElevationCalloutSettings
    elevation_callout_color: str
    polygons: list[Any] = field(default_factory=list)
    elevation_callouts: list[Any] = field(default_factory=list)


def _all_finite(values: Iterable[float]) -> bool:
    return all(math.isfinite(value) for value in values)


def _is_drawn_with_question_marks(text: str) -> bool:
    return not text.isascii() and not _PDF_FONT_CHARACTERS.issuperset(text)


def _is_straight(corners: list[tuple[float, float]]) -> bool:
    return all(
        min(value - min(values), max(values) - value) <= _STRAIGHT_RECT_TOLERANCE_POINTS
        for values in zip(*corners, strict=True)
        for value in values
    )


def _points_per_unit(page_info: PageRenderInfo) -> float:
    scale_factor1 = page_info["scale_factor1"]
    scale_factor2 = page_info["scale_factor2"]
    if not (0.0 < scale_factor1 < math.inf and 0.0 < scale_factor2 < math.inf):
        return math.nan
    return _PDF_POINTS_PER_INCH * scale_factor1 / scale_factor2


def _plan_area_path(position: list[float], pixels_per_unit: float) -> QPainterPath:
    points = [value * pixels_per_unit for value in position]
    path = QPainterPath()
    path.moveTo(*points[:_POINT_COORDINATE_COUNT])
    for index in range(_POINT_COORDINATE_COUNT, len(points), _POINT_COORDINATE_COUNT):
        path.lineTo(points[index], points[index + 1])
    return path


def _has_finite_squares(values: Iterable[float]) -> bool:
    return _all_finite(value * value for value in values)


def _drawn_sizes(takeoff: Takeoff, condition: Condition) -> tuple[float, ...]:
    sizes = ()
    if condition.is_linear:
        sizes = (condition.thickness,)
    elif condition.is_count or condition.is_attachment:
        sizes = (condition.width, takeoff.rotation)
        if condition.is_count:
            sizes = (*sizes, condition.display_size)
        if condition.shape not in _SHAPES_DRAWN_WITHOUT_DEPTH:
            sizes = (*sizes, condition.depth)
    return tuple(size for size in sizes if size)


def _usable_size(size: float) -> float:
    if size and not _has_finite_squares((size,)):
        return 0.0
    return size


def _without_invalid_sizes(
    condition: Condition, collection: _TakeoffCollection
) -> tuple[Condition, _TakeoffCollection]:
    usable = replace(
        condition,
        thickness=_usable_size(condition.thickness),
        height=_usable_size(condition.height),
        depth=_usable_size(condition.depth),
        rise=_usable_size(condition.rise),
        run=_usable_size(condition.run),
        round_up=_usable_size(condition.round_up),
    )
    if condition.is_area or condition.is_linear:
        is_calculable = (usable.rise, usable.run) == (condition.rise, condition.run)
    else:
        is_calculable = usable.depth == condition.depth
    caption_settings = collection.caption_settings
    if not is_calculable:
        caption_settings = replace(
            caption_settings,
            selected_ids=tuple(
                caption_id
                for caption_id in caption_settings.selected_ids
                if caption_id not in _CALCULATED_CAPTION_IDS
            ),
        )
    is_rounding_usable = (
        not condition.round_quantity or usable.round_up == condition.round_up
    )
    callout_settings = collection.elevation_callout_settings
    if not (is_calculable and is_rounding_usable):
        callout_settings = replace(callout_settings, include_cubic_yards=False)
    return usable, replace(
        collection,
        caption_settings=caption_settings,
        elevation_callout_settings=callout_settings,
    )


def _visible_condition(
    takeoff: Takeoff, bid_conditions: dict[str, Condition]
) -> Condition | None:
    condition_uid = takeoff.condition_uid
    if condition_uid not in bid_conditions:
        return None
    condition = bid_conditions[condition_uid]
    if not condition.layer_visible:
        return None
    return condition


def _linear_takeoff_geometry(
    takeoff: Takeoff, condition: Condition, position: list[float]
) -> tuple[Any, float, float] | None:
    if len(position) < _TWO_POINT_POSITION_LENGTH:
        return None
    thickness = condition.thickness or 1.0
    if thickness <= 0:
        thickness = 1.0
    x1, y1, x2, y2 = position[0], position[1], position[2], position[3]
    if takeoff.curve >= 0 and len(position) >= _CURVED_POSITION_LENGTH:
        rx = list(position[:6])
        rx[0], rx[1], rx[2], rx[3], rx[4], rx[5] = proc_curved_pos(
            position, rx[0], rx[1], rx[2], rx[3], rx[4], rx[5]
        )
        verts = compute_curved_linear_vertices(
            rx[0],
            rx[1],
            rx[2],
            rx[3],
            rx[4],
            rx[5],
            gen_curve_pts,
            gen_thick_curve_offsets,
            thickness,
        )
    else:
        verts = compute_straight_linear_vertices(x1, y1, x2, y2, thickness)
    if not verts:
        return None
    dx, dy = x2 - x1, y2 - y1
    length_inches = math.sqrt(dx * dx + dy * dy)
    area_sf = (length_inches * thickness) / 144.0
    depth_inches = max(condition.height or 0, 0)
    return verts, area_sf, depth_inches


def _point_takeoff_geometry(
    takeoff: Takeoff, condition: Condition, position: list[float]
) -> tuple[Any, float, float] | None:
    cx, cy = position[0], position[1]
    shape_id, width_ost, depth_ost = resolve_point_takeoff_shape(condition)
    verts = compute_count_vertices(
        cx, cy, shape_id, width_ost, depth_ost, takeoff.rotation
    )
    if not verts:
        return None
    area_sf = (width_ost * depth_ost) / 144.0
    depth_inches = max(condition.height or 0, 0)
    return verts, area_sf, depth_inches


def _shape_takeoff_geometry(
    takeoff: Takeoff,
    condition: Condition,
    cond_type: int,
    position: list[float],
) -> tuple[Any, float, float] | None:
    if cond_type == Condition.TYPE_LINEAR:
        return _linear_takeoff_geometry(takeoff, condition, position)
    if cond_type in (Condition.TYPE_COUNT, Condition.TYPE_ATTACHMENT):
        return _point_takeoff_geometry(takeoff, condition, position)
    return None


class PDFExporter:
    def __init__(
        self,
        coord_system: ICoordinateTransformer,
        color_service: IColorService,
        takeoff_service: ITakeoffDomainService,
        uom_service: IUOMService,
        annotation_caption_resolver: IAnnotationCaptionResolver,
    ):
        self._coord_system = coord_system
        self._color_service = color_service
        self._takeoff_service = takeoff_service
        self._uom_service = uom_service
        self._annotation_caption_resolver = annotation_caption_resolver
        self._writer = ost_pdf_writer.PDFWriter()
        self._export_page_cache = PageCache()
        self._export_composite_renderer = CompositeRenderer(self._export_page_cache)

    def _merge_and_replace(self, page_exports: list[Any], output_path: str) -> bool:
        try:
            with files_replaced_on_success(output_path) as (written_path,):
                self._merge(page_exports, written_path)
        except _MergeRefused:
            return False
        return True

    def _merge(self, page_exports: list[Any], path: str) -> None:
        merged = self._writer.merge_pages_with_annotations(page_exports, path)
        if not merged or not _has_content(path):
            raise _MergeRefused

    def export(
        self,
        pages_data: list[PageExportData],
        output_path: str,
        display_mode: str,
        grayscale_enabled: bool,
        caption_settings: AnnotationCaptionSettingsDto,
        elevation_callouts: PdfElevationCallouts,
        *,
        inactive_object_color: str,
        page_area_selections: dict[str, str | None] | None = None,
        bid_annotations: list[BidAnnotation] | None = None,
        on_progress: ExportProgressCallback | None = None,
    ) -> ExportResultDto:
        try:
            self._refuse_an_impossible_export(output_path, pages_data)
            with tempfile.TemporaryDirectory(prefix="ost_pdf_export_") as temp_dir:
                total = len(pages_data)
                page_exports = []
                layered_pages = []
                warnings: list[str] = []
                for idx, page_data in enumerate(pages_data):
                    page: Page = page_data.page
                    if on_progress:
                        on_progress(
                            idx + 1,
                            total,
                            page.name or PAGE_LABEL_PAGE.format(uid=idx + 1),
                        )
                    bid_conditions = page_data.bid_conditions
                    page_info = self._build_page_info(page)
                    bid_takeoffs, page_annotations, left_out_warnings = (
                        self._split_invalid_marks(
                            page_data, bid_annotations or [], page_info
                        )
                    )
                    warnings.extend(left_out_warnings)
                    _, color_map = self._color_service.get_color_mapping(
                        bid_conditions, bid_takeoffs, display_mode, grayscale_enabled
                    )
                    takeoff_data, elevation_callout_data = self._collect_takeoffs(
                        bid_takeoffs,
                        bid_conditions,
                        page_info,
                        color_map,
                        page_area_selections=page_area_selections,
                        inactive_object_color=inactive_object_color,
                        caption_settings=caption_settings,
                        elevation_callouts_enabled=elevation_callouts.enabled,
                        elevation_callout_settings=elevation_callouts.settings,
                        elevation_callout_color=elevation_callouts.color,
                    )
                    arrow_data = self._collect_arrows(
                        page.uid, page_annotations, page_info
                    )
                    rect_data = self._collect_rects(
                        page.uid, page_annotations, page_info
                    )
                    line_data = self._collect_lines(
                        page.uid, page_annotations, page_info
                    )
                    dimension_data = self._collect_dimensions(
                        page.uid, page_annotations, page_info
                    )
                    oval_data = self._collect_ovals(
                        page.uid, page_annotations, page_info
                    )
                    polygon_data = self._collect_polygons(
                        page.uid, page_annotations, page_info
                    )
                    ink_data = self._collect_inks(page.uid, page_annotations, page_info)
                    text_data = self._collect_texts(
                        page.uid, page_annotations, page_info
                    )
                    text_data.extend(elevation_callout_data)
                    highlight_data = self._collect_highlights(
                        page.uid, page_annotations, page_info
                    )
                    warnings.extend(
                        self._replaced_character_warnings(page, takeoff_data, text_data)
                    )
                    export_data = ost_pdf_writer.PageExportData()
                    self._configure_export_geometry(export_data, page_info)
                    if self._configure_page_background(
                        export_data, page, page_info, temp_dir
                    ):
                        layered_pages.append((export_data, page, page_info))
                    export_data.takeoffs = takeoff_data
                    export_data.arrows = arrow_data
                    export_data.rects = rect_data
                    export_data.lines = line_data
                    export_data.dimensions = dimension_data
                    export_data.ovals = oval_data
                    export_data.polygons = polygon_data
                    export_data.inks = ink_data
                    export_data.texts = text_data
                    export_data.highlights = highlight_data
                    page_exports.append(export_data)
                if not page_exports:
                    logger.error("No valid pages to export")
                    return ExportResultDto(
                        success=False,
                        format_name="PDF",
                        error_message=EXPORT_HANDLER_MESSAGE_NO_VALID_PAGES_SELECTED_FOR_EXPORT,
                        error_code=ExportErrorCode.NO_DATA,
                    )
                merged = self._merge_and_replace(page_exports, output_path)
                if not merged and layered_pages:
                    logger.warning(
                        "Vector overlay merge failed for %d page(s), retrying "
                        "them as pictures: %s",
                        len(layered_pages),
                        self._writer.get_last_error(),
                    )
                    warnings.extend(
                        self._use_raster_overlay_backgrounds(layered_pages, temp_dir)
                    )
                    merged = self._merge_and_replace(page_exports, output_path)
                if not merged:
                    logger.error(
                        "Failed to merge pages: %s", self._writer.get_last_error()
                    )
                    return ExportResultDto(
                        success=False,
                        format_name="PDF",
                        error_message=EXPORT_SERVICE_MESSAGE_THE_FILE_COULD_NOT_BE_WRITTEN,
                        error_code=ExportErrorCode.WRITE_FAILED,
                    )
                return ExportResultDto(
                    success=True,
                    format_name="PDF",
                    page_count=len(page_exports),
                    warnings=tuple(warnings),
                    left_out_overlays=tuple(
                        message
                        for _export_data, page, page_info in layered_pages
                        for message in self._left_out_overlay_warnings(page, page_info)
                    ),
                )
        except _SourcePageUnavailable as exc:
            _log_stopped_export(exc)
            return ExportResultDto(
                success=False,
                format_name="PDF",
                error_message=exc.user_message,
                error_code=exc.error_code,
            )
        except OSError as exc:
            logger.error("Error during PDF export: %s", exc, exc_info=True)
            return ExportResultDto(
                success=False,
                format_name="PDF",
                error_message=describe_write_failure(
                    exc,
                    EXPORT_SERVICE_MESSAGE_THE_FILE_COULD_NOT_BE_WRITTEN_REASON,
                    EXPORT_SERVICE_MESSAGE_THE_FILE_COULD_NOT_BE_WRITTEN,
                ),
                error_code=ExportErrorCode.WRITE_FAILED,
            )
        except Exception as e:
            logger.error("Error during PDF export: %s", e, exc_info=True)
            return ExportResultDto(
                success=False,
                format_name="PDF",
                error_message=EXPORT_SERVICE_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_EXPORT,
                error_code=ExportErrorCode.UNEXPECTED,
            )
        finally:
            self._clear_export_render_resources()

    def _clear_export_render_resources(self) -> None:
        cleanup_steps = (
            ("composite renderer cache", self._export_composite_renderer.clear_cache),
            ("page cache", self._export_page_cache.clear),
        )
        for resource_name, cleanup in cleanup_steps:
            try:
                cleanup()
            except Exception:
                logger.exception("Failed to clear PDF export %s", resource_name)

    @staticmethod
    def _configure_export_geometry(
        export_data: Any, page_info: _PDFExportPageInfo
    ) -> None:
        export_data.page_width = float(page_info["export_width"])
        export_data.page_height = float(page_info["export_height"])
        export_data.source_width = float(page_info["width"])
        export_data.source_height = float(page_info["height"])
        export_data.user_unit = float(page_info["user_unit"])
        export_data.rotation = int(page_info["rotation"])
        export_data.flip_x = bool(page_info["flip_x"])
        export_data.flip_y = bool(page_info["flip_y"])

    @staticmethod
    def _visible_layers(page: Page) -> tuple[bool, bool]:
        show_original, show_overlay = mode_to_flags(page.image_show_mode)
        main_visible = bool(page.image_path and page.layer_visible and show_original)
        overlay_visible = bool(page.overlay_image_path and show_overlay)
        return main_visible, overlay_visible

    def _left_out_overlay_warnings(
        self, page: Page, page_info: PageRenderInfo
    ) -> tuple[str, ...]:
        export_page = self._page_with_export_geometry(page, page_info)
        if page.overlay_units_per_sheet_inch is None:
            message = PDF_EXPORTER_MESSAGE_THE_OVERLAY_ON_PAGE_WAS_LEFT_OUT_NO_SCALE
        elif not math.isfinite(page.overlay_rotation + page.deskew_rotation_overlay):
            message = PDF_EXPORTER_MESSAGE_THE_OVERLAY_ON_PAGE_WAS_LEFT_OUT_STORED_ANGLE
        elif min(export_page.overlay_rect_page_points()[2:]) <= 0.0:
            message = PDF_EXPORTER_MESSAGE_THE_OVERLAY_ON_PAGE_WAS_LEFT_OUT_NO_SIZE
        else:
            return ()
        return (message.format(page_name=self._page_display_name(page)),)

    def _configure_page_background(
        self,
        export_data: Any,
        page: Page,
        page_info: PageRenderInfo,
        temp_dir: str,
    ) -> bool:
        main_visible, overlay_visible = self._visible_layers(page)
        if (
            overlay_visible
            and (main_visible or not self._overlay_is_used_directly(page, page_info))
            and self._configure_layered_background(
                export_data, page, page_info, temp_dir, with_base=main_visible
            )
        ):
            return True
        self._configure_raster_page_background(export_data, page, page_info, temp_dir)
        return False

    def _configure_layered_background(
        self,
        export_data: Any,
        page: Page,
        page_info: PageRenderInfo,
        temp_dir: str,
        *,
        with_base: bool,
    ) -> bool:
        export_page = self._page_with_export_geometry(page, page_info)
        rect = export_page.overlay_rect_page_points()
        has_rect = (
            page.overlay_units_per_sheet_inch is not None
            and rect[2] > 0.0
            and rect[3] > 0.0
        )
        if not with_base and not has_rect:
            return False
        matrix = None
        overlay_source = None
        if has_rect:
            overlay_source = self._overlay_layer_source(page, temp_dir)
            overlay_path, overlay_index, overlay_w, overlay_h = overlay_source
            matrix = overlay_placement_matrix(
                rect,
                page.overlay_rotation + page.deskew_rotation_overlay,
                (overlay_w, overlay_h),
                float(page_info["height"]),
            )
        if not with_base and matrix is None:
            return False
        if with_base:
            base_path, base_index = self._base_layer_source(page, page_info, temp_dir)
            export_data.source_pdf = base_path
            export_data.page_index = base_index
            export_data.tint_layers = True
            export_data.base_tint_rgb = list(COMPARE_BASE_LAYER_RGB)
            export_data.overlay_tint_rgb = list(COMPARE_OVERLAY_LAYER_RGB)
            export_data.overlay_blend_mode = COMPARE_OVERLAY_BLEND_MODE
            export_data.base_layer_name = IMAGE_SHOW_MODE_ITEM_ORIGINAL
        else:
            export_data.source_pdf = ""
            export_data.page_index = 0
        if matrix is not None:
            export_data.overlay_pdf = overlay_path
            export_data.overlay_page_index = overlay_index
            export_data.overlay_width = float(overlay_w)
            export_data.overlay_height = float(overlay_h)
            export_data.overlay_matrix = list(matrix)
            if with_base:
                export_data.overlay_layer_name = IMAGE_SHOW_MODE_ITEM_OVERLAY
        export_data.is_blank = False
        return True

    def _base_layer_source(
        self, page: Page, page_info: PageRenderInfo, temp_dir: str
    ) -> tuple[str, int]:
        if is_pdf_suffix(page.image_path):
            return page.image_path, page.page_index or 0
        source_pdf = self._create_image_source_background_pdf(
            page.image_path, page.page_index or 0, page_info, temp_dir, "image"
        )
        if not source_pdf:
            raise self._base_drawing_is_unreadable(page)
        return source_pdf, 0

    def _base_drawing_is_unreadable(self, page: Page) -> _SourcePageUnavailable:
        return _base_drawing_could_not_be_read(
            page.image_path,
            PDF_EXPORTER_MESSAGE_THE_DRAWING_FILE_FOR_PAGE_IS_MISSING.format(
                page_name=self._page_display_name(page)
            ),
        )

    def _overlay_layer_source(
        self, page: Page, temp_dir: str
    ) -> tuple[str, int, float, float]:
        overlay_path = page.overlay_image_path or ""
        size = None
        source_pdf = overlay_path
        if is_pdf_suffix(overlay_path):
            size = self._overlay_pdf_size(overlay_path)
        else:
            image = self._export_page_cache.get_page(
                overlay_path, 0, RASTER_NATIVE_RENDER_SCALE, 0
            )
            if image is not None and not image.isNull():
                size = self._raster_layer_size(image.width(), image.height())
                source_pdf = self._write_image_pdf(
                    image, size[0], size[1], temp_dir, "overlay"
                )
        if size is None or not source_pdf or size[0] <= 0.0 or size[1] <= 0.0:
            raise self._overlay_is_unreadable(page)
        return source_pdf, 0, size[0], size[1]

    def _overlay_pdf_size(self, overlay_path: str) -> tuple[float, float] | None:
        geometries = self._writer.get_page_geometries(overlay_path)
        return self._native_display_size(geometries[0]) if geometries else None

    def _overlay_is_unusable(
        self, page: Page, page_info: PageRenderInfo
    ) -> _SourcePageUnavailable:
        export_page = self._page_with_export_geometry(page, page_info)
        rect = export_page.overlay_rect_page_points()
        if page.overlay_units_per_sheet_inch is None:
            message = PDF_EXPORTER_MESSAGE_THE_OVERLAY_FOR_PAGE_HAS_NO_VALID_SCALE
        elif (
            not self._overlay_is_used_directly(page, page_info) and min(rect[2:]) <= 0.0
        ):
            message = PDF_EXPORTER_MESSAGE_THE_OVERLAY_FOR_PAGE_HAS_NO_SIZE
        else:
            return self._overlay_is_unreadable(page)
        return _overlay_drawing_cannot_be_placed(
            page.overlay_image_path,
            message.format(page_name=self._page_display_name(page)),
        )

    def _overlay_is_unreadable(self, page: Page) -> _SourcePageUnavailable:
        return _overlay_drawing_could_not_be_read(
            page.overlay_image_path or "",
            self._writer.get_last_error(),
            PDF_EXPORTER_MESSAGE_THE_OVERLAY_FOR_PAGE_CANNOT_BE_OPENED.format(
                page_name=self._page_display_name(page)
            ),
        )

    @staticmethod
    def _raster_layer_size(width: int, height: int) -> tuple[float, float]:
        largest = max(width, height, 1)
        shrink = min(1.0, _RASTER_LAYER_MAX_POINTS / largest)
        return float(width) * shrink, float(height) * shrink

    @staticmethod
    def _native_display_size(geometry: Any) -> tuple[float, float] | None:
        min_x, min_y, max_x, max_y = geometry.visible_box
        user_unit = float(geometry.user_unit)
        width = (max_x - min_x) * user_unit
        height = (max_y - min_y) * user_unit
        if int(geometry.rotation) in (90, 270):
            width, height = height, width
        if width <= 0.0 or height <= 0.0:
            return None
        return width, height

    @staticmethod
    def _page_display_name(page: Page) -> str:
        return page.name or PAGE_LABEL_PAGE.format(uid=(page.page_index or 0) + 1)

    @staticmethod
    def _clear_layers(export_data: Any) -> None:
        export_data.overlay_pdf = ""
        export_data.overlay_page_index = 0
        export_data.tint_layers = False
        export_data.overlay_blend_mode = "Normal"
        export_data.base_layer_name = ""
        export_data.overlay_layer_name = ""

    def _use_raster_overlay_backgrounds(
        self, layered_pages: list[tuple[Any, Page, PageRenderInfo]], temp_dir: str
    ) -> tuple[str, ...]:
        warnings = []
        for export_data, page, page_info in layered_pages:
            self._clear_layers(export_data)
            self._configure_raster_page_background(
                export_data, page, page_info, temp_dir
            )
            warnings.append(
                PDF_EXPORTER_MESSAGE_PAGE_WAS_EXPORTED_AS_A_PICTURE_BECAUSE_OVERLAY.format(
                    page_name=self._page_display_name(page)
                )
            )
        return tuple(warnings)

    def _configure_raster_page_background(
        self,
        export_data: Any,
        page: Page,
        page_info: PageRenderInfo,
        temp_dir: str,
    ) -> None:
        main_visible, overlay_visible = self._visible_layers(page)
        if main_visible and overlay_visible:
            composite_pdf = self._create_composite_background_pdf(
                page, page_info, temp_dir
            )
            if composite_pdf:
                self._use_source_pdf(export_data, composite_pdf, 0)
                return
            if self._try_main_background(export_data, page, page_info, temp_dir):
                return
            if self._try_overlay_background(export_data, page, page_info, temp_dir):
                return
            raise self._base_drawing_is_unreadable(page)
        if overlay_visible:
            if self._try_overlay_background(export_data, page, page_info, temp_dir):
                return
            raise self._overlay_is_unusable(page, page_info)
        if main_visible:
            if self._try_main_background(export_data, page, page_info, temp_dir):
                return
            raise self._base_drawing_is_unreadable(page)
        self._use_blank_background(export_data)

    def _try_main_background(
        self,
        export_data: Any,
        page: Page,
        page_info: PageRenderInfo,
        temp_dir: str,
    ) -> bool:
        return self._try_single_source_background(
            export_data,
            page.image_path or "",
            page.page_index or 0,
            page_info,
            temp_dir,
            "image",
        )

    def _try_overlay_background(
        self,
        export_data: Any,
        page: Page,
        page_info: PageRenderInfo,
        temp_dir: str,
    ) -> bool:
        if not self._overlay_is_used_directly(page, page_info):
            source_pdf = self._create_overlay_rect_background_pdf(
                page, page_info, temp_dir
            )
            if source_pdf:
                self._use_source_pdf(export_data, source_pdf, 0)
                return True
            return False
        overlay_path = page.overlay_image_path or ""
        if is_pdf_suffix(overlay_path) and self._overlay_pdf_size(overlay_path) is None:
            return False
        return self._try_single_source_background(
            export_data, overlay_path, 0, page_info, temp_dir, "overlay"
        )

    def _overlay_is_used_directly(self, page: Page, page_info: PageRenderInfo) -> bool:
        export_page = self._page_with_export_geometry(page, page_info)
        return self._overlay_rect_matches_page(
            export_page
        ) and self._overlay_pdf_has_page_proportions(export_page)

    def _overlay_pdf_has_page_proportions(self, page: Page) -> bool:
        overlay_path = page.overlay_image_path or ""
        rect = page.overlay_rect_page_points()
        if not is_pdf_suffix(overlay_path) or rect[2] <= 0.0 or rect[3] <= 0.0:
            return True
        size = self._overlay_pdf_size(overlay_path)
        if size is None:
            return True
        page_width, page_height = page.width_pts, page.height_pts
        fit = min(page_width / size[0], page_height / size[1])
        return (
            max(page_width - size[0] * fit, page_height - size[1] * fit)
            <= _OVERLAY_DIRECT_FULL_PAGE_TOLERANCE_POINTS
        )

    @staticmethod
    def _overlay_rect_matches_page(page: Page) -> bool:
        if page.overlay_units_per_sheet_inch is None:
            return False
        total_rotation = page.overlay_rotation + page.deskew_rotation_overlay
        if abs(total_rotation) > _OVERLAY_DIRECT_ROTATION_TOLERANCE_RADIANS:
            return False
        rect_x, rect_y, rect_w, rect_h = page.overlay_rect_page_points()
        if rect_w <= 0.0 or rect_h <= 0.0:
            return True
        width_tolerance = _OVERLAY_DIRECT_FULL_PAGE_TOLERANCE_POINTS
        height_tolerance = _OVERLAY_DIRECT_FULL_PAGE_TOLERANCE_POINTS
        return (
            abs(rect_x) <= width_tolerance
            and abs(rect_y) <= height_tolerance
            and abs(rect_w - page.width_pts) <= width_tolerance
            and abs(rect_h - page.height_pts) <= height_tolerance
        )

    def _create_overlay_rect_background_pdf(
        self, page: Page, page_info: PageRenderInfo, temp_dir: str
    ) -> str | None:
        image = self._render_positioned_overlay_background(page, page_info)
        return self._write_raster_background_pdf(image, page_info, temp_dir, "overlay")

    def _render_positioned_overlay_background(
        self, page: Page, page_info: PageRenderInfo
    ) -> QImage | None:
        if not page.overlay_image_path:
            return None
        if page.overlay_units_per_sheet_inch is None:
            return None
        overlay = self._export_page_cache.get_page(
            page.overlay_image_path,
            0,
            baseline_render_scale(is_pdf=is_pdf_suffix(page.overlay_image_path)),
            0,
        )
        if overlay is None or overlay.isNull():
            return None
        if overlay.width() <= 0 or overlay.height() <= 0:
            return None
        export_page = self._page_with_export_geometry(page, page_info)
        canvas_w = max(
            1,
            round(export_page.effective_width_pts * INTERACTIVE_PDF_RENDER_SCALE),
        )
        canvas_h = max(
            1,
            round(export_page.effective_height_pts * INTERACTIVE_PDF_RENDER_SCALE),
        )
        result = QImage(canvas_w, canvas_h, QImage.Format.Format_ARGB32)
        result.fill(0xFFFFFFFF)
        rect_x, rect_y, rect_w, rect_h = export_page.overlay_rect_canvas(
            canvas_w, canvas_h
        )
        if rect_w <= 0.0 or rect_h <= 0.0:
            return None
        transform = QTransform()
        transform.translate(rect_x, rect_y)
        total_rotation = page.overlay_rotation + page.deskew_rotation_overlay
        if total_rotation != 0:
            transform.rotate(math.degrees(total_rotation))
        transform.scale(rect_w / overlay.width(), rect_h / overlay.height())
        painter = QPainter(result)
        if not painter.isActive():
            return None
        try:
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            painter.setClipRect(QRectF(0.0, 0.0, float(canvas_w), float(canvas_h)))
            painter.setTransform(transform)
            painter.drawImage(0, 0, overlay)
        finally:
            painter.end()
        return result

    def _try_single_source_background(
        self,
        export_data: Any,
        source_path: str,
        page_index: int,
        page_info: PageRenderInfo,
        temp_dir: str,
        prefix: str,
    ) -> bool:
        if not source_path:
            return False
        if is_pdf_suffix(source_path):
            self._use_source_pdf(export_data, source_path, page_index)
            return True
        source_pdf = self._create_image_source_background_pdf(
            source_path, page_index, page_info, temp_dir, prefix
        )
        if source_pdf:
            self._use_source_pdf(export_data, source_pdf, 0)
            return True
        return False

    def _create_composite_background_pdf(
        self, page: Page, page_info: PageRenderInfo, temp_dir: str
    ) -> str | None:
        export_page = self._page_with_export_geometry(page, page_info)
        image = self._export_composite_renderer.render_composite(
            export_page,
            bid_ref=None,
            render_scale=baseline_render_scale(is_pdf=is_pdf_suffix(page.image_path)),
            raster_rotation=0,
        )
        return self._write_raster_background_pdf(
            image, page_info, temp_dir, "composite"
        )

    @staticmethod
    def _page_with_export_geometry(page: Page, page_info: PageRenderInfo) -> Page:
        return replace(
            page,
            width_pts=float(page_info["width"]),
            height_pts=float(page_info["height"]),
            rotation=0,
            flip_x=False,
            flip_y=False,
        )

    def _create_image_source_background_pdf(
        self,
        source_path: str,
        page_index: int,
        page_info: PageRenderInfo,
        temp_dir: str,
        prefix: str,
    ) -> str | None:
        image = self._export_page_cache.get_page(
            source_path,
            page_index,
            RASTER_NATIVE_RENDER_SCALE,
            0,
        )
        return self._write_raster_background_pdf(image, page_info, temp_dir, prefix)

    def _write_raster_background_pdf(
        self,
        image: QImage | None,
        page_info: PageRenderInfo,
        temp_dir: str,
        prefix: str,
    ) -> str | None:
        return self._write_image_pdf(
            image,
            float(page_info["width"]),
            float(page_info["height"]),
            temp_dir,
            prefix,
        )

    @staticmethod
    def _write_image_pdf(
        image: QImage | None,
        page_width: float,
        page_height: float,
        temp_dir: str,
        prefix: str,
    ) -> str | None:
        if image is None or image.isNull():
            return None
        fd, output_path = tempfile.mkstemp(
            prefix=f"{prefix}_", suffix=".pdf", dir=temp_dir
        )
        os.close(fd)
        writer = QPdfWriter(output_path)
        writer.setResolution(_PDF_POINTS_PER_INCH)
        writer.setPageLayout(
            QPageLayout(
                QPageSize(
                    QSizeF(page_width, page_height),
                    QPageSize.Unit.Point,
                    "",
                    QPageSize.SizeMatchPolicy.ExactMatch,
                ),
                QPageLayout.Orientation.Portrait,
                QMarginsF(0.0, 0.0, 0.0, 0.0),
                QPageLayout.Unit.Point,
            )
        )
        painter = QPainter(writer)
        if not painter.isActive():
            return None
        try:
            painter.drawImage(QRectF(0.0, 0.0, page_width, page_height), image)
        finally:
            painter.end()
        return output_path

    @staticmethod
    def _use_source_pdf(export_data: Any, source_pdf: str, page_index: int) -> None:
        export_data.source_pdf = source_pdf
        export_data.page_index = page_index
        export_data.is_blank = False

    @staticmethod
    def _use_blank_background(export_data: Any) -> None:
        export_data.is_blank = True

    def _split_invalid_marks(
        self,
        page_data: PageExportData,
        bid_annotations: list[BidAnnotation],
        page_info: PageRenderInfo,
    ) -> tuple[list[Takeoff], list[BidAnnotation], list[str]]:
        points_per_unit = _points_per_unit(page_info)
        takeoffs, invalid_takeoffs, invalid_cutouts = self._split_invalid_takeoffs(
            page_data, points_per_unit
        )
        annotations = []
        invalid_annotations = []
        for annotation in bid_annotations:
            if not self._is_annotation_exportable(
                annotation, page_data.page.uid, _EXPORTED_ANNOTATION_TYPES
            ):
                continue
            if self._is_annotation_finite(annotation, points_per_unit):
                annotations.append(annotation)
            else:
                invalid_annotations.append(annotation.uid)
        left_out = invalid_cutouts + invalid_takeoffs + invalid_annotations
        if left_out:
            logger.warning(
                "PDF export left out marks with an invalid position or size on page "
                "%s: %s",
                page_data.page.uid,
                ", ".join(left_out),
            )
        return (
            takeoffs,
            annotations,
            self._left_out_warnings(
                page_data.page,
                len(invalid_takeoffs) + len(invalid_annotations),
                len(invalid_cutouts),
            ),
        )

    def _split_invalid_takeoffs(
        self, page_data: PageExportData, points_per_unit: float
    ) -> tuple[list[Takeoff], list[str], list[str]]:
        bid_conditions = page_data.bid_conditions
        parent_takeoffs, cutouts_map = (
            self._takeoff_service.group_area_takeoffs_with_holes(
                page_data.bid_takeoffs, bid_conditions
            )
        )
        invalid_takeoffs = []
        invalid_cutouts = []
        for takeoff in parent_takeoffs:
            condition = _visible_condition(takeoff, bid_conditions)
            if condition is None:
                continue
            if not self._is_takeoff_finite(
                takeoff, _drawn_sizes(takeoff, condition), points_per_unit
            ):
                invalid_takeoffs.append(takeoff.uid)
                continue
            invalid_cutouts.extend(
                cutout.uid
                for cutout in cutouts_map.get(takeoff.uid, [])
                if not self._is_takeoff_finite(cutout, (), points_per_unit)
            )
        left_out = set()
        pending = invalid_takeoffs + invalid_cutouts
        while pending:
            uid = pending.pop()
            left_out.add(uid)
            pending.extend(cutout.uid for cutout in cutouts_map.get(uid, []))
        takeoffs = [
            takeoff for takeoff in page_data.bid_takeoffs if takeoff.uid not in left_out
        ]
        return takeoffs, invalid_takeoffs, invalid_cutouts

    def _is_takeoff_finite(
        self, takeoff: Takeoff, sizes: tuple[float, ...], points_per_unit: float
    ) -> bool:
        values = [*self._coord_system.parse_position(takeoff.position), *sizes]
        return _all_finite(
            value * points_per_unit for value in values
        ) and _has_finite_squares(values)

    @staticmethod
    def _is_annotation_finite(
        annotation: BidAnnotation, points_per_unit: float
    ) -> bool:
        sizes = (annotation.width, annotation.properties.get("FontSize"))
        return _all_finite(float(size) for size in sizes if size) and _all_finite(
            value * points_per_unit for value in annotation.position
        )

    def _left_out_warnings(
        self, page: Page, mark_count: int, cutout_count: int
    ) -> list[str]:
        page_name = self._page_display_name(page)
        warnings = []
        if mark_count == 1:
            warnings.append(
                PDF_EXPORTER_MESSAGE_ONE_TAKEOFF_OR_ANNOTATION_ON_PAGE_WAS_LEFT_OUT.format(
                    page_name=page_name
                )
            )
        elif mark_count:
            warnings.append(
                PDF_EXPORTER_MESSAGE_TAKEOFFS_OR_ANNOTATIONS_ON_PAGE_WERE_LEFT_OUT.format(
                    mark_count=mark_count, page_name=page_name
                )
            )
        if cutout_count == 1:
            warnings.append(
                PDF_EXPORTER_MESSAGE_A_CUTOUT_ON_PAGE_WAS_LEFT_OUT.format(
                    page_name=page_name
                )
            )
        elif cutout_count:
            warnings.append(
                PDF_EXPORTER_MESSAGE_CUTOUTS_ON_PAGE_WERE_LEFT_OUT.format(
                    cutout_count=cutout_count, page_name=page_name
                )
            )
        return warnings

    def _replaced_character_warnings(
        self, page: Page, takeoff_data: list[Any], text_data: list[Any]
    ) -> list[str]:
        drawn_texts = [text.content for text in text_data]
        for takeoff in takeoff_data:
            drawn_texts.extend(takeoff.caption.lines)
        if not any(map(_is_drawn_with_question_marks, drawn_texts)):
            return []
        return [
            PDF_EXPORTER_MESSAGE_SOME_CHARACTERS_ON_PAGE_WERE_DRAWN_AS.format(
                page_name=self._page_display_name(page)
            )
        ]

    @staticmethod
    def _is_annotation_exportable(
        annotation: BidAnnotation,
        page_uid: str,
        annotation_types: str | tuple[str, ...],
    ) -> bool:
        if isinstance(annotation_types, str):
            type_matches = annotation.annotation_type == annotation_types
        else:
            type_matches = annotation.annotation_type in annotation_types
        return type_matches and annotation.page_uid == page_uid and annotation.visible

    @staticmethod
    def _text_align_to_pdf_value(raw_align: Any) -> str:
        if isinstance(raw_align, str):
            normalized = raw_align.strip().lower()
            return {
                "center": "center",
                "right": "right",
                "1": "center",
                "2": "right",
            }.get(normalized, "left")
        try:
            return {1: "center", 2: "right"}.get(int(raw_align), "left")
        except (TypeError, ValueError):
            return "left"

    def _shown_picture_height(self, page: Page) -> float:
        show_original, _show_overlay = mode_to_flags(page.image_show_mode)
        if not page.image_path or not show_original:
            return page.height_pts
        width, height = self._export_page_cache.get_page_size(
            page.image_path, page.page_index
        )
        if width <= 0.0 or height <= 0.0:
            return page.height_pts
        return page.width_pts * height / width

    def _refuse_an_impossible_export(
        self, output_path: str, pages_data: list[PageExportData]
    ) -> None:
        _refuse_a_drawing_as_output(output_path, pages_data)
        self._refuse_pages_without_a_size(pages_data)

    def _refuse_pages_without_a_size(self, pages_data: list[PageExportData]) -> None:
        pages = [
            page_data.page
            for page_data in pages_data
            if not is_pdf_suffix(page_data.page.image_path)
            and (page_data.page.width_pts <= 0.0 or page_data.page.height_pts <= 0.0)
        ]
        if not pages:
            return
        names = [self._page_display_name(page) for page in pages]
        if len(names) == 1:
            message = PDF_EXPORTER_MESSAGE_PAGE_HAS_NO_VALID_SIZE.format(
                page_name=names[0]
            )
        else:
            message = PDF_EXPORTER_MESSAGE_PAGES_HAVE_NO_VALID_SIZE.format(
                page_names=", ".join(names)
            )
        raise _pages_have_no_valid_size([page.uid for page in pages], message)

    def _build_page_info(self, page: Page) -> _PDFExportPageInfo:
        page_width_pts = page.width_pts
        page_height_pts = page.height_pts
        image_path = page.image_path or ""
        user_unit = 1.0
        if is_pdf_suffix(image_path):
            geometries = self._writer.get_page_geometries(image_path)
            page_idx = page.page_index or 0
            if page_idx < 0 or page_idx >= len(geometries):
                raise _native_pdf_page_geometry_is_unavailable(
                    page_idx,
                    PDF_EXPORTER_MESSAGE_THE_DRAWING_FILE_FOR_PAGE_IS_MISSING.format(
                        page_name=page.name or PAGE_LABEL_PAGE.format(uid=page_idx + 1)
                    ),
                )
            geometry = geometries[page_idx]
            min_x, min_y, max_x, max_y = geometry.visible_box
            user_unit = float(geometry.user_unit)
            native_width = max_x - min_x
            native_height = max_y - min_y
            if native_width <= 0.0 or native_height <= 0.0:
                raise _native_pdf_page_geometry_is_invalid(
                    page_idx,
                    PDF_EXPORTER_MESSAGE_THE_DRAWING_FOR_PAGE_HAS_NO_VISIBLE.format(
                        page_name=page.name or PAGE_LABEL_PAGE.format(uid=page_idx + 1)
                    ),
                )
            native_rotation = int(geometry.rotation)
            if native_rotation in (90, 270):
                page_width_pts = native_height
                page_height_pts = native_width
            else:
                page_width_pts = native_width
                page_height_pts = native_height
        else:
            page_height_pts = self._shown_picture_height(page)
        user_rotation = int(page.rotation) % 360
        if user_rotation in (90, 270):
            export_width = page_height_pts
            export_height = page_width_pts
        else:
            export_width = page_width_pts
            export_height = page_height_pts
        return {
            "scale_factor1": float(page.scale_factor1 or 1.0),
            "scale_factor2": float(page.scale_factor2 or 1.0),
            "rotation": user_rotation,
            "flip_x": bool(page.flip_x),
            "flip_y": bool(page.flip_y),
            "width": page_width_pts,
            "height": page_height_pts,
            "export_width": export_width,
            "export_height": export_height,
            "view_scale": INTERACTIVE_PDF_RENDER_SCALE,
            "user_unit": user_unit,
        }

    def _collect_takeoffs(
        self,
        bid_takeoffs: list[Takeoff],
        bid_conditions: dict[str, Condition],
        page_info: PageRenderInfo,
        color_map: dict[str, Any] | None = None,
        page_area_selections: dict[str, str | None] | None = None,
        *,
        inactive_object_color: str,
        caption_settings: AnnotationCaptionSettingsDto,
        elevation_callouts_enabled: bool,
        elevation_callout_settings: ElevationCalloutSettings = (
            DEFAULT_ELEVATION_CALLOUT_SETTINGS
        ),
        elevation_callout_color: str = Config.DEFAULT_ELEVATION_CALLOUT_COLOR,
    ) -> tuple[list[Any], list[Any]]:
        collection = _TakeoffCollection(
            page_info=page_info,
            scale_factor1=page_info.get("scale_factor1", 1.0),
            scale_factor2=page_info.get("scale_factor2", 1.0),
            color_map=color_map,
            page_area_selections=page_area_selections,
            inactive_object_color=inactive_object_color,
            caption_settings=caption_settings,
            elevation_callouts_enabled=elevation_callouts_enabled,
            elevation_callout_settings=elevation_callout_settings,
            elevation_callout_color=elevation_callout_color,
        )
        parent_takeoffs, holes_map = (
            self._takeoff_service.group_area_takeoffs_with_holes(
                bid_takeoffs, bid_conditions
            )
        )
        for takeoff in parent_takeoffs:
            condition = _visible_condition(takeoff, bid_conditions)
            if condition is None or (condition.condition_type or 0) != (
                Condition.TYPE_AREA
            ):
                continue
            self._collect_area_takeoff(
                takeoff,
                holes_map.get(takeoff.uid, []),
                *_without_invalid_sizes(condition, collection),
            )
        for takeoff in bid_takeoffs:
            condition = _visible_condition(takeoff, bid_conditions)
            if condition is None or (condition.condition_type or 0) == (
                Condition.TYPE_AREA
            ):
                continue
            self._collect_shape_takeoff(
                takeoff, *_without_invalid_sizes(condition, collection)
            )
        return collection.polygons, collection.elevation_callouts

    def _collect_area_takeoff(
        self,
        takeoff: Takeoff,
        hole_takeoff_list: list[Takeoff],
        condition: Condition,
        collection: _TakeoffCollection,
    ) -> None:
        page_info = collection.page_info
        position = self._coord_system.parse_position(takeoff.position)
        if not position or len(position) < _MIN_AREA_POSITION_LENGTH:
            return
        pdf_vertices = self._coord_system.ost_to_pdf_coordinates(position, page_info)
        if not pdf_vertices or len(pdf_vertices) < _MIN_POLYGON_POINTS:
            return
        pdf_holes = self._pdf_hole_vertices(hole_takeoff_list, page_info)
        color_rgb, fill_opacity, label = self._takeoff_fill_and_label(
            takeoff, condition, collection
        )
        hole_positions = [ht.position for ht in hole_takeoff_list if ht.position]
        area_sf = self._uom_service.calculate_net_area_sf(
            takeoff.position, hole_positions
        )
        thickness = max(condition.thickness or 0, 0)
        depth_ft = thickness * _INCHES_TO_FEET if thickness > 0 else 0.0
        polygon_data = ost_pdf_writer.PolygonAnnotationData()
        polygon_data.vertices = pdf_vertices
        polygon_data.holes = pdf_holes
        polygon_data.color = color_rgb
        polygon_data.fill_opacity = fill_opacity
        polygon_data.area_sf = area_sf
        polygon_data.scale_factor1 = collection.scale_factor1
        polygon_data.scale_factor2 = collection.scale_factor2
        polygon_data.depth = depth_ft
        self._add_takeoff_polygon(
            polygon_data,
            takeoff,
            condition,
            collection,
            caption=(hole_positions, label),
            callout=(hole_takeoff_list, pdf_vertices),
        )
        if polygon_data.caption.lines:
            polygon_data.caption.center = self._visible_area_center(
                position, hole_positions, page_info
            )

    def _visible_area_center(
        self,
        position: list[float],
        hole_positions: list[list[float]],
        page_info: PageRenderInfo,
    ) -> tuple[float, float] | None:
        cutouts = [
            cutout
            for cutout in map(self._coord_system.parse_position, hole_positions)
            if len(cutout) >= _MIN_AREA_POSITION_LENGTH
            and len(cutout) % _POINT_COORDINATE_COUNT == 0
        ]
        if not cutouts or len(position) % _POINT_COORDINATE_COUNT:
            return None
        pixels_per_unit = _points_per_unit(page_info) * page_info["view_scale"]
        path = _plan_area_path(position, pixels_per_unit)
        for cutout in cutouts:
            path = path.subtracted(_plan_area_path(cutout, pixels_per_unit))
        anchor = visible_area_anchor(path)
        if anchor is None:
            return None
        ((center_x, center_y),) = self._coord_system.ost_to_pdf_coordinates(
            [value / pixels_per_unit for value in anchor], page_info
        )
        return center_x, center_y

    def _pdf_hole_vertices(
        self, hole_takeoff_list: list[Takeoff], page_info: PageRenderInfo
    ) -> list[Any]:
        pdf_holes = []
        for hole_takeoff in hole_takeoff_list:
            hole_position = self._coord_system.parse_position(hole_takeoff.position)
            if not hole_position or len(hole_position) < _MIN_AREA_POSITION_LENGTH:
                continue
            hole_vertices = self._coord_system.ost_to_pdf_coordinates(
                hole_position, page_info
            )
            if hole_vertices and len(hole_vertices) >= _MIN_POLYGON_POINTS:
                pdf_holes.append(hole_vertices)
        return pdf_holes

    def _collect_shape_takeoff(
        self,
        takeoff: Takeoff,
        condition: Condition,
        collection: _TakeoffCollection,
    ) -> None:
        position = self._coord_system.parse_position(takeoff.position)
        if not position or len(position) < _POINT_COORDINATE_COUNT:
            return
        shape = _shape_takeoff_geometry(
            takeoff, condition, condition.condition_type or 0, position
        )
        if shape is None:
            return
        verts, area_sf, depth_inches = shape
        flat_pos = [c for pt in verts for c in pt]
        pdf_vertices = self._coord_system.ost_to_pdf_coordinates(
            flat_pos, collection.page_info
        )
        if not pdf_vertices or len(pdf_vertices) < _MIN_POLYGON_POINTS:
            return
        color_rgb, fill_opacity, label = self._takeoff_fill_and_label(
            takeoff, condition, collection
        )
        polygon_data = ost_pdf_writer.PolygonAnnotationData()
        polygon_data.vertices = pdf_vertices
        polygon_data.holes = []
        polygon_data.color = color_rgb
        polygon_data.fill_opacity = fill_opacity
        polygon_data.area_sf = area_sf
        polygon_data.scale_factor1 = collection.scale_factor1
        polygon_data.scale_factor2 = collection.scale_factor2
        polygon_data.depth = depth_inches * _INCHES_TO_FEET if depth_inches > 0 else 0.0
        self._add_takeoff_polygon(
            polygon_data,
            takeoff,
            condition,
            collection,
            caption=([], label),
            callout=([], pdf_vertices),
        )

    def _takeoff_fill_and_label(
        self,
        takeoff: Takeoff,
        condition: Condition,
        collection: _TakeoffCollection,
    ) -> tuple[int, float, str]:
        color_entry = self._resolved_takeoff_color(
            takeoff,
            condition,
            collection.color_map,
            collection.page_area_selections,
            collection.inactive_object_color,
        )
        color_rgb = self._color_service.hex_to_rgb_int(color_entry.hex)
        condition_name = condition.name or PDF_EXPORTER_LABEL_TAKEOFF
        ref_no = condition.ref_no or ""
        label = f"{ref_no} - {condition_name}" if ref_no else condition_name
        return color_rgb, color_entry.opacity, label

    def _add_takeoff_polygon(
        self,
        polygon_data: Any,
        takeoff: Takeoff,
        condition: Condition,
        collection: _TakeoffCollection,
        *,
        caption: tuple[list[list[float]], str],
        callout: tuple[list[Takeoff], list[Any]],
    ) -> None:
        hole_positions, label = caption
        self._set_resolved_caption(
            polygon_data,
            condition,
            takeoff,
            hole_positions,
            collection.caption_settings,
            label,
        )
        collection.polygons.append(polygon_data)
        if not collection.elevation_callouts_enabled:
            return
        hole_takeoffs, pdf_vertices = callout
        elevation_callout = self._build_elevation_callout_text(
            condition,
            takeoff,
            hole_takeoffs,
            pdf_vertices,
            collection.elevation_callout_settings,
            collection.elevation_callout_color,
        )
        if elevation_callout is not None:
            collection.elevation_callouts.append(elevation_callout)

    def _resolved_takeoff_color(
        self,
        takeoff: Takeoff,
        condition: Condition,
        color_map: dict[str, Any] | None,
        page_area_selections: dict[str, str | None] | None,
        inactive_object_color: str,
    ) -> ColorWithOpacity:
        effective_color_map = color_map
        if not effective_color_map or condition.uid not in effective_color_map:
            fallback_hex = "#{:02x}{:02x}{:02x}".format(
                *self._color_service.get_condition_color(condition)
            )
            effective_color_map = {
                condition.uid: ColorWithOpacity(
                    fallback_hex,
                    _DEFAULT_FILL_OPACITY,
                )
            }
        return self._color_service.get_2d_color_for_takeoff(
            takeoff,
            condition,
            effective_color_map,
            page_area_selections,
            inactive_object_color=inactive_object_color,
        )

    def _build_elevation_callout_text(
        self,
        condition: Condition,
        takeoff: Takeoff,
        hole_takeoffs: list[Takeoff],
        outer_ring: list[tuple[float, float]],
        settings: ElevationCalloutSettings = DEFAULT_ELEVATION_CALLOUT_SETTINGS,
        color: str = Config.DEFAULT_ELEVATION_CALLOUT_COLOR,
    ) -> Any | None:
        resolved = resolve_elevation_callout(
            condition,
            takeoff,
            hole_takeoffs,
            tuple((float(point[0]), float(point[1])) for point in outer_ring),
            settings,
        )
        if resolved is None:
            return None
        half_width = _ELEVATION_CALLOUT_BOX_WIDTH / 2.0
        half_height = _ELEVATION_CALLOUT_BOX_HEIGHT / 2.0
        text_data = ost_pdf_writer.TextAnnotationData()
        text_data.min_x = resolved.x - half_width
        text_data.min_y = resolved.y - half_height
        text_data.max_x = resolved.x + half_width
        text_data.max_y = resolved.y + half_height
        text_data.content = "\n".join(resolved.lines)
        text_data.font_size = _ELEVATION_CALLOUT_FONT_SIZE
        text_data.color = self._color_service.hex_to_rgb_int(color)
        text_data.text_align = "center"
        return text_data

    def _set_resolved_caption(
        self,
        polygon_data: Any,
        condition: Condition,
        takeoff: Takeoff,
        hole_positions: list[list[float]],
        settings: AnnotationCaptionSettingsDto,
        label: str,
    ) -> None:
        if not settings.enabled:
            return
        resolved = self._annotation_caption_resolver.resolve(
            condition,
            takeoff,
            hole_positions,
            settings,
            label,
        )
        caption = ost_pdf_writer.AnnotationCaptionData()
        caption.lines = list(resolved.lines)
        caption.label = resolved.label
        caption.measurement_types = resolved.measurement_types
        polygon_data.caption = caption

    def _collect_arrows(
        self,
        page_uid: str,
        bid_annotations: list[BidAnnotation],
        page_info: PageRenderInfo,
    ) -> list[Any]:
        arrows = []
        for annotation in bid_annotations:
            if not self._is_annotation_exportable(
                annotation, page_uid, ANNOTATION_TYPE_ARROW
            ):
                continue
            line_coords = annotation.get_line_coords()
            if not line_coords:
                continue
            x1, y1, x2, y2 = line_coords
            pdf_coords = self._coord_system.ost_to_pdf_coordinates(
                [x1, y1, x2, y2], page_info
            )
            if len(pdf_coords) < _MIN_SEGMENT_POINTS:
                continue
            pdf_x1, pdf_y1 = pdf_coords[0]
            pdf_x2, pdf_y2 = pdf_coords[1]
            arrow_data = ost_pdf_writer.ArrowAnnotationData()
            arrow_data.x1 = pdf_x1
            arrow_data.y1 = pdf_y1
            arrow_data.x2 = pdf_x2
            arrow_data.y2 = pdf_y2
            arrow_data.color = self._color_service.hex_to_rgb_int(annotation.color)
            arrow_data.width = annotation.width
            arrows.append(arrow_data)
        return arrows

    def _collect_rects(
        self,
        page_uid: str,
        bid_annotations: list[BidAnnotation],
        page_info: PageRenderInfo,
    ) -> list[Any]:
        rects = []
        for annotation in bid_annotations:
            if not self._is_annotation_exportable(
                annotation, page_uid, ANNOTATION_TYPE_RECT
            ):
                continue
            position = annotation.position
            rotation_index = annotation_rotation_index(
                annotation.annotation_type, position
            )
            if rotation_index is not None:
                position = position[:rotation_index]
            if len(position) < _TWO_POINT_POSITION_LENGTH:
                continue
            if self._turned_rect_outline(annotation, page_info):
                continue
            if len(position) >= _QUAD_POSITION_LENGTH:
                xs = position[0::2]
                ys = position[1::2]
                min_x, max_x = min(xs), max(xs)
                min_y, max_y = min(ys), max(ys)
            else:
                min_x, min_y, max_x, max_y = (
                    position[0],
                    position[1],
                    position[2],
                    position[3],
                )
            pdf_coords = self._coord_system.ost_to_pdf_coordinates(
                [min_x, min_y, max_x, max_y], page_info
            )
            if len(pdf_coords) < _MIN_SEGMENT_POINTS:
                continue
            pdf_x1, pdf_y1 = pdf_coords[0]
            pdf_x2, pdf_y2 = pdf_coords[1]
            rect_data = ost_pdf_writer.RectAnnotationData()
            rect_data.min_x = min(pdf_x1, pdf_x2)
            rect_data.min_y = min(pdf_y1, pdf_y2)
            rect_data.max_x = max(pdf_x1, pdf_x2)
            rect_data.max_y = max(pdf_y1, pdf_y2)
            rect_data.color = self._color_service.hex_to_rgb_int(annotation.color)
            rect_data.width = annotation.width
            rects.append(rect_data)
        return rects

    def _turned_rect_outline(
        self, annotation: BidAnnotation, page_info: PageRenderInfo
    ) -> list[tuple[float, float]]:
        position = annotation.position[:_QUAD_POSITION_LENGTH]
        if len(position) < _QUAD_POSITION_LENGTH:
            return []
        corners = self._coord_system.ost_to_pdf_coordinates(position, page_info)
        if len(corners) < _QUAD_CORNER_COUNT or _is_straight(corners):
            return []
        center_x = sum(x for x, _y in corners) / _QUAD_CORNER_COUNT
        center_y = sum(y for _x, y in corners) / _QUAD_CORNER_COUNT
        return sorted(
            corners,
            key=lambda corner: math.atan2(corner[1] - center_y, corner[0] - center_x),
        )

    def _collect_lines(
        self,
        page_uid: str,
        bid_annotations: list[BidAnnotation],
        page_info: PageRenderInfo,
    ) -> list[Any]:
        lines = []
        for annotation in bid_annotations:
            if not self._is_annotation_exportable(
                annotation, page_uid, ANNOTATION_TYPE_LINE
            ):
                continue
            line_coords = annotation.get_line_coords()
            if not line_coords:
                continue
            x1, y1, x2, y2 = line_coords
            pdf_coords = self._coord_system.ost_to_pdf_coordinates(
                [x1, y1, x2, y2], page_info
            )
            if len(pdf_coords) < _MIN_SEGMENT_POINTS:
                continue
            pdf_x1, pdf_y1 = pdf_coords[0]
            pdf_x2, pdf_y2 = pdf_coords[1]
            line_data = ost_pdf_writer.LineAnnotationData()
            line_data.x1 = pdf_x1
            line_data.y1 = pdf_y1
            line_data.x2 = pdf_x2
            line_data.y2 = pdf_y2
            line_data.color = self._color_service.hex_to_rgb_int(annotation.color)
            line_data.width = annotation.width
            lines.append(line_data)
        return lines

    def _collect_dimensions(
        self,
        page_uid: str,
        bid_annotations: list[BidAnnotation],
        page_info: PageRenderInfo,
    ) -> list[Any]:
        dimensions = []
        scale_factor1 = float(page_info.get("scale_factor1", 0.0) or 0.0)
        scale_factor2 = float(page_info.get("scale_factor2", 0.0) or 0.0)
        for annotation in bid_annotations:
            if not self._is_annotation_exportable(
                annotation, page_uid, ANNOTATION_TYPE_DIMENSION
            ):
                continue
            line_coords = annotation.get_line_coords()
            if not line_coords:
                continue
            x1, y1, x2, y2 = line_coords
            distance = math.hypot(x2 - x1, y2 - y1)
            if distance <= _MIN_DIMENSION_DISTANCE:
                continue
            label = format_dimension_distance(distance)
            if not label:
                continue
            pdf_coords = self._coord_system.ost_to_pdf_coordinates(
                [x1, y1, x2, y2], page_info
            )
            if len(pdf_coords) < _MIN_SEGMENT_POINTS:
                continue
            pdf_x1, pdf_y1 = pdf_coords[0]
            pdf_x2, pdf_y2 = pdf_coords[1]
            font_size = float(annotation.properties.get("FontSize") or 10.0)
            dimension_data = ost_pdf_writer.DimensionAnnotationData()
            dimension_data.x1 = pdf_x1
            dimension_data.y1 = pdf_y1
            dimension_data.x2 = pdf_x2
            dimension_data.y2 = pdf_y2
            dimension_data.color = self._color_service.hex_to_rgb_int(annotation.color)
            dimension_data.width = annotation.width
            dimension_data.content = label
            dimension_data.font_size = font_size
            dimension_data.label_angle = -upright_label_angle(
                pdf_x2 - pdf_x1, pdf_y1 - pdf_y2
            )
            dimension_data.is_mirrored = page_info["flip_x"] != page_info["flip_y"]
            dimension_data.scale_factor1 = scale_factor1
            dimension_data.scale_factor2 = scale_factor2
            dimensions.append(dimension_data)
        return dimensions

    def _collect_ovals(
        self,
        page_uid: str,
        bid_annotations: list[BidAnnotation],
        page_info: PageRenderInfo,
    ) -> list[Any]:
        ovals = []
        for annotation in bid_annotations:
            if not self._is_annotation_exportable(
                annotation, page_uid, ANNOTATION_TYPE_OVAL
            ):
                continue
            geometry = annotation.get_oval_geometry_ost()
            if (
                geometry is None
                or not math.isfinite(annotation.width)
                or annotation.width < 0.0
            ):
                continue
            center_x, center_y, radius_x, radius_y, rotation = geometry
            cos_r = math.cos(rotation)
            sin_r = math.sin(rotation)
            x_axis_x = center_x + radius_x * cos_r
            x_axis_y = center_y + radius_x * sin_r
            y_axis_x = center_x - radius_y * sin_r
            y_axis_y = center_y + radius_y * cos_r
            pdf_coords = self._coord_system.ost_to_pdf_coordinates(
                [
                    center_x,
                    center_y,
                    x_axis_x,
                    x_axis_y,
                    y_axis_x,
                    y_axis_y,
                ],
                page_info,
            )
            if len(pdf_coords) < _MIN_POLYGON_POINTS:
                continue
            pdf_center, pdf_x_axis, pdf_y_axis = pdf_coords[:3]
            oval_data = ost_pdf_writer.OvalAnnotationData()
            oval_data.center_x = pdf_center[0]
            oval_data.center_y = pdf_center[1]
            oval_data.x_axis_dx = pdf_x_axis[0] - pdf_center[0]
            oval_data.x_axis_dy = pdf_x_axis[1] - pdf_center[1]
            oval_data.y_axis_dx = pdf_y_axis[0] - pdf_center[0]
            oval_data.y_axis_dy = pdf_y_axis[1] - pdf_center[1]
            oval_data.color = self._color_service.hex_to_rgb_int(annotation.color)
            oval_data.width = annotation.width
            ovals.append(oval_data)
        return ovals

    def _collect_polygons(
        self,
        page_uid: str,
        bid_annotations: list[BidAnnotation],
        page_info: PageRenderInfo,
    ) -> list[Any]:
        polygons = []
        for annotation in bid_annotations:
            if not self._is_annotation_exportable(
                annotation,
                page_uid,
                (ANNOTATION_TYPE_POLYGON, ANNOTATION_TYPE_CLOUD, ANNOTATION_TYPE_RECT),
            ):
                continue
            position = annotation.position
            if len(position) < _MIN_AREA_POSITION_LENGTH:
                continue
            if annotation.is_rect:
                vertices = self._turned_rect_outline(annotation, page_info)
            else:
                vertices = self._coord_system.ost_to_pdf_coordinates(
                    position, page_info
                )
            if len(vertices) < _MIN_POLYGON_POINTS:
                continue
            poly_data = ost_pdf_writer.PolygonAnnotationAnnotData()
            poly_data.vertices = vertices
            poly_data.color = self._color_service.hex_to_rgb_int(annotation.color)
            poly_data.width = annotation.width
            poly_data.is_cloud = annotation.is_cloud
            polygons.append(poly_data)
        return polygons

    def _collect_inks(
        self,
        page_uid: str,
        bid_annotations: list[BidAnnotation],
        page_info: PageRenderInfo,
    ) -> list[Any]:
        inks = []
        for annotation in bid_annotations:
            if not self._is_annotation_exportable(
                annotation, page_uid, ANNOTATION_TYPE_INK
            ):
                continue
            position = annotation.position
            if len(position) < _TWO_POINT_POSITION_LENGTH:
                continue
            start = 1 if len(position) % 2 else 0
            stroke_points = self._coord_system.ost_to_pdf_coordinates(
                position[start:], page_info
            )
            if len(stroke_points) < _MIN_SEGMENT_POINTS:
                continue
            ink_data = ost_pdf_writer.InkAnnotationData()
            ink_data.strokes = [stroke_points]
            ink_data.color = self._color_service.hex_to_rgb_int(annotation.color)
            ink_data.width = annotation.width
            inks.append(ink_data)
        return inks

    def _collect_highlights(
        self,
        page_uid: str,
        bid_annotations: list[BidAnnotation],
        page_info: PageRenderInfo,
    ) -> list[Any]:
        highlights = []
        for annotation in bid_annotations:
            if not self._is_annotation_exportable(
                annotation, page_uid, ANNOTATION_TYPE_HIGHLIGHT
            ):
                continue
            position = highlight_position_coordinates(annotation.position)
            if not position:
                continue
            ost_points = list(zip(position[::2], position[1::2], strict=False))
            paths = []
            for ost_quad in canonical_highlight_quads(ost_points):
                flat_quad = [coordinate for point in ost_quad for coordinate in point]
                pdf_quad = self._coord_system.ost_to_pdf_coordinates(
                    flat_quad, page_info
                )
                if len(pdf_quad) != _QUAD_CORNER_COUNT:
                    continue
                paths.append(calculate_highlight_quad_path(tuple(pdf_quad)))
            if not paths:
                continue
            highlight_data = ost_pdf_writer.HighlightAnnotationData()
            highlight_data.paths = paths
            highlight_data.color = self._color_service.hex_to_rgb_int(annotation.color)
            highlight_data.opacity = HIGHLIGHT_OPACITY
            highlight_data.content = annotation.get_text_content()
            highlights.append(highlight_data)
        return highlights

    def _collect_texts(
        self,
        page_uid: str,
        bid_annotations: list[BidAnnotation],
        page_info: PageRenderInfo,
    ) -> list[Any]:
        texts = []
        points_per_unit = _points_per_unit(page_info)
        for annotation in bid_annotations:
            if not self._is_annotation_exportable(
                annotation, page_uid, ANNOTATION_TYPE_TEXT
            ):
                continue
            position = annotation.position
            if len(position) < _TWO_POINT_POSITION_LENGTH:
                continue
            pdf_coords = self._coord_system.ost_to_pdf_coordinates(
                position[:_POINT_COORDINATE_COUNT], page_info
            )
            if not pdf_coords:
                continue
            center_x, center_y = pdf_coords[0]
            half_width = abs(position[2]) * points_per_unit / 2.0
            half_height = abs(position[3]) * points_per_unit / 2.0
            rotation = 0.0
            if len(position) >= _TEXT_POSITION_WITH_ROTATION_LENGTH:
                rotation = math.degrees(position[4])
            content = annotation.get_text_content()
            font_size = float(annotation.properties.get("FontSize") or 12.0)
            text_align = self._text_align_to_pdf_value(
                annotation.properties.get("TextAlign", 0)
            )
            text_data = ost_pdf_writer.TextAnnotationData()
            text_data.min_x = center_x - half_width
            text_data.min_y = center_y - half_height
            text_data.max_x = center_x + half_width
            text_data.max_y = center_y + half_height
            text_data.angle = -text_angle_on_page(
                rotation,
                page_info["rotation"],
                flip_x=page_info["flip_x"],
                flip_y=page_info["flip_y"],
            )
            text_data.content = content
            text_data.font_size = font_size
            text_data.color = self._color_service.hex_to_rgb_int(annotation.color)
            text_data.text_align = text_align
            texts.append(text_data)
        return texts
