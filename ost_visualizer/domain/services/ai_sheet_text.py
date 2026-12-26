import math
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from .page_scale_transform import is_standard_scale

_MIN_PAGES_FOR_LOCATION_VOTE = 3
_INCHES_IN_A_FOOT = 12.0


Box = tuple[float, float, float, float]
TITLE_BLOCK_X = 0.70
TITLE_BLOCK_Y = 0.80
CORNER_Y = 0.70
LINE_TOLERANCE = 0.5
WORD_GAP = 2.0
LOCATION_CELL = 0.05
LOCATION_REACH = 0.06
DOMINANT_SHARE = 0.4
REPEAT_SHARE = 0.5
SOURCE_LABEL = "label"
_LABEL_NTS = "NTS"
_LABEL_GRAPHIC = "graphic"
SOURCE_TITLE_BLOCK = "title_block"
VIEW_KINDS = (
    ("schedule", re.compile(r"\bSCHEDULES?\b")),
    ("detail", re.compile(r"\bDETAILS?\b")),
    ("section", re.compile(r"\bSECTIONS?\b")),
    ("elevation", re.compile(r"\bELEVATIONS?\b(?!\s*[:=]?\s*[+-]?\d)")),
    ("plan", re.compile(r"\bPLANS?\b")),
)
_SHEET = re.compile(
    r"^(S(?:[A-Z]{1,2}(?=-?\d))?)\s*-?\s*(\d{1,3})((?:\.\d{1,3})?)([A-Z]?)$"
)
_LABEL = r"(?:SHEET|DRAWING|DWG)(?:\s*(?:NO\.?|NUMBER|NUM\.?|#))?\s*:?"
_LABEL_ONLY = re.compile(rf"^{_LABEL}$")
_LABEL_WITH_NUMBER = re.compile(rf"^{_LABEL}\s*(\S.*)$")
_QUOTES = str.maketrans({"”": '"', "″": '"', "\u2019": "'", "\u2032": "'"})
_SCALE_MARKS = _QUOTES | str.maketrans(
    dict.fromkeys(("\u2011", "\u2013", "\u2014", "\u2212"), "-")
)
_LEADING_POINT = r"(?<!\.)\."
_DECIMAL = rf"\d+(?:\.\d+)?|{_LEADING_POINT}\d+"
_FRACTION = rf"(?:(\d+)(?:\s+|\s*-\s*))?(\d+)\s*/\s*(\d+)|({_DECIMAL})"
_INCH_WORD = r"INCH(?:ES)?\b"
_INCH_MARK = rf"(?:\"|''|{_INCH_WORD}|IN\.?)"
_INCH = rf"\s*{_INCH_MARK}"
_INCH_VALUE_END = rf"\s*(?:\"|''|{_INCH_WORD}|IN(?![A-Z]))(?!\.?\s*[=X\u00d7])"
_AND = r"\s*(?:,|&|AND\b)\s*"
_FOOT_WORD = r"(?:FOOT|FEET)\b"
_COUNT_WORD = (
    r"(?:ONE|TWO|THREE|FOUR|FIVE|SIX|SEVEN|EIGHT|NINE|TEN|ELEVEN|TWELVE"
    r"|HALF|QUARTERS?)\b"
)
_NUMBER_WORD = rf"(?:{_COUNT_WORD}|AN?\b)"
_FOOT = (
    rf"\s*(?:'(?!\s*')|FT(?:\.|(?!\.))"
    rf"|{_FOOT_WORD}(?!{_AND}[\d.][\d\s/.\-]*{_INCH_VALUE_END}))"
)
_PART = r"(?:\s+|\s*-\s*)\d+\s*/\s*\d+"
_NOT_ZERO = r"(?=[\d\s/.\-]*[1-9])"
_UNDER_A_FOOT = r"0*(?:1[01]|\d)"
_FEW_INCHES = (
    rf"(?:{_UNDER_A_FOOT}(?:\.\d+)?(?:{_PART})?|\d+\s*/\s*\d+|{_LEADING_POINT}\d+)"
)
_NO_ODD_INCHES = (
    rf"(?!\s*-\s*{_NOT_ZERO}[\d.][\d\s/.\-]*{_INCH_VALUE_END}"
    rf"|\s*{_NOT_ZERO}(?:0\s*-?\s*)?{_FEW_INCHES}{_INCH_VALUE_END}"
    rf"|-0*(?:1[01]|[1-9])(?![\dA-Z])(?!\s*[\"'X\u00d7])"
    rf"|{_AND}{_NOT_ZERO}{_FEW_INCHES}\s*{_INCH_WORD}(?!\s*[=X\u00d7])"
    rf"|[\s,&\-]*(?:AND\b\s*)?{_NUMBER_WORD}(?:[\s\-]*(?:AND\b|{_NUMBER_WORD}))*\s*{_INCH_WORD})"
)
_WHOLE_FEET = rf"{_FOOT}{_NO_ODD_INCHES}(?:\s*-?\s*0{_INCH}?)?"
_ARCH_SCALE = re.compile(rf"(?:{_FRACTION}){_INCH}\s*=\s*1{_WHOLE_FEET}", re.IGNORECASE)
_ENGINEER_SCALE = re.compile(
    rf"(?:\b|(?<=\bSCALE)|(\d+\.|{_LEADING_POINT}))1{_INCH}\s*=\s*(\d+(?:\.\d+)?){_WHOLE_FEET}",
    re.IGNORECASE,
)
_GLUED_TO_A_WORD = r"(?<=[^\W\d_]{2})"
_WORD_BEFORE = re.compile(rf"{_GLUED_TO_A_WORD}$")
_FEET_BEFORE = re.compile(
    rf"(=\s*)?(?:\b|{_GLUED_TO_A_WORD})(\d*[1-9]\d*)"
    rf"{_FOOT}\s*(-|,)?\s*$",
    re.IGNORECASE,
)
_WORDED = re.compile(rf"{_INCH_WORD}|{_FOOT_WORD}", re.IGNORECASE)
_COUNT_BEFORE = re.compile(rf"\b{_COUNT_WORD}\s*(?:&|AND\b)\s*$", re.IGNORECASE)
_WORD_NUMBER_BEFORE = re.compile(
    rf"(=\s*[\d.]+{_FOOT}(?:\s*-?\s*0{_INCH}?)?\s*)?"
    rf"(?:&|\bAND\b|\b{_NUMBER_WORD}(?:\s*{_FOOT_WORD})?)[\s,\-]*$",
    re.IGNORECASE,
)
_JOINER = r"(?:AND|_|[^\w\"'=:;|#@%\u00b0()\[\]{}])*"
_GLUED_MARK = (
    r"(?:(?:[^\w']|'')*\s[(\[{]?+)?(?:_|[^\w\s\"'=:;|#@%\u00b0()\[\]{}])*"
    r"(?:[\"=:;|#@%\u00b0()\[\]{}]|'')(?:_|''|[^\w\s'])*"
)
_BETWEEN = rf"(?:{_INCH})?(?:{_JOINER}|{_GLUED_MARK})"
_ZERO_INCHES_OF_A_SCALE = rf"=\s*[\d.]+{_FOOT}\s*-?\s*0{_BETWEEN}"
_SHEET_SIZE = (
    rf"(?:\d|{_INCH_MARK})\s*[X\u00d7]\s*\d+(?:\.\d+)?(?:{_PART})?"
    rf"{_INCH}(?=[^\w\s]*\s){_JOINER}"
)
_NUMBER_START = rf"(?:(?<![^\W_])|{_GLUED_TO_A_WORD}|(?<=[\d\"'][X\u00d7])(?=\d+\"))"
_NUMBER_BEFORE = re.compile(
    rf"(?:{_ZERO_INCHES_OF_A_SCALE}|{_SHEET_SIZE}"
    rf"|{_NUMBER_START}(\d+(?:\s*/\s*\d+)?)({_BETWEEN}))$",
    re.IGNORECASE,
)
_PART_OF_A_NUMBER = re.compile(r"[.,/\u2044\u2215]")
_SCALE_STARTS = re.compile(r"(?:^|\bSCALE|[:(])\W*$", re.IGNORECASE)
_NTS = re.compile(r"\bN\.?\s*T\.?\s*S\b\.?|\bNOT\s+TO\s+SCALE\b", re.IGNORECASE)
_GRAPHIC = re.compile(r"\bGRAPHIC\s+SCALE\b", re.IGNORECASE)
_SCALE_WORD = re.compile(r"\bSCALE\b", re.IGNORECASE)
_REFERENCE = re.compile(r"^\s*(?:SEE|REFER|REF\b)", re.IGNORECASE)
_FEET_INCHES = re.compile(
    r"^(\d+)\s*'\s*(?:-\s*)?(?:(\d+)(?:\s+(\d+)\s*/\s*(\d+))?\s*\")?$"
)
_INCHES = re.compile(r"^(\d+)(?:\s+(\d+)\s*/\s*(\d+))?\s*\"$")


@dataclass(frozen=True)
class TextLine:
    text: str
    left: float
    top: float
    right: float
    bottom: float
    height: float


@dataclass(frozen=True)
class SheetCandidate:
    number: str
    bbox: Box
    score: float
    source: str


@dataclass(frozen=True)
class ScaleCandidate:
    label: str
    sf1: float | None
    sf2: float | None
    bbox: Box
    view_title: str
    view_kind: str
    view_bbox: Box | None

    @property
    def ost_per_point(self) -> float | None:
        if not self.sf1 or not self.sf2:
            return None
        return self.sf2 / (72.0 * self.sf1)

    @property
    def names_a_scale(self) -> bool:
        return self.label not in (_LABEL_NTS, _LABEL_GRAPHIC)

    @property
    def is_standard(self) -> bool:
        return is_standard_scale(self.sf1, self.sf2)


@dataclass(frozen=True)
class PlanScale:
    status: str
    candidate: ScaleCandidate | None


def text_lines(
    runs: Sequence[tuple[str, float, float, float, float]],
) -> list[TextLine]:
    items = [
        (str(text), float(left), float(top), float(right), float(bottom))
        for text, left, top, right, bottom in runs
        if str(text).strip()
    ]
    items.sort(key=lambda item: ((item[2] + item[4]) / 2.0, item[1]))
    groups: list[list] = []
    for item in items:
        middle = (item[2] + item[4]) / 2.0
        height = abs(item[4] - item[2])
        if groups:
            last = groups[-1]
            last_middle = sum((r[2] + r[4]) / 2.0 for r in last) / len(last)
            tallest = max(abs(r[4] - r[2]) for r in last)
            reach = LINE_TOLERANCE * max(tallest, height, 1e-6)
            if abs(middle - last_middle) <= reach:
                last.append(item)
                continue
        groups.append([item])
    pieces: list[list] = []
    for group in groups:
        group.sort(key=lambda item: item[1])
        tallest = max(abs(item[4] - item[2]) for item in group)
        size = max(tallest, 1e-6)
        pieces.append([group[0]])
        for item in group[1:]:
            if item[1] - max(r[3] for r in pieces[-1]) > WORD_GAP * size:
                pieces.append([item])
            else:
                pieces[-1].append(item)
    return [
        TextLine(
            " ".join(item[0].strip() for item in group),
            min(item[1] for item in group),
            min(item[2] for item in group),
            max(item[3] for item in group),
            max(item[4] for item in group),
            max(abs(item[4] - item[2]) for item in group),
        )
        for group in pieces
    ]


def _sheet_text(text: str) -> str | None:
    candidate = text.strip().upper()
    match = _SHEET.match(candidate)
    if match is None:
        return None
    if not match.group(3) and int(match.group(2)) == 0:
        return None
    return candidate


def _in_title_block(line: TextLine, width: float, height: float) -> bool:
    right_strip = line.left >= TITLE_BLOCK_X * width and line.top >= CORNER_Y * height
    return right_strip or line.top >= TITLE_BLOCK_Y * height


def _near_label(line: TextLine, label: TextLine) -> bool:
    size = max(label.height, line.height, 1e-6)
    below = (
        line.top >= label.top
        and line.top - label.bottom <= 3.0 * size
        and line.left < label.right + 2.0 * size
        and line.right > label.left - 2.0 * size
    )
    beside = (
        abs((line.top + line.bottom) - (label.top + label.bottom)) / 2.0 <= size
        and line.left >= label.right
        and line.left - label.right <= 6.0 * size
    )
    return below or beside


def sheet_number_candidates(
    lines: Sequence[TextLine], width: float, height: float
) -> list[SheetCandidate]:
    if not lines or width <= 0.0 or height <= 0.0:
        return []
    tallest = max(line.height for line in lines) or 1.0
    labels = [line for line in lines if _LABEL_ONLY.match(line.text.strip().upper())]
    candidates = []
    for line in lines:
        upper = line.text.strip().upper()
        number = _sheet_text(upper)
        labelled = False
        if number is None:
            match = _LABEL_WITH_NUMBER.match(upper)
            number = None if match is None else _sheet_text(match.group(1))
            labelled = number is not None
        if number is None:
            continue
        labelled = labelled or any(_near_label(line, label) for label in labels)
        in_block = _in_title_block(line, width, height)
        if not labelled and not in_block:
            continue
        score = 2.0 * line.height / tallest
        if labelled:
            score += 4.0
        if in_block:
            score += 2.0
        if line.left >= TITLE_BLOCK_X * width and line.top >= CORNER_Y * height:
            score += 1.0
        candidates.append(
            SheetCandidate(
                number,
                (line.left, line.top, line.right, line.bottom),
                score,
                SOURCE_LABEL if labelled else SOURCE_TITLE_BLOCK,
            )
        )
    candidates.sort(key=lambda candidate: -candidate.score)
    return candidates


def sheet_number(
    lines: Sequence[TextLine], width: float, height: float
) -> SheetCandidate | None:
    candidates = sheet_number_candidates(lines, width, height)
    return candidates[0] if candidates else None


def _center(
    candidate: SheetCandidate, width: float, height: float
) -> tuple[float, float]:
    left, top, right, bottom = candidate.bbox
    return ((left + right) / 2.0 / width, (top + bottom) / 2.0 / height)


def consistent_sheet_numbers(
    pages: Sequence[tuple[float, float, Sequence[SheetCandidate]]],
) -> list[SheetCandidate | None]:
    chosen: list[SheetCandidate | None] = [
        candidates[0] if candidates else None for _w, _h, candidates in pages
    ]
    with_number = [index for index, candidate in enumerate(chosen) if candidate]
    if len(pages) < _MIN_PAGES_FOR_LOCATION_VOTE or not with_number:
        return chosen
    cells = Counter(
        tuple(
            round(value / LOCATION_CELL) for value in _center(chosen[i], *pages[i][:2])
        )
        for i in with_number
    )
    cell, count = cells.most_common(1)[0]
    if count >= max(2, DOMINANT_SHARE * len(with_number)):
        target = (cell[0] * LOCATION_CELL, cell[1] * LOCATION_CELL)
        for index, (width, height, candidates) in enumerate(pages):
            near = [
                candidate
                for candidate in candidates
                if math.dist(_center(candidate, width, height), target)
                <= LOCATION_REACH
            ]
            if near:
                chosen[index] = max(near, key=lambda candidate: candidate.score)
            elif chosen[index] is not None and chosen[index].source != SOURCE_LABEL:
                chosen[index] = None
    repeats = Counter(
        candidate.number
        for candidate in chosen
        if candidate is not None and candidate.source != SOURCE_LABEL
    )
    limit = max(3, REPEAT_SHARE * len(pages))
    return [
        (
            None
            if candidate is not None
            and candidate.source != SOURCE_LABEL
            and repeats[candidate.number] >= limit
            else candidate
        )
        for candidate in chosen
    ]


def _number_before(match: re.Match[str], label: str) -> str:
    before = _NUMBER_BEFORE.search(match.string[: match.start()])
    if before is None or before.group(1) is None:
        return ""
    number = "".join(before.groups())
    return number if _PART_OF_A_NUMBER.search(number + label) else ""


def _word_number_before(match: re.Match[str]) -> str:
    before = match.string[: match.start()]
    number = _COUNT_BEFORE.search(before)
    if number is None and _WORDED.search(match.group()):
        number = _WORD_NUMBER_BEFORE.search(before)
        if number is not None and number.group(1):
            return ""
    return "" if number is None else number.group()


def _readings_with_text_before(
    match: re.Match[str], value: float, label: str
) -> list[tuple[float | None, str]]:
    number = _number_before(match, label) or _word_number_before(match)
    if number:
        return [(None, f"{number}{label}")]
    feet = _FEET_BEFORE.search(match.string[: match.start()])
    if feet is None or feet.group(1):
        return [(value, label)]
    if feet.group(3) == "," and not (
        value < _INCHES_IN_A_FOOT and _WORDED.search(match.group())
    ):
        return [(value, label)]
    whole = feet.group(2)
    return [(float(whole) * 12.0 + value, f"{whole}'-{label}"), (value, label)]


def _scale_readings(match: re.Match[str]) -> list[tuple[float | None, str]]:
    whole, numerator, denominator, decimal = match.groups()
    if decimal is not None:
        return _readings_with_text_before(match, float(decimal), decimal)
    if not float(denominator):
        return []
    part = float(numerator) / float(denominator)
    label = f"{numerator}/{denominator}"
    if not whole:
        return _readings_with_text_before(match, part, label)
    before = match.string[: match.start()]
    mixed = (float(whole) + part, f"{whole} {label}")
    if _SCALE_STARTS.search(before):
        return [mixed] if is_standard_scale(mixed[0], 12.0) else [mixed, (part, label)]
    if before[-1].isalnum() and not _WORD_BEFORE.search(before):
        return [(part, label)]
    return [mixed, (part, label)]


def _scale_hits(
    readings: list[tuple[float | None, str]], feet: float, feet_text: str
) -> list[tuple[str, float | None, float | None]]:
    return [
        (f'{label}"={feet_text}', value, None if value is None else feet * 12.0)
        for value, label in readings
        if value is None or value > 0.0
    ]


def parse_scale_label(text: str) -> list[tuple[str, float | None, float | None]]:
    normalized = text.translate(_SCALE_MARKS)
    hits: list[tuple[str, float | None, float | None]] = []
    ends = set()
    for match in _ARCH_SCALE.finditer(normalized):
        ends.add(match.end())
        hits.extend(_scale_hits(_scale_readings(match), 1.0, "1'-0\""))
    for match in _ENGINEER_SCALE.finditer(normalized):
        inches = f"{match.group(1) or ''}1"
        feet = float(match.group(2))
        if feet > 0.0 and match.end() not in ends:
            readings = _readings_with_text_before(match, float(inches), inches)
            hits.extend(_scale_hits(readings, feet, f"{feet:g}'"))
    if _NTS.search(normalized):
        hits.append((_LABEL_NTS, None, None))
    if _GRAPHIC.search(normalized):
        hits.append((_LABEL_GRAPHIC, None, None))
    return hits


def view_kind(text: str) -> str:
    upper = text.upper()
    for kind, pattern in VIEW_KINDS:
        if pattern.search(upper):
            return kind
    return ""


def _view_above(line: TextLine, titles: Sequence[TextLine]) -> TextLine | None:
    best = None
    best_gap = math.inf
    for title in titles:
        size = max(title.height, line.height, 1e-6)
        gap = line.top - title.bottom
        if title is line or gap < -0.5 * line.height or gap > 3.0 * size:
            continue
        if title.left > line.right + 2.0 * size or title.right < line.left - 2.0 * size:
            continue
        if gap < best_gap:
            best, best_gap = title, gap
    return best


def scale_candidates(lines: Sequence[TextLine]) -> list[ScaleCandidate]:
    hits_by_line = [(line, parse_scale_label(line.text)) for line in lines]
    titles = [
        line
        for line, hits in hits_by_line
        if not hits and view_kind(line.text) and not _REFERENCE.match(line.text)
    ]
    candidates = []
    for line, hits in hits_by_line:
        if not hits:
            continue
        before = _SCALE_WORD.split(line.text, maxsplit=1)[0].strip(" :")
        if before and view_kind(before):
            title_text, kind, view_box = (
                before,
                view_kind(before),
                (line.left, line.top, line.right, line.bottom),
            )
        else:
            title = _view_above(line, titles)
            if title is None:
                title_text, kind, view_box = "", "", None
            else:
                title_text = title.text
                kind = view_kind(title.text)
                view_box = (title.left, title.top, title.right, title.bottom)
        for label, sf1, sf2 in hits:
            candidates.append(
                ScaleCandidate(
                    label,
                    sf1,
                    sf2,
                    (line.left, line.top, line.right, line.bottom),
                    title_text,
                    kind,
                    view_box,
                )
            )
    return candidates


def plan_scale(candidates: Sequence[ScaleCandidate]) -> PlanScale:
    plans = [candidate for candidate in candidates if candidate.view_kind == "plan"]
    if plans:
        scales = [candidate for candidate in plans if candidate.names_a_scale]
        labels = {candidate.label for candidate in scales}
        if len(labels) == 1 and scales[0].is_standard:
            return PlanScale("resolved", scales[0])
        if labels:
            return PlanScale("ambiguous", None)
        if any(candidate.label == _LABEL_NTS for candidate in plans):
            return PlanScale("nts", None)
        return PlanScale("none", None)
    if any(candidate.view_kind for candidate in candidates):
        return PlanScale("no_plan_view", None)
    loose = [candidate for candidate in candidates if candidate.names_a_scale]
    if not all(candidate.is_standard for candidate in loose):
        return PlanScale("ambiguous", None)
    if len({candidate.label for candidate in loose}) == 1:
        return PlanScale("sheet", loose[0])
    return PlanScale("none", None)


def parse_dimension_in(text: str) -> float | None:
    normalized = text.translate(_QUOTES).strip()
    match = _FEET_INCHES.match(normalized)
    if match is not None:
        feet, inches, numerator, denominator = match.groups()
        value = float(feet) * 12.0 + (float(inches) if inches else 0.0)
        if numerator and float(denominator):
            value += float(numerator) / float(denominator)
        return value if value > 0.0 else None
    match = _INCHES.match(normalized)
    if match is not None:
        inches, numerator, denominator = match.groups()
        value = float(inches)
        if numerator and float(denominator):
            value += float(numerator) / float(denominator)
        return value if value > 0.0 else None
    return None


def title_block_crop(
    width: float, height: float, candidate: SheetCandidate | None
) -> list[float]:
    if candidate is None:
        if width >= height:
            return [0.78 * width, 0.0, 0.22 * width, height]
        return [0.0, 0.8 * height, width, 0.2 * height]
    left, top, right, bottom = candidate.bbox
    x0 = min(max(0.0, left - 0.15 * width), width)
    y0 = min(max(0.0, top - 0.15 * height), height)
    x1 = max(x0, min(width, right + 0.05 * width))
    y1 = max(y0, min(height, bottom + 0.05 * height))
    return [x0, y0, x1 - x0, y1 - y0]
