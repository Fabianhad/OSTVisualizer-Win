import logging
from pathlib import Path

from ....domain.entities.workspace_state import WorkspaceState
from ....domain.repositories.i_workspace_state_repository import (
    IWorkspaceStateRepository,
)
from ...app_paths import get_app_data_dir
from .json_repository_base import JsonRepositoryBase


class JsonWorkspaceStateRepository(JsonRepositoryBase, IWorkspaceStateRepository):
    def __init__(
        self,
        workspace_state_path: Path | None = None,
        logger: logging.Logger | None = None,
    ):
        path = workspace_state_path or (get_app_data_dir() / "workspace_state.json")
        super().__init__(path, "workspace state", logger)
        self._loaded = b""

    def load(self) -> WorkspaceState:
        self._loaded = self._read_content()
        return WorkspaceState.from_dict(self._parse_json_object(self._loaded))

    def keep_aside(self) -> str:
        return self._keep_unreadable_copy(self._loaded)

    def save(self, workspace_state: WorkspaceState) -> None:
        self._save_json(workspace_state.to_dict())
