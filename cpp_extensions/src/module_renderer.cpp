#include <nanobind/nanobind.h>
#include <nanobind/stl/vector.h>
#include <nanobind/stl/string.h>
#include <stdexcept>
#include "renderer/renderer.hpp"
#include "renderer/instanced_model.hpp"
namespace nb = nanobind;
using namespace nb::literals;
using namespace ost_renderer;
namespace
{
    std::string bytes_to_string(nb::bytes data, const char *name)
    {
        char *buffer = nullptr;
        Py_ssize_t length = 0;
        if (PyBytes_AsStringAndSize(data.ptr(), &buffer, &length) != 0)
            throw std::invalid_argument(std::string(name) + " must be bytes");
        return std::string(buffer, static_cast<size_t>(length));
    }
}
NB_MODULE(ost_renderer, m)
{
    m.doc() = "OST 3D Renderer - OpenGL backend with PyGFX-like API";
    nb::class_<Vec3>(m, "Vec3")
        .def(nb::init<float, float, float>())
        .def_rw("x", &Vec3::x)
        .def_rw("y", &Vec3::y)
        .def_rw("z", &Vec3::z);
    nb::class_<Color>(m, "Color")
        .def(nb::init<float, float, float, float>())
        .def_rw("r", &Color::r)
        .def_rw("g", &Color::g)
        .def_rw("b", &Color::b)
        .def_rw("a", &Color::a);
    nb::class_<Box3>(m, "Box3")
        .def(nb::init<>())
        .def_rw("min", &Box3::min)
        .def_rw("max", &Box3::max)
        .def("is_empty", &Box3::is_empty);
    nb::class_<MeshData>(m, "MeshData")
        .def(nb::init<>())
        .def("set_vertices", &MeshData::set_vertices, "flat_array")
        .def("set_normals", &MeshData::set_normals, "flat_array")
        .def_rw("indices", &MeshData::indices)
        .def_rw("color", &MeshData::color)
        .def_rw("condition_uid", &MeshData::condition_uid)
        .def_rw("takeoff_uid", &MeshData::takeoff_uid);
    nb::class_<Camera>(m, "Camera")
        .def(nb::init<>())
        .def("rotate", &Camera::rotate, "delta_x", "delta_y")
        .def("pan", &Camera::pan, "delta_x", "delta_y")
        .def("zoom", &Camera::zoom, "delta")
        .def("show_object", &Camera::show_object, "bounds")
        .def("restore_state", &Camera::restore_state,
             "position", "target", "fov", "bounds")
        .def("reset", &Camera::reset)
        .def("has_velocity", &Camera::has_velocity)
        .def_rw("fov", &Camera::fov)
        .def_rw("position", &Camera::position)
        .def_rw("target", &Camera::target);
    nb::class_<Scene>(m, "Scene")
        .def(nb::init<>())
        .def("clear", &Scene::clear)
        .def("add_mesh", &Scene::add_mesh, "mesh_data")
        .def("get_bounds", &Scene::get_bounds)
        .def("empty", &Scene::empty)
        .def("mesh_count", &Scene::mesh_count)
        .def("get_condition_uid", &Scene::get_condition_uid, "index")
        .def("get_takeoff_uid", &Scene::get_takeoff_uid, "index")
        .def("set_selected", &Scene::set_selected, "mesh_index", "selected")
        .def("clear_selection", &Scene::clear_selection)
        .def("is_selected", &Scene::is_selected, "index")
        .def("add_model_layout", &Scene::add_model_layout, "components"_a, "matrices"_a)
        .def("add_model_instance", &Scene::add_model_instance, "position"_a, "rotation"_a, "tint"_a,
             "layout"_a = -1)
        .def("model_instance_count", &Scene::model_instance_count)
        .def("model_layout_count", &Scene::model_layout_count);
    m.def(
        "parse_instanced_model_summary",
        [](nb::bytes glb_bytes, float units_per_metre)
        {
            ModelParts parsed = parse_instanced_model(bytes_to_string(glb_bytes, "glb_bytes"), units_per_metre);
            nb::list parts;
            nb::list components;
            for (const auto &component : parsed.components)
            {
                nb::list component_parts;
                for (const auto &part : component.parts)
                {
                    nb::dict entry;
                    entry["name"] = part.name;
                    entry["vertices"] = part.positions.size();
                    entry["triangles"] = part.indices.size() / 3;
                    entry["lines"] = part.lines.size() / 2;
                    entry["color"] = nb::make_tuple(part.color.r, part.color.g, part.color.b, part.color.a);
                    parts.append(entry);
                    component_parts.append(entry);
                }
                nb::dict component_entry;
                component_entry["name"] = component.name;
                component_entry["parts"] = component_parts;
                component_entry["min"] =
                    nb::make_tuple(component.bounds.min.x, component.bounds.min.y, component.bounds.min.z);
                component_entry["max"] =
                    nb::make_tuple(component.bounds.max.x, component.bounds.max.y, component.bounds.max.z);
                components.append(component_entry);
            }
            nb::dict summary;
            summary["parts"] = parts;
            summary["components"] = components;
            summary["baked_lines"] = parsed.has_baked_lines;
            summary["min"] = nb::make_tuple(parsed.bounds.min.x, parsed.bounds.min.y, parsed.bounds.min.z);
            summary["max"] = nb::make_tuple(parsed.bounds.max.x, parsed.bounds.max.y, parsed.bounds.max.z);
            return summary;
        },
        "glb_bytes"_a,
        "units_per_metre"_a,
        "Parse a GLB like Renderer.set_instanced_model (no GL needed) and summarise its parts.");
    nb::class_<Renderer>(m, "Renderer")
        .def(nb::init<uintptr_t>(), "native_window_handle")
        .def("render", &Renderer::render)
        .def("resize", &Renderer::resize, "width_px", "height_px")
        .def("shutdown", &Renderer::shutdown)
        .def("suspend", &Renderer::suspend)
        .def("resume", &Renderer::resume)
        .def("clear_frame", &Renderer::clear_frame)
        .def("set_background_color", &Renderer::set_background_color, "r", "g", "b", "a")
        .def(
            "set_plan_texture",
            [](Renderer &renderer,
               nb::bytes pixels_rgba,
               int width_px,
               int height_px,
               float page_width,
               float page_height,
               float plane_x,
               float plane_y,
               float plane_z,
               float opacity,
               bool visible,
               bool flip_u,
               bool flip_v)
            {
                char *buffer = nullptr;
                Py_ssize_t length = 0;
                if (PyBytes_AsStringAndSize(pixels_rgba.ptr(), &buffer, &length) != 0)
                    throw std::invalid_argument("pixels_rgba must be bytes");
                renderer.set_plan_texture(
                    std::string(buffer, static_cast<size_t>(length)),
                    width_px,
                    height_px,
                    page_width,
                    page_height,
                    plane_x,
                    plane_y,
                    plane_z,
                    opacity,
                    visible,
                    flip_u,
                    flip_v);
            },
            "pixels_rgba"_a,
            "width_px"_a,
            "height_px"_a,
            "page_width"_a,
            "page_height"_a,
            "plane_x"_a,
            "plane_y"_a,
            "plane_z"_a,
            "opacity"_a,
            "visible"_a,
            "flip_u"_a,
            "flip_v"_a)
        .def("clear_plan_texture", &Renderer::clear_plan_texture)
        .def(
            "plan_texture_state",
            [](const Renderer &renderer)
            {
                const PlanTextureState state = renderer.plan_texture_state();
                nb::dict result;
                result["ready"] = state.ready;
                result["visible"] = state.visible;
                result["width"] = state.width;
                result["height"] = state.height;
                result["mip_levels"] = state.mip_levels;
                result["min_filter"] = state.min_filter;
                result["mag_filter"] = state.mag_filter;
                result["anisotropy"] = state.anisotropy;
                result["max_anisotropy"] = state.max_anisotropy;
                result["max_texture_size"] = state.max_texture_size;
                result["tile_count"] = state.tile_count;
                result["tile_bytes"] = state.tile_bytes;
                result["drawn_tiles"] = state.drawn_tiles;
                return result;
            })
        .def("max_texture_size", &Renderer::max_texture_size)
        .def(
            "plan_view_state",
            [](const Renderer &renderer)
            {
                const PlanViewState state = renderer.plan_view_state();
                std::vector<float> view_projection(state.view_projection, state.view_projection + 16);
                nb::dict result;
                result["view_projection"] = view_projection;
                result["eye"] = nb::make_tuple(state.eye[0], state.eye[1], state.eye[2]);
                result["focal_px"] = state.focal_px;
                result["viewport"] = nb::make_tuple(state.viewport_width, state.viewport_height);
                return result;
            })

        .def(
            "upload_plan_tile",
            [](Renderer &renderer,
               int64_t tile_id,
               nb::bytes pixels_rgba,
               int width_px,
               int height_px,
               const std::vector<float> &corners,
               const std::vector<float> &texcoords)
            {
                renderer.upload_plan_tile(
                    tile_id,
                    bytes_to_string(pixels_rgba, "pixels_rgba"),
                    width_px,
                    height_px,
                    corners,
                    texcoords);
            },
            "tile_id"_a,
            "pixels_rgba"_a,
            "width_px"_a,
            "height_px"_a,
            "corners"_a,
            "texcoords"_a)
        .def("remove_plan_tile", &Renderer::remove_plan_tile, "tile_id"_a)
        .def("clear_plan_tiles", &Renderer::clear_plan_tiles)
        .def("set_plan_tile_draw_list", &Renderer::set_plan_tile_draw_list, "tile_ids"_a)


        .def("set_plan_texture_visibility", &Renderer::set_plan_texture_visibility, "visible")
        .def("set_plan_texture_opacity", &Renderer::set_plan_texture_opacity, "opacity")
        .def("set_edges_visible", &Renderer::set_edges_visible, "visible")
        .def("edges_visible", &Renderer::edges_visible)
        .def("set_section_cut", &Renderer::set_section_cut, "axis", "enabled", "position")
        .def("section_cut_enabled", &Renderer::section_cut_enabled, "axis")
        .def("section_cut_position", &Renderer::section_cut_position, "axis")
        .def(
            "set_instanced_model",
            [](Renderer &renderer, nb::bytes glb_bytes, float units_per_metre,
               const std::vector<std::string> &components_without_edges)
            {
                renderer.set_instanced_model(bytes_to_string(glb_bytes, "glb_bytes"), units_per_metre,
                                             components_without_edges);
            },
            "glb_bytes"_a,
            "units_per_metre"_a,
            "components_without_edges"_a = std::vector<std::string>())
        .def(
            "add_instanced_model",
            [](Renderer &renderer, nb::bytes glb_bytes, float units_per_metre,
               const std::vector<std::string> &components_without_edges, const std::string &prefix)
            {
                renderer.add_instanced_model(bytes_to_string(glb_bytes, "glb_bytes"), units_per_metre,
                                             components_without_edges, prefix);
            },
            "glb_bytes"_a,
            "units_per_metre"_a,
            "components_without_edges"_a = std::vector<std::string>(),
            "prefix"_a = std::string(),
            "Load another instanced model next to the loaded ones; its components are named "
            "prefix + node name. Raises ValueError for a bad file or a name already loaded.")
        .def("clear_instanced_model", &Renderer::clear_instanced_model)
        .def("has_instanced_model", &Renderer::has_instanced_model)
        .def("instanced_model_components", &Renderer::instanced_model_components)
        .def("set_model_instances_visible", &Renderer::set_model_instances_visible, "visible")
        .def("model_instances_visible", &Renderer::model_instances_visible)
        .def("render_bounds", &Renderer::render_bounds)
        .def("pick", &Renderer::pick, "screen_x_px", "screen_y_px")
        .def_rw("scene", &Renderer::scene)
        .def_rw("camera", &Renderer::camera);
}
