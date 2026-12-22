import logging
import tempfile
import threading
import time
from contextlib import ExitStack
from dataclasses import dataclass, field
from pathlib import Path
from unittest.mock import patch

from PySide6 import QtCore, QtWidgets
from shiboken6 import delete, isValid

import tests.helpers.mdb.schema_support as access
from ost_visualizer.application.app_controller import AppController
from ost_visualizer.application.dtos.create_condition_spec_dto import (
    CreateConditionSpec,
)
from ost_visualizer.application.dtos.insert_annotation_spec_dto import (
    InsertAnnotationSpec,
)
from ost_visualizer.application.dtos.insert_takeoff_spec_dto import InsertTakeoffSpec
from ost_visualizer.application.services.working_directory_service import (
    WorkingDirectoryService,
)
from ost_visualizer.config.di_config import configure_application
from ost_visualizer.domain.entities.annotation import ANNOTATION_TYPE_RECT
from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.entities.file_state import FileEntry
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.infrastructure.database.annotation_storage import (
    ANNOTATION_TABLE_BY_TYPE,
)
from ost_visualizer.infrastructure.database.sql_text import bracketed
from ost_visualizer.infrastructure.logging.logger_factory import LoggerFactory
from ost_visualizer.presentation.components.mesh_view import OpenGLViewer
from ost_visualizer.presentation.main_window import TAB_INDEX_TAKEOFF, MainWindow
from ost_visualizer.presentation.managers.ui_access_manager import UIAccessManager
from tests.helpers.on_screen_takeoff import on_screen_takeoff_closed
from tests.helpers.qt_leaks import (
    flush_deferred_deletes,
    leaked_top_levels,
    live_top_level_ids,
)
from tests.integration.ai_takeoff.access_app_support import (
    in_access_child,
    in_access_child_process,
    seed_access_bid,
)
from tests.presentation.windows.test_mesh_view_window import _native_renderer_off

_TABLE_UIDS_SQL = "SELECT [UID] FROM {table} ORDER BY [UID]"


def _tests_must_not_discover_or_load() -> RuntimeError:
    return RuntimeError("tests must not discover or load databases at startup")


def _realwindow_opens_a_generated_access_database() -> AssertionError:
    return AssertionError(
        "RealWindow opens a generated Access database: decorate the "
        "test with in_access_child so it runs in its own process",
    )


def _real_window_did_not_finish_closing() -> AssertionError:
    return AssertionError("the real window did not finish closing")


def _refuse(*_args, **_kwargs):
    raise _tests_must_not_discover_or_load()


_PDF_WORKER_PREFIX = "PDFRenderWorker"


def _live_pdf_workers():
    return {
        thread
        for thread in threading.enumerate()
        if thread.name.startswith(_PDF_WORKER_PREFIX)
    }


def pump(seconds=0.3):
    app = QtWidgets.QApplication.instance()
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)


def _square(x, y, size=24.0):
    return [x, y, x + size, y, x + size, y + size, x, y + size]


@dataclass
class SeededBid:
    db: Path
    bid_uid: str
    pages: list
    takeoffs: dict = field(default_factory=dict)
    annotations: list = field(default_factory=list)


def seed_bid(folder: Path, locked: bool = False) -> SeededBid:
    db = folder / "Shortcuts.mdb"
    bid_uid, pages, area_condition = seed_access_bid(
        db,
        [("P1", 36.0, 24.0, 0.125, 12.0), ("P2", 36.0, 24.0, 0.125, 12.0)],
    )
    connections = access.MdbConnectionManager()
    try:
        writer = access.MdbWriter(connections)
        linear_condition = writer.insert_condition(
            str(db),
            bid_uid,
            CreateConditionSpec(name="Wall", condition_type=Condition.TYPE_LINEAR),
        )

        def insert(condition, page, position, parent=None):
            return writer.insert_takeoffs(
                str(db),
                bid_uid,
                [
                    InsertTakeoffSpec(
                        condition_uid=condition,
                        page_uid=page,
                        area_uid=None,
                        position=position,
                        parent_uid=parent,
                    )
                ],
            )[0]

        takeoffs = {
            "area_p1": insert(area_condition, pages[0], _square(0, 0)),
            "area_p1_other": insert(area_condition, pages[0], _square(100, 0)),
            "linear_p1": insert(linear_condition, pages[0], [0.0, 60.0, 80.0, 60.0]),
            "area_p2": insert(area_condition, pages[1], _square(0, 0)),
            "parent_p2": insert(area_condition, pages[1], _square(100, 0, 60.0)),
        }
        takeoffs["hole_p2"] = insert(
            area_condition,
            pages[1],
            _square(110, 10, 10.0),
            parent=takeoffs["parent_p2"],
        )
        annotations = writer.insert_annotations(
            str(db),
            bid_uid,
            [
                InsertAnnotationSpec(
                    page_uid=pages[0],
                    annotation_type=ANNOTATION_TYPE_RECT,
                    position=[200.0, 200.0, 260.0, 240.0],
                    color="#FF0000",
                    width=2.0,
                )
            ],
        )
    finally:
        connections.close()
    if locked:
        _lock_bid(db, bid_uid)
    return SeededBid(db, bid_uid, pages, takeoffs, annotations)


def _lock_bid(db: Path, bid_uid: str) -> None:
    connection = access._connect_mdb(db)
    try:
        cursor = connection.cursor()
        cursor.execute("SELECT MAX([UID]) FROM [JobStatuses]")
        status_uid = int(cursor.fetchone()[0] or 0) + 1
        cursor.execute(
            "INSERT INTO [JobStatuses] ([UID], [Name], [Locked], [Sequence]) "
            "VALUES (?, 'Locked for tests', -1, ?)",
            status_uid,
            status_uid,
        )
        cursor.execute(
            "UPDATE [Bids] SET [JobStatusUID]=? WHERE [UID]=?", status_uid, int(bid_uid)
        )
        connection.commit()
    finally:
        connection.close()


def table_uids(db: Path, table: str) -> list:
    connection = access._connect_mdb(db)
    try:
        cursor = connection.cursor()
        cursor.execute(_TABLE_UIDS_SQL.format(table=bracketed(table)))
        return [str(row[0]) for row in cursor.fetchall()]
    finally:
        connection.close()


def takeoff_uids(db: Path) -> list:
    return table_uids(db, "BidTakeoffs")


def rect_annotation_uids(db: Path) -> list:
    return table_uids(db, ANNOTATION_TABLE_BY_TYPE[ANNOTATION_TYPE_RECT])


class RealWindow:
    def __init__(self, testcase, locked: bool = False):
        if access._access_available() and not in_access_child_process(testcase):
            raise _realwindow_opens_a_generated_access_database()
        temporary = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        testcase.addCleanup(temporary.cleanup)
        folder = Path(temporary.name)
        self._folder = folder
        self._top_levels_before = live_top_level_ids()
        self._pdf_workers_before = _live_pdf_workers()
        self.seeded = seed_bid(folder, locked=locked)
        home = folder / "home"
        home.mkdir()
        stack = ExitStack()
        testcase.addCleanup(stack.close)
        stack.enter_context(on_screen_takeoff_closed())
        stack.enter_context(patch.object(Path, "home", return_value=home))
        stack.enter_context(patch.object(LoggerFactory, "configure"))
        stack.enter_context(
            patch.object(
                LoggerFactory,
                "get_logger",
                return_value=logging.getLogger("test.real_window"),
            )
        )
        stack.enter_context(
            patch.object(MainWindow, "_load_files_from_config", lambda _window: None)
        )
        stack.enter_context(
            patch.object(AppController, "load_files_from_config", _refuse)
        )
        stack.enter_context(
            patch.object(WorkingDirectoryService, "discover_databases", _refuse)
        )
        stack.enter_context(
            patch.object(UIAccessManager, "has_license", return_value=True)
        )
        stack.enter_context(
            patch.object(OpenGLViewer, "_ensure_renderer", _native_renderer_off)
        )
        stack.enter_context(
            patch(
                "ost_visualizer.presentation.utils.annotation_defaults."
                "resolve_font_definition",
                side_effect=lambda definition: definition,
            )
        )
        self.dialogs = []

        def record_message_box(box):
            self.dialogs.append(box.text())
            return QtWidgets.QMessageBox.StandardButton.Yes

        stack.enter_context(
            patch.object(QtWidgets.QMessageBox, "exec", record_message_box)
        )
        container = configure_application(log_dir=home / "logs")
        self.controller = container.get("app_controller")
        self._connections = container.get("connection_manager")
        self.window = MainWindow(self.controller)
        testcase.addCleanup(self._assert_nothing_left_behind)
        testcase.addCleanup(self._close)
        self.window.resize(1400, 900)
        self.window.show()
        pump(0.5)
        entry = FileEntry(str(self.seeded.db))
        self.window.handlers.file_ops._register_entries([entry])
        self.window.handlers.file_ops._load_specific_entries([entry])
        pump(1)
        coordinator = self.window.handlers.ui_event
        coordinator.handle_bid_selection(
            BidRef(file_path=str(self.seeded.db), bid_uid=self.seeded.bid_uid)
        )
        pump(1)
        self.window.tab_widget.setCurrentIndex(TAB_INDEX_TAKEOFF)
        pump(0.5)
        pages = self.seeded.pages
        coordinator.handle_page_selection([pages[0], pages[1]])
        coordinator.handle_active_page_changed(pages[0])
        pump(1.5)

    _CLOSE_TIMEOUT_SECONDS = 15.0

    def _close(self):
        """Close the window the way a person does: closeEvent drains, runs every
        cleanup step (plan views, render workers, coordinators) and the lifecycle
        shutdown, which closes the shared connection pool."""
        window = self.window
        detached = getattr(window, "_annotation_view_manager", None)
        detached_window = getattr(detached, "_window", None)
        try:
            if isValid(window):
                window.close()
                deadline = time.monotonic() + self._CLOSE_TIMEOUT_SECONDS
                while (
                    isValid(window)
                    and not window._application_shutdown_finalized
                    and time.monotonic() < deadline
                ):
                    pump(0.05)
                if isValid(window) and not window._application_shutdown_finalized:
                    raise _real_window_did_not_finish_closing()
        finally:
            self.controller.cleanup()
            for top_level in (detached_window, window):
                if top_level is not None and isValid(top_level):
                    delete(top_level)
            pump(0.1)

    def _assert_nothing_left_behind(self):
        """Fail the test that leaves Access connections, lock files, render
        workers or windows behind, so the next leak is caught where it starts."""
        flush_deferred_deletes()
        problems = []
        pooled = sorted(
            set(self._connections._read_conns) | set(self._connections._write_conns)
        )
        if pooled:
            problems.append(f"open Access connections: {pooled}")
        locks = sorted(
            path.name
            for path in self._folder.rglob("*")
            if path.suffix.lower() in (".ldb", ".laccdb")
        )
        if locks:
            problems.append(f"Access lock files: {locks}")
        workers = _live_pdf_workers() - self._pdf_workers_before
        if workers:
            problems.append(f"live PDF render workers: {len(workers)}")
        windows = leaked_top_levels(self._top_levels_before)
        if windows:
            problems.append(f"live top-level widgets: {windows}")
        if problems:
            raise AssertionError(
                "the real window left resources behind: " + "; ".join(problems)
            )

    @property
    def viewer(self):
        return self.window.opengl_viewer

    @property
    def plan(self):
        return self.window.plan_view

    @property
    def undo_stack(self):
        return self.window._undo_service._undo_stack

    def pick_in_3d(self, uids):
        self.viewer._selected_takeoff_uids = list(uids)
        self.viewer.mesh_clicked.emit(list(uids))
        pump(0.3)

    def focus(self, widget):
        self.window.activateWindow()
        widget.setFocus(QtCore.Qt.FocusReason.OtherFocusReason)
        pump(0.2)


__all__ = [
    "in_access_child",
]
