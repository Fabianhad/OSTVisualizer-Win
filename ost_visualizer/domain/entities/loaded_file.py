from dataclasses import dataclass, field

from .bid import Bid
from .project import Project


@dataclass
class LoadedFile:
    file_path: str
    display_name: str
    projects: list[Project] = field(default_factory=list)
    orphan_bids: list[Bid] = field(default_factory=list)
