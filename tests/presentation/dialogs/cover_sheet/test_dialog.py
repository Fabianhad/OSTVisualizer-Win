import dataclasses
import datetime as dt
import importlib
import json
import logging
import os
import struct
import sys
import tempfile
import threading
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar
from unittest import mock
from unittest.mock import Mock, patch

import shiboken6
from PySide6 import QtCore, QtGui, QtTest, QtWidgets
from shiboken6 import delete

from ost_visualizer.application.dtos.collaboration_dtos import ProjectWritePayload
from ost_visualizer.application.dtos.write_reload_result import WriteReloadResult
from ost_visualizer.application.events.app_events import AppEvents
from ost_visualizer.domain.entities.cover_sheet import (
    CoverSheetData,
    CoverSheetFolder,
    CoverSheetPage,
    JobStatus,
)
from ost_visualizer.domain.entities.employee import Employee, PayClass
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.domain.entities.workspace_state import (
    HeaderLayoutState,
    WorkspaceState,
)
from ost_visualizer.infrastructure.events.event_bus import EventBus
from ost_visualizer.presentation.components.progress_dialog import ProgressDialog
from ost_visualizer.presentation.dialogs.areas_dialog import BidAreasDialog
from ost_visualizer.presentation.dialogs.cover_sheet.components import (
    PREF_PAGE_SIZES,
    TIME_OPTIONS,
)
from ost_visualizer.presentation.dialogs.cover_sheet.context import CoverSheetContext
from ost_visualizer.presentation.dialogs.cover_sheet.dialog import (
    CoverSheetDialog,
    CoverSheetDialogSources,
)
from ost_visualizer.presentation.dialogs.cover_sheet.pdf_metadata_loader import (
    PdfMetadataSnapshot,
)
from ost_visualizer.presentation.dialogs.employee_detail_dialog import (
    EmployeeDetailDialog,
)
from ost_visualizer.presentation.dialogs.employees_dialog import EmployeesDialog
from ost_visualizer.presentation.dialogs.job_statuses_dialog import JobStatusesDialog
from ost_visualizer.presentation.dtos.picker_dialog_result_dto import PickerDialogResult
from ost_visualizer.presentation.managers.icon_manager import IconId, IconManager
from ost_visualizer.presentation.texts import (
    COVER_SHEET_DIALOG_CHOICE_CIVIL,
    COVER_SHEET_DIALOG_CHOICE_METRIC,
    COVER_SHEET_DIALOG_LABEL_COPY_OF,
    COVER_SHEET_DIALOG_LABEL_INCHES,
    COVER_SHEET_DIALOG_LABEL_MILLIMETERS,
    COVER_SHEET_DIALOG_LABEL_NEW_FOLDER,
    COVER_SHEET_DIALOG_MESSAGE_CANNOT_DELETE_BECAUSE_IT_IS_NOT,
    COVER_SHEET_DIALOG_MESSAGE_THE_BID_NUMBER_MUST_BE,
    COVER_SHEET_DIALOG_MESSAGE_THE_CHOSEN_EMPLOYEE_NO_LONGER_EXISTS,
    COVER_SHEET_DIALOG_MESSAGE_THE_CHOSEN_JOB_STATUS_NO_LONGER_EXISTS,
    COVER_SHEET_DIALOG_MESSAGE_THE_EMPLOYEES_COULD_NOT_BE,
    COVER_SHEET_DIALOG_MESSAGE_THE_JOB_STATUSES_COULD_NOT_BE,
    COVER_SHEET_DIALOG_MESSAGE_THE_TAKEOFF_INCREMENT_MUST_BE,
    COVER_SHEET_DIALOG_TITLE_BID_AREAS_UNAVAILABLE,
    COVER_SHEET_DIALOG_TITLE_COVER_SHEET,
    COVER_SHEET_DIALOG_TITLE_DELETE_VERIFICATION,
    COVER_SHEET_DIALOG_TITLE_REFRESH_ERROR,
    UI_EVENT_COORDINATOR_MESSAGE_THE_EMPLOYEE_CHANGES_WERE_SAVED_BUT,
    UI_EVENT_COORDINATOR_MESSAGE_THE_JOB_STATUS_CHANGES_WERE_SAVED,
    UTILS_DIALOG_BUTTON_NEW,
)
from ost_visualizer.presentation.utils.image_show_mode import SHOW_LABELS
from ost_visualizer.presentation.utils.scales import ALL_SCALES, SCALES_BY_STYLE
from ost_visualizer.presentation.utils.theme import get_app_error_text_color
from tests.helpers.call_recorder import bound_call_options
from tests.helpers.raised import Raised
from tests.helpers.workspace_state import (
    make_workspace_state_model,
)
from tests.presentation.dialogs.cover_sheet.path_support import (
    CoverSheetDialog as _path_support_CoverSheetDialog,
    _app as _path_support__app,
    _child_labels as _path_support__child_labels,
    _combo_editor as _path_support__combo_editor,
    _cover_sheet_data as _path_support__cover_sheet_data,
    _cover_sheet_data_with_pages as _path_support__cover_sheet_data_with_pages,
    _FakeIconProvider as _path_support__FakeIconProvider,
    _FakeMouseEvent as _path_support__FakeMouseEvent,
    _FakeWorkspaceStateModel as _path_support__FakeWorkspaceStateModel,
    _first_page_update as _path_support__first_page_update,
    _index_combo as _path_support__index_combo,
    _ManualRunnablePool as _path_support__ManualRunnablePool,
    _path_buttons as _path_support__path_buttons,
    _path_editor as _path_support__path_editor,
    _select_combo as _path_support__select_combo,
    _top_level_labels as _path_support__top_level_labels,
)

_SRGB_LINEAR_THRESHOLD = 0.03928


os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _database_unavailable() -> RuntimeError:
    return RuntimeError("database unavailable")


def _pool_is_shutting_down() -> RuntimeError:
    return RuntimeError("pool is shutting down")


def _invalid_pdf() -> ValueError:
    return ValueError("invalid PDF")


class _DialogCoverSheetPathFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _path_support__app()

    def setUp(self):
        warning = patch.object(QtWidgets.QMessageBox, "warning")
        unexpected = warning.start()
        self.addCleanup(warning.stop)
        self.addCleanup(unexpected.assert_not_called)
        failed_slot = patch.object(sys, "excepthook")
        unhandled = failed_slot.start()
        self.addCleanup(failed_slot.stop)
        self.addCleanup(unhandled.assert_not_called)

    def tearDown(self):
        self.app.processEvents()


class DialogCoverSheetPathTests(_DialogCoverSheetPathFixture):
    """CoverSheetDialog: lifecycle and combined contracts."""

    def test_cover_sheet_plan_header_uses_default_layout_without_saved_state(self):
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(), None, _path_support__cover_sheet_data()
        )
        try:
            header = dialog.plan_tree.header()
            self.assertEqual(header.sectionSize(0), 140)
            self.assertEqual(header.sectionSize(2), 120)
            self.assertEqual(header.sectionSize(6), 45)
            self.assertEqual(header.visualIndex(0), 0)
        finally:
            dialog.deleteLater()

    def test_cover_sheet_pdf_index_combo_lists_every_page_and_preserves_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = str(Path(tmp) / "indexed.pdf")
            Path(pdf_path).write_bytes(b"%PDF-1.4\n")
            page_sizes = [
                (24.0, 36.0, "11 TRAFFIC CONTROL DETAILS"),
                (30.0, 42.0, "Floor Plan"),
                (36.0, 48.0, ""),
            ]
            data = _path_support__cover_sheet_data(image_path=pdf_path, page_index=2)
            data.pages_without_folder[0].width = 30.0
            data.pages_without_folder[0].height = 42.0
            dialog = _path_support_CoverSheetDialog(
                _path_support__FakeIconProvider(),
                None,
                data,
                sources=CoverSheetDialogSources(
                    pdf_page_sizes_fn=lambda _path: page_sizes
                ),
            )
            try:
                item = dialog.plan_tree.topLevelItem(0)
                combo = _path_support__index_combo(dialog, item)
                self.assertIsInstance(combo, QtWidgets.QComboBox)
                self.assertEqual(
                    [combo.itemText(index) for index in range(combo.count())],
                    ["1", "2", "3"],
                )
                self.assertEqual(
                    [
                        combo.itemData(index, QtCore.Qt.ItemDataRole.ToolTipRole)
                        for index in range(combo.count())
                    ],
                    ["11 TRAFFIC CONTROL DETAILS", "Floor Plan", None],
                )
                self.assertEqual(combo.currentData(), (2, 30.0, 42.0))
                self.assertEqual(item.text(6), "2")
                self.assertEqual(_path_support__first_page_update(dialog)["index"], 2)
            finally:
                dialog.close()
                dialog.deleteLater()

    def test_cover_sheet_pdf_index_change_updates_page_index_and_dimensions(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = str(Path(tmp) / "indexed.pdf")
            Path(pdf_path).write_bytes(b"%PDF-1.4\n")
            dialog = _path_support_CoverSheetDialog(
                _path_support__FakeIconProvider(),
                None,
                _path_support__cover_sheet_data(image_path=pdf_path),
                sources=CoverSheetDialogSources(
                    pdf_page_sizes_fn=lambda _path: [
                        (24.0, 36.0, "Cover"),
                        (30.0, 42.0, "Floor Plan"),
                        (35.0, 47.0, "Details"),
                    ]
                ),
            )
            try:
                item = dialog.plan_tree.topLevelItem(0)
                _path_support__select_combo(dialog, item, 6, 2)
                QtWidgets.QApplication.processEvents()
                page = _path_support__first_page_update(dialog)
                self.assertEqual(page["index"], 3)
                self.assertEqual(page["width"], 35.0)
                self.assertEqual(page["height"], 47.0)
                self.assertEqual(item.text(6), "3")
            finally:
                dialog.close()
                dialog.deleteLater()

    def test_cover_sheet_index_metadata_loads_on_demand_without_changing_size(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = str(Path(tmp) / "indexed.pdf")
            Path(pdf_path).write_bytes(b"%PDF-1.4\n")
            pool = _path_support__ManualRunnablePool()
            calls = []
            workspace = _path_support__FakeWorkspaceStateModel()
            dialog = _path_support_CoverSheetDialog(
                _path_support__FakeIconProvider(),
                None,
                _path_support__cover_sheet_data(
                    image_path=pdf_path,
                    page_index=1,
                    multi_page_count=2,
                ),
                sources=CoverSheetDialogSources(
                    pdf_page_sizes_fn=lambda path: (
                        calls.append(path)
                        or [
                            (24.0, 36.0, "Cover"),
                            (30.0, 42.0, "Plan"),
                        ]
                    ),
                    pdf_metadata_pool=pool,
                ),
                workspace_state_model=workspace,
            )
            try:
                item = dialog.plan_tree.topLevelItem(0)
                model_index = dialog.plan_tree.indexFromItem(item, 6)
                delegate = dialog.plan_tree.itemDelegateForColumn(6)
                editor = delegate.createEditor(
                    dialog.plan_tree.viewport(),
                    QtWidgets.QStyleOptionViewItem(),
                    model_index,
                )
                self.assertIsNone(editor)
                self.assertEqual(calls, [])
                self.assertEqual(len(pool.runnables), 1)
                pool.run_next()
                self.assertEqual(calls, [pdf_path])
                self.assertEqual(workspace.update_count, 0)
                self.assertEqual(
                    _path_support__first_page_update(dialog)["width"], 42.0
                )
                self.assertEqual(
                    _path_support__first_page_update(dialog)["height"], 30.0
                )
                editor = delegate.createEditor(
                    dialog.plan_tree.viewport(),
                    QtWidgets.QStyleOptionViewItem(),
                    model_index,
                )
                self.assertIsInstance(editor, QtWidgets.QComboBox)
                delegate.setEditorData(editor, model_index)
                self.assertEqual(editor.count(), 2)
                self.assertEqual(
                    [
                        editor.itemData(
                            index,
                            QtCore.Qt.ItemDataRole.ToolTipRole,
                        )
                        for index in range(editor.count())
                    ],
                    ["Cover", "Plan"],
                )
                editor.setCurrentIndex(1)
                delegate.setModelData(
                    editor,
                    dialog.plan_tree.model(),
                    model_index,
                )
                page = _path_support__first_page_update(dialog)
                self.assertEqual(page["index"], 2)
                self.assertEqual((page["width"], page["height"]), (30.0, 42.0))
            finally:
                dialog.close()
                dialog.deleteLater()

    def test_cover_sheet_index_single_click_starts_one_metadata_request(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = str(Path(tmp) / "indexed.pdf")
            Path(pdf_path).write_bytes(b"%PDF-1.4\n")
            pool = _path_support__ManualRunnablePool()
            dialog = _path_support_CoverSheetDialog(
                _path_support__FakeIconProvider(),
                None,
                _path_support__cover_sheet_data(image_path=pdf_path),
                sources=CoverSheetDialogSources(
                    pdf_page_sizes_fn=lambda _path: [(42.0, 30.0, "Page 1")],
                    pdf_metadata_pool=pool,
                ),
            )
            try:
                item = dialog.plan_tree.topLevelItem(0)
                model_index = dialog.plan_tree.indexFromItem(item, 6)
                dialog.plan_tree.setCurrentItem(item, 6)
                dialog.plan_tree.clicked.emit(model_index)
                self.assertEqual(len(pool.runnables), 1)
                first_pending = dialog._page_rows["p1"].pending_metadata_request
                self.assertIsNotNone(first_pending)
                dialog.plan_tree.clicked.emit(model_index)
                self.assertEqual(len(pool.runnables), 1)
                self.assertEqual(
                    dialog._page_rows["p1"].pending_metadata_request, first_pending
                )
            finally:
                dialog.reject()
                dialog.deleteLater()

    def test_locked_and_unlicensed_rows_do_not_request_pdf_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = str(Path(tmp) / "restricted.pdf")
            Path(pdf_path).write_bytes(b"%PDF-1.4\n")
            for has_license, lock_dialog in ((True, True), (False, False)):
                pool = _path_support__ManualRunnablePool()
                dialog = _path_support_CoverSheetDialog(
                    _path_support__FakeIconProvider(),
                    None,
                    _path_support__cover_sheet_data(image_path=pdf_path),
                    has_license=has_license,
                    sources=CoverSheetDialogSources(
                        pdf_page_sizes_fn=lambda _path: [(42.0, 30.0, "Page 1")],
                        pdf_metadata_pool=pool,
                    ),
                )
                try:
                    if lock_dialog:
                        dialog._update_lock_state(True)
                    item = dialog.plan_tree.topLevelItem(0)
                    index = dialog.plan_tree.indexFromItem(item, 6)
                    dialog._on_plan_cell_clicked(index)
                    self.assertEqual(pool.runnables, [])
                    delegate = dialog.plan_tree.itemDelegateForColumn(6)
                    self.assertIsNone(
                        delegate.createEditor(
                            dialog.plan_tree.viewport(),
                            QtWidgets.QStyleOptionViewItem(),
                            index,
                        )
                    )
                finally:
                    dialog.reject()
                    dialog.deleteLater()

    def test_cover_sheet_worker_start_failure_leaves_index_editable(self):
        class FailingPool:
            @staticmethod
            def start(_runnable):
                raise _pool_is_shutting_down()

        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = str(Path(tmp) / "indexed.pdf")
            Path(pdf_path).write_bytes(b"%PDF-1.4\n")
            calls = []
            dialog = _path_support_CoverSheetDialog(
                _path_support__FakeIconProvider(),
                None,
                _path_support__cover_sheet_data(image_path=pdf_path),
                sources=CoverSheetDialogSources(
                    pdf_page_sizes_fn=lambda path: calls.append(path) or [],
                    pdf_metadata_pool=FailingPool(),
                ),
            )
            try:
                combo = _path_support__index_combo(
                    dialog, dialog.plan_tree.topLevelItem(0)
                )
                self.assertIsInstance(combo, QtWidgets.QComboBox)
                self.assertEqual(combo.currentData()[0], 1)
                self.assertEqual(calls, [])
                self.assertIsNone(dialog._page_rows["p1"].pending_metadata_request)
            finally:
                dialog.reject()
                dialog.deleteLater()

    def test_cover_sheet_uses_explicit_falsey_metadata_pool(self):
        class FalseyPool(_path_support__ManualRunnablePool):
            @staticmethod
            def __bool__():
                return False

        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = str(Path(tmp) / "indexed.pdf")
            Path(pdf_path).write_bytes(b"%PDF-1.4\n")
            pool = FalseyPool()
            self.assertFalse(bool(pool))
            dialog = _path_support_CoverSheetDialog(
                _path_support__FakeIconProvider(),
                None,
                _path_support__cover_sheet_data(image_path=pdf_path),
                sources=CoverSheetDialogSources(
                    pdf_page_sizes_fn=lambda _path: [(42.0, 30.0, "Page 1")],
                    pdf_metadata_pool=pool,
                ),
            )
            try:
                item = dialog.plan_tree.topLevelItem(0)
                dialog.plan_tree.clicked.emit(dialog.plan_tree.indexFromItem(item, 6))
                self.assertEqual(len(pool.runnables), 1)
            finally:
                dialog.reject()
                dialog.deleteLater()

    def test_cover_sheet_path_changes_update_page_size_editability(self):
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            _path_support__cover_sheet_data(),
        )
        try:
            item = dialog.plan_tree.topLevelItem(0)
            size_delegate = dialog.plan_tree.itemDelegateForColumn(2)
            size_index = dialog.plan_tree.indexFromItem(item, 2)
            self.assertIsInstance(
                size_delegate.createEditor(
                    dialog.plan_tree.viewport(),
                    QtWidgets.QStyleOptionViewItem(),
                    size_index,
                ),
                QtWidgets.QComboBox,
            )
            overlay_editor = _path_support__path_editor(dialog, item, 5)
            overlay_editor.begin_path_edit()
            overlay_editor.setText("missing-overlay.pdf")
            overlay_editor.editingFinished.emit()
            self.assertIsNone(
                size_delegate.createEditor(
                    dialog.plan_tree.viewport(),
                    QtWidgets.QStyleOptionViewItem(),
                    size_index,
                )
            )
            _path_support__path_buttons(dialog, item, 5)[-1].click()
            self.assertIsInstance(
                size_delegate.createEditor(
                    dialog.plan_tree.viewport(),
                    QtWidgets.QStyleOptionViewItem(),
                    size_index,
                ),
                QtWidgets.QComboBox,
            )
        finally:
            dialog.reject()
            dialog.deleteLater()

    def test_cover_sheet_initialization_blocks_user_change_handlers(self):
        class InstrumentedDialog(_path_support_CoverSheetDialog):
            def __init__(self, *args, **kwargs):
                self.change_counts = {
                    "measure": 0,
                    "scale_style": 0,
                    "job_status": 0,
                }
                super().__init__(*args, **kwargs)

            def _on_measure_base_changed(self, inches_checked):
                self.change_counts["measure"] += 1
                super()._on_measure_base_changed(inches_checked)

            def _on_pref_scale_style_changed(self):
                self.change_counts["scale_style"] += 1
                super()._on_pref_scale_style_changed()

            def _on_job_status_changed(self):
                self.change_counts["job_status"] += 1
                super()._on_job_status_changed()

        dialog = InstrumentedDialog(
            _path_support__FakeIconProvider(),
            None,
            _path_support__cover_sheet_data(),
        )
        try:
            self.assertEqual(
                dialog.change_counts,
                {
                    "measure": 0,
                    "scale_style": 0,
                    "job_status": 1,
                },
            )
        finally:
            dialog.reject()
            dialog.deleteLater()

    def test_preference_scale_population_preserves_existing_signal_block(self):
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            _path_support__cover_sheet_data(),
        )
        try:
            dialog.combo_pref_scale.blockSignals(True)
            dialog._populate_pref_scale_combo(1)
            self.assertTrue(dialog.combo_pref_scale.signalsBlocked())
        finally:
            dialog.combo_pref_scale.blockSignals(False)
            dialog.reject()
            dialog.deleteLater()

    def test_combo_item_replacement_preserves_existing_signal_block(self):
        combo = QtWidgets.QComboBox()
        combo.blockSignals(True)
        try:
            _path_support_CoverSheetDialog._replace_combo_items(
                combo,
                [("One", 1), ("Two", 2)],
            )
            self.assertTrue(combo.signalsBlocked())
            self.assertEqual(
                [(combo.itemText(i), combo.itemData(i)) for i in range(combo.count())],
                [("One", 1), ("Two", 2)],
            )
        finally:
            combo.blockSignals(False)
            combo.deleteLater()

    def test_cover_sheet_duplicate_rows_coalesce_pending_pdf_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = str(Path(tmp) / "shared.pdf")
            Path(pdf_path).write_bytes(b"%PDF-1.4\n")
            data = _path_support__cover_sheet_data(
                image_path=pdf_path,
                multi_page_count=2,
            )
            second = deepcopy(data.pages_without_folder[0])
            second.uid = "p2"
            second.index = 2
            data.pages_without_folder.append(second)
            pool = _path_support__ManualRunnablePool()
            calls = []
            dialog = _path_support_CoverSheetDialog(
                _path_support__FakeIconProvider(),
                None,
                data,
                sources=CoverSheetDialogSources(
                    pdf_page_sizes_fn=lambda path: (
                        calls.append(path) or [(42.0, 30.0, "One"), (42.0, 30.0, "Two")]
                    ),
                    pdf_metadata_pool=pool,
                ),
            )
            try:
                delegate = dialog.plan_tree.itemDelegateForColumn(6)
                for row in range(2):
                    item = dialog.plan_tree.topLevelItem(row)
                    self.assertIsNone(
                        delegate.createEditor(
                            dialog.plan_tree.viewport(),
                            QtWidgets.QStyleOptionViewItem(),
                            dialog.plan_tree.indexFromItem(item, 6),
                        )
                    )
                self.assertEqual(len(pool.runnables), 1)
                pool.run_next()
                self.assertEqual(calls, [pdf_path])
                expected_sizes = ((42.0, 30.0, "One"), (42.0, 30.0, "Two"))
                for uid in ("p1", "p2"):
                    row = dialog._page_rows[uid]
                    self.assertEqual(row.pdf_page_sizes, expected_sizes)
                    self.assertEqual(row.multi_page_count, 2)
                    self.assertIsNone(row.pending_metadata_request)
            finally:
                dialog.close()
                dialog.deleteLater()

    def test_cover_sheet_stale_pdf_metadata_is_rejected_after_path_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            old_path = str(Path(tmp) / "old.pdf")
            missing_path = str(Path(tmp) / "missing.pdf")
            Path(old_path).write_bytes(b"%PDF-1.4\n")
            pool = _path_support__ManualRunnablePool()
            dialog = _path_support_CoverSheetDialog(
                _path_support__FakeIconProvider(),
                None,
                _path_support__cover_sheet_data(image_path=old_path),
                sources=CoverSheetDialogSources(
                    pdf_page_sizes_fn=lambda _path: [(24.0, 36.0, "Old")],
                    pdf_metadata_pool=pool,
                ),
            )
            try:
                item = dialog.plan_tree.topLevelItem(0)
                model_index = dialog.plan_tree.indexFromItem(item, 6)
                delegate = dialog.plan_tree.itemDelegateForColumn(6)
                self.assertIsNone(
                    delegate.createEditor(
                        dialog.plan_tree.viewport(),
                        QtWidgets.QStyleOptionViewItem(),
                        model_index,
                    )
                )
                editor = _path_support__path_editor(dialog, item, 4)
                editor.begin_path_edit()
                editor.setText(missing_path)
                editor.editingFinished.emit()
                pool.run_next()
                row = dialog._page_rows["p1"]
                self.assertEqual(row.image_path, missing_path)
                self.assertEqual(row.pdf_page_sizes, ())
                self.assertEqual(row.page_index, 1)
            finally:
                dialog.close()
                dialog.deleteLater()

    def test_cover_sheet_changed_pdf_signature_rejects_result_and_allows_retry(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = str(Path(tmp) / "changing.pdf")
            Path(pdf_path).write_bytes(b"%PDF-1.4\n")
            pool = _path_support__ManualRunnablePool()
            dialog = _path_support_CoverSheetDialog(
                _path_support__FakeIconProvider(),
                None,
                _path_support__cover_sheet_data(image_path=pdf_path),
                sources=CoverSheetDialogSources(
                    pdf_page_sizes_fn=lambda _path: [(24.0, 36.0, "Changed")],
                    pdf_metadata_pool=pool,
                ),
            )
            try:
                item = dialog.plan_tree.topLevelItem(0)
                model_index = dialog.plan_tree.indexFromItem(item, 6)
                delegate = dialog.plan_tree.itemDelegateForColumn(6)
                self.assertIsNone(
                    delegate.createEditor(
                        dialog.plan_tree.viewport(),
                        QtWidgets.QStyleOptionViewItem(),
                        model_index,
                    )
                )
                Path(pdf_path).write_bytes(b"%PDF-1.4\nupdated\n")
                pool.run_next()
                row = dialog._page_rows["p1"]
                self.assertIsNone(row.pdf_page_sizes)
                self.assertIsNone(row.pending_metadata_request)
                retry_editor = delegate.createEditor(
                    dialog.plan_tree.viewport(),
                    QtWidgets.QStyleOptionViewItem(),
                    model_index,
                )
                self.assertIsNone(retry_editor)
                self.assertEqual(len(pool.runnables), 1)
                pool.run_next()
                retry_editor = delegate.createEditor(
                    dialog.plan_tree.viewport(),
                    QtWidgets.QStyleOptionViewItem(),
                    model_index,
                )
                self.assertIsInstance(retry_editor, QtWidgets.QComboBox)
            finally:
                dialog.reject()
                dialog.deleteLater()

    def test_cover_sheet_does_not_coalesce_different_file_signatures(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = str(Path(tmp) / "changing.pdf")
            Path(pdf_path).write_bytes(b"%PDF-1.4\n")
            data = _path_support__cover_sheet_data(image_path=pdf_path)
            second_page = deepcopy(data.pages_without_folder[0])
            second_page.uid = "p2"
            data.pages_without_folder.append(second_page)
            pool = _path_support__ManualRunnablePool()
            calls = []
            dialog = _path_support_CoverSheetDialog(
                _path_support__FakeIconProvider(),
                None,
                data,
                sources=CoverSheetDialogSources(
                    pdf_page_sizes_fn=lambda path: (
                        calls.append(path) or [(42.0, 30.0, "Current")]
                    ),
                    pdf_metadata_pool=pool,
                ),
            )
            try:
                delegate = dialog.plan_tree.itemDelegateForColumn(6)
                first = dialog.plan_tree.topLevelItem(0)
                second_item = dialog.plan_tree.topLevelItem(1)
                self.assertIsNone(
                    delegate.createEditor(
                        dialog.plan_tree.viewport(),
                        QtWidgets.QStyleOptionViewItem(),
                        dialog.plan_tree.indexFromItem(first, 6),
                    )
                )
                Path(pdf_path).write_bytes(b"%PDF-1.4\nupdated\n")
                self.assertIsNone(
                    delegate.createEditor(
                        dialog.plan_tree.viewport(),
                        QtWidgets.QStyleOptionViewItem(),
                        dialog.plan_tree.indexFromItem(second_item, 6),
                    )
                )
                self.assertEqual(len(pool.runnables), 2)
                pool.run_next()
                pool.run_next()
                self.assertEqual(calls, [pdf_path])
                self.assertIsNone(dialog._page_rows["p1"].pdf_page_sizes)
                self.assertEqual(
                    dialog._page_rows["p2"].pdf_page_sizes,
                    ((42.0, 30.0, "Current"),),
                )
            finally:
                dialog.reject()
                dialog.deleteLater()

    def test_cover_sheet_same_row_supersedes_pending_old_signature(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = str(Path(tmp) / "superseded.pdf")
            Path(pdf_path).write_bytes(b"%PDF-1.4\n")
            pool = _path_support__ManualRunnablePool()
            calls = []
            dialog = _path_support_CoverSheetDialog(
                _path_support__FakeIconProvider(),
                None,
                _path_support__cover_sheet_data(image_path=pdf_path),
                sources=CoverSheetDialogSources(
                    pdf_page_sizes_fn=lambda path: (
                        calls.append(path) or [(42.0, 30.0, "Current")]
                    ),
                    pdf_metadata_pool=pool,
                ),
            )
            try:
                item = dialog.plan_tree.topLevelItem(0)
                delegate = dialog.plan_tree.itemDelegateForColumn(6)
                model_index = dialog.plan_tree.indexFromItem(item, 6)
                self.assertIsNone(
                    delegate.createEditor(
                        dialog.plan_tree.viewport(),
                        QtWidgets.QStyleOptionViewItem(),
                        model_index,
                    )
                )
                first_pending = dialog._page_rows["p1"].pending_metadata_request
                Path(pdf_path).write_bytes(b"%PDF-1.4\nnew\n")
                self.assertIsNone(
                    delegate.createEditor(
                        dialog.plan_tree.viewport(),
                        QtWidgets.QStyleOptionViewItem(),
                        model_index,
                    )
                )
                second_pending = dialog._page_rows["p1"].pending_metadata_request
                self.assertNotEqual(first_pending, second_pending)
                self.assertEqual(len(pool.runnables), 2)
                pool.run_next()
                self.assertEqual(
                    dialog._page_rows["p1"].pending_metadata_request,
                    second_pending,
                )
                pool.run_next()
                self.assertEqual(calls, [pdf_path])
                self.assertEqual(
                    dialog._page_rows["p1"].pdf_page_sizes,
                    ((42.0, 30.0, "Current"),),
                )
            finally:
                dialog.reject()
                dialog.deleteLater()

    def test_cover_sheet_rejects_file_change_before_queued_result_is_applied(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = str(Path(tmp) / "queued.pdf")
            Path(pdf_path).write_bytes(b"%PDF-1.4\n")
            pool = _path_support__ManualRunnablePool()
            dialog = _path_support_CoverSheetDialog(
                _path_support__FakeIconProvider(),
                None,
                _path_support__cover_sheet_data(image_path=pdf_path),
                sources=CoverSheetDialogSources(
                    pdf_page_sizes_fn=lambda _path: [(42.0, 30.0, "Old")],
                    pdf_metadata_pool=pool,
                ),
            )
            try:
                item = dialog.plan_tree.topLevelItem(0)
                delegate = dialog.plan_tree.itemDelegateForColumn(6)
                self.assertIsNone(
                    delegate.createEditor(
                        dialog.plan_tree.viewport(),
                        QtWidgets.QStyleOptionViewItem(),
                        dialog.plan_tree.indexFromItem(item, 6),
                    )
                )
                pool.run_next(process_events=False)
                Path(pdf_path).write_bytes(b"%PDF-1.4\nnew content\n")
                QtWidgets.QApplication.processEvents()
                row = dialog._page_rows["p1"]
                self.assertIsNone(row.pdf_page_sizes)
                self.assertIsNone(row.pending_metadata_request)
            finally:
                dialog.reject()
                dialog.deleteLater()

    def test_cover_sheet_current_metadata_failure_is_reported_and_retryable(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = str(Path(tmp) / "failed.pdf")
            Path(pdf_path).write_bytes(b"%PDF-1.4\n")
            pool = _path_support__ManualRunnablePool()

            def fail(_path):
                raise _invalid_pdf()

            dialog = _path_support_CoverSheetDialog(
                _path_support__FakeIconProvider(),
                None,
                _path_support__cover_sheet_data(image_path=pdf_path),
                sources=CoverSheetDialogSources(
                    pdf_page_sizes_fn=fail, pdf_metadata_pool=pool
                ),
            )
            try:
                item = dialog.plan_tree.topLevelItem(0)
                delegate = dialog.plan_tree.itemDelegateForColumn(6)
                model_index = dialog.plan_tree.indexFromItem(item, 6)
                self.assertIsNone(
                    delegate.createEditor(
                        dialog.plan_tree.viewport(),
                        QtWidgets.QStyleOptionViewItem(),
                        model_index,
                    )
                )
                with self.assertLogs(
                    "ost_visualizer.presentation.dialogs.cover_sheet.dialog",
                    level="WARNING",
                ) as captured:
                    pool.run_next()
                self.assertIn("invalid PDF", captured.output[0])
                row = dialog._page_rows["p1"]
                self.assertIsNone(row.pending_metadata_request)
                self.assertIsNone(row.pdf_page_sizes)
                self.assertIsNone(
                    delegate.createEditor(
                        dialog.plan_tree.viewport(),
                        QtWidgets.QStyleOptionViewItem(),
                        model_index,
                    )
                )
                self.assertEqual(len(pool.runnables), 1)
            finally:
                dialog.reject()
                dialog.deleteLater()

    def test_cover_sheet_close_rejects_pending_pdf_metadata_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = str(Path(tmp) / "pending.pdf")
            Path(pdf_path).write_bytes(b"%PDF-1.4\n")
            pool = _path_support__ManualRunnablePool()
            dialog = _path_support_CoverSheetDialog(
                _path_support__FakeIconProvider(),
                None,
                _path_support__cover_sheet_data(image_path=pdf_path),
                sources=CoverSheetDialogSources(
                    pdf_page_sizes_fn=lambda _path: [(24.0, 36.0, "Late")],
                    pdf_metadata_pool=pool,
                ),
            )
            item = dialog.plan_tree.topLevelItem(0)
            delegate = dialog.plan_tree.itemDelegateForColumn(6)
            self.assertIsNone(
                delegate.createEditor(
                    dialog.plan_tree.viewport(),
                    QtWidgets.QStyleOptionViewItem(),
                    dialog.plan_tree.indexFromItem(item, 6),
                )
            )
            signature = dialog._metadata_loader.file_signature(pdf_path)
            path_identity = dialog._path_identity(pdf_path)
            dialog.reject()
            pool.run_next()
            self.assertTrue(dialog._closed)
            self.assertIsNone(dialog._page_rows["p1"].pdf_page_sizes)
            self.assertIsNone(dialog._metadata_loader.cached(path_identity, signature))
            with self.assertRaisesRegex(RuntimeError, "loader is closed"):
                dialog._metadata_loader.load(pdf_path, path_identity)
            dialog.deleteLater()

    def test_cover_sheet_close_during_real_worker_drops_late_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = str(Path(tmp) / "worker.pdf")
            Path(pdf_path).write_bytes(b"%PDF-1.4\n")
            worker_started = threading.Event()
            release_worker = threading.Event()
            pool = QtCore.QThreadPool()
            pool.setMaxThreadCount(1)

            def page_sizes(_path):
                worker_started.set()
                release_worker.wait(2.0)
                return [(42.0, 30.0, "Late")]

            dialog = _path_support_CoverSheetDialog(
                _path_support__FakeIconProvider(),
                None,
                _path_support__cover_sheet_data(image_path=pdf_path),
                sources=CoverSheetDialogSources(
                    pdf_page_sizes_fn=page_sizes, pdf_metadata_pool=pool
                ),
            )
            try:
                item = dialog.plan_tree.topLevelItem(0)
                delegate = dialog.plan_tree.itemDelegateForColumn(6)
                self.assertIsNone(
                    delegate.createEditor(
                        dialog.plan_tree.viewport(),
                        QtWidgets.QStyleOptionViewItem(),
                        dialog.plan_tree.indexFromItem(item, 6),
                    )
                )
                self.assertTrue(worker_started.wait(1.0))
                dialog.reject()
                release_worker.set()
                self.assertTrue(pool.waitForDone(2000))
                QtWidgets.QApplication.processEvents()
                self.assertIsNone(dialog._page_rows["p1"].pdf_page_sizes)
            finally:
                release_worker.set()
                pool.waitForDone(2000)
                dialog.deleteLater()

    def test_cover_sheet_uses_persisted_multi_page_count_without_pdf_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = str(Path(tmp) / "persisted.pdf")
            Path(pdf_path).write_bytes(b"%PDF-1.4\n")
            pool = _path_support__ManualRunnablePool()
            calls = []
            dialog = _path_support_CoverSheetDialog(
                _path_support__FakeIconProvider(),
                None,
                _path_support__cover_sheet_data(
                    image_path=pdf_path, multi_page_count=7
                ),
                sources=CoverSheetDialogSources(
                    pdf_page_sizes_fn=lambda path: calls.append(path) or [],
                    pdf_metadata_pool=pool,
                ),
            )
            try:
                page = _path_support__first_page_update(dialog)
                self.assertEqual(page["multi_page_count"], 7)
                self.assertEqual(page["image_path"], pdf_path)
                self.assertEqual(calls, [])
                self.assertEqual(pool.runnables, [])
            finally:
                dialog.close()
                dialog.deleteLater()

    def test_cover_sheet_rows_have_independent_index_combos_and_share_pdf_metadata(
        self,
    ):
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = str(Path(tmp) / "indexed.pdf")
            Path(pdf_path).write_bytes(b"%PDF-1.4\n")
            data = _path_support__cover_sheet_data(image_path=pdf_path)
            second_page = deepcopy(data.pages_without_folder[0])
            second_page.uid = "p2"
            second_page.index = 2
            second_page.width = 30.0
            second_page.height = 42.0
            second_page.image_path = pdf_path.replace("\\", "/")
            data.pages_without_folder.append(second_page)
            calls = []
            page_sizes = [
                (24.0, 36.0, "Cover"),
                (30.0, 42.0, "Floor Plan"),
            ]
            dialog = _path_support_CoverSheetDialog(
                _path_support__FakeIconProvider(),
                None,
                data,
                sources=CoverSheetDialogSources(
                    pdf_page_sizes_fn=lambda path: calls.append(path) or page_sizes
                ),
            )
            try:
                first_combo = _path_support__index_combo(
                    dialog, dialog.plan_tree.topLevelItem(0)
                )
                second_combo = _path_support__index_combo(
                    dialog, dialog.plan_tree.topLevelItem(1)
                )
                self.assertIsNot(first_combo, second_combo)
                self.assertEqual(calls, [pdf_path])
                self.assertEqual(first_combo.currentData()[0], 1)
                self.assertEqual(second_combo.currentData()[0], 2)
                _path_support__select_combo(
                    dialog, dialog.plan_tree.topLevelItem(0), 6, 1
                )
                first_combo = _path_support__index_combo(
                    dialog, dialog.plan_tree.topLevelItem(0)
                )
                self.assertEqual(first_combo.currentData()[0], 2)
                self.assertEqual(second_combo.currentData()[0], 2)
                _path_support__select_combo(
                    dialog, dialog.plan_tree.topLevelItem(1), 6, 0
                )
                second_combo = _path_support__index_combo(
                    dialog, dialog.plan_tree.topLevelItem(1)
                )
                self.assertEqual(first_combo.currentData()[0], 2)
                self.assertEqual(second_combo.currentData()[0], 1)
            finally:
                dialog.close()
                dialog.deleteLater()

    def test_cover_sheet_index_and_row_drag_follow_lock_state(self):
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(), None, _path_support__cover_sheet_data()
        )
        try:
            dialog._update_lock_state(True)
            item = dialog.plan_tree.topLevelItem(0)
            self.assertIsNone(_path_support__index_combo(dialog, item))
            self.assertFalse(dialog.plan_tree.dragEnabled())
            self.assertFalse(dialog.plan_tree.acceptDrops())
            dialog._update_lock_state(False)
            self.assertIsInstance(
                _path_support__index_combo(dialog, item), QtWidgets.QComboBox
            )
            self.assertTrue(dialog.plan_tree.dragEnabled())
            self.assertTrue(dialog.plan_tree.acceptDrops())
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_cover_sheet_moved_page_preserves_row_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = str(Path(tmp) / "indexed.pdf")
            Path(pdf_path).write_bytes(b"%PDF-1.4\n")
            dialog = _path_support_CoverSheetDialog(
                _path_support__FakeIconProvider(),
                None,
                _path_support__cover_sheet_data(image_path=pdf_path),
                sources=CoverSheetDialogSources(
                    pdf_page_sizes_fn=lambda _path: [
                        (24.0, 36.0, "Cover"),
                        (30.0, 42.0, "Floor Plan"),
                    ]
                ),
            )
            try:
                item = dialog.plan_tree.topLevelItem(0)
                _path_support__select_combo(dialog, item, 6, 1)
                before = _path_support__first_page_update(dialog)
                moved_item = dialog.plan_tree.takeTopLevelItem(0)
                dialog.plan_tree.addTopLevelItem(moved_item)
                dialog._on_tree_items_moved([moved_item])
                after = _path_support__first_page_update(dialog)
                for field in (
                    "index",
                    "width",
                    "height",
                    "scale_factor1",
                    "scale_factor2",
                    "show_mode",
                    "image_path",
                    "overlay_path",
                ):
                    self.assertEqual(after[field], before[field])
                self.assertEqual(moved_item.text(6), "2")
                self.assertEqual(
                    _path_support__path_editor(dialog, moved_item, 4).text(),
                    "indexed.pdf",
                )
                self.assertIs(dialog._page_items["p1"], moved_item)
            finally:
                dialog.close()
                dialog.deleteLater()

    def test_cover_sheet_plan_header_state_restores_width_and_order(self):
        model = _path_support__FakeWorkspaceStateModel()
        source = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            _path_support__cover_sheet_data(),
            workspace_state_model=model,
        )
        try:
            header = source.plan_tree.header()
            header.resizeSection(0, 222)
            header.moveSection(0, 2)
        finally:
            source.deleteLater()
        restored = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            _path_support__cover_sheet_data(),
            workspace_state_model=model,
        )
        try:
            header = restored.plan_tree.header()
            self.assertEqual(header.sectionSize(0), 222)
            self.assertEqual(header.visualIndex(0), 2)
        finally:
            restored.deleteLater()

    def test_cover_sheet_initial_size_comes_from_layout_and_has_window_controls(self):
        model = _path_support__FakeWorkspaceStateModel()
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            _path_support__cover_sheet_data(),
            workspace_state_model=model,
        )
        try:
            self.assertEqual(
                dialog.size(),
                dialog._window_state._bounded_size(dialog.sizeHint()),
            )
            self.assertGreater(dialog.maximumWidth(), dialog.minimumWidth())
            self.assertGreater(dialog.maximumHeight(), dialog.minimumHeight())
            flags = dialog.windowFlags()
            self.assertFalse(
                bool(flags & QtCore.Qt.WindowType.WindowMinimizeButtonHint)
            )
            self.assertTrue(bool(flags & QtCore.Qt.WindowType.WindowMaximizeButtonHint))
            self.assertTrue(bool(flags & QtCore.Qt.WindowType.WindowCloseButtonHint))
            self.assertNotIn("cover_sheet", model.state.dialog_sizes)
            self.assertNotIn("cover_sheet", model.state.dialog_maximized)
        finally:
            dialog.deleteLater()

    def test_cover_sheet_persists_and_restores_resized_window(self):
        model = _path_support__FakeWorkspaceStateModel()
        source = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            _path_support__cover_sheet_data(),
            workspace_state_model=model,
        )
        try:
            source.resize(760, 560)
            saved_size = [source.width(), source.height()]
            source.reject()
        finally:
            source.deleteLater()
        self.assertEqual(model.state.dialog_sizes["cover_sheet"], saved_size)
        self.assertFalse(model.state.dialog_maximized["cover_sheet"])
        restored = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            _path_support__cover_sheet_data(),
            workspace_state_model=model,
        )
        try:
            self.assertEqual(
                restored.size(),
                restored._window_state._bounded_size(QtCore.QSize(*saved_size)),
            )
        finally:
            restored.deleteLater()

    def test_cover_sheet_bounds_oversized_saved_window_to_available_screen(self):
        state = WorkspaceState(
            dialog_sizes={"cover_sheet": [100_000, 100_000]},
        )
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            _path_support__cover_sheet_data(),
            workspace_state_model=_path_support__FakeWorkspaceStateModel(state),
        )
        try:
            self.assertEqual(dialog.size(), dialog.screen().availableGeometry().size())
        finally:
            dialog.deleteLater()

    def test_cover_sheet_persists_and_restores_maximized_state(self):
        model = _path_support__FakeWorkspaceStateModel()
        source = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            _path_support__cover_sheet_data(),
            workspace_state_model=model,
        )
        try:
            source.resize(760, 560)
            source.show()
            self.app.processEvents()
            source.showMaximized()
            self.app.processEvents()
            self.assertTrue(source.isMaximized())
            source.reject()
        finally:
            source.deleteLater()
        self.assertEqual(model.state.dialog_sizes["cover_sheet"], [760, 560])
        self.assertTrue(model.state.dialog_maximized["cover_sheet"])
        restored = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            _path_support__cover_sheet_data(),
            workspace_state_model=model,
        )
        try:
            restored.show()
            self.app.processEvents()
            self.assertTrue(restored.isMaximized())
            restored.showNormal()
            self.app.processEvents()
            self.assertFalse(restored.isMaximized())
        finally:
            restored.reject()
            restored.deleteLater()
        self.assertFalse(model.state.dialog_maximized["cover_sheet"])
        windowed = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            _path_support__cover_sheet_data(),
            workspace_state_model=model,
        )
        try:
            windowed.show()
            self.app.processEvents()
            self.assertFalse(windowed.isMaximized())
        finally:
            windowed.reject()
            windowed.deleteLater()

    def test_cover_sheet_plan_header_invalid_state_keeps_default_layout(self):
        state = WorkspaceState()
        state.header_layouts["cover_sheet_pages"] = HeaderLayoutState(
            widths={"sheet_number": 9999},
            order=["removed_column"],
        )
        model = _path_support__FakeWorkspaceStateModel(state)
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            _path_support__cover_sheet_data(),
            workspace_state_model=model,
        )
        try:
            header = dialog.plan_tree.header()
            self.assertEqual(header.sectionSize(0), 140)
            self.assertEqual(header.visualIndex(0), 0)
        finally:
            dialog.deleteLater()

    def test_cover_sheet_plan_header_reject_saves_state_to_workspace_key(self):
        model = _path_support__FakeWorkspaceStateModel()
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            _path_support__cover_sheet_data(),
            workspace_state_model=model,
        )
        try:
            dialog.plan_tree.header().resizeSection(0, 233)
            dialog.reject()
        finally:
            dialog.deleteLater()
        self.assertEqual(
            model.state.header_layouts["cover_sheet_pages"].widths["sheet_number"],
            233,
        )
        restored = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            _path_support__cover_sheet_data(),
            workspace_state_model=model,
        )
        try:
            self.assertEqual(restored.plan_tree.header().sectionSize(0), 233)
        finally:
            restored.deleteLater()

    def test_new_project_cover_sheet_uses_same_plan_header_state(self):
        model = _path_support__FakeWorkspaceStateModel()
        source = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            _path_support__cover_sheet_data(),
            create_mode=True,
            workspace_state_model=model,
        )
        try:
            source.plan_tree.header().resizeSection(0, 244)
            source.reject()
        finally:
            source.deleteLater()
        restored = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            _path_support__cover_sheet_data(),
            create_mode=True,
            workspace_state_model=model,
        )
        try:
            self.assertEqual(restored.plan_tree.header().sectionSize(0), 244)
        finally:
            restored.deleteLater()

    def test_cover_sheet_image_path_cells_highlight_missing_files(self):
        missing_image = str(Path(tempfile.gettempdir()) / "missing-cover-page.pdf")
        missing_overlay = str(Path(tempfile.gettempdir()) / "missing-overlay.pdf")
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            _path_support__cover_sheet_data(
                image_path=missing_image,
                overlay_image_path=missing_overlay,
            ),
        )
        try:
            item = dialog.plan_tree.topLevelItem(0)
            image_editor = _path_support__path_editor(dialog, item, 4)
            overlay_editor = _path_support__path_editor(dialog, item, 5)
            self.assertEqual(image_editor.text(), Path(missing_image).name)
            self.assertEqual(overlay_editor.text(), Path(missing_overlay).name)
            missing_style = "color: #b00020;"
            self.assertEqual(image_editor.styleSheet(), missing_style)
            self.assertEqual(
                image_editor.toolTip(),
                f"The image file was not found:\n{missing_image}",
            )
            self.assertEqual(overlay_editor.styleSheet(), missing_style)
            self.assertEqual(
                overlay_editor.toolTip(),
                f"The overlay image was not found:\n{missing_overlay}",
            )
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_cover_sheet_folder_nodes_use_folder_icon(self):
        data = _path_support__cover_sheet_data()
        data.folders["f1"] = CoverSheetFolder(uid="f1", name="Plans")
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(), None, data
        )
        try:
            folder_item = dialog.plan_tree.topLevelItem(0)
            self.assertEqual(
                tuple(folder_item.data(0, dialog._ITEM_ROLE)), ("folder", "f1")
            )
            self.assertFalse(folder_item.icon(0).isNull())
            self.assertEqual(
                folder_item.icon(0).cacheKey(),
                IconManager.icon(IconId.FOLDER).cacheKey(),
            )
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_cover_sheet_renamed_folder_reorders_before_reopen(self):
        data = _path_support__cover_sheet_data()
        data.folders["b1"] = CoverSheetFolder(uid="b1", name="Beta")
        data.folders["z1"] = CoverSheetFolder(uid="z1", name="Zulu")
        data.folders["c1"] = CoverSheetFolder(uid="c1", name="Charlie")
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(), None, data
        )
        try:
            beta_item = dialog.plan_tree.topLevelItem(0)
            zulu_item = dialog.plan_tree.topLevelItem(2)
            beta_item.setText(0, "Yankee")
            self.assertEqual(
                _path_support__top_level_labels(dialog),
                ["Charlie", "Yankee", "Zulu", "A101"],
            )
            zulu_item.setText(0, "Alpha")
            self.assertEqual(
                _path_support__top_level_labels(dialog),
                ["Alpha", "Charlie", "Yankee", "A101"],
            )
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_cover_sheet_folder_reorder_preserves_existing_signal_block(self):
        data = _path_support__cover_sheet_data()
        data.folders["b1"] = CoverSheetFolder(uid="b1", name="Beta")
        data.folders["z1"] = CoverSheetFolder(uid="z1", name="Zulu")
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(), None, data
        )
        try:
            zulu_item = dialog.plan_tree.topLevelItem(1)
            dialog.plan_tree.blockSignals(True)
            zulu_item.setText(0, "Alpha")
            dialog._reinsert_folder_item(zulu_item)
            self.assertTrue(dialog.plan_tree.signalsBlocked())
            self.assertEqual(
                _path_support__top_level_labels(dialog), ["Alpha", "Beta", "A101"]
            )
        finally:
            dialog.plan_tree.blockSignals(False)
            dialog.close()
            dialog.deleteLater()

    def test_a_folder_without_a_name_blocks_ok_until_it_has_one(self):
        module = "ost_visualizer.presentation.dialogs.cover_sheet.dialog"
        for new in (False, True):
            for blank in ("", "  "):
                with self.subTest(new=new, blank=blank):
                    data = _path_support__cover_sheet_data()
                    data.folders["b1"] = CoverSheetFolder(uid="b1", name="Beta")
                    dialog = _path_support_CoverSheetDialog(
                        _path_support__FakeIconProvider(), None, data
                    )
                    try:
                        if new:
                            dialog._add_new_folder()
                            ((item, _parent),) = dialog._new_folder_items.values()
                        else:
                            item = dialog._folder_items["b1"]
                        item.setText(0, blank)
                        dialog._tab_widget.setCurrentIndex(1)
                        with patch(f"{module}.show_warning") as warning:
                            dialog._on_ok()
                        warning.assert_called_once_with(
                            dialog,
                            "Cover Sheet",
                            "Every page folder needs a name. Enter a name and save "
                            "again.",
                            validation=True,
                        )
                        self.assertNotEqual(
                            dialog.result(), QtWidgets.QDialog.DialogCode.Accepted
                        )
                        self.assertEqual(dialog._tab_widget.currentIndex(), 0)
                        self.assertIs(dialog.plan_tree.currentItem(), item)
                        item.setText(0, "Named")
                        with patch(f"{module}.show_warning") as warning:
                            dialog._on_ok()
                        warning.assert_not_called()
                        self.assertEqual(
                            dialog.result(), QtWidgets.QDialog.DialogCode.Accepted
                        )
                    finally:
                        dialog.close()
                        dialog.deleteLater()

    def test_nested_stored_folders_keep_uid_name_and_parent_and_can_be_edited(self):
        data = _path_support__cover_sheet_data()
        data.folders["5"] = CoverSheetFolder(
            uid="5",
            name="Plans",
            subfolders={
                "6": CoverSheetFolder(
                    uid="6",
                    name="Level 1",
                    subfolders={"7": CoverSheetFolder(uid="7", name="")},
                )
            },
        )
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(), None, data
        )
        try:
            self.assertEqual(
                dialog.get_updates()["folders"],
                [
                    {"uid": "5", "name": "Plans", "parent_uid": None},
                    {"uid": "6", "name": "Level 1", "parent_uid": "5"},
                    {"uid": "7", "name": None, "parent_uid": "6"},
                ],
            )
            for uid, item in dialog._folder_items.items():
                with self.subTest(uid=uid):
                    self.assertTrue(item.flags() & QtCore.Qt.ItemFlag.ItemIsEditable)
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_a_stored_folder_without_a_name_is_saved_without_one_until_it_is_renamed(
        self,
    ):
        for stored in ("", "  "):
            with self.subTest(stored=stored):
                data = _path_support__cover_sheet_data()
                data.folders["5"] = CoverSheetFolder(uid="5", name=stored)
                data.folders["7"] = CoverSheetFolder(uid="7", name="7")
                dialog = _path_support_CoverSheetDialog(
                    _path_support__FakeIconProvider(), None, data
                )
                try:
                    self.assertEqual(dialog._folder_items["5"].text(0), "5")
                    self.assertEqual(
                        [f["name"] for f in dialog.get_updates()["folders"]],
                        [None, "7"],
                    )
                    dialog._folder_items["5"].setText(0, "Plans")
                    self.assertEqual(
                        [f["name"] for f in dialog.get_updates()["folders"]],
                        ["Plans", "7"],
                    )
                finally:
                    dialog.close()
                    dialog.deleteLater()

    def test_cover_sheet_moved_folder_reorders_to_persisted_position(self):
        data = _path_support__cover_sheet_data()
        data.folders["b1"] = CoverSheetFolder(uid="b1", name="Beta")
        data.folders["z1"] = CoverSheetFolder(uid="z1", name="Zulu")
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(), None, data
        )
        try:
            folder_item = dialog.plan_tree.takeTopLevelItem(0)
            dialog.plan_tree.addTopLevelItem(folder_item)
            dialog._on_tree_items_moved([folder_item])
            self.assertEqual(
                _path_support__top_level_labels(dialog), ["Beta", "Zulu", "A101"]
            )
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_cover_sheet_next_sheet_number_uses_deep_tree_pages(self):
        data = _path_support__cover_sheet_data()
        page = data.pages_without_folder.pop()
        page.sheet_no = "00100"
        deepest = CoverSheetFolder(uid="f3", name="Deep", pages=[page])
        middle = CoverSheetFolder(
            uid="f2",
            name="Middle",
            subfolders={"f3": deepest},
        )
        data.folders["f1"] = CoverSheetFolder(
            uid="f1",
            name="Root",
            subfolders={"f2": middle},
        )
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(), None, data
        )
        try:
            self.assertEqual(dialog._next_sheet_no(), "00101")
        finally:
            dialog.reject()
            dialog.deleteLater()

    def test_cover_sheet_duplicate_inserts_after_selected_page(self):
        data = _path_support__cover_sheet_data_with_pages()
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(), None, data
        )
        try:
            dialog.plan_tree.setCurrentItem(dialog._page_items["p2"])
            dialog._duplicate_page()
            self.assertEqual(
                [page["name"] for page in dialog.get_updates()["pages"]],
                [
                    "Page 1",
                    "Page 2",
                    COVER_SHEET_DIALOG_LABEL_COPY_OF.format(name="Page 2"),
                    "Page 3",
                ],
            )
            self.assertEqual(
                [
                    dialog.plan_tree.topLevelItem(index).data(0, dialog._ITEM_ROLE)[1]
                    for index in range(dialog.plan_tree.topLevelItemCount())
                ],
                ["p1", "p2", "new_0", "p3"],
            )
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_cover_sheet_duplicate_reuses_external_reference_without_copying(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "drawing.pdf"
            original = b"%PDF-1.4\nuser-owned drawing\n"
            source.write_bytes(original)
            dialog = _path_support_CoverSheetDialog(
                _path_support__FakeIconProvider(),
                None,
                _path_support__cover_sheet_data(image_path=str(source)),
            )
            try:
                dialog.plan_tree.setCurrentItem(dialog._page_items["p1"])
                dialog._duplicate_page()
                self.assertEqual(
                    [page["image_path"] for page in dialog.get_updates()["pages"]],
                    [str(source), str(source)],
                )
                self.assertEqual(tuple(Path(tmp).iterdir()), (source,))
                self.assertEqual(source.read_bytes(), original)
            finally:
                dialog.close()
                dialog.deleteLater()

    def test_cover_sheet_multipage_expansion_uses_same_ordered_insertion_path(self):
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            _path_support__cover_sheet_data_with_pages(),
        )
        try:
            source = dialog._page_items["p2"]
            dialog._add_missing_multipage_rows(
                source,
                "C:/Plans/Expanded.pdf",
                [
                    (42.0, 30.0, ""),
                    (42.0, 30.0, ""),
                    (42.0, 30.0, ""),
                ],
            )
            self.assertEqual(
                [page["name"] for page in dialog.get_updates()["pages"]],
                [
                    "Page 1",
                    "Page 2",
                    "Expanded.pdf (2)",
                    "Expanded.pdf (3)",
                    "Page 3",
                ],
            )
            self.assertEqual(
                [page["sequence"] for page in dialog.get_updates()["pages"]],
                [1, 2, 3, 4, 5],
            )
            expanded = dialog.get_updates()["pages"][2:4]
            self.assertEqual(
                [(page["uid"], page["index"], page["image_path"]) for page in expanded],
                [
                    (None, 2, "C:/Plans/Expanded.pdf"),
                    (None, 3, "C:/Plans/Expanded.pdf"),
                ],
            )
            self.assertEqual(
                [page["sheet_no"] for page in expanded], ["00001", "00002"]
            )
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_cover_sheet_multipage_expansion_keeps_existing_indexes_in_order(self):
        data = _path_support__cover_sheet_data_with_pages()
        source_path = "C:/Plans/Expanded.pdf"
        data.pages_without_folder[0].image_path = source_path
        data.pages_without_folder[0].index = 1
        data.pages_without_folder[1].image_path = source_path
        data.pages_without_folder[1].index = 2
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(), None, data
        )
        try:
            dialog._add_missing_multipage_rows(
                dialog._page_items["p1"],
                source_path,
                [
                    (42.0, 30.0, ""),
                    (42.0, 30.0, ""),
                    (42.0, 30.0, ""),
                ],
            )
            pages = dialog.get_updates()["pages"]
            self.assertEqual(
                [page["name"] for page in pages],
                ["Page 1", "Page 2", "Expanded.pdf (3)", "Page 3"],
            )
            self.assertEqual([page["index"] for page in pages], [1, 2, 3, 1])
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_cover_sheet_page_scale_combo_includes_known_non_architectural_scales(self):
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            _path_support__cover_sheet_data(scale_factor1=1.0, scale_factor2=120.0),
        )
        try:
            page_item = dialog.plan_tree.topLevelItem(0)
            scale_combo = _path_support__combo_editor(dialog, page_item, 3)
            self.assertEqual(tuple(scale_combo.currentData()), (1.0, 120.0))
            self.assertEqual(scale_combo.currentText(), '1" = 10\' 0"')
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_cover_sheet_database_failure_does_not_compensate_external_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "drawing.pdf"
            original = b"%PDF-1.4\nuser-owned drawing\n"
            source.write_bytes(original)
            submissions = []

            def fail_save(updates, completed):
                submissions.append(updates)
                completed(False)
                return True

            dialog = _path_support_CoverSheetDialog(
                _path_support__FakeIconProvider(),
                None,
                _path_support__cover_sheet_data(),
                sources=CoverSheetDialogSources(
                    save_cover_sheet_async_fn=fail_save,
                    pdf_page_sizes_fn=lambda _path: [(42.0, 30.0, "")],
                ),
            )
            try:
                editor = _path_support__path_editor(dialog, dialog._page_items["p1"], 4)
                editor.pathCommitted.emit(str(source))
                dialog.accept()
                self.assertEqual(len(submissions), 1)
                self.assertFalse(dialog._operation_pending)
                self.assertFalse(dialog._save_done)
                self.assertNotEqual(
                    dialog.result(), QtWidgets.QDialog.DialogCode.Accepted
                )
                self.assertTrue(dialog.ok_button.isEnabled())
                self.assertEqual(
                    [page["image_path"] for page in submissions[0]["pages"]],
                    [str(source)],
                )
                self.assertTrue(source.is_file())
                self.assertEqual(source.read_bytes(), original)
            finally:
                dialog.reject()
                dialog.deleteLater()

    def test_cover_sheet_path_cell_double_click_edits_full_path(self):
        image_path = r"C:\Plans\A101.pdf"
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            _path_support__cover_sheet_data(image_path=image_path),
        )
        try:
            item = dialog.plan_tree.topLevelItem(0)
            editor = _path_support__path_editor(dialog, item, 4)
            event = _path_support__FakeMouseEvent()
            self.assertEqual(editor.text(), "A101.pdf")
            editor.mouseDoubleClickEvent(event)
            self.assertTrue(event.accepted)
            self.assertEqual(editor.text(), image_path)
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_cover_sheet_image_path_cell_accepts_pasted_file_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = str(Path(tmp) / "drawing.pdf")
            Path(pdf_path).write_bytes(b"%PDF-1.4\n")
            dialog = _path_support_CoverSheetDialog(
                _path_support__FakeIconProvider(),
                None,
                _path_support__cover_sheet_data(),
                sources=CoverSheetDialogSources(
                    pdf_page_sizes_fn=lambda _path: [(25.0, 37.0, "")]
                ),
            )
            try:
                item = dialog.plan_tree.topLevelItem(0)
                editor = _path_support__path_editor(dialog, item, 4)
                editor.begin_path_edit()
                editor.setText(f'"{pdf_path}"')
                editor.editingFinished.emit()
                page = _path_support__first_page_update(dialog)
                self.assertEqual(page["image_path"], pdf_path)
                self.assertEqual(page["width"], 25.0)
                self.assertEqual(page["height"], 37.0)
                self.assertEqual(editor.styleSheet(), "")
                self.assertEqual(editor.toolTip(), pdf_path)
                self.assertEqual(editor.text(), "drawing.pdf")
            finally:
                dialog.close()
                dialog.deleteLater()

    def test_cover_sheet_unchanged_missing_pdf_path_preserves_page_index(self):
        missing_path = str(Path(tempfile.gettempdir()) / "missing-indexed-page.pdf")
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            _path_support__cover_sheet_data(image_path=missing_path, page_index=2),
            sources=CoverSheetDialogSources(
                pdf_page_sizes_fn=lambda _path: self.fail(
                    "A missing PDF must not invoke the metadata provider"
                )
            ),
        )
        try:
            item = dialog.plan_tree.topLevelItem(0)
            editor = _path_support__path_editor(dialog, item, 4)
            editor.begin_path_edit()
            editor.setText(missing_path)
            editor.editingFinished.emit()
            self.assertEqual(_path_support__first_page_update(dialog)["index"], 2)
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_cover_sheet_pdf_metadata_cache_tracks_file_signature(self):
        calls = []
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = str(Path(tmp) / "cached.pdf")
            Path(pdf_path).write_bytes(b"%PDF-1.4\n")

            def page_sizes(path):
                calls.append(Path(path).stat().st_size)
                return [(float(calls[-1]), 30.0, "")]

            dialog = _path_support_CoverSheetDialog(
                _path_support__FakeIconProvider(),
                None,
                _path_support__cover_sheet_data(),
                sources=CoverSheetDialogSources(pdf_page_sizes_fn=page_sizes),
            )
            try:
                first = dialog._read_pdf_page_sizes(pdf_path)
                self.assertEqual(dialog._read_pdf_page_sizes(pdf_path), first)
                self.assertEqual(len(calls), 1)
                Path(pdf_path).write_bytes(b"%PDF-1.4\nupdated\n")
                second = dialog._read_pdf_page_sizes(pdf_path)
                self.assertEqual(len(calls), 2)
                self.assertNotEqual(first, second)
            finally:
                dialog.close()
                dialog.deleteLater()

    def test_cover_sheet_sync_metadata_keeps_exact_loaded_signature(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = str(Path(tmp) / "drawing.pdf")
            Path(pdf_path).write_bytes(b"%PDF-1.4\n")
            dialog = _path_support_CoverSheetDialog(
                _path_support__FakeIconProvider(),
                None,
                _path_support__cover_sheet_data(),
                sources=CoverSheetDialogSources(pdf_page_sizes_fn=lambda _path: []),
            )
            loaded = PdfMetadataSnapshot(
                signature=(123, 456),
                page_sizes=((24.0, 36.0, "Page 1"),),
            )
            try:
                with mock.patch.object(
                    dialog._metadata_loader,
                    "load",
                    return_value=loaded,
                ):
                    dialog._on_page_image_changed(
                        "p1",
                        "image_path",
                        pdf_path,
                    )
                row = dialog._page_rows["p1"]
                self.assertEqual(row.metadata_signature, loaded.signature)
                self.assertEqual(row.pdf_page_sizes, loaded.page_sizes)
            finally:
                dialog.close()
                dialog.deleteLater()

    def test_cover_sheet_raster_path_signal_uses_image_dimensions(self):
        with tempfile.TemporaryDirectory() as tmp:
            image_path = str(Path(tmp) / "drawing.png")
            image = QtGui.QImage(960, 480, QtGui.QImage.Format.Format_RGB32)
            image.fill(QtCore.Qt.GlobalColor.white)
            self.assertTrue(image.save(image_path))
            dialog = _path_support_CoverSheetDialog(
                _path_support__FakeIconProvider(),
                None,
                _path_support__cover_sheet_data(),
                sources=CoverSheetDialogSources(
                    pdf_page_sizes_fn=lambda _path: self.fail(
                        "Raster images must not use the PDF page-size provider"
                    )
                ),
            )
            try:
                item = dialog.plan_tree.topLevelItem(0)
                editor = _path_support__path_editor(dialog, item, 4)
                editor.begin_path_edit()
                editor.setText(image_path)
                with mock.patch("sys.excepthook") as exception_hook:
                    editor.editingFinished.emit()
                    QtWidgets.QApplication.processEvents()
                exception_hook.assert_not_called()
                page = _path_support__first_page_update(dialog)
                self.assertEqual(page["image_path"], image_path)
                self.assertAlmostEqual(page["width"], 10.0, delta=0.01)
                self.assertAlmostEqual(page["height"], 5.0, delta=0.01)
                combo = _path_support__index_combo(dialog, item)
                self.assertEqual(combo.count(), 1)
                page_index, width, height = combo.currentData()
                self.assertEqual(page_index, 1)
                self.assertAlmostEqual(width, 10.0, delta=0.01)
                self.assertAlmostEqual(height, 5.0, delta=0.01)
            finally:
                dialog.close()
                dialog.deleteLater()

    def test_cover_sheet_raster_import_uses_image_dimensions(self):
        with tempfile.TemporaryDirectory() as tmp:
            image_path = str(Path(tmp) / "drawing.png")
            image = QtGui.QImage(960, 480, QtGui.QImage.Format.Format_RGB32)
            image.fill(QtCore.Qt.GlobalColor.white)
            self.assertTrue(image.save(image_path))
            dialog = _path_support_CoverSheetDialog(
                _path_support__FakeIconProvider(),
                None,
                _path_support__cover_sheet_data(),
                sources=CoverSheetDialogSources(
                    pdf_page_sizes_fn=lambda _path: self.fail(
                        "Raster imports must not use the PDF page-size provider"
                    )
                ),
            )
            try:
                sizes = dialog._read_import_page_sizes(image_path)
                self.assertEqual(len(sizes), 1)
                self.assertAlmostEqual(sizes[0][0], 10.0, delta=0.01)
                self.assertAlmostEqual(sizes[0][1], 5.0, delta=0.01)
                self.assertEqual(sizes[0][2], "")
            finally:
                dialog.close()
                dialog.deleteLater()

    def test_cover_sheet_pdf_provider_signature_errors_are_not_hidden(self):
        def invalid_provider(_path, _obsolete_page_index):
            return []

        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = str(Path(tmp) / "drawing.pdf")
            Path(pdf_path).write_bytes(b"%PDF-1.4\n")
            dialog = _path_support_CoverSheetDialog(
                _path_support__FakeIconProvider(),
                None,
                _path_support__cover_sheet_data(),
                sources=CoverSheetDialogSources(pdf_page_sizes_fn=invalid_provider),
            )
            try:
                with self.assertRaises(TypeError):
                    dialog._read_pdf_page_sizes(pdf_path)
            finally:
                dialog.close()
                dialog.deleteLater()

    def test_cover_sheet_empty_pdf_result_does_not_retry_same_provider(self):
        calls = []
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = str(Path(tmp) / "unreadable.pdf")
            Path(pdf_path).write_bytes(b"%PDF-1.4\n")
            dialog = _path_support_CoverSheetDialog(
                _path_support__FakeIconProvider(),
                None,
                _path_support__cover_sheet_data(),
                sources=CoverSheetDialogSources(
                    pdf_page_sizes_fn=lambda path: calls.append(path) or []
                ),
            )
            try:
                item = dialog.plan_tree.topLevelItem(0)
                editor = _path_support__path_editor(dialog, item, 4)
                editor.begin_path_edit()
                editor.setText(pdf_path)
                editor.editingFinished.emit()
                self.assertEqual(calls, [pdf_path])
                self.assertEqual(
                    _path_support__first_page_update(dialog)["image_path"], pdf_path
                )
                row = dialog._page_rows["p1"]
                self.assertEqual(row.pdf_page_sizes, ())
                self.assertEqual(
                    dialog._page_index_options("p1"),
                    [("1", (1, None, None), None)],
                )
                self.assertEqual(calls, [pdf_path])
            finally:
                dialog.close()
                dialog.deleteLater()

    def test_cover_sheet_directory_path_is_missing_image_not_pdf(self):
        calls = []
        with tempfile.TemporaryDirectory() as tmp:
            pasted_path = str(Path(tmp)) + os.sep
            dialog = _path_support_CoverSheetDialog(
                _path_support__FakeIconProvider(),
                None,
                _path_support__cover_sheet_data(),
                sources=CoverSheetDialogSources(
                    pdf_page_sizes_fn=lambda path: calls.append(path) or []
                ),
            )
            try:
                item = dialog.plan_tree.topLevelItem(0)
                editor = _path_support__path_editor(dialog, item, 4)
                editor.begin_path_edit()
                editor.setText(f'"{pasted_path}"')
                editor.editingFinished.emit()
                self.assertEqual(
                    _path_support__first_page_update(dialog)["image_path"], pasted_path
                )
                self.assertEqual(editor.styleSheet(), "color: #b00020;")
                self.assertEqual(
                    editor.toolTip(), f"The image file was not found:\n{pasted_path}"
                )
                self.assertEqual(editor.text(), Path(pasted_path).name)
                self.assertEqual(calls, [])
            finally:
                dialog.close()
                dialog.deleteLater()

    def test_cover_sheet_path_browse_and_clear_keep_image_paths_separate(self):
        with tempfile.TemporaryDirectory() as tmp:
            image_path = str(Path(tmp) / "drawing.pdf")
            overlay_path = str(Path(tmp) / "overlay.pdf")
            Path(image_path).write_bytes(b"%PDF-1.4\n")
            Path(overlay_path).write_bytes(b"%PDF-1.4\n")
            dialog = _path_support_CoverSheetDialog(
                _path_support__FakeIconProvider(),
                None,
                _path_support__cover_sheet_data(),
                sources=CoverSheetDialogSources(
                    pdf_page_sizes_fn=lambda _path: [(25.0, 37.0, "")]
                ),
            )
            try:
                item = dialog.plan_tree.topLevelItem(0)
                image_browse, image_clear = _path_support__path_buttons(dialog, item, 4)
                overlay_browse, overlay_clear = _path_support__path_buttons(
                    dialog, item, 5
                )
                with mock.patch.object(
                    QtWidgets.QFileDialog,
                    "getOpenFileName",
                    side_effect=[
                        (image_path, ""),
                        (overlay_path, ""),
                    ],
                ):
                    image_browse.click()
                    overlay_browse.click()
                page = _path_support__first_page_update(dialog)
                self.assertEqual(page["image_path"], image_path)
                self.assertEqual(page["overlay_path"], overlay_path)
                self.assertEqual(
                    _path_support__path_editor(dialog, item, 4).text(), "drawing.pdf"
                )
                self.assertEqual(
                    _path_support__path_editor(dialog, item, 5).text(), "overlay.pdf"
                )
                overlay_clear.click()
                page = _path_support__first_page_update(dialog)
                self.assertEqual(page["image_path"], image_path)
                self.assertEqual(page["overlay_path"], "")
                self.assertEqual(_path_support__path_editor(dialog, item, 5).text(), "")
                image_clear.click()
                page = _path_support__first_page_update(dialog)
                self.assertEqual(page["image_path"], "")
                self.assertEqual(page["overlay_path"], "")
                self.assertEqual(_path_support__path_editor(dialog, item, 4).text(), "")
            finally:
                dialog.close()
                dialog.deleteLater()

    def test_cover_sheet_overlay_on_page_without_original_owns_overlay_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            overlay_path = str(Path(tmp) / "overlay.pdf")
            Path(overlay_path).write_bytes(b"%PDF-1.4\n")
            dialog = _path_support_CoverSheetDialog(
                _path_support__FakeIconProvider(),
                None,
                _path_support__cover_sheet_data(),
                sources=CoverSheetDialogSources(
                    pdf_page_sizes_fn=lambda _path: [(25.0, 37.0, "")]
                ),
            )
            try:
                item = dialog.plan_tree.topLevelItem(0)
                overlay_browse, _overlay_clear = _path_support__path_buttons(
                    dialog, item, 5
                )
                with mock.patch.object(
                    QtWidgets.QFileDialog,
                    "getOpenFileName",
                    return_value=(overlay_path, ""),
                ):
                    overlay_browse.click()
                page_update = _path_support__first_page_update(dialog)
                self.assertEqual(page_update["image_path"], "")
                self.assertEqual(page_update["overlay_path"], overlay_path)
                self.assertEqual(page_update["show_mode"], 1)
                self.assertEqual(item.text(dialog._SHOW_COLUMN), "Overlay")
                self.assertEqual(
                    dialog._show_options("p1"),
                    [("Overlay", 1, None)],
                )
            finally:
                dialog.close()
                dialog.deleteLater()

    def test_clearing_original_from_show_both_row_owns_overlay_mode(self):
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            _path_support__cover_sheet_data(
                image_path=r"C:\Plans\original.pdf",
                overlay_image_path=r"C:\Plans\overlay.pdf",
                show_mode=2,
            ),
        )
        try:
            item = dialog.plan_tree.topLevelItem(0)
            _image_browse, image_clear = _path_support__path_buttons(dialog, item, 4)
            image_clear.click()
            page_update = _path_support__first_page_update(dialog)
            self.assertEqual(page_update["image_path"], "")
            self.assertEqual(page_update["overlay_path"], r"C:\Plans\overlay.pdf")
            self.assertEqual(page_update["show_mode"], 1)
            self.assertEqual(item.text(dialog._SHOW_COLUMN), "Overlay")
            self.assertEqual(
                dialog._show_options("p1"),
                [("Overlay", 1, None)],
            )
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_cover_sheet_cancelled_browse_preserves_current_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            image_path = str(Path(tmp) / "drawing.pdf")
            Path(image_path).write_bytes(b"%PDF-1.4\n")
            dialog = _path_support_CoverSheetDialog(
                _path_support__FakeIconProvider(),
                None,
                _path_support__cover_sheet_data(image_path=image_path),
                sources=CoverSheetDialogSources(
                    pdf_page_sizes_fn=lambda _path: [(25.0, 37.0, "")]
                ),
            )
            try:
                item = dialog.plan_tree.topLevelItem(0)
                image_browse, _image_clear = _path_support__path_buttons(
                    dialog, item, 4
                )
                with mock.patch.object(
                    QtWidgets.QFileDialog,
                    "getOpenFileName",
                    return_value=("", ""),
                ):
                    image_browse.click()
                page = _path_support__first_page_update(dialog)
                self.assertEqual(page["image_path"], image_path)
                self.assertEqual(
                    _path_support__path_editor(dialog, item, 4).text(), "drawing.pdf"
                )
            finally:
                dialog.close()
                dialog.deleteLater()

    def test_nested_authoritative_master_changes_preserve_cover_sheet_context(self):
        for kind in ("employee", "job_status"):
            for operation in (
                "rename",
                "delete_current",
                "delete_sibling",
                "delete_unrelated",
            ):
                with self.subTest(kind=kind, operation=operation):
                    self._check_nested_master_change(kind, operation)

    @staticmethod
    def _nested_master_change_data():
        data = _path_support__cover_sheet_data_with_pages(50)
        data.employees = [
            Employee(uid=uid, first_name=name)
            for uid, name in (("1", "Same"), ("2", "Same"), ("3", "Other"))
        ]
        data.job_statuses = [
            JobStatus(uid=uid, name=name)
            for uid, name in (("1", "Same"), ("2", "Same"), ("3", "Other"))
        ]
        data.estimator_uid = data.job_status_uid = "2"
        return data

    @staticmethod
    def _authoritative_master_save(authoritative, kind, saves):
        def save(changes):
            saves.append(changes)
            authoritative[:] = [
                row for row in authoritative if row.uid not in changes["deleted_uids"]
            ]
            for update in changes["updated"]:
                uid = update.uid if kind == "employee" else update["uid"]
                row = next(row for row in authoritative if row.uid == uid)
                if kind == "employee":
                    row.first_name = update.first_name
                else:
                    row.name = update["name"]
            return {}

        return save

    @staticmethod
    def _rename_nested_master(child, kind):
        if kind == "employee":
            record = next(row for row in child._employees if row.uid == "2")
            record.first_name = "Renamed"
            child._populate(select_uid="2")
        else:
            child.tree.currentItem().setText(1, "Renamed")
        child.accept()

    @staticmethod
    def _delete_nested_master(child, kind, operation):
        uid = {
            "delete_current": "2",
            "delete_sibling": "1",
            "delete_unrelated": "3",
        }[operation]
        column = 0 if kind == "employee" else 1
        item = next(
            child.tree.topLevelItem(i)
            for i in range(child.tree.topLevelItemCount())
            if child.tree.topLevelItem(i).data(column, child._UID_ROLE) == uid
        )
        child.tree.setCurrentItem(item)
        module = "employees_dialog" if kind == "employee" else None
        confirm_path = (
            f"ost_visualizer.presentation.dialogs.{module}.confirm_multi_delete"
            if module
            else "ost_visualizer.presentation.utils.dialog.confirm_multi_delete"
        )
        with mock.patch(
            confirm_path,
            return_value=[(item.text(column), uid)],
        ):
            child._on_delete()
        child.reject()

    def _edit_nested_master(self, dialog, errors, kind, operation):
        child = dialog._active_sub_dialog
        try:
            if operation == "rename":
                self._rename_nested_master(child, kind)
            else:
                self._delete_nested_master(child, kind, operation)
        except BaseException as exc:
            errors.append(exc)
        finally:
            if child.isVisible():
                child.reject()

    def _check_nested_master_change(self, kind, operation):
        data = self._nested_master_change_data()
        authoritative = data.employees if kind == "employee" else data.job_statuses
        saves, reloads, errors = [], [], []
        save = self._authoritative_master_save(authoritative, kind, saves)

        def reload_employees():
            return reloads.append(kind) or (
                list(authoritative),
                data.pay_classes,
            )

        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            data,
            sources=CoverSheetDialogSources(
                save_employees_fn=save,
                save_job_statuses_fn=save,
                reload_employees_fn=reload_employees,
                reload_job_statuses_fn=lambda: (
                    reloads.append(kind) or list(authoritative)
                ),
            ),
        )

        def edit_nested():
            self._edit_nested_master(dialog, errors, kind, operation)

        try:
            dialog.show()
            self.app.processEvents()
            dialog.edit_project_name.setText("Unsaved project")
            dialog.edit_notes.setPlainText("Unsaved notes")
            dialog.plan_tree.setCurrentItem(dialog.plan_tree.topLevelItem(20))
            dialog.plan_tree.topLevelItem(22).setSelected(True)
            dialog.plan_tree.verticalScrollBar().setValue(10)
            selected = list(dialog.plan_tree.selectedItems())
            current = dialog.plan_tree.currentItem()
            scroll = dialog.plan_tree.verticalScrollBar().value()
            QtCore.QTimer.singleShot(0, edit_nested)
            with mock.patch(
                "ost_visualizer.presentation.dialogs.cover_sheet.dialog.show_warning"
            ) as warning:
                if kind == "employee":
                    dialog._btn_employees.click()
                    combo = dialog.combo_estimator
                else:
                    dialog._btn_job_status_picker.click()
                    combo = dialog.combo_job_status
            if errors:
                raise errors[0]
            expected_label = {
                "rename": "Renamed",
                "delete_current": "Unknown (2)",
            }.get(operation, "Same")
            self.assertEqual(combo.currentData(), "2")
            self.assertEqual(combo.currentText(), expected_label)
            self.assertEqual(warning.call_count, int(operation == "delete_current"))
            self.assertEqual(dialog.edit_project_name.text(), "Unsaved project")
            self.assertEqual(dialog.edit_notes.toPlainText(), "Unsaved notes")
            self.assertEqual(dialog.plan_tree.selectedItems(), selected)
            self.assertIs(dialog.plan_tree.currentItem(), current)
            self.assertEqual(dialog.plan_tree.verticalScrollBar().value(), scroll)
            self.assertEqual(len(saves), 1)
            self.assertEqual(reloads, [kind] * 2)
        finally:
            dialog.close()
            dialog.deleteLater()
            # processEvents() alone does not deliver DeferredDelete in
            # this synchronous test runner. Release this dialog's
            # children too, including the nested picker's focus owner.
            QtCore.QCoreApplication.sendPostedEvents(
                dialog, QtCore.QEvent.Type.DeferredDelete
            )

    def test_nested_picker_cancel_preserves_cover_sheet_combo_and_page_drafts(self):
        for kind in ("employee", "job_status"):
            for draft in ("Typed unsaved value", ""):
                with self.subTest(kind=kind, draft=draft):
                    data = _path_support__cover_sheet_data_with_pages(50)
                    data.employees = [
                        Employee(uid="1", first_name="Alice"),
                        Employee(uid="2", first_name="Alice"),
                    ]
                    data.estimator_uid = "2"
                    data.job_statuses = [
                        JobStatus(uid="1", name="Open"),
                        JobStatus(uid="2", name="Open"),
                    ]
                    data.job_status_uid = "2"
                    reloads = []
                    dialog = _path_support_CoverSheetDialog(
                        _path_support__FakeIconProvider(),
                        None,
                        data,
                        sources=CoverSheetDialogSources(
                            reload_employees_fn=lambda *, data=data, reloads=reloads: (
                                reloads.append("employee")
                                or (list(data.employees), data.pay_classes)
                            ),
                            reload_job_statuses_fn=lambda *, data=data, reloads=reloads: (
                                reloads.append("job_status") or list(data.job_statuses)
                            ),
                        ),
                    )
                    errors = []

                    def cancel_nested(*, dialog=dialog, errors=errors):
                        child = dialog._active_sub_dialog
                        try:
                            child.tree.setCurrentItem(child.tree.topLevelItem(0))
                        except BaseException as exc:
                            errors.append(exc)
                        finally:
                            child.reject()

                    try:
                        dialog.show()
                        self.app.processEvents()
                        combo = (
                            dialog.combo_estimator
                            if kind == "employee"
                            else dialog.combo_job_status
                        )
                        combo.setEditText(draft)
                        original_uid = combo.currentData()
                        dialog.edit_project_name.setText("Unsaved project")
                        dialog.edit_notes.setPlainText("Unsaved notes")
                        dialog.plan_tree.setCurrentItem(
                            dialog.plan_tree.topLevelItem(20)
                        )
                        dialog.plan_tree.topLevelItem(22).setSelected(True)
                        dialog.plan_tree.verticalScrollBar().setValue(10)
                        selected = list(dialog.plan_tree.selectedItems())
                        current = dialog.plan_tree.currentItem()
                        scroll = dialog.plan_tree.verticalScrollBar().value()
                        QtCore.QTimer.singleShot(0, cancel_nested)
                        if kind == "employee":
                            dialog._btn_employees.click()
                        else:
                            dialog._btn_job_status_picker.click()
                        if errors:
                            raise errors[0]
                        self.assertEqual(combo.currentText(), draft)
                        self.assertEqual(combo.currentData(), original_uid)
                        self.assertEqual(
                            dialog.edit_project_name.text(), "Unsaved project"
                        )
                        self.assertEqual(
                            dialog.edit_notes.toPlainText(), "Unsaved notes"
                        )
                        self.assertEqual(dialog.plan_tree.selectedItems(), selected)
                        self.assertIs(dialog.plan_tree.currentItem(), current)
                        self.assertEqual(
                            dialog.plan_tree.verticalScrollBar().value(), scroll
                        )
                        self.assertEqual(reloads, [kind] * 2)
                    finally:
                        dialog.close()
                        dialog.deleteLater()
                        QtCore.QCoreApplication.sendPostedEvents(
                            dialog, QtCore.QEvent.Type.DeferredDelete
                        )

    def test_job_status_picker_reselects_duplicate_name_by_uid(self):
        data = _path_support__cover_sheet_data()
        data.job_status_uid = "1"
        data.job_statuses = [
            JobStatus(uid="1", name="Open"),
            JobStatus(uid="2", name="Open"),
        ]

        class AcceptedJobStatusesDialog:
            def __init__(self, *_args, **_call_options):
                pass

            def exec(self):
                return QtWidgets.QDialog.DialogCode.Accepted

            def get_result(self):
                return PickerDialogResult(
                    selected_uid="2",
                    items=list(data.job_statuses),
                )

            def cleanup(self):
                pass

            def deleteLater(self):
                pass

        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            data,
            sources=CoverSheetDialogSources(
                reload_job_statuses_fn=lambda: list(data.job_statuses)
            ),
        )
        try:
            module = importlib.import_module(
                "ost_visualizer.presentation.dialogs.cover_sheet.dialog"
            )

            with mock.patch.object(
                module,
                "JobStatusesDialog",
                AcceptedJobStatusesDialog,
            ):
                dialog._open_job_statuses_dialog()
            self.assertEqual(dialog.combo_job_status.currentData(), "2")
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_cover_sheet_rejects_typed_ambiguous_master_name(self):
        data = _path_support__cover_sheet_data()
        data.job_statuses = [
            JobStatus(uid="1", name="Open"),
            JobStatus(uid="2", name="Open"),
        ]
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(), None, data
        )
        try:
            dialog.combo_job_status.setCurrentIndex(-1)
            dialog.combo_job_status.setEditText("Open")
            with mock.patch(
                "ost_visualizer.presentation.dialogs.cover_sheet.dialog.show_warning"
            ) as warning:
                dialog._on_ok()
            self.assertNotEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
            warning.assert_called_once()
            self.assertIn("matches more than one item", warning.call_args.args[2])
        finally:
            dialog.close()
            dialog.deleteLater()


class CoverSheetDialogGetUpdatesTests(_DialogCoverSheetPathFixture):
    """CoverSheetDialog.get_updates."""

    def test_cover_sheet_startup_virtualizes_combo_columns_without_pdf_reads(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = str(Path(tmp) / "shared.pdf")
            Path(pdf_path).write_bytes(b"%PDF-1.4\n")
            for page_count in (10, 100, 500, 1000):
                data = _path_support__cover_sheet_data(
                    image_path=pdf_path,
                    multi_page_count=1,
                )
                template = data.pages_without_folder[0]
                data.pages_without_folder = []
                for index in range(page_count):
                    page = deepcopy(template)
                    page.uid = f"p{index}"
                    page.sheet_no = str(index + 1)
                    data.pages_without_folder.append(page)
                workspace = _path_support__FakeWorkspaceStateModel()
                dialog = _path_support_CoverSheetDialog(
                    _path_support__FakeIconProvider(),
                    None,
                    data,
                    sources=CoverSheetDialogSources(
                        pdf_page_sizes_fn=lambda _path: self.fail(
                            "Dialog startup must not read PDF metadata"
                        )
                    ),
                    workspace_state_model=workspace,
                )
                try:
                    self.assertLessEqual(
                        len(dialog.findChildren(QtWidgets.QComboBox)),
                        10,
                    )
                    for row in (0, page_count - 1):
                        item = dialog.plan_tree.topLevelItem(row)
                        for column in (2, 3, 6, 7):
                            self.assertIsNone(dialog.plan_tree.itemWidget(item, column))
                    self.assertEqual(
                        len(dialog.get_updates()["pages"]),
                        page_count,
                    )
                    self.assertEqual(workspace.update_count, 0)
                finally:
                    dialog.close()
                    dialog.deleteLater()
                    QtWidgets.QApplication.processEvents()

    def test_cover_sheet_image_path_signal_accepts_multi_page_size_records(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = str(Path(tmp) / "multi-page.pdf")
            Path(pdf_path).write_bytes(b"%PDF-1.4\n")
            dialog = _path_support_CoverSheetDialog(
                _path_support__FakeIconProvider(),
                None,
                _path_support__cover_sheet_data(),
                sources=CoverSheetDialogSources(
                    pdf_page_sizes_fn=lambda _path: [
                        (25.0, 37.0, "Sheet A"),
                        (31.0, 43.0, "Sheet B"),
                    ]
                ),
            )
            try:
                item = dialog.plan_tree.topLevelItem(0)
                editor = _path_support__path_editor(dialog, item, 4)
                editor.begin_path_edit()
                editor.setText(pdf_path)
                with mock.patch("sys.excepthook") as exception_hook:
                    editor.editingFinished.emit()
                    QtWidgets.QApplication.processEvents()
                exception_hook.assert_not_called()
                pages = dialog.get_updates()["pages"]
                self.assertEqual(
                    [
                        (
                            page["name"],
                            page["index"],
                            page["width"],
                            page["height"],
                            page["image_path"],
                        )
                        for page in pages
                    ],
                    [
                        ("Level 1", 1, 25.0, 37.0, pdf_path),
                        # The added page takes its PDF page label, as on the
                        # Import path (the label was ignored here before).
                        ("Sheet B", 2, 31.0, 43.0, pdf_path),
                    ],
                )
                for row in range(dialog.plan_tree.topLevelItemCount()):
                    combo = _path_support__index_combo(
                        dialog, dialog.plan_tree.topLevelItem(row)
                    )
                    self.assertEqual(combo.count(), 2)
                    self.assertEqual(
                        [combo.itemText(index) for index in range(combo.count())],
                        ["1", "2"],
                    )
                    self.assertEqual(
                        [
                            combo.itemData(
                                index,
                                QtCore.Qt.ItemDataRole.ToolTipRole,
                            )
                            for index in range(combo.count())
                        ],
                        ["Sheet A", "Sheet B"],
                    )
            finally:
                dialog.close()
                dialog.deleteLater()

    def test_cover_sheet_reselecting_same_pdf_does_not_duplicate_page_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = str(Path(tmp) / "multi-page.pdf")
            Path(pdf_path).write_bytes(b"%PDF-1.4\n")
            dialog = _path_support_CoverSheetDialog(
                _path_support__FakeIconProvider(),
                None,
                _path_support__cover_sheet_data(),
                sources=CoverSheetDialogSources(
                    pdf_page_sizes_fn=lambda _path: [
                        (25.0, 37.0, "Sheet A"),
                        (31.0, 43.0, "Sheet B"),
                    ]
                ),
            )
            try:
                editor = _path_support__path_editor(
                    dialog, dialog.plan_tree.topLevelItem(0), 4
                )
                for _ in range(2):
                    editor.begin_path_edit()
                    editor.setText(pdf_path)
                    editor.editingFinished.emit()
                pages = dialog.get_updates()["pages"]
                self.assertEqual(len(pages), 2)
                self.assertEqual(
                    [(page["index"], page["image_path"]) for page in pages],
                    [(1, pdf_path), (2, pdf_path)],
                )
            finally:
                dialog.close()
                dialog.deleteLater()

    def test_cover_sheet_save_preserves_selected_duplicate_master_uids(self):
        data = _path_support__cover_sheet_data()
        data.job_status_uid = "2"
        data.estimator_uid = "12"
        data.job_statuses = [
            JobStatus(uid="1", name="Open"),
            JobStatus(uid="2", name="Open"),
        ]
        data.employees = [
            Employee(uid="11", first_name="Alex", last_name="Smith"),
            Employee(uid="12", first_name="Alex", last_name="Smith"),
        ]
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(), None, data
        )
        try:
            updates = dialog.get_updates()
            self.assertEqual(updates["job_status_uid"], 2)
            self.assertEqual(updates["estimator_uid"], 12)
        finally:
            dialog.close()
            dialog.deleteLater()


class CoverSheetDialogDeleteSelectedTests(_DialogCoverSheetPathFixture):
    """CoverSheetDialog._delete_selected."""

    def test_cover_sheet_removed_row_rejects_pending_pdf_metadata_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf_path = str(Path(tmp) / "removed.pdf")
            Path(pdf_path).write_bytes(b"%PDF-1.4\n")
            pool = _path_support__ManualRunnablePool()
            dialog = _path_support_CoverSheetDialog(
                _path_support__FakeIconProvider(),
                None,
                _path_support__cover_sheet_data(image_path=pdf_path),
                sources=CoverSheetDialogSources(
                    pdf_page_sizes_fn=lambda _path: [(42.0, 30.0, "Late")],
                    pdf_metadata_pool=pool,
                ),
            )
            try:
                item = dialog.plan_tree.topLevelItem(0)
                delegate = dialog.plan_tree.itemDelegateForColumn(6)
                self.assertIsNone(
                    delegate.createEditor(
                        dialog.plan_tree.viewport(),
                        QtWidgets.QStyleOptionViewItem(),
                        dialog.plan_tree.indexFromItem(item, 6),
                    )
                )
                item.setSelected(True)
                dialog._delete_selected()
                self.assertNotIn("p1", dialog._page_rows)
                self.assertEqual(dialog._deleted_page_uids, ["p1"])
                self.assertEqual(set(dialog._page_rows), {"new_0"})
                pool.run_next()
                self.assertNotIn("p1", dialog._page_rows)
                self.assertEqual(set(dialog._page_rows), {"new_0"})
                self.assertIsNone(dialog._page_rows["new_0"].pdf_page_sizes)
                self.assertEqual(
                    [page["uid"] for page in dialog.get_updates()["pages"]], [None]
                )
            finally:
                dialog.reject()
                dialog.deleteLater()

    def test_cover_sheet_page_and_folder_with_same_uid_remain_typed(self):
        data = _path_support__cover_sheet_data()
        page = data.pages_without_folder[0]
        page.uid = "shared"
        data.folders["shared"] = CoverSheetFolder(uid="shared", name="Folder")
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(), None, data
        )
        try:
            page_item = dialog._page_items["shared"]
            folder_item = dialog._folder_items["shared"]
            self.assertEqual(page_item.data(0, dialog._ITEM_ROLE), ("page", "shared"))
            self.assertEqual(
                folder_item.data(0, dialog._ITEM_ROLE), ("folder", "shared")
            )
            dialog.plan_tree.setCurrentItem(page_item)
            dialog._delete_selected()
            self.assertIn("shared", dialog._folder_items)
            self.assertNotIn("shared", dialog._page_items)
            self.assertEqual(dialog.get_updates()["deleted_page_uids"], ["shared"])
            self.assertEqual(dialog.get_updates()["deleted_folder_uids"], [])
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_cover_sheet_page_delete_decline_skips_page_and_continues(self):
        data = _path_support__cover_sheet_data()
        data.pages_without_folder.extend(
            [
                CoverSheetPage(
                    uid="p2",
                    sheet_no="A102",
                    name="Level 2",
                    width=42.0,
                    height=30.0,
                    scale_factor1=0.125,
                    scale_factor2=12.0,
                    image_path="",
                    overlay_image_path="",
                    index=2,
                    show_mode=0,
                ),
                CoverSheetPage(
                    uid="p3",
                    sheet_no="A103",
                    name="Level 3",
                    width=42.0,
                    height=30.0,
                    scale_factor1=0.125,
                    scale_factor2=12.0,
                    image_path="",
                    overlay_image_path="",
                    index=3,
                    show_mode=0,
                ),
            ]
        )
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            data,
            sources=CoverSheetDialogSources(pages_requiring_delete_confirmation={"p2"}),
        )
        try:
            for idx in range(3):
                dialog.plan_tree.topLevelItem(idx).setSelected(True)
            with mock.patch(
                "ost_visualizer.presentation.dialogs.cover_sheet.dialog."
                "confirm_delete_page_with_contents",
                return_value=False,
            ) as confirm:
                dialog._delete_selected()
            self.assertEqual(confirm.call_count, 1)
            self.assertEqual(dialog._deleted_page_uids, ["p1", "p3"])
            remaining = [
                dialog.plan_tree.topLevelItem(idx).data(0, dialog._ITEM_ROLE)[1]
                for idx in range(dialog.plan_tree.topLevelItemCount())
            ]
            self.assertEqual(remaining, ["p2"])
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_cover_sheet_page_delete_never_deletes_external_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "drawing.pdf"
            original = b"%PDF-1.4\nuser-owned drawing\n"
            source.write_bytes(original)
            data = _path_support__cover_sheet_data_with_pages(2)
            for page in data.pages_without_folder:
                page.image_path = str(source)
            dialog = _path_support_CoverSheetDialog(
                _path_support__FakeIconProvider(), None, data
            )
            try:
                dialog.plan_tree.setCurrentItem(dialog._page_items["p1"])
                dialog._delete_selected()
                self.assertEqual(dialog._deleted_page_uids, ["p1"])
                self.assertTrue(source.is_file())
                self.assertEqual(source.read_bytes(), original)
            finally:
                dialog.close()
                dialog.deleteLater()

    def test_cover_sheet_bulk_delete_closes_without_modal_or_input_residue(self):
        data = _path_support__cover_sheet_data()
        data.pages_without_folder = [
            CoverSheetPage(
                uid=str(index),
                sheet_no=f"A{index:03d}",
                name=f"Page {index}",
                width=42.0,
                height=30.0,
                scale_factor1=0.125,
                scale_factor2=12.0,
                image_path=f"C:/Plans/{index}.pdf",
                overlay_image_path="",
                index=1,
                show_mode=0,
            )
            for index in range(1, 226)
        ]
        parent = QtWidgets.QWidget()
        parent.show()
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(), parent, data
        )

        def delete_and_accept():
            dialog.plan_tree.selectAll()
            dialog._delete_selected()
            dialog.accept()

        try:
            QtCore.QTimer.singleShot(0, delete_and_accept)
            result = dialog.exec()
            self.app.processEvents()
            visible_modals = [
                widget
                for widget in self.app.topLevelWidgets()
                if widget.isModal() and widget.isVisible()
            ]
            self.assertEqual(result, QtWidgets.QDialog.DialogCode.Accepted)
            self.assertEqual(len(dialog._deleted_page_uids), 225)
            self.assertEqual(dialog.plan_tree.topLevelItemCount(), 1)
            self.assertTrue(parent.isEnabled())
            self.assertIsNone(self.app.activeModalWidget())
            self.assertEqual(visible_modals, [])
            self.assertIsNone(self.app.overrideCursor())
        finally:
            dialog.deleteLater()
            parent.close()
            parent.deleteLater()


class CoverSheetDialogAddNewFolderTests(_DialogCoverSheetPathFixture):
    """CoverSheetDialog._add_new_folder."""

    def test_cover_sheet_new_folder_node_uses_folder_icon(self):
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(), None, _path_support__cover_sheet_data()
        )
        try:
            dialog._add_new_folder()
            folder_item = dialog.plan_tree.topLevelItem(0)
            data = folder_item.data(0, dialog._ITEM_ROLE)
            self.assertEqual(data[0], "new_folder")
            self.assertFalse(folder_item.icon(0).isNull())
            self.assertEqual(
                folder_item.icon(0).cacheKey(),
                IconManager.icon(IconId.FOLDER).cacheKey(),
            )
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_cover_sheet_new_root_folder_uses_reopen_folder_order(self):
        data = _path_support__cover_sheet_data()
        data.folders["z1"] = CoverSheetFolder(uid="z1", name="Zulu")
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(), None, data
        )
        try:
            self.assertEqual(_path_support__top_level_labels(dialog), ["Zulu", "A101"])
            dialog._add_new_folder()
            self.assertEqual(
                _path_support__top_level_labels(dialog),
                [COVER_SHEET_DIALOG_LABEL_NEW_FOLDER, "Zulu", "A101"],
            )
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_new_folders_get_their_own_uid_nest_in_new_folders_and_can_be_edited(self):
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(), None, _path_support__cover_sheet_data()
        )
        try:
            dialog.plan_tree.setCurrentItem(dialog.plan_tree.topLevelItem(0))
            dialog._add_new_folder()
            first, _parent = dialog._new_folder_items["new_folder_0"]
            self.assertIsNone(first.parent())
            dialog.plan_tree.setCurrentItem(first)
            with mock.patch.object(dialog.plan_tree, "editItem") as edit:
                dialog._add_new_folder()
            edit.assert_called_once_with(first.child(0), 0)
            self.assertEqual(
                [
                    (folder["local_uid"], folder["parent_uid"])
                    for folder in dialog.get_updates()["new_folders"]
                ],
                [("new_folder_0", None), ("new_folder_1", "new_folder_0")],
            )
            for uid, (item, _parent) in dialog._new_folder_items.items():
                with self.subTest(uid=uid):
                    self.assertTrue(item.flags() & QtCore.Qt.ItemFlag.ItemIsEditable)
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_cover_sheet_new_child_folder_stays_before_child_pages(self):
        data = _path_support__cover_sheet_data()
        parent = CoverSheetFolder(uid="f1", name="Plans")
        parent.pages.append(
            CoverSheetPage(
                uid="p2",
                sheet_no="A102",
                name="Level 2",
                width=42.0,
                height=30.0,
                scale_factor1=0.125,
                scale_factor2=12.0,
                image_path="",
                overlay_image_path="",
                index=2,
                show_mode=0,
            )
        )
        data.folders["f1"] = parent
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(), None, data
        )
        try:
            folder_item = dialog.plan_tree.topLevelItem(0)
            dialog.plan_tree.setCurrentItem(folder_item)
            folder_item.setSelected(True)
            dialog._add_new_folder()
            self.assertEqual(
                _path_support__child_labels(folder_item),
                [COVER_SHEET_DIALOG_LABEL_NEW_FOLDER, "A102"],
            )
            self.assertEqual(
                dialog.get_updates()["new_folders"],
                [
                    {
                        "local_uid": "new_folder_0",
                        "name": COVER_SHEET_DIALOG_LABEL_NEW_FOLDER,
                        "parent_uid": "f1",
                    }
                ],
            )
        finally:
            dialog.close()
            dialog.deleteLater()


class CoverSheetDialogPopulateImportedPagesTests(_DialogCoverSheetPathFixture):
    """CoverSheetDialog._populate_imported_pages."""

    def test_cover_sheet_imported_image_pages_keep_visual_sequence(self):
        data = _path_support__cover_sheet_data()
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(), None, data
        )
        try:
            dialog._populate_imported_pages(
                [("C:/Plans/A102.pdf", [(42.0, 30.0, ""), (42.0, 30.0, "")])]
            )
            labels = [
                dialog.plan_tree.topLevelItem(index).text(1)
                for index in range(dialog.plan_tree.topLevelItemCount())
            ]
            self.assertEqual(labels, ["Level 1", "A102.pdf (1)", "A102.pdf (2)"])
            self.assertEqual(
                [
                    (page["name"], page["sequence"])
                    for page in dialog.get_updates()["pages"]
                ],
                [("Level 1", 1), ("A102.pdf (1)", 2), ("A102.pdf (2)", 3)],
            )
            self.assertEqual(
                [page["sheet_no"] for page in dialog.get_updates()["pages"]],
                ["A101", "00001", "00002"],
            )
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_cover_sheet_import_inserts_ordered_block_after_selected_page(self):
        data = _path_support__cover_sheet_data_with_pages()
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(), None, data
        )
        try:
            dialog.plan_tree.setCurrentItem(dialog._page_items["p2"])
            dialog._populate_imported_pages(
                [
                    ("C:/Plans/A.pdf", [(42.0, 30.0, ""), (42.0, 30.0, "")]),
                    ("C:/Plans/B.png", [(42.0, 30.0, "")]),
                ]
            )
            names = [page["name"] for page in dialog.get_updates()["pages"]]
            self.assertEqual(
                names,
                [
                    "Page 1",
                    "Page 2",
                    "A.pdf (1)",
                    "A.pdf (2)",
                    "B.png",
                    "Page 3",
                ],
            )
            self.assertEqual(
                [page["sequence"] for page in dialog.get_updates()["pages"]],
                [1, 2, 3, 4, 5, 6],
            )
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_cover_sheet_import_skips_empty_sources_without_reordering_successes(self):
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            _path_support__cover_sheet_data_with_pages(),
        )
        try:
            dialog.plan_tree.setCurrentItem(dialog._page_items["p2"])
            dialog._populate_imported_pages(
                [
                    ("C:/Plans/Skipped.pdf", []),
                    ("C:/Plans/A.png", [(42.0, 30.0, "")]),
                    ("C:/Plans/AlsoSkipped.pdf", []),
                    ("C:/Plans/B.png", [(42.0, 30.0, "")]),
                ]
            )
            self.assertEqual(
                [page["name"] for page in dialog.get_updates()["pages"]],
                ["Page 1", "Page 2", "A.png", "B.png", "Page 3"],
            )
        finally:
            dialog.close()
            dialog.deleteLater()


class CoverSheetDialogImportedPageNamingTests(_DialogCoverSheetPathFixture):
    """Options > Preferences > Name imported PDF pages: the extracted page name
    (default) or the file name, on both import paths."""

    def _dialog(self, mode_holder=None):
        options = {}
        if mode_holder is not None:
            options["sources"] = CoverSheetDialogSources(
                pdf_page_naming_fn=lambda: mode_holder[0]
            )
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            _path_support__cover_sheet_data_with_pages(),
            **options,
        )
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        return dialog

    @staticmethod
    def _names(dialog):
        return [page["name"] for page in dialog.get_updates()["pages"]]

    LABELLED: ClassVar[list] = [
        ("C:/Plans/A102.pdf", [(42.0, 30.0, "S-1"), (42.0, 30.0, "S-2")])
    ]

    def test_the_default_keeps_the_extracted_page_names(self):
        dialog = self._dialog()
        dialog._populate_imported_pages(self.LABELLED)
        self.assertEqual(self._names(dialog)[-2:], ["S-1", "S-2"])

    def test_file_name_mode_names_pages_after_the_file(self):
        dialog = self._dialog(["file_name"])
        dialog._populate_imported_pages(
            [*self.LABELLED, ("C:/Plans/B.png", [(42.0, 30.0, "")])]
        )
        self.assertEqual(self._names(dialog)[-3:], ["A102 (1)", "A102 (2)", "B"])

    def test_switching_the_option_between_imports_affects_only_new_pages(self):
        mode = ["extracted"]
        dialog = self._dialog(mode)
        dialog._populate_imported_pages(self.LABELLED)
        mode[0] = "file_name"
        dialog._populate_imported_pages(self.LABELLED)
        self.assertEqual(
            self._names(dialog),
            ["Page 1", "Page 2", "Page 3", "S-1", "S-2", "A102 (1)", "A102 (2)"],
        )

    def test_a_long_or_blank_label_gives_a_name_the_database_accepts(self):
        dialog = self._dialog()
        dialog._populate_imported_pages(
            [("C:/Plans/A.pdf", [(42.0, 30.0, "L" * 300), (42.0, 30.0, "   ")])]
        )
        self.assertEqual(self._names(dialog)[-2:], ["L" * 255, "A.pdf (2)"])

    def test_equal_labels_give_equal_names_on_both_import_paths(self):
        labelled = [(42.0, 30.0, "S-1"), (42.0, 30.0, "S\x00-1"), (42.0, 30.0, "S-1")]
        imported = self._dialog()
        imported._populate_imported_pages([("C:/Plans/A.pdf", labelled)])
        self.assertEqual(self._names(imported)[-3:], ["S-1", "S-1", "S-1"])
        expanded = self._dialog()
        expanded._add_missing_multipage_rows(
            expanded._page_items["p2"], "C:/Plans/E.pdf", labelled
        )
        self.assertEqual(self._names(expanded)[2:4], ["S-1", "S-1"])

    def test_a_multipage_expansion_follows_the_same_rule(self):
        dialog = self._dialog(["file_name"])
        dialog._add_missing_multipage_rows(
            dialog._page_items["p2"],
            "C:/Plans/Expanded.pdf",
            [(42.0, 30.0, "E-1"), (42.0, 30.0, "E-2"), (42.0, 30.0, "E-3")],
        )
        self.assertEqual(self._names(dialog)[2:4], ["Expanded (2)", "Expanded (3)"])
        extracted = self._dialog()
        extracted._add_missing_multipage_rows(
            extracted._page_items["p2"],
            "C:/Plans/Expanded.pdf",
            [(42.0, 30.0, "E-1"), (42.0, 30.0, "E-2"), (42.0, 30.0, "")],
        )
        self.assertEqual(self._names(extracted)[2:4], ["E-2", "Expanded.pdf (3)"])

    def test_a_corrupt_pdf_is_named_after_its_file_in_both_modes(self):
        for mode, expected in (("extracted", "Broken.pdf"), ("file_name", "Broken")):
            with self.subTest(mode=mode):
                dialog = self._dialog([mode])
                dialog._read_pdf_page_sizes = lambda _path: []
                sizes = dialog._read_import_page_sizes("C:/Plans/Broken.pdf")
                dialog._populate_imported_pages([("C:/Plans/Broken.pdf", sizes)])
                self.assertEqual(self._names(dialog)[-1], expected)

    def test_a_failed_page_size_read_is_logged_once_and_adds_no_page(self):
        dialog = self._dialog()
        before = self._names(dialog)
        error = RuntimeError("size read failed")

        def failing_read(_path):
            raise error

        dialog._read_import_page_sizes = failing_read
        with (
            patch.object(
                QtWidgets.QFileDialog,
                "getOpenFileNames",
                return_value=(["C:/Plans/A.pdf"], ""),
            ),
            self.assertLogs(level="DEBUG") as captured,
        ):
            logging.getLogger(__name__).debug("capture start")
            dialog._import_image_pages()
        problems = [r for r in captured.records if r.levelno >= logging.WARNING]
        self.assertEqual(len(problems), 1)
        (record,) = problems
        self.assertEqual(record.levelno, logging.ERROR)
        self.assertIs(record.exc_info[1], error)
        self.assertEqual(
            record.getMessage(),
            "Cover sheet page-size read worker raised: size read failed",
        )
        self.assertEqual(self._names(dialog), before)


class CoverSheetDialogAddNewPageTests(_DialogCoverSheetPathFixture):
    """CoverSheetDialog._add_new_page."""

    def test_cover_sheet_new_page_inserts_after_selected_root_page(self):
        data = _path_support__cover_sheet_data_with_pages(5)
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(), None, data
        )
        try:
            dialog.plan_tree.setCurrentItem(dialog._page_items["p2"])
            dialog._add_new_page()
            tree_order = [
                dialog.plan_tree.topLevelItem(index).data(0, dialog._ITEM_ROLE)[1]
                for index in range(dialog.plan_tree.topLevelItemCount())
            ]
            self.assertEqual(tree_order, ["p1", "p2", "new_0", "p3", "p4", "p5"])
            self.assertEqual(
                [
                    (page["uid"], page["sequence"])
                    for page in dialog.get_updates()["pages"]
                ],
                [
                    ("p1", 1),
                    ("p2", 2),
                    (None, 3),
                    ("p3", 4),
                    ("p4", 5),
                    ("p5", 6),
                ],
            )
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_cover_sheet_new_page_handles_first_last_and_no_selection(self):
        for selected_uid, expected_order in (
            ("p1", ["p1", "new_0", "p2", "p3"]),
            ("p3", ["p1", "p2", "p3", "new_0"]),
            (None, ["p1", "p2", "p3", "new_0"]),
        ):
            with self.subTest(selected_uid=selected_uid):
                data = _path_support__cover_sheet_data_with_pages()
                dialog = _path_support_CoverSheetDialog(
                    _path_support__FakeIconProvider(), None, data
                )
                try:
                    if selected_uid is not None:
                        dialog.plan_tree.setCurrentItem(
                            dialog._page_items[selected_uid]
                        )
                    dialog._add_new_page()
                    self.assertEqual(
                        [
                            dialog.plan_tree.topLevelItem(index).data(
                                0, dialog._ITEM_ROLE
                            )[1]
                            for index in range(dialog.plan_tree.topLevelItemCount())
                        ],
                        expected_order,
                    )
                finally:
                    dialog.close()
                    dialog.deleteLater()

    def test_cover_sheet_multiple_selection_inserts_after_explicit_current_page(self):
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            _path_support__cover_sheet_data_with_pages(),
        )
        try:
            first = dialog._page_items["p1"]
            last = dialog._page_items["p3"]
            first.setSelected(True)
            last.setSelected(True)
            dialog.plan_tree.setCurrentItem(first)
            last.setSelected(True)
            self.assertEqual(len(dialog.plan_tree.selectedItems()), 2)
            dialog._add_new_page()
            self.assertEqual(
                [
                    dialog.plan_tree.topLevelItem(index).data(0, dialog._ITEM_ROLE)[1]
                    for index in range(dialog.plan_tree.topLevelItemCount())
                ],
                ["p1", "new_0", "p2", "p3"],
            )
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_cover_sheet_ambiguous_multiple_selection_falls_back_to_root_append(self):
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            _path_support__cover_sheet_data_with_pages(),
        )
        try:
            dialog.plan_tree.setCurrentItem(None)
            dialog._page_items["p1"].setSelected(True)
            dialog._page_items["p3"].setSelected(True)
            self.assertEqual(len(dialog.plan_tree.selectedItems()), 2)
            dialog._add_new_page()
            self.assertEqual(
                [
                    dialog.plan_tree.topLevelItem(index).data(0, dialog._ITEM_ROLE)[1]
                    for index in range(dialog.plan_tree.topLevelItemCount())
                ],
                ["p1", "p2", "p3", "new_0"],
            )
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_cover_sheet_folder_selection_appends_and_nested_page_inserts_after(self):
        data = _path_support__cover_sheet_data()
        template = data.pages_without_folder.pop()
        page_1 = deepcopy(template)
        page_1.uid = "p1"
        page_1.sheet_no = "A101"
        page_1.name = "Page 1"
        page_2 = deepcopy(template)
        page_2.uid = "p2"
        page_2.sheet_no = "A102"
        page_2.name = "Page 2"
        nested_page_1 = deepcopy(template)
        nested_page_1.uid = "p3"
        nested_page_1.sheet_no = "A103"
        nested_page_1.name = "Nested 1"
        nested_page_2 = deepcopy(template)
        nested_page_2.uid = "p4"
        nested_page_2.sheet_no = "A104"
        nested_page_2.name = "Nested 2"
        nested = CoverSheetFolder(
            uid="f2",
            name="Nested",
            pages=[nested_page_1, nested_page_2],
        )
        data.folders["f1"] = CoverSheetFolder(
            uid="f1",
            name="Plans",
            subfolders={"f2": nested},
            pages=[page_1, page_2],
        )
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(), None, data
        )
        try:
            root_folder = dialog._folder_items["f1"]
            dialog.plan_tree.setCurrentItem(root_folder)
            dialog._add_new_page()
            self.assertEqual(
                _path_support__child_labels(root_folder),
                ["Nested", "A101", "A102", "00001"],
            )
            nested_folder = dialog._folder_items["f2"]
            dialog.plan_tree.setCurrentItem(dialog._page_items["p3"])
            dialog._add_new_page()
            self.assertEqual(
                _path_support__child_labels(nested_folder),
                ["A103", "00002", "A104"],
            )
            page_updates = dialog.get_updates()["pages"]
            self.assertEqual(
                [
                    page["folder_uid"]
                    for page in page_updates
                    if page["sheet_no"] == "00002"
                ],
                ["f2"],
            )
        finally:
            dialog.close()
            dialog.deleteLater()


class CoverSheetDialogOpenBidAreasDialogTests(_DialogCoverSheetPathFixture):
    """CoverSheetDialog._open_bid_areas_dialog."""

    def test_cover_sheet_bid_areas_dialog_refreshes_once_after_saved_changes(self):
        captured = {}
        refresh_calls = []

        class CapturingAreasDialog:
            def __init__(self, *args, **call_options):
                dialog_options = bound_call_options(
                    BidAreasDialog.__init__, *args, **call_options
                )
                save_callbacks = dialog_options.pop("save_callbacks")
                on_saved_fn = save_callbacks.on_saved_fn
                del dialog_options["used_uids_fn"]
                captured.update(dialog_options)
                captured["save_fn"] = save_callbacks.save_fn
                captured["save_async_fn"] = save_callbacks.save_async_fn
                if on_saved_fn is not None:
                    captured["on_saved_fn"] = on_saved_fn

            def exec(self):
                return QtWidgets.QDialog.DialogCode.Rejected

            def cleanup(self):
                pass

            def has_saved_changes(self):
                return True

            def deleteLater(self):
                pass

        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            _path_support__cover_sheet_data(),
            sources=CoverSheetDialogSources(
                reload_bid_areas_fn=list,
                save_bid_areas_fn=lambda _changes: {},
                get_used_area_uids_fn=set,
                refresh_fn=lambda: refresh_calls.append("refresh") or True,
            ),
        )
        try:
            module = importlib.import_module(
                "ost_visualizer.presentation.dialogs.cover_sheet.dialog"
            )

            old_dialog = module.BidAreasDialog
            module.BidAreasDialog = CapturingAreasDialog
            try:
                dialog._open_bid_areas_dialog()
            finally:
                module.BidAreasDialog = old_dialog
            self.assertNotIn("on_saved_fn", captured)
            self.assertEqual(refresh_calls, ["refresh"])
            self.assertIs(captured["parent"], dialog)
            self.assertEqual(captured["bid_areas"], [])
            self.assertTrue(captured["has_license"])
            self.assertEqual(captured["bid_ref"], dialog._bid_ref)
            self.assertIs(
                captured["workspace_state_model"], dialog._workspace_state_model
            )
            self.assertIsNone(captured["save_async_fn"])
            self.assertEqual(captured["save_fn"]({"changed": True}), {})
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_async_cover_sheet_bid_areas_uses_authoritative_projection(self):
        refresh_calls = []

        class SavedAreasDialog:
            def __init__(self, *args, **call_options):
                bound_call_options(BidAreasDialog.__init__, *args, **call_options)

            def exec(self):
                return QtWidgets.QDialog.DialogCode.Rejected

            def cleanup(self):
                pass

            def has_saved_changes(self):
                return True

            def deleteLater(self):
                pass

        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            _path_support__cover_sheet_data(),
            sources=CoverSheetDialogSources(
                reload_bid_areas_fn=list,
                save_bid_areas_async_fn=lambda _changes, _completed: True,
                get_used_area_uids_fn=set,
                refresh_fn=lambda: refresh_calls.append("refresh") or True,
            ),
        )
        try:
            module = importlib.import_module(
                "ost_visualizer.presentation.dialogs.cover_sheet.dialog"
            )

            old_dialog = module.BidAreasDialog
            module.BidAreasDialog = SavedAreasDialog
            try:
                dialog._open_bid_areas_dialog()
            finally:
                module.BidAreasDialog = old_dialog
            self.assertEqual(refresh_calls, [])
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_cover_sheet_bid_area_reload_failure_does_not_open_empty_editor(self):
        warnings = []

        def fail_reload():
            raise _database_unavailable()

        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            _path_support__cover_sheet_data(),
            sources=CoverSheetDialogSources(
                reload_bid_areas_fn=fail_reload, save_bid_areas_fn=lambda _changes: {}
            ),
        )
        try:
            module = importlib.import_module(
                "ost_visualizer.presentation.dialogs.cover_sheet.dialog"
            )

            with (
                mock.patch.object(module, "BidAreasDialog") as areas_dialog,
                mock.patch.object(
                    module.QtWidgets.QMessageBox,
                    "warning",
                    side_effect=lambda _parent, title, message: warnings.append(
                        (title, message)
                    ),
                ),
                self.assertLogs(module.logger, level="ERROR") as logs,
            ):
                dialog._open_bid_areas_dialog()
            areas_dialog.assert_not_called()
            self.assertEqual(
                warnings,
                [
                    (
                        COVER_SHEET_DIALOG_TITLE_BID_AREAS_UNAVAILABLE,
                        (
                            "The bid areas could not be loaded. Close and reopen the "
                            "database, then try again."
                        ),
                    )
                ],
            )
            self.assertIn("Could not reload bid areas", logs.output[0])
            self.assertIn("database unavailable", logs.output[0])
        finally:
            dialog.close()
            dialog.deleteLater()

    def _open_bid_areas_with_fake_dialog(self, *, saved_changes, refresh_result):
        module = importlib.import_module(
            "ost_visualizer.presentation.dialogs.cover_sheet.dialog"
        )

        refresh_calls = []
        warnings = []
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            _path_support__cover_sheet_data(),
            sources=CoverSheetDialogSources(
                reload_bid_areas_fn=list,
                save_bid_areas_fn=lambda _changes: {},
                refresh_fn=lambda: refresh_calls.append("refresh") or refresh_result,
            ),
        )
        try:
            with (
                mock.patch.object(
                    module, "BidAreasDialog", autospec=True
                ) as areas_dialog,
                mock.patch.object(
                    module,
                    "show_warning",
                    side_effect=lambda _parent, title, message, *_details, **_options: (
                        warnings.append((title, message))
                    ),
                ),
            ):
                areas_dialog.return_value.exec.return_value = (
                    QtWidgets.QDialog.DialogCode.Rejected
                )
                areas_dialog.return_value.has_saved_changes.return_value = saved_changes
                dialog._open_bid_areas_dialog()
            cleanup = areas_dialog.return_value.cleanup
            cleanup.assert_called_once_with()
            self.assertIsNone(dialog._active_sub_dialog)
        finally:
            dialog.close()
            dialog.deleteLater()
        return refresh_calls, warnings

    def test_a_missing_bid_area_list_does_not_open_an_empty_editor(self):
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            _path_support__cover_sheet_data(),
            sources=CoverSheetDialogSources(
                reload_bid_areas_fn=lambda: None,
                save_bid_areas_fn=lambda _changes: {},
            ),
        )
        self.addCleanup(dialog.deleteLater)
        module = importlib.import_module(
            "ost_visualizer.presentation.dialogs.cover_sheet.dialog"
        )
        with mock.patch.object(module, "BidAreasDialog") as areas_dialog:
            dialog._open_bid_areas_dialog()
        areas_dialog.assert_not_called()

    def test_cover_sheet_bid_area_refresh_failure_after_save_warns_once(self):
        refresh_calls, warnings = self._open_bid_areas_with_fake_dialog(
            saved_changes=True, refresh_result=False
        )
        self.assertEqual(refresh_calls, ["refresh"])
        self.assertEqual(
            warnings,
            [
                (
                    COVER_SHEET_DIALOG_TITLE_REFRESH_ERROR,
                    (
                        "The bid area changes were saved, but the area list could not be "
                        "refreshed. Reopen the database to see the latest bid areas."
                    ),
                )
            ],
        )

    def test_cover_sheet_bid_areas_without_saved_changes_does_not_refresh(self):
        refresh_calls, warnings = self._open_bid_areas_with_fake_dialog(
            saved_changes=False, refresh_result=False
        )
        self.assertEqual(refresh_calls, [])
        self.assertEqual(warnings, [])


class CoverSheetDialogOpenEmployeesDialogTests(_DialogCoverSheetPathFixture):
    """CoverSheetDialog._open_employees_dialog."""

    def test_employee_picker_cancel_restores_existing_estimator_selection(self):
        data = _path_support__cover_sheet_data()
        data.estimator_uid = "2"
        data.employees = [
            Employee(uid="1", first_name="Alice", last_name="Estimator"),
            Employee(uid="2", first_name="Bob", last_name="Estimator"),
        ]

        class CancelEmployeesDialog:
            def __init__(self, *_args, **_call_options):
                pass

            def exec(self):
                return QtWidgets.QDialog.DialogCode.Rejected

            def cleanup(self):
                pass

            def deleteLater(self):
                pass

        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            data,
            sources=CoverSheetDialogSources(
                reload_employees_fn=lambda: (list(data.employees), data.pay_classes)
            ),
        )
        try:
            dialog.combo_estimator.blockSignals(True)
            module = importlib.import_module(
                "ost_visualizer.presentation.dialogs.cover_sheet.dialog"
            )

            old_dialog = module.EmployeesDialog
            module.EmployeesDialog = CancelEmployeesDialog
            try:
                dialog._open_employees_dialog()
            finally:
                module.EmployeesDialog = old_dialog
            self.assertEqual(dialog.combo_estimator.currentData(), "2")
            self.assertEqual(dialog.combo_estimator.currentText(), "Bob Estimator")
            self.assertTrue(dialog.combo_estimator.signalsBlocked())
        finally:
            dialog.combo_estimator.blockSignals(False)
            dialog.close()
            dialog.deleteLater()

    def test_employee_picker_reselects_duplicate_display_name_by_uid(self):
        data = _path_support__cover_sheet_data()
        data.estimator_uid = "1"
        data.employees = [
            Employee(uid="1", first_name="Alex", last_name="Smith"),
            Employee(uid="2", first_name="Alex", last_name="Smith"),
        ]

        class AcceptedEmployeesDialog:
            def __init__(self, *_args, **_call_options):
                pass

            def exec(self):
                return QtWidgets.QDialog.DialogCode.Accepted

            def get_result(self):
                return PickerDialogResult(
                    selected_uid="2",
                    items=list(data.employees),
                )

            def cleanup(self):
                pass

            def deleteLater(self):
                pass

        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            data,
            sources=CoverSheetDialogSources(
                reload_employees_fn=lambda: (list(data.employees), data.pay_classes)
            ),
        )
        try:
            module = importlib.import_module(
                "ost_visualizer.presentation.dialogs.cover_sheet.dialog"
            )

            with mock.patch.object(
                module,
                "EmployeesDialog",
                AcceptedEmployeesDialog,
            ):
                dialog._open_employees_dialog()
            self.assertEqual(dialog.combo_estimator.currentData(), "2")
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_employee_picker_return_stops_after_cover_sheet_is_destroyed(self):
        data = _path_support__cover_sheet_data()
        reloads = []

        class DestroyingEmployeesDialog(QtWidgets.QDialog):
            def __init__(self, *_args, parent=None, **_call_options):
                super().__init__(parent)

            def exec(self):
                reloads.clear()
                delete(self.parent())
                return QtWidgets.QDialog.DialogCode.Rejected

            def cleanup(self):
                pass

        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            data,
            sources=CoverSheetDialogSources(
                reload_employees_fn=lambda: (
                    reloads.append(True) or (list(data.employees), data.pay_classes)
                )
            ),
        )
        module = importlib.import_module(
            "ost_visualizer.presentation.dialogs.cover_sheet.dialog"
        )

        with mock.patch.object(
            module,
            "EmployeesDialog",
            DestroyingEmployeesDialog,
        ):
            dialog._open_employees_dialog()
        self.assertEqual(reloads, [])


class CoverSheetDialogFormStateTests(_DialogCoverSheetPathFixture):
    """CoverSheetDialog header form, preferences, lock state, and OK/save flow."""

    def _dialog(self, data=None, **dialog_options):
        return _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            data or _path_support__cover_sheet_data(),
            **dialog_options,
        )

    def test_measure_base_toggle_applies_metric_and_imperial_defaults(self):
        dialog = self._dialog()
        try:
            self.assertTrue(dialog.radio_inches.isChecked())
            dialog.radio_mm.setChecked(True)
            self.assertEqual(
                dialog.label_increments_unit.text(),
                COVER_SHEET_DIALOG_LABEL_MILLIMETERS,
            )
            self.assertEqual(dialog.edit_takeoff_increments.text(), "10")
            updates = dialog.get_updates()
            self.assertEqual(updates["measure_base"], 1)
            self.assertEqual(updates["takeoff_increments"], 10.0)
            self.assertEqual(updates["scale_style"], 3)
            self.assertEqual(
                (updates["scale_factor1"], updates["scale_factor2"]), (1.0, 100.0)
            )
            self.assertEqual(
                (updates["page_width"], updates["page_height"]), (1189.0, 841.0)
            )
            dialog.radio_inches.setChecked(True)
            self.assertEqual(
                dialog.label_increments_unit.text(), COVER_SHEET_DIALOG_LABEL_INCHES
            )
            updates = dialog.get_updates()
            self.assertEqual(updates["measure_base"], 0)
            self.assertEqual(updates["takeoff_increments"], 1.0)
            self.assertEqual(updates["scale_style"], 1)
            self.assertEqual(
                (updates["scale_factor1"], updates["scale_factor2"]), (0.125, 12.0)
            )
            self.assertEqual(
                (updates["page_width"], updates["page_height"]), (42.0, 30.0)
            )
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_bid_date_time_and_emptied_numbers_round_trip_to_updates(self):
        data = _path_support__cover_sheet_data()
        data.bid_date = "2026 03 15 10 30 00"
        data.measure_base = 1
        data.takeoff_increments = 2.5
        dialog = self._dialog(data)
        try:
            self.assertEqual(dialog.date_edit.date(), QtCore.QDate(2026, 3, 15))
            self.assertEqual(dialog.combo_time.currentText(), "10:30 AM")
            self.assertEqual(
                dialog.label_increments_unit.text(),
                COVER_SHEET_DIALOG_LABEL_MILLIMETERS,
            )
            updates = dialog.get_updates()
            self.assertEqual(updates["bid_date"], dt.datetime(2026, 3, 15, 10, 30))
            self.assertEqual(updates["bid_no"], 1)
            self.assertEqual(updates["takeoff_increments"], 2.5)
            dialog.edit_takeoff_increments.clear()
            dialog.edit_bid_no.clear()
            updates = dialog.get_updates()
            self.assertEqual(updates["takeoff_increments"], 10.0)
            self.assertIsNone(updates["bid_no"])
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_real_dialog_updates_queue_the_bid_date_in_its_stored_text_form(self):

        data = _path_support__cover_sheet_data()
        data.bid_date = "2026 11 20 14 30 0"
        dialog = self._dialog(data)
        try:
            updates = dialog.get_updates()
            payload = ProjectWritePayload.from_values("save_cover_sheet", updates)
            stored = json.loads(payload.values_json)["bid_date"]
            self.assertEqual(stored, "2026 11 20 14 30 0")
            self.assertEqual(
                dialog._parse_bid_date(stored),
                (QtCore.QDate(2026, 11, 20), (14, 30, 0)),
            )
            self.assertEqual(updates["bid_date"], dt.datetime(2026, 11, 20, 14, 30))
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_an_unparseable_bid_date_is_shown_empty(self):
        data = _path_support__cover_sheet_data()
        data.bid_date = "not a date"
        dialog = self._dialog(data)
        try:
            self.assertEqual(dialog.date_edit.text().strip(), "")
            self.assertIsNone(dialog.get_updates()["bid_date"])
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_create_mode_locks_bid_number_and_areas_and_submits_no_bid_number(self):
        dialog = self._dialog(create_mode=True)
        try:
            self.assertEqual(dialog.windowTitle(), "New Project")
            self.assertTrue(dialog.edit_bid_no.isReadOnly())
            self.assertFalse(dialog.btn_bid_areas.isEnabled())
            dialog._update_lock_state(False)
            self.assertFalse(dialog.edit_bid_no.isEnabled())
            self.assertFalse(dialog.btn_bid_areas.isEnabled())
            self.assertIsNone(dialog.get_updates()["bid_no"])
        finally:
            dialog.close()
            dialog.deleteLater()
        existing = self._dialog()
        try:
            self.assertEqual(
                existing.windowTitle(), COVER_SHEET_DIALOG_TITLE_COVER_SHEET
            )
            self.assertFalse(existing.edit_bid_no.isReadOnly())
            self.assertTrue(existing.btn_bid_areas.isEnabled())
        finally:
            existing.close()
            existing.deleteLater()

    def test_locked_job_status_locks_form_and_unlocks_on_status_change(self):
        data = _path_support__cover_sheet_data()
        data.job_statuses = [
            JobStatus(uid="1", name="Open"),
            JobStatus(uid="2", name="Closed", locked=True),
        ]
        data.job_status_uid = "2"
        dialog = self._dialog(data)
        try:
            self.assertTrue(dialog._locked)
            for widget in (
                dialog.edit_project_name,
                dialog.edit_notes,
                dialog.combo_estimator,
                dialog.date_edit,
                dialog._add_btn,
                dialog._new_folder_btn,
                dialog.radio_mm,
                dialog.combo_pref_scale,
            ):
                self.assertFalse(widget.isEnabled())
            self.assertFalse(dialog.plan_tree.dragEnabled())
            self.assertFalse(dialog.plan_tree.acceptDrops())
            self.assertTrue(dialog.ok_button.isEnabled())
            self.assertTrue(dialog.combo_job_status.isEnabled())
            self.assertFalse(dialog._can_edit_page_column("p1", dialog._SCALE_COLUMN))
            dialog.combo_job_status.setCurrentIndex(0)
            self.assertFalse(dialog._locked)
            for widget in (
                dialog.edit_project_name,
                dialog.edit_notes,
                dialog._add_btn,
                dialog.radio_mm,
            ):
                self.assertTrue(widget.isEnabled())
            self.assertTrue(dialog.plan_tree.dragEnabled())
            self.assertTrue(dialog._can_edit_page_column("p1", dialog._SCALE_COLUMN))
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_unlicensed_dialog_keeps_editors_disabled_after_unlock(self):
        dialog = self._dialog(has_license=False)
        try:
            dialog._update_lock_state(False)
            for widget in (
                dialog.combo_job_status,
                dialog.edit_job_id,
                dialog.combo_estimator,
                dialog.date_edit,
                dialog._add_btn,
                dialog._duplicate_btn,
                dialog.radio_inches,
                dialog.combo_pref_page_size,
            ):
                self.assertFalse(widget.isEnabled())
            self.assertFalse(dialog.plan_tree.dragEnabled())
            self.assertFalse(dialog._can_edit_page_column("p1", dialog._SCALE_COLUMN))
            self.assertTrue(dialog.ok_button.isEnabled())
        finally:
            dialog.close()
            dialog.deleteLater()

    def test_ok_with_unknown_job_status_clears_text_and_offers_to_add_it(self):
        data = _path_support__cover_sheet_data()
        data.job_statuses = [JobStatus(uid="1", name="Open")]
        for add_it in (False, True):
            with self.subTest(add_it=add_it):
                dialog = self._dialog(data)
                try:
                    dialog.combo_job_status.setCurrentIndex(-1)
                    dialog.combo_job_status.setEditText("Pending Review")
                    with (
                        mock.patch(
                            "ost_visualizer.presentation.dialogs.cover_sheet.dialog."
                            "confirm_not_found",
                            return_value=add_it,
                        ) as confirm,
                        mock.patch.object(
                            dialog, "_open_job_statuses_dialog"
                        ) as open_picker,
                    ):
                        dialog._on_ok()
                    confirm.assert_called_once_with(dialog, "Pending Review")
                    self.assertEqual(dialog.combo_job_status.currentText(), "")
                    self.assertNotEqual(
                        dialog.result(), QtWidgets.QDialog.DialogCode.Accepted
                    )
                    if add_it:
                        open_picker.assert_called_once_with(
                            initial_name="Pending Review"
                        )
                    else:
                        open_picker.assert_not_called()
                finally:
                    dialog.close()
                    dialog.deleteLater()

    def test_ok_with_unknown_estimator_clears_text_and_offers_to_add_it(self):
        data = _path_support__cover_sheet_data()
        data.employees = [Employee(uid="1", first_name="Alice")]
        for add_it in (False, True):
            with self.subTest(add_it=add_it):
                dialog = self._dialog(data)
                try:
                    dialog.combo_estimator.setCurrentIndex(-1)
                    dialog.combo_estimator.setEditText("Zed")
                    with (
                        mock.patch(
                            "ost_visualizer.presentation.dialogs.cover_sheet.dialog."
                            "confirm_not_found",
                            return_value=add_it,
                        ) as confirm,
                        mock.patch.object(
                            dialog, "_open_employees_dialog"
                        ) as open_picker,
                    ):
                        dialog._on_ok()
                    confirm.assert_called_once_with(dialog, "Zed")
                    self.assertEqual(dialog.combo_estimator.currentText(), "")
                    self.assertNotEqual(
                        dialog.result(), QtWidgets.QDialog.DialogCode.Accepted
                    )
                    if add_it:
                        open_picker.assert_called_once_with(initial_first_name="Zed")
                    else:
                        open_picker.assert_not_called()
                finally:
                    dialog.close()
                    dialog.deleteLater()

    def test_ok_with_known_selections_accepts_without_prompts(self):
        data = _path_support__cover_sheet_data()
        data.job_statuses = [JobStatus(uid="1", name="Open")]
        data.employees = [Employee(uid="5", first_name="Alice")]
        data.job_status_uid = "1"
        data.estimator_uid = "5"
        dialog = self._dialog(data)
        try:
            with mock.patch(
                "ost_visualizer.presentation.dialogs.cover_sheet.dialog."
                "confirm_not_found",
                return_value=False,
            ) as confirm:
                dialog._on_ok()
            confirm.assert_not_called()
            self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
            updates = dialog.get_updates()
            self.assertEqual(updates["job_status_uid"], 1)
            self.assertEqual(updates["estimator_uid"], 5)
        finally:
            dialog.deleteLater()

    def test_async_save_success_closes_dialog_after_completion(self):
        submissions = []

        def save(updates, completed):
            submissions.append(updates)
            completed(True)
            return True

        dialog = self._dialog(
            sources=CoverSheetDialogSources(save_cover_sheet_async_fn=save),
        )
        try:
            dialog.edit_notes.setPlainText("Typed notes")
            dialog.accept()
            self.assertEqual(submissions, [{"notes": "Typed notes"}])
            self.assertTrue(dialog._save_done)
            self.assertFalse(dialog._operation_pending)
            self.assertTrue(dialog._closed)
            self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
        finally:
            dialog.deleteLater()

    def test_notes_with_a_character_that_cannot_be_stored_are_refused(self):
        for create_mode in (False, True):
            with self.subTest(create_mode=create_mode):
                saved = []
                dialog = self._dialog(
                    create_mode=create_mode,
                    sources=CoverSheetDialogSources(
                        save_cover_sheet_fn=lambda updates, saved=saved: (
                            saved.append(updates["notes"]) or True
                        )
                    ),
                )
                self.addCleanup(dialog.deleteLater)
                dialog.edit_project_name.setFocus()
                dialog.edit_notes.setPlainText("10 \u03a9")
                with patch(
                    "ost_visualizer.presentation.utils.annotation_text_refusal"
                    ".show_warning"
                ) as warning:
                    dialog.ok_button.click()
                warning.assert_called_once_with(
                    dialog,
                    "Notes",
                    "The notes were not saved because this database cannot store the "
                    'character "\u03a9" (U+03A9). Remove or replace that character, '
                    "then try again.",
                )
                self.assertEqual(saved, [])
                self.assertFalse(dialog._closed)
                self.assertEqual(dialog.edit_notes.toPlainText(), "10 \u03a9")
                self.assertIs(dialog.focusWidget(), dialog.edit_notes)
                dialog.edit_notes.setPlainText("Cost 5 \u20ac")
                dialog.ok_button.click()
                self.assertEqual(saved, ["Cost 5 \u20ac"])
                self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)

    def test_async_save_not_started_keeps_dialog_open_and_interactive(self):
        submissions = []

        def save(updates, _completed):
            submissions.append(updates)
            return False

        dialog = self._dialog(
            sources=CoverSheetDialogSources(save_cover_sheet_async_fn=save),
        )
        try:
            dialog.edit_notes.setPlainText("Typed notes")
            dialog.accept()
            self.assertEqual(len(submissions), 1)
            self.assertFalse(dialog._operation_pending)
            self.assertFalse(dialog._save_done)
            self.assertFalse(dialog._closed)
            self.assertTrue(dialog.ok_button.isEnabled())
            self.assertTrue(dialog.combo_job_status.isEnabled())
            self.assertNotEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
        finally:
            dialog.reject()
            dialog.deleteLater()

    def test_async_save_that_raises_reports_the_error_and_keeps_the_draft_open(self):
        failure = TypeError("Object of type datetime is not JSON serializable")
        submissions = []

        def save(updates, _completed):
            submissions.append(updates)
            raise failure

        dialog = self._dialog(
            sources=CoverSheetDialogSources(save_cover_sheet_async_fn=save),
        )
        module = "ost_visualizer.presentation.dialogs.cover_sheet.dialog"
        try:
            dialog.edit_project_name.setText("Typed project")
            dialog.edit_notes.setPlainText("Typed notes")
            with (
                patch(f"{module}.show_error") as critical,
                self.assertLogs(module, "ERROR") as logs,
            ):
                dialog.done(QtWidgets.QDialog.DialogCode.Accepted)
            self.assertEqual(len(submissions), 1)
            critical.assert_called_once_with(
                dialog,
                COVER_SHEET_DIALOG_TITLE_COVER_SHEET,
                "The cover sheet could not be saved. Your changes are still in "
                "this dialog.",
                Raised("TypeError", "Object of type datetime is not JSON serializable"),
            )
            self.assertEqual(len(logs.records), 1)
            self.assertEqual(
                logs.records[0].getMessage(), "Cover Sheet save could not be submitted"
            )
            self.assertIs(logs.records[0].exc_info[1], failure)
            self.assertFalse(dialog._operation_pending)
            self.assertFalse(dialog._save_done)
            self.assertFalse(dialog._closed)
            self.assertTrue(dialog.ok_button.isEnabled())
            self.assertTrue(dialog.edit_notes.isEnabled())
            self.assertEqual(dialog.edit_project_name.text(), "Typed project")
            self.assertEqual(dialog.edit_notes.toPlainText(), "Typed notes")
            self.assertNotEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)

            def retry(updates, completed):
                submissions.append(updates)
                completed(True)
                return True

            dialog._save_cover_sheet_async_fn = retry
            dialog.done(QtWidgets.QDialog.DialogCode.Accepted)
            self.assertEqual(submissions[1]["job_name"], "Typed project")
            self.assertEqual(submissions[1]["notes"], "Typed notes")
            self.assertTrue(dialog._closed)
        finally:
            dialog.reject()
            dialog.deleteLater()

    def test_pending_async_save_blocks_close_and_reject_until_completed(self):
        pending = []

        def save(_updates, completed):
            pending.append(completed)
            return True

        dialog = self._dialog(
            sources=CoverSheetDialogSources(save_cover_sheet_async_fn=save),
        )
        try:
            dialog.edit_notes.setPlainText("Typed notes")
            dialog.accept()
            self.assertEqual(len(pending), 1)
            self.assertTrue(dialog._operation_pending)
            self.assertFalse(dialog.ok_button.isEnabled())
            self.assertFalse(dialog.combo_job_status.isEnabled())
            self.assertFalse(dialog.close())
            dialog.reject()
            dialog.accept()
            self.assertEqual(len(pending), 1)
            self.assertFalse(dialog._closed)
            pending[0](False)
            self.assertFalse(dialog._operation_pending)
            self.assertTrue(dialog.ok_button.isEnabled())
            self.assertFalse(dialog._closed)
            self.assertFalse(dialog._save_done)
        finally:
            dialog.reject()
            dialog.deleteLater()

    def test_direct_save_closes_only_after_it_reports_success(self):
        answers = [False, True]
        submissions = []

        def save(updates):
            submissions.append(updates["job_name"])
            self.assertTrue(dialog._operation_pending)
            self.assertFalse(dialog.ok_button.isEnabled())
            dialog.accept()
            dialog.reject()
            self.assertFalse(dialog._closed)
            return answers.pop(0)

        dialog = self._dialog(sources=CoverSheetDialogSources(save_cover_sheet_fn=save))
        try:
            dialog.edit_project_name.setText("Typed project")
            dialog.accept()
            self.assertEqual(submissions, ["Typed project"])
            self.assertFalse(dialog._closed)
            self.assertFalse(dialog._save_done)
            self.assertTrue(dialog.ok_button.isEnabled())
            self.assertTrue(dialog.edit_project_name.isEnabled())
            self.assertEqual(dialog.edit_project_name.text(), "Typed project")
            dialog.accept()
            dialog.accept()
            self.assertEqual(submissions, ["Typed project"] * 2)
            self.assertTrue(dialog._closed)
            self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)
        finally:
            dialog.deleteLater()

    def test_an_answer_after_the_dialog_was_destroyed_is_ignored(self):
        pending = []
        dialog = self._dialog(
            sources=CoverSheetDialogSources(
                save_cover_sheet_async_fn=lambda _updates, completed: (
                    pending.append(completed) or True
                )
            ),
        )
        dialog.edit_notes.setPlainText("Typed notes")
        dialog.accept()
        delete(dialog)
        for success in (False, True):
            pending[0](success)
        self.assertFalse(dialog._save_done)

    def test_the_block_reaches_the_dialog_and_its_open_window_at_once(self):
        dialog = self._dialog()
        nested = Mock()
        try:
            dialog._active_sub_dialog = nested
            for enabled in (False, True):
                dialog.set_interactive(enabled)
                self.assertIs(dialog.ok_button.isEnabled(), enabled)
                self.assertIs(dialog.edit_notes.isEnabled(), enabled)
                nested.set_interactive.assert_called_with(enabled)
            self.assertEqual(nested.set_interactive.call_count, 2)
        finally:
            dialog._active_sub_dialog = None
            dialog.deleteLater()

    def test_the_close_button_closes_an_idle_dialog_without_saving(self):
        save = Mock()
        bus = Mock()
        dialog = self._dialog(
            sources=CoverSheetDialogSources(save_cover_sheet_fn=save, event_bus=bus)
        )
        try:
            dialog.show()
            self.assertTrue(dialog.close())
            self.assertTrue(dialog._closed)
            save.assert_not_called()
            bus.unsubscribe.assert_called_once_with(
                AppEvents.REMOTE_MASTER_DATA_CHANGED, dialog._on_master_data_changed
            )
        finally:
            dialog.deleteLater()

    def test_closing_twice_releases_the_metadata_loader_once(self):
        dialog = self._dialog()
        try:
            with patch.object(
                dialog._metadata_loader, "close", wraps=dialog._metadata_loader.close
            ) as close:
                dialog.reject()
                dialog.reject()
            close.assert_called_once_with()
        finally:
            dialog.deleteLater()

    def test_direct_save_is_not_called_when_the_dialog_is_cancelled(self):
        save = Mock()
        dialog = self._dialog(sources=CoverSheetDialogSources(save_cover_sheet_fn=save))
        try:
            dialog.reject()
            save.assert_not_called()
            self.assertTrue(dialog._closed)
        finally:
            dialog.deleteLater()

    def test_a_block_that_starts_or_ends_during_the_save_applies_when_it_finishes(self):
        for blocked_before, blocked_after in ((False, True), (True, False)):
            with self.subTest(blocked_after=blocked_after):
                pending = []
                dialog = self._dialog(
                    sources=CoverSheetDialogSources(
                        save_cover_sheet_async_fn=lambda _updates, completed, pending=pending: (
                            pending.append(completed) or True
                        )
                    ),
                )
                try:
                    dialog.edit_notes.setPlainText("Typed notes")
                    dialog.set_interactive(not blocked_before)
                    dialog.accept()
                    dialog.set_interactive(not blocked_after)
                    self.assertFalse(dialog.ok_button.isEnabled())
                    self.assertFalse(dialog.edit_notes.isEnabled())
                    pending[0](False)
                    self.assertIs(dialog.ok_button.isEnabled(), not blocked_after)
                    self.assertIs(dialog.edit_notes.isEnabled(), not blocked_after)
                finally:
                    dialog.reject()
                    dialog.deleteLater()


class CoverSheetMasterDataProjectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_remote_rename_delete_preserves_uid_and_parent_drafts(self):
        bus = EventBus()
        employees = [Employee("1", first_name="Old"), Employee("2", first_name="New")]
        statuses = [JobStatus("1", "Old"), JobStatus("2", "New")]
        pay_classes = [PayClass("1", "Old")]
        employee_reload = Mock(side_effect=lambda: (list(employees), list(pay_classes)))
        status_reload = Mock(side_effect=lambda: list(statuses))
        data = CoverSheetData(
            "bid",
            "1",
            "Job",
            "1",
            "",
            "",
            "1",
            "",
            employees=list(employees),
            job_statuses=list(statuses),
            pay_classes=list(pay_classes),
        )
        dialog = CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            data,
            make_workspace_state_model(),
            sources=CoverSheetDialogSources(
                reload_employees_fn=employee_reload,
                reload_job_statuses_fn=status_reload,
                event_bus=bus,
                database_id="db",
            ),
        )
        try:
            dialog.edit_project_name.setText("Unsaved")
            employees[0] = Employee("1", first_name="New")
            statuses[0] = JobStatus("1", "New")
            pay_classes.append(PayClass("2", "Remote class"))
            with patch.object(dialog, "_populate") as rebuild:
                bus.publish(
                    AppEvents.REMOTE_MASTER_DATA_CHANGED,
                    database_id="db",
                    families=["employees", "pay_classes", "job_statuses"],
                )
                self.assertEqual(
                    dialog.combo_estimator.currentText(), UTILS_DIALOG_BUTTON_NEW
                )
                self.assertEqual(
                    dialog.combo_job_status.currentText(), UTILS_DIALOG_BUTTON_NEW
                )
                self.assertEqual(dialog.combo_estimator.currentData(), "1")
                self.assertEqual(dialog.combo_job_status.currentData(), "1")
                self.assertEqual(dialog.data.pay_classes, pay_classes)
                self.assertEqual(dialog._all_employees, employees)
                self.assertEqual(dialog.data.job_statuses, statuses)
                with patch.object(
                    dialog, "_replace_combo_items", wraps=dialog._replace_combo_items
                ) as replace_items:
                    bus.publish(
                        AppEvents.REMOTE_MASTER_DATA_CHANGED,
                        database_id="other",
                        families=["employees", "job_statuses"],
                    )
                    self.assertEqual(employee_reload.call_count, 1)
                    # Replayed notifications query current state; matching combos are untouched.
                    bus.publish(
                        AppEvents.REMOTE_MASTER_DATA_CHANGED,
                        database_id="db",
                        families=["employees", "pay_classes", "job_statuses"],
                    )
                    replace_items.assert_not_called()
                self.assertEqual(employee_reload.call_count, 2)
                self.assertEqual(status_reload.call_count, 2)
                dialog.combo_estimator.setEditText("Typed draft")
                employees[0] = Employee("1", first_name="Newest")
                bus.publish(
                    AppEvents.REMOTE_MASTER_DATA_CHANGED,
                    database_id="db",
                    families=["employees"],
                )
                self.assertEqual(dialog.combo_estimator.currentText(), "Typed draft")
                self.assertEqual(
                    dialog.combo_estimator.itemText(
                        dialog.combo_estimator.findData("1")
                    ),
                    "Newest",
                )
                statuses.pop(0)
                bus.publish(
                    AppEvents.REMOTE_MASTER_DATA_CHANGED,
                    database_id="db",
                    families=["job_statuses"],
                )
                self.assertEqual(dialog.combo_job_status.currentData(), "1")
                self.assertEqual(dialog.combo_job_status.currentText(), "Unknown (1)")
                self.assertEqual(dialog.edit_project_name.text(), "Unsaved")
                rebuild.assert_not_called()
        finally:
            dialog.reject()
            employee_reload.reset_mock()
            bus.publish(
                AppEvents.REMOTE_MASTER_DATA_CHANGED,
                database_id="db",
                families=["employees"],
            )
            employee_reload.assert_not_called()
            delete(dialog)

    def test_a_remote_deletion_never_moves_the_choice_to_another_entry(self):
        employees = [
            Employee("1", first_name="Alice"),
            Employee("2", first_name="Bob"),
            Employee("3", first_name="Carol"),
            Employee("4", first_name="Dave"),
        ]
        statuses = [
            JobStatus("1", "Open"),
            JobStatus("2", "Won"),
            JobStatus("3", "Lost"),
            JobStatus("4", "Closed"),
        ]
        for label, chosen, shown, saved, count in (
            ("nothing chosen", "", ("", ""), (None, None), 3),
            ("stored entry deleted", "1", ("Unknown (1)",) * 2, (1, 1), 4),
            ("stored entry is now second", "3", ("Carol", "Lost"), (3, 3), 3),
        ):
            with self.subTest(label):
                bus = EventBus()
                data = _editable_stored_bid()
                data.employees = list(employees)
                data.job_statuses = list(statuses)
                data.estimator_uid = data.job_status_uid = chosen
                dialog = _path_support_CoverSheetDialog(
                    _path_support__FakeIconProvider(),
                    None,
                    data,
                    sources=CoverSheetDialogSources(
                        reload_employees_fn=lambda: (employees[1:], []),
                        reload_job_statuses_fn=lambda: statuses[1:],
                        event_bus=bus,
                        database_id="db",
                    ),
                )
                self.addCleanup(delete, dialog)
                bus.publish(
                    AppEvents.REMOTE_MASTER_DATA_CHANGED,
                    database_id="db",
                    families=["employees", "job_statuses"],
                )
                self.assertEqual(dialog.combo_estimator.count(), count)
                self.assertEqual(dialog.combo_job_status.count(), count)
                self.assertEqual(
                    (
                        dialog.combo_estimator.currentText(),
                        dialog.combo_job_status.currentText(),
                    ),
                    shown,
                )
                updates = dialog.get_updates()
                self.assertEqual(
                    (updates["estimator_uid"], updates["job_status_uid"]), saved
                )


class CoverSheetDialogInaccessiblePathTests(_DialogCoverSheetPathFixture):
    """A page image on a share whose stat raises (2026-11-20: WinError 1326 on
    AC-SERVER crashed open_cover_sheet while building the path editors)
    opens the dialog with an 'inaccessible' path editor state, and a later
    successful probe shows the normal state again."""

    SHARE_PDF = "\\\\AC-SERVER\\Estimating\\Drawings\\S-100.pdf"
    PROBE_LOGGER = "ost_visualizer.domain.utils.path_probe"

    def setUp(self):
        super().setUp()
        path_probe = importlib.import_module("ost_visualizer.domain.utils.path_probe")

        self.path_probe = path_probe
        path_probe._inaccessible_reasons.clear()
        self.addCleanup(path_probe._inaccessible_reasons.clear)

    def _stat_raising(self, winerror, path):
        return patch.object(
            self.path_probe,
            "_stat_file",
            side_effect=OSError(None, "Windows error", path, winerror),
        )

    def _dialog(self, image_path, overlay_image_path=""):
        return _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            _path_support__cover_sheet_data(
                image_path=image_path, overlay_image_path=overlay_image_path
            ),
            sources=CoverSheetDialogSources(
                pdf_page_sizes_fn=lambda _path: self.fail("no PDF read is expected")
            ),
        )

    def test_dialog_opens_with_the_inaccessible_state_and_reason(self):
        reasons = {
            1326: "the network credentials for \\\\AC-SERVER were rejected.",
            53: "the network path \\\\AC-SERVER was not found.",
            5: "access is denied.",
        }
        for winerror, reason in reasons.items():
            with self.subTest(winerror=winerror):
                self.path_probe._inaccessible_reasons.clear()
                with (
                    self._stat_raising(winerror, self.SHARE_PDF),
                    self.assertLogs(self.PROBE_LOGGER, "WARNING") as logs,
                ):
                    dialog = self._dialog(self.SHARE_PDF, self.SHARE_PDF)
                    try:
                        self._assert_inaccessible_editors(dialog, reason)
                    finally:
                        dialog.close()
                        dialog.deleteLater()
                self.assertEqual(
                    logs.output,
                    [
                        (
                            f"WARNING:{self.PROBE_LOGGER}:Cannot access {self.SHARE_PDF} "
                            f"(WinError {winerror}): Cannot access the file: {reason}"
                        )
                    ],
                )

    def _assert_inaccessible_editors(self, dialog, reason):
        item = dialog.plan_tree.topLevelItem(0)
        for column in (4, 5):
            editor = _path_support__path_editor(dialog, item, column)
            self.assertEqual(editor.text(), "S-100.pdf")
            self.assertEqual(editor._path, self.SHARE_PDF)
            self.assertEqual(
                editor.toolTip(),
                f"Cannot access the file: {reason}\n{self.SHARE_PDF}",
            )
            self.assertEqual(
                editor.styleSheet(), f"color: {get_app_error_text_color().name()};"
            )
        self.assertEqual(dialog._page_rows["p1"].image_path, self.SHARE_PDF)

    def test_a_later_successful_probe_restores_the_normal_state(self):
        with tempfile.TemporaryDirectory() as folder:
            image = str(Path(folder) / "sheet.png")
            self.assertTrue(
                QtGui.QImage(4, 4, QtGui.QImage.Format.Format_RGB32).save(image)
            )
            with (
                self._stat_raising(1326, image),
                self.assertLogs(self.PROBE_LOGGER, "WARNING"),
            ):
                dialog = self._dialog(image)
            try:
                item = dialog.plan_tree.topLevelItem(0)
                editor = _path_support__path_editor(dialog, item, 4)
                self.assertTrue(editor.toolTip().startswith("Cannot access the file: "))
                dialog._set_path_editor_state(editor, image, "image_path")
                self.assertEqual(editor.toolTip(), image)
                self.assertEqual(editor.styleSheet(), "")
                self.assertTrue(dialog._is_existing_file_path(image))
                missing = str(Path(folder) / "gone.png")
                dialog._set_path_editor_state(editor, missing, "image_path")
                self.assertEqual(
                    editor.toolTip(), f"The image file was not found:\n{missing}"
                )
                self.assertFalse(dialog._is_existing_file_path(missing))
                self.assertFalse(dialog._is_existing_file_path(folder))
                self.assertFalse(dialog._is_existing_file_path(""))
                dialog._set_path_editor_state(editor, folder, "image_path")
                self.assertEqual(
                    editor.toolTip(), f"The image file was not found:\n{folder}"
                )
                dialog._set_path_editor_state(editor, missing, "overlay_path")
                self.assertEqual(
                    editor.toolTip(), f"The overlay image was not found:\n{missing}"
                )
                with patch.object(
                    self.path_probe,
                    "_stat_file",
                    side_effect=AssertionError("an empty path is never probed"),
                ):
                    dialog._set_path_editor_state(editor, "", "image_path")
                self.assertEqual(editor.toolTip(), "")
                self.assertEqual(editor.styleSheet(), "")
            finally:
                dialog.close()
                dialog.deleteLater()

    def test_an_inaccessible_image_is_never_read_for_its_size(self):
        with (
            self._stat_raising(1326, self.SHARE_PDF),
            self.assertLogs(self.PROBE_LOGGER, "WARNING"),
        ):
            dialog = self._dialog(self.SHARE_PDF)
            try:
                self.assertFalse(dialog._is_existing_file_path(self.SHARE_PDF))
                self.assertIsNone(dialog._read_raster_dimensions(self.SHARE_PDF))
                dialog._on_page_image_changed("p1", "image_path", self.SHARE_PDF)
                self.assertEqual(dialog._page_rows["p1"].pdf_page_sizes, ())
            finally:
                dialog.close()
                dialog.deleteLater()


def _relative_luminance(color):
    def channel(value):
        value = value / 255.0
        return (
            value / 12.92
            if value <= _SRGB_LINEAR_THRESHOLD
            else ((value + 0.055) / 1.055) ** 2.4
        )

    return (
        0.2126 * channel(color.red())
        + 0.7152 * channel(color.green())
        + 0.0722 * channel(color.blue())
    )


def _contrast_ratio(first, second):
    lighter, darker = sorted(
        (_relative_luminance(first), _relative_luminance(second)), reverse=True
    )
    return (lighter + 0.05) / (darker + 0.05)


def _dark_palette():
    palette = QtGui.QPalette()
    for role, value in (
        (QtGui.QPalette.ColorRole.Window, "#2d2d2d"),
        (QtGui.QPalette.ColorRole.WindowText, "#f0f0f0"),
        (QtGui.QPalette.ColorRole.Base, "#1e1e1e"),
        (QtGui.QPalette.ColorRole.Text, "#f0f0f0"),
        (QtGui.QPalette.ColorRole.Button, "#3a3a3a"),
        (QtGui.QPalette.ColorRole.ButtonText, "#f0f0f0"),
    ):
        palette.setColor(role, QtGui.QColor(value))
    return palette


def _light_palette():
    palette = QtGui.QPalette()
    for role, value in (
        (QtGui.QPalette.ColorRole.Window, "#f0f0f0"),
        (QtGui.QPalette.ColorRole.WindowText, "#000000"),
        (QtGui.QPalette.ColorRole.Base, "#ffffff"),
        (QtGui.QPalette.ColorRole.Text, "#000000"),
        (QtGui.QPalette.ColorRole.Button, "#e0e0e0"),
        (QtGui.QPalette.ColorRole.ButtonText, "#000000"),
    ):
        palette.setColor(role, QtGui.QColor(value))
    return palette


class CoverSheetMissingPathColorThemeTests(_DialogCoverSheetPathFixture):
    """The missing-path text color is theme-aware: a theme switch recolors the
    path editor (contrast >= 4.5 against its background) without touching the
    page row, the stored path or the editor text."""

    def setUp(self):
        super().setUp()
        original = self.app.palette()
        self.addCleanup(lambda: self.app.setPalette(original))

    def test_a_theme_switch_recolors_the_missing_path_without_touching_data(self):
        self.app.setPalette(_light_palette())
        missing = str(Path(tempfile.gettempdir()) / "ostv_missing_cover_sheet.pdf")
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            _path_support__cover_sheet_data(image_path=missing),
        )
        try:
            dialog.show()
            self.app.processEvents()
            editor = _path_support__path_editor(
                dialog, dialog.plan_tree.topLevelItem(0), 4
            )
            committed = []
            editor.pathCommitted.connect(committed.append)
            row_before = (
                dialog._page_rows["p1"].image_path,
                editor._path,
                editor.text(),
            )
            for name, palette in (
                ("dark", _dark_palette()),
                ("light", _light_palette()),
                ("dark again", _dark_palette()),
            ):
                with self.subTest(theme=name):
                    self.app.setPalette(palette)
                    self.app.processEvents()
                    expected = get_app_error_text_color()
                    self.assertEqual(editor.styleSheet(), f"color: {expected.name()};")
                    self.assertGreaterEqual(
                        _contrast_ratio(
                            expected, palette.color(QtGui.QPalette.ColorRole.Base)
                        ),
                        4.5,
                    )
            self.assertEqual(
                (dialog._page_rows["p1"].image_path, editor._path, editor.text()),
                row_before,
            )
            self.assertEqual(committed, [])
            dialog._set_path_editor_state(editor, "", "image_path")
            self.app.setPalette(_light_palette())
            self.app.processEvents()
            self.assertEqual(editor.styleSheet(), "")
        finally:
            dialog.close()
            dialog.deleteLater()


class CoverSheetDialogFolderDeleteTests(_DialogCoverSheetPathFixture):
    def _dialog(self, data):
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(), None, data
        )
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        return dialog

    def test_deleting_without_a_selection_changes_nothing(self):
        dialog = self._dialog(_path_support__cover_sheet_data())
        dialog.plan_tree.clearSelection()
        dialog._delete_selected()
        self.assertIn("p1", dialog._page_items)
        self.assertEqual(dialog._deleted_page_uids, [])

    def test_a_folder_with_pages_is_refused_with_a_warning(self):
        data = _path_support__cover_sheet_data()
        page = data.pages_without_folder.pop()
        data.folders["f1"] = CoverSheetFolder(uid="f1", name="Folder", pages=[page])
        dialog = self._dialog(data)
        folder_item = dialog._folder_items["f1"]
        folder_item.setSelected(True)
        with patch(
            "ost_visualizer.presentation.dialogs.cover_sheet.dialog.show_warning"
        ) as warning:
            dialog._delete_selected()
        warning.assert_called_once_with(
            dialog,
            COVER_SHEET_DIALOG_TITLE_DELETE_VERIFICATION,
            COVER_SHEET_DIALOG_MESSAGE_CANNOT_DELETE_BECAUSE_IT_IS_NOT.format(
                folder_name="Folder"
            ),
        )
        self.assertIn("f1", dialog._folder_items)
        self.assertEqual(dialog._deleted_folder_uids, [])
        self.assertEqual(dialog._deleted_page_uids, [])

    def test_empty_stored_and_new_folders_and_a_nested_page_are_removed(self):
        data = _path_support__cover_sheet_data()
        nested = _path_support__cover_sheet_data().pages_without_folder[0]
        nested.uid = "p2"
        data.folders["f1"] = CoverSheetFolder(uid="f1", name="Empty")
        data.folders["f2"] = CoverSheetFolder(uid="f2", name="Holder", pages=[nested])
        dialog = self._dialog(data)
        dialog.plan_tree.clearSelection()
        dialog._add_new_folder()
        new_uid = next(iter(dialog._new_folder_items))
        new_item = dialog._new_folder_items[new_uid][0]
        holder = dialog._folder_items["f2"]
        dialog.plan_tree.clearSelection()
        for item in (dialog._folder_items["f1"], new_item, dialog._page_items["p2"]):
            item.setSelected(True)
        dialog._delete_selected()
        self.assertNotIn("f1", dialog._folder_items)
        self.assertEqual(dialog._deleted_folder_uids, ["f1"])
        self.assertNotIn(new_uid, dialog._new_folder_items)
        self.assertNotIn("p2", dialog._page_items)
        self.assertNotIn("p2", dialog._page_rows)
        self.assertEqual(dialog._deleted_page_uids, ["p2"])
        self.assertEqual(holder.childCount(), 0)
        self.assertIn("f2", dialog._folder_items)
        self.assertIn("p1", dialog._page_items)


class CoverSheetLockLostNoticeTests(unittest.TestCase):
    """The one message about a lost edit lock never hides behind a file picker."""

    WARNING = "ost_visualizer.presentation.dialogs.cover_sheet.dialog.show_warning"

    @classmethod
    def setUpClass(cls):
        cls.app = _path_support__app()

    def setUp(self):
        self.dialog = CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            _path_support__cover_sheet_data(),
            workspace_state_model=make_workspace_state_model(),
        )
        self.addCleanup(self.dialog.deleteLater)

    def _settle(self):
        for _ in range(3):
            self.app.processEvents()

    def _browse(self, during_pick):
        item = self.dialog.plan_tree.topLevelItem(0)
        browse = _path_support__path_buttons(self.dialog, item, 4)[0]

        def pick(*_args, **_options):
            during_pick()
            self._settle()
            return "", ""

        with mock.patch.object(QtWidgets.QFileDialog, "getOpenFileName", pick):
            browse.click()

    def test_the_browse_picker_holds_the_message_until_it_closes(self):
        with patch(self.WARNING) as warning:
            self._browse(self.dialog.report_edit_lock_lost)
            warning.assert_not_called()
            self._settle()
            self.assertEqual(warning.call_count, 1)
            self._browse(lambda: None)
            self._settle()
            self.assertEqual(warning.call_count, 1)
            self.dialog.report_edit_lock_lost()
            self._settle()
            self.assertEqual(warning.call_count, 2)

    def test_a_sheet_destroyed_behind_the_picker_shows_nothing(self):
        dialog = CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            _path_support__cover_sheet_data(),
            workspace_state_model=make_workspace_state_model(),
        )
        with patch(self.WARNING) as warning:
            with dialog._hold_lock_notice():
                dialog.report_edit_lock_lost()
                self._settle()
                shiboken6.delete(dialog)
            self._settle()
        warning.assert_not_called()

    def test_the_message_is_deferred_and_skipped_for_a_closed_sheet(self):
        with patch(self.WARNING) as warning:
            self.dialog.report_edit_lock_lost()
            warning.assert_not_called()
            self.dialog.reject()
            self._settle()
            warning.assert_not_called()

    def test_the_message_names_the_sheet_and_stands_before_the_open_window(self):
        for create_mode, title in ((False, "Cover Sheet"), (True, "New Project")):
            dialog = CoverSheetDialog(
                _path_support__FakeIconProvider(),
                None,
                _path_support__cover_sheet_data(),
                workspace_state_model=make_workspace_state_model(),
                create_mode=create_mode,
            )
            self.addCleanup(dialog.deleteLater)
            nested = QtWidgets.QDialog(dialog)
            for active, parent in ((None, dialog), (nested, nested)):
                with (
                    self.subTest(title=title, nested=active is nested),
                    patch(self.WARNING) as warning,
                    patch.object(
                        QtWidgets.QApplication, "activeModalWidget", return_value=active
                    ),
                ):
                    dialog.report_edit_lock_lost()
                    self._settle()
                    self.assertEqual(warning.call_args.args[:2], (parent, title))


def _editable_stored_bid():
    """A bid whose every value differs from the defaults and from all the others."""

    def page(number, *, folder_image="", overlay="", show_mode=0):
        return CoverSheetPage(
            uid=f"p{number}",
            sheet_no=f"S-{number}",
            name=f"Sheet {number}",
            width=20.0 + number,
            height=10.0 + number,
            scale_factor1=0.5 + number,
            scale_factor2=90.0 + number,
            image_path=folder_image,
            overlay_image_path=overlay,
            index=number + 3,
            show_mode=show_mode,
            multi_page_count=number + 6,
        )

    return CoverSheetData(
        bid_uid="7",
        job_status_uid="12",
        job_name="Harbor School",
        estimator_uid="34",
        notes="First line\nSecond line",
        bid_date="2026 03 15 10 30 0",
        bid_no="56",
        job_id="J-78",
        measure_base=1,
        takeoff_increments=2.5,
        scale_style=2,
        scale_factor1=1.0,
        scale_factor2=240.0,
        page_width=1682.0,
        page_height=1189.0,
        folders={
            "f1": CoverSheetFolder(
                uid="f1",
                name="Arch",
                pages=[page(2, overlay="overlay-2.pdf", show_mode=1)],
                subfolders={
                    "f2": CoverSheetFolder(
                        uid="f2",
                        name="Details",
                        pages=[
                            page(
                                3,
                                folder_image="image-3.pdf",
                                overlay="overlay-3.pdf",
                                show_mode=2,
                            )
                        ],
                    )
                },
            )
        },
        pages_without_folder=[page(1)],
        job_statuses=[
            JobStatus(uid="11", name="Open", sequence=4),
            JobStatus(uid="12", name="Won", sequence=5),
            JobStatus(uid="13", name="Closed", locked=True, sequence=6),
        ],
        employees=[
            Employee(uid="33", first_name="Alice"),
            Employee(uid="34", first_name="Bob"),
        ],
        pay_classes=[PayClass(uid="pc", name="Foreman")],
        used_job_status_uids={"12"},
    )


class CoverSheetDialogStoredBidTests(_DialogCoverSheetPathFixture):
    """Every stored field is shown, saved back as stored, and edited alone."""

    FORM_VALUES: ClassVar[dict] = {
        "job_status_uid": 12,
        "job_name": "Harbor School",
        "estimator_uid": 34,
        "notes": "First line\nSecond line",
        "bid_date": dt.datetime(2026, 3, 15, 10, 30),
        "bid_no": 56,
        "job_id": "J-78",
        "measure_base": 1,
        "takeoff_increments": 2.5,
        "scale_style": 2,
        "scale_factor1": 1.0,
        "scale_factor2": 240.0,
        "page_width": 1682.0,
        "page_height": 1189.0,
    }
    LISTS_OF_THE_BID: ClassVar[set] = {
        "folders",
        "pages_without_folder",
        "job_statuses",
    }
    NOT_SAVED_BY_THE_SHEET: ClassVar[set] = {
        "bid_uid",
        "employees",
        "pay_classes",
        "used_job_status_uids",
        "unread_families",
    }
    FOLDER_OF_PAGE: ClassVar[dict] = {"p1": None, "p2": "f1", "p3": "f2"}

    def setUp(self):
        super().setUp()
        self.data = _editable_stored_bid()
        self.dialog = self._open(self.data)

    def _open(self, data, **options):
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(), None, data, **options
        )
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        return dialog

    def _stored_pages(self):
        folder = self.data.folders["f1"]
        nested = folder.subfolders["f2"]
        pages = [*nested.pages, *folder.pages, *self.data.pages_without_folder]
        rows = []
        for sequence, page in enumerate(pages, start=1):
            row = dataclasses.asdict(page)
            row["overlay_path"] = row.pop("overlay_image_path")
            row["folder_uid"] = self.FOLDER_OF_PAGE[page.uid]
            row["sequence"] = sequence
            rows.append(row)
        return rows

    def _changes(self, before):
        after = self.dialog.get_updates()
        self.assertEqual(after.keys(), before.keys())
        return {key: after[key] for key in after if after[key] != before[key]}

    def test_every_field_of_the_stored_bid_is_in_the_table(self):
        stored = {field.name for field in dataclasses.fields(CoverSheetData)}
        self.assertEqual(
            stored,
            self.FORM_VALUES.keys()
            | self.LISTS_OF_THE_BID
            | self.NOT_SAVED_BY_THE_SHEET,
        )
        self.assertEqual(
            self.dialog.get_updates().keys(),
            self.FORM_VALUES.keys()
            | {
                "pages",
                "folders",
                "new_folders",
                "deleted_page_uids",
                "deleted_folder_uids",
                "job_statuses",
            },
        )

    def test_every_field_is_shown(self):
        dialog = self.dialog
        self.assertEqual(
            {
                "job_status_uid": dialog.combo_job_status.currentText(),
                "job_name": dialog.edit_project_name.text(),
                "estimator_uid": dialog.combo_estimator.currentText(),
                "notes": dialog.edit_notes.toPlainText(),
                "bid_date": (
                    dialog.date_edit.date().toString("yyyy-MM-dd"),
                    dialog.combo_time.currentText(),
                ),
                "bid_no": dialog.edit_bid_no.text(),
                "job_id": dialog.edit_job_id.text(),
                "measure_base": (
                    dialog.radio_inches.isChecked(),
                    dialog.radio_mm.isChecked(),
                ),
                "takeoff_increments": dialog.edit_takeoff_increments.text(),
                "scale_style": dialog.combo_pref_scale_style.currentText(),
                "scale": dialog.combo_pref_scale.currentText(),
                "page_size": dialog.combo_pref_page_size.currentText(),
            },
            {
                "job_status_uid": "Won",
                "job_name": "Harbor School",
                "estimator_uid": "Bob",
                "notes": "First line\nSecond line",
                "bid_date": ("2026-03-15", "10:30 AM"),
                "bid_no": "56",
                "job_id": "J-78",
                "measure_base": (False, True),
                "takeoff_increments": "2.5",
                "scale_style": COVER_SHEET_DIALOG_CHOICE_CIVIL,
                "scale": '1" = 20\' 0"',
                "page_size": "2A0 (1189 x 1682)",
            },
        )

    def test_a_bid_that_was_not_edited_is_saved_back_as_stored(self):
        self.assertEqual(
            self.dialog.get_updates(),
            {
                **self.FORM_VALUES,
                "pages": self._stored_pages(),
                "folders": [
                    {"uid": "f1", "name": "Arch", "parent_uid": None},
                    {"uid": "f2", "name": "Details", "parent_uid": "f1"},
                ],
                "new_folders": [],
                "deleted_page_uids": [],
                "deleted_folder_uids": [],
                "job_statuses": [
                    {"uid": "11", "name": "Open", "locked": False, "sequence": 4},
                    {"uid": "12", "name": "Won", "locked": False, "sequence": 5},
                    {"uid": "13", "name": "Closed", "locked": True, "sequence": 6},
                ],
            },
        )

    def test_a_bid_without_status_and_estimator_stays_without_them(self):
        self.data.job_status_uid = ""
        self.data.estimator_uid = ""
        dialog = self._open(self.data)
        self.assertEqual(
            (
                dialog.combo_job_status.currentText(),
                dialog.combo_job_status.isEnabled(),
            ),
            ("", True),
        )
        self.assertEqual(dialog.combo_estimator.currentText(), "")
        updates = dialog.get_updates()
        self.assertIsNone(updates["job_status_uid"])
        self.assertIsNone(updates["estimator_uid"])

    def test_an_imperial_bid_shows_its_unit_and_whole_increments(self):
        self.data.measure_base = 0
        self.data.takeoff_increments = 3.0
        dialog = self._open(self.data)
        self.assertEqual(
            dialog.label_increments_unit.text(), COVER_SHEET_DIALOG_LABEL_INCHES
        )
        self.assertEqual(dialog.edit_takeoff_increments.text(), "3")
        updates = dialog.get_updates()
        self.assertEqual(
            (updates["measure_base"], updates["takeoff_increments"]), (0, 3.0)
        )

    def test_every_time_of_the_list_and_the_first_day_of_a_year_are_kept(self):
        for minutes in range(8 * 60, 17 * 60 + 1, 30):
            hour, minute = divmod(minutes, 60)
            with self.subTest(hour=hour, minute=minute):
                self.data.bid_date = f"2026 01 01 {hour} {minute} 0"
                self.assertEqual(
                    self._open(self.data).get_updates()["bid_date"],
                    dt.datetime(2026, 1, 1, hour, minute),
                )

    def test_each_unit_brings_its_increment_also_for_an_empty_field(self):
        dialog = self.dialog
        for button, shown, saved in (
            (dialog.radio_inches, "1", 1.0),
            (dialog.radio_mm, "10", 10.0),
        ):
            with self.subTest(shown):
                button.setChecked(True)
                self.assertEqual(dialog.edit_takeoff_increments.text(), shown)
                dialog.edit_takeoff_increments.clear()
                self.assertEqual(dialog.get_updates()["takeoff_increments"], saved)

    def _shown_fields(self, fields):
        dialog = self.dialog

        def area(widget):
            return QtCore.QRect(
                widget.mapTo(dialog, QtCore.QPoint(0, 0)), widget.size()
            )

        areas = {name: area(field) for name, field in fields.items()}
        for name, field in fields.items():
            self.assertTrue(field.isVisible(), name)
            self.assertTrue(dialog.rect().contains(areas[name]), name)
            for other, other_area in areas.items():
                self.assertFalse(
                    other != name and areas[name].intersects(other_area), (name, other)
                )
        beside = {}
        for label in dialog.findChildren(QtWidgets.QLabel):
            if not label.isVisible() or not label.text().endswith(":"):
                continue
            box = area(label)
            for name, found in areas.items():
                self.assertFalse(
                    found.intersects(box) and fields[name] is not label,
                    (label.text(), name),
                )
            right = [
                (found.left(), name)
                for name, found in areas.items()
                if found.left() > box.right()
                and found.top() <= box.center().y() <= found.bottom()
            ]
            if right:
                beside[label.text()] = min(right)[1]
        return beside

    def test_every_field_stands_beside_its_label(self):
        dialog = self.dialog
        dialog.show()
        self.assertEqual(
            self._shown_fields(
                {
                    "status": dialog.combo_job_status,
                    "status picker": dialog._btn_job_status_picker,
                    "number": dialog.edit_bid_no,
                    "name": dialog.edit_project_name,
                    "job": dialog.edit_job_id,
                    "estimator": dialog.combo_estimator,
                    "estimator picker": dialog._btn_employees,
                    "notes": dialog.edit_notes,
                    "date": dialog.date_edit,
                    "time": dialog.combo_time,
                    "ok": dialog.ok_button,
                    "cancel": dialog.cancel_button,
                    "areas": dialog.btn_bid_areas,
                    "tree": dialog.plan_tree,
                    "add": dialog._add_btn,
                    "import": dialog._import_btn,
                    "folder": dialog._new_folder_btn,
                    "copy": dialog._duplicate_btn,
                    "delete": dialog._delete_btn,
                }
            ),
            {
                "Job status:": "status",
                "No.:": "number",
                "Project name:": "name",
                "Job No.:": "job",
                "Estimator:": "estimator",
                "Notes:": "notes",
                "Bid date:": "date",
                "Bid time:": "time",
            },
        )
        dialog._tab_widget.setCurrentIndex(1)
        self.app.processEvents()
        self.assertEqual(
            self._shown_fields(
                {
                    "inches": dialog.radio_inches,
                    "millimeters": dialog.radio_mm,
                    "increments": dialog.edit_takeoff_increments,
                    "unit": dialog.label_increments_unit,
                    "size": dialog.combo_pref_page_size,
                    "style": dialog.combo_pref_scale_style,
                    "scale": dialog.combo_pref_scale,
                }
            ),
            {
                "Base measurement:": "inches",
                "Takeoff in increments of:": "increments",
                "Page size:": "size",
                "Scale style:": "style",
                "Scale:": "scale",
            },
        )
        self.assertEqual(dialog.date_edit.text(), "03/15/2026")
        self.assertTrue(dialog.date_edit.calendarPopup())

    def test_the_tree_and_its_buttons_say_what_they_are(self):
        dialog = self.dialog
        header = dialog.plan_tree.headerItem()
        self.assertEqual(
            [header.text(column) for column in range(8)],
            [
                "Sheet No.",
                "Sheet Name",
                "Page Size",
                "Scale",
                "Image File",
                "Overlay Image",
                "Index",
                "Show",
            ],
        )
        for button, tooltip in (
            (dialog._add_btn, "Insert new blank page"),
            (dialog._import_btn, "Insert new image page"),
            (dialog._new_folder_btn, "New folder"),
            (dialog._duplicate_btn, "Duplicate pages"),
            (dialog._delete_btn, "Delete"),
        ):
            self.assertEqual(button.toolTip(), tooltip)
            self.assertFalse(button.icon().isNull(), tooltip)
        dialog._new_folder_btn.click()
        dialog._add_btn.click()
        for uid, item in dialog._page_items.items():
            with self.subTest(uid):
                self.assertEqual([item.text(4), item.text(5)], ["", ""])
                self.assertTrue(item.icon(0).isNull())
                self.assertFalse(item.icon(1).isNull())
                for column in (4, 5):
                    browse, clear = _path_support__path_buttons(dialog, item, column)
                    self.assertEqual(browse.text(), "...")
                    self.assertFalse(clear.icon().isNull())
        for item in (
            *dialog._folder_items.values(),
            dialog._new_folder_items["new_folder_0"][0],
        ):
            self.assertEqual([item.text(column) for column in range(1, 8)], [""] * 7)
        for button in (dialog._btn_job_status_picker, dialog._btn_employees):
            self.assertEqual(button.text(), "...")

    def test_the_cancel_button_closes_the_sheet_without_a_save(self):
        save = Mock()
        dialog = self._open(
            self.data, sources=CoverSheetDialogSources(save_cover_sheet_fn=save)
        )
        dialog.show()
        dialog.edit_project_name.setText("Changed")
        dialog.cancel_button.click()
        self.assertFalse(dialog.isVisible())
        self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Rejected)
        save.assert_not_called()

    def test_the_stored_folders_open_expanded(self):
        for uid in ("f1", "f2"):
            self.assertTrue(self.dialog._folder_items[uid].isExpanded(), uid)

    def test_every_preferred_scale_and_page_size_of_the_lists_is_kept(self):
        for style, scales in SCALES_BY_STYLE.items():
            for factor1, factor2, label in scales:
                with self.subTest(style=style, scale=label):
                    self.data.scale_style = style
                    self.data.scale_factor1 = factor1
                    self.data.scale_factor2 = factor2
                    dialog = self._open(self.data)
                    self.assertEqual(dialog.combo_pref_scale.currentText(), label)
                    updates = dialog.get_updates()
                    self.assertEqual(
                        (
                            updates["scale_style"],
                            updates["scale_factor1"],
                            updates["scale_factor2"],
                        ),
                        (style, factor1, factor2),
                    )
        for name, width, height in PREF_PAGE_SIZES:
            with self.subTest(size=name):
                self.data.page_width = width
                self.data.page_height = height
                dialog = self._open(self.data)
                self.assertTrue(
                    dialog.combo_pref_page_size.currentText().startswith(f"{name} (")
                )
                updates = dialog.get_updates()
                self.assertEqual(
                    (updates["page_width"], updates["page_height"]), (width, height)
                )

    def test_a_preferred_size_is_shown_whichever_side_is_stored_first(self):
        for size in ((24.0, 36.0), (35.95, 24.05), (24.05, 36.05)):
            with self.subTest(size):
                self.data.page_width, self.data.page_height = size
                self.assertEqual(
                    self._open(self.data).combo_pref_page_size.currentText(),
                    'D (24.0" x 36.0")',
                )
        self.data.page_width, self.data.page_height = 8.5, 11.0
        self.assertEqual(
            self._open(self.data).combo_pref_page_size.currentText(),
            'A (8.5" x 11.0")',
        )

    def test_each_edited_field_alone_reaches_the_save(self):
        dialog = self.dialog

        def choose(combo, text):
            index = combo.findText(text)
            self.assertGreaterEqual(index, 0, text)
            combo.setCurrentIndex(index)

        edits = {
            "job_status_uid": (
                lambda: choose(dialog.combo_job_status, "Open"),
                {"job_status_uid": 11},
            ),
            "job_name": (
                lambda: dialog.edit_project_name.setText("Pier House"),
                {"job_name": "Pier House"},
            ),
            "estimator_uid": (
                lambda: choose(dialog.combo_estimator, "Alice"),
                {"estimator_uid": 33},
            ),
            "notes": (
                lambda: dialog.edit_notes.setPlainText("Third line"),
                {"notes": "Third line"},
            ),
            "bid_date": (
                lambda: dialog.date_edit.setDate(QtCore.QDate(2027, 4, 16)),
                {"bid_date": dt.datetime(2027, 4, 16, 10, 30)},
            ),
            "bid_date time": (
                lambda: choose(dialog.combo_time, "4:00 PM"),
                {"bid_date": dt.datetime(2026, 3, 15, 16, 0)},
            ),
            "bid_no": (lambda: dialog.edit_bid_no.setText("57"), {"bid_no": 57}),
            "job_id": (
                lambda: dialog.edit_job_id.setText("J-79"),
                {"job_id": "J-79"},
            ),
            "takeoff_increments": (
                lambda: dialog.edit_takeoff_increments.setText("3.5"),
                {"takeoff_increments": 3.5},
            ),
            "scale_factor2": (
                lambda: choose(dialog.combo_pref_scale, '1" = 50\' 0"'),
                {"scale_factor2": 600.0},
            ),
            "scale_factor1": (
                lambda: choose(dialog.combo_pref_scale, '1" = 1"'),
                {"scale_factor2": 1.0},
            ),
            "scale_style": (
                lambda: choose(
                    dialog.combo_pref_scale_style, COVER_SHEET_DIALOG_CHOICE_METRIC
                ),
                {"scale_style": 3, "scale_factor2": 1000.0},
            ),
            "page_width": (
                lambda: choose(dialog.combo_pref_page_size, "A4 (210 x 297)"),
                {"page_width": 297.0, "page_height": 210.0},
            ),
            "page_height": (
                lambda: choose(dialog.combo_pref_page_size, 'E (30.0" x 42.0")'),
                {"page_width": 42.0, "page_height": 30.0},
            ),
            "measure_base": (
                lambda: dialog.radio_inches.setChecked(True),
                {
                    "measure_base": 0,
                    "takeoff_increments": 1.0,
                    "scale_style": 1,
                    "scale_factor1": 0.125,
                    "scale_factor2": 12.0,
                    "page_width": 42.0,
                    "page_height": 30.0,
                },
            ),
        }
        self.assertEqual(
            {name.split()[0] for name in edits}, set(self.FORM_VALUES), "a new field"
        )
        for name, (edit, expected) in edits.items():
            with self.subTest(name):
                self.data = _editable_stored_bid()
                self.dialog = dialog = self._open(self.data)
                before = dialog.get_updates()
                edit()
                self.assertEqual(self._changes(before), expected)
                both = {
                    key: {**self.FORM_VALUES, **expected}[key]
                    for pair in (
                        ("scale_factor1", "scale_factor2"),
                        ("page_width", "page_height"),
                    )
                    if expected.keys() & set(pair)
                    for key in pair
                }
                self.assertEqual(dialog.get_changes(), {**expected, **both})

    def test_each_edited_page_field_alone_reaches_its_own_row(self):
        def item(uid):
            return self.dialog._page_items[uid]

        def choose(uid, column, label):
            combo = _path_support__combo_editor(self.dialog, item(uid), column)
            index = combo.findText(label)
            self.assertGreaterEqual(index, 0, label)
            _path_support__select_combo(self.dialog, item(uid), column, index)
            self.assertEqual(item(uid).text(column), label)

        edits = (
            ("p2", lambda: item("p2").setText(1, "Renamed"), {"name": "Renamed"}),
            (
                "p1",
                lambda: choose("p1", 2, 'D (24" x 36")'),
                {"width": 36.0, "height": 24.0},
            ),
            (
                "p1",
                lambda: choose("p1", 3, "1 : 500"),
                {"scale_factor1": 1.0, "scale_factor2": 500.0},
            ),
            ("p3", lambda: choose("p3", 7, SHOW_LABELS[0]), {"show_mode": 0}),
        )
        for uid, edit, expected in edits:
            with self.subTest(expected):
                self.data = _editable_stored_bid()
                self.dialog = self._open(self.data)
                before = self.dialog.get_updates()
                rows = [dict(row) for row in before["pages"]]
                next(row for row in rows if row["uid"] == uid).update(expected)
                edit()
                self.assertEqual(self._changes(before), {"pages": rows})
                self.assertEqual(
                    self.dialog.get_changes(), {"pages": [{"uid": uid, **expected}]}
                )

    def test_a_renamed_folder_alone_reaches_the_save(self):
        before = self.dialog.get_updates()
        self.dialog._folder_items["f2"].setText(0, "Sections")
        self.assertEqual(
            self._changes(before),
            {
                "folders": [
                    {"uid": "f1", "name": "Arch", "parent_uid": None},
                    {"uid": "f2", "name": "Sections", "parent_uid": "f1"},
                ]
            },
        )
        self.assertEqual(
            self.dialog.get_changes(), {"folders": [{"uid": "f2", "name": "Sections"}]}
        )

    def test_a_retyped_path_of_the_same_file_is_saved_as_typed(self):
        for column, key, typed in (
            (4, "image_path", "./image-3.pdf"),
            (5, "overlay_path", "./overlay-3.pdf"),
        ):
            with self.subTest(key):
                self.data = _editable_stored_bid()
                self.dialog = self._open(self.data)
                before = self.dialog.get_updates()["pages"][0]
                editor = _path_support__path_editor(
                    self.dialog, self.dialog._page_items["p3"], column
                )
                editor.pathCommitted.emit(typed)
                after = self.dialog.get_updates()["pages"][0]
                self.assertEqual(after[key], typed)
                self.assertEqual(after["index"], before["index"])

    def test_a_page_and_a_folder_moved_in_the_tree_reach_the_saved_rows(self):
        dialog = self.dialog
        self.data.folders["f1"].subfolders["f0"] = CoverSheetFolder(
            uid="f0", name="Zones"
        )
        dialog = self.dialog = self._open(self.data)
        tree = dialog.plan_tree
        page = dialog._page_items["p1"]
        tree.takeTopLevelItem(tree.indexOfTopLevelItem(page))
        dialog._folder_items["f0"].addChild(page)
        dialog._on_tree_items_moved([page])
        nested = dialog._folder_items["f1"]
        self.assertEqual(
            _path_support__child_labels(nested), ["Details", "Zones", "S-2"]
        )
        dialog._folder_items["f2"].setText(0, "zz last")
        self.assertEqual(
            _path_support__child_labels(nested), ["Zones", "zz last", "S-2"]
        )
        self.assertEqual(
            [
                (row["uid"], row["folder_uid"], row["sequence"])
                for row in dialog.get_updates()["pages"]
            ],
            [("p1", "f0", 1), ("p3", "f2", 2), ("p2", "f1", 3)],
        )
        self.assertEqual(
            {row["uid"]: row["parent_uid"] for row in dialog.get_updates()["folders"]},
            {"f0": "f1", "f1": None, "f2": "f1"},
        )
        _path_support__path_editor(dialog, page, 5).pathCommitted.emit("moved.pdf")
        self.assertEqual(dialog.get_updates()["pages"][0]["overlay_path"], "moved.pdf")

    def test_a_new_page_and_a_new_folder_can_be_moved_together(self):
        dialog = self.dialog
        tree = dialog.plan_tree
        dialog._add_new_page()
        tree.clearSelection()
        dialog._add_new_folder()
        page = dialog._page_items["new_0"]
        folder = dialog._new_folder_items["new_folder_0"][0]
        for item in (folder, page):
            tree.takeTopLevelItem(tree.indexOfTopLevelItem(item))
            tree.addTopLevelItem(item)
        dialog._on_tree_items_moved([folder, page])
        self.assertEqual(
            _path_support__top_level_labels(dialog),
            ["Arch", folder.text(0), "S-1", page.text(0)],
        )
        _path_support__path_editor(dialog, page, 5).pathCommitted.emit("moved.pdf")
        saved = dialog.get_updates()
        self.assertEqual(saved["pages"][-1]["overlay_path"], "moved.pdf")
        self.assertIsNone(saved["pages"][-1]["uid"])
        self.assertEqual(
            saved["new_folders"],
            [
                {
                    "local_uid": "new_folder_0",
                    "name": COVER_SHEET_DIALOG_LABEL_NEW_FOLDER,
                    "parent_uid": None,
                }
            ],
        )
        tree.setCurrentItem(page)
        folder.setText(0, "A first folder")
        self.assertIs(tree.currentItem(), folder)
        dialog._folder_items["f1"].setText(0, "Zulu")
        self.assertEqual(
            _path_support__top_level_labels(dialog),
            ["A first folder", "Zulu", "S-1", page.text(0)],
        )


class CoverSheetDialogStoredValueTests(_DialogCoverSheetPathFixture):
    """The sheet shows the stored values and saves only what the person changed."""

    def _open(self, *, create_mode=False, **stored):
        saves = []
        self.answers = []

        def save(updates):
            saves.append(updates)
            return self.answers.pop(0) if self.answers else True

        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            dataclasses.replace(_editable_stored_bid(), **stored),
            create_mode=create_mode,
            sources=CoverSheetDialogSources(save_cover_sheet_fn=save),
        )
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        dialog.show()
        return dialog, saves

    def _ok(self, dialog):
        dialog.ok_button.click()
        self.assertFalse(dialog.isVisible())
        self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)

    def test_ok_refuses_a_number_that_cannot_be_used_and_keeps_the_text(self):
        bid = COVER_SHEET_DIALOG_MESSAGE_THE_BID_NUMBER_MUST_BE
        increment = COVER_SHEET_DIALOG_MESSAGE_THE_TAKEOFF_INCREMENT_MUST_BE
        for name, message, tab, refused in (
            ("edit_bid_no", bid, 0, ("12A", "abc", "-1", "-5", "2.5", "nan", "inf")),
            (
                "edit_takeoff_increments",
                increment,
                1,
                ("12A", "abc", "-1", "-5", "2,5", "nan", "inf", "-inf", "1e999"),
            ),
        ):
            for text in refused:
                with self.subTest(name, text=text):
                    dialog, saves = self._open()
                    field = getattr(dialog, name)
                    field.setText(text)
                    with mock.patch(
                        "ost_visualizer.presentation.dialogs.cover_sheet.dialog."
                        "show_warning"
                    ) as warning:
                        dialog.ok_button.click()
                    warning.assert_called_once_with(
                        dialog,
                        COVER_SHEET_DIALOG_TITLE_COVER_SHEET,
                        message,
                        validation=True,
                    )
                    self.assertEqual(saves, [])
                    self.assertTrue(dialog.isVisible())
                    self.assertEqual(field.selectedText(), text)
                    self.assertIs(dialog.focusWidget(), field)
                    self.assertEqual(dialog._tab_widget.currentIndex(), tab)
                    field.setText("7")
                    self._ok(dialog)
                    self.assertEqual([list(row.values()) for row in saves], [[7]])

    def test_ok_accepts_zero_an_emptied_number_and_a_stored_negative_one(self):
        for bid_no, increments, texts, expected in (
            ("3", 2.5, ("0", "0"), {"bid_no": 0, "takeoff_increments": 0.0}),
            ("3", 2.5, ("", ""), {"bid_no": None, "takeoff_increments": 10.0}),
            ("-3", -2.5, None, {}),
        ):
            with self.subTest(texts=texts):
                dialog, saves = self._open(bid_no=bid_no, takeoff_increments=increments)
                if texts is not None:
                    dialog.edit_bid_no.setText(texts[0])
                    dialog.edit_takeoff_increments.setText(texts[1])
                dialog.edit_job_id.setText("J 9")
                self._ok(dialog)
                self.assertEqual(saves, [{"job_id": "J 9", **expected}])

    def test_a_stored_value_outside_the_lists_is_shown_and_left_alone(self):
        def text(name):
            return lambda dialog: getattr(dialog, name).currentText()

        def when(dialog):
            return dialog.date_edit.text().strip(), dialog.combo_time.currentText()

        for shown, expected, stored in (
            (when, ("03/15/2026", "6:45 PM"), {"bid_date": "2026 03 15 18 45 0"}),
            (when, ("03/15/2026", "12:00 AM"), {"bid_date": "2026 03 15 0 0 0"}),
            (when, ("03/15/2026", "12:10 PM"), {"bid_date": "2026 03 15 12 10 0"}),
            (when, ("03/15/2026", "9:30 AM"), {"bid_date": "2026 03 15 9 30 45"}),
            (when, ("", "8:00 AM"), {"bid_date": ""}),
            (when, ("", "8:00 AM"), {"bid_date": "not a date"}),
            (when, ("", "8:00 AM"), {"bid_date": "2026 03 15 25 0 0"}),
            (when, ("", "8:00 AM"), {"bid_date": "1850 03 15 8 0 0"}),
            (
                text("combo_pref_page_size"),
                'Custom (36.0" x 48.0")',
                {"page_width": 48.0, "page_height": 36.0},
            ),
            (
                text("combo_pref_page_size"),
                'Custom (24.4" x 36.4")',
                {"page_width": 36.4, "page_height": 24.4},
            ),
            (
                text("combo_pref_page_size"),
                "Custom (300 x 500)",
                {"page_width": 300.0, "page_height": 500.0},
            ),
            (
                text("combo_pref_scale"),
                '0.2" = 1\' 0"',
                {"scale_style": 1, "scale_factor1": 0.2, "scale_factor2": 12.0},
            ),
            (text("combo_pref_scale"), "1 : 99", {"scale_factor2": 99.0}),
            (text("combo_pref_scale"), "Custom", {"scale_factor2": 0.0}),
            (
                text("combo_pref_scale"),
                '1/4" = 1\' 0"',
                {"scale_style": 9, "scale_factor1": 0.25, "scale_factor2": 12.0},
            ),
            (text("combo_job_status"), "Unknown (99)", {"job_status_uid": "99"}),
            (text("combo_job_status"), "Unknown (0)", {"job_status_uid": "0"}),
            (text("combo_estimator"), "Unknown (98)", {"estimator_uid": "98"}),
            (lambda dialog: dialog.edit_job_id.text(), " J ", {"job_id": " J "}),
            (lambda dialog: dialog.edit_bid_no.text(), "A7", {"bid_no": "A7"}),
            (lambda dialog: dialog.radio_mm.isChecked(), False, {"measure_base": 2}),
            (
                lambda dialog: dialog.edit_notes.toPlainText(),
                "a\nb",
                {"notes": "a\r\nb"},
            ),
        ):
            with self.subTest(stored):
                dialog, saves = self._open(**stored)
                self.assertEqual(shown(dialog), expected)
                self._ok(dialog)
                self.assertEqual(saves, [])

    def test_a_shown_stored_value_can_be_chosen_again(self):
        dialog, saves = self._open(
            bid_date="2026 03 15 18 45 20",
            page_width=48.0,
            page_height=36.0,
            scale_factor2=99.0,
            job_status_uid="11",
            estimator_uid="98",
        )
        for combo in (
            dialog.combo_time,
            dialog.combo_pref_page_size,
            dialog.combo_pref_scale,
            dialog.combo_estimator,
        ):
            index = combo.currentIndex()
            combo.setCurrentIndex(0)
            self.assertNotEqual(index, 0)
            combo.setCurrentIndex(index)
        self._ok(dialog)
        self.assertEqual(saves, [])

    def test_the_time_of_the_bid_stands_in_order_and_is_kept_with_a_new_date(self):
        dialog, saves = self._open(bid_date="2026 03 15 10 10 20")
        times = [dialog.combo_time.itemText(i) for i in range(20)]
        self.assertEqual(times[4:6], ["10:00 AM", "10:10 AM"])
        dialog.date_edit.setDate(QtCore.QDate(2027, 4, 16))
        self._ok(dialog)
        self.assertEqual(saves, [{"bid_date": dt.datetime(2027, 4, 16, 10, 10, 20)}])
        dialog, saves = self._open(bid_date="2026 03 15 10 30 20")
        self.assertEqual(dialog.combo_time.currentText(), "10:30 AM")
        dialog.date_edit.setDate(QtCore.QDate(2027, 4, 16))
        self._ok(dialog)
        self.assertEqual(saves, [{"bid_date": dt.datetime(2027, 4, 16, 10, 30, 20)}])

    def test_a_page_size_is_saved_with_both_sides(self):
        dialog, saves = self._open(page_width=36.0, page_height=30.0)
        index = dialog.combo_pref_page_size.findText('D (24.0" x 36.0")')
        dialog.combo_pref_page_size.setCurrentIndex(index)
        self._ok(dialog)
        self.assertEqual(saves, [{"page_width": 36.0, "page_height": 24.0}])

    PAGE_SIZE = 2
    SCALE = 3
    SHOW = 7

    def _open_page(self, **page):
        stored = _editable_stored_bid().pages_without_folder[0]
        return self._open(pages_without_folder=[dataclasses.replace(stored, **page)])

    def _open_list(self, dialog, column):
        tree = dialog.plan_tree
        index = tree.indexFromItem(dialog._page_items["p1"], column)
        tree.clicked.emit(index)
        editor = tree.indexWidget(index)
        self.assertIsInstance(editor, QtWidgets.QComboBox)
        self.assertEqual(editor.geometry(), tree.visualRect(index))
        return editor

    def _leave_list(self, dialog, column):
        editor = self._open_list(dialog, column)
        closed = Mock()
        dialog.plan_tree.itemDelegateForColumn(column).closeEditor.connect(closed)
        self.app.sendEvent(
            editor,
            QtGui.QFocusEvent(
                QtCore.QEvent.Type.FocusOut, QtCore.Qt.FocusReason.MouseFocusReason
            ),
        )
        closed.assert_called_once()

    def _choose(self, dialog, column, label):
        editor = self._open_list(dialog, column)
        row = editor.findText(label)
        self.assertNotEqual(row, -1, label)
        closed = Mock()
        dialog.plan_tree.itemDelegateForColumn(column).closeEditor.connect(closed)
        editor.setCurrentIndex(row)
        editor.activated.emit(row)
        closed.assert_called_once()

    def test_leaving_the_page_size_list_without_a_choice_changes_nothing(self):
        for width, height in (
            (36.0, 24.0),
            (24.0, 36.0),
            (35.6, 23.7),
            (23.7, 35.6),
            (20.0, 10.0),
            (10.0, 20.0),
        ):
            with self.subTest(width=width, height=height):
                dialog, saves = self._open_page(width=width, height=height)
                self._leave_list(dialog, self.PAGE_SIZE)
                self._ok(dialog)
                self.assertEqual(saves, [])

    def test_a_chosen_page_size_keeps_the_direction_of_the_page(self):
        for stored, label, saved in (
            ((36.0, 24.0), 'B (11" x 17")', (17.0, 11.0)),
            ((24.0, 36.0), 'B (11" x 17")', (11.0, 17.0)),
            ((20.0, 10.0), 'B (11" x 17")', (17.0, 11.0)),
            ((10.0, 20.0), 'B (11" x 17")', (11.0, 17.0)),
            ((24.0, 24.0), 'B (11" x 17")', (17.0, 11.0)),
            ((35.6, 23.7), 'D (24" x 36")', (36.0, 24.0)),
            ((23.7, 35.6), 'D (24" x 36")', (24.0, 36.0)),
            ((36.0, 24.0), 'D (24" x 36")', None),
            ((24.0, 36.0), 'D (24" x 36")', None),
            ((20.0, 10.0), 'Custom (10.0" x 20.0")', None),
            ((10.0, 20.0), 'Custom (10.0" x 20.0")', None),
        ):
            with self.subTest(stored=stored, label=label):
                dialog, saves = self._open_page(width=stored[0], height=stored[1])
                self._choose(dialog, self.PAGE_SIZE, label)
                self.assertEqual(dialog._page_items["p1"].text(self.PAGE_SIZE), label)
                self._leave_list(dialog, self.PAGE_SIZE)
                self._ok(dialog)
                rows = (
                    [{"uid": "p1", "width": saved[0], "height": saved[1]}]
                    if (saved)
                    else []
                )
                self.assertEqual(saves, [{"pages": rows}] if rows else [])

    def test_leaving_another_list_without_a_choice_changes_nothing(self):
        for column, page in (
            (self.SCALE, {"scale_factor1": 0.1259, "scale_factor2": 12.009}),
            (self.SHOW, {"image_path": "image-1.pdf", "show_mode": 2}),
        ):
            with self.subTest(page):
                dialog, saves = self._open_page(**page)
                self._leave_list(dialog, column)
                self._ok(dialog)
                self.assertEqual(saves, [])

    def test_an_empty_date_takes_a_time_only_after_a_date(self):
        dialog, saves = self._open(bid_date="")
        self.assertFalse(dialog.combo_time.isEnabled())
        dialog.set_interactive(False)
        dialog.set_interactive(True)
        self.assertFalse(dialog.combo_time.isEnabled())
        dialog.date_edit.setDate(QtCore.QDate(2027, 4, 16))
        self.assertTrue(dialog.combo_time.isEnabled())
        self._ok(dialog)
        self.assertEqual(saves, [{"bid_date": dt.datetime(2027, 4, 16, 8, 0)}])

    def test_an_empty_date_can_be_typed_stepped_or_picked(self):
        today = QtCore.QDate.currentDate()

        def pick(date):
            QtTest.QTest.mouseClick(
                date,
                QtCore.Qt.MouseButton.LeftButton,
                pos=QtCore.QPoint(date.width() - 6, date.height() // 2),
            )
            calendar = date.calendarWidget()
            self.assertEqual(
                (calendar.yearShown(), calendar.monthShown()),
                (today.year(), today.month()),
            )
            self.assertTrue(date.is_empty())
            calendar.activated.emit(QtCore.QDate(2027, 4, 16))

        for enter, expected in (
            (
                lambda date: QtTest.QTest.keyClicks(date, "04162027"),
                QtCore.QDate(2027, 4, 16),
            ),
            (lambda date: QtTest.QTest.keyClick(date, QtCore.Qt.Key.Key_Up), today),
            (pick, QtCore.QDate(2027, 4, 16)),
        ):
            with self.subTest(expected):
                dialog, _saves = self._open(bid_date="")
                dialog.date_edit.setFocus()
                enter(dialog.date_edit)
                self.assertEqual(dialog.date_edit.date(), expected)

    def test_spaces_and_texts_count_only_when_the_field_was_edited(self):
        stored = {"job_name": " Pier ", "job_id": " J ", "bid_no": "A7"}
        for edit, expected in (
            (lambda dialog: dialog.edit_notes.setPlainText("x"), {"notes": "x"}),
            (
                lambda dialog: dialog.edit_project_name.setText("Pier"),
                {"job_name": "Pier"},
            ),
            (lambda dialog: dialog.edit_job_id.setText(" K "), {"job_id": "K"}),
            (lambda dialog: dialog.edit_bid_no.setText("8"), {"bid_no": 8}),
            (lambda dialog: dialog.edit_bid_no.clear(), {"bid_no": None}),
        ):
            with self.subTest(expected):
                dialog, saves = self._open(**stored)
                edit(dialog)
                self._ok(dialog)
                self.assertEqual(saves, [expected])

    def test_values_changed_and_set_back_are_not_saved(self):
        dialog, saves = self._open()
        for field, value in (
            (dialog.edit_project_name, "Other"),
            (dialog.edit_takeoff_increments, "9"),
        ):
            stored = field.text()
            field.setText(value)
            field.setText(stored)
        dialog.radio_inches.setChecked(True)
        dialog.radio_mm.setChecked(True)
        dialog.edit_takeoff_increments.setText("2.5")
        self.assertEqual(
            dialog.get_changes(),
            {
                "scale_style": 3,
                "scale_factor1": 1.0,
                "scale_factor2": 100.0,
                "page_width": 1189.0,
                "page_height": 841.0,
            },
        )
        self.assertEqual(saves, [])

    def test_a_cleared_status_and_estimator_are_saved_as_none(self):
        dialog, saves = self._open(estimator_uid="98")
        dialog.combo_job_status.setEditText("")
        dialog.combo_estimator.setEditText("")
        self._ok(dialog)
        self.assertEqual(saves, [{"job_status_uid": None, "estimator_uid": None}])

    def test_a_status_that_no_longer_exists_locks_the_other_fields(self):
        dialog, saves = self._open(job_status_uid="99")
        self.assertFalse(dialog.edit_project_name.isEnabled())
        self.assertFalse(dialog.combo_time.isEnabled())
        self.assertTrue(dialog.combo_job_status.isEnabled())
        dialog.combo_job_status.setCurrentIndex(0)
        self.assertTrue(dialog.edit_project_name.isEnabled())
        self.assertTrue(dialog.combo_time.isEnabled())
        self._ok(dialog)
        self.assertEqual(saves, [{"job_status_uid": 11}])

    def test_a_picker_closed_with_ok_and_no_choice_keeps_the_missing_entry(self):
        for button, window, combo, stored in (
            (
                "_btn_job_status_picker",
                JobStatusesDialog,
                "combo_job_status",
                {"job_status_uid": "99"},
            ),
            (
                "_btn_employees",
                EmployeesDialog,
                "combo_estimator",
                {"estimator_uid": "99"},
            ),
        ):
            with self.subTest(button):
                dialog, saves = self._open(**stored)
                with (
                    patch.object(
                        window,
                        "exec",
                        lambda _self: QtWidgets.QDialog.DialogCode.Accepted,
                    ),
                    patch.object(
                        window,
                        "get_result",
                        lambda _self: PickerDialogResult(selected_uid="", items=[]),
                    ),
                ):
                    getattr(dialog, button).click()
                self.assertEqual(getattr(dialog, combo).currentText(), "Unknown (99)")
                self._ok(dialog)
                self.assertEqual(saves, [])

    def test_a_moved_page_sends_the_new_order_and_its_folder(self):
        dialog, saves = self._open()
        tree = dialog.plan_tree
        page = dialog._page_items["p1"]
        tree.takeTopLevelItem(tree.indexOfTopLevelItem(page))
        dialog._folder_items["f2"].addChild(page)
        dialog._on_tree_items_moved([page])
        self._ok(dialog)
        self.assertEqual(
            saves,
            [
                {
                    "pages": [
                        {"uid": "p3", "sequence": 1},
                        {"uid": "p1", "folder_uid": "f2", "sequence": 2},
                        {"uid": "p2", "sequence": 3},
                    ]
                }
            ],
        )

    def test_a_deleted_page_sends_nothing_about_the_others(self):
        dialog, saves = self._open()
        dialog.plan_tree.setCurrentItem(dialog._page_items["p3"])
        dialog._delete_btn.click()
        self._ok(dialog)
        self.assertEqual(saves, [{"deleted_page_uids": ["p3"]}])

    def test_a_new_page_sends_the_order_of_all_pages(self):
        dialog, saves = self._open()
        dialog.plan_tree.clearSelection()
        dialog._add_btn.click()
        self._ok(dialog)
        ((*others, added),) = [updates["pages"] for updates in saves]
        self.assertEqual(
            others,
            [
                {"uid": "p3", "sequence": 1},
                {"uid": "p2", "sequence": 2},
                {"uid": "p1", "sequence": 3},
            ],
        )
        self.assertEqual(
            (added["uid"], added["sequence"], added["width"], added["scale_factor2"]),
            (None, 4, 1682.0, 240.0),
        )

    def test_a_new_page_in_front_keeps_the_changes_of_the_later_pages(self):
        dialog, saves = self._open()
        dialog.plan_tree.clearSelection()
        dialog._add_btn.click()
        tree = dialog.plan_tree
        added = tree.takeTopLevelItem(tree.topLevelItemCount() - 1)
        tree.insertTopLevelItem(0, added)
        dialog._on_tree_items_moved([added])
        dialog._page_items["p1"].setText(1, "Lobby")
        self._ok(dialog)
        ((first, *others),) = [updates["pages"] for updates in saves]
        self.assertEqual((first["uid"], first["sequence"]), (None, 1))
        self.assertEqual(
            others,
            [
                {"uid": "p3", "sequence": 2},
                {"uid": "p2", "sequence": 3},
                {"uid": "p1", "name": "Lobby", "sequence": 4},
            ],
        )

    def test_the_page_count_read_from_a_pdf_is_not_a_change(self):
        dialog, saves = self._open()
        dialog._page_rows["p3"].apply_pdf_metadata((1, 2), ((1.0, 2.0, "A"),))
        self._ok(dialog)
        self.assertEqual(saves, [])

    def test_a_failed_save_keeps_the_changes_for_the_next_ok(self):
        dialog, saves = self._open()
        self.answers = [False]
        dialog.edit_notes.setPlainText("Typed notes")
        dialog.ok_button.click()
        self.assertTrue(dialog.isVisible())
        self._ok(dialog)
        self.assertEqual(saves, [{"notes": "Typed notes"}] * 2)

    def test_a_new_bid_sends_every_value_and_starts_today_at_eight(self):
        dialog, saves = self._open(
            create_mode=True, bid_date="", job_status_uid="99", estimator_uid="98"
        )
        today = QtCore.QDate.currentDate()
        self.assertEqual(dialog.combo_job_status.currentText(), "")
        self.assertEqual(dialog.combo_estimator.currentText(), "")
        expected = dialog.get_updates()
        self.assertEqual(
            expected["bid_date"],
            dt.datetime(today.year(), today.month(), today.day(), 8, 0),
        )
        self._ok(dialog)
        self.assertEqual(saves, [expected])
        self.assertEqual(expected["job_name"], "Harbor School")
        self.assertEqual(len(expected["pages"]), 3)


class CoverSheetDialogTreeEditingTests(_DialogCoverSheetPathFixture):
    """Which rows can be edited in the tree, and what their lists offer."""

    PAGE_SIZE = 2
    SCALE = 3
    IMAGE = 4
    OVERLAY = 5
    SHOW = 7
    SHOWN_SIZES = (
        'E1 (30" x 42")',
        'E (36" x 48")',
        'E (34" x 44")',
        'D (24" x 36")',
        'D (22" x 34")',
        'C (18" x 24")',
        'C (17" x 22")',
        'B (12" x 18")',
        'B (11" x 17")',
        'A (9" x 12")',
        'A (8" x 11")',
    )

    def _dialog(self, data=None, **options):
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            data or _editable_stored_bid(),
            **options,
        )
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        return dialog

    def _dialog_with_a_new_page(self, **options):
        dialog = self._dialog(**options)
        dialog.plan_tree.setCurrentItem(dialog._folder_items["f2"])
        dialog._add_new_page()
        self.assertIn("new_0", dialog._page_items)
        return dialog

    def _path_controls_enabled(self, dialog, column):
        return {
            uid: {
                control.isEnabled()
                for control in (
                    _path_support__path_editor(dialog, item, column),
                    *_path_support__path_buttons(dialog, item, column),
                )
            }
            for uid, item in dialog._page_items.items()
        }

    def _editable_lists(self, dialog, column):
        return {
            uid
            for uid, item in dialog._page_items.items()
            if _path_support__combo_editor(dialog, item, column) is not None
        }

    def test_a_locked_bid_locks_every_page_row_and_keeps_ok(self):
        dialog = self._dialog_with_a_new_page()
        pages = {"p1", "p2", "p3", "new_0"}
        closed = dialog.combo_job_status.findText("Closed")
        for locked in (True, False):
            with self.subTest(locked=locked):
                dialog.combo_job_status.setCurrentIndex(closed if locked else 0)
                for column in (self.IMAGE, self.OVERLAY):
                    self.assertEqual(
                        self._path_controls_enabled(dialog, column),
                        {uid: {not locked} for uid in pages},
                    )
                for column in (self.SCALE, self.SHOW):
                    self.assertEqual(
                        self._editable_lists(dialog, column),
                        set() if locked else pages,
                    )
                self.assertTrue(dialog.ok_button.isEnabled())
                self.assertTrue(dialog.combo_job_status.isEnabled())

    def test_without_a_license_no_overlay_can_be_changed(self):
        dialog = self._dialog_with_a_new_page(has_license=False)
        dialog._update_lock_state(False)
        self.assertFalse(dialog.plan_tree.dragEnabled())
        self.assertFalse(dialog.plan_tree.acceptDrops())
        pages = ("p1", "p2", "p3", "new_0")
        self.assertEqual(
            self._path_controls_enabled(dialog, self.OVERLAY),
            {uid: {False} for uid in pages},
        )
        self.assertEqual(
            self._path_controls_enabled(dialog, self.IMAGE),
            {uid: {True} for uid in pages},
        )

    def test_a_double_click_edits_the_name_of_a_page_or_folder(self):
        dialog = self._dialog_with_a_new_page()
        dialog._add_new_folder()
        page, new_page = dialog._page_items["p2"], dialog._page_items["new_0"]
        folder = dialog._folder_items["f1"]
        new_folder = dialog._new_folder_items["new_folder_0"][0]
        plain = QtWidgets.QTreeWidgetItem(["no page", "and no folder"])
        dialog.plan_tree.addTopLevelItem(plain)

        def edited_by_double_clicks():
            edited = []
            for item in (page, new_page, folder, new_folder, plain):
                for column in range(3):
                    with mock.patch.object(dialog.plan_tree, "editItem") as edit:
                        dialog.plan_tree.itemDoubleClicked.emit(item, column)
                    edited.extend((column, *call.args) for call in edit.mock_calls)
            return edited

        self.assertEqual(
            edited_by_double_clicks(),
            [(1, page, 1), (1, new_page, 1), (0, folder, 0), (0, new_folder, 0)],
        )
        dialog.combo_job_status.setCurrentIndex(
            dialog.combo_job_status.findText("Closed")
        )
        self.assertEqual(edited_by_double_clicks(), [])

    def test_a_click_opens_only_the_lists_a_page_can_edit(self):
        dialog = self._dialog_with_a_new_page()
        tree = dialog.plan_tree

        def opened_by_clicks():
            opened = []
            rows = {**dialog._page_items, **dialog._folder_items}
            with mock.patch.object(tree, "edit", side_effect=opened.append):
                for item in rows.values():
                    for column in range(tree.columnCount()):
                        tree.clicked.emit(tree.indexFromItem(item, column))
            names = {id(item): uid for uid, item in rows.items()}
            return {
                (names[id(tree.itemFromIndex(index))], index.column())
                for index in opened
            }

        self.assertEqual(
            opened_by_clicks(),
            {(uid, column) for uid in ("p1", "new_0") for column in (2, 3, 6, 7)}
            | {(uid, column) for uid in ("p2", "p3") for column in (3, 6, 7)},
        )
        dialog.combo_job_status.setCurrentIndex(
            dialog.combo_job_status.findText("Closed")
        )
        self.assertEqual(opened_by_clicks(), set())

    def test_duplicate_and_delete_follow_the_selection(self):
        dialog = self._dialog_with_a_new_page()
        dialog._add_new_folder()
        items = {
            **dialog._page_items,
            **dialog._folder_items,
            "new folder": dialog._new_folder_items["new_folder_0"][0],
        }
        for selected, duplicate, delete_allowed in (
            ((), False, False),
            (("p1",), True, True),
            (("new_0",), True, True),
            (("p1", "p2"), False, True),
            (("p1", "p2", "new_0"), False, True),
            (("p1", "p2", "p3", "new_0"), False, False),
            (("f1",), False, True),
            (("new folder",), False, True),
            (("p1", "f1"), False, True),
        ):
            with self.subTest(selected):
                dialog.plan_tree.clearSelection()
                for name in selected:
                    items[name].setSelected(True)
                self.assertEqual(
                    (dialog._duplicate_btn.isEnabled(), dialog._delete_btn.isEnabled()),
                    (duplicate, delete_allowed),
                )
        dialog.plan_tree.clearSelection()
        items["p1"].setSelected(True)
        for status, enabled in (("Closed", False), ("Open", True)):
            dialog.combo_job_status.setCurrentIndex(
                dialog.combo_job_status.findText(status)
            )
            self.assertEqual(
                (dialog._duplicate_btn.isEnabled(), dialog._delete_btn.isEnabled()),
                (enabled, enabled),
            )

    def test_the_last_page_can_be_duplicated_but_not_deleted(self):
        dialog = self._dialog(_path_support__cover_sheet_data())
        page = dialog.plan_tree.topLevelItem(0)
        dialog._add_new_folder()
        dialog.plan_tree.clearSelection()
        page.setSelected(True)
        self.assertEqual(
            (dialog._duplicate_btn.isEnabled(), dialog._delete_btn.isEnabled()),
            (True, False),
        )
        dialog.plan_tree.clearSelection()
        dialog._new_folder_items["new_folder_0"][0].setSelected(True)
        self.assertEqual(
            (dialog._duplicate_btn.isEnabled(), dialog._delete_btn.isEnabled()),
            (False, True),
        )

    def _labels(self, dialog, column):
        item = dialog.plan_tree.topLevelItem(0)
        combo = _path_support__combo_editor(dialog, item, column)
        labels = [combo.itemText(index) for index in range(combo.count())]
        return labels, combo.currentText(), item.text(column)

    def test_a_cell_without_a_list_shows_its_text_in_the_disabled_colour(self):
        enabled, disabled = QtGui.QColor("#ff0000"), QtGui.QColor("#0000ff")
        data = _editable_stored_bid()
        data.pages_without_folder[0].image_path = "image-1.pdf"
        dialog = self._dialog(data)
        tree = dialog.plan_tree
        for uid, column, shown in (
            ("p1", self.PAGE_SIZE, disabled),
            ("p1", self.SCALE, enabled),
            ("f1", self.SCALE, enabled),
        ):
            with self.subTest(uid=uid, column=column):
                item = dialog._page_items.get(uid) or dialog._folder_items[uid]
                item.setText(column, "MMMM")
                option = QtWidgets.QStyleOptionViewItem()
                option.rect = QtCore.QRect(0, 0, 200, 30)
                option.state = QtWidgets.QStyle.StateFlag.State_Enabled
                groups = QtGui.QPalette.ColorGroup
                for group in (groups.Active, groups.Inactive):
                    option.palette.setColor(
                        group, QtGui.QPalette.ColorRole.Text, enabled
                    )
                option.palette.setColor(
                    groups.Disabled, QtGui.QPalette.ColorRole.Text, disabled
                )
                image = QtGui.QImage(200, 30, QtGui.QImage.Format.Format_RGB32)
                image.fill(QtCore.Qt.GlobalColor.white)
                painter = QtGui.QPainter(image)
                tree.itemDelegateForColumn(column).paint(
                    painter, option, tree.indexFromItem(item, column)
                )
                painter.end()
                drawn = {
                    image.pixelColor(x, y).name() for x in range(200) for y in range(30)
                }
                self.assertEqual(
                    drawn & {enabled.name(), disabled.name()}, {shown.name()}
                )

    def test_a_page_with_any_image_has_no_page_size_list(self):
        data = _editable_stored_bid()
        data.pages_without_folder[0].image_path = "image-1.pdf"
        dialog = self._dialog_with_a_new_page(data=data)
        self.assertEqual(self._editable_lists(dialog, self.PAGE_SIZE), {"new_0"})

    def test_a_page_keeps_its_place_when_its_sheet_number_changes(self):
        data = _path_support__cover_sheet_data_with_pages()
        dialog = self._dialog(data)
        dialog._page_items["p3"].setText(0, "A001")
        self.assertEqual(
            _path_support__top_level_labels(dialog), ["A101", "A102", "A001"]
        )

    def test_the_edit_key_opens_no_name_on_a_locked_sheet(self):
        dialog = self._dialog()
        dialog.show()
        dialog._update_lock_state(True)
        tree = dialog.plan_tree
        for item in (dialog._page_items["p1"], dialog._folder_items["f1"]):
            for column in (0, 1):
                tree.setCurrentItem(item, column)
                QtTest.QTest.keyClick(tree, QtCore.Qt.Key.Key_F2)
                self.assertEqual(
                    tree.viewport().findChildren(
                        QtWidgets.QLineEdit,
                        options=QtCore.Qt.FindChildOption.FindDirectChildrenOnly,
                    ),
                    [],
                )

    def test_the_page_size_list_marks_the_stored_size(self):
        for size, shown in (
            ((42.0, 30.0), 'E1 (30" x 42")'),
            ((30.0, 42.0), 'E1 (30" x 42")'),
            ((24.0, 36.0), 'D (24" x 36")'),
            ((42.9, 30.9), 'E1 (30" x 42")'),
            ((41.1, 29.1), 'E1 (30" x 42")'),
            ((30.9, 42.9), 'E1 (30" x 42")'),
            ((44.0, 34.0), 'E (34" x 44")'),
            ((43.0, 30.0), 'Custom (30.0" x 43.0")'),
            ((42.0, 31.0), 'Custom (31.0" x 42.0")'),
            ((20.25, 40.5), 'Custom (20.2" x 40.5")'),
        ):
            with self.subTest(size):
                data = _path_support__cover_sheet_data()
                page = data.pages_without_folder[0]
                page.width, page.height = size
                labels, current, cell = self._labels(self._dialog(data), self.PAGE_SIZE)
                custom = [shown] if shown.startswith("Custom") else []
                self.assertEqual(labels, [*self.SHOWN_SIZES, *custom])
                self.assertEqual((current, cell), (shown, shown))

    def test_the_scale_list_marks_the_stored_scale(self):
        for scale, shown in (
            ((0.125, 12.0), '1/8" = 1\' 0"'),
            ((0.1259, 12.009), '1/8" = 1\' 0"'),
            ((0.1241, 11.991), '1/8" = 1\' 0"'),
            ((1.0, 500.0), "1 : 500"),
            ((0.127, 12.0), "1:94"),
            ((0.125, 12.02), "1:96"),
            ((1.0, 90.0), "1:90"),
            ((0.0, 12.0), "0.0000/12.0000"),
        ):
            with self.subTest(scale):
                labels, current, cell = self._labels(
                    self._dialog(
                        _path_support__cover_sheet_data(
                            scale_factor1=scale[0], scale_factor2=scale[1]
                        )
                    ),
                    self.SCALE,
                )
                known = [label for _factor1, _factor2, label in ALL_SCALES]
                self.assertEqual(labels, known if shown in known else [*known, shown])
                self.assertEqual((current, cell), (shown, shown))

    def test_the_shown_image_list_offers_only_the_images_of_the_page(self):
        original, overlay, both = (SHOW_LABELS[mode] for mode in range(3))
        for image, overlay_image, mode, offered, shown in (
            ("", "", 0, [original], original),
            ("a.pdf", "", 0, [original], original),
            ("", "b.pdf", 1, [overlay], overlay),
            ("a.pdf", "b.pdf", 1, [original, overlay, both], overlay),
            ("a.pdf", "b.pdf", 2, [original, overlay, both], both),
        ):
            with self.subTest(image=image, overlay=overlay_image, mode=mode):
                dialog = self._dialog(
                    _path_support__cover_sheet_data(
                        image_path=image,
                        overlay_image_path=overlay_image,
                        show_mode=mode,
                    )
                )
                self.assertEqual(
                    self._labels(dialog, self.SHOW), (offered, shown, shown)
                )

    def test_a_custom_value_can_be_left_and_nothing_chosen_changes_nothing(self):
        data = _path_support__cover_sheet_data(scale_factor1=1.0, scale_factor2=90.0)
        data.pages_without_folder[0].width = 40.5
        dialog = self._dialog(data)
        item = dialog.plan_tree.topLevelItem(0)
        before = _path_support__first_page_update(dialog)
        for column in (self.PAGE_SIZE, self.SCALE):
            _path_support__select_combo(dialog, item, column, -1)
            self.assertEqual(_path_support__first_page_update(dialog), before)
        _path_support__select_combo(dialog, item, self.PAGE_SIZE, 1)
        _path_support__select_combo(dialog, item, self.SCALE, 0)
        after = _path_support__first_page_update(dialog)
        self.assertEqual(
            after,
            {
                **before,
                "width": 48.0,
                "height": 36.0,
                "scale_factor1": 0.03125,
                "scale_factor2": 12.0,
            },
        )
        self.assertEqual(self._labels(dialog, self.PAGE_SIZE)[0], [*self.SHOWN_SIZES])

    def test_the_takeoff_icon_marks_only_the_pages_with_takeoffs(self):
        dialog = self._dialog(
            sources=CoverSheetDialogSources(pages_with_takeoffs={"p2"})
        )
        icons = {
            uid: item.icon(1).cacheKey() for uid, item in dialog._page_items.items()
        }
        plain = IconManager.icon(IconId.PAGE_TAKEOFF_INDICATOR).cacheKey()
        self.assertEqual(icons["p1"], plain)
        self.assertEqual(icons["p3"], plain)
        self.assertNotEqual(icons["p2"], plain)
        self.assertEqual(icons["p2"], dialog._draft_icon_active.cacheKey())
        self.assertFalse(dialog._page_items["p2"].icon(1).isNull())


class CoverSheetDialogPageIndexTests(_DialogCoverSheetPathFixture):
    """PDF metadata reaches only the row, file and index it was read for."""

    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.pdf = Path(folder.name) / "plans.pdf"
        self.pdf.write_bytes(b"%PDF-1.4\n")

    def _dialog(self, read, pool=None, **page):
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            _path_support__cover_sheet_data(**page),
            sources=CoverSheetDialogSources(
                pdf_page_sizes_fn=read, pdf_metadata_pool=pool
            ),
        )
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.reject)
        return dialog

    def test_sizes_read_while_the_file_changed_are_dropped(self):
        content = self.pdf.read_bytes()
        stored = self.pdf.stat()

        def read(_path):
            self.pdf.write_bytes(content + b"changed while it was read")
            return [(42.0, 30.0, "Half written")]

        pool = _path_support__ManualRunnablePool()
        dialog = self._dialog(read, pool, image_path=str(self.pdf), multi_page_count=5)
        item = dialog.plan_tree.topLevelItem(0)
        delegate = dialog.plan_tree.itemDelegateForColumn(6)
        delegate.createEditor(
            dialog.plan_tree.viewport(),
            QtWidgets.QStyleOptionViewItem(),
            dialog.plan_tree.indexFromItem(item, 6),
        )
        pool.run_next(process_events=False)
        self.pdf.write_bytes(content)
        os.utime(self.pdf, ns=(stored.st_atime_ns, stored.st_mtime_ns))
        self.app.processEvents()
        row = dialog._page_rows["p1"]
        self.assertIsNone(row.pdf_page_sizes)
        self.assertIsNone(row.pending_metadata_request)
        self.assertEqual(
            _path_support__first_page_update(dialog)["multi_page_count"], 5
        )

    def _waiting_index_list(self):
        pool = _path_support__ManualRunnablePool()
        dialog = self._dialog(
            lambda _path: [(24.0, 36.0, "Cover"), (30.0, 42.0, "Plan")],
            pool,
            image_path=str(self.pdf),
        )
        dialog._add_new_page()
        item = dialog._page_items["p1"]
        self.assertIsNone(
            dialog.plan_tree.itemDelegateForColumn(6).createEditor(
                dialog.plan_tree.viewport(),
                QtWidgets.QStyleOptionViewItem(),
                dialog.plan_tree.indexFromItem(item, 6),
            )
        )
        return dialog, item, pool

    def test_the_index_list_opens_after_the_read_only_in_its_own_cell(self):
        def nothing_current(dialog):
            dialog.plan_tree.setCurrentItem(None)

        def locked(dialog):
            dialog.plan_tree.setCurrentItem(dialog._page_items["p1"], 6)
            dialog._update_lock_state(True)

        for name, prepare, opened in (
            (
                "its own cell",
                lambda d: d.plan_tree.setCurrentItem(d._page_items["p1"], 6),
                True,
            ),
            (
                "another column",
                lambda d: d.plan_tree.setCurrentItem(d._page_items["p1"], 3),
                False,
            ),
            (
                "another page",
                lambda d: d.plan_tree.setCurrentItem(d._page_items["new_0"], 6),
                False,
            ),
            ("nothing", nothing_current, False),
            ("a locked bid", locked, False),
        ):
            with self.subTest(name):
                dialog, item, pool = self._waiting_index_list()
                prepare(dialog)
                with patch.object(dialog.plan_tree, "editItem") as edit:
                    pool.run_next()
                self.assertEqual(
                    [call.args for call in edit.call_args_list],
                    [(item, 6)] if opened else [],
                )

    def test_the_index_list_is_read_again_only_for_a_changed_file(self):
        reads = []

        def read(_path):
            reads.append(self.pdf.stat().st_size)
            return [(24.0, 36.0, "")] * len(reads)

        dialog = self._dialog(read, image_path=str(self.pdf))
        item = dialog.plan_tree.topLevelItem(0)
        for content, pages in (
            (b"%PDF-1.4\n", 1),
            (b"%PDF-1.4\n", 1),
            (b"%PDF-1.4\nchanged\n", 2),
            (b"%PDF-1.4\nchanged\n", 2),
        ):
            if self.pdf.read_bytes() != content:
                self.pdf.write_bytes(content)
            combo = _path_support__combo_editor(dialog, item, 6)
            self.assertEqual(combo.count(), pages)
        self.assertEqual(reads, [9, 17])

    def test_a_file_that_goes_away_while_its_list_opens_shows_the_stored_index(self):
        read = Mock()
        dialog = self._dialog(read, image_path=str(self.pdf), page_index=3)
        with patch.object(
            dialog._metadata_loader, "file_signature", side_effect=FileNotFoundError
        ):
            combo = _path_support__index_combo(dialog, dialog._page_items["p1"])
        self.assertEqual([combo.itemText(row) for row in range(combo.count())], ["3"])
        read.assert_not_called()

    def test_the_first_index_is_marked_in_the_list(self):
        dialog = self._dialog(
            lambda _path: [(24.0, 36.0, "Cover"), (30.0, 42.0, "Plan")],
            image_path=str(self.pdf),
        )
        item = dialog.plan_tree.topLevelItem(0)
        combo = _path_support__combo_editor(dialog, item, 6)
        combo.setCurrentIndex(1)
        dialog.plan_tree.itemDelegateForColumn(6).setEditorData(
            combo, dialog.plan_tree.indexFromItem(item, 6)
        )
        self.assertEqual(combo.currentText(), "1")

    def test_sizes_of_a_file_that_is_gone_meanwhile_are_dropped(self):
        dialog, _item, pool = self._waiting_index_list()
        pool.run_next(process_events=False)
        self.pdf.unlink()
        self.app.processEvents()
        self.assertIsNone(dialog._page_rows["p1"].pdf_page_sizes)
        self.assertEqual(dialog.get_updates()["pages"][0]["multi_page_count"], 0)

    def test_a_page_index_past_the_end_stays_listed_until_another_is_chosen(self):
        sizes = [(24.0, 36.0, "Cover"), (30.0, 42.0, "")]
        dialog = self._dialog(
            lambda _path: sizes, image_path=str(self.pdf), page_index=9
        )
        item = dialog.plan_tree.topLevelItem(0)
        combo = _path_support__combo_editor(dialog, item, 6)
        self.assertEqual(
            [combo.itemText(index) for index in range(combo.count())],
            ["1", "2", "9 (Unavailable)"],
        )
        self.assertEqual(combo.currentIndex(), 2)
        before = _path_support__first_page_update(dialog)
        for unchanged in (2, -1):
            _path_support__select_combo(dialog, item, 6, unchanged)
            self.assertEqual(_path_support__first_page_update(dialog), before)
        _path_support__select_combo(dialog, item, 6, 1)
        after = _path_support__first_page_update(dialog)
        self.assertEqual((after["index"], after["width"], after["height"]), (2, 30, 42))
        combo = _path_support__combo_editor(dialog, item, 6)
        self.assertEqual((combo.count(), combo.currentIndex()), (2, 1))

    def test_choosing_the_same_index_keeps_the_stored_page_size(self):
        dialog = self._dialog(
            lambda _path: [(24.0, 36.0, "Cover")], image_path=str(self.pdf)
        )
        item = dialog.plan_tree.topLevelItem(0)
        before = _path_support__first_page_update(dialog)
        _path_support__select_combo(dialog, item, 6, 0)
        after = _path_support__first_page_update(dialog)
        self.assertEqual(
            (after["index"], after["width"], after["height"]),
            (1, before["width"], before["height"]),
        )

    def test_a_new_file_starts_at_its_first_page_and_a_retyped_one_keeps_its_page(self):
        sizes = [(24.0, 36.0, "Cover"), (30.0, 42.0, "Plan")]
        other = self.pdf.with_name("other.pdf")
        other.write_bytes(b"%PDF-1.4\n")
        for start, path, index, size in (
            (2, self.pdf, 2, (30.0, 42.0)),
            (2, other, 1, (24.0, 36.0)),
            (9, self.pdf, 9, (42.0, 30.0)),
            (0, self.pdf, 1, (24.0, 36.0)),
        ):
            with self.subTest(start=start, path=path.name):
                dialog = self._dialog(
                    lambda _path: sizes, image_path=str(self.pdf), page_index=start
                )
                item = dialog.plan_tree.topLevelItem(0)
                _path_support__path_editor(dialog, item, 4).pathCommitted.emit(
                    str(path)
                )
                page = _path_support__first_page_update(dialog)
                self.assertEqual(page["index"], index)
                self.assertEqual((page["width"], page["height"]), size)
                self.assertEqual(item.text(6), str(index))

    def test_picking_the_shown_index_again_keeps_the_stored_page_size(self):
        dialog = self._dialog(
            lambda _path: [(24.0, 36.0, "Cover")], image_path=str(self.pdf)
        )
        item = dialog.plan_tree.topLevelItem(0)
        before = _path_support__first_page_update(dialog)
        combo = _path_support__combo_editor(dialog, item, 6)
        combo.activated.emit(0)
        after = _path_support__first_page_update(dialog)
        self.assertEqual(
            (after["index"], after["width"], after["height"]),
            (1, before["width"], before["height"]),
        )

    def test_a_listed_bid_time_is_not_listed_twice(self):
        for bid_date, count in (("2026 3 4 8 0 0", 0), ("2026 3 4 8 7 0", 1)):
            with self.subTest(bid_date=bid_date):
                data = _path_support__cover_sheet_data()
                data.bid_date = bid_date
                dialog = _path_support_CoverSheetDialog(
                    _path_support__FakeIconProvider(), None, data
                )
                self.addCleanup(dialog.deleteLater)
                self.addCleanup(dialog.close)
                labels = [
                    dialog.combo_time.itemText(index)
                    for index in range(dialog.combo_time.count())
                ]
                self.assertEqual(len(labels), len(set(labels)))
                self.assertEqual(len(labels), len(TIME_OPTIONS) + count)

    def test_a_stored_page_index_of_zero_is_shown_as_the_first_page(self):
        dialog = self._dialog(lambda _path: [], page_index=0)
        self.assertEqual(dialog.plan_tree.topLevelItem(0).text(6), "1")
        self.assertEqual(dialog.get_changes(), {})


class CoverSheetDialogPageRowsTests(_DialogCoverSheetPathFixture):
    """Every way to add, copy or remove a page gives it its own complete row."""

    MODULE = "ost_visualizer.presentation.dialogs.cover_sheet.dialog."

    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.sizes = {}
        self.data = _editable_stored_bid()

    def _open(self, **sources):
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            self.data,
            sources=CoverSheetDialogSources(
                pdf_page_sizes_fn=lambda path: self.sizes[Path(path).name], **sources
            ),
        )
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        return dialog

    def _pdf(self, name, sizes):
        path = self.folder / name
        path.write_bytes(b"%PDF-1.4\n")
        self.sizes[name] = sizes
        return str(path)

    def _rows(self, dialog):
        return dict(
            zip(self._tree_uids(dialog), dialog.get_updates()["pages"], strict=True)
        )

    def _tree_uids(self, dialog):
        uids = []

        def walk(parent):
            for position in range(parent.childCount()):
                child = parent.child(position)
                kind, uid = child.data(0, dialog._ITEM_ROLE)[:2]
                if kind in ("page", "new_page"):
                    uids.append(uid)
                walk(child)

        walk(dialog.plan_tree.invisibleRootItem())
        return uids

    def _new_row(self, sequence, sheet_no, **values):
        return {
            "uid": None,
            "folder_uid": None,
            "sequence": sequence,
            "sheet_no": sheet_no,
            "name": "",
            "width": 1682.0,
            "height": 1189.0,
            "scale_factor1": 1.0,
            "scale_factor2": 240.0,
            "show_mode": 0,
            "index": 1,
            "multi_page_count": 0,
            "image_path": "",
            "overlay_path": "",
            **values,
        }

    def test_new_pages_take_the_shown_defaults_and_stay_separate(self):
        dialog = self._open()
        dialog._add_btn.click()
        dialog.combo_pref_page_size.setCurrentIndex(
            dialog.combo_pref_page_size.findText("A4 (210 x 297)")
        )
        dialog.combo_pref_scale.setCurrentIndex(
            dialog.combo_pref_scale.findText('1" = 50\' 0"')
        )
        dialog.plan_tree.clearSelection()
        dialog._add_btn.click()
        first, second = dialog._page_items["new_0"], dialog._page_items["new_1"]
        for item in (first, second):
            self.assertTrue(item.flags() & QtCore.Qt.ItemFlag.ItemIsEditable)
        first.setText(1, "First")
        _path_support__path_editor(dialog, second, 5).pathCommitted.emit("two.pdf")
        rows = self._rows(dialog)
        self.assertEqual(
            (rows["new_0"], rows["new_1"]),
            (
                self._new_row(4, "00001", name="First"),
                self._new_row(
                    5,
                    "00002",
                    width=297.0,
                    height=210.0,
                    scale_factor2=600.0,
                    show_mode=1,
                    overlay_path="two.pdf",
                ),
            ),
        )

    def _image(self, name, dots_per_meter):
        across, down = dots_per_meter
        path = self.folder / name
        row = b"\0" * ((192 * 3 + 3) // 4 * 4)
        pixels = row * 96
        path.write_bytes(
            struct.pack("<2sIHHI", b"BM", 54 + len(pixels), 0, 0, 54)
            + struct.pack(
                "<IiiHHIIiiII", 40, 192, 96, 1, 24, 0, len(pixels), across, down, 0, 0
            )
            + pixels
        )
        return str(path)

    def _click_import(self, dialog, *paths):
        with patch.object(
            QtWidgets.QFileDialog, "getOpenFileNames", return_value=(list(paths), "")
        ):
            dialog._import_btn.click()

    def test_picked_files_become_complete_pages_of_the_tree(self):
        plans = self._pdf("plans.pdf", [(36.0, 24.0, "Cover"), (17.0, 11.0, "")])
        empty = self._pdf("empty.pdf", [])
        photo = self._image("photo.bmp", (10000, 5000))
        self.sizes["photo.bmp"] = [(99.0, 98.0, "read as a PDF")]
        dialog = self._open()
        self._click_import(dialog, plans, empty, photo)
        rows = self._rows(dialog)
        photo_row = rows["new_3"]
        self.assertAlmostEqual(photo_row["width"], 192 / 254)
        self.assertAlmostEqual(photo_row["height"], 96 / 127)
        self.assertEqual(
            [rows[f"new_{number}"] for number in range(4)],
            [
                self._new_row(
                    4,
                    "00001",
                    name="Cover",
                    width=36.0,
                    height=24.0,
                    multi_page_count=2,
                    image_path=os.path.normpath(plans),
                ),
                self._new_row(
                    5,
                    "00002",
                    name="plans.pdf (2)",
                    width=17.0,
                    height=11.0,
                    index=2,
                    multi_page_count=2,
                    image_path=os.path.normpath(plans),
                ),
                self._new_row(
                    6,
                    "00003",
                    name="empty.pdf",
                    width=42.0,
                    height=30.0,
                    multi_page_count=1,
                    image_path=os.path.normpath(empty),
                ),
                self._new_row(
                    7,
                    "00004",
                    name="photo.bmp",
                    width=photo_row["width"],
                    height=photo_row["height"],
                    multi_page_count=1,
                    image_path=os.path.normpath(photo),
                ),
            ],
        )
        self.assertEqual(
            dialog._page_rows["new_1"].pdf_page_sizes, tuple(self.sizes["plans.pdf"])
        )

    def test_pages_that_cannot_be_read_are_left_out_and_named(self):
        good, bad = (36.0, 24.0, ""), (0.0, 0.0, "")
        plans = self._pdf(
            "plans.pdf", [good, bad, good, bad, bad, bad, (17.0, 11.0, "Last")]
        )
        whole = self._pdf("whole.pdf", [good])
        broken = self._pdf("broken.pdf", [bad])
        dialog = self._open()
        with patch(self.MODULE + "show_warning") as warning:
            self._click_import(dialog, plans, whole, broken)
        rows = [
            (Path(row["image_path"]).name, row["index"], row["name"], row["width"])
            for uid, row in self._rows(dialog).items()
            if uid.startswith("new_")
        ]
        self.assertEqual(
            rows,
            [
                ("plans.pdf", 1, "plans.pdf (1)", 36.0),
                ("plans.pdf", 3, "plans.pdf (3)", 36.0),
                ("plans.pdf", 7, "Last", 17.0),
                ("whole.pdf", 1, "whole.pdf", 36.0),
            ],
        )
        warning.assert_called_once_with(
            dialog,
            "Pages Missing",
            "Some pages could not be read and are missing. All other pages were "
            "added.\n\n"
            "plans.pdf: 4 of 7 pages missing (2, 4-6)\n"
            "broken.pdf: 1 of 1 pages missing (1)",
        )

    def test_a_page_without_a_width_or_a_height_counts_as_missing(self):
        good, no_width, no_height = (36.0, 24.0, ""), (0.0, 24.0, ""), (36.0, 0.0, "")
        path = self._pdf(
            "plans.pdf",
            [no_width, no_height, good, no_width, good, no_height, no_width, no_width],
        )
        dialog = self._open()
        with patch(self.MODULE + "show_warning") as warning:
            self._click_import(dialog, path)
        added = [
            row["index"]
            for uid, row in self._rows(dialog).items()
            if uid.startswith("new_")
        ]
        self.assertEqual(added, [3, 5])
        (_parent, _title, message), _options = warning.call_args
        self.assertTrue(
            message.endswith("\n\nplans.pdf: 6 of 8 pages missing (1-2, 4, 6-8)"),
            message,
        )

    def test_a_missing_page_picked_in_the_index_list_keeps_the_size_of_the_row(self):
        plans = self._pdf(
            "plans.pdf",
            [
                (36.0, 24.0, ""),
                (0.0, 0.0, ""),
                (17.0, 11.0, ""),
                (0.0, 11.0, ""),
                (17.0, 0.0, ""),
            ],
        )
        dialog = self._open()
        with patch(self.MODULE + "show_warning"):
            self._click_import(dialog, plans)
        item = dialog._page_items["new_0"]
        for picked, size in (
            (2, (36.0, 24.0)),
            (3, (17.0, 11.0)),
            (4, (17.0, 11.0)),
            (1, (36.0, 24.0)),
            (5, (36.0, 24.0)),
        ):
            with self.subTest(picked=picked):
                _path_support__select_combo(dialog, item, 6, picked - 1)
                row = self._rows(dialog)["new_0"]
                self.assertEqual(
                    (row["index"], row["width"], row["height"]), (picked, *size)
                )

    def test_an_import_without_missing_pages_shows_no_message(self):
        dialog = self._open()
        with patch(self.MODULE + "show_warning") as warning:
            self._click_import(
                dialog,
                self._pdf("plans.pdf", [(36.0, 24.0, ""), (36.0, 24.0, "")]),
                self._pdf("unreadable.pdf", []),
            )
        warning.assert_not_called()

    def test_a_drawing_picked_for_a_page_names_the_pages_that_are_missing(self):
        good, bad = (36.0, 24.0, ""), (0.0, 0.0, "")
        for name, sizes, first_size, added, missing in (
            (
                "later.pdf",
                [good, bad, good],
                (36.0, 24.0),
                [3],
                "1 of 3 pages missing (2)",
            ),
            (
                "first.pdf",
                [bad, good],
                (1682.0, 1189.0),
                [2],
                "1 of 2 pages missing (1)",
            ),
            ("good.pdf", [good, good], (36.0, 24.0), [2], None),
        ):
            with self.subTest(name):
                dialog = self._open()
                dialog._add_btn.click()
                item = dialog._page_items["new_0"]
                path = self._pdf(name, sizes)
                with patch(self.MODULE + "show_warning") as warning:
                    _path_support__path_editor(dialog, item, 4).pathCommitted.emit(path)
                rows = self._rows(dialog)
                first = rows.pop("new_0")
                self.assertEqual((first["width"], first["height"]), first_size)
                self.assertEqual(
                    [
                        row["index"]
                        for uid, row in rows.items()
                        if uid.startswith("new_")
                    ],
                    added,
                )
                if missing is None:
                    warning.assert_not_called()
                    continue
                (_parent, _title, message), _options = warning.call_args
                self.assertEqual(warning.call_count, 1)
                self.assertTrue(message.endswith(f"\n\n{name}: {missing}"), message)

    def test_the_size_of_an_image_uses_its_own_resolution_or_96(self):
        dialog = self._open()
        for name, dots, size in (
            ("own.bmp", (10000, 5000), (192 / 254, 96 / 127)),
            ("no_width.bmp", (-1, 5000), (2.0, 1.0)),
            ("no_height.bmp", (5000, -1), (2.0, 1.0)),
        ):
            with self.subTest(name):
                read = dialog._read_raster_dimensions(self._image(name, dots))
                self.assertAlmostEqual(read[0], size[0])
                self.assertAlmostEqual(read[1], size[1])

    def test_the_duplicate_button_copies_every_value_into_an_own_row(self):
        dialog = self._open()
        for _copy in range(2):
            dialog.plan_tree.setCurrentItem(dialog._page_items["p3"])
            dialog._duplicate_btn.click()
        rows = self._rows(dialog)
        copied = {
            "uid": None,
            "folder_uid": "f2",
            "name": "Copy of Sheet 3",
            "width": 23.0,
            "height": 13.0,
            "scale_factor1": 3.5,
            "scale_factor2": 93.0,
            "show_mode": 2,
            "index": 6,
            "multi_page_count": 9,
            "image_path": "image-3.pdf",
            "overlay_path": "overlay-3.pdf",
        }
        self.assertEqual(list(rows), ["p3", "new_1", "new_0", "p2", "p1"])
        self.assertEqual(
            (rows["new_0"], rows["new_1"]),
            (
                {**copied, "sequence": 3, "sheet_no": "00001"},
                {**copied, "sequence": 2, "sheet_no": "00002"},
            ),
        )

    def test_a_multi_page_file_adds_only_its_missing_pages_of_the_same_folder(self):
        plans = self._pdf(
            "plans.pdf", [(24.0, 18.0, ""), (17.0, 11.0, "Details"), (36.0, 24.0, "")]
        )
        other = self._pdf("other.pdf", [])
        folder = self.data.folders["f1"]
        folder.subfolders.clear()
        other_file = deepcopy(folder.pages[0])
        other_file.uid, other_file.image_path, other_file.index = "p4", other, 2
        folder.pages.append(other_file)
        other_folder = self.data.pages_without_folder[0]
        other_folder.image_path, other_folder.index = plans, 3
        dialog = self._open()
        _path_support__path_editor(
            dialog, dialog._page_items["p2"], 4
        ).pathCommitted.emit(plans)
        rows = self._rows(dialog)
        self.assertEqual(list(rows), ["p2", "new_0", "new_1", "p4", "p1"])
        self.assertEqual(
            [rows["new_0"], rows["new_1"]],
            [
                self._new_row(
                    2,
                    "00001",
                    name="Details",
                    folder_uid="f1",
                    width=17.0,
                    height=11.0,
                    index=2,
                    multi_page_count=3,
                    image_path=plans,
                ),
                self._new_row(
                    3,
                    "00002",
                    name="plans.pdf (3)",
                    folder_uid="f1",
                    width=36.0,
                    height=24.0,
                    index=3,
                    multi_page_count=3,
                    image_path=plans,
                ),
            ],
        )

    def test_a_new_page_goes_below_the_selected_new_page_also_in_a_new_folder(self):
        dialog = self._open()
        tree = dialog.plan_tree
        tree.clearSelection()
        dialog._new_folder_btn.click()
        folder = dialog._new_folder_items["new_folder_0"][0]
        for selected in (folder, folder, None, None):
            tree.clearSelection()
            if selected is not None:
                tree.setCurrentItem(selected)
            dialog._add_btn.click()
        tree.setCurrentItem(dialog._page_items["new_0"])
        dialog._add_btn.click()
        tree.setCurrentItem(dialog._page_items["new_2"])
        dialog._add_btn.click()
        self.assertEqual(
            [
                (uid, row["folder_uid"])
                for uid, row in self._rows(dialog).items()
                if uid.startswith("new_")
            ],
            [
                ("new_0", "new_folder_0"),
                ("new_4", "new_folder_0"),
                ("new_1", "new_folder_0"),
                ("new_2", None),
                ("new_5", None),
                ("new_3", None),
            ],
        )

    def test_a_page_dropped_on_the_empty_space_leaves_its_folder(self):
        dialog = self._open()
        tree = dialog.plan_tree
        item = dialog._page_items["p2"]
        drop = Mock(position=lambda: QtCore.QPointF(5.0, 100000.0))
        tree._drag_items = [item]
        tree.dropEvent(drop)
        drop.acceptProposedAction.assert_called_once_with()
        _path_support__path_editor(dialog, item, 5).pathCommitted.emit("dropped.pdf")
        rows = self._rows(dialog)
        self.assertEqual(list(rows), ["p3", "p1", "p2"])
        self.assertEqual(
            (rows["p2"]["folder_uid"], rows["p2"]["overlay_path"]),
            (None, "dropped.pdf"),
        )

    def test_the_bid_areas_button_opens_the_bid_areas(self):
        dialog = self._open()
        with patch(self.MODULE + "BidAreasDialog", autospec=True) as areas:
            areas.return_value.has_saved_changes.return_value = False
            dialog.btn_bid_areas.click()
        areas.return_value.exec.assert_called_once_with()

    def test_the_delete_button_refuses_a_filled_new_folder(self):
        dialog = self._open()
        dialog.plan_tree.clearSelection()
        dialog._new_folder_btn.click()
        folder = dialog._new_folder_items["new_folder_0"][0]
        folder.setText(0, "Phase 2")
        dialog.plan_tree.setCurrentItem(folder)
        dialog._add_btn.click()
        dialog.plan_tree.setCurrentItem(folder)
        with patch(self.MODULE + "show_warning") as warning:
            dialog._delete_btn.click()
        warning.assert_called_once_with(
            dialog,
            COVER_SHEET_DIALOG_TITLE_DELETE_VERIFICATION,
            COVER_SHEET_DIALOG_MESSAGE_CANNOT_DELETE_BECAUSE_IT_IS_NOT.format(
                folder_name="Phase 2"
            ),
        )
        self.assertIn("new_folder_0", dialog._new_folder_items)
        self.assertIn("new_0", dialog._page_rows)
        dialog.plan_tree.setCurrentItem(dialog._page_items["new_0"])
        dialog._delete_btn.click()
        dialog.plan_tree.setCurrentItem(folder)
        dialog._delete_btn.click()
        self.assertEqual(dialog.get_updates()["new_folders"], [])
        self.assertEqual(self._tree_uids(dialog), ["p3", "p2", "p1"])

    def test_the_delete_question_names_the_page_or_its_sheet_number(self):
        self.data.folders["f1"].pages[0].name = ""
        unnamed = self.data.pages_without_folder[0]
        unnamed.name = unnamed.sheet_no = ""
        dialog = self._open(pages_requiring_delete_confirmation={"p1", "p2", "p3"})
        for uid, shown in (("p3", "Sheet 3"), ("p2", "S-2"), ("p1", "p1")):
            with (
                self.subTest(uid),
                patch(
                    self.MODULE + "confirm_delete_page_with_contents",
                    return_value=False,
                ) as question,
            ):
                dialog.plan_tree.setCurrentItem(dialog._page_items[uid])
                dialog._delete_btn.click()
                question.assert_called_once_with(dialog, shown)
        self.assertEqual(self._tree_uids(dialog), ["p3", "p2", "p1"])
        self.assertEqual(dialog.get_updates()["deleted_page_uids"], [])

    def test_a_new_page_that_is_deleted_again_leaves_nothing_behind(self):
        plans = self._pdf("plans.pdf", [(36.0, 24.0, ""), (17.0, 11.0, "Details")])
        dialog = self._open()
        self._click_import(dialog, plans)
        dialog.plan_tree.setCurrentItem(dialog._page_items["new_1"])
        dialog._delete_btn.click()
        self.assertEqual(dialog.get_updates()["deleted_page_uids"], [])
        self.assertEqual(self._tree_uids(dialog), ["p3", "p2", "p1", "new_0"])
        _path_support__path_editor(
            dialog, dialog._page_items["new_0"], 4
        ).pathCommitted.emit(plans)
        rows = self._rows(dialog)
        self.assertEqual(list(rows), ["p3", "p2", "p1", "new_0", "new_2"])
        self.assertEqual(
            (rows["new_2"]["name"], rows["new_2"]["index"]), ("Details", 2)
        )

    def test_an_unreadable_picture_never_fails_the_sheet(self):
        broken = self.folder / "broken.png"
        broken.write_bytes(b"not a picture")
        dialog = self._open()
        before = self._rows(dialog)
        self._click_import(dialog, str(broken))
        self.assertEqual(
            self._rows(dialog)["new_0"],
            self._new_row(
                4,
                "00001",
                name="broken.png",
                width=42.0,
                height=30.0,
                multi_page_count=1,
                image_path=os.path.normpath(str(broken)),
            ),
        )
        _path_support__path_editor(
            dialog, dialog._page_items["p3"], 4
        ).pathCommitted.emit(str(broken))
        rows = self._rows(dialog)
        self.assertEqual(
            rows["p3"],
            {
                **before["p3"],
                "image_path": str(broken),
                "index": 1,
                "multi_page_count": 0,
            },
        )
        self.assertEqual(len(rows), 4)

    def test_an_overlay_file_changes_only_the_overlay_of_its_page(self):
        overlay = self._pdf("overlay.pdf", [(36.0, 24.0, ""), (17.0, 11.0, "")])
        dialog = self._open()
        before = self._rows(dialog)
        _path_support__path_editor(
            dialog, dialog._page_items["p3"], 5
        ).pathCommitted.emit(overlay)
        self.assertEqual(
            self._rows(dialog),
            {**before, "p3": {**before["p3"], "overlay_path": overlay}},
        )

    def test_the_pages_a_file_already_has_in_the_folder_keep_their_place(self):
        plans = self._pdf("plans.pdf", [(36.0, 24.0, "")] * 4)
        folder = self.data.folders["f1"]
        template = folder.pages[0]
        folder.pages.clear()
        for uid, path, index in (
            ("third", plans, 3),
            ("other", "other.pdf", 1),
            ("first", plans, 1),
            ("second", plans, 2),
            ("last", "other.pdf", 2),
        ):
            page = deepcopy(template)
            page.uid, page.image_path, page.index = uid, path, index
            folder.pages.append(page)
        nested = folder.subfolders["f2"].pages[0]
        nested.image_path, nested.index = plans, 4
        dialog = self._open()
        _path_support__path_editor(
            dialog, dialog._page_items["first"], 4
        ).pathCommitted.emit(plans)
        rows = self._rows(dialog)
        self.assertEqual(
            list(rows),
            ["p3", "third", "other", "first", "second", "new_0", "last", "p1"],
        )
        self.assertEqual(
            (rows["new_0"]["index"], rows["new_0"]["folder_uid"]), (4, "f1")
        )

    def test_the_copy_of_a_new_page_without_a_name_has_none_and_is_selected(self):
        dialog = self._open()
        dialog._add_btn.click()
        dialog.plan_tree.setCurrentItem(dialog._page_items["new_0"])
        dialog._duplicate_btn.click()
        self.assertEqual(self._rows(dialog)["new_1"], self._new_row(5, "00002"))
        self.assertEqual(
            dialog.plan_tree.selectedItems(), [dialog._page_items["new_1"]]
        )

    def test_a_numeric_folder_name_is_not_a_sheet_number(self):
        self.data.folders["f1"].name = "2024"
        dialog = self._open()
        dialog._add_btn.click()
        self.assertEqual(self._rows(dialog)["new_0"]["sheet_no"], "00001")

    def test_deleting_a_folder_does_not_ask_about_the_page_with_its_uid(self):
        self.data.folders["p1"] = CoverSheetFolder(uid="p1", name="Empty")
        dialog = self._open(pages_requiring_delete_confirmation={"p1"})
        dialog.plan_tree.setCurrentItem(dialog._folder_items["p1"])
        dialog._delete_btn.click()
        updates = dialog.get_updates()
        self.assertEqual(updates["deleted_folder_uids"], ["p1"])
        self.assertEqual(updates["deleted_page_uids"], [])
        self.assertEqual(self._tree_uids(dialog), ["p3", "p2", "p1"])

    def test_a_new_page_goes_below_the_one_page_left_in_the_selection(self):
        dialog = self._open()
        tree = dialog.plan_tree
        tree.setCurrentItem(dialog._page_items["p1"])
        tree.clearSelection()
        dialog._page_items["p3"].setSelected(True)
        dialog._add_btn.click()
        self.assertEqual(self._tree_uids(dialog), ["p3", "new_0", "p2", "p1"])

    def test_every_added_row_is_in_sight(self):
        plans = self._pdf("plans.pdf", [(36.0, 24.0, "")])
        root = self.data.pages_without_folder
        for number in range(10, 70):
            page = deepcopy(root[0])
            page.uid = f"p{number}"
            root.append(page)

        def new_page(dialog):
            return dialog._page_items["new_0"]

        def new_folder(dialog):
            return dialog._new_folder_items["new_folder_0"][0]

        for name, selected, add, added in (
            ("page at the end", None, lambda d: d._add_btn.click(), new_page),
            (
                "page in a closed folder",
                "f1",
                lambda d: d._add_btn.click(),
                new_page,
            ),
            ("copy", "p69", lambda d: d._duplicate_btn.click(), new_page),
            ("image", None, lambda d: self._click_import(d, plans), new_page),
            ("folder", None, lambda d: d._new_folder_btn.click(), new_folder),
            (
                "folder in a closed folder",
                "f1",
                lambda d: d._new_folder_btn.click(),
                new_folder,
            ),
        ):
            with self.subTest(name):
                dialog = self._open()
                dialog.show()
                tree = dialog.plan_tree
                dialog._folder_items["f1"].setExpanded(False)
                tree.clearSelection()
                if selected is not None:
                    items = {**dialog._folder_items, **dialog._page_items}
                    tree.setCurrentItem(items[selected])
                if name == "folder":
                    tree.scrollToBottom()
                else:
                    tree.scrollToTop()
                add(dialog)
                self.app.processEvents()
                row = tree.visualItemRect(added(dialog))
                self.assertFalse(row.isEmpty())
                self.assertTrue(
                    tree.viewport().rect().contains(row.center()), row.center()
                )

    def test_a_new_page_can_be_named_at_once(self):
        dialog = self._open()
        dialog.show()
        dialog._add_btn.click()
        (editor,) = dialog.plan_tree.viewport().findChildren(
            QtWidgets.QLineEdit,
            options=QtCore.Qt.FindChildOption.FindDirectChildrenOnly,
        )
        QtTest.QTest.keyClicks(editor, "Roof")
        QtTest.QTest.keyClick(editor, QtCore.Qt.Key.Key_Return)
        self.app.processEvents()
        self.assertEqual(self._rows(dialog)["new_0"]["name"], "Roof")
        self.assertTrue(dialog.isVisible())

    def test_an_import_names_what_it_reads_and_does_nothing_without_a_file(self):
        first = self._pdf("first.pdf", [(36.0, 24.0, "")])
        second = self._pdf("second.pdf", [(17.0, 11.0, "")])
        for paths, label, names in (
            ((), None, []),
            ((first,), "first.pdf", ["first.pdf"]),
            ((first, second), "2 files", ["first.pdf", "second.pdf"]),
        ):
            with self.subTest(label):
                dialog = self._open()
                seen = []

                def progress(*args, seen=seen, **options):
                    options["reporter"].progress.connect(seen.append)
                    return ProgressDialog(*args, **options)

                with (
                    patch(
                        self.MODULE + "ProgressDialog", side_effect=progress
                    ) as window,
                    self.assertNoLogs(CoverSheetDialog.__module__),
                ):
                    self._click_import(dialog, *paths)
                self.assertEqual(
                    [
                        (call.args[0], call.kwargs["parent"])
                        for call in window.mock_calls
                    ],
                    [] if label is None else [(label, dialog)],
                )
                self.assertEqual(seen, names)
                self.assertEqual(len(self._rows(dialog)), 3 + len(names))

    def test_the_file_dialogs_start_at_the_stored_file(self):
        dialog = self._open()
        for column, path in ((4, "image-3.pdf"), (5, "overlay-3.pdf")):
            with (
                self.subTest(path),
                patch.object(
                    QtWidgets.QFileDialog, "getOpenFileName", return_value=("", "")
                ) as picker,
            ):
                _path_support__path_buttons(dialog, dialog._page_items["p3"], column)[
                    0
                ].click()
                self.assertEqual(picker.call_args.args[2], path)

    def test_the_index_list_of_a_stored_picture_shows_its_index(self):
        page = self.data.pages_without_folder[0]
        page.image_path = self._image("photo.bmp", (10000, 5000))
        page.index = 1
        dialog = self._open()
        combo = _path_support__index_combo(dialog, dialog._page_items["p1"])
        self.assertEqual([combo.itemText(row) for row in range(combo.count())], ["1"])
        self.assertEqual(combo.currentText(), "1")

    def test_a_sheet_destroyed_while_the_files_are_read_gets_no_pages(self):
        plans = self._pdf("plans.pdf", [(36.0, 24.0, "")])
        dialog = self._sheet_to_destroy()

        class DestroyingProgress(ProgressDialog):
            def exec(self):
                result = super().exec()
                sizes = self.result
                delete(dialog)
                DestroyingProgress.result = sizes
                DestroyingProgress.error = None
                return result

            def cleanup(self):
                pass

        with patch(self.MODULE + "ProgressDialog", DestroyingProgress):
            self._click_import(dialog, plans)
        self.assertEqual(set(dialog._page_rows), {"p1", "p2", "p3"})

    def test_a_file_picked_for_a_page_of_a_destroyed_sheet_is_dropped(self):
        plans = self._pdf("plans.pdf", [(36.0, 24.0, "")])
        dialog = self._sheet_to_destroy()
        browse = _path_support__path_buttons(dialog, dialog._page_items["p1"], 4)[0]

        def pick(*_args, **_options):
            delete(dialog)
            return plans, ""

        with patch.object(QtWidgets.QFileDialog, "getOpenFileName", pick):
            browse.clicked.emit()
        self.assertEqual(dialog._page_rows["p1"].image_path, "")

    def _sheet_to_destroy(self):
        return _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            self.data,
            sources=CoverSheetDialogSources(
                pdf_page_sizes_fn=lambda path: self.sizes[Path(path).name]
            ),
        )

    def test_files_picked_for_a_sheet_that_was_destroyed_are_dropped(self):
        plans = self._pdf("plans.pdf", [(36.0, 24.0, "")])
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(), None, self.data
        )

        def pick(*_args, **_options):
            delete(dialog)
            return [plans], ""

        with patch.object(QtWidgets.QFileDialog, "getOpenFileNames", pick):
            dialog._import_image_pages()
        self.assertEqual(set(dialog._page_rows), {"p1", "p2", "p3"})


class CoverSheetDialogPathFieldKeysTests(_DialogCoverSheetPathFixture):
    """A path field is typed in only while it is edited; Escape ends only that."""

    def setUp(self):
        super().setUp()
        self.dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(), None, _editable_stored_bid()
        )
        self.addCleanup(self.dialog.deleteLater)
        self.addCleanup(self.dialog.close)
        self.dialog.show()
        self.editor = _path_support__path_editor(
            self.dialog, self.dialog._page_items["p3"], 5
        )
        self.committed = []
        self.editor.pathCommitted.connect(self.committed.append)

    def _saved_path(self):
        return self.dialog.get_updates()["pages"][0]["overlay_path"]

    def test_typing_is_blocked_until_a_double_click(self):
        QtTest.QTest.keyClicks(self.editor, "typed")
        self.assertEqual(self.editor.text(), "overlay-3.pdf")
        self.editor.editingFinished.emit()
        self.assertEqual(self.committed, [])
        self.editor.mouseDoubleClickEvent(_path_support__FakeMouseEvent())
        QtTest.QTest.keyClicks(self.editor, "folder/new.pdf")
        self.assertEqual(self.editor.text(), "folder/new.pdf")
        self.assertEqual(self._saved_path(), "overlay-3.pdf")
        self.editor.editingFinished.emit()
        self.assertEqual(self.committed, ["folder/new.pdf"])
        self.assertEqual(self._saved_path(), "folder/new.pdf")
        self.assertEqual(self.editor.text(), "new.pdf")
        QtTest.QTest.keyClicks(self.editor, "x")
        self.editor.editingFinished.emit()
        self.assertEqual(self.editor.text(), "new.pdf")
        self.assertEqual(self.committed, ["folder/new.pdf"])

    def test_a_path_set_during_the_edit_does_not_replace_the_typed_text(self):
        self.editor.begin_path_edit()
        QtTest.QTest.keyClicks(self.editor, "half typed")
        self.editor.set_path("folder/other.pdf")
        self.assertEqual(self.editor.text(), "half typed")
        QtTest.QTest.keyClick(self.editor, QtCore.Qt.Key.Key_Escape)
        self.assertEqual(self.editor.text(), "other.pdf")

    def test_escape_ends_the_edit_and_only_the_next_one_closes_the_sheet(self):
        self.editor.begin_path_edit()
        QtTest.QTest.keyClicks(self.editor, "half typed")
        QtTest.QTest.keyClick(self.editor, QtCore.Qt.Key.Key_Escape)
        self.assertTrue(self.dialog.isVisible())
        self.assertEqual(self.editor.text(), "overlay-3.pdf")
        QtTest.QTest.keyClicks(self.editor, "x")
        self.editor.editingFinished.emit()
        self.assertEqual(self.editor.text(), "overlay-3.pdf")
        self.assertEqual(self.committed, [])
        self.assertEqual(self._saved_path(), "overlay-3.pdf")
        QtTest.QTest.keyClick(self.editor, QtCore.Qt.Key.Key_Escape)
        self.assertFalse(self.dialog.isVisible())
        self.assertEqual(self.dialog.result(), QtWidgets.QDialog.DialogCode.Rejected)


class CoverSheetDialogPickerTests(_DialogCoverSheetPathFixture):
    """What the pickers are given, and what another user's change does to them."""

    MODULE = "ost_visualizer.presentation.dialogs.cover_sheet.dialog."

    def _open(self, data, used_employee_uids=None, **sources):
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            data,
            used_employee_uids=used_employee_uids,
            sources=CoverSheetDialogSources(**sources),
        )
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        return dialog

    PICKERS = (
        ("_btn_job_status_picker", "combo_job_status", JobStatusesDialog),
        ("_btn_employees", "combo_estimator", EmployeesDialog),
        ("btn_bid_areas", None, BidAreasDialog),
    )

    def test_ok_saves_once_after_a_window_of_the_sheet_was_closed(self):
        for button, _combo, window in self.PICKERS:
            with self.subTest(button):
                saves = []
                dialog = self._open(
                    _editable_stored_bid(),
                    save_cover_sheet_fn=lambda updates, saves=saves: (
                        saves.append(updates) or True
                    ),
                )
                with patch.object(
                    window, "exec", lambda _self: QtWidgets.QDialog.DialogCode.Rejected
                ):
                    getattr(dialog, button).click()
                self.app.sendPostedEvents(None, QtCore.QEvent.Type.DeferredDelete)
                self.assertEqual(dialog.findChildren(window), [])
                self.assertIsNone(dialog._active_sub_dialog)
                dialog.edit_project_name.setText("Pier House")
                dialog.ok_button.click()
                self.assertEqual(saves, [{"job_name": "Pier House"}])
                self.assertEqual(dialog.result(), QtWidgets.QDialog.DialogCode.Accepted)

    def test_a_picker_changes_the_selection_only_when_it_is_accepted(self):
        for button, combo, window in self.PICKERS[:2]:
            stored, other = (
                ("Won", "Open") if combo == "combo_job_status" else ("Bob", "Alice")
            )
            for accept, draft, shown in (
                (False, None, stored),
                (False, "Typed", "Typed"),
                (True, None, other),
                (True, "Typed", other),
            ):
                with self.subTest(combo=combo, accept=accept, draft=draft):
                    dialog = self._open(_editable_stored_bid())
                    if draft is not None:
                        getattr(dialog, combo).setEditText(draft)

                    def execute(picker, accept=accept):
                        picker.tree.setCurrentItem(picker.tree.topLevelItem(0))
                        if accept:
                            picker.btn_select.click()
                        else:
                            picker.reject()
                        return picker.result()

                    with patch.object(window, "exec", execute):
                        getattr(dialog, button).click()
                    self.assertEqual(getattr(dialog, combo).currentText(), shown)

    def test_a_picker_opens_on_the_stored_entry_and_cancel_keeps_an_empty_field(self):
        for (button, combo, window), field, uid, marked in (
            (self.PICKERS[0], "job_status_uid", "12", ["Won"]),
            (self.PICKERS[0], "job_status_uid", "", []),
            (self.PICKERS[1], "estimator_uid", "34", ["Bob"]),
            (self.PICKERS[1], "estimator_uid", "", []),
        ):
            with self.subTest(field=field, uid=uid):
                data = dataclasses.replace(_editable_stored_bid(), **{field: uid})
                dialog = self._open(data)
                shown = getattr(dialog, combo).currentText()
                seen = []

                def execute(picker, seen=seen):
                    seen.extend(row.text(1) for row in picker.tree.selectedItems())
                    picker.reject()
                    return picker.result()

                with patch.object(window, "exec", execute):
                    getattr(dialog, button).click()
                self.assertEqual(seen, marked)
                self.assertEqual(getattr(dialog, combo).currentText(), shown)
                self.assertEqual(shown, "".join(marked))
                self.assertEqual(dialog.get_updates()[field], int(uid) if uid else None)

    def test_a_list_that_cannot_be_read_opens_no_picker_and_keeps_the_sheet(self):
        for (button, combo, window), option, family in (
            (self.PICKERS[0], "reload_job_statuses_fn", "job_statuses"),
            (self.PICKERS[1], "reload_employees_fn", "employees"),
        ):
            with self.subTest(option):
                bus = EventBus()
                reload = Mock(return_value=None)
                dialog = self._open(
                    _editable_stored_bid(),
                    event_bus=bus,
                    database_id="db",
                    **{option: reload},
                )
                field = getattr(dialog, combo)
                field.setItemText(0, "Shown before")
                opened = []

                def execute(picker, opened=opened):
                    opened.append(picker)
                    return QtWidgets.QDialog.DialogCode.Rejected

                with patch.object(window, "exec", execute):
                    getattr(dialog, button).click()
                self.assertEqual(opened, [])
                self._publish(bus, family)
                self.assertEqual(reload.call_count, 2)
                self.assertEqual(field.itemText(0), "Shown before")
                self.assertEqual(dialog.get_changes(), {})

    def _add_an_entry(
        self,
        combo,
        *,
        accept=True,
        typed_name=None,
        clear=False,
        chosen=None,
        create_mode=False,
        readable=False,
        saved=None,
    ):
        data = _editable_stored_bid()
        if saved is None:
            saved = {"new_0": "99"}
        if create_mode:
            data.job_status_uid = data.estimator_uid = ""
        saves = []
        reload = Mock()
        if combo == "combo_job_status":
            button, _combo, window = self.PICKERS[0]
            listed = data.job_statuses
            sources = {
                "reload_job_statuses_fn": reload,
                "save_job_statuses_fn": lambda _changes: saved,
            }
        else:
            button, _combo, window = self.PICKERS[1]
            listed = (data.employees, data.pay_classes)
            sources = {
                "reload_employees_fn": reload,
                "save_employees_fn": lambda _changes: saved,
            }
        reload.side_effect = [listed, listed if readable else None]
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            data,
            create_mode=create_mode,
            sources=CoverSheetDialogSources(
                save_cover_sheet_fn=lambda updates: saves.append(updates) or True,
                **sources,
            ),
        )
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)

        def add_details(form):
            form.edit_first_name.setText("Newman")
            form.accept()
            return form.result()

        def execute(picker):
            if typed_name is None:
                if window is JobStatusesDialog:
                    picker._on_new_with_name("Newman")
                else:
                    picker.btn_new.click()
            if accept:
                picker.btn_select.click()
                self.assertEqual(picker.get_result().selected_uid, "99")
            else:
                picker.reject()
            return picker.result()

        field = getattr(dialog, combo)
        if chosen is not None:
            field.setCurrentIndex(field.findText(chosen))
        if clear:
            field.lineEdit().clear()
        with (
            patch.object(window, "exec", execute),
            patch.object(EmployeeDetailDialog, "exec", add_details),
            patch(self.MODULE + "confirm_not_found", return_value=True),
            patch(self.MODULE + "show_warning") as warning,
        ):
            if typed_name is None:
                getattr(dialog, button).click()
            else:
                field.setEditText(typed_name)
                dialog.ok_button.click()
        self.assertEqual(reload.call_count, 2)
        return dialog, field, warning, saves

    UNREAD_AFTER_ADDING = (
        (
            "combo_job_status",
            "Won",
            COVER_SHEET_DIALOG_MESSAGE_THE_JOB_STATUSES_COULD_NOT_BE,
            (True,),
        ),
        (
            "combo_estimator",
            "Bob",
            COVER_SHEET_DIALOG_MESSAGE_THE_EMPLOYEES_COULD_NOT_BE,
            (True, False),
        ),
    )

    def test_an_added_entry_that_cannot_be_read_again_keeps_the_previous_one(self):
        for combo, stored, message, endings in self.UNREAD_AFTER_ADDING:
            for accept in endings:
                for typed_name in (None, "Newman"):
                    with self.subTest(combo, accept=accept, typed_name=typed_name):
                        dialog, field, warning, saves = self._add_an_entry(
                            combo, accept=accept, typed_name=typed_name
                        )
                        self.assertEqual(field.currentText(), stored)
                        warning.assert_called_once_with(
                            dialog, COVER_SHEET_DIALOG_TITLE_REFRESH_ERROR, message
                        )
                        self.assertEqual(dialog.get_changes(), {})
                        dialog.edit_project_name.setText("Pier House")
                        dialog.ok_button.click()
                        self.assertEqual(saves, [{"job_name": "Pier House"}])

    def test_an_added_entry_that_cannot_be_read_again_keeps_a_new_choice(self):
        for (combo, *_rest), chosen in zip(
            self.UNREAD_AFTER_ADDING, ("Open", "Alice"), strict=True
        ):
            with self.subTest(combo):
                _dialog, field, warning, _saves = self._add_an_entry(
                    combo, chosen=chosen
                )
                self.assertEqual(field.currentText(), chosen)
                warning.assert_called_once()

    def test_a_failed_refresh_and_an_unreadable_list_are_told_once(self):
        saved = WriteReloadResult({"new_0": "99"}, write_success=True)
        for (combo, stored, _message, _endings), message in zip(
            self.UNREAD_AFTER_ADDING,
            (
                UI_EVENT_COORDINATOR_MESSAGE_THE_JOB_STATUS_CHANGES_WERE_SAVED,
                UI_EVENT_COORDINATOR_MESSAGE_THE_EMPLOYEE_CHANGES_WERE_SAVED_BUT,
            ),
            strict=True,
        ):
            with self.subTest(combo):
                dialog, field, warning, _saves = self._add_an_entry(combo, saved=saved)
                self.assertEqual(field.currentText(), stored)
                warning.assert_called_once_with(
                    dialog, COVER_SHEET_DIALOG_TITLE_REFRESH_ERROR, message
                )

    def test_an_unknown_name_keeps_the_previous_entry_when_the_list_is_unreadable(self):
        for (_button, combo, window), option, stored in (
            (self.PICKERS[0], "reload_job_statuses_fn", "Won"),
            (self.PICKERS[1], "reload_employees_fn", "Bob"),
        ):
            with self.subTest(combo):
                saves = []
                dialog = self._open(
                    _editable_stored_bid(),
                    save_cover_sheet_fn=lambda updates, saves=saves: (
                        saves.append(updates) or True
                    ),
                    **{option: Mock(return_value=None)},
                )
                field = getattr(dialog, combo)
                field.setEditText("Newman")
                with (
                    patch.object(window, "exec") as picker,
                    patch(self.MODULE + "confirm_not_found", return_value=True),
                ):
                    dialog.ok_button.click()
                picker.assert_not_called()
                self.assertEqual(saves, [])
                self.assertEqual(field.currentText(), stored)
                self.assertEqual(dialog.get_changes(), {})
                dialog.edit_project_name.setText("Pier House")
                dialog.ok_button.click()
                self.assertEqual(saves, [{"job_name": "Pier House"}])

    def test_a_picker_button_leaves_the_text_alone_when_the_list_is_unreadable(self):
        for (button, combo, window), option in (
            (self.PICKERS[0], "reload_job_statuses_fn"),
            (self.PICKERS[1], "reload_employees_fn"),
        ):
            for text in ("", "Newman"):
                with self.subTest(combo, text=text):
                    dialog = self._open(
                        _editable_stored_bid(), **{option: Mock(return_value=None)}
                    )
                    field = getattr(dialog, combo)
                    field.setEditText(text)
                    with patch.object(window, "exec") as picker:
                        getattr(dialog, button).click()
                    picker.assert_not_called()
                    self.assertEqual(field.currentText(), text)

    def test_an_unknown_name_that_is_not_added_brings_the_previous_entry_back(self):
        for (_button, combo, window), stored in zip(
            self.PICKERS[:2], ("Won", "Bob"), strict=True
        ):
            for add_it in (False, True):
                with self.subTest(combo, add_it=add_it):
                    saves = []
                    dialog = self._open(
                        _editable_stored_bid(),
                        save_cover_sheet_fn=lambda updates, saves=saves: (
                            saves.append(updates) or True
                        ),
                    )
                    field = getattr(dialog, combo)
                    field.setEditText("Newman")
                    opened = []

                    def execute(picker, opened=opened):
                        opened.append(picker)
                        picker.reject()
                        return picker.result()

                    with (
                        patch(self.MODULE + "confirm_not_found", return_value=add_it),
                        patch.object(window, "exec", execute),
                        patch.object(
                            EmployeeDetailDialog,
                            "exec",
                            lambda _form: QtWidgets.QDialog.DialogCode.Rejected,
                        ),
                    ):
                        dialog.ok_button.click()
                    self.assertEqual(len(opened), int(add_it))
                    self.assertEqual(saves, [])
                    self.assertEqual(field.currentText(), stored)
                    dialog.edit_project_name.setText("Pier House")
                    dialog.ok_button.click()
                    self.assertEqual(saves, [{"job_name": "Pier House"}])

    GONE = (
        (
            PICKERS[0],
            "job_statuses",
            "Open",
            "Won",
            COVER_SHEET_DIALOG_MESSAGE_THE_CHOSEN_JOB_STATUS_NO_LONGER_EXISTS,
        ),
        (
            PICKERS[1],
            "employees",
            "Alice",
            "Bob",
            COVER_SHEET_DIALOG_MESSAGE_THE_CHOSEN_EMPLOYEE_NO_LONGER_EXISTS,
        ),
    )

    def test_a_deleted_entry_nobody_chose_is_not_told(self):
        for (_button, combo, _window), family, deleted, _stored, _message in self.GONE:
            with self.subTest(combo):
                bus = EventBus()
                data = _editable_stored_bid()
                data.job_status_uid = data.estimator_uid = ""
                left = [row for row in data.job_statuses if row.name != deleted]
                people = [row for row in data.employees if row.first_name != deleted]
                dialog = self._open(
                    data,
                    event_bus=bus,
                    database_id="db",
                    reload_job_statuses_fn=lambda left=left: left,
                    reload_employees_fn=lambda people=people: (people, []),
                )
                field = getattr(dialog, combo)
                before = field.count()
                with patch(self.MODULE + "show_warning") as warning:
                    self._publish(bus, family)
                    self.app.processEvents()
                self.assertEqual(field.count(), before - 1)
                self.assertEqual(field.currentText(), "")
                warning.assert_not_called()

    def _open_and_choose(self, combo, chosen):
        bus = EventBus()
        data = _editable_stored_bid()
        lists = {
            "job_statuses": list(data.job_statuses),
            "employees": list(data.employees),
        }
        dialog = self._open(
            data,
            event_bus=bus,
            database_id="db",
            reload_job_statuses_fn=lambda: list(lists["job_statuses"]),
            reload_employees_fn=lambda: (list(lists["employees"]), []),
        )
        field = getattr(dialog, combo)
        index = field.findText(chosen)
        self.assertGreaterEqual(index, 0)
        field.setCurrentIndex(index)

        def remove():
            uid = field.itemData(field.findText(chosen))
            for rows in lists.values():
                rows[:] = [row for row in rows if row.uid != uid]

        return dialog, field, bus, remove

    def test_a_chosen_entry_another_user_deleted_gives_way_to_the_stored_one(self):
        for (button, combo, window), family, chosen, stored, message in self.GONE:
            for picker_open in (False, True):
                with self.subTest(combo, picker_open=picker_open):
                    dialog, field, bus, remove = self._open_and_choose(combo, chosen)

                    def execute(picker, bus=bus, family=family, remove=remove):
                        remove()
                        self._publish(bus, family)
                        self.app.processEvents()
                        picker.reject()
                        return picker.result()

                    with (
                        patch.object(window, "exec", execute),
                        patch(self.MODULE + "show_warning") as warning,
                    ):
                        if picker_open:
                            getattr(dialog, button).click()
                        else:
                            remove()
                            self._publish(bus, family)
                            warning.assert_not_called()
                        self.app.processEvents()
                    self.assertEqual(field.currentText(), stored)
                    self.assertEqual(dialog.get_changes(), {})
                    warning.assert_called_once_with(
                        dialog, COVER_SHEET_DIALOG_TITLE_COVER_SHEET, message
                    )

    def test_a_deleted_choice_is_told_over_the_open_picker(self):
        for (button, combo, window), family, chosen, _stored, message in self.GONE:
            with self.subTest(combo):
                dialog, _field, bus, remove = self._open_and_choose(combo, chosen)
                pickers = []

                def execute(
                    picker, bus=bus, family=family, remove=remove, pickers=pickers
                ):
                    pickers.append(picker)
                    picker.setModal(True)
                    picker.show()
                    remove()
                    self._publish(bus, family)
                    self.app.processEvents()
                    picker.reject()
                    return picker.result()

                with (
                    patch.object(window, "exec", execute),
                    patch(self.MODULE + "show_warning") as warning,
                ):
                    getattr(dialog, button).click()
                warning.assert_called_once_with(
                    pickers[0], COVER_SHEET_DIALOG_TITLE_COVER_SHEET, message
                )

    def test_a_chosen_entry_that_is_gone_when_the_picker_closes_is_told(self):
        for (button, combo, window), _family, chosen, stored, message in self.GONE:
            for draft, shown, told in (
                (None, stored, 1),
                ("Typed", "Typed", 0),
                ("", "", 0),
            ):
                with self.subTest(combo, draft=draft):
                    dialog, field, _bus, remove = self._open_and_choose(combo, chosen)
                    if draft is not None:
                        field.setEditText(draft)

                    def execute(picker, remove=remove):
                        remove()
                        picker.reject()
                        return picker.result()

                    with (
                        patch.object(window, "exec", execute),
                        patch(self.MODULE + "show_warning") as warning,
                    ):
                        getattr(dialog, button).click()
                    self.assertEqual(field.currentText(), shown)
                    self.assertEqual(
                        warning.call_args_list,
                        [
                            mock.call(
                                dialog, COVER_SHEET_DIALOG_TITLE_COVER_SHEET, message
                            )
                        ]
                        * told,
                    )

    def test_a_deleted_choice_is_told_when_the_list_then_becomes_unreadable(self):
        for (button, combo, window), _family, chosen, stored, message in self.GONE:
            for draft, shown, told in ((None, stored, 1), ("Typed", "Typed", 0)):
                with self.subTest(combo, draft=draft):
                    dialog, field, _bus, remove = self._open_and_choose(combo, chosen)
                    if draft is not None:
                        field.setEditText(draft)
                    remove()

                    def execute(picker, dialog=dialog):
                        dialog._reload_job_statuses_fn = lambda: None
                        dialog._reload_employees_fn = lambda: None
                        picker.reject()
                        return picker.result()

                    with (
                        patch.object(window, "exec", execute),
                        patch(self.MODULE + "show_warning") as warning,
                    ):
                        getattr(dialog, button).click()
                    self.assertEqual(field.currentText(), shown)
                    if draft is None:
                        self.assertEqual(dialog.get_changes(), {})
                    self.assertEqual(
                        warning.call_args_list,
                        [
                            mock.call(
                                dialog, COVER_SHEET_DIALOG_TITLE_COVER_SHEET, message
                            )
                        ]
                        * told,
                    )

    def _open_with_stored_entries(self, change_data=None):
        bus = EventBus()
        data = _editable_stored_bid()
        if change_data is not None:
            change_data(data)
        lists = {
            "job_statuses": list(data.job_statuses),
            "employees": list(data.employees),
        }
        dialog = self._open(
            data,
            event_bus=bus,
            database_id="db",
            reload_job_statuses_fn=lambda: list(lists["job_statuses"]),
            reload_employees_fn=lambda: (list(lists["employees"]), []),
        )

        def remove(*uids):
            for rows in lists.values():
                rows[:] = [row for row in rows if row.uid not in uids]

        return dialog, bus, lists, remove

    STORED_UIDS: ClassVar[dict] = {"combo_job_status": "12", "combo_estimator": "34"}

    def test_a_stored_entry_another_user_deleted_is_told_once(self):
        for (button, combo, window), family, _other, _stored, message in self.GONE:
            uid = self.STORED_UIDS[combo]
            for picker_open in (False, True):
                with self.subTest(combo, picker_open=picker_open):
                    dialog, bus, lists, remove = self._open_with_stored_entries()

                    def delete_it(bus=bus, family=family, remove=remove, uid=uid):
                        remove(uid)
                        self._publish(bus, family)
                        self.app.processEvents()

                    def execute(picker, delete_it=delete_it):
                        delete_it()
                        picker.reject()
                        return picker.result()

                    def cancel(picker):
                        picker.reject()
                        return picker.result()

                    with patch(self.MODULE + "show_warning") as warning:
                        if picker_open:
                            with patch.object(window, "exec", execute):
                                getattr(dialog, button).click()
                        else:
                            delete_it()
                        warning.assert_called_once_with(
                            dialog, COVER_SHEET_DIALOG_TITLE_COVER_SHEET, message
                        )
                        lists["job_statuses"].append(JobStatus("77", "Later"))
                        lists["employees"].append(Employee("77", first_name="Later"))
                        self._publish(bus, family)
                        self.app.processEvents()
                        with patch.object(window, "exec", cancel):
                            getattr(dialog, button).click()
                        self.app.processEvents()
                        warning.assert_called_once()
                    field = getattr(dialog, combo)
                    self.assertGreater(field.findText("Later"), -1)
                    self.assertEqual(field.currentText(), f"Unknown ({uid})")
                    self.assertEqual(dialog.get_changes(), {})

    def test_a_stored_entry_that_is_gone_when_the_picker_closes_is_told_once(self):
        for (button, combo, window), _family, _other, _stored, message in self.GONE:
            uid = self.STORED_UIDS[combo]
            for draft, shown, told in (
                (None, f"Unknown ({uid})", 1),
                ("Typed", "Typed", 0),
                ("", "", 0),
            ):
                with self.subTest(combo, draft=draft):
                    dialog, _bus, _lists, remove = self._open_with_stored_entries()
                    field = getattr(dialog, combo)
                    if draft is not None:
                        field.setEditText(draft)

                    def execute(picker, remove=remove, uid=uid):
                        remove(uid)
                        picker.reject()
                        return picker.result()

                    with (
                        patch.object(window, "exec", execute),
                        patch(self.MODULE + "show_warning") as warning,
                    ):
                        getattr(dialog, button).click()
                        getattr(dialog, button).click()
                    self.assertEqual(field.currentText(), shown)
                    self.assertEqual(
                        warning.call_args_list,
                        [
                            mock.call(
                                dialog, COVER_SHEET_DIALOG_TITLE_COVER_SHEET, message
                            )
                        ]
                        * told,
                    )

    def test_a_deleted_stored_entry_the_field_does_not_show_is_not_told(self):
        def forget(data):
            data.job_statuses = data.job_statuses[:1]
            data.employees = data.employees[:1]

        for (_button, combo, _window), family, other, _stored, _message in self.GONE:
            uid = self.STORED_UIDS[combo]
            for name, change_data, prepare, shown in (
                ("missing at opening", forget, None, f"Unknown ({uid})"),
                (
                    "another choice",
                    None,
                    lambda field, other=other: field.setCurrentIndex(
                        field.findText(other)
                    ),
                    other,
                ),
                ("typed", None, lambda field: field.setEditText("Typed"), "Typed"),
                ("emptied", None, lambda field: field.setEditText(""), ""),
            ):
                with self.subTest(combo, case=name):
                    dialog, bus, lists, remove = self._open_with_stored_entries(
                        change_data
                    )
                    field = getattr(dialog, combo)
                    if prepare is not None:
                        prepare(field)
                    remove(uid)
                    lists["job_statuses"].append(JobStatus("77", "Later"))
                    lists["employees"].append(Employee("77", first_name="Later"))
                    with patch(self.MODULE + "show_warning") as warning:
                        self._publish(bus, family)
                        self.app.processEvents()
                    self.assertGreater(field.findText("Later"), -1)
                    self.assertEqual(field.currentText(), shown)
                    warning.assert_not_called()

    def test_entries_deleted_together_are_told_in_one_message(self):
        (_, _, _, _, status_gone), (_, _, _, _, employee_gone) = self.GONE
        both = f"{employee_gone}\n\n{status_gone}"
        for name, choose, uids, message in (
            ("stored status and estimator", (), ("12", "34"), both),
            (
                "chosen and stored status",
                ("combo_job_status",),
                ("11", "12"),
                status_gone,
            ),
            (
                "chosen and stored estimator",
                ("combo_estimator",),
                ("33", "34"),
                employee_gone,
            ),
            (
                "all four",
                ("combo_job_status", "combo_estimator"),
                ("11", "12", "33", "34"),
                both,
            ),
        ):
            with self.subTest(name):
                dialog, bus, _lists, remove = self._open_with_stored_entries()
                for combo in choose:
                    field = getattr(dialog, combo)
                    field.setCurrentIndex(
                        field.findText("Open" if "status" in combo else "Alice")
                    )
                remove(*uids)
                with patch(self.MODULE + "show_warning") as warning:
                    self._publish(bus, "employees", "job_statuses")
                    self.app.processEvents()
                    self._publish(bus, "employees", "job_statuses")
                    self.app.processEvents()
                warning.assert_called_once_with(
                    dialog, COVER_SHEET_DIALOG_TITLE_COVER_SHEET, message
                )
                self.assertEqual(dialog.get_changes(), {})

    def test_a_status_deleted_while_the_picker_saves_is_told_once(self):
        for picked, shown in (("Open", "Won"), ("Won", "Unknown (12)")):
            with self.subTest(picked):
                dialog, bus, _lists, remove = self._open_with_stored_entries()
                dialog.combo_job_status.setCurrentIndex(
                    dialog.combo_job_status.findText(picked)
                )
                uid = dialog.combo_job_status.currentData()

                def save(_changes, completed, bus=bus, remove=remove, uid=uid):
                    remove(uid)
                    self._publish(bus, "job_statuses")
                    self.app.processEvents()
                    completed(True, {})
                    return True

                def execute(picker):
                    picker.btn_select.click()
                    return picker.result()

                dialog._save_job_statuses_async_fn = save
                with (
                    patch.object(JobStatusesDialog, "exec", execute),
                    patch(self.MODULE + "show_warning") as warning,
                ):
                    dialog._btn_job_status_picker.click()
                    self.app.processEvents()
                warning.assert_called_once()
                self.assertEqual(dialog.combo_job_status.currentText(), shown)

    def test_a_change_of_another_user_refreshes_the_open_job_status_picker(self):
        dialog, bus, lists, _remove = self._open_with_stored_entries()
        seen = []

        def execute(picker):
            lists["job_statuses"][:] = [
                JobStatus("12", "Won it", sequence=1),
                JobStatus("77", "Added", sequence=2),
            ]
            for family in ("employees", "job_statuses"):
                self._publish(bus, family)
                seen.append(
                    [
                        picker.tree.topLevelItem(row).text(1)
                        for row in range(picker.tree.topLevelItemCount())
                    ]
                )
            picker.reject()
            return picker.result()

        with (
            patch.object(JobStatusesDialog, "exec", execute),
            patch(self.MODULE + "show_warning") as warning,
        ):
            dialog._btn_job_status_picker.click()
            self.app.processEvents()
        self.assertEqual(seen, [["Open", "Won", "Closed"], ["Won it", "Added"]])
        self.assertEqual(dialog.combo_job_status.currentText(), "Won it")
        warning.assert_not_called()

    def _open_with_a_third_entry(self):
        data = _editable_stored_bid()
        data.job_statuses.append(JobStatus(uid="77", name="Third", sequence=7))
        data.employees.append(Employee(uid="77", first_name="Third"))
        lists = {
            "job_statuses": list(data.job_statuses),
            "employees": list(data.employees),
        }
        bus = EventBus()
        dialog = self._open(
            data,
            event_bus=bus,
            database_id="db",
            reload_job_statuses_fn=lambda: list(lists["job_statuses"]),
            reload_employees_fn=lambda: (list(lists["employees"]), []),
        )
        return dialog, lists, bus

    def test_a_deleted_pick_keeps_the_entry_the_field_showed_before(self):
        for (button, combo, window), _family, picked, _stored, message in self.GONE:
            with self.subTest(combo):
                dialog, lists, _bus = self._open_with_a_third_entry()
                field = getattr(dialog, combo)
                field.setCurrentIndex(field.findText("Third"))

                def execute(picker, lists=lists):
                    picker.tree.setCurrentItem(picker.tree.topLevelItem(0))
                    for rows in lists.values():
                        rows.pop(0)
                    picker.btn_select.click()
                    return picker.result()

                with (
                    patch.object(window, "exec", execute),
                    patch(self.MODULE + "show_warning") as warning,
                ):
                    getattr(dialog, button).click()
                self.assertEqual(field.findText(picked), -1)
                self.assertEqual(field.currentText(), "Third")
                warning.assert_called_once_with(
                    dialog, COVER_SHEET_DIALOG_TITLE_COVER_SHEET, message
                )

    def test_a_deleted_choice_is_not_told_over_a_draft_or_a_closed_sheet(self):
        for (_button, combo, _window), family, chosen, _stored, _message in self.GONE:
            for draft, close in (("Typed", False), (None, True)):
                with self.subTest(combo, close=close):
                    dialog, field, bus, remove = self._open_and_choose(combo, chosen)
                    if draft is not None:
                        field.setEditText(draft)
                    with patch(self.MODULE + "show_warning") as warning:
                        remove()
                        self._publish(bus, family)
                        if close:
                            dialog.reject()
                        self.app.processEvents()
                    warning.assert_not_called()
                    if draft is not None:
                        self.assertEqual(field.currentText(), draft)

    def test_an_unreadable_list_leaves_a_field_the_user_emptied_empty(self):
        for combo, _stored, _message, endings in self.UNREAD_AFTER_ADDING:
            for options in ({"clear": True}, {"create_mode": True}):
                for accept in endings:
                    with self.subTest(combo, accept=accept, **options):
                        _dialog, field, warning, _saves = self._add_an_entry(
                            combo, accept=accept, **options
                        )
                        self.assertEqual(field.currentText(), "")
                        warning.assert_called_once()

    def test_a_cancelled_new_status_is_not_said_to_be_saved(self):
        _dialog, field, warning, _saves = self._add_an_entry(
            "combo_job_status", accept=False
        )
        self.assertEqual(field.currentText(), "Won")
        warning.assert_not_called()

    def test_a_list_that_was_read_again_decides_what_the_field_shows(self):
        for (_picker, _family, _chosen, stored, message), (combo, *_rest) in zip(
            self.GONE, self.UNREAD_AFTER_ADDING, strict=True
        ):
            for options, told in (
                ({}, True),
                ({"clear": True}, True),
                ({"accept": False, "typed_name": "Newman"}, False),
            ):
                with self.subTest(combo, **options):
                    dialog, field, warning, _saves = self._add_an_entry(
                        combo, readable=True, **options
                    )
                    self.assertEqual(field.currentText(), stored)
                    self.assertEqual(
                        warning.call_args_list,
                        [
                            mock.call(
                                dialog, COVER_SHEET_DIALOG_TITLE_COVER_SHEET, message
                            )
                        ]
                        * told,
                    )

    def test_an_existing_choice_is_kept_when_the_list_cannot_be_read_again(self):
        for (button, combo, window), option, listed, chosen in (
            (
                self.PICKERS[0],
                "reload_job_statuses_fn",
                lambda data: data.job_statuses,
                "Open",
            ),
            (
                self.PICKERS[1],
                "reload_employees_fn",
                lambda data: (data.employees, data.pay_classes),
                "Alice",
            ),
        ):
            for draft in (None, "Typed"):
                with self.subTest(combo, draft=draft):
                    data = _editable_stored_bid()
                    dialog = self._open(
                        data, **{option: Mock(side_effect=[listed(data), None])}
                    )
                    if draft is not None:
                        getattr(dialog, combo).setEditText(draft)

                    def execute(picker):
                        picker.tree.setCurrentItem(picker.tree.topLevelItem(0))
                        picker.btn_select.click()
                        return picker.result()

                    with (
                        patch.object(window, "exec", execute),
                        patch(self.MODULE + "show_warning") as warning,
                    ):
                        getattr(dialog, button).click()
                    self.assertEqual(getattr(dialog, combo).currentText(), chosen)
                    warning.assert_not_called()

    def test_cancel_after_a_choice_that_was_not_saved_keeps_the_stored_status(self):
        save = Mock(return_value=None)
        dialog = self._open(_editable_stored_bid(), save_job_statuses_fn=save)

        def execute(picker):
            row = picker.tree.topLevelItem(0)
            row.setText(1, "Renamed")
            picker.tree.setCurrentItem(row)
            picker.btn_select.click()
            save.assert_called_once()
            self.assertEqual(picker.get_result().selected_uid, "11")
            picker.reject()
            return picker.result()

        with patch.object(JobStatusesDialog, "exec", execute):
            dialog._btn_job_status_picker.click()
        self.assertEqual(dialog.combo_job_status.currentText(), "Won")
        self.assertEqual(dialog.get_updates()["job_status_uid"], 12)

    def test_a_block_reaches_every_open_window_of_the_sheet(self):
        for button, _combo, window in self.PICKERS:
            with self.subTest(button):
                dialog = self._open(_editable_stored_bid())
                seen = []

                def execute(picker, dialog=dialog, seen=seen):
                    for enabled in (False, True):
                        dialog.set_interactive(enabled)
                        seen.append(picker.btn_new.isEnabled())
                    return QtWidgets.QDialog.DialogCode.Rejected

                with patch.object(window, "exec", execute):
                    getattr(dialog, button).click()
                self.assertEqual(seen, [False, True])

    def test_a_status_that_was_locked_in_its_picker_locks_the_sheet(self):
        data = _editable_stored_bid()
        data.job_status_uid = "11"
        dialog = self._open(
            data,
            reload_job_statuses_fn=lambda: [
                dataclasses.replace(status, locked=True) for status in data.job_statuses
            ],
        )
        self.assertTrue(dialog.edit_project_name.isEnabled())
        with patch.object(
            JobStatusesDialog,
            "exec",
            lambda _self: QtWidgets.QDialog.DialogCode.Rejected,
        ):
            dialog._btn_job_status_picker.click()
        self.assertEqual(dialog.combo_job_status.currentText(), "Open")
        self.assertFalse(dialog.edit_project_name.isEnabled())

    def test_nothing_is_read_after_the_sheet_was_destroyed_behind_a_window(self):
        class DestroyingWindow(QtWidgets.QDialog):
            def __init__(self, *_args, parent=None, **_options):
                super().__init__(parent)

            def exec(self):
                reload_statuses.reset_mock()
                delete(self.parent())
                return QtWidgets.QDialog.DialogCode.Rejected

            def cleanup(self):
                pass

        for name, open_window in (
            ("JobStatusesDialog", CoverSheetDialog._open_job_statuses_dialog),
            ("BidAreasDialog", CoverSheetDialog._open_bid_areas_dialog),
        ):
            with self.subTest(name):
                reload_statuses, refresh = Mock(), Mock()
                dialog = _path_support_CoverSheetDialog(
                    _path_support__FakeIconProvider(),
                    None,
                    _editable_stored_bid(),
                    sources=CoverSheetDialogSources(
                        reload_job_statuses_fn=reload_statuses, refresh_fn=refresh
                    ),
                )
                with patch(self.MODULE + name, DestroyingWindow):
                    open_window(dialog)
                reload_statuses.assert_not_called()
                refresh.assert_not_called()

    def test_enter_after_an_unknown_name_asks_and_adds_nothing_to_the_list(self):
        for _button, combo, _window in self.PICKERS[:2]:
            with (
                self.subTest(combo),
                patch(self.MODULE + "confirm_not_found", return_value=False) as ask,
            ):
                dialog = self._open(_editable_stored_bid())
                dialog.show()
                field = getattr(dialog, combo)
                entries = [field.itemText(row) for row in range(field.count())]
                field.lineEdit().selectAll()
                QtTest.QTest.keyClicks(field.lineEdit(), "Unknown")
                QtTest.QTest.keyClick(field.lineEdit(), QtCore.Qt.Key.Key_Return)
                ask.assert_called_once_with(dialog, "Unknown")
                self.assertEqual(
                    [field.itemText(row) for row in range(field.count())], entries
                )
                self.assertTrue(dialog.isVisible())

    def test_an_unknown_typed_name_is_handed_to_the_picker(self):
        shared = {
            name: Mock(name=name)
            for name in (
                "save_job_statuses_fn",
                "save_job_statuses_async_fn",
                "job_status_usage_fn",
                "save_employees_fn",
                "save_employees_async_fn",
                "save_pay_classes_fn",
                "save_pay_classes_async_fn",
                "employee_usage_fn",
                "pay_class_usage_fn",
            )
        }
        for combo, picker, option, bundle, used, in_use, handed_on in (
            (
                "combo_job_status",
                "JobStatusesDialog",
                "initial_name",
                "callbacks",
                "used_job_status_uids",
                {"12"},
                {
                    "save_fn": "save_job_statuses_fn",
                    "save_async_fn": "save_job_statuses_async_fn",
                    "used_uids_fn": "job_status_usage_fn",
                },
            ),
            (
                "combo_estimator",
                "EmployeesDialog",
                "initial_first_name",
                "sources",
                "used_uids",
                {"34"},
                {
                    "save_fn": "save_employees_fn",
                    "save_async_fn": "save_employees_async_fn",
                    "pay_classes_save_fn": "save_pay_classes_fn",
                    "pay_classes_save_async_fn": "save_pay_classes_async_fn",
                    "used_uids_fn": "employee_usage_fn",
                    "pay_class_usage_fn": "pay_class_usage_fn",
                },
            ),
        ):
            with self.subTest(picker):
                dialog = self._open(
                    _editable_stored_bid(), used_employee_uids={"34"}, **shared
                )
                getattr(dialog, combo).setCurrentIndex(-1)
                getattr(dialog, combo).setEditText("Typed name")
                with (
                    patch(self.MODULE + "confirm_not_found", return_value=True),
                    patch(self.MODULE + picker, autospec=True) as window,
                ):
                    window.return_value.exec.return_value = (
                        QtWidgets.QDialog.DialogCode.Rejected
                    )
                    dialog.ok_button.click()
                options = window.call_args.kwargs
                self.assertEqual(options[option], "Typed name")
                self.assertEqual(options[used], in_use)
                self.assertIs(options["parent"], dialog)
                for field, source in handed_on.items():
                    handed = getattr(options[bundle], field)
                    if field in ("save_fn", "pay_classes_save_fn"):
                        self.assertIs(handed("change"), shared[source].return_value)
                        shared[source].assert_called_once_with("change")
                    else:
                        self.assertIs(handed, shared[source], field)

    def _publish(self, bus, *families):
        bus.publish(
            AppEvents.REMOTE_MASTER_DATA_CHANGED,
            database_id="db",
            families=list(families),
        )

    def test_a_change_of_another_user_refreshes_the_open_employees_picker(self):
        for families, names, classes in (
            (("employees",), ["Robert", "Zoe"], ["Mason"]),
            (("pay_classes",), ["Alice", "Bob"], ["Mason"]),
            (("job_statuses",), ["Alice", "Bob"], ["Foreman"]),
        ):
            with self.subTest(families):
                bus = EventBus()
                data = _editable_stored_bid()
                stored = [(list(data.employees), list(data.pay_classes))]
                dialog = self._open(
                    data,
                    event_bus=bus,
                    database_id="db",
                    reload_employees_fn=lambda stored=stored: stored[-1],
                )
                seen = []

                def execute(
                    picker, bus=bus, families=families, seen=seen, stored=stored
                ):
                    stored.append(
                        (
                            [
                                Employee("34", first_name="Robert"),
                                Employee("35", first_name="Zoe"),
                            ],
                            [PayClass("pc", "Mason")],
                        )
                    )
                    self._publish(bus, *families)
                    seen.append(
                        (
                            sorted(row.first_name for row in picker._employees),
                            [row.name for row in picker._pay_classes],
                        )
                    )
                    return QtWidgets.QDialog.DialogCode.Rejected

                with patch.object(EmployeesDialog, "exec", execute):
                    dialog._btn_employees.click()
                self.assertEqual(seen, [(names, classes)])

    def test_a_status_locked_by_another_user_locks_the_open_sheet(self):
        for families, locked in (
            (("employees",), False),
            (("job_statuses",), True),
        ):
            with self.subTest(families):
                bus = EventBus()
                dialog = self._open(
                    _editable_stored_bid(),
                    event_bus=bus,
                    database_id="db",
                    reload_employees_fn=lambda: (
                        [Employee("34", first_name="Bob")],
                        [],
                    ),
                    reload_job_statuses_fn=lambda: [
                        JobStatus(uid="12", name="Won", locked=True)
                    ],
                )
                self.assertTrue(dialog.edit_project_name.isEnabled())
                self._publish(bus, *families)
                self.assertEqual(dialog.edit_project_name.isEnabled(), not locked)
                self.assertEqual(dialog.combo_job_status.count(), 1 if locked else 3)

    def test_a_status_change_without_a_reload_keeps_the_sheet(self):
        bus = EventBus()
        dialog = self._open(_editable_stored_bid(), event_bus=bus, database_id="db")
        self._publish(bus, "job_statuses", "employees")
        self.assertEqual(dialog.combo_job_status.currentText(), "Won")
        self.assertEqual(dialog.combo_estimator.currentText(), "Bob")


class CoverSheetDialogMasterDataWiringTests(_DialogCoverSheetPathFixture):
    """The pickers of an Access bid save and reload through its CoverSheetContext."""

    MODULE = "ost_visualizer.presentation.dialogs.cover_sheet.dialog."

    def setUp(self):
        super().setUp()
        self.context = CoverSheetContext(
            Mock(name="reads"),
            Mock(name="writes"),
            BidRef("stored.mdb", "7"),
            SimpleNamespace(flush_for_file=lambda _file_path: True),
        )
        self.reads = self.context._read
        self.writes = self.context._write
        self.employees = [Employee(uid="9", first_name="Nora")]
        self.reads.get_employees_and_pay_classes.return_value = (
            self.employees,
            [PayClass(uid="pc9", name="Laborer")],
        )
        self.reads.get_job_statuses.return_value = [JobStatus(uid="9", name="Sent")]

    def _dialog(self, **options):
        dialog = _path_support_CoverSheetDialog(
            _path_support__FakeIconProvider(),
            None,
            _path_support__cover_sheet_data(),
            context=self.context,
            **options,
        )
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        return dialog

    def _open_picker(self, dialog, name, open_picker, saved_changes=False):
        with mock.patch(self.MODULE + name, autospec=True) as picker:
            window = picker.return_value
            window.exec.return_value = QtWidgets.QDialog.DialogCode.Rejected
            if name == "BidAreasDialog":
                window.has_saved_changes.return_value = saved_changes
            open_picker()
        return picker.call_args.kwargs

    def test_employees_and_pay_classes(self):
        dialog = self._dialog(used_employee_uids={"used"})
        options = self._open_picker(
            dialog, "EmployeesDialog", dialog._open_employees_dialog
        )
        self.assertEqual(options["used_uids"], {"used"})
        self.assertIs(
            options["sources"].save_fn(["employee change"]),
            self.writes.save_employees_result.return_value,
        )
        self.writes.save_employees_result.assert_called_once_with(
            "stored.mdb", ["employee change"]
        )
        self.assertIs(
            options["sources"].pay_classes_save_fn(["class change"]),
            self.writes.save_pay_classes.return_value,
        )
        self.writes.save_pay_classes.assert_called_once_with(
            "stored.mdb", ["class change"]
        )
        self.assertEqual(
            self.reads.get_employees_and_pay_classes.mock_calls,
            [mock.call("stored.mdb")] * 2,
        )
        self.assertEqual(dialog.combo_estimator.itemText(0), "Nora")
        self.assertEqual(dialog.data.pay_classes[0].name, "Laborer")

    def test_job_statuses(self):
        dialog = self._dialog()
        options = self._open_picker(
            dialog, "JobStatusesDialog", dialog._open_job_statuses_dialog
        )
        self.assertIs(
            options["callbacks"].save_fn(["status change"]),
            self.writes.save_job_statuses.return_value,
        )
        self.writes.save_job_statuses.assert_called_once_with(
            "stored.mdb", ["status change"]
        )
        self.assertEqual(
            self.reads.get_job_statuses.mock_calls, [mock.call("stored.mdb")] * 2
        )
        self.assertEqual(dialog.combo_job_status.itemText(0), "Sent")

    def test_bid_areas(self):
        dialog = self._dialog(
            sources=CoverSheetDialogSources(get_used_area_uids_fn=lambda: {"used"})
        )
        options = self._open_picker(
            dialog, "BidAreasDialog", dialog._open_bid_areas_dialog, saved_changes=True
        )
        self.reads.get_bid_areas_to_edit.assert_called_once_with("stored.mdb", "7")
        self.assertIs(
            options["bid_areas"], self.reads.get_bid_areas_to_edit.return_value
        )
        self.assertEqual(options["used_uids_fn"](), {"used"})
        self.assertEqual(options["bid_ref"], BidRef("stored.mdb", "7"))
        self.assertIs(options["has_license"], True)
        self.writes.reload_and_notify.assert_called_once_with("stored.mdb")
        self.assertIs(
            options["save_callbacks"].save_fn(["area change"]),
            self.writes.save_bid_areas_result.return_value,
        )
        self.writes.save_bid_areas_result.assert_called_once_with(
            "stored.mdb",
            "7",
            ["area change"],
            publish_database_refreshed_after_write=False,
        )

    def test_the_reload_of_the_opener_wins_over_the_file(self):
        save_areas = Mock()
        dialog = self._dialog(
            sources=CoverSheetDialogSources(
                reload_job_statuses_fn=lambda: [JobStatus(uid="1", name="Live")],
                reload_employees_fn=lambda: ([Employee(uid="1", first_name="Lea")], []),
                reload_bid_areas_fn=lambda: ["live area"],
                save_bid_areas_async_fn=save_areas,
            )
        )
        self._open_picker(dialog, "EmployeesDialog", dialog._open_employees_dialog)
        self._open_picker(dialog, "JobStatusesDialog", dialog._open_job_statuses_dialog)
        areas = self._open_picker(
            dialog, "BidAreasDialog", dialog._open_bid_areas_dialog
        )
        self.assertEqual(dialog.combo_estimator.itemText(0), "Lea")
        self.assertEqual(dialog.combo_job_status.itemText(0), "Live")
        self.assertEqual(areas["bid_areas"], ["live area"])
        self.assertIs(areas["save_callbacks"].save_async_fn, save_areas)
        self.assertEqual(self.reads.method_calls, [])

    def test_a_bid_areas_save_without_a_refresh_warns_once(self):
        dialog = self._dialog()
        options = self._open_picker(
            dialog, "BidAreasDialog", dialog._open_bid_areas_dialog
        )
        for refreshed in (True, False):
            with self.subTest(refreshed=refreshed):
                result = WriteReloadResult(write_success=True, reload_success=refreshed)
                self.writes.save_bid_areas_result.return_value = result
                with patch(self.MODULE + "show_warning") as warning:
                    self.assertIs(options["save_callbacks"].save_fn([]), result)
                if refreshed:
                    warning.assert_not_called()
                else:
                    warning.assert_called_once_with(
                        dialog,
                        COVER_SHEET_DIALOG_TITLE_REFRESH_ERROR,
                        "The bid area changes were saved, but the area list could not "
                        "be refreshed. Reopen the database to see the latest bid areas.",
                    )

    def test_ok_with_an_ambiguous_name_warns_and_stays_open(self):
        for combo in ("combo_job_status", "combo_estimator"):
            with self.subTest(combo):
                dialog = self._dialog()
                field = getattr(dialog, combo)
                field.addItem("Sam", "1")
                field.addItem("Sam", "2")
                field.setCurrentIndex(-1)
                field.setEditText("Sam")
                with patch(self.MODULE + "show_warning") as warning:
                    dialog._on_ok()
                warning.assert_called_once()
                self.assertEqual(
                    warning.call_args.args[:2],
                    (dialog, COVER_SHEET_DIALOG_TITLE_COVER_SHEET),
                )
                self.assertIn("matches more than one item", warning.call_args.args[2])
                self.assertEqual(warning.call_args.kwargs, {"validation": True})
                self.assertFalse(dialog._closed)
                self.assertEqual(field.currentText(), "Sam")


_modal_guards = []


def _unexpected_modal(name):
    def refuse(*_args, **_options):
        raise AssertionError(name)

    return refuse


def setUpModule():
    """A regression that reaches a real modal window fails instead of hanging the
    run; tests that expect one patch it themselves, which takes precedence."""
    module = "ost_visualizer.presentation.dialogs.cover_sheet.dialog."
    for name in (
        "show_error",
        "confirm_not_found",
        "confirm_delete_page_with_contents",
    ):
        guard = patch(module + name, side_effect=_unexpected_modal(name))
        guard.start()
        _modal_guards.append(guard)
    for name in ("warning", "critical", "question", "information", "exec"):
        guard = patch.object(
            QtWidgets.QMessageBox, name, side_effect=_unexpected_modal(name)
        )
        guard.start()
        _modal_guards.append(guard)


def tearDownModule():
    while _modal_guards:
        _modal_guards.pop().stop()
