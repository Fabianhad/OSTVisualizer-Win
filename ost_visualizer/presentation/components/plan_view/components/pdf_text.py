from dataclasses import dataclass


@dataclass(frozen=True)
class PdfTextRect:
    left: float
    top: float
    right: float
    bottom: float

    def contains(self, x: float, y: float) -> bool:
        return self.left <= x <= self.right and self.top <= y <= self.bottom


@dataclass(frozen=True)
class PdfTextChar(PdfTextRect):
    text: str


@dataclass(frozen=True)
class PdfTextRun(PdfTextRect):
    text: str
    chars: tuple[PdfTextChar, ...]


@dataclass(frozen=True)
class PdfTextSelection:
    text: str
    rects: tuple[PdfTextRect, ...]

    @property
    def is_empty(self) -> bool:
        return not self.text or not self.rects
