from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .page import Page


@dataclass
class Folder:
    uid: str
    name: str
    description: str = ""
    pages: list[Page] = field(default_factory=list)
    subfolders: dict[str, Folder] = field(default_factory=dict)
