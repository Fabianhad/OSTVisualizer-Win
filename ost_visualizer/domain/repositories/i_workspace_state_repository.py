from pathlib import Path
from typing import Protocol

from ..entities.workspace_state import WorkspaceState


class UnreadableWorkspacePartsError(ValueError):
    def __init__(self, parts: tuple[str, ...], readable: WorkspaceState) -> None:
        super().__init__(", ".join(parts))
        self.readable = readable


class IWorkspaceStateRepository(Protocol):
    workspace_state_path: Path

    def load(self) -> WorkspaceState: ...
    def save(self, workspace_state: WorkspaceState) -> None: ...
    def keep_aside(self) -> str: ...
