from dataclasses import dataclass


@dataclass(frozen=True)
class KnownEntry:
    """A project or bid as the open list shows it, without a name if it shows none."""

    resource_type: str
    uid: str
    name: str | None = None
