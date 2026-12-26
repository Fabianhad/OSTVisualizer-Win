#pragma once
#include "mesh_data.hpp"
#include <array>
#include <cstdint>
#include <optional>
#include <vector>
namespace ost_geometry
{
    std::optional<CppMeshData> boolean_difference(
        const CppMeshData &positive,
        const CppMeshData &negative);
    std::optional<CppMeshData> boolean_difference_batch(
        const CppMeshData &positive,
        const std::vector<CppMeshData> &negatives,
        bool &refused);
    std::optional<CppMeshData> boolean_union(
        const CppMeshData &mesh1,
        const CppMeshData &mesh2);
    std::optional<CppMeshData> boolean_intersection(
        const CppMeshData &mesh1,
        const CppMeshData &mesh2);
    std::vector<std::array<uint32_t, 3>> triangulate_polygon(
        const std::vector<std::vector<std::array<double, 2>>> &rings);
    bool aabb_intersects(const CppMeshData &a, const CppMeshData &b);
}
