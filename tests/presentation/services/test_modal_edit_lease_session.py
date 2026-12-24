import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtWidgets

from ost_visualizer.application.dtos.collaboration_dtos import (
    EditLeaseHandle,
    EditLeaseLoss,
    EditLeaseResult,
    ResourceRef,
)
from ost_visualizer.application.events.app_events import AppEvents
from ost_visualizer.infrastructure.events.event_bus import EventBus
from ost_visualizer.presentation.services.modal_edit_lease_session import (
    LeaseLossRecovery,
    ModalEditLeaseSession,
)


def _app():
    app = QtWidgets.QApplication.instance()
    if app is None:
        app = QtWidgets.QApplication([])
    return app


def _handle(draft_id, runtime_generation=3, database_id="database"):
    return EditLeaseHandle(
        database_id=database_id,
        draft_id=draft_id,
        runtime_generation=runtime_generation,
        operation_id="SetScaleDialog",
        owning_surface="main-window-dialog",
        resources=(ResourceRef("page", "42", 7),),
    )


def _loss(handle, **overrides):
    values = {
        "database_id": handle.database_id,
        "draft_id": handle.draft_id,
        "runtime_generation": handle.runtime_generation,
        "operation_id": handle.operation_id,
        "owning_surface": handle.owning_surface,
        "resources": handle.resources,
        "reason": "trust-lost",
    }
    values.update(overrides)
    return EditLeaseLoss(**values)


class _ScriptedOwner:
    def __init__(self, *results):
        self._results = list(results)
        self.requests = 0
        self.released = []

    def request_collaboration_edit(
        self, _database_id, _resources, callback, **_options
    ):
        self.requests += 1
        callback(self._results.pop(0))

    def end_collaboration_edit(self, handle):
        self.released.append(handle)


class ModalEditLeaseSessionLifecycleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def test_modal_closes_when_its_exact_sql_edit_lease_is_lost(self):
        events = EventBus()
        resource = ResourceRef("page", "42", 7)
        handle = EditLeaseHandle(
            database_id="database",
            draft_id="draft-before-reconnect",
            runtime_generation=3,
            operation_id="SetScaleDialog",
            owning_surface="main-window-dialog",
            resources=(resource,),
        )

        class Owner:
            @staticmethod
            def request_collaboration_edit(
                _database_id,
                _resources,
                callback,
                **_options,
            ):
                callback(EditLeaseResult(True, handle=handle))

            @staticmethod
            def end_collaboration_edit(_handle):
                self.fail("A lost lease must not be released as if it were current")

        dialog = QtWidgets.QDialog()
        rejected = []
        dialog.rejected.connect(lambda: rejected.append(True))
        session = ModalEditLeaseSession(
            Owner(),
            "database",
            (resource,),
            "SetScaleDialog",
            event_bus=events,
        )
        session.bind_dialog(dialog)
        try:
            session.request_initial(lambda result: self.assertTrue(result.granted))
            events.publish(
                AppEvents.EDIT_LEASE_LOST,
                loss=EditLeaseLoss(
                    database_id=handle.database_id,
                    draft_id=handle.draft_id,
                    runtime_generation=handle.runtime_generation,
                    operation_id=handle.operation_id,
                    owning_surface=handle.owning_surface,
                    resources=handle.resources,
                    reason="trust-lost",
                ),
            )
            self.assertEqual(rejected, [True])
        finally:
            session.close()
            dialog.deleteLater()

    def test_closed_modal_releases_a_late_initial_lease_grant(self):
        events = EventBus()
        resource = ResourceRef("page", "42", 7)
        pending = []
        released = []
        completed = []

        class Owner:
            @staticmethod
            def request_collaboration_edit(
                _database_id,
                _resources,
                callback,
                **_options,
            ):
                pending.append(callback)

            @staticmethod
            def end_collaboration_edit(handle):
                released.append(handle)

        session = ModalEditLeaseSession(
            Owner(),
            "database",
            (resource,),
            "SetScaleDialog",
            event_bus=events,
        )
        session.request_initial(completed.append)
        session.close()
        handle = EditLeaseHandle(
            database_id="database",
            draft_id="late-draft",
            runtime_generation=3,
            operation_id="SetScaleDialog",
            owning_surface="main-window-dialog",
            resources=(resource,),
        )
        pending[0](EditLeaseResult(True, handle=handle))
        self.assertEqual(released, [handle])
        self.assertEqual(len(completed), 1)
        self.assertFalse(completed[0].granted)

    def test_lease_loss_for_another_draft_generation_or_database_keeps_modal_open(
        self,
    ):
        for overrides in (
            {"draft_id": "other-draft"},
            {"runtime_generation": 4},
            {"database_id": "other-database"},
        ):
            with self.subTest(overrides=overrides):
                events = EventBus()
                handle = _handle("draft-1")
                owner = _ScriptedOwner(EditLeaseResult(True, handle=handle))
                dialog = QtWidgets.QDialog()
                rejected = []
                dialog.rejected.connect(
                    lambda *, rejected=rejected: rejected.append(True)
                )
                session = ModalEditLeaseSession(
                    owner,
                    "database",
                    handle.resources,
                    "SetScaleDialog",
                    event_bus=events,
                )
                session.bind_dialog(dialog)
                session.request_initial(lambda result: None)
                events.publish(
                    AppEvents.EDIT_LEASE_LOST, loss=_loss(handle, **overrides)
                )
                self.assertEqual(rejected, [])
                self.assertEqual(owner.released, [])
                session.close()
                self.assertEqual(owner.released, [handle])
                dialog.deleteLater()

    def test_close_releases_current_lease_once_and_ignores_later_loss_events(self):
        events = EventBus()
        handle = _handle("draft-1")
        owner = _ScriptedOwner(EditLeaseResult(True, handle=handle))
        dialog = QtWidgets.QDialog()
        rejected = []
        dialog.rejected.connect(lambda: rejected.append(True))
        session = ModalEditLeaseSession(
            owner, "database", handle.resources, "SetScaleDialog", event_bus=events
        )
        session.bind_dialog(dialog)
        session.request_initial(lambda result: None)
        session.close()
        session.close()
        events.publish(AppEvents.EDIT_LEASE_LOST, loss=_loss(handle))
        self.assertEqual(owner.released, [handle])
        self.assertEqual(rejected, [])
        dialog.deleteLater()


class ModalEditLeaseSessionMutationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def _session(self, owner):
        session = ModalEditLeaseSession(
            owner,
            "database",
            (ResourceRef("page", "42", 7),),
            "SetScaleDialog",
            event_bus=EventBus(),
        )
        self.addCleanup(session.close)
        return session

    def test_submit_without_a_granted_lease_is_refused_without_submitting(self):
        session = self._session(_ScriptedOwner())
        completed = []
        submitted = []
        started = session.submit_mutation(
            lambda handle, done: submitted.append(handle) or True,
            lambda success, value=None: completed.append((success, value)),
        )
        self.assertFalse(started)
        self.assertEqual(submitted, [])
        self.assertEqual(completed, [(False, None)])

    def test_successful_mutation_keeps_the_lease_and_reports_completion(self):
        # 2026-12-16: the dialog used to hand its lease to the save and request
        # a new one afterwards, so another session could take the records in
        # between. The save borrows the lease; the dialog keeps it.
        first = _handle("draft-1")
        owner = _ScriptedOwner(EditLeaseResult(True, handle=first))
        session = self._session(owner)
        session.request_initial(lambda result: None)
        completed = []
        submitted = []

        def submit(handle, done):
            submitted.append(handle)
            done(True, "saved")
            return True

        self.assertTrue(
            session.submit_mutation(
                submit, lambda success, value=None: completed.append((success, value))
            )
        )
        self.assertEqual(submitted, [first])
        self.assertEqual(owner.requests, 1)
        self.assertEqual(completed, [(True, "saved")])
        self.assertEqual(owner.released, [])
        session.close()
        self.assertEqual(owner.released, [first])

    def test_lease_lost_during_a_mutation_reports_failure_and_rejects_dialog(self):
        first = _handle("draft-1")
        owner = _ScriptedOwner(EditLeaseResult(True, handle=first))
        events = EventBus()
        session = ModalEditLeaseSession(
            owner,
            "database",
            (ResourceRef("page", "42", 7),),
            "SetScaleDialog",
            event_bus=events,
        )
        self.addCleanup(session.close)
        dialog = QtWidgets.QDialog()
        self.addCleanup(dialog.deleteLater)
        rejected = []
        dialog.rejected.connect(lambda: rejected.append(True))
        session.bind_dialog(dialog)
        session.request_initial(lambda result: None)
        completed = []

        def submit(handle, done):
            events.publish(AppEvents.EDIT_LEASE_LOST, loss=_loss(handle))
            done(True, "saved")
            return True

        session.submit_mutation(
            submit, lambda success, value=None: completed.append((success, value))
        )
        self.assertEqual(completed, [(False, None)])
        self.assertEqual(rejected, [True])
        session.close()
        self.assertEqual(owner.released, [])

    def test_mutation_that_does_not_start_keeps_the_original_lease(self):
        first = _handle("draft-1")
        owner = _ScriptedOwner(EditLeaseResult(True, handle=first))
        session = self._session(owner)
        session.request_initial(lambda result: None)
        completed = []
        self.assertIs(
            session.submit_mutation(
                lambda handle, done: False,
                lambda success, value=None: completed.append((success, value)),
            ),
            False,
        )
        self.assertEqual(completed, [])
        self.assertEqual(owner.requests, 1)
        session.close()
        self.assertEqual(owner.released, [first])

    def test_mutation_that_raises_restores_the_lease_for_release(self):
        first = _handle("draft-1")
        owner = _ScriptedOwner(EditLeaseResult(True, handle=first))
        session = self._session(owner)
        session.request_initial(lambda result: None)

        def exploding_submit(handle, done):
            msg = "boom"
            raise RuntimeError(msg)

        with self.assertRaisesRegex(RuntimeError, "boom"):
            session.submit_mutation(exploding_submit, lambda *args: None)
        session.close()
        self.assertEqual(owner.released, [first])

    def test_interrupt_during_submit_restores_the_lease_and_propagates_unchanged(self):
        first = _handle("draft-1")
        owner = _ScriptedOwner(EditLeaseResult(True, handle=first))
        session = self._session(owner)
        session.request_initial(lambda result: None)
        interrupt = KeyboardInterrupt()
        completions = []

        def interrupted_submit(handle, _done):
            self.assertIs(handle, first)
            raise interrupt

        with self.assertRaises(KeyboardInterrupt) as raised:
            session.submit_mutation(
                interrupted_submit, lambda *args: completions.append(args)
            )
        self.assertIs(raised.exception, interrupt)
        self.assertIs(session._handle, first)
        self.assertEqual(completions, [])
        self.assertEqual(owner.requests, 1)
        session.close()
        self.assertEqual(owner.released, [first])

    def test_denied_initial_request_is_forwarded_and_holds_no_lease(self):
        denied = EditLeaseResult(False, "locked by another user")
        owner = _ScriptedOwner(denied)
        session = self._session(owner)
        results = []
        session.request_initial(results.append)
        self.assertEqual(results, [denied])
        session.close()
        self.assertEqual(owner.released, [])


class _DeferredOwner:
    def __init__(self):
        self.requests = []
        self.callbacks = []
        self.released = []

    def request_collaboration_edit(self, database_id, resources, callback, **options):
        self.requests.append((database_id, resources, options))
        self.callbacks.append(callback)

    def end_collaboration_edit(self, handle):
        self.released.append(handle)


class _RecordingBus(EventBus):
    def __init__(self):
        super().__init__()
        self.subscriptions = []
        self.unsubscriptions = []

    def subscribe(self, event_type, callback):
        self.subscriptions.append((event_type, callback))
        super().subscribe(event_type, callback)

    def unsubscribe(self, event_type, callback):
        self.unsubscriptions.append((event_type, callback))
        super().unsubscribe(event_type, callback)


class ModalEditLeaseSessionContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def _session(self, owner, bus=None, **options):
        session = ModalEditLeaseSession(
            owner,
            "database",
            (ResourceRef("page", "42", 7),),
            "SetScaleDialog",
            event_bus=bus or EventBus(),
            **options,
        )
        self.addCleanup(session.close)
        return session

    def test_lease_requests_carry_the_exact_scope_and_operation_identity(self):
        owner = _DeferredOwner()
        dependency = (ResourceRef("layer", "5", 7),)
        session = self._session(
            owner, dependency_resources=dependency, owning_surface="detached-dialog"
        )
        session.request_initial(lambda result: None)
        first = _handle("draft-1")
        owner.callbacks[0](EditLeaseResult(True, handle=first))
        session.submit_mutation(lambda handle, done: True, lambda *args: None)
        expected = (
            "database",
            (ResourceRef("page", "42", 7),),
            {
                "dependency_resources": dependency,
                "operation_id": "SetScaleDialog",
                "owning_surface": "detached-dialog",
            },
        )
        self.assertEqual(owner.requests, [expected])
        default = _DeferredOwner()
        self._session(default).request_initial(lambda result: None)
        self.assertEqual(
            default.requests[0][2],
            {
                "dependency_resources": (),
                "operation_id": "SetScaleDialog",
                "owning_surface": "main-window-dialog",
            },
        )

    def test_session_subscribes_once_and_unsubscribes_the_same_handler_on_close(self):
        bus = _RecordingBus()
        session = self._session(_DeferredOwner(), bus)
        self.assertEqual(len(bus.subscriptions), 1)
        event_type, handler = bus.subscriptions[0]
        self.assertIs(event_type, AppEvents.EDIT_LEASE_LOST)
        session.close()
        session.close()
        self.assertEqual(bus.unsubscriptions, [(AppEvents.EDIT_LEASE_LOST, handler)])
        self.assertEqual(bus._subscribers.get(AppEvents.EDIT_LEASE_LOST, []), [])

    def test_accepted_initial_lease_is_used_for_mutations_and_released_on_close(self):
        owner = _DeferredOwner()
        session = self._session(owner)
        denied = EditLeaseResult(False, "locked")
        session.accept_initial_lease(denied)
        submitted = []
        completed = []
        self.assertFalse(
            session.submit_mutation(
                lambda handle, done: submitted.append(handle) or True,
                lambda *args: completed.append(args),
            )
        )
        self.assertEqual((submitted, completed), ([], [(False, None)]))
        handle = _handle("draft-1")
        session.accept_initial_lease(EditLeaseResult(True, handle=handle))
        self.assertTrue(
            session.submit_mutation(
                lambda held, done: submitted.append(held) or True, lambda *args: None
            )
        )
        self.assertEqual(submitted, [handle])
        self.assertEqual(owner.released, [])

    def test_accepted_initial_lease_is_released_on_close(self):
        owner = _DeferredOwner()
        session = self._session(owner)
        handle = _handle("draft-1")
        session.accept_initial_lease(EditLeaseResult(True, handle=handle))
        session.close()
        self.assertEqual(owner.released, [handle])

    def test_asynchronous_mutation_reports_when_it_completes_and_keeps_the_lease(self):
        owner = _DeferredOwner()
        session = self._session(owner)
        first = _handle("draft-1")
        session.accept_initial_lease(EditLeaseResult(True, handle=first))
        done_callbacks = []
        completed = []
        self.assertTrue(
            session.submit_mutation(
                lambda handle, done: done_callbacks.append(done) or True,
                lambda success, value=None: completed.append((success, value)),
            )
        )
        self.assertEqual((owner.requests, completed), ([], []))
        done_callbacks[0](False, "rejected")
        self.assertEqual(owner.requests, [])
        self.assertEqual(completed, [(False, "rejected")])
        session.close()
        self.assertEqual(owner.released, [first])

    def test_synchronous_completion_of_a_mutation_that_did_not_start_is_reported(self):
        owner = _DeferredOwner()
        session = self._session(owner)
        first = _handle("draft-1")
        session.accept_initial_lease(EditLeaseResult(True, handle=first))
        completed = []

        def refuse(handle, done):
            done(False, "preflight failed")
            return False

        self.assertFalse(
            session.submit_mutation(
                refuse, lambda success, value=None: completed.append((success, value))
            )
        )
        self.assertEqual(completed, [(False, "preflight failed")])
        self.assertEqual(owner.requests, [])
        session.close()
        self.assertEqual(owner.released, [first])

    def test_mutation_finishing_after_close_releases_the_lease_once_without_reporting(
        self,
    ):
        owner = _DeferredOwner()
        session = self._session(owner)
        first = _handle("draft-1")
        session.accept_initial_lease(EditLeaseResult(True, handle=first))
        done_callbacks = []
        completed = []
        session.submit_mutation(
            lambda handle, done: done_callbacks.append(done) or True,
            lambda *args: completed.append(args),
        )
        session.close()
        # The save still runs under the lease: it is released when it finishes.
        self.assertEqual(owner.released, [])
        done_callbacks[0](True, "saved")
        self.assertEqual((owner.requests, completed, owner.released), ([], [], [first]))
        session.close()
        done_callbacks[0](False, "duplicate")
        self.assertEqual(owner.released, [first])

    def test_late_denied_initial_request_after_close_reports_cancellation_only(self):
        owner = _DeferredOwner()
        session = self._session(owner)
        results = []
        session.request_initial(results.append)
        session.close()
        owner.callbacks[0](EditLeaseResult(False, "locked"))
        self.assertEqual(owner.released, [])
        self.assertEqual(len(results), 1)
        self.assertFalse(results[0].granted)
        self.assertEqual(
            results[0].message, "The edit was cancelled while the dialog was closing."
        )

    def test_loss_is_matched_against_the_lease_the_dialog_holds(self):
        events = EventBus()
        owner = _DeferredOwner()
        session = self._session(owner, events)
        dialog = QtWidgets.QDialog()
        self.addCleanup(dialog.deleteLater)
        rejected = []
        dialog.rejected.connect(lambda: rejected.append(True))
        session.bind_dialog(dialog)
        first = _handle("draft-1")
        session.accept_initial_lease(EditLeaseResult(True, handle=first))
        session.submit_mutation(
            lambda handle, done: done(True, "saved") or True, lambda *args: None
        )
        events.publish(AppEvents.EDIT_LEASE_LOST, loss=_loss(_handle("draft-2")))
        self.assertEqual(rejected, [])
        events.publish(AppEvents.EDIT_LEASE_LOST, loss=_loss(first))
        self.assertEqual(rejected, [True])
        session.close()
        self.assertEqual(owner.released, [])

    def test_loss_while_a_mutation_is_in_flight_rejects_when_it_finishes(self):
        events = EventBus()
        owner = _DeferredOwner()
        session = self._session(owner, events)
        dialog = QtWidgets.QDialog()
        self.addCleanup(dialog.deleteLater)
        rejected = []
        dialog.rejected.connect(lambda: rejected.append(True))
        session.bind_dialog(dialog)
        first = _handle("draft-1")
        session.accept_initial_lease(EditLeaseResult(True, handle=first))
        done_callbacks = []
        completed = []
        session.submit_mutation(
            lambda handle, done: done_callbacks.append(done) or True,
            lambda *args: completed.append(args),
        )
        events.publish(AppEvents.EDIT_LEASE_LOST, loss=_loss(first))
        self.assertEqual(rejected, [])
        done_callbacks[0](True, "saved")
        self.assertEqual((completed, rejected), ([(False, None)], [True]))
        session.close()
        self.assertEqual(owner.released, [])

    def test_loss_while_a_mutation_is_in_flight_is_ignored(self):
        events = EventBus()
        owner = _DeferredOwner()
        session = self._session(owner, events)
        dialog = QtWidgets.QDialog()
        self.addCleanup(dialog.deleteLater)
        rejected = []
        dialog.rejected.connect(lambda: rejected.append(True))
        session.bind_dialog(dialog)
        first = _handle("draft-1")
        session.accept_initial_lease(EditLeaseResult(True, handle=first))
        session.submit_mutation(lambda handle, done: True, lambda *args: None)
        events.publish(AppEvents.EDIT_LEASE_LOST, loss=_loss(first))
        self.assertEqual(rejected, [])

    def test_loss_without_a_bound_dialog_only_drops_the_lease(self):
        events = EventBus()
        owner = _DeferredOwner()
        session = self._session(owner, events)
        first = _handle("draft-1")
        session.accept_initial_lease(EditLeaseResult(True, handle=first))
        events.publish(AppEvents.EDIT_LEASE_LOST, loss=_loss(first))
        session.close()
        self.assertEqual(owner.released, [])
        completed = []
        self.assertFalse(
            session.submit_mutation(
                lambda h, d: True, lambda *args: completed.append(args)
            )
        )
        self.assertEqual(completed, [(False, None)])


class ModalEditLeaseSessionLossRecoveryTests(unittest.TestCase):
    """The opt-in of the Cover Sheet: a lost lease keeps the dialog open."""

    NEW_RESOURCES = (ResourceRef("page", "43", 7),)

    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def setUp(self):
        self.events = EventBus()
        self.owner = _DeferredOwner()
        self.notified = []
        self.rejected = []
        self.current = True
        self.completed = []
        self.dialog = QtWidgets.QDialog()
        self.addCleanup(self.dialog.deleteLater)
        self.dialog.rejected.connect(lambda: self.rejected.append(True))

    def _session(self, *, recovers=True):
        session = ModalEditLeaseSession(
            self.owner,
            "database",
            (ResourceRef("page", "42", 7),),
            "CoverSheetDialog",
            event_bus=self.events,
            loss_recovery=LeaseLossRecovery(
                notify_lost_fn=self.notified.append,
                resources_fn=lambda: self.NEW_RESOURCES,
                target_is_current_fn=lambda: self.current,
            )
            if recovers
            else None,
        )
        self.addCleanup(session.close)
        self.first = _handle("draft-1")
        session.accept_initial_lease(EditLeaseResult(True, handle=self.first))
        session.bind_dialog(self.dialog)
        return session

    def _lose(self, handle):
        self.events.publish(AppEvents.EDIT_LEASE_LOST, loss=_loss(handle))

    def _complete(self, *result):
        self.completed.append(result)

    def test_the_first_loss_alone_is_told_and_nothing_is_rejected(self):
        session = self._session()
        self.assertFalse(session.was_lost)
        self._lose(self.first)
        self._lose(self.first)
        self.assertEqual((self.notified, self.rejected), ([self.dialog], []))
        self.assertTrue(session.was_lost)
        session.close()
        self._lose(self.first)
        self.assertEqual((len(self.notified), self.owner.released), (1, []))

    def test_a_loss_before_a_dialog_is_bound_is_kept_for_the_next_save(self):
        session = self._session()
        session.bind_dialog(None)
        self._lose(self.first)
        self.assertEqual(self.notified, [])
        self.assertTrue(
            session.submit_closing_mutation(lambda _h, _d: True, self._complete)
        )
        self.assertEqual(len(self.owner.requests), 1)

    def test_the_closing_save_keeps_a_held_lease_and_asks_for_none(self):
        session = self._session()
        used = []
        self.assertTrue(
            session.submit_closing_mutation(
                lambda handle, done: used.append(handle) or done(True) or True,
                self._complete,
            )
        )
        self.assertEqual((used, self.completed), ([self.first], [(True, None)]))
        self.assertEqual(self.owner.requests, [])

    def test_a_regained_lease_is_asked_for_the_current_resources_and_kept(self):
        session = self._session()
        self._lose(self.first)
        second = _handle("draft-2", 4)
        used = []
        self.assertTrue(
            session.submit_closing_mutation(
                lambda handle, done: used.append(handle) or done(False) or True,
                self._complete,
            )
        )
        self.assertEqual((used, self.completed), ([], []))
        ((database_id, resources, _options),) = self.owner.requests
        self.assertEqual((database_id, resources), ("database", self.NEW_RESOURCES))
        self.owner.callbacks[0](EditLeaseResult(True, handle=second))
        self.assertEqual((used, self.completed), ([second], [(False, None)]))
        self.assertEqual(len(self.notified), 1)
        session.submit_closing_mutation(
            lambda handle, _done: used.append(handle) or True, self._complete
        )
        self.assertEqual((used, len(self.owner.requests)), ([second, second], 1))
        self.assertTrue(session.was_lost)

    def test_a_refused_or_foreign_grant_submits_nothing_and_is_told(self):
        for granted in (False, True):
            with self.subTest(granted=granted):
                self.setUp()
                session = self._session()
                self._lose(self.first)
                self.current = False
                second = _handle("draft-2", 4)
                session.submit_closing_mutation(
                    lambda _h, _d: self.fail("submitted without a lease"),
                    self._complete,
                )
                self.owner.callbacks[0](
                    EditLeaseResult(granted, handle=second if granted else None)
                )
                self.assertEqual(self.completed, [(False, None)])
                self.assertEqual(len(self.notified), 2)
                self.assertEqual(self.owner.released, [second] if granted else [])

    def test_a_grant_after_the_close_is_released_and_reported_to_nobody(self):
        for granted in (False, True):
            with self.subTest(granted=granted):
                self.setUp()
                session = self._session()
                self._lose(self.first)
                session.submit_closing_mutation(
                    lambda _h, _d: self.fail("submitted after the close"),
                    self._complete,
                )
                session.close()
                second = _handle("draft-2", 4)
                self.owner.callbacks[0](
                    EditLeaseResult(granted, handle=second if granted else None)
                )
                self.assertEqual(self.owner.released, [second] if granted else [])
                self.assertEqual((self.completed, len(self.notified)), ([], 1))

    def test_a_save_that_does_not_start_or_raises_after_a_regain_ends_the_wait(self):
        def raises(_handle, _done):
            return self.fail("the submission raises")

        for submit, told, logs in (
            (lambda _h, _d: False, 1, self.assertNoLogs),
            (raises, 2, self.assertLogs),
        ):
            with self.subTest(told=told):
                self.setUp()
                session = self._session()
                self._lose(self.first)
                session.submit_closing_mutation(submit, self._complete)
                second = _handle("draft-2", 4)
                logger = "ost_visualizer.presentation.services.modal_edit_lease_session"
                with logs(logger, "ERROR"):
                    self.owner.callbacks[0](EditLeaseResult(True, handle=second))
                self.assertEqual(self.completed, [(False, None)])
                self.assertEqual(len(self.notified), told)
                session.close()
                self.assertEqual(self.owner.released, [second])

    def test_a_loss_in_flight_is_told_unless_the_closing_save_was_stored(self):
        for closing, success, told in (
            (True, True, 0),
            (True, False, 1),
            (False, True, 1),
            (False, False, 1),
        ):
            with self.subTest(closing=closing, success=success):
                self.setUp()
                session = self._session()
                finish = []
                submit = (
                    session.submit_closing_mutation
                    if closing
                    else session.submit_mutation
                )
                submit(
                    lambda _h, done, finish=finish: finish.append(done) or True,
                    self._complete,
                )
                self.assertFalse(session.lost_in_flight)
                self._lose(self.first)
                self.assertTrue(session.lost_in_flight)
                self.assertTrue(session.was_lost)
                self.assertEqual(self.notified, [])
                finish[0](success, "value")
                self.assertFalse(session.lost_in_flight)
                self.assertEqual(self.completed, [(success, "value")])
                self.assertEqual((len(self.notified), self.rejected), (told, []))
                session.submit_closing_mutation(lambda _h, _d: True, self._complete)
                self.assertEqual(len(self.owner.requests), 1)

    def test_a_second_loss_during_the_regained_save_does_not_hide_that_it_was_stored(
        self,
    ):
        session = self._session()
        self._lose(self.first)
        finish = []
        session.submit_closing_mutation(
            lambda _h, done: finish.append(done) or True, self._complete
        )
        second = _handle("draft-2", 4)
        self.owner.callbacks[0](EditLeaseResult(True, handle=second))
        self._lose(second)
        finish[0](True)
        self.assertEqual(self.completed, [(True, None)])
        self.assertEqual(len(self.notified), 1)

    def test_a_closed_session_asks_for_no_lease_after_a_loss(self):
        session = self._session()
        self._lose(self.first)
        session.close()
        self.assertFalse(
            session.submit_closing_mutation(lambda _h, _d: True, self._complete)
        )
        self.assertEqual((self.owner.requests, self.completed), ([], [(False, None)]))

    def test_the_loss_of_another_lease_in_flight_changes_nothing(self):
        for other in (
            _handle("draft-9"),
            _handle("draft-1", 9),
            _handle("draft-1", database_id="other"),
        ):
            with self.subTest(other=other):
                self.setUp()
                session = self._session()
                finish = []
                session.submit_mutation(
                    lambda _h, done, finish=finish: finish.append(done) or True,
                    self._complete,
                )
                self._lose(other)
                self.assertFalse(session.lost_in_flight)
                finish[0](True, "value")
                self.assertEqual(
                    (self.completed, self.notified), ([(True, "value")], [])
                )
                session.close()
                self.assertEqual(self.owner.released, [self.first])

    def test_a_session_closed_in_flight_no_longer_counts_as_lost_in_flight(self):
        session = self._session()
        session.submit_mutation(lambda _h, _d: True, self._complete)
        self._lose(self.first)
        session.close()
        self.assertFalse(session.lost_in_flight)

    def test_a_loss_during_a_submission_that_does_not_start_is_told(self):
        session = self._session()

        def submit(handle, _done):
            self._lose(handle)
            return False

        self.assertFalse(session.submit_mutation(submit, self._complete))
        self.assertEqual(self.notified, [self.dialog])
        session.submit_closing_mutation(lambda _h, _d: True, self._complete)
        self.assertEqual(len(self.owner.requests), 1)

        self.owner.callbacks[0](EditLeaseResult(True, handle=_handle("draft-2", 4)))
        self.assertFalse(session.lost_in_flight)

    def test_without_the_opt_in_a_loss_during_a_submission_stays_silent(self):
        session = self._session(recovers=False)

        def submit(handle, _done):
            self._lose(handle)
            return False

        self.assertFalse(session.submit_mutation(submit, self._complete))
        self.assertEqual((self.rejected, self.notified), ([], []))
        session.close()
        self.assertEqual(self.owner.released, [])

    def test_another_save_without_the_lease_is_refused_and_told(self):
        session = self._session()
        self._lose(self.first)
        self.assertFalse(
            session.submit_mutation(
                lambda _h, _d: self.fail("submitted without a lease"), self._complete
            )
        )
        self.assertEqual(self.completed, [(False, None)])
        self.assertEqual((len(self.notified), self.owner.requests), (2, []))
        session.close()
        session.submit_mutation(lambda _h, _d: True, self._complete)
        self.assertEqual(len(self.notified), 2)

    def test_without_the_opt_in_a_loss_still_closes_the_dialog(self):
        session = self._session(recovers=False)
        self._lose(self.first)
        self.assertEqual((self.rejected, self.notified), ([True], []))
        self.assertFalse(
            session.submit_closing_mutation(lambda _h, _d: True, self._complete)
        )
        self.assertEqual(self.completed, [(False, None)])
        self.assertEqual(self.owner.requests, [])


class ModalEditLeaseSessionSubmissionEdgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def _session(self, dialog=None):
        self.events = EventBus()
        self.owner = _DeferredOwner()
        session = ModalEditLeaseSession(
            self.owner,
            "database",
            (ResourceRef("page", "42", 7),),
            "SetScaleDialog",
            event_bus=self.events,
        )
        self.addCleanup(session.close)
        self.handle = _handle("draft-1")
        session.accept_initial_lease(EditLeaseResult(True, handle=self.handle))
        if dialog is not None:
            session.bind_dialog(dialog)
        return session

    def test_a_loss_after_a_save_that_did_not_start_closes_the_dialog(self):
        dialog = QtWidgets.QDialog()
        self.addCleanup(dialog.deleteLater)
        rejected = []
        dialog.rejected.connect(lambda: rejected.append(True))
        session = self._session(dialog)
        session.submit_mutation(lambda _h, _d: False, lambda *_args: None)
        self.events.publish(AppEvents.EDIT_LEASE_LOST, loss=_loss(self.handle))
        self.assertEqual(rejected, [True])
        self.assertFalse(session.lost_in_flight)

    def test_a_loss_in_flight_without_a_dialog_reports_the_failed_save(self):
        session = self._session()
        finish = []
        completed = []
        session.submit_mutation(
            lambda _h, done: finish.append(done) or True,
            lambda *result: completed.append(result),
        )
        self.events.publish(AppEvents.EDIT_LEASE_LOST, loss=_loss(self.handle))
        finish[0](True, "value")
        self.assertEqual(completed, [(False, None)])

    def test_an_immediate_result_is_reported_after_the_submission_returned(self):
        session = self._session()
        order = []

        def submit(_handle, done):
            done(True, "value")
            order.append("submitted")
            return True

        session.submit_mutation(submit, lambda *result: order.append(result))
        self.assertEqual(order, ["submitted", (True, "value")])


class ModalEditLeaseSessionClosedAcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def test_closed_session_releases_a_lease_accepted_after_close(self):
        owner = _DeferredOwner()
        session = ModalEditLeaseSession(
            owner,
            "database",
            (ResourceRef("page", "42", 7),),
            "SetScaleDialog",
            event_bus=EventBus(),
        )
        session.close()
        late = _handle("late-draft")
        session.accept_initial_lease(EditLeaseResult(True, handle=late))
        self.assertEqual(owner.released, [late])
        completed = []
        self.assertIs(
            session.submit_mutation(
                lambda held, done: self.fail("closed session must not submit"),
                lambda *args: completed.append(args),
            ),
            False,
        )
        self.assertEqual(completed, [(False, None)])
        session.close()
        self.assertEqual(owner.released, [late])

    def test_closed_session_ignores_a_denied_late_acceptance(self):
        owner = _DeferredOwner()
        session = ModalEditLeaseSession(
            owner,
            "database",
            (ResourceRef("page", "42", 7),),
            "SetScaleDialog",
            event_bus=EventBus(),
        )
        session.close()
        session.accept_initial_lease(EditLeaseResult(False, "locked"))
        self.assertEqual(owner.released, [])

    def test_session_closed_while_submitting_releases_the_lease_it_gets_back(self):
        for outcome in ("not started", "raises"):
            with self.subTest(outcome=outcome):
                owner = _DeferredOwner()
                session = ModalEditLeaseSession(
                    owner,
                    "database",
                    (ResourceRef("page", "42", 7),),
                    "SetScaleDialog",
                    event_bus=EventBus(),
                )
                handle = _handle("draft-1")
                session.accept_initial_lease(EditLeaseResult(True, handle=handle))

                def submit(held, done, *, outcome=outcome, session=session):
                    session.close()
                    if outcome == "raises":
                        msg = "boom"
                        raise RuntimeError(msg)
                    return False

                if outcome == "raises":
                    with self.assertRaisesRegex(RuntimeError, "boom"):
                        session.submit_mutation(submit, lambda *args: None)
                else:
                    self.assertIs(
                        session.submit_mutation(submit, lambda *args: None), False
                    )
                self.assertEqual(owner.released, [handle])
                session.close()
                self.assertEqual(owner.released, [handle])


class ModalEditLeaseSessionStaleCompletionTests(unittest.TestCase):
    """A duplicate terminal delivery of one mutation must not act on the next."""

    @classmethod
    def setUpClass(cls):
        cls.app = _app()

    def test_duplicate_mutation_completion_does_not_report_again(self):
        owner = _DeferredOwner()
        session = ModalEditLeaseSession(
            owner,
            "database",
            (ResourceRef("page", "42", 7),),
            "SetScaleDialog",
            event_bus=EventBus(),
        )
        self.addCleanup(session.close)
        first = _handle("d1")
        session.accept_initial_lease(EditLeaseResult(True, handle=first))
        done_a = []
        completed_a = []
        completed_b = []
        session.submit_mutation(
            lambda held, done: done_a.append(done) or True,
            lambda success, value=None: completed_a.append((success, value)),
        )
        done_a[0](True, "a")
        self.assertEqual(completed_a, [(True, "a")])
        # The dialog starts the NEXT mutation on the lease it kept.
        done_b = []
        session.submit_mutation(
            lambda held, done: done_b.append((held, done)) or True,
            lambda success, value=None: completed_b.append((success, value)),
        )
        self.assertIs(done_b[0][0], first)
        # A duplicate terminal delivery of mutation A arrives while B is in flight.
        done_a[0](False, "stale")
        self.assertEqual(owner.requests, [])
        self.assertEqual(completed_a, [(True, "a")])
        self.assertEqual(completed_b, [])
        done_b[0][1](True, "b")
        self.assertEqual(owner.requests, [])
        self.assertEqual(completed_b, [(True, "b")])
        session.close()
        self.assertEqual(owner.released, [first])
