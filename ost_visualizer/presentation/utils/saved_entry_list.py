from collections.abc import Callable, Iterable

from ...domain.entities.cdn_type import CdnType


def created_condition_types(changes: dict, created_uids: dict) -> list[CdnType]:
    return [
        CdnType(uid=str(created_uids[new["uid"]]), name=new["name"])
        for new in changes["new"]
        if created_uids.get(new["uid"])
    ]


class SavedEntryList:
    def __init__(
        self,
        read: Callable[[], list | None],
        tell_unread: Callable[[], None],
        entries: Iterable = (),
    ) -> None:
        self._read = read
        self._tell_unread = tell_unread
        self._entries = list(entries)
        self._has_saved_entry = False

    @property
    def entries(self) -> list:
        return list(self._entries)

    def keep(self, entries: Iterable) -> None:
        self._entries = list(entries)
        self._has_saved_entry = True

    def read(self) -> list | None:
        entries = self._read()
        if entries is not None:
            self._entries = list(entries)
            self._has_saved_entry = False
            return entries
        if not self._has_saved_entry:
            return None
        self._tell_unread()
        return self.entries
