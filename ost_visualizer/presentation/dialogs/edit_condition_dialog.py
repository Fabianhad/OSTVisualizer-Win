import re
from collections.abc import Callable
from dataclasses import dataclass
from math import isfinite
from typing import NoReturn

from PySide6 import QtCore, QtGui, QtWidgets
from shiboken6 import isValid

from ...application.dtos.update_condition_dto import (
    MAX_CONDITION_NUMBER,
    UpdateConditionDto,
)
from ...application.utils.user_text import user_error_message
from ...domain.entities.cdn_type import CdnType
from ...domain.entities.condition import Condition
from ...domain.entities.identity_refs import UsedItems
from ...domain.entities.layer import BidLayer, Layer, normalize_layer_name
from ...domain.entities.pattern import (
    BACKWARD_DIAG,
    CROSSHATCH,
    DIAG_CROSSHATCH,
    FORWARD_DIAG,
    HORIZONTAL,
    LINE_PATTERNS,
    NONE as PAT_NONE,
    SOLID,
    TRANSPARENT,
    VERTICAL,
)
from ...domain.entities.shape import (
    CIRCLE,
    ELLIPSE,
    HEXAGON,
    OCTAGON,
    RECTANGLE,
    RHOMBUS,
    SQUARE,
    TRIANGLE,
)
from ...domain.entities.tower_crane_spec import (
    NOT_A_COUNT_CONDITION_WARNING,
    TYPE_CHANGE_HIDES_CRANE_WARNING,
    has_tower_crane_tag,
)
from ...domain.services.dimension_format_service import mm_to_inches
from ...domain.services.elevation import parse_elevation, reassemble_elevation
from ...domain.services.elevation_text import (
    IMPERIAL_FEET_INCHES,
    elevation_text_inches,
    normalize_inch_marks,
)
from ...domain.services.file_error_reasons import user_failure_message
from ...shared.texts import (
    PROJECT_DATA_SERVICE_LABEL_UNKNOWN,
    UPDATE_CONDITION_USE_CASE_MESSAGE_CONDITION_NAME_CANNOT_BE_EMPTY,
    UPDATE_CONDITION_USE_CASE_MESSAGE_DISPLAY_SIZE_MUST_BE_BETWEEN_10,
)
from ..components.color_button import ColorButton
from ..config import (
    COMPACT_MARGINS,
    COMPACT_SPACING,
    EDIT_CONDITION_WINDOW_HEIGHT,
    EDIT_CONDITION_WINDOW_WIDTH,
    NO_MARGINS,
)
from ..errors import editconditiondialog_requires_read_service
from ..texts import (
    EDIT_CONDITION_DIALOG_BUTTON_APPLY,
    EDIT_CONDITION_DIALOG_BUTTON_BOTTOM,
    EDIT_CONDITION_DIALOG_BUTTON_CANCEL,
    EDIT_CONDITION_DIALOG_BUTTON_NEXT,
    EDIT_CONDITION_DIALOG_BUTTON_OK,
    EDIT_CONDITION_DIALOG_BUTTON_PREVIOUS,
    EDIT_CONDITION_DIALOG_BUTTON_TOP,
    EDIT_CONDITION_DIALOG_CHOICE_NONE,
    EDIT_CONDITION_DIALOG_CHOICE_UNKNOWN,
    EDIT_CONDITION_DIALOG_CHOICE_UNKNOWN_QUANTITY,
    EDIT_CONDITION_DIALOG_GROUP_APPEARANCE,
    EDIT_CONDITION_DIALOG_GROUP_DIMENSIONS,
    EDIT_CONDITION_DIALOG_GROUP_MEASUREMENT,
    EDIT_CONDITION_DIALOG_GROUP_NOTES,
    EDIT_CONDITION_DIALOG_GROUP_PROPERTIES,
    EDIT_CONDITION_DIALOG_GROUP_RESULTS,
    EDIT_CONDITION_DIALOG_ITEM_AREA,
    EDIT_CONDITION_DIALOG_ITEM_ATTACHMENT,
    EDIT_CONDITION_DIALOG_ITEM_BACKWARD_DIAGONAL,
    EDIT_CONDITION_DIALOG_ITEM_CIRCLE,
    EDIT_CONDITION_DIALOG_ITEM_COUNT,
    EDIT_CONDITION_DIALOG_ITEM_CROSSHATCH,
    EDIT_CONDITION_DIALOG_ITEM_DIAGONAL_CROSSHATCH,
    EDIT_CONDITION_DIALOG_ITEM_DIAMOND,
    EDIT_CONDITION_DIALOG_ITEM_ELLIPSE,
    EDIT_CONDITION_DIALOG_ITEM_FORWARD_DIAGONAL,
    EDIT_CONDITION_DIALOG_ITEM_HEXAGON,
    EDIT_CONDITION_DIALOG_ITEM_HORIZONTAL,
    EDIT_CONDITION_DIALOG_ITEM_LINEAR,
    EDIT_CONDITION_DIALOG_ITEM_NONE,
    EDIT_CONDITION_DIALOG_ITEM_OCTAGON,
    EDIT_CONDITION_DIALOG_ITEM_RECTANGLE,
    EDIT_CONDITION_DIALOG_ITEM_SOLID,
    EDIT_CONDITION_DIALOG_ITEM_SQUARE,
    EDIT_CONDITION_DIALOG_ITEM_TRANSPARENT,
    EDIT_CONDITION_DIALOG_ITEM_TRIANGLE,
    EDIT_CONDITION_DIALOG_ITEM_VERTICAL,
    EDIT_CONDITION_DIALOG_LABEL_ADD_LENGTH,
    EDIT_CONDITION_DIALOG_LABEL_COLOR,
    EDIT_CONDITION_DIALOG_LABEL_COND_NO,
    EDIT_CONDITION_DIALOG_LABEL_DEPTH,
    EDIT_CONDITION_DIALOG_LABEL_DISPLAY_SIZE,
    EDIT_CONDITION_DIALOG_LABEL_ELEVATION,
    EDIT_CONDITION_DIALOG_LABEL_GAP,
    EDIT_CONDITION_DIALOG_LABEL_HEIGHT,
    EDIT_CONDITION_DIALOG_LABEL_LAYER,
    EDIT_CONDITION_DIALOG_LABEL_NAME,
    EDIT_CONDITION_DIALOG_LABEL_PATTERN,
    EDIT_CONDITION_DIALOG_LABEL_QUANTITY,
    EDIT_CONDITION_DIALOG_LABEL_ROUND_TO,
    EDIT_CONDITION_DIALOG_LABEL_SHAPE,
    EDIT_CONDITION_DIALOG_LABEL_SLOPE,
    EDIT_CONDITION_DIALOG_LABEL_SPACING,
    EDIT_CONDITION_DIALOG_LABEL_STYLE,
    EDIT_CONDITION_DIALOG_LABEL_THICKNESS,
    EDIT_CONDITION_DIALOG_LABEL_TILE,
    EDIT_CONDITION_DIALOG_LABEL_TILE_X,
    EDIT_CONDITION_DIALOG_LABEL_TILE_Y,
    EDIT_CONDITION_DIALOG_LABEL_TYPE,
    EDIT_CONDITION_DIALOG_LABEL_UOM,
    EDIT_CONDITION_DIALOG_LABEL_WIDTH,
    EDIT_CONDITION_DIALOG_LABEL_X,
    EDIT_CONDITION_DIALOG_MESSAGE_CONDITION_NUMBER_MUST_BE_A_POSITIVE,
    EDIT_CONDITION_DIALOG_MESSAGE_CONDITION_NUMBER_MUST_BE_BETWEEN_1,
    EDIT_CONDITION_DIALOG_MESSAGE_DO_YOU_WANT_TO_SAVE_YOUR,
    EDIT_CONDITION_DIALOG_MESSAGE_FAILED_TO_CREATE_CONDITION_TYPE,
    EDIT_CONDITION_DIALOG_MESSAGE_FAILED_TO_SAVE_CONDITION,
    EDIT_CONDITION_DIALOG_MESSAGE_IS_NOT_A_VALID_DIMENSION_FOR,
    EDIT_CONDITION_DIALOG_MESSAGE_IS_NOT_A_VALID_ELEVATION,
    EDIT_CONDITION_DIALOG_MESSAGE_IS_NOT_A_VALID_NUMBER_FOR,
    EDIT_CONDITION_DIALOG_MESSAGE_LAYER_WAS_NOT_FOUND,
    EDIT_CONDITION_DIALOG_MESSAGE_MATCHES_MORE_THAN_ONE_CONDITION_TYPE,
    EDIT_CONDITION_DIALOG_MESSAGE_RISE_MUST_BE_A_FINITE_NUMBER,
    EDIT_CONDITION_DIALOG_MESSAGE_RISE_MUST_BE_A_NUMBER,
    EDIT_CONDITION_DIALOG_MESSAGE_RUN_MUST_BE_A_FINITE_NUMBER,
    EDIT_CONDITION_DIALOG_MESSAGE_RUN_MUST_BE_A_NUMBER,
    EDIT_CONDITION_DIALOG_MESSAGE_USE_FEET_AND_INCHES_WITH_UNIT,
    EDIT_CONDITION_DIALOG_MESSAGE_USE_METERS_OR_CENTIMETERS_FOR_EXAMPLE,
    EDIT_CONDITION_DIALOG_OPTION_DISPLAY_DIMENSION,
    EDIT_CONDITION_DIALOG_OPTION_DISPLAY_NAME,
    EDIT_CONDITION_DIALOG_OPTION_DISPLAY_PATTERN_WHILE_DRAWING,
    EDIT_CONDITION_DIALOG_OPTION_DROP_RUN,
    EDIT_CONDITION_DIALOG_OPTION_GRID,
    EDIT_CONDITION_DIALOG_OPTION_ROUND_QUANTITY,
    EDIT_CONDITION_DIALOG_OPTION_SET_AS_CURVED_SEGMENT,
    EDIT_CONDITION_DIALOG_OPTION_TRIM,
    EDIT_CONDITION_DIALOG_PLACEHOLDER_E_G_3_2_M,
    EDIT_CONDITION_DIALOG_PLACEHOLDER_E_G_10_6,
    EDIT_CONDITION_DIALOG_TAB_ADVANCED,
    EDIT_CONDITION_DIALOG_TAB_GENERAL,
    EDIT_CONDITION_DIALOG_TITLE_AMBIGUOUS_CONDITION_TYPE,
    EDIT_CONDITION_DIALOG_TITLE_CONDITION_TYPES,
    EDIT_CONDITION_DIALOG_TITLE_EDIT_CONDITION_PROPERTIES,
    EDIT_CONDITION_DIALOG_TITLE_INVALID_VALUE,
    EDIT_CONDITION_DIALOG_TITLE_LAYER_NOT_FOUND,
    EDIT_CONDITION_DIALOG_TITLE_SAVE_FAILED,
    EDIT_CONDITION_DIALOG_TITLE_UNSAVED_CHANGES,
    EDIT_CONDITION_DIALOG_TITLE_VALIDATION_ERROR,
    EDIT_CONDITION_DIALOG_TOOLTIP_CONDITION_STYLE_CANNOT_BE_CHANGED_AFTER,
    EDIT_CONDITION_DIALOG_TOOLTIP_DROP_RUN,
    LAYERS_DIALOG_MESSAGE_THE_LAYERS_COULD_NOT_BE_READ,
    LAYERS_DIALOG_TITLE_LAYERS,
    MESSAGEBOX_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_SAVE,
    NOTES_TAG_WARNING_TITLE,
    UI_EVENT_COORDINATOR_MESSAGE_THE_CONDITION_TYPES_COULD_NOT_BE_READ,
)
from ..utils.annotation_text_refusal import refuse_unstorable_notes
from ..utils.button_policy import apply_no_highlight_button_policy
from ..utils.dialog import closed_by_cancel_key
from ..utils.messagebox import (
    confirm_not_found,
    confirm_save_discard_cancel,
    confirm_save_with_warnings,
    show_warning,
)
from ..utils.qt_lifecycle import delete_later_if_valid
from ..utils.saved_entry_list import nothing_to_note
from ..utils.uncertain_save import is_uncertain_save, told_as_not_read_again
from ..utils.windows import remove_minimize_maximize
from ..visualization.assets.tower_crane_models import tower_crane_catalog
from .condition_types_dialog import ConditionTypesDialog, ConditionTypesDialogCallbacks
from .layers_dialog import LayersDialog, LayersDialogCallbacks

_MIN_DISPLAY_SIZE = 10
_MAX_DISPLAY_SIZE = 500


_ra = QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter
_STYLE_ITEMS = [
    (Condition.TYPE_LINEAR, EDIT_CONDITION_DIALOG_ITEM_LINEAR),
    (Condition.TYPE_AREA, EDIT_CONDITION_DIALOG_ITEM_AREA),
    (Condition.TYPE_COUNT, EDIT_CONDITION_DIALOG_ITEM_COUNT),
    (Condition.TYPE_ATTACHMENT, EDIT_CONDITION_DIALOG_ITEM_ATTACHMENT),
]
_KNOWN_STYLE_TYPES = frozenset(type_id for type_id, _label in _STYLE_ITEMS)
_COUNT_LIKE_TYPES = frozenset({Condition.TYPE_COUNT, Condition.TYPE_ATTACHMENT})
_TEXT_AFTER_FOOT_MARK = re.compile(
    r"['\u2032](?![xX][\s\u180e\u200b\u200c\u200d\u2060\ufeff]*$)\s*\S"
)
_ROUNDING_TYPES = frozenset({Condition.TYPE_LINEAR, Condition.TYPE_AREA})
_DISPLAY_NAME_TYPES = _COUNT_LIKE_TYPES | {Condition.TYPE_AREA}
_SHAPE_ITEMS = [
    (SQUARE, EDIT_CONDITION_DIALOG_ITEM_SQUARE),
    (CIRCLE, EDIT_CONDITION_DIALOG_ITEM_CIRCLE),
    (TRIANGLE, EDIT_CONDITION_DIALOG_ITEM_TRIANGLE),
    (RECTANGLE, EDIT_CONDITION_DIALOG_ITEM_RECTANGLE),
    (ELLIPSE, EDIT_CONDITION_DIALOG_ITEM_ELLIPSE),
    (RHOMBUS, EDIT_CONDITION_DIALOG_ITEM_DIAMOND),
    (HEXAGON, EDIT_CONDITION_DIALOG_ITEM_HEXAGON),
    (OCTAGON, EDIT_CONDITION_DIALOG_ITEM_OCTAGON),
]
_PATTERN_ITEMS = [
    (PAT_NONE, EDIT_CONDITION_DIALOG_ITEM_NONE),
    (SOLID, EDIT_CONDITION_DIALOG_ITEM_SOLID),
    (HORIZONTAL, EDIT_CONDITION_DIALOG_ITEM_HORIZONTAL),
    (VERTICAL, EDIT_CONDITION_DIALOG_ITEM_VERTICAL),
    (BACKWARD_DIAG, EDIT_CONDITION_DIALOG_ITEM_BACKWARD_DIAGONAL),
    (FORWARD_DIAG, EDIT_CONDITION_DIALOG_ITEM_FORWARD_DIAGONAL),
    (CROSSHATCH, EDIT_CONDITION_DIALOG_ITEM_CROSSHATCH),
    (DIAG_CROSSHATCH, EDIT_CONDITION_DIALOG_ITEM_DIAGONAL_CROSSHATCH),
    (TRANSPARENT, EDIT_CONDITION_DIALOG_ITEM_TRANSPARENT),
]
_RECT_SHAPES = frozenset({RECTANGLE, ELLIPSE})
TYPE_DEFAULTS = {
    Condition.TYPE_LINEAR: {
        "color": 13353215,
        "spacing": 4.0,
        "thickness": 4.0,
        "spacing_metric": 100.0,
        "thickness_metric": 100.0,
        "calc_type1": 1,
        "uom1": 2,
        "uom1_metric": 13,
        "shape": -1,
        "backout": False,
        "display_grid_while_drawing": False,
    },
    Condition.TYPE_AREA: {
        "color": 13353215,
        "spacing": 6.0,
        "thickness": 4.0,
        "spacing_metric": 150.0,
        "thickness_metric": 100.0,
        "calc_type1": 11,
        "uom1": 5,
        "uom1_metric": 14,
        "shape": -1,
        "backout": False,
        "display_grid_while_drawing": True,
    },
    Condition.TYPE_COUNT: {
        "color": 13353215,
        "spacing": 4.0,
        "thickness": 4.0,
        "spacing_metric": 100.0,
        "thickness_metric": 100.0,
        "calc_type1": 23,
        "uom1": 0,
        "uom1_metric": 0,
        "shape": 0,
        "backout": True,
        "display_grid_while_drawing": False,
    },
    Condition.TYPE_ATTACHMENT: {
        "color": 13353215,
        "spacing": 4.0,
        "thickness": 0.0,
        "spacing_metric": 100.0,
        "thickness_metric": 0.0,
        "calc_type1": 23,
        "uom1": 0,
        "uom1_metric": 0,
        "shape": 0,
        "backout": True,
        "display_grid_while_drawing": False,
    },
}
_DEFAULT_COUNT_WIDTH_IN = 12.0
_DEFAULT_COUNT_WIDTH_MM = 300.0


def _match_stacked_line_edit_height(
    stack: QtWidgets.QStackedWidget, *edits: QtWidgets.QLineEdit
) -> None:
    height = max(edit.sizeHint().height() for edit in edits)
    stack.setFixedHeight(height)


def _flbl(text: str) -> QtWidgets.QLabel:
    lbl = QtWidgets.QLabel(text)
    lbl.setAlignment(_ra)
    return lbl


class _RejectedFieldError(Exception):
    """A field was rejected after its warning was shown and focus moved to it."""


class _DimensionLineEdit(QtWidgets.QLineEdit):
    def __init__(
        self, display_to_inches_fn=None, inches_to_display_fn=None, parent=None
    ):
        super().__init__(parent)
        self._display_to_inches = display_to_inches_fn
        self._inches_to_display = inches_to_display_fn

    def focusOutEvent(self, event):
        text = self.text().strip()
        if text and self._display_to_inches and self._inches_to_display:
            val = self._display_to_inches(text)
            if val is not None:
                self.setText(self._inches_to_display(val))
        super().focusOutEvent(event)


def _no_stored_layer_name(_layer_uid: str) -> str:
    return ""


@dataclass(frozen=True)
class EditConditionDialogDependencies:
    cdn_types: dict[str, CdnType]
    layers: dict[str, Layer]
    has_takeoffs_fn: Callable[[str], bool]
    save_fn: Callable[[str, UpdateConditionDto], object]
    save_async_fn: object = None
    read_service: object = None
    condition_type_save_fn: object = None
    condition_type_save_async_fn: object = None
    condition_type_reload_fn: object = None
    condition_type_list_closed_fn: Callable[[], None] = nothing_to_note
    condition_type_blocked_delete_uids_fn: object = None
    condition_type_delete_fn: object = None
    layer_reload_fn: object = None
    layer_list_closed_fn: Callable[[], None] = nothing_to_note
    stored_layer_name_fn: Callable[[str], str] = _no_stored_layer_name
    layer_used_uids_fn: object = None
    layer_insert_fn: object = None
    layer_delete_many_fn: object = None
    layer_update_show_fn: object = None
    layer_update_all_show_fn: object = None
    layer_update_name_fn: object = None
    layer_move_fn: object = None
    layer_insert_async_fn: object = None
    layer_delete_many_async_fn: object = None
    layer_update_name_async_fn: object = None
    layer_move_async_fn: object = None


@dataclass(frozen=True)
class EditConditionDialogFlags:
    has_license: bool = True
    read_only: bool = False
    metric: bool = False
    new_condition: bool = False


_DEFAULT_FLAGS = EditConditionDialogFlags()


class EditConditionDialog(QtWidgets.QDialog):
    condition_navigated = QtCore.Signal(str)

    def __init__(
        self,
        icon_provider,
        parent: QtWidgets.QWidget | None,
        condition: Condition,
        condition_uids: list[str],
        conditions_map: dict[str, Condition],
        workspace_state_model,
        *,
        dependencies: EditConditionDialogDependencies,
        flags: EditConditionDialogFlags = _DEFAULT_FLAGS,
    ) -> None:
        super().__init__(parent)
        self._new_condition = bool(flags.new_condition)
        if dependencies.read_service is None:
            raise editconditiondialog_requires_read_service()
        self._metric = flags.metric
        self._workspace_state_model = workspace_state_model
        self._display_to_inches = lambda text: (
            dependencies.read_service.display_to_inches(text, flags.metric)
        )
        self._inches_to_display = lambda value: (
            dependencies.read_service.inches_to_display(value, flags.metric)
        )
        self._get_qty_options = dependencies.read_service.get_quantity_options_for_type
        self._get_valid_uoms = lambda calc_type: (
            dependencies.read_service.get_valid_uoms_for_calc_type(
                calc_type, flags.metric
            )
        )
        self._icon_provider = icon_provider
        self._condition_uids = list(condition_uids)
        self._conditions_map = dict(conditions_map)
        self._current_uid = condition.uid
        self._cdn_types = dependencies.cdn_types
        self._layers = dependencies.layers
        self._has_takeoffs_fn = dependencies.has_takeoffs_fn
        self._save_fn = dependencies.save_fn
        self._save_async_fn = dependencies.save_async_fn
        self._has_license: bool = flags.has_license
        self._condition_type_save_fn = dependencies.condition_type_save_fn
        self._condition_type_save_async_fn = dependencies.condition_type_save_async_fn
        self._condition_type_reload_fn = dependencies.condition_type_reload_fn
        self._condition_type_list_closed_fn = dependencies.condition_type_list_closed_fn
        self._condition_type_blocked_delete_uids_fn = (
            dependencies.condition_type_blocked_delete_uids_fn
        )
        self._condition_type_delete_fn = dependencies.condition_type_delete_fn
        self._layer_reload_fn = dependencies.layer_reload_fn
        self._layer_list_closed_fn = dependencies.layer_list_closed_fn
        self._stored_layer_name_fn = dependencies.stored_layer_name_fn
        self._layer_used_uids_fn = dependencies.layer_used_uids_fn
        self._layer_insert_fn = dependencies.layer_insert_fn
        self._layer_delete_many_fn = dependencies.layer_delete_many_fn
        self._layer_update_show_fn = dependencies.layer_update_show_fn
        self._layer_update_all_show_fn = dependencies.layer_update_all_show_fn
        self._layer_update_name_fn = dependencies.layer_update_name_fn
        self._layer_move_fn = dependencies.layer_move_fn
        self._layer_insert_async_fn = dependencies.layer_insert_async_fn
        self._layer_delete_many_async_fn = dependencies.layer_delete_many_async_fn
        self._layer_update_name_async_fn = dependencies.layer_update_name_async_fn
        self._layer_move_async_fn = dependencies.layer_move_async_fn
        self._read_only = flags.read_only
        self._dirty = False
        self._building = False
        self._interactive_requested = True
        self._interactive_enabled = True
        self._save_pending = False
        self._allow_apply = True
        self._saved_form_state = ()
        self._saved_qty_rows: tuple = ()
        self._active_sub_dialog: QtWidgets.QDialog | None = None
        self._closed = False
        self._type_edit_identity_uid: str | None = None
        self._type_edit_identity_name = ""
        self._layer_edit_identity_uid: str | None = None
        self._layer_edit_identity_name = ""
        self._general_tab_built = False
        self._init_form_widget_slots()
        self._setup_ui()
        self._ref_no_edit.setReadOnly(self._new_condition)
        self._load_condition(condition)
        self.set_interactive(not self._read_only and self._has_license)

    def _init_form_widget_slots(self) -> None:
        self._height_edit: _DimensionLineEdit | None = None
        self._width_edit: _DimensionLineEdit | None = None
        self._depth_edit: _DimensionLineEdit | None = None
        self._depth_label: QtWidgets.QLabel | None = None
        self._thickness_edit: _DimensionLineEdit | None = None
        self._display_size_edit: QtWidgets.QLineEdit | None = None
        self._rise_edit: QtWidgets.QLineEdit | None = None
        self._run_edit: QtWidgets.QLineEdit | None = None
        self._round_qty_check: QtWidgets.QCheckBox | None = None
        self._round_to_edit: _DimensionLineEdit | None = None
        self._drop_run_check: QtWidgets.QCheckBox | None = None
        self._add_length_edit: _DimensionLineEdit | None = None
        self._trim_check: QtWidgets.QCheckBox | None = None
        self._curved_check: QtWidgets.QCheckBox | None = None
        self._grid_check: QtWidgets.QCheckBox | None = None
        self._tile1_edit: _DimensionLineEdit | None = None
        self._tile2_edit: _DimensionLineEdit | None = None
        self._gap_edit: _DimensionLineEdit | None = None
        self._display_pattern_check: QtWidgets.QCheckBox | None = None
        self._display_dim_check: QtWidgets.QCheckBox | None = None
        self._display_name_check: QtWidgets.QCheckBox | None = None

    def _get_current_index(self) -> int:
        if self._current_uid not in self._condition_uids:
            return 0
        return self._condition_uids.index(self._current_uid)

    def _current_condition(self) -> Condition | None:
        return self._conditions_map.get(self._current_uid)

    def _setup_ui(self) -> None:
        self.setWindowTitle(EDIT_CONDITION_DIALOG_TITLE_EDIT_CONDITION_PROPERTIES)
        self.setModal(True)
        self.setFixedSize(EDIT_CONDITION_WINDOW_WIDTH, EDIT_CONDITION_WINDOW_HEIGHT)
        remove_minimize_maximize(self)
        if self._icon_provider:
            self._icon_provider.set_window_icon(self)
        main_layout = QtWidgets.QVBoxLayout(self)
        main_layout.setContentsMargins(*COMPACT_MARGINS)
        main_layout.setSpacing(COMPACT_SPACING)
        self._build_top_section(main_layout)
        self._tab_widget = QtWidgets.QTabWidget()
        main_layout.addWidget(self._tab_widget, 1)
        self._general_tab = QtWidgets.QWidget()
        self._advanced_tab = QtWidgets.QWidget()
        self._tab_widget.addTab(self._general_tab, EDIT_CONDITION_DIALOG_TAB_GENERAL)
        self._tab_widget.addTab(self._advanced_tab, EDIT_CONDITION_DIALOG_TAB_ADVANCED)
        self._build_bottom_buttons(main_layout)

    def _on_color_changed(self) -> None:
        color = self._color_btn.color()
        self._color_fill = color.red() | (color.green() << 8) | (color.blue() << 16)
        self._mark_dirty()

    def _build_top_section(self, parent_layout: QtWidgets.QVBoxLayout) -> None:
        grid = QtWidgets.QGridLayout()
        grid.setSpacing(COMPACT_SPACING)
        grid.setColumnStretch(1, 2)
        grid.setColumnStretch(3, 1)
        _right_col_max = 130
        grid.addWidget(_flbl(EDIT_CONDITION_DIALOG_LABEL_STYLE), 0, 0)
        self._style_combo = QtWidgets.QComboBox()
        for type_id, label in _STYLE_ITEMS:
            self._style_combo.addItem(label, type_id)
        self._style_combo.currentIndexChanged.connect(self._on_style_changed)
        grid.addWidget(self._style_combo, 0, 1)
        grid.addWidget(_flbl(EDIT_CONDITION_DIALOG_LABEL_TYPE), 0, 2)
        type_row = QtWidgets.QHBoxLayout()
        type_row.setSpacing(COMPACT_SPACING)
        self._type_edit = QtWidgets.QLineEdit()
        self._type_edit.setMaximumWidth(_right_col_max)
        self._type_picker_btn = QtWidgets.QPushButton("...")
        apply_no_highlight_button_policy(self._type_picker_btn)
        self._type_picker_btn.setFixedWidth(28)
        self._type_picker_btn.clicked.connect(self._open_condition_types_dialog)
        type_row.addWidget(self._type_edit, 1)
        type_row.addWidget(self._type_picker_btn)
        grid.addLayout(type_row, 0, 3)
        grid.addWidget(_flbl(EDIT_CONDITION_DIALOG_LABEL_NAME), 1, 0)
        self._name_edit = QtWidgets.QLineEdit()
        grid.addWidget(self._name_edit, 1, 1)
        grid.addWidget(_flbl(EDIT_CONDITION_DIALOG_LABEL_LAYER), 1, 2)
        layer_row = QtWidgets.QHBoxLayout()
        layer_row.setSpacing(COMPACT_SPACING)
        self._layer_edit = QtWidgets.QLineEdit()
        self._layer_edit.setMaximumWidth(_right_col_max)
        self._layer_picker_btn = QtWidgets.QPushButton("...")
        apply_no_highlight_button_policy(self._layer_picker_btn)
        self._layer_picker_btn.setFixedWidth(28)
        self._layer_picker_btn.clicked.connect(self._open_layers_dialog)
        layer_row.addWidget(self._layer_edit, 1)
        layer_row.addWidget(self._layer_picker_btn)
        grid.addLayout(layer_row, 1, 3)
        grid.addWidget(_flbl(EDIT_CONDITION_DIALOG_LABEL_ELEVATION), 2, 0)
        grid.addLayout(self._build_elevation_row(), 2, 1)
        grid.addWidget(_flbl(EDIT_CONDITION_DIALOG_LABEL_COND_NO), 2, 2)
        self._ref_no_edit = QtWidgets.QLineEdit()
        self._ref_no_edit.setMaximumWidth(_right_col_max)
        grid.addWidget(self._ref_no_edit, 2, 3)
        parent_layout.addLayout(grid)
        self._name_edit.textChanged.connect(self._mark_dirty)
        self._type_edit.textChanged.connect(self._mark_dirty)
        self._layer_edit.textChanged.connect(self._mark_dirty)
        self._ref_no_edit.textChanged.connect(self._mark_dirty)
        self._elev_value_edit.textChanged.connect(self._mark_dirty)
        self._elev_type_group.idClicked.connect(lambda _id: self._mark_dirty())

    def _build_elevation_row(self) -> QtWidgets.QHBoxLayout:
        elev_row = QtWidgets.QHBoxLayout()
        elev_row.setSpacing(COMPACT_SPACING)
        self._elev_top_btn = QtWidgets.QPushButton(EDIT_CONDITION_DIALOG_BUTTON_TOP)
        self._elev_top_btn.setCheckable(True)
        self._elev_top_btn.setChecked(True)
        self._elev_bottom_btn = QtWidgets.QPushButton(
            EDIT_CONDITION_DIALOG_BUTTON_BOTTOM
        )
        self._elev_bottom_btn.setCheckable(True)
        self._elev_type_group = QtWidgets.QButtonGroup(self)
        self._elev_type_group.setExclusive(True)
        self._elev_type_group.addButton(self._elev_top_btn, 0)
        self._elev_type_group.addButton(self._elev_bottom_btn, 1)
        self._elev_value_edit = QtWidgets.QLineEdit()
        self._elev_value_edit.setPlaceholderText(
            EDIT_CONDITION_DIALOG_PLACEHOLDER_E_G_3_2_M
            if self._metric
            else EDIT_CONDITION_DIALOG_PLACEHOLDER_E_G_10_6
        )
        elev_row.addWidget(self._elev_top_btn)
        elev_row.addWidget(self._elev_bottom_btn)
        elev_row.addWidget(self._elev_value_edit, 1)
        return elev_row

    def _build_bottom_buttons(self, parent_layout: QtWidgets.QVBoxLayout) -> None:
        btn_layout = QtWidgets.QHBoxLayout()
        self._prev_btn = QtWidgets.QPushButton(EDIT_CONDITION_DIALOG_BUTTON_PREVIOUS)
        self._next_btn = QtWidgets.QPushButton(EDIT_CONDITION_DIALOG_BUTTON_NEXT)
        self._prev_btn.clicked.connect(self._on_previous)
        self._next_btn.clicked.connect(self._on_next)
        btn_layout.addWidget(self._prev_btn)
        btn_layout.addWidget(self._next_btn)
        btn_layout.addStretch()
        self._ok_btn = QtWidgets.QPushButton(EDIT_CONDITION_DIALOG_BUTTON_OK)
        self._ok_btn.setDefault(True)
        self._cancel_btn = QtWidgets.QPushButton(EDIT_CONDITION_DIALOG_BUTTON_CANCEL)
        self._apply_btn = QtWidgets.QPushButton(EDIT_CONDITION_DIALOG_BUTTON_APPLY)
        self._ok_btn.clicked.connect(self._on_ok)
        self._cancel_btn.clicked.connect(self._on_cancel)
        self._apply_btn.clicked.connect(self._on_apply)
        btn_layout.addWidget(self._ok_btn)
        btn_layout.addWidget(self._cancel_btn)
        btn_layout.addWidget(self._apply_btn)
        parent_layout.addLayout(btn_layout)

    def _build_general_tab(self, condition_type: int) -> None:
        layout = QtWidgets.QVBoxLayout(self._general_tab)
        layout.setContentsMargins(*COMPACT_MARGINS)
        layout.setSpacing(COMPACT_SPACING)
        self._build_dimensions_group(layout, condition_type)
        self._build_appearance_group(layout, condition_type)
        self._results_placeholder = QtWidgets.QWidget()
        layout.addWidget(self._results_placeholder)
        self._build_results_group(condition_type)
        self._build_notes_group(layout)
        layout.addStretch()
        self._general_tab_built = True

    def _rebuild_results_group(self, condition_type: int) -> None:
        old_layout = self._results_placeholder.layout()
        if old_layout:
            while old_layout.count():
                child = old_layout.takeAt(0)
                w = child.widget()
                if w:
                    w.deleteLater()
            QtWidgets.QWidget().setLayout(old_layout)
        self._build_results_group(condition_type)

    def _build_dimensions_group(
        self, parent: QtWidgets.QVBoxLayout, condition_type: int
    ) -> None:
        group = QtWidgets.QGroupBox(EDIT_CONDITION_DIALOG_GROUP_DIMENSIONS)
        grid = QtWidgets.QGridLayout(group)
        grid.setSpacing(COMPACT_SPACING)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        self._build_dimension_first_row(grid)
        self._build_dimension_second_row(grid)
        self._height_edit.textChanged.connect(self._mark_dirty)
        self._width_edit.textChanged.connect(self._mark_dirty)
        self._thickness_edit.textChanged.connect(self._mark_dirty)
        self._thickness_edit2.textChanged.connect(self._mark_dirty)
        self._depth_edit.textChanged.connect(self._mark_dirty)
        self._display_size_edit.textChanged.connect(self._mark_dirty)
        self._rise_edit.textChanged.connect(self._mark_dirty)
        self._run_edit.textChanged.connect(self._mark_dirty)
        self._apply_dimensions_visibility(condition_type)
        parent.addWidget(group)

    def _build_dimension_first_row(self, grid: QtWidgets.QGridLayout) -> None:
        self._dim_r0_lbl0 = _flbl(EDIT_CONDITION_DIALOG_LABEL_HEIGHT)
        grid.addWidget(self._dim_r0_lbl0, 0, 0)
        self._height_edit = _DimensionLineEdit(
            self._display_to_inches, self._inches_to_display
        )
        self._thickness_edit = _DimensionLineEdit(
            self._display_to_inches, self._inches_to_display
        )
        r0c1 = QtWidgets.QStackedWidget()
        r0c1.addWidget(self._height_edit)
        r0c1.addWidget(self._thickness_edit)
        _match_stacked_line_edit_height(r0c1, self._height_edit, self._thickness_edit)
        self._dim_r0c1_stack = r0c1
        grid.addWidget(r0c1, 0, 1)
        self._dim_r0_lbl2 = _flbl(EDIT_CONDITION_DIALOG_LABEL_WIDTH)
        grid.addWidget(self._dim_r0_lbl2, 0, 2)
        self._width_edit = _DimensionLineEdit(
            self._display_to_inches, self._inches_to_display
        )
        self._thickness_edit2 = _DimensionLineEdit(
            self._display_to_inches, self._inches_to_display
        )
        r0c3 = QtWidgets.QStackedWidget()
        r0c3.addWidget(self._width_edit)
        r0c3.addWidget(self._thickness_edit2)
        _match_stacked_line_edit_height(r0c3, self._width_edit, self._thickness_edit2)
        self._dim_r0c3_stack = r0c3
        grid.addWidget(r0c3, 0, 3)

    def _build_dimension_second_row(self, grid: QtWidgets.QGridLayout) -> None:
        self._dim_row1_label_stack = QtWidgets.QStackedWidget()
        self._depth_label = _flbl(EDIT_CONDITION_DIALOG_LABEL_DEPTH)
        self._slope_label = _flbl(EDIT_CONDITION_DIALOG_LABEL_SLOPE)
        self._dim_row1_label_stack.addWidget(self._depth_label)
        self._dim_row1_label_stack.addWidget(self._slope_label)
        grid.addWidget(self._dim_row1_label_stack, 1, 0)
        self._dim_row1_stack = QtWidgets.QStackedWidget()
        depth_page = QtWidgets.QWidget()
        depth_layout = QtWidgets.QHBoxLayout(depth_page)
        depth_layout.setContentsMargins(*NO_MARGINS)
        depth_layout.setSpacing(COMPACT_SPACING)
        self._depth_edit = _DimensionLineEdit(
            self._display_to_inches, self._inches_to_display
        )
        depth_layout.addWidget(self._depth_edit)
        self._dim_row1_stack.addWidget(depth_page)
        slope_page = QtWidgets.QWidget()
        slope_layout = QtWidgets.QHBoxLayout(slope_page)
        slope_layout.setContentsMargins(*NO_MARGINS)
        slope_layout.setSpacing(COMPACT_SPACING)
        self._rise_edit = QtWidgets.QLineEdit()
        self._rise_edit.setMaximumWidth(50)
        self._run_edit = QtWidgets.QLineEdit()
        self._run_edit.setMaximumWidth(50)
        slope_layout.addWidget(self._rise_edit)
        slope_layout.addWidget(QtWidgets.QLabel(":"))
        slope_layout.addWidget(self._run_edit)
        slope_layout.addStretch()
        self._dim_row1_stack.addWidget(slope_page)
        self._dim_row1_blank = QtWidgets.QWidget()
        self._dim_row1_stack.addWidget(self._dim_row1_blank)
        grid.addWidget(self._dim_row1_stack, 1, 1)
        self._dim_r1_lbl2 = _flbl(EDIT_CONDITION_DIALOG_LABEL_DISPLAY_SIZE)
        self._display_size_edit = QtWidgets.QLineEdit()
        self._display_size_edit.setMaximumWidth(60)
        ds_container = QtWidgets.QWidget()
        ds_layout = QtWidgets.QHBoxLayout(ds_container)
        ds_layout.setContentsMargins(*NO_MARGINS)
        ds_layout.setSpacing(COMPACT_SPACING)
        ds_layout.addStretch()
        ds_layout.addWidget(self._dim_r1_lbl2)
        ds_layout.addWidget(self._display_size_edit)
        grid.addWidget(ds_container, 1, 2, 1, 2)

    def _apply_dimensions_visibility(self, condition_type: int) -> None:
        is_count = condition_type in _COUNT_LIKE_TYPES
        is_linear = condition_type == Condition.TYPE_LINEAR
        is_area = not is_count and not is_linear
        if is_area:
            self._dim_r0_lbl0.setText(EDIT_CONDITION_DIALOG_LABEL_THICKNESS)
            self._dim_r0c1_stack.setCurrentWidget(self._thickness_edit)
        else:
            self._dim_r0_lbl0.setText(EDIT_CONDITION_DIALOG_LABEL_HEIGHT)
            self._dim_r0c1_stack.setCurrentWidget(self._height_edit)
        if is_count:
            self._dim_r0_lbl2.setText(EDIT_CONDITION_DIALOG_LABEL_WIDTH)
            self._dim_r0_lbl2.setVisible(True)
            self._dim_r0c3_stack.setVisible(True)
            self._dim_r0c3_stack.setCurrentWidget(self._width_edit)
        elif is_linear:
            self._dim_r0_lbl2.setText(EDIT_CONDITION_DIALOG_LABEL_THICKNESS)
            self._dim_r0_lbl2.setVisible(True)
            self._dim_r0c3_stack.setVisible(True)
            self._dim_r0c3_stack.setCurrentWidget(self._thickness_edit2)
        else:
            self._dim_r0_lbl2.setVisible(False)
            self._dim_r0c3_stack.setVisible(False)
        self._dim_r1_lbl2.setVisible(is_count)
        self._display_size_edit.setVisible(is_count)
        if is_count:
            self._dim_row1_label_stack.setCurrentWidget(self._depth_label)
            self._dim_row1_stack.setCurrentIndex(0)
        else:
            self._dim_row1_label_stack.setVisible(True)
            self._dim_row1_stack.setVisible(True)
            self._dim_row1_label_stack.setCurrentWidget(self._slope_label)
            self._dim_row1_stack.setCurrentIndex(1)

    def _build_appearance_group(
        self, parent: QtWidgets.QVBoxLayout, condition_type: int
    ) -> None:
        group = QtWidgets.QGroupBox(EDIT_CONDITION_DIALOG_GROUP_APPEARANCE)
        row_layout = QtWidgets.QHBoxLayout(group)
        row_layout.setSpacing(COMPACT_SPACING)
        row_layout.addWidget(_flbl(EDIT_CONDITION_DIALOG_LABEL_COLOR))
        self._color_btn = ColorButton(QtGui.QColor(0, 0, 0), notify_on_unchanged=True)
        row_layout.addWidget(self._color_btn)
        row_layout.addWidget(_flbl(EDIT_CONDITION_DIALOG_LABEL_PATTERN))
        self._pattern_combo = QtWidgets.QComboBox()
        self._pattern_combo.setSizeAdjustPolicy(
            QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToContents
        )
        for pat_id, label in _PATTERN_ITEMS:
            self._pattern_combo.addItem(label, pat_id)
        row_layout.addWidget(self._pattern_combo)
        self._spacing_label = _flbl(EDIT_CONDITION_DIALOG_LABEL_SPACING)
        row_layout.addWidget(self._spacing_label)
        self._spacing_edit = _DimensionLineEdit(
            self._display_to_inches, self._inches_to_display
        )
        self._spacing_edit.setFixedWidth(80)
        row_layout.addWidget(self._spacing_edit)
        self._spacing_edit.textChanged.connect(self._mark_dirty)
        self._pattern_combo.currentIndexChanged.connect(self._on_pattern_changed)
        self._update_spacing_visibility()
        row_layout.addStretch()
        self._shape_label = _flbl(EDIT_CONDITION_DIALOG_LABEL_SHAPE)
        row_layout.addWidget(self._shape_label)
        self._shape_combo = QtWidgets.QComboBox()
        self._shape_combo.setSizeAdjustPolicy(
            QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToContents
        )
        for shape_id, label in _SHAPE_ITEMS:
            self._shape_combo.addItem(label, shape_id)
        row_layout.addWidget(self._shape_combo)
        self._shape_combo.currentIndexChanged.connect(self._on_shape_changed)
        show_shape = condition_type in _COUNT_LIKE_TYPES
        self._shape_label.setVisible(show_shape)
        self._shape_combo.setVisible(show_shape)
        self._color_btn.colorChanged.connect(self._on_color_changed)
        parent.addWidget(group)

    def _build_results_group(self, condition_type: int) -> None:
        group = QtWidgets.QGroupBox(EDIT_CONDITION_DIALOG_GROUP_RESULTS)
        grid = QtWidgets.QGridLayout(group)
        grid.setSpacing(COMPACT_SPACING)
        effective_type = (
            Condition.TYPE_COUNT
            if condition_type == Condition.TYPE_ATTACHMENT
            else condition_type
        )
        qty_options = self._get_qty_options(effective_type)
        self._qty_combos: list[QtWidgets.QComboBox] = []
        self._uom_combos: list[QtWidgets.QComboBox] = []
        for i in range(3):
            grid.addWidget(
                _flbl(EDIT_CONDITION_DIALOG_LABEL_QUANTITY.format(number=i + 1)), i, 0
            )
            qty_combo = QtWidgets.QComboBox()
            qty_combo.addItem(EDIT_CONDITION_DIALOG_CHOICE_NONE, 0)
            for calc_id, label in qty_options:
                qty_combo.addItem(label, calc_id)
            grid.addWidget(qty_combo, i, 1)
            grid.addWidget(_flbl(EDIT_CONDITION_DIALOG_LABEL_UOM), i, 2)
            uom_combo = QtWidgets.QComboBox()
            grid.addWidget(uom_combo, i, 3)
            self._qty_combos.append(qty_combo)
            self._uom_combos.append(uom_combo)
            qty_combo.currentIndexChanged.connect(
                lambda _, idx=i: self._on_qty_changed(idx)
            )
            uom_combo.currentIndexChanged.connect(self._mark_dirty)
        layout = QtWidgets.QVBoxLayout(self._results_placeholder)
        layout.setContentsMargins(*NO_MARGINS)
        layout.addWidget(group)

    def _build_notes_group(self, parent: QtWidgets.QVBoxLayout) -> None:
        group = QtWidgets.QGroupBox(EDIT_CONDITION_DIALOG_GROUP_NOTES)
        layout = QtWidgets.QVBoxLayout(group)
        layout.setSpacing(COMPACT_SPACING)
        self._notes_edit = QtWidgets.QPlainTextEdit()
        self._notes_edit.setMaximumHeight(80)
        self._notes_edit.textChanged.connect(self._mark_dirty)
        layout.addWidget(self._notes_edit)
        parent.addWidget(group)

    def _build_advanced_tab(self, condition_type: int) -> None:
        layout = QtWidgets.QHBoxLayout(self._advanced_tab)
        layout.setContentsMargins(*COMPACT_MARGINS)
        layout.setSpacing(COMPACT_SPACING)
        if condition_type in _COUNT_LIKE_TYPES:
            self._build_count_advanced_tab(layout)
        elif condition_type == Condition.TYPE_LINEAR:
            self._build_linear_advanced_tab(layout)
        else:
            self._build_area_advanced_tab(layout)

    def _build_count_advanced_tab(self, layout: QtWidgets.QHBoxLayout) -> None:
        self._round_qty_check = None
        self._round_to_edit = None
        self._drop_run_check = None
        self._add_length_edit = None
        self._trim_check = None
        self._curved_check = None
        self._grid_check = None
        self._tile1_edit = None
        self._tile2_edit = None
        self._gap_edit = None
        self._display_pattern_check = None
        self._display_dim_check = None
        props_group = QtWidgets.QGroupBox(EDIT_CONDITION_DIALOG_GROUP_PROPERTIES)
        props_layout = QtWidgets.QVBoxLayout(props_group)
        props_layout.setSpacing(COMPACT_SPACING)
        self._display_name_check = QtWidgets.QCheckBox(
            EDIT_CONDITION_DIALOG_OPTION_DISPLAY_NAME
        )
        props_layout.addWidget(self._display_name_check)
        props_layout.addStretch()
        empty_group = QtWidgets.QGroupBox()
        empty_group.setStyleSheet("QGroupBox { border: none; }")
        layout.addWidget(empty_group, 1)
        layout.addWidget(props_group, 1)
        self._display_name_check.stateChanged.connect(self._mark_dirty)

    def _build_linear_advanced_tab(self, layout: QtWidgets.QHBoxLayout) -> None:
        left_group = QtWidgets.QGroupBox(EDIT_CONDITION_DIALOG_GROUP_MEASUREMENT)
        left_layout = QtWidgets.QVBoxLayout(left_group)
        left_layout.setSpacing(COMPACT_SPACING)
        row1 = QtWidgets.QHBoxLayout()
        self._round_qty_check = QtWidgets.QCheckBox(
            EDIT_CONDITION_DIALOG_OPTION_ROUND_QUANTITY
        )
        row1.addWidget(self._round_qty_check)
        row1.addWidget(_flbl(EDIT_CONDITION_DIALOG_LABEL_ROUND_TO))
        self._round_to_edit = _DimensionLineEdit(
            self._display_to_inches, self._inches_to_display
        )
        self._round_to_edit.setMaximumWidth(80)
        row1.addWidget(self._round_to_edit)
        left_layout.addLayout(row1)
        row2 = QtWidgets.QHBoxLayout()
        self._drop_run_check = QtWidgets.QCheckBox(
            EDIT_CONDITION_DIALOG_OPTION_DROP_RUN
        )
        self._drop_run_check.setToolTip(EDIT_CONDITION_DIALOG_TOOLTIP_DROP_RUN)
        row2.addWidget(self._drop_run_check)
        row2.addWidget(_flbl(EDIT_CONDITION_DIALOG_LABEL_ADD_LENGTH))
        self._add_length_edit = _DimensionLineEdit(
            self._display_to_inches, self._inches_to_display
        )
        self._add_length_edit.setMaximumWidth(80)
        row2.addWidget(self._add_length_edit)
        left_layout.addLayout(row2)
        left_layout.addStretch()
        layout.addWidget(left_group, 1)
        right_group = QtWidgets.QGroupBox(EDIT_CONDITION_DIALOG_GROUP_PROPERTIES)
        right_layout = QtWidgets.QVBoxLayout(right_group)
        right_layout.setSpacing(COMPACT_SPACING)
        self._trim_check = QtWidgets.QCheckBox(EDIT_CONDITION_DIALOG_OPTION_TRIM)
        right_layout.addWidget(self._trim_check)
        self._curved_check = QtWidgets.QCheckBox(
            EDIT_CONDITION_DIALOG_OPTION_SET_AS_CURVED_SEGMENT
        )
        right_layout.addWidget(self._curved_check)
        right_layout.addStretch()
        layout.addWidget(right_group, 1)
        self._grid_check = None
        self._tile1_edit = None
        self._tile2_edit = None
        self._gap_edit = None
        self._display_pattern_check = None
        self._display_dim_check = None
        self._display_name_check = None
        self._round_qty_check.stateChanged.connect(self._mark_dirty)
        self._round_to_edit.textChanged.connect(self._mark_dirty)
        self._drop_run_check.stateChanged.connect(self._mark_dirty)
        self._add_length_edit.textChanged.connect(self._mark_dirty)
        self._trim_check.stateChanged.connect(self._on_trim_changed)
        self._curved_check.stateChanged.connect(self._on_curved_changed)

    def _build_area_advanced_tab(self, layout: QtWidgets.QHBoxLayout) -> None:
        left_group = QtWidgets.QGroupBox(EDIT_CONDITION_DIALOG_GROUP_MEASUREMENT)
        left_layout = QtWidgets.QVBoxLayout(left_group)
        left_layout.setSpacing(COMPACT_SPACING)
        row1 = QtWidgets.QHBoxLayout()
        self._round_qty_check = QtWidgets.QCheckBox(
            EDIT_CONDITION_DIALOG_OPTION_ROUND_QUANTITY
        )
        row1.addWidget(self._round_qty_check)
        row1.addWidget(_flbl(EDIT_CONDITION_DIALOG_LABEL_ROUND_TO))
        self._round_to_edit = _DimensionLineEdit(
            self._display_to_inches, self._inches_to_display
        )
        self._round_to_edit.setMaximumWidth(80)
        row1.addWidget(self._round_to_edit)
        left_layout.addLayout(row1)
        left_layout.addStretch()
        layout.addWidget(left_group)
        self._drop_run_check = None
        self._add_length_edit = None
        self._trim_check = None
        self._curved_check = None
        right_group = QtWidgets.QGroupBox(EDIT_CONDITION_DIALOG_GROUP_PROPERTIES)
        right_layout = QtWidgets.QVBoxLayout(right_group)
        right_layout.setSpacing(COMPACT_SPACING)
        grid_row = QtWidgets.QHBoxLayout()
        self._grid_check = QtWidgets.QCheckBox(EDIT_CONDITION_DIALOG_OPTION_GRID)
        grid_row.addWidget(self._grid_check)
        grid_row.addStretch()
        grid_row.addWidget(_flbl(EDIT_CONDITION_DIALOG_LABEL_TILE))
        self._tile1_edit = _DimensionLineEdit(
            self._display_to_inches, self._inches_to_display
        )
        self._tile1_edit.setMaximumWidth(60)
        grid_row.addWidget(self._tile1_edit)
        grid_row.addWidget(QtWidgets.QLabel(EDIT_CONDITION_DIALOG_LABEL_X))
        self._tile2_edit = _DimensionLineEdit(
            self._display_to_inches, self._inches_to_display
        )
        self._tile2_edit.setMaximumWidth(60)
        grid_row.addWidget(self._tile2_edit)
        grid_row.addWidget(_flbl(EDIT_CONDITION_DIALOG_LABEL_GAP))
        self._gap_edit = _DimensionLineEdit(
            self._display_to_inches, self._inches_to_display
        )
        self._gap_edit.setMaximumWidth(60)
        grid_row.addWidget(self._gap_edit)
        right_layout.addLayout(grid_row)
        self._display_pattern_check = QtWidgets.QCheckBox(
            EDIT_CONDITION_DIALOG_OPTION_DISPLAY_PATTERN_WHILE_DRAWING
        )
        right_layout.addWidget(self._display_pattern_check)
        self._display_dim_check = QtWidgets.QCheckBox(
            EDIT_CONDITION_DIALOG_OPTION_DISPLAY_DIMENSION
        )
        right_layout.addWidget(self._display_dim_check)
        self._display_name_check = QtWidgets.QCheckBox(
            EDIT_CONDITION_DIALOG_OPTION_DISPLAY_NAME
        )
        right_layout.addWidget(self._display_name_check)
        right_layout.addStretch()
        layout.addWidget(right_group)
        self._round_qty_check.stateChanged.connect(self._mark_dirty)
        self._round_to_edit.textChanged.connect(self._mark_dirty)
        self._grid_check.stateChanged.connect(self._mark_dirty)
        self._tile1_edit.textChanged.connect(self._mark_dirty)
        self._tile2_edit.textChanged.connect(self._mark_dirty)
        self._gap_edit.textChanged.connect(self._mark_dirty)
        self._display_pattern_check.stateChanged.connect(self._mark_dirty)
        self._display_dim_check.stateChanged.connect(self._mark_dirty)
        self._display_name_check.stateChanged.connect(self._mark_dirty)

    def _clear_tab(self, tab: QtWidgets.QWidget) -> None:
        layout = tab.layout()
        if layout:
            while layout.count():
                child = layout.takeAt(0)
                widget = child.widget()
                if widget:
                    widget.deleteLater()
                elif child.layout():
                    self._clear_layout(child.layout())
            QtWidgets.QWidget().setLayout(layout)

    def _clear_layout(self, layout: QtWidgets.QLayout) -> None:
        while layout.count():
            child = layout.takeAt(0)
            widget = child.widget()
            if widget:
                widget.deleteLater()
            elif child.layout():
                self._clear_layout(child.layout())

    def _rebuild_tabs(self, condition_type: int) -> None:
        if not self._general_tab_built:
            self._build_general_tab(condition_type)
        else:
            self._apply_dimensions_visibility(condition_type)
            show_shape = condition_type in _COUNT_LIKE_TYPES
            self._shape_label.setVisible(show_shape)
            self._shape_combo.setVisible(show_shape)
            self._rebuild_results_group(condition_type)
        self._clear_tab(self._advanced_tab)
        self._build_advanced_tab(condition_type)

    def _load_condition(self, cond: Condition) -> None:
        self._building = True
        try:
            self._current_uid = cond.uid
            self._rebuild_tabs(cond.condition_type)
            self._sync_unknown_style_item(cond.condition_type)
            self._set_combo_by_data(self._style_combo, cond.condition_type)
            self._style_type = cond.condition_type
            self._update_style_combo_state()
            self._show_type(cond.cdn_type_uid, self._cdn_type_name_for_condition(cond))
            parts = parse_elevation(cond.name)
            self._name_edit.setText(parts.base_name)
            if parts.type == 1:
                self._elev_bottom_btn.setChecked(True)
            else:
                self._elev_top_btn.setChecked(True)
            self._elev_value_edit.setText(parts.value)
            self._show_layer(cond.layer_uid, self._layer_name_for_condition(cond))
            self._ref_no_edit.setText(str(cond.ref_no))
            ct = cond.condition_type
            self._load_dimension_fields(cond)
            self._color_fill = cond.color_fill
            self._color_btn.set_color(
                QtGui.QColor(
                    cond.color_fill & 0xFF,
                    (cond.color_fill >> 8) & 0xFF,
                    (cond.color_fill >> 16) & 0xFF,
                )
            )
            self._set_combo_by_data(self._pattern_combo, cond.pattern)
            self._spacing_edit.setText(self._inches_to_display(cond.spacing))
            self._update_spacing_visibility()
            if ct in _COUNT_LIKE_TYPES:
                self._set_combo_by_data(self._shape_combo, cond.shape)
            for i, (calc, uom) in enumerate(
                [
                    (cond.calc_type1, cond.uom1),
                    (cond.calc_type2, cond.uom2),
                    (cond.calc_type3, cond.uom3),
                ]
            ):
                self._show_stored_quantity(i, calc)
                self._refresh_uom_combo(i, calc, uom)
            self._notes_edit.setPlainText(cond.notes or "")
            self._load_advanced_fields(cond)
            self._update_nav_buttons()
            self._dirty = False
            self._saved_form_state = self._current_form_state()
            self._saved_qty_rows = self._qty_rows()
            self._update_apply_button()
        finally:
            self._building = False

    def _show_type(self, uid: str | None, name: str) -> None:
        self._type_edit_identity_uid = uid
        self._type_edit_identity_name = name
        self._type_edit.setText(name)

    def _show_layer(self, uid: str | None, name: str) -> None:
        self._layer_edit_identity_uid = uid
        self._layer_edit_identity_name = name
        self._layer_edit.setText(name)

    def _load_dimension_fields(self, cond: Condition) -> None:
        ct = cond.condition_type
        if ct in _COUNT_LIKE_TYPES:
            self._height_edit.setText(self._inches_to_display(cond.height))
            self._width_edit.setText(self._inches_to_display(cond.width))
            self._depth_edit.setText(self._inches_to_display(cond.depth))
            self._display_size_edit.setText(
                str(int(cond.display_size)) if cond.display_size else ""
            )
            self._update_depth_visibility(cond.shape)
        elif ct == Condition.TYPE_LINEAR:
            self._height_edit.setText(self._inches_to_display(cond.height))
            self._thickness_edit2.setText(self._inches_to_display(cond.thickness))
            self._rise_edit.setText(str(cond.rise) if cond.rise else "")
            self._run_edit.setText(str(cond.run) if cond.run else "")
        else:
            self._thickness_edit.setText(self._inches_to_display(cond.thickness))
            self._rise_edit.setText(str(abs(cond.rise)) if cond.rise else "")
            self._run_edit.setText(str(abs(cond.run)) if cond.run else "")

    def _load_advanced_fields(self, cond: Condition) -> None:
        ct = cond.condition_type
        if ct in _COUNT_LIKE_TYPES:
            self._display_name_check.setChecked(cond.display_name)
        elif ct == Condition.TYPE_LINEAR:
            self._round_qty_check.setChecked(cond.round_quantity)
            self._round_to_edit.setText(self._inches_to_display(cond.round_up))
            self._drop_run_check.setChecked(cond.drop_run)
            self._add_length_edit.setText(self._inches_to_display(cond.drop_value))
            self._trim_check.setChecked(cond.trim)
            self._curved_check.setChecked(cond.is_curved_segment)
            self._sync_linear_trim_curved_state()
        else:
            self._round_qty_check.setChecked(cond.round_quantity)
            self._round_to_edit.setText(self._inches_to_display(cond.round_up))
            self._grid_check.setChecked(cond.grid)
            self._tile1_edit.setText(self._inches_to_display(cond.grid_size1))
            self._tile2_edit.setText(self._inches_to_display(cond.grid_size2))
            self._gap_edit.setText(self._inches_to_display(cond.gap))
            self._display_pattern_check.setChecked(cond.display_grid_while_drawing)
            self._display_dim_check.setChecked(cond.display_dimension)
            self._display_name_check.setChecked(cond.display_name)

    def _qty_rows(self) -> tuple:
        return tuple(
            (qty_combo.currentData(), uom_combo.currentData())
            for qty_combo, uom_combo in zip(
                self._qty_combos, self._uom_combos, strict=False
            )
        )

    def _show_stored_quantity(self, idx: int, calc_type: int) -> None:
        combo = self._qty_combos[idx]
        self._remove_unknown_quantity_items(combo)
        if calc_type and combo.findData(calc_type) < 0:
            combo.addItem(
                EDIT_CONDITION_DIALOG_CHOICE_UNKNOWN_QUANTITY.format(
                    calc_type=calc_type
                ),
                calc_type,
            )
            combo.model().item(combo.count() - 1).setEnabled(False)
        self._set_combo_by_data(combo, calc_type)

    @staticmethod
    def _remove_unknown_quantity_items(combo: QtWidgets.QComboBox) -> None:
        for index in reversed(range(combo.count())):
            if not combo.model().item(index).isEnabled():
                combo.removeItem(index)

    def _after_successful_save(self) -> None:
        for combo in self._qty_combos:
            if combo.model().item(combo.currentIndex()).isEnabled():
                combo.blockSignals(True)
                self._remove_unknown_quantity_items(combo)
                combo.blockSignals(False)
        self._dirty = False
        self._saved_form_state = self._current_form_state()
        self._saved_qty_rows = self._qty_rows()
        style = self._style_combo.currentData()
        if style in _KNOWN_STYLE_TYPES:
            self._style_combo.blockSignals(True)
            self._sync_unknown_style_item(style)
            self._style_combo.blockSignals(False)

    def _current_form_state(self) -> tuple:
        return (
            self._style_combo.currentData(),
            self._type_edit.text(),
            self._name_edit.text(),
            self._layer_edit.text(),
            self._ref_no_edit.text(),
            self._elev_bottom_btn.isChecked(),
            self._elev_value_edit.text(),
            self._line_edit_text(self._height_edit),
            self._line_edit_text(self._width_edit),
            self._line_edit_text(self._depth_edit),
            self._line_edit_text(self._thickness_edit),
            self._line_edit_text(self._thickness_edit2),
            self._line_edit_text(self._display_size_edit),
            self._line_edit_text(self._rise_edit),
            self._line_edit_text(self._run_edit),
            self._color_fill,
            self._pattern_combo.currentData(),
            self._line_edit_text(self._spacing_edit),
            self._shape_combo.currentData() if self._shape_combo else None,
            tuple(combo.currentData() for combo in self._qty_combos),
            tuple(combo.currentData() for combo in self._uom_combos),
            self._notes_edit.toPlainText(),
            self._checkbox_state(self._round_qty_check),
            self._line_edit_text(self._round_to_edit),
            self._checkbox_state(self._drop_run_check),
            self._line_edit_text(self._add_length_edit),
            self._checkbox_state(self._trim_check),
            self._checkbox_state(self._curved_check),
            self._checkbox_state(self._grid_check),
            self._line_edit_text(self._tile1_edit),
            self._line_edit_text(self._tile2_edit),
            self._line_edit_text(self._gap_edit),
            self._checkbox_state(self._display_pattern_check),
            self._checkbox_state(self._display_dim_check),
            self._checkbox_state(self._display_name_check),
        )

    @staticmethod
    def _line_edit_text(edit: QtWidgets.QLineEdit | None) -> str | None:
        return edit.text() if edit else None

    def _sync_unknown_style_item(self, condition_type: int) -> None:
        combo = self._style_combo
        for index in reversed(range(combo.count())):
            if combo.itemData(index) not in _KNOWN_STYLE_TYPES:
                combo.removeItem(index)
        if condition_type in _KNOWN_STYLE_TYPES:
            return
        combo.addItem(
            EDIT_CONDITION_DIALOG_CHOICE_UNKNOWN.format(condition_type=condition_type),
            condition_type,
        )
        combo.model().item(combo.count() - 1).setEnabled(False)

    @staticmethod
    def _checkbox_state(check: QtWidgets.QCheckBox | None) -> bool | None:
        return check.isChecked() if check else None

    def _set_combo_by_data(self, combo: QtWidgets.QComboBox, data) -> None:
        for i in range(combo.count()):
            if combo.itemData(i) == data:
                combo.setCurrentIndex(i)
                return
        if combo.count() > 0:
            combo.setCurrentIndex(0)

    def _cdn_type_name_for_condition(self, cond: Condition) -> str:
        if cond.cdn_type_uid and cond.cdn_type_uid in self._cdn_types:
            return self._cdn_types[cond.cdn_type_uid].name
        return (
            ""
            if cond.cdn_type_name == PROJECT_DATA_SERVICE_LABEL_UNKNOWN
            else cond.cdn_type_name
        )

    def _read_condition_types(self, failure: BaseException | None = None) -> bool:
        values = self._condition_type_reload_fn()
        if values is None:
            if not told_as_not_read_again(failure):
                show_warning(
                    self,
                    EDIT_CONDITION_DIALOG_TITLE_CONDITION_TYPES,
                    UI_EVENT_COORDINATOR_MESSAGE_THE_CONDITION_TYPES_COULD_NOT_BE_READ,
                )
            return False
        self._cdn_types = {cdn.uid: cdn for cdn in values}
        return True

    def _reload_condition_types(self) -> list[CdnType]:
        self._read_condition_types()
        return list(self._cdn_types.values())

    def _nested_result_is_current(self, condition: Condition | None) -> bool:
        return (
            isValid(self)
            and not self._closed
            and condition is not None
            and self._current_condition() is condition
            and self._interactive_enabled
            and self._has_license
            and not self._read_only
        )

    def _open_condition_types_dialog(self, *_args) -> None:
        if not self._read_condition_types():
            return
        condition = self._current_condition()
        current_name = self._type_edit.text().strip()
        dialog = ConditionTypesDialog(
            self._icon_provider,
            parent=self,
            condition_types=list(self._cdn_types.values()),
            current_name=current_name,
            current_uid=self._type_edit_identity_uid or "",
            callbacks=ConditionTypesDialogCallbacks(
                save_fn=self._condition_type_save_fn,
                save_async_fn=self._condition_type_save_async_fn,
                blocked_delete_uids_fn=self._condition_type_blocked_delete_uids_fn,
                delete_fn=self._condition_type_delete_fn,
                reload_fn=self._reload_condition_types,
            ),
            has_license=self._has_license,
            workspace_state_model=self._workspace_state_model,
        )
        self._active_sub_dialog = dialog
        try:
            result = dialog.exec()
            if not self._nested_result_is_current(condition) or not isValid(dialog):
                return
            accepted = result == QtWidgets.QDialog.DialogCode.Accepted
            self._condition_type_list_closed_fn()
            self._read_condition_types(dialog.closing_failure())
            if accepted:
                self._show_type(dialog.selected_uid() or None, dialog.selected_name())
        finally:
            self._active_sub_dialog = None
            try:
                dialog.cleanup()
            finally:
                delete_later_if_valid(dialog)

    def _create_condition_type(self, name: str) -> str | None:
        temp_uid = "new_condition_type"
        try:
            result = self._condition_type_save_fn(
                {
                    "new": [{"uid": temp_uid, "name": name}],
                    "updated": [],
                    "deleted_uids": [],
                }
            )
        except Exception as exc:
            show_warning(
                self,
                EDIT_CONDITION_DIALOG_TITLE_CONDITION_TYPES,
                user_error_message(
                    exc, EDIT_CONDITION_DIALOG_MESSAGE_FAILED_TO_CREATE_CONDITION_TYPE
                ),
                exc,
            )
            if is_uncertain_save(exc):
                self._read_condition_types(exc)
            return None
        created_uid = result.get(temp_uid) if result else None
        self._reload_condition_types()
        if created_uid:
            self._show_type(str(created_uid), name)
            return created_uid
        show_warning(
            self,
            EDIT_CONDITION_DIALOG_TITLE_CONDITION_TYPES,
            EDIT_CONDITION_DIALOG_MESSAGE_FAILED_TO_CREATE_CONDITION_TYPE,
        )
        return None

    def _resolve_condition_type_uid(self):
        type_name = self._type_edit.text().strip()
        target = type_name.lower()
        stored_uid = self._current_condition().cdn_type_uid
        if (
            self._type_edit_identity_uid == stored_uid
            and self._type_edit_identity_name.strip().lower() == target
        ):
            return stored_uid
        if not type_name:
            return None
        if self._type_edit_identity_uid:
            selected = self._cdn_types.get(self._type_edit_identity_uid)
            if selected is not None and selected.name.strip().lower() == target:
                return self._type_edit_identity_uid
        matching = [
            uid
            for uid, cdn_type in self._cdn_types.items()
            if cdn_type.name.strip().lower() == target
        ]
        if len(matching) > 1:
            show_warning(
                self,
                EDIT_CONDITION_DIALOG_TITLE_AMBIGUOUS_CONDITION_TYPE,
                EDIT_CONDITION_DIALOG_MESSAGE_MATCHES_MORE_THAN_ONE_CONDITION_TYPE.format(
                    type_name=type_name
                ),
                validation=True,
            )
            self._type_edit.setFocus()
            return False
        if matching:
            self._type_edit_identity_uid = matching[0]
            self._type_edit_identity_name = type_name
            return matching[0]
        if confirm_not_found(self, type_name):
            created_uid = self._create_condition_type(type_name)
            if created_uid:
                return created_uid
        self._type_edit.setFocus()
        return False

    def _layer_name_for_condition(self, cond: Condition) -> str:
        if cond.layer_uid and cond.layer_uid in self._layers:
            return self._layers[cond.layer_uid].name
        if cond.layer_uid:
            stored_name = self._stored_layer_name_fn(cond.layer_uid)
            if self._find_layer_uid_by_name(stored_name):
                return stored_name
        return ""

    def _find_layer_uid_by_name(self, name: str) -> str | None:
        target = name.strip().lower()
        if not target:
            return None
        return next(
            (
                uid
                for uid, layer in self._layers.items()
                if layer.name.strip().lower() == target
            ),
            None,
        )

    def _reload_layers(self) -> list[BidLayer] | None:
        values = self._layer_reload_fn()
        if values is None:
            return None
        self._layers = {
            layer.uid: Layer(uid=layer.uid, name=layer.name, visible=layer.show)
            for layer in values
        }
        return list(values)

    def _read_layers(self) -> list[BidLayer] | None:
        layers = self._reload_layers()
        if layers is None:
            show_warning(
                self,
                LAYERS_DIALOG_TITLE_LAYERS,
                LAYERS_DIALOG_MESSAGE_THE_LAYERS_COULD_NOT_BE_READ,
            )
        return layers

    def _used_layer_uids(self) -> set:
        return UsedItems.of(self._layer_used_uids_fn())

    def _open_layers_dialog(self, *_args) -> None:
        layers = self._read_layers()
        if layers is None:
            return
        condition = self._current_condition()
        current_name = self._layer_edit.text().strip()
        dialog = LayersDialog(
            self._icon_provider,
            parent=self,
            layers=layers,
            current_name=current_name,
            used_uids_fn=self._used_layer_uids,
            callbacks=LayersDialogCallbacks(
                reload_fn=self._reload_layers,
                insert_fn=self._layer_insert_fn,
                delete_many_fn=self._layer_delete_many_fn,
                update_show_fn=self._layer_update_show_fn,
                update_all_show_fn=self._layer_update_all_show_fn,
                update_name_fn=self._layer_update_name_fn,
                move_fn=self._layer_move_fn,
                insert_async_fn=self._layer_insert_async_fn,
                delete_many_async_fn=self._layer_delete_many_async_fn,
                update_name_async_fn=self._layer_update_name_async_fn,
                move_async_fn=self._layer_move_async_fn,
            ),
            has_license=self._has_license,
            workspace_state_model=self._workspace_state_model,
        )
        self._active_sub_dialog = dialog
        try:
            result = dialog.exec()
            if not self._nested_result_is_current(condition) or not isValid(dialog):
                return
            accepted = result == QtWidgets.QDialog.DialogCode.Accepted
            self._layer_list_closed_fn()
            self._reload_layers()
            if accepted:
                self._show_layer(dialog.selected_uid(), dialog.selected_name())
        finally:
            self._active_sub_dialog = None
            try:
                dialog.cleanup()
            finally:
                delete_later_if_valid(dialog)

    def _resolve_layer_uid(self):
        layer_name = self._layer_edit.text().strip()
        identity_uid = self._layer_edit_identity_uid
        if normalize_layer_name(self._layer_edit_identity_name) == normalize_layer_name(
            layer_name
        ) and (
            identity_uid == self._current_condition().layer_uid
            or identity_uid in self._layers
        ):
            return identity_uid
        if not layer_name:
            return None
        uid = self._find_layer_uid_by_name(layer_name)
        if uid:
            return uid
        if self._read_layers() is None:
            return False
        uid = self._find_layer_uid_by_name(layer_name)
        if uid:
            return uid
        show_warning(
            self,
            EDIT_CONDITION_DIALOG_TITLE_LAYER_NOT_FOUND,
            EDIT_CONDITION_DIALOG_MESSAGE_LAYER_WAS_NOT_FOUND.format(
                layer_name=layer_name
            ),
            validation=True,
        )
        self._layer_edit.setFocus()
        return False

    def _update_nav_buttons(self) -> None:
        idx = self._get_current_index()
        self._prev_btn.setEnabled(idx > 0)
        self._next_btn.setEnabled(idx < len(self._condition_uids) - 1)

    def _update_depth_visibility(self, shape: int) -> None:
        show_depth = shape in _RECT_SHAPES
        self._dim_row1_label_stack.setVisible(show_depth)
        if show_depth:
            self._dim_row1_stack.setCurrentIndex(0)
        else:
            self._dim_row1_stack.setCurrentWidget(self._dim_row1_blank)

    def _on_pattern_changed(self) -> None:
        self._update_spacing_visibility()
        if not self._building:
            self._mark_dirty()

    def _update_spacing_visibility(self) -> None:
        pat = self._pattern_combo.currentData()
        show = pat in LINE_PATTERNS
        self._spacing_label.setVisible(show)
        self._spacing_edit.setVisible(show)

    def _on_shape_changed(self) -> None:
        if self._building:
            return
        shape = self._shape_combo.currentData()
        if shape is not None:
            self._update_depth_visibility(shape)
        self._mark_dirty()

    def _on_style_changed(self) -> None:
        if self._building:
            return
        new_type = self._style_combo.currentData()
        if new_type is not None:
            previous_type = self._style_type
            self._style_type = new_type
            carried = self._shared_options(previous_type)
            self._rebuild_tabs(new_type)
            self._populate_defaults_for_type(new_type, previous_type)
            self._restore_shared_options(new_type, carried)
        self._mark_dirty()

    def _shared_options(self, condition_type: int | None) -> dict[str, object]:
        carried: dict[str, object] = {}
        if condition_type in _DISPLAY_NAME_TYPES and self._display_name_check:
            carried["display_name"] = self._display_name_check.isChecked()
        if condition_type in _ROUNDING_TYPES and self._round_qty_check:
            carried["round_qty"] = self._round_qty_check.isChecked()
            carried["round_to"] = self._round_to_edit.text()
        return carried

    def _restore_shared_options(
        self, condition_type: int, carried: dict[str, object]
    ) -> None:
        self._building = True
        try:
            if condition_type in _DISPLAY_NAME_TYPES and "display_name" in carried:
                self._display_name_check.setChecked(bool(carried["display_name"]))
            if condition_type in _ROUNDING_TYPES and "round_qty" in carried:
                self._round_qty_check.setChecked(bool(carried["round_qty"]))
                self._round_to_edit.setText(str(carried["round_to"]))
        finally:
            self._building = False

    def _type_default_thickness(self, type_defaults: dict) -> float:
        if self._metric:
            return mm_to_inches(type_defaults.get("thickness_metric", 100.0))
        return type_defaults.get("thickness", 4.0)

    def _populate_defaults_for_type(
        self, condition_type: int, previous_type: int | None = None
    ) -> None:
        def shared(types) -> bool:
            return previous_type in types and condition_type in types

        self._building = True
        try:
            td = TYPE_DEFAULTS.get(condition_type, {})
            default_thickness = self._type_default_thickness(td)
            if self._metric:
                default_spacing = mm_to_inches(td.get("spacing_metric", 100.0))
                default_width = mm_to_inches(_DEFAULT_COUNT_WIDTH_MM)
                default_uom1 = td.get("uom1_metric", 0)
            else:
                default_spacing = td.get("spacing", 4.0)
                default_width = _DEFAULT_COUNT_WIDTH_IN
                default_uom1 = td.get("uom1", 0)
            default_calc1 = td.get("calc_type1", 0)
            default_shape = td.get("shape", -1)
            default_dgwd = td.get("display_grid_while_drawing", False)
            if condition_type in _COUNT_LIKE_TYPES:
                self._height_edit.setText("")
                self._width_edit.setText(self._inches_to_display(default_width))
                self._depth_edit.setText("")
                self._display_size_edit.setText("100")
            elif condition_type == Condition.TYPE_LINEAR:
                self._height_edit.setText("")
                self._thickness_edit2.setText(
                    self._inches_to_display(default_thickness)
                )
                self._rise_edit.setText("")
                self._run_edit.setText("")
            else:
                self._thickness_edit.setText(self._inches_to_display(default_thickness))
                self._rise_edit.setText("")
                self._run_edit.setText("")
            if previous_type is None:
                self._set_combo_by_data(self._pattern_combo, TRANSPARENT)
                self._spacing_edit.setText(self._inches_to_display(default_spacing))
            self._update_spacing_visibility()
            if condition_type in _COUNT_LIKE_TYPES and not shared(_COUNT_LIKE_TYPES):
                self._set_combo_by_data(self._shape_combo, default_shape)
                self._update_depth_visibility(default_shape)
            self._set_combo_by_data(self._qty_combos[0], default_calc1)
            self._refresh_uom_combo(0, default_calc1, default_uom1)
            for i in range(1, 3):
                self._qty_combos[i].setCurrentIndex(0)
                self._refresh_uom_combo(i, 0, 0)
            self._reset_advanced_defaults(condition_type, default_dgwd)
        finally:
            self._building = False

    def _reset_advanced_defaults(self, condition_type: int, default_dgwd: bool) -> None:
        if condition_type in _COUNT_LIKE_TYPES:
            self._display_name_check.setChecked(False)
        elif condition_type == Condition.TYPE_LINEAR:
            self._round_qty_check.setChecked(False)
            self._round_to_edit.setText("")
            self._drop_run_check.setChecked(False)
            self._add_length_edit.setText("")
            self._trim_check.setChecked(False)
            self._curved_check.setChecked(False)
            self._sync_linear_trim_curved_state()
        else:
            self._round_qty_check.setChecked(False)
            self._round_to_edit.setText("")
            self._grid_check.setChecked(False)
            self._tile1_edit.setText("")
            self._tile2_edit.setText("")
            self._gap_edit.setText("")
            self._display_pattern_check.setChecked(default_dgwd)
            self._display_dim_check.setChecked(False)
            self._display_name_check.setChecked(False)

    def _on_trim_changed(self) -> None:
        self._sync_linear_trim_curved_state()
        self._mark_dirty()

    def _on_curved_changed(self) -> None:
        if self._building:
            return
        if self._curved_check and self._curved_check.isChecked() and self._trim_check:
            self._set_checkbox_checked_blocking(self._trim_check, False)
        self._sync_linear_trim_curved_state()
        self._mark_dirty()

    def _sync_linear_trim_curved_state(self) -> None:
        if not self._trim_check or not self._curved_check:
            return
        trim_enabled = self._trim_check.isChecked()
        if trim_enabled and self._curved_check.isChecked():
            self._set_checkbox_checked_blocking(self._curved_check, False)
        self._curved_check.setEnabled(not trim_enabled)

    @staticmethod
    def _set_checkbox_checked_blocking(
        check: QtWidgets.QCheckBox, checked: bool
    ) -> None:
        check.blockSignals(True)
        check.setChecked(checked)
        check.blockSignals(False)

    def _on_qty_changed(self, idx: int) -> None:
        if self._building:
            return
        calc_type = self._qty_combos[idx].currentData() or 0
        current_uom = self._uom_combos[idx].currentData() or 0
        self._refresh_uom_combo(idx, calc_type, current_uom)
        self._mark_dirty()

    def _refresh_uom_combo(self, idx: int, calc_type: int, current_uom: int) -> None:
        combo = self._uom_combos[idx]
        combo.blockSignals(True)
        combo.clear()
        if calc_type == 0:
            combo.blockSignals(False)
            return
        uom_options = self._get_valid_uoms(calc_type)
        for uom_id, label in uom_options:
            combo.addItem(label, uom_id)
        self._set_combo_by_data(combo, current_uom)
        combo.blockSignals(False)

    def _mark_dirty(self, *_args) -> None:
        if not self._building and not self._read_only:
            self._dirty = self._current_form_state() != self._saved_form_state
            self._update_apply_button()

    def _update_apply_button(self) -> None:
        self._apply_btn.setEnabled(
            self._allow_apply
            and self._interactive_enabled
            and self._has_license
            and not self._read_only
            and self._dirty
        )

    def set_apply_allowed(self, allowed: bool) -> None:
        self._allow_apply = bool(allowed)
        self._apply_btn.setVisible(self._allow_apply)
        self._update_apply_button()

    def _update_style_combo_state(self) -> None:
        has_takeoffs = self._has_takeoffs_fn(self._current_uid)
        editable = (
            self._interactive_enabled
            and self._has_license
            and not self._read_only
            and not has_takeoffs
        )
        self._style_combo.setEnabled(editable)
        tooltip = (
            EDIT_CONDITION_DIALOG_TOOLTIP_CONDITION_STYLE_CANNOT_BE_CHANGED_AFTER
            if has_takeoffs
            else ""
        )
        self._style_combo.setToolTip(tooltip)

    def _parse_dimension_field(
        self, edit: _DimensionLineEdit, label: str
    ) -> float | None:
        text = edit.text().strip()
        if not text:
            return 0.0
        val = self._display_to_inches(text)
        if val is None or not isfinite(val):
            show_warning(
                self,
                EDIT_CONDITION_DIALOG_TITLE_INVALID_VALUE,
                EDIT_CONDITION_DIALOG_MESSAGE_IS_NOT_A_VALID_DIMENSION_FOR.format(
                    entered_value=text, label=label
                ),
                validation=True,
            )
            edit.setFocus()
            return None
        return val

    def _validate_and_build_dto(self) -> UpdateConditionDto | None:
        cond = self._current_condition()
        if not cond:
            return None
        try:
            return self._build_condition_update(cond)
        except _RejectedFieldError:
            return None

    def _reject_field(self, edit, title: str, message: str) -> NoReturn:
        show_warning(self, title, message, validation=True)
        edit.setFocus()
        raise _RejectedFieldError

    def _required_dimension(self, edit: _DimensionLineEdit, label: str) -> float:
        value = self._parse_dimension_field(edit, label)
        if value is None:
            raise _RejectedFieldError
        return value

    def _build_condition_update(self, cond: Condition) -> UpdateConditionDto:
        base_name = self._name_edit.text().strip()
        if not base_name:
            self._reject_field(
                self._name_edit,
                EDIT_CONDITION_DIALOG_TITLE_VALIDATION_ERROR,
                UPDATE_CONDITION_USE_CASE_MESSAGE_CONDITION_NAME_CANNOT_BE_EMPTY,
            )
        elev_type = 1 if self._elev_bottom_btn.isChecked() else 0
        elev_value = self._elev_value_edit.text().strip()
        z_value = self._validated_elevation(elev_value) if elev_value else 0.0
        is_top = elev_type == 0
        name = reassemble_elevation(base_name, elev_type, elev_value)
        ct = self._style_combo.currentData()
        if ct is None:
            ct = cond.condition_type
        dto = UpdateConditionDto()
        if name != cond.name:
            dto.set("name", name)
        if is_top != cond.is_top:
            dto.set("is_top", is_top)
        if z_value != cond.z_value:
            dto.set("z_value", z_value)
        type_changed = ct != cond.condition_type
        if type_changed:
            dto.set("condition_type", ct)
            td = TYPE_DEFAULTS.get(ct, {})
            dto.set("thickness", self._type_default_thickness(td))
            dto.set("backout", td.get("backout", False))
        ref_no = self._validated_ref_no()
        if ref_no != cond.ref_no:
            dto.set("ref_no", ref_no)
        cdn_uid = self._resolve_condition_type_uid()
        if cdn_uid is False:
            raise _RejectedFieldError
        if cdn_uid != cond.cdn_type_uid:
            dto.set("cdn_type_uid", cdn_uid)
        layer_uid = self._resolve_layer_uid()
        if layer_uid is False:
            raise _RejectedFieldError
        if layer_uid != cond.layer_uid:
            dto.set("layer_uid", layer_uid)
        if ct in _COUNT_LIKE_TYPES:
            self._collect_count_dimensions(dto, cond)
        elif ct == Condition.TYPE_LINEAR:
            self._collect_linear_dimensions(dto, cond, type_changed)
        else:
            self._collect_area_dimensions(dto, cond, type_changed)
        self._collect_appearance_changes(dto, cond, ct, type_changed)
        self._collect_quantity_changes(dto, cond)
        self._collect_notes_change(dto, cond, ct)
        if ct in _COUNT_LIKE_TYPES:
            dn = self._display_name_check.isChecked()
            if dn != cond.display_name:
                dto.set("display_name", dn)
        elif ct == Condition.TYPE_LINEAR:
            self._collect_linear_options(dto, cond)
        else:
            self._collect_area_options(dto, cond)
        return dto

    def _validated_elevation(self, elev_value: str) -> float:
        try:
            parsed = elevation_text_inches(elev_value)
        except ValueError:
            parsed = None
        if not IMPERIAL_FEET_INCHES.match(
            normalize_inch_marks(elev_value)
        ) and _TEXT_AFTER_FOOT_MARK.search(elev_value):
            parsed = None
        if parsed is None or not isfinite(parsed):
            hint = (
                EDIT_CONDITION_DIALOG_MESSAGE_USE_METERS_OR_CENTIMETERS_FOR_EXAMPLE
                if self._metric
                else EDIT_CONDITION_DIALOG_MESSAGE_USE_FEET_AND_INCHES_WITH_UNIT
            )
            self._reject_field(
                self._elev_value_edit,
                EDIT_CONDITION_DIALOG_TITLE_INVALID_VALUE,
                EDIT_CONDITION_DIALOG_MESSAGE_IS_NOT_A_VALID_ELEVATION.format(
                    elev_value=elev_value, hint=hint
                ),
            )
        return parsed

    def _validated_ref_no(self) -> int:
        ref_no_text = self._ref_no_edit.text().strip()
        try:
            ref_no = int(ref_no_text)
        except ValueError:
            self._reject_field(
                self._ref_no_edit,
                EDIT_CONDITION_DIALOG_TITLE_INVALID_VALUE,
                EDIT_CONDITION_DIALOG_MESSAGE_CONDITION_NUMBER_MUST_BE_A_POSITIVE,
            )
        if ref_no < 1:
            self._reject_field(
                self._ref_no_edit,
                EDIT_CONDITION_DIALOG_TITLE_INVALID_VALUE,
                EDIT_CONDITION_DIALOG_MESSAGE_CONDITION_NUMBER_MUST_BE_A_POSITIVE,
            )
        if ref_no > MAX_CONDITION_NUMBER:
            self._reject_field(
                self._ref_no_edit,
                EDIT_CONDITION_DIALOG_TITLE_INVALID_VALUE,
                EDIT_CONDITION_DIALOG_MESSAGE_CONDITION_NUMBER_MUST_BE_BETWEEN_1.format(
                    max_condition_number=MAX_CONDITION_NUMBER
                ),
            )
        return ref_no

    def _collect_count_dimensions(
        self, dto: UpdateConditionDto, cond: Condition
    ) -> None:
        height = self._required_dimension(
            self._height_edit, EDIT_CONDITION_DIALOG_LABEL_HEIGHT
        )
        if height != cond.height:
            dto.set("height", height)
        width = self._required_dimension(
            self._width_edit, EDIT_CONDITION_DIALOG_LABEL_WIDTH
        )
        if width != cond.width:
            dto.set("width", width)
        if self._depth_edit:
            depth = self._required_dimension(
                self._depth_edit, EDIT_CONDITION_DIALOG_LABEL_DEPTH
            )
            if depth != cond.depth:
                dto.set("depth", depth)
        if self._display_size_edit:
            display_size = self._validated_display_size()
            if display_size != cond.display_size:
                dto.set("display_size", display_size)

    def _validated_display_size(self) -> float:
        ds_text = self._display_size_edit.text().strip()
        try:
            display_size = float(ds_text) if ds_text else 100.0
        except ValueError:
            self._reject_field(
                self._display_size_edit,
                EDIT_CONDITION_DIALOG_TITLE_INVALID_VALUE,
                EDIT_CONDITION_DIALOG_MESSAGE_IS_NOT_A_VALID_NUMBER_FOR.format(
                    ds_text=ds_text
                ),
            )
        if not isfinite(display_size):
            self._reject_field(
                self._display_size_edit,
                EDIT_CONDITION_DIALOG_TITLE_INVALID_VALUE,
                EDIT_CONDITION_DIALOG_MESSAGE_IS_NOT_A_VALID_NUMBER_FOR.format(
                    ds_text=ds_text
                ),
            )
        if display_size < _MIN_DISPLAY_SIZE or display_size > _MAX_DISPLAY_SIZE:
            self._reject_field(
                self._display_size_edit,
                EDIT_CONDITION_DIALOG_TITLE_VALIDATION_ERROR,
                UPDATE_CONDITION_USE_CASE_MESSAGE_DISPLAY_SIZE_MUST_BE_BETWEEN_10,
            )
        return display_size

    def _validated_slope_value(
        self, edit, number_message: str, finite_message: str, *, absolute: bool
    ) -> float:
        try:
            value = float(edit.text() or "0")
        except ValueError:
            self._reject_field(
                edit, EDIT_CONDITION_DIALOG_TITLE_INVALID_VALUE, number_message
            )
        if absolute:
            value = abs(value)
        if not isfinite(value):
            self._reject_field(
                edit, EDIT_CONDITION_DIALOG_TITLE_INVALID_VALUE, finite_message
            )
        return value

    def _collect_linear_dimensions(
        self, dto: UpdateConditionDto, cond: Condition, type_changed: bool
    ) -> None:
        height = self._required_dimension(
            self._height_edit, EDIT_CONDITION_DIALOG_LABEL_HEIGHT
        )
        if height != cond.height:
            dto.set("height", height)
        thickness = self._required_dimension(
            self._thickness_edit2, EDIT_CONDITION_DIALOG_LABEL_THICKNESS
        )
        if type_changed or thickness != cond.thickness:
            dto.set("thickness", thickness)
        rise = self._validated_slope_value(
            self._rise_edit,
            EDIT_CONDITION_DIALOG_MESSAGE_RISE_MUST_BE_A_NUMBER,
            EDIT_CONDITION_DIALOG_MESSAGE_RISE_MUST_BE_A_FINITE_NUMBER,
            absolute=False,
        )
        if rise != cond.rise:
            dto.set("rise", rise)
        run = self._validated_slope_value(
            self._run_edit,
            EDIT_CONDITION_DIALOG_MESSAGE_RUN_MUST_BE_A_NUMBER,
            EDIT_CONDITION_DIALOG_MESSAGE_RUN_MUST_BE_A_FINITE_NUMBER,
            absolute=False,
        )
        if run != cond.run:
            dto.set("run", run)

    def _collect_area_dimensions(
        self, dto: UpdateConditionDto, cond: Condition, type_changed: bool
    ) -> None:
        thickness = self._required_dimension(
            self._thickness_edit, EDIT_CONDITION_DIALOG_LABEL_THICKNESS
        )
        if type_changed or thickness != cond.thickness:
            dto.set("thickness", thickness)
        rise = self._validated_slope_value(
            self._rise_edit,
            EDIT_CONDITION_DIALOG_MESSAGE_RISE_MUST_BE_A_NUMBER,
            EDIT_CONDITION_DIALOG_MESSAGE_RISE_MUST_BE_A_FINITE_NUMBER,
            absolute=True,
        )
        if rise != abs(cond.rise):
            dto.set("rise", rise)
        run = self._validated_slope_value(
            self._run_edit,
            EDIT_CONDITION_DIALOG_MESSAGE_RUN_MUST_BE_A_NUMBER,
            EDIT_CONDITION_DIALOG_MESSAGE_RUN_MUST_BE_A_FINITE_NUMBER,
            absolute=True,
        )
        if run != abs(cond.run):
            dto.set("run", run)

    def _collect_appearance_changes(
        self,
        dto: UpdateConditionDto,
        cond: Condition,
        ct: int,
        type_changed: bool,
    ) -> None:
        color = self._color_fill
        if color != cond.color_fill:
            dto.set("color_fill", color)
        pattern = self._pattern_combo.currentData()
        if pattern is not None and pattern != cond.pattern:
            dto.set("pattern", pattern)
        spacing = self._required_dimension(
            self._spacing_edit, EDIT_CONDITION_DIALOG_LABEL_SPACING
        )
        if type_changed or spacing != cond.spacing:
            dto.set("spacing", spacing)
        if ct in _COUNT_LIKE_TYPES:
            shape = self._shape_combo.currentData()
            if shape is not None and shape != cond.shape:
                dto.set("shape", shape)

    def _collect_quantity_changes(
        self, dto: UpdateConditionDto, cond: Condition
    ) -> None:
        current_qty_values = (
            (cond.calc_type1, cond.uom1),
            (cond.calc_type2, cond.uom2),
            (cond.calc_type3, cond.uom3),
        )
        for i, (attr_calc, attr_uom) in enumerate(
            [
                ("calc_type1", "uom1"),
                ("calc_type2", "uom2"),
                ("calc_type3", "uom3"),
            ]
        ):
            if (
                i < len(self._saved_qty_rows)
                and self._qty_rows()[i] == self._saved_qty_rows[i]
            ):
                continue
            calc = self._qty_combos[i].currentData() or 0
            uom = -1 if calc == 0 else (self._uom_combos[i].currentData() or 0)
            current_calc, current_uom = current_qty_values[i]
            if calc != current_calc:
                dto.set(attr_calc, calc)
            if uom != current_uom:
                dto.set(attr_uom, uom)

    def _collect_notes_change(
        self, dto: UpdateConditionDto, cond: Condition, ct: int
    ) -> None:
        notes = self._notes_edit.toPlainText()
        notes_changed = notes != (cond.notes or "")
        if notes_changed and refuse_unstorable_notes(self, notes):
            self._notes_edit.setFocus()
            raise _RejectedFieldError
        if notes_changed or ct != cond.condition_type:
            edited = Condition("", condition_type=ct, notes=notes)
            tag_warnings = edited.tower_crane_warnings(tower_crane_catalog())
            if (
                cond.condition_type == Condition.TYPE_COUNT
                and ct != Condition.TYPE_COUNT
                and has_tower_crane_tag(cond.notes or "")
                and has_tower_crane_tag(notes)
            ):
                tag_warnings = (
                    *(w for w in tag_warnings if w != NOT_A_COUNT_CONDITION_WARNING),
                    TYPE_CHANGE_HIDES_CRANE_WARNING,
                )
            if tag_warnings and not confirm_save_with_warnings(
                self, NOTES_TAG_WARNING_TITLE, tag_warnings
            ):
                self._notes_edit.setFocus()
                raise _RejectedFieldError
        if notes_changed:
            dto.set("notes", notes)

    def _collect_linear_options(self, dto: UpdateConditionDto, cond: Condition) -> None:
        if not self._collect_rounding_changes(dto, cond):
            raise _RejectedFieldError
        if self._drop_run_check is not None:
            dr = self._drop_run_check.isChecked()
            if dr != cond.drop_run:
                dto.set("drop_run", dr)
        if self._add_length_edit is not None:
            dv = self._required_dimension(
                self._add_length_edit, EDIT_CONDITION_DIALOG_LABEL_ADD_LENGTH
            )
            if dv != cond.drop_value:
                dto.set("drop_value", dv)
        if self._trim_check is not None:
            trim = self._trim_check.isChecked()
            if trim != cond.trim:
                dto.set("trim", trim)
        if self._curved_check is not None:
            curved = self._curved_check.isChecked()
            if curved != cond.is_curved_segment:
                dto.set("is_curved_segment", curved)

    def _collect_area_options(self, dto: UpdateConditionDto, cond: Condition) -> None:
        if not self._collect_rounding_changes(dto, cond):
            raise _RejectedFieldError
        grid = self._grid_check.isChecked()
        if grid != cond.grid:
            dto.set("grid", grid)
        gs1 = self._required_dimension(
            self._tile1_edit, EDIT_CONDITION_DIALOG_LABEL_TILE_X
        )
        if gs1 != cond.grid_size1:
            dto.set("grid_size1", gs1)
        gs2 = self._required_dimension(
            self._tile2_edit, EDIT_CONDITION_DIALOG_LABEL_TILE_Y
        )
        if gs2 != cond.grid_size2:
            dto.set("grid_size2", gs2)
        gp = self._required_dimension(self._gap_edit, EDIT_CONDITION_DIALOG_LABEL_GAP)
        if gp != cond.gap:
            dto.set("gap", gp)
        dgwd = self._display_pattern_check.isChecked()
        if dgwd != cond.display_grid_while_drawing:
            dto.set("display_grid_while_drawing", dgwd)
        dd = self._display_dim_check.isChecked()
        if dd != cond.display_dimension:
            dto.set("display_dimension", dd)
        dn = self._display_name_check.isChecked()
        if dn != cond.display_name:
            dto.set("display_name", dn)

    def _collect_rounding_changes(
        self, dto: UpdateConditionDto, cond: Condition
    ) -> bool:
        if self._round_qty_check is not None:
            round_quantity = self._round_qty_check.isChecked()
            if round_quantity != cond.round_quantity:
                dto.set("round_quantity", round_quantity)
        if self._round_to_edit is None:
            return True
        round_up = self._parse_dimension_field(
            self._round_to_edit, EDIT_CONDITION_DIALOG_LABEL_ROUND_TO
        )
        if round_up is None:
            return False
        if round_up != cond.round_up:
            dto.set("round_up", round_up)
        return True

    def _apply_changes(self, after_success=None) -> bool:
        if not self._dirty:
            return True
        dto = self._validate_and_build_dto()
        if dto is None:
            return False
        if dto.is_empty():
            self._dirty = False
            self._saved_form_state = self._current_form_state()
            self._update_apply_button()
            return True
        cond = self._current_condition()
        if not cond:
            return False
        if self._save_async_fn is not None:
            self._start_async_condition_save(cond, dto, after_success)
            return False
        return self._save_condition_sync(cond, dto)

    def _start_async_condition_save(
        self, cond: Condition, dto: UpdateConditionDto, after_success
    ) -> None:
        self._save_pending = True
        self._apply_interactivity()

        def completed(result) -> None:
            if not isValid(self):
                return
            self._save_pending = False
            if not result.success:
                self._apply_interactivity()
                if not result.error_presented:
                    show_warning(
                        self,
                        EDIT_CONDITION_DIALOG_TITLE_SAVE_FAILED,
                        result.error
                        or EDIT_CONDITION_DIALOG_MESSAGE_FAILED_TO_SAVE_CONDITION,
                    )
                return
            self._after_successful_save()
            self._apply_interactivity()
            self._update_apply_button()
            if after_success is not None:
                after_success()

        try:
            started = self._save_async_fn(cond.uid, dto, completed)
        except Exception as exc:
            self._save_pending = False
            self._apply_interactivity()
            show_warning(
                self,
                EDIT_CONDITION_DIALOG_TITLE_SAVE_FAILED,
                user_failure_message(
                    exc, MESSAGEBOX_MESSAGE_AN_UNEXPECTED_ERROR_STOPPED_THE_SAVE
                ),
                exc,
            )
            return
        if not started:
            self._save_pending = False
            self._apply_interactivity()

    def _save_condition_sync(self, cond: Condition, dto: UpdateConditionDto) -> bool:
        result = self._save_fn(cond.uid, dto)
        if not result.success:
            show_warning(
                self,
                EDIT_CONDITION_DIALOG_TITLE_SAVE_FAILED,
                result.error or EDIT_CONDITION_DIALOG_MESSAGE_FAILED_TO_SAVE_CONDITION,
            )
            return False
        self._after_successful_save()
        self._update_apply_button()
        return True

    def _on_ok(self) -> None:
        if self._dirty and not self._apply_changes(after_success=self.accept):
            return
        self.accept()

    def _untouched_new_condition(self) -> bool:
        return (
            self._new_condition and self._current_form_state() == self._saved_form_state
        )

    def _on_cancel(self) -> None:
        if self._dirty and not self._untouched_new_condition():
            reply = confirm_save_discard_cancel(
                self,
                EDIT_CONDITION_DIALOG_TITLE_UNSAVED_CHANGES,
                EDIT_CONDITION_DIALOG_MESSAGE_DO_YOU_WANT_TO_SAVE_YOUR,
            )
            if reply is True:
                if not self._apply_changes(after_success=self.reject):
                    return
            elif reply is None:
                return
        self.reject()

    def _on_apply(self) -> None:
        self._apply_changes()

    def _prompt_save_and_navigate(self, after_success=None) -> bool:
        if not self._dirty:
            return True
        reply = confirm_save_discard_cancel(
            self,
            EDIT_CONDITION_DIALOG_TITLE_UNSAVED_CHANGES,
            EDIT_CONDITION_DIALOG_MESSAGE_DO_YOU_WANT_TO_SAVE_YOUR,
        )
        if reply is True:
            return self._apply_changes(after_success=after_success)
        if reply is False:
            self._dirty = False
            self._saved_form_state = self._current_form_state()
            self._update_apply_button()
            return True
        return False

    def _on_previous(self) -> None:
        idx = self._get_current_index()
        if idx <= 0:
            return
        new_uid = self._condition_uids[idx - 1]
        if not self._prompt_save_and_navigate(
            after_success=lambda: self._navigate_to(new_uid)
        ):
            return
        self._navigate_to(new_uid)

    def _on_next(self) -> None:
        idx = self._get_current_index()
        if idx >= len(self._condition_uids) - 1:
            return
        new_uid = self._condition_uids[idx + 1]
        if not self._prompt_save_and_navigate(
            after_success=lambda: self._navigate_to(new_uid)
        ):
            return
        self._navigate_to(new_uid)

    def _navigate_to(self, new_uid: str) -> None:
        cond = self._conditions_map.get(new_uid)
        if cond:
            self._load_condition(cond)
            self.condition_navigated.emit(new_uid)

    def refresh_condition_data(self, conditions_map: dict[str, Condition]) -> None:
        self._conditions_map = dict(conditions_map)

    def set_interactive(self, enabled: bool) -> None:
        self._interactive_requested = bool(enabled)
        self._apply_interactivity()

    def _apply_interactivity(self) -> None:
        self._interactive_enabled = (
            self._interactive_requested and not self._save_pending
        )
        editable = (
            self._interactive_enabled and self._has_license and not self._read_only
        )
        for widget in (
            self._name_edit,
            self._type_edit,
            self._type_picker_btn,
            self._layer_edit,
            self._layer_picker_btn,
            self._ref_no_edit,
            self._elev_top_btn,
            self._elev_bottom_btn,
            self._elev_value_edit,
            self._tab_widget,
            self._ok_btn,
        ):
            widget.setEnabled(editable)
        self._cancel_btn.setEnabled(self._interactive_enabled)
        self._update_style_combo_state()
        self._update_apply_button()
        can_navigate = (
            self._interactive_enabled and self._has_license
        ) or self._read_only
        current_index = self._get_current_index()
        self._prev_btn.setEnabled(can_navigate and current_index > 0)
        self._next_btn.setEnabled(
            can_navigate and current_index < len(self._condition_uids) - 1
        )
        active_sub_dialog = self._active_sub_dialog
        if active_sub_dialog:
            active_sub_dialog.set_interactive(editable)

    def keyPressEvent(self, event) -> None:
        if not closed_by_cancel_key(self, event):
            super().keyPressEvent(event)

    def done(self, result: int) -> None:
        self._closed = True
        super().done(result)

    def closeEvent(self, event) -> None:
        if self._save_pending:
            event.ignore()
            return
        if self._dirty and not self._untouched_new_condition():
            reply = confirm_save_discard_cancel(
                self,
                EDIT_CONDITION_DIALOG_TITLE_UNSAVED_CHANGES,
                EDIT_CONDITION_DIALOG_MESSAGE_DO_YOU_WANT_TO_SAVE_YOUR,
            )
            if reply is True:
                if not self._apply_changes(after_success=self.close):
                    event.ignore()
                    return
            elif reply is None:
                event.ignore()
                return
        self._closed = True
        event.accept()
