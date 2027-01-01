from dataclasses import dataclass


@dataclass(frozen=True)
class KnownEntry:
    resource_type: str
    uid: str
    name: str | None = None
