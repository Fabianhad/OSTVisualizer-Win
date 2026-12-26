"""Editors open on the values the lock grant brought in (2026-12-18).

The real failure, two computers on the same bid: B renames a condition and
saves; A double-clicks it at once. A's lock grant reads the change feed
first, which replaces the bid's condition objects, and Edit Condition then
compared the objects it had captured before the request and opened nothing.

Each client is a real SqlCollaborationCoordinator over one fake database
(tests/helpers/sql/two_session_model.py); client A reads the server's row
versions, so its grant catches up as in the app. The handler is the real
ConditionActionHandler; only the dialog is a stand-in that records what it
was built on.
"""

import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtCore, QtWidgets

from ost_visualizer.application.dtos.collaboration_dtos import (
    CollaborationMutationType,
    MutationOutcomeStatus,
)
from ost_visualizer.application.events.app_events import AppEvents
from ost_visualizer.application.services import (
    sql_collaboration_coordinator as coordinator_module,
)
from ost_visualizer.domain.entities.condition import Condition
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.presentation.handlers.condition_action_handler import (
    ConditionActionHandler,
)
from ost_visualizer.presentation.texts import (
    LOCK_REFUSAL_MESSAGE_THE_NEWEST_CHANGES_HAD_NOT_ARRIVED,
)
from tests.helpers.sql.two_session_model import BID, TwoSessionModel, entity
from tests.helpers.workspace_state import make_workspace_state_model

_ROUNDS = 40
_HANDLER = "ost_visualizer.presentation.handlers.condition_action_handler."


class _ModelProjectData:
    """What the handler reads from ProjectDataModel, over A's local rows. A
    replaced row is a new Condition object, as after a projection."""

    def __init__(self, client) -> None:
        self._client = client
        self._objects: dict[tuple, tuple[dict, Condition]] = {}

    def get_bid_conditions(self):
        conditions = {}
        for (kind, uid), row in self._client.reconciliation.local.items():
            if kind != "condition":
                continue
            cached = self._objects.get((kind, uid))
            if cached is None or cached[0] is not row:
                cached = (row, Condition(uid=uid, name=row["name"], ref_no=int(uid)))
                self._objects[(kind, uid)] = cached
            conditions[uid] = cached[1]
        return conditions

    @staticmethod
    def is_current_bid_locked():
        return False

    @staticmethod
    def get_all_takeoffs():
        return []

    @staticmethod
    def get_current_bid():
        return SimpleNamespace(measure_base=0)

    @staticmethod
    def get_cdn_types():
        return {}

    @staticmethod
    def are_bid_layers_unread():
        return False

    @staticmethod
    def get_bid_layer_snapshot():
        return []

    @staticmethod
    def get_layer_uids_in_use():
        return set()

    @staticmethod
    def get_stored_layer_name(_layer_uid):
        return ""

    @staticmethod
    def get_bid(_bid_ref):
        return _BID_OWNER


_BID_OWNER = object()


class _Access:
    @staticmethod
    def is_allowed(_feature):
        return True

    @staticmethod
    def has_license():
        return True


class EditConditionAfterRemoteChangeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.model = TwoSessionModel()
        self.addCleanup(self._close)
        self.model.seed_bid(takeoffs=1)
        self.a = self.model.add_client(
            "A", user="alice", computer="PC-1", server_versions=True
        )
        self.b = self.model.add_client("B", user="bob", computer="PC-2")
        for client in (self.a, self.b):
            self.model.open(client)
        self.condition = self.model.database.live("condition")[0]
        self.built: list[str] = []
        self.opened: list[str] = []
        self.ended: list = []
        self.results: list = []

    def _close(self):
        self.assertEqual(self.model.close(), [])

    def _rename_on_b(self, name: str) -> None:
        resource = entity("condition", self.condition)
        operation = self.b.submit(
            "rename condition",
            (resource,),
            [("update", resource.lease_identity, {"name": name}, None)],
            mutation_type=CollaborationMutationType.PROJECT_WRITE,
        )
        for _ in range(_ROUNDS):
            self.model.round(skip=(self.a,))
            if operation.results:
                break
        self.assertEqual(
            operation.results[-1].outcome_status, MutationOutcomeStatus.COMMITTED
        )

    def _handler(self):
        a = self.a
        built = self.built
        opened = self.opened

        class Sidebar(QtCore.QObject):
            @staticmethod
            def window():
                return None

            def collect_ordered_condition_uids(self_inner):
                return [self.condition]

        class Dialog(QtWidgets.QDialog):
            condition_navigated = QtCore.Signal(str)

            def __init__(self, *args, condition=None, **kwargs):
                super().__init__()
                self.condition = condition
                built.append(condition.name)

        results = self.results

        def request_collaboration_edit(database_id, resources, callback, **kwargs):
            def recorded(result):
                results.append(result)
                callback(result)

            a.coordinator.request_local_edit(
                a.database_id,
                resources,
                recorded,
                dependency_resources=kwargs.get("dependency_resources", ()),
                operation_id=kwargs.get("operation_id", ""),
                owning_surface=kwargs.get("owning_surface", "desktop"),
            )

        def end_collaboration_edit(handle):
            self.ended.append(handle)
            a.coordinator.end_edit_lease(handle)

        sidebar = Sidebar()
        coordinator = SimpleNamespace(
            ui_access_manager=_Access(),
            conditions_sidebar=sidebar,
            main_window=SimpleNamespace(icon_provider=None),
            event_bus=a.events,
            placement=SimpleNamespace(is_active=False),
            _is_takeoff_2d_view_active=lambda: True,
            flush_deferred_for_file=lambda _file_path: True,
            request_collaboration_edit=request_collaboration_edit,
            end_collaboration_edit=end_collaboration_edit,
            highlight_sidebar=lambda *_args, **_kwargs: None,
            present_queued_mutation_error=lambda *_args, **_kwargs: None,
            show_status_notice=lambda *_args, **_kwargs: None,
        )
        bid_ref = BidRef(a.database_id, str(BID))
        handler = ConditionActionHandler(
            coordinator=coordinator,
            project_write_service=SimpleNamespace(
                uses_sql_collaboration_mutations=lambda _database_id: True
            ),
            project_read_service=None,
            project_data=_ModelProjectData(a),
            ui_state_manager=SimpleNamespace(get_selected_bid_ref=lambda: bid_ref),
            workspace_state_model=make_workspace_state_model(),
        )

        def exec_dialog(dialog, _event_bus):
            opened.append(dialog.condition.name)

        return handler, Dialog, exec_dialog

    def test_edit_condition_opens_on_the_remote_change_made_just_before(self):
        self._rename_on_b("Renamed by B")
        self.assertNotEqual(
            self.a.reconciliation.local[("condition", self.condition)]["name"],
            "Renamed by B",
        )
        handler, dialog_class, exec_dialog = self._handler()
        with (
            patch(_HANDLER + "EditConditionDialog", dialog_class),
            patch(_HANDLER + "exec_with_ost_blocking", exec_dialog),
        ):
            handler.on_edit_requested([self.condition])
            for _ in range(_ROUNDS):
                self.model.round()
                if self.opened or self.ended:
                    break
        self.assertEqual(self.opened, ["Renamed by B"])
        self.assertTrue(all(name == "Renamed by B" for name in self.built))

    def test_a_catch_up_that_times_out_still_opens_and_says_so_once(self):
        self._rename_on_b("Renamed by B")
        notices = []
        self.a.events.subscribe(
            AppEvents.STATUS_NOTICE,
            lambda message="", **_payload: notices.append(message),
        )
        handler, dialog_class, exec_dialog = self._handler()
        with (
            patch.object(coordinator_module, "LEASE_CATCH_UP_SECONDS", 0.0),
            patch(_HANDLER + "EditConditionDialog", dialog_class),
            patch(_HANDLER + "exec_with_ost_blocking", exec_dialog),
        ):
            handler.on_edit_requested([self.condition])
            for _ in range(_ROUNDS):
                self.model.round()
                if self.opened or self.ended:
                    break
        self.assertEqual(len(self.opened), 1)
        self.assertEqual(
            notices, [LOCK_REFUSAL_MESSAGE_THE_NEWEST_CHANGES_HAD_NOT_ARRIVED]
        )

    def test_a_refusal_opens_nothing(self):
        resource = entity("condition", self.condition)
        self.b.open_dialog("edit-condition", (resource,))
        for _ in range(_ROUNDS):
            self.model.round()
            if "edit-condition" in self.b.dialogs:
                break
        handler, dialog_class, exec_dialog = self._handler()
        with (
            patch(_HANDLER + "EditConditionDialog", dialog_class),
            patch(_HANDLER + "exec_with_ost_blocking", exec_dialog),
        ):
            handler.on_edit_requested([self.condition])
            for _ in range(_ROUNDS):
                self.model.round()
                if self.results:
                    break
        self.assertEqual([result.granted for result in self.results], [False])
        self.assertEqual(self.built, [])

        self.assertEqual(self.opened, [])
        self.b.close_dialog("edit-condition")


if __name__ == "__main__":
    unittest.main()
