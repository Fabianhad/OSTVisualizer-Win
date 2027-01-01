from collections.abc import Callable, Iterable

from ...domain.entities.cdn_type import CdnType


def created_condition_types(changes: dict, created_uids: dict) -> list[CdnType]:
    return [
        CdnType(uid=str(created_uids[new["uid"]]), name=new["name"])
        for new in changes["new"]
        if created_uids.get(new["uid"])
    ]


def nothing_to_note() -> None:
    pass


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
        self._unread = False
        self._already_told = False

    @property
    def entries(self) -> list:
        return list(self._entries)

    def keep(self, entries: Iterable) -> None:
        self._entries = list(entries)
        self._has_saved_entry = True

    def note_told(self) -> None:
        self._already_told = True

    def note_closed(self) -> None:
        self._already_told = self._unread

    def read(self) -> list | None:
        already_told, self._already_told = self._already_told, False
        entries = self._read()
        self._unread = entries is None
        if entries is not None:
            self._entries = list(entries)
            self._has_saved_entry = False
            return entries
        if not self._has_saved_entry:
            return None
        if not already_told:
            self._tell_unread()
        return self.entries
