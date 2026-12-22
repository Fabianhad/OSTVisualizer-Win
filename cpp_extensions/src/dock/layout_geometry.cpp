#include "dock/layout_model.hpp"
#include <algorithm>
#include <cstdint>
#include <numeric>
namespace ost_dock
{
    namespace
    {
        constexpr int BAND_REACH = 10;
        constexpr int EMPTY_AREA_REACH = 32;
        constexpr int PANEL_EDGE_REACH = 48;
        constexpr int LINE_WIDTH = 4;
        constexpr int HANDLE_WIDTH = 40;
        constexpr int HANDLE_HEIGHT = 16;
        int main_start(const Rect &rect, bool vertical)
        {
            return vertical ? rect.y : rect.x;
        }
        int main_length(const Rect &rect, bool vertical)
        {
            return vertical ? rect.h : rect.w;
        }
        int cross_start(const Rect &rect, bool vertical)
        {
            return vertical ? rect.x : rect.y;
        }
        int cross_length(const Rect &rect, bool vertical)
        {
            return vertical ? rect.w : rect.h;
        }
        Rect oriented(int main, int cross, int main_len, int cross_len, bool vertical)
        {
            return vertical ? Rect{cross, main, cross_len, main_len} : Rect{main, cross, main_len, cross_len};
        }
        int scaled(int value, int numerator, int denominator)
        {
            return denominator > 0 ? static_cast<int>(static_cast<std::int64_t>(value) * numerator / denominator) : 0;
        }
        std::int64_t overlap(const Rect &a, const Rect &b)
        {
            const std::int64_t w = std::min(a.x + a.w, b.x + b.w) - std::max(a.x, b.x);
            const std::int64_t h = std::min(a.y + a.h, b.y + b.h) - std::max(a.y, b.y);
            return w > 0 && h > 0 ? w * h : 0;
        }
        bool handle_reachable(const Rect &rect, const std::vector<Screen> &screens)
        {
            const Rect handle{rect.x, rect.y, std::min(rect.w, HANDLE_WIDTH), std::min(rect.h, HANDLE_HEIGHT)};
            return std::any_of(screens.begin(), screens.end(), [&](const Screen &screen)
                               { return overlap(handle, screen.rect) == static_cast<std::int64_t>(handle.w) * handle.h; });
        }
        struct Band
        {
            std::vector<const BarZone *> bars;
            int cross_begin = 0;
            int cross_end = 0;
        };
        Band band_of(const DropMap &map, Area area)
        {
            Band band;
            const bool vertical = is_vertical(area);
            for (const BarZone &bar : map.bars)
            {
                if (bar.area != area)
                {
                    continue;
                }
                const int begin = cross_start(bar.rect, vertical);
                const int end = begin + cross_length(bar.rect, vertical);
                band.cross_begin = band.bars.empty() ? begin : std::min(band.cross_begin, begin);
                band.cross_end = band.bars.empty() ? end : std::max(band.cross_end, end);
                band.bars.push_back(&bar);
            }
            return band;
        }
        DropTarget new_line(const DropMap &map, Area area, int index, int cross)
        {
            const bool vertical = is_vertical(area);
            DropTarget target;
            target.kind = DropKind::NewLine;
            target.area = area;
            target.index = index;
            target.indicator = oriented(
                main_start(map.host, vertical), cross - LINE_WIDTH / 2, main_length(map.host, vertical), LINE_WIDTH, vertical);
            return target;
        }
        DropTarget band_target(const DropMap &map, const Band &band, Area area, int main, int cross)
        {
            const bool vertical = is_vertical(area);
            const BarZone *nearest = band.bars.front();
            int best = -1;
            for (const BarZone *bar : band.bars)
            {
                const int begin = cross_start(bar->rect, vertical);
                const int end = begin + cross_length(bar->rect, vertical);
                const int distance = cross < begin ? begin - cross : std::max(0, cross - end + 1);
                if (best < 0 || distance < best)
                {
                    best = distance;
                    nearest = bar;
                }
            }
            const int row_begin = cross_start(nearest->rect, vertical);
            const int row_len = cross_length(nearest->rect, vertical);
            std::vector<const BarZone *> line;
            for (const BarZone *bar : band.bars)
            {
                if (bar->line == nearest->line)
                {
                    line.push_back(bar);
                }
            }
            const bool first_row = cross_start(line.front()->rect, vertical) == row_begin;
            const bool last_row = cross_start(line.back()->rect, vertical) == row_begin;
            if (first_row && cross < row_begin + row_len / 4)
            {
                return new_line(map, area, nearest->line, row_begin);
            }
            if (last_row && cross >= row_begin + row_len - row_len / 4)
            {
                return new_line(map, area, nearest->line + 1, row_begin + row_len);
            }
            DropTarget target;
            target.kind = DropKind::Line;
            target.area = area;
            target.index = nearest->line;
            int position = main_start(map.host, vertical);
            bool passed_row = false;
            for (const BarZone *bar : line)
            {
                const bool in_row = cross_start(bar->rect, vertical) == row_begin;
                if (!in_row)
                {
                    if (passed_row)
                    {
                        target.target = bar->id;
                        break;
                    }
                    continue;
                }
                passed_row = true;
                const int begin = main_start(bar->rect, vertical);
                const int length = main_length(bar->rect, vertical);
                if (main < begin + length / 2)
                {
                    target.target = bar->id;
                    position = begin;
                    break;
                }
                position = begin + length;
            }
            target.indicator = oriented(position - LINE_WIDTH / 2, row_begin, LINE_WIDTH, row_len, vertical);
            return target;
        }
        std::vector<int> share_length(const std::vector<int> &weights, int length)
        {
            const std::int64_t total = std::max<std::int64_t>(1, std::accumulate(weights.begin(), weights.end(), std::int64_t{0}));
            std::vector<int> sizes;
            std::int64_t passed = 0;
            int used = 0;
            for (const int weight : weights)
            {
                passed += weight;
                const int end = static_cast<int>(passed * length / total);
                sizes.push_back(end - used);
                used = end;
            }
            return sizes;
        }
        std::vector<int> share_above_minimum(const std::vector<PanelLength> &panels, int length)
        {
            std::vector<int> sizes(panels.size(), -1);
            std::vector<std::size_t> open(panels.size());
            std::iota(open.begin(), open.end(), std::size_t{0});
            while (!open.empty())
            {
                std::vector<int> weights;
                for (const std::size_t index : open)
                {
                    weights.push_back(panels[index].weight);
                }
                const std::vector<int> shares = share_length(weights, length);
                std::vector<std::size_t> next;
                for (std::size_t place = 0; place < open.size(); ++place)
                {
                    const std::size_t index = open[place];
                    sizes[index] = std::max(shares[place], panels[index].minimum);
                    if (shares[place] >= panels[index].minimum)
                    {
                        next.push_back(index);
                    }
                }
                if (next.size() == open.size())
                {
                    break;
                }
                for (const std::size_t index : open)
                {
                    if (std::find(next.begin(), next.end(), index) == next.end())
                    {
                        length -= sizes[index];
                    }
                }
                open = std::move(next);
            }
            return sizes;
        }
        bool same_items(const Ids &left, const Ids &right)
        {
            return left.size() == right.size() && std::is_permutation(left.begin(), left.end(), right.begin());
        }
    }
    std::vector<Placed> arrange_lines(const std::vector<std::vector<Extent>> &lines, int available)
    {
        std::vector<Placed> placed;
        int row = -1;
        int cross = 0;
        for (std::size_t line = 0; line < lines.size(); ++line)
        {
            std::size_t row_start = placed.size();
            int used = 0;
            int row_cross = 0;
            const auto close_row = [&]()
            {
                for (std::size_t index = row_start; index < placed.size(); ++index)
                {
                    placed[index].cross_len = row_cross;
                }
                cross += row_cross;
                row_start = placed.size();
                used = 0;
                row_cross = 0;
            };
            for (const Extent &extent : lines[line])
            {
                if (used > 0 && used + extent.main > available)
                {
                    close_row();
                }
                if (used == 0)
                {
                    ++row;
                }
                Placed place;
                place.line = static_cast<int>(line);
                place.row = row;
                place.main_pos = used;
                place.main_len = std::max(1, std::min(extent.main, std::max(available, extent.minimum)));
                place.cross_pos = cross;
                placed.push_back(place);
                used += place.main_len;
                row_cross = std::max(row_cross, extent.cross);
            }
            close_row();
        }
        return placed;
    }
    std::vector<int> arrange_panels(const std::vector<PanelLength> &panels, int available)
    {
        std::vector<int> minimums;
        int stretch = 0;
        for (const PanelLength &panel : panels)
        {
            minimums.push_back(panel.minimum);
            stretch = std::max(stretch, panel.stretch);
        }
        available = std::max(0, available);
        if (std::accumulate(minimums.begin(), minimums.end(), 0) > available)
        {
            return share_length(minimums, available);
        }
        std::vector<PanelLength> fixed;
        std::vector<PanelLength> open;
        int fixed_length = 0;
        int open_minimum = 0;
        for (const PanelLength &panel : panels)
        {
            if (panel.stretch == stretch)
            {
                open.push_back(panel);
                open_minimum += panel.minimum;
            }
            else
            {
                fixed.push_back(panel);
                fixed_length += std::max(panel.weight, panel.minimum);
            }
        }
        const int fixed_room = std::min(fixed_length, available - open_minimum);
        std::vector<int> fixed_sizes;
        if (fixed_room == fixed_length)
        {
            for (const PanelLength &panel : fixed)
            {
                fixed_sizes.push_back(std::max(panel.weight, panel.minimum));
            }
        }
        else
        {
            fixed_sizes = share_above_minimum(fixed, fixed_room);
        }
        const std::vector<int> open_sizes = share_above_minimum(open, available - fixed_room);
        std::vector<int> sizes;
        std::size_t next_fixed = 0;
        std::size_t next_open = 0;
        for (const PanelLength &panel : panels)
        {
            sizes.push_back(panel.stretch == stretch ? open_sizes[next_open++] : fixed_sizes[next_fixed++]);
        }
        return sizes;
    }
    Rect place_float(const Rect &rect, const Screen &saved, const std::vector<Screen> &screens)
    {
        if (screens.empty())
        {
            return rect;
        }
        const auto same = std::find_if(
            screens.begin(), screens.end(), [&](const Screen &screen)
            { return screen.name == saved.name; });
        const bool unchanged = same != screens.end() && *same == saved;
        if ((unchanged || saved.rect.w <= 0) && handle_reachable(rect, screens))
        {
            return rect;
        }
        const Screen *target = same != screens.end() ? &*same : &screens.front();
        if (same == screens.end())
        {
            std::int64_t best = 0;
            for (const Screen &screen : screens)
            {
                const std::int64_t shared = overlap(rect, screen.rect);
                if (shared > best)
                {
                    best = shared;
                    target = &screen;
                }
            }
        }
        const Rect &room = target->rect;
        Rect result = rect;
        if (!unchanged && saved.rect.w > 0 && saved.rect.h > 0)
        {
            result.x = room.x + scaled(rect.x - saved.rect.x, room.w, saved.rect.w);
            result.y = room.y + scaled(rect.y - saved.rect.y, room.h, saved.rect.h);
        }
        result.w = std::min(rect.w, room.w);
        result.h = std::min(rect.h, room.h);
        result.x = std::clamp(result.x, room.x, room.x + room.w - result.w);
        result.y = std::clamp(result.y, room.y, room.y + room.h - result.h);
        return result;
    }
    DropTarget toolbar_target(const DropMap &map, const std::string &dragged, int x, int y)
    {
        constexpr std::array<Area, AREA_COUNT> ORDER = {Area::Top, Area::Bottom, Area::Left, Area::Right};
        const Rect reach{map.host.x - BAND_REACH, map.host.y - BAND_REACH, map.host.w + 2 * BAND_REACH, map.host.h + 2 * BAND_REACH};
        if (!reach.contains(x, y))
        {
            return {};
        }
        std::array<Band, AREA_COUNT> bands;
        for (const Area area : ORDER)
        {
            const Band &band = bands[static_cast<std::size_t>(area)] = band_of(map, area);
            const bool vertical = is_vertical(area);
            const int cross = vertical ? x : y;
            if (!band.bars.empty() && cross >= band.cross_begin && cross < band.cross_end)
            {
                DropTarget target = band_target(map, band, area, vertical ? y : x, cross);
                if (target.kind == DropKind::Line && target.target == dragged)
                {
                    target.kind = DropKind::Stay;
                }
                return target;
            }
        }
        for (const Area area : ORDER)
        {
            const Band &band = bands[static_cast<std::size_t>(area)];
            const bool vertical = is_vertical(area);
            const int cross = vertical ? x : y;
            const int begin = cross_start(map.host, vertical);
            const int end = begin + cross_length(map.host, vertical);
            const bool leading = area == Area::Top || area == Area::Left;
            if (!band.bars.empty())
            {
                if (cross >= band.cross_begin - BAND_REACH && cross < band.cross_end + BAND_REACH)
                {
                    return band_target(map, band, area, vertical ? y : x, cross);
                }
                continue;
            }
            if (leading ? cross < begin + EMPTY_AREA_REACH : cross >= end - EMPTY_AREA_REACH)
            {
                return new_line(
                    map, area, map.line_counts[static_cast<std::size_t>(area)], leading ? begin + LINE_WIDTH / 2 : end - LINE_WIDTH / 2);
            }
        }
        return {};
    }
    DropTarget panel_target(const DropMap &map, const Ids &dragged, int x, int y)
    {
        for (const StackZone &zone : map.stacks)
        {
            if (!zone.rect.contains(x, y))
            {
                continue;
            }
            DropTarget target;
            target.area = zone.area;
            target.index = zone.stack;
            target.indicator = zone.rect;
            const bool own = same_items(zone.tabs, dragged);
            const auto other = std::find_if(zone.tabs.begin(), zone.tabs.end(), [&](const std::string &id)
                                            { return std::find(dragged.begin(), dragged.end(), id) == dragged.end(); });
            if (own || other == zone.tabs.end())
            {
                target.kind = DropKind::Stay;
                return target;
            }
            const bool vertical = is_vertical(zone.area);
            const int begin = main_start(zone.rect, vertical);
            const int length = main_length(zone.rect, vertical);
            const int position = (vertical ? y : x) - begin;
            const bool middle = position >= length / 3 && position < length - length / 3;
            if (zone.title.contains(x, y) || (middle && !zone.floating))
            {
                target.kind = DropKind::Tab;
                target.target = *other;
                return target;
            }
            if (zone.floating)
            {
                return {};
            }
            const bool after = position >= length / 2;
            target.kind = DropKind::NewStack;
            target.index = zone.stack + (after ? 1 : 0);
            target.indicator = oriented(
                begin + (after ? length - length / 2 : 0), cross_start(zone.rect, vertical), length / 2, cross_length(zone.rect, vertical), vertical);
            return target;
        }
        if (!map.host.contains(x, y))
        {
            return {};
        }
        const Rect &room = map.center;
        x = std::clamp(x, room.x, room.x + std::max(room.w - 1, 0));
        y = std::clamp(y, room.y, room.y + std::max(room.h - 1, 0));
        const std::array<int, AREA_COUNT> distances = {y - room.y, x - room.x, room.x + room.w - 1 - x, room.y + room.h - 1 - y};
        const std::size_t nearest = static_cast<std::size_t>(std::min_element(distances.begin(), distances.end()) - distances.begin());
        const Area area = static_cast<Area>(nearest);
        if (distances[nearest] >= PANEL_EDGE_REACH)
        {
            return {};
        }
        const bool vertical = is_vertical(area);
        const int depth = std::min(map.extents[nearest], cross_length(room, vertical) / 2);
        const bool leading = area == Area::Top || area == Area::Left;
        DropTarget target;
        target.kind = DropKind::NewStack;
        target.area = area;
        target.index = map.stack_counts[nearest];
        target.indicator = oriented(
            main_start(room, vertical),
            leading ? cross_start(room, vertical) : cross_start(room, vertical) + cross_length(room, vertical) - depth,
            main_length(room, vertical),
            depth,
            vertical);
        return target;
    }
}
