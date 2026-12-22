import contextlib
import logging
import uuid
from pathlib import Path

from ....domain.entities.workspace_state import WorkspaceState
from ....domain.repositories.i_workspace_state_repository import (
    IWorkspaceStateRepository,
)
from ...app_paths import get_app_data_dir
from ...errors import invalid_json
from .json_repository_base import JsonRepositoryBase


class JsonWorkspaceStateRepository(JsonRepositoryBase, IWorkspaceStateRepository):
    def __init__(
        self,
        workspace_state_path: Path | None = None,
        logger: logging.Logger | None = None,
    ):
        path = workspace_state_path or (get_app_data_dir() / "workspace_state.json")
        super().__init__(path, "workspace state", logger)
        self.workspace_state_path = path
        self._loaded = b""

    def load(self) -> WorkspaceState:
        with contextlib.suppress(OSError):
            self._loaded = self.workspace_state_path.read_bytes()
        data = self._load_json()
        if not isinstance(data, dict):
            raise invalid_json(self.workspace_state_path)
        return WorkspaceState.from_dict(data)

    def keep_aside(self) -> str:
        path = self.workspace_state_path
        target = path.with_name(
            f"{path.stem}.unreadable-{uuid.uuid4().hex[:12]}{path.suffix}"
        )
        target.write_bytes(self._loaded)
        return target.name

    def save(self, workspace_state: WorkspaceState) -> None:
        self._save_json(workspace_state.to_dict())
