import logging
from copy import deepcopy

from ...shared.texts import (
    WORKSPACE_STATE_LOG_KEPT,
    WORKSPACE_STATE_LOG_NO_COPY_COULD_BE_KEPT,
    WORKSPACE_STATE_LOG_REPLACED,
)
from ..entities.workspace_state import WorkspaceState
from ..repositories.i_workspace_state_repository import IWorkspaceStateRepository


class WorkspaceStateAggregate:
    def __init__(
        self,
        repository: IWorkspaceStateRepository,
        logger: logging.Logger | None = None,
    ):
        self.logger = logger or logging.getLogger(__name__)
        self.repository = repository
        self._state = WorkspaceState()
        self._load_state()

    def _load_state(self) -> None:
        try:
            self._state = self.repository.load()
        except FileNotFoundError:
            self._state = WorkspaceState()
        except ValueError as exc:
            self.keep_unreadable([str(exc)])
            self._state = WorkspaceState()
        except OSError as exc:
            self._log_unreadable_state(exc)
            self._state = WorkspaceState()

    def keep_unreadable(self, reasons: list[str]) -> None:
        try:
            kept = WORKSPACE_STATE_LOG_KEPT.format(name=self.repository.keep_aside())
        except OSError as exc:
            kept = WORKSPACE_STATE_LOG_NO_COPY_COULD_BE_KEPT.format(error=exc)
        self.logger.warning(WORKSPACE_STATE_LOG_REPLACED, "; ".join(reasons), kept)

    def _log_unreadable_state(self, error: OSError) -> None:
        self.logger.error("Error reading workspace state: %s", error)

    def _log_state_save_failure(self, error: OSError) -> None:
        self.logger.error("Error saving workspace state: %s", error)

    def _save_state(self) -> None:
        try:
            self.repository.save(self._state)
        except OSError as exc:
            self._log_state_save_failure(exc)
            raise

    @property
    def state(self) -> WorkspaceState:
        return deepcopy(self._state)

    def update_state(self, state: WorkspaceState) -> None:
        self._state = deepcopy(state)
        self._save_state()

    def reload(self) -> None:
        self._load_state()
