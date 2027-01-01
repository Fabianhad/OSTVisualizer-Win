from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping


@dataclass(frozen=True)
class RemovedTakeoffRows:
    percents: tuple[dict[str, object], ...] = ()
    references: tuple[tuple[str, str, str], ...] = ()
    guids: tuple[tuple[str, str | None], ...] = ()

    def __bool__(self) -> bool:
        return bool(self.percents or self.references)

    def as_value(self) -> dict[str, list]:
        return {
            "percents": [dict(row) for row in self.percents],
            "references": [list(reference) for reference in self.references],
            "guids": [list(guid) for guid in self.guids],
        }

    @classmethod
    def from_value(cls, value: Mapping[str, list] | None) -> RemovedTakeoffRows:
        stored = value or {}
        return cls(
            tuple(dict(row) for row in stored.get("percents", ())),
            tuple(
                (str(owner), str(column), str(target))
                for owner, column, target in stored.get("references", ())
            ),
            tuple(
                (str(uid), None if guid is None else str(guid))
                for uid, guid in stored.get("guids", ())
            ),
        )
