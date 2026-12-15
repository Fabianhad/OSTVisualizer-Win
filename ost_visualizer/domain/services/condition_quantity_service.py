import logging
from collections import defaultdict

from ..entities.condition import Condition
from ..entities.takeoff import Takeoff
from .uom_service import (
    CALC_AREA_VOLUME,
    CALC_VOLUME,
    UOM_CUBIC_YARDS,
    UOM_EACH,
    ConditionQuantityRequest,
    calculate_condition_quantities,
    is_supported_condition_type,
)

logger = logging.getLogger(__name__)


def compute_takeoff_cubic_yards(
    condition: Condition,
    takeoff: Takeoff,
    hole_takeoffs: list[Takeoff] | None = None,
) -> float:
    volume_calc_type = CALC_AREA_VOLUME if condition.is_area else CALC_VOLUME
    cubic_yards, _unused_q2, _unused_q3 = calculate_condition_quantities(
        ConditionQuantityRequest(
            condition_type=condition.condition_type,
            calc_type1=volume_calc_type,
            calc_type2=0,
            calc_type3=0,
            uom1=UOM_CUBIC_YARDS,
            uom2=UOM_EACH,
            uom3=UOM_EACH,
            width=condition.width,
            height=condition.height,
            depth=condition.depth,
            thickness=condition.thickness,
            position=takeoff.position,
            hole_positions=[hole.position for hole in (hole_takeoffs or [])],
            rise=condition.rise,
            run=condition.run,
            grid_size1=condition.grid_size1,
            grid_size2=condition.grid_size2,
            gap=condition.gap,
            curve=takeoff.curve,
            round_quantity=condition.round_quantity,
            round_up=condition.round_up,
        )
    )
    return -cubic_yards if takeoff.is_negative else cubic_yards


def compute_page_quantities(
    conditions: dict[str, Condition],
    takeoffs: list[Takeoff],
    only_condition_uids: set[str] | None = None,
) -> dict[str, tuple[float, float, float]]:
    by_condition: dict[str, list[Takeoff]] = defaultdict(list)
    for t in takeoffs:
        if only_condition_uids and t.condition_uid not in only_condition_uids:
            continue
        by_condition[t.condition_uid].append(t)
    holes_by_parent: dict[str, list[Takeoff]] = defaultdict(list)
    for t in takeoffs:
        if t.parent_uid and t.parent_uid not in ("0", "None"):
            holes_by_parent[t.parent_uid].append(t)
    result: dict[str, tuple[float, float, float]] = {}
    if only_condition_uids:
        for cond_uid in only_condition_uids:
            if cond_uid in conditions:
                result[cond_uid] = (0.0, 0.0, 0.0)
    for cond_uid, cond_takeoffs in by_condition.items():
        condition = conditions.get(cond_uid)
        if not condition:
            continue
        if not is_supported_condition_type(condition.condition_type):
            logger.warning(
                "Skipping quantities for condition %s (%r): unsupported condition type %s",
                cond_uid,
                condition.name,
                condition.condition_type,
            )
            result[cond_uid] = (0.0, 0.0, 0.0)
            continue
        total_q1 = 0.0
        total_q2 = 0.0
        total_q3 = 0.0
        primaries = [
            t
            for t in cond_takeoffs
            if not condition.is_area
            or not t.parent_uid
            or t.parent_uid in ("0", "None")
        ]
        for t in primaries:
            hole_positions = None
            attachment_footprint = 0.0
            attachment_perimeter = 0.0
            children = holes_by_parent.get(t.uid)
            if children:
                hole_positions = []
                for child in children:
                    child_condition = conditions.get(child.condition_uid)
                    if child_condition is None or child.page_uid != t.page_uid:
                        continue
                    if child_condition.is_area and child.position:
                        hole_positions.append(child.position)
                    elif child_condition.is_attachment:
                        width, depth = child_condition.width, child_condition.depth
                        attachment_footprint += width * depth
                        attachment_perimeter += 2.0 * (width + depth)
            sign = -1.0 if t.is_negative else 1.0
            q1, q2, q3 = calculate_condition_quantities(
                ConditionQuantityRequest(
                    condition_type=condition.condition_type,
                    calc_type1=condition.calc_type1,
                    calc_type2=condition.calc_type2,
                    calc_type3=condition.calc_type3,
                    uom1=condition.uom1,
                    uom2=condition.uom2,
                    uom3=condition.uom3,
                    width=condition.width,
                    height=condition.height,
                    depth=condition.depth,
                    thickness=condition.thickness,
                    position=t.position,
                    hole_positions=hole_positions,
                    attachment_footprint=attachment_footprint,
                    attachment_perimeter=attachment_perimeter,
                    rise=condition.rise,
                    run=condition.run,
                    grid_size1=condition.grid_size1,
                    grid_size2=condition.grid_size2,
                    gap=condition.gap,
                    curve=t.curve,
                    round_quantity=condition.round_quantity,
                    round_up=condition.round_up,
                )
            )
            total_q1 += q1 * sign
            total_q2 += q2 * sign
            total_q3 += q3 * sign
        result[cond_uid] = (total_q1, total_q2, total_q3)
    return result
