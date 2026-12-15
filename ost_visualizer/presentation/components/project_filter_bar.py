from __future__ import annotations

import itertools
from typing import TYPE_CHECKING

from PySide6 import QtCore, QtWidgets

from ..config import COMPACT_SPACING, NO_MARGINS
from ..managers.icon_manager import IconId, IconManager
from ..managers.shortcut_registry import KEY_CLEAR_FILTER_BOX
from ..texts import (
    PROJECT_FILTER_BAR_LABEL_ALL_ESTIMATORS,
    PROJECT_FILTER_BAR_LABEL_ALL_JOB_STATUSES,
    PROJECT_FILTER_BAR_LABEL_CLEAR_JOB_NO,
    PROJECT_FILTER_BAR_LABEL_CLEAR_PROJECT_NAME,
    PROJECT_FILTER_BAR_LABEL_ESTIMATOR,
    PROJECT_FILTER_BAR_LABEL_JOB_NO,
    PROJECT_FILTER_BAR_LABEL_JOB_STATUS,
    PROJECT_FILTER_BAR_LABEL_PROJECT_NAME,
    PROJECT_FILTER_BAR_TOOLTIP_CLEAR,
    PROJECT_FILTER_BAR_TOOLTIP_ESTIMATOR,
    PROJECT_FILTER_BAR_TOOLTIP_JOB_NO,
    PROJECT_FILTER_BAR_TOOLTIP_JOB_STATUS,
    PROJECT_FILTER_BAR_TOOLTIP_PROJECT_NAME,
)
from .project_filter import ProjectFilter, distinct_choices

if TYPE_CHECKING:
    from collections.abc import Iterable

_EDIT_WIDTH = 120
_COMBO_WIDTH = 150


class ProjectFilterBar(QtWidgets.QWidget):
    DEBOUNCE_MS = 200
    filter_changed = QtCore.Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._debounce = QtCore.QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(self.DEBOUNCE_MS)
        self._debounce.timeout.connect(self.filter_changed)
        layout = QtWidgets.QGridLayout(self)
        layout.setContentsMargins(*NO_MARGINS)
        layout.setHorizontalSpacing(COMPACT_SPACING * 3)
        layout.setVerticalSpacing(COMPACT_SPACING)
        self.name_edit, self.name_clear_button = self._add_text_filter(
            layout,
            0,
            PROJECT_FILTER_BAR_LABEL_PROJECT_NAME,
            PROJECT_FILTER_BAR_TOOLTIP_PROJECT_NAME,
            PROJECT_FILTER_BAR_LABEL_CLEAR_PROJECT_NAME,
        )
        self.estimator_combo = self._add_combo_filter(
            layout,
            1,
            PROJECT_FILTER_BAR_LABEL_ESTIMATOR,
            PROJECT_FILTER_BAR_TOOLTIP_ESTIMATOR,
            PROJECT_FILTER_BAR_LABEL_ALL_ESTIMATORS,
        )
        self.job_no_edit, self.job_no_clear_button = self._add_text_filter(
            layout,
            2,
            PROJECT_FILTER_BAR_LABEL_JOB_NO,
            PROJECT_FILTER_BAR_TOOLTIP_JOB_NO,
            PROJECT_FILTER_BAR_LABEL_CLEAR_JOB_NO,
        )
        self.status_combo = self._add_combo_filter(
            layout,
            3,
            PROJECT_FILTER_BAR_LABEL_JOB_STATUS,
            PROJECT_FILTER_BAR_TOOLTIP_JOB_STATUS,
            PROJECT_FILTER_BAR_LABEL_ALL_JOB_STATUSES,
        )
        layout.setColumnStretch(4, 1)
        order = self.tab_order()
        for first, second in itertools.pairwise(order):
            QtWidgets.QWidget.setTabOrder(first, second)

    def _add_text_filter(self, layout, column, label_text, tooltip, clear_name):
        edit = QtWidgets.QLineEdit(self)
        edit.setMinimumWidth(_EDIT_WIDTH)
        edit.setToolTip(tooltip)
        edit.setAccessibleName(label_text)
        edit.installEventFilter(self)
        edit.textChanged.connect(self._debounce.start)
        clear = QtWidgets.QToolButton(self)
        IconManager.apply(clear, IconId.CLOSE)
        clear.setAutoRaise(True)
        clear.setToolTip(PROJECT_FILTER_BAR_TOOLTIP_CLEAR)
        clear.setAccessibleName(clear_name)
        clear.clicked.connect(lambda _checked=False, box=edit: self._clear_box(box))
        row = QtWidgets.QHBoxLayout()
        row.setContentsMargins(*NO_MARGINS)
        row.setSpacing(COMPACT_SPACING)
        row.addWidget(edit)
        row.addWidget(clear)
        layout.addWidget(self._label(label_text, edit), 0, column)
        layout.addLayout(row, 1, column)
        return edit, clear

    def _add_combo_filter(self, layout, column, label_text, tooltip, all_text):
        combo = QtWidgets.QComboBox(self)
        combo.setMinimumWidth(_COMBO_WIDTH)
        combo.setToolTip(tooltip)
        combo.setAccessibleName(label_text)
        combo.addItem(all_text, None)
        combo.currentIndexChanged.connect(self._on_combo_changed)
        layout.addWidget(self._label(label_text, combo), 0, column)
        layout.addWidget(combo, 1, column)
        return combo

    def _label(self, text: str, buddy: QtWidgets.QWidget) -> QtWidgets.QLabel:
        label = QtWidgets.QLabel(text, self)
        font = label.font()
        font.setBold(True)
        label.setFont(font)
        label.setBuddy(buddy)
        return label

    def tab_order(self) -> list[QtWidgets.QWidget]:
        return [
            self.name_edit,
            self.name_clear_button,
            self.estimator_combo,
            self.job_no_edit,
            self.job_no_clear_button,
            self.status_combo,
        ]

    def eventFilter(self, obj, event) -> bool:
        if (
            event.type() == QtCore.QEvent.Type.KeyPress
            and obj in (self.name_edit, self.job_no_edit)
            and event.key() == KEY_CLEAR_FILTER_BOX
            and obj.text()
        ):
            self._clear_box(obj, refocus=False)
            return True
        return super().eventFilter(obj, event)

    def _clear_box(self, box: QtWidgets.QLineEdit, refocus: bool = True) -> None:
        box.clear()
        if refocus:
            box.setFocus(QtCore.Qt.FocusReason.OtherFocusReason)
        self._emit_now()

    def _on_combo_changed(self, _index: int) -> None:
        if not self.signalsBlocked():
            self._emit_now()

    def _emit_now(self) -> None:
        self._debounce.stop()
        self.filter_changed.emit()

    def focus_name(self) -> None:
        self.name_edit.setFocus(QtCore.Qt.FocusReason.ShortcutFocusReason)
        self.name_edit.selectAll()

    def current_filter(self) -> ProjectFilter:
        return ProjectFilter(
            name=self.name_edit.text(),
            job_no=self.job_no_edit.text(),
            estimator=self.estimator_combo.currentData(),
            status=self.status_combo.currentData(),
        )

    def set_choices(self, estimators: Iterable[str], statuses: Iterable[str]) -> None:
        # The values present in the loaded projects; a chosen value that is no
        # longer present falls back to "(All ...)". Reports nothing: the caller
        # applies the filter after a refresh.
        blocked = self.blockSignals(True)
        try:
            self._fill(self.estimator_combo, distinct_choices(estimators))
            self._fill(self.status_combo, distinct_choices(statuses))
        finally:
            self.blockSignals(blocked)

    @staticmethod
    def _fill(combo: QtWidgets.QComboBox, values: list[str]) -> None:
        current: str | None = combo.currentData()
        all_text = combo.itemText(0)
        combo.blockSignals(True)
        try:
            combo.clear()
            combo.addItem(all_text, None)
            for value in values:
                combo.addItem(value, value)
            index = combo.findData(current) if current is not None else 0
            combo.setCurrentIndex(max(index, 0))
        finally:
            combo.blockSignals(False)

    def clear(self) -> None:
        blocked = self.blockSignals(True)
        try:
            self.name_edit.clear()
            self.job_no_edit.clear()
            self.estimator_combo.setCurrentIndex(0)
            self.status_combo.setCurrentIndex(0)
        finally:
            self.blockSignals(blocked)
        self._emit_now()
