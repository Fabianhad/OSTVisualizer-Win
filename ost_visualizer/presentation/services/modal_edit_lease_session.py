import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from PySide6 import QtWidgets

from ...application.dtos.collaboration_dtos import (
    EditLeaseHandle,
    EditLeaseLoss,
    EditLeaseResult,
    ResourceRef,
)
from ...application.events.app_events import AppEvents
from ...application.interfaces.i_event_bus import IEventBus
from ..texts import MODAL_EDIT_LEASE_SESSION_MESSAGE_THE_EDIT_WAS_CANCELLED_WHILE_THE

logger = logging.getLogger(__name__)


class IModalEditLeaseOwner(Protocol):
    def request_collaboration_edit(
        self,
        database_id: str,
        resources: tuple[ResourceRef, ...],
        callback,
        *,
        dependency_resources: tuple[ResourceRef, ...] = (),
        operation_id: str = "",
        owning_surface: str = "desktop",
    ) -> None: ...
    def end_collaboration_edit(self, handle: EditLeaseHandle) -> None: ...


@dataclass(frozen=True)
class LeaseLossRecovery:
    notify_lost_fn: Callable[[QtWidgets.QDialog], None]
    resources_fn: Callable[[], tuple[ResourceRef, ...]]
    target_is_current_fn: Callable[[], bool]


class ModalEditLeaseSession:
    def __init__(
        self,
        owner: IModalEditLeaseOwner,
        database_id: str,
        resources: tuple[ResourceRef, ...],
        operation_id: str,
        *,
        event_bus: IEventBus,
        dependency_resources: tuple[ResourceRef, ...] = (),
        owning_surface: str = "main-window-dialog",
        loss_recovery: LeaseLossRecovery | None = None,
    ) -> None:
        self._owner = owner
        self._database_id = database_id
        self._resources = resources
        self._dependency_resources = dependency_resources
        self._operation_id = operation_id
        self._owning_surface = owning_surface
        self._event_bus = event_bus
        self._handle: EditLeaseHandle | None = None
        self._in_flight: EditLeaseHandle | None = None
        self._lost_in_flight = False
        self._loss_recovery = loss_recovery
        self._awaits_recovery = False
        self._was_lost = False
        self._dialog: QtWidgets.QDialog | None = None
        self._closed = False
        self._event_bus.subscribe(AppEvents.EDIT_LEASE_LOST, self._on_edit_lease_lost)

    @property
    def lost_in_flight(self) -> bool:
        return self._lost_in_flight and not self._closed

    @property
    def was_lost(self) -> bool:
        return self._was_lost

    def bind_dialog(self, dialog: QtWidgets.QDialog) -> None:
        self._dialog = dialog

    def request_initial(self, completed) -> None:
        def resolved(result: EditLeaseResult) -> None:
            if self._closed:
                if result.handle is not None:
                    self._owner.end_collaboration_edit(result.handle)
                completed(
                    EditLeaseResult(
                        False,
                        MODAL_EDIT_LEASE_SESSION_MESSAGE_THE_EDIT_WAS_CANCELLED_WHILE_THE,
                    )
                )
                return
            if result.granted:
                self._handle = result.handle
            completed(result)

        self._request(resolved)

    def accept_initial_lease(self, result: EditLeaseResult) -> None:
        if not result.granted:
            return
        if self._closed:
            self._owner.end_collaboration_edit(result.handle)
            return
        self._handle = result.handle

    def submit_closing_mutation(self, submit, completed) -> bool:
        if self._closed or not self._awaits_recovery:
            return self.submit_mutation(submit, completed, closes_dialog=True)

        def resolved(result: EditLeaseResult) -> None:
            if self._closed:
                if result.handle is not None:
                    self._owner.end_collaboration_edit(result.handle)
                return
            if result.granted and not self._loss_recovery.target_is_current_fn():
                self._owner.end_collaboration_edit(result.handle)
                result = EditLeaseResult(False)
            if not result.granted:
                completed(False, None)
                self._notify_lost()
                return
            self._handle = result.handle
            self._awaits_recovery = False
            try:
                started = self.submit_mutation(submit, completed, closes_dialog=True)
            except Exception:
                logger.exception("The save could not be submitted after a lost lease")
                completed(False, None)
                self._notify_lost()
                return
            if not started:
                completed(False, None)

        self._request(resolved, self._loss_recovery.resources_fn())
        return True

    def submit_mutation(
        self, submit, completed, *, closes_dialog: bool = False
    ) -> bool:
        handle = self._handle
        if self._closed or handle is None:
            completed(False, None)
            if not self._closed and self._awaits_recovery:
                self._notify_lost()
            return False
        self._handle = None
        self._in_flight = handle
        synchronous_completion = None

        def finish_mutation(success: bool, value=None) -> None:
            self._in_flight = None
            if self._closed:
                self._owner.end_collaboration_edit(handle)
                return
            if self._lost_in_flight:
                self._lost_in_flight = False
                if self._loss_recovery is not None:
                    self._awaits_recovery = True
                    completed(success, value)
                    if not (success and closes_dialog):
                        self._notify_lost()
                    return
                completed(False, None)
                if self._dialog is not None:
                    self._dialog.reject()
                return
            self._handle = handle
            completed(success, value)

        submitting = True
        completion_delivered = False

        def mutation_completed(success: bool, value=None) -> None:
            nonlocal synchronous_completion, completion_delivered
            if completion_delivered:
                return
            completion_delivered = True
            if submitting:
                synchronous_completion = (success, value)
                return
            finish_mutation(success, value)

        try:
            started = submit(handle, mutation_completed)
        except BaseException:
            self._restore_handle(handle)
            raise
        submitting = False
        if not started:
            self._restore_handle(handle)
            if synchronous_completion is not None:
                completed(*synchronous_completion)
            return False
        if synchronous_completion is not None:
            finish_mutation(*synchronous_completion)
        return True

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._event_bus.unsubscribe(
            AppEvents.EDIT_LEASE_LOST,
            self._on_edit_lease_lost,
        )
        handle = self._handle
        self._handle = None
        if handle is not None:
            self._owner.end_collaboration_edit(handle)

    def _on_edit_lease_lost(self, loss: EditLeaseLoss) -> None:
        in_flight = self._in_flight
        if (
            not self._closed
            and in_flight is not None
            and loss.database_id == in_flight.database_id
            and loss.runtime_generation == in_flight.runtime_generation
            and loss.draft_id == in_flight.draft_id
        ):
            self._lost_in_flight = True
            self._was_lost = True
            return
        handle = self._handle
        if (
            self._closed
            or handle is None
            or loss.database_id != handle.database_id
            or loss.runtime_generation != handle.runtime_generation
            or loss.draft_id != handle.draft_id
        ):
            return
        self._handle = None
        self._was_lost = True
        if self._loss_recovery is not None:
            self._awaits_recovery = True
            self._notify_lost()
            return
        if self._dialog is not None:
            self._dialog.reject()

    def _notify_lost(self) -> None:
        if self._dialog is not None:
            self._loss_recovery.notify_lost_fn(self._dialog)

    def _restore_handle(self, handle: EditLeaseHandle) -> None:
        self._in_flight = None
        if self._closed:
            self._owner.end_collaboration_edit(handle)
            return
        if self._lost_in_flight:
            self._lost_in_flight = False
            if self._loss_recovery is not None:
                self._awaits_recovery = True
                self._notify_lost()
            return
        self._handle = handle

    def _request(
        self, callback, resources: tuple[ResourceRef, ...] | None = None
    ) -> None:
        self._owner.request_collaboration_edit(
            self._database_id,
            self._resources if resources is None else resources,
            callback,
            dependency_resources=self._dependency_resources,
            operation_id=self._operation_id,
            owning_surface=self._owning_surface,
        )
