import os
from types import SimpleNamespace
from typing import ClassVar
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtWidgets

from ost_visualizer.application.dtos.write_reload_result import WriteReloadResult
from ost_visualizer.presentation.handlers import cover_sheet_handler
from ost_visualizer.presentation.handlers.cover_sheet_handler import (
    CoverSheetHandler,
    CoverSheetHandlerServices,
)
from tests.helpers.uncertain_save import RecordedSaves
from tests.helpers.workspace_state import make_workspace_state_model
from tests.integration.master_data.test_unreadable_lists import (
    BID,
    EMPLOYEES_UNREAD,
    EMPTY_THE_TABLE,
    STATUSES_UNREAD,
    UnreadableListTestCase,
)
from tests.presentation.dialogs.master_data_support import FakeIconProvider


class UnreadableCoverSheetTests(UnreadableListTestCase):
    """The Cover Sheet of an Access bid opens only with everything it can save."""

    LISTS: ClassVar[dict] = {
        "BidPages": "The pages could not be read.",
        "BidPageFolders": "The pages could not be read.",
        "JobStatuses": STATUSES_UNREAD,
        "Employees": EMPLOYEES_UNREAD,
        "PayClasses": EMPLOYEES_UNREAD,
    }

    def setUp(self):
        super().setUp()
        for statement in (
            "CREATE TABLE BidPages (UID INTEGER, BidUID INTEGER, SheetNo TEXT)",
            "INSERT INTO BidPages VALUES (1, 7, '00004')",
            "CREATE TABLE BidPageFolders (UID INTEGER, BidUID INTEGER, Name TEXT)",
            "INSERT INTO BidPageFolders VALUES (1, 7, 'Stored')",
        ):
            self.database.execute(statement)
        self.writes = Mock(name="writes")
        self.writes.uses_sql_collaboration_mutations.return_value = False
        self.writes.save_cover_sheet_result.return_value = WriteReloadResult(
            write_success=True, reload_success=True
        )
        project_data = Mock(name="project_data")
        project_data.is_current_bid_locked.return_value = False
        self.handler = CoverSheetHandler(
            window=None,
            icon_provider=FakeIconProvider(),
            services=CoverSheetHandlerServices(
                project_data_service=project_data,
                project_read_service=self.reads,
                project_write_service=self.writes,
                infrastructure_provider=Mock(name="infrastructure"),
                event_bus=self.bus,
                ui_state_manager=SimpleNamespace(get_selected_bid_ref=lambda: BID),
                ui_access_manager=SimpleNamespace(
                    is_allowed=lambda _feature: True, has_license=lambda: True
                ),
                deferred_persistence_manager=Mock(name="deferred"),
                workspace_state_model=make_workspace_state_model(),
            ),
        )
        self.handler.set_ui_event_coordinator(RecordedSaves())

    def run_action(self, action):
        errors = []

        def show(sheet, _bus):
            self.shown.append(
                (
                    len(sheet._page_items),
                    len(sheet._folder_items),
                    len(sheet.data.job_statuses),
                    len(sheet.data.employees),
                )
            )

        with (
            patch.object(cover_sheet_handler, "exec_with_ost_blocking", show),
            patch.object(cover_sheet_handler, "confirm", return_value=True),
            patch.object(
                QtWidgets.QMessageBox,
                "critical",
                lambda _parent, title, message, *_options: errors.append(
                    (title, message)
                ),
            ),
        ):
            self.answer = action()
        return errors

    def test_the_sheet_does_not_open_when_one_of_its_lists_cannot_be_read(self):
        for table, message in self.LISTS.items():
            with self.fresh(table=table), self.failing(table):
                errors = self.run_action(self.handler.open_cover_sheet)
                self.assertEqual(errors, [("Cover Sheet", message)])
                self.assertEqual(self.shown, [])
                self.assertEqual(self.messages, [])
        self.writes.save_cover_sheet_result.assert_not_called()

    def test_the_sheet_does_not_open_when_the_bid_or_the_file_cannot_be_read(self):
        for table in ("", "Bids"):
            with self.fresh(table=table or "file in use"), self.failing(table):
                errors = self.run_action(self.handler.open_cover_sheet)
                self.assertEqual([title for title, _message in errors], ["Cover Sheet"])
                self.assertEqual(self.shown, [])

    def test_the_sheet_opens_with_its_lists_and_when_they_are_really_empty(self):
        self.assertEqual(self.run_action(self.handler.open_cover_sheet), [])
        for table in self.LISTS:
            self.database.execute(EMPTY_THE_TABLE.format(table=table))
        self.assertEqual(self.run_action(self.handler.open_cover_sheet), [])
        self.assertEqual(self.shown, [(1, 1, 1, 1), (0, 0, 0, 0)])

    def test_a_blank_page_is_added_only_after_the_stored_pages_were_read(self):
        add = self.handler.add_blank_page_from_takeoff_tab
        for table in ("BidPages", "BidPageFolders"):
            with self.fresh(table=table), self.failing(table):
                self.assertEqual(
                    self.run_action(add), [("Add Page", self.LISTS[table])]
                )
                self.assertIs(self.answer, False)
        self.writes.save_cover_sheet_result.assert_not_called()
        with self.failing("Employees"):
            self.assertEqual(self.run_action(add), [])
        page = self.writes.save_cover_sheet_result.call_args.args[2]["pages"][0]
        self.assertEqual(page["sheet_no"], "00005")
