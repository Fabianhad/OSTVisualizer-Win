from typing import Protocol

from ..dtos.import_result import ImportResult


class IOspImporter(Protocol):
    def import_osp(
        self,
        osp_file_path: str,
        target_db_path: str,
        target_project_uid: str | None = None,
    ) -> ImportResult: ...
    def import_osp_mutation(
        self,
        osp_file_path: str,
        target_db_path: str,
        target_project_uid: str | None,
        recorder,
    ) -> dict[str, object]: ...
