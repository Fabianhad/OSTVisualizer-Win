from __future__ import annotations

import base64
import logging
from typing import TYPE_CHECKING

from .....domain.dtos.tower_crane_placement_dto import (
    INCHES_PER_METRE,
    TowerCranePlacement,
)
from ....errors import there_is_no_tower_crane_kit
from ....texts import (
    TOWER_CRANE_SCENE_LOG_TOWER_CRANE_COULD_NOT_BE_LAID,
    TOWER_CRANE_SCENE_LOG_TOWER_CRANE_KIT_IS_MISSING_OR,
)
from ...assets.tower_crane_asset import native_instance_corners
from ...assets.tower_crane_models import tower_crane_kit, tower_crane_layout
from ...services.color_service import parse_hex_color
from .hover_text import hover_name

if TYPE_CHECKING:
    from collections.abc import Iterable

    from .....application.dtos.scene_data_dto import (
        SceneTowerCraneKit,
        SceneTowerCraneLayout,
        SceneTowerCranePlacement,
        SceneTowerCranes,
    )
    from .....domain.dtos.mesh_metadata_dto import MeshMetadata
    from .....domain.entities.tower_crane_spec import TowerCraneSpec
    from ...core.mesh_generator import MeshData

logger = logging.getLogger(__name__)


def _to_export(point: tuple[float, float, float]) -> list[float]:
    x, y, z = point
    return [float(x), float(z), float(-y)]


def _require_tower_crane_kit(kit, model_id: str):
    if kit is None:
        raise there_is_no_tower_crane_kit(model_id)
    return kit


def _embed_kit(model_id: str, kits: list[SceneTowerCraneKit]) -> int | None:
    kit = tower_crane_kit(model_id)
    try:
        data = _require_tower_crane_kit(kit, model_id).read_bytes()
    except (OSError, ValueError):
        logger.warning(
            TOWER_CRANE_SCENE_LOG_TOWER_CRANE_KIT_IS_MISSING_OR.format(
                model_id=model_id
            ),
            exc_info=True,
        )
        return None
    kits.append(
        {
            "model": model_id,
            "model_base64": base64.b64encode(data).decode("ascii"),
            "credit": kit.credit,
            "parts_without_edges": list(kit.parts_without_edges),
        }
    )
    return len(kits) - 1


def build_tower_crane_scene_data(
    processed_meshes: Iterable[tuple[MeshData, MeshMetadata]],
) -> SceneTowerCranes | None:
    cranes: list[tuple[TowerCranePlacement, MeshMetadata]] = []
    for _mesh, metadata in processed_meshes:
        crane = metadata.get("tower_crane")
        if isinstance(crane, TowerCranePlacement):
            cranes.append((crane, metadata))
    if not cranes:
        return None
    kits: list[SceneTowerCraneKit] = []
    kit_index: dict[str, int | None] = {}
    placements: list[SceneTowerCranePlacement] = []
    layouts: list[SceneTowerCraneLayout] = []
    layout_index: dict[TowerCraneSpec, int] = {}
    lo = [float("inf")] * 3
    hi = [float("-inf")] * 3
    for crane, metadata in cranes:
        spec = crane.spec
        if spec is None:
            continue
        if spec.model not in kit_index:
            kit_index[spec.model] = _embed_kit(spec.model, kits)
        if kit_index[spec.model] is None:
            continue
        try:
            layout = tower_crane_layout(spec)
        except (OSError, ValueError, KeyError):
            logger.warning(
                TOWER_CRANE_SCENE_LOG_TOWER_CRANE_COULD_NOT_BE_LAID.format(spec=spec),
                exc_info=True,
            )
            continue
        if spec not in layout_index:
            layout_index[spec] = len(layouts)
            layouts.append(
                {
                    "kit": kit_index[spec.model],
                    "parts": list(layout.parts),
                    "matrices": list(layout.flat_matrices),
                }
            )
        tint: list[float] = []
        if crane.inactive:
            tint = [float(c) for c in parse_hex_color(str(metadata.get("color", "")))]
        placements.append(
            {
                "position": _to_export((crane.x, crane.y, crane.z)),
                "rotation_y": float(crane.rotation),
                "tint": tint,
                "takeoff_uid": crane.takeoff_uid,
                "condition_uid": crane.condition_uid,
                "layer_uid": str(metadata.get("layer_uid", "") or ""),
                "area_uid": str(metadata.get("area_uid", "") or ""),
                "page_uid": crane.page_uid,
                "layout": layout_index[spec],
                "hover": hover_name(str(metadata.get("name", "") or "")),
            }
        )
        for corner in native_instance_corners(
            layout.bounds,
            INCHES_PER_METRE,
            crane.x,
            crane.y,
            crane.z,
            crane.rotation,
        ):
            exported = _to_export(corner)
            for k in range(3):
                lo[k] = min(lo[k], exported[k])
                hi[k] = max(hi[k], exported[k])
    if not placements:
        return None
    used = sorted({layout["kit"] for layout in layouts})
    if len(used) != len(kits):
        renumber = {old: new for new, old in enumerate(used)}
        kits = [kits[old] for old in used]
        for layout in layouts:
            layout["kit"] = renumber[layout["kit"]]
    data: SceneTowerCranes = {
        "kits": kits,
        "units_per_metre": INCHES_PER_METRE,
        "layouts": layouts,
        "placements": placements,
        "render_bounds": (
            {"min": lo, "max": hi} if lo[0] <= hi[0] else {"min": [], "max": []}
        ),
    }
    return data
