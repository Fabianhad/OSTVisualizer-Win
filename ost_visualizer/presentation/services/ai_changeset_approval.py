import contextlib
import logging
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from PySide6 import QtCore, QtWidgets
from shiboken6 import isValid

from ...application.dtos.ai_changeset_write_dtos import AppliedChangeset
from ...domain.entities.ai_changeset import (
    PAGE_DRAWING_PREFIX,
    STATUS_APPLIED,
    STATUS_APPLYING,
    STATUS_FAILED,
    STATUS_REJECTED,
    AiChangeset,
    ChangesetError,
)
from ..dialogs.ai_changeset_review_dialog import (
    REVIEW_DIALOG_TITLE,
    AiChangesetReviewDialog,
)
from ..texts import (
    AI_CHANGESET_APPROVAL_MESSAGE_THE_CHANGE_COULD_NOT_BE_APPLIED,
    AI_CHANGESET_APPROVAL_MESSAGE_THE_CHANGESET_COULD_NOT_BE_APPLIED,
)
from ..utils.messagebox import (
    log_user_notice,
)

logger = logging.getLogger(__name__)
APPLY_RAISED_MESSAGE = AI_CHANGESET_APPROVAL_MESSAGE_THE_CHANGE_COULD_NOT_BE_APPLIED


@dataclass(frozen=True)
class ApplyOutcome:
    success: bool
    record: AppliedChangeset | None
    message: str = ""
    code: str = ""


class DrawingCheck(QtCore.QObject):
    _finished = QtCore.Signal(object, object)

    def __init__(
        self,
        get_changeset: Callable[[str], AiChangeset],
        plan_drawings: Callable[
            [str, str, tuple[str, ...]], Callable[[], Mapping[str, str]]
        ],
        parent: QtCore.QObject | None = None,
    ):
        super().__init__(parent)
        self._get_changeset = get_changeset
        self._plan_drawings = plan_drawings
        self._closed = False
        self._finished.connect(self._deliver, QtCore.Qt.ConnectionType.QueuedConnection)

    def __call__(self, uid: str, done: Callable[[Mapping[str, str]], None]) -> None:
        try:
            threading.Thread(
                target=self._look_up,
                args=(self._plan(uid), done),
                name="ai-drawing-check",
                daemon=True,
            ).start()
        except Exception as exc:
            logger.warning("AI drawing check not started: %s", type(exc).__name__)
            self._finished.emit(done, {})

    def cleanup(self) -> None:
        self._closed = True

    def _plan(self, uid: str) -> Callable[[], Mapping[str, str]]:
        changeset = self._get_changeset(uid)
        return self._plan_drawings(
            changeset.database_id,
            changeset.bid_uid,
            tuple(
                resource
                for resource, _token in changeset.base_tokens
                if resource.startswith(PAGE_DRAWING_PREFIX)
            ),
        )

    def _look_up(
        self,
        look_up: Callable[[], Mapping[str, str]],
        done: Callable[[Mapping[str, str]], None],
    ) -> None:
        drawings = {}
        try:
            drawings = look_up()
        except Exception as exc:
            logger.warning("AI drawing check failed: %s", type(exc).__name__)
        try:
            self._finished.emit(done, drawings)
        except RuntimeError:
            logger.info("AI drawing check finished after the window closed")

    def _deliver(
        self, done: Callable[[Mapping[str, str]], None], drawings: Mapping[str, str]
    ) -> None:
        if not self._closed:
            done(drawings)


class AiChangesetApprovalController(QtCore.QObject):
    changeset_finished = QtCore.Signal(str, str)

    def __init__(
        self,
        store,
        applier,
        preview,
        is_sql: Callable[[str], bool],
        parent_widget: Callable[[], QtWidgets.QWidget | None] = lambda: None,
        parent: QtCore.QObject | None = None,
        check_drawings: DrawingCheck | None = None,
    ):
        super().__init__(parent)
        self._check_drawings = check_drawings
        self._checks: dict[str, AiChangesetReviewDialog] = {}
        self._store = store
        self._applier = applier
        self._preview = preview
        self._is_sql = is_sql
        self._parent_widget = parent_widget
        self._dialogs: dict[str, AiChangesetReviewDialog] = {}
        self._errors: dict[str, str] = {}

    def dialog_for(self, uid: str) -> AiChangesetReviewDialog | None:
        dialog = self._dialogs.get(uid)
        if dialog is None or not isValid(dialog):
            return None
        return dialog

    def last_error(self, uid: str) -> str:
        return self._errors.get(uid, "")

    def on_apply_requested(self, uid: str) -> None:
        try:
            changeset = self._store.get(uid)
        except ChangesetError as exc:
            logger.info("AI changeset request ignored: %s", exc.code)
            return
        dialog = self.dialog_for(uid)
        if dialog is None:
            dialog = AiChangesetReviewDialog(
                changeset,
                bool(self._is_sql(changeset.database_id)),
                self._parent_widget(),
            )
            dialog.accept_requested.connect(lambda uid=uid: self.accept(uid))
            dialog.reject_requested.connect(lambda uid=uid: self.reject(uid))
            dialog.assumption_accepted.connect(
                lambda assumption_uid, uid=uid: self._accept_assumption(
                    uid, assumption_uid
                )
            )
            dialog.assumption_overridden.connect(
                lambda assumption_uid, value, uid=uid: self._override_assumption(
                    uid, assumption_uid, value
                )
            )
            dialog.finished.connect(lambda _result, uid=uid: self._forget(uid))
            self._dialogs[uid] = dialog
        else:
            dialog.refresh(
                changeset,
                keep_confirmed=changeset.revision == dialog.shown_revision,
            )
        self._preview.show(changeset)
        dialog.show()
        dialog.raise_()

    def accept(self, uid: str) -> None:
        revision = self._shown_revision(uid)
        confirmed = self._confirmed_outlines(uid)
        if self._check_drawings is None:
            self._approve(uid, revision, confirmed, None)
            return
        dialog = self.dialog_for(uid)
        if dialog is None:
            self._approve(uid, revision, confirmed, {})
            return
        if uid in self._checks:
            return
        self._checks[uid] = dialog
        dialog.set_checking(True)

        def checked(drawings: Mapping[str, str]) -> None:
            if self._checks.get(uid) is not dialog:
                return
            del self._checks[uid]
            dialog.set_checking(False)
            self._approve(uid, revision, confirmed, drawings)

        self._check_drawings(uid, checked)

    def _approve(
        self,
        uid: str,
        revision: int | None,
        confirmed: tuple[str, ...],
        drawings: Mapping[str, str] | None,
    ) -> None:
        try:
            changeset = self._store.approve(uid, revision, confirmed, drawings)
        except ChangesetError as exc:
            self._report(uid, exc.message, refresh=True)
            return
        try:
            self._applier.apply(
                changeset, lambda outcome, uid=uid: self._applied(uid, outcome)
            )
        except Exception as exc:
            logger.exception("AI changeset apply raised: %s", type(exc).__name__)
            if self._store.get(uid).status == STATUS_APPLYING:
                self._applied(
                    uid,
                    ApplyOutcome(False, None, APPLY_RAISED_MESSAGE, "apply_failed"),
                )

    def reject(self, uid: str) -> None:
        try:
            self._store.reject(uid)
        except ChangesetError as exc:
            self._report(uid, exc.message)
            return
        self._close(uid)
        self.changeset_finished.emit(uid, STATUS_REJECTED)

    def cleanup(self) -> None:
        if self._check_drawings is not None:
            self._check_drawings.cleanup()
        for uid in list(self._dialogs):
            self._close(uid)
        self._preview.clear()

    def _applied(self, uid: str, outcome: ApplyOutcome) -> None:
        if outcome.success and outcome.record is not None:
            self._store.mark_applied(uid, outcome.record)
            self._close(uid)
            self.changeset_finished.emit(uid, STATUS_APPLIED)
            return
        self._store.mark_failed(uid, outcome.code)
        self._report(
            uid,
            outcome.message
            or AI_CHANGESET_APPROVAL_MESSAGE_THE_CHANGESET_COULD_NOT_BE_APPLIED,
        )
        self.changeset_finished.emit(uid, STATUS_FAILED)

    def _accept_assumption(self, uid: str, assumption_uid: str) -> None:
        revision = self._shown_revision(uid)
        self._update(
            uid, lambda: self._store.accept_assumption(uid, assumption_uid, revision)
        )

    def _override_assumption(self, uid: str, assumption_uid: str, value: str) -> None:
        revision = self._shown_revision(uid)
        self._update(
            uid,
            lambda: self._store.override_assumption(
                uid, assumption_uid, value, revision
            ),
        )

    def _shown_revision(self, uid: str) -> int | None:
        dialog = self.dialog_for(uid)
        return None if dialog is None else dialog.shown_revision

    def _confirmed_outlines(self, uid: str) -> tuple[str, ...]:
        dialog = self.dialog_for(uid)
        return () if dialog is None else dialog.confirmed_outlines

    def _update(self, uid: str, change: Callable[[], AiChangeset]) -> None:
        try:
            changeset = change()
        except ChangesetError as exc:
            self._report(uid, exc.message, refresh=True)
            return
        dialog = self.dialog_for(uid)
        if dialog is not None:
            dialog.refresh(changeset, keep_confirmed=True)
            dialog.show_error("")

    def _report(self, uid: str, message: str, refresh: bool = False) -> None:
        self._errors[uid] = message
        if message:
            log_user_notice(logging.WARNING, REVIEW_DIALOG_TITLE, message)
        dialog = self.dialog_for(uid)
        if dialog is None:
            return
        if refresh:
            with contextlib.suppress(ChangesetError):
                dialog.refresh(self._store.get(uid))
        dialog.show_error(message)

    def _close(self, uid: str) -> None:
        dialog = self.dialog_for(uid)
        if dialog is not None:
            dialog.close()
        self._forget(uid)

    def _forget(self, uid: str) -> None:
        self._checks.pop(uid, None)
        dialog = self._dialogs.pop(uid, None)
        if dialog is not None and isValid(dialog):
            dialog.deleteLater()
        remaining = next(reversed(self._dialogs), None)
        if remaining is None:
            self._preview.clear()
            return
        try:
            self._preview.show(self._store.get(remaining))
        except ChangesetError:
            self._preview.clear()


class AiChangesetPlanPreview:
    def __init__(self, plan_view: Callable[[], object]):
        self._plan_view = plan_view

    def show(self, changeset: AiChangeset) -> None:
        plan_view = self._plan_view()
        if plan_view is None:
            return
        page_uid = plan_view.current_page_uid
        rings = []
        for takeoff in changeset.takeoffs:
            if takeoff.page_uid == page_uid:
                rings.append(takeoff.polygon)
                rings.extend(takeoff.holes)
        plan_view.set_ai_preview(page_uid, rings)

    def clear(self) -> None:
        plan_view = self._plan_view()
        if plan_view is not None:
            plan_view.clear_ai_preview()
