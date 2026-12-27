import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from typing import Any

from ...domain.entities.ai_takeoff import ASSUMPTION_STATUSES, FINGERPRINT_OK
from ...domain.entities.condition import Condition
from ...domain.entities.database_descriptor import DatabaseDescriptor
from ...domain.entities.file_extensions import is_pdf_suffix
from ...domain.services.ai_linework import (
    LINE_KINDS,
    LineSegment,
    classify_linework,
    rgba_hex,
    suggested_min_width,
)
from ...domain.services.ai_sheet_text import (
    ScaleCandidate,
    SheetCandidate,
    TextLine,
    consistent_sheet_numbers,
    plan_scale,
    scale_candidates,
    sheet_number_candidates,
    text_lines,
    title_block_crop,
)
from ...domain.services.condition_quantity_service import compute_page_quantities
from ...domain.services.uom_service import get_uom_label
from ...shared.texts import (
    AI_TAKEOFF_READ_SERVICE_MESSAGE_ONLY_THE_BID_OPEN_IN_OST,
    AI_TAKEOFF_READ_SERVICE_MESSAGE_OPEN_A_BID_IN_OST_VISUALIZER,
)
from ..dtos.ai_takeoff_dtos import (
    COORDINATE_SPACE_KEY,
    ERROR_BID_NOT_OPEN,
    ERROR_INVALID_ARGUMENT,
    ERROR_NOT_FOUND,
    OVERLAY_NOT_SUPPORTED_UNTIL_M1B,
    RENDER_DEFAULT_DPI,
    RENDER_MAX_DPI,
    RENDER_MAX_LONG_SIDE_PX,
    STATUS_EMPTY,
    STATUS_NOT_PDF,
    STATUS_OK,
    STATUS_TRUNCATED,
    AiTakeoffRequestError,
    CropPlan,
    PageSnapshot,
    ResultMeta,
    UntrustedText,
    clamp_limit,
    decode_cursor,
    encode_cursor,
    list_segments_coordinate_space,
    list_text_coordinate_space,
    ok_result,
    sheet_hints_coordinate_space,
)
from ..interfaces.i_ai_takeoff_pdf_source import IAiTakeoffPdfSource
from ..interfaces.i_ai_takeoff_sidecar_repository import IAiTakeoffSidecarRepository
from .ai_takeoff_sidecar_service import load_sidecar_context

_ROTATION_QUARTER_TURN = 90
_ROTATION_HALF_TURN = 180
_ROTATION_THREE_QUARTER_TURN = 270
_BOX_NUMBER_COUNT = 4


QUANTITY_DECIMALS = 4
POINTS_PER_INCH = 72.0
_CONDITION_TYPE_NAMES = {
    Condition.TYPE_LINEAR: "linear",
    Condition.TYPE_AREA: "area",
    Condition.TYPE_COUNT: "count",
    Condition.TYPE_ATTACHMENT: "attachment",
}
_GROUPINGS = ("condition", "page")
TEXT_HINT_MAX_SHEETS = 25
_NO_TEXT = "no_text"
EXTRACTION_SCOPE_PAGE = "page"
EXTRACTION_SCOPE_BOX = "box"
BOX_EXTRACTION_PADDING_PTS = 1.0
SEGMENT_NEW_FIELDS = ("width_pts", "dash_pts", "color", "paint", "curve", "kind")


@dataclass(frozen=True)
class _OpenBid:
    bid_ref: Any
    bid: Any
    pages: list


class AiTakeoffReadService:
    def __init__(
        self,
        project_data,
        pdf_source: IAiTakeoffPdfSource,
        sidecar_repository: IAiTakeoffSidecarRepository,
        descriptor_resolver: Callable[[str], DatabaseDescriptor | None],
    ):
        self._project_data = project_data
        self._pdf_source = pdf_source
        self._sidecar_repository = sidecar_repository
        self._descriptor_resolver = descriptor_resolver

    def list_sheets(
        self,
        bid_uid: str | None = None,
        cursor: str | None = None,
        limit: Any = None,
        text_hints: Any = None,
    ) -> dict:
        if text_hints is not None and not isinstance(text_hints, bool):
            raise AiTakeoffRequestError(
                ERROR_INVALID_ARGUMENT, "text_hints must be true or false"
            )
        open_bid = self._open_bid(bid_uid)
        sheets = [self._sheet(page) for page in open_bid.pages]
        page, meta = _paginate(
            sheets, cursor, limit, TEXT_HINT_MAX_SHEETS if text_hints else None
        )
        return ok_result(
            {
                "bid_uid": open_bid.bid.uid,
                "bid_name": UntrustedText.of(open_bid.bid.name).to_dict(),
                "sheets": page,
            },
            _page_status(page, meta),
            meta,
        )

    def page_text_lines(self, snapshot: PageSnapshot) -> tuple[str, list[TextLine]]:
        frame = self._raw_frame(snapshot)
        if isinstance(frame, str):
            return frame, []
        runs = []
        for run in self._pdf_source.get_text_runs(
            snapshot.image_path, snapshot.page_index
        ):
            left, top, right, bottom = _bounds(
                (
                    _raw_to_page(run.left, run.top, frame),
                    _raw_to_page(run.right, run.bottom, frame),
                )
            )
            runs.append((str(run.text), left, top, right, bottom))
        return STATUS_OK, text_lines(runs)

    def sheet_hint_snapshots(self, result: dict) -> list[PageSnapshot]:
        listed = [
            self.page_snapshot(sheet["page_uid"]) for sheet in result["data"]["sheets"]
        ]
        sources = {snapshot.image_path for snapshot in listed if snapshot.is_pdf}
        seen = {snapshot.uid for snapshot in listed}
        context = [
            self.page_snapshot(page.uid)
            for page in self._open_bid(None).pages
            if page.uid not in seen and (page.image_path or "") in sources
        ]
        return listed + [snapshot for snapshot in context if snapshot.is_pdf]

    def sheet_text_hints(self, result: dict, snapshots: list[PageSnapshot]) -> dict:
        pages = []
        for snapshot in snapshots:
            frame = self._raw_frame(snapshot)
            if isinstance(frame, str):
                size = (snapshot.width_pts, snapshot.height_pts)
                pages.append((snapshot, size, frame, []))
                continue
            raw_w, raw_h, rotation = frame
            size = (raw_h, raw_w) if rotation in (90, 270) else (raw_w, raw_h)
            _status, lines = self.page_text_lines(snapshot)
            pages.append((snapshot, size, "" if lines else _NO_TEXT, lines))
        chosen: dict = {}
        by_source: dict = {}
        for snapshot, (width, height), reason, lines in pages:
            if not reason:
                by_source.setdefault(snapshot.image_path, []).append(
                    (
                        snapshot.uid,
                        width,
                        height,
                        sheet_number_candidates(lines, width, height),
                    )
                )
        for members in by_source.values():
            picks = consistent_sheet_numbers(
                [
                    (width, height, candidates)
                    for _uid, width, height, candidates in members
                ]
            )
            for (uid, _w, _h, _c), pick in zip(members, picks, strict=False):
                chosen[uid] = pick
        by_uid = {
            snapshot.uid: (size, reason, lines)
            for snapshot, size, reason, lines in pages
        }
        for sheet in result["data"]["sheets"]:
            (width, height), reason, lines = by_uid[sheet["page_uid"]]
            sheet["text_hints"] = _text_hint(
                width, height, reason, lines, chosen.get(sheet["page_uid"])
            )
        result["data"][COORDINATE_SPACE_KEY] = sheet_hints_coordinate_space()
        return result

    def get_quantities(
        self, bid_uid: str | None = None, group_by: str = "condition"
    ) -> dict:
        if group_by not in _GROUPINGS:
            raise AiTakeoffRequestError(
                ERROR_INVALID_ARGUMENT, "group_by must be condition or page"
            )
        open_bid = self._open_bid(bid_uid)
        conditions = self._project_data.get_bid_conditions()
        if group_by == "condition":
            rows = self._quantity_rows(
                conditions, self._project_data.get_all_takeoffs()
            )
        else:
            rows = []
            for page in open_bid.pages:
                for row in self._quantity_rows(
                    conditions, self._project_data.get_page_takeoffs(page.uid)
                ):
                    rows.append({"page_uid": page.uid, **row})
        return ok_result(
            {"group_by": group_by, "rows": rows, "assumption_ids": []},
            STATUS_OK if rows else STATUS_EMPTY,
        )

    def list_levels(self, bid_uid: str | None = None) -> dict:
        status, sidecar = self._sidecar(self._open_bid(bid_uid))
        levels = []
        if sidecar is not None:
            registered = {}
            for registration in sidecar.registrations:
                registered.setdefault(registration.level_uid, []).append(
                    registration.page_uid
                )
            levels = [
                {
                    "uid": level.uid,
                    "name": UntrustedText.of(level.name).to_dict(),
                    "top_elev_in": level.top_elev_in,
                    "sheet_page_uids": registered.get(level.uid, []),
                }
                for level in sidecar.levels
            ]
        return ok_result(
            {"sidecar_status": status, "levels": levels},
            STATUS_OK if levels else STATUS_EMPTY,
        )

    def list_assumptions(
        self, bid_uid: str | None = None, status: str | None = None
    ) -> dict:
        if status is not None and status not in ASSUMPTION_STATUSES:
            raise AiTakeoffRequestError(
                ERROR_INVALID_ARGUMENT, "status must be open, accepted or overridden"
            )
        sidecar_status, sidecar = self._sidecar(self._open_bid(bid_uid))
        assumptions = []
        if sidecar is not None:
            assumptions = [
                {
                    "uid": item.uid,
                    "value": UntrustedText.of(item.value).to_dict(),
                    "reason": UntrustedText.of(item.reason).to_dict(),
                    "sheet_ref": UntrustedText.of(item.sheet_ref).to_dict(),
                    "impact": item.impact,
                    "status": item.status,
                }
                for item in sidecar.assumptions
                if status is None or item.status == status
            ]
        return ok_result(
            {"sidecar_status": sidecar_status, "assumptions": assumptions},
            STATUS_OK if assumptions else STATUS_EMPTY,
        )

    def page_snapshot(self, page_uid: Any) -> PageSnapshot:
        self._open_bid(None)
        if not isinstance(page_uid, str) or not page_uid:
            raise AiTakeoffRequestError(ERROR_INVALID_ARGUMENT, "page_uid is required")
        page = self._project_data.get_page(page_uid)
        if page is None:
            raise AiTakeoffRequestError(ERROR_NOT_FOUND, "Unknown page_uid")
        return PageSnapshot(
            uid=page.uid,
            image_path=page.image_path or "",
            page_index=int(page.page_index or 0),
            width_pts=float(page.width_pts or 0.0),
            height_pts=float(page.height_pts or 0.0),
            ost_per_page_point=_ost_per_page_point(page),
            is_pdf=bool(page.image_path) and is_pdf_suffix(page.image_path),
        )

    def list_text(
        self,
        snapshot: PageSnapshot,
        bbox_pts: Any = None,
        query: Any = None,
        cursor: str | None = None,
        limit: Any = None,
    ) -> dict:
        box = _optional_box(bbox_pts)
        if query is not None and not isinstance(query, str):
            raise AiTakeoffRequestError(ERROR_INVALID_ARGUMENT, "query must be text")
        needle = (query or "").strip().casefold()
        frame = self._raw_frame(snapshot)
        if isinstance(frame, str):
            return ok_result(
                {
                    "page_uid": snapshot.uid,
                    "runs": [],
                    COORDINATE_SPACE_KEY: list_text_coordinate_space(),
                },
                frame,
            )
        runs = []
        for run in self._pdf_source.get_text_runs(
            snapshot.image_path, snapshot.page_index
        ):
            if needle and needle not in str(run.text).casefold():
                continue
            corners = (
                _raw_to_page(run.left, run.top, frame),
                _raw_to_page(run.right, run.bottom, frame),
            )
            bbox = _bounds(corners)
            if box is not None and not _intersects(bbox, box):
                continue
            runs.append(
                {
                    "text": UntrustedText.of(run.text).to_dict(),
                    "bbox_pts": bbox,
                    "bbox_ost": _scale_values(bbox, snapshot.ost_per_page_point),
                }
            )
        page, meta = _paginate(runs, cursor, limit)
        return ok_result(
            {
                "page_uid": snapshot.uid,
                "runs": page,
                COORDINATE_SPACE_KEY: list_text_coordinate_space(),
            },
            _page_status(page, meta),
            meta,
        )

    def list_segments(
        self,
        snapshot: PageSnapshot,
        bbox_pts: Any = None,
        cursor: str | None = None,
        limit: Any = None,
        kinds: Any = None,
    ) -> dict:
        box = _optional_box(bbox_pts)
        wanted = _kinds(kinds)
        status, linework, truncated, scope = self.page_linework_scoped(snapshot, box)
        if status != STATUS_OK:
            return ok_result(
                {
                    "page_uid": snapshot.uid,
                    "segments": [],
                    COORDINATE_SPACE_KEY: list_segments_coordinate_space(),
                },
                status,
            )
        lines = [line for _segment_id, line in linework]
        line_kinds = classify_linework(lines)
        segments = []
        for (segment_id, line), kind in zip(linework, line_kinds, strict=False):
            p1 = (line.x1, line.y1)
            p2 = (line.x2, line.y2)
            if box is not None and not _intersects(_bounds((p1, p2)), box):
                continue
            if wanted is not None and kind not in wanted:
                continue
            segments.append(
                {
                    "id": segment_id,
                    "p1_pts": list(p1),
                    "p2_pts": list(p2),
                    "p1_ost": _scale_values(list(p1), snapshot.ost_per_page_point),
                    "p2_ost": _scale_values(list(p2), snapshot.ost_per_page_point),
                    "length_pts": math.hypot(p2[0] - p1[0], p2[1] - p1[1]),
                    "width_pts": line.width,
                    "dash_pts": list(line.dash),
                    "color": line.color or None,
                    "paint": _paint(line),
                    "curve": line.curve,
                    "kind": kind,
                }
            )
        page, meta = _paginate(segments, cursor, limit)
        return ok_result(
            {
                "page_uid": snapshot.uid,
                "segments": page,
                "new_fields": list(SEGMENT_NEW_FIELDS),
                "extraction_truncated": truncated,
                "extraction_scope": scope,
                "suggested_min_width": suggested_min_width(lines),
                COORDINATE_SPACE_KEY: list_segments_coordinate_space(),
            },
            _page_status(page, meta),
            meta,
        )

    def page_linework(
        self, snapshot: PageSnapshot
    ) -> tuple[str, list[tuple[str, LineSegment]], bool]:
        status, linework, truncated, _scope = self.page_linework_scoped(snapshot)
        return status, linework, truncated

    def page_linework_scoped(
        self, snapshot: PageSnapshot, box: tuple | None = None
    ) -> tuple[str, list[tuple[str, LineSegment]], bool, str]:
        frame = self._raw_frame(snapshot)
        if isinstance(frame, str):
            return frame, [], False, EXTRACTION_SCOPE_PAGE
        extraction = self._pdf_source.get_path_segments(
            snapshot.image_path, snapshot.page_index
        )
        scope = EXTRACTION_SCOPE_PAGE
        if extraction.truncated and box is not None:
            left, top, right, bottom = box
            padded = (
                left - BOX_EXTRACTION_PADDING_PTS,
                top - BOX_EXTRACTION_PADDING_PTS,
                right + BOX_EXTRACTION_PADDING_PTS,
                bottom + BOX_EXTRACTION_PADDING_PTS,
            )
            extraction = self._pdf_source.get_path_segments(
                snapshot.image_path,
                snapshot.page_index,
                _page_box_to_raw(padded, frame),
            )
            scope = EXTRACTION_SCOPE_BOX
        linework = []
        for index, segment in enumerate(extraction.segments):
            p1 = _raw_to_page(segment.x1, segment.y1, frame)
            p2 = _raw_to_page(segment.x2, segment.y2, frame)
            linework.append(
                (segment.segment_id or f"s{index}", _line_segment(segment, p1, p2))
            )
        if scope == EXTRACTION_SCOPE_BOX:
            linework = _unclip_groups(linework, padded)
        return STATUS_OK, linework, bool(extraction.truncated), scope

    def open_bid_ref(self):
        return self._open_bid(None).bid_ref

    def are_condition_folders_unread(self, database_id: str, bid_uid: str) -> bool:
        bid_ref = self._project_data.get_current_bid_ref()
        return (
            bid_ref is not None
            and (str(bid_ref.file_path), str(bid_ref.bid_uid)) == (database_id, bid_uid)
            and self._project_data.are_condition_folders_unread()
        )

    def page_entity(self, page_uid: Any):
        self._open_bid(None)
        page = (
            self._project_data.get_page(page_uid) if isinstance(page_uid, str) else None
        )
        if page is None:
            raise AiTakeoffRequestError(ERROR_NOT_FOUND, "Unknown page_uid")
        return page

    def page_segments_pts(self, snapshot: PageSnapshot, box: tuple | None) -> tuple:
        status, linework, _truncated = self.page_linework(snapshot)
        if status != STATUS_OK:
            return status, []
        segments = []
        for _segment_id, line in linework:
            if box is not None and not _intersects(
                _bounds(((line.x1, line.y1), (line.x2, line.y2))), box
            ):
                continue
            segments.append(line.points)
        return STATUS_OK, segments

    def plan_crop(
        self, snapshot: PageSnapshot, crop_pts: Any = None, dpi: Any = None
    ) -> CropPlan:
        if snapshot.width_pts <= 0.0 or snapshot.height_pts <= 0.0:
            raise AiTakeoffRequestError(ERROR_INVALID_ARGUMENT, "Page has no size")
        resolution = _dpi(dpi)
        if crop_pts is None:
            x, y, width, height = 0.0, 0.0, snapshot.width_pts, snapshot.height_pts
        else:
            x, y, width, height = _numbers(crop_pts, "crop_pts")
            if width <= 0.0 or height <= 0.0:
                raise AiTakeoffRequestError(
                    ERROR_INVALID_ARGUMENT, "crop_pts width and height must be positive"
                )
        left = max(0.0, x)
        top = max(0.0, y)
        right = min(snapshot.width_pts, x + width)
        bottom = min(snapshot.height_pts, y + height)
        if right <= left or bottom <= top:
            raise AiTakeoffRequestError(
                ERROR_INVALID_ARGUMENT, "crop_pts does not overlap the page"
            )
        frame_w = right - left
        frame_h = bottom - top
        scale = min(
            resolution / POINTS_PER_INCH,
            RENDER_MAX_LONG_SIDE_PX / max(frame_w, frame_h),
        )
        k = snapshot.ost_per_page_point
        return CropPlan(
            page_uid=snapshot.uid,
            file_path=snapshot.image_path,
            page_index=snapshot.page_index,
            frame_pts=(left, top, frame_w, frame_h),
            scale=scale,
            width_px=max(1, min(RENDER_MAX_LONG_SIDE_PX, round(frame_w * scale))),
            height_px=max(1, min(RENDER_MAX_LONG_SIDE_PX, round(frame_h * scale))),
            px_to_page_pts=(1.0 / scale, 0.0, 0.0, 1.0 / scale, left, top),
            page_pts_to_ost=None if k is None else (k, 0.0, 0.0, k, 0.0, 0.0),
        )

    @staticmethod
    def overlay_status(overlay_ids: Any) -> str | None:
        if overlay_ids is None:
            return None
        if not isinstance(overlay_ids, list) or not all(
            isinstance(item, str) for item in overlay_ids
        ):
            raise AiTakeoffRequestError(
                ERROR_INVALID_ARGUMENT, "overlay_ids must be a list of ids"
            )
        return OVERLAY_NOT_SUPPORTED_UNTIL_M1B

    def _open_bid(self, bid_uid: str | None) -> _OpenBid:
        bid_ref = self._project_data.get_current_bid_ref()
        bid = self._project_data.get_current_bid()
        if bid_ref is None or bid is None:
            raise AiTakeoffRequestError(
                ERROR_BID_NOT_OPEN,
                AI_TAKEOFF_READ_SERVICE_MESSAGE_OPEN_A_BID_IN_OST_VISUALIZER,
            )
        if bid_uid is not None and str(bid_uid) != str(bid.uid):
            raise AiTakeoffRequestError(
                ERROR_BID_NOT_OPEN,
                AI_TAKEOFF_READ_SERVICE_MESSAGE_ONLY_THE_BID_OPEN_IN_OST,
            )
        pages = sorted(
            self._project_data.get_all_pages(),
            key=lambda page: (page.sequence, page.uid),
        )
        return _OpenBid(bid_ref, bid, pages)

    def _sheet(self, page) -> dict:
        if not page.image_path:
            source = "blank"
        elif is_pdf_suffix(page.image_path):
            source = "pdf"
        else:
            source = "image"
        return {
            "page_uid": page.uid,
            "name": UntrustedText.of(page.name).to_dict(),
            "sheet_no": UntrustedText.of(page.sheet_no).to_dict(),
            "sequence": page.sequence,
            "size_pts": [float(page.width_pts), float(page.height_pts)],
            "scale": {
                "sf1": float(page.scale_factor1),
                "sf2": float(page.scale_factor2),
            },
            "ost_inches_per_page_point": _ost_per_page_point(page),
            "source": source,
            "takeoff_count": len(self._project_data.get_page_takeoffs(page.uid)),
        }

    @staticmethod
    def _quantity_rows(conditions: dict, takeoffs: Iterable) -> list:
        takeoff_list = list(takeoffs)
        counts = {}
        hole_counts = {}
        for takeoff in takeoff_list:
            condition = conditions.get(takeoff.condition_uid)
            if takeoff.is_hole and condition is not None and condition.is_area:
                hole_counts[takeoff.condition_uid] = (
                    hole_counts.get(takeoff.condition_uid, 0) + 1
                )
                continue
            counts[takeoff.condition_uid] = counts.get(takeoff.condition_uid, 0) + 1
        totals = compute_page_quantities(conditions, takeoff_list)
        rows = []
        for condition_uid in sorted(totals):
            condition = conditions[condition_uid]
            quantities = [
                {"value": round(value, QUANTITY_DECIMALS), "uom": get_uom_label(uom)}
                for value, uom in zip(
                    totals[condition_uid],
                    (condition.uom1, condition.uom2, condition.uom3),
                    strict=False,
                )
                if uom is not None and uom >= 0
            ]
            rows.append(
                {
                    "condition_uid": condition_uid,
                    "name": UntrustedText.of(condition.name).to_dict(),
                    "type": _CONDITION_TYPE_NAMES.get(
                        condition.condition_type, "other"
                    ),
                    "takeoff_count": counts.get(condition_uid, 0),
                    "hole_count": hole_counts.get(condition_uid, 0),
                    "quantities": quantities,
                }
            )
        return rows

    def _sidecar(self, open_bid: _OpenBid):
        context = load_sidecar_context(
            open_bid.bid_ref,
            open_bid.bid,
            open_bid.pages,
            self._descriptor_resolver,
            self._sidecar_repository,
        )
        if context.status != FINGERPRINT_OK:
            return context.status, None
        return FINGERPRINT_OK, context.sidecar

    def _raw_frame(self, snapshot: PageSnapshot):
        if not snapshot.is_pdf:
            return STATUS_NOT_PDF
        info = self._pdf_source.get_page_info(snapshot.image_path, snapshot.page_index)
        if info.status != STATUS_OK:
            return info.status
        raw_w = info.crop_width_pts or info.media_width_pts or info.effective_width_pts
        raw_h = (
            info.crop_height_pts or info.media_height_pts or info.effective_height_pts
        )
        return float(raw_w), float(raw_h), int(info.intrinsic_rotation or 0) % 360


def _ost_per_page_point(page) -> float | None:
    sf1 = float(page.scale_factor1 or 0.0)
    sf2 = float(page.scale_factor2 or 0.0)
    if sf1 <= 0.0 or sf2 <= 0.0:
        return None
    return sf2 / (POINTS_PER_INCH * sf1)


def _raw_to_page(x: float, y: float, frame: tuple) -> tuple:
    raw_w, raw_h, rotation = frame
    x = float(x)
    y = float(y)
    if rotation == _ROTATION_QUARTER_TURN:
        return y, x
    if rotation == _ROTATION_HALF_TURN:
        return raw_w - x, y
    if rotation == _ROTATION_THREE_QUARTER_TURN:
        return raw_h - y, raw_w - x
    return x, raw_h - y


def _line_segment(segment, p1: tuple, p2: tuple) -> LineSegment:
    style = segment.style
    if style is None:
        return LineSegment(
            p1[0],
            p1[1],
            p2[0],
            p2[1],
            curve=segment.curve,
            closed=segment.closed,
            group=segment.group,
        )
    return LineSegment(
        p1[0],
        p1[1],
        p2[0],
        p2[1],
        width=float(style.width_pts) if style.stroked else None,
        dash=tuple(float(value) for value in style.dash_pts) if style.stroked else (),
        color=rgba_hex(style.stroke_rgba if style.stroked else style.fill_rgba),
        stroked=bool(style.stroked),
        filled=bool(style.filled),
        closed=segment.closed,
        curve=segment.curve,
        group=segment.group,
    )


def _paint(line: LineSegment) -> str | None:
    if not line.color:
        return None
    if line.stroked and line.filled:
        return "stroke_fill"
    return "stroke" if line.stroked else "fill"


def _kinds(kinds: Any) -> frozenset | None:
    if kinds is None:
        return None
    if not isinstance(kinds, list) or any(kind not in LINE_KINDS for kind in kinds):
        raise AiTakeoffRequestError(
            ERROR_INVALID_ARGUMENT, f"kinds must be a list of {', '.join(LINE_KINDS)}"
        )
    return frozenset(kinds)


def _text_hint(
    width: float,
    height: float,
    reason: str,
    lines: list[TextLine],
    pick: SheetCandidate | None,
) -> dict:
    scales = scale_candidates(lines)
    plan = plan_scale(scales)
    return {
        "text_extractable": bool(lines),
        "reason": reason or None,
        "sheet_number": (
            None if pick is None else UntrustedText.of(pick.number).to_dict()
        ),
        "sheet_number_source": None if pick is None else pick.source,
        "sheet_number_bbox_pts": None if pick is None else list(pick.bbox),
        "scale_candidates": [
            {
                "label": candidate.label,
                "sf1_sf2": _sf_pair(candidate),
                "bbox_pts": list(candidate.bbox),
                "view_title": UntrustedText.of(candidate.view_title).to_dict(),
                "view_kind": candidate.view_kind or None,
            }
            for candidate in scales
        ],
        "plan_scale": {
            "status": plan.status,
            "label": None if plan.candidate is None else plan.candidate.label,
            "sf1_sf2": None if plan.candidate is None else _sf_pair(plan.candidate),
        },
        "title_block_crop_pts": title_block_crop(width, height, pick),
    }


def _sf_pair(candidate: ScaleCandidate) -> list | None:
    if not candidate.sf1 or not candidate.sf2:
        return None
    return [candidate.sf1, candidate.sf2]


def _unclip_groups(linework: list, box: tuple) -> list:
    left, top, right, bottom = box
    clipped = {
        line.group
        for _segment_id, line in linework
        if line.group
        and (
            min(line.x1, line.x2) < left
            or max(line.x1, line.x2) > right
            or min(line.y1, line.y2) < top
            or max(line.y1, line.y2) > bottom
        )
    }
    return [
        (segment_id, replace(line, group="") if line.group in clipped else line)
        for segment_id, line in linework
    ]


def _page_to_raw(x: float, y: float, frame: tuple) -> tuple:
    raw_w, raw_h, rotation = frame
    if rotation == _ROTATION_QUARTER_TURN:
        return y, x
    if rotation == _ROTATION_HALF_TURN:
        return raw_w - x, y
    if rotation == _ROTATION_THREE_QUARTER_TURN:
        return raw_w - y, raw_h - x
    return x, raw_h - y


def _page_box_to_raw(box: tuple, frame: tuple) -> tuple:
    left, top, right, bottom = box
    corners = [_page_to_raw(x, y, frame) for x, y in ((left, top), (right, bottom))]
    xs = [corner[0] for corner in corners]
    ys = [corner[1] for corner in corners]
    return min(xs), min(ys), max(xs), max(ys)


def _bounds(points) -> list:
    xs = [point[0] for point in points]
    ys = [point[1] for point in points]
    return [min(xs), min(ys), max(xs), max(ys)]


def _intersects(bounds: list, box: tuple) -> bool:
    left, top, right, bottom = box
    return not (
        bounds[2] < left or bounds[0] > right or bounds[3] < top or bounds[1] > bottom
    )


def _scale_values(values: list, factor: float | None) -> list | None:
    if factor is None:
        return None
    return [value * factor for value in values]


def _numbers(values: Any, label: str) -> tuple:
    if not isinstance(values, list) or len(values) != _BOX_NUMBER_COUNT:
        raise AiTakeoffRequestError(
            ERROR_INVALID_ARGUMENT, f"{label} needs four numbers"
        )
    numbers = []
    for value in values:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise AiTakeoffRequestError(
                ERROR_INVALID_ARGUMENT, f"{label} needs numbers"
            )
        number = float(value)
        if not math.isfinite(number):
            raise AiTakeoffRequestError(
                ERROR_INVALID_ARGUMENT, f"{label} must be finite"
            )
        numbers.append(number)
    return tuple(numbers)


def _optional_box(bbox_pts: Any) -> tuple | None:
    if bbox_pts is None:
        return None
    left, top, right, bottom = _numbers(bbox_pts, "bbox_pts")
    if right <= left or bottom <= top:
        raise AiTakeoffRequestError(
            ERROR_INVALID_ARGUMENT, "bbox_pts must be [left, top, right, bottom]"
        )
    return left, top, right, bottom


def _dpi(dpi: Any) -> float:
    if dpi is None:
        return RENDER_DEFAULT_DPI
    if isinstance(dpi, bool) or not isinstance(dpi, (int, float)):
        raise AiTakeoffRequestError(ERROR_INVALID_ARGUMENT, "dpi must be a number")
    value = float(dpi)
    if not math.isfinite(value) or value < 1.0 or value > RENDER_MAX_DPI:
        raise AiTakeoffRequestError(
            ERROR_INVALID_ARGUMENT, f"dpi must be between 1 and {RENDER_MAX_DPI:g}"
        )
    return value


def _paginate(items: list, cursor: str | None, limit: Any, cap: int | None = None):
    try:
        offset = decode_cursor(cursor)
        size = clamp_limit(limit)
    except ValueError as exc:
        raise AiTakeoffRequestError(ERROR_INVALID_ARGUMENT, str(exc)) from exc
    if cap is not None:
        size = min(size, cap)
    page = items[offset : offset + size]
    end = offset + len(page)
    next_cursor = encode_cursor(end) if end < len(items) else None
    meta = ResultMeta(
        limit=size,
        returned_count=len(page),
        total_count=len(items),
        next_cursor=next_cursor,
    )
    return page, meta


def _page_status(page: list, meta: ResultMeta) -> str:
    if meta.next_cursor is not None:
        return STATUS_TRUNCATED
    return STATUS_OK if page else STATUS_EMPTY
