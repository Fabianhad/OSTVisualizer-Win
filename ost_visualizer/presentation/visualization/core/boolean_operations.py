import logging

from ....domain.dtos.mesh_metadata_dto import MeshMetadata
from ...errors import boolean_operations_need_condition_type
from ...texts import (
    BOOLEAN_OPERATIONS_LOG_A_NEGATIVE_TAKEOFF_COULD_NOT_BE_CUT,
    BOOLEAN_OPERATIONS_LOG_BOOLEAN_OPERATIONS_FAILED_RETURNING_POSITIVE_MESHES,
)
from . import ost_geometry
from .mesh_generator import MeshData

logger = logging.getLogger(__name__)


def _dict_to_meshdata(args: dict, original_metadata: dict | None = None) -> MeshData:
    metadata = original_metadata.copy() if original_metadata else {}
    metadata.update(args.get("metadata", {}))
    return MeshData(
        vertices=args["vertices"],
        faces=args["faces"],
        edges=args.get("edges", []),
        metadata=metadata,
    )


def _require_condition_types(
    meshes_with_metadata: list[tuple[MeshData, MeshMetadata]],
) -> None:
    for _, meta in meshes_with_metadata:
        if "condition_type" not in meta:
            raise boolean_operations_need_condition_type(meta.get("takeoff_uid", ""))


def _bounds(mesh: MeshData) -> tuple[tuple[float, ...], tuple[float, ...]]:
    return (
        tuple(min(vertex[axis] for vertex in mesh.vertices) for axis in range(3)),
        tuple(max(vertex[axis] for vertex in mesh.vertices) for axis in range(3)),
    )


def _bounds_overlap(first, second) -> bool:
    return all(
        first[0][axis] < second[1][axis] and second[0][axis] < first[1][axis]
        for axis in range(3)
    )


def _positives_with_cut_flags(
    meshes_with_metadata: list[tuple[MeshData, MeshMetadata]],
) -> list[tuple[MeshData, MeshMetadata, bool]]:
    negative_bounds: dict = {}
    for mesh, meta in meshes_with_metadata:
        if meta.get("IsNegativeQuantity", False) and mesh.vertices:
            negative_bounds.setdefault(meta["condition_type"], []).append(_bounds(mesh))
    positives = []
    for mesh, meta in meshes_with_metadata:
        if meta.get("IsNegativeQuantity", False):
            continue
        same_type_bounds = negative_bounds.get(meta["condition_type"], ())
        may_be_cut = not mesh.vertices or any(
            _bounds_overlap(_bounds(mesh), bounds) for bounds in same_type_bounds
        )
        positives.append((mesh, meta, may_be_cut))
    return positives


def _log_boolean_operations_failure(error: Exception) -> None:
    logger.error(
        BOOLEAN_OPERATIONS_LOG_BOOLEAN_OPERATIONS_FAILED_RETURNING_POSITIVE_MESHES.format(
            error=error
        )
    )


def _log_cut_refused(metadata: MeshMetadata) -> None:
    logger.warning(
        BOOLEAN_OPERATIONS_LOG_A_NEGATIVE_TAKEOFF_COULD_NOT_BE_CUT.format(
            uid=metadata.get("takeoff_uid", "")
        )
    )


def _log_boolean_union_failure(error: Exception) -> None:
    logger.error("boolean_union failed: %s", error)


def apply_boolean_operations(
    meshes_with_metadata: list[tuple[MeshData, MeshMetadata]],
) -> list[tuple[MeshData, MeshMetadata]]:
    if not meshes_with_metadata:
        return []
    _require_condition_types(meshes_with_metadata)
    positive_count = sum(
        1
        for _, meta in meshes_with_metadata
        if not meta.get("IsNegativeQuantity", False)
    )
    negative_count = len(meshes_with_metadata) - positive_count
    if negative_count == 0:
        return [
            (mesh, meta)
            for mesh, meta in meshes_with_metadata
            if not meta.get("IsNegativeQuantity", False)
        ]
    try:
        result_data = ost_geometry.apply_boolean_operations(meshes_with_metadata)
        pending_positives = iter(_positives_with_cut_flags(meshes_with_metadata))
        results = []
        for args, metadata in result_data:
            original, may_be_cut = next(
                (mesh, cut) for mesh, meta, cut in pending_positives if meta is metadata
            )
            if not may_be_cut:
                results.append((original, metadata))
                continue
            if args.get("cut_refused", False):
                _log_cut_refused(metadata)
            mesh = _dict_to_meshdata(args)
            results.append((mesh, metadata))
    except Exception as e:
        _log_boolean_operations_failure(e)
        return [
            (mesh, meta)
            for mesh, meta in meshes_with_metadata
            if not meta.get("IsNegativeQuantity", False)
        ]
    else:
        return results


def boolean_union(
    mesh1: MeshData, mesh2: MeshData, original_metadata: dict | None = None
) -> MeshData | None:
    try:
        result = ost_geometry.boolean_union(mesh1, mesh2)
        if result is None:
            return None
        return _dict_to_meshdata(result, original_metadata)
    except Exception as e:
        _log_boolean_union_failure(e)
        return None
