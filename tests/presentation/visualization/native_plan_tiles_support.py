from dataclasses import replace

from ost_visualizer.domain.services.plan_tile_pyramid import (
    PlanTileView,
    perspective_tile_view,
)
from ost_visualizer.presentation.visualization.native_page_plane import (
    NativePageImagePlaneData,
)
from ost_visualizer.presentation.visualization.native_plan_tiles import (
    PlanTileResult,
    PlanTileSourceSpec,
)

PAGE_W_PTS = 3024.0
PAGE_H_PTS = 2160.0
PLANE_W = 8064.0
PLANE_H = 5760.0
VIEW_W = 1600
VIEW_H = 900


def write_test_pdf(path, width=400, height=300, content=None):
    stream = content or (
        b"1 0 0 rg 0 0 100 50 re f 0 0 1 rg 300 200 50 80 re f "
        b"0 1 0 rg 20 220 60 60 re f 0 g 3 w 10 10 m 390 290 l S "
        b"0 g 1 w 200 0 m 200 300 l S 0 150 m 400 150 l S"
    )
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {width} {height}] "
            "/Resources << >> /Contents 4 0 R >>"
        ).encode("ascii"),
        f"<< /Length {len(stream)} >>\nstream\n".encode("ascii")
        + stream
        + b"\nendstream",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode("ascii") + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii")
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode("ascii")
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref}\n%%EOF\n"
    ).encode("ascii")
    path.write_bytes(bytes(out))
    return path


def tile_spec(path="sheet.pdf", **changes):
    spec = PlanTileSourceSpec(
        source_path=str(path),
        page_index=0,
        vector=True,
        unrotated_width_pts=PAGE_W_PTS,
        unrotated_height_pts=PAGE_H_PTS,
        rotation=0,
        flip_x=False,
        flip_y=False,
        invert=False,
        bitonal=False,
        base_scale=1.0,
        source_signature=("sheet", 1),
    )
    return replace(spec, **changes)


def plane_data(spec=None, *, visible=True, page_uid="page-1"):
    return NativePageImagePlaneData(
        page_uid=page_uid,
        pixels_rgba=b"\0\0\0\xff",
        width_px=1,
        height_px=1,
        page_width=PLANE_W,
        page_height=PLANE_H,
        plane_x=-PLANE_W / 2.0,
        plane_y=PLANE_H / 2.0,
        plane_z=0.0,
        opacity=1.0,
        visible=visible,
        flip_u=True,
        flip_v=False,
        tile_source=spec if spec is not None else tile_spec(),
    )


def overhead_view(x, y, distance, **options) -> PlanTileView:
    return perspective_tile_view(
        (x, y - 1e-3, distance), (x, y, 0.0), 45.0, VIEW_W, VIEW_H, **options
    )


class FakeTileRenderer:
    def __init__(self):
        self.view = overhead_view(-PLANE_W / 2.0, PLANE_H / 2.0, 6000.0)
        self.tiles = {}
        self.draw_lists = []
        self.uploads = []
        self.removed = []
        self.clears = 0

    def plan_view_state(self):
        return {
            "view_projection": list(self.view.view_projection),
            "eye": self.view.eye,
            "focal_px": self.view.focal_px,
            "viewport": (VIEW_W, VIEW_H),
        }

    def upload_plan_tile(self, tile_id, pixels, width, height, corners, texcoords):
        self.tiles[tile_id] = (len(pixels), width, height, tuple(corners))
        self.uploads.append(tile_id)

    def remove_plan_tile(self, tile_id):
        self.tiles.pop(tile_id, None)
        self.removed.append(tile_id)

    def clear_plan_tiles(self):
        self.tiles.clear()
        self.clears += 1

    def set_plan_tile_draw_list(self, tile_ids):
        self.draw_lists.append(list(tile_ids))

    @property
    def draw_list(self):
        return self.draw_lists[-1] if self.draw_lists else []


class FakeTileWorker:
    def __init__(self):
        self.submitted = []
        self.cancel_all_calls = 0
        self.shutdown_calls = 0
        self.running = False

    def submit(self, jobs):
        self.submitted.append(list(jobs))

    def cancel_all(self):
        self.cancel_all_calls += 1

    def shutdown(self, timeout=None):
        self.shutdown_calls += 1
        return True

    @property
    def pending(self):
        return self.submitted[-1] if self.submitted else []


def finished(job, *, failed=False):
    pixels = None if failed else b"\x80" * (516 * 516 * 4)
    return PlanTileResult(job.generation, job.key, pixels, failed)
