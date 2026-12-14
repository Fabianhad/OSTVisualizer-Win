from dataclasses import dataclass
from typing import Any


@dataclass
class RenderResult:
    request_id: str
    success: bool
    image: Any | None
    error: str | None
