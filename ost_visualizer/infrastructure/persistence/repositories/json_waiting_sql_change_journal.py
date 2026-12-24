from __future__ import annotations

import contextlib
import hashlib
import threading
import uuid
from typing import TYPE_CHECKING

from ....application.dtos.collaboration_dtos import ConcurrencyToken, ResourceRef
from ....application.dtos.waiting_sql_change_dtos import (
    WaitingSqlChange,
    WaitingSqlChangeJournal,
)
from ....application.interfaces.i_waiting_sql_change_journal import (
    IWaitingSqlChangeJournal,
)
from ...app_paths import get_app_data_dir
from ...errors import waiting_sql_change_journal_data
from .json_repository_base import JsonSqlJournalBase

if TYPE_CHECKING:
    from pathlib import Path

_FORMAT_VERSION = 1
_RESOURCE_PARTS = 3
_VERSION_PARTS = 2
_CHANGE_FIELDS = frozenset(
    {
        "operation_id",
        "mutation_type",
        "owning_surface",
        "bid_uid",
        "page_uid",
        "resources",
        "dependency_resources",
        "payload",
        "base_versions",
        "saved_at",
    }
)


class JsonWaitingSqlChangeJournal(IWaitingSqlChangeJournal):
    def __init__(self, folder: Path | None = None, logger=None) -> None:
        self._folder = folder or get_app_data_dir()
        self._logger = logger
        self._lock = threading.Lock()

    def load(self, database_id: str) -> WaitingSqlChangeJournal | None:
        with self._lock:
            try:
                data = self._repository(database_id)._load_json_when_free()
            except FileNotFoundError:
                return None
            return _journal_from_dict(data)

    def save(self, journal: WaitingSqlChangeJournal) -> None:
        with self._lock:
            if not journal.changes:
                self._repository(journal.database_id)._remove_file()
                return
            self._repository(journal.database_id)._save_json(_journal_to_dict(journal))

    def remove(self, database_id: str) -> None:
        with self._lock:
            self._repository(database_id)._remove_file()

    def keep_aside(self, database_id: str) -> str:
        with self._lock:
            path = self._path(database_id)
            target = path.with_name(
                f"{path.stem}.unreadable-{uuid.uuid4().hex[:12]}{path.suffix}"
            )
            with contextlib.suppress(FileNotFoundError):
                path.rename(target)
                return target.name
            return ""

    def _path(self, database_id: str) -> Path:
        key = hashlib.sha256(database_id.encode("utf-8")).hexdigest()[:16]
        return self._folder / f"waiting_sql_changes-{key}.json"

    def _repository(self, database_id: str) -> JsonSqlJournalBase:
        return JsonSqlJournalBase(
            self._path(database_id), "waiting SQL changes", self._logger
        )


def _resource_to_list(resource: ResourceRef) -> list:
    return [resource.resource_type, resource.resource_id, resource.bid_uid]


def _resource_from_list(value) -> ResourceRef:
    if (
        not isinstance(value, list)
        or len(value) != _RESOURCE_PARTS
        or not all(isinstance(part, str) and part for part in value[:2])
        or not (value[2] is None or type(value[2]) is int)
    ):
        raise waiting_sql_change_journal_data()
    return ResourceRef(value[0], value[1], value[2])


def _journal_to_dict(journal: WaitingSqlChangeJournal) -> dict:
    return {
        "version": _FORMAT_VERSION,
        "database_id": journal.database_id,
        "database_guid": journal.database_guid,
        "changes": [
            {
                "operation_id": change.operation_id,
                "mutation_type": change.mutation_type,
                "owning_surface": change.owning_surface,
                "bid_uid": change.bid_uid,
                "page_uid": change.page_uid,
                "resources": [_resource_to_list(item) for item in change.resources],
                "dependency_resources": [
                    _resource_to_list(item) for item in change.dependency_resources
                ],
                "payload": change.payload,
                "base_versions": [
                    [_resource_to_list(resource), token]
                    for resource, token in change.base_versions
                ],
                "saved_at": change.saved_at,
            }
            for change in journal.changes
        ],
    }


def _journal_from_dict(data) -> WaitingSqlChangeJournal:
    if (
        not isinstance(data, dict)
        or set(data) != {"version", "database_id", "database_guid", "changes"}
        or data["version"] != _FORMAT_VERSION
        or not isinstance(data["database_id"], str)
        or not isinstance(data["database_guid"], str)
        or not isinstance(data["changes"], list)
    ):
        raise waiting_sql_change_journal_data()
    return WaitingSqlChangeJournal(
        database_id=data["database_id"],
        database_guid=data["database_guid"],
        changes=tuple(_change_from_dict(item) for item in data["changes"]),
    )


def _change_from_dict(item) -> WaitingSqlChange:
    if not isinstance(item, dict) or set(item) != _CHANGE_FIELDS:
        raise waiting_sql_change_journal_data()
    texts = ("operation_id", "mutation_type", "owning_surface", "page_uid")
    if not all(isinstance(item[name], str) for name in texts):
        raise waiting_sql_change_journal_data()
    try:
        uuid.UUID(item["operation_id"])
    except ValueError as exc:
        raise waiting_sql_change_journal_data() from exc
    if not (item["bid_uid"] is None or type(item["bid_uid"]) is int):
        raise waiting_sql_change_journal_data()
    if type(item["saved_at"]) not in {int, float}:
        raise waiting_sql_change_journal_data()
    try:
        saved_at = float(item["saved_at"])
    except OverflowError as exc:
        raise waiting_sql_change_journal_data() from exc
    lists = ("resources", "dependency_resources", "base_versions")
    if not all(isinstance(item[name], list) for name in lists):
        raise waiting_sql_change_journal_data()
    base_versions = []
    for entry in item["base_versions"]:
        if not isinstance(entry, list) or len(entry) != _VERSION_PARTS:
            raise waiting_sql_change_journal_data()
        resource, token = entry
        if not isinstance(token, str):
            raise waiting_sql_change_journal_data()
        try:
            ConcurrencyToken(bytes.fromhex(token))
        except ValueError as exc:
            raise waiting_sql_change_journal_data() from exc
        base_versions.append((_resource_from_list(resource), token))
    return WaitingSqlChange(
        operation_id=item["operation_id"],
        mutation_type=item["mutation_type"],
        owning_surface=item["owning_surface"],
        bid_uid=item["bid_uid"],
        page_uid=item["page_uid"],
        resources=tuple(_resource_from_list(value) for value in item["resources"]),
        dependency_resources=tuple(
            _resource_from_list(value) for value in item["dependency_resources"]
        ),
        payload=item["payload"],
        base_versions=tuple(base_versions),
        saved_at=saved_at,
    )
