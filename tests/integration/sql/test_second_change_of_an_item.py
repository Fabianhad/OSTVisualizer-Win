"""The person changes an item of a shared bid again right after, or during, the
own save (owner answers 368 (a) and 380 (a)).

Client A runs the real coordinator, reconciliation, ProjectWriteService,
condition handler and status notices; client B commits to the shared model
database. The SQL writer behind A is a stand-in with the version and lock check
of the real one. No server is used.
"""

from __future__ import annotations

import os
import types
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtWidgets

from ost_visualizer.application.dtos.collaboration_dtos import (
    ConcurrencyToken,
    DatabaseMutationResult,
    ResourceRef,
    SynchronizationState,
)
from ost_visualizer.application.dtos.update_condition_dto import (
    UpdateConditionResultDto,
)
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.presentation.handlers.condition_action_handler import (
    ConditionActionHandler,
)
from ost_visualizer.presentation.texts import (
    UI_EVENT_COORDINATOR_LABEL_A_CONDITION,
    UI_EVENT_COORDINATOR_LABEL_A_CONDITION_FOLDER,
    UI_EVENT_COORDINATOR_LABEL_A_TAKEOFF,
    UI_EVENT_COORDINATOR_MESSAGE_YOUR_CHANGE_TO_WAS_NOT_APPLIED as NOT_APPLIED,
)
from ost_visualizer.presentation.utils import messagebox
from tests.integration.sql.test_damaged_row_refresh import (
    _NO_PAGE,
    _resource,
    _StartedRefresh,
)
from tests.integration.sql.test_stale_write_catch_up import _Ui
from tests.integration.sql.test_waiting_change_journal import (
    _Editor,
    _PlacingEditorsBase,
)

_COMMITTED = ["committed"]
_CONFLICT = ["conflict"]
_THEIRS = "Theirs"
_ROW_UPDATES = {
    "condition_folder": {"name": "UPDATE BidConditionFolders SET Name=? WHERE UID=?"},
    "condition": {
        "name": "UPDATE BidConditions SET Name=? WHERE UID=?",
        "folder_uid": "UPDATE BidConditions SET BidConditionFolderUID=? WHERE UID=?",
        "layer_uid": "UPDATE BidConditions SET BidLayerUID=? WHERE UID=?",
        "cdn_type_uid": "UPDATE BidConditions SET CdnTypeUID=? WHERE UID=?",
    },
    "takeoff": {},
}
_CONDITION = ("condition", "80")
_FOLDER = ("condition_folder", "80")
_CONDITION_NOTICE = NOT_APPLIED.format(item=UI_EVENT_COORDINATOR_LABEL_A_CONDITION)
_TAKEOFF_NOTICE = NOT_APPLIED.format(item=UI_EVENT_COORDINATOR_LABEL_A_TAKEOFF)
_FOLDER_NOTICE = NOT_APPLIED.format(item=UI_EVENT_COORDINATOR_LABEL_A_CONDITION_FOLDER)


def _answers(operation) -> list[str]:
    return [result.outcome_status.value for result in operation.results]


class _Person(_Editor):
    """The person at client A: the real write service and condition handler."""

    def __init__(self, refresh, ui) -> None:
        super().__init__(refresh.model, refresh.a)
        self.refresh = refresh
        self.sent = []
        self.before_write = []
        self.service._update_condition = types.SimpleNamespace(execute=self._update)
        self.service._rename_condition_folder = types.SimpleNamespace(
            execute=self._rename_folder
        )
        write = self.writer.execute

        def execute(request, operation):
            if self.before_write:
                step = self.before_write.pop(0)
                answer = step() if step is not None else None
                if answer is not None:
                    return DatabaseMutationResult(
                        operation_id=request.operation_id,
                        outcome_status=answer,
                        commit_attempted=True,
                    )
            return write(request, operation)

        self.writer.execute = execute
        ref = BidRef(self.client.database_id, "8")
        sidebar = types.SimpleNamespace(
            set_pending_condition_selection=lambda _uid: None,
            complete_cut_paste=lambda _uids, _revision: None,
            window=lambda: None,
        )
        self.handler = ConditionActionHandler(
            coordinator=types.SimpleNamespace(
                ui_access_manager=types.SimpleNamespace(is_allowed=lambda _f: True),
                conditions_sidebar=sidebar,
                flush_deferred_for_file=lambda _path: True,
                highlight_sidebar=lambda _uids: None,
                refresh_conditions_ui=lambda: None,
                present_queued_mutation_error=ui.present_queued_mutation_error,
            ),
            project_write_service=self.service,
            project_read_service=None,
            project_data=refresh.data,
            ui_state_manager=types.SimpleNamespace(get_selected_bid_ref=lambda: ref),
            workspace_state_model=None,
        )

    def queue_request(self, request, operation, callback, **options):
        sent = types.SimpleNamespace(operation_id=request.operation_id, results=[])
        self.sent.append(sent)

        def answer(result):
            sent.results.append(result)
            callback(result)

        return super().queue_request(request, operation, answer, **options)

    def save_rows(self, item, values) -> None:
        kind, uid = item
        connection = self.refresh.db.connection
        for field in values.keys() & _ROW_UPDATES[kind].keys():
            connection.execute(_ROW_UPDATES[kind][field], (values[field], uid))
        connection.commit()

    def _update(self, _database_id, _bid_uid, uid, updates):
        self.writer.write(uid, updates.get_changes())
        self.save_rows(("condition", uid), updates.get_changes())
        return UpdateConditionResultDto(success=True)

    def _rename_folder(self, _database_id, uid, name) -> bool:
        self.writer.write(uid, {"name": name})
        self.save_rows(("condition_folder", uid), {"name": name})
        return True


class _SecondChangeBase(_StartedRefresh):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.boxes = []
        report = patch.object(
            messagebox,
            "_report",
            side_effect=lambda *args, **_options: self.boxes.append(args),
        )
        report.start()
        self.addCleanup(report.stop)

    def begin(self, *, damaged=False):
        self.refresh = self.start(self.journal())
        self.a = self.refresh.a
        self.database = self.refresh.model.database
        for uid, name in (("81", "Second"), ("82", "Third")):
            self.refresh.db.insert(
                "BidConditionFolders", UID=int(uid), BidUID=8, Name=name
            )
            self.refresh.db.insert("BidLayers", UID=int(uid), BidUID=8, Name=name)
            self.refresh.db.insert("CdnTypes", UID=int(uid), Name=name)
        self.refresh.db.insert(
            "BidConditions", UID=81, BidUID=8, Name="Beam", Type=1, BidLayerUID=80
        )
        for uid in ("80", "81", "82"):
            self.database.seed("condition_folder", {"name": "f"}, uid=uid, bid=8)
        self.database.seed("condition", {"name": "Beam"}, uid="81", bid=8)
        self.a.tokens.load_bid(self.a.database_id, "8")
        self.ui = _Ui(self, self.a)
        self.person = _Person(self.refresh, self.ui.ui)
        if damaged:
            self.refresh.b_edits("takeoff", "80", (_NO_PAGE[1],))
            self.refresh.rounds()
            self.assertEqual(len(self.refresh.notices), 1)

    def stored(self, item, field="name"):
        return self.database.rows[item].get(field)

    def colleague(self, item, *, seen=True, **values) -> None:
        """B saves; with `seen=False` A's app gets no chance to notice."""
        operation = self.refresh.b.submit(
            "theirs",
            [_resource(*item)],
            [("update", item, values, None)],
            data_writer=lambda: self.person.save_rows(item, values),
        )
        for _round in range(6):
            self.refresh.model.round(skip=() if seen else (self.a,))
        self.assertEqual(_answers(operation), _COMMITTED)

    def saved_but_unanswered(self) -> None:
        """A's worker saves one change; its answer still waits for the UI."""
        saved = len(self.database.markers)
        with patch.object(self.a, "pump", lambda: 0):
            self.a.step()
        self.assertEqual(len(self.database.markers), saved + 1)

    def deliver_the_answer_of(self, operation) -> None:
        waiting = self.a.dispatcher._queue
        while not operation.results:
            callback, payload = waiting.get_nowait()
            callback(payload)

    def drop(self) -> None:
        self.a.store.arm("heartbeat", OSError(10054, "reset"))
        self.refresh.rounds(30)
        self.assertEqual(self.a.state(), SynchronizationState.HEALTHY)

    def go_offline(self) -> None:
        self.a.store.arm("poll_changes", OSError(10054, "reset"))
        self.a.store.go_offline(300)
        for _round in range(3):
            self.refresh.model.round(skip=(self.refresh.b,))
        self.assertEqual(self.a.state(), SynchronizationState.DISCONNECTED)

    def back_online(self) -> None:
        self.a.store.go_offline(0)
        self.refresh.rounds(20)
        self.assertEqual(self.a.state(), SynchronizationState.HEALTHY)

    def assert_each_change_was_sent_once(self) -> None:
        for operation in self.person.sent:
            self.assertLessEqual(
                self.database.commit_attempts.get(operation.operation_id, 0), 1
            )
        self.assertFalse(self.a.pending.for_database(self.a.database_id))
        self.assertEqual(self.a.journal.list_all(), ())


class SecondChangeInADamagedBidTests(_SecondChangeBase):
    """Owner answer 368 (a): after the own save the new version of exactly the
    saved items is taken over, so the next change of the same item is saved."""

    def move(self, uid, x) -> list[str]:
        operation = self.person.move(uid, x)
        self.refresh.rounds(8)
        return _answers(operation)

    def x(self, uid):
        return self.stored(("takeoff", uid), "position")[0]

    def test_every_change_undo_and_redo_of_the_own_item_is_saved(self):
        for damaged in (False, True):
            for reconnect in (False, True):
                with self.subTest(damaged=damaged, reconnect=reconnect):
                    self.begin(damaged=damaged)
                    for x in (7.0, 8.0, 7.0, 8.0, 9.0):
                        self.assertEqual(self.move("81", x), _COMMITTED)
                        self.assertEqual(self.x("81"), x)
                        if reconnect:
                            self.drop()
                    self.assertEqual(self.ui.notices, [])

    def test_the_next_change_is_saved_after_a_save_whose_answer_was_lost(self):
        for damaged in ("never", "before", "in the drop"):
            with self.subTest(damaged=damaged):
                self.begin(damaged=damaged == "before")
                self.person.writer.lost_replies = 1
                self.a.store.go_offline(5)
                first = self.person.move("81", 7.0)
                self.a.step()
                if damaged == "in the drop":
                    self.refresh.b_edits("takeoff", "80", (_NO_PAGE[1],))
                self.refresh.rounds(30)
                self.assertEqual(len(self.refresh.notices), int(damaged != "never"))
                self.assertEqual(
                    _answers(first), ["commit_status_unknown", "committed"]
                )
                for x in (8.0, 7.0, 8.0):
                    self.assertEqual(self.move("81", x), _COMMITTED)
                    self.assertEqual(self.x("81"), x)
                self.assertEqual(self.ui.notices, [])
                self.assert_each_change_was_sent_once()

    def test_the_next_change_is_saved_when_the_own_saves_could_not_be_shown(self):
        self.begin(damaged=True)
        with patch.object(
            type(self.a.reconciliation), "apply", side_effect=RuntimeError("shown")
        ):
            operations = [self.person.move("81", x) for x in (7.0, 8.0)]
            self.a.step()
            self.a.step()
            self.a.pump()
        self.refresh.rounds(30)
        self.assertEqual([_answers(o)[-1] for o in operations], _COMMITTED * 2)
        self.assertEqual(self.move("81", 9.0), _COMMITTED)

    def test_an_own_save_that_cannot_be_read_back_does_not_end_the_connection(self):
        self.begin(damaged=True)
        self.person.writer.lost_replies = 1
        self.person.move("81", 7.0)
        with patch.object(self.a.store, "hydrate_operation", side_effect=ValueError):
            self.refresh.rounds(30)
        self.assertEqual(self.a.state(), SynchronizationState.HEALTHY)
        self.assertEqual(self.move("81", 8.0), _CONFLICT)
        self.assertEqual(self.x("81"), 7.0)
        self.assertIn(_TAKEOFF_NOTICE, self.ui.notices)

    def test_a_change_of_a_colleague_after_the_own_save_is_not_replaced(self):
        for case in ("connected", "reconnected", "answer lost"):
            with self.subTest(case=case):
                self.begin(damaged=True)
                if case == "answer lost":
                    self.person.writer.lost_replies = 1
                    self.a.store.go_offline(5)
                self.person.move("81", 7.0)
                self.refresh.rounds(1 if case == "answer lost" else 8)
                self.colleague(("takeoff", "81"), position=[50.0], seen=False)
                if case == "reconnected":
                    self.drop()
                self.refresh.rounds(30)
                for tries in (1, 2):
                    self.assertEqual(self.move("81", 8.0), _CONFLICT)
                    self.assertEqual(self.x("81"), 50.0)
                    self.assertEqual(self.ui.notices.count(_TAKEOFF_NOTICE), tries)
                    self.ui.panel._lock_refusal_notice_timer.timeout.emit()

    def test_a_dropped_waiting_change_does_not_open_the_way_for_the_next_one(self):
        self.begin(damaged=True)
        self.assertEqual(self.move("81", 7.0), _COMMITTED)
        self.go_offline()
        waiting = self.person.move("81", 8.0)
        self.colleague(("takeoff", "81"), position=[50.0], seen=False)
        self.back_online()
        self.assertEqual(_answers(waiting), _CONFLICT)
        self.assertEqual(self.move("81", 9.0), _CONFLICT)
        self.assertEqual(self.x("81"), 50.0)

    def test_a_reconnect_reads_the_items_of_the_other_bids_again(self):
        self.begin(damaged=True)
        tokens, database_id = self.a.tokens, self.a.database_id
        other = _resource("condition", "90")
        old, new = ConcurrencyToken(b"\1" * 8), ConcurrencyToken(b"\2" * 8)
        read = tokens._reader.read_bid_versions
        for version in (old, new):
            with patch.object(
                tokens._reader,
                "read_bid_versions",
                lambda owner, bid, version=version: (
                    {other: version} if bid == "9" else read(owner, bid)
                ),
            ):
                if version == old:
                    tokens.load_bid(database_id, "9")
                self.drop()
            self.assertEqual(tokens.versions(database_id)[other], version)

    def test_only_the_version_of_the_saved_item_is_taken_over(self):
        for answer_lost in (False, True):
            with self.subTest(answer_lost=answer_lost):
                self.begin(damaged=True)
                self.colleague(("takeoff", "80"), position=[50.0])
                self.person.writer.lost_replies = int(answer_lost)
                self.person.move("81", 7.0)
                self.refresh.rounds(30)
                self.assertEqual(self.move("80", 3.0), _CONFLICT)
                self.assertEqual(self.x("80"), 50.0)
                self.assertEqual(self.move("81", 8.0), _COMMITTED)

    def test_a_page_is_not_deleted_with_a_note_of_a_colleague_nobody_showed(self):
        self.begin(damaged=True)
        for name in _PlacingEditorsBase.LISTS:
            self.database.seed(name, {}, uid="8", bid=8)
        self.database.seed("annotation", {"page": "80"}, uid="text/81", bid=8)
        self.a.tokens.load_bid(self.a.database_id, "8")
        self.model, person = self.refresh.model, self.person
        _PlacingEditorsBase.prepare(self, person)
        notes = ("annotations_collection", "8")

        def delete(_database_id, items):
            person.writer.steps.extend(
                ("delete", ("annotation", f"{kind}/{uid}"), None) for uid, kind in items
            )
            person.writer.steps.append(("update", notes, {}, None))
            return True

        person.service._delete_annotations = types.SimpleNamespace(execute=delete)
        added = self.refresh.b.submit(
            "theirs",
            [ResourceRef(*notes, 8)],
            [("create", "annotation", {"page": "80"}), ("update", notes, {}, None)],
        )
        self.refresh.rounds(8)
        self.assertEqual(_answers(added), _COMMITTED)
        person.writer.lost_replies = 1
        own = person._queue(
            lambda database_id, bid_uid, callback: (
                person.service.queue_plan_items_delete(
                    database_id, bid_uid, [], [("81", "text")], callback
                )
            )
        )
        self.refresh.rounds(30)
        self.assertEqual(_answers(own)[-1:], _COMMITTED)
        deletion = person._queue(
            lambda database_id, bid_uid, callback: person.service.queue_pages_delete(
                database_id, bid_uid, ["80"], callback
            )
        )
        self.refresh.rounds(15)
        self.assertEqual(_answers(deletion), _CONFLICT)
        self.assertIn("80", self.database.live("page"))


class ListsOfTheOwnSaveTests(_SecondChangeBase):
    LISTS = ("takeoffs_collection", "annotations_collection", "layers_collection")

    def begin_with_lists(self, *, damaged=True):
        self.begin(damaged=damaged)
        for name in self.LISTS:
            self.database.seed(name, {}, uid="8", bid=8)
        self.database.seed("layer", {}, uid="81", bid=8)
        self.a.tokens.load_bid(self.a.database_id, "8")
        self.model, person = self.refresh.model, self.person
        _PlacingEditorsBase.prepare(self, person)
        service, steps = person.service, person.writer

        def delete(_database_id, uids, **_options):
            steps.steps.extend(("delete", ("takeoff", uid), None) for uid in uids)
            steps.steps.extend(("update", (n, "8"), {}, None) for n in self.LISTS[:2])
            return True

        def swap(_database_id, *uids, **_options):
            steps.steps.extend(("update", ("layer", uid), {}, None) for uid in uids)
            steps.steps.append(("update", ("layers_collection", "8"), {}, None))
            return True

        service._delete_takeoffs.execute = delete
        service._swap_layer_sequence = types.SimpleNamespace(execute=swap)

    def delete_takeoff(self, uid):
        return self.person._queue(
            self.person.service.queue_plan_items_delete, [uid], []
        )

    def swap_layers(self, _uid):
        return self.person._queue(self.person.service.queue_layer_reorder, "80", "81")

    def test_the_next_change_of_the_same_list_is_saved_unless_a_colleague_changed_it(
        self,
    ):
        for change, name in (
            (self.delete_takeoff, "takeoffs_collection"),
            (self.swap_layers, "layers_collection"),
        ):
            for answer_lost in (True, False):
                for colleague in (False, True):
                    with self.subTest(name, lost=answer_lost, colleague=colleague):
                        self.begin_with_lists()
                        self.person.writer.lost_replies = int(answer_lost)
                        first = change("81")
                        self.refresh.rounds(30)
                        self.assertEqual(_answers(first)[-1:], _COMMITTED)
                        if colleague:
                            theirs = self.refresh.b.submit(
                                "theirs",
                                [ResourceRef(name, "8", 8)],
                                [("update", (name, "8"), {}, None)],
                            )
                            self.refresh.rounds(8)
                            self.assertEqual(_answers(theirs), _COMMITTED)
                        second = change("80")
                        self.refresh.rounds(15)
                        self.assertEqual(
                            _answers(second), _CONFLICT if colleague else _COMMITTED
                        )
                        self.assertEqual(bool(self.ui.notices), colleague)

    def test_a_page_is_not_deleted_with_a_wall_of_a_colleague_nobody_showed(self):
        self.begin_with_lists(damaged=False)
        walls = ("takeoffs_collection", "8")
        theirs = self.refresh.b.submit(
            "theirs",
            [ResourceRef(*walls, 8)],
            [("create", "takeoff", {"page": "80"}), ("update", walls, {}, None)],
            data_writer=lambda: self.refresh.execute(_NO_PAGE[1]),
        )
        for _round in range(6):
            self.model.round(skip=(self.a,))
        self.assertEqual(_answers(theirs), _COMMITTED)
        self.person.writer.lost_replies = 1
        self.a.store.go_offline(5)
        own = _PlacingEditorsBase.place(self, self.person, "80")
        self.refresh.rounds(30)
        self.assertEqual(_answers(own)[-1:], _COMMITTED)
        deletion = self.person._queue(self.person.service.queue_pages_delete, ["80"])
        self.refresh.rounds(15)
        self.assertEqual(_answers(deletion), _CONFLICT)
        self.assertIn("80", self.database.live("page"))


if __name__ == "__main__":
    unittest.main()
