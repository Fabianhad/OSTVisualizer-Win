import contextlib
import os
import shutil
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from ost_visualizer.domain.entities.database_descriptor import DatabaseDescriptor
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.infrastructure.mdb.connection_manager import MdbConnectionManager
from ost_visualizer.infrastructure.mdb.mdb_writer import MdbWriter
from ost_visualizer.presentation.components.progress_dialog import ProgressDialog
from ost_visualizer.presentation.config import TAB_INDEX_PROJECTS, TAB_INDEX_TAKEOFF
from ost_visualizer.presentation.handlers import project_write_handler
from tests.helpers.mdb.schema_support import _connect_mdb
from tests.integration.persistence import test_driver_refusals

_NOT_SAVED = (
    "Your change was not saved, because the project or bid it belongs to was renamed, "
    "deleted or replaced elsewhere."
)
_REPLACED = f"{_NOT_SAVED} Check the list before you continue."


class ReplacedProjectOrBidTests(unittest.TestCase):
    """Another program gives the number of a deleted entry to a new entry."""

    window = test_driver_refusals.DriverRefusalTests.window
    setUp = test_driver_refusals.DriverRefusalTests.setUp
    pump = test_driver_refusals.DriverRefusalTests.pump
    open_two_bids = test_driver_refusals.DriverRefusalTests.open_two_bids
    start = test_driver_refusals.DriverRefusalTests.start
    select = test_driver_refusals.DriverRefusalTests.select
    told_in = test_driver_refusals.DriverRefusalTests.told_in

    @contextlib.contextmanager
    def opened(self):
        def run_worker(dialog):
            dialog._start()
            self.assertIs(dialog._thread.wait(60_000), True)
            self.pump(5)

        self.open_two_bids()
        self.path = str(self.db_path)
        with (
            self.window(self.a_uid) as (win, controller),
            mock.patch.object(ProgressDialog, "exec", run_worker),
            mock.patch.object(project_write_handler, "confirm", return_value=True),
        ):
            self.ui = self.start(win)
            self.select(self.ui, "A")
            win.tab_widget.setCurrentIndex(TAB_INDEX_PROJECTS)
            self.win, self.controller, self.told = win, controller, []
            self.reload_use_case = controller.container.get("reload_database_use_case")
            self.handler = win.handlers.delete
            self.write = self.ui._project_write_service
            with self.told_in(self.told):
                yield

    def project(self, name):
        return str(self.write.create_project(self.path, name))

    def bid(self, project=None):
        copy = BidRef(self.path, self.write.duplicate_bid(self.path, self.b_uid))
        if project is not None:
            self.assertTrue(self.handler.move_bids([copy], project))
        return copy

    def elsewhere(self, command, *arguments):
        connections = MdbConnectionManager()
        try:
            return getattr(MdbWriter(connections), command)(self.path, *arguments)
        finally:
            connections.close()

    def in_sql(self, sql, *values, path=None):
        with contextlib.closing(_connect_mdb(path or self.path)) as connection:
            connection.cursor().execute(sql, *values)
            connection.commit()

    def reload_as_the_user_does(self):
        self.assertTrue(self.reload_use_case.execute(self.path))
        self.write.notify_database_refreshed(self.path)
        self.pump(5)

    def replace_project(self, uid, name="East"):
        self.assertTrue(self.elsewhere("delete_projects", [uid]))
        self.assertEqual(str(self.elsewhere("create_project", name)), uid)

    def replace_bid(self, bid, name="New bid"):
        self.assertTrue(self.elsewhere("delete_bids", [bid.bid_uid]))
        new = self.elsewhere("duplicate_bid", self.b_uid, None)
        self.assertEqual(str(new), bid.bid_uid)
        self.in_sql(
            "UPDATE [Bids] SET [JobName] = ? WHERE [UID] = ?", name, int(bid.bid_uid)
        )

    def in_the_file(self):
        with contextlib.closing(_connect_mdb(self.path)) as connection:
            cursor = connection.cursor()
            return [
                sorted(tuple(row) for row in cursor.execute(sql).fetchall())
                for sql in (
                    "SELECT [UID], [Name] FROM [BidProjects]",
                    "SELECT [UID], [JobName], [BidProjectUID] FROM [Bids]",
                )
            ]

    def in_the_list(self):
        view = self.win.project_view
        found = [set(), set()]

        def add(item):
            kind, uid, _path = view._get_item_info(item)
            if kind == "project":
                found[0].add((int(uid), item.text(0)))
            elif kind == "bid":
                name = self.ui.project_data.get_hierarchy().find_bid_info(
                    BidRef(self.path, uid)
                )
                found[1].add((int(uid), name.name))

        view._walk_items(add)
        return [sorted(entries) for entries in found]

    def assert_list_shows_the_file(self):
        projects, bids = self.in_the_file()
        self.assertEqual(self.in_the_list(), [projects, [row[:2] for row in bids]])

    def assert_told_and_unchanged(self, act, *arguments, text=_REPLACED):
        self.told.clear()
        before = self.in_the_file()
        act(*arguments)
        self.pump(5)
        self.assertEqual(self.in_the_file(), before)
        self.assertEqual(self.told, [text])
        self.assert_list_shows_the_file()

    def assert_saved(self, act, *arguments):
        self.told.clear()
        before = self.in_the_file()
        act(*arguments)
        self.pump(5)
        self.assertEqual(self.told, [])
        self.assertNotEqual(self.in_the_file(), before)
        self.assert_list_shows_the_file()

    def test_a_command_never_changes_the_project_that_took_the_number(self):
        if self.skip_body:
            return
        with self.opened():
            commands = {
                "rename": lambda uid: self.handler.rename_project(
                    uid, "North 2", self.path
                ),
                "delete": lambda uid: self.handler._delete_projects([uid], self.path),
                "move a bid into it": lambda uid: self.handler.move_bids(
                    [self.refs["B"]], uid
                ),
            }
            for name, command in commands.items():
                with self.subTest(command=name):
                    north = self.project("North")
                    self.replace_project(north)
                    self.assert_told_and_unchanged(command, north)
                    self.assert_saved(command, north)
                    self.elsewhere("delete_projects", [north])
                    self.in_sql("UPDATE [Bids] SET [BidProjectUID] = NULL")
                    self.assertTrue(self.write.reload_and_notify(self.path))

    def test_a_command_never_changes_the_bid_that_took_the_number(self):
        if self.skip_body:
            return
        with self.opened():
            home = self.project("Home")
            commands = {
                "move": lambda bid: self.handler.move_bids([bid], home),
                "delete for good": lambda bid: self.handler.delete_bids([bid]),
                "copy": lambda bid: self.handler.paste_bids([bid], home),
            }
            for name, command in commands.items():
                with self.subTest(command=name):
                    bid = self.bid()
                    if name == "delete for good":
                        self.handler.delete_bids([bid])
                        self.pump(5)
                    self.replace_bid(bid)
                    self.assert_told_and_unchanged(command, bid)

    def test_the_other_bid_commands_never_change_the_bid_that_took_the_number(self):
        if self.skip_body:
            return
        with self.opened():
            home = self.project("Home")
            commands = {
                "duplicate": self.handler.duplicate_bid,
                "move to deleted bids": lambda bid: self.handler.delete_bids([bid]),
                "cut and paste": lambda bid: self.handler.paste_bids(
                    [bid], None, is_cut=True
                ),
                "restore": lambda bid: self.handler.restore_bids([bid]),
            }
            for name, command in commands.items():
                with self.subTest(command=name):
                    bid = self.bid(home)
                    if name == "restore":
                        self.handler.delete_bids([bid])
                        self.pump(5)
                    self.replace_bid(bid)
                    self.assert_told_and_unchanged(command, bid)

    def test_a_paste_into_a_replaced_project_copies_nothing(self):
        if self.skip_body:
            return
        with self.opened():
            home = self.project("Home")
            self.replace_project(home)
            self.assert_told_and_unchanged(
                lambda: self.handler.paste_bids([self.refs["B"]], home)
            )

    def test_a_paste_that_meets_a_replaced_bid_keeps_and_tells_the_stored_copies(self):
        if self.skip_body:
            return
        with self.opened():
            home, bid = self.project("Home"), self.bid()
            self.replace_bid(bid)
            self.told.clear()
            self.handler.paste_bids([self.refs["B"], bid], home)
            self.pump(5)
            self.assertEqual(
                self.told,
                [
                    (
                        "Bids pasted: 1 of 2. The paste did not finish. Paste only the "
                        f"missing bids again.\n\n{_NOT_SAVED}"
                    )
                ],
            )
            projects = [row[2] for row in self.in_the_file()[1]]
            self.assertEqual(projects.count(int(home)), 1)
            self.assert_list_shows_the_file()

    def test_a_paste_never_copies_its_own_copy_in_place_of_a_deleted_bid(self):
        if self.skip_body:
            return
        with self.opened():
            home, bid = self.project("Home"), self.bid()
            self.elsewhere("delete_bids", [bid.bid_uid])
            before = len(self.in_the_file()[1])
            self.told.clear()
            self.handler.paste_bids([self.refs["B"], bid], home)
            self.pump(5)
            self.assertEqual(len(self.in_the_file()[1]), before + 1)
            self.assertEqual(len(self.told), 1)
            self.assertIn("Bids pasted: 1 of 2.", self.told[0])
            self.assertIn(_NOT_SAVED, self.told[0])

    def test_a_copied_bid_leaves_the_clipboard_when_the_list_shows_another_bid(self):
        if self.skip_body:
            return
        with self.opened():
            clipboard, view = self.win._bid_clipboard, self.win.project_view
            renamed, newest = self.bid(), self.bid()
            self.win._copy_project_bids([renamed, newest])
            self.assertEqual(clipboard.bid_refs, [renamed, newest])
            self.replace_bid(newest)
            self.in_sql(
                "UPDATE [Bids] SET [JobName] = ? WHERE [UID] = ?",
                "Renamed",
                int(renamed.bid_uid),
            )
            self.reload_as_the_user_does()
            self.assertTrue(view.on_can_paste_bids(self.path, None))
            self.assertEqual(clipboard.bid_refs, [renamed])

    def test_a_refusal_before_any_own_save_shows_the_new_entry(self):
        if self.skip_body:
            return
        with self.opened():
            north = str(self.elsewhere("create_project", "North"))
            self.reload_as_the_user_does()
            self.assertIn((int(north), "North"), self.in_the_list()[0])
            self.replace_project(north)
            self.assert_told_and_unchanged(
                lambda: self.handler.rename_project(north, "North 2", self.path)
            )

    def bids_with_the_new_status(self):
        with contextlib.closing(_connect_mdb(self.path)) as connection:
            sql = "SELECT COUNT(*) FROM [Bids] WHERE [JobStatusUID] = 77"
            return connection.cursor().execute(sql).fetchone()[0]

    def let_a_setting_wait(self, bid):
        self.refs["N"] = bid
        self.win.tab_widget.setCurrentIndex(TAB_INDEX_TAKEOFF)
        self.select(self.ui, "N")
        self.ui.toggle_page_invert(True)

    def test_a_waiting_setting_that_reloads_the_list_does_not_let_a_command_pass(self):
        if self.skip_body:
            return
        with self.opened():
            home, other = self.project("Home"), self.project("Other")
            self.in_sql("INSERT INTO [JobStatuses] ([UID], [Name]) VALUES (77, 'Won')")
            commands = {
                "move": lambda bid: self.handler.move_bids([bid], other),
                "duplicate": self.handler.duplicate_bid,
                "move to deleted bids": lambda bid: self.handler.delete_bids([bid]),
                "paste": lambda bid: self.handler.paste_bids([bid], other),
                "job status": lambda bid: self.handler.update_bid_job_status(bid, "77"),
            }
            for name, command in commands.items():
                with self.subTest(command=name):
                    bid = self.bid(home)
                    self.let_a_setting_wait(bid)
                    self.replace_bid(bid)
                    before = self.in_the_file()
                    self.told.clear()
                    command(bid)
                    self.pump(5)
                    self.assertEqual(self.in_the_file(), before)
                    self.assertEqual(self.bids_with_the_new_status(), 0)
                    self.assertEqual(self.told, [_REPLACED])
                    self.assert_list_shows_the_file()

    def assert_command_counts_for_the_name_of_the_click(self, prepare, command):
        """The waiting setting of another replaced bid reads the list again first."""
        with self.opened():
            entry, replace = prepare()
            self.reload_as_the_user_does()
            flush = self.handler._flush_deferred_for_file

            def flush_after_the_list_was_read_again(file_path):
                replace()
                self.reload_as_the_user_does()
                self.assert_list_shows_the_file()
                return flush(file_path)

            self.told.clear()
            with mock.patch.object(
                self.handler,
                "_flush_deferred_for_file",
                flush_after_the_list_was_read_again,
            ):
                command(entry)
            self.pump(5)
            self.assertEqual(self.told, [_REPLACED])
            return self.in_the_file()

    def test_a_rename_counts_for_the_name_of_the_click(self):
        if self.skip_body:
            return

        def prepare():
            north = self.project("North")
            return north, lambda: self.replace_project(north)

        projects, _bids = self.assert_command_counts_for_the_name_of_the_click(
            prepare, lambda uid: self.handler.rename_project(uid, "Mine", self.path)
        )
        self.assertIn("East", [name for _uid, name in projects])

    def test_a_restore_counts_for_the_name_of_the_click(self):
        if self.skip_body:
            return

        def prepare():
            bid = self.bid(self.project("Home"))
            self.handler.delete_bids([bid])
            self.pump(5)

            def replace():
                self.replace_bid(bid)
                self.in_sql(
                    "UPDATE [Bids] SET [BidProjectUID] = 1 WHERE [UID] = ?",
                    int(bid.bid_uid),
                )

            return bid, replace

        _projects, bids = self.assert_command_counts_for_the_name_of_the_click(
            prepare, lambda bid: self.handler.restore_bids([bid])
        )
        self.assertIn(("New bid", 1), [row[1:] for row in bids])

    def test_the_names_of_the_click_are_released_after_an_error(self):
        if self.skip_body:
            return
        with self.opened():
            north = self.project("North")
            with (
                mock.patch.object(
                    self.write, "rename_project", side_effect=RuntimeError
                ),
                self.assertRaises(RuntimeError),
            ):
                self.handler.rename_project(north, "Mine", self.path)
            self.elsewhere("rename_project", north, "North 2")
            self.reload_as_the_user_does()
            self.assert_saved(
                lambda: self.handler.rename_project(north, "Mine", self.path)
            )

    def test_an_own_copy_that_takes_the_number_of_a_listed_bid_is_moved(self):
        if self.skip_body:
            return
        with self.opened():
            home, gone = self.project("Home"), self.bid()
            self.in_sql(
                "UPDATE [Bids] SET [JobName] = 'School' WHERE [UID] = ?",
                int(gone.bid_uid),
            )
            self.reload_as_the_user_does()
            self.elsewhere("delete_bids", [gone.bid_uid])
            self.assert_saved(lambda: self.handler.paste_bids([self.refs["B"]], home))
            projects = [row[2] for row in self.in_the_file()[1]]
            self.assertEqual(projects.count(int(home)), 1)

    def test_a_name_given_back_by_a_colleague_does_not_let_a_new_project_pass(self):
        if self.skip_body:
            return
        with self.opened():
            north = self.project("North")
            self.assertTrue(self.handler.rename_project(north, "South", self.path))
            self.elsewhere("rename_project", north, "North")
            self.reload_as_the_user_does()
            self.assertIn((int(north), "North"), self.in_the_list()[0])
            self.replace_project(north, "South")
            self.assert_told_and_unchanged(
                lambda: self.handler._delete_projects([north], self.path)
            )

    def own_name_of_a_failed_reload(self):
        north = self.project("North")
        with mock.patch.object(self.write, "_reload_database", return_value=False):
            self.handler.rename_project(north, "Mine", self.path)
        self.assertIn((int(north), "Mine"), self.in_the_file()[0])
        self.assertIn((int(north), "North"), self.in_the_list()[0])
        return north

    def test_an_own_name_counts_when_the_list_is_read_during_the_question(self):
        if self.skip_body:
            return
        with self.opened():
            north = self.own_name_of_a_failed_reload()

            def question(*_arguments):
                self.reload_as_the_user_does()
                return True

            with mock.patch.object(project_write_handler, "confirm", question):
                self.assert_saved(self.handler._delete_projects, [north], self.path)

    def test_an_own_name_counts_when_a_refused_setting_reads_the_list(self):
        if self.skip_body:
            return
        with self.opened():
            bid = self.bid(self.project("Home"))
            north = self.own_name_of_a_failed_reload()
            self.let_a_setting_wait(bid)
            self.replace_bid(bid)
            self.told.clear()
            self.handler.rename_project(north, "Mine 2", self.path)
            self.pump(5)
            self.assertIn((int(north), "Mine 2"), self.in_the_file()[0])
            self.assertEqual(self.told, [_REPLACED])
            self.assert_list_shows_the_file()

    def test_a_saved_page_view_keeps_the_own_names(self):
        if self.skip_body:
            return
        with self.opened():
            north = self.own_name_of_a_failed_reload()
            page = self.a_pages[0]
            self.assertTrue(
                self.write.save_bid_selected_page(self.path, self.a_uid, page)
            )
            self.assert_saved(self.handler.rename_project, north, "Mine 2", self.path)

    def test_a_later_refusal_is_told_after_one_that_the_waiting_setting_told(self):
        if self.skip_body:
            return
        with self.opened():
            bid = self.bid(self.project("Home"))
            north = self.project("North")
            self.let_a_setting_wait(bid)
            self.replace_bid(bid)
            self.assert_told_and_unchanged(self.handler.move_bids, [bid], north)
            self.replace_project(north)
            self.assert_told_and_unchanged(
                self.handler.rename_project, north, "Mine", self.path
            )

    def test_the_question_before_a_delete_counts_for_the_entry_it_was_asked_for(self):
        if self.skip_body:
            return
        with self.opened():
            service = self.win._visualization_service
            service._monitored_access_locator = self.path
            bid = self.bid(self.project("Home"))
            north = self.project("North")
            self.handler.delete_bids([bid])
            self.pump(5)
            for replace, command in (
                (
                    lambda: self.replace_project(north),
                    lambda: self.handler._delete_projects([north], self.path),
                ),
                (
                    lambda: self.replace_bid(bid),
                    lambda: self.handler.delete_bids([bid]),
                ),
            ):
                asked = []

                def question(*_arguments, replace=replace, asked=asked):
                    replace()
                    service._on_monitored_file_changed(
                        self.path, service._database_monitor_generation
                    )
                    self.pump(80)
                    self.assert_list_shows_the_file()
                    asked.append(self.in_the_file())
                    return True

                with (
                    self.subTest(),
                    mock.patch.object(project_write_handler, "confirm", question),
                ):
                    self.told.clear()
                    command()
                    self.pump(5)
                    self.assertEqual([self.in_the_file()], asked)
                    self.assertEqual(self.told, [_REPLACED])
                    self.assert_list_shows_the_file()

    def test_a_replaced_bid_of_a_second_file_is_told_with_what_was_stored(self):
        if self.skip_body:
            return
        moved = "Bids moved: 1 of 2. The other bids were not moved. "
        deleted = "Bids deleted: 1 of 2. The other bids were not deleted. "
        with self.opened():
            home, bid, gone = self.project("Home"), self.bid(), self.bid()
            self.assertTrue(self.handler.move_bids([bid], home))
            self.handler.delete_bids([gone])
            self.pump(5)
            second = str(self.home / "second.mdb")
            shutil.copyfile(self.path, second)
            registry = self.write._database_capability_service._registry
            registry.register(DatabaseDescriptor.for_access(second, database_id=second))
            load = self.controller.container.get("load_file_use_case")
            self.assertTrue(load.execute(second))
            self.write.notify_database_refreshed(self.path)
            self.pump(5)
            for number, (act, first, text) in enumerate(
                (
                    (lambda refs: self.handler.move_bids(refs, None), bid, moved),
                    (self.handler.delete_bids, bid, moved),
                    (self.handler.delete_bids, gone, deleted),
                )
            ):
                with self.subTest(number):
                    second_ref = BidRef(second, first.bid_uid)
                    self.in_sql(
                        "UPDATE [Bids] SET [JobName] = ? WHERE [UID] = ?",
                        f"New {number}",
                        int(first.bid_uid),
                        path=second,
                    )
                    self.told.clear()
                    before = self.in_the_file()
                    act([first, second_ref])
                    self.pump(5)
                    self.assertNotEqual(self.in_the_file(), before)
                    self.assertEqual(self.told, [text + _REPLACED])

    def test_an_entry_that_is_gone_is_told_too(self):
        if self.skip_body:
            return
        with self.opened():
            home, north = self.project("Home"), self.project("North")
            bid = self.bid()
            self.elsewhere("delete_projects", [north])
            self.assert_told_and_unchanged(
                lambda: self.handler.rename_project(north, "North 2", self.path)
            )
            self.elsewhere("delete_bids", [bid.bid_uid])
            self.assert_told_and_unchanged(lambda: self.handler.move_bids([bid], home))

    def test_a_new_copy_with_the_first_name_does_not_replace_a_renamed_copy(self):
        if self.skip_body:
            return
        with self.opened():
            home, copy = self.project("Home"), self.bid()
            self.in_sql(
                "UPDATE [Bids] SET [JobName] = ? WHERE [UID] = ?",
                "School",
                int(copy.bid_uid),
            )
            self.reload_as_the_user_does()
            self.assertIn((int(copy.bid_uid), "School"), self.in_the_list()[1])
            self.assertTrue(self.elsewhere("delete_bids", [copy.bid_uid]))
            again = self.elsewhere("duplicate_bid", self.b_uid, None)
            self.assertEqual(str(again), copy.bid_uid)
            self.assert_told_and_unchanged(lambda: self.handler.move_bids([copy], home))

    def test_changes_of_other_entries_and_own_renames_hold_nothing_back(self):
        if self.skip_body:
            return
        with self.opened():
            north, south, bid = self.project("North"), self.project("South"), self.bid()
            self.elsewhere("rename_project", south, "South 2")
            self.replace_bid(self.bid())
            self.assert_saved(
                lambda: self.handler.rename_project(north, "North 2", self.path)
            )
            with mock.patch.object(self.write, "_reload_database", return_value=False):
                self.assertTrue(
                    self.write.rename_project(self.path, north, "North 3").write_success
                )
            self.assert_saved(
                lambda: self.handler.rename_project(north, "North 4", self.path)
            )
            self.assert_saved(lambda: self.handler.move_bids([bid], north))


if __name__ == "__main__":
    unittest.main()
