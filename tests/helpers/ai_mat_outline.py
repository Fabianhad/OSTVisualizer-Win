import itertools
import math

DASH_PATTERN = (13.44, 4.56, 1.44, 4.56)
PATTERN_GAP = 4.56
OUTLINE_WIDTH = 0.6
CORNER_RADIUS = 9.0
CORNER_PIECES = 6
OUTLINE = (100.0, 100.0, 188.44, 264.28)
WALL_OUTER = (106.0, 116.0, 182.0, 252.0)
WALL_INNER = (112.0, 122.0, 176.0, 246.0)
SEED = (144.0, 184.0)


def outline_area(outline=OUTLINE, radius=CORNER_RADIUS) -> float:
    left, top, right, bottom = outline
    return (right - left) * (bottom - top) - (4.0 - math.pi) * radius * radius


def wall_face_area(inner=WALL_INNER) -> float:
    left, top, right, bottom = inner
    return (right - left) * (bottom - top)


def dash_line(start, end, pattern, skip=()):
    length = math.dist(start, end)
    ux = (end[0] - start[0]) / length
    uy = (end[1] - start[1]) / length
    pieces = []
    position = 0.0
    step = 0
    while position < length:
        stop = min(length, position + pattern[step % len(pattern)])
        if step % 2 == 0:
            pieces.append(
                (
                    start[0] + ux * position,
                    start[1] + uy * position,
                    start[0] + ux * stop,
                    start[1] + uy * stop,
                )
            )
        position = stop
        step += 1
    return [piece for index, piece in enumerate(pieces) if index not in skip]


def tick_crowd(column, row, count, cell=18.5):
    """Return separate short upright ticks that all lie in one square cell."""
    return [
        (x, y - 0.1, x, y + 0.1)
        for x, y in (
            (
                column * cell + 1.0 + 1.2 * (index % 14),
                row * cell + 1.0 + 1.2 * (index // 14),
            )
            for index in range(count)
        )
    ]


def random_dash_rows(rng):
    """Return pieces in rows whose lengths and gaps lie on both sides of the limits."""
    pieces = []
    for _ in range(rng.randint(2, 6)):
        x, y = rng.uniform(0, 160), rng.uniform(0, 160)
        angle = math.radians(rng.choice((0.0, 90.0, 13.0, 200.0)))
        ux, uy = math.cos(angle), math.sin(angle)
        usual_gap = rng.choice((0.0, 3.0, 9.0, 17.5))
        color = rng.choice(("#000000", "#ff0000"))
        for _ in range(rng.randint(2, 9)):
            length = rng.choice((0.5, 3.0, 6.0, 6.0, 17.9, 18.1))
            shift = rng.choice((0.0, 0.0, 0.0, 0.0, 0.3, 0.45, 0.55))
            start = (x - uy * shift, y + ux * shift)
            end = (start[0] + ux * length, start[1] + uy * length)
            if rng.choice((True, False)):
                start, end = end, start
            pieces.append((start + end, color))
            gap = rng.choice((usual_gap,) * 6 + (-1.0, 0.1, 0.19, 0.21, 17.9, 18.1))
            x += ux * (length + gap)
            y += uy * (length + gap)
    return pieces


def _arc(cx, cy, radius, first_deg, pieces):
    points = [
        (
            cx + radius * math.cos(math.radians(first_deg + 90.0 * i / pieces)),
            cy + radius * math.sin(math.radians(first_deg + 90.0 * i / pieces)),
        )
        for i in range(pieces + 1)
    ]
    return [a + b for a, b in itertools.pairwise(points)]


def outline_segments(
    outline=OUTLINE,
    radius=CORNER_RADIUS,
    pattern=DASH_PATTERN,
    skip_on_top=(),
    pieces=CORNER_PIECES,
):
    left, top, right, bottom = outline
    edges = [
        ((left + radius, top), (right - radius, top), skip_on_top),
        ((right, top + radius), (right, bottom - radius), ()),
        ((right - radius, bottom), (left + radius, bottom), ()),
        ((left, bottom - radius), (left, top + radius), ()),
    ]
    corners = [
        (right - radius, top + radius, 270.0),
        (right - radius, bottom - radius, 0.0),
        (left + radius, bottom - radius, 90.0),
        (left + radius, top + radius, 180.0),
    ]
    dashes = []
    for start, end, skip in edges:
        dashes.extend(dash_line(start, end, pattern, skip))
    arcs = []
    for cx, cy, first in corners:
        arcs.extend(_arc(cx, cy, radius, first, pieces))
    return dashes, arcs


def rect_segments(rect):
    left, top, right, bottom = rect
    corners = [(left, top), (right, top), (right, bottom), (left, bottom)]
    return [a + b for a, b in zip(corners, corners[1:] + corners[:1], strict=False)]


def wall_segments():
    return rect_segments(WALL_OUTER) + rect_segments(WALL_INNER)


def outline_pdf_content(page_height: float, skip_on_top=()) -> str:
    dashes, arcs = outline_segments(skip_on_top=skip_on_top)
    commands = [f"{OUTLINE_WIDTH} w 0 G"]
    for x1, y1, x2, y2 in dashes:
        commands.append(f"{x1} {page_height - y1} m {x2} {page_height - y2} l S")
    for x1, y1, x2, y2 in arcs:
        commands.append(f"{x1} {page_height - y1} m {x2} {page_height - y2} l S")
    commands.append("2 w")
    for x1, y1, x2, y2 in wall_segments():
        commands.append(f"{x1} {page_height - y1} m {x2} {page_height - y2} l S")
    return "\n".join(commands) + "\n"
