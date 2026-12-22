#pragma once
#include <array>
#include <map>
#include <string>
#include <vector>
namespace ost_dock
{
    enum class Kind
    {
        Toolbar,
        Panel,
    };
    enum class Area
    {
        Top,
        Left,
        Right,
        Bottom,
    };
    enum class Mode
    {
        Docked,
        Floating,
        AutoHidden,
    };
    constexpr std::size_t AREA_COUNT = 4;
    constexpr int LAYOUT_VERSION = 1;
    constexpr int DEFAULT_EXTENT = 240;
    constexpr int DEFAULT_WEIGHT = 100;
    constexpr int MAX_LENGTH = 100000;
    bool is_vertical(Area area);
    const char *area_name(Area area);
    Area area_from_name(const std::string &name);
    struct Rect
    {
        int x = 0;
        int y = 0;
        int w = 0;
        int h = 0;
        bool contains(int px, int py) const;
        bool operator==(const Rect &other) const;
    };
    struct Screen
    {
        std::string name;
        Rect rect;
        int scale_percent = 100;
        bool operator==(const Screen &other) const;
    };
    struct Item
    {
        Kind kind = Kind::Toolbar;
        Mode mode = Mode::Docked;
        bool visible = true;
        bool available = true;
    };
    struct Stack
    {
        std::vector<std::string> tabs;
        std::string current;
        int weight = DEFAULT_WEIGHT;
    };
    struct AreaLayout
    {
        std::vector<std::vector<std::string>> lines;
        std::vector<Stack> stacks;
        int extent = DEFAULT_EXTENT;
    };
    struct FloatGroup
    {
        std::vector<std::string> tabs;
        std::string current;
        Rect rect;
        Screen screen;
    };
    struct Layout
    {
        std::map<std::string, Item> items;
        std::array<AreaLayout, AREA_COUNT> areas;
        std::vector<FloatGroup> floats;
        AreaLayout &area(Area value);
        const AreaLayout &area(Area value) const;
    };
    using Ids = std::vector<std::string>;
    class LayoutModel
    {
    public:
        void add_toolbar(const std::string &id, Area area, bool new_line);
        void add_panel(const std::string &id, Area area, const std::string &tab_with);
        void remember_default();
        void reset();
        const Layout &layout() const;
        const Item &item(const std::string &id) const;
        Area area_of(const std::string &id) const;
        bool shown(const std::string &id) const;
        Ids shown_in_mode(const Ids &ids, Mode mode) const;
        std::string current_of(const Ids &shown, const std::string &wanted) const;
        Ids float_group_of(const std::string &id) const;
        void set_visible(const std::string &id, bool visible);
        void set_available(const std::string &id, bool available);
        void dock_toolbar(const std::string &id, Area area, int line, const std::string &before, bool new_line);
        void dock_panels(const Ids &ids, Area area, int stack);
        void tab_panels(const Ids &ids, const std::string &target);
        void float_items(const Ids &ids, const Rect &rect, const Screen &screen);
        void redock(const Ids &ids);
        void set_auto_hidden(const std::string &id, bool hidden);
        void set_current(const std::string &id);
        void set_weights(Area area, const std::vector<int> &weights);
        void set_weight(const std::string &id, int weight);
        void set_extent(Area area, int extent);
        std::string save() const;
        void restore(const std::string &text);
        std::vector<std::string> problems() const;

    private:
        Item &item_ref(const std::string &id);
        void require_kind(const Ids &ids, Kind kind) const;
        void leave_floats(const Ids &ids);
        void take_slot(const std::string &id);
        void prune();
        void add_missing(Layout &target) const;
        Layout layout_;
        Layout default_;
    };
    Layout parse_layout(const std::string &text);
    std::string write_layout(const Layout &layout);
    std::vector<std::string> layout_problems(const Layout &layout);

    struct Extent
    {
        int main = 0;
        int cross = 0;
        int minimum = 0;
    };
    struct Placed
    {
        int line = 0;
        int row = 0;
        int main_pos = 0;
        int main_len = 0;
        int cross_pos = 0;
        int cross_len = 0;
    };
    std::vector<Placed> arrange_lines(const std::vector<std::vector<Extent>> &lines, int available);
    struct PanelLength
    {
        int weight = DEFAULT_WEIGHT;
        int minimum = 0;
        int stretch = 0;
    };
    std::vector<int> arrange_panels(const std::vector<PanelLength> &panels, int available);
    Rect place_float(const Rect &rect, const Screen &saved, const std::vector<Screen> &screens);

    struct BarZone
    {
        std::string id;
        Area area = Area::Top;
        int line = 0;
        Rect rect;
    };
    struct StackZone
    {
        Ids tabs;
        bool floating = false;
        Area area = Area::Left;
        int stack = 0;
        Rect title;
        Rect rect;
    };
    struct DropMap
    {
        Rect host;
        Rect center;
        std::vector<BarZone> bars;
        std::vector<StackZone> stacks;
        std::array<int, AREA_COUNT> line_counts{};
        std::array<int, AREA_COUNT> stack_counts{};
        std::array<int, AREA_COUNT> extents{};
    };
    enum class DropKind
    {
        Float,
        Line,
        NewLine,
        NewStack,
        Tab,
        Stay,
    };
    struct DropTarget
    {
        DropKind kind = DropKind::Float;
        Area area = Area::Top;
        int index = 0;
        std::string target;
        Rect indicator;
    };
    DropTarget toolbar_target(const DropMap &map, const std::string &dragged, int x, int y);
    DropTarget panel_target(const DropMap &map, const Ids &dragged, int x, int y);
}
