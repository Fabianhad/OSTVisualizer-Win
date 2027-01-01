import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock, create_autospec, patch

import pyodbc

from ost_visualizer.application.dtos.write_reload_result import WriteReloadResult
from ost_visualizer.application.services.database_session_registry import (
    DatabaseSessionRegistry,
)
from ost_visualizer.application.use_cases.project.delete_pages_use_case import (
    DeletePagesUseCase,
)
from ost_visualizer.application.use_cases.project.save_page_overlay_image_use_case import (
    SavePageOverlayImageUseCase,
)
from ost_visualizer.infrastructure.database.descriptor_registry import (
    DatabaseDescriptorRegistry,
)
from ost_visualizer.infrastructure.database.writer_router import DatabaseProjectWriter
from ost_visualizer.presentation.managers.deferred_persistence_manager import (
    DeferredPersistenceManager,
)
from tests.integration.ai_takeoff import access_app_support as support
from tests.integration.cover_sheet.test_save_projection import _AccessCoverSheetFixture
from tests.integration.master_data.test_saved_but_not_refreshed import _menu
from tests.integration.pages import test_adjust_images_apply as adjust_images

_COORDINATOR = "ost_visualizer.presentation.coordinators.ui_event_coordinator"
_ADJUST_DIALOG = "ost_visualizer.presentation.dialogs.adjust_images_dialog"
_LOCKED = "Your change was not saved. The bid is locked."
_NOT_COMPLETED = "Your change was not saved. The operation could not be completed."
_EARLIER_FAILED = (
    "Your change was not saved because an earlier change could not be saved."
)
_HOLD_PAGE = "UPDATE [BidPages] SET [Name]='held' WHERE [UID]=?"
_HOLD_LAYER = "UPDATE [BidLayers] SET [Name]='held' WHERE [UID]=?"
_EARLIER_CHANGE = "A page or layer change could not be saved."
_NOT_REFRESHED = (
    "The page change was saved, but the page could not be refreshed. Reopen the "
    "database to see the change."
)


class RefusedAccessPageChangeTests(unittest.TestCase):
    """Rotation, flip and overlay changes on Access, down to the MDB writer."""

    def setUp(self):
        self.app = adjust_images.AdjustImagesRepeatedApplyTests()
        self.app.setUpClass()
        self.app.setUp()
        self.addCleanup(self.app.doCleanups)
        self.writer = self.app.writer
        self.writer.save_page_overlay_image.return_value = True
        self.guard = self.app.service._bid_write_guard
        self.guard.is_active_locked_bid_write_blocked.return_value = False
        self.app.service._save_page_overlay_image = SavePageOverlayImageUseCase(
            self.writer
        )
        self.coordinator = self.app.coordinator
        self.coordinator._save_current_page_view_state = lambda **_options: None
        self.told = []
        self.coordinator._status_panel = SimpleNamespace(
            show_unsaved_change_notice=self.told.append
        )

    def changes(self):
        coordinator = self.coordinator
        return (
            ("rotate", coordinator.rotate_image_right),
            ("flip", coordinator.flip_image_vertical),
            (
                "replace overlay",
                lambda: coordinator._save_page_overlay_image("test.mdb", "42", "o.png"),
            ),
            (
                "remove overlay",
                lambda: coordinator._save_page_overlay_image("test.mdb", "42", ""),
            ),
        )

    def assert_each_change_tells(self, told, warnings=()):
        for name, change in self.changes():
            with self.subTest(change=name):
                self.told.clear()
                with patch(f"{_COORDINATOR}.show_warning") as warning:
                    change()
                self.assertEqual(self.told, told)
                self.assertEqual(
                    [call.args[1:] for call in warning.call_args_list], list(warnings)
                )

    def reload_fails(self):
        self.app.service._reload_database = lambda _database: False

    def test_a_saved_change_is_not_commented(self):
        self.assert_each_change_tells([])
        self.assertEqual(self.writer.save_page_overlay_image.call_count, 2)

    def test_a_change_the_database_refused_is_told_and_logged_without_values(self):
        self.writer.save_page_image_adjustments.side_effect = None
        self.writer.save_page_image_adjustments.return_value = False
        self.writer.save_page_overlay_image.return_value = False
        with self.assertLogs(level="INFO") as logs:
            self.assert_each_change_tells([_NOT_COMPLETED])
        self.assertNotIn("o.png", " ".join(logs.output))

    def test_a_change_refused_by_a_bid_lock_names_the_lock(self):
        self.guard.blocks_active_locked_bid_write.return_value = True
        self.guard.is_active_locked_bid_write_blocked.return_value = True
        self.assert_each_change_tells([_LOCKED])
        self.writer.save_page_image_adjustments.assert_not_called()
        self.writer.save_page_overlay_image.assert_not_called()

    def test_a_saved_change_that_cannot_be_read_again_is_not_called_unsaved(self):
        self.reload_fails()
        self.assert_each_change_tells([], [("Refresh Error", _NOT_REFRESHED)])

    def test_adjust_images_does_not_call_a_saved_change_failed(self):
        self.reload_fails()

        def interact(dialog):
            dialog._flip_x_check.setChecked(True)
            with (
                patch(f"{_COORDINATOR}.show_warning") as warning,
                patch(f"{_ADJUST_DIALOG}.show_warning") as failed,
            ):
                dialog._on_apply()
            failed.assert_not_called()
            self.assertEqual(
                warning.call_args.args[1:], ("Refresh Error", _NOT_REFRESHED)
            )
            self.assertFalse(dialog._dirty)

        self.app._open(interact)
        self.assertEqual(len(self.app.write_calls), 1)

    def test_a_layer_move_or_rename_is_told_only_when_it_was_not_saved(self):
        service = self.app.service
        self.coordinator._page_edit_allowed_or_lock_told = lambda: True
        self.coordinator._sidebar = SimpleNamespace(
            bid_layers_sidebar=SimpleNamespace(get_neighbor_uid=lambda _step: "2"),
            load_bid_layers_sidebar=lambda: None,
        )
        for saved, told in ((True, []), (False, [_NOT_COMPLETED])):
            result = WriteReloadResult(None, write_success=saved, reload_success=saved)
            service.swap_layer_sequence_result = lambda *_args, answer=result: answer
            service.update_layer_name_result = lambda *_args, answer=result: answer
            for command, value in (
                (self.coordinator._on_layer_moved, 1),
                (self.coordinator._on_layer_renamed, "Walls"),
            ):
                with self.subTest(command=command.__name__, saved=saved):
                    self.told.clear()
                    command("1", value)
                    self.assertEqual(self.told, told)

    def driver_reports(self, error):
        """The Access writer raises, as it does inside a transaction, and the real
        router passes the failure on."""
        rolled_back = []

        class Connections:
            @contextmanager
            def connection(self, _path, autocommit=True):
                yield SimpleNamespace(
                    rollback=lambda: rolled_back.append(True), failed_read=None
                )

        router = DatabaseProjectWriter(
            Connections(),
            DatabaseDescriptorRegistry(),
            object(),
            DatabaseSessionRegistry(),
        )
        self.app.service._execute_database_mutation = (
            lambda database, _resources, operation, **_options: router.execute(
                SimpleNamespace(
                    database_id=database,
                    operation_id="1",
                    known_entries=(),
                    listed_in=None,
                ),
                operation,
            )
        )
        for write in (
            self.writer.save_page_image_adjustments,
            self.writer.save_page_overlay_image,
            self.writer.delete_pages,
        ):
            write.side_effect = error
        return rolled_back

    def test_a_change_the_driver_refused_is_told_once_and_changes_nothing(self):
        rolled_back = self.driver_reports(pyodbc.Error("HY000", "currently locked"))
        before = vars(self.app.data.get_page("42")).copy()
        with self.assertLogs(level="INFO") as logs:
            self.assert_each_change_tells([_NOT_COMPLETED])
        self.assertEqual(len(rolled_back), 4)
        self.assertEqual(vars(self.app.data.get_page("42")), before)
        self.assertEqual(self.app.reloads, [])
        logged = " ".join(logs.output)
        self.assertEqual(logged.count("change of page 42: HY000"), 4)
        self.assertNotIn("currently locked", logged)
        self.assertNotIn("o.png", logged)

    def test_scales_the_driver_refused_are_not_saved_and_name_the_pages_in_the_log(
        self,
    ):
        service = self.app.service
        self.driver_reports(pyodbc.Error("HY000", "currently locked"))
        self.app.model.set_pages(
            {"42": self.app.original, "43": adjust_images.Page(uid="43", name="B")}
        )
        service._save_page_scale = Mock()
        service._save_page_scale.execute.side_effect = pyodbc.Error("HY000", "locked")
        with self.assertLogs(level="WARNING") as logs:
            self.assertIs(
                service.save_page_scales("test.mdb", ["42", "43"], 1.0, 24.0), False
            )
        (line,) = logs.records
        self.assertIn("page 42, page 43: HY000", line.getMessage())
        self.assertIsNone(line.exc_info)
        self.assertEqual(self.app.reloads, [])

    def test_a_failure_that_is_no_driver_failure_is_not_hidden(self):
        self.driver_reports(LookupError("a defect"))
        with self.assertRaises(LookupError):
            self.coordinator.rotate_image_right()

    def test_a_page_delete_the_driver_refused_shows_one_error_and_keeps_the_page(self):
        self.driver_reports(pyodbc.Error("HY000", "currently locked"))
        self.app.service._delete_pages = DeletePagesUseCase(self.writer)
        self.app.model.set_pages(
            {"42": self.app.original, "43": adjust_images.Page(uid="43", name="B")}
        )
        cleared = []
        self.coordinator._stage_selection_after_page_delete = lambda _uid: True
        self.coordinator._clear_staged_takeoff_restore = lambda: cleared.append(True)
        with patch(f"{_COORDINATOR}.show_error") as shown:
            self.coordinator._execute_page_delete(self.app.bid_ref, "42", False)
        ((_parent, title, message),) = [call.args for call in shown.call_args_list]
        self.assertEqual(title, "Delete Page")
        self.assertIn("Failed to delete page", message)
        self.assertEqual((cleared, self.told), ([True], []))
        self.assertIsNotNone(self.app.data.get_page("42"))

    def test_every_action_lost_to_an_earlier_failing_save_is_told(self):
        earlier = Mock()
        earlier.is_expected_deferred_write_blocked.return_value = False
        earlier.capture_setting_bases.return_value = ()
        earlier.queue_page_setting_if_sql.return_value = None
        earlier.save_page_invert.return_value = False
        delayed = DeferredPersistenceManager(earlier, Mock())
        self.addCleanup(delayed._timer.stop)
        delayed.save_failed.connect(self.coordinator._on_delayed_save_failed)
        delayed.schedule_page_invert("test.mdb", "42", True, bid_uid="7")
        coordinator = self.coordinator
        coordinator._deferred_persistence = delayed
        coordinator._is_cleaning_up = False
        coordinator._update_settings_bar = lambda _uid: None
        coordinator._stage_selection_after_page_delete = lambda _uid: True
        coordinator._clear_staged_takeoff_restore = lambda: None
        coordinator._sidebar = SimpleNamespace(
            bid_layers_sidebar=SimpleNamespace(get_neighbor_uid=lambda _step: "2"),
            load_bid_layers_sidebar=lambda: None,
        )
        told = [_EARLIER_CHANGE, _EARLIER_FAILED]
        for name, change in (
            *self.changes(),
            (
                "scale",
                lambda: coordinator._on_page_scale_changed("test.mdb", "42", 1.0, 24.0),
            ),
            (
                "page delete",
                lambda: coordinator._execute_page_delete(self.app.bid_ref, "42", False),
            ),
            ("layer add", lambda: coordinator._on_layer_added("Walls", 0)),
            ("layer delete", lambda: coordinator._on_layer_deleted("1")),
            ("layers delete", lambda: coordinator._on_layers_deleted(["1", "2"])),
            ("layer move", lambda: coordinator._on_layer_moved("1", 1)),
            ("layer rename", lambda: coordinator._on_layer_renamed("1", "Walls")),
        ):
            with self.subTest(change=name):
                self.told.clear()
                change()
                expected, told = told, [_EARLIER_FAILED]
                self.assertEqual(self.told, expected)
        self.assertEqual(self.app.write_calls, [])
        self.writer.save_page_overlay_image.assert_not_called()


class PageHeldByAnotherProgramTests(_AccessCoverSheetFixture):
    """A generated Access file whose page row a second connection holds."""

    PAGES = (("P", 42, 30, 1, 48), ("Q", 42, 30, 1, 48))

    @contextmanager
    def held(self, sheet, uid, hold=_HOLD_PAGE):
        other = support.access._connect_mdb(sheet.path)
        try:
            other.autocommit = False
            other.cursor().execute(hold, int(uid))
            yield
        finally:
            other.rollback()
            other.close()

    def coordinator(self, sheet):
        coordinator, told, cleared = _menu(sheet), [], []
        uid = str(next(iter(sheet.data.get_all_pages())).uid)
        coordinator._is_cleaning_up = False
        coordinator._status_panel = SimpleNamespace(
            show_unsaved_change_notice=told.append
        )
        coordinator.ui_state_manager = SimpleNamespace(
            active_page_uid=uid, get_selected_bid_ref=lambda: sheet.ref
        )
        coordinator._deferred_persistence = create_autospec(
            DeferredPersistenceManager, instance=True
        )
        coordinator._save_current_page_view_state = lambda **_options: None
        coordinator._update_settings_bar = lambda _uid: None
        coordinator._stage_selection_after_page_delete = lambda _uid: True
        coordinator._clear_staged_takeoff_restore = lambda: cleared.append(True)
        return coordinator, told, cleared

    @support.in_access_child
    def test_no_page_change_is_lost_without_a_word(self):
        with self._app(pages=self.PAGES) as sheet:
            coordinator, told, cleared = self.coordinator(sheet)
            uid, other_uid = (str(page.uid) for page in sheet.data.get_all_pages())
            service = sheet.service

            def overlay(path):
                coordinator._save_page_overlay_image(sheet.path, uid, path)

            told_changes = (
                coordinator.rotate_image_right,
                coordinator.flip_image_vertical,
                lambda: overlay("o.png"),
                lambda: overlay(""),
                lambda: coordinator._on_page_scale_changed(sheet.path, uid, 1.0, 24.0),
            )
            dialog_saves = (
                lambda: service.save_page_scale(sheet.path, uid, 1.0, 24.0),
                lambda: service.save_page_scales(
                    sheet.path, [other_uid, uid], 1.0, 24.0
                ),
                lambda: service.save_page_name(sheet.path, uid, "New"),
                lambda: service.save_page_image_adjustments(
                    sheet.path, [uid], 90, False, False, False, False
                ),
            )
            overlay("first.png")
            before = {
                str(page.uid): vars(page).copy() for page in sheet.data.get_all_pages()
            }
            with (
                patch(f"{_COORDINATOR}.show_warning") as warned,
                patch(f"{_COORDINATOR}.show_error") as failed,
                self.held(sheet, uid),
            ):
                for index, change in enumerate(told_changes):
                    with self.subTest(change=index):
                        told.clear()
                        change()
                        self.assertEqual(told, [_NOT_COMPLETED])
                for index, save in enumerate(dialog_saves):
                    with self.subTest(dialog=index):
                        self.assertFalse(save())
                coordinator._execute_page_delete(sheet.ref, uid, False)
                warned.assert_not_called()
                self.assertEqual(
                    [call.args[1] for call in failed.call_args_list], ["Delete Page"]
                )
                self.assertEqual(cleared, [True])
            self.assertTrue(service.reload_and_notify(sheet.path))
            stored = {
                str(page.uid): vars(page).copy() for page in sheet.data.get_all_pages()
            }
            self.assertEqual(stored, before)
            told.clear()
            coordinator.rotate_image_right()
            self.assertEqual(told, [])
            self.assertEqual(sheet.data.get_page(uid).rotation, 90)

    @support.in_access_child
    def test_no_layer_change_is_lost_without_a_word(self):
        with self._app(pages=self.PAGES) as sheet:
            coordinator, told, _cleared = self.coordinator(sheet)
            coordinator._sidebar = SimpleNamespace(
                bid_layers_sidebar=SimpleNamespace(
                    get_neighbor_uid=lambda _step: second,
                    uid_after_removal=lambda _uids: None,
                    set_pending_selection=lambda _uid: None,
                ),
                load_bid_layers_sidebar=lambda: None,
            )
            for name in ("Walls", "Doors"):
                coordinator._on_layer_added(name, 0)
            layers = {
                layer.name: str(layer.uid)
                for layer in sheet.data.get_bid_layer_snapshot()
            }
            first, second = layers["Walls"], layers["Doors"]
            with self.held(sheet, first, _HOLD_LAYER):
                for name, change in (
                    ("move", lambda: coordinator._on_layer_moved(first, 1)),
                    ("rename", lambda: coordinator._on_layer_renamed(first, "New")),
                    ("delete", lambda: coordinator._on_layer_deleted(first)),
                    (
                        "delete two",
                        lambda: coordinator._on_layers_deleted([first, second]),
                    ),
                ):
                    with (
                        self.subTest(change=name),
                        patch(f"{_COORDINATOR}.show_warning") as warned,
                        patch(f"{_COORDINATOR}.show_error") as failed,
                    ):
                        told.clear()
                        change()
                        self.assertEqual(
                            len(told) + warned.call_count + failed.call_count, 1
                        )
            self.assertTrue(sheet.service.reload_and_notify(sheet.path))
            self.assertEqual(
                {
                    layer.name: str(layer.uid)
                    for layer in sheet.data.get_bid_layer_snapshot()
                },
                layers,
            )
