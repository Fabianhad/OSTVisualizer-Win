from dataclasses import dataclass, field
from typing import Any


@dataclass
class InsertAnnotationSpec:
    page_uid: str
    annotation_type: str
    position: list[float]
    color: str
    width: float
    properties: dict[str, Any] = field(default_factory=dict)
    layer_uid: str = ""
    is_restored: bool = False
