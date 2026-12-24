from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from ...shared.texts import (
    IDENTITY_REFS_LABEL_AND,
    IDENTITY_REFS_LABEL_BID,
    IDENTITY_REFS_LABEL_BIDS,
    IDENTITY_REFS_LABEL_KINDS_IN_BIDS,
    IDENTITY_REFS_LABEL_MORE,
)

_SHOWN_BIDS = 3
_SHOWN_NAME_LENGTH = 60
_CUT_NAME_LENGTH = 57


@dataclass(frozen=True)
class BidRef:
    file_path: str
    bid_uid: str


def shortened_name(name: str) -> str:
    shown = " ".join(name.split())
    if len(shown) > _SHOWN_NAME_LENGTH:
        return f"{shown[:_CUT_NAME_LENGTH]}..."
    return shown


def _listed(names: list[str]) -> str:
    if len(names) == 1:
        return names[0]
    return IDENTITY_REFS_LABEL_AND.format(names=", ".join(names[:-1]), last=names[-1])


@dataclass(frozen=True)
class ItemUse:
    name: str
    kinds: tuple[str, ...]
    bid_names: tuple[str, ...]

    def users_text(self) -> str:
        kinds = _listed(list(self.kinds)) if self.kinds else ""
        if not self.bid_names:
            return kinds
        shown = [f'"{shortened_name(name)}"' for name in self.bid_names[:_SHOWN_BIDS]]
        hidden = len(self.bid_names) - len(shown)
        if hidden:
            shown.append(IDENTITY_REFS_LABEL_MORE.format(count=hidden))
        bids = (
            IDENTITY_REFS_LABEL_BID if len(shown) == 1 else IDENTITY_REFS_LABEL_BIDS
        ).format(names=_listed(shown))
        if not kinds:
            return bids
        return IDENTITY_REFS_LABEL_KINDS_IN_BIDS.format(kinds=kinds, bids=bids)


class UsedItems(set[str]):
    def __init__(self, users: Mapping[str, str] | None = None) -> None:
        self.users = dict(users or {})
        super().__init__(self.users)

    @classmethod
    def of(cls, uids: Iterable[object]) -> "UsedItems":
        if isinstance(uids, cls):
            return uids
        return cls(dict.fromkeys(map(str, uids), ""))

    @classmethod
    def by_kinds(cls, kinds: Mapping[str, Iterable[str]]) -> "UsedItems":
        return cls(
            {
                uid: ItemUse("", tuple(used), ()).users_text()
                for uid, used in kinds.items()
            }
        )

    @classmethod
    def by_bids(cls, bid_names: Mapping[str, Iterable[str]]) -> "UsedItems":
        return cls(
            {
                uid: ItemUse("", (), tuple(names)).users_text()
                for uid, names in bid_names.items()
            }
        )
