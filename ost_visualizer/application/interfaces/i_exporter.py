from typing import Any, Protocol

from ...domain.entities.condition import Condition
from ...domain.entities.config import Config
from ...domain.entities.takeoff import Takeoff


class IExportStrategy(Protocol):
    @property
    def name(self) -> str: ...
    @property
    def extension(self) -> str: ...
    def get_dialog_title(self, page_count: int) -> str: ...
    def prepare_filename(self, bid_name: str, page_names: list[str]) -> str: ...
    def prepare_title(self, bid_name: str, page_names: list[str]) -> str | None: ...
    def get_export_options(
        self,
        config: Config,
        page_area_selections: dict[str, str | None] | None = None,
    ) -> dict[str, Any]: ...
    def execute_export(
        self,
        bid_conditions: dict[str, Condition],
        takeoffs: list[Takeoff],
        output_path: str,
        **export_options,
    ) -> bool: ...
