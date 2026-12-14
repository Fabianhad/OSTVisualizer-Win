from dataclasses import dataclass, field
from typing import Generic, TypeVar

T = TypeVar("T")


@dataclass
class PickerDialogResult(Generic[T]):
    selected_uid: str | None = None
    items: list[T] = field(default_factory=list)
