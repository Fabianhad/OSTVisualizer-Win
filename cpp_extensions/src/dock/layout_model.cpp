#include "dock/layout_model.hpp"
#include <algorithm>
#include <set>
#include <stdexcept>
namespace ost_dock
{
    namespace
    {
        constexpr std::array<const char *, AREA_COUNT> AREA_NAMES = {"top", "left", "right", "bottom"};
        bool contains(const Ids &ids, const std::string &id)
        {
            return std::find(ids.begin(), ids.end(), id) != ids.end();
        }
        void erase_id(Ids &ids, const std::string &id)
        {
            ids.erase(std::remove(ids.begin(), ids.end(), id), ids.end());
        }
        int clamp_index(int value, std::size_t size)
        {
            return std::clamp(value, 0, static_cast<int>(size));
        }
        void prune_layout(Layout &layout)
        {
            for (AreaLayout &area : layout.areas)
            {
                area.lines.erase(
                    std::remove_if(area.lines.begin(), area.lines.end(), [](const Ids &line)
                                   { return line.empty(); }),
                    area.lines.end());
                area.stacks.erase(
                    std::remove_if(
                        area.stacks.begin(), area.stacks.end(), [](const Stack &stack)
                        { return stack.tabs.empty(); }),
                    area.stacks.end());
                for (Stack &stack : area.stacks)
                {
                    if (!contains(stack.tabs, stack.current))
                    {
                        stack.current = stack.tabs.front();
                    }
                }
            }
            layout.floats.erase(
                std::remove_if(
                    layout.floats.begin(),
                    layout.floats.end(),
                    [](const FloatGroup &group)
                    { return group.tabs.empty(); }),
                layout.floats.end());
            for (FloatGroup &group : layout.floats)
            {
                if (!contains(group.tabs, group.current))
                {
                    group.current = group.tabs.front();
                }
            }
        }
    }
    bool is_vertical(Area area)
    {
        return area == Area::Left || area == Area::Right;
    }
    const char *area_name(Area area)
    {
        return AREA_NAMES[static_cast<std::size_t>(area)];
    }
    Area area_from_name(const std::string &name)
    {
        for (std::size_t index = 0; index < AREA_COUNT; ++index)
        {
            if (name == AREA_NAMES[index])
            {
                return static_cast<Area>(index);
            }
        }
        throw std::invalid_argument("unknown dock area: " + name);
    }
    bool Rect::contains(int px, int py) const
    {
        return px >= x && py >= y && px < x + w && py < y + h;
    }
    bool Rect::operator==(const Rect &other) const
    {
        return x == other.x && y == other.y && w == other.w && h == other.h;
    }
    bool Screen::operator==(const Screen &other) const
    {
        return name == other.name && rect == other.rect && scale_percent == other.scale_percent;
    }
    AreaLayout &Layout::area(Area value)
    {
        return areas[static_cast<std::size_t>(value)];
    }
    const AreaLayout &Layout::area(Area value) const
    {
        return areas[static_cast<std::size_t>(value)];
    }
    void LayoutModel::add_toolbar(const std::string &id, Area area, bool new_line)
    {
        if (id.empty() || layout_.items.count(id))
        {
            throw std::invalid_argument("dock item id is empty or already used: " + id);
        }
        Item item;
        item.kind = Kind::Toolbar;
        layout_.items[id] = item;
        auto &lines = layout_.area(area).lines;
        if (new_line || lines.empty())
        {
            lines.emplace_back();
        }
        lines.back().push_back(id);
    }
    void LayoutModel::add_panel(const std::string &id, Area area, const std::string &tab_with)
    {
        if (id.empty() || layout_.items.count(id))
        {
            throw std::invalid_argument("dock item id is empty or already used: " + id);
        }
        if (!tab_with.empty())
        {
            require_kind({tab_with}, Kind::Panel);
        }
        Item item;
        item.kind = Kind::Panel;
        layout_.items[id] = item;
        for (AreaLayout &candidate : layout_.areas)
        {
            for (Stack &stack : candidate.stacks)
            {
                if (!tab_with.empty() && contains(stack.tabs, tab_with))
                {
                    stack.tabs.push_back(id);
                    return;
                }
            }
        }
        Stack stack;
        stack.tabs.push_back(id);
        stack.current = id;
        layout_.area(area).stacks.push_back(stack);
    }
    void LayoutModel::remember_default()
    {
        default_ = layout_;
    }
    void LayoutModel::reset()
    {
        Layout next = default_;
        for (auto &[id, item] : next.items)
        {
            item.available = this->item(id).available;
        }
        layout_ = std::move(next);
    }
    const Layout &LayoutModel::layout() const
    {
        return layout_;
    }
    const Item &LayoutModel::item(const std::string &id) const
    {
        const auto found = layout_.items.find(id);
        if (found == layout_.items.end())
        {
            throw std::invalid_argument("unknown dock item: " + id);
        }
        return found->second;
    }
    Item &LayoutModel::item_ref(const std::string &id)
    {
        return const_cast<Item &>(item(id));
    }
    Area LayoutModel::area_of(const std::string &id) const
    {
        item(id);
        for (std::size_t index = 0; index < AREA_COUNT; ++index)
        {
            const AreaLayout &area = layout_.areas[index];
            const bool in_line = std::any_of(
                area.lines.begin(), area.lines.end(), [&](const Ids &line)
                { return contains(line, id); });
            const bool in_stack = std::any_of(
                area.stacks.begin(), area.stacks.end(), [&](const Stack &stack)
                { return contains(stack.tabs, id); });
            if (in_line || in_stack)
            {
                return static_cast<Area>(index);
            }
        }
        throw std::logic_error("dock item has no slot: " + id);
    }
    bool LayoutModel::shown(const std::string &id) const
    {
        const Item &value = item(id);
        return value.visible && value.available;
    }
    Ids LayoutModel::shown_in_mode(const Ids &ids, Mode mode) const
    {
        Ids result;
        for (const std::string &id : ids)
        {
            if (item(id).mode == mode && shown(id))
            {
                result.push_back(id);
            }
        }
        return result;
    }
    std::string LayoutModel::current_of(const Ids &shown, const std::string &wanted) const
    {
        if (shown.empty())
        {
            return {};
        }
        return contains(shown, wanted) ? wanted : shown.front();
    }
    Ids LayoutModel::float_group_of(const std::string &id) const
    {
        for (const FloatGroup &group : layout_.floats)
        {
            if (contains(group.tabs, id))
            {
                return group.tabs;
            }
        }
        return {};
    }
    void LayoutModel::set_visible(const std::string &id, bool visible)
    {
        item_ref(id).visible = visible;
    }
    void LayoutModel::set_available(const std::string &id, bool available)
    {
        item_ref(id).available = available;
    }
    void LayoutModel::require_kind(const Ids &ids, Kind kind) const
    {
        if (ids.empty() || std::set<std::string>(ids.begin(), ids.end()).size() != ids.size())
        {
            throw std::invalid_argument("dock items are empty or repeated");
        }
        for (const std::string &id : ids)
        {
            if (item(id).kind != kind)
            {
                throw std::invalid_argument("dock item has another kind: " + id);
            }
        }
    }
    void LayoutModel::leave_floats(const Ids &ids)
    {
        for (FloatGroup &group : layout_.floats)
        {
            for (const std::string &id : ids)
            {
                erase_id(group.tabs, id);
            }
        }
    }
    void LayoutModel::take_slot(const std::string &id)
    {
        for (AreaLayout &area : layout_.areas)
        {
            for (Ids &line : area.lines)
            {
                erase_id(line, id);
            }
            for (Stack &stack : area.stacks)
            {
                erase_id(stack.tabs, id);
            }
        }
    }
    void LayoutModel::prune()
    {
        prune_layout(layout_);
    }
    void LayoutModel::dock_toolbar(
        const std::string &id, Area area, int line, const std::string &before, bool new_line)
    {
        require_kind({id}, Kind::Toolbar);
        auto &lines = layout_.area(area).lines;
        if (new_line)
        {
            const int position = clamp_index(line, lines.size());
            take_slot(id);
            lines.insert(lines.begin() + position, Ids{id});
        }
        else if (before != id)
        {
            if (line < 0 || line >= static_cast<int>(lines.size()))
            {
                throw std::invalid_argument("unknown toolbar line");
            }
            if (!before.empty() && !contains(lines[line], before))
            {
                throw std::invalid_argument("dock item is not in that line: " + before);
            }
            take_slot(id);
            Ids &target = lines[line];
            target.insert(before.empty() ? target.end() : std::find(target.begin(), target.end(), before), id);
        }
        leave_floats({id});
        item_ref(id).mode = Mode::Docked;
        prune();
    }
    void LayoutModel::dock_panels(const Ids &ids, Area area, int stack)
    {
        require_kind(ids, Kind::Panel);
        auto &stacks = layout_.area(area).stacks;
        const int position = clamp_index(stack, stacks.size());
        Stack next;
        next.tabs = ids;
        next.current = current_of(ids, "");
        int total = 0;
        for (const Stack &existing : stacks)
        {
            total += existing.weight;
            if (contains(ids, existing.current))
            {
                next.current = existing.current;
            }
        }
        for (const FloatGroup &group : layout_.floats)
        {
            if (contains(ids, group.current))
            {
                next.current = group.current;
            }
        }
        next.weight = stacks.empty() ? DEFAULT_WEIGHT : std::max(1, total / static_cast<int>(stacks.size()));
        for (const std::string &id : ids)
        {
            take_slot(id);
            item_ref(id).mode = Mode::Docked;
        }
        stacks.insert(stacks.begin() + position, next);
        leave_floats(ids);
        prune();
    }
    void LayoutModel::tab_panels(const Ids &ids, const std::string &target)
    {
        require_kind(ids, Kind::Panel);
        require_kind({target}, Kind::Panel);
        if (contains(ids, target))
        {
            throw std::invalid_argument("a dock item cannot join itself: " + target);
        }
        if (item(target).mode == Mode::AutoHidden)
        {
            throw std::invalid_argument("dock item is hidden at the edge: " + target);
        }
        const bool floating = item(target).mode == Mode::Floating;
        leave_floats(ids);
        if (floating)
        {
            for (FloatGroup &group : layout_.floats)
            {
                if (contains(group.tabs, target))
                {
                    group.tabs.insert(group.tabs.end(), ids.begin(), ids.end());
                    group.current = ids.front();
                }
            }
        }
        else
        {
            for (const std::string &id : ids)
            {
                take_slot(id);
            }
            for (AreaLayout &area : layout_.areas)
            {
                for (Stack &stack : area.stacks)
                {
                    if (contains(stack.tabs, target))
                    {
                        stack.tabs.insert(stack.tabs.end(), ids.begin(), ids.end());
                        stack.current = ids.front();
                    }
                }
            }
        }
        for (const std::string &id : ids)
        {
            item_ref(id).mode = floating ? Mode::Floating : Mode::Docked;
        }
        prune();
    }
    void LayoutModel::float_items(const Ids &ids, const Rect &rect, const Screen &screen)
    {
        require_kind(ids, ids.empty() ? Kind::Panel : item(ids.front()).kind);
        if (item(ids.front()).kind == Kind::Toolbar && ids.size() != 1)
        {
            throw std::invalid_argument("toolbars float one at a time");
        }
        if (rect.w <= 0 || rect.h <= 0)
        {
            throw std::invalid_argument("a floating dock item needs a size");
        }
        FloatGroup group;
        group.tabs = ids;
        group.current = ids.front();
        group.rect = rect;
        group.screen = screen;
        for (const AreaLayout &area : layout_.areas)
        {
            for (const Stack &stack : area.stacks)
            {
                if (contains(ids, stack.current) && item(stack.current).mode == Mode::Docked)
                {
                    group.current = stack.current;
                }
            }
        }
        for (const FloatGroup &existing : layout_.floats)
        {
            if (contains(ids, existing.current))
            {
                group.current = existing.current;
            }
        }
        leave_floats(ids);
        layout_.floats.push_back(group);
        for (const std::string &id : ids)
        {
            item_ref(id).mode = Mode::Floating;
        }
        prune();
    }
    void LayoutModel::redock(const Ids &ids)
    {
        for (const std::string &id : ids)
        {
            item(id);
        }
        leave_floats(ids);
        for (const std::string &id : ids)
        {
            item_ref(id).mode = Mode::Docked;
        }
        prune();
    }
    void LayoutModel::set_auto_hidden(const std::string &id, bool hidden)
    {
        require_kind({id}, Kind::Panel);
        leave_floats({id});
        item_ref(id).mode = hidden ? Mode::AutoHidden : Mode::Docked;
        prune();
        if (!hidden)
        {
            set_current(id);
        }
    }
    void LayoutModel::set_current(const std::string &id)
    {
        require_kind({id}, Kind::Panel);
        if (item(id).mode == Mode::Floating)
        {
            for (FloatGroup &group : layout_.floats)
            {
                if (contains(group.tabs, id))
                {
                    group.current = id;
                }
            }
            return;
        }
        for (AreaLayout &area : layout_.areas)
        {
            for (Stack &stack : area.stacks)
            {
                if (contains(stack.tabs, id))
                {
                    stack.current = id;
                }
            }
        }
    }
    void LayoutModel::set_weights(Area area, const std::vector<int> &weights)
    {
        auto &stacks = layout_.area(area).stacks;
        if (weights.size() != stacks.size())
        {
            throw std::invalid_argument("one weight per panel stack is needed");
        }
        for (std::size_t index = 0; index < stacks.size(); ++index)
        {
            stacks[index].weight = std::clamp(weights[index], 1, MAX_LENGTH);
        }
    }
    void LayoutModel::set_weight(const std::string &id, int weight)
    {
        require_kind({id}, Kind::Panel);
        for (AreaLayout &area : layout_.areas)
        {
            for (Stack &stack : area.stacks)
            {
                if (contains(stack.tabs, id))
                {
                    stack.weight = std::clamp(weight, 1, MAX_LENGTH);
                }
            }
        }
    }
    void LayoutModel::set_extent(Area area, int extent)
    {
        layout_.area(area).extent = std::clamp(extent, 1, MAX_LENGTH);
    }
    std::string LayoutModel::save() const
    {
        return write_layout(layout_);
    }
    void LayoutModel::restore(const std::string &text)
    {
        Layout next = parse_layout(text);
        for (auto entry = next.items.begin(); entry != next.items.end();)
        {
            const auto known = layout_.items.find(entry->first);
            if (known != layout_.items.end() && known->second.kind == entry->second.kind)
            {
                entry->second.available = known->second.available;
                ++entry;
                continue;
            }
            const std::string gone = entry->first;
            for (AreaLayout &area : next.areas)
            {
                for (Ids &line : area.lines)
                {
                    erase_id(line, gone);
                }
                for (Stack &stack : area.stacks)
                {
                    erase_id(stack.tabs, gone);
                }
            }
            for (FloatGroup &group : next.floats)
            {
                erase_id(group.tabs, gone);
            }
            entry = next.items.erase(entry);
        }
        prune_layout(next);
        add_missing(next);
        layout_ = std::move(next);
    }
    void LayoutModel::add_missing(Layout &target) const
    {
        const Layout &source = default_.items.empty() ? layout_ : default_;
        for (std::size_t index = 0; index < AREA_COUNT; ++index)
        {
            AreaLayout &area = target.areas[index];
            for (const Ids &line : source.areas[index].lines)
            {
                std::string previous;
                for (const std::string &id : line)
                {
                    if (!target.items.count(id))
                    {
                        target.items[id] = item(id);
                        target.items[id].mode = Mode::Docked;
                        target.items[id].visible = source.items.at(id).visible;
                        auto home = std::find_if(area.lines.begin(), area.lines.end(), [&](const Ids &candidate)
                                                 { return !previous.empty() && contains(candidate, previous); });
                        if (home == area.lines.end())
                        {
                            area.lines.push_back({id});
                        }
                        else
                        {
                            home->insert(std::find(home->begin(), home->end(), previous) + 1, id);
                        }
                    }
                    previous = id;
                }
            }
            for (const Stack &stack : source.areas[index].stacks)
            {
                for (const std::string &id : stack.tabs)
                {
                    if (!target.items.count(id))
                    {
                        target.items[id] = item(id);
                        target.items[id].mode = Mode::Docked;
                        target.items[id].visible = source.items.at(id).visible;
                        Stack added;
                        added.tabs.push_back(id);
                        added.current = id;
                        added.weight = stack.weight;
                        area.stacks.push_back(added);
                    }
                }
            }
        }
    }
    std::vector<std::string> LayoutModel::problems() const
    {
        return layout_problems(layout_);
    }
    std::vector<std::string> layout_problems(const Layout &layout)
    {
        std::vector<std::string> found;
        std::map<std::string, int> slots;
        std::map<std::string, int> floating;
        const auto check = [&](const std::string &id, Kind kind)
        {
            const auto known = layout.items.find(id);
            if (known == layout.items.end())
            {
                found.push_back("unknown item " + id);
            }
            else if (known->second.kind != kind)
            {
                found.push_back("wrong kind of place for " + id);
            }
        };
        const auto check_current = [&](const Ids &tabs, const std::string &current)
        {
            if (!contains(tabs, current))
            {
                found.push_back("current tab is not in its group: " + current);
            }
        };
        for (const AreaLayout &area : layout.areas)
        {
            for (const Ids &line : area.lines)
            {
                if (line.empty())
                {
                    found.push_back("empty toolbar line");
                }
                for (const std::string &id : line)
                {
                    ++slots[id];
                    check(id, Kind::Toolbar);
                }
            }
            for (const Stack &stack : area.stacks)
            {
                check_current(stack.tabs, stack.current);
                for (const std::string &id : stack.tabs)
                {
                    ++slots[id];
                    check(id, Kind::Panel);
                }
                if (stack.weight < 1)
                {
                    found.push_back("panel stack without a size");
                }
            }
            if (area.extent < 1)
            {
                found.push_back("panel area without a size");
            }
        }
        for (const FloatGroup &group : layout.floats)
        {
            check_current(group.tabs, group.current);
            if (group.rect.w < 1 || group.rect.h < 1)
            {
                found.push_back("floating group without a size");
            }
            for (const std::string &id : group.tabs)
            {
                ++floating[id];
                check(id, group.tabs.size() > 1 || !layout.items.count(id) ? Kind::Panel : layout.items.at(id).kind);
            }
        }
        for (const auto &[id, item] : layout.items)
        {
            if (slots[id] != 1)
            {
                found.push_back("item needs exactly one home: " + id);
            }
            if (floating[id] != (item.mode == Mode::Floating ? 1 : 0))
            {
                found.push_back("floating state does not match its window: " + id);
            }
            if (item.mode == Mode::AutoHidden && item.kind != Kind::Panel)
            {
                found.push_back("only panels hide at the edge: " + id);
            }
        }
        return found;
    }
}
