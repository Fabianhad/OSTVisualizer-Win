import contextlib
import datetime as dt
import itertools
import logging
import math
import os
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import QDate
from shiboken6 import isValid

from ....application.events.app_events import AppEvents
from ....domain.entities.config import Config
from ....domain.entities.cover_sheet import CoverSheetData, resolve_bid_status_lock
from ....domain.entities.file_extensions import is_pdf_suffix
from ....domain.entities.identity_refs import BidRef
from ....domain.services.imported_page_names import imported_page_name
from ....domain.utils.path_probe import (
    PathProbeResult,
    PathProbeState,
    probe_path,
)
from ....shared.texts import (
    SETTINGS_OPERATIONS_MESSAGE_EVERY_PAGE_FOLDER_NEEDS_A_NAME,
)
from ...components.progress_dialog import ProgressDialog, ProgressReporter
from ...config import (
    COMPACT_SPACING,
    DEFAULT_ICON_SIZE,
    DIALOG_BUTTON_WIDTH,
    INLINE_MARGINS,
    NO_MARGINS,
    RELAXED_MARGINS,
    RELAXED_SPACING,
)
from ...managers.icon_manager import IconId, IconManager
from ...managers.shortcut_registry import KEY_CANCEL_PATH_EDIT
from ...texts import (
    COVER_SHEET_DIALOG_BUTTON_AREAS,
    COVER_SHEET_DIALOG_BUTTON_CANCEL,
    COVER_SHEET_DIALOG_BUTTON_OK,
    COVER_SHEET_DIALOG_CHOICE_ARCHITECTURAL,
    COVER_SHEET_DIALOG_CHOICE_CIVIL,
    COVER_SHEET_DIALOG_CHOICE_METRIC,
    COVER_SHEET_DIALOG_GROUP_GENERAL,
    COVER_SHEET_DIALOG_GROUP_NEW_PAGE_DEFAULTS,
    COVER_SHEET_DIALOG_HEADER_IMAGE_FILE,
    COVER_SHEET_DIALOG_HEADER_INDEX,
    COVER_SHEET_DIALOG_HEADER_OVERLAY_IMAGE,
    COVER_SHEET_DIALOG_HEADER_PAGE_SIZE,
    COVER_SHEET_DIALOG_HEADER_SCALE,
    COVER_SHEET_DIALOG_HEADER_SHEET_NAME,
    COVER_SHEET_DIALOG_HEADER_SHEET_NO,
    COVER_SHEET_DIALOG_HEADER_SHOW,
    COVER_SHEET_DIALOG_ITEM_CUSTOM,
    COVER_SHEET_DIALOG_ITEM_PAGE_SIZE,
    COVER_SHEET_DIALOG_ITEM_PAGE_SIZE_INCHES,
    COVER_SHEET_DIALOG_ITEM_PAGE_SIZE_METRIC,
    COVER_SHEET_DIALOG_ITEM_UNAVAILABLE,
    COVER_SHEET_DIALOG_ITEM_UNKNOWN,
    COVER_SHEET_DIALOG_LABEL_BASE_MEASUREMENT,
    COVER_SHEET_DIALOG_LABEL_BID_DATE,
    COVER_SHEET_DIALOG_LABEL_BID_TIME,
    COVER_SHEET_DIALOG_LABEL_COPY_OF,
    COVER_SHEET_DIALOG_LABEL_ESTIMATOR,
    COVER_SHEET_DIALOG_LABEL_INCHES,
    COVER_SHEET_DIALOG_LABEL_JOB_NO,
    COVER_SHEET_DIALOG_LABEL_JOB_STATUS,
    COVER_SHEET_DIALOG_LABEL_MILLIMETERS,
    COVER_SHEET_DIALOG_LABEL_MISSING_PAGES_OF_FILE,
    COVER_SHEET_DIALOG_LABEL_NEW_FOLDER,
    COVER_SHEET_DIALOG_LABEL_NO,
    COVER_SHEET_DIALOG_LABEL_NOTES,
    COVER_SHEET_DIALOG_LABEL_PAGE_SIZE,
    COVER_SHEET_DIALOG_LABEL_PROJECT_NAME,
    COVER_SHEET_DIALOG_LABEL_SCALE,
    COVER_SHEET_DIALOG_LABEL_SCALE_STYLE,
    COVER_SHEET_DIALOG_LABEL_TAKEOFF_IN_INCREMENTS_OF,
    COVER_SHEET_DIALOG_MESSAGE_CANNOT_DELETE_BECAUSE_IT_IS_NOT,
    COVER_SHEET_DIALOG_MESSAGE_SOME_PAGES_COULD_NOT_BE_READ,
    COVER_SHEET_DIALOG_MESSAGE_THE_BID_AREA_CHANGES_WERE_SAVED,
    COVER_SHEET_DIALOG_MESSAGE_THE_BID_AREAS_COULD_NOT_BE,
    COVER_SHEET_DIALOG_MESSAGE_THE_BID_NUMBER_MUST_BE,
    COVER_SHEET_DIALOG_MESSAGE_THE_CHOSEN_EMPLOYEE_NO_LONGER_EXISTS,
    COVER_SHEET_DIALOG_MESSAGE_THE_CHOSEN_JOB_STATUS_NO_LONGER_EXISTS,
    COVER_SHEET_DIALOG_MESSAGE_THE_COVER_SHEET_COULD_NOT_BE,
    COVER_SHEET_DIALOG_MESSAGE_THE_EDIT_LOCK_WAS_LOST_SO,
    COVER_SHEET_DIALOG_MESSAGE_THE_EMPLOYEES_COULD_NOT_BE,
    COVER_SHEET_DIALOG_MESSAGE_THE_JOB_STATUSES_COULD_NOT_BE,
    COVER_SHEET_DIALOG_MESSAGE_THE_TAKEOFF_INCREMENT_MUST_BE,
    COVER_SHEET_DIALOG_NAME_FILES,
    COVER_SHEET_DIALOG_OPTION_INCHES,
    COVER_SHEET_DIALOG_OPTION_MILLIMETERS,
    COVER_SHEET_DIALOG_TAB_PLAN_ORGANIZER,
    COVER_SHEET_DIALOG_TAB_PREFERENCES,
    COVER_SHEET_DIALOG_TITLE_BID_AREAS_UNAVAILABLE,
    COVER_SHEET_DIALOG_TITLE_COVER_SHEET,
    COVER_SHEET_DIALOG_TITLE_DELETE_VERIFICATION,
    COVER_SHEET_DIALOG_TITLE_NEW_PROJECT,
    COVER_SHEET_DIALOG_TITLE_PAGES_MISSING,
    COVER_SHEET_DIALOG_TITLE_REFRESH_ERROR,
    COVER_SHEET_DIALOG_TITLE_SELECT_IMAGE,
    COVER_SHEET_DIALOG_TITLE_SELECT_IMAGE_FILES,
    COVER_SHEET_DIALOG_TOOLTIP_CANNOT_BE_ACCESSED,
    COVER_SHEET_DIALOG_TOOLTIP_DELETE,
    COVER_SHEET_DIALOG_TOOLTIP_DUPLICATE_PAGES,
    COVER_SHEET_DIALOG_TOOLTIP_IMAGE_FILE_WAS_NOT_FOUND,
    COVER_SHEET_DIALOG_TOOLTIP_INSERT_NEW_BLANK_PAGE,
    COVER_SHEET_DIALOG_TOOLTIP_INSERT_NEW_IMAGE_PAGE,
    COVER_SHEET_DIALOG_TOOLTIP_NEW_FOLDER,
    COVER_SHEET_DIALOG_TOOLTIP_OVERLAY_IMAGE_WAS_NOT_FOUND,
    UI_EVENT_COORDINATOR_MESSAGE_THE_EMPLOYEE_CHANGES_WERE_SAVED_BUT,
    UI_EVENT_COORDINATOR_MESSAGE_THE_JOB_STATUS_CHANGES_WERE_SAVED,
    UI_EVENT_COORDINATOR_MESSAGE_THE_PAYROLL_CLASS_CHANGES_WERE_SAVED,
)
from ...utils.annotation_text_refusal import refuse_unstorable_notes
from ...utils.button_policy import apply_no_highlight_button_policy
from ...utils.combo_identity import (
    AmbiguousComboIdentityError,
    resolve_editable_combo_uid,
)
from ...utils.dialog import save_result_refresh_failed
from ...utils.image_show_mode import SHOW_BOTH, SHOW_LABELS, SHOW_ORIGINAL, SHOW_OVERLAY
from ...utils.messagebox import (
    confirm_delete_page_with_contents,
    confirm_not_found,
    show_error,
    show_warning,
)
from ...utils.overlay_context_menu import IMAGE_FILE_FILTER
from ...utils.persistent_header import PersistentHeaderController
from ...utils.qt_lifecycle import delete_later_if_valid
from ...utils.scales import (
    ALL_SCALES,
    ARCH_SCALES,
    SCALES_BY_STYLE,
    format_custom_scale,
)
from ...utils.theme import get_app_error_text_color
from ...utils.windows import PersistentDialogWindowState
from ..areas_dialog import BidAreasDialog, BidAreasSaveCallbacks
from ..employees_dialog import EmployeesDialog, EmployeesDialogSources
from ..job_statuses_dialog import JobStatusesDialog, JobStatusesDialogCallbacks
from .components import (
    PAGE_SIZES,
    PREF_PAGE_SIZES,
    TIME_OPTIONS,
    OptionalDateEdit,
    PlanTreeWidget,
    format_scale,
    format_time,
)
from .context import CoverSheetContext
from .delegates import ComboOption, CoverSheetComboDelegate
from .pdf_metadata_loader import (
    IRunnablePool,
    PdfMetadataLoader,
    PdfMetadataRequest,
    PdfMetadataResult,
    PdfMetadataSnapshot,
)
from .row_model import CoverSheetPageRow, PdfPageSize

if TYPE_CHECKING:
    from ....domain.entities.employee import Employee

_PAGE_SIZE_TUPLE_LENGTH = 2
_SCALE_TUPLE_LENGTH = 2
_PAGE_INDEX_TUPLE_LENGTH = 3
_SF1_MATCH_TOLERANCE = 0.001
_SF2_MATCH_TOLERANCE = 0.01
_MIN_METRIC_PAGE_DIMENSION = 100
_PREF_SCALE_MATCH_TOLERANCE = 0.0001
_PAGE_SIZE_MATCH_TOLERANCE = 0.1
_METRIC_SCALE_STYLE = 3
_BID_DATE_PART_COUNT = 6
_MIN_VALID_BID_YEAR = 1900
_DEFAULT_BID_TIME = (8, 0)
_BID_VALUE_GROUPS = (
    ("job_status_uid",),
    ("estimator_uid",),
    ("notes",),
    ("bid_date",),
    ("measure_base",),
    ("takeoff_increments",),
    ("scale_style",),
    ("scale_factor1", "scale_factor2"),
    ("page_width", "page_height"),
)
_PAGE_VALUE_GROUPS = (
    ("folder_uid",),
    ("sheet_no",),
    ("name",),
    ("width", "height"),
    ("scale_factor1", "scale_factor2"),
    ("show_mode",),
    ("index",),
    ("image_path",),
    ("overlay_path",),
)
_FOLDER_VALUE_GROUPS = (("name",), ("parent_uid",))


logger = logging.getLogger(__name__)
PdfPageIndexData = tuple[int, float | None, float | None]


def _changed_values(values: dict, opened: dict, groups) -> dict:
    return {
        key: values[key]
        for group in groups
        if any(values[key] != opened[key] for key in group)
        for key in group
    }


_DIALOG_GENERATIONS = itertools.count(1)
_DIALOG_WINDOW_STATE_KEY = "cover_sheet"
_PREFERENCES_TAB_INDEX = 1


def _is_readable(page_size: PdfPageSize) -> bool:
    width, height, _label = page_size
    return width > 0.0 and height > 0.0


def _missing_page_numbers(page_sizes: Sequence[PdfPageSize]) -> list[int]:
    return [
        number
        for number, page_size in enumerate(page_sizes, start=1)
        if not _is_readable(page_size)
    ]


def _format_page_numbers(numbers: list[int]) -> str:
    ranges: list[list[int]] = []
    for number in numbers:
        if ranges and number == ranges[-1][-1] + 1:
            ranges[-1][1:] = [number]
        else:
            ranges.append([number])
    return ", ".join("-".join(map(str, bounds)) for bounds in ranges)


class _PathLineEdit(QtWidgets.QLineEdit):
    pathCommitted = QtCore.Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._path = ""
        self._editing_path = False
        self._path_problem = False
        self.setReadOnly(True)
        self.editingFinished.connect(self._finish_path_edit)

    def set_path_problem(self, problem: bool) -> None:
        self._path_problem = bool(problem)
        self.apply_path_problem_color()

    def apply_path_problem_color(self) -> None:
        style = (
            f"color: {get_app_error_text_color().name()};" if self._path_problem else ""
        )
        if self.styleSheet() != style:
            self.setStyleSheet(style)

    def set_path(self, path: str) -> None:
        self._path = path or ""
        if not self._editing_path:
            self._show_display_text()

    def begin_path_edit(self) -> None:
        self._editing_path = True
        self.setReadOnly(False)
        self.setText(self._path)
        self.setFocus(QtCore.Qt.FocusReason.MouseFocusReason)
        self.selectAll()

    def mouseDoubleClickEvent(self, event) -> None:
        self.begin_path_edit()
        event.accept()

    def keyPressEvent(self, event) -> None:
        if self._editing_path and event.key() == KEY_CANCEL_PATH_EDIT:
            self._editing_path = False
            self.setReadOnly(True)
            self._show_display_text()
            event.accept()
            return
        super().keyPressEvent(event)

    def _finish_path_edit(self) -> None:
        if not self._editing_path:
            return
        path = self.text()
        self._editing_path = False
        self.setReadOnly(True)
        self.pathCommitted.emit(path)

    def _show_display_text(self) -> None:
        self.setText(Path(self._path).name if self._path else "")


@dataclass(frozen=True)
class CoverSheetDialogSources:
    save_job_statuses_fn: object = None
    save_job_statuses_async_fn: object = None
    reload_job_statuses_fn: object = None
    save_employees_fn: object = None
    save_employees_async_fn: object = None
    save_pay_classes_fn: object = None
    save_pay_classes_async_fn: object = None
    reload_employees_fn: object = None
    save_bid_areas_fn: object = None
    save_bid_areas_async_fn: object = None
    reload_bid_areas_fn: object = None
    refresh_fn: object = None
    save_cover_sheet_fn: Callable[[dict], bool] | None = None
    save_cover_sheet_async_fn: object = None
    get_used_area_uids_fn: object = None
    pdf_page_sizes_fn: Callable[[str], list[PdfPageSize]] | None = None
    pdf_page_naming_fn: Callable[[], str] | None = None
    pages_with_takeoffs: set | None = None
    pages_requiring_delete_confirmation: set | None = None
    pdf_metadata_pool: IRunnablePool | None = None
    employee_usage_fn: object = None
    pay_class_usage_fn: object = None
    job_status_usage_fn: object = None
    event_bus: object = None
    database_id: str = ""


_NO_SOURCES = CoverSheetDialogSources()


class CoverSheetDialog(QtWidgets.QDialog):
    _ITEM_ROLE = QtCore.Qt.ItemDataRole.UserRole
    _PAGE_SIZE_COLUMN = 2
    _SCALE_COLUMN = 3
    _INDEX_COLUMN = 6
    _SHOW_COLUMN = 7
    _COMBO_COLUMNS = (
        _PAGE_SIZE_COLUMN,
        _SCALE_COLUMN,
        _INDEX_COLUMN,
        _SHOW_COLUMN,
    )

    def __init__(
        self,
        icon_provider,
        parent: QtWidgets.QWidget,
        cover_sheet_data: CoverSheetData,
        workspace_state_model,
        *,
        used_employee_uids: set | None = None,
        has_license: bool = True,
        context: CoverSheetContext | None = None,
        bid_ref: BidRef | None = None,
        create_mode: bool = False,
        sources: CoverSheetDialogSources = _NO_SOURCES,
    ):
        super().__init__(parent)
        self._master_data_event_bus = sources.event_bus
        self._master_data_database_id = sources.database_id
        self.icon_provider = icon_provider
        self.data = cover_sheet_data
        self._workspace_state_model = workspace_state_model
        self._has_license: bool = has_license
        self._used_employee_uids: set = used_employee_uids or set()
        self._bid_ref = context.bid_ref if context else bid_ref
        self._create_mode = create_mode
        self._pages_with_takeoffs: set = sources.pages_with_takeoffs or set()
        self._pages_requiring_delete_confirmation: set = (
            sources.pages_requiring_delete_confirmation
            if sources.pages_requiring_delete_confirmation is not None
            else self._pages_with_takeoffs
        )
        self._pdf_page_naming_fn = sources.pdf_page_naming_fn
        self._dialog_generation = next(_DIALOG_GENERATIONS)
        self._next_metadata_request = itertools.count(1)
        self._metadata_loader = PdfMetadataLoader(
            sources.pdf_page_sizes_fn,
            thread_pool=sources.pdf_metadata_pool,
        )
        self._metadata_loader.result_ready.connect(self._on_pdf_metadata_result)
        self._draft_icon_default = IconManager.icon(IconId.PAGE_TAKEOFF_INDICATOR)
        self._draft_icon_active = IconManager.colored_icon(
            IconId.PAGE_TAKEOFF_INDICATOR, "#00BCD4"
        )
        if context is not None:
            self._save_job_statuses_fn = context.save_job_statuses
            self._reload_job_statuses_fn = (
                sources.reload_job_statuses_fn or context.reload_job_statuses
            )
            self._save_employees_fn = context.save_employees
            self._save_pay_classes_fn = context.save_pay_classes
            self._reload_employees_fn = (
                sources.reload_employees_fn or context.reload_employees_and_pay_classes
            )
            self._save_bid_areas_fn = context.save_bid_areas
            self._reload_bid_areas_fn = (
                sources.reload_bid_areas_fn or context.reload_bid_areas
            )
            self._refresh_fn = context.refresh
        else:
            self._save_job_statuses_fn = sources.save_job_statuses_fn
            self._reload_job_statuses_fn = sources.reload_job_statuses_fn
            self._save_employees_fn = sources.save_employees_fn
            self._save_pay_classes_fn = sources.save_pay_classes_fn
            self._reload_employees_fn = sources.reload_employees_fn
            self._save_bid_areas_fn = sources.save_bid_areas_fn
            self._reload_bid_areas_fn = sources.reload_bid_areas_fn
            self._refresh_fn = sources.refresh_fn
        self._get_used_area_uids_fn = sources.get_used_area_uids_fn
        self._employee_usage_fn = sources.employee_usage_fn
        self._pay_class_usage_fn = sources.pay_class_usage_fn
        self._job_status_usage_fn = sources.job_status_usage_fn
        self._init_edit_state()
        self._save_job_statuses_async_fn = sources.save_job_statuses_async_fn
        self._save_employees_async_fn = sources.save_employees_async_fn
        self._save_pay_classes_async_fn = sources.save_pay_classes_async_fn
        self._save_bid_areas_async_fn = sources.save_bid_areas_async_fn
        self._save_cover_sheet_fn = sources.save_cover_sheet_fn
        self._save_cover_sheet_async_fn = sources.save_cover_sheet_async_fn
        self._setup_ui()
        self._populate()
        self._opened_values = self.get_updates()
        self._opened_texts = self._line_edit_texts()
        self._install_persistent_state()
        if sources.event_bus is not None:
            self._subscribe_master_data_events(sources.event_bus)

    def _init_edit_state(self) -> None:
        self._page_rows: dict[str, CoverSheetPageRow] = {}
        self._page_items: dict[str, QtWidgets.QTreeWidgetItem] = {}
        self._folder_items: dict[str, QtWidgets.QTreeWidgetItem] = {}
        self._unnamed_folder_uids: set[str] = set()
        self._new_page_counter: int = 0
        self._new_folder_counter: int = 0
        self._new_folder_items: dict[str, tuple[QtWidgets.QTreeWidgetItem, object]] = {}
        self._deleted_page_uids: list = []
        self._deleted_folder_uids: list = []
        self._all_employees: list[Employee] = list(self.data.employees)
        self._locked: bool = False
        self._closed = False
        self._operation_pending = False
        self._interactive_requested = True
        self._save_done = False
        self._active_sub_dialog = None
        self._holds_lock_notice = False
        self._lock_notice_waits = False

    def _install_persistent_state(self) -> None:
        self._plan_header_controller = PersistentHeaderController(
            self.plan_tree,
            "cover_sheet_pages",
            (
                "sheet_number",
                "sheet_name",
                "page_size",
                "scale",
                "image_file",
                "overlay_image",
                "page_index",
                "show_mode",
            ),
            self._workspace_state_model,
            sorting=False,
            movable=True,
        )
        self._window_state = PersistentDialogWindowState(
            self,
            self._workspace_state_model,
            _DIALOG_WINDOW_STATE_KEY,
        )

    def _subscribe_master_data_events(self, event_bus) -> None:
        callback = self._on_master_data_changed
        event_bus.subscribe(AppEvents.REMOTE_MASTER_DATA_CHANGED, callback)
        self.destroyed.connect(
            lambda: event_bus.unsubscribe(
                AppEvents.REMOTE_MASTER_DATA_CHANGED, callback
            )
        )

    def _on_master_data_changed(self, database_id: str = "", families=()) -> None:
        if (
            self._closed
            or not isValid(self)
            or database_id != self._master_data_database_id
        ):
            return
        gone_messages = []
        if {"employees", "pay_classes"}.intersection(
            families
        ) and self._read_employees_again():
            if isinstance(self._active_sub_dialog, EmployeesDialog):
                if "employees" in families:
                    self._active_sub_dialog.refresh_employees(
                        self._all_employees, self.data.pay_classes
                    )
                else:
                    self._active_sub_dialog.refresh_pay_classes(self.data.pay_classes)
            if self._refresh_master_combo(
                self.combo_estimator, self._estimator_items(), self.data.estimator_uid
            ):
                gone_messages.append(
                    COVER_SHEET_DIALOG_MESSAGE_THE_CHOSEN_EMPLOYEE_NO_LONGER_EXISTS
                )
        if "job_statuses" in families and self._read_job_statuses_again():
            if isinstance(self._active_sub_dialog, JobStatusesDialog):
                self._active_sub_dialog.refresh_job_statuses(self.data.job_statuses)
            if self._refresh_master_combo(
                self.combo_job_status,
                self._job_status_items(),
                self.data.job_status_uid,
            ):
                gone_messages.append(
                    COVER_SHEET_DIALOG_MESSAGE_THE_CHOSEN_JOB_STATUS_NO_LONGER_EXISTS
                )
            self._on_job_status_changed()
        if gone_messages:
            QtCore.QTimer.singleShot(
                0, self, lambda: self._tell_choice_gone("\n\n".join(gone_messages))
            )

    def _read_employees_again(self) -> bool:
        reloaded = self._reload_employees_fn() if self._reload_employees_fn else None
        if reloaded is None:
            return False
        employees, pay_classes = reloaded
        self._all_employees = list(employees)
        self.data.pay_classes = list(pay_classes)
        return True

    def _read_job_statuses_again(self) -> bool:
        reloaded = (
            self._reload_job_statuses_fn() if self._reload_job_statuses_fn else None
        )
        if reloaded is None:
            return False
        self.data.job_statuses = reloaded
        return True

    def _job_status_items(self) -> list[tuple[str, str]]:
        return self._with_stored_item(
            [(status.name, status.uid) for status in self.data.job_statuses],
            self.data.job_status_uid,
        )

    def _estimator_items(self) -> list[tuple[str, str]]:
        return self._with_stored_item(
            [(employee.display_name, employee.uid) for employee in self._all_employees],
            self.data.estimator_uid,
        )

    def _with_stored_item(
        self, items: list[tuple[str, str]], stored_uid: str
    ) -> list[tuple[str, str]]:
        if (
            self._create_mode
            or not stored_uid
            or any(str(uid) == str(stored_uid) for _label, uid in items)
        ):
            return items
        label = COVER_SHEET_DIALOG_ITEM_UNKNOWN.format(uid=stored_uid)
        return [*items, (label, stored_uid)]

    @staticmethod
    def _shows_missing_entry(combo: QtWidgets.QComboBox) -> bool:
        return combo.itemText(
            combo.currentIndex()
        ) == COVER_SHEET_DIALOG_ITEM_UNKNOWN.format(uid=combo.currentData())

    def _refresh_master_combo(self, combo, items, stored_uid) -> bool:
        if items == [
            (combo.itemText(i), combo.itemData(i)) for i in range(combo.count())
        ]:
            return False
        uid = str(combo.currentData() or "")
        draft = self._combo_draft_text(combo)
        was_missing = self._shows_missing_entry(combo)
        self._replace_combo_items(combo, items)
        matched = self._select_combo_uid(combo, uid)
        if not matched and uid:
            self._select_combo_uid(combo, str(stored_uid))
        if draft is not None:
            combo.setEditText(draft)
            return False
        return bool(uid) and (
            not matched or (self._shows_missing_entry(combo) and not was_missing)
        )

    def _setup_ui(self) -> None:
        self.setWindowTitle(
            COVER_SHEET_DIALOG_TITLE_NEW_PROJECT
            if self._create_mode
            else COVER_SHEET_DIALOG_TITLE_COVER_SHEET
        )
        self.setModal(True)
        self.icon_provider.set_window_icon(self)
        main_layout = QtWidgets.QVBoxLayout(self)
        main_layout.setContentsMargins(*RELAXED_MARGINS)
        main_layout.setSpacing(RELAXED_SPACING)
        main_layout.addLayout(self._setup_top_section())
        self._tab_widget = QtWidgets.QTabWidget()
        self._tab_widget.addTab(
            self._setup_plan_tab(), COVER_SHEET_DIALOG_TAB_PLAN_ORGANIZER
        )
        self._tab_widget.addTab(
            self._setup_pref_tab(), COVER_SHEET_DIALOG_TAB_PREFERENCES
        )
        main_layout.addWidget(self._tab_widget, 1)

    def _setup_top_section(self) -> QtWidgets.QHBoxLayout:
        top_section = QtWidgets.QHBoxLayout()
        top_section.setSpacing(RELAXED_SPACING)
        top_section.addLayout(self._build_top_form_grid(), 1)
        top_section.addLayout(self._build_top_buttons())
        return top_section

    def _build_top_form_grid(self) -> QtWidgets.QGridLayout:
        form_grid = QtWidgets.QGridLayout()
        form_grid.setSpacing(COMPACT_SPACING)
        form_grid.setHorizontalSpacing(RELAXED_SPACING)
        _ra = QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter

        def _flbl(text: str) -> QtWidgets.QLabel:
            lbl = QtWidgets.QLabel(text)
            lbl.setAlignment(_ra)
            return lbl

        form_grid.addWidget(_flbl(COVER_SHEET_DIALOG_LABEL_JOB_STATUS), 0, 0)
        form_grid.addLayout(self._build_job_status_row(), 0, 1)
        form_grid.addWidget(_flbl(COVER_SHEET_DIALOG_LABEL_NO), 0, 2)
        self.edit_bid_no = QtWidgets.QLineEdit()
        form_grid.addWidget(self.edit_bid_no, 0, 3)
        form_grid.addWidget(_flbl(COVER_SHEET_DIALOG_LABEL_PROJECT_NAME), 1, 0)
        self.edit_project_name = QtWidgets.QLineEdit()
        form_grid.addWidget(self.edit_project_name, 1, 1)
        form_grid.addWidget(_flbl(COVER_SHEET_DIALOG_LABEL_JOB_NO), 1, 2)
        self.edit_job_id = QtWidgets.QLineEdit()
        form_grid.addWidget(self.edit_job_id, 1, 3)
        form_grid.addWidget(_flbl(COVER_SHEET_DIALOG_LABEL_ESTIMATOR), 2, 0)
        form_grid.addLayout(self._build_estimator_row(), 2, 1, 1, 3)
        notes_label = QtWidgets.QLabel(COVER_SHEET_DIALOG_LABEL_NOTES)
        notes_label.setAlignment(
            QtCore.Qt.AlignmentFlag.AlignTop | QtCore.Qt.AlignmentFlag.AlignRight
        )
        form_grid.addWidget(notes_label, 3, 0)
        self.edit_notes = QtWidgets.QPlainTextEdit()
        self.edit_notes.setFixedHeight(80)
        form_grid.addWidget(self.edit_notes, 3, 1, 1, 3)
        form_grid.addWidget(_flbl(COVER_SHEET_DIALOG_LABEL_BID_DATE), 4, 0)
        self.date_edit = OptionalDateEdit()
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setDisplayFormat("MM/dd/yyyy")
        form_grid.addWidget(self.date_edit, 4, 1)
        form_grid.addWidget(_flbl(COVER_SHEET_DIALOG_LABEL_BID_TIME), 4, 2)
        self.combo_time = QtWidgets.QComboBox()
        form_grid.addWidget(self.combo_time, 4, 3)
        form_grid.setColumnStretch(1, 3)
        form_grid.setColumnStretch(3, 1)
        self.combo_job_status.currentIndexChanged.connect(self._on_job_status_changed)
        self.date_edit.dateChanged.connect(self._update_time_state)
        return form_grid

    def _build_job_status_row(self) -> QtWidgets.QHBoxLayout:
        self.combo_job_status = QtWidgets.QComboBox()
        self.combo_job_status.setEditable(True)
        self.combo_job_status.setInsertPolicy(QtWidgets.QComboBox.InsertPolicy.NoInsert)
        self._btn_job_status_picker = QtWidgets.QPushButton("...")
        apply_no_highlight_button_policy(self._btn_job_status_picker)
        self._btn_job_status_picker.setFixedWidth(28)
        self._btn_job_status_picker.clicked.connect(self._open_job_statuses_picker)
        _js_row = QtWidgets.QHBoxLayout()
        _js_row.setSpacing(COMPACT_SPACING)
        _js_row.addWidget(self.combo_job_status, 1)
        _js_row.addWidget(self._btn_job_status_picker)
        return _js_row

    def _build_estimator_row(self) -> QtWidgets.QHBoxLayout:
        self.combo_estimator = QtWidgets.QComboBox()
        self.combo_estimator.setEditable(True)
        self.combo_estimator.setInsertPolicy(QtWidgets.QComboBox.InsertPolicy.NoInsert)
        self._btn_employees = QtWidgets.QPushButton("...")
        apply_no_highlight_button_policy(self._btn_employees)
        self._btn_employees.setFixedWidth(28)
        self._btn_employees.clicked.connect(self._open_employees_picker)
        _est_row = QtWidgets.QHBoxLayout()
        _est_row.setSpacing(COMPACT_SPACING)
        _est_row.addWidget(self.combo_estimator, 1)
        _est_row.addWidget(self._btn_employees)
        return _est_row

    def _build_top_buttons(self) -> QtWidgets.QVBoxLayout:
        right_buttons = QtWidgets.QVBoxLayout()
        right_buttons.setSpacing(COMPACT_SPACING)
        self.ok_button = QtWidgets.QPushButton(COVER_SHEET_DIALOG_BUTTON_OK)
        self.ok_button.setFixedWidth(DIALOG_BUTTON_WIDTH)
        self.ok_button.setDefault(True)
        self.ok_button.clicked.connect(self._on_ok)
        right_buttons.addWidget(self.ok_button)
        self.cancel_button = QtWidgets.QPushButton(COVER_SHEET_DIALOG_BUTTON_CANCEL)
        self.cancel_button.setFixedWidth(DIALOG_BUTTON_WIDTH)
        self.cancel_button.clicked.connect(self.reject)
        right_buttons.addWidget(self.cancel_button)
        right_buttons.addSpacing(RELAXED_SPACING)
        self.btn_bid_areas = QtWidgets.QPushButton(COVER_SHEET_DIALOG_BUTTON_AREAS)
        self.btn_bid_areas.setFixedWidth(DIALOG_BUTTON_WIDTH)
        self.btn_bid_areas.clicked.connect(self._open_bid_areas_dialog)
        right_buttons.addWidget(self.btn_bid_areas)
        right_buttons.addStretch()
        return right_buttons

    def _setup_plan_tab(self) -> QtWidgets.QWidget:
        plan_tab = QtWidgets.QWidget()
        plan_layout = QtWidgets.QVBoxLayout(plan_tab)
        plan_layout.setContentsMargins(*NO_MARGINS)
        plan_layout.setSpacing(COMPACT_SPACING)
        self.plan_tree = PlanTreeWidget()
        self.plan_tree.setColumnCount(8)
        self.plan_tree.setHeaderLabels(
            [
                COVER_SHEET_DIALOG_HEADER_SHEET_NO,
                COVER_SHEET_DIALOG_HEADER_SHEET_NAME,
                COVER_SHEET_DIALOG_HEADER_PAGE_SIZE,
                COVER_SHEET_DIALOG_HEADER_SCALE,
                COVER_SHEET_DIALOG_HEADER_IMAGE_FILE,
                COVER_SHEET_DIALOG_HEADER_OVERLAY_IMAGE,
                COVER_SHEET_DIALOG_HEADER_INDEX,
                COVER_SHEET_DIALOG_HEADER_SHOW,
            ]
        )
        header = self.plan_tree.header()
        header.setDefaultAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.plan_tree.setRootIsDecorated(True)
        self.plan_tree.setAlternatingRowColors(True)
        self.plan_tree.setSelectionBehavior(
            QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.plan_tree.setSelectionMode(
            QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection
        )
        header = self.plan_tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(4, QtWidgets.QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(5, QtWidgets.QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(6, QtWidgets.QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(7, QtWidgets.QHeaderView.ResizeMode.Interactive)
        header.resizeSection(0, 140)
        header.resizeSection(2, 120)
        header.resizeSection(3, 120)
        header.resizeSection(6, 45)
        header.resizeSection(7, 90)
        self.plan_tree.setVerticalScrollMode(
            QtWidgets.QAbstractItemView.ScrollMode.ScrollPerPixel
        )
        self.plan_tree.setEditTriggers(
            QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self.plan_tree.itemDoubleClicked.connect(self._on_item_double_clicked)
        self.plan_tree.clicked.connect(self._on_plan_cell_clicked)
        self.plan_tree.itemSelectionChanged.connect(self._update_action_button_states)
        self.plan_tree.itemChanged.connect(self._on_plan_item_changed)
        self._install_plan_delegates()
        plan_layout.addWidget(self.plan_tree)
        self.plan_tree.on_items_moved = self._on_tree_items_moved
        self._add_btn = self._make_icon_btn(
            IconId.ADD, COVER_SHEET_DIALOG_TOOLTIP_INSERT_NEW_BLANK_PAGE
        )
        self._add_btn.clicked.connect(self._add_new_page)
        self._import_btn = self._make_icon_btn(
            IconId.INSERT_IMAGE_PAGE,
            COVER_SHEET_DIALOG_TOOLTIP_INSERT_NEW_IMAGE_PAGE,
        )
        self._import_btn.clicked.connect(self._import_image_pages)
        self._new_folder_btn = self._make_icon_btn(
            IconId.NEW_FOLDER,
            COVER_SHEET_DIALOG_TOOLTIP_NEW_FOLDER,
        )
        self._new_folder_btn.clicked.connect(self._add_new_folder)
        self._duplicate_btn = self._make_icon_btn(
            IconId.COPY,
            COVER_SHEET_DIALOG_TOOLTIP_DUPLICATE_PAGES,
        )
        self._duplicate_btn.setEnabled(False)
        self._duplicate_btn.clicked.connect(self._duplicate_page)
        self._delete_btn = self._make_icon_btn(
            IconId.DELETE,
            COVER_SHEET_DIALOG_TOOLTIP_DELETE,
        )
        self._delete_btn.setEnabled(False)
        self._delete_btn.clicked.connect(self._delete_selected)
        bottom_bar = QtWidgets.QHBoxLayout()
        bottom_bar.setContentsMargins(4, 0, 0, COMPACT_SPACING / 2)
        bottom_bar.setSpacing(4)
        bottom_bar.addWidget(self._add_btn)
        bottom_bar.addWidget(self._import_btn)
        bottom_bar.addWidget(self._new_folder_btn)
        bottom_bar.addWidget(self._duplicate_btn)
        bottom_bar.addWidget(self._delete_btn)
        bottom_bar.addStretch()
        plan_layout.addLayout(bottom_bar)
        return plan_tab

    def _install_plan_delegates(self) -> None:
        delegate_specs = {
            self._PAGE_SIZE_COLUMN: (
                self._page_size_options,
                self._current_page_size,
                self._commit_page_size,
            ),
            self._SCALE_COLUMN: (
                self._scale_options,
                self._current_scale,
                self._commit_scale,
            ),
            self._INDEX_COLUMN: (
                self._page_index_options,
                self._current_page_index,
                self._commit_page_index,
            ),
            self._SHOW_COLUMN: (
                self._show_options,
                self._current_show_mode,
                self._commit_show_mode,
            ),
        }
        for column, (options, current_value, commit_value) in delegate_specs.items():
            delegate = CoverSheetComboDelegate(
                item_role=int(self._ITEM_ROLE),
                options=options,
                current_value=current_value,
                commit_value=commit_value,
                can_edit=lambda uid, col=column: self._can_edit_page_column(uid, col),
                parent=self.plan_tree,
            )
            self.plan_tree.setItemDelegateForColumn(column, delegate)

    def _on_plan_cell_clicked(self, index: QtCore.QModelIndex) -> None:
        if index.column() not in self._COMBO_COLUMNS:
            return
        page_uid = self._page_uid_from_index(index)
        if page_uid and self._can_edit_page_column(page_uid, index.column()):
            self.plan_tree.edit(index)

    def _page_uid_from_index(self, index: QtCore.QModelIndex) -> str:
        data = index.siblingAtColumn(0).data(self._ITEM_ROLE) or ()
        if data and data[0] in ("page", "new_page"):
            return str(data[1])
        return ""

    def _can_edit_page_column(self, page_uid: str, column: int) -> bool:
        row = self._page_rows.get(page_uid)
        if row is None or self._locked or not self._has_license:
            return False
        if column == self._PAGE_SIZE_COLUMN:
            return not bool(row.image_path or row.overlay_path)
        return True

    def _page_size_options(self, page_uid: str) -> list[ComboOption]:
        row = self._page_rows[page_uid]
        options = [
            (self._page_size_label(name, width, height), (width, height), None)
            for name, width, height in PAGE_SIZES
        ]
        if self._matching_page_size(row) is None:
            options.append(
                (
                    self._page_size_label(
                        COVER_SHEET_DIALOG_ITEM_CUSTOM,
                        row.width,
                        row.height,
                        precision=1,
                    ),
                    (row.width, row.height),
                    None,
                )
            )
        return options

    def _current_page_size(self, page_uid: str) -> tuple[float, float]:
        row = self._page_rows[page_uid]
        matched = self._matching_page_size(row)
        if matched is not None:
            _name, width, height = matched
            return width, height
        return row.width, row.height

    def _matching_page_size(
        self, row: CoverSheetPageRow
    ) -> tuple[str, float, float] | None:
        return next(
            (
                (name, width, height)
                for name, width, height in PAGE_SIZES
                if self._dimensions_match(row.width, row.height, width, height)
            ),
            None,
        )

    @staticmethod
    def _page_size_label(
        name: str,
        width: float,
        height: float,
        *,
        precision: int = 0,
    ) -> str:
        long_side, short_side = max(width, height), min(width, height)
        return COVER_SHEET_DIALOG_ITEM_PAGE_SIZE.format(
            name=name, short_side=short_side, long_side=long_side, precision=precision
        )

    def _commit_page_size(self, page_uid: str, value: object) -> None:
        if not isinstance(value, tuple) or len(value) != _PAGE_SIZE_TUPLE_LENGTH:
            return
        row = self._page_rows[page_uid]
        short_side, long_side = sorted(float(side) for side in value)
        row.width, row.height = (
            (short_side, long_side)
            if row.height > row.width
            else (long_side, short_side)
        )
        self._refresh_page_row(page_uid)

    def _scale_options(self, page_uid: str) -> list[ComboOption]:
        row = self._page_rows[page_uid]
        options: list[ComboOption] = [
            (label, (sf1, sf2), None) for sf1, sf2, label in ALL_SCALES
        ]
        if self._matching_scale(row) is None:
            options.append(
                (
                    self._scale_label(row),
                    (row.scale_factor1, row.scale_factor2),
                    None,
                )
            )
        return options

    def _current_scale(self, page_uid: str) -> tuple[float, float]:
        row = self._page_rows[page_uid]
        matched = self._matching_scale(row)
        if matched is not None:
            sf1, sf2, _label = matched
            return sf1, sf2
        return row.scale_factor1, row.scale_factor2

    def _matching_scale(
        self, row: CoverSheetPageRow
    ) -> tuple[float, float, str] | None:
        return next(
            (
                (sf1, sf2, label)
                for sf1, sf2, label in ALL_SCALES
                if self._scales_match(
                    row.scale_factor1,
                    row.scale_factor2,
                    sf1,
                    sf2,
                )
            ),
            None,
        )

    def _scale_label(self, row: CoverSheetPageRow) -> str:
        matched = self._matching_scale(row)
        if matched is not None:
            return matched[2]
        return (
            format_scale(row.scale_factor1, row.scale_factor2)
            or f"{row.scale_factor1:.4f}/{row.scale_factor2:.4f}"
        )

    def _commit_scale(self, page_uid: str, value: object) -> None:
        if not isinstance(value, tuple) or len(value) != _SCALE_TUPLE_LENGTH:
            return
        row = self._page_rows[page_uid]
        row.scale_factor1, row.scale_factor2 = float(value[0]), float(value[1])
        self._refresh_page_row(page_uid)

    def _show_options(self, page_uid: str) -> list[ComboOption]:
        row = self._page_rows[page_uid]
        if row.image_path and row.overlay_path:
            modes = (SHOW_ORIGINAL, SHOW_OVERLAY, SHOW_BOTH)
        elif row.overlay_path:
            modes = (SHOW_OVERLAY,)
        else:
            modes = (SHOW_ORIGINAL,)
        return [(SHOW_LABELS[mode], mode, None) for mode in modes]

    def _current_show_mode(self, page_uid: str) -> int:
        return self._page_rows[page_uid].show_mode

    def _commit_show_mode(self, page_uid: str, value: object) -> None:
        self._page_rows[page_uid].show_mode = int(value)
        self._refresh_page_row(page_uid)

    def _page_index_options(self, page_uid: str) -> list[ComboOption] | None:
        row = self._page_rows[page_uid]
        path = self._clean_image_path_text(row.image_path)
        if not path or not self._is_existing_file_path(path):
            return [(str(row.page_index), (row.page_index, None, None), None)]
        if not is_pdf_suffix(path):
            return self._index_options_for_sizes(row, row.pdf_page_sizes or ())
        path_identity = self._path_identity(path)
        try:
            signature = self._metadata_loader.file_signature(path)
        except OSError:
            return [(str(row.page_index), (row.page_index, None, None), None)]
        if row.pdf_page_sizes is not None and row.metadata_signature == signature:
            return self._index_options_for_sizes(row, row.pdf_page_sizes)
        cached = self._metadata_loader.cached(path_identity, signature)
        if cached is not None:
            row.apply_pdf_metadata(signature, cached)
            return self._index_options_for_sizes(row, cached)
        pending = row.pending_metadata_request
        if pending is None or pending[1] != signature:
            request_id = next(self._next_metadata_request)
            request = PdfMetadataRequest(
                request_id=request_id,
                dialog_generation=self._dialog_generation,
                page_uid=page_uid,
                row_revision=row.revision,
                path=path,
                path_identity=path_identity,
                file_signature=signature,
            )
            if self._metadata_loader.request(request):
                row.pending_metadata_request = request_id, signature
            else:
                return [(str(row.page_index), (row.page_index, None, None), None)]
        return None

    @staticmethod
    def _index_options_for_sizes(
        row: CoverSheetPageRow,
        page_sizes: tuple[PdfPageSize, ...],
    ) -> list[ComboOption]:
        options: list[ComboOption] = [
            (
                str(page_index),
                (page_index, width, height),
                label or None,
            )
            for page_index, (width, height, label) in enumerate(page_sizes, start=1)
        ]
        if not page_sizes:
            return [(str(row.page_index), (row.page_index, None, None), None)]
        if row.page_index > len(page_sizes):
            options.append(
                (
                    COVER_SHEET_DIALOG_ITEM_UNAVAILABLE.format(
                        page_index=row.page_index
                    ),
                    (row.page_index, None, None),
                    None,
                )
            )
        return options

    def _current_page_index(self, page_uid: str) -> PdfPageIndexData:
        row = self._page_rows[page_uid]
        if row.pdf_page_sizes is not None and 1 <= row.page_index <= len(
            row.pdf_page_sizes
        ):
            width, height, _label = row.pdf_page_sizes[row.page_index - 1]
            return row.page_index, width, height
        return row.page_index, None, None

    def _commit_page_index(self, page_uid: str, value: object) -> None:
        if not isinstance(value, tuple) or len(value) != _PAGE_INDEX_TUPLE_LENGTH:
            return
        page_index, width, height = value
        row = self._page_rows[page_uid]
        new_index = max(1, int(page_index))
        if new_index == row.page_index:
            return
        row.page_index = new_index
        if (
            width is not None
            and height is not None
            and _is_readable((width, height, ""))
        ):
            row.width, row.height = float(width), float(height)
        self._refresh_page_row(page_uid)

    @staticmethod
    def _dimensions_match(
        current_width: float,
        current_height: float,
        option_width: float,
        option_height: float,
    ) -> bool:
        return any(
            abs(width - option_width) < 1.0 and abs(height - option_height) < 1.0
            for width, height in (
                (current_width, current_height),
                (current_height, current_width),
            )
        )

    @staticmethod
    def _scales_match(
        current_sf1: float,
        current_sf2: float,
        option_sf1: float,
        option_sf2: float,
    ) -> bool:
        return (
            abs(current_sf1 - option_sf1) < _SF1_MATCH_TOLERANCE
            and abs(current_sf2 - option_sf2) < _SF2_MATCH_TOLERANCE
        )

    def _submit_save(self, completed: Callable[[bool], None]) -> bool:
        updates = self.get_updates() if self._create_mode else self.get_changes()
        if not updates:
            completed(True)
            return True
        if self._save_cover_sheet_async_fn is not None:
            return self._save_cover_sheet_async_fn(updates, completed)
        completed(self._save_cover_sheet_fn(updates))
        return True

    def done(self, result: int) -> None:
        if self._operation_pending:
            return
        if (
            result == QtWidgets.QDialog.DialogCode.Accepted
            and (self._save_cover_sheet_async_fn or self._save_cover_sheet_fn)
            and not self._save_done
        ):
            self._operation_pending = True
            self._apply_interactivity()

            def completed(success: bool) -> None:
                if not isValid(self):
                    return
                self._operation_pending = False
                self._apply_interactivity()
                if success:
                    self._save_done = True
                    self.done(result)

            try:
                started = self._submit_save(completed)
            except Exception as exc:
                logger.exception("Cover Sheet save could not be submitted")
                self._operation_pending = False
                self._apply_interactivity()
                show_error(
                    self,
                    COVER_SHEET_DIALOG_TITLE_COVER_SHEET,
                    COVER_SHEET_DIALOG_MESSAGE_THE_COVER_SHEET_COULD_NOT_BE,
                    exc,
                )
                return
            if not started:
                self._operation_pending = False
                self._apply_interactivity()
            return
        if not self._closed:
            self._closed = True
            self._metadata_loader.result_ready.disconnect(self._on_pdf_metadata_result)
            self._metadata_loader.close()
        if self._master_data_event_bus is not None:
            self._master_data_event_bus.unsubscribe(
                AppEvents.REMOTE_MASTER_DATA_CHANGED, self._on_master_data_changed
            )
        super().done(result)

    def _setup_pref_tab(self) -> QtWidgets.QWidget:
        pref_tab = QtWidgets.QWidget()
        pref_outer = QtWidgets.QVBoxLayout(pref_tab)
        pref_outer.setContentsMargins(*RELAXED_MARGINS)
        pref_outer.setSpacing(RELAXED_SPACING)
        general_group = QtWidgets.QGroupBox(COVER_SHEET_DIALOG_GROUP_GENERAL)
        general_form = QtWidgets.QFormLayout(general_group)
        general_form.setSpacing(COMPACT_SPACING)
        general_form.setHorizontalSpacing(RELAXED_SPACING)
        general_form.setLabelAlignment(QtCore.Qt.AlignmentFlag.AlignRight)
        measure_row = QtWidgets.QHBoxLayout()
        measure_row.setSpacing(RELAXED_SPACING)
        self.radio_inches = QtWidgets.QRadioButton(COVER_SHEET_DIALOG_OPTION_INCHES)
        self.radio_mm = QtWidgets.QRadioButton(COVER_SHEET_DIALOG_OPTION_MILLIMETERS)
        measure_row.addWidget(self.radio_inches)
        measure_row.addWidget(self.radio_mm)
        measure_row.addStretch()
        general_form.addRow(COVER_SHEET_DIALOG_LABEL_BASE_MEASUREMENT, measure_row)
        increments_row = QtWidgets.QHBoxLayout()
        increments_row.setSpacing(COMPACT_SPACING)
        self.edit_takeoff_increments = QtWidgets.QLineEdit()
        self.edit_takeoff_increments.setFixedWidth(80)
        self.label_increments_unit = QtWidgets.QLabel(COVER_SHEET_DIALOG_LABEL_INCHES)
        increments_row.addWidget(self.edit_takeoff_increments)
        increments_row.addWidget(self.label_increments_unit)
        increments_row.addStretch()
        general_form.addRow(
            COVER_SHEET_DIALOG_LABEL_TAKEOFF_IN_INCREMENTS_OF, increments_row
        )
        self.radio_inches.toggled.connect(self._on_measure_base_changed)
        pref_outer.addWidget(general_group)
        defaults_group = QtWidgets.QGroupBox(COVER_SHEET_DIALOG_GROUP_NEW_PAGE_DEFAULTS)
        defaults_form = QtWidgets.QFormLayout(defaults_group)
        defaults_form.setSpacing(COMPACT_SPACING)
        defaults_form.setHorizontalSpacing(RELAXED_SPACING)
        defaults_form.setLabelAlignment(QtCore.Qt.AlignmentFlag.AlignRight)
        self.combo_pref_page_size = QtWidgets.QComboBox()
        for name, pw, ph in PREF_PAGE_SIZES:
            self.combo_pref_page_size.addItem(
                self._pref_page_size_label(name, pw, ph), (pw, ph)
            )
        defaults_form.addRow(
            COVER_SHEET_DIALOG_LABEL_PAGE_SIZE, self.combo_pref_page_size
        )
        self.combo_pref_scale_style = QtWidgets.QComboBox()
        self.combo_pref_scale_style.addItem(COVER_SHEET_DIALOG_CHOICE_ARCHITECTURAL, 1)
        self.combo_pref_scale_style.addItem(COVER_SHEET_DIALOG_CHOICE_CIVIL, 2)
        self.combo_pref_scale_style.addItem(COVER_SHEET_DIALOG_CHOICE_METRIC, 3)
        defaults_form.addRow(
            COVER_SHEET_DIALOG_LABEL_SCALE_STYLE, self.combo_pref_scale_style
        )
        self.combo_pref_scale = QtWidgets.QComboBox()
        defaults_form.addRow(COVER_SHEET_DIALOG_LABEL_SCALE, self.combo_pref_scale)
        self.combo_pref_scale_style.currentIndexChanged.connect(
            self._on_pref_scale_style_changed
        )
        pref_outer.addWidget(defaults_group)
        pref_outer.addStretch()
        return pref_tab

    def _populate(self) -> None:
        blockers = [
            QtCore.QSignalBlocker(widget)
            for widget in (
                self.combo_job_status,
                self.combo_estimator,
                self.radio_inches,
                self.radio_mm,
                self.combo_pref_scale_style,
                self.combo_pref_scale,
            )
        ]
        for h, m, label in TIME_OPTIONS:
            self.combo_time.addItem(label, (h, m))
        for label, uid in self._job_status_items():
            self.combo_job_status.addItem(label, uid)
        js_matched = -1
        for i in range(self.combo_job_status.count()):
            if self.combo_job_status.itemData(i) == self.data.job_status_uid:
                js_matched = i
                break
        self.combo_job_status.setCurrentIndex(js_matched)
        if js_matched == -1:
            self.combo_job_status.lineEdit().clear()
        for label, uid in self._estimator_items():
            self.combo_estimator.addItem(label, uid)
        est_matched = -1
        for i in range(self.combo_estimator.count()):
            if self.combo_estimator.itemData(i) == self.data.estimator_uid:
                est_matched = i
                break
        self.combo_estimator.setCurrentIndex(est_matched)
        if est_matched == -1:
            self.combo_estimator.lineEdit().clear()
        self.edit_project_name.setText(self.data.job_name)
        self.edit_bid_no.setText(self.data.bid_no)
        if self._create_mode:
            self.edit_bid_no.setReadOnly(True)
            self.btn_bid_areas.setEnabled(False)
        self.edit_job_id.setText(self.data.job_id)
        self.edit_notes.setPlainText(self.data.notes)
        qdate, bid_time = self._parse_bid_date(self.data.bid_date)
        if qdate is not None:
            self.date_edit.setDate(qdate)
        elif self._create_mode:
            self.date_edit.setDate(QDate.currentDate())
        else:
            self.date_edit.clear_date()
        self._select_time(bid_time)
        is_mm = self.data.measure_base == 1
        self.radio_mm.setChecked(is_mm)
        self.radio_inches.setChecked(not is_mm)
        self.label_increments_unit.setText(
            COVER_SHEET_DIALOG_LABEL_MILLIMETERS
            if is_mm
            else COVER_SHEET_DIALOG_LABEL_INCHES
        )
        inc = self.data.takeoff_increments
        self.edit_takeoff_increments.setText(
            f"{inc:.0f}" if inc == int(inc) else f"{inc}"
        )
        for i in range(self.combo_pref_scale_style.count()):
            if self.combo_pref_scale_style.itemData(i) == self.data.scale_style:
                self.combo_pref_scale_style.setCurrentIndex(i)
                break
        self._populate_pref_scale_combo(self.data.scale_style)
        self._show_stored_pref_scale()
        self._select_preferred_page_size()
        for folder in self.data.folders.values():
            self._add_folder_item(None, folder)
        for page in self.data.pages_without_folder:
            self._add_page_item(None, page)
        self.plan_tree.expandAll()
        del blockers
        self._on_job_status_changed()

    def _select_time(self, bid_time: tuple[int, ...]) -> None:
        hour, minute = bid_time[:2]
        times = [(h, m) for h, m, _label in TIME_OPTIONS]
        index = sum(option < (hour, minute) for option in times)
        if (hour, minute) in times:
            self.combo_time.setItemData(index, bid_time)
        else:
            self.combo_time.insertItem(index, format_time(hour, minute), bid_time)
        self.combo_time.setCurrentIndex(index)

    def _select_preferred_page_size(self) -> None:
        width, height = self.data.page_width, self.data.page_height
        for i in range(self.combo_pref_page_size.count()):
            option_width, option_height = self.combo_pref_page_size.itemData(i)
            if any(
                abs(option_width - stored_width) < _PAGE_SIZE_MATCH_TOLERANCE
                and abs(option_height - stored_height) < _PAGE_SIZE_MATCH_TOLERANCE
                for stored_width, stored_height in ((width, height), (height, width))
            ):
                self.combo_pref_page_size.setCurrentIndex(i)
                return
        self.combo_pref_page_size.addItem(
            self._pref_page_size_label(COVER_SHEET_DIALOG_ITEM_CUSTOM, width, height),
            (width, height),
        )
        self.combo_pref_page_size.setCurrentIndex(self.combo_pref_page_size.count() - 1)

    @staticmethod
    def _pref_page_size_label(name: str, width: float, height: float) -> str:
        lw, lh = max(width, height), min(width, height)
        label = (
            COVER_SHEET_DIALOG_ITEM_PAGE_SIZE_METRIC
            if lw >= _MIN_METRIC_PAGE_DIMENSION
            else COVER_SHEET_DIALOG_ITEM_PAGE_SIZE_INCHES
        )
        return label.format(name=name, lh=lh, lw=lw)

    def set_interactive(self, enabled: bool) -> None:
        self._interactive_requested = enabled
        self._apply_interactivity()

    def _apply_interactivity(self) -> None:
        enabled = self._interactive_requested and not self._operation_pending
        if not enabled:
            self._update_lock_state(True)
        for widget in (
            self.combo_job_status,
            self._btn_job_status_picker,
            self.ok_button,
        ):
            widget.setEnabled(enabled)
        if enabled:
            self._on_job_status_changed()
        if self._active_sub_dialog is not None:
            self._active_sub_dialog.set_interactive(enabled)

    def closeEvent(self, event) -> None:
        if self._operation_pending:
            event.ignore()
            return
        super().closeEvent(event)

    def report_edit_lock_lost(self) -> None:
        QtCore.QTimer.singleShot(0, self, self._show_edit_lock_lost)

    def _show_edit_lock_lost(self) -> None:
        if self._closed:
            return
        if self._holds_lock_notice:
            self._lock_notice_waits = True
            return
        show_warning(
            QtWidgets.QApplication.activeModalWidget() or self,
            COVER_SHEET_DIALOG_TITLE_NEW_PROJECT
            if self._create_mode
            else COVER_SHEET_DIALOG_TITLE_COVER_SHEET,
            COVER_SHEET_DIALOG_MESSAGE_THE_EDIT_LOCK_WAS_LOST_SO,
        )

    @contextlib.contextmanager
    def _hold_lock_notice(self):
        self._holds_lock_notice = True
        try:
            yield
        finally:
            self._holds_lock_notice = False
            if self._lock_notice_waits and isValid(self):
                self._lock_notice_waits = False
                self.report_edit_lock_lost()

    def _on_job_status_changed(self) -> None:
        uid = str(self.combo_job_status.currentData() or "")
        self._update_lock_state(
            resolve_bid_status_lock(self.data.job_statuses, uid) is not False
        )

    def _update_time_state(self) -> None:
        self.combo_time.setEnabled(not self._locked and not self.date_edit.is_empty())

    def _update_lock_state(self, locked: bool) -> None:
        self._locked = locked
        editable = not locked
        self.plan_tree.setDragEnabled(editable)
        self.plan_tree.setAcceptDrops(editable)
        for widget in (
            self.edit_bid_no,
            self.edit_project_name,
            self.edit_job_id,
            self.combo_estimator,
            self._btn_employees,
            self.edit_notes,
            self.date_edit,
            self.combo_time,
            self._add_btn,
            self._import_btn,
            self._new_folder_btn,
            self.btn_bid_areas,
            self.radio_inches,
            self.radio_mm,
            self.edit_takeoff_increments,
            self.combo_pref_page_size,
            self.combo_pref_scale_style,
            self.combo_pref_scale,
        ):
            widget.setEnabled(editable)
        self._update_time_state()
        if self._create_mode:
            self.edit_bid_no.setEnabled(False)
            self.btn_bid_areas.setEnabled(False)
        self.ok_button.setEnabled(True)
        if locked:
            self._duplicate_btn.setEnabled(False)
            self._delete_btn.setEnabled(False)
        else:
            self._update_action_button_states()

        def _lock_widgets(parent_item):
            for i in range(parent_item.childCount()):
                child = parent_item.child(i)
                data = child.data(0, self._ITEM_ROLE) or ()
                if data and data[0] in ("page", "new_page"):
                    for col in (4, 5):
                        widget = self.plan_tree.itemWidget(child, col)
                        if widget:
                            for editor in widget.findChildren(QtWidgets.QLineEdit):
                                editor.setEnabled(editable)
                            for btn in widget.findChildren(QtWidgets.QPushButton):
                                btn.setEnabled(editable)
                _lock_widgets(child)

        _lock_widgets(self.plan_tree.invisibleRootItem())
        self._update_license_state()
        self.plan_tree.viewport().update()

    def _update_license_state(self) -> None:
        if self._has_license:
            return
        self.plan_tree.setDragEnabled(False)
        self.plan_tree.setAcceptDrops(False)
        for widget in (
            self.combo_job_status,
            self._btn_job_status_picker,
            self.edit_bid_no,
            self.edit_job_id,
            self.combo_estimator,
            self._btn_employees,
            self.date_edit,
            self.combo_time,
            self._add_btn,
            self._duplicate_btn,
            self.radio_inches,
            self.radio_mm,
            self.edit_takeoff_increments,
            self.combo_pref_page_size,
            self.combo_pref_scale_style,
            self.combo_pref_scale,
        ):
            widget.setEnabled(False)

        def _disable_overlay(parent_item):
            for i in range(parent_item.childCount()):
                child = parent_item.child(i)
                data = child.data(0, self._ITEM_ROLE) or ()
                if data and data[0] in ("page", "new_page"):
                    widget = self.plan_tree.itemWidget(child, 5)
                    if widget:
                        for editor in widget.findChildren(QtWidgets.QLineEdit):
                            editor.setEnabled(False)
                        for btn in widget.findChildren(QtWidgets.QPushButton):
                            btn.setEnabled(False)
                _disable_overlay(child)

        _disable_overlay(self.plan_tree.invisibleRootItem())
        self.plan_tree.viewport().update()

    def _on_ok(self) -> None:
        js_text = self.combo_job_status.currentText().strip()
        try:
            js_uid = resolve_editable_combo_uid(self.combo_job_status)
        except AmbiguousComboIdentityError as exc:
            show_warning(
                self,
                COVER_SHEET_DIALOG_TITLE_COVER_SHEET,
                str(exc),
                validation=True,
            )
            return
        if js_text and js_uid is None:
            self._select_combo_uid(
                self.combo_job_status, str(self.combo_job_status.currentData() or "")
            )
            if confirm_not_found(self, js_text):
                self._open_job_statuses_dialog(initial_name=js_text)
            return
        est_text = self.combo_estimator.currentText().strip()
        try:
            estimator_uid = resolve_editable_combo_uid(self.combo_estimator)
        except AmbiguousComboIdentityError as exc:
            show_warning(
                self,
                COVER_SHEET_DIALOG_TITLE_COVER_SHEET,
                str(exc),
                validation=True,
            )
            return
        if est_text and estimator_uid is None:
            self._select_combo_uid(
                self.combo_estimator, str(self.combo_estimator.currentData() or "")
            )
            if confirm_not_found(self, est_text):
                self._open_employees_dialog(initial_first_name=est_text)
            return
        for field, tab, unusable, message in (
            (
                self.edit_bid_no,
                self._tab_widget.currentIndex(),
                self._bid_number_unusable,
                COVER_SHEET_DIALOG_MESSAGE_THE_BID_NUMBER_MUST_BE,
            ),
            (
                self.edit_takeoff_increments,
                _PREFERENCES_TAB_INDEX,
                self._takeoff_increment_unusable,
                COVER_SHEET_DIALOG_MESSAGE_THE_TAKEOFF_INCREMENT_MUST_BE,
            ),
        ):
            if unusable():
                self._tab_widget.setCurrentIndex(tab)
                field.setFocus()
                field.selectAll()
                show_warning(
                    self, COVER_SHEET_DIALOG_TITLE_COVER_SHEET, message, validation=True
                )
                return
        if refuse_unstorable_notes(self, self.edit_notes.toPlainText()):
            self.edit_notes.setFocus()
            return
        blank_folder = self._blank_folder_item()
        if blank_folder is not None:
            self._tab_widget.setCurrentIndex(0)
            self.plan_tree.setCurrentItem(blank_folder)
            self.plan_tree.scrollToItem(blank_folder)
            show_warning(
                self,
                COVER_SHEET_DIALOG_TITLE_COVER_SHEET,
                SETTINGS_OPERATIONS_MESSAGE_EVERY_PAGE_FOLDER_NEEDS_A_NAME,
                validation=True,
            )
            return
        self.accept()

    def _bid_number_unusable(self) -> bool:
        text = self.edit_bid_no.text()
        if text == self._opened_texts["bid_no"] or not text.strip():
            return False
        try:
            return int(text) < 0
        except ValueError:
            return True

    def _takeoff_increment_unusable(self) -> bool:
        try:
            increment = self._takeoff_increment()
        except ValueError:
            return True
        return not math.isfinite(increment) or (
            increment < 0 and increment != self._opened_values["takeoff_increments"]
        )

    def _takeoff_increment(self) -> float:
        text = self.edit_takeoff_increments.text().strip()
        if text:
            return float(text)
        return 10.0 if self.radio_mm.isChecked() else 1.0

    def _blank_folder_item(self) -> QtWidgets.QTreeWidgetItem | None:
        folder_items = [
            *self._folder_items.values(),
            *(item for item, _parent in self._new_folder_items.values()),
        ]
        return next((item for item in folder_items if not item.text(0).strip()), None)

    def _stored_folder_name(
        self, uid: str, item: QtWidgets.QTreeWidgetItem
    ) -> str | None:
        if uid in self._unnamed_folder_uids and item.text(0) == str(uid):
            return None
        return item.text(0)

    def _told_when_not_refreshed(self, save_fn, message: str, told: list[str]):
        if save_fn is None:
            return None

        def save(changes):
            result = save_fn(changes)
            if save_result_refresh_failed(result) and message not in told:
                told.append(message)
                show_warning(self, COVER_SHEET_DIALOG_TITLE_REFRESH_ERROR, message)
            return result

        return save

    def _open_job_statuses_dialog(self, initial_name: str | None = None) -> None:
        if self._reload_job_statuses_fn and not self._read_job_statuses_again():
            return
        current_uid = self.combo_job_status.currentData() or ""
        told = []
        draft_text = self._combo_draft_text(self.combo_job_status)
        dialog = JobStatusesDialog(
            self.icon_provider,
            parent=self,
            job_statuses=self.data.job_statuses,
            selected_uid=str(current_uid),
            used_job_status_uids=self.data.used_job_status_uids,
            callbacks=JobStatusesDialogCallbacks(
                used_uids_fn=self._job_status_usage_fn,
                save_fn=self._told_when_not_refreshed(
                    self._save_job_statuses_fn,
                    UI_EVENT_COORDINATOR_MESSAGE_THE_JOB_STATUS_CHANGES_WERE_SAVED,
                    told,
                ),
                save_async_fn=self._save_job_statuses_async_fn,
            ),
            initial_name=initial_name,
            workspace_state_model=self._workspace_state_model,
        )
        self._active_sub_dialog = dialog
        try:
            result = dialog.exec()
            if not isValid(self) or self._closed or not isValid(dialog):
                return
            accepted = result == QtWidgets.QDialog.DialogCode.Accepted
            selected_uid = str(current_uid)
            if accepted:
                res = dialog.get_result()
                selected_uid = str(res.selected_uid or current_uid)
            list_unread = (
                not self._read_job_statuses_again()
                and self._reload_job_statuses_fn is not None
            )
            opened_uid = str(current_uid)
            current_uid = self.combo_job_status.currentData() or ""
            if selected_uid == opened_uid:
                selected_uid = str(current_uid)
            was_missing = self._shows_missing_entry(self.combo_job_status)
            self._replace_combo_items(
                self.combo_job_status,
                self._job_status_items(),
            )
            added_unread = list_unread and self._has_added_entry(
                dialog.get_result().items, self.data.job_statuses
            )
            matched = self._select_combo_uid(self.combo_job_status, selected_uid)
            keeps_draft = draft_text is not None and (
                not accepted or (list_unread and not matched)
            )
            entry_gone = (
                self._shows_missing_entry(self.combo_job_status) and not was_missing
                if matched
                else self._fall_back_to_previous(
                    self.combo_job_status,
                    str(current_uid),
                    str(self.data.job_status_uid),
                    list_unread=list_unread,
                )
            )
            choice_gone = entry_gone and bool(selected_uid) and not keeps_draft
            if keeps_draft:
                self.combo_job_status.setEditText(draft_text)
            self._on_job_status_changed()
        finally:
            self._active_sub_dialog = None
            try:
                dialog.cleanup()
            finally:
                delete_later_if_valid(dialog)
        if added_unread and not told:
            show_warning(
                self,
                COVER_SHEET_DIALOG_TITLE_REFRESH_ERROR,
                COVER_SHEET_DIALOG_MESSAGE_THE_JOB_STATUSES_COULD_NOT_BE,
            )
        if choice_gone:
            self._tell_choice_gone(
                COVER_SHEET_DIALOG_MESSAGE_THE_CHOSEN_JOB_STATUS_NO_LONGER_EXISTS
            )

    def _open_job_statuses_picker(self, *_args) -> None:
        self._open_job_statuses_dialog()

    def _open_employees_dialog(self, initial_first_name: str | None = None) -> None:
        if self._reload_employees_fn and not self._read_employees_again():
            return
        current_uid = self.combo_estimator.currentData() or ""
        told = []
        draft_text = self._combo_draft_text(self.combo_estimator)
        dialog = EmployeesDialog(
            self.icon_provider,
            parent=self,
            employees=self._all_employees,
            selected_uid=str(current_uid),
            used_uids=self._used_employee_uids,
            sources=EmployeesDialogSources(
                used_uids_fn=self._employee_usage_fn,
                pay_class_usage_fn=self._pay_class_usage_fn,
                save_fn=self._told_when_not_refreshed(
                    self._save_employees_fn,
                    UI_EVENT_COORDINATOR_MESSAGE_THE_EMPLOYEE_CHANGES_WERE_SAVED_BUT,
                    told,
                ),
                save_async_fn=self._save_employees_async_fn,
                pay_classes_save_fn=self._told_when_not_refreshed(
                    self._save_pay_classes_fn,
                    UI_EVENT_COORDINATOR_MESSAGE_THE_PAYROLL_CLASS_CHANGES_WERE_SAVED,
                    told,
                ),
                pay_classes_save_async_fn=self._save_pay_classes_async_fn,
                reload_employees_fn=self._reload_employees_fn,
            ),
            pay_classes=self.data.pay_classes,
            initial_first_name=initial_first_name,
            workspace_state_model=self._workspace_state_model,
        )
        self._active_sub_dialog = dialog
        try:
            result = dialog.exec()
            if not isValid(self) or self._closed or not isValid(dialog):
                return
            accepted = result == QtWidgets.QDialog.DialogCode.Accepted
            selected_uid = str(current_uid)
            if accepted:
                res = dialog.get_result()
                selected_uid = str(res.selected_uid or current_uid)
            list_unread = (
                not self._read_employees_again()
                and self._reload_employees_fn is not None
            )
            opened_uid = str(current_uid)
            current_uid = self.combo_estimator.currentData() or ""
            if selected_uid == opened_uid:
                selected_uid = str(current_uid)
            was_missing = self._shows_missing_entry(self.combo_estimator)
            self._replace_combo_items(
                self.combo_estimator,
                self._estimator_items(),
            )
            added_unread = list_unread and self._has_added_entry(
                dialog.get_result().items, self._all_employees
            )
            matched = self._select_combo_uid(self.combo_estimator, selected_uid)
            keeps_draft = draft_text is not None and (
                not accepted or (list_unread and not matched)
            )
            entry_gone = (
                self._shows_missing_entry(self.combo_estimator) and not was_missing
                if matched
                else self._fall_back_to_previous(
                    self.combo_estimator,
                    str(current_uid),
                    str(self.data.estimator_uid),
                    list_unread=list_unread,
                )
            )
            choice_gone = entry_gone and bool(selected_uid) and not keeps_draft
            if keeps_draft:
                self.combo_estimator.setEditText(draft_text)
        finally:
            self._active_sub_dialog = None
            try:
                dialog.cleanup()
            finally:
                delete_later_if_valid(dialog)
        if (
            added_unread
            and UI_EVENT_COORDINATOR_MESSAGE_THE_EMPLOYEE_CHANGES_WERE_SAVED_BUT
            not in told
        ):
            show_warning(
                self,
                COVER_SHEET_DIALOG_TITLE_REFRESH_ERROR,
                COVER_SHEET_DIALOG_MESSAGE_THE_EMPLOYEES_COULD_NOT_BE,
            )
        if choice_gone:
            self._tell_choice_gone(
                COVER_SHEET_DIALOG_MESSAGE_THE_CHOSEN_EMPLOYEE_NO_LONGER_EXISTS
            )

    def _open_employees_picker(self, *_args) -> None:
        self._open_employees_dialog()

    def _tell_choice_gone(self, message: str) -> None:
        if not self._closed:
            show_warning(
                QtWidgets.QApplication.activeModalWidget() or self,
                COVER_SHEET_DIALOG_TITLE_COVER_SHEET,
                message,
            )

    @staticmethod
    def _has_added_entry(picked, listed) -> bool:
        listed_uids = {str(entry.uid) for entry in listed}
        return any(
            str(entry.uid) not in listed_uids and not str(entry.uid).startswith("new_")
            for entry in picked
        )

    @staticmethod
    def _select_combo_uid(combo: QtWidgets.QComboBox, uid: str) -> bool:
        index = next(
            (i for i in range(combo.count()) if str(combo.itemData(i)) == uid), -1
        )
        combo.setCurrentIndex(index)
        if index == -1:
            combo.lineEdit().clear()
        return index != -1

    def _fall_back_to_previous(
        self,
        combo: QtWidgets.QComboBox,
        previous_uid: str,
        stored_uid: str,
        *,
        list_unread: bool,
    ) -> bool:
        if self._select_combo_uid(combo, previous_uid) or (
            list_unread and not previous_uid
        ):
            return not list_unread
        self._select_combo_uid(combo, stored_uid)
        return True

    @staticmethod
    def _combo_draft_text(combo: QtWidgets.QComboBox) -> str | None:
        text = combo.currentText()
        return text if text != combo.itemText(combo.currentIndex()) else None

    def _open_bid_areas_dialog(self) -> None:
        bid_areas = []
        if self._reload_bid_areas_fn:
            try:
                bid_areas = self._reload_bid_areas_fn()
            except Exception as exc:
                show_warning(
                    self,
                    COVER_SHEET_DIALOG_TITLE_BID_AREAS_UNAVAILABLE,
                    COVER_SHEET_DIALOG_MESSAGE_THE_BID_AREAS_COULD_NOT_BE,
                    exc,
                    context="Could not reload bid areas",
                )
                return
            if bid_areas is None:
                return

        dialog = BidAreasDialog(
            self.icon_provider,
            parent=self,
            bid_areas=bid_areas,
            save_callbacks=BidAreasSaveCallbacks(
                save_fn=self._told_when_not_refreshed(
                    self._save_bid_areas_fn,
                    COVER_SHEET_DIALOG_MESSAGE_THE_BID_AREA_CHANGES_WERE_SAVED,
                    [],
                ),
                save_async_fn=self._save_bid_areas_async_fn,
            ),
            used_uids_fn=self._get_used_area_uids_fn,
            has_license=self._has_license,
            bid_ref=self._bid_ref,
            workspace_state_model=self._workspace_state_model,
        )
        self._active_sub_dialog = dialog
        saved_changes = False
        try:
            dialog.exec()
            if not isValid(self) or self._closed or not isValid(dialog):
                return
            saved_changes = dialog.has_saved_changes()
        finally:
            self._active_sub_dialog = None
            try:
                dialog.cleanup()
            finally:
                delete_later_if_valid(dialog)
        if saved_changes and self._save_bid_areas_async_fn is None and self._refresh_fn:
            refresh_result = self._refresh_fn()
            if refresh_result is False:
                show_warning(
                    self,
                    COVER_SHEET_DIALOG_TITLE_REFRESH_ERROR,
                    COVER_SHEET_DIALOG_MESSAGE_THE_BID_AREA_CHANGES_WERE_SAVED,
                )

    def _add_folder_item(self, parent, folder) -> QtWidgets.QTreeWidgetItem:
        folder_label = folder.name
        if not folder.name.strip():
            self._unnamed_folder_uids.add(folder.uid)
            folder_label = str(folder.uid)
        folder_item = QtWidgets.QTreeWidgetItem([folder_label] + [""] * 7)
        self._apply_folder_icon(folder_item)
        folder_item.setData(0, self._ITEM_ROLE, ("folder", folder.uid))
        folder_item.setFlags(folder_item.flags() | QtCore.Qt.ItemFlag.ItemIsEditable)
        self._insert_folder_item(parent, folder_item)
        self._folder_items[folder.uid] = folder_item
        for subfolder in folder.subfolders.values():
            self._add_folder_item(folder_item, subfolder)
        for page in folder.pages:
            self._add_page_item(folder_item, page)
        return folder_item

    @staticmethod
    def _apply_folder_icon(item: QtWidgets.QTreeWidgetItem) -> None:
        IconManager.apply_to_item(item, 0, IconId.FOLDER)

    def _add_page_item(self, parent, page) -> QtWidgets.QTreeWidgetItem:
        item = QtWidgets.QTreeWidgetItem(
            [page.sheet_no, page.name, "", "", "", "", "", ""]
        )
        item.setData(0, self._ITEM_ROLE, ("page", page.uid))
        item.setFlags(item.flags() | QtCore.Qt.ItemFlag.ItemIsEditable)
        if page.uid in self._pages_with_takeoffs:
            item.setIcon(1, self._draft_icon_active)
        else:
            item.setIcon(1, self._draft_icon_default)
        if parent is not None:
            parent.addChild(item)
        else:
            self.plan_tree.addTopLevelItem(item)
        self._wire_page_widgets(
            item,
            page.uid,
            (page.width, page.height),
            (page.scale_factor1, page.scale_factor2),
            page.show_mode,
            page.image_path,
            page.overlay_image_path,
            page_index=page.index,
            multi_page_count=page.multi_page_count,
        )
        return item

    def _populate_pref_scale_combo(self, scale_style: int) -> None:
        self._replace_combo_items(
            self.combo_pref_scale,
            (
                (label, (sf1, sf2))
                for sf1, sf2, label in SCALES_BY_STYLE.get(scale_style, ARCH_SCALES)
            ),
        )

    def _show_stored_pref_scale(self) -> None:
        scale = (self.data.scale_factor1, self.data.scale_factor2)
        if not self._select_pref_scale(*scale):
            self.combo_pref_scale.addItem(
                format_custom_scale(*scale) or COVER_SHEET_DIALOG_ITEM_CUSTOM, scale
            )
            self.combo_pref_scale.setCurrentIndex(self.combo_pref_scale.count() - 1)

    @staticmethod
    def _replace_combo_items(
        combo: QtWidgets.QComboBox, items: Iterable[tuple[str, object]]
    ) -> None:
        blocker = QtCore.QSignalBlocker(combo)
        combo.clear()
        for label, value in items:
            combo.addItem(label, value)
        del blocker

    def _select_pref_scale(self, sf1: float, sf2: float) -> bool:
        for i in range(self.combo_pref_scale.count()):
            val_sf1, val_sf2 = self.combo_pref_scale.itemData(i)
            if (
                abs(val_sf1 - sf1) < _PREF_SCALE_MATCH_TOLERANCE
                and abs(val_sf2 - sf2) < _PREF_SCALE_MATCH_TOLERANCE
            ):
                self.combo_pref_scale.setCurrentIndex(i)
                return True
        return False

    def _on_pref_scale_style_changed(self) -> None:
        style = self.combo_pref_scale_style.currentData() or 1
        self._populate_pref_scale_combo(style)

    def _read_pdf_page_sizes(self, path: str) -> list[PdfPageSize]:
        return list(self._read_pdf_metadata(path).page_sizes)

    def _read_pdf_metadata(self, path: str) -> PdfMetadataSnapshot:
        path = self._clean_image_path_text(path)
        cache_key = self._path_identity(path)
        return self._metadata_loader.load(path, cache_key)

    def _read_raster_dimensions(self, path: str) -> tuple[float, float] | None:
        if not self._is_existing_file_path(path):
            return None
        try:
            reader = QtGui.QImageReader(path)
            image = reader.read()
            size = image.size()
            if size.isValid() and size.width() > 0 and size.height() > 0:
                dpm_x = image.dotsPerMeterX()
                dpm_y = image.dotsPerMeterY()
                if dpm_x > 0 and dpm_y > 0:
                    return size.width() / (dpm_x * 0.0254), size.height() / (
                        dpm_y * 0.0254
                    )
                return size.width() / 96.0, size.height() / 96.0
        except (OSError, RuntimeError):
            pass
        return None

    @staticmethod
    def _clean_image_path_text(path: str) -> str:
        return (path or "").strip().strip("\"'")

    @staticmethod
    def _probe_file_path(path: str) -> PathProbeResult:
        return probe_path(CoverSheetDialog._clean_image_path_text(path))

    @staticmethod
    def _is_existing_file_path(path: str) -> bool:
        probe = CoverSheetDialog._probe_file_path(path)
        return probe.exists and probe.is_file

    def _set_path_editor_state(
        self, editor: _PathLineEdit, path: str, path_key: str
    ) -> None:
        editor.set_path(path)
        probe = self._probe_file_path(path) if path else None
        if probe is None or (probe.exists and probe.is_file):
            editor.set_path_problem(False)
            editor.setToolTip(path)
            return
        editor.set_path_problem(True)
        if probe.state is PathProbeState.INACCESSIBLE:
            editor.setToolTip(
                COVER_SHEET_DIALOG_TOOLTIP_CANNOT_BE_ACCESSED.format(
                    reason=probe.reason, path=path
                )
            )
            return
        not_found = (
            COVER_SHEET_DIALOG_TOOLTIP_IMAGE_FILE_WAS_NOT_FOUND
            if path_key == "image_path"
            else COVER_SHEET_DIALOG_TOOLTIP_OVERLAY_IMAGE_WAS_NOT_FOUND
        )
        editor.setToolTip(not_found.format(path=path))

    def _on_page_image_changed(
        self,
        uid: str,
        path_key: str,
        path: str,
        *,
        page_index: int = 1,
    ) -> None:
        path = self._clean_image_path_text(path)
        item = self._page_items.get(uid)
        if uid not in self._page_rows or item is None:
            return
        imported_files = []
        if path_key == "image_path":
            if self._is_existing_file_path(path):
                signature, page_sizes = self._page_sizes_for_image(path)
                self._set_page_index_metadata(
                    uid,
                    page_sizes,
                    page_index,
                    signature=signature,
                )
                self._add_missing_multipage_rows(item, path, page_sizes)
                imported_files.append((path, page_sizes))
            else:
                self._set_page_index_metadata(
                    uid,
                    [],
                    page_index,
                    signature=None,
                    apply_dimensions=False,
                )
        self.plan_tree.viewport().update()
        self._show_missing_pages(imported_files)

    def _show_missing_pages(
        self, file_sizes: list[tuple[str, list[PdfPageSize]]]
    ) -> None:
        files = [
            COVER_SHEET_DIALOG_LABEL_MISSING_PAGES_OF_FILE.format(
                file_name=Path(path).name,
                missing_count=len(missing),
                page_count=len(page_sizes),
                pages=_format_page_numbers(missing),
            )
            for path, page_sizes in file_sizes
            if (missing := _missing_page_numbers(page_sizes))
        ]
        if files:
            show_warning(
                self,
                COVER_SHEET_DIALOG_TITLE_PAGES_MISSING,
                COVER_SHEET_DIALOG_MESSAGE_SOME_PAGES_COULD_NOT_BE_READ.format(
                    files="\n".join(files)
                ),
            )

    def _page_sizes_for_image(
        self, path: str
    ) -> tuple[tuple[int, int] | None, list[PdfPageSize]]:
        if is_pdf_suffix(path):
            metadata = self._read_pdf_metadata(path)
            return metadata.signature, list(metadata.page_sizes)
        dimensions = self._read_raster_dimensions(path)
        return None, ([(dimensions[0], dimensions[1], "")] if dimensions else [])

    def _add_missing_multipage_rows(
        self,
        item: QtWidgets.QTreeWidgetItem,
        path: str,
        page_sizes: list[PdfPageSize],
    ) -> None:
        if len(page_sizes) <= 1:
            return
        naming = self._pdf_page_naming()
        parent_item, folder_uid, insertion_index = self._insertion_point_for_item(item)
        if insertion_index is None:
            return
        default_scale = self.combo_pref_scale.currentData() or (0.125, 12.0)
        existing_page_items = self._page_items_by_index_for_image_path(
            parent_item,
            path,
        )
        next_sheet_no = int(self._next_sheet_no())
        for page_number, page_size in enumerate(page_sizes[1:], start=2):
            existing_item = existing_page_items.get(page_number)
            if existing_item is not None:
                existing_index = (
                    parent_item.indexOfChild(existing_item)
                    if parent_item is not None
                    else self.plan_tree.indexOfTopLevelItem(existing_item)
                )
                if existing_index >= insertion_index:
                    insertion_index = existing_index + 1
                continue
            if not _is_readable(page_size):
                continue
            width, height, label = page_size
            new_uid = f"new_{self._new_page_counter}"
            self._new_page_counter += 1
            new_item = self._create_new_page_item(
                new_uid,
                folder_uid,
                f"{next_sheet_no:05d}",
                imported_page_name(path, label, page_number, len(page_sizes), naming),
                parent_item,
                insertion_index=insertion_index,
            )
            insertion_index += 1
            self._wire_page_widgets(
                new_item,
                new_uid,
                (width, height),
                (default_scale[0], default_scale[1]),
                0,
                path,
                "",
                page_index=page_number,
                pdf_page_sizes=page_sizes,
                multi_page_count=len(page_sizes),
            )
            next_sheet_no += 1

    @staticmethod
    def _path_identity(path: str) -> str:
        return os.path.normcase(os.path.normpath(path or ""))

    def _page_items_by_index_for_image_path(
        self,
        parent_item: QtWidgets.QTreeWidgetItem | None,
        image_path: str,
    ) -> dict[int, QtWidgets.QTreeWidgetItem]:
        path_identity = self._path_identity(image_path)
        items_by_index: dict[int, QtWidgets.QTreeWidgetItem] = {}
        for page_uid, row in self._page_rows.items():
            if self._path_identity(row.image_path) != path_identity:
                continue
            item = self._page_items[page_uid]
            if item.parent() is not parent_item:
                continue
            items_by_index.setdefault(row.page_index, item)
        return items_by_index

    def _on_measure_base_changed(self, inches_checked: bool) -> None:
        if inches_checked:
            self.label_increments_unit.setText(COVER_SHEET_DIALOG_LABEL_INCHES)
            self.edit_takeoff_increments.setText("1")
            for i in range(self.combo_pref_page_size.count()):
                pw, ph = self.combo_pref_page_size.itemData(i)
                if (
                    abs(pw - 42.0) < _PAGE_SIZE_MATCH_TOLERANCE
                    and abs(ph - 30.0) < _PAGE_SIZE_MATCH_TOLERANCE
                ):
                    self.combo_pref_page_size.setCurrentIndex(i)
                    break
            for i in range(self.combo_pref_scale_style.count()):
                if self.combo_pref_scale_style.itemData(i) == 1:
                    self.combo_pref_scale_style.setCurrentIndex(i)
                    break
            self._select_pref_scale(0.125, 12.0)
        else:
            self.label_increments_unit.setText(COVER_SHEET_DIALOG_LABEL_MILLIMETERS)
            self.edit_takeoff_increments.setText("10")
            for i in range(self.combo_pref_page_size.count()):
                pw, ph = self.combo_pref_page_size.itemData(i)
                if (
                    abs(pw - 1189.0) < _PAGE_SIZE_MATCH_TOLERANCE
                    and abs(ph - 841.0) < _PAGE_SIZE_MATCH_TOLERANCE
                ):
                    self.combo_pref_page_size.setCurrentIndex(i)
                    break
            for i in range(self.combo_pref_scale_style.count()):
                if self.combo_pref_scale_style.itemData(i) == _METRIC_SCALE_STYLE:
                    self.combo_pref_scale_style.setCurrentIndex(i)
                    break
            self._select_pref_scale(1.0, 100.0)

    def _next_sheet_no(self) -> str:
        nums: list[int] = []

        def _scan_tree(parent):
            for i in range(parent.childCount()):
                child = parent.child(i)
                data = child.data(0, self._ITEM_ROLE) or ()
                if data and data[0] in ("page", "new_page"):
                    with contextlib.suppress(ValueError, TypeError):
                        nums.append(int(child.text(0)))
                _scan_tree(child)

        _scan_tree(self.plan_tree.invisibleRootItem())
        return f"{max(nums) + 1:05d}" if nums else "00001"

    def _count_pages(self) -> int:
        count = 0

        def _walk(parent):
            nonlocal count
            for i in range(parent.childCount()):
                child = parent.child(i)
                d = child.data(0, self._ITEM_ROLE) or ()
                if d and d[0] in ("page", "new_page"):
                    count += 1
                _walk(child)

        _walk(self.plan_tree.invisibleRootItem())
        return count

    def _add_new_page(self) -> None:
        parent_item, folder_uid, insertion_index = self._resolve_insertion_point()
        new_uid = f"new_{self._new_page_counter}"
        self._new_page_counter += 1
        def_size = self.combo_pref_page_size.currentData() or (42.0, 30.0)
        def_scale = self.combo_pref_scale.currentData() or (0.125, 12.0)
        item = self._create_new_page_item(
            new_uid,
            folder_uid,
            self._next_sheet_no(),
            "",
            parent_item,
            insertion_index=insertion_index,
        )
        self._wire_page_widgets(
            item,
            new_uid,
            (def_size[0], def_size[1]),
            (def_scale[0], def_scale[1]),
            0,
            "",
            "",
        )
        self.plan_tree.scrollToItem(item)
        self.plan_tree.editItem(item, 1)

    def _add_new_folder(self) -> None:
        selected = self.plan_tree.selectedItems()
        parent_item = None
        parent_folder_uid = None
        if selected:
            sel = selected[0]
            data = sel.data(0, self._ITEM_ROLE) or ()
            if data and data[0] in ("folder", "new_folder"):
                parent_item = sel
                parent_folder_uid = data[1] if data[0] == "folder" else None
        local_uid = f"new_folder_{self._new_folder_counter}"
        self._new_folder_counter += 1
        folder_item = QtWidgets.QTreeWidgetItem(
            [COVER_SHEET_DIALOG_LABEL_NEW_FOLDER] + [""] * 7
        )
        self._apply_folder_icon(folder_item)
        folder_item.setData(
            0, self._ITEM_ROLE, ("new_folder", local_uid, parent_folder_uid)
        )
        folder_item.setFlags(folder_item.flags() | QtCore.Qt.ItemFlag.ItemIsEditable)
        self._insert_folder_item(parent_item, folder_item)
        self._new_folder_items[local_uid] = (folder_item, parent_folder_uid)
        self.plan_tree.scrollToItem(folder_item)
        self.plan_tree.editItem(folder_item, 0)

    def _update_action_button_states(self) -> None:
        selected = self.plan_tree.selectedItems()
        kinds = set()
        for sel in selected:
            data = sel.data(0, self._ITEM_ROLE) or ()
            if data:
                kinds.add(data[0])
        all_pages = bool(kinds) and kinds.issubset({"page", "new_page"})
        any_valid = bool(kinds & {"page", "new_page", "folder", "new_folder"})
        is_last_page = all_pages and self._count_pages() <= len(selected)
        self._duplicate_btn.setEnabled(all_pages and len(selected) == 1)
        self._delete_btn.setEnabled(any_valid and not is_last_page)

    def _delete_selected(self) -> None:
        selected = self.plan_tree.selectedItems()
        if not selected:
            return
        for item in selected:
            data = item.data(0, self._ITEM_ROLE) or ()
            if data and data[0] in ("folder", "new_folder") and item.childCount() > 0:
                show_warning(
                    self,
                    COVER_SHEET_DIALOG_TITLE_DELETE_VERIFICATION,
                    COVER_SHEET_DIALOG_MESSAGE_CANNOT_DELETE_BECAUSE_IT_IS_NOT.format(
                        folder_name=item.text(0)
                    ),
                )
                return
        items_to_delete = self._confirmed_delete_items(selected)
        for item in items_to_delete:
            data = item.data(0, self._ITEM_ROLE) or ()
            if not data:
                continue
            kind, uid = data[0], data[1]
            if kind in ("folder", "new_folder"):
                if kind == "folder":
                    self._folder_items.pop(uid, None)
                    self._deleted_folder_uids.append(uid)
                else:
                    self._new_folder_items.pop(uid, None)
            elif kind in ("page", "new_page"):
                if kind == "page":
                    self._deleted_page_uids.append(uid)
                self._page_rows.pop(uid, None)
                self._page_items.pop(uid, None)
            parent = item.parent()
            if parent:
                parent.removeChild(item)
            else:
                idx = self.plan_tree.indexOfTopLevelItem(item)
                if idx >= 0:
                    self.plan_tree.takeTopLevelItem(idx)
        if self._count_pages() == 0:
            self._add_new_page()
        self._update_action_button_states()

    def _confirmed_delete_items(
        self, selected: list[QtWidgets.QTreeWidgetItem]
    ) -> list[QtWidgets.QTreeWidgetItem]:
        items_to_delete = []
        for item in selected:
            data = item.data(0, self._ITEM_ROLE) or ()
            if not data:
                continue
            if data[0] != "page":
                items_to_delete.append(item)
                continue
            uid = str(data[1])
            if uid in self._pages_requiring_delete_confirmation:
                page_name = item.text(1) or item.text(0) or uid
                if not confirm_delete_page_with_contents(self, page_name):
                    continue
            items_to_delete.append(item)
        return items_to_delete

    def _duplicate_page(self) -> None:
        selected = self.plan_tree.selectedItems()
        if not selected:
            return
        src = selected[0]
        src_data = src.data(0, self._ITEM_ROLE) or ()
        if not src_data or src_data[0] not in ("page", "new_page"):
            return
        src_uid = src_data[1]
        parent_item, folder_uid, insertion_index = self._resolve_insertion_point()
        src_row = self._page_rows[src_uid]
        orig_name = src.text(1)
        new_uid = f"new_{self._new_page_counter}"
        self._new_page_counter += 1
        copy_name = (
            COVER_SHEET_DIALOG_LABEL_COPY_OF.format(name=orig_name) if orig_name else ""
        )
        item = self._create_new_page_item(
            new_uid,
            folder_uid,
            self._next_sheet_no(),
            copy_name,
            parent_item,
            insertion_index=insertion_index,
        )
        self._wire_page_widgets(
            item,
            new_uid,
            (src_row.width, src_row.height),
            (src_row.scale_factor1, src_row.scale_factor2),
            src_row.show_mode,
            src_row.image_path,
            src_row.overlay_path,
            page_index=src_row.page_index,
            pdf_page_sizes=(
                list(src_row.pdf_page_sizes)
                if src_row.pdf_page_sizes is not None
                else None
            ),
            multi_page_count=src_row.multi_page_count,
        )
        self.plan_tree.scrollToItem(item)
        self.plan_tree.setCurrentItem(item)

    def _import_image_pages(self) -> None:
        with self._hold_lock_notice():
            self._pick_and_import_image_pages()

    def _pick_and_import_image_pages(self) -> None:
        files, _ = QtWidgets.QFileDialog.getOpenFileNames(
            self,
            COVER_SHEET_DIALOG_TITLE_SELECT_IMAGE_FILES,
            "",
            IMAGE_FILE_FILTER,
        )
        if not files or not isValid(self):
            return
        normalized = [os.path.normpath(f) for f in files]
        total = len(normalized)
        reporter = ProgressReporter()

        def _read_all_sizes():
            results = []
            for fp in normalized:
                reporter.report(Path(fp).name)
                results.append((fp, self._read_import_page_sizes(fp)))
            return results

        label = (
            Path(normalized[0]).name
            if total == 1
            else COVER_SHEET_DIALOG_NAME_FILES.format(total=total)
        )
        progress = ProgressDialog(
            label, _read_all_sizes, parent=self, reporter=reporter
        )
        try:
            progress.exec()
            file_sizes = progress.result
            error = progress.error
        finally:
            progress.cleanup()
            delete_later_if_valid(progress)
        if error is not None:
            logger.error(
                "Cover sheet page-size read worker raised: %s", error, exc_info=error
            )
        if not isValid(self):
            return
        if not file_sizes:
            return
        self._populate_imported_pages(file_sizes)

    def _read_import_page_sizes(self, path: str) -> list[PdfPageSize]:
        if is_pdf_suffix(path):
            sizes = self._read_pdf_page_sizes(path)
        else:
            dimensions = self._read_raster_dimensions(path)
            sizes = (
                [(dimensions[0], dimensions[1], "")] if dimensions is not None else []
            )
        return sizes or [(42.0, 30.0, "")]

    def _pdf_page_naming(self) -> str:
        if self._pdf_page_naming_fn is None:
            return Config.DEFAULT_PDF_PAGE_NAMING
        return self._pdf_page_naming_fn()

    def _populate_imported_pages(
        self, file_sizes: list[tuple[str, list[PdfPageSize]]]
    ) -> None:
        parent_item, folder_uid, insertion_index = self._resolve_insertion_point()
        def_scale = self.combo_pref_scale.currentData() or (0.125, 12.0)
        last_item = None
        next_sheet_no = int(self._next_sheet_no())
        naming = self._pdf_page_naming()
        for file_path, page_sizes in file_sizes:
            num_pages = len(page_sizes)
            for page_number, page_size in enumerate(page_sizes, start=1):
                if not _is_readable(page_size):
                    continue
                pg_w, pg_h, label = page_size
                new_uid = f"new_{self._new_page_counter}"
                self._new_page_counter += 1
                page_name = imported_page_name(
                    file_path, label, page_number, num_pages, naming
                )
                item = self._create_new_page_item(
                    new_uid,
                    folder_uid,
                    f"{next_sheet_no:05d}",
                    page_name,
                    parent_item,
                    insertion_index=insertion_index,
                )
                if insertion_index is not None:
                    insertion_index += 1
                next_sheet_no += 1
                self._wire_page_widgets(
                    item,
                    new_uid,
                    (pg_w, pg_h),
                    (def_scale[0], def_scale[1]),
                    0,
                    file_path,
                    "",
                    page_index=page_number,
                    pdf_page_sizes=page_sizes,
                    multi_page_count=num_pages,
                )
                last_item = item
        if last_item is not None:
            self.plan_tree.scrollToItem(last_item)
        self._show_missing_pages(file_sizes)

    def _on_tree_items_moved(self, items: list) -> None:
        for item in items:
            data = item.data(0, self._ITEM_ROLE) or ()
            if not data:
                continue
            if data[0] in ("folder", "new_folder"):
                self._reinsert_folder_item(item)
                continue
            if data[0] not in ("page", "new_page"):
                continue
            uid = data[1]
            self._page_items[uid] = item
            self._wire_path_widgets(item, uid)
            self._refresh_page_row(uid)

    def _on_item_double_clicked(
        self, item: QtWidgets.QTreeWidgetItem, column: int
    ) -> None:
        if self._locked:
            return
        data = item.data(0, self._ITEM_ROLE)
        if not data:
            return
        if data[0] in ("page", "new_page") and column == 1:
            self.plan_tree.editItem(item, 1)
        elif data[0] in ("folder", "new_folder") and column == 0:
            self.plan_tree.editItem(item, 0)

    def _on_plan_item_changed(
        self, item: QtWidgets.QTreeWidgetItem, column: int
    ) -> None:
        if column != 0:
            return
        data = item.data(0, self._ITEM_ROLE) or ()
        if data and data[0] in ("folder", "new_folder"):
            self._reinsert_folder_item(item)

    @staticmethod
    def _folder_sort_key(item: QtWidgets.QTreeWidgetItem) -> tuple[str, str]:
        data = item.data(0, CoverSheetDialog._ITEM_ROLE) or ()
        uid = str(data[1]) if len(data) > 1 else ""
        return ((item.text(0) or "").casefold(), uid)

    def _folder_insert_index(
        self,
        parent_item: QtWidgets.QTreeWidgetItem | None,
        folder_item: QtWidgets.QTreeWidgetItem,
    ) -> int:
        target_key = self._folder_sort_key(folder_item)
        if parent_item is not None:
            count = parent_item.childCount()
            get_item = parent_item.child
        else:
            count = self.plan_tree.topLevelItemCount()
            get_item = self.plan_tree.topLevelItem
        insert_index = 0
        for index in range(count):
            sibling = get_item(index)
            if sibling is folder_item:
                continue
            data = sibling.data(0, self._ITEM_ROLE) or ()
            if not data or data[0] not in ("folder", "new_folder"):
                return insert_index
            if self._folder_sort_key(sibling) > target_key:
                return insert_index
            insert_index += 1
        return insert_index

    def _insert_folder_item(
        self,
        parent_item: QtWidgets.QTreeWidgetItem | None,
        folder_item: QtWidgets.QTreeWidgetItem,
    ) -> None:
        insert_index = self._folder_insert_index(parent_item, folder_item)
        if parent_item is not None:
            parent_item.insertChild(insert_index, folder_item)
            parent_item.setExpanded(True)
        else:
            self.plan_tree.insertTopLevelItem(insert_index, folder_item)

    def _reinsert_folder_item(self, item: QtWidgets.QTreeWidgetItem) -> None:
        parent_item = item.parent()
        old_index = (
            parent_item.indexOfChild(item)
            if parent_item is not None
            else self.plan_tree.indexOfTopLevelItem(item)
        )
        if old_index < 0:
            return
        new_index = self._folder_insert_index(parent_item, item)
        if old_index == new_index:
            return
        blocker = QtCore.QSignalBlocker(self.plan_tree)
        try:
            if parent_item is not None:
                parent_item.takeChild(old_index)
                parent_item.insertChild(new_index, item)
                parent_item.setExpanded(True)
            else:
                self.plan_tree.takeTopLevelItem(old_index)
                self.plan_tree.insertTopLevelItem(new_index, item)
            self.plan_tree.setCurrentItem(item)
        finally:
            del blocker

    def _make_file_picker(
        self, page_uid: str, path_key: str, initial_path: str
    ) -> QtWidgets.QWidget:
        container = QtWidgets.QWidget()
        layout = QtWidgets.QHBoxLayout(container)
        layout.setContentsMargins(*INLINE_MARGINS)
        layout.setSpacing(COMPACT_SPACING)
        editor = _PathLineEdit()
        editor.setMinimumWidth(40)
        editor.setClearButtonEnabled(False)
        btn = QtWidgets.QPushButton("...")
        apply_no_highlight_button_policy(btn)
        btn.setFixedWidth(24)
        clear_btn = QtWidgets.QPushButton()
        IconManager.apply(clear_btn, IconId.DELETE)
        clear_btn.setIconSize(QtCore.QSize(14, 14))
        clear_btn.setFixedWidth(20)
        layout.addWidget(editor, 1)
        layout.addWidget(btn)
        layout.addWidget(clear_btn)
        self._set_path_editor_state(editor, initial_path or "", path_key)

        def _set_path(path: str) -> None:
            path = self._clean_image_path_text(path)
            row = self._page_rows[page_uid]
            current_path = (
                row.image_path if path_key == "image_path" else row.overlay_path
            )
            same_path = self._path_identity(current_path) == self._path_identity(path)
            page_index = row.page_index if same_path else 1
            if path_key == "image_path":
                if same_path:
                    row.image_path = path
                else:
                    row.replace_image_path(path)
            else:
                row.replace_overlay_path(path)
                self._refresh_page_row(page_uid)
            self._set_path_editor_state(editor, path, path_key)
            self._on_page_image_changed(
                page_uid,
                path_key,
                path,
                page_index=page_index,
            )

        def _browse() -> None:
            row = self._page_rows[page_uid]
            current = row.image_path if path_key == "image_path" else row.overlay_path
            with self._hold_lock_notice():
                path, _ = QtWidgets.QFileDialog.getOpenFileName(
                    self,
                    COVER_SHEET_DIALOG_TITLE_SELECT_IMAGE,
                    current,
                    IMAGE_FILE_FILTER,
                )
            if not isValid(self):
                return
            if path:
                _set_path(path)

        def _clear() -> None:
            _set_path("")

        editor.pathCommitted.connect(_set_path)
        btn.clicked.connect(_browse)
        clear_btn.clicked.connect(_clear)
        return container

    def _make_icon_btn(self, icon_id: IconId, tooltip: str) -> QtWidgets.QPushButton:
        btn = QtWidgets.QPushButton()
        IconManager.apply(btn, icon_id)
        btn.setIconSize(QtCore.QSize(*DEFAULT_ICON_SIZE))
        btn.setFixedSize(28, 28)
        btn.setToolTip(tooltip)
        return btn

    def _resolve_insertion_point(
        self,
    ) -> tuple[
        QtWidgets.QTreeWidgetItem | None,
        str | None,
        int | None,
    ]:
        selected = self.plan_tree.selectedItems()
        if not selected:
            return None, None, None
        current = self.plan_tree.currentItem()
        if current is not None and current.isSelected():
            return self._insertion_point_for_item(current)
        if len(selected) == 1:
            return self._insertion_point_for_item(selected[0])
        return None, None, None

    def _insertion_point_for_item(
        self,
        item: QtWidgets.QTreeWidgetItem,
    ) -> tuple[
        QtWidgets.QTreeWidgetItem | None,
        str | None,
        int | None,
    ]:
        if item.treeWidget() is not self.plan_tree:
            return None, None, None
        data = item.data(0, self._ITEM_ROLE) or ()
        if data and data[0] in ("folder", "new_folder"):
            folder_uid = data[1] if data[0] == "folder" else None
            return item, folder_uid, None
        if data and data[0] in ("page", "new_page"):
            parent_item = item.parent()
            if parent_item:
                pdata = parent_item.data(0, self._ITEM_ROLE) or ()
                if pdata and pdata[0] in ("folder", "new_folder"):
                    folder_uid = pdata[1] if pdata[0] == "folder" else None
                    index = parent_item.indexOfChild(item)
                    if index < 0:
                        return None, None, None
                    return (
                        parent_item,
                        folder_uid,
                        index + 1,
                    )
            else:
                index = self.plan_tree.indexOfTopLevelItem(item)
                if index >= 0:
                    return None, None, index + 1
        return None, None, None

    def _create_new_page_item(
        self,
        uid: str,
        folder_uid: str | None,
        sheet_no: str,
        name: str,
        parent_item: QtWidgets.QTreeWidgetItem | None,
        *,
        insertion_index: int | None = None,
    ) -> QtWidgets.QTreeWidgetItem:
        item = QtWidgets.QTreeWidgetItem([sheet_no, name, "", "", "", "", "", ""])
        item.setData(0, self._ITEM_ROLE, ("new_page", uid, folder_uid))
        item.setFlags(item.flags() | QtCore.Qt.ItemFlag.ItemIsEditable)
        item.setIcon(1, self._draft_icon_default)
        if parent_item is not None:
            if insertion_index is None:
                parent_item.addChild(item)
            else:
                parent_item.insertChild(insertion_index, item)
            parent_item.setExpanded(True)
        elif insertion_index is not None:
            self.plan_tree.insertTopLevelItem(insertion_index, item)
        else:
            self.plan_tree.addTopLevelItem(item)
        return item

    def _wire_page_widgets(
        self,
        item: QtWidgets.QTreeWidgetItem,
        uid: str,
        size: tuple[float, float],
        scale: tuple[float, float],
        show_mode: int,
        image_path: str,
        overlay_path: str,
        *,
        page_index: int = 1,
        pdf_page_sizes: list[PdfPageSize] | None = None,
        multi_page_count: int = 0,
    ) -> None:
        page_sizes = tuple(pdf_page_sizes) if pdf_page_sizes is not None else None
        size_w, size_h = size
        sf1, sf2 = scale
        row = CoverSheetPageRow(
            width=size_w,
            height=size_h,
            scale_factor1=sf1,
            scale_factor2=sf2,
            show_mode=show_mode,
            image_path=image_path,
            overlay_path=overlay_path,
            page_index=max(1, int(page_index)),
            multi_page_count=max(0, int(multi_page_count)),
            pdf_page_sizes=page_sizes,
        )
        self._page_rows[uid] = row
        self._page_items[uid] = item
        self._wire_path_widgets(item, uid)
        self._refresh_page_row(uid)

    def _wire_path_widgets(
        self,
        item: QtWidgets.QTreeWidgetItem,
        uid: str,
    ) -> None:
        row = self._page_rows[uid]
        self.plan_tree.setItemWidget(
            item,
            4,
            self._make_file_picker(uid, "image_path", row.image_path),
        )
        self.plan_tree.setItemWidget(
            item,
            5,
            self._make_file_picker(uid, "overlay_path", row.overlay_path),
        )

    def _set_page_index_metadata(
        self,
        uid: str,
        page_sizes: list[PdfPageSize],
        page_index: int,
        *,
        signature: tuple[int, int] | None,
        apply_dimensions: bool = True,
    ) -> None:
        row = self._page_rows[uid]
        row.page_index = max(1, int(page_index))
        row.apply_pdf_metadata(signature, tuple(page_sizes))
        if apply_dimensions and 1 <= row.page_index <= len(page_sizes):
            page_size = page_sizes[row.page_index - 1]
            if _is_readable(page_size):
                row.width, row.height, _label = page_size
        self._refresh_page_row(uid)

    @QtCore.Slot(object)
    def _on_pdf_metadata_result(self, result: PdfMetadataResult) -> None:
        request = result.request
        if self._closed or request.dialog_generation != self._dialog_generation:
            return
        row = self._page_rows.get(request.page_uid)
        if (
            row is None
            or row.revision != request.row_revision
            or row.pending_metadata_request
            != (request.request_id, request.file_signature)
            or self._path_identity(row.image_path) != request.path_identity
        ):
            return
        row.pending_metadata_request = None
        if result.error is not None:
            logger.warning(
                "Failed to read PDF page metadata for %s: %s",
                request.path,
                result.error,
            )
            return
        if result.signature != request.file_signature:
            return
        try:
            current_signature = self._metadata_loader.file_signature(row.image_path)
        except OSError:
            return
        if current_signature != request.file_signature:
            return
        row.apply_pdf_metadata(
            result.signature,
            result.page_sizes,
        )
        self._refresh_page_row(request.page_uid)
        item = self._page_items.get(request.page_uid)
        current = self.plan_tree.currentIndex()
        if (
            item is not None
            and current.isValid()
            and current.column() == self._INDEX_COLUMN
            and self._page_uid_from_index(current) == request.page_uid
            and self._can_edit_page_column(request.page_uid, self._INDEX_COLUMN)
        ):
            self.plan_tree.editItem(item, self._INDEX_COLUMN)

    def _refresh_page_row(self, uid: str) -> None:
        row = self._page_rows[uid]
        item = self._page_items[uid]
        page_size = self._matching_page_size(row)
        size_label = (
            self._page_size_label(*page_size)
            if page_size is not None
            else self._page_size_label(
                COVER_SHEET_DIALOG_ITEM_CUSTOM,
                row.width,
                row.height,
                precision=1,
            )
        )
        item.setText(self._PAGE_SIZE_COLUMN, size_label)
        item.setText(self._SCALE_COLUMN, self._scale_label(row))
        item.setText(self._INDEX_COLUMN, str(row.page_index))
        item.setText(
            self._SHOW_COLUMN,
            SHOW_LABELS.get(row.show_mode, SHOW_LABELS[min(SHOW_LABELS)]),
        )

    @staticmethod
    def _parse_bid_date(
        bid_date_str: str,
    ) -> tuple[QDate | None, tuple[int, ...]]:
        try:
            parts = bid_date_str.split()
            if len(parts) == _BID_DATE_PART_COUNT:
                year, month, day = int(parts[0]), int(parts[1]), int(parts[2])
                bid_time = tuple(int(part) for part in parts[3:])
                dt.time(*bid_time)
                if year >= _MIN_VALID_BID_YEAR and month >= 1 and day >= 1:
                    qdate = QDate(year, month, day)
                    if qdate.isValid():
                        return qdate, bid_time
        except (ValueError, IndexError):
            pass
        return None, _DEFAULT_BID_TIME

    def _line_edit_texts(self) -> dict[str, str]:
        return {
            "job_name": self.edit_project_name.text(),
            "bid_no": self.edit_bid_no.text(),
            "job_id": self.edit_job_id.text(),
        }

    def get_changes(self) -> dict:
        values = self.get_updates()
        opened = self._opened_values
        changes = _changed_values(values, opened, _BID_VALUE_GROUPS)
        changes.update(
            {
                key: values[key]
                for key, text in self._line_edit_texts().items()
                if text != self._opened_texts[key]
            }
        )
        lists = {
            "pages": self._changed_pages(values["pages"]),
            "folders": self._changed_folders(values["folders"]),
            **{
                key: values[key]
                for key in ("new_folders", "deleted_page_uids", "deleted_folder_uids")
            },
        }
        changes.update({key: rows for key, rows in lists.items() if rows})
        return changes

    def _changed_pages(self, pages: list[dict]) -> list[dict]:
        opened = {page["uid"]: page for page in self._opened_values["pages"]}
        reordered = [page["uid"] for page in pages] != [
            uid for uid in opened if uid not in self._deleted_page_uids
        ]
        rows = []
        for page in pages:
            uid = page["uid"]
            if uid is None:
                rows.append(page)
                continue
            changed = _changed_values(page, opened[uid], _PAGE_VALUE_GROUPS)
            if reordered:
                changed["sequence"] = page["sequence"]
            if changed:
                rows.append({"uid": uid, **changed})
        return rows

    def _changed_folders(self, folders: list[dict]) -> list[dict]:
        opened = {folder["uid"]: folder for folder in self._opened_values["folders"]}
        rows = []
        for folder in folders:
            changed = _changed_values(
                folder, opened[folder["uid"]], _FOLDER_VALUE_GROUPS
            )
            if changed:
                rows.append({"uid": folder["uid"], **changed})
        return rows

    def get_updates(self) -> dict:
        js_uid = resolve_editable_combo_uid(self.combo_job_status)
        est_uid = resolve_editable_combo_uid(self.combo_estimator)
        qdate = self.date_edit.date()
        time_data = self.combo_time.currentData()
        bid_date: dt.datetime | None = None
        if qdate.isValid() and qdate.year() >= _MIN_VALID_BID_YEAR:
            bid_date = dt.datetime(
                qdate.year(),
                qdate.month(),
                qdate.day(),
                *(time_data or _DEFAULT_BID_TIME),
            )
        if self._create_mode:
            bid_no = None
        else:
            try:
                bid_no_text = self.edit_bid_no.text().strip()
                bid_no = int(bid_no_text) if bid_no_text else None
            except ValueError:
                bid_no = None

        def _tree_folder_uid(tree_item):
            if tree_item is None:
                return None
            parent = tree_item.parent()
            if parent is None:
                return None
            pdata = parent.data(0, self._ITEM_ROLE) or ()
            if pdata and pdata[0] in ("folder", "new_folder"):
                return pdata[1]
            return None

        def _walk_pages(root_item):
            for i in range(root_item.childCount()):
                child = root_item.child(i)
                data = child.data(0, self._ITEM_ROLE) or ()
                if data and data[0] in ("page", "new_page"):
                    yield child, data[1]
                elif data and data[0] in ("folder", "new_folder"):
                    yield from _walk_pages(child)

        pages = []
        for seq, (item, page_uid) in enumerate(
            _walk_pages(self.plan_tree.invisibleRootItem()), start=1
        ):
            row = self._page_rows[page_uid]
            role_data = item.data(0, self._ITEM_ROLE) if item else None
            is_new = role_data and role_data[0] == "new_page"
            pages.append(
                {
                    "uid": None if is_new else page_uid,
                    "folder_uid": _tree_folder_uid(item),
                    "sequence": seq,
                    "sheet_no": item.text(0) if item else "",
                    "name": item.text(1) if item else "",
                    "width": row.width,
                    "height": row.height,
                    "scale_factor1": row.scale_factor1,
                    "scale_factor2": row.scale_factor2,
                    "show_mode": row.show_mode,
                    "index": row.page_index,
                    "multi_page_count": row.multi_page_count,
                    "image_path": row.image_path,
                    "overlay_path": row.overlay_path,
                }
            )
        folders = [
            {
                "uid": uid,
                "name": self._stored_folder_name(uid, item),
                "parent_uid": _tree_folder_uid(item),
            }
            for uid, item in self._folder_items.items()
        ]
        new_folders = [
            {
                "local_uid": local_uid,
                "name": item.text(0),
                "parent_uid": _tree_folder_uid(item),
            }
            for local_uid, (item, _stored_parent) in self._new_folder_items.items()
        ]
        pref_size_data = self.combo_pref_page_size.currentData() or (42.0, 30.0)
        pref_scale_data = self.combo_pref_scale.currentData() or (0.25, 12.0)
        pref_scale_style = self.combo_pref_scale_style.currentData() or 1
        measure_base = 1 if self.radio_mm.isChecked() else 0
        return {
            "job_status_uid": (
                int(js_uid) if js_uid and not str(js_uid).startswith("new_") else None
            ),
            "job_name": self.edit_project_name.text().strip(),
            "estimator_uid": (
                int(est_uid)
                if est_uid and not str(est_uid).startswith("new_")
                else None
            ),
            "notes": self.edit_notes.toPlainText(),
            "bid_date": bid_date,
            "bid_no": bid_no,
            "job_id": self.edit_job_id.text().strip(),
            "measure_base": measure_base,
            "takeoff_increments": self._takeoff_increment(),
            "scale_style": pref_scale_style,
            "scale_factor1": pref_scale_data[0],
            "scale_factor2": pref_scale_data[1],
            "page_width": pref_size_data[0],
            "page_height": pref_size_data[1],
            "pages": pages,
            "folders": folders,
            "new_folders": new_folders,
            "deleted_page_uids": list(self._deleted_page_uids),
            "deleted_folder_uids": list(self._deleted_folder_uids),
            "job_statuses": [
                {
                    "uid": js.uid,
                    "name": js.name,
                    "locked": js.locked,
                    "sequence": js.sequence,
                }
                for js in self.data.job_statuses
            ],
        }

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QtCore.QEvent.Type.PaletteChange:
            for editor in self.findChildren(_PathLineEdit):
                editor.apply_path_problem_color()

    def showEvent(self, event: QtWidgets.QApplication.event) -> None:
        super().showEvent(event)
        self._window_state.apply_show_state()
