from ....domain.entities.layer import normalize_layer_name
from ....shared.texts import (
    LAYER_OPERATIONS_MESSAGE_THE_BULK_LAYER_VISIBILITY_UPDATE_AFFECTED,
    LAYER_OPERATIONS_MESSAGE_THE_BULK_LAYER_VISIBILITY_UPDATE_COULD,
)
from ...database.bid_owned_identity import (
    BID_OWNED_IDENTITY_QUERY_CHUNK_SIZE,
    require_existing_unique_bid_owned_uid_matches,
    require_single_bid_scope_for_uids,
    require_unique_bid_owned_uid_matches,
)
from ...parsers.utils.parser import decode_value
from ..schema_contract import DEFAULT_LAYER_ROWS
from .constants import LAYER_REFERENCE_TABLES
from .identity_allocation import AccessIdentityAllocationMixin
from .shown_name import require_shown_name

_SWAPPED_LAYER_COUNT = 2


BUILT_IN_DEFAULT_LAYER_UIDS = range(1, len(DEFAULT_LAYER_ROWS) + 1)


_DEFAULT_LAYER_UPDATE_MATCHED_SQL = (
    "SELECT [UID] FROM [BidLayers] WHERE [UID] = ? AND [IsTemplate] <> 0 AND "
    "{assignment}"
)
_DELETE_LAYER_SELECT_SQL = (
    "SELECT {select_cols_sql} FROM [BidLayers] WHERE {where_parts_sql}"
)
_DELETE_DEFAULT_LAYER_SQL = (
    "SELECT {select_cols_sql} FROM [BidLayers] WHERE [UID] = ? AND [IsTemplate] <> 0"
)
_READ_LAYER_SETTINGS_SQL = (
    "SELECT [UID], [Show] FROM [BidLayers] WHERE [UID] IN ({placeholders})"
)
_UPDATE_ALL_LAYERS_SHOW_SELECT_SQL = (
    "SELECT [UID] FROM [BidLayers] WHERE [UID] IN ({placeholders}) AND "
    "([BidUID] = ?{template_filter})"
)
_UPDATE_ALL_LAYERS_SHOW_SELECT_2_SQL = (
    "SELECT [UID] FROM [BidLayers] WHERE [UID] IN ({placeholders}) AND [BidUID] = ?"
)
_UPDATE_ALL_LAYERS_SHOW_UPDATE_SQL = (
    "UPDATE [BidLayers] SET [Show] = ? WHERE [UID] IN ({placeholders}) AND [BidUID] = ?"
)
_UPDATE_ALL_LAYERS_SHOW_SELECT_3_SQL = (
    "SELECT [UID] FROM [BidLayers] WHERE [UID] IN ({placeholders}) AND "
    "[Show] = ? AND [BidUID] = ?"
)
_UPDATE_LAYER_NAME_UPDATE_SQL = (
    "UPDATE [BidLayers] SET [Name] = ? WHERE {where_parts_sql}"
)
_UPDATE_LAYER_NAME_SELECT_SQL = (
    "SELECT [UID] FROM [BidLayers] WHERE {where_parts_sql} AND [Name] = ?"
)


def _default_layer_update_matched(
    cursor, assignment: str, value, layer_uid: int
) -> bool:
    if cursor.rowcount >= 0:
        return bool(cursor.rowcount)
    cursor.execute(
        _DEFAULT_LAYER_UPDATE_MATCHED_SQL.format(assignment=assignment),
        layer_uid,
        value,
    )
    return cursor.fetchone() is not None


def _is_locked_built_in_default_layer(cursor, schema, layer_uid: int) -> bool:
    if layer_uid not in BUILT_IN_DEFAULT_LAYER_UIDS:
        return False
    if not schema.column_exists("BidLayers", "IsLocked"):
        return False
    cursor.execute(
        "SELECT [UID] FROM [BidLayers] "
        "WHERE [UID] = ? AND [IsTemplate] <> 0 AND [IsLocked] <> 0",
        layer_uid,
    )
    return cursor.fetchone() is not None


def _is_shared_locked_template_row(cursor, schema, layer_uids, bid_uid) -> bool:
    if not (
        schema.column_exists("BidLayers", "IsTemplate")
        and schema.column_exists("BidLayers", "IsLocked")
    ):
        return False
    for layer_uid in layer_uids:
        cursor.execute(
            "SELECT [BidUID] FROM [BidLayers] "
            "WHERE [UID] = ? AND [IsTemplate] <> 0 AND [IsLocked] <> 0",
            int(layer_uid),
        )
        row = cursor.fetchone()
        if row is not None and (bid_uid is None or str(row[0]) != str(bid_uid)):
            return True
    return False


def _with_layers_shown_as_one(cursor, bid_uid: int, layer_uids: list[int]) -> list[int]:
    cursor.execute("SELECT [UID], [Name] FROM [BidLayers] WHERE [BidUID] = ?", bid_uid)
    names = {
        int(row[0]): normalize_layer_name(decode_value(row[1]))
        for row in cursor.fetchall()
    }
    shown_names = {names[uid] for uid in layer_uids}
    return [uid for uid, name in names.items() if name in shown_names]


class LayerOperationsMixin(AccessIdentityAllocationMixin):
    def update_layer_show(
        self,
        db_path: str,
        layer_uid: str,
        show: bool,
        *,
        bid_uid: str | None = None,
    ) -> bool:
        show_value = -1 if show else 0
        with self._connection(db_path) as conn:
            schema = self._schema(conn)
            self._require_write_columns(schema, "BidLayers", ("UID", "Show"))
            cursor = conn.cursor()
            owner_uid = require_single_bid_scope_for_uids(
                cursor, "BidLayers", (layer_uid,)
            )
            if _is_shared_locked_template_row(cursor, schema, (layer_uid,), bid_uid):
                return False
            for uid in _with_layers_shown_as_one(cursor, owner_uid, [int(layer_uid)]):
                cursor.execute(
                    "UPDATE [BidLayers] SET [Show] = ? WHERE [UID] = ? AND [BidUID] = ?",
                    show_value,
                    uid,
                    owner_uid,
                )
            return True

    def read_layer_settings(
        self, db_path: str, layer_uids: tuple[str, ...]
    ) -> dict[str, dict[str, object]]:
        settings: dict[str, dict[str, object]] = {}
        with self._connection(db_path) as conn:
            cursor = conn.cursor()
            for start in range(0, len(layer_uids), BID_OWNED_IDENTITY_QUERY_CHUNK_SIZE):
                chunk = [
                    int(uid)
                    for uid in layer_uids[
                        start : start + BID_OWNED_IDENTITY_QUERY_CHUNK_SIZE
                    ]
                ]
                cursor.execute(
                    _READ_LAYER_SETTINGS_SQL.format(
                        placeholders=", ".join("?" for _uid in chunk)
                    ),
                    *chunk,
                )
                settings.update(
                    {
                        str(row.UID): {"show": row.Show in (1, -1)}
                        for row in cursor.fetchall()
                    }
                )
        return settings

    def update_default_layer_show(
        self, db_path: str, layer_uid: str, show: bool
    ) -> bool:
        show_value = -1 if show else 0
        with self._connection(db_path) as conn:
            schema = self._schema(conn)
            self._require_write_columns(
                schema, "BidLayers", ("UID", "Show", "IsTemplate")
            )
            cursor = conn.cursor()
            require_unique_bid_owned_uid_matches(cursor, "BidLayers", (layer_uid,))
            cursor.execute(
                "UPDATE [BidLayers] SET [Show] = ? "
                "WHERE [UID] = ? AND [IsTemplate] <> 0",
                show_value,
                int(layer_uid),
            )
            return _default_layer_update_matched(
                cursor, "[Show] = ?", show_value, int(layer_uid)
            )

    def insert_layer(
        self, db_path: str, bid_uid: str, name: str, after_sequence: int
    ) -> str | None:
        with self._connection(db_path) as conn:
            schema = self._schema(conn)
            self._require_write_columns(schema, "BidLayers", ("UID", "BidUID", "Name"))
            cursor = conn.cursor()
            require_existing_unique_bid_owned_uid_matches(cursor, "Bids", (bid_uid,))
            has_sequence = schema.column_exists("BidLayers", "Sequence")
            if has_sequence:
                cursor.execute(
                    "UPDATE [BidLayers] SET [Sequence] = [Sequence] + 1 "
                    "WHERE [BidUID] = ? AND [Sequence] > ?",
                    int(bid_uid),
                    after_sequence,
                )
            else:
                schema.log_optional_write_skip("BidLayers", "Sequence", "insert_layer")
            new_uid = self._next_uid_preserving_references(cursor, schema, "BidLayers")
            new_seq = after_sequence + 1
            self._execute_insert_values(
                cursor,
                schema,
                "BidLayers",
                {
                    "UID": new_uid,
                    "BidUID": int(bid_uid),
                    "Name": name,
                    "Show": -1,
                    "Sequence": new_seq,
                    "IsTemplate": 0,
                    "IsLocked": 0,
                },
                ("UID", "BidUID", "Name"),
                "insert_layer",
            )
            return str(new_uid)

    def insert_default_layer(
        self, db_path: str, name: str, after_sequence: int
    ) -> str | None:
        with self._connection(db_path) as conn:
            schema = self._schema(conn)
            self._require_write_columns(
                schema, "BidLayers", ("UID", "Name", "IsTemplate")
            )
            cursor = conn.cursor()
            if schema.column_exists("BidLayers", "Sequence"):
                cursor.execute(
                    "UPDATE [BidLayers] SET [Sequence] = [Sequence] + 1 "
                    "WHERE [Sequence] > ? AND [IsTemplate] <> 0",
                    after_sequence,
                )
            else:
                schema.log_optional_write_skip(
                    "BidLayers", "Sequence", "insert_default_layer"
                )
            new_uid = self._next_uid_preserving_references(cursor, schema, "BidLayers")
            self._execute_insert_values(
                cursor,
                schema,
                "BidLayers",
                {
                    "UID": new_uid,
                    "Name": name,
                    "Show": -1,
                    "Sequence": after_sequence + 1,
                    "IsTemplate": -1,
                    "IsLocked": -1,
                },
                ("UID", "Name", "IsTemplate"),
                "insert_default_layer",
            )
            return str(new_uid)

    def delete_layer(self, db_path: str, layer_uid: str) -> bool:
        with self._connection(db_path) as conn:
            schema = self._schema(conn)
            self._require_write_columns(schema, "BidLayers", ("UID",))
            cursor = conn.cursor()
            require_single_bid_scope_for_uids(cursor, "BidLayers", (layer_uid,))
            select_cols = ["[UID]"]
            if schema.column_exists("BidLayers", "Sequence"):
                select_cols.append("[Sequence]")
            else:
                select_cols.append("NULL AS [Sequence]")
            if schema.column_exists("BidLayers", "BidUID"):
                select_cols.append("[BidUID]")
            else:
                select_cols.append("NULL AS [BidUID]")
            where_parts = ["[UID] = ?"]
            if schema.column_exists("BidLayers", "IsTemplate"):
                where_parts.append("[IsTemplate] = 0")
            if schema.column_exists("BidLayers", "IsLocked"):
                where_parts.append("[IsLocked] = 0")
            cursor.execute(
                _DELETE_LAYER_SELECT_SQL.format(
                    select_cols_sql=", ".join(select_cols),
                    where_parts_sql=" AND ".join(where_parts),
                ),
                int(layer_uid),
            )
            row = cursor.fetchone()
            if not row:
                return False
            deleted_seq = row.Sequence
            bid_uid = row.BidUID
            layer_int = int(layer_uid)
            self._require_items_not_in_use(
                cursor,
                schema,
                "BidLayers",
                (layer_int,),
                LAYER_REFERENCE_TABLES,
                "BidLayerUID",
            )
            cursor.execute("DELETE FROM [BidLayers] WHERE [UID] = ?", layer_int)
            if (
                deleted_seq is not None
                and bid_uid is not None
                and schema.column_exists("BidLayers", "Sequence")
                and schema.column_exists("BidLayers", "BidUID")
            ):
                cursor.execute(
                    "UPDATE [BidLayers] SET [Sequence] = [Sequence] - 1 "
                    "WHERE [BidUID] = ? AND [Sequence] > ?",
                    bid_uid,
                    deleted_seq,
                )
            return True

    def delete_default_layer(self, db_path: str, layer_uid: str) -> bool:
        with self._connection(db_path) as conn:
            schema = self._schema(conn)
            self._require_write_columns(schema, "BidLayers", ("UID", "IsTemplate"))
            cursor = conn.cursor()
            require_unique_bid_owned_uid_matches(cursor, "BidLayers", (layer_uid,))
            select_cols = ["[UID]"]
            if schema.column_exists("BidLayers", "Sequence"):
                select_cols.append("[Sequence]")
            else:
                select_cols.append("NULL AS [Sequence]")
            cursor.execute(
                _DELETE_DEFAULT_LAYER_SQL.format(
                    select_cols_sql=", ".join(select_cols)
                ),
                int(layer_uid),
            )
            row = cursor.fetchone()
            if not row:
                return False
            if _is_locked_built_in_default_layer(cursor, schema, int(layer_uid)):
                self.logger.warning(
                    "Refused to delete layer %s: it is a locked built-in default layer",
                    layer_uid,
                )
                return False
            deleted_seq = row.Sequence
            cursor.execute(
                "DELETE FROM [BidLayers] WHERE [UID] = ? AND [IsTemplate] <> 0",
                int(layer_uid),
            )
            if deleted_seq is not None and schema.column_exists(
                "BidLayers", "Sequence"
            ):
                cursor.execute(
                    "UPDATE [BidLayers] SET [Sequence] = [Sequence] - 1 "
                    "WHERE [Sequence] > ? AND [IsTemplate] <> 0",
                    deleted_seq,
                )
            return True

    def update_all_layers_show(
        self,
        db_path: str,
        bid_uid: str,
        show: bool,
        layer_uids: list[str] | None = None,
    ) -> bool:
        show_value = -1 if show else 0
        with self._connection(db_path) as conn:
            schema = self._schema(conn)
            self._require_write_columns(schema, "BidLayers", ("BidUID", "Show"))
            template_filter = ""
            if schema.column_exists("BidLayers", "IsTemplate") and schema.column_exists(
                "BidLayers", "IsLocked"
            ):
                template_filter = " OR ([IsTemplate] <> 0 AND [IsLocked] <> 0)"
            cursor = conn.cursor()
            require_existing_unique_bid_owned_uid_matches(cursor, "Bids", (bid_uid,))
            if layer_uids is not None:
                normalized_uids = []
                seen_uids = set()
                for layer_uid in layer_uids:
                    layer_uid_int = int(layer_uid)
                    if layer_uid_int in seen_uids:
                        continue
                    seen_uids.add(layer_uid_int)
                    normalized_uids.append(layer_uid_int)
                if not normalized_uids:
                    return True
                chunks = [
                    normalized_uids[start : start + BID_OWNED_IDENTITY_QUERY_CHUNK_SIZE]
                    for start in range(
                        0,
                        len(normalized_uids),
                        BID_OWNED_IDENTITY_QUERY_CHUNK_SIZE,
                    )
                ]
                for chunk in chunks:
                    placeholders = ", ".join("?" for _uid in chunk)
                    cursor.execute(
                        _UPDATE_ALL_LAYERS_SHOW_SELECT_SQL.format(
                            placeholders=placeholders, template_filter=template_filter
                        ),
                        *chunk,
                        int(bid_uid),
                    )
                    eligible_uid_rows = [int(row[0]) for row in cursor.fetchall()]
                    if len(eligible_uid_rows) != len(chunk) or set(
                        eligible_uid_rows
                    ) != set(chunk):
                        return False
                own_uids = set()
                for chunk in chunks:
                    placeholders = ", ".join("?" for _uid in chunk)
                    cursor.execute(
                        _UPDATE_ALL_LAYERS_SHOW_SELECT_2_SQL.format(
                            placeholders=placeholders
                        ),
                        *chunk,
                        int(bid_uid),
                    )
                    own_uids.update(int(row[0]) for row in cursor.fetchall())
                normalized_uids = [uid for uid in normalized_uids if uid in own_uids]
                if not normalized_uids:
                    return True
                normalized_uids = _with_layers_shown_as_one(
                    cursor, int(bid_uid), normalized_uids
                )
                chunks = [
                    normalized_uids[start : start + BID_OWNED_IDENTITY_QUERY_CHUNK_SIZE]
                    for start in range(
                        0,
                        len(normalized_uids),
                        BID_OWNED_IDENTITY_QUERY_CHUNK_SIZE,
                    )
                ]
                for chunk in chunks:
                    placeholders = ", ".join("?" for _uid in chunk)
                    cursor.execute(
                        _UPDATE_ALL_LAYERS_SHOW_UPDATE_SQL.format(
                            placeholders=placeholders
                        ),
                        show_value,
                        *chunk,
                        int(bid_uid),
                    )
                    affected_rows = int(cursor.rowcount)
                    if affected_rows >= 0 and affected_rows != len(chunk):
                        raise RuntimeError(
                            LAYER_OPERATIONS_MESSAGE_THE_BULK_LAYER_VISIBILITY_UPDATE_AFFECTED.format(
                                affected_rows=affected_rows,
                                chunk_count=len(chunk),
                                normalized_uids_count=len(normalized_uids),
                            )
                        )
                    if affected_rows < 0:
                        cursor.execute(
                            _UPDATE_ALL_LAYERS_SHOW_SELECT_3_SQL.format(
                                placeholders=placeholders
                            ),
                            *chunk,
                            show_value,
                            int(bid_uid),
                        )
                        verified_uid_rows = [int(row[0]) for row in cursor.fetchall()]
                        if len(verified_uid_rows) != len(chunk) or set(
                            verified_uid_rows
                        ) != set(chunk):
                            raise RuntimeError(
                                LAYER_OPERATIONS_MESSAGE_THE_BULK_LAYER_VISIBILITY_UPDATE_COULD.format(
                                    verified_uid_rows_count=len(verified_uid_rows),
                                    chunk_count=len(chunk),
                                    normalized_uids_count=len(normalized_uids),
                                )
                            )
                return True
            cursor.execute(
                "UPDATE [BidLayers] SET [Show] = ? WHERE [BidUID] = ?",
                show_value,
                int(bid_uid),
            )
            return True

    def update_all_default_layers_show(self, db_path: str, show: bool) -> bool:
        show_value = -1 if show else 0
        with self._connection(db_path) as conn:
            schema = self._schema(conn)
            self._require_write_columns(schema, "BidLayers", ("Show", "IsTemplate"))
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE [BidLayers] SET [Show] = ? WHERE [IsTemplate] <> 0",
                show_value,
            )
            return True

    def update_layer_name(
        self, db_path: str, layer_uid: str, name: str, shown_name: str | None = None
    ) -> bool:
        with self._connection(db_path) as conn:
            schema = self._schema(conn)
            self._require_write_columns(schema, "BidLayers", ("UID", "Name"))
            where_parts = ["[UID] = ?"]
            if schema.column_exists("BidLayers", "IsTemplate"):
                where_parts.append("[IsTemplate] = 0")
            if schema.column_exists("BidLayers", "IsLocked"):
                where_parts.append("[IsLocked] = 0")
            cursor = conn.cursor()
            require_single_bid_scope_for_uids(cursor, "BidLayers", (layer_uid,))
            require_shown_name(cursor, "BidLayers", int(layer_uid), shown_name, name)
            cursor.execute(
                _UPDATE_LAYER_NAME_UPDATE_SQL.format(
                    where_parts_sql=" AND ".join(where_parts)
                ),
                name,
                int(layer_uid),
            )
            if cursor.rowcount >= 0:
                return bool(cursor.rowcount)
            cursor.execute(
                _UPDATE_LAYER_NAME_SELECT_SQL.format(
                    where_parts_sql=" AND ".join(where_parts)
                ),
                int(layer_uid),
                name,
            )
            return cursor.fetchone() is not None

    def update_default_layer_name(
        self, db_path: str, layer_uid: str, name: str, shown_name: str | None = None
    ) -> bool:
        with self._connection(db_path) as conn:
            schema = self._schema(conn)
            self._require_write_columns(
                schema, "BidLayers", ("UID", "Name", "IsTemplate")
            )
            cursor = conn.cursor()
            require_unique_bid_owned_uid_matches(cursor, "BidLayers", (layer_uid,))
            require_shown_name(cursor, "BidLayers", int(layer_uid), shown_name, name)
            cursor.execute(
                "UPDATE [BidLayers] SET [Name] = ? "
                "WHERE [UID] = ? AND [IsTemplate] <> 0",
                name,
                int(layer_uid),
            )
            return _default_layer_update_matched(
                cursor, "[Name] = ?", name, int(layer_uid)
            )

    def swap_layer_sequence(
        self,
        db_path: str,
        layer_uid_a: str,
        layer_uid_b: str,
        *,
        bid_uid: str | None = None,
    ) -> bool:
        with self._connection(db_path) as conn:
            schema = self._schema(conn)
            self._require_write_columns(schema, "BidLayers", ("UID", "Sequence"))
            cursor = conn.cursor()
            require_single_bid_scope_for_uids(
                cursor, "BidLayers", (layer_uid_a, layer_uid_b)
            )
            if _is_shared_locked_template_row(
                cursor, schema, (layer_uid_a, layer_uid_b), bid_uid
            ):
                return False
            cursor.execute(
                "SELECT [UID], [Sequence] FROM [BidLayers] WHERE [UID] IN (?, ?)",
                int(layer_uid_a),
                int(layer_uid_b),
            )
            rows = cursor.fetchall()
            if len(rows) != _SWAPPED_LAYER_COUNT:
                return False
            seq_map = {str(r.UID): r.Sequence for r in rows}
            seq_a = seq_map.get(layer_uid_a)
            seq_b = seq_map.get(layer_uid_b)
            if seq_a is None or seq_b is None:
                return False
            cursor.execute(
                "UPDATE [BidLayers] SET [Sequence] = ? WHERE [UID] = ?",
                seq_b,
                int(layer_uid_a),
            )
            cursor.execute(
                "UPDATE [BidLayers] SET [Sequence] = ? WHERE [UID] = ?",
                seq_a,
                int(layer_uid_b),
            )
            return True

    def swap_default_layer_sequence(
        self, db_path: str, layer_uid_a: str, layer_uid_b: str
    ) -> bool:
        with self._connection(db_path) as conn:
            schema = self._schema(conn)
            self._require_write_columns(
                schema, "BidLayers", ("UID", "Sequence", "IsTemplate")
            )
            cursor = conn.cursor()
            require_unique_bid_owned_uid_matches(
                cursor, "BidLayers", (layer_uid_a, layer_uid_b)
            )
            cursor.execute(
                "SELECT [UID], [Sequence] FROM [BidLayers] "
                "WHERE [UID] IN (?, ?) AND [IsTemplate] <> 0",
                int(layer_uid_a),
                int(layer_uid_b),
            )
            rows = cursor.fetchall()
            if len(rows) != _SWAPPED_LAYER_COUNT:
                return False
            seq_map = {str(r.UID): r.Sequence for r in rows}
            seq_a = seq_map.get(layer_uid_a)
            seq_b = seq_map.get(layer_uid_b)
            if seq_a is None or seq_b is None:
                return False
            cursor.execute(
                "UPDATE [BidLayers] SET [Sequence] = ? WHERE [UID] = ?",
                seq_b,
                int(layer_uid_a),
            )
            cursor.execute(
                "UPDATE [BidLayers] SET [Sequence] = ? WHERE [UID] = ?",
                seq_a,
                int(layer_uid_b),
            )
            return True
