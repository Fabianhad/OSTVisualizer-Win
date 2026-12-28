from collections.abc import Callable, Iterable, Mapping
from dataclasses import replace

from ...application.dtos.collaboration_dtos import PlanItemsPastePayload
from ...application.dtos.paste_ref_remap_dto import TAKEOFF_LINK_PROPERTIES
from .undo_redo_service import TakeoffHistoryTarget


def linked_takeoff_uids(item) -> set[str]:
    return {
        str(item.properties[name])
        for name in TAKEOFF_LINK_PROPERTIES
        if item.properties.get(name) not in (None, "", "0", 0)
    }


def takeoff_link_targets(
    data, bid_ref, uids: Iterable[str]
) -> dict[str, TakeoffHistoryTarget]:
    takeoffs = {uid: data.get_takeoff(uid) for uid in uids}
    return {
        uid: TakeoffHistoryTarget(bid_ref, str(takeoff.page_uid), uid)
        for uid, takeoff in takeoffs.items()
        if takeoff is not None
    }


def payload_linked_takeoff_uids(payload: PlanItemsPastePayload) -> set[str]:
    linked = {
        uid for spec in payload.annotation_specs for uid in linked_takeoff_uids(spec)
    }
    if payload.removed_takeoff_rows is not None:
        for owner, _column, target in payload.removed_takeoff_rows.references:
            linked.update((owner, target))
    return linked.difference(payload.takeoff_source_uids)


def current_takeoff_links(
    data, targets: Mapping[str, TakeoffHistoryTarget]
) -> dict[str, str]:
    takeoffs = {uid: data.get_takeoff(target.uid) for uid, target in targets.items()}
    return {
        uid: target.uid
        for uid, target in targets.items()
        if target.available
        and takeoffs[uid] is not None
        and str(takeoffs[uid].page_uid) == target.page_uid
    }


def items_with_links(items: Iterable, linked: Callable[[str], str | None]) -> list:
    result = []
    for item in items:
        properties = dict(item.properties)
        for name in TAKEOFF_LINK_PROPERTIES:
            if properties.get(name) in (None, "", "0", 0):
                continue
            uid = linked(str(properties[name]))
            if uid is None:
                del properties[name]
            else:
                properties[name] = uid
        result.append(replace(item, properties=properties))
    return result


def payload_with_current_links(
    data, payload: PlanItemsPastePayload, targets: Mapping[str, TakeoffHistoryTarget]
) -> PlanItemsPastePayload:
    moved = current_takeoff_links(data, targets)
    known = {*payload.takeoff_source_uids, *moved}
    removed = payload.removed_takeoff_rows
    if removed is not None:
        removed = replace(
            removed,
            references=tuple(
                reference
                for reference in removed.references
                if reference[0] in known and reference[2] in known
            ),
        )
    return replace(
        payload,
        annotation_specs=tuple(
            items_with_links(
                payload.annotation_specs, lambda uid: uid if uid in known else None
            )
        ),
        removed_takeoff_rows=removed,
        moved_takeoff_uids=tuple(sorted(moved.items())),
    )
