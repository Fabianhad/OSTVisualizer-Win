from collections.abc import Callable
from pathlib import Path
from typing import Protocol


class IDatabaseCreator(Protocol):
    def create_database(
        self,
        db_path: Path,
        name: str,
        progress_callback: Callable[[str], None] | None = None,
    ) -> bool: ...
