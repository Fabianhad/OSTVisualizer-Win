import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6 import QtWidgets

from ost_visualizer.domain.entities.workspace_state import (
    WorkspaceState,
)
from tests.helpers.workspace_state import InMemoryWorkspaceStateRepository


class _IconProvider:
    def set_window_icon(self, _window):
        pass


class _EventBus:
    def publish(self, *_args, **_call_options):
        pass


class _CountingWorkspaceStateRepository(InMemoryWorkspaceStateRepository):
    def __init__(self, state: WorkspaceState):
        super().__init__(state)
        self.saves = 0

    def save(self, state: WorkspaceState) -> None:
        super().save(state)
        self.saves += 1


def _app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
