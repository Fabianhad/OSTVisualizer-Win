from ....shared.texts import (
    CONDITION_FOLDER_OPERATIONS_MESSAGE_THIS_OST_DATABASE_DOES_NOT_SUPPORT,
)
from ...database.bid_owned_identity import (
    require_existing_bid_scoped_uid_match,
    require_existing_unique_bid_owned_uid_matches,
    require_single_bid_scope_for_uids,
)
from .identity_allocation import AccessIdentityAllocationMixin

_DELETE_CONDITION_FOLDERS_SQL = (
    "SELECT [BidConditionFolderUID] FROM [BidConditions] WHERE {where_sql}"
)


def _require_parent_folder_column(schema) -> None:
    if not schema.column_exists("BidConditionFolders", "ParentUID"):
        raise RuntimeError(
            CONDITION_FOLDER_OPERATIONS_MESSAGE_THIS_OST_DATABASE_DOES_NOT_SUPPORT
        )


class ConditionFolderOperationsMixin(AccessIdentityAllocationMixin):
    def insert_condition_folder(
        self,
        db_path: str,
        bid_uid: str,
        name: str,
        parent_uid: str | None = None,
    ) -> str | None:
        try:
            with self._connection(db_path) as conn:
                schema = self._schema(conn)
                cursor = conn.cursor()
                require_existing_unique_bid_owned_uid_matches(
                    cursor, "Bids", (bid_uid,)
                )
                if parent_uid:
                    _require_parent_folder_column(schema)
                    require_existing_bid_scoped_uid_match(
                        cursor,
                        "BidConditionFolders",
                        parent_uid,
                        bid_uid,
                    )
                new_uid = self._next_uid_preserving_references(
                    cursor, schema, "BidConditionFolders"
                )
                parent_val = int(parent_uid) if parent_uid else None
                self._execute_insert_values(
                    cursor,
                    schema,
                    "BidConditionFolders",
                    {
                        "UID": new_uid,
                        "BidUID": int(bid_uid),
                        "ParentUID": parent_val,
                        "Name": name,
                        "ExpandState": -1,
                    },
                    ("UID", "BidUID", "Name"),
                    "insert_condition_folder",
                )
                return str(new_uid)
        except Exception as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.exception("Failed to insert condition folder in %s", db_path)
            return None

    def rename_condition_folder(self, db_path: str, folder_uid: str, name: str) -> bool:
        try:
            with self._connection(db_path) as conn:
                schema = self._schema(conn)
                self._require_write_columns(
                    schema, "BidConditionFolders", ("UID", "Name")
                )
                cursor = conn.cursor()
                require_single_bid_scope_for_uids(
                    cursor, "BidConditionFolders", (folder_uid,)
                )
                cursor.execute(
                    "UPDATE [BidConditionFolders] SET [Name] = ? WHERE [UID] = ?",
                    name,
                    int(folder_uid),
                )
                return True
        except Exception as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.exception(
                "Failed to rename condition folder %s in %s", folder_uid, db_path
            )
            return False

    @staticmethod
    def _condition_folder_subtree_uids(cursor, schema, uids: list[int]) -> list[int]:
        subtree = list(uids)
        if not schema.column_exists(
            "BidConditionFolders", "ParentUID"
        ) or not schema.column_exists("BidConditionFolders", "BidUID"):
            return subtree
        cursor.execute(
            "SELECT [BidUID] FROM [BidConditionFolders] WHERE [UID] = ?", subtree[0]
        )
        row = cursor.fetchone()
        if row is None:
            return subtree
        cursor.execute(
            "SELECT [UID], [ParentUID] FROM [BidConditionFolders] WHERE [BidUID] = ?",
            row[0],
        )
        children: dict[int, list[int]] = {}
        for uid, parent_uid in cursor.fetchall():
            if parent_uid is not None:
                children.setdefault(int(parent_uid), []).append(int(uid))
        seen = set(subtree)
        pending = list(subtree)
        while pending:
            for child in children.get(pending.pop(), ()):
                if child not in seen:
                    seen.add(child)
                    subtree.append(child)
                    pending.append(child)
        return subtree

    def delete_condition_folders(self, db_path: str, folder_uids: list[str]) -> bool:
        if not folder_uids:
            return True
        try:
            uids = self._normalize_int_uids(folder_uids, "BidConditionFolders")
        except (TypeError, ValueError) as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.warning(
                "Invalid folder uids passed to delete_condition_folders: %s",
                folder_uids,
            )
            return False
        try:
            with self._connection(db_path) as conn:
                schema = self._schema(conn)
                self._require_write_columns(schema, "BidConditionFolders", ("UID",))
                cursor = conn.cursor()
                require_single_bid_scope_for_uids(cursor, "BidConditionFolders", uids)
                if not schema.optional_table_missing(
                    "BidConditions"
                ) and schema.column_exists("BidConditions", "BidConditionFolderUID"):
                    in_use_scope = self._condition_folder_subtree_uids(
                        cursor, schema, uids
                    )
                    for uid_chunk in self._iter_access_chunks(in_use_scope):
                        where_sql, where_params = self._uid_where_clause(
                            "BidConditionFolderUID", uid_chunk
                        )
                        cursor.execute(
                            _DELETE_CONDITION_FOLDERS_SQL.format(where_sql=where_sql),
                            *where_params,
                        )
                        if cursor.fetchone():
                            self.logger.warning(
                                "Refusing to delete condition folders in use: %s",
                                uids,
                            )
                            return False
                if schema.column_exists("BidConditionFolders", "ParentUID"):
                    self._execute_uid_in_update_chunks(
                        cursor,
                        "BidConditionFolders",
                        "ParentUID",
                        {"ParentUID": None},
                        uids,
                    )
                self._execute_uid_in_delete_chunks(
                    cursor, "BidConditionFolders", "UID", uids
                )
                return True
        except Exception as exc:
            if self._record_caught_mutation_error(exc):
                raise
            self.logger.exception(
                "Failed to delete condition folders %s in %s", folder_uids, db_path
            )
            return False
