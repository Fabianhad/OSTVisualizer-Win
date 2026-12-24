"""Every editor locks first and opens on the values the grant brought in
(2026-12-18).

The nine editors the main window opens (Bid Areas, Employees, Job Statuses,
Condition Types, Payroll Classes, Default Layers, Adjust Images, Set Scale,
Rename Page) built their dialog from the cached values and only then asked
for the lock. A change another computer saved just before was brought in by
the grant, after the dialog already showed the older values.

The coordinator code is real from the lock request to the dialog: the request,
the refusal report, the grant, the build, the bound lease session and its
loss. The SQL service, the hydrated values and the dialogs are stand-ins; the
values switch from "before" to "after" when the grant arrives, as the grant's
catch-up does.
"""

import os
import unittest
from types import SimpleNamespace
from typing import ClassVar
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtWidgets

from ost_visualizer.application.dtos.collaboration_dtos import (
    EditLeaseHandle,
    EditLeaseLoss,
    EditLeaseResult,
)
from ost_visualizer.application.events.app_events import AppEvents
from ost_visualizer.application.utils.non_cryptographic_random import (
    NonCryptographicRandom,
)
from ost_visualizer.domain.entities.hierarchy_data import (
    HierarchyData,
    HierarchyFileEntry,
)
from ost_visualizer.domain.entities.identity_refs import BidRef
from ost_visualizer.domain.entities.page import Page
from ost_visualizer.infrastructure.events.event_bus import EventBus
from ost_visualizer.presentation.coordinators.ui_event_coordinator import (
    UIEventCoordinator,
)
from ost_visualizer.presentation.dialogs.adjust_images_dialog import (
    ImageAdjustmentSettings,
)
from ost_visualizer.presentation.texts import (
    LOCK_REFUSAL_MESSAGE_THE_NEWEST_CHANGES_HAD_NOT_ARRIVED,
)
from ost_visualizer.presentation.utils import messagebox
from ost_visualizer.shared.texts import (
    SQL_COLLABORATION_COORDINATOR_MESSAGE_THIS_ITEM_WAS_DELETED_BY_ANOTHER,
)

_MODULE = "ost_visualizer.presentation.coordinators.ui_event_coordinator"
DATABASE = "sql-db"
BID = BidRef(DATABASE, "8")
HELD = "This item is being edited by bob on PC-2."
DELETED = SQL_COLLABORATION_COORDINATOR_MESSAGE_THIS_ITEM_WAS_DELETED_BY_ANOTHER
AFTER_ROTATION = 90
AFTER_SCALE = 2.0


class _FakeDialog(QtWidgets.QDialog):
    built: ClassVar[list] = []

    def __init__(self, *args, **kwargs):
        super().__init__()
        self.args = args
        self.kwargs = kwargs
        self.rejected_count = 0
        self.cleaned = 0
        _FakeDialog.built.append(self)

    def reject(self):
        self.rejected_count += 1

    def cleanup(self):
        self.cleaned += 1

    @staticmethod
    def has_saved_changes():
        return False


def _items(prefix, version):
    return [SimpleNamespace(uid=f"{prefix}{index}", name=version) for index in (1, 2)]


class _Values:
    """The hydrated state: "before" until the grant, "after" from then on."""

    def __init__(self):
        self.version = "before"

    def page(self, uid):
        rotation = 0 if self.version == "before" else AFTER_ROTATION
        return Page(uid=uid, name=f"{uid}-{self.version}", rotation=rotation)


_SHOWN = {
    "areas": lambda dialog: dialog.kwargs["bid_areas"][0].name,
    "employees": lambda dialog: dialog.kwargs["employees"][0].name,
    "job_statuses": lambda dialog: dialog.kwargs["job_statuses"][0].name,
    "condition_types": lambda dialog: dialog.kwargs["condition_types"][0].name,
    "payroll": lambda dialog: dialog.kwargs["pay_classes"][0].name,
    "default_layers": lambda dialog: dialog.kwargs["layers"][0].name,
    "adjust_images": lambda dialog: (
        "after" if dialog.args[2] == AFTER_ROTATION else "before"
    ),
    "set_scale": lambda dialog: "after" if dialog.args[2] == AFTER_SCALE else "before",
    "rename_page": lambda dialog: (
        "after" if dialog.args[2][0].name.endswith("after") else "before"
    ),
}


def _shown(name, dialog):
    return _SHOWN[name](dialog)


EDITORS = (
    ("areas", "open_areas_dialog", "BidAreasDialog"),
    ("employees", "open_employees_dialog", "EmployeesDialog"),
    ("job_statuses", "open_job_statuses_dialog", "JobStatusesDialog"),
    ("condition_types", "open_condition_types_dialog", "ConditionTypesDialog"),
    ("payroll", "open_payroll_classes_dialog", "PayrollClassListDialog"),
    ("default_layers", "open_default_layers_dialog", "LayersDialog"),
    ("adjust_images", "open_adjust_images_dialog", "AdjustImagesDialog"),
    ("set_scale", "open_set_scale_dialog", "SetScaleDialog"),
    ("rename_page", "open_rename_page_dialog", "RenamePageDialog"),
)


class _Harness:
    def __init__(self, case):
        self.case = case
        self.values = _Values()
        self.requests = []
        self.ended = []
        self.notices = []
        self.status_notices = []
        self.executed = []
        self.on_exec = None
        self.coordinator = self._coordinator()

    def _scale_page(self, uid):
        page = self.values.page(uid)
        if self.values.version == "after":
            page.scale_factor1 = AFTER_SCALE
        return page

    def _coordinator(self):
        values = self.values
        coordinator = UIEventCoordinator.__new__(UIEventCoordinator)
        coordinator.event_bus = EventBus()
        coordinator._is_cleaning_up = False
        coordinator._icon_provider = "icons"
        coordinator.main_window = None
        coordinator._workspace_state_model = None
        coordinator.ui_access_manager = SimpleNamespace(is_allowed=lambda _f: True)
        coordinator.ui_state_manager = SimpleNamespace(
            get_selected_bid_ref=lambda: BID,
            active_page_uid="p1",
            selected_file_path=DATABASE,
        )
        coordinator._editable_master_data_file_path = lambda: DATABASE
        entry = HierarchyFileEntry(file_path=DATABASE)
        pages = {"p1", "p2"}
        coordinator.project_data = SimpleNamespace(
            get_hierarchy=lambda: HierarchyData(loaded_files=[entry]),
            get_bid_area_snapshot=lambda: _items("area", values.version),
            get_employee_snapshot=lambda _path: _items("emp", values.version),
            get_pay_class_snapshot=lambda _path: _items("pay", values.version),
            get_job_status_snapshot=lambda _path: _items("js", values.version),
            get_cdn_types=lambda: {
                item.uid: item for item in _items("ct", values.version)
            },
            get_default_layer_snapshot=lambda _path: _items("dl", values.version),
            get_page=lambda uid: self._scale_page(uid) if uid in pages else None,
            get_area_uids_with_takeoff=set,
            get_master_data_uids_in_use=lambda *_args: set(),
        )
        coordinator.takeoff_sidebar = SimpleNamespace(
            get_page_order=lambda: ["p1", "p2"]
        )
        coordinator._project_write_service = SimpleNamespace(
            uses_sql_collaboration_mutations=lambda _path: True
        )
        coordinator._project_read_service = None
        coordinator._sql_collaboration = SimpleNamespace(
            request_local_edit=self._request_local_edit,
            end_edit_lease=self.ended.append,
        )
        coordinator._status_panel = SimpleNamespace(
            show_lock_refusal_notice=self.notices.append
        )
        coordinator.event_bus.subscribe(
            AppEvents.STATUS_NOTICE,
            lambda message="", **_options: self.status_notices.append(message),
        )
        return coordinator

    def _request_local_edit(self, database_id, resources, callback, **options):
        self.requests.append((database_id, resources, callback, options))

    def answer(self, *, granted=True, stale=False, change_first=True, message=HELD):
        database_id, resources, callback, options = self.requests[-1]
        if change_first:
            self.values.version = "after"
        if not granted:
            callback(EditLeaseResult(False, message))
            return None
        handle = EditLeaseHandle(
            database_id=database_id,
            draft_id=f"draft-{len(self.requests)}",
            runtime_generation=1,
            operation_id=options.get("operation_id", ""),
            owning_surface=options.get("owning_surface", ""),
            resources=tuple(resources),
        )
        callback(EditLeaseResult(True, handle=handle, values_may_be_stale=stale))
        return handle

    def open(self, opener, dialog_name):
        _FakeDialog.built = []

        def execute(dialog, _bus):
            self.executed.append(dialog)
            if self.on_exec is not None:
                self.on_exec(dialog)

        self._patches = (
            patch(f"{_MODULE}.{dialog_name}", _FakeDialog),
            patch(f"{_MODULE}.exec_with_ost_blocking", execute),
        )
        for active in self._patches:
            active.start()
            self.case.addCleanup(active.stop)
        getattr(self.coordinator, opener)()


class EditorsLockFirstTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def harness(self, opener, dialog_name):
        harness = _Harness(self)
        harness.open(opener, dialog_name)
        return harness

    def test_nothing_is_built_before_the_lock_is_granted(self):
        for name, opener, dialog_name in EDITORS:
            with self.subTest(name):
                harness = self.harness(opener, dialog_name)
                self.assertEqual(len(harness.requests), 1)
                self.assertEqual(_FakeDialog.built, [])
                self.assertEqual(harness.executed, [])

    def test_each_editor_opens_on_the_change_the_grant_brought_in(self):
        for name, opener, dialog_name in EDITORS:
            with self.subTest(name):
                harness = self.harness(opener, dialog_name)
                handle = harness.answer()
                (dialog,) = harness.executed
                self.assertEqual(_shown(name, dialog), "after")
                self.assertEqual(harness.ended, [handle])
                self.assertEqual(harness.status_notices, [])

    def test_a_refusal_opens_nothing_and_names_the_holder_once(self):
        for name, opener, dialog_name in EDITORS:
            with self.subTest(name):
                harness = self.harness(opener, dialog_name)
                harness.answer(granted=False)
                self.assertEqual(_FakeDialog.built, [])
                self.assertEqual(harness.executed, [])
                self.assertEqual(harness.notices, [HELD])
                self.assertEqual(harness.ended, [])

    def test_an_item_deleted_before_the_grant_opens_nothing_and_says_so_once(self):
        """2026-12-21 (Phase G): the coordinator refuses the lock of an item
        another user deleted before the grant; no editor is built or opened,
        no lock is kept, and the refusal is one status message."""
        for name, opener, dialog_name in EDITORS:
            with self.subTest(name):
                harness = self.harness(opener, dialog_name)
                with patch.object(messagebox, "_report") as dialog:
                    harness.answer(granted=False, message=DELETED)
                dialog.assert_not_called()
                self.assertEqual(_FakeDialog.built, [])
                self.assertEqual(harness.executed, [])
                self.assertEqual(harness.notices, [DELETED])
                self.assertEqual(harness.ended, [])

    def test_a_grant_whose_catch_up_timed_out_still_opens_and_says_so_once(self):
        for name, opener, dialog_name in EDITORS:
            with self.subTest(name):
                harness = self.harness(opener, dialog_name)
                harness.answer(stale=True, change_first=False)
                (dialog,) = harness.executed
                self.assertEqual(_shown(name, dialog), "before")
                self.assertEqual(
                    harness.status_notices,
                    [LOCK_REFUSAL_MESSAGE_THE_NEWEST_CHANGES_HAD_NOT_ARRIVED],
                )

    def test_a_lost_lock_closes_the_editor(self):
        for name, opener, dialog_name in EDITORS:
            with self.subTest(name):
                harness = self.harness(opener, dialog_name)

                def lose(dialog, harness=harness):
                    lease = harness.ended_candidate
                    harness.coordinator.event_bus.publish(
                        AppEvents.EDIT_LEASE_LOST,
                        loss=EditLeaseLoss(
                            database_id=lease.database_id,
                            draft_id=lease.draft_id,
                            runtime_generation=lease.runtime_generation,
                            operation_id=lease.operation_id,
                            owning_surface=lease.owning_surface,
                            resources=lease.resources,
                            reason="expired",
                        ),
                    )

                harness.on_exec = lose
                database_id, resources, _callback, options = harness.requests[-1]
                harness.ended_candidate = EditLeaseHandle(
                    database_id=database_id,
                    draft_id="draft-1",
                    runtime_generation=1,
                    operation_id=options.get("operation_id", ""),
                    owning_surface=options.get("owning_surface", ""),
                    resources=tuple(resources),
                )
                harness.answer()
                (dialog,) = harness.executed
                self.assertEqual(dialog.rejected_count, 1)


HUNT_SEEDS = 3000
_REMOTE_CHANGE_SHARE = 0.7
_LOST_LOCK_SHARE = 0.3
_FIELDS = ("rotation", "flip_x", "flip_y", "invert", "bitonal")


def _hunt_one(case, seed):
    """One random editor session; returns the broken invariants."""
    rng = NonCryptographicRandom(seed)
    name, opener, dialog_name = rng.choice(EDITORS)
    harness = _Harness(case)
    boxes = []
    with patch.object(
        messagebox, "_report", side_effect=lambda *args, **_kw: boxes.append(args)
    ):
        harness.open(opener, dialog_name)
        broken = []
        if _FakeDialog.built:
            broken.append("built before the grant")
        answer = rng.choice(("granted", "refused", "stale"))
        remote_change = rng.random() < _REMOTE_CHANGE_SHARE
        lose = answer != "refused" and rng.random() < _LOST_LOCK_SHARE
        if lose:
            database_id, resources, _callback, options = harness.requests[-1]
            lease = EditLeaseHandle(
                database_id=database_id,
                draft_id="draft-1",
                runtime_generation=1,
                operation_id=options.get("operation_id", ""),
                owning_surface=options.get("owning_surface", ""),
                resources=tuple(resources),
            )
            harness.on_exec = lambda _dialog: harness.coordinator.event_bus.publish(
                AppEvents.EDIT_LEASE_LOST,
                loss=EditLeaseLoss(
                    database_id=lease.database_id,
                    draft_id=lease.draft_id,
                    runtime_generation=1,
                    operation_id=lease.operation_id,
                    owning_surface=lease.owning_surface,
                    resources=lease.resources,
                    reason="expired",
                ),
            )
        handle = harness.answer(
            granted=answer != "refused",
            stale=answer == "stale",
            change_first=remote_change and answer != "stale",
        )
        if answer == "refused":
            if _FakeDialog.built or harness.executed:
                broken.append("opened after a refusal")
            if harness.notices != [HELD]:
                broken.append(f"refusal notices {harness.notices}")
        else:
            (dialog,) = harness.executed
            expected = harness.values.version
            if _shown(name, dialog) != expected:
                broken.append("older than the grant")
            if harness.ended != ([] if lose else [handle]):
                broken.append(f"lease not ended once: {harness.ended}")
            wanted = (
                [LOCK_REFUSAL_MESSAGE_THE_NEWEST_CHANGES_HAD_NOT_ARRIVED]
                if answer == "stale"
                else []
            )
            if harness.status_notices != wanted:
                broken.append(f"status notices {harness.status_notices}")
            if lose and dialog.rejected_count != 1:
                broken.append("a lost lock left the editor open")
    if boxes:
        broken.append(f"message box {boxes}")
    broken.extend(_hunt_adjust_save(rng))
    return broken


def _hunt_adjust_save(rng):
    shown = {field: rng.choice((False, True)) for field in _FIELDS}
    shown["rotation"] = rng.choice((0, 90, 180, 270))
    current = dict(shown)
    remote = rng.sample(_FIELDS, rng.randint(0, 2))
    for field in remote:
        current[field] = (
            rng.choice((0, 90, 180, 270))
            if field == "rotation"
            else (not current[field])
        )
    changed = rng.sample(_FIELDS, rng.randint(0, 3))
    user = dict(shown)
    for field in changed:
        user[field] = (
            rng.choice((90, 180, 270)) if field == "rotation" else (not user[field])
        )
    page = Page(uid="p1", name="P1", **current)
    coordinator = UIEventCoordinator.__new__(UIEventCoordinator)
    coordinator.project_data = SimpleNamespace(get_page=lambda _uid: page)
    saved = coordinator._image_adjustments_to_save(
        "p1", shown, ImageAdjustmentSettings(**user, apply_to_all_pages=False)
    )
    broken = []
    for field in _FIELDS:
        touched = user[field] != shown[field]
        want = user[field] if touched else current[field]
        if getattr(saved, field) != want:
            broken.append(f"{field}: saved {getattr(saved, field)} want {want}")
    return broken


class EditorLockHuntTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def test_random_editor_sessions_keep_every_invariant(self):
        failures = {}
        for seed in range(HUNT_SEEDS):
            broken = _hunt_one(self, seed)
            if broken:
                failures[seed] = broken
        first = min(failures) if failures else None
        self.assertEqual(
            failures,
            {},
            f"failing seed {first}: {failures.get(first)}",
        )


class AdjustImagesSavesOnlyChangedFieldsTests(unittest.TestCase):
    """Adjust Images wrote all five settings. A setting the user left as shown
    now takes the page's current value, so another user's change to it that
    has arrived survives."""

    def setUp(self):
        self.page = Page(uid="p1", name="P1")
        coordinator = UIEventCoordinator.__new__(UIEventCoordinator)
        coordinator.project_data = SimpleNamespace(get_page=lambda _uid: self.page)
        self.coordinator = coordinator
        self.shown = {
            "rotation": 0,
            "flip_x": False,
            "flip_y": False,
            "invert": False,
            "bitonal": False,
        }

    def settings(self, **changes):
        values = dict(self.shown, apply_to_all_pages=False)
        values.update(changes)
        return ImageAdjustmentSettings(**values)

    def test_an_untouched_setting_keeps_a_newer_value_from_another_user(self):
        self.page = Page(uid="p1", name="P1", invert=True)
        saved = self.coordinator._image_adjustments_to_save(
            "p1", self.shown, self.settings(rotation=90)
        )
        self.assertEqual(saved.rotation, 90)
        self.assertIs(saved.invert, True)

    def test_a_setting_the_user_changed_is_saved_as_the_user_set_it(self):
        self.page = Page(uid="p1", name="P1", rotation=180)
        saved = self.coordinator._image_adjustments_to_save(
            "p1", self.shown, self.settings(rotation=90, invert=True)
        )
        self.assertEqual((saved.rotation, saved.invert), (90, True))

    def test_apply_to_all_pages_copies_every_setting_as_shown(self):
        self.page = Page(uid="p1", name="P1", invert=True)
        settings = self.settings(rotation=90, apply_to_all_pages=True)
        saved = self.coordinator._image_adjustments_to_save("p1", self.shown, settings)
        self.assertIs(saved, settings)


if __name__ == "__main__":
    unittest.main()
