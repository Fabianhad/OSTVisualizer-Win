from typing import Protocol

from ..dtos.import_result import ImportResult


class IOstImporter(Protocol):
    def import_ost(
        self,
        ost_file_path: str,
        target_db_path: str,
        target_project_uid: str | None = None,
    ) -> ImportResult: ...
    def import_ost_mutation(
        self,
        ost_file_path: str,
        target_db_path: str,
        target_project_uid: str | None,
        recorder,
    ) -> dict[str, object]: ...
