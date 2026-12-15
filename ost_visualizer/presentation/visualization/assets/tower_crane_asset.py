from __future__ import annotations

import json
import math
import struct
from collections.abc import Mapping

from ...errors import (
    not_a_binary_gltf_file,
    tower_crane_kit_is_unreadable,
    tower_crane_kit_lacks_parts,
    tower_crane_kit_version,
)

TOWER_CRANE_KIT_VERSION = 2
TOWER_CRANE_REQUIRED_PARTS = (
    "base",
    "slewing",
    "head",
    "jib_root",
    "jib_tip",
    "cjib_root",
    "cjib_section",
    "cjib_end",
    "counterweight",
    "cjib_lug",
    "trolley",
    "hook_block",
    "rope",
)
Bounds3 = tuple[tuple[float, float, float], tuple[float, float, float]]


def tower_crane_parts_without_edges(kit: Mapping) -> tuple[str, ...]:
    parts = kit.get("parts", {})
    return tuple(
        name
        for name, part in parts.items()
        if isinstance(part, Mapping) and part.get("edges") is False
    )


def tower_crane_kit_parts(kit: Mapping) -> tuple[str, ...]:
    lugs = ("jib_lug",) if kit["jib"].get("lugs") else ()
    names = (
        TOWER_CRANE_REQUIRED_PARTS
        + tuple(kit["mast"]["cycle"])
        + tuple(kit["jib"]["cycle"])
        + tuple(kit["jib"].get("tip_cycle", ()))
        + lugs
    )
    return tuple(dict.fromkeys(names))


def _require_binary_gltf(data: bytes) -> None:
    if data[:4] != b"glTF":
        raise not_a_binary_gltf_file()


def tower_crane_kit_metadata(data: bytes) -> dict:
    try:
        _require_binary_gltf(data)
        json_length = struct.unpack_from("<I", data, 12)[0]
        document = json.loads(data[20 : 20 + json_length])
        kit = document["asset"]["extras"]["kit"]
        version = kit["version"]
        nodes = {node.get("name") for node in document["nodes"]}
        parts = kit["parts"]
    except (KeyError, IndexError, TypeError, ValueError, struct.error) as error:
        raise tower_crane_kit_is_unreadable(error) from error
    if version != TOWER_CRANE_KIT_VERSION:
        raise tower_crane_kit_version(version, TOWER_CRANE_KIT_VERSION)
    try:
        required = tower_crane_kit_parts(kit)
    except (KeyError, TypeError) as error:
        raise tower_crane_kit_is_unreadable(error) from error
    missing = [part for part in required if part not in nodes or part not in parts]
    if missing:
        raise tower_crane_kit_lacks_parts(", ".join(missing))
    return kit


def native_instance_corners(
    local_bounds: Bounds3,
    units_per_metre: float,
    x: float,
    y: float,
    z: float,
    rotation: float,
) -> list[tuple[float, float, float]]:
    lo, hi = local_bounds
    c, s = math.cos(rotation), math.sin(rotation)
    corners = []
    for corner in range(8):
        gx = hi[0] if corner & 1 else lo[0]
        gy = hi[1] if corner & 2 else lo[1]
        gz = hi[2] if corner & 4 else lo[2]
        lx, ly, lz = -gx * units_per_metre, gz * units_per_metre, gy * units_per_metre
        corners.append((c * lx - s * ly + x, s * lx + c * ly + y, lz + z))
    return corners
