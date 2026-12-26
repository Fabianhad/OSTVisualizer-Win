import math

from ...utils.mesh import get_slope_factor
from .. import ost_geometry
from . import ost_earcut as earcut

_MIN_POLYGON_VERTICES = 3


def _calc_poly_orient(verts: list[tuple[float, float]]) -> float:
    n = len(verts)
    return (
        sum(
            verts[i][0] * verts[(i + 1) % n][1] - verts[(i + 1) % n][0] * verts[i][1]
            for i in range(n)
        )
        / 2
    )


def calc_area_mesh_verts(
    vertices: list[tuple[float, float]],
    thickness: float,
    z_offset: float = 0,
    holes: list[list[tuple[float, float]]] | None = None,
    rise: float | None = None,
    run: float | None = None,
    rotation: float = 0.0,
) -> tuple[
    list[list[float]],
    list[list[float]],
    list[list[list[float]]],
    list[list[list[float]]],
    bool,
]:
    if not vertices or len(vertices) < _MIN_POLYGON_VERTICES:
        return [], [], [], [], False
    verts = vertices
    holes = holes or None
    rise_v, run_v, _, has_slope = get_slope_factor(rise, run)
    z_bot = z_offset
    bot_verts = [[x, y, z_bot] for x, y in verts]
    if has_slope and rise_v and run_v:
        xs, ys = zip(*verts, strict=False)
        cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
        rot = -rotation
        dx, dy = math.cos(rot), math.sin(rot)
        projs = [(x - cx) * dx + (y - cy) * dy for x, y in verts]
        min_p, max_p = min(projs), max(projs)
        span = max_p - min_p
        slope_ratio = abs(rise_v) / abs(run_v)

        def calc_z(x, y):
            proj = (x - cx) * dx + (y - cy) * dy
            prog = (proj - min_p) / span if span > 0 else 0
            return z_offset + thickness + span * prog * slope_ratio

        top_verts = [[x, y, calc_z(x, y)] for x, y in verts]
        if holes:
            bot_holes = [[[x, y, z_bot] for x, y in h] for h in holes]
            top_holes = [[[x, y, calc_z(x, y)] for x, y in h] for h in holes]
        else:
            bot_holes = top_holes = []
    else:
        z_top = z_offset + thickness
        top_verts = [[x, y, z_top] for x, y in verts]
        bot_holes = [[[x, y, z_bot] for x, y in h] for h in holes] if holes else []
        top_holes = [[[x, y, z_top] for x, y in h] for h in holes] if holes else []
    return bot_verts, top_verts, bot_holes, top_holes, has_slope


def _triangulate_rings(rings: list[list[list[float]]]) -> list[int]:
    flat = [value for ring in rings for vertex in ring for value in vertex[:2]]
    hole_starts = []
    start = 0
    for ring in rings[:-1]:
        start += len(ring)
        hole_starts.append(start)
    triangles = earcut.earcut(flat, hole_starts, 2)
    vertex_count = len(flat) // 2
    if len(triangles) == 3 * (vertex_count + 2 * len(hole_starts) - 2):
        return triangles
    return [
        index
        for triangle in ost_geometry.triangulate_polygon(
            [[(vertex[0], vertex[1]) for vertex in ring] for ring in rings]
        )
        for index in triangle
    ]


def calc_area_faces(
    bot_verts: list[list[float]],
    top_verts: list[list[float]],
    bot_holes: list[list[list[float]]] | None = None,
    top_holes: list[list[list[float]]] | None = None,
) -> tuple[list[list[float]], list[list[int]]]:
    all_v = bot_verts + top_verts
    faces = []
    b_start, t_start = 0, len(bot_verts)
    h_b_starts, h_t_starts = [], []
    if bot_holes and top_holes:
        for bh, th in zip(bot_holes, top_holes, strict=False):
            h_b_starts.append(len(all_v))
            all_v.extend(bh)
            h_t_starts.append(len(all_v))
            all_v.extend(th)

    def triangulate(verts, holes, start_idx, reverse=False):
        if len(verts) < _MIN_POLYGON_VERTICES:
            return
        tris = _triangulate_rings([verts, *(holes or [])])

        def map_idx(vid):
            if vid < len(verts):
                return start_idx + vid
            vid -= len(verts)
            for i, h in enumerate(holes or []):
                if vid < len(h):
                    return (h_b_starts if start_idx == b_start else h_t_starts)[i] + vid
                vid -= len(h)
            return start_idx

        for i in range(0, len(tris), 3):
            if i + 2 < len(tris):
                idxs = [map_idx(tris[i + j]) for j in range(3)]
                faces.append(idxs[::-1] if reverse else idxs)

    triangulate(bot_verts, bot_holes, b_start)
    triangulate(top_verts, top_holes, t_start, True)
    is_ccw = _calc_poly_orient([(v[0], v[1]) for v in bot_verts]) > 0
    n_verts = len(bot_verts)
    for i in range(n_verts):
        j = (i + 1) % n_verts
        bi, bj, ti, tj = b_start + i, b_start + j, t_start + i, t_start + j
        if is_ccw:
            faces.extend([[bi, ti, tj], [bi, tj, bj]])
        else:
            faces.extend([[bi, bj, tj], [bi, tj, ti]])
    if bot_holes and top_holes:
        for idx, (bh, _th) in enumerate(zip(bot_holes, top_holes, strict=False)):
            h_ccw = _calc_poly_orient([(v[0], v[1]) for v in bh]) > 0
            n_h = len(bh)
            hb_s, ht_s = h_b_starts[idx], h_t_starts[idx]
            for i in range(n_h):
                j = (i + 1) % n_h
                bi, bj, ti, tj = hb_s + i, hb_s + j, ht_s + i, ht_s + j
                if h_ccw:
                    faces.extend([[bi, bj, tj], [bi, tj, ti]])
                else:
                    faces.extend([[bi, ti, tj], [bi, tj, bj]])
    return all_v, faces


def get_area_mesh_edges(
    bot_verts: list[list[float]],
    bot_holes: list[list[list[float]]] | None = None,
    top_holes: list[list[list[float]]] | None = None,
) -> list[list[int]]:
    edges = []
    n = len(bot_verts)
    t_s = n
    edges.extend([[i, (i + 1) % n] for i in range(n)])
    edges.extend([[t_s + i, t_s + (i + 1) % n] for i in range(n)])
    edges.extend([[i, t_s + i] for i in range(n)])
    if bot_holes and top_holes:
        v_idx = t_s + n
        for bh, _th in zip(bot_holes, top_holes, strict=False):
            h_n = len(bh)
            hb_s, ht_s = v_idx, v_idx + h_n
            edges.extend([[hb_s + i, hb_s + (i + 1) % h_n] for i in range(h_n)])
            edges.extend([[ht_s + i, ht_s + (i + 1) % h_n] for i in range(h_n)])
            edges.extend([[hb_s + i, ht_s + i] for i in range(h_n)])
            v_idx = ht_s + h_n
    return edges
