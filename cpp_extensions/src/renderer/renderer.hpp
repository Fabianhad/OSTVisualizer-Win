#pragma once
#include <vector>
#include <memory>
#include <string>
#include <set>
#include <cstdint>
#include <limits>
#include <glm/glm.hpp>
#include <cstddef>
namespace ost_renderer
{
    class Scene;
    class Camera;
    struct Vec3
    {
        float x = 0, y = 0, z = 0;
        Vec3() = default;
        Vec3(float x, float y, float z) : x(x), y(y), z(z) {}
        glm::vec3 to_glm() const { return glm::vec3(x, y, z); }
        static Vec3 from_glm(const glm::vec3 &v) { return Vec3(v.x, v.y, v.z); }
    };
    struct Color
    {
        float r = 1, g = 1, b = 1, a = 1;
        Color() = default;
        Color(float r, float g, float b, float a) : r(r), g(g), b(b), a(a) {}
    };
    struct Box3
    {
        static constexpr float kMaxFloat = std::numeric_limits<float>::max();
        Vec3 min{kMaxFloat, kMaxFloat, kMaxFloat};
        Vec3 max{-kMaxFloat, -kMaxFloat, -kMaxFloat};
        bool is_empty() const { return min.x > max.x; }
        void expand(const Vec3 &point);
        void clear();
    };
    class MeshData
    {
    public:
        std::vector<Vec3> vertices;
        std::vector<Vec3> normals;
        std::vector<uint32_t> indices;
        Color color;
        std::string condition_uid;
        std::string takeoff_uid;
        void set_vertices(const std::vector<float> &flat_verts);
        void set_normals(const std::vector<float> &flat_norms);
    };
    struct ModelInstance
    {
        Vec3 position;
        float rotation = 0.0f;
        Color tint{0.0f, 0.0f, 0.0f, 0.0f};
        int layout = -1;
    };
    struct ModelLayoutItem
    {
        std::string component;
        float matrix[12];
    };
    struct ModelLayout
    {
        std::vector<ModelLayoutItem> items;
    };
    class Camera
    {
    public:
        float fov = 45.0f;
        float near_plane = 0.1f;
        float far_plane = 10000.0f;
        float aspect_ratio = 1.0f;
        Vec3 position{0, 1000, 1500};
        Vec3 target{0, 0, 0};
        Vec3 prev_position{0, 1000, 1500};
        Vec3 prev_target{0, 0, 0};
        float interpolation_alpha = 0.0f;
        glm::vec2 rotational_velocity{0.0f};
        glm::vec3 pan_velocity{0.0f};
        Camera();
        void rotate(float delta_x, float delta_y);
        void pan(float delta_x, float delta_y);
        void zoom(float delta);
        void update(float delta_time);
        void interpolate(float alpha);
        bool has_velocity() const;
        void show_object(const Box3 &bounds);
        void restore_state(const Vec3 &saved_position,
                           const Vec3 &saved_target,
                           float saved_fov,
                           const Box3 &bounds);
        void reset();
        void get_view_matrix(float *out_matrix) const;
        void get_projection_matrix(float *out_matrix) const;

    private:
        float configure_clip_planes(const Box3 &bounds);
    };
    class Scene
    {
    public:
        void clear();
        void add_mesh(const MeshData &mesh);
        int add_model_layout(const std::vector<std::string> &components, const std::vector<float> &matrices);
        void add_model_instance(const Vec3 &position, float rotation, const Color &tint, int layout = -1);
        size_t model_instance_count() const { return instances_.size(); }
        size_t model_layout_count() const { return layouts_.size(); }
        const std::vector<ModelLayout> &model_layouts() const { return layouts_; }
        const std::vector<ModelInstance> &model_instances() const { return instances_; }
        uint64_t instance_revision() const { return instance_revision_; }
        Box3 get_bounds() const;
        bool empty() const { return meshes_.empty(); }
        void attach_gl_context(void *hdc, void *hglrc);
        struct GLMesh
        {
            uint32_t vao = 0, vbo = 0, ebo = 0;
            uint32_t line_vao = 0, line_ibo = 0;
            size_t index_count = 0;
            size_t line_count = 0;
            bool transparent = false;
            int mesh_index = -1;
            Color color;
            Box3 bounds;
            std::string condition_uid;
            std::string takeoff_uid;
            std::vector<float> positions;
            std::vector<uint32_t> indices;
        };
        const std::vector<GLMesh> &get_meshes() const { return meshes_; }
        size_t mesh_count() const { return meshes_.size(); }
        const std::string &get_condition_uid(int index) const;
        const std::string &get_takeoff_uid(int index) const;
        void set_selected(int mesh_index, bool selected);
        void clear_selection();
        const std::set<int> &get_selected() const { return selected_; }
        bool is_selected(int index) const { return selected_.count(index) > 0; }
        uint64_t revision() const { return revision_; }

    private:
        std::vector<GLMesh> meshes_;
        std::vector<ModelInstance> instances_;
        std::vector<ModelLayout> layouts_;
        Box3 bounds_;
        std::set<int> selected_;
        uint64_t revision_ = 0;
        uint64_t instance_revision_ = 0;
        static const std::string kEmptyString;
        void *gl_hdc_ = nullptr;
        void *gl_hglrc_ = nullptr;
    };
    struct PlanTextureState
    {
        bool ready = false;
        bool visible = false;
        int width = 0;
        int height = 0;
        int mip_levels = 0;
        int min_filter = 0;
        int mag_filter = 0;
        float anisotropy = 1.0f;
        float max_anisotropy = 1.0f;
        int max_texture_size = 0;
        int tile_count = 0;
        size_t tile_bytes = 0;
        int drawn_tiles = 0;
    };
    struct PlanViewState
    {
        float view_projection[16] = {};
        float eye[3] = {};
        float focal_px = 0.0f;
        int viewport_width = 0;
        int viewport_height = 0;
    };
    class Renderer
    {

    public:
        explicit Renderer(uintptr_t native_window_handle);
        ~Renderer();
        Renderer(const Renderer &) = delete;
        Renderer &operator=(const Renderer &) = delete;
        void render();
        void resize(int width_px, int height_px);
        void shutdown();
        void suspend();
        void resume();
        void clear_frame();
        int pick(int screen_x_px, int screen_y_px);
        void set_background_color(float r, float g, float b, float a);
        void set_plan_texture(
            const std::string &pixels_rgba,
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
            bool flip_v);
        void clear_plan_texture();
        PlanTextureState plan_texture_state() const;
        int max_texture_size() const;
        PlanViewState plan_view_state() const;

        void upload_plan_tile(
            int64_t tile_id,
            const std::string &pixels_rgba,
            int width_px,
            int height_px,
            const std::vector<float> &corners,
            const std::vector<float> &texcoords);
        void remove_plan_tile(int64_t tile_id);
        void clear_plan_tiles();
        void set_plan_tile_draw_list(const std::vector<int64_t> &tile_ids);

        void set_plan_texture_visibility(bool visible);
        void set_plan_texture_opacity(float opacity);
        void set_edges_visible(bool visible);
        bool edges_visible() const;
        void set_section_cut(int axis, bool enabled, float position);
        bool section_cut_enabled(int axis) const;
        float section_cut_position(int axis) const;
        void set_instanced_model(const std::string &glb_bytes, float units_per_metre,
                                 const std::vector<std::string> &components_without_edges = {});
        void add_instanced_model(const std::string &glb_bytes, float units_per_metre,
                                 const std::vector<std::string> &components_without_edges,
                                 const std::string &prefix);
        void clear_instanced_model();
        bool has_instanced_model() const;
        std::vector<std::string> instanced_model_components() const;
        void set_model_instances_visible(bool visible);
        bool model_instances_visible() const;
        Box3 render_bounds() const;
        int get_samples() const;
        Scene scene;
        Camera camera;

    private:
        class Impl;
        std::unique_ptr<Impl> pImpl;
    };
}
