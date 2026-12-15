from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable


@dataclass(frozen=True)
class BidFilterFields:
    name: str
    job_no: str
    estimator: str
    status: str
    project_name: str


@dataclass(frozen=True)
class ProjectFilter:
    name: str = ""
    job_no: str = ""
    estimator: str | None = None
    status: str | None = None

    def is_active(self) -> bool:
        return bool(
            self.name.strip()
            or self.job_no.strip()
            or self.estimator is not None
            or self.status is not None
        )

    def matches(self, fields: BidFilterFields) -> bool:
        name = self.name.strip().casefold()
        if name and not (
            name in fields.name.casefold() or name in fields.project_name.casefold()
        ):
            return False
        job_no = self.job_no.strip().casefold()
        if job_no and job_no not in fields.job_no.casefold():
            return False
        if self.estimator is not None and fields.estimator.strip() != self.estimator:
            return False
        return not (self.status is not None and fields.status != self.status)


def distinct_choices(values: Iterable[str]) -> list[str]:
    unique = {value.strip() for value in values if value and value.strip()}
    return sorted(unique, key=lambda value: (value.casefold(), value))
