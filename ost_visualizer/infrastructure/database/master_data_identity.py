from __future__ import annotations

from typing import TYPE_CHECKING, TypeAlias

from ...domain.entities.identity_refs import ItemUse, shortened_name
from ...shared.texts import (
    MASTER_DATA_IDENTITY_MESSAGE_CANNOT_DELETE_BECAUSE_IT_IS_USED_BY,
    MASTER_DATA_IDENTITY_MESSAGE_CONTAINS_DUPLICATE_UID_AUTHORITATIVE_MASTER_DATA,
    MASTER_DATA_IDENTITY_MESSAGE_HAS_NO_ROW_FOR_UID_THE,
    MASTER_DATA_IDENTITY_MESSAGE_IMPORTED_MASTER_DATA_IDENTITY_IS_AMBIGUOUS,
)
from ..errors import (
    boolean_values_are_not_valid_master,
    unsupported_master_data_identifier,
)
from .sql_text import bracketed

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

MasterDataCandidateIndex: TypeAlias = dict[str, list[str]]


_REQUIRE_EXISTING_UNIQUE_MASTER_DATA_UID_SQL = "SELECT [UID] FROM {table} WHERE [UID]=?"


class AmbiguousMasterDataIdentityError(RuntimeError):
    """A weak import identity matched more than one master-data record."""


class DuplicateMasterDataUidError(RuntimeError):
    """A master-data table contains more than one row for an authoritative UID."""


class MissingMasterDataIdentityError(RuntimeError):
    """A referenced authoritative master-data record does not exist."""


class MissingMasterDataRowsError(RuntimeError):
    """Edited master-data rows no longer exist, so the save was refused."""


class ItemInUseError(RuntimeError):
    @classmethod
    def for_uses(cls, uses: Iterable[ItemUse]) -> ItemInUseError:
        return cls(
            "\n".join(
                MASTER_DATA_IDENTITY_MESSAGE_CANNOT_DELETE_BECAUSE_IT_IS_USED_BY.format(
                    name=shortened_name(use.name), users=use.users_text()
                )
                for use in uses
            )
        )


def require_unique_master_data_uids(uid_values: Iterable[object], table: str) -> None:
    seen: set[str] = set()
    for raw_uid in uid_values:
        uid = "" if raw_uid is None else str(raw_uid)
        if uid in seen:
            raise DuplicateMasterDataUidError(
                MASTER_DATA_IDENTITY_MESSAGE_CONTAINS_DUPLICATE_UID_AUTHORITATIVE_MASTER_DATA.format(
                    table=table, uid=uid
                )
            )
        seen.add(uid)


def require_existing_unique_master_data_uid(
    cursor, table: str, uid: int, *, table_sql: str | None = None
) -> None:
    cursor.execute(
        _REQUIRE_EXISTING_UNIQUE_MASTER_DATA_UID_SQL.format(
            table=table_sql or bracketed(table)
        ),
        uid,
    )
    rows = cursor.fetchall()
    require_unique_master_data_uids((row[0] for row in rows), table)
    if not rows:
        raise MissingMasterDataIdentityError(
            MASTER_DATA_IDENTITY_MESSAGE_HAS_NO_ROW_FOR_UID_THE.format(
                table=table, uid=uid
            )
        )


def require_optional_existing_unique_master_data_uid(
    cursor,
    table: str,
    value: object,
    *,
    table_sql: str | None = None,
) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise boolean_values_are_not_valid_master()
    if isinstance(value, int):
        uid = value
    elif isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return None
        uid = int(stripped)
    else:
        raise unsupported_master_data_identifier(type(value).__name__)
    require_existing_unique_master_data_uid(cursor, table, uid, table_sql=table_sql)
    return uid


def master_data_identity_key(table: str, column: str, value: object) -> str:
    text = "" if value is None else str(value)
    if table == "CdnTypes" and column == "Name":
        return text.strip().lower()
    return text


def build_master_data_candidate_index(
    rows: Iterable[tuple[object, object]],
    table: str,
    column: str,
) -> MasterDataCandidateIndex:
    source_rows = list(rows)
    require_unique_master_data_uids((row[0] for row in source_rows), table)
    result: MasterDataCandidateIndex = {}
    for raw_uid, raw_value in source_rows:
        add_master_data_candidate(
            result,
            master_data_identity_key(table, column, raw_value),
            "" if raw_uid is None else str(raw_uid),
        )
    return result


def add_master_data_candidate(
    candidates: MasterDataCandidateIndex,
    key: str,
    uid: str,
) -> None:
    matching = candidates.setdefault(key, [])
    if uid not in matching:
        matching.append(uid)


def resolve_master_data_candidate(
    candidates: MasterDataCandidateIndex,
    key: str,
    identity_label: str,
) -> str | None:
    matching = candidates.get(key, [])
    if len(matching) > 1:
        joined = ", ".join(sorted(matching))
        raise AmbiguousMasterDataIdentityError(
            MASTER_DATA_IDENTITY_MESSAGE_IMPORTED_MASTER_DATA_IDENTITY_IS_AMBIGUOUS.format(
                identity_label=identity_label, joined=joined
            )
        )
    return matching[0] if matching else None


def require_unambiguous_incoming_identities(
    rows: Iterable[Mapping[str, object]],
    identity_key: Callable[[Mapping[str, object]], str],
    identity_label: str,
    *,
    ignore_empty: bool = False,
) -> None:
    candidates: MasterDataCandidateIndex = {}
    for position, row in enumerate(rows, start=1):
        key = identity_key(row)
        if ignore_empty and not key:
            continue
        raw_uid = row.get("UID")
        source_identity = (
            str(raw_uid) if raw_uid not in (None, "") else f"source row {position}"
        )
        add_master_data_candidate(candidates, key, source_identity)
    for key in candidates:
        resolve_master_data_candidate(candidates, key, identity_label)
