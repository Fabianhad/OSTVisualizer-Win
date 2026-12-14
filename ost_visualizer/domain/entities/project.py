from dataclasses import dataclass, field

from .bid import Bid


@dataclass
class Project:
    uid: str
    name: str
    description: str = ""
    bids: list[Bid] = field(default_factory=list)
    file_path: str = ""
