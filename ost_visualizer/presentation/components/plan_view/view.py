import logging
import math
import os
import uuid
import weakref
from collections.abc import Callable, Collection, Mapping
from copy import deepcopy
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import (
    TYPE_CHECKING,
    NamedTuple,
    TypedDict,
    Unpack,
    cast,
)

from PySide6 import QtCore, QtSvg
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QCursor,
    QFont,
    QIcon,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QTextCursor,
    QTextOption,
)
from PySide6.QtWidgets import (
    QApplication,
    QColorDialog,
    QComboBox,
    QFontComboBox,
    QFrame,
    QGraphicsItem,
    QGraphicsLineItem,
    QGraphicsPathItem,
    QGraphicsPixmapItem,
    QGraphicsRectItem,
    QGraphicsTextItem,
    QGraphicsView,
    QHBoxLayout,
    QPushButton,
    QRubberBand,
    QWidget,
)
from shiboken6 import isValid

from ....application.interfaces.i_color_service import IColorService
from ....application.interfaces.i_linear_geometry import ILinearGeometry
from ....application.interfaces.i_page_load_strategy_service import (
    IPageLoadStrategyService,
)
from ....application.interfaces.i_page_rendering_service import (
    IPageRenderingService,
    PageEffectSwitches,
)
from ....application.render_quality import (
    INTERACTIVE_PDF_RENDER_SCALE,
    baseline_render_scale,
)
from ....domain.entities.annotation import (
    BidAnnotation,
    hex_color_to_int,
    int_color_to_hex,
)
from ....domain.entities.condition import Condition
from ....domain.entities.config import Config
from ....domain.entities.file_extensions import is_pdf_suffix
from ....domain.entities.identity_refs import BidRef
from ....domain.entities.overlay import overlay_units_per_sheet_inch
from ....domain.entities.page import Page
from ....domain.entities.takeoff import Takeoff
from ....domain.services.page_scale_transform import (
    PageScale,
    rescale_annotation_position_between_page_scales,
    rescale_position_between_page_scales,
)
from ....domain.utils.path_probe import known_inaccessible_reason
from ...configurators.window_configurator import resource_path
from ...interfaces.i_annotation_item_renderer import IAnnotationItemRenderer
from ...interfaces.i_takeoff_renderer import ITakeoffRenderer
from ...managers.icon_manager import IconId, IconManager
from ...modes.cursor import (
    CURSOR_MODE_ALIGN_OVERLAY,
    CURSOR_MODE_ANNOTATION_PLACE,
    CURSOR_MODE_MOVE_OVERLAY,
    CURSOR_MODE_MOVE_OVERLAY_HANDLE,
    CURSOR_MODE_PASTE_BACKOUT,
    CURSOR_MODE_PLACE,
    CURSOR_MODE_ROTATE,
    CURSOR_MODE_SELECT,
    CURSOR_MODE_SLOPE_ROTATE,
    CURSOR_MODE_ZOOM,
    EDITING_CURSOR_MODES,
    PASSIVE_MOUSE_TRACKING_CURSOR_MODES,
)
from ...scene.plan_view_z_order import (
    AI_PREVIEW_Z,
    ANNOTATION_BODY_Z,
    NAMED_VIEW_LABEL_BACKGROUND_Z,
    NAMED_VIEW_LABEL_Z,
    OVERLAY_MOVE_BASE_Z,
    OVERLAY_MOVE_FOREGROUND_Z,
    PAGE_VISIBLE_FRAME_Z,
    PDF_TEXT_SELECTION_Z,
    overlay_visual_z,
)
from ...scene.scene_builder import SceneBuilder
from ...texts import (
    PLAN_VIEW_VIEW_MESSAGE_OVERLAY_IMAGE_CANNOT_BE_ACCESSED,
    PLAN_VIEW_VIEW_MESSAGE_OVERLAY_IMAGE_CANNOT_BE_ACCESSED_FILE,
    PLAN_VIEW_VIEW_MESSAGE_OVERLAY_IMAGE_NOT_FOUND,
    PLAN_VIEW_VIEW_MESSAGE_OVERLAY_IMAGE_NOT_FOUND_FILE,
    PLAN_VIEW_VIEW_MESSAGE_PAGE_IMAGE_CANNOT_BE_ACCESSED,
    PLAN_VIEW_VIEW_MESSAGE_PAGE_IMAGE_CANNOT_BE_ACCESSED_FILE,
    PLAN_VIEW_VIEW_MESSAGE_PAGE_IMAGE_NOT_FOUND,
    PLAN_VIEW_VIEW_MESSAGE_PAGE_IMAGE_NOT_FOUND_FILE,
    PLAN_VIEW_VIEW_MESSAGE_PAGE_IMAGE_OR_OVERLAY_CANNOT_BE_ACCESSED,
    PLAN_VIEW_VIEW_MESSAGE_PAGE_IMAGE_OR_OVERLAY_CANNOT_BE_ACCESSED_FILE,
    PLAN_VIEW_VIEW_MESSAGE_PAGE_IMAGE_OR_OVERLAY_NOT_FOUND,
    PLAN_VIEW_VIEW_MESSAGE_PAGE_IMAGE_OR_OVERLAY_NOT_FOUND_FILE,
    PLAN_VIEW_VIEW_MESSAGE_THE_OVERLAY_POSITION_COULD_NOT_BE,
    PLAN_VIEW_VIEW_MESSAGE_THE_OVERLAY_POSITION_WAS_QUEUED_FOR,
    PLAN_VIEW_VIEW_TITLE_MOVE_OVERLAY_IMAGE,
    PLAN_VIEW_VIEW_TOOLTIP_ALIGN_CENTER,
    PLAN_VIEW_VIEW_TOOLTIP_ALIGN_LEFT,
    PLAN_VIEW_VIEW_TOOLTIP_ALIGN_RIGHT,
    PLAN_VIEW_VIEW_TOOLTIP_BOLD,
    PLAN_VIEW_VIEW_TOOLTIP_ITALIC,
    PLAN_VIEW_VIEW_TOOLTIP_TEXT_COLOR,
    PLAN_VIEW_VIEW_TOOLTIP_TEXT_COLOR_NAME,
    PLAN_VIEW_VIEW_TOOLTIP_UNDERLINE,
)
from ...utils.annotation_defaults import (
    annotation_default_style,
    text_annotation_properties,
)
from ...utils.annotation_paste import position_paste_anchor
from ...utils.annotation_style_controls import TEXT_FONT_SIZES
from ...utils.annotation_text_refusal import show_blank_annotation_text
from ...utils.color_swatch import rounded_color_swatch
from ...utils.image_show_mode import SHOW_BOTH
from ...utils.keyword_options import reject_unknown_options
from ...utils.messagebox import show_warning
from ...utils.theme import set_palette_background
from ...utils.themed_icon import recolor_svg
from ...utils.zoom_debouncer import ZoomDebouncer
from ...visualization.pdf.render_priority import RenderPriority
from ...visualization.pdf.renderers.annotation_item_renderer import (
    DIMENSION_FONT_SIZE_ADJUSTMENT,
    create_named_view_label_font,
    update_dimension_text_item,
)
from ...visualization.pdf.renderers.annotation_renderer import (
    calculate_dimension_geometry,
)
from ...visualization.pdf.services.page_render_prefetch_coordinator import (
    PageRenderPrefetchCoordinator,
)
from ...visualization.utils.image_effects import page_effect_paper_color
from ...visualization.utils.source_signature import source_file_signature
from ..viewer_cursors import OUTLINE_OFFSETS, recolor_pixmap
from .components.drag_handler import DragHandlerMixin
from .components.geometry_utils import (
    HandleInfo,
    polygon_centroid,
    visible_area_anchor,
)
from .components.graphics_items import (
    DIMENSION_LABEL_ITEM_KIND,
    NAMED_VIEW_LABEL_BACKGROUND_ITEM_KIND,
    NAMED_VIEW_LABEL_ITEM_KIND,
    ClippedTextGraphicsItem,
    ImageBackgroundItem,
    PlanGraphicsScene,
    TextTurnPreview,
    TileGraphicsItem,
    apply_page_transform,
    center_upright_label,
    place_text_on_page,
    put_upright_label_below,
    set_text_layout,
    set_upright_label_layout,
    text_layout_position,
    update_text_on_page,
)
from .components.handle_style import (
    STANDARD_HANDLE_FILL_HEX,
    STANDARD_HANDLE_FILL_RGB,
    STANDARD_HANDLE_OUTLINE_RGB,
)
from .components.input_handler import InputHandlerMixin
from .components.overlay_align_mode import OverlayAlignModeMixin
from .components.page_loader import (
    PLAN_VIEW_RASTER_ROTATION,
    VISUAL_KIND_COMPOSITE,
    VISUAL_KIND_OVERLAY,
    VISUAL_KIND_PAGE,
    PageLoaderMixin,
)
from .components.page_render_loading_bar import PageMissingFileBar, PageRenderLoadingBar
from .components.pdf_text import PdfTextChar, PdfTextRect, PdfTextRun, PdfTextSelection
from .components.placement_mode import (
    PDF_INTELLIGENCE_SOURCE_MAIN,
    PDF_INTELLIGENCE_SOURCE_OVERLAY,
    PlacementModeMixin,
    PlanOutline,
)
from .components.selection_manager import SelectionManagerMixin
from .components.zoom_handler import ZoomHandlerMixin

if TYPE_CHECKING:
    from ....application.dtos.hotlink_dto import HotlinkDto

_STORED_ITEMS_RETRY_MS = 50
_TEXT_BOX_POSITION_LENGTH = 4
_TEXT_ALIGN_RIGHT = 2
_QUAD_POSITION_LENGTH = 8
_MIN_POLYGON_POINTS = 3
_MIN_AREA_POSITION_LENGTH = 6
_CURVED_POSITION_LENGTH = 6
_RASTER_SCALE_TOLERANCE = 1e-6
_POINT_COORDINATE_COUNT = 2
_MIN_LINE_POINTS = 2
_TWO_POINT_POSITION_LENGTH = 4
_OVERLAY_MOVE_HANDLE_HIT_RADIUS_PX = 16


class _MissingFileTexts(NamedTuple):
    cannot_be_accessed: str
    cannot_be_accessed_file: str
    not_found: str
    not_found_file: str


_PAGE_IMAGE_TEXTS = _MissingFileTexts(
    PLAN_VIEW_VIEW_MESSAGE_PAGE_IMAGE_CANNOT_BE_ACCESSED,
    PLAN_VIEW_VIEW_MESSAGE_PAGE_IMAGE_CANNOT_BE_ACCESSED_FILE,
    PLAN_VIEW_VIEW_MESSAGE_PAGE_IMAGE_NOT_FOUND,
    PLAN_VIEW_VIEW_MESSAGE_PAGE_IMAGE_NOT_FOUND_FILE,
)
_OVERLAY_IMAGE_TEXTS = _MissingFileTexts(
    PLAN_VIEW_VIEW_MESSAGE_OVERLAY_IMAGE_CANNOT_BE_ACCESSED,
    PLAN_VIEW_VIEW_MESSAGE_OVERLAY_IMAGE_CANNOT_BE_ACCESSED_FILE,
    PLAN_VIEW_VIEW_MESSAGE_OVERLAY_IMAGE_NOT_FOUND,
    PLAN_VIEW_VIEW_MESSAGE_OVERLAY_IMAGE_NOT_FOUND_FILE,
)
_PAGE_IMAGE_OR_OVERLAY_TEXTS = _MissingFileTexts(
    PLAN_VIEW_VIEW_MESSAGE_PAGE_IMAGE_OR_OVERLAY_CANNOT_BE_ACCESSED,
    PLAN_VIEW_VIEW_MESSAGE_PAGE_IMAGE_OR_OVERLAY_CANNOT_BE_ACCESSED_FILE,
    PLAN_VIEW_VIEW_MESSAGE_PAGE_IMAGE_OR_OVERLAY_NOT_FOUND,
    PLAN_VIEW_VIEW_MESSAGE_PAGE_IMAGE_OR_OVERLAY_NOT_FOUND_FILE,
)
logger = logging.getLogger(__name__)
SLOPE_ROTATE_HANDLE_HEX = "#2f9e44"
SLOPE_ROTATE_HANDLE_RGB = (47, 158, 68)
_INTELLIGENT_PASTE_AXIS_SNAP_PX = 8
_INTELLIGENT_PASTE_GUIDE_HEX = "#1f9d45"
_TEXT_TOOL_ICON_SIZE = 20
_TEXT_TOOL_BUTTON_SIZE = 26
_TEXT_TOOL_COLOR_SWATCH_SIZE = 20
_TEXT_TOOL_BOLD_ICON = IconId.FORMAT_BOLD
_TEXT_TOOL_ITALIC_ICON = IconId.FORMAT_ITALIC
_TEXT_TOOL_UNDERLINE_ICON = IconId.FORMAT_UNDERLINE
_TEXT_TOOL_ALIGN_LEFT_ICON = IconId.FORMAT_ALIGN_LEFT
_TEXT_TOOL_ALIGN_CENTER_ICON = IconId.FORMAT_ALIGN_CENTER
_TEXT_TOOL_ALIGN_RIGHT_ICON = IconId.FORMAT_ALIGN_RIGHT
_MOVE_OVERLAY_ICON = "recenter_24dp_E3E3E3_FILL0_wght400_GRAD0_opsz24.svg"


def _build_annotation_dict(
    annotations: list[BidAnnotation],
    takeoff_uids: set | None = None,
) -> tuple[dict[str, BidAnnotation], dict[str, str]]:
    result: dict[str, BidAnnotation] = {}
    db_uid_map: dict[str, str] = {}
    reserved = set(takeoff_uids) if takeoff_uids else set()
    for a in annotations:
        if a.uid not in result and a.uid not in reserved:
            result[a.uid] = a
        else:
            base = f"{a.uid}_{a.annotation_type}"
            key = base
            counter = 1
            while key in result or key in reserved:
                key = f"{base}_{counter}"
                counter += 1
            result[key] = a
            db_uid_map[key] = a.uid
    return result, db_uid_map


def _converted_or_none(convert: Callable, value: object):
    return None if value is None else convert(value)


def _page_scale(page: Page) -> PageScale:
    return float(page.scale_factor1 or 1.0), float(page.scale_factor2 or 1.0)


def _position_between_scales(
    position: list[float],
    source: PageScale,
    target: PageScale,
    annotation_type: str | None,
) -> list[float]:
    if annotation_type is None:
        return rescale_position_between_page_scales(position, source, target)
    return rescale_annotation_position_between_page_scales(
        annotation_type, position, source, target
    )


def _rects_nearly_equal(
    left: QtCore.QRectF,
    right: QtCore.QRectF,
    tolerance: float = 0.001,
) -> bool:
    return (
        abs(left.x() - right.x()) <= tolerance
        and abs(left.y() - right.y()) <= tolerance
        and abs(left.width() - right.width()) <= tolerance
        and abs(left.height() - right.height()) <= tolerance
    )


_SCENE_RECT_MARGIN = 50.0
_VIEW_KEEPING_IDENTITY_KEYS = frozenset(
    {
        "show_mode",
        "invert",
        "bitonal",
        "overlay_units_per_sheet_inch",
        "overlay_rect",
        "overlay_rotation",
        "overlay_deskew",
    }
)


@dataclass(frozen=True)
class _PdfTextBoxMapping:
    raw_width_pts: float
    raw_height_pts: float
    intrinsic_rotation: int
    view_scale: float
    source_layer: str = PDF_INTELLIGENCE_SOURCE_MAIN
    source_width_pts: float = 0.0
    source_height_pts: float = 0.0


def _takeoff_refresh_closure(
    current_by_uid: dict[str, Takeoff],
    incoming_by_uid: dict[str, Takeoff],
    changed_uids: set[str],
) -> tuple[set[str], set[str]]:
    dependency_root_uids = set()
    for takeoff_by_uid in (current_by_uid, incoming_by_uid):
        for uid in changed_uids:
            takeoff = takeoff_by_uid.get(uid)
            if takeoff is None:
                continue
            dependency_root_uids.add(
                str(takeoff.parent_uid)
                if takeoff.is_hole and takeoff.parent_uid
                else uid
            )
    affected_current_uids = {
        uid
        for uid, takeoff in current_by_uid.items()
        if uid in dependency_root_uids
        or (takeoff.is_hole and str(takeoff.parent_uid) in dependency_root_uids)
    }
    affected_incoming_uids = {
        uid
        for uid, takeoff in incoming_by_uid.items()
        if uid in dependency_root_uids
        or (takeoff.is_hole and str(takeoff.parent_uid) in dependency_root_uids)
    }
    return affected_current_uids, affected_incoming_uids


@dataclass(frozen=True)
class _SavedOverlaySelection:
    selected_uids: set[str]
    takeoff_selection: set[str]
    annotation_selection: set[tuple[str, str]]
    pending_takeoffs: set[str]
    pending_annotations: set[tuple[str, str]]


class OverlayRefreshOptions(TypedDict, total=False):
    bid_ref: BidRef | None
    annotations: list[BidAnnotation] | None
    page_area_selections: dict[str, str | None] | None
    hidden_layer_uids: set[str] | None
    changed_takeoff_uids: list[str] | None
    changed_annotation_uids: list[str] | None
    changed_annotation_types: list[str] | None
    force_overlay_refresh: bool


@dataclass(frozen=True)
class _OverlayRefreshRequest:
    page: Page
    takeoffs: list[Takeoff]
    conditions: dict[str, Condition]
    color_map: dict[str, str]
    annotations: list[BidAnnotation] | None
    page_area_selections: dict[str, str | None] | None
    bid_ref: BidRef | None
    hidden_layer_uids: set[str] | None
    changed_takeoff_uids: list[str] | None
    changed_annotation_uids: list[str] | None
    changed_annotation_types: list[str] | None


@dataclass(frozen=True)
class _AnnotationRefreshPlan:
    annotation_dict: dict[str, BidAnnotation]
    db_uid_map: dict[str, str]
    affected_current_keys: set[str]
    affected_incoming_keys: set[str]


_TAKEOFF_TEXT_STYLE_GETTERS: dict[str, Callable[[Takeoff], object]] = {
    "dimension_font_name": lambda takeoff: takeoff.dimension_font_name,
    "dimension_font_color": lambda takeoff: takeoff.dimension_font_color,
    "dimension_font_size": lambda takeoff: takeoff.dimension_font_size,
    "dimension_font_bold": lambda takeoff: takeoff.dimension_font_bold,
    "dimension_font_italic": lambda takeoff: takeoff.dimension_font_italic,
    "dimension_font_underline": lambda takeoff: takeoff.dimension_font_underline,
    "name_font_name": lambda takeoff: takeoff.name_font_name,
    "name_font_color": lambda takeoff: takeoff.name_font_color,
    "name_font_size": lambda takeoff: takeoff.name_font_size,
    "name_font_bold": lambda takeoff: takeoff.name_font_bold,
    "name_font_italic": lambda takeoff: takeoff.name_font_italic,
    "name_font_underline": lambda takeoff: takeoff.name_font_underline,
}


class TakeoffPlanView(
    InputHandlerMixin,
    ZoomHandlerMixin,
    PageLoaderMixin,
    SelectionManagerMixin,
    DragHandlerMixin,
    PlacementModeMixin,
    OverlayAlignModeMixin,
    QGraphicsView,
):
    hotlink_clicked = Signal(object)
    page_geometry_ready = Signal()
    page_fully_loaded = Signal()
    page_cleared = Signal()
    zoom_changed = Signal(float)
    assign_to_area_requested = Signal(list)
    reassign_condition_requested = Signal(list, str)
    set_negative_requested = Signal(list, bool)
    set_curved_requested = Signal(list, bool)
    page_view_state_changed = Signal(str, float, float, float)
    positions_flushed = Signal(list, list)
    annotation_text_properties_flushed = Signal(list)
    annotation_styles_flushed = Signal(list)
    condition_text_properties_flushed = Signal(list)
    text_annotation_edit_mode_changed = Signal(bool)
    rotations_flushed = Signal(list)
    group_rotation_flushed = Signal(list, list, list)
    takeoff_created = Signal(str, list, str)
    annotation_created = Signal(str, list, str)
    text_annotation_created = Signal(list, str, dict)
    named_view_created = Signal(list, str, dict)
    hotlink_placement_requested = Signal(list, str)
    hole_created = Signal(str, list, str, str)
    elements_deleted = Signal(list)
    takeoff_selection_changed = Signal(list)
    page_selection_reset = Signal()
    takeoff_selection_command_applied = Signal(list)
    plan_item_selection_changed = Signal(list)
    geometry_edit_lease_requested = Signal(list)
    cursor_mode_change_requested = Signal(str)
    overlay_placement_changed = Signal(str)
    _newer_local_edit_uids: frozenset[str] = frozenset()
    _stored_items: Mapping[tuple[str, ...], Takeoff | BidAnnotation] = MappingProxyType(
        {}
    )
    undo_requested = Signal()
    redo_requested = Signal()
    copy_requested = Signal(list)
    area_placement_in_progress = Signal(bool)
    backout_mode_changed = Signal(bool)
    place_exited = Signal()
    paste_requested = Signal()
    clipboard_changed = Signal()
    paste_backouts_placed = Signal(list, object)
    _preserved_view_state: tuple[float, float, float] | None = None
    _pending_load_view_state: tuple[float, float, float] | None = None
    _owns_page_view_state: bool = True
    MIN_ZOOM = 0.05
    MAX_ZOOM = 16.0
    ZOOM_FACTOR = 1.15
    _FRAME_ACTIVATE_RATIO: float = 1.1
    _render_loading_bar: PageRenderLoadingBar | None = None
    _missing_file_bar: PageMissingFileBar | None = None
    _current_page_loading_token: str | None = None
    _visible_frame_loading_token: str | None = None

    def __init__(
        self,
        color_service: IColorService,
        rendering_service: IPageRenderingService,
        load_coordinator: IPageLoadStrategyService,
        takeoff_renderer: ITakeoffRenderer,
        annotation_renderer: IAnnotationItemRenderer,
        linear_geometry: ILinearGeometry,
        prefetch_coordinator: PageRenderPrefetchCoordinator | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self._is_cleaning_up = False
        self._scene = PlanGraphicsScene(self)
        self.setScene(self._scene)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._load_coordinator = load_coordinator
        self._color_service = color_service
        self._linear_geom = linear_geometry
        self._scene_builder = SceneBuilder(
            takeoff_renderer,
            annotation_renderer,
        )
        self._rendering_service = rendering_service
        self._prefetch_coordinator = prefetch_coordinator
        self._current_render_requests: list[str] = []
        self._pending_page_data: dict | None = None
        self._defer_page_visual_reveal: bool = False
        self._deferred_page_visual_result: tuple[str, dict, object] | None = None
        self._render_loading_bar = PageRenderLoadingBar(self)
        self._missing_file_bar = PageMissingFileBar(self)
        self.viewport().installEventFilter(self)
        self._init_render_state()
        self._init_overlay_move_and_rotation_state()
        self._init_selection_and_snap_state()
        self._init_drag_and_place_state()
        self._init_pdf_text_and_inline_edit_state()
        view_ref = weakref.ref(self)

        def release_inline_edit_on_destroy() -> None:
            view = view_ref()
            if view is not None:
                view._inline_text_lifetime_item = None
                view._editing_text_document = None
                view._set_inline_text_edit_target()
                view._editing_text_original = ""

        self.destroyed.connect(release_inline_edit_on_destroy)
        self._text_annotation_inline_edit_enabled: bool = True
        self._text_annotation_inline_edit_allowed_fn = None
        self._annotation_placement_allowed_fn = None
        self._text_toolbar_focus: QWidget | None = None
        self._condition_text_toolbar = self._build_condition_text_toolbar()
        self._condition_text_toolbar.hide()
        self._scene.focusItemChanged.connect(self._on_scene_focus_item_changed)
        self.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        self.setViewportUpdateMode(
            QGraphicsView.ViewportUpdateMode.MinimalViewportUpdate
        )
        self.setDragMode(QGraphicsView.DragMode.NoDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self._set_palette_background()
        self._position_viewport_overlay_bars()
        self.zoom_changed.connect(self._update_overlay_move_handle_position)
        self.undo_requested.connect(self._flush_dirty_positions)
        self.redo_requested.connect(self._flush_dirty_positions)

    def _init_render_state(self) -> None:
        self._current_page_loading_token: str | None = None
        self._visible_frame_loading_token: str | None = None
        self._background_item: ImageBackgroundItem | None = None
        self._overlay_items: list[QGraphicsPixmapItem] = []
        self._zoom_debouncer = ZoomDebouncer(parent=self)
        self._zoom_debouncer.zoom_settled.connect(self._update_tile_coverage)
        self._scene_scale: float = INTERACTIVE_PDF_RENDER_SCALE
        self._can_zoom_rerender: bool = False
        self._is_composite_mode: bool = False
        self._loaded_visual_kind: str | None = None
        self._pdf_width_pts: float = 0.0
        self._pdf_height_pts: float = 0.0
        self._overlay_pdf_width_pts: float = 0.0
        self._overlay_pdf_height_pts: float = 0.0
        self._visible_frame_item: TileGraphicsItem | None = None
        self._visible_frame_request_id: str | None = None
        self._visible_frame_key: tuple | None = None
        self._visible_frame_metadata: dict | None = None
        self._pending_visible_frame_metadata: dict | None = None
        self._visible_frame_kind: str | None = None
        self._visible_frame_scale: float = 0.0
        self._base_raster_scale: float = 0.0
        self._base_raster_request_id: str | None = None
        self._base_raster_request_scale: float = 0.0
        self._base_correction_request_generation_id: int = 0
        self._page_render_generation_id: int = 0
        self._white_canvas_item: QGraphicsRectItem | None = None
        self._takeoff_items: list = []
        self._hotlink_items: list[tuple[QGraphicsItem, HotlinkDto]] = []
        self._current_bid_ref: BidRef | None = None
        self._current_bid_page_uid: str | None = None
        self._current_page: Page | None = None
        self._current_render_identity: dict | None = None
        self._current_load_token: str = ""
        self._current_rotation: int = 0
        self._current_flip_x: bool = False
        self._current_flip_y: bool = False
        self._panning = False
        self._last_pan_point = None
        self._pan_view_changed = False
        self._cursor_mode: str = CURSOR_MODE_SELECT
        self._right_pan_active: bool = False
        self._right_pan_press_pos: QtCore.QPoint | None = None
        self._right_pan_press_timer = QtCore.QElapsedTimer()
        self._right_pan_dragged: bool = False
        self._suppress_next_context_menu: bool = False
        self._point_annotation_release_pending: bool = False
        self._ctrl_held: bool = False
        self._persistent_cursor_mode: str = CURSOR_MODE_SELECT
        self._pre_zoom_persistent_mode: str | None = None
        self._pre_pan_persistent_mode: str | None = None
        self._zoom_cursor: QCursor = QCursor(Qt.CursorShape.CrossCursor)
        self._rotate_cursor: QCursor = QCursor(Qt.CursorShape.CrossCursor)
        self._move_overlay_cursor: QCursor = QCursor(Qt.CursorShape.SizeAllCursor)

    def _init_overlay_move_and_rotation_state(self) -> None:
        self._overlay_rect_save_handler: (
            Callable[[tuple[float, float, float, float]], bool] | None
        ) = None
        self._overlay_move_handle_item: QGraphicsPixmapItem | None = None
        self._overlay_move_original_rect: tuple[float, float, float, float] | None = (
            None
        )
        self._overlay_move_preview_rect: tuple[float, float, float, float] | None = None
        self._overlay_move_anchor_scene: QtCore.QPointF | None = None
        self._overlay_move_drag_start_rect: tuple[float, float, float, float] | None = (
            None
        )
        self._overlay_move_dragging: bool = False
        self._overlay_move_preview_base_item: ImageBackgroundItem | None = None
        self._overlay_move_preview_overlay_item: QGraphicsPixmapItem | None = None
        self._overlay_move_preview_base_request_id: str | None = None
        self._overlay_move_preview_overlay_request_id: str | None = None
        self._overlay_move_preview_generation_id: int = 0
        self._overlay_move_hidden_visual_visibility: dict[QGraphicsItem, bool] = {}
        self._overlay_move_normal_visuals_hidden: bool = False
        self._init_overlay_align_state()
        self._rotate_handle_item: QGraphicsPixmapItem | None = None
        self._rotate_line_item: QGraphicsLineItem | None = None
        self._rotate_line_outline_item: QGraphicsLineItem | None = None
        self._rotate_handle_uid: str | None = None
        self._rotate_center_scene: QtCore.QPointF = QtCore.QPointF()
        self._rotate_handle_radius: float = 0.0
        self._rotate_handle_start_angle_deg: float = -90.0
        self._rotation_drag_uid: str | None = None
        self._rotation_drag_active: bool = False
        self._rotation_drag_last_angle: float = 0.0
        self._rotation_drag_accumulated_deg: float = 0.0
        self._rotation_drag_snapped_deg: float = 0.0
        self._rotation_drag_preview_items: list = []
        self._rotation_drag_text_previews: list[TextTurnPreview] = []
        self._rotation_drag_handle_origins: list = []
        self._rotation_drag_orig_positions: dict[str, list[float]] = {}
        self._rotation_drag_orig_rotations: dict[str, float] = {}
        self._rotate_ost_center: tuple[float, float] = (0.0, 0.0)
        self._dirty_rotations: dict[str, float] = {}
        self._rotation_before_edit: dict[str, float] = {}

    def _init_selection_and_snap_state(self) -> None:
        self._rubber_band: QRubberBand | None = None
        self._rubber_band_origin = None
        self._load_initial_view_mode: str = "fit"
        self._last_visible_viewport_size: QtCore.QSize = QtCore.QSize()
        self._default_auto_zoom_level: int = 0
        self._load_geometry_ready: bool = False
        self._load_view_applied: bool = False
        self._load_user_view_changed: bool = False
        self._load_start_view_shown: bool = False
        self._load_waiting_for_visibility: bool = False
        self._load_geometry_notified: bool = False
        self._applying_pending_visible_view_state: bool = False
        self._saved_scroll_state: tuple[int, int] | None = None
        self._zoom_press_ctrl: bool = False
        self._selection_enabled: bool = False
        self._editing_enabled: bool = False
        self._annotation_only_selection: bool = False
        self._paste_allowed_fn = None
        self._selected_uids: set[str] = set()
        self._pending_mutation_uids: set[str] = set()
        self._geometry_edit_lease_required = False
        self._geometry_edit_lease_uids: set[str] = set()
        self._inline_edit_waiting_for_lease: tuple[str, str] | None = None
        self._transform_waiting_for_lease: (
            tuple[frozenset[str], str, float, bool] | None
        ) = None
        self._selection_items: list = []
        self._handle_infos: list[HandleInfo] = []
        self._current_takeoffs: dict[str, Takeoff] = {}
        self._current_conditions: dict[str, Condition] = {}
        self._current_color_map: dict[str, str] = {}
        self._current_page_area_selections: dict[str, str | None] | None = None
        self._inactive_object_color: str = Config.DEFAULT_INACTIVE_OBJECT_COLOR
        self._current_annotations: dict[str, BidAnnotation] = {}
        self._stored_items_timer = QtCore.QTimer(self)
        self._stored_items_timer.setSingleShot(True)
        self._stored_items_timer.setInterval(_STORED_ITEMS_RETRY_MS)
        self._stored_items_timer.timeout.connect(self._show_stored_items)
        self._uid_to_items: dict[str, list] = {}
        self._hidden_layer_uids: set[str] = set()
        self._select_band_origin: QtCore.QPointF | None = None
        self._select_band_active: bool = False
        self._select_band_dragged: bool = False
        self._roping_selection_method: str = Config.DEFAULT_ROPING_SELECTION_METHOD
        self._disable_high_resolution_images: bool = False
        self._intelligent_paste_enabled: bool = True
        self._selection_revision = 0
        self._tool_revision = 0
        self._tool_state = (CURSOR_MODE_SELECT, None, None)
        self._use_full_window_crosshairs: bool = False
        self._crosshair_color: str = "#00ff00"
        self._crosshair_line_thickness: int = 1
        self._mouse_unpressed_snap_angle: int = 15
        self._mouse_pressed_snap_angle: int = 0
        self._snap_to_grid_enabled: bool = True
        self._snap_to_grid_threshold_px: int = Config.DEFAULT_SNAP_THRESHOLD_PX
        self._snap_to_pdf_lines_enabled: bool = True
        self._snap_to_pdf_lines_threshold_px: int = Config.DEFAULT_SNAP_THRESHOLD_PX
        self._snap_to_takeoffs_enabled: bool = True
        self._snap_to_takeoffs_threshold_px: int = Config.DEFAULT_SNAP_THRESHOLD_PX
        self._snap_to_right_angle_enabled: bool = False
        self._snap_to_right_angle_threshold_px: int = Config.DEFAULT_SNAP_THRESHOLD_PX

    def _init_drag_and_place_state(self) -> None:
        self._intelligent_paste_pending_uids: list[str] = []
        self._intelligent_paste_pending_source_anchor_ost: (
            tuple[float, float] | None
        ) = None
        self._intelligent_paste_pending_pasted_anchor_ost: (
            tuple[float, float] | None
        ) = None
        self._intelligent_paste_active: bool = False
        self._intelligent_paste_source_anchor_ost: tuple[float, float] | None = None
        self._intelligent_paste_anchor_start_ost: tuple[float, float] | None = None
        self._intelligent_paste_drag_positions_start_ost: dict[str, list[float]] = {}
        self._intelligent_paste_guided_ost_axes: tuple[bool, bool] = (False, False)
        self._intelligent_paste_guide_items: list[QGraphicsItem] = []
        self._advanced_mouse_controls_enabled: bool = True
        self._press_changed_selection: bool = False
        self._selection_before_press: set[str] = set()
        self._snap_increments: float = 0.0
        self._dirty_positions: dict[str, list[float]] = {}
        self._dirty_ann_positions: dict[str, tuple[str, list[float]]] = {}
        self._refreshing_overlays: bool = False
        self._position_before_edit: dict[str, list[float]] = {}
        self._keyboard_move_dirty: bool = False
        self._ann_db_uid_map: dict[str, str] = {}
        self._drag_plan_item_uid: str | None = None
        self._drag_handle_index: int = -2
        self._drag_handle_corner_count: int = 0
        self._drag_orig_position: list[float] = []
        self._drag_item_orig_positions: dict[int, QtCore.QPointF] = {}
        self._drag_item_orig_paths: dict[int, QPainterPath | QtCore.QRectF] = {}
        self._drag_item_orig_text_states: dict[int, tuple] = {}
        self._drag_uid_orig_items: dict[str, list] = {}
        self._drag_multi_orig_positions: dict[str, list[float]] = {}
        self._drag_last_valid_new_pos: list[float] = []
        self._drag_model_orig_position: list[float] | None = None
        self._drag_position_before_edit_existed: bool = False
        self._last_mouse_vp_pos: QtCore.QPoint | None = None
        self._place_session_uid: str | None = None
        self._place_all_condition_uids: list[str] = []
        self._place_points: list[tuple[float, float]] = []
        self._annotation_place_type: str | None = None
        self._annotation_place_points: list[tuple[float, float]] = []
        self._annotation_place_dragging: bool = False
        self._annotation_area_rect_dragging: bool = False
        self._draft_text_annotation_uid: str | None = None
        self._draft_named_view_uid: str | None = None
        self._named_view_name_validator: Callable[[str, str | None], bool] | None = None
        self._place_preview_items: list[QGraphicsItem] = []

    def _init_pdf_text_and_inline_edit_state(self) -> None:
        self._takeoff_snap_index = None
        self._pdf_snap_index = None
        self._takeoff_snap_index_dirty: bool = True
        self._pdf_snap_index_dirty: bool = True
        self._pdf_snap_index_key = None
        self._pdf_snap_index_complete: bool = False
        self._pdf_snap_request_key = None
        self._pdf_snap_request_id: str | None = None
        self._pdf_text_runs: list[PdfTextRun] = []
        self._pdf_text_cache_key = None
        self._pdf_text_request_id: str | None = None
        self._pdf_text_request_source = None
        self._pdf_text_highlight_items: list[QGraphicsRectItem] = []
        self._ai_preview_items: list[QGraphicsPathItem] = []
        self._selected_pdf_text_selection: PdfTextSelection | None = None
        self._pdf_text_drag_anchor: tuple[int, int] | None = None
        self._pdf_text_drag_focus: tuple[int, int] | None = None
        self._backout_parent_uid: str | None = None
        self._backout_active_uid: str | None = None
        self._backout_mode_active: bool = False
        self._backout_orig_parent_path = None
        self._backout_last_valid_ost: tuple[float, float] | None = None
        self._area_in_progress: bool = False
        self._place_linear_dragging: bool = False
        self._place_area_rect_dragging: bool = False
        self._place_flashing: bool = False
        self._paste_backout_active: bool = False
        self._paste_backout_sources: list[dict] = []
        self._paste_backout_source_bid_uid: str | None = None
        self._paste_backout_group_centroid: tuple[float, float] = (0.0, 0.0)
        self._paste_backout_preview_items: list[QGraphicsItem] = []
        self._context_menu_command_trigger = None
        self._context_menu_action_state = None
        self._selected_text_item: QGraphicsTextItem | None = None
        self._selected_text_annotation_uid: str | None = None
        self._selected_text_model_font_size: int | None = None
        self._selected_text_annotation_font_scale: float = 1.0
        self._editing_text_annotation_uid: str | None = None
        self._editing_named_view_uid: str | None = None
        self._editing_named_view_item: QGraphicsTextItem | None = None
        self._editing_text_document = None
        self._inline_text_lifetime_item: QGraphicsTextItem | None = None
        self._editing_text_original: str = ""
        self._finishing_text_annotation_edit: bool = False
        self._finishing_named_view_rename: bool = False

    def _build_condition_text_toolbar(self) -> QFrame:
        toolbar = QFrame(self)
        toolbar.setFrameShape(QFrame.Shape.StyledPanel)
        layout = QHBoxLayout(toolbar)
        layout.setContentsMargins(4, 2, 4, 2)
        layout.setSpacing(3)
        self._condition_text_font_combo = QFontComboBox(toolbar)
        self._condition_text_font_combo.currentFontChanged.connect(
            self._apply_condition_text_format_from_signal
        )
        layout.addWidget(self._condition_text_font_combo)
        self._condition_text_size_combo = QComboBox(toolbar)
        for size in TEXT_FONT_SIZES:
            self._condition_text_size_combo.addItem(str(size), size)
        self._condition_text_size_combo.setCurrentText("9")
        self._condition_text_size_combo.currentIndexChanged.connect(
            self._apply_condition_text_format_from_signal
        )
        layout.addWidget(self._condition_text_size_combo)
        self._condition_text_color_btn = QPushButton(toolbar)
        self._condition_text_color_btn.setFixedSize(
            _TEXT_TOOL_BUTTON_SIZE, _TEXT_TOOL_BUTTON_SIZE
        )
        self._condition_text_color_btn.setToolTip(PLAN_VIEW_VIEW_TOOLTIP_TEXT_COLOR)
        self._update_condition_text_color_swatch(QColor("#000000"))
        self._condition_text_color_btn.clicked.connect(self._pick_condition_text_color)
        layout.addWidget(self._condition_text_color_btn)
        self._condition_text_bold_btn = self._make_text_toggle_button(
            toolbar, _TEXT_TOOL_BOLD_ICON, PLAN_VIEW_VIEW_TOOLTIP_BOLD
        )
        self._condition_text_italic_btn = self._make_text_toggle_button(
            toolbar, _TEXT_TOOL_ITALIC_ICON, PLAN_VIEW_VIEW_TOOLTIP_ITALIC
        )
        self._condition_text_underline_btn = self._make_text_toggle_button(
            toolbar, _TEXT_TOOL_UNDERLINE_ICON, PLAN_VIEW_VIEW_TOOLTIP_UNDERLINE
        )
        for button in (
            self._condition_text_bold_btn,
            self._condition_text_italic_btn,
            self._condition_text_underline_btn,
        ):
            layout.addWidget(button)
        self._condition_text_align_left_btn = self._make_text_align_button(
            toolbar,
            _TEXT_TOOL_ALIGN_LEFT_ICON,
            PLAN_VIEW_VIEW_TOOLTIP_ALIGN_LEFT,
            Qt.AlignmentFlag.AlignLeft,
        )
        self._condition_text_align_center_btn = self._make_text_align_button(
            toolbar,
            _TEXT_TOOL_ALIGN_CENTER_ICON,
            PLAN_VIEW_VIEW_TOOLTIP_ALIGN_CENTER,
            Qt.AlignmentFlag.AlignHCenter,
        )
        self._condition_text_align_right_btn = self._make_text_align_button(
            toolbar,
            _TEXT_TOOL_ALIGN_RIGHT_ICON,
            PLAN_VIEW_VIEW_TOOLTIP_ALIGN_RIGHT,
            Qt.AlignmentFlag.AlignRight,
        )
        for button in (
            self._condition_text_align_left_btn,
            self._condition_text_align_center_btn,
            self._condition_text_align_right_btn,
        ):
            layout.addWidget(button)
        toolbar.adjustSize()
        toolbar.move(8, 8)
        return toolbar

    def _make_text_button(
        self, parent: QFrame, icon_id: IconId, tooltip: str
    ) -> QPushButton:
        button = QPushButton(parent)
        button.setCheckable(True)
        button.setFixedSize(_TEXT_TOOL_BUTTON_SIZE, _TEXT_TOOL_BUTTON_SIZE)
        button.setIconSize(QtCore.QSize(_TEXT_TOOL_ICON_SIZE, _TEXT_TOOL_ICON_SIZE))
        button.setToolTip(tooltip)
        IconManager.apply(button, icon_id)
        return button

    def _make_text_toggle_button(
        self, parent: QFrame, icon_id: IconId, tooltip: str
    ) -> QPushButton:
        button = self._make_text_button(parent, icon_id, tooltip)
        button.toggled.connect(self._apply_condition_text_format_from_signal)
        return button

    def _make_text_align_button(
        self,
        parent: QFrame,
        icon_id: IconId,
        tooltip: str,
        alignment: Qt.AlignmentFlag,
    ) -> QPushButton:
        button = self._make_text_button(parent, icon_id, tooltip)
        button.clicked.connect(
            lambda _checked=False, align=alignment: self._set_condition_text_alignment(
                align
            )
        )
        return button

    def _position_condition_text_toolbar(self) -> None:
        toolbar = self._condition_text_toolbar
        if toolbar is not None:
            toolbar.move(8, 8)

    def _position_viewport_overlay_bar(self, bar) -> None:
        if bar is None:
            return
        viewport = self.viewport()
        viewport_rect = viewport.geometry()
        bar.setGeometry(
            viewport_rect.x(),
            viewport_rect.y(),
            viewport_rect.width(),
            bar.height(),
        )
        bar.raise_()

    def _position_viewport_overlay_bars(self) -> None:
        self._position_viewport_overlay_bar(self._missing_file_bar)
        self._position_viewport_overlay_bar(self._render_loading_bar)

    def _clear_missing_page_file_status(self) -> None:
        bar = self._missing_file_bar
        if bar is not None:
            bar.clear()

    def _show_missing_page_file_status(self, message: str, tooltip: str = "") -> None:
        if self._current_page_loading_token is not None:
            return
        bar = self._missing_file_bar
        if bar is not None:
            bar.show_message(message, tooltip)
        self._position_viewport_overlay_bars()

    def _page_render_failure_paths(self, data: dict, render_type: str) -> list[str]:
        page = data.get("page")
        if not isinstance(page, Page):
            return []
        if render_type == VISUAL_KIND_PAGE:
            return [page.image_path or ""]
        if render_type == VISUAL_KIND_OVERLAY:
            return [page.overlay_image_path or ""]
        if render_type == VISUAL_KIND_COMPOSITE:
            return [page.image_path or "", page.overlay_image_path or ""]
        return []

    def _missing_page_file_status_text(
        self, data: dict, render_type: str, error: object
    ) -> tuple[str, str]:
        paths = [
            path for path in self._page_render_failure_paths(data, render_type) if path
        ]
        if render_type == VISUAL_KIND_OVERLAY:
            texts = _OVERLAY_IMAGE_TEXTS
        elif render_type == VISUAL_KIND_COMPOSITE:
            texts = _PAGE_IMAGE_OR_OVERLAY_TEXTS
        else:
            texts = _PAGE_IMAGE_TEXTS
        filename = os.path.basename(paths[0]) if len(paths) == 1 else ""
        reason = next(
            (known for known in map(known_inaccessible_reason, paths) if known), ""
        )
        if reason:
            message = (
                texts.cannot_be_accessed_file if filename else texts.cannot_be_accessed
            ).format(filename=filename)
            tooltip_lines = [message, reason]
        else:
            message = (texts.not_found_file if filename else texts.not_found).format(
                filename=filename
            )
            tooltip_lines = [message]
        if paths:
            tooltip_lines.extend(paths)
        return message, "\n".join(tooltip_lines)

    def _start_current_page_render_loading(self) -> str:
        token = uuid.uuid4().hex
        self._current_page_loading_token = token
        bar = self._render_loading_bar
        if bar is not None:
            bar.start(token)
        self._position_viewport_overlay_bars()
        return token

    def _complete_current_page_render_loading(self) -> None:
        token = self._current_page_loading_token
        if token is None:
            return
        self._current_page_loading_token = None
        bar = self._render_loading_bar
        if bar is not None:
            bar.complete(token)

    def _reset_current_page_render_loading(self) -> None:
        token = self._current_page_loading_token
        self._current_page_loading_token = None
        bar = self._render_loading_bar
        if token is not None and bar is not None:
            bar.reset(token)

    def _start_visible_frame_render_loading(self) -> str:
        token = uuid.uuid4().hex
        self._visible_frame_loading_token = token
        bar = self._render_loading_bar
        if bar is not None:
            bar.start(token)
        self._position_viewport_overlay_bars()
        return token

    def _complete_visible_frame_render_loading(self, token: str | None) -> None:
        if token is None:
            return
        if self._visible_frame_loading_token == token:
            self._visible_frame_loading_token = None
        bar = self._render_loading_bar
        if bar is not None:
            bar.complete(token)

    def _reset_visible_frame_render_loading(self) -> None:
        token = self._visible_frame_loading_token
        self._visible_frame_loading_token = None
        bar = self._render_loading_bar
        if token is not None and bar is not None:
            bar.reset(token)

    def _reset_render_loading(self) -> None:
        self._current_page_loading_token = None
        self._visible_frame_loading_token = None
        bar = self._render_loading_bar
        if bar is not None:
            bar.reset()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._remember_viewport_size()
        self._position_condition_text_toolbar()
        self._position_viewport_overlay_bars()
        self._update_overlay_move_handle_position()

    def scrollContentsBy(self, dx: int, dy: int) -> None:
        super().scrollContentsBy(dx, dy)
        if dx or dy:
            self._update_overlay_move_handle_position()

    def eventFilter(self, watched, event):
        if watched is self.viewport() and event.type() in (
            QtCore.QEvent.Type.Move,
            QtCore.QEvent.Type.Resize,
            QtCore.QEvent.Type.Show,
        ):
            self._position_viewport_overlay_bars()
            self._update_overlay_move_handle_position()
        return super().eventFilter(watched, event)

    def _condition_text_label_at(
        self, viewport_pos: QtCore.QPoint
    ) -> QGraphicsTextItem | None:
        item = self.itemAt(viewport_pos)
        if isinstance(item, QGraphicsTextItem) and item.data(2) == "condition_label":
            return item
        return None

    def _dimension_text_label_at(
        self, viewport_pos: QtCore.QPoint
    ) -> QGraphicsTextItem | None:
        item = self.itemAt(viewport_pos)
        if self._is_dimension_text_label_item(item):
            return item
        return None

    def _is_dimension_text_label_item(self, item) -> bool:
        return (
            isinstance(item, QGraphicsTextItem)
            and item.data(2) == DIMENSION_LABEL_ITEM_KIND
        )

    def _named_view_label_at(
        self, viewport_pos: QtCore.QPoint
    ) -> QGraphicsTextItem | None:
        item = self.itemAt(viewport_pos)
        if (
            isinstance(item, QGraphicsTextItem)
            and item.data(2) == NAMED_VIEW_LABEL_ITEM_KIND
        ):
            return item
        return None

    def _select_condition_text_label(self, item: QGraphicsTextItem) -> None:
        self._finish_active_inline_text_edit(commit=True)
        self._show_text_toolbar_for_item(item, annotation_uid=None)

    def _select_dimension_text_label(self, item: QGraphicsTextItem) -> bool:
        uid = item.data(0)
        if uid is None:
            return False
        ann = self._current_annotations.get(str(uid))
        if ann is None or not ann.is_dimension:
            return False
        self._finish_active_inline_text_edit(commit=True)
        self._show_text_toolbar_for_item(item, annotation_uid=str(uid))
        return True

    def _show_text_toolbar_for_item(
        self, item: QGraphicsTextItem, annotation_uid: str | None
    ) -> None:
        if (
            self._selected_text_item is not None
            and self._selected_text_item is not item
        ):
            self._selected_text_item.setSelected(False)
        self._selected_text_item = item
        self._selected_text_annotation_uid = annotation_uid
        self._selected_text_model_font_size = self._model_font_size_for_text_item(
            item, annotation_uid
        )
        self._selected_text_annotation_font_scale = (
            self._rendered_to_model_font_scale(
                item, self._selected_text_model_font_size
            )
            if annotation_uid is not None
            else 1.0
        )
        item.setSelected(
            annotation_uid is None or self._is_dimension_text_label_item(item)
        )
        self._sync_condition_text_controls(item)
        self._sync_text_toolbar_input()
        self.request_edit_lease()
        self._project_edit_lease()

    def _clear_text_selection(self) -> None:
        self._finish_active_inline_text_edit(commit=True)
        self._clear_text_toolbar_target()

    def _clear_text_toolbar_target(self) -> None:
        owner = self._text_toolbar_lease_uid()
        if self._selected_text_item is not None:
            self._selected_text_item.setSelected(False)
        self._selected_text_item = None
        self._selected_text_annotation_uid = None
        self._selected_text_model_font_size = None
        self._selected_text_annotation_font_scale = 1.0
        self._condition_text_toolbar.hide()
        if owner is not None and owner not in self._selected_uids:
            self.request_edit_lease()

    def _text_toolbar_lease_uid(self) -> str | None:
        item = self._selected_text_item
        if item is None:
            return None
        uid = self._selected_text_annotation_uid
        if uid is None:
            owner = item.data(0)
            return None if owner is None else str(owner)
        return uid

    def _text_toolbar_takeoff_is_saving(self) -> bool:
        return (
            self._selected_text_annotation_uid is None
            and self._text_toolbar_lease_uid() in self._pending_mutation_uids
        )

    def _sync_text_toolbar_input(self) -> None:
        toolbar = self._condition_text_toolbar
        if toolbar is None:
            return
        accepts_input = not self._text_toolbar_takeoff_is_saving()
        if accepts_input == toolbar.isEnabledTo(self):
            return
        focused = QApplication.focusWidget()
        if not accepts_input and self._text_toolbar_contains_widget(focused):
            self._text_toolbar_focus = focused
        toolbar.setEnabled(accepts_input)
        if accepts_input:
            if self._selected_text_item is not None:
                self._sync_condition_text_controls(self._selected_text_item)
                if focused is None and self._text_toolbar_focus is not None:
                    self._text_toolbar_focus.setFocus()
            self._text_toolbar_focus = None

    def _is_draft_uid(self, uid: str) -> bool:
        return self._is_text_annotation_draft_uid(uid) or self._is_named_view_draft_uid(
            uid
        )

    def _holds_edit_lease(self, uid: str | None) -> bool:
        return (
            uid is None
            or not self._geometry_edit_lease_required
            or uid in self._geometry_edit_lease_uids
            or self._is_draft_uid(uid)
        )

    def edit_lease_uids(self) -> set[str]:
        uids = {str(uid) for uid in self._selected_uids if uid}
        owner = self._text_toolbar_lease_uid()
        if owner is not None:
            uids.add(owner)
        return {uid for uid in uids if not self._is_draft_uid(uid)}

    def request_edit_lease(self) -> None:
        self.geometry_edit_lease_requested.emit(sorted(self.edit_lease_uids()))

    def refuse_edit_lease(self, uids: Collection[str]) -> None:
        refused = {str(uid) for uid in uids if uid}
        self._inline_edit_waiting_for_lease = None
        if self._text_toolbar_lease_uid() in refused:
            self._finish_active_inline_text_edit(commit=False)
            self._clear_text_toolbar_target()
        remaining = self._selected_uids - refused
        if remaining != self._selected_uids:
            self._flush_dirty_positions()
            self._selected_uids = remaining
            self._on_selection_changed()
            self.update_selection_visuals()

    def _project_edit_lease(self) -> None:
        waiting = self._inline_edit_waiting_for_lease
        if waiting is not None and self._holds_edit_lease(waiting[1]):
            self._inline_edit_waiting_for_lease = None
            if waiting[1] in self._selected_uids:
                if waiting[0] == "text":
                    self._begin_text_annotation_edit(waiting[1])
                else:
                    self._begin_named_view_rename(waiting[1])
        editing = self._editing_text_annotation_uid or self._editing_named_view_uid
        if editing is not None and not self._holds_edit_lease(editing):
            self._finish_active_inline_text_edit(commit=False)
        if self._selected_text_item is None:
            return
        if self._holds_edit_lease(self._text_toolbar_lease_uid()):
            if self._condition_text_toolbar.isHidden():
                self._sync_condition_text_controls(self._selected_text_item)
                self._condition_text_toolbar.show()
                self._condition_text_toolbar.raise_()
        else:
            self._condition_text_toolbar.hide()

    def _clear_deleted_text_toolbar_target(self, uids: Collection[str]) -> None:
        item = self._selected_text_item
        if item is None:
            return
        target_uid = self._selected_text_annotation_uid
        if target_uid is None and item.data(2) == "condition_label":
            item_uid = item.data(0)
            target_uid = str(item_uid) if item_uid is not None else None
        if target_uid is not None and target_uid in uids:
            self._clear_text_selection()

    def _set_condition_text_control_signals_blocked(self, blocked: bool) -> None:
        for widget in (
            self._condition_text_font_combo,
            self._condition_text_size_combo,
            self._condition_text_bold_btn,
            self._condition_text_italic_btn,
            self._condition_text_underline_btn,
            self._condition_text_align_left_btn,
            self._condition_text_align_center_btn,
            self._condition_text_align_right_btn,
        ):
            widget.blockSignals(blocked)

    def _sync_condition_text_controls(self, item: QGraphicsTextItem) -> None:
        font = item.font()
        self._set_condition_text_control_signals_blocked(True)
        self._condition_text_font_combo.setCurrentFont(font)
        point_size = self._selected_text_model_font_size
        if point_size is None:
            point_size = max(font.pointSize(), 1)
        if self._condition_text_size_combo.findData(point_size) < 0:
            self._condition_text_size_combo.addItem(str(point_size), point_size)
        self._condition_text_size_combo.setCurrentText(str(point_size))
        self._condition_text_bold_btn.setChecked(font.bold())
        self._condition_text_italic_btn.setChecked(font.italic())
        self._condition_text_underline_btn.setChecked(font.underline())
        alignment = item.document().defaultTextOption().alignment()
        self._sync_condition_text_alignment_buttons(alignment)
        self._set_condition_text_alignment_buttons_enabled(
            self._selected_text_target_allows_alignment()
        )
        self._update_condition_text_color_swatch(item.defaultTextColor())
        self._set_condition_text_control_signals_blocked(False)

    def _selected_text_target_allows_alignment(self) -> bool:
        uid = self._selected_text_annotation_uid
        if uid is None:
            return False
        ann = self._current_annotations.get(uid)
        return bool(ann is not None and ann.is_text)

    def _set_condition_text_alignment_buttons_enabled(self, enabled: bool) -> None:
        for button in (
            self._condition_text_align_left_btn,
            self._condition_text_align_center_btn,
            self._condition_text_align_right_btn,
        ):
            button.setEnabled(enabled)

    def _sync_condition_text_alignment_buttons(
        self, alignment: Qt.AlignmentFlag
    ) -> None:
        centered = bool(alignment & Qt.AlignmentFlag.AlignHCenter)
        right = bool(alignment & Qt.AlignmentFlag.AlignRight)
        self._condition_text_align_left_btn.setChecked(not centered and not right)
        self._condition_text_align_center_btn.setChecked(centered)
        self._condition_text_align_right_btn.setChecked(right)

    def _update_condition_text_color_swatch(self, color: QColor) -> None:
        self._condition_text_color_btn.setIcon(
            QIcon(rounded_color_swatch(color, _TEXT_TOOL_COLOR_SWATCH_SIZE))
        )
        self._condition_text_color_btn.setIconSize(
            QtCore.QSize(_TEXT_TOOL_COLOR_SWATCH_SIZE, _TEXT_TOOL_COLOR_SWATCH_SIZE)
        )
        self._condition_text_color_btn.setToolTip(
            PLAN_VIEW_VIEW_TOOLTIP_TEXT_COLOR_NAME.format(name=color.name())
        )

    def _active_text_toolbar_item(self) -> QGraphicsTextItem | None:
        item = self._selected_text_item
        if item is None:
            return None
        if self._is_valid_text_toolbar_target(item):
            return item
        self._clear_text_toolbar_target()
        return None

    def _is_valid_text_toolbar_target(self, item: QGraphicsTextItem) -> bool:
        uid = self._selected_text_annotation_uid
        if uid is None:
            return item.data(2) == "condition_label"
        if item.scene() is not self._scene:
            return False
        ann = self._current_annotations.get(uid)
        if ann is None:
            return False
        if ann.is_text:
            return self._text_annotation_item(uid) is item
        if ann.is_dimension:
            return bool(self._is_dimension_text_label_item(item))
        return False

    def _apply_condition_text_format(self) -> None:
        item = self._active_text_toolbar_item()
        if item is None or self._text_toolbar_takeoff_is_saving():
            return
        uid = self._selected_text_annotation_uid
        model_size = int(self._condition_text_size_combo.currentData() or 9)
        self._selected_text_model_font_size = model_size
        font = QFont(self._condition_text_font_combo.currentFont())
        rendered_size = max(
            1, round(model_size * self._selected_text_annotation_font_scale)
        )
        font.setPointSize(rendered_size)
        font.setBold(self._condition_text_bold_btn.isChecked())
        font.setItalic(self._condition_text_italic_btn.isChecked())
        font.setUnderline(self._condition_text_underline_btn.isChecked())
        item.setFont(font)
        if uid is None:
            self._refresh_condition_text_label_layout(item)
        self._persist_selected_text_annotation()
        if uid is not None:
            self._refresh_dimension_text_label_layout(uid, item)
        self._refresh_selected_text_annotation_selection_visuals()

    def _apply_condition_text_format_from_signal(self, *_args) -> None:
        self._apply_condition_text_format()

    def _pick_condition_text_color(self) -> None:
        item = self._active_text_toolbar_item()
        if item is None:
            return
        uid = self._selected_text_annotation_uid
        annotation = self._current_annotations.get(uid) if uid is not None else None
        color = QColorDialog.getColor(item.defaultTextColor(), self)
        if (
            not isValid(self)
            or not isValid(item)
            or self._selected_text_annotation_uid != uid
            or self._active_text_toolbar_item() is not item
            or self._text_toolbar_takeoff_is_saving()
            or (
                uid is not None and self._current_annotations.get(uid) is not annotation
            )
        ):
            return
        if color.isValid():
            item.setDefaultTextColor(color)
            self._update_condition_text_color_swatch(color)
            if uid is None:
                self._refresh_condition_text_label_layout(item)
            self._persist_selected_text_annotation()
            if uid is not None:
                self._refresh_dimension_text_label_layout(uid, item)

    def _set_condition_text_alignment(self, alignment: Qt.AlignmentFlag) -> None:
        item = self._active_text_toolbar_item()
        if item is None or not self._selected_text_target_allows_alignment():
            return
        option = QTextOption(item.document().defaultTextOption())
        option.setAlignment(alignment)
        item.document().setDefaultTextOption(option)
        self._set_condition_text_control_signals_blocked(True)
        self._sync_condition_text_alignment_buttons(alignment)
        self._set_condition_text_control_signals_blocked(False)
        self._persist_selected_text_annotation()
        self._refresh_selected_text_annotation_selection_visuals()

    def _refresh_selected_text_annotation_selection_visuals(self) -> None:
        uid = self._selected_text_annotation_uid
        if uid is None or uid not in self._selected_uids:
            return
        self.update_selection_visuals(emit=False)

    def _apply_text_annotation_box_to_item(
        self, ann: BidAnnotation, item: QGraphicsTextItem
    ) -> None:
        if len(ann.position) < _TEXT_BOX_POSITION_LENGTH:
            return
        cx, cy, width, height = ann.position[:4]
        cs = self._scene_builder.get_coordinate_system()
        scene_width = cs.ost_to_screen_pixels(width)
        scene_height = cs.ost_to_screen_pixels(height)
        item.setPos(*cs.transform_to_2d(cx - width / 2.0, cy - height / 2.0))
        item.setTextWidth(scene_width)
        item.setTransformOriginPoint(scene_width / 2.0, scene_height / 2.0)
        item.setRotation(math.degrees(ann.stored_rotation_rad))
        if isinstance(item, ClippedTextGraphicsItem):
            item.set_clip_rect(QtCore.QRectF(0.0, 0.0, scene_width, scene_height))
        set_text_layout(item)
        place_text_on_page(item, self._current_page_transform())

    def _model_font_size_for_text_item(
        self, item: QGraphicsTextItem, annotation_uid: str | None
    ) -> int:
        if annotation_uid is not None:
            ann = self._current_annotations.get(annotation_uid)
            if ann is not None:
                return max(int(ann.properties.get("FontSize", 12) or 12), 1)
        return max(item.font().pointSize(), 1)

    def _rendered_to_model_font_scale(
        self, item: QGraphicsTextItem, model_font_size: int | None
    ) -> float:
        rendered_size = item.font().pointSize()
        if rendered_size <= 0 or model_font_size is None or model_font_size <= 0:
            return 1.0
        return rendered_size / model_font_size

    def _text_toolbar_contains_widget(self, widget) -> bool:
        toolbar = self._condition_text_toolbar
        if toolbar is None or widget is None:
            return False
        if widget is toolbar:
            return True
        return toolbar.isAncestorOf(widget)

    def _text_toolbar_combo_popup_open(self) -> bool:
        return (
            self._condition_text_font_combo.view().isVisible()
            or self._condition_text_size_combo.view().isVisible()
        )

    def _text_toolbar_contains_global_point(self, global_pos: QtCore.QPoint) -> bool:
        toolbar = self._condition_text_toolbar
        if toolbar is None or toolbar.isHidden():
            return False
        return toolbar.rect().contains(toolbar.mapFromGlobal(global_pos))

    def _text_toolbar_has_focus_or_pointer(self) -> bool:
        if self._text_toolbar_contains_widget(QApplication.focusWidget()):
            return True
        if self._text_toolbar_combo_popup_open():
            return True
        return self._text_toolbar_contains_global_point(QCursor.pos())

    def _first_uid_item(
        self,
        uid: str,
        predicate: Callable[[QGraphicsItem], bool],
    ) -> QGraphicsItem | None:
        for item in self._uid_to_items.get(uid, []):
            if predicate(item):
                return item
        return None

    def _text_annotation_item(self, uid: str) -> QGraphicsTextItem | None:
        return cast(
            "QGraphicsTextItem | None",
            self._first_uid_item(
                uid,
                lambda item: (
                    isinstance(item, QGraphicsTextItem)
                    and item.data(2) != "condition_label"
                    and item.data(2) != NAMED_VIEW_LABEL_ITEM_KIND
                ),
            ),
        )

    def _named_view_label_item(self, uid: str) -> QGraphicsTextItem | None:
        return cast(
            "QGraphicsTextItem | None",
            self._first_uid_item(
                uid,
                lambda item: (
                    isinstance(item, QGraphicsTextItem)
                    and item.data(2) == NAMED_VIEW_LABEL_ITEM_KIND
                ),
            ),
        )

    def _named_view_label_background_item(self, uid: str) -> QGraphicsRectItem | None:
        return cast(
            "QGraphicsRectItem | None",
            self._first_uid_item(
                uid,
                lambda item: (
                    isinstance(item, QGraphicsRectItem)
                    and item.data(2) == NAMED_VIEW_LABEL_BACKGROUND_ITEM_KIND
                ),
            ),
        )

    def _named_view_label_contains_scene_point(
        self, uid: str, scene_pos: QtCore.QPointF
    ) -> bool:
        item = self._named_view_label_item(uid)
        if item is None:
            return False
        return item.boundingRect().contains(item.mapFromScene(scene_pos))

    def _select_text_annotation_label(self, uid: str) -> bool:
        item = self._text_annotation_item(uid)
        ann = self._current_annotations.get(uid)
        if item is None or ann is None or not ann.is_text:
            return False
        self._show_text_toolbar_for_item(item, annotation_uid=uid)
        return True

    def _restore_selected_text_annotation_toolbar(self, uid: str | None) -> None:
        if uid is None or uid not in self._selected_uids:
            return
        ann = self._current_annotations.get(uid)
        if ann is None or not ann.is_text:
            return
        self._select_text_annotation_label(uid)

    def _selected_dimension_text_label_target(self) -> str | None:
        item = self._selected_text_item
        uid = self._selected_text_annotation_uid
        if item is None or uid is None or not self._is_dimension_text_label_item(item):
            return None
        ann = self._current_annotations.get(uid)
        if ann is None or not ann.is_dimension:
            return None
        return uid

    def _restore_selected_dimension_text_label_toolbar(self, uid: str | None) -> None:
        if uid is None:
            return
        item = self._dimension_label_text_item(uid)
        if item is None:
            return
        self._show_text_toolbar_for_item(item, annotation_uid=uid)

    def _selected_condition_text_label_target(
        self,
    ) -> tuple[str, str] | None:
        item = self._selected_text_item
        if (
            self._selected_text_annotation_uid is not None
            or item is None
            or item.data(2) != "condition_label"
        ):
            return None
        takeoff_uid = item.data(0)
        label_kind = item.data(3)
        if takeoff_uid is None or label_kind is None:
            return None
        return str(takeoff_uid), str(label_kind)

    def _restore_selected_condition_text_label_toolbar(
        self, target: tuple[str, str] | None
    ) -> None:
        if target is None:
            return
        takeoff_uid, label_kind = target
        item = self._condition_label_text_item(takeoff_uid, label_kind)
        if item is None:
            return
        self._show_text_toolbar_for_item(item, annotation_uid=None)

    def _dimension_label_text_item(self, uid: str) -> QGraphicsTextItem | None:
        return cast(
            "QGraphicsTextItem | None",
            self._first_uid_item(uid, self._is_dimension_text_label_item),
        )

    def _begin_inline_text_edit_for_item(
        self,
        item: QGraphicsTextItem,
        text: str,
        *,
        cursor_pos: QtCore.QPoint | None = None,
        emit_mode_changed: bool,
    ) -> None:
        self._editing_text_original = text
        item.setPlainText(self._editing_text_original)
        if self._inline_text_lifetime_item is not item:
            self._clear_inline_text_item_lifetime()
            self._inline_text_lifetime_item = item
            item.destroyed.connect(self._on_inline_text_item_destroyed)
        self._set_inline_text_document(item.document())
        item.setTextInteractionFlags(Qt.TextInteractionFlag.TextEditorInteraction)
        item.setTabChangesFocus(True)
        item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsFocusable, True)
        item.setFocus(Qt.FocusReason.MouseFocusReason)
        if cursor_pos is not None:
            self._update_cursor(cursor_pos)
        if emit_mode_changed:
            self.text_annotation_edit_mode_changed.emit(True)

    def _set_inline_text_edit_target(
        self,
        *,
        text_annotation_uid: str | None = None,
        named_view_uid: str | None = None,
        named_view_item: QGraphicsTextItem | None = None,
    ) -> None:
        self._editing_text_annotation_uid = text_annotation_uid
        self._editing_named_view_uid = named_view_uid
        self._editing_named_view_item = named_view_item

    def _enter_inline_text_edit_cursor_mode(self) -> None:
        if self._cursor_mode != CURSOR_MODE_ANNOTATION_PLACE:
            return
        self._apply_cursor_mode(CURSOR_MODE_SELECT)
        self.cursor_mode_change_requested.emit(CURSOR_MODE_SELECT)

    def _begin_text_annotation_edit(self, uid: str) -> bool:
        if not self._can_begin_text_annotation_inline_edit():
            return False
        self._finish_named_view_rename(commit=True)
        if (
            self._editing_text_annotation_uid is not None
            and self._editing_text_annotation_uid != uid
        ):
            self._finish_text_annotation_edit(commit=True)
        self._discard_unsaved_drafts(uid)
        was_inactive = self._editing_text_annotation_uid is None
        if not self._select_text_annotation_label(uid):
            return False
        if not self._holds_edit_lease(uid):
            self._inline_edit_waiting_for_lease = ("text", uid)
            return False
        item = self._selected_text_item
        ann = self._current_annotations.get(uid)
        if item is None or ann is None:
            return False
        self._set_inline_text_edit_target(text_annotation_uid=uid)
        self._enter_inline_text_edit_cursor_mode()
        self._begin_inline_text_edit_for_item(
            item,
            str(ann.properties.get("Text", "")),
            cursor_pos=self._last_mouse_vp_pos,
            emit_mode_changed=was_inactive,
        )
        return True

    def _text_annotation_item_from_properties(
        self, ann: BidAnnotation
    ) -> ClippedTextGraphicsItem:
        props = ann.properties
        font = QFont(str(props.get("FontName", "Arial")))
        font_size = max(int(props.get("FontSize", 12) or 12), 1)
        scaled_font_size = (
            self._scene_builder.get_coordinate_system().pdf_points_to_screen_pixels(
                font_size
            )
            * DIMENSION_FONT_SIZE_ADJUSTMENT
        )
        font.setPointSize(max(int(scaled_font_size), 1))
        font.setBold(bool(props.get("FontBold", False)))
        font.setItalic(bool(props.get("FontItalic", False)))
        font.setUnderline(bool(props.get("FontUnderline", False)))
        item = ClippedTextGraphicsItem("", QtCore.QRectF(0.0, 0.0, 1.0, 1.0))
        item.setData(0, ann.uid)
        item.setFont(font)
        item.setDefaultTextColor(QColor(ann.color))
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        text_align = int(props.get("TextAlign", 0) or 0)
        if text_align == 1:
            option.setAlignment(Qt.AlignmentFlag.AlignCenter)
        elif text_align == _TEXT_ALIGN_RIGHT:
            option.setAlignment(Qt.AlignmentFlag.AlignRight)
        else:
            option.setAlignment(Qt.AlignmentFlag.AlignLeft)
        item.document().setDefaultTextOption(option)
        item.setZValue(ANNOTATION_BODY_Z)
        self._apply_text_annotation_box_to_item(ann, item)
        return item

    def begin_text_annotation_draft(self, position: list, page_uid: str) -> bool:
        if not page_uid or len(position) < _TEXT_BOX_POSITION_LENGTH:
            return False
        if not self._can_begin_text_annotation_inline_edit():
            return False
        self._finish_named_view_rename(commit=True)
        if self._editing_text_annotation_uid is not None:
            self._finish_text_annotation_edit(commit=True)
        self._discard_unsaved_drafts()
        self._remove_text_annotation_draft()
        props = text_annotation_properties()
        color = int_color_to_hex(int(props["FontColor"]))
        uid = f"__text_draft__{uuid.uuid4().hex}"
        ann = BidAnnotation(
            uid=uid,
            annotation_type="text",
            page_uid=page_uid,
            position=list(position[:4]),
            color=color,
            width=0.0,
            properties=dict(props),
            visible=True,
        )
        item = self._text_annotation_item_from_properties(ann)
        self._scene.addItem(item)
        self._current_annotations[uid] = ann
        self._register_uid_items(uid, [item])
        self._draft_text_annotation_uid = uid
        self._selected_uids = {uid}
        self._on_selection_changed()
        self.update_selection_visuals()
        self._show_text_toolbar_for_item(item, annotation_uid=uid)
        self._set_inline_text_edit_target(text_annotation_uid=uid)
        self._enter_inline_text_edit_cursor_mode()
        self._begin_inline_text_edit_for_item(
            item,
            "",
            cursor_pos=self._last_mouse_vp_pos,
            emit_mode_changed=True,
        )
        return True

    def _is_text_annotation_draft_uid(self, uid: str) -> bool:
        return bool(uid and uid == self._draft_text_annotation_uid)

    def _clear_inline_text_edit_state(
        self,
        *,
        item: QGraphicsTextItem | None = None,
        text_annotation_uid: str | None = None,
        owner_destroyed: bool = False,
    ) -> None:
        was_active = self.is_text_annotation_inline_edit_active()
        if item is None:
            item = self._active_inline_text_item()
        self._release_inline_text_edit_ownership()
        if not owner_destroyed and self._is_live_graphics_item(item):
            self._clear_inline_text_item_selection(item)
            item.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
            item.clearFocus()
        if (
            text_annotation_uid is not None
            and self._selected_text_annotation_uid == text_annotation_uid
        ):
            self._clear_text_toolbar_target()
        if not owner_destroyed:
            self._update_cursor()
        if was_active:
            self.text_annotation_edit_mode_changed.emit(False)

    def _release_inline_text_edit_ownership(self) -> None:
        self._clear_inline_text_item_lifetime()
        self._clear_inline_text_document()
        self._set_inline_text_edit_target()
        self._editing_text_original = ""

    def _clear_inline_text_item_lifetime(self) -> None:
        item = self._inline_text_lifetime_item
        self._inline_text_lifetime_item = None
        if self._is_live_graphics_item(item):
            item.destroyed.disconnect(self._on_inline_text_item_destroyed)

    def _on_inline_text_item_destroyed(self) -> None:
        item = self._inline_text_lifetime_item
        self._inline_text_lifetime_item = None
        self._on_inline_text_owner_destroyed(item)

    def _on_inline_text_document_destroyed(self) -> None:
        self._editing_text_document = None
        self._on_inline_text_owner_destroyed(self._inline_text_lifetime_item)

    def _on_inline_text_owner_destroyed(self, item: QGraphicsTextItem | None) -> None:
        if self._selected_text_item is item:
            self._selected_text_item = None
            self._selected_text_annotation_uid = None
            self._selected_text_model_font_size = None
            self._selected_text_annotation_font_scale = 1.0
        self._prune_deleted_page_overlay_items()
        self._clear_inline_text_edit_state(owner_destroyed=True)

    def _remove_text_annotation_draft(self) -> None:
        uid = self._draft_text_annotation_uid
        if uid is None:
            return
        was_editing = self._editing_text_annotation_uid == uid
        if was_editing:
            self._clear_inline_text_edit_state(text_annotation_uid=uid)
        for item in self._uid_to_items.pop(uid, []):
            if item.scene() is self._scene:
                self._scene.removeItem(item)
        self._current_annotations.pop(uid, None)
        self._selected_uids.discard(uid)
        if self._selected_text_annotation_uid == uid:
            self._clear_text_toolbar_target()
        self._draft_text_annotation_uid = None
        self.clear_selection_items()

    def _discard_unsaved_drafts(self, kept_uid: str | None = None) -> None:
        for uid, remove in (
            (self._draft_text_annotation_uid, self._remove_text_annotation_draft),
            (self._draft_named_view_uid, self._remove_named_view_draft),
        ):
            if uid not in (None, kept_uid):
                remove()
                self.update_selection_visuals()

    def begin_named_view_draft(self, position: list, page_uid: str) -> bool:
        if not page_uid or len(position) < _QUAD_POSITION_LENGTH:
            return False
        if not self._can_begin_text_annotation_inline_edit():
            return False
        self._finish_text_annotation_edit(commit=True)
        if self._editing_named_view_uid is not None:
            self._finish_named_view_rename(commit=True)
        self._remove_named_view_draft()
        uid = f"__named_view_draft__{uuid.uuid4().hex}"
        color, _width = annotation_default_style("namedview")
        ann = BidAnnotation(
            uid=uid,
            annotation_type="namedview",
            page_uid=page_uid,
            position=list(position[:8]),
            color=color,
            width=2.0,
            properties={"Text": ""},
            visible=True,
        )
        items = self._named_view_draft_items(ann)
        page_transform = self._current_page_transform()
        for item in items:
            if page_transform is not None:
                apply_page_transform(item, page_transform)
            self._scene.addItem(item)
        self._current_annotations[uid] = ann
        self._register_uid_items(uid, items)
        self._draft_named_view_uid = uid
        self._selected_uids = {uid}
        self._on_selection_changed()
        self.update_selection_visuals()
        self._begin_named_view_rename(uid)
        return True

    def _named_view_draft_items(self, ann: BidAnnotation) -> list[QGraphicsItem]:
        cs = self._scene_builder.get_coordinate_system()
        tx = cs.transform_vertices_to_2d(ann.position[:8])
        points = [(tx[i], tx[i + 1]) for i in range(0, len(tx) - 1, 2)]
        min_x = min(x for x, _y in points)
        max_x = max(x for x, _y in points)
        min_y = min(y for _x, y in points)
        max_y = max(y for _x, y in points)
        green = QColor(ann.color)
        rect_item = QGraphicsRectItem(
            QtCore.QRectF(min_x, min_y, max_x - min_x, max_y - min_y)
        )
        rect_item.setBrush(Qt.GlobalColor.transparent)
        pen = QPen(green)
        pen.setWidthF(2.0)
        pen.setCosmetic(True)
        rect_item.setPen(pen)
        rect_item.setZValue(ANNOTATION_BODY_Z)
        rect_item.setData(0, ann.uid)
        background = QGraphicsRectItem(QtCore.QRectF(min_x, min_y, 1.0, 1.0))
        background.setBrush(green)
        background.setPen(Qt.PenStyle.NoPen)
        background.setZValue(NAMED_VIEW_LABEL_BACKGROUND_Z)
        background.setData(0, ann.uid)
        background.setData(2, NAMED_VIEW_LABEL_BACKGROUND_ITEM_KIND)
        label = QGraphicsTextItem("")
        label.setFont(create_named_view_label_font(cs))
        label.setDefaultTextColor(QColor("white"))
        label.setPos(min_x - 1.0, min_y - 1.0)
        label.setZValue(NAMED_VIEW_LABEL_Z)
        label.setData(0, ann.uid)
        label.setData(2, NAMED_VIEW_LABEL_ITEM_KIND)
        return [rect_item, background, label]

    def _is_named_view_draft_uid(self, uid: str) -> bool:
        return bool(uid and uid == self._draft_named_view_uid)

    def _remove_named_view_draft(self) -> None:
        uid = self._draft_named_view_uid
        if uid is None:
            return
        was_editing = self._editing_named_view_uid == uid
        if was_editing:
            self._clear_inline_text_edit_state()
        for item in self._uid_to_items.pop(uid, []):
            if item.scene() is self._scene:
                self._scene.removeItem(item)
        self._current_annotations.pop(uid, None)
        self._selected_uids.discard(uid)
        self._draft_named_view_uid = None
        self.clear_selection_items()

    def _begin_named_view_rename(self, uid: str) -> bool:
        if not self._can_begin_text_annotation_inline_edit():
            return False
        if not self._holds_edit_lease(uid):
            self._inline_edit_waiting_for_lease = ("named_view", uid)
            return False
        self._finish_text_annotation_edit(commit=True)
        if (
            self._editing_named_view_uid is not None
            and self._editing_named_view_uid != uid
        ):
            self._finish_named_view_rename(commit=True)
        self._discard_unsaved_drafts(uid)
        item = self._named_view_label_item(uid)
        ann = self._current_annotations.get(uid)
        if item is None or ann is None or not ann.is_namedview:
            return False
        was_inactive = not self.is_text_annotation_inline_edit_active()
        self._clear_text_toolbar_target()
        self._set_inline_text_edit_target(named_view_uid=uid, named_view_item=item)
        self._enter_inline_text_edit_cursor_mode()
        self._begin_inline_text_edit_for_item(
            item,
            str(ann.properties.get("Text", "")),
            emit_mode_changed=False,
        )
        self._refresh_named_view_label_background(uid)
        if was_inactive:
            self.text_annotation_edit_mode_changed.emit(True)
        return True

    def _set_inline_text_document(self, document) -> None:
        if self._editing_text_document is document:
            return
        self._clear_inline_text_document()
        self._editing_text_document = document
        document.contentsChanged.connect(self._refresh_active_inline_text_visuals)
        document.destroyed.connect(self._on_inline_text_document_destroyed)

    def _clear_inline_text_document(self) -> None:
        document = self._editing_text_document
        self._editing_text_document = None
        if document is None or not isValid(document):
            return
        document.contentsChanged.disconnect(self._refresh_active_inline_text_visuals)
        document.destroyed.disconnect(self._on_inline_text_document_destroyed)

    def _refresh_active_inline_text_visuals(self) -> None:
        self._refresh_selected_text_annotation_selection_visuals()
        if self._editing_named_view_uid is not None:
            self._refresh_named_view_label_background(self._editing_named_view_uid)

    def _on_scene_focus_item_changed(self, new_item, old_item, _reason) -> None:
        editing_item = self._active_inline_text_item()
        if (
            editing_item is not None
            and old_item is editing_item
            and new_item is not editing_item
            and not self._text_toolbar_has_focus_or_pointer()
        ):
            self._finish_active_inline_text_edit(commit=True)

    def _inline_text_annotation_editor_contains_scene_point(
        self, scene_pos: QtCore.QPointF
    ) -> bool:
        uid = self._editing_text_annotation_uid
        if uid is None:
            return False
        return self._text_annotation_contains_scene_point(uid, scene_pos)

    def _inline_text_annotation_box_contains_scene_point(
        self, scene_pos: QtCore.QPointF
    ) -> bool:
        uid = self._editing_text_annotation_uid
        if uid is None:
            return False
        item = self._text_annotation_item(uid)
        if item is None:
            return False
        return item.boundingRect().contains(item.mapFromScene(scene_pos))

    def _active_inline_text_editor_contains_scene_point(
        self, scene_pos: QtCore.QPointF
    ) -> bool:
        if self._editing_text_annotation_uid is not None:
            return self._inline_text_annotation_editor_contains_scene_point(scene_pos)
        if self._editing_named_view_uid is not None:
            return self._named_view_label_contains_scene_point(
                self._editing_named_view_uid, scene_pos
            )
        return False

    def _active_inline_text_item(self) -> QGraphicsTextItem | None:
        if self._editing_text_annotation_uid is not None:
            return self._text_annotation_item(self._editing_text_annotation_uid)
        if self._editing_named_view_uid is not None:
            return self._editing_named_view_item
        return None

    def _clear_inline_text_item_selection(self, item: QGraphicsTextItem | None) -> None:
        if item is None:
            return
        cursor = item.textCursor()
        if not cursor.hasSelection():
            return
        cursor.clearSelection()
        item.setTextCursor(cursor)

    def _finish_active_inline_text_edit(self, commit: bool) -> None:
        if self._editing_named_view_uid is not None:
            self._finish_named_view_rename(commit)
            return
        self._finish_text_annotation_edit(commit)

    def _finish_text_annotation_edit(self, commit: bool) -> None:
        if (
            self._finishing_text_annotation_edit
            or self._editing_text_annotation_uid is None
        ):
            return
        uid = self._editing_text_annotation_uid
        item = self._text_annotation_item(uid)
        ann = self._current_annotations.get(uid)
        error: Exception | None = None
        draft_payload: tuple[list[float], str, dict[str, object]] | None = None
        blank_refused = False
        self._finishing_text_annotation_edit = True
        try:
            if item is not None:
                if commit and ann is not None:
                    text = item.toPlainText()
                    if self._is_text_annotation_draft_uid(uid):
                        if not text.strip():
                            return
                        try:
                            self._persist_text_annotation(
                                uid,
                                item,
                                text_override=text,
                            )
                            draft_payload = (
                                list(ann.position),
                                ann.page_uid,
                                dict(ann.properties),
                            )
                        except Exception as exc:
                            error = exc
                    elif not text.strip():
                        blank_refused = bool(self._editing_text_original.strip())
                        item.setPlainText(self._editing_text_original)
                    else:
                        try:
                            self._persist_text_annotation(
                                uid,
                                item,
                                text_override=text,
                            )
                        except Exception as exc:
                            error = exc
                elif not commit:
                    item.setPlainText(self._editing_text_original)
            self._clear_inline_text_edit_state(
                item=item,
                text_annotation_uid=uid,
            )
        finally:
            self._finishing_text_annotation_edit = False
        if self._is_text_annotation_draft_uid(uid):
            self._remove_text_annotation_draft()
        if draft_payload is not None and error is None:
            position, page_uid, properties = draft_payload
            self.text_annotation_created.emit(position, page_uid, properties)
        if error is not None:
            raise error
        if blank_refused and not self._is_cleaning_up:
            show_blank_annotation_text(self)

    def _finish_named_view_rename(self, commit: bool) -> None:
        if self._finishing_named_view_rename or self._editing_named_view_uid is None:
            return
        uid = self._editing_named_view_uid
        item = self._editing_named_view_item
        ann = self._current_annotations.get(uid)
        pending_text = item.toPlainText() if item is not None else ""
        pending_text_stripped = pending_text.strip()
        if (
            commit
            and item is not None
            and ann is not None
            and self._is_named_view_draft_uid(uid)
            and not pending_text_stripped
        ):
            self._refresh_named_view_label_background(uid)
            return
        if (
            commit
            and item is not None
            and ann is not None
            and pending_text_stripped
            and self._named_view_name_validator is not None
        ):
            self._finishing_named_view_rename = True
            try:
                is_valid_name = self._named_view_name_validator(
                    pending_text_stripped, uid
                )
            finally:
                self._finishing_named_view_rename = False
            if (
                self._editing_named_view_item is not item
                or self._current_annotations.get(uid) is not ann
            ):
                return
            if not is_valid_name:
                self._refresh_named_view_label_background(uid)
                return
        draft_payload: tuple[list[float], str, dict[str, object]] | None = None
        self._finishing_named_view_rename = True
        try:
            if item is not None and not commit:
                item.setPlainText(self._editing_text_original)
            self._clear_inline_text_edit_state(item=item)
            if self._current_annotations.get(uid) is not ann:
                return
            if item is not None and commit and ann is not None:
                if self._is_named_view_draft_uid(uid):
                    if pending_text_stripped:
                        draft_payload = (
                            list(ann.position),
                            ann.page_uid,
                            {"Text": pending_text_stripped, "Color": ann.color},
                        )
                else:
                    self._persist_named_view_name(uid, pending_text_stripped)
        finally:
            self._finishing_named_view_rename = False
        if self._is_named_view_draft_uid(uid):
            self._remove_named_view_draft()
        if draft_payload is not None:
            position, page_uid, properties = draft_payload
            self.named_view_created.emit(position, page_uid, properties)
        self._refresh_named_view_label_background(uid)

    def _persist_named_view_name(self, uid: str, text: str) -> None:
        ann = self._current_annotations.get(uid)
        if ann is None or not ann.is_namedview:
            return
        old_text = str(ann.properties.get("Text", ""))
        if old_text == text:
            return
        old_props = {"Text": old_text}
        new_props = {"Text": text}
        ann.properties.update(new_props)
        self.annotation_text_properties_flushed.emit(
            [
                (
                    self._ann_db_uid_map.get(uid, uid),
                    ann.annotation_type,
                    old_props,
                    new_props,
                )
            ]
        )

    def _refresh_named_view_label_background(self, uid: str) -> None:
        label = self._named_view_label_item(uid)
        background = self._named_view_label_background_item(uid)
        if label is None or background is None:
            return
        padding = 3.0
        bounds = label.boundingRect()
        pos = text_layout_position(label)
        background.setRect(
            QtCore.QRectF(
                pos.x() + bounds.left() + 1.0,
                pos.y() + bounds.top() + 1.0,
                max(bounds.width() - 2.0, 1.0) + padding * 2.0,
                max(bounds.height() - 2.0, 1.0) + padding * 2.0,
            )
        )
        update_text_on_page(label)

    def is_text_annotation_inline_edit_active(self) -> bool:
        return (
            self._editing_text_annotation_uid is not None
            or self._editing_named_view_uid is not None
        )

    def set_text_annotation_inline_edit_enabled(self, enabled: bool) -> None:
        self._text_annotation_inline_edit_enabled = bool(enabled)
        if not enabled:
            self._finish_active_inline_text_edit(commit=False)

    def set_text_annotation_inline_edit_allowed_fn(self, allowed_fn) -> None:
        self._text_annotation_inline_edit_allowed_fn = allowed_fn

    def set_annotation_placement_allowed_fn(self, allowed_fn) -> None:
        self._annotation_placement_allowed_fn = allowed_fn

    def set_paste_allowed_fn(self, allowed_fn) -> None:
        self._paste_allowed_fn = allowed_fn

    def set_named_view_name_validator(self, validator) -> None:
        self._named_view_name_validator = validator

    def _finish_inline_text_edit_before_tool_change(self) -> bool:
        if not self.is_text_annotation_inline_edit_active():
            return True
        self._finish_active_inline_text_edit(commit=True)
        return not self.is_text_annotation_inline_edit_active()

    def _can_begin_text_annotation_inline_edit(self) -> bool:
        if not self._text_annotation_inline_edit_enabled or not self._selection_enabled:
            return False
        if self._text_annotation_inline_edit_allowed_fn is None:
            return True
        return bool(self._text_annotation_inline_edit_allowed_fn())

    def _can_begin_annotation_placement(self) -> bool:
        if self._annotation_placement_allowed_fn is None:
            return self._selection_enabled
        return bool(self._annotation_placement_allowed_fn())

    def _paste_allowed(self) -> bool:
        if self._paste_allowed_fn is None:
            return self._editing_enabled
        return bool(self._paste_allowed_fn())

    def _editing_cursor_mode_allowed(self) -> bool:
        if self._cursor_mode == CURSOR_MODE_ANNOTATION_PLACE:
            return bool(self._annotation_place_type)
        return self._editing_enabled

    def handle_inline_text_shortcut(self, action_key: str) -> bool:
        item = self._active_inline_text_item()
        if item is None or not self.is_text_annotation_inline_edit_active():
            return False
        cursor = item.textCursor()
        if action_key == "select_all":
            cursor.select(QTextCursor.SelectionType.Document)
            item.setTextCursor(cursor)
            return True
        if action_key == "copy":
            text = cursor.selectedText()
            if text:
                QApplication.clipboard().setText(text)
            return True
        if action_key == "cut":
            text = cursor.selectedText()
            if text:
                QApplication.clipboard().setText(text)
                cursor.removeSelectedText()
                item.setTextCursor(cursor)
            return True
        if action_key == "paste":
            cursor.insertText(QApplication.clipboard().text())
            item.setTextCursor(cursor)
            return True
        if action_key == "delete":
            if cursor.hasSelection():
                cursor.removeSelectedText()
            else:
                cursor.deleteChar()
            item.setTextCursor(cursor)
            return True
        return False

    def _text_annotation_properties(
        self,
        uid: str,
        item: QGraphicsTextItem,
        text_override: str | None = None,
    ) -> dict[str, object] | None:
        ann = self._current_annotations.get(uid)
        if ann is None:
            return None
        font = item.font()
        color = item.defaultTextColor()
        alignment = item.document().defaultTextOption().alignment()
        if alignment & Qt.AlignmentFlag.AlignRight:
            text_align = 2
        elif alignment & Qt.AlignmentFlag.AlignHCenter:
            text_align = 1
        else:
            text_align = 0
        font_size = (
            self._selected_text_model_font_size
            if uid == self._selected_text_annotation_uid
            else None
        )
        if font_size is None or font_size <= 0:
            font_size = font.pointSize()
        if font_size <= 0:
            font_size = int(ann.properties.get("FontSize", 12) or 12)
        font_color = hex_color_to_int(color.name())
        return {
            "Text": (
                text_override
                if text_override is not None
                else str(ann.properties.get("Text", ""))
            ),
            "FontName": font.family(),
            "FontColor": font_color,
            "FontSize": int(font_size),
            "FontBold": bool(font.bold()),
            "FontItalic": bool(font.italic()),
            "FontUnderline": bool(font.underline()),
            "TextAlign": text_align,
        }

    def _persist_selected_text_annotation(
        self,
        text_override: str | None = None,
    ) -> None:
        uid = self._selected_text_annotation_uid
        item = self._selected_text_item
        if item is None:
            return
        if uid is None:
            self._persist_selected_condition_text_label(item)
            return
        ann = self._current_annotations.get(uid)
        if ann is not None and ann.is_dimension:
            self._persist_selected_dimension_text_label(uid, item)
            return
        self._persist_text_annotation(
            uid,
            item,
            text_override,
        )

    def _refresh_dimension_text_label_layout(
        self, uid: str, item: QGraphicsTextItem
    ) -> None:
        ann = self._current_annotations.get(uid)
        if ann is None or not ann.is_dimension:
            return
        cs = self._scene_builder.get_coordinate_system()
        dimension = calculate_dimension_geometry(
            ann, ann.position, cs.transform_vertices_to_2d
        )
        if not dimension:
            return
        if update_dimension_text_item(
            item,
            dimension,
            ann.color,
            cs,
            DIMENSION_FONT_SIZE_ADJUSTMENT,
        ):
            place_text_on_page(item, self._current_page_transform())
            item.setSelected(True)
            item.update()
            self.viewport().update()

    def _refresh_condition_text_label_layout(self, item: QGraphicsTextItem) -> None:
        if item.data(2) != "condition_label":
            return
        takeoff_uid = item.data(0)
        self._refresh_condition_text_labels_for_takeoff(str(takeoff_uid))
        item.setSelected(True)
        item.update()
        self.viewport().update()

    def _refresh_condition_text_labels_for_takeoff(self, takeoff_uid: str) -> None:
        path_item = self._condition_label_takeoff_path_item(str(takeoff_uid))
        if path_item is None:
            return
        path = path_item.path()
        condition = self._condition_label_condition(str(takeoff_uid))
        refreshed = False
        dimension_item = self._condition_label_text_item(
            str(takeoff_uid), "display_dimension"
        )
        if dimension_item is not None:
            self._position_condition_text_label(dimension_item, path, condition)
            dimension_item.update()
            refreshed = True
        name_item = self._condition_label_text_item(str(takeoff_uid), "display_name")
        if name_item is not None:
            self._position_condition_text_label(name_item, path, condition)
            name_item.update()
            refreshed = True
        if refreshed:
            self.viewport().update()

    def _position_condition_text_label(
        self,
        item: QGraphicsTextItem,
        path: QPainterPath,
        condition: Condition | None,
    ) -> None:
        is_quantity = item.data(3) == "display_dimension"
        in_area = condition is not None and condition.is_area
        quantity_item = (
            self._condition_label_text_item(
                str(item.data(0)), "display_dimension", exclude=item
            )
            if in_area
            else None
        )
        if quantity_item is not None:
            put_upright_label_below(item, quantity_item, 4.0)
        elif is_quantity or in_area:
            center = self._condition_label_center(str(item.data(0)), path)
            if center is None:
                bounds_center = path.boundingRect().center()
                center = bounds_center.x(), bounds_center.y()
            center_upright_label(item, center)
        else:
            set_upright_label_layout(item, path.boundingRect(), 4.0)
        place_text_on_page(item, self._current_page_transform())

    def _condition_label_condition(self, takeoff_uid: str) -> Condition | None:
        takeoff = self._current_takeoffs.get(takeoff_uid)
        if takeoff is None:
            return None
        return self._current_conditions.get(takeoff.condition_uid)

    def _condition_label_text_item(
        self,
        takeoff_uid: str,
        label_kind: str,
        exclude: QGraphicsTextItem | None = None,
    ) -> QGraphicsTextItem | None:
        return cast(
            "QGraphicsTextItem | None",
            self._first_uid_item(
                takeoff_uid,
                lambda candidate: (
                    candidate is not exclude
                    and isinstance(candidate, QGraphicsTextItem)
                    and candidate.data(2) == "condition_label"
                    and candidate.data(3) == label_kind
                ),
            ),
        )

    def _condition_label_takeoff_path_item(self, takeoff_uid: str):
        return self._first_uid_item(
            takeoff_uid,
            lambda candidate: (
                isinstance(candidate, QGraphicsPathItem)
                and candidate.data(2) != "condition_label"
            ),
        )

    def _condition_label_center(
        self, takeoff_uid: str, path: QPainterPath
    ) -> tuple[float, float] | None:
        if self._has_area_backout(takeoff_uid):
            return visible_area_anchor(path)
        return self._condition_label_path_centroid(path)

    def _has_area_backout(self, takeoff_uid: str) -> bool:
        return any(
            takeoff.parent_uid == takeoff_uid
            and (condition := self._current_conditions.get(takeoff.condition_uid))
            is not None
            and condition.is_area
            for takeoff in self._current_takeoffs.values()
        )

    def _condition_label_path_centroid(
        self, path: QPainterPath
    ) -> tuple[float, float] | None:
        points = []
        for i in range(path.elementCount()):
            elem = path.elementAt(i)
            if elem.type.value in (0, 1):
                points.append((elem.x, elem.y))
        if len(points) < _MIN_POLYGON_POINTS:
            return None
        flat_points = [coord for point in points for coord in point]
        return polygon_centroid(flat_points, len(points))

    def _persist_selected_condition_text_label(self, item: QGraphicsTextItem) -> None:
        takeoff_uid = item.data(0)
        label_kind = item.data(3)
        if takeoff_uid is None:
            return
        takeoff = self._current_takeoffs.get(str(takeoff_uid))
        if takeoff is None:
            return
        font = item.font()
        color = item.defaultTextColor()
        prefix = "dimension_font" if label_kind == "display_dimension" else "name_font"
        new_props = {
            f"{prefix}_name": font.family(),
            f"{prefix}_color": hex_color_to_int(color.name()),
            f"{prefix}_size": int(self._selected_text_model_font_size or 9),
            f"{prefix}_bold": bool(font.bold()),
            f"{prefix}_italic": bool(font.italic()),
            f"{prefix}_underline": bool(font.underline()),
        }
        old_props = {
            key: self._takeoff_text_style_value(takeoff, key) for key in new_props
        }
        if old_props == new_props:
            return
        self._apply_takeoff_text_style_values(takeoff, new_props)
        self.condition_text_properties_flushed.emit(
            [(takeoff.uid, str(label_kind), old_props, dict(new_props))]
        )

    def _persist_selected_dimension_text_label(
        self, uid: str, item: QGraphicsTextItem
    ) -> None:
        ann = self._current_annotations.get(uid)
        if ann is None or not ann.is_dimension:
            return
        font = item.font()
        color = item.defaultTextColor()
        font_color = hex_color_to_int(color.name())
        new_props = {
            "FontName": font.family(),
            "FontColor": font_color,
            "FontSize": int(self._selected_text_model_font_size or 10),
            "FontBold": bool(font.bold()),
            "FontItalic": bool(font.italic()),
            "FontUnderline": bool(font.underline()),
        }
        keys = tuple(new_props.keys())
        old_props = {key: ann.properties.get(key) for key in keys}
        old_props["FontColor"] = self._annotation_font_color_int(ann)
        props_changed = any(old_props.get(key) != new_props.get(key) for key in keys)
        if not props_changed:
            return
        ann.properties.update(new_props)
        ann.color = int_color_to_hex(font_color)
        self.annotation_text_properties_flushed.emit(
            [
                (
                    self._ann_db_uid_map.get(uid, uid),
                    ann.annotation_type,
                    old_props,
                    dict(new_props),
                )
            ]
        )

    def _takeoff_text_style_value(self, takeoff: Takeoff, key: str):
        getter = _TAKEOFF_TEXT_STYLE_GETTERS.get(key)
        if getter is None:
            raise KeyError(key)
        return getter(takeoff)

    def _apply_takeoff_text_style_values(
        self, takeoff: Takeoff, values: dict[str, object]
    ) -> None:
        if "dimension_font_name" in values:
            takeoff.dimension_font_name = _converted_or_none(
                str, values["dimension_font_name"]
            )
        if "dimension_font_color" in values:
            takeoff.dimension_font_color = _converted_or_none(
                int, values["dimension_font_color"]
            )
        if "dimension_font_size" in values:
            takeoff.dimension_font_size = _converted_or_none(
                int, values["dimension_font_size"]
            )
        if "dimension_font_bold" in values:
            takeoff.dimension_font_bold = bool(values["dimension_font_bold"])
        if "dimension_font_italic" in values:
            takeoff.dimension_font_italic = bool(values["dimension_font_italic"])
        if "dimension_font_underline" in values:
            takeoff.dimension_font_underline = bool(values["dimension_font_underline"])
        if "name_font_name" in values:
            takeoff.name_font_name = _converted_or_none(str, values["name_font_name"])
        if "name_font_color" in values:
            takeoff.name_font_color = _converted_or_none(int, values["name_font_color"])
        if "name_font_size" in values:
            takeoff.name_font_size = _converted_or_none(int, values["name_font_size"])
        if "name_font_bold" in values:
            takeoff.name_font_bold = bool(values["name_font_bold"])
        if "name_font_italic" in values:
            takeoff.name_font_italic = bool(values["name_font_italic"])
        if "name_font_underline" in values:
            takeoff.name_font_underline = bool(values["name_font_underline"])

    def _persist_text_annotation(
        self,
        uid: str,
        item: QGraphicsTextItem,
        text_override: str | None = None,
    ) -> None:
        ann = self._current_annotations.get(uid)
        new_props = self._text_annotation_properties(uid, item, text_override)
        if ann is None or new_props is None:
            return
        self._apply_text_annotation_box_to_item(ann, item)
        keys = tuple(new_props.keys())
        old_props = {key: ann.properties.get(key) for key in keys}
        old_props["FontColor"] = self._annotation_font_color_int(ann)
        props_changed = any(old_props.get(key) != new_props.get(key) for key in keys)
        if self._is_text_annotation_draft_uid(uid):
            ann.properties.update(new_props)
            ann.color = int_color_to_hex(int(new_props["FontColor"]))
            return
        if not props_changed:
            return
        ann.properties.update(new_props)
        ann.color = int_color_to_hex(int(new_props["FontColor"]))
        self.annotation_text_properties_flushed.emit(
            [
                (
                    self._ann_db_uid_map.get(uid, uid),
                    ann.annotation_type,
                    old_props,
                    dict(new_props),
                )
            ]
        )

    def _annotation_font_color_int(self, annotation: BidAnnotation) -> int:
        value = annotation.properties.get("FontColor")
        if isinstance(value, int):
            return value
        color = QColor(str(value or annotation.color))
        if not color.isValid():
            return 0
        return hex_color_to_int(color.name())

    def apply_annotation_style_to_selection(
        self, *, color: str | None = None, width: float | None = None
    ) -> None:
        if not self._editing_enabled:
            return
        changes = []
        color_value = QColor(color).name() if color is not None else None
        for uid in sorted(self._selected_uids):
            ann = self._current_annotations.get(uid)
            if ann is None:
                continue
            old_style: dict[str, object] = {}
            new_style: dict[str, object] = {}
            if color_value is not None and ann.color.lower() != color_value.lower():
                old_style["Color"] = ann.color
                new_style["Color"] = color_value
            if (
                width is not None
                and not ann.is_text
                and not ann.is_dimension
                and not ann.is_highlight
                and not math.isclose(ann.width, float(width), rel_tol=0.0, abs_tol=1e-6)
            ):
                old_style["Width"] = ann.width
                new_style["Width"] = float(width)
            if not new_style:
                continue
            if "Color" in new_style:
                ann.color = str(new_style["Color"])
                if ann.is_text or ann.is_dimension:
                    ann.properties["FontColor"] = hex_color_to_int(ann.color)
            if "Width" in new_style:
                ann.width = float(new_style["Width"])
            changes.append(
                (
                    self._ann_db_uid_map.get(uid, uid),
                    ann.annotation_type,
                    old_style,
                    new_style,
                )
            )
        if not changes:
            return
        self._rebuild_current_overlays_from_model()
        self.annotation_styles_flushed.emit(changes)

    def set_context_menu_command_handlers(self, trigger_fn, action_state_fn) -> None:
        self._context_menu_command_trigger = trigger_fn
        self._context_menu_action_state = action_state_fn

    @property
    def current_page_uid(self) -> str | None:
        return self._current_bid_page_uid

    def drawn_scale(self, page_uid: str) -> PageScale | None:
        page = self._current_page
        if page is None or str(page.uid) != str(page_uid):
            return None
        return _page_scale(page)

    def drawn_scale_fits(self, page: Page) -> bool:
        drawn = self._current_page
        if drawn is None or str(drawn.uid) != str(page.uid):
            return True
        before = drawn.scale_factor1, drawn.scale_factor2
        after = page.scale_factor1, page.scale_factor2
        return before == after or None not in (
            overlay_units_per_sheet_inch(*before),
            overlay_units_per_sheet_inch(*after),
        )

    def drawn_position_at_scale(
        self,
        page_uid: str,
        position: list[float],
        scale: PageScale,
        annotation_type: str | None = None,
    ) -> list[float]:
        drawn = self.drawn_scale(page_uid)
        if drawn is None:
            return list(position)
        return _position_between_scales(position, drawn, scale, annotation_type)

    def redrawn_position(
        self, page_uid: str, position: list[float], drawn_before: PageScale | None
    ) -> list[float]:
        drawn = self.drawn_scale(page_uid)
        if drawn is None or drawn_before is None:
            return list(position)
        return _position_between_scales(position, drawn_before, drawn, None)

    def pasted_items_at_drawn_scale(
        self,
        items: list[Takeoff | BidAnnotation],
        copied_scale: PageScale | None,
        page_scale: Callable[[str], PageScale | None],
    ) -> list[Takeoff | BidAnnotation]:
        drawn = self.drawn_scale(self.current_page_uid)
        target = page_scale(str(self.current_page_uid))

        def drawn_item(item):
            kind = item.annotation_type if isinstance(item, BidAnnotation) else None
            position = list(item.position)
            source = page_scale(str(item.page_uid))
            if copied_scale is not None and source is not None:
                position = _position_between_scales(
                    position, copied_scale, source, kind
                )
            if drawn is not None and target is not None:
                position = _position_between_scales(position, target, drawn, kind)
            return (
                item
                if position == list(item.position)
                else replace(item, position=position)
            )

        return [drawn_item(item) for item in items]

    def set_ai_preview(self, page_uid: str, rings) -> None:
        self.clear_ai_preview()
        if page_uid != self._current_bid_page_uid:
            return
        pen = QPen(QColor(255, 120, 0))
        pen.setStyle(Qt.PenStyle.DashLine)
        pen.setCosmetic(True)
        pen.setWidthF(2.0)
        brush = QBrush(QColor(255, 120, 0, 60))
        for ring in rings:
            path = QPainterPath()
            points = [
                self._ost_to_scene_pos(float(x), float(y))
                for x, y in zip(ring[0::2], ring[1::2], strict=False)
            ]
            if len(points) < _MIN_POLYGON_POINTS:
                continue
            path.moveTo(points[0])
            for point in points[1:]:
                path.lineTo(point)
            path.closeSubpath()
            item = QGraphicsPathItem(path)
            item.setPen(pen)
            item.setBrush(brush)
            item.setZValue(AI_PREVIEW_Z)
            item.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
            self._scene.addItem(item)
            self._ai_preview_items.append(item)

    def clear_ai_preview(self) -> None:
        for item in self._ai_preview_items:
            if isValid(item) and item.scene() is self._scene:
                self._scene.removeItem(item)
        self._ai_preview_items = []

    @property
    def cursor_mode(self) -> str:
        return self._cursor_mode

    def set_overlay_display_mode(self, mode: int) -> None:
        if self._current_page is not None:
            self._current_page.image_show_mode = int(mode)

    def apply_page_image_layer_visibility(self, page: Page) -> bool:
        if self._current_bid_page_uid != page.uid or self._current_page is None:
            return False
        if (
            page.layer_visible
            and page.has_image
            and not self._has_loaded_page_visual_items()
        ):
            return False
        self._current_page.layer_visible = bool(page.layer_visible)
        self._sync_page_image_layer_visibility()
        self._update_scene_rect()
        self.viewport().update()
        return True

    def _uid_items_visible(self, uid: str) -> bool:
        takeoff = self._current_takeoffs.get(uid)
        if takeoff is not None:
            return bool(takeoff.is_visible(self._current_conditions))
        annotation = self._current_annotations.get(uid)
        if annotation is not None:
            return bool(self._annotation_layer_visible(annotation))
        return True

    def _apply_uid_items_visibility(self, uid: str) -> None:
        visible = self._uid_items_visible(uid)
        for item in self._uid_to_items.get(uid, []):
            item.setVisible(visible)

    def _register_uid_items(self, uid: str, items: list[QGraphicsItem]) -> None:
        uid_key = str(uid)
        self._uid_to_items[uid_key] = list(items)
        self._apply_uid_items_visibility(uid_key)
        self._apply_pending_mutation_visual(uid_key)

    def apply_layer_visibility(
        self,
        layer_uid: str,
        show: bool,
        conditions: dict[str, Condition] | None = None,
    ) -> bool:
        if self._current_bid_page_uid is None:
            return False
        layer_key = str(layer_uid)
        if conditions is not None:
            self._current_conditions = conditions
        if show:
            self._hidden_layer_uids.discard(layer_key)
        else:
            self._hidden_layer_uids.add(layer_key)
        for uid, takeoff in self._current_takeoffs.items():
            condition = self._current_conditions.get(takeoff.condition_uid)
            if condition is None or str(condition.layer_uid or "") != layer_key:
                continue
            self._apply_uid_items_visibility(uid)
        for uid, annotation in self._current_annotations.items():
            if str(annotation.layer_uid or "") == layer_key:
                annotation.visible = bool(show)
            elif annotation.layer_uid:
                continue
            self._apply_uid_items_visibility(uid)
        self.update_selection_visuals()
        self._update_scene_rect()
        self.viewport().update()
        return True

    def apply_all_layer_visibility(
        self,
        show: bool,
        conditions: dict[str, Condition] | None = None,
        *,
        annotations_without_a_layer: bool,
    ) -> bool:
        if self._current_bid_page_uid is None:
            return False
        if conditions is not None:
            self._current_conditions = conditions
        if show:
            self._hidden_layer_uids.clear()
        else:
            layer_uids = {
                str(condition.layer_uid)
                for condition in self._current_conditions.values()
                if condition.layer_uid
            }
            layer_uids.update(
                str(annotation.layer_uid)
                for annotation in self._current_annotations.values()
                if annotation.layer_uid
            )
            self._hidden_layer_uids.update(layer_uids)
        for uid in list(self._current_takeoffs):
            takeoff = self._current_takeoffs.get(uid)
            condition = (
                self._current_conditions.get(takeoff.condition_uid) if takeoff else None
            )
            if condition is not None:
                self._apply_uid_items_visibility(uid)
        for uid, annotation in self._current_annotations.items():
            annotation.visible = bool(
                show if annotation.layer_uid else annotations_without_a_layer
            )
            self._apply_uid_items_visibility(uid)
        self.update_selection_visuals()
        self._update_scene_rect()
        self.viewport().update()
        return True

    def _build_render_identity(
        self, page: Page, bid_ref: BidRef | None
    ) -> dict[str, object]:
        return {
            "bid_ref": bid_ref,
            "page_uid": page.uid,
            "page_index": page.page_index,
            "image_path": page.image_path or "",
            "overlay_image_path": page.overlay_image_path or "",
            "image_signature": source_file_signature(page.image_path or ""),
            "overlay_signature": source_file_signature(page.overlay_image_path or ""),
            "show_mode": page.image_show_mode,
            "rotation": page.rotation,
            "flip_x": page.flip_x,
            "flip_y": page.flip_y,
            "invert": page.invert,
            "bitonal": page.bitonal,
            "width_pts": page.width_pts,
            "height_pts": page.height_pts,
            "overlay_units_per_sheet_inch": page.overlay_units_per_sheet_inch,
            "overlay_rect": page.overlay_rect,
            "overlay_rotation": page.overlay_rotation,
            "overlay_deskew": page.deskew_rotation_overlay,
        }

    def _identity_change_keeps_view(self, next_identity: dict[str, object]) -> bool:
        current = self._current_render_identity
        if not current or current.keys() != next_identity.keys():
            return False
        return all(
            current[key] == next_identity[key]
            for key in current
            if key not in _VIEW_KEEPING_IDENTITY_KEYS
        )

    def get_coordinate_system(self):
        return self._scene_builder.get_coordinate_system()

    def _page_canvas_color(self) -> QColor:
        page = self._current_page
        if page is None:
            return page_effect_paper_color()
        return page_effect_paper_color(invert=page.invert, bitonal=page.bitonal)

    def _current_handle_background_color(self) -> QColor:
        return self._page_canvas_color()

    def _ost_to_scene_pos(self, ost_x: float, ost_y: float) -> QtCore.QPointF:
        cs = self._scene_builder.get_coordinate_system()
        factor = 72.0 * cs.view_scale / cs.scale_ratio
        return self._pt_to_scene(ost_x * factor, ost_y * factor)

    def _page_scene_rect(self) -> QtCore.QRectF:
        for item in (self._background_item, self._white_canvas_item):
            if item is None or item.scene() is not self._scene:
                continue
            item_rect = item.sceneBoundingRect()
            if not item_rect.isNull():
                return item_rect
        return QtCore.QRectF()

    def _page_reset_scene_rect(self) -> QtCore.QRectF:
        page_rect = self._page_scene_rect()
        if page_rect.isNull() or not page_rect.isValid():
            return page_rect
        return page_rect.adjusted(
            -_SCENE_RECT_MARGIN,
            -_SCENE_RECT_MARGIN,
            _SCENE_RECT_MARGIN,
            _SCENE_RECT_MARGIN,
        )

    def _set_scene_rect_preserving_view_center(self, rect: QtCore.QRectF) -> None:
        current_rect = self._scene.sceneRect()
        if current_rect.isValid() and _rects_nearly_equal(current_rect, rect):
            return
        center = (
            self.get_precise_viewport_scene_center()
            if self._load_view_applied
            else None
        )
        self._scene.setSceneRect(rect)
        if center is not None:
            self.centerOn(center)
        self._update_overlay_move_handle_position()

    def _update_scene_rect(self) -> None:
        rect = QtCore.QRectF()
        scene_items = []
        if self._background_item is not None:
            scene_items.append(self._background_item)
        if self._white_canvas_item is not None:
            scene_items.append(self._white_canvas_item)
        if self._overlay_align_active:
            scene_items.append(self._overlay_move_preview_base_item)
        scene_items.extend(self._takeoff_items)
        scene_items.extend(item for item, _ in self._hotlink_items)
        for item in scene_items:
            if item is None or item.scene() is not self._scene:
                continue
            item_rect = item.sceneBoundingRect()
            if item_rect.isNull():
                continue
            rect = item_rect if rect.isNull() else rect.united(item_rect)
        if rect.isNull():
            self._scene_builder.update_scene_rect(self._scene)
            return
        self._set_scene_rect_preserving_view_center(
            rect.adjusted(
                -_SCENE_RECT_MARGIN,
                -_SCENE_RECT_MARGIN,
                _SCENE_RECT_MARGIN,
                _SCENE_RECT_MARGIN,
            )
        )

    def _capture_view_state_to_page(
        self, page: Page | None, *, allow_pending_load: bool = False
    ) -> None:
        if (
            page is None
            or not self._owns_page_view_state
            or self._current_bid_page_uid != page.uid
        ):
            return
        if (
            not self._load_view_applied and not allow_pending_load
        ) or not self._scene.sceneRect().isValid():
            return
        zoom_fac, cx, cy = self.get_view_state()
        if zoom_fac <= 0:
            return
        page.zoom_fac = zoom_fac
        page.current_x = cx
        page.current_y = cy

    def _publish_current_page_view_state(
        self, *, allow_pending_load: bool = False
    ) -> None:
        page = self._current_page
        self._capture_view_state_to_page(page, allow_pending_load=allow_pending_load)
        if page is None or self._current_bid_page_uid != page.uid:
            return
        if (
            not self._load_view_applied and not allow_pending_load
        ) or not self._scene.sceneRect().isValid():
            return
        state = (
            (page.zoom_fac, page.current_x, page.current_y)
            if self._owns_page_view_state
            else self.get_view_state()
        )
        if state[0] <= 0:
            return
        self.page_view_state_changed.emit(page.uid, *state)

    def set_owns_page_view_state(self, owns: bool) -> None:
        self._owns_page_view_state = bool(owns)

    def set_view_state_for_next_load(
        self, state: tuple[float, float, float] | None
    ) -> None:
        self._pending_load_view_state = state

    def _capture_scroll_state(self) -> None:
        h_scroll = self.horizontalScrollBar()
        v_scroll = self.verticalScrollBar()
        self._saved_scroll_state = (
            h_scroll.value() if h_scroll is not None else 0,
            v_scroll.value() if v_scroll is not None else 0,
        )

    def _restore_scroll_state(self) -> None:
        if self._saved_scroll_state is None:
            return
        h_value, v_value = self._saved_scroll_state
        h_scroll = self.horizontalScrollBar()
        v_scroll = self.verticalScrollBar()
        if h_scroll is not None:
            h_scroll.setValue(h_value)
        if v_scroll is not None:
            v_scroll.setValue(v_value)
        self._saved_scroll_state = None

    def _begin_load_cycle(self, page: Page, preserve_current_view: bool) -> None:
        self._clear_missing_page_file_status()
        self._saved_scroll_state = None
        self._preserved_view_state = None
        self._current_load_token = uuid.uuid4().hex
        if preserve_current_view:
            self._capture_view_state_to_page(page)
            self._capture_scroll_state()
            own_state = self.get_view_state()
            if own_state[0] > 0:
                self._preserved_view_state = own_state
        if self._pending_load_view_state is not None:
            if self._pending_load_view_state[0] > 0:
                self._preserved_view_state = self._pending_load_view_state
            self._pending_load_view_state = None
        if self._preserved_view_state is not None or page.zoom_fac > 0:
            self._load_initial_view_mode = "restore"
        elif self._default_auto_zoom_level > 0:
            self._load_initial_view_mode = "auto_zoom"
        else:
            self._load_initial_view_mode = "fit"
        self._load_geometry_ready = False
        self._load_view_applied = False
        self._load_user_view_changed = False
        self._load_start_view_shown = False
        self._load_waiting_for_visibility = False
        self._load_geometry_notified = False

    def _mark_user_view_changed_during_load(self) -> None:
        if not self._load_view_applied:
            self._load_user_view_changed = True

    def _mark_load_geometry_ready(self) -> None:
        self._update_scene_rect()
        self._load_geometry_ready = True
        self._complete_current_page_render_loading()
        if not self._load_geometry_notified:
            self._load_geometry_notified = True
            self.page_geometry_ready.emit()
        self._finalize_page_load_if_ready()

    def _view_state_to_restore(self) -> tuple[float, float, float]:
        if self._preserved_view_state is not None:
            return self._preserved_view_state
        page = self._current_page
        return page.zoom_fac, page.current_x, page.current_y

    def _apply_current_view_contract(self, consume_scroll_state: bool) -> None:
        if (
            self._load_initial_view_mode == "restore"
            and self._current_page is not None
            and self._view_state_to_restore()[0] > 0
        ):
            if not self.restore_view_state(*self._view_state_to_restore()):
                self.fit_to_page()
            elif consume_scroll_state:
                self._restore_scroll_state()
        elif self._load_initial_view_mode == "auto_zoom":
            self.set_zoom_percent(self._default_auto_zoom_level)
        else:
            self.fit_to_page()

    def _apply_loading_view_contract(self) -> None:
        if (
            self._load_view_applied
            or not self.isVisible()
            or not self._scene.sceneRect().isValid()
            or (self._load_user_view_changed and self._load_start_view_shown)
        ):
            return
        self._load_start_view_shown = True
        self._load_user_view_changed = False
        self._apply_current_view_contract(consume_scroll_state=False)

    def _apply_pending_visible_view_state(self) -> None:
        if (
            self._applying_pending_visible_view_state
            or self._load_view_applied
            or not self.isVisible()
            or not self.viewport().size().isValid()
        ):
            return
        self._applying_pending_visible_view_state = True
        try:
            self._apply_loading_view_contract()
            self._finalize_page_load_if_ready()
        finally:
            self._applying_pending_visible_view_state = False

    def _finalize_page_load_if_ready(self) -> bool:
        if not self._load_geometry_ready or self._load_view_applied:
            return False
        if not self.isVisible():
            self._load_waiting_for_visibility = True
            return False
        self._load_waiting_for_visibility = False
        if self._load_user_view_changed:
            self._saved_scroll_state = None
        else:
            self._apply_current_view_contract(consume_scroll_state=True)
        self._saved_scroll_state = None
        self._preserved_view_state = None
        self._load_view_applied = True
        if self._uses_dynamic_tile_coverage():
            self._update_tile_coverage(self.transform().m11())
        self.page_fully_loaded.emit()
        return True

    def _finalize_queued_page_load_if_valid(self) -> None:
        if isValid(self):
            self._finalize_page_load_if_ready()

    @property
    def has_selection(self) -> bool:
        return bool(self._selected_uids)

    @property
    def has_selected_takeoffs(self) -> bool:
        return self._selection_enabled and any(
            uid in self._current_takeoffs for uid in self._selected_uids
        )

    @property
    def has_takeoff_objects(self) -> bool:
        return bool(self._current_takeoffs)

    @property
    def is_rotate_mode_active(self) -> bool:
        return (
            self._cursor_mode in (CURSOR_MODE_ROTATE, CURSOR_MODE_SLOPE_ROTATE)
            or self._rotation_drag_active
        )

    @property
    def is_view_state_stable(self) -> bool:
        return self._load_view_applied and self._scene.sceneRect().isValid()

    def _pdf_text_extraction_cache_key(self):
        source = self._pdf_intelligence_source()
        if source is None:
            return None
        layer, file_path, page_index = source
        try:
            image_mtime = os.path.getmtime(file_path)
        except OSError:
            image_mtime = None
        page = self._current_page
        overlay_units = (
            page.overlay_units_per_sheet_inch
            if layer == PDF_INTELLIGENCE_SOURCE_OVERLAY
            else None
        )
        return (
            page.uid,
            layer,
            file_path,
            image_mtime,
            page_index,
            float(self._pdf_width_pts or page.width_pts or 0.0),
            float(self._pdf_height_pts or page.height_pts or 0.0),
            page.overlay_rect,
            float(page.overlay_rotation),
            float(page.deskew_rotation_overlay),
            overlay_units,
            float(self._scene_scale),
        )

    def _cancel_pdf_text_extraction(self) -> None:
        if self._pdf_text_request_id is None:
            return
        self._rendering_service.cancel_request(self._pdf_text_request_id)
        self._pdf_text_request_id = None
        self._pdf_text_request_source = None

    def _clear_pdf_text_selection(self) -> None:
        self._selected_pdf_text_selection = None
        self._pdf_text_drag_anchor = None
        self._pdf_text_drag_focus = None
        self._clear_pdf_text_highlights()

    def _clear_pdf_text_highlights(self) -> None:
        for item in self._pdf_text_highlight_items:
            if isValid(item) and item.scene() is self._scene:
                self._scene.removeItem(item)
        self._pdf_text_highlight_items = []

    def _clear_pdf_text_cache(self) -> None:
        self._cancel_pdf_text_extraction()
        self._clear_pdf_text_selection()
        self._pdf_text_runs = []
        self._pdf_text_cache_key = None
        self._pdf_text_request_source = None
        self._update_viewport_mouse_tracking()

    def _request_pdf_text_extraction(self) -> None:
        cache_key = self._pdf_text_extraction_cache_key()
        if cache_key is None or cache_key == self._pdf_text_cache_key:
            return
        self._clear_pdf_text_cache()
        self._pdf_text_cache_key = cache_key
        source = self._pdf_intelligence_source()
        if source is None:
            return
        self._pdf_text_request_source = source
        _layer, file_path, page_index = source
        request_id = self._rendering_service.extract_pdf_text_async(
            file_path=file_path,
            page_index=page_index,
            callback=self._on_pdf_text_extracted,
            priority=RenderPriority.PDF_TEXT,
        )
        self._pdf_text_request_id = request_id

    def _on_pdf_text_extracted(self, result) -> None:
        if result.request_id != self._pdf_text_request_id:
            return
        source = self._pdf_text_request_source
        self._pdf_text_request_id = None
        self._pdf_text_request_source = None
        if not result.success or result.image is None:
            self._pdf_text_runs = []
            return
        payload = result.image
        self._pdf_text_runs = self._map_pdf_text_runs(
            payload["text_runs"],
            payload["page_info"],
            source,
            payload.get("visible_origin", (0.0, 0.0)),
        )
        self._update_viewport_mouse_tracking()

    def _map_pdf_text_runs(
        self,
        raw_runs: list,
        page_info: dict,
        source=None,
        visible_origin: tuple = (0.0, 0.0),
    ) -> list[PdfTextRun]:
        page = self._current_page
        if page is None:
            return []
        source_layer = PDF_INTELLIGENCE_SOURCE_MAIN
        if source is not None:
            source_layer = source[0]
        page_width_pts = float(self._pdf_width_pts or page.width_pts or 0.0)
        page_height_pts = float(self._pdf_height_pts or page.height_pts or 0.0)
        if source_layer == PDF_INTELLIGENCE_SOURCE_OVERLAY:
            page_width_pts = 0.0
            page_height_pts = 0.0
            if page_info["pdf_width"] and page_info["pdf_height"]:
                page_width_pts = float(page_info["pdf_width"])
                page_height_pts = float(page_info["pdf_height"])
        if page_width_pts <= 0.0 or page_height_pts <= 0.0:
            return []
        intrinsic_rotation = int(page_info["intrinsic_rotation"] or 0)
        raw_width_pts = page_width_pts
        raw_height_pts = page_height_pts
        if page_info["crop_width_pts"] and page_info["crop_height_pts"]:
            raw_width_pts = float(page_info["crop_width_pts"])
            raw_height_pts = float(page_info["crop_height_pts"])
        elif page_info["media_width_pts"] and page_info["media_height_pts"]:
            raw_width_pts = float(page_info["media_width_pts"])
            raw_height_pts = float(page_info["media_height_pts"])
        mapping = _PdfTextBoxMapping(
            raw_width_pts,
            raw_height_pts,
            intrinsic_rotation,
            self._scene_scale,
            source_layer,
            page_width_pts,
            page_height_pts,
        )
        origin_x, origin_y = visible_origin
        mapped_runs: list[PdfTextRun] = []
        for run in raw_runs:
            rect = self._pdf_text_raw_box_to_page_rect(
                float(run.left) - origin_x,
                float(run.right) - origin_x,
                float(run.bottom) - origin_y,
                float(run.top) - origin_y,
                mapping,
            )
            if rect is None or not run.text:
                continue
            left, top, right, bottom = rect
            chars: list[PdfTextChar] = []
            for raw_char in run.chars:
                char_rect = self._pdf_text_raw_box_to_page_rect(
                    float(raw_char.left) - origin_x,
                    float(raw_char.right) - origin_x,
                    float(raw_char.bottom) - origin_y,
                    float(raw_char.top) - origin_y,
                    mapping,
                )
                if char_rect is None or not raw_char.text:
                    continue
                char_left, char_top, char_right, char_bottom = char_rect
                chars.append(
                    PdfTextChar(
                        left=char_left,
                        top=char_top,
                        right=char_right,
                        bottom=char_bottom,
                        text=str(raw_char.text),
                    )
                )
            if not chars:
                continue
            mapped_runs.append(
                PdfTextRun(
                    left=left,
                    top=top,
                    right=right,
                    bottom=bottom,
                    text=str(run.text),
                    chars=tuple(chars),
                )
            )
        return mapped_runs

    def _pdf_text_raw_box_to_page_rect(
        self,
        left: float,
        right: float,
        bottom: float,
        top: float,
        mapping: _PdfTextBoxMapping,
    ) -> tuple[float, float, float, float] | None:
        if right <= left or top <= bottom:
            return None
        raw_width_pts = mapping.raw_width_pts
        raw_height_pts = mapping.raw_height_pts
        intrinsic_rotation = mapping.intrinsic_rotation
        corners = (
            self._pdf_raw_point_to_page_point(
                left, bottom, raw_width_pts, raw_height_pts, intrinsic_rotation
            ),
            self._pdf_raw_point_to_page_point(
                right, bottom, raw_width_pts, raw_height_pts, intrinsic_rotation
            ),
            self._pdf_raw_point_to_page_point(
                left, top, raw_width_pts, raw_height_pts, intrinsic_rotation
            ),
            self._pdf_raw_point_to_page_point(
                right, top, raw_width_pts, raw_height_pts, intrinsic_rotation
            ),
        )
        if mapping.source_layer == PDF_INTELLIGENCE_SOURCE_OVERLAY:
            corners = tuple(
                self._pdf_intelligence_point_to_page_point(
                    mapping.source_layer,
                    x,
                    y,
                    mapping.source_width_pts,
                    mapping.source_height_pts,
                )
                for x, y in corners
            )
        xs = [point[0] * mapping.view_scale for point in corners]
        ys = [point[1] * mapping.view_scale for point in corners]
        return min(xs), min(ys), max(xs), max(ys)

    def _pdf_text_page_local_point(self, scene_pos: QtCore.QPointF) -> QtCore.QPointF:
        page_transform = self._current_page_transform()
        if page_transform is None:
            return scene_pos
        inverse, ok = page_transform.inverted()
        return inverse.map(scene_pos) if ok else scene_pos

    def _pdf_text_run_at(self, scene_pos: QtCore.QPointF) -> PdfTextRun | None:
        if (
            not self._selection_enabled
            or not self._pdf_text_runs
            or self._cursor_mode != CURSOR_MODE_SELECT
        ):
            return None
        local = self._pdf_text_page_local_point(scene_pos)
        for run in reversed(self._pdf_text_runs):
            if run.contains(local.x(), local.y()):
                return run
        return None

    def _pdf_text_char_at(self, scene_pos: QtCore.QPointF) -> tuple[int, int] | None:
        if (
            not self._selection_enabled
            or not self._pdf_text_runs
            or self._cursor_mode != CURSOR_MODE_SELECT
        ):
            return None
        local = self._pdf_text_page_local_point(scene_pos)
        for run_index in range(len(self._pdf_text_runs) - 1, -1, -1):
            run = self._pdf_text_runs[run_index]
            if not run.contains(local.x(), local.y()):
                continue
            for char_index in range(len(run.chars) - 1, -1, -1):
                if run.chars[char_index].contains(local.x(), local.y()):
                    return run_index, char_index
        return None

    def select_pdf_text_at(self, scene_pos: QtCore.QPointF) -> bool:
        char_ref = self._pdf_text_char_at(scene_pos)
        if char_ref is None:
            self._clear_pdf_text_selection()
            return False
        return self._show_pdf_text_char_selection(char_ref)

    def _pdf_text_selection_between(
        self, anchor: tuple[int, int], focus: tuple[int, int]
    ) -> PdfTextSelection | None:
        start_run, start_char = anchor
        end_run, end_char = focus
        if (end_run, end_char) < (start_run, start_char):
            start_run, start_char, end_run, end_char = (
                end_run,
                end_char,
                start_run,
                start_char,
            )
        if start_run < 0 or end_run >= len(self._pdf_text_runs):
            return None
        text_parts: list[str] = []
        rects: list[PdfTextRect] = []
        for run_index in range(start_run, end_run + 1):
            run = self._pdf_text_runs[run_index]
            first_char = start_char if run_index == start_run else 0
            last_char = end_char if run_index == end_run else len(run.chars) - 1
            if first_char < 0 or last_char >= len(run.chars) or first_char > last_char:
                continue
            selected_chars = run.chars[first_char : last_char + 1]
            text = "".join(char.text for char in selected_chars)
            if text:
                text_parts.append(text)
            rects.append(
                PdfTextRect(
                    left=min(char.left for char in selected_chars),
                    top=min(char.top for char in selected_chars),
                    right=max(char.right for char in selected_chars),
                    bottom=max(char.bottom for char in selected_chars),
                )
            )
        selected_text = " ".join(part for part in text_parts if part)
        if not selected_text or not rects:
            return None
        return PdfTextSelection(selected_text, tuple(rects))

    def _show_pdf_text_char_selection(self, char_ref: tuple[int, int]) -> bool:
        selection = self._pdf_text_selection_between(char_ref, char_ref)
        if selection is None:
            self._clear_pdf_text_selection()
            return False
        self._show_pdf_text_selection(selection)
        return True

    def _begin_pdf_text_selection(self, scene_pos: QtCore.QPointF) -> bool:
        char_ref = self._pdf_text_char_at(scene_pos)
        if char_ref is None:
            return False
        self._pdf_text_drag_anchor = char_ref
        self._pdf_text_drag_focus = char_ref
        return self._show_pdf_text_char_selection(char_ref)

    def _update_pdf_text_selection_drag(self, scene_pos: QtCore.QPointF) -> bool:
        if self._pdf_text_drag_anchor is None:
            return False
        char_ref = self._pdf_text_char_at(scene_pos)
        if char_ref is None:
            return True
        self._pdf_text_drag_focus = char_ref
        selection = self._pdf_text_selection_between(
            self._pdf_text_drag_anchor, self._pdf_text_drag_focus
        )
        if selection is not None:
            self._show_pdf_text_selection(selection)
        return True

    def _finish_pdf_text_selection_drag(self) -> bool:
        if self._pdf_text_drag_anchor is None:
            return False
        self._pdf_text_drag_anchor = None
        self._pdf_text_drag_focus = None
        return self._selected_pdf_text_selection is not None

    def has_selected_pdf_text(self) -> bool:
        selection = self._selected_pdf_text_selection
        return selection is not None and not selection.is_empty

    def _show_pdf_text_selection(self, selection: PdfTextSelection) -> None:
        self._clear_pdf_text_highlights()
        self._selected_pdf_text_selection = selection
        page_transform = self._current_page_transform()
        for rect in selection.rects:
            item = QGraphicsRectItem(
                QtCore.QRectF(
                    rect.left,
                    rect.top,
                    max(0.0, rect.right - rect.left),
                    max(0.0, rect.bottom - rect.top),
                )
            )
            item.setPen(QPen(Qt.PenStyle.NoPen))
            item.setBrush(QBrush(QColor(80, 140, 255, 80)))
            item.setZValue(PDF_TEXT_SELECTION_Z)
            if page_transform is not None:
                item.setTransform(page_transform)
            self._scene.addItem(item)
            self._pdf_text_highlight_items.append(item)

    def copy_selected_pdf_text(self) -> bool:
        selection = self._selected_pdf_text_selection
        if selection is None or selection.is_empty:
            return False
        QApplication.clipboard().setText(selection.text)
        return True

    @property
    def place_condition_uid(self) -> str | None:
        return self._place_session_uid

    @property
    def backout_mode_active(self) -> bool:
        return self._backout_mode_active

    @property
    def snap_increments(self) -> float:
        return self._snap_increments

    def get_takeoff(self, uid: str):
        return self._current_takeoffs.get(uid)

    def backout_parent_candidate_uid(self) -> str | None:
        if len(self._selected_uids) != 1:
            return None
        uid = next(iter(self._selected_uids))
        return self._valid_backout_parent_uid(uid)

    def is_backout_context_valid(self) -> bool:
        if not (
            self._backout_mode_active
            and self._backout_parent_uid
            and self._backout_active_uid
        ):
            return False
        parent_uid = self._valid_backout_parent_uid(self._backout_parent_uid)
        if parent_uid != self._backout_parent_uid:
            return False
        parent = self._current_takeoffs.get(parent_uid)
        return bool(parent and parent.condition_uid == self._backout_active_uid)

    def _valid_backout_parent_uid(self, parent_uid: str | None) -> str | None:
        if not parent_uid:
            return None
        takeoff = self._current_takeoffs.get(parent_uid)
        if not takeoff or takeoff.is_hole:
            return None
        condition = self._current_conditions.get(takeoff.condition_uid)
        if not condition or not condition.is_area:
            return None
        if not condition.layer_visible:
            return None
        cs = self._scene_builder.get_coordinate_system()
        parent_pos = cs.parse_position(takeoff.position)
        if not parent_pos or len(parent_pos) < _MIN_AREA_POSITION_LENGTH:
            return None
        return takeoff.uid

    def _cancel_backout_if_invalid(self) -> None:
        has_backout_state = bool(
            self._backout_mode_active
            or self._backout_parent_uid
            or self._backout_active_uid
        )
        if has_backout_state and not self.is_backout_context_valid():
            self._clear_backout_state()

    def get_annotation(self, uid: str):
        return self._current_annotations.get(uid)

    def _restore_annotation_positions(self, changes: list) -> bool:
        changed = False
        for db_uid, ann_type, old_pos, _new_pos in changes:
            if not old_pos:
                continue
            for key in self.find_annotation_keys_by_uid_type({(db_uid, ann_type)}):
                ann = self._current_annotations.get(key)
                if ann is None:
                    continue
                ann.position = list(old_pos)
                changed = True
        return changed

    def _restore_annotation_properties(self, changes: list) -> bool:
        changed = False
        for db_uid, ann_type, old_props, _new_props in changes:
            if not old_props:
                continue
            for key in self.find_annotation_keys_by_uid_type({(db_uid, ann_type)}):
                ann = self._current_annotations.get(key)
                if ann is None:
                    continue
                ann.properties.update(dict(old_props))
                if "FontColor" in old_props:
                    ann.color = int_color_to_hex(int(old_props["FontColor"] or 0))
                changed = True
        return changed

    def _restore_annotation_styles(self, changes: list) -> bool:
        changed = False
        for db_uid, ann_type, old_style, _new_style in changes:
            if not old_style:
                continue
            for key in self.find_annotation_keys_by_uid_type({(db_uid, ann_type)}):
                ann = self._current_annotations.get(key)
                if ann is None:
                    continue
                if "Color" in old_style:
                    ann.color = str(old_style["Color"])
                    if ann.is_text or ann.is_dimension:
                        ann.properties["FontColor"] = hex_color_to_int(ann.color)
                if "Width" in old_style:
                    ann.width = float(old_style["Width"])
                changed = True
        return changed

    def restore_flushed_positions(
        self, takeoff_changes: list, ann_changes: list
    ) -> None:
        changed = False
        for uid, old_pos, _new_pos in takeoff_changes:
            takeoff = self._current_takeoffs.get(uid)
            if takeoff is None or not old_pos:
                continue
            takeoff.position = list(old_pos)
            changed = True
        changed = self._restore_annotation_positions(ann_changes) or changed
        if changed:
            self._rebuild_current_overlays_from_model()

    def restore_flushed_rotations(self, rotation_changes: list) -> None:
        changed = False
        for uid, old_rotation, _new_rotation in rotation_changes:
            takeoff = self._current_takeoffs.get(uid)
            if takeoff is None or old_rotation is None:
                continue
            takeoff.rotation = old_rotation
            changed = True
        if changed:
            self._rebuild_current_overlays_from_model()

    def restore_condition_text_properties(self, changes: list) -> None:
        changed = False
        for takeoff_uid, _label_kind, old_props, _new_props in changes:
            takeoff = self._current_takeoffs.get(takeoff_uid)
            if takeoff is None or not old_props:
                continue
            self._apply_takeoff_text_style_values(takeoff, dict(old_props))
            changed = True
        if changed:
            self._rebuild_current_overlays_from_model()

    def restore_annotation_text_properties(self, changes: list) -> None:
        if self._restore_annotation_properties(changes):
            self._rebuild_current_overlays_from_model()

    def restore_annotation_styles(self, changes: list) -> None:
        if self._restore_annotation_styles(changes):
            self._rebuild_current_overlays_from_model()

    def shows_plan_change(self, kind: str, change: tuple) -> bool:
        *identity, _target, shown = change
        if shown is None:
            return False
        if kind.startswith("takeoff_"):
            takeoff = self._current_takeoffs.get(str(identity[0]))
            return takeoff is not None and self._takeoff_shows(kind, takeoff, shown)
        return any(
            self._annotation_shows(kind, self._current_annotations[key], shown)
            for key in self.find_annotation_keys_by_uid_type({tuple(identity)})
        )

    def _takeoff_shows(self, kind: str, takeoff: Takeoff, shown) -> bool:
        if kind == "takeoff_position":
            return list(takeoff.position) == list(shown)
        if kind == "takeoff_rotation":
            return takeoff.rotation == shown
        return all(
            self._takeoff_text_style_value(takeoff, key) == value
            for key, value in shown.items()
        )

    def _annotation_shows(self, kind: str, annotation: BidAnnotation, shown) -> bool:
        if kind == "annotation_position":
            return list(annotation.position) == list(shown)
        return self._annotation_values(kind, annotation, shown) == shown

    def _annotation_values(self, kind: str, annotation: BidAnnotation, keys) -> dict:
        if kind == "annotation_style":
            values = {"Color": annotation.color, "Width": annotation.width}
        else:
            values = {
                **annotation.properties,
                "FontColor": self._annotation_font_color_int(annotation),
            }
        return {key: values.get(key) for key in keys}

    def _rebuild_current_overlays_from_model(self) -> None:
        if self._current_page is None:
            return
        self._refresh_overlays(
            self._current_page,
            list(self._current_takeoffs.values()),
            self._current_conditions,
            self._current_color_map,
            list(self._current_annotations.values()),
            self._current_page_area_selections,
            self._current_bid_ref,
        )
        self._update_scene_rect()
        self.viewport().update()

    def _force_reload_current_page_visuals(self) -> bool:
        page = self._current_page
        if page is None:
            return False
        return self._load_page_impl(
            page,
            list(self._current_takeoffs.values()),
            self._current_conditions,
            self._current_color_map,
            self._current_bid_ref,
            list(self._current_annotations.values()),
            self._current_page_area_selections,
            force_visual_reload=True,
        )

    def find_annotation_keys_by_uid_type(self, uid_type_set: set) -> set:
        return {
            key
            for key, ann in self._current_annotations.items()
            if (ann.uid, ann.annotation_type) in uid_type_set
        }

    def reset_ctrl_held(self) -> None:
        if self._ctrl_held:
            self._ctrl_held = False
            self._update_cursor()

    def set_annotation_only_selection(self, enabled: bool) -> None:
        self._annotation_only_selection = enabled

    def set_zoom_cursor(self, cursor: QCursor) -> None:
        self._zoom_cursor = cursor

    def set_rotate_cursor(self, cursor: QCursor) -> None:
        self._rotate_cursor = cursor

    def set_move_overlay_cursor(self, cursor: QCursor) -> None:
        self._move_overlay_cursor = cursor

    def set_overlay_rect_save_handler(
        self,
        handler: Callable[[tuple[float, float, float, float]], bool],
    ) -> None:
        self._overlay_rect_save_handler = handler

    def set_selection_enabled(self, enabled: bool) -> None:
        self._selection_enabled = enabled
        if not enabled:
            if self.is_text_annotation_inline_edit_active():
                self.clear_selection_items()
                had_selection = bool(self._selected_uids)
                self._selected_uids.clear()
                if had_selection:
                    self.takeoff_selection_changed.emit([])
                return
            self._clear_text_selection()
            self.clear_selection()

    def set_editing_enabled(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if self._editing_enabled == enabled:
            return
        self._editing_enabled = enabled
        if enabled:
            return
        self._finish_active_inline_text_edit(commit=False)
        self.cancel_overlay_move_mode(restore_preview=True)
        self.finish_intelligent_paste_placement()
        self.cancel_paste_backout()
        self.cancel_place_mode()
        self._cancel_active_drag_interaction(restore_preview=True)
        if self._cancel_rotation_drag_interaction():
            self._rebuild_current_overlays_from_model()
        self._remove_rotate_handle()
        self._discard_unflushed_geometry_edits()
        self._rebuild_current_overlays_from_model()

    def _discard_unflushed_geometry_edits(self) -> None:
        for uid, position in self._position_before_edit.items():
            takeoff = self._current_takeoffs.get(uid)
            if takeoff is not None:
                takeoff.position = list(position)
                continue
            annotation = self._current_annotations.get(uid)
            if annotation is not None:
                annotation.position = list(position)
        for uid, rotation in self._rotation_before_edit.items():
            takeoff = self._current_takeoffs.get(uid)
            if takeoff is not None:
                takeoff.rotation = rotation
        self._dirty_positions.clear()
        self._dirty_ann_positions.clear()
        self._position_before_edit.clear()
        self._dirty_rotations.clear()
        self._rotation_before_edit.clear()
        self._keyboard_move_dirty = False

    def prepare_for_authoritative_refresh(self) -> None:
        self._finish_active_inline_text_edit(commit=False)
        self.cancel_overlay_move_mode(restore_preview=True)
        self._cancel_active_drag_interaction(restore_preview=True)
        self._cancel_rotation_drag_interaction()
        self._discard_unflushed_geometry_edits()
        self.finish_intelligent_paste_placement()
        self.cancel_paste_backout()
        if self._place_session_uid is not None:
            self.clear_place_preview()
            self._reset_place_session_state()
        if self._annotation_place_type is not None:
            self.clear_place_preview()
            self._annotation_place_points = []
            self._annotation_place_dragging = False
            self._annotation_area_rect_dragging = False
            self._set_area_placement_in_progress(False)
        if self._panning:
            self._finish_pan_interaction()
        self.reset_ctrl_held()
        self._last_mouse_vp_pos = None
        self._update_cursor()
        self._rebuild_current_overlays_from_model()

    def set_roping_selection_method(self, method: str) -> None:
        self._roping_selection_method = (
            "inclusive" if method == "inclusive" else "touching"
        )

    def set_inactive_object_color(self, color: str) -> None:
        self._inactive_object_color = color

    def set_disable_high_resolution_images(self, disabled: bool) -> None:
        disabled = bool(disabled)
        if self._disable_high_resolution_images == disabled:
            return
        self._disable_high_resolution_images = disabled
        self.refresh_current_render_quality()

    def refresh_current_render_quality(self) -> None:
        if not self._current_page:
            return
        self._clear_tiles()
        self._cancel_optional_base_correction()
        if not self._uses_dynamic_tile_coverage():
            self.viewport().update()
            return
        if self._disable_high_resolution_images and not self._uses_overlay_pdf_tiles():
            if (
                self._background_item is not None
                and not self._is_composite_mode
                and abs(self._base_raster_scale - INTERACTIVE_PDF_RENDER_SCALE)
                > _RASTER_SCALE_TOLERANCE
            ):
                self._request_optional_base_correction(
                    INTERACTIVE_PDF_RENDER_SCALE,
                    self._advance_render_generation(),
                )
            self.viewport().update()
            return
        self._update_tile_coverage(self.transform().m11())
        self.viewport().update()

    def set_intelligent_paste_enabled(self, enabled: bool) -> None:
        self._intelligent_paste_enabled = bool(enabled)
        if not enabled:
            self.finish_intelligent_paste_placement()

    @property
    def intelligent_paste_enabled(self) -> bool:
        return self._intelligent_paste_enabled

    def set_geometry_edit_lease_pending(self, uids: set[str]) -> None:
        if not uids:
            self._transform_waiting_for_lease = None
        self._geometry_edit_lease_required = True
        self._geometry_edit_lease_uids = set()
        self._project_edit_lease()

    def set_geometry_edit_lease_granted(self, uids: set[str]) -> None:
        self._geometry_edit_lease_required = True
        self._geometry_edit_lease_uids = {str(uid) for uid in uids if uid}
        self._project_edit_lease()
        waiting = self._transform_waiting_for_lease
        self._transform_waiting_for_lease = None
        if waiting is not None and waiting[0] == self._selected_uids:
            self._transform_selected_takeoffs(*waiting[1:])

    def disable_geometry_edit_leasing(self) -> None:
        self._transform_waiting_for_lease = None
        self._geometry_edit_lease_required = False
        self._geometry_edit_lease_uids.clear()
        self._project_edit_lease()

    def request_geometry_edit_lease(self, uids: set[str]) -> bool:
        requested = {str(uid) for uid in uids if uid}
        self.geometry_edit_lease_requested.emit(sorted(requested))
        return bool(
            not self._geometry_edit_lease_required
            or requested.issubset(self._geometry_edit_lease_uids)
        )

    def _on_selection_changed(self) -> None:
        self._selection_revision += 1
        waiting = self._inline_edit_waiting_for_lease
        if waiting is not None and waiting[1] not in self._selected_uids:
            self._inline_edit_waiting_for_lease = None
        transform = self._transform_waiting_for_lease
        if transform is not None and transform[0] != self._selected_uids:
            self._transform_waiting_for_lease = None
        pending_uids = set(self._intelligent_paste_pending_uids)
        if pending_uids and not pending_uids.issubset(self._selected_uids):
            self.finish_intelligent_paste_placement()
        if (
            self._selected_text_annotation_uid is not None
            and self._selected_text_annotation_uid not in self._selected_uids
        ):
            self._clear_text_selection()

    @property
    def selection_revision(self) -> int:
        return self._selection_revision

    def begin_deferred_selection(self) -> int:
        self._selection_revision += 1
        return self._selection_revision

    def _current_mouse_scene_position(self) -> QtCore.QPointF | None:
        if self._last_mouse_vp_pos is not None:
            return self.mapToScene(self._last_mouse_vp_pos)
        return self._viewport_center_pixel_scene_pos()

    def current_mouse_ost_position(self) -> tuple[float, float] | None:
        scene_pos = self._current_mouse_scene_position()
        if scene_pos is None:
            return None
        ost_pos = self._scene_pos_to_ost(scene_pos)
        return ost_pos.x(), ost_pos.y()

    def mark_intelligent_paste_drag_pending(
        self,
        pasted_uids: list,
        source_anchor_ost: tuple[float, float],
        pasted_anchor_ost: tuple[float, float] | None = None,
    ) -> bool:
        if (
            not self._editing_enabled
            or not self._intelligent_paste_enabled
            or not pasted_uids
        ):
            return False
        self.finish_intelligent_paste_placement(clear_pending=False)
        self._intelligent_paste_pending_uids = [str(uid) for uid in pasted_uids]
        self._intelligent_paste_pending_source_anchor_ost = (
            float(source_anchor_ost[0]),
            float(source_anchor_ost[1]),
        )
        self._intelligent_paste_pending_pasted_anchor_ost = (
            None
            if pasted_anchor_ost is None
            else (float(pasted_anchor_ost[0]), float(pasted_anchor_ost[1]))
        )
        return True

    def _guessed_intelligent_paste_anchor(
        self, drag_positions: dict[str, list[float]]
    ) -> tuple[float, float] | None:
        for uid in self._intelligent_paste_pending_uids:
            pos = drag_positions.get(uid)
            if not pos:
                continue
            annotation = self._current_annotations.get(uid)
            anchor = position_paste_anchor(
                pos, bool(annotation is not None and annotation.is_ink)
            )
            if anchor is not None:
                return anchor
        return None

    def begin_intelligent_paste_drag_if_pending(
        self, drag_positions: dict[str, list[float]]
    ) -> bool:
        if (
            not self._intelligent_paste_enabled
            or not self._intelligent_paste_pending_uids
            or self._intelligent_paste_pending_source_anchor_ost is None
        ):
            return False
        drag_uids = set(drag_positions)
        pending_uids = set(self._intelligent_paste_pending_uids)
        if not pending_uids.issubset(drag_uids):
            self.finish_intelligent_paste_placement()
            return False
        drag_start_positions = {}
        anchor_position = (
            self._intelligent_paste_pending_pasted_anchor_ost
            or self._guessed_intelligent_paste_anchor(drag_positions)
        )
        if anchor_position is None:
            self.finish_intelligent_paste_placement()
            return False
        for uid in self._intelligent_paste_pending_uids:
            pos = drag_positions.get(uid)
            if not pos or len(pos) < _POINT_COORDINATE_COUNT:
                continue
            drag_start_positions[uid] = [float(value) for value in pos]
        if not drag_start_positions:
            self.finish_intelligent_paste_placement()
            return False
        self._intelligent_paste_active = True
        self._intelligent_paste_source_anchor_ost = (
            self._intelligent_paste_pending_source_anchor_ost
        )
        self._intelligent_paste_anchor_start_ost = (
            float(anchor_position[0]),
            float(anchor_position[1]),
        )
        self._intelligent_paste_drag_positions_start_ost = drag_start_positions
        self._intelligent_paste_pending_uids = []
        self._intelligent_paste_pending_source_anchor_ost = None
        self._intelligent_paste_pending_pasted_anchor_ost = None
        self._clear_intelligent_paste_guides()
        return True

    def finish_intelligent_paste_placement(self, clear_pending: bool = True) -> None:
        if clear_pending:
            self._intelligent_paste_pending_uids = []
            self._intelligent_paste_pending_source_anchor_ost = None
            self._intelligent_paste_pending_pasted_anchor_ost = None
        self._intelligent_paste_active = False
        self._intelligent_paste_source_anchor_ost = None
        self._intelligent_paste_anchor_start_ost = None
        self._intelligent_paste_drag_positions_start_ost = {}
        self._intelligent_paste_guided_ost_axes = (False, False)
        self._clear_intelligent_paste_guides()

    def _clear_intelligent_paste_guides(self) -> None:
        for item in self._intelligent_paste_guide_items:
            if item.scene() is self._scene:
                self._scene.removeItem(item)
        self._intelligent_paste_guide_items.clear()

    def _set_intelligent_paste_guides(
        self, show_x_axis: bool, show_y_axis: bool, ost_dx: float, ost_dy: float
    ) -> None:
        self._clear_intelligent_paste_guides()
        if not (show_x_axis or show_y_axis):
            return
        rect = self._page_scene_rect()
        if rect.isNull() or not rect.isValid():
            rect = self._scene.sceneRect()
        if rect.isNull() or not rect.isValid():
            return
        bounds_scene = self._intelligent_paste_preview_bounds_scene(ost_dx, ost_dy)
        if bounds_scene is None:
            return
        guide_specs = []
        if show_x_axis:
            guide_specs.extend(
                (
                    (rect.left(), bounds_scene.top(), rect.right(), bounds_scene.top()),
                    (
                        rect.left(),
                        bounds_scene.bottom(),
                        rect.right(),
                        bounds_scene.bottom(),
                    ),
                )
            )
        if show_y_axis:
            guide_specs.extend(
                (
                    (
                        bounds_scene.left(),
                        rect.top(),
                        bounds_scene.left(),
                        rect.bottom(),
                    ),
                    (
                        bounds_scene.right(),
                        rect.top(),
                        bounds_scene.right(),
                        rect.bottom(),
                    ),
                )
            )
        if not guide_specs:
            return
        pen = QPen(QColor(_INTELLIGENT_PASTE_GUIDE_HEX))
        pen.setStyle(Qt.PenStyle.DashLine)
        pen.setWidthF(1.0)
        pen.setCosmetic(True)
        for x1, y1, x2, y2 in guide_specs:
            line = QGraphicsLineItem(x1, y1, x2, y2)
            line.setPen(pen)
            line.setZValue(1000)
            self._scene.addItem(line)
            self._intelligent_paste_guide_items.append(line)

    def _intelligent_paste_preview_bounds_scene(
        self, ost_dx: float, ost_dy: float
    ) -> QtCore.QRectF | None:
        min_x = min_y = max_x = max_y = None
        preview_positions = self._compute_group_translation_positions(
            self._intelligent_paste_drag_positions_start_ost,
            ost_dx,
            ost_dy,
        )
        for uid, preview_pos in preview_positions.items():
            ann = self._current_annotations.get(uid)
            start = 1 if ann and ann.is_ink and len(preview_pos) % 2 == 1 else 0
            for i in range(start, len(preview_pos) - 1, 2):
                point = self._ost_to_scene_pos(preview_pos[i], preview_pos[i + 1])
                if min_x is None:
                    min_x = max_x = point.x()
                    min_y = max_y = point.y()
                else:
                    min_x = min(min_x, point.x())
                    min_y = min(min_y, point.y())
                    max_x = max(max_x, point.x())
                    max_y = max(max_y, point.y())
        if min_x is None:
            return None
        return QtCore.QRectF(
            QtCore.QPointF(min_x, min_y),
            QtCore.QPointF(max_x, max_y),
        ).normalized()

    def _snapped_intelligent_paste_delta(
        self, ost_dx: float, ost_dy: float, snap_x_axis: bool, snap_y_axis: bool
    ) -> tuple[float, float]:
        if self._page_transform_swaps_axes():
            snap_x_axis, snap_y_axis = snap_y_axis, snap_x_axis
        source_x, source_y = self._intelligent_paste_source_anchor_ost
        anchor_x, anchor_y = self._intelligent_paste_anchor_start_ost
        candidate_x = anchor_x + ost_dx
        candidate_y = anchor_y + ost_dy
        if snap_x_axis:
            ost_dy += source_y - candidate_y
        if snap_y_axis:
            ost_dx += source_x - candidate_x
        self._intelligent_paste_guided_ost_axes = (snap_y_axis, snap_x_axis)
        return ost_dx, ost_dy

    def intelligent_paste_guided_axes(self) -> tuple[bool, bool]:
        if not self._intelligent_paste_active:
            return False, False
        return self._intelligent_paste_guided_ost_axes

    def _page_transform_swaps_axes(self) -> bool:
        transform = self._current_page_transform()
        return transform is not None and abs(transform.m11()) < abs(transform.m12())

    def apply_intelligent_paste_axis_snap(
        self, ost_dx: float, ost_dy: float
    ) -> tuple[float, float]:
        if (
            not self._intelligent_paste_active
            or self._intelligent_paste_source_anchor_ost is None
            or self._intelligent_paste_anchor_start_ost is None
        ):
            return ost_dx, ost_dy
        source_x, source_y = self._intelligent_paste_source_anchor_ost
        anchor_x, anchor_y = self._intelligent_paste_anchor_start_ost
        candidate_x = anchor_x + ost_dx
        candidate_y = anchor_y + ost_dy
        source_scene = self._ost_to_scene_pos(source_x, source_y)
        candidate_scene = self._ost_to_scene_pos(candidate_x, candidate_y)
        source_vp = self.mapFromScene(source_scene)
        candidate_vp = self.mapFromScene(candidate_scene)
        snap_x_axis = abs(candidate_vp.y() - source_vp.y()) <= (
            _INTELLIGENT_PASTE_AXIS_SNAP_PX
        )
        snap_y_axis = abs(candidate_vp.x() - source_vp.x()) <= (
            _INTELLIGENT_PASTE_AXIS_SNAP_PX
        )
        ost_dx, ost_dy = self._snapped_intelligent_paste_delta(
            ost_dx, ost_dy, snap_x_axis, snap_y_axis
        )
        self._set_intelligent_paste_guides(snap_x_axis, snap_y_axis, ost_dx, ost_dy)
        return ost_dx, ost_dy

    def set_advanced_mouse_controls_enabled(self, enabled: bool) -> None:
        self._advanced_mouse_controls_enabled = bool(enabled)
        if not enabled:
            self.reset_ctrl_held()
            self._zoom_press_ctrl = False

    def set_default_auto_zoom_level(self, percent: int) -> None:
        self._default_auto_zoom_level = max(0, min(1600, int(percent)))

    def set_full_window_crosshairs(
        self, enabled: bool, color: str, line_thickness: int
    ) -> None:
        self._use_full_window_crosshairs = bool(enabled)
        self._crosshair_color = str(color)
        self._crosshair_line_thickness = int(line_thickness)
        self._update_viewport_mouse_tracking()

    def _cursor_mode_needs_passive_mouse_tracking(self) -> bool:
        return self._cursor_mode in PASSIVE_MOUSE_TRACKING_CURSOR_MODES

    def _update_viewport_mouse_tracking(self) -> None:
        viewport = self.viewport()
        if viewport is None:
            return
        viewport.setMouseTracking(
            self._use_full_window_crosshairs
            or self._cursor_mode_needs_passive_mouse_tracking()
        )
        viewport.update()

    def set_mouse_snap_angles(self, unpressed_angle: int, pressed_angle: int) -> None:
        self._mouse_unpressed_snap_angle = int(unpressed_angle)
        self._mouse_pressed_snap_angle = int(pressed_angle)

    def set_snap_preferences(
        self,
        *,
        snap_to_grid_enabled: bool,
        snap_to_grid_threshold_px: int,
        snap_to_pdf_lines_enabled: bool,
        snap_to_pdf_lines_threshold_px: int,
        snap_to_takeoffs_enabled: bool,
        snap_to_takeoffs_threshold_px: int,
        snap_to_right_angle_enabled: bool,
        snap_to_right_angle_threshold_px: int,
    ) -> None:
        self._snap_to_grid_enabled = bool(snap_to_grid_enabled)
        self._snap_to_grid_threshold_px = int(snap_to_grid_threshold_px)
        self._snap_to_pdf_lines_enabled = bool(snap_to_pdf_lines_enabled)
        self._snap_to_pdf_lines_threshold_px = int(snap_to_pdf_lines_threshold_px)
        self._snap_to_takeoffs_enabled = bool(snap_to_takeoffs_enabled)
        self._snap_to_takeoffs_threshold_px = int(snap_to_takeoffs_threshold_px)
        self._snap_to_right_angle_enabled = bool(snap_to_right_angle_enabled)
        self._snap_to_right_angle_threshold_px = int(snap_to_right_angle_threshold_px)

    def drawForeground(self, painter: QPainter, rect: QtCore.QRectF) -> None:
        super().drawForeground(painter, rect)
        if (
            not self._use_full_window_crosshairs
            or self._cursor_mode != CURSOR_MODE_PLACE
            or self._last_mouse_vp_pos is None
        ):
            return
        viewport = self.viewport()
        if viewport is None or not viewport.rect().contains(self._last_mouse_vp_pos):
            return
        scene_pos = self.mapToScene(self._last_mouse_vp_pos)
        visible_rect = self.mapToScene(viewport.rect()).boundingRect()
        if not visible_rect.isValid():
            return
        pen = QPen(QColor(self._crosshair_color))
        pen.setWidthF(float(self._crosshair_line_thickness))
        pen.setCosmetic(True)
        painter.save()
        painter.setPen(pen)
        painter.drawLine(
            QtCore.QPointF(visible_rect.left(), scene_pos.y()),
            QtCore.QPointF(visible_rect.right(), scene_pos.y()),
        )
        painter.drawLine(
            QtCore.QPointF(scene_pos.x(), visible_rect.top()),
            QtCore.QPointF(scene_pos.x(), visible_rect.bottom()),
        )
        painter.restore()

    def selected_takeoff_condition_uid(self) -> str | None:
        if len(self._selected_uids) != 1:
            return None
        uid = next(iter(self._selected_uids))
        takeoff = self._current_takeoffs.get(uid)
        if not takeoff:
            return None
        if takeoff.condition_uid not in self._current_conditions:
            return None
        return takeoff.condition_uid

    def delete_selected(self) -> None:
        if not self._editing_enabled or not self._selected_uids:
            return
        uids = list(self._selected_uids)
        self._flush_dirty_positions()
        self._cancel_active_drag_interaction(restore_preview=True)
        self._cancel_rotation_drag_interaction()
        self._clear_deleted_text_toolbar_target(uids)
        self.clear_selection()
        self._invalidate_snap_index()
        self.elements_deleted.emit(uids)
        self._update_cursor()

    def duplicate_selected(self) -> None:
        if not self._editing_enabled or not self._selected_uids:
            return
        self.copy_requested.emit(list(self._selected_uids))
        self.paste_requested.emit()

    def copy_selected(self) -> None:
        if self.copy_selected_pdf_text():
            return
        if not self._selection_enabled or not self._selected_uids:
            return
        self.copy_requested.emit(list(self._selected_uids))

    def paste_clipboard(self) -> None:
        if not self._paste_allowed():
            return
        self.paste_requested.emit()

    def select_all(self) -> None:
        if not self._selection_enabled or self._cursor_mode != CURSOR_MODE_SELECT:
            return
        all_uids = {
            uid
            for uid in (
                set(self._current_takeoffs.keys())
                | set(self._current_annotations.keys())
            )
            if self._is_selectable(uid)
        }
        self.set_selected_uids(all_uids)
        self.takeoff_selection_command_applied.emit(self.get_selected_takeoff_uids())

    def set_snap_settings(self, takeoff_increments: float, measure_base: int) -> None:
        if takeoff_increments <= 0:
            self._snap_increments = 0.0
            return
        if measure_base == 1:
            self._snap_increments = takeoff_increments / 25.4
        else:
            self._snap_increments = takeoff_increments

    def _flush_dirty_positions(self) -> None:
        if self._refreshing_overlays:
            return
        if not self._dirty_positions and not self._dirty_ann_positions:
            self._keyboard_move_dirty = False
            return
        if self._dirty_positions:
            self._invalidate_snap_index()
        dirty = dict(self._dirty_positions)
        ann_dirty = dict(self._dirty_ann_positions)
        prev = dict(self._position_before_edit)
        self._dirty_positions.clear()
        self._dirty_ann_positions.clear()
        self._position_before_edit.clear()
        self._keyboard_move_dirty = False
        takeoff_changes = [(uid, prev.get(uid, []), pos) for uid, pos in dirty.items()]
        ann_changes = [
            (self._ann_db_uid_map.get(uid, uid), ann_type, prev.get(uid, []), new_pos)
            for uid, (ann_type, new_pos) in ann_dirty.items()
        ]
        self.positions_flushed.emit(takeoff_changes, ann_changes)

    def _element_center(self, uid: str, cs, mode: str = "screen"):
        takeoff = self._current_takeoffs.get(uid)
        if takeoff and takeoff.position:
            return self._takeoff_element_center(takeoff, cs, mode)
        ann = self._current_annotations.get(uid)
        if ann and ann.is_interactive and len(ann.position) >= _POINT_COORDINATE_COUNT:
            return self._annotation_element_center(ann, cs, mode)
        return None

    def _takeoff_element_center(self, takeoff: Takeoff, cs, mode: str):
        pos = cs.parse_position(takeoff.position)
        if not pos or len(pos) < _POINT_COORDINATE_COUNT:
            return None
        tx = cs.transform_vertices_to_2d(pos) if mode == "screen" else pos
        condition = self._current_conditions.get(takeoff.condition_uid)
        if (
            len(pos) >= _CURVED_POSITION_LENGTH
            and condition
            and condition.is_linear
            and takeoff.curve >= 0
        ):
            rx = list(pos[:6])
            rx[0], rx[1], rx[2], rx[3], rx[4], rx[5] = (
                self._linear_geom.proc_curved_pos(
                    pos, rx[0], rx[1], rx[2], rx[3], rx[4], rx[5]
                )
            )
            pts = cs.transform_vertices_to_2d(rx) if mode == "screen" else rx
            return pts[4], pts[5]
        n = len(tx) // 2
        if condition and condition.is_area and n >= _MIN_POLYGON_POINTS:
            return polygon_centroid(tx, n)
        if condition and condition.is_linear and len(tx) >= _TWO_POINT_POSITION_LENGTH:
            return (tx[0] + tx[2]) / 2, (tx[1] + tx[3]) / 2
        xs = [tx[i * 2] for i in range(n)]
        ys = [tx[i * 2 + 1] for i in range(n)]
        return (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2

    @staticmethod
    def _annotation_element_center(ann: BidAnnotation, cs, mode: str):
        pos = ann.position
        if ann.is_text:
            tx = cs.transform_vertices_to_2d(pos[:2]) if mode == "screen" else pos[:2]
            return tx[0], tx[1]
        if ann.is_ink:
            start = 1 if len(pos) % 2 == 1 else 0
            coords = pos[start:]
            tx = cs.transform_vertices_to_2d(coords) if mode == "screen" else coords
        else:
            tx = cs.transform_vertices_to_2d(pos) if mode == "screen" else pos
        n = len(tx) // 2
        if n >= _MIN_LINE_POINTS:
            xs = [tx[i * 2] for i in range(n)]
            ys = [tx[i * 2 + 1] for i in range(n)]
            return (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
        return tx[0], tx[1]

    def _is_rotatable_uid(self, uid: str) -> bool:
        ann = self._current_annotations.get(uid)
        if ann is not None:
            return ann.is_interactive and ann.can_rotate
        return uid in self._current_takeoffs

    def can_move_overlay_image(self) -> bool:
        page = self._current_page
        if page is None or not page.overlay_image_path:
            return False
        rect = self._overlay_rect_tuple(page)
        if rect is None:
            return False
        _x, _y, width, height = rect
        return width > 0.0 and height > 0.0

    def show_overlay_move_handle(self) -> bool:
        if not self._editing_enabled:
            return False
        if not self.can_move_overlay_image():
            self.cancel_overlay_move_mode(restore_preview=True)
            return False
        page = self._current_page
        rect = self._overlay_rect_tuple(page) if page is not None else None
        if rect is None:
            return False
        if self._overlay_align_active:
            self.cancel_overlay_move_mode(restore_preview=True)
        self._leave_other_tools_for_overlay_edit()
        self._overlay_move_original_rect = rect
        self._overlay_move_preview_rect = rect
        self._overlay_move_anchor_scene = None
        self._overlay_move_drag_start_rect = None
        self._overlay_move_dragging = False
        self._start_overlay_move_preview_setup(rect)
        center = self._viewport_center_pixel_scene_pos()
        if center is None:
            return False
        if not self._set_overlay_move_handle_pos(center):
            return False
        self._apply_cursor_mode(CURSOR_MODE_MOVE_OVERLAY_HANDLE)
        self.cursor_mode_change_requested.emit(CURSOR_MODE_MOVE_OVERLAY_HANDLE)
        self._update_cursor()
        return True

    def _leave_other_tools_for_overlay_edit(self) -> None:
        self.finish_intelligent_paste_placement()
        self._exit_place_mode()
        self._exit_annotation_place_mode()
        self._clear_backout_state()
        self._clear_text_toolbar_target()
        self._clear_pdf_text_selection()
        self._selected_uids.clear()
        self._on_selection_changed()
        self.update_selection_visuals()
        self._remove_rotate_handle()
        self._remove_overlay_move_handle()

    def cancel_overlay_move_mode(self, restore_preview: bool = True) -> None:
        if (
            restore_preview
            and self._overlay_move_original_rect is not None
            and self._current_page is not None
        ):
            self._current_page.overlay_rect = tuple(self._overlay_move_original_rect)
            self._current_render_identity = self._build_render_identity(
                self._current_page, self._current_bid_ref
            )
        self._overlay_move_original_rect = None
        self._overlay_move_preview_rect = None
        self._overlay_move_anchor_scene = None
        self._overlay_move_drag_start_rect = None
        self._overlay_move_dragging = False
        aligning = self._overlay_align_active
        self._clear_overlay_align_state()
        self._remove_overlay_move_handle()
        self._clear_overlay_move_preview_visuals(restore_normal=True)
        if aligning:
            self._update_scene_rect()
        if self._cursor_mode in (
            CURSOR_MODE_MOVE_OVERLAY,
            CURSOR_MODE_MOVE_OVERLAY_HANDLE,
            CURSOR_MODE_ALIGN_OVERLAY,
        ):
            self._apply_cursor_mode(CURSOR_MODE_SELECT)
            self.cursor_mode_change_requested.emit(CURSOR_MODE_SELECT)
        self._update_cursor()

    def _overlay_rect_tuple(
        self, page: Page
    ) -> tuple[float, float, float, float] | None:
        try:
            rect_x, rect_y, rect_w, rect_h = page.overlay_rect
            return (float(rect_x), float(rect_y), float(rect_w), float(rect_h))
        except (TypeError, ValueError):
            return None

    def _overlay_move_suppresses_normal_tiles(self) -> bool:
        return self._overlay_move_original_rect is not None

    def _overlay_move_page_for_rect(
        self, overlay_rect: tuple[float, float, float, float]
    ) -> Page | None:
        if self._current_page is None:
            return None
        return self._overlay_preview_page(overlay_rect)

    def _ensure_overlay_move_white_canvas(self) -> None:
        page = self._current_page
        if page is None or self._white_canvas_item is not None:
            return
        frame = page.overlay_frame()
        width = frame.effective_width_pts * self._scene_scale
        height = frame.effective_height_pts * self._scene_scale
        if width <= 0.0 or height <= 0.0:
            return
        self._ensure_page_canvas(width, height)
        self._apply_page_transform_to_items()
        self._update_scene_rect()

    def _overlay_move_normal_visual_items(self) -> list[QGraphicsItem]:
        items: list[QGraphicsItem] = []
        items.extend(item for item in (self._background_item,) if item is not None)
        if self._visible_frame_item is not None:
            items.append(self._visible_frame_item)
        items.extend(self._overlay_items)
        preview_items = {
            id(self._overlay_move_preview_base_item),
            id(self._overlay_move_preview_overlay_item),
        }
        return [
            item
            for item in items
            if item is not None and id(item) not in preview_items and isValid(item)
        ]

    def _hide_overlay_move_normal_visuals(self) -> None:
        for item in self._overlay_move_normal_visual_items():
            if item not in self._overlay_move_hidden_visual_visibility:
                self._overlay_move_hidden_visual_visibility[item] = item.isVisible()
            item.setVisible(False)
        self._overlay_move_normal_visuals_hidden = True

    def _restore_overlay_move_normal_visuals(self) -> None:
        for item, visible in list(self._overlay_move_hidden_visual_visibility.items()):
            if item is not None and isValid(item) and item.scene() is self._scene:
                item.setVisible(visible)
        self._overlay_move_hidden_visual_visibility.clear()
        self._overlay_move_normal_visuals_hidden = False

    def _set_overlay_move_preview_items_visible(self, visible: bool) -> None:
        for item in (
            self._overlay_move_preview_base_item,
            self._overlay_move_preview_overlay_item,
        ):
            if item is not None and isValid(item):
                item.setVisible(visible)

    def _overlay_move_preview_base_ready(self) -> bool:
        page = self._current_page
        if page is None or not page.image_path:
            return True
        return bool(
            self._overlay_move_preview_base_item is not None
            and isValid(self._overlay_move_preview_base_item)
        )

    def has_active_remote_projection_blocker(self) -> bool:
        return bool(
            self._editing_annotation_uids()
            or self._has_active_drag_interaction()
            or self._rotation_drag_active
            or self._overlay_move_dragging
            or self._annotation_place_dragging
            or self._annotation_area_rect_dragging
            or self._place_linear_dragging
            or self._place_area_rect_dragging
            or self._dirty_positions
            or self._dirty_ann_positions
            or self._paste_backout_preview_items
        )

    def shows_overlay_state(
        self,
        page: Page,
        takeoffs: list[Takeoff],
        conditions: dict[str, Condition],
        color_map: dict[str, str],
        *,
        bid_ref: BidRef | None,
        annotations: list[BidAnnotation],
        page_area_selections: dict[str, str | None] | None,
        hidden_layer_uids: set[str],
    ) -> bool:
        if self._current_bid_page_uid != page.uid:
            return False
        if {str(uid) for uid in hidden_layer_uids} != self._hidden_layer_uids:
            return False
        takeoffs, annotations, stored = self._with_local_edits(
            page, takeoffs, annotations
        )
        request = _OverlayRefreshRequest(
            page=page,
            takeoffs=takeoffs,
            conditions=conditions,
            color_map=color_map,
            annotations=annotations,
            page_area_selections=self._snapshot_page_area_selections(
                page_area_selections
            ),
            bid_ref=bid_ref,
            hidden_layer_uids=hidden_layer_uids,
            changed_takeoff_uids=None,
            changed_annotation_uids=None,
            changed_annotation_types=None,
        )
        if not (
            self._overlay_refresh_models_match(request)
            and self._incoming_annotations_match_current(annotations)
        ):
            return False
        self._stored_items = stored
        return True

    def overlay_state_marker(self) -> object:
        return deepcopy(
            (
                self._current_bid_page_uid,
                self._current_takeoffs,
                self._current_annotations,
            )
        )

    def has_pending_mutations(self) -> bool:
        return bool(self._pending_mutation_uids)

    def set_newer_local_edit_uids(self, uids) -> None:
        self._newer_local_edit_uids = frozenset(str(uid) for uid in uids if uid)
        self._show_stored_items()

    def _show_stored_items(self) -> None:
        released = {
            identity: item
            for identity, item in self._stored_items.items()
            if not self._newer_local_edit_uids.intersection(
                self._item_keys_for_identity(identity)
            )
        }
        if not released or self._current_page is None:
            return
        if self._dirty_rotations or self.has_active_remote_projection_blocker():
            self._stored_items_timer.start()
            return
        takeoffs = [
            released.get((str(takeoff.uid),), takeoff)
            for takeoff in self._current_takeoffs.values()
        ]
        annotations = [
            released.get(
                (str(annotation.uid), str(annotation.annotation_type)), annotation
            )
            for annotation in self._current_annotations.values()
        ]
        changed_annotations = [identity for identity in released if len(identity) > 1]
        if not self.refresh_current_page_overlays(
            self._current_page,
            takeoffs,
            self._current_conditions,
            self._current_color_map,
            bid_ref=self._current_bid_ref,
            annotations=annotations,
            page_area_selections=self._current_page_area_selections,
            changed_takeoff_uids=[
                identity[0] for identity in released if len(identity) == 1
            ],
            changed_annotation_uids=[uid for uid, _type in changed_annotations],
            changed_annotation_types=[kind for _uid, kind in changed_annotations],
        ):
            self._refresh_overlays(
                self._current_page,
                takeoffs,
                self._current_conditions,
                self._current_color_map,
                annotations,
                self._current_page_area_selections,
                self._current_bid_ref,
            )

    def _item_keys_for_identity(self, identity: tuple[str, ...]) -> set[str]:
        if len(identity) == 1:
            return set(identity)
        return self.find_annotation_keys_by_uid_type({identity})

    def _models_for_full_load(
        self,
        page: Page,
        takeoffs: list[Takeoff],
        annotations: list[BidAnnotation] | None,
        *,
        same_page: bool,
    ) -> tuple[list[Takeoff], list[BidAnnotation] | None]:
        if not same_page:
            self._clear_backout_state()
            self._newer_local_edit_uids = frozenset()
            self._stored_items = {}
            return takeoffs, annotations
        unsent = {
            uid: self._placement_of(uid)
            for uid in (
                *self._dirty_rotations,
                *self._dirty_positions,
                *self._dirty_ann_positions,
            )
        }
        self._flush_dirty_rotations()
        self._flush_dirty_positions()
        return self._keep_newer_local_edits(
            page,
            takeoffs,
            annotations,
            frozenset(
                uid
                for uid, placement in unsent.items()
                if self._placement_of(uid) == placement
            ),
        )

    def _placement_of(self, key: str) -> tuple | None:
        takeoff = self._current_takeoffs.get(key)
        if takeoff is not None:
            return list(takeoff.position), takeoff.rotation
        annotation = self._current_annotations.get(key)
        return None if annotation is None else (list(annotation.position), None)

    def _keep_newer_local_edits(
        self,
        page: Page,
        takeoffs: list[Takeoff],
        annotations: list[BidAnnotation] | None,
        unsent: frozenset[str] = frozenset(),
    ) -> tuple[list[Takeoff], list[BidAnnotation] | None]:
        takeoffs, annotations, self._stored_items = self._with_local_edits(
            page, takeoffs, annotations, unsent
        )
        return takeoffs, annotations

    def _with_local_edits(
        self,
        page: Page,
        takeoffs: list[Takeoff],
        annotations: list[BidAnnotation] | None,
        unsent: frozenset[str] = frozenset(),
    ) -> tuple[
        list[Takeoff],
        list[BidAnnotation] | None,
        dict[tuple[str, ...], Takeoff | BidAnnotation],
    ]:
        keys = self._newer_local_edit_uids | unsent
        if not keys and not self._stored_items:
            return takeoffs, annotations, {}
        shown = {(uid,): (uid, item) for uid, item in self._current_takeoffs.items()}
        for key, item in self._current_annotations.items():
            identity = self._annotation_identity(key, item, self._ann_db_uid_map)
            shown[identity] = key, item
        stored = {}
        convertible = self.drawn_scale_fits(page)

        def newest(identity: tuple[str, ...], incoming):
            key, current = shown.get(identity, (None, None))
            if incoming is current:
                if identity in self._stored_items:
                    stored[identity] = self._stored_items[identity]
                return incoming
            if key not in keys or not convertible:
                return incoming
            if key in self._newer_local_edit_uids:
                stored[identity] = incoming
            kept = deepcopy(current)
            kept.position = self.drawn_position_at_scale(
                page.uid,
                kept.position,
                _page_scale(page),
                identity[1] if len(identity) > 1 else None,
            )
            return kept

        kept_takeoffs = [newest((str(item.uid),), item) for item in takeoffs]
        if annotations is None:
            stored.update(
                (identity, item)
                for identity, item in self._stored_items.items()
                if len(identity) > 1
            )
            return kept_takeoffs, None, stored
        kept_annotations = [
            newest((str(item.uid), str(item.annotation_type)), item)
            for item in annotations
        ]
        return kept_takeoffs, kept_annotations, stored

    def _activate_overlay_move_preview_visuals(self, force: bool = False) -> None:
        if not force and not self._overlay_move_preview_base_ready():
            return
        self._hide_overlay_move_normal_visuals()
        self._set_overlay_move_preview_items_visible(True)
        self.viewport().update()

    def _cancel_overlay_move_preview_requests(self) -> None:
        if self._overlay_move_preview_base_request_id:
            self._rendering_service.cancel_request(
                self._overlay_move_preview_base_request_id
            )
        self._overlay_move_preview_base_request_id = None
        self._cancel_overlay_move_overlay_request()

    def _cancel_overlay_move_overlay_request(self) -> None:
        if self._overlay_move_preview_overlay_request_id:
            self._rendering_service.cancel_request(
                self._overlay_move_preview_overlay_request_id
            )
        self._overlay_move_preview_overlay_request_id = None

    def _invalidate_overlay_move_preview_requests(self) -> None:
        self._overlay_move_preview_generation_id += 1
        self._cancel_overlay_move_preview_requests()

    def _clear_overlay_move_preview_visuals(self, restore_normal: bool) -> None:
        self._invalidate_overlay_move_preview_requests()
        for item in (
            self._overlay_move_preview_base_item,
            self._overlay_move_preview_overlay_item,
        ):
            if item is not None and isValid(item):
                if isinstance(item, ImageBackgroundItem):
                    item.clear_image()
                elif isinstance(item, QGraphicsPixmapItem):
                    item.setPixmap(QPixmap())
                if item.scene() is self._scene:
                    self._scene.removeItem(item)
        self._overlay_move_preview_base_item = None
        self._overlay_move_preview_overlay_item = None
        if restore_normal:
            self._restore_overlay_move_normal_visuals()
        else:
            self._overlay_move_hidden_visual_visibility.clear()
            self._overlay_move_normal_visuals_hidden = False
        self.viewport().update()

    def _start_overlay_move_preview_setup(
        self, overlay_rect: tuple[float, float, float, float]
    ) -> None:
        page = self._current_page
        if page is None:
            return
        self._clear_overlay_move_preview_visuals(restore_normal=True)
        generation_id = self._overlay_move_preview_generation_id
        self._ensure_overlay_move_white_canvas()
        if page.image_path:
            self._request_overlay_move_base_preview(generation_id)
        if page.overlay_image_path:
            self._request_overlay_move_overlay_preview(
                generation_id,
                overlay_rect,
            )
        self._activate_overlay_move_preview_visuals()

    def _request_overlay_move_base_preview(self, generation_id: int) -> None:
        page = self._current_page
        if page is None or not page.image_path:
            return
        scale = self._cache_aware_base_raster_scale(
            baseline_render_scale(is_pdf=is_pdf_suffix(page.image_path))
        )
        weak_self = weakref.ref(self)

        def on_loaded(result, _generation_id: int = generation_id) -> None:
            view = weak_self()
            if view is not None:
                view._on_overlay_move_base_preview_loaded(result, _generation_id)

        tint_rgb = (
            (255, 80, 80) if self._overlay_preview_show_mode() == SHOW_BOTH else None
        )
        self._overlay_move_preview_base_request_id = (
            self._rendering_service.render_page_async(
                file_path=page.image_path,
                page_index=page.page_index,
                scale=scale,
                rotation=0,
                callback=on_loaded,
                priority=0,
                invert=page.invert,
                bitonal=page.bitonal,
                tint_rgb=tint_rgb,
                effect_switches=PageEffectSwitches(
                    apply_invert_effect=True,
                    apply_bitonal_effect=tint_rgb is None,
                ),
            )
        )

    def _on_overlay_move_base_preview_loaded(self, result, generation_id: int) -> None:
        if result.request_id != self._overlay_move_preview_base_request_id:
            return
        self._overlay_move_preview_base_request_id = None
        if (
            generation_id != self._overlay_move_preview_generation_id
            or not result.success
            or not result.image
            or self._current_page is None
        ):
            return
        data = {
            "page": self._current_page,
            "pdf_width_pts": self._pdf_width_pts,
            "pdf_height_pts": self._pdf_height_pts,
            "rotation": self._current_rotation,
        }
        scene_width, scene_height = self._logical_page_scene_dimensions(data, result)
        if not self._uses_pdf_base_raster(data):
            page_width = self._pdf_width_pts * self._scene_scale
            scene_height *= page_width / scene_width
            scene_width = page_width
        old_item = self._overlay_move_preview_base_item
        if (
            old_item is not None
            and isValid(old_item)
            and old_item.scene() is self._scene
        ):
            old_item.clear_image()
            self._scene.removeItem(old_item)
        item = ImageBackgroundItem(result.image, scene_width, scene_height)
        item.setZValue(OVERLAY_MOVE_BASE_Z)
        item.setVisible(self._overlay_move_normal_visuals_hidden)
        self._scene.addItem(item)
        self._overlay_move_preview_base_item = item
        self._apply_overlay_move_preview_page_transform()
        if self._overlay_align_active:
            self._update_scene_rect()
        self._activate_overlay_move_preview_visuals()

    def _overlay_move_overlay_render_scale(self) -> float:
        page = self._current_page
        if page is None or not page.overlay_image_path:
            return INTERACTIVE_PDF_RENDER_SCALE
        if not is_pdf_suffix(page.overlay_image_path):
            return baseline_render_scale(is_pdf=False)
        width_pts, height_pts = self._overlay_tile_raster_dimensions()
        return self._cache_aware_base_raster_scale(
            INTERACTIVE_PDF_RENDER_SCALE, width_pts, height_pts
        )

    def _request_overlay_move_overlay_preview(
        self,
        generation_id: int,
        overlay_rect: tuple[float, float, float, float],
    ) -> None:
        page = self._overlay_move_page_for_rect(overlay_rect)
        if page is None or not page.overlay_image_path:
            return
        if self._overlay_move_preview_overlay_request_id:
            self._cancel_overlay_move_overlay_request()
        render_scale = self._overlay_move_overlay_render_scale()
        weak_self = weakref.ref(self)

        def on_loaded(result, _generation_id: int = generation_id) -> None:
            view = weak_self()
            if view is not None:
                view._on_overlay_move_overlay_preview_loaded(result, _generation_id)

        tint_rgb = (80, 80, 255) if page.image_show_mode == SHOW_BOTH else None
        self._overlay_move_preview_overlay_request_id = (
            self._rendering_service.render_overlay_async(
                page=page,
                show_mode=page.image_show_mode,
                rotation=PLAN_VIEW_RASTER_ROTATION,
                callback=on_loaded,
                priority=0,
                render_scale=render_scale,
                apply_invert_effect=True,
                apply_bitonal_effect=tint_rgb is None,
            )
        )

    def _on_overlay_move_overlay_preview_loaded(
        self, result, generation_id: int
    ) -> None:
        if result.request_id != self._overlay_move_preview_overlay_request_id:
            return
        self._overlay_move_preview_overlay_request_id = None
        if (
            generation_id != self._overlay_move_preview_generation_id
            or not result.success
            or not result.image
        ):
            return
        preview_rect = self._overlay_move_preview_rect
        page = (
            self._overlay_move_page_for_rect(preview_rect)
            if preview_rect
            else self._current_page
        )
        if page is None:
            return
        pixmap = QPixmap.fromImage(result.image)
        item = self._create_overlay_graphics_item(
            pixmap,
            page,
            self._scene_scale,
            page.image_show_mode,
        )
        if item is None:
            return
        item.setZValue(
            overlay_visual_z(
                page.image_show_mode,
                primary_z=PAGE_VISIBLE_FRAME_Z,
                foreground_z=OVERLAY_MOVE_FOREGROUND_Z,
            )
        )
        item.setVisible(self._overlay_move_normal_visuals_hidden)
        old_item = self._overlay_move_preview_overlay_item
        if (
            old_item is not None
            and isValid(old_item)
            and old_item.scene() is self._scene
        ):
            old_item.setPixmap(QPixmap())
            self._scene.removeItem(old_item)
        self._scene.addItem(item)
        self._overlay_move_preview_overlay_item = item
        self._activate_overlay_move_preview_visuals()

    def _apply_overlay_move_preview_page_transform(self) -> None:
        dims = self._get_page_rect_dimensions()
        if dims is None:
            return
        transform = self._get_page_transform(*dims)
        item = self._overlay_move_preview_base_item
        if item is not None and isValid(item):
            item.setTransform(transform)

    def _apply_overlay_move_preview_rect_to_visuals(self) -> None:
        preview_rect = self._overlay_move_preview_rect
        page = self._overlay_move_page_for_rect(preview_rect) if preview_rect else None
        item = self._overlay_move_preview_overlay_item
        if page is None or item is None or not isValid(item):
            self.viewport().update()
            return
        pixmap = item.pixmap()
        transform = self._overlay_graphics_transform(
            page,
            pixmap.width(),
            pixmap.height(),
            self._scene_scale,
        )
        if transform is not None:
            item.setTransform(transform)
            item.update()
        self.viewport().update()

    def _accept_overlay_move_preview_rect(
        self, overlay_rect: tuple[float, float, float, float]
    ) -> None:
        if self._current_page is None:
            return
        self._invalidate_overlay_move_preview_requests()
        self._current_page.overlay_rect = tuple(float(value) for value in overlay_rect)
        self._current_render_identity = self._build_render_identity(
            self._current_page, self._current_bid_ref
        )
        self._clear_visible_frame()
        self._cancel_optional_base_correction()
        self._overlay_move_original_rect = None
        self._overlay_move_preview_rect = None
        self._overlay_move_anchor_scene = None
        self._overlay_move_drag_start_rect = None
        self._overlay_move_dragging = False
        self._overlay_move_preview_rotation = None

    def project_overlay_rect(
        self,
        page_uid: str,
        overlay_rect: tuple[float, float, float, float] | None,
    ) -> bool:
        if self._current_page is None or self._current_page.uid != page_uid:
            return False
        if overlay_rect is None:
            self._current_page.overlay_rect = None
            self._current_render_identity = self._build_render_identity(
                self._current_page, self._current_bid_ref
            )
        else:
            self._accept_overlay_move_preview_rect(overlay_rect)
        return self._force_reload_current_page_visuals()

    def _outlined_icon_pixmap(self, icon_name: str, hex_color: str) -> QPixmap:
        svg_path = resource_path("resources", "icons", icon_name)
        svg_data = recolor_svg(svg_path, hex_color)
        renderer = QtSvg.QSvgRenderer(QtCore.QByteArray(svg_data))
        icon_pm = QPixmap(24, 24)
        icon_pm.fill(Qt.GlobalColor.transparent)
        painter = QPainter(icon_pm)
        renderer.render(painter)
        painter.end()
        black_pm = recolor_pixmap(icon_pm, QColor(*STANDARD_HANDLE_OUTLINE_RGB))
        outlined_pm = QPixmap(26, 26)
        outlined_pm.fill(Qt.GlobalColor.transparent)
        painter = QPainter(outlined_pm)
        for dx, dy in OUTLINE_OFFSETS:
            painter.drawPixmap(1 + dx, 1 + dy, black_pm)
        painter.drawPixmap(1, 1, icon_pm)
        painter.end()
        return outlined_pm

    def _set_overlay_move_handle_pos(self, scene_pos: QtCore.QPointF) -> bool:
        if self._overlay_move_handle_item is not None and not isValid(
            self._overlay_move_handle_item
        ):
            self._overlay_move_handle_item = None
        if self._overlay_move_handle_item is None:
            pixmap = self._outlined_icon_pixmap(
                _MOVE_OVERLAY_ICON,
                STANDARD_HANDLE_FILL_HEX,
            )
            if pixmap.isNull():
                return False
            handle = QGraphicsPixmapItem(pixmap)
            handle.setOffset(-13, -13)
            handle.setZValue(30)
            handle.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations)
            self._scene.addItem(handle)
            self._overlay_move_handle_item = handle
        elif self._overlay_move_handle_item.scene() is not self._scene:
            self._scene.addItem(self._overlay_move_handle_item)
        self._overlay_move_handle_item.setPos(scene_pos)
        return True

    def _viewport_center_pixel_scene_pos(self) -> QtCore.QPointF | None:
        viewport = self.viewport()
        if viewport is None or not viewport.size().isValid():
            return None
        center = self.mapToScene(viewport.rect().center())
        if not (math.isfinite(center.x()) and math.isfinite(center.y())):
            return None
        return center

    def _update_overlay_move_handle_position(self, *_args) -> None:
        if (
            self._cursor_mode != CURSOR_MODE_MOVE_OVERLAY_HANDLE
            or self._overlay_move_dragging
            or self._overlay_move_handle_item is None
        ):
            return
        center = self._viewport_center_pixel_scene_pos()
        if center is None:
            return
        if self._set_overlay_move_handle_pos(center):
            self._update_cursor()

    def _remove_overlay_move_handle(self) -> None:
        if self._overlay_move_handle_item is not None:
            if (
                isValid(self._overlay_move_handle_item)
                and self._overlay_move_handle_item.scene() is self._scene
            ):
                self._scene.removeItem(self._overlay_move_handle_item)
            self._overlay_move_handle_item = None

    def _is_over_overlay_move_handle(self, vp_pos) -> bool:
        if self._overlay_move_handle_item is None or vp_pos is None:
            return False
        if not isValid(self._overlay_move_handle_item):
            self._overlay_move_handle_item = None
            return False
        handle_vp = self.mapFromScene(self._overlay_move_handle_item.pos())
        return (
            math.hypot(vp_pos.x() - handle_vp.x(), vp_pos.y() - handle_vp.y())
            <= _OVERLAY_MOVE_HANDLE_HIT_RADIUS_PX
        )

    def _begin_overlay_move(self, vp_pos) -> bool:
        if not self._editing_enabled:
            return False
        page = self._current_page
        if page is None:
            return False
        rect = self._overlay_move_preview_rect or self._overlay_rect_tuple(page)
        if rect is None:
            return False
        if self._overlay_move_original_rect is None:
            original_rect = self._overlay_rect_tuple(page)
            self._overlay_move_original_rect = original_rect or rect
        self._overlay_move_preview_rect = rect
        self._overlay_move_anchor_scene = self.mapToScene(vp_pos)
        self._overlay_move_drag_start_rect = rect
        self._overlay_move_dragging = True
        self._activate_overlay_move_preview_visuals()
        self._apply_cursor_mode(CURSOR_MODE_MOVE_OVERLAY)
        self.cursor_mode_change_requested.emit(CURSOR_MODE_MOVE_OVERLAY)
        self._update_cursor(vp_pos)
        return True

    def _preview_overlay_move(self, scene_pos: QtCore.QPointF) -> None:
        page = self._current_page
        if (
            page is None
            or self._overlay_move_original_rect is None
            or self._overlay_move_anchor_scene is None
            or self._overlay_move_drag_start_rect is None
        ):
            return
        frame = self._overlay_frame(page)
        start_x, start_y = self._overlay_page_point(self._overlay_move_anchor_scene)
        end_x, end_y = self._overlay_page_point(scene_pos)
        delta = frame.canvas_point_to_overlay_rect_units(
            end_x - start_x,
            end_y - start_y,
            frame.effective_width_pts,
            frame.effective_height_pts,
        )
        if delta is None:
            return
        dx, dy = delta
        rect_x, rect_y, rect_w, rect_h = self._overlay_move_drag_start_rect
        preview = (rect_x + dx, rect_y + dy, rect_w, rect_h)
        self._set_overlay_move_handle_pos(scene_pos)
        if self._overlay_move_preview_rect == preview:
            return
        self._overlay_move_preview_rect = preview
        self._apply_overlay_move_preview_rect_to_visuals()

    def _finish_overlay_move_drag(self, scene_pos: QtCore.QPointF) -> None:
        if not self._overlay_move_dragging:
            return
        self._preview_overlay_move(scene_pos)
        self._overlay_move_anchor_scene = None
        self._overlay_move_drag_start_rect = None
        self._overlay_move_dragging = False
        self._set_overlay_move_handle_pos(scene_pos)
        self._apply_cursor_mode(CURSOR_MODE_MOVE_OVERLAY_HANDLE)
        self.cursor_mode_change_requested.emit(CURSOR_MODE_MOVE_OVERLAY_HANDLE)
        self._update_overlay_move_handle_position()

    def _commit_overlay_move(self) -> None:
        if not self._editing_enabled:
            self.cancel_overlay_move_mode(restore_preview=True)
            return
        preview_rect = self._overlay_move_preview_rect
        original_rect = self._overlay_move_original_rect
        if preview_rect is None or original_rect is None:
            self.cancel_overlay_move_mode(restore_preview=True)
            return

        def rollback_failed_save() -> None:
            if self._current_page is not None:
                self._current_page.overlay_rect = tuple(original_rect)
                self._current_render_identity = self._build_render_identity(
                    self._current_page, self._current_bid_ref
                )
            self.cancel_overlay_move_mode(restore_preview=False)
            show_warning(
                self,
                PLAN_VIEW_VIEW_TITLE_MOVE_OVERLAY_IMAGE,
                PLAN_VIEW_VIEW_MESSAGE_THE_OVERLAY_POSITION_COULD_NOT_BE,
            )

        self._overlay_move_anchor_scene = None
        self._overlay_move_drag_start_rect = None
        self._overlay_move_dragging = False
        self._remove_overlay_move_handle()
        if preview_rect == original_rect:
            self.cancel_overlay_move_mode(restore_preview=False)
            return
        if self._overlay_rect_save_handler is None:
            rollback_failed_save()
            return
        if not self._overlay_rect_save_handler(preview_rect):
            rollback_failed_save()
            return
        self._accept_overlay_move_preview_rect(preview_rect)
        self._apply_cursor_mode(CURSOR_MODE_SELECT)
        self.cursor_mode_change_requested.emit(CURSOR_MODE_SELECT)
        self._update_cursor()
        reloaded = self._force_reload_current_page_visuals()
        self.overlay_placement_changed.emit(self.current_page_uid)
        if not reloaded:
            show_warning(
                self,
                PLAN_VIEW_VIEW_TITLE_MOVE_OVERLAY_IMAGE,
                PLAN_VIEW_VIEW_MESSAGE_THE_OVERLAY_POSITION_WAS_QUEUED_FOR,
            )

    def _create_rotate_handle(
        self,
        uids=None,
        *,
        start_angle_degrees: float | None = None,
        slope_mode: bool = False,
    ) -> bool:
        self._remove_rotate_handle()
        if uids is None:
            uids = set(self._selected_uids)
        elif isinstance(uids, str):
            uids = {uids}
        uids = {uid for uid in uids if self._is_rotatable_uid(uid)}
        if not uids:
            return False
        cs = self._scene_builder.get_coordinate_system()
        screen_centers = []
        ost_centers = []
        first_uid = None
        for uid in uids:
            sc = self._element_center(uid, cs, "screen")
            oc = self._element_center(uid, cs, "ost")
            if sc and oc:
                screen_centers.append(sc)
                ost_centers.append(oc)
                if first_uid is None:
                    first_uid = uid
        if not screen_centers:
            return False
        cx = sum(c[0] for c in screen_centers) / len(screen_centers)
        cy = sum(c[1] for c in screen_centers) / len(screen_centers)
        ost_cx = sum(c[0] for c in ost_centers) / len(ost_centers)
        ost_cy = sum(c[1] for c in ost_centers) / len(ost_centers)
        self._rotate_ost_center = (ost_cx, ost_cy)
        center_scene = self._pt_to_scene(cx, cy)
        vp_scale = self.transform().m11()
        radius = 60.0 / vp_scale
        start_angle = -90.0 if start_angle_degrees is None else start_angle_degrees
        start_angle_rad = math.radians(start_angle)
        handle_x = center_scene.x() + radius * math.cos(start_angle_rad)
        handle_y = center_scene.y() + radius * math.sin(start_angle_rad)
        hex_color = SLOPE_ROTATE_HANDLE_HEX if slope_mode else STANDARD_HANDLE_FILL_HEX
        outlined_pm = self._outlined_icon_pixmap(
            "replay_24dp_E3E3E3_FILL0_wght400_GRAD0_opsz24.svg",
            hex_color,
        )
        handle = QGraphicsPixmapItem(outlined_pm)
        handle.setOffset(-13, -13)
        handle.setZValue(20)
        handle.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations)
        handle.setPos(handle_x, handle_y)
        black_pen = QPen(QColor(*STANDARD_HANDLE_OUTLINE_RGB))
        black_pen.setWidthF(3.0)
        black_pen.setCosmetic(True)
        line_outline = QGraphicsLineItem(
            center_scene.x(), center_scene.y(), handle_x, handle_y
        )
        line_outline.setPen(black_pen)
        line_outline.setZValue(17)
        text_color = (
            QColor(*SLOPE_ROTATE_HANDLE_RGB)
            if slope_mode
            else QColor(*STANDARD_HANDLE_FILL_RGB)
        )
        line_pen = QPen(text_color)
        line_pen.setWidthF(1.0)
        line_pen.setCosmetic(True)
        line = QGraphicsLineItem(center_scene.x(), center_scene.y(), handle_x, handle_y)
        line.setPen(line_pen)
        line.setZValue(18)
        self._scene.addItem(line_outline)
        self._scene.addItem(line)
        self._scene.addItem(handle)
        self._rotate_handle_item = handle
        self._rotate_line_item = line
        self._rotate_line_outline_item = line_outline
        self._rotate_handle_uid = first_uid
        self._rotate_center_scene = center_scene
        self._rotate_handle_radius = radius
        self._rotate_handle_start_angle_deg = start_angle
        return True

    def _remove_rotate_handle(self) -> None:
        self._cancel_rotation_drag_interaction()
        if self._rotate_handle_item is not None:
            if self._rotate_handle_item.scene() is self._scene:
                self._scene.removeItem(self._rotate_handle_item)
            self._rotate_handle_item = None
        if self._rotate_line_item is not None:
            if self._rotate_line_item.scene() is self._scene:
                self._scene.removeItem(self._rotate_line_item)
            self._rotate_line_item = None
        if self._rotate_line_outline_item is not None:
            if self._rotate_line_outline_item.scene() is self._scene:
                self._scene.removeItem(self._rotate_line_outline_item)
            self._rotate_line_outline_item = None
        self._rotate_handle_uid = None
        self._rotate_handle_start_angle_deg = -90.0
        self._rotation_drag_uid = None
        self._rotation_drag_active = False

    def _flush_dirty_rotations(self) -> None:
        if not self._dirty_rotations:
            return
        dirty = dict(self._dirty_rotations)
        prev = dict(self._rotation_before_edit)
        self._dirty_rotations.clear()
        self._rotation_before_edit.clear()
        rotation_changes = [
            (uid, prev.get(uid, 0.0), rot) for uid, rot in dirty.items()
        ]
        self.rotations_flushed.emit(rotation_changes)

    def _flush_rotation_group(self) -> None:
        pos_dirty = dict(self._dirty_positions)
        ann_dirty = dict(self._dirty_ann_positions)
        pos_prev = dict(self._position_before_edit)
        rot_dirty = dict(self._dirty_rotations)
        rot_prev = dict(self._rotation_before_edit)
        self._dirty_positions.clear()
        self._dirty_ann_positions.clear()
        self._position_before_edit.clear()
        self._dirty_rotations.clear()
        self._rotation_before_edit.clear()
        takeoff_changes = [
            (uid, pos_prev.get(uid, []), pos) for uid, pos in pos_dirty.items()
        ]
        ann_changes = [
            (
                self._ann_db_uid_map.get(uid, uid),
                ann_type,
                pos_prev.get(uid, []),
                new_pos,
            )
            for uid, (ann_type, new_pos) in ann_dirty.items()
        ]
        rotation_changes = [
            (uid, rot_prev.get(uid, 0.0), rot) for uid, rot in rot_dirty.items()
        ]
        self.group_rotation_flushed.emit(takeoff_changes, ann_changes, rotation_changes)

    def _is_live_graphics_item(self, item) -> bool:
        return item is not None and isValid(item)

    def _prune_deleted_page_overlay_items(self) -> None:
        self._takeoff_items = [
            item for item in self._takeoff_items if self._is_live_graphics_item(item)
        ]
        self._selection_items = [
            item for item in self._selection_items if self._is_live_graphics_item(item)
        ]
        self._handle_infos = [
            info
            for info in self._handle_infos
            if self._is_live_graphics_item(info.item)
        ]
        self._hotlink_items = [
            (item, target)
            for item, target in self._hotlink_items
            if self._is_live_graphics_item(item)
        ]
        self._uid_to_items = {
            uid: live_items
            for uid, items in self._uid_to_items.items()
            if (
                live_items := [
                    item for item in items if self._is_live_graphics_item(item)
                ]
            )
        }

    def _set_page_overlay_items_visible(self, visible: bool) -> None:
        self._prune_deleted_page_overlay_items()
        for item in self._takeoff_items:
            item.setVisible(visible)
        for item, _ in self._hotlink_items:
            item.setVisible(visible)
        for item in self._selection_items:
            item.setVisible(visible)

    def _build_current_overlay_items(
        self,
        takeoffs: list[Takeoff],
        conditions: dict[str, Condition],
        color_map: dict[str, str],
        page_info,
        page_area_selections: dict[str, str | None] | None,
        annotations: list[BidAnnotation] | None,
    ) -> None:
        self._takeoff_items, takeoff_uid_to_items = (
            self._scene_builder.add_takeoff_overlays(
                self._scene,
                takeoffs,
                conditions,
                color_map,
                page_info,
                page_area_selections,
                inactive_object_color=self._inactive_object_color,
            )
        )
        self._uid_to_items = {}
        for uid, items in takeoff_uid_to_items.items():
            self._register_uid_items(uid, items)
        if annotations:
            annotation_dict, db_uid_map = _build_annotation_dict(
                annotations,
                takeoff_uids=set(self._current_takeoffs.keys()),
            )
            annotation_items, hotlinks, ann_uid_to_items = (
                self._scene_builder.add_annotation_overlays(
                    self._scene,
                    list(annotation_dict.items()),
                    page_info,
                    self._current_bid_page_uid,
                )
            )
            self._takeoff_items.extend(annotation_items)
            self._hotlink_items.extend(hotlinks)
            self._current_annotations = annotation_dict
            self._ann_db_uid_map = db_uid_map
            for uid in annotation_dict:
                self._register_uid_items(uid, ann_uid_to_items.get(uid, []))
        else:
            self._current_annotations = {}
            self._ann_db_uid_map = {}

    @staticmethod
    def _snapshot_page_area_selections(
        page_area_selections: dict[str, str | None] | None,
    ) -> dict[str, str | None] | None:
        return dict(page_area_selections) if page_area_selections is not None else None

    def load_page(
        self,
        page: Page,
        takeoffs: list[Takeoff],
        conditions: dict[str, Condition],
        color_map: dict[str, str],
        bid_ref: BidRef | None = None,
        annotations: list[BidAnnotation] | None = None,
        page_area_selections: dict[str, str | None] | None = None,
        hidden_layer_uids: set[str] | None = None,
    ) -> bool:
        return self._load_page_impl(
            page,
            takeoffs,
            conditions,
            color_map,
            bid_ref,
            annotations,
            page_area_selections,
            hidden_layer_uids,
        )

    def prefetch_nearby_pages(
        self,
        current_page: Page,
        ordered_pages: list[Page],
        bid_ref: BidRef | None = None,
    ) -> None:
        if self._prefetch_coordinator is None:
            return
        self._prefetch_coordinator.prefetch_nearby_pages(
            current_page=current_page,
            ordered_pages=ordered_pages,
            bid_ref=bid_ref,
        )

    def _load_page_impl(
        self,
        page: Page,
        takeoffs: list[Takeoff],
        conditions: dict[str, Condition],
        color_map: dict[str, str],
        bid_ref: BidRef | None = None,
        annotations: list[BidAnnotation] | None = None,
        page_area_selections: dict[str, str | None] | None = None,
        hidden_layer_uids: set[str] | None = None,
        force_visual_reload: bool = False,
    ) -> bool:
        page_area_selections = self._snapshot_page_area_selections(page_area_selections)
        if self._overlay_move_suppresses_normal_tiles():
            self.cancel_overlay_move_mode(restore_preview=True)
        resolved_bid_ref = bid_ref
        next_render_identity = self._build_render_identity(page, resolved_bid_ref)
        strategy = self._load_coordinator.determine_load_strategy(page)
        project_changed = resolved_bid_ref != self._current_bid_ref
        expected_visual_kind = self._expected_visual_kind(page, strategy)
        has_loaded_visual_layer = (
            not strategy.needs_async_loading
            or self._loaded_visual_kind == expected_visual_kind
        )
        same_page_refresh = (
            not force_visual_reload
            and not project_changed
            and self._current_page is not None
            and self._current_render_identity == next_render_identity
            and has_loaded_visual_layer
        )
        keeps_view_across_reload = (
            not project_changed
            and self._current_page is not None
            and self._identity_change_keeps_view(next_render_identity)
        )
        self._begin_load_cycle(
            page,
            preserve_current_view=(
                (same_page_refresh or force_visual_reload or keeps_view_across_reload)
                and self._load_view_applied
            ),
        )
        if hidden_layer_uids is not None:
            self._hidden_layer_uids = {str(uid) for uid in hidden_layer_uids}
        if same_page_refresh:
            takeoffs, annotations = self._keep_newer_local_edits(
                page, takeoffs, annotations
            )
            self._refresh_overlays(
                page,
                takeoffs,
                conditions,
                color_map,
                annotations,
                page_area_selections,
                resolved_bid_ref,
            )
            self._sync_page_image_layer_visibility()
            self._request_pdf_text_extraction()
            self._mark_load_geometry_ready()
            return True
        self._cancel_pending_renders()
        saved_selection = set() if project_changed else set(self._selected_uids)
        (
            saved_takeoff_selection,
            saved_annotation_selection,
            saved_pending_takeoffs,
            saved_pending_annotations,
        ) = self._saved_overlay_identities_for_load(project_changed)
        page_changed = (
            self._current_page is not None and self._current_page.uid != page.uid
        )
        takeoffs, annotations = self._models_for_full_load(
            page,
            takeoffs,
            annotations,
            same_page=not (project_changed or page_changed),
        )
        saved_cursor = self._persistent_cursor_mode
        preserve_place = not project_changed and (
            self._place_session_uid is not None
            or self._annotation_place_type is not None
        )
        active_load_token = self._current_load_token
        self.clear(
            preserve_place_session=preserve_place,
            preserve_deferred_selection=not project_changed and not page_changed,
            notify_page_cleared=False,
            report_selection_cleared=False,
        )
        if hidden_layer_uids is not None:
            self._hidden_layer_uids = {str(uid) for uid in hidden_layer_uids}
        self._current_load_token = active_load_token
        self._current_bid_ref = resolved_bid_ref
        self.resetTransform()
        self._scene.setSceneRect(QtCore.QRectF())
        if not preserve_place and saved_cursor != CURSOR_MODE_PLACE:
            self._apply_cursor_mode(saved_cursor)
            self.cursor_mode_change_requested.emit(saved_cursor)
        self._store_loaded_page_models(
            page,
            takeoffs,
            conditions,
            color_map,
            page_area_selections,
            next_render_identity,
        )
        self._apply_load_strategy_scene_state(page, strategy)
        page_info = self._scene_builder.build_page_info(
            page,
            strategy.pdf_width_pts,
            strategy.pdf_height_pts,
            strategy.view_scale,
            page.rotation,
        )
        self._build_current_overlay_items(
            takeoffs,
            conditions,
            color_map,
            page_info,
            page_area_selections,
            annotations,
        )
        self._apply_page_transform_to_items()
        self._request_pdf_text_extraction()
        if self._defer_page_visual_reveal:
            self._set_page_overlay_items_visible(False)
        self._update_scene_rect()
        if strategy.needs_async_loading and strategy.show_canvas:
            self._apply_loading_view_contract()
        self._restore_selected_overlay_identities(
            saved_takeoff_selection,
            saved_annotation_selection,
        )
        self._restore_pending_overlay_identities(
            saved_pending_takeoffs,
            saved_pending_annotations,
        )
        self.page_selection_reset.emit()
        if self._selected_uids or saved_selection:
            self.update_selection_visuals()
        if strategy.needs_async_loading:
            self._start_async_page_visual_load(
                page,
                strategy,
                resolved_bid_ref,
                next_render_identity,
            )
        else:
            self._loaded_visual_kind = expected_visual_kind
            self._mark_load_geometry_ready()
        return True

    @staticmethod
    def _expected_visual_kind(page: Page, strategy) -> str | None:
        if not page.layer_visible:
            return None
        if strategy.load_composite:
            return VISUAL_KIND_COMPOSITE
        if strategy.load_main:
            return VISUAL_KIND_PAGE
        if strategy.load_overlay:
            return VISUAL_KIND_OVERLAY
        return None

    def _saved_overlay_identities_for_load(
        self, project_changed: bool
    ) -> tuple[set[str], set[tuple[str, str]], set[str], set[tuple[str, str]]]:
        if project_changed:
            return set(), set(), set(), set()
        saved_takeoff_selection, saved_annotation_selection = (
            self._selected_overlay_identities()
        )
        saved_pending_takeoffs, saved_pending_annotations = (
            self._overlay_identities_for_keys(self._pending_mutation_uids)
        )
        return (
            saved_takeoff_selection,
            saved_annotation_selection,
            saved_pending_takeoffs,
            saved_pending_annotations,
        )

    def _store_loaded_page_models(
        self,
        page: Page,
        takeoffs: list[Takeoff],
        conditions: dict[str, Condition],
        color_map: dict[str, str],
        page_area_selections: dict[str, str | None] | None,
        next_render_identity: dict,
    ) -> None:
        self._current_takeoffs = {t.uid: t for t in takeoffs}
        self._invalidate_snap_index()
        self._current_conditions = conditions
        self._cancel_backout_if_invalid()
        self._current_color_map = color_map
        self._current_page_area_selections = page_area_selections
        self._current_page = page
        self._current_bid_page_uid = page.uid
        self._current_render_identity = next_render_identity
        self._advance_render_generation()
        self._current_rotation = page.rotation
        self._current_flip_x = page.flip_x
        self._current_flip_y = page.flip_y

    def _apply_load_strategy_scene_state(self, page: Page, strategy) -> None:
        has_image_file = bool(page.has_image and page.image_path)
        is_pdf_image = has_image_file and is_pdf_suffix(page.image_path)
        self._scene_scale = strategy.view_scale
        self._can_zoom_rerender = (
            is_pdf_image
            and (strategy.load_main or strategy.load_composite)
            and page.layer_visible
        )
        self._is_composite_mode = strategy.load_composite
        self._pdf_width_pts = strategy.pdf_width_pts
        self._pdf_height_pts = strategy.pdf_height_pts
        self._overlay_pdf_width_pts = strategy.overlay_pdf_width_pts
        self._overlay_pdf_height_pts = strategy.overlay_pdf_height_pts
        if strategy.show_canvas:
            self._ensure_page_canvas(
                strategy.placeholder_width,
                strategy.placeholder_height,
            )

    def _start_async_page_visual_load(
        self,
        page: Page,
        strategy,
        resolved_bid_ref: BidRef | None,
        next_render_identity: dict,
    ) -> None:
        pdf_width_pts = strategy.pdf_width_pts
        pdf_height_pts = strategy.pdf_height_pts
        self._pending_page_data = self._load_coordinator.create_pending_page_data(
            page,
            strategy,
            pdf_width_pts,
            pdf_height_pts,
        )
        self._pending_page_data["load_token"] = self._current_load_token
        self._pending_page_data["render_identity"] = dict(next_render_identity)
        self._start_current_page_render_loading()
        if strategy.load_composite or strategy.load_main:
            if strategy.load_composite:
                base_raster_scale = self._cache_aware_base_raster_scale(
                    strategy.main_scale,
                    pdf_width_pts,
                    pdf_height_pts,
                )
            else:
                base_raster_scale = self._target_base_raster_scale(strategy.main_scale)
            self._pending_page_data["base_raster_scale"] = base_raster_scale
            if strategy.load_composite:
                self.load_composite_async(
                    page,
                    resolved_bid_ref,
                    base_raster_scale,
                )
            else:
                self.load_page_async(
                    page.image_path,
                    page.page_index,
                    base_raster_scale,
                    page.invert,
                    page.bitonal,
                    tint_rgb=(
                        (255, 80, 80)
                        if page.image_show_mode == SHOW_BOTH and page.has_overlay
                        else None
                    ),
                )
        elif strategy.load_overlay:
            overlay_is_pdf = bool(
                page.overlay_image_path and is_pdf_suffix(page.overlay_image_path)
            )
            overlay_render_scale = baseline_render_scale(is_pdf=overlay_is_pdf)
            if overlay_is_pdf:
                overlay_render_scale = self._target_base_raster_scale(
                    INTERACTIVE_PDF_RENDER_SCALE
                )
            self._pending_page_data["overlay_render_scale"] = overlay_render_scale
            self._pending_page_data["base_raster_scale"] = overlay_render_scale
            self.load_overlay_async(
                page,
                page.image_show_mode,
                overlay_render_scale,
            )

    def _refresh_overlays(
        self,
        page: Page,
        takeoffs: list[Takeoff],
        conditions: dict[str, Condition],
        color_map: dict[str, str],
        annotations: list[BidAnnotation] | None,
        page_area_selections: dict[str, str | None] | None,
        bid_ref: BidRef | None,
    ) -> None:
        self._refresh_overlays_impl(
            page,
            takeoffs,
            conditions,
            color_map,
            annotations,
            page_area_selections,
            bid_ref,
        )

    def _refresh_overlays_impl(
        self,
        page: Page,
        takeoffs: list[Takeoff],
        conditions: dict[str, Condition],
        color_map: dict[str, str],
        annotations: list[BidAnnotation] | None,
        page_area_selections: dict[str, str | None] | None,
        bid_ref: BidRef | None,
    ) -> None:
        self._refreshing_overlays = True
        try:
            self._refresh_overlays_impl_unflushed(
                page,
                self._takeoffs_with_dirty_positions(takeoffs),
                conditions,
                color_map,
                self._annotations_with_dirty_positions(annotations),
                page_area_selections,
                bid_ref,
            )
        finally:
            self._refreshing_overlays = False

    def _takeoffs_with_dirty_positions(self, takeoffs: list[Takeoff]) -> list[Takeoff]:
        if not self._dirty_positions:
            return takeoffs
        result: list[Takeoff] = []
        for takeoff in takeoffs:
            dirty = self._dirty_positions.get(takeoff.uid)
            if dirty is None or (
                takeoff is self._current_takeoffs.get(takeoff.uid)
                and takeoff.position == dirty
            ):
                result.append(takeoff)
                continue
            result.append(replace(takeoff, position=list(dirty)))
        return result

    def _annotations_with_dirty_positions(
        self, annotations: list[BidAnnotation] | None
    ) -> list[BidAnnotation] | None:
        if not annotations or not self._dirty_ann_positions:
            return annotations
        dirty_by_db_uid = {
            (self._ann_db_uid_map.get(key, key), ann_type): (key, list(position))
            for key, (ann_type, position) in self._dirty_ann_positions.items()
        }
        result: list[BidAnnotation] = []
        for annotation in annotations:
            key, dirty = dirty_by_db_uid.get(
                (annotation.uid, annotation.annotation_type), ("", None)
            )
            if dirty is None or (
                annotation is self._current_annotations.get(key)
                and annotation.position == dirty
            ):
                result.append(annotation)
                continue
            result.append(replace(annotation, position=dirty))
        return result

    def _refresh_overlays_impl_unflushed(
        self,
        page: Page,
        takeoffs: list[Takeoff],
        conditions: dict[str, Condition],
        color_map: dict[str, str],
        annotations: list[BidAnnotation] | None,
        page_area_selections: dict[str, str | None] | None,
        bid_ref: BidRef | None,
    ) -> None:
        saved_text_targets = self._capture_text_toolbar_targets()
        self._clear_text_selection()
        self._remove_text_annotation_draft()
        self._remove_named_view_draft()
        self.clear_selection_items()
        saved = self._capture_overlay_selection()
        self._selected_uids.clear()
        self._reset_drag_state_for_overlay_refresh()
        self._remove_current_overlay_items()
        self._current_page = page
        self._current_bid_page_uid = page.uid if page else None
        self._current_bid_ref = bid_ref
        self._current_render_identity = self._build_render_identity(page, bid_ref)
        self._current_takeoffs = {t.uid: t for t in takeoffs}
        self._invalidate_snap_index()
        self._current_conditions = conditions
        self._cancel_backout_if_invalid()
        self._current_color_map = color_map
        self._current_page_area_selections = page_area_selections
        rotation = page.rotation
        page_info = self._scene_builder.build_page_info(
            page,
            self._pdf_width_pts,
            self._pdf_height_pts,
            self._scene_scale,
            rotation,
        )
        self._build_current_overlay_items(
            takeoffs,
            conditions,
            color_map,
            page_info,
            page_area_selections,
            annotations,
        )
        self._apply_page_transform_to_items()
        if self._defer_page_visual_reveal:
            self._set_page_overlay_items_visible(False)
        self._restore_overlay_selection(saved)
        if self._selected_uids or saved.selected_uids:
            self.update_selection_visuals()
        self._restore_text_toolbar_targets(saved_text_targets)
        self._restore_rotate_tool_after_overlay_refresh()
        self._update_cursor()

    def _capture_text_toolbar_targets(
        self,
    ) -> tuple[tuple[str, str] | None, tuple[str, str] | None, object]:
        return (
            self._annotation_identity_for_key(self._selected_text_annotation_uid),
            self._annotation_identity_for_key(
                self._selected_dimension_text_label_target()
            ),
            self._selected_condition_text_label_target(),
        )

    def _restore_text_toolbar_targets(
        self,
        targets: tuple[tuple[str, str] | None, tuple[str, str] | None, object],
    ) -> None:
        text_identity, dimension_label_identity, condition_label_target = targets
        self._restore_selected_text_annotation_toolbar(
            self._annotation_key_for_identity(text_identity)
        )
        self._restore_selected_dimension_text_label_toolbar(
            self._annotation_key_for_identity(dimension_label_identity)
        )
        self._restore_selected_condition_text_label_toolbar(condition_label_target)

    def _capture_overlay_selection(self) -> _SavedOverlaySelection:
        selected_uids = set(self._selected_uids)
        takeoff_selection, annotation_selection = self._selected_overlay_identities()
        pending_takeoffs, pending_annotations = self._overlay_identities_for_keys(
            self._pending_mutation_uids
        )
        return _SavedOverlaySelection(
            selected_uids,
            takeoff_selection,
            annotation_selection,
            pending_takeoffs,
            pending_annotations,
        )

    def _restore_overlay_selection(self, saved: _SavedOverlaySelection) -> None:
        self._restore_selected_overlay_identities(
            saved.takeoff_selection,
            saved.annotation_selection,
        )
        self._restore_pending_overlay_identities(
            saved.pending_takeoffs,
            saved.pending_annotations,
        )

    def _reset_drag_state_for_overlay_refresh(self) -> None:
        self._drag_plan_item_uid = None
        self._drag_handle_index = -2
        self._drag_orig_position = []
        self._drag_item_orig_positions = {}
        self._drag_item_orig_paths = {}
        self._drag_item_orig_text_states = {}
        self._drag_uid_orig_items = {}
        self._drag_multi_orig_positions = {}
        self._drag_last_valid_new_pos = []
        self._drag_model_orig_position = None
        self._drag_position_before_edit_existed = False
        self._remove_rotate_handle()
        self._rotation_drag_uid = None
        self._rotation_drag_active = False

    def _remove_current_overlay_items(self) -> None:
        items_to_remove: set = set()
        for item in self._takeoff_items:
            items_to_remove.add(item)
        for item, _ in self._hotlink_items:
            items_to_remove.add(item)
        active_inline_item = self._active_inline_text_item()
        if active_inline_item in items_to_remove:
            self._clear_inline_text_edit_state()
        for item in items_to_remove:
            if item.scene() is self._scene:
                self._scene.removeItem(item)
        self._takeoff_items.clear()
        self._hotlink_items.clear()
        self._uid_to_items = {}

    def _restore_rotate_tool_after_overlay_refresh(self) -> None:
        if (
            self._cursor_mode not in (CURSOR_MODE_ROTATE, CURSOR_MODE_SLOPE_ROTATE)
            or self._rotation_drag_active
        ):
            return
        if self._cursor_mode == CURSOR_MODE_ROTATE:
            if not (
                self._selected_uids and self._create_rotate_handle(self._selected_uids)
            ):
                self._apply_cursor_mode(CURSOR_MODE_SELECT)
                self.cursor_mode_change_requested.emit(CURSOR_MODE_SELECT)
        elif (
            self._cursor_mode == CURSOR_MODE_SLOPE_ROTATE
            and not self._create_slope_rotate_handle()
        ):
            self._apply_cursor_mode(CURSOR_MODE_SELECT)
            self.cursor_mode_change_requested.emit(CURSOR_MODE_SELECT)

    def refresh_current_page_overlays(
        self,
        page: Page,
        takeoffs: list[Takeoff],
        conditions: dict[str, Condition],
        color_map: dict[str, str],
        **options: Unpack[OverlayRefreshOptions],
    ) -> bool:
        reject_unknown_options(
            "refresh_current_page_overlays", options, OverlayRefreshOptions
        )
        bid_ref = options.get("bid_ref")
        takeoffs, annotations = self._keep_newer_local_edits(
            page, takeoffs, options.get("annotations")
        )
        hidden_layer_uids = options.get("hidden_layer_uids")
        changed_takeoff_uids = options.get("changed_takeoff_uids")
        changed_annotation_uids = options.get("changed_annotation_uids")
        changed_annotation_types = options.get("changed_annotation_types")
        force_overlay_refresh = options.get("force_overlay_refresh", False)
        page_area_selections = self._snapshot_page_area_selections(
            options.get("page_area_selections")
        )
        if self._current_bid_page_uid != page.uid:
            return False
        next_render_identity = self._build_render_identity(page, bid_ref)
        if self._current_render_identity != next_render_identity:
            return False
        if page.layer_visible and not self._has_loaded_page_visual_items():
            strategy = self._load_coordinator.determine_load_strategy(page)
            if strategy.needs_async_loading:
                return False
        hidden_layers_changed = False
        if hidden_layer_uids is not None:
            next_hidden = {str(uid) for uid in hidden_layer_uids}
            hidden_layers_changed = next_hidden != self._hidden_layer_uids
            self._hidden_layer_uids = next_hidden
        if (
            not force_overlay_refresh
            and not hidden_layers_changed
            and self._can_skip_unchanged_overlay_refresh(
                _OverlayRefreshRequest(
                    page=page,
                    takeoffs=takeoffs,
                    conditions=conditions,
                    color_map=color_map,
                    annotations=annotations,
                    page_area_selections=page_area_selections,
                    bid_ref=bid_ref,
                    hidden_layer_uids=hidden_layer_uids,
                    changed_takeoff_uids=changed_takeoff_uids,
                    changed_annotation_uids=changed_annotation_uids,
                    changed_annotation_types=changed_annotation_types,
                )
            )
        ):
            return True
        if (
            not force_overlay_refresh
            and not hidden_layers_changed
            and self._try_refresh_changed_annotation_overlays(
                page=page,
                takeoffs=takeoffs,
                conditions=conditions,
                color_map=color_map,
                annotations=annotations,
                page_area_selections=page_area_selections,
                bid_ref=bid_ref,
                changed_takeoff_uids=changed_takeoff_uids,
                changed_annotation_uids=changed_annotation_uids,
                changed_annotation_types=changed_annotation_types,
            )
        ):
            self._sync_page_image_layer_visibility()
            self._update_scene_rect()
            self.viewport().update()
            return True
        if (
            not force_overlay_refresh
            and not hidden_layers_changed
            and self._try_refresh_changed_takeoff_overlays(
                page=page,
                takeoffs=takeoffs,
                conditions=conditions,
                color_map=color_map,
                annotations=annotations,
                page_area_selections=page_area_selections,
                bid_ref=bid_ref,
                changed_takeoff_uids=changed_takeoff_uids,
            )
        ):
            self._sync_page_image_layer_visibility()
            self._update_scene_rect()
            self.viewport().update()
            return True
        self._refresh_overlays(
            page,
            takeoffs,
            conditions,
            color_map,
            annotations,
            page_area_selections,
            bid_ref,
        )
        self._sync_page_image_layer_visibility()
        self._update_scene_rect()
        self.viewport().update()
        return True

    def refresh_page_area_selection(
        self, page_area_selections: dict[str, str | None]
    ) -> bool:
        page = self._current_page
        if page is None:
            return False
        next_selections = self._snapshot_page_area_selections(page_area_selections)
        previous_selections = self._current_page_area_selections
        changed_uids = [
            uid
            for uid, takeoff in self._current_takeoffs.items()
            if self._color_service.is_inactive_area_takeoff(
                takeoff, previous_selections
            )
            != self._color_service.is_inactive_area_takeoff(takeoff, next_selections)
        ]
        if not changed_uids:
            self._current_page_area_selections = next_selections
            return True
        refreshed = self._try_refresh_changed_takeoff_overlays(
            page=page,
            takeoffs=list(self._current_takeoffs.values()),
            conditions=self._current_conditions,
            color_map=self._current_color_map,
            annotations=list(self._current_annotations.values()),
            page_area_selections=next_selections,
            bid_ref=self._current_bid_ref,
            changed_takeoff_uids=changed_uids,
            allow_page_area_change=True,
        )
        if refreshed:
            self._sync_page_image_layer_visibility()
            self._update_scene_rect()
            self.viewport().update()
        return refreshed

    def _can_skip_unchanged_overlay_refresh(
        self, request: _OverlayRefreshRequest
    ) -> bool:
        if (
            request.changed_takeoff_uids
            or request.changed_annotation_uids
            or request.changed_annotation_types
        ):
            return False
        if request.hidden_layer_uids is None:
            return False
        if self._has_unflushed_overlay_edits():
            return False
        if not self._overlay_refresh_models_match(request):
            return False
        return self._incoming_annotations_match_current(request.annotations)

    def _has_unflushed_overlay_edits(self) -> bool:
        if self._defer_page_visual_reveal:
            return True
        if self._editing_annotation_uids():
            return True
        return bool(self._dirty_positions or self._dirty_ann_positions)

    def _overlay_refresh_models_match(self, request: _OverlayRefreshRequest) -> bool:
        if request.page != self._current_page:
            return False
        if request.bid_ref != self._current_bid_ref:
            return False
        return self._overlay_inputs_match_current(
            request.takeoffs,
            request.conditions,
            request.color_map,
            request.page_area_selections,
        )

    def _overlay_inputs_match_current(
        self,
        takeoffs: list[Takeoff],
        conditions: dict[str, Condition],
        color_map: dict[str, str],
        page_area_selections: dict[str, str | None] | None,
    ) -> bool:
        incoming_takeoffs = {str(takeoff.uid): takeoff for takeoff in takeoffs}
        if incoming_takeoffs != self._current_takeoffs:
            return False
        return self._overlay_styles_match_current(
            conditions, color_map, page_area_selections
        )

    def _overlay_styles_match_current(
        self,
        conditions: dict[str, Condition],
        color_map: dict[str, str],
        page_area_selections: dict[str, str | None] | None,
        *,
        allow_page_area_change: bool = False,
    ) -> bool:
        if conditions != self._current_conditions:
            return False
        if color_map != self._current_color_map:
            return False
        return (
            allow_page_area_change
            or page_area_selections == self._current_page_area_selections
        )

    def _incoming_annotations_match_current(
        self, annotations: list[BidAnnotation] | None
    ) -> bool:
        annotation_dict, db_uid_map = _build_annotation_dict(
            annotations or [],
            takeoff_uids=set(self._current_takeoffs.keys()),
        )
        if annotation_dict != self._current_annotations:
            return False
        if db_uid_map != self._ann_db_uid_map:
            return False
        if (
            self._annotation_keys_by_identity(
                self._current_annotations, self._ann_db_uid_map
            )
            is None
        ):
            return False
        return (
            self._annotation_keys_by_identity(annotation_dict, db_uid_map) is not None
        )

    def _annotation_event_identities(
        self,
        annotation_uids: list[str] | None,
        annotation_types: list[str] | None,
    ) -> set[tuple[str, str]] | None:
        if not annotation_uids or not annotation_types:
            return None
        if len(annotation_uids) != len(annotation_types):
            return None
        identities: set[tuple[str, str]] = set()
        for uid, annotation_type in zip(
            annotation_uids, annotation_types, strict=False
        ):
            uid_key = str(uid or "")
            type_key = str(annotation_type or "")
            if not uid_key or not type_key:
                return None
            identities.add((uid_key, type_key))
        return identities or None

    def _annotation_identity(
        self,
        key: str,
        annotation: BidAnnotation,
        db_uid_map: dict[str, str],
    ) -> tuple[str, str]:
        return (
            str(db_uid_map.get(key, annotation.uid)),
            str(annotation.annotation_type),
        )

    def _annotation_keys_by_identity(
        self,
        annotations: dict[str, BidAnnotation],
        db_uid_map: dict[str, str],
    ) -> dict[tuple[str, str], str] | None:
        result: dict[tuple[str, str], str] = {}
        for key, annotation in annotations.items():
            identity = self._annotation_identity(key, annotation, db_uid_map)
            if identity in result:
                return None
            result[identity] = key
        return result

    def _overlay_identities_for_keys(
        self, keys: set[str]
    ) -> tuple[set[str], set[tuple[str, str]]]:
        takeoffs = keys.intersection(self._current_takeoffs)
        annotations = {
            self._annotation_identity(key, annotation, self._ann_db_uid_map)
            for key, annotation in self._current_annotations.items()
            if key in keys
        }
        return takeoffs, annotations

    def _overlay_keys_for_identities(
        self,
        takeoff_uids: set[str],
        annotation_identities: set[tuple[str, str]],
    ) -> set[str]:
        annotation_keys = self._annotation_keys_by_identity(
            self._current_annotations,
            self._ann_db_uid_map,
        )
        selected_annotations = (
            {
                annotation_keys[identity]
                for identity in annotation_identities
                if identity in annotation_keys
            }
            if annotation_keys is not None
            else set()
        )
        return takeoff_uids.intersection(self._current_takeoffs) | selected_annotations

    def _selected_overlay_identities(
        self,
    ) -> tuple[set[str], set[tuple[str, str]]]:
        return self._overlay_identities_for_keys(self._selected_uids)

    def _restore_selected_overlay_identities(
        self,
        takeoff_uids: set[str],
        annotation_identities: set[tuple[str, str]],
    ) -> None:
        self._selected_uids = self._overlay_keys_for_identities(
            takeoff_uids,
            annotation_identities,
        )

    def _restore_pending_overlay_identities(
        self,
        takeoff_uids: set[str],
        annotation_identities: set[tuple[str, str]],
    ) -> None:
        previous = set(self._pending_mutation_uids)
        self._pending_mutation_uids = self._overlay_keys_for_identities(
            takeoff_uids,
            annotation_identities,
        )
        for key in previous.symmetric_difference(self._pending_mutation_uids):
            self._apply_pending_mutation_visual(key)

    def _annotation_identity_for_key(self, key: str | None) -> tuple[str, str] | None:
        if key is None:
            return None
        annotation = self._current_annotations.get(key)
        if annotation is None:
            return None
        return self._annotation_identity(key, annotation, self._ann_db_uid_map)

    def _annotation_key_for_identity(
        self, identity: tuple[str, str] | None
    ) -> str | None:
        if identity is None:
            return None
        annotation_keys = self._annotation_keys_by_identity(
            self._current_annotations,
            self._ann_db_uid_map,
        )
        if annotation_keys is None:
            return None
        return annotation_keys.get(identity)

    def _editing_annotation_uids(self) -> set[str]:
        return {
            uid
            for uid in (
                self._editing_text_annotation_uid,
                self._draft_text_annotation_uid,
                self._editing_named_view_uid,
                self._draft_named_view_uid,
            )
            if uid
        }

    def _remove_annotation_overlay_items(self, keys: set[str]) -> None:
        if (
            self._editing_named_view_uid in keys
            or self._editing_text_annotation_uid in keys
        ):
            self._clear_inline_text_edit_state()
        removed_items = set()
        for key in keys:
            for item in self._uid_to_items.pop(key, []):
                removed_items.add(item)
        if not removed_items:
            return
        for item in removed_items:
            if item.scene() is self._scene:
                self._scene.removeItem(item)
        self._takeoff_items = [
            item for item in self._takeoff_items if item not in removed_items
        ]
        self._hotlink_items = [
            (item, target)
            for item, target in self._hotlink_items
            if item not in removed_items
        ]

    def _try_refresh_changed_annotation_overlays(
        self,
        *,
        page: Page,
        takeoffs: list[Takeoff],
        conditions: dict[str, Condition],
        color_map: dict[str, str],
        annotations: list[BidAnnotation] | None,
        page_area_selections: dict[str, str | None] | None,
        bid_ref: BidRef | None,
        changed_takeoff_uids: list[str] | None,
        changed_annotation_uids: list[str] | None,
        changed_annotation_types: list[str] | None,
    ) -> bool:
        if changed_takeoff_uids:
            return False
        changed_identities = self._annotation_event_identities(
            changed_annotation_uids, changed_annotation_types
        )
        if changed_identities is None:
            return False
        if not self._overlay_inputs_match_current(
            takeoffs, conditions, color_map, page_area_selections
        ):
            return False
        plan = self._annotation_refresh_plan(annotations, changed_identities)
        if plan is None:
            return False
        saved_text_targets = self._capture_text_toolbar_targets()
        saved = self._capture_overlay_selection()
        self._remove_annotation_overlay_items(plan.affected_current_keys)
        new_items, hotlinks, ann_uid_to_items = self._build_changed_annotation_items(
            page, plan
        )
        self._takeoff_items.extend(new_items)
        self._hotlink_items.extend(hotlinks)
        self._adopt_incoming_overlay_state(
            page,
            bid_ref,
            conditions,
            color_map,
            page_area_selections,
            plan.annotation_dict,
            plan.db_uid_map,
        )
        for key in plan.affected_incoming_keys:
            self._register_uid_items(key, ann_uid_to_items.get(key, []))
        self._prepare_new_overlay_items(new_items)
        self._restore_overlay_selection(saved)
        affected_keys = plan.affected_current_keys | plan.affected_incoming_keys
        if (
            self._selected_uids != saved.selected_uids
            or saved.selected_uids & affected_keys
        ):
            self.update_selection_visuals()
        self._restore_text_toolbar_targets(saved_text_targets)
        self._restore_rotate_tool_after_overlay_refresh()
        self._update_cursor()
        return True

    def _annotation_refresh_plan(
        self,
        annotations: list[BidAnnotation] | None,
        changed_identities: set[tuple[str, str]],
    ) -> _AnnotationRefreshPlan | None:
        incoming_annotations = self._annotations_with_dirty_positions(annotations or [])
        annotation_dict, db_uid_map = _build_annotation_dict(
            incoming_annotations or [],
            takeoff_uids=set(self._current_takeoffs.keys()),
        )
        current_by_identity = self._annotation_keys_by_identity(
            self._current_annotations, self._ann_db_uid_map
        )
        incoming_by_identity = self._annotation_keys_by_identity(
            annotation_dict, db_uid_map
        )
        if current_by_identity is None or incoming_by_identity is None:
            return None
        current_identities = set(current_by_identity)
        incoming_identities = set(incoming_by_identity)
        if not changed_identities.issubset(current_identities | incoming_identities):
            return None
        affected_current = current_identities & changed_identities
        affected_incoming = incoming_identities & changed_identities
        if not affected_current and not affected_incoming:
            return None
        if (current_identities - changed_identities) != (
            incoming_identities - changed_identities
        ):
            return None
        if not self._unchanged_annotations_match(
            current_identities - changed_identities,
            current_by_identity,
            incoming_by_identity,
            annotation_dict,
        ):
            return None
        affected_current_keys = {
            current_by_identity[identity] for identity in affected_current
        }
        affected_incoming_keys = {
            incoming_by_identity[identity] for identity in affected_incoming
        }
        editing_uids = self._editing_annotation_uids()
        if editing_uids and (
            editing_uids & affected_current_keys
            or editing_uids & affected_incoming_keys
            or editing_uids & {identity[0] for identity in changed_identities}
        ):
            return None
        return _AnnotationRefreshPlan(
            annotation_dict,
            db_uid_map,
            affected_current_keys,
            affected_incoming_keys,
        )

    def _unchanged_annotations_match(
        self,
        unchanged_identities: set[tuple[str, str]],
        current_by_identity: dict[tuple[str, str], str],
        incoming_by_identity: dict[tuple[str, str], str],
        annotation_dict: dict[str, BidAnnotation],
    ) -> bool:
        for identity in unchanged_identities:
            current_key = current_by_identity[identity]
            incoming_key = incoming_by_identity[identity]
            if current_key != incoming_key:
                return False
            if self._current_annotations[current_key] != annotation_dict[incoming_key]:
                return False
        return True

    def _build_changed_annotation_items(
        self, page: Page, plan: _AnnotationRefreshPlan
    ) -> tuple[
        list[QGraphicsItem],
        "list[tuple[QGraphicsItem, HotlinkDto]]",
        dict[str, list[QGraphicsItem]],
    ]:
        page_info = self._scene_builder.build_page_info(
            page,
            self._pdf_width_pts,
            self._pdf_height_pts,
            self._scene_scale,
            page.rotation,
        )
        annotations_to_render = [
            (key, annotation)
            for key, annotation in plan.annotation_dict.items()
            if key in plan.affected_incoming_keys
        ]
        if not annotations_to_render:
            return [], [], {}
        return self._scene_builder.add_annotation_overlays(
            self._scene,
            annotations_to_render,
            page_info,
            self._current_bid_page_uid,
        )

    def _adopt_incoming_overlay_state(
        self,
        page: Page,
        bid_ref: BidRef | None,
        conditions: dict[str, Condition],
        color_map: dict[str, str],
        page_area_selections: dict[str, str | None] | None,
        annotation_dict: dict[str, BidAnnotation],
        db_uid_map: dict[str, str],
    ) -> None:
        self._current_page = page
        self._current_bid_page_uid = page.uid
        self._current_bid_ref = bid_ref
        self._current_render_identity = self._build_render_identity(page, bid_ref)
        self._current_conditions = conditions
        self._current_color_map = color_map
        self._current_page_area_selections = page_area_selections
        self._current_annotations = annotation_dict
        self._ann_db_uid_map = db_uid_map

    def _prepare_new_overlay_items(self, new_items: list[QGraphicsItem]) -> None:
        page_transform = self._current_page_transform()
        if page_transform is not None:
            for item in new_items:
                apply_page_transform(item, page_transform)
        if self._defer_page_visual_reveal:
            for item in new_items:
                item.setVisible(False)

    def _try_refresh_changed_takeoff_overlays(
        self,
        page: Page,
        takeoffs: list[Takeoff],
        conditions: dict[str, Condition],
        color_map: dict[str, str],
        annotations: list[BidAnnotation] | None,
        page_area_selections: dict[str, str | None] | None,
        bid_ref: BidRef | None,
        changed_takeoff_uids: list[str] | None,
        allow_page_area_change: bool = False,
    ) -> bool:
        if not changed_takeoff_uids:
            return False
        current_by_uid = {
            str(uid): takeoff for uid, takeoff in self._current_takeoffs.items()
        }
        incoming_by_uid = {str(takeoff.uid): takeoff for takeoff in takeoffs}
        changed_uids = {str(uid) for uid in changed_takeoff_uids if uid}
        if not self._takeoff_change_is_isolated(
            current_by_uid, incoming_by_uid, changed_uids
        ):
            return False
        if not self._overlay_styles_match_current(
            conditions,
            color_map,
            page_area_selections,
            allow_page_area_change=allow_page_area_change,
        ):
            return False
        annotation_dict, db_uid_map = _build_annotation_dict(
            annotations or [],
            takeoff_uids=set(incoming_by_uid),
        )
        if (
            annotation_dict != self._current_annotations
            or db_uid_map != self._ann_db_uid_map
        ):
            return False
        if any(uid in self._current_annotations for uid in changed_uids):
            return False
        affected_current_uids, affected_incoming_uids = _takeoff_refresh_closure(
            current_by_uid, incoming_by_uid, changed_uids
        )
        built = self._build_changed_takeoff_items(
            page,
            takeoffs,
            [incoming_by_uid[uid] for uid in sorted(affected_incoming_uids)],
            conditions,
            color_map,
            page_area_selections,
        )
        if built is None or set(built[1]) != affected_incoming_uids:
            self._remove_unused_overlay_items(built)
            return False
        new_items, uid_to_items = built
        label_target = self._selected_condition_text_label_target()
        saved = self._capture_overlay_selection()
        self._remove_annotation_overlay_items(affected_current_uids)
        self._adopt_incoming_overlay_state(
            page,
            bid_ref,
            conditions,
            color_map,
            page_area_selections,
            annotation_dict,
            db_uid_map,
        )
        self._current_takeoffs = incoming_by_uid
        for uid in sorted(affected_incoming_uids):
            self._register_uid_items(uid, uid_to_items[uid])
        self._takeoff_items.extend(new_items)
        self._scene_builder.update_takeoff_overlay_z_values(
            takeoffs,
            self._uid_to_items,
        )
        self._prepare_new_overlay_items(new_items)
        self._restore_overlay_selection(saved)
        if (
            self._selected_uids != saved.selected_uids
            or saved.selected_uids & changed_uids
        ):
            self.update_selection_visuals()
        if label_target is not None and label_target[0] in affected_current_uids:
            self._move_text_toolbar_to_rebuilt_label(*label_target)
        self._invalidate_snap_index()
        self._cancel_backout_if_invalid()
        self._restore_rotate_tool_after_overlay_refresh()
        self._update_cursor()
        return True

    def _move_text_toolbar_to_rebuilt_label(
        self, takeoff_uid: str, label_kind: str
    ) -> None:
        item = self._condition_label_text_item(takeoff_uid, label_kind)
        if item is None:
            self._clear_text_toolbar_target()
            return
        self._show_text_toolbar_for_item(item, annotation_uid=None)

    @staticmethod
    def _takeoff_change_is_isolated(
        current_by_uid: dict[str, Takeoff],
        incoming_by_uid: dict[str, Takeoff],
        changed_uids: set[str],
    ) -> bool:
        current_uids = set(current_by_uid)
        incoming_uids = set(incoming_by_uid)
        if not changed_uids or not changed_uids.intersection(
            current_uids | incoming_uids
        ):
            return False
        if current_uids.symmetric_difference(incoming_uids) - changed_uids:
            return False
        unchanged_uids = (current_uids & incoming_uids) - changed_uids
        return not any(
            current_by_uid[uid] != incoming_by_uid[uid] for uid in unchanged_uids
        )

    def _build_changed_takeoff_items(
        self,
        page: Page,
        takeoffs: list[Takeoff],
        affected_takeoffs: list[Takeoff],
        conditions: dict[str, Condition],
        color_map: dict[str, str],
        page_area_selections: dict[str, str | None] | None,
    ) -> tuple[list[QGraphicsItem], dict[str, list[QGraphicsItem]]] | None:
        try:
            page_info = self._scene_builder.build_page_info(
                page,
                self._pdf_width_pts,
                self._pdf_height_pts,
                self._scene_scale,
                page.rotation,
            )
            if not affected_takeoffs:
                return [], {}
            return self._scene_builder.add_takeoff_overlays_subset(
                self._scene,
                takeoffs,
                affected_takeoffs,
                conditions,
                color_map,
                page_info,
                page_area_selections,
                inactive_object_color=self._inactive_object_color,
            )
        except ValueError:
            return None

    def _remove_unused_overlay_items(
        self,
        built: tuple[list[QGraphicsItem], dict[str, list[QGraphicsItem]]] | None,
    ) -> None:
        if built is None:
            return
        for item in built[0]:
            if item.scene() is self._scene:
                self._scene.removeItem(item)

    def clear(
        self,
        preserve_place_session: bool = False,
        *,
        preserve_deferred_selection: bool = False,
        notify_page_cleared: bool = True,
        report_selection_cleared: bool = True,
    ):
        had_page = self._current_bid_page_uid is not None
        if not preserve_deferred_selection:
            self._selection_revision += 1
        if self._prefetch_coordinator is not None:
            self._prefetch_coordinator.cancel_pending()
        self._reset_render_loading()
        self._clear_missing_page_file_status()
        self.cancel_overlay_move_mode(restore_preview=True)
        self.finish_intelligent_paste_placement()
        self._clear_place_session_for_reset(preserve_place_session)
        self._flush_dirty_rotations()
        self._flush_dirty_positions()
        self._clear_page_visual_items()
        self._clear_scene_overlay_models()
        self._clear_drag_and_rotation_state()
        if not preserve_place_session:
            self._apply_cursor_mode(CURSOR_MODE_SELECT)
        self._clear_paste_backout_session()
        self._clear_current_page_state()
        if report_selection_cleared:
            self.takeoff_selection_changed.emit([])
        if not preserve_place_session:
            self.cursor_mode_change_requested.emit(CURSOR_MODE_SELECT)
        if notify_page_cleared and had_page:
            self.page_cleared.emit()

    def _clear_place_session_for_reset(self, preserve_place_session: bool) -> None:
        if self._place_session_uid is not None and not preserve_place_session:
            self._exit_place_mode()
        elif preserve_place_session and self._place_session_uid is not None:
            self.clear_place_preview()
            self._reset_place_session_state()
        if preserve_place_session and self._annotation_place_type is not None:
            self.clear_place_preview()
            self._set_area_placement_in_progress(False)
            self._annotation_place_points = []
            self._annotation_place_dragging = False
            self._annotation_area_rect_dragging = False
        if not preserve_place_session:
            self._clear_backout_state()
            self._exit_annotation_place_mode()

    def _clear_page_visual_items(self) -> None:
        self._cancel_high_res_frame_requests()
        if self._is_live_graphics_item(self._background_item):
            self._background_item.clear_image()
        if self._is_live_graphics_item(self._visible_frame_item):
            self._visible_frame_item.clear_image()
        for item in self._overlay_items:
            if self._is_live_graphics_item(item):
                item.setPixmap(QPixmap())
        self._visible_frame_item = None
        self._visible_frame_key = None
        self._visible_frame_metadata = None
        self._pending_visible_frame_metadata = None
        self._visible_frame_kind = None
        self._visible_frame_scale = 0.0
        self._cancel_optional_base_correction()
        self._base_raster_scale = 0.0

    def _clear_scene_overlay_models(self) -> None:
        self._selection_items.clear()
        self._handle_infos.clear()
        self._selected_uids.clear()
        self._transform_waiting_for_lease = None
        self._clear_text_selection()
        self._clear_inline_text_edit_state()
        self._remove_text_annotation_draft()
        self._remove_named_view_draft()
        self._takeoff_items.clear()
        self._hotlink_items.clear()
        self._uid_to_items = {}
        self._background_item = None
        self._overlay_items = []
        self._white_canvas_item = None
        self._scene.clear()
        self._current_takeoffs = {}
        self._invalidate_snap_index()
        self._cancel_pdf_snap_request()
        self._current_conditions = {}
        self._current_color_map = {}
        self._current_page_area_selections = None
        self._current_annotations = {}
        self._ann_db_uid_map = {}
        self._hidden_layer_uids.clear()

    def _clear_drag_and_rotation_state(self) -> None:
        if self._rubber_band is not None:
            self._rubber_band.hide()
        self._select_band_origin = None
        self._select_band_active = False
        self._select_band_dragged = False
        self._press_changed_selection = False
        self._zoom_press_ctrl = False
        self._rubber_band_origin = None
        self._drag_plan_item_uid = None
        self._drag_handle_index = -2
        self._drag_orig_position = []
        self._drag_handle_corner_count = 0
        self._drag_item_orig_positions = {}
        self._drag_item_orig_paths = {}
        self._drag_item_orig_text_states = {}
        self._drag_uid_orig_items = {}
        self._drag_multi_orig_positions = {}
        self._drag_last_valid_new_pos = []
        self._drag_model_orig_position = None
        self._drag_position_before_edit_existed = False
        self._rotate_handle_item = None
        self._rotate_line_item = None
        self._rotate_line_outline_item = None
        self._rotate_handle_uid = None
        self._rotate_center_scene = QtCore.QPointF()
        self._rotate_handle_radius = 0.0
        self._rotation_drag_uid = None
        self._rotation_drag_active = False
        self._rotation_drag_last_angle = 0.0
        self._rotation_drag_accumulated_deg = 0.0
        self._rotation_drag_snapped_deg = 0.0
        self._rotation_drag_preview_items = []
        self._rotation_drag_text_previews = []
        self._rotation_drag_handle_origins = []
        self._rotation_drag_orig_positions = {}
        self._rotation_drag_orig_rotations = {}
        self._rotate_ost_center = (0.0, 0.0)
        self._dirty_rotations.clear()
        self._rotation_before_edit.clear()

    def _clear_paste_backout_session(self) -> None:
        if self._paste_backout_active:
            self._paste_backout_active = False
            self._paste_backout_sources = []
            self._paste_backout_source_bid_uid = None
            self._paste_backout_group_centroid = (0.0, 0.0)
            self.clear_paste_backout_preview()

    def _clear_current_page_state(self) -> None:
        self._current_page = None
        self._current_bid_ref = None
        self._current_bid_page_uid = None
        self._current_render_identity = None
        self._current_load_token = ""
        self._advance_render_generation()
        self._current_rotation = 0
        self._current_flip_x = False
        self._current_flip_y = False
        self._overlay_move_preview_base_item = None
        self._overlay_move_preview_overlay_item = None
        self._overlay_move_preview_base_request_id = None
        self._overlay_move_preview_overlay_request_id = None
        self._overlay_move_hidden_visual_visibility.clear()
        self._overlay_move_normal_visuals_hidden = False
        self._can_zoom_rerender = False
        self._is_composite_mode = False
        self._loaded_visual_kind = None
        self._pdf_width_pts = 0.0
        self._pdf_height_pts = 0.0
        self._overlay_pdf_width_pts = 0.0
        self._overlay_pdf_height_pts = 0.0
        self._clear_pdf_text_cache()
        self._load_geometry_ready = False
        self._load_view_applied = False
        self._load_user_view_changed = False
        self._load_waiting_for_visibility = False
        self._load_geometry_notified = False
        self._saved_scroll_state = None
        self._pending_page_data = None
        self._deferred_page_visual_result = None

    def set_cursor_mode(self, mode: str) -> None:
        if mode in EDITING_CURSOR_MODES and not (
            self._can_begin_annotation_placement()
            if mode == CURSOR_MODE_ANNOTATION_PLACE
            else self._editing_enabled
        ):
            return
        if not self._finish_inline_text_edit_before_tool_change():
            return
        if mode not in (CURSOR_MODE_MOVE_OVERLAY, CURSOR_MODE_MOVE_OVERLAY_HANDLE):
            self.cancel_overlay_move_mode(restore_preview=True)
        if mode not in (CURSOR_MODE_ROTATE, CURSOR_MODE_SLOPE_ROTATE):
            self._remove_rotate_handle()
        if mode != CURSOR_MODE_SELECT:
            self.finish_intelligent_paste_placement()
        if mode == CURSOR_MODE_PLACE:
            self._exit_annotation_place_mode()
            if not self.enter_place_mode():
                return
        else:
            self._exit_place_mode()
            if mode != CURSOR_MODE_ANNOTATION_PLACE:
                self._exit_annotation_place_mode()
            self._clear_backout_state()
        self._apply_cursor_mode(mode)
        self.cursor_mode_change_requested.emit(mode)

    def update_color_map(self, color_map: dict[str, str]) -> None:
        self._current_color_map = color_map

    def activate_place_for_condition(
        self, condition_uid: str, all_condition_uids: list | None = None
    ) -> bool:
        if not self._editing_enabled:
            return False
        self.cancel_overlay_move_mode(restore_preview=True)
        self._remove_rotate_handle()
        self.finish_intelligent_paste_placement()
        self._exit_annotation_place_mode()
        if not PlacementModeMixin.enter_place_mode_for_condition(self, condition_uid):
            return False
        self._place_all_condition_uids = self._secondary_place_condition_uids(
            condition_uid, all_condition_uids or []
        )
        self._apply_cursor_mode(CURSOR_MODE_PLACE)
        self.cursor_mode_change_requested.emit(CURSOR_MODE_PLACE)
        return True

    def activate_annotation_placement(self, annotation_type: str) -> bool:
        if not self._finish_inline_text_edit_before_tool_change():
            return False
        if not self._can_begin_annotation_placement():
            return False
        self.cancel_overlay_move_mode(restore_preview=True)
        self._remove_rotate_handle()
        self.finish_intelligent_paste_placement()
        if not self._current_bid_page_uid:
            return False
        self._exit_place_mode()
        self._clear_backout_state()
        activated = self._enter_annotation_place_mode(annotation_type)
        if not activated:
            return False
        self._apply_cursor_mode(CURSOR_MODE_ANNOTATION_PLACE)
        self.cursor_mode_change_requested.emit(CURSOR_MODE_ANNOTATION_PLACE)
        return True

    @property
    def annotation_place_type(self) -> str | None:
        return self._annotation_place_type

    def _secondary_place_condition_uids(self, active_uid: str, uids: list) -> list:
        active = self._current_conditions.get(active_uid)
        if not active:
            return []
        same_type = []
        seen = {active_uid}
        for uid in uids or []:
            if uid in seen:
                continue
            seen.add(uid)
            condition = self._current_conditions.get(uid)
            if (
                condition
                and condition.layer_visible
                and condition.condition_type == active.condition_type
            ):
                same_type.append(uid)
        return same_type

    def enter_backout_mode(self, parent_uid: str) -> bool:
        if not self._editing_enabled:
            return False
        parent_uid = self._valid_backout_parent_uid(parent_uid)
        if not parent_uid:
            self._clear_backout_state()
            return False
        self._set_backout_state(
            parent_uid, self._current_takeoffs[parent_uid].condition_uid
        )
        return True

    def is_inside_parent(self, ost_x: float, ost_y: float) -> bool:
        if not self._backout_parent_uid:
            return False
        parent = self._current_takeoffs.get(self._backout_parent_uid)
        if not parent or not parent.position:
            return False
        cs = self._scene_builder.get_coordinate_system()
        parent_pos = cs.parse_position(parent.position)
        if not parent_pos or len(parent_pos) < _MIN_AREA_POSITION_LENGTH:
            return False
        parent_outline = PlanOutline(cs.transform_vertices_to_2d(parent_pos))
        return parent_outline.covers(*cs.transform_vertices_to_2d([ost_x, ost_y]))

    def cancel_place_mode(self) -> None:
        self._exit_place_mode()
        self._exit_annotation_place_mode()
        self._clear_backout_state()
        self._apply_cursor_mode(CURSOR_MODE_SELECT)
        self.cursor_mode_change_requested.emit(CURSOR_MODE_SELECT)

    def cancel_backout_mode(self) -> None:
        self._clear_backout_state()

    def begin_paste_backout(
        self,
        takeoffs: list,
        extras_by_uid: dict[str, dict],
        source_bid_uid: str | None,
        *,
        conditions=None,
    ) -> bool:
        if not self._editing_enabled:
            return False
        conditions = self._current_conditions if conditions is None else conditions
        valid_takeoffs = [
            t
            for t in takeoffs
            if t
            and t.position
            and (
                len(t.position) >= _MIN_AREA_POSITION_LENGTH
                or (
                    len(t.position) >= _TWO_POINT_POSITION_LENGTH
                    and t.condition_uid in conditions
                    and conditions[t.condition_uid].is_linear
                )
                or (
                    len(t.position) == _POINT_COORDINATE_COUNT
                    and t.condition_uid in conditions
                    and (
                        conditions[t.condition_uid].is_attachment
                        or conditions[t.condition_uid].is_count
                    )
                )
            )
        ]
        if not valid_takeoffs or len(valid_takeoffs) != len(takeoffs):
            return False
        has_host = any(
            not t.is_hole
            and self._current_conditions.get(t.condition_uid) is not None
            and self._current_conditions[t.condition_uid].is_area
            for t in self._current_takeoffs.values()
        )
        if not has_host:
            return False
        self.cancel_overlay_move_mode(restore_preview=True)
        self._remove_rotate_handle()
        self.finish_intelligent_paste_placement()
        self._exit_place_mode()
        self._exit_annotation_place_mode()
        self._clear_backout_state()
        sources: list[dict] = []
        all_vertex_xs: list[float] = []
        all_vertex_ys: list[float] = []
        for t in valid_takeoffs:
            pos = list(t.position)
            n = len(pos) // 2
            for i in range(n):
                all_vertex_xs.append(pos[i * 2])
                all_vertex_ys.append(pos[i * 2 + 1])
            sources.append(
                {
                    "condition_uid": t.condition_uid,
                    "condition": deepcopy(conditions.get(t.condition_uid)),
                    "uid": str(t.uid),
                    "parent_uid": str(t.parent_uid),
                    "curve": t.curve,
                    "position": pos,
                    "rotation": t.rotation,
                    "is_negative": t.is_negative,
                    "extras": dict(extras_by_uid.get(t.uid, {})),
                }
            )
        group_cx = sum(all_vertex_xs) / len(all_vertex_xs)
        group_cy = sum(all_vertex_ys) / len(all_vertex_ys)
        self._paste_backout_active = True
        self._paste_backout_sources = sources
        self._paste_backout_source_bid_uid = source_bid_uid
        self._paste_backout_group_centroid = (group_cx, group_cy)
        self._apply_cursor_mode(CURSOR_MODE_PASTE_BACKOUT)
        self.cursor_mode_change_requested.emit(CURSOR_MODE_PASTE_BACKOUT)
        if self._last_mouse_vp_pos is not None:
            self.update_paste_backout_preview(self.mapToScene(self._last_mouse_vp_pos))
        return True

    def cancel_paste_backout(self) -> None:
        if not self._paste_backout_active:
            return
        self._paste_backout_active = False
        self._paste_backout_sources = []
        self._paste_backout_source_bid_uid = None
        self._paste_backout_group_centroid = (0.0, 0.0)
        self.clear_paste_backout_preview()
        self._apply_cursor_mode(CURSOR_MODE_SELECT)
        self.cursor_mode_change_requested.emit(CURSOR_MODE_SELECT)

    def _set_backout_state(self, parent_uid: str, condition_uid: str) -> None:
        changed = (
            not self._backout_mode_active
            or self._backout_parent_uid != parent_uid
            or self._backout_active_uid != condition_uid
        )
        self._backout_mode_active = True
        self._backout_parent_uid = parent_uid
        self._backout_active_uid = condition_uid
        self._backout_last_valid_ost = None
        if changed:
            self.backout_mode_changed.emit(True)

    def _clear_backout_state(self) -> None:
        was_backout = self._backout_mode_active or bool(
            self._backout_parent_uid or self._backout_active_uid
        )
        if was_backout:
            self.clear_place_preview()
            self._reset_place_session_state()
        self._backout_mode_active = False
        self._backout_parent_uid = None
        self._backout_active_uid = None
        self._backout_last_valid_ost = None
        if was_backout:
            self.backout_mode_changed.emit(False)

    @property
    def tool_revision(self) -> int:
        return self._tool_revision

    def _apply_cursor_mode(self, mode: str) -> None:
        tool_state = (
            mode,
            (
                self._annotation_place_type
                if mode == CURSOR_MODE_ANNOTATION_PLACE
                else None
            ),
            self._place_session_uid if mode == CURSOR_MODE_PLACE else None,
        )
        if tool_state != self._tool_state:
            self._tool_state = tool_state
            self._tool_revision += 1
        self._cursor_mode = mode
        self._persistent_cursor_mode = mode
        if mode != CURSOR_MODE_ZOOM and not self._right_pan_active:
            self._pre_zoom_persistent_mode = None
        self._update_viewport_mouse_tracking()
        self._update_cursor()

    def _set_palette_background(self):
        set_palette_background(self, lambda c: self.setBackgroundBrush(QBrush(c)))

    def cleanup(self):
        if self._is_cleaning_up:
            return
        self._is_cleaning_up = True

        def cleanup_step(description: str, action: Callable[[], None]) -> None:
            try:
                action()
            except Exception:
                logger.exception("Failed to %s during plan-view cleanup", description)

        cleanup_step("cancel zoom debounce", self._zoom_debouncer.cancel)
        cleanup_step(
            "finish the active inline text edit",
            lambda: self._finish_active_inline_text_edit(commit=True),
        )
        cleanup_step("cancel pending renders", self._cancel_pending_renders)
        cleanup_step("clear the plan scene", self.clear)
        cleanup_step("shut down page rendering", self._rendering_service.shutdown)
        cleanup_step(
            "disconnect scene focus notifications",
            lambda: self._scene.focusItemChanged.disconnect(
                self._on_scene_focus_item_changed
            ),
        )
        cleanup_step(
            "delete the condition text toolbar",
            self._condition_text_toolbar.deleteLater,
        )
        self._condition_text_toolbar = None
        self._selected_text_item = None
        self._selected_text_annotation_uid = None
        self._selected_text_model_font_size = None
        self._selected_text_annotation_font_scale = 1.0
        self._set_inline_text_edit_target()
        self._finishing_named_view_rename = False
        self._draft_named_view_uid = None
        self._named_view_name_validator = None
        self._clear_inline_text_document()
        self._editing_text_original = ""
        self._text_annotation_inline_edit_allowed_fn = None
        self._annotation_placement_allowed_fn = None
        self._paste_allowed_fn = None
        self._rendering_service = None
        self._prefetch_coordinator = None
        self._load_coordinator = None
        self._color_service = None
        self._scene_builder = None
        self._pending_page_data = None
        self._takeoff_snap_index = None
        self._pdf_snap_index = None
        self._pdf_snap_index_key = None
        self._pdf_snap_index_complete = False
        self._pdf_snap_request_key = None
        self._pdf_snap_request_id = None
