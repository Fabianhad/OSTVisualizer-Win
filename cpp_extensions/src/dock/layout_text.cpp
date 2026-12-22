#include "dock/layout_model.hpp"
#include <cstdint>
#include <cstdio>
#include <limits>
#include <stdexcept>
#include <utility>
namespace ost_dock
{
    namespace
    {
        constexpr int MAX_DEPTH = 12;
        constexpr int MAX_NUMBER = 1000000;
        [[noreturn]] void fail(const std::string &reason)
        {
            throw std::invalid_argument("The saved dock layout cannot be read: " + reason);
        }
        struct Value
        {
            enum class Type
            {
                Boolean,
                Number,
                Text,
                List,
                Object,
            };
            Type type = Type::Boolean;
            bool boolean = false;
            int number = 0;
            std::string text;
            std::vector<Value> list;
            std::vector<std::pair<std::string, Value>> object;
        };
        class Reader
        {
        public:
            explicit Reader(const std::string &source) : source_(source) {}
            Value read()
            {
                Value value = read_value(0);
                skip_space();
                if (position_ != source_.size())
                {
                    fail("text after the end");
                }
                return value;
            }

        private:
            void skip_space()
            {
                while (position_ < source_.size() &&
                       std::string(" \t\r\n").find(source_[position_]) != std::string::npos)
                {
                    ++position_;
                }
            }
            char peek()
            {
                skip_space();
                if (position_ >= source_.size())
                {
                    fail("it ends too early");
                }
                return source_[position_];
            }
            void expect(char wanted)
            {
                if (peek() != wanted)
                {
                    fail(std::string("expected ") + wanted);
                }
                ++position_;
            }
            bool take_word(const std::string &word)
            {
                if (source_.compare(position_, word.size(), word) != 0)
                {
                    return false;
                }
                position_ += word.size();
                return true;
            }
            Value read_value(int depth)
            {
                if (depth > MAX_DEPTH)
                {
                    fail("it is nested too deeply");
                }
                Value value;
                const char next = peek();
                if (next == '{')
                {
                    value.type = Value::Type::Object;
                    ++position_;
                    while (peek() != '}')
                    {
                        if (!value.object.empty())
                        {
                            expect(',');
                        }
                        peek();
                        std::string key = read_text();
                        for (const auto &entry : value.object)
                        {
                            if (entry.first == key)
                            {
                                fail("repeated name " + key);
                            }
                        }
                        expect(':');
                        Value child = read_value(depth + 1);
                        value.object.emplace_back(std::move(key), std::move(child));
                    }
                    ++position_;
                }
                else if (next == '[')
                {
                    value.type = Value::Type::List;
                    ++position_;
                    while (peek() != ']')
                    {
                        if (!value.list.empty())
                        {
                            expect(',');
                        }
                        value.list.push_back(read_value(depth + 1));
                    }
                    ++position_;
                }
                else if (next == '"')
                {
                    value.type = Value::Type::Text;
                    value.text = read_text();
                }
                else if (take_word("true"))
                {
                    value.boolean = true;
                }
                else if (!take_word("false"))
                {
                    value.type = Value::Type::Number;
                    value.number = read_number();
                }
                return value;
            }
            int read_number()
            {
                const bool negative = source_[position_] == '-';
                position_ += negative ? 1 : 0;
                const std::size_t start = position_;
                int number = 0;
                while (position_ < source_.size() && source_[position_] >= '0' && source_[position_] <= '9')
                {
                    number = number * 10 + (source_[position_] - '0');
                    if (number > MAX_NUMBER)
                    {
                        fail("a number is too large");
                    }
                    ++position_;
                }
                if (position_ == start)
                {
                    fail("unexpected text");
                }
                return negative ? -number : number;
            }
            unsigned read_hex()
            {
                unsigned code = 0;
                for (int digit = 0; digit < 4; ++digit)
                {
                    const char next = position_ < source_.size() ? source_[position_++] : '\0';
                    const std::size_t value = std::string("0123456789abcdef").find(next >= 'A' && next <= 'F' ? next + 32 : next);
                    if (next == '\0' || value == std::string::npos)
                    {
                        fail("a character code is wrong");
                    }
                    code = code * 16 + static_cast<unsigned>(value);
                }
                return code;
            }
            void append_code(std::string &text)
            {
                unsigned code = read_hex();
                if (code >= 0xD800 && code < 0xDC00)
                {
                    if (!take_word("\\u"))
                    {
                        fail("a character code is wrong");
                    }
                    const unsigned low = read_hex();
                    if (low < 0xDC00 || low > 0xDFFF)
                    {
                        fail("a character code is wrong");
                    }
                    code = 0x10000 + ((code - 0xD800) << 10) + (low - 0xDC00);
                }
                else if (code >= 0xDC00 && code <= 0xDFFF)
                {
                    fail("a character code is wrong");
                }
                if (code < 0x80)
                {
                    text += static_cast<char>(code);
                }
                else if (code < 0x800)
                {
                    text += static_cast<char>(0xC0 | (code >> 6));
                    text += static_cast<char>(0x80 | (code & 0x3F));
                }
                else if (code < 0x10000)
                {
                    text += static_cast<char>(0xE0 | (code >> 12));
                    text += static_cast<char>(0x80 | ((code >> 6) & 0x3F));
                    text += static_cast<char>(0x80 | (code & 0x3F));
                }
                else
                {
                    text += static_cast<char>(0xF0 | (code >> 18));
                    text += static_cast<char>(0x80 | ((code >> 12) & 0x3F));
                    text += static_cast<char>(0x80 | ((code >> 6) & 0x3F));
                    text += static_cast<char>(0x80 | (code & 0x3F));
                }
            }
            std::string read_text()
            {
                if (source_[position_] != '"')
                {
                    fail("expected a name");
                }
                ++position_;
                std::string text;
                while (true)
                {
                    if (position_ >= source_.size())
                    {
                        fail("it ends too early");
                    }
                    const char next = source_[position_++];
                    if (next == '"')
                    {
                        return text;
                    }
                    if (static_cast<unsigned char>(next) < 0x20)
                    {
                        fail("a control character is in a text");
                    }
                    if (next != '\\')
                    {
                        text += next;
                        continue;
                    }
                    const char escape = position_ < source_.size() ? source_[position_++] : '\0';
                    const std::size_t known = std::string("\"\\/bfnrt").find(escape);
                    if (escape == 'u')
                    {
                        append_code(text);
                    }
                    else if (escape == '\0' || known == std::string::npos)
                    {
                        fail("a text has a wrong escape");
                    }
                    else
                    {
                        text += "\"\\/\b\f\n\r\t"[known];
                    }
                }
            }
            const std::string &source_;
            std::size_t position_ = 0;
        };
        const Value &as(const Value &value, Value::Type type, const std::string &name)
        {
            if (value.type != type)
            {
                fail("wrong kind of value for " + name);
            }
            return value;
        }
        const Value &member(const Value &value, const std::string &name, Value::Type type)
        {
            as(value, Value::Type::Object, name);
            for (const auto &entry : value.object)
            {
                if (entry.first == name)
                {
                    return as(entry.second, type, name);
                }
            }
            fail("missing " + name);
        }
        void only(const Value &value, std::size_t count, const std::string &name)
        {
            if (value.object.size() != count)
            {
                fail("unexpected entries in " + name);
            }
        }
        Ids read_ids(const Value &value, const std::string &name)
        {
            Ids ids;
            for (const Value &entry : as(value, Value::Type::List, name).list)
            {
                ids.push_back(as(entry, Value::Type::Text, name).text);
            }
            return ids;
        }
        Rect read_rect(const Value &value)
        {
            if (value.list.size() != 4)
            {
                fail("a rectangle needs four numbers");
            }
            std::array<int, 4> numbers{};
            for (std::size_t index = 0; index < numbers.size(); ++index)
            {
                numbers[index] = as(value.list[index], Value::Type::Number, "rect").number;
            }
            return {numbers[0], numbers[1], numbers[2], numbers[3]};
        }
        const std::array<std::pair<const char *, Mode>, 3> MODES = {{
            {"docked", Mode::Docked},
            {"floating", Mode::Floating},
            {"auto_hidden", Mode::AutoHidden},
        }};
        Item read_item(const Value &value, const std::string &id)
        {
            Item item;
            const std::string kind = member(value, "kind", Value::Type::Text).text;
            const std::string mode = member(value, "mode", Value::Type::Text).text;
            item.visible = member(value, "visible", Value::Type::Boolean).boolean;
            only(value, 3, id);
            if (kind != "toolbar" && kind != "panel")
            {
                fail("unknown kind " + kind);
            }
            item.kind = kind == "panel" ? Kind::Panel : Kind::Toolbar;
            for (const auto &known : MODES)
            {
                if (mode == known.first)
                {
                    item.mode = known.second;
                    return item;
                }
            }
            fail("unknown mode " + mode);
        }
        AreaLayout read_area(const Value &value, const std::string &name)
        {
            AreaLayout area;
            for (const Value &line : member(value, "lines", Value::Type::List).list)
            {
                area.lines.push_back(read_ids(line, "lines"));
            }
            for (const Value &entry : member(value, "stacks", Value::Type::List).list)
            {
                Stack stack;
                stack.tabs = read_ids(member(entry, "tabs", Value::Type::List), "tabs");
                stack.current = member(entry, "current", Value::Type::Text).text;
                stack.weight = member(entry, "weight", Value::Type::Number).number;
                only(entry, 3, "stacks");
                area.stacks.push_back(stack);
            }
            area.extent = member(value, "extent", Value::Type::Number).number;
            only(value, 3, name);
            return area;
        }
        FloatGroup read_float(const Value &value)
        {
            FloatGroup group;
            group.tabs = read_ids(member(value, "tabs", Value::Type::List), "tabs");
            group.current = member(value, "current", Value::Type::Text).text;
            group.rect = read_rect(member(value, "rect", Value::Type::List));
            const Value &screen = member(value, "screen", Value::Type::Object);
            group.screen.name = member(screen, "name", Value::Type::Text).text;
            group.screen.rect = read_rect(member(screen, "rect", Value::Type::List));
            group.screen.scale_percent = member(screen, "scale", Value::Type::Number).number;
            only(screen, 3, "screen");
            only(value, 4, "floats");
            return group;
        }
        std::string quote(const std::string &text)
        {
            std::string result = "\"";
            for (const char next : text)
            {
                if (next == '"' || next == '\\')
                {
                    result += '\\';
                    result += next;
                }
                else if (static_cast<unsigned char>(next) < 0x20)
                {
                    char code[7];
                    std::snprintf(code, sizeof(code), "\\u%04x", static_cast<unsigned>(next));
                    result += code;
                }
                else
                {
                    result += next;
                }
            }
            return result + "\"";
        }
        template <typename Items, typename Write>
        std::string join(const Items &items, const Write &write)
        {
            std::string result;
            for (const auto &item : items)
            {
                result += (result.empty() ? "" : ",") + write(item);
            }
            return result;
        }
        std::string write_ids(const Ids &ids)
        {
            return "[" + join(ids, quote) + "]";
        }
        std::string write_rect(const Rect &rect)
        {
            return "[" + join(std::array<int, 4>{rect.x, rect.y, rect.w, rect.h}, [](int number)
                              { return std::to_string(number); }) +
                   "]";
        }
        std::string write_stack(const Stack &stack)
        {
            return "{\"tabs\":" + write_ids(stack.tabs) + ",\"current\":" + quote(stack.current) +
                   ",\"weight\":" + std::to_string(stack.weight) + "}";
        }
        std::string write_float(const FloatGroup &group)
        {
            return "{\"tabs\":" + write_ids(group.tabs) + ",\"current\":" + quote(group.current) +
                   ",\"rect\":" + write_rect(group.rect) + ",\"screen\":{\"name\":" + quote(group.screen.name) +
                   ",\"rect\":" + write_rect(group.screen.rect) +
                   ",\"scale\":" + std::to_string(group.screen.scale_percent) + "}}";
        }
    }
    Layout parse_layout(const std::string &text)
    {
        const Value root = Reader(text).read();
        const int version = member(root, "version", Value::Type::Number).number;
        if (version != LAYOUT_VERSION)
        {
            fail("unknown version " + std::to_string(version));
        }
        Layout layout;
        for (const auto &entry : member(root, "items", Value::Type::Object).object)
        {
            layout.items[entry.first] = read_item(entry.second, entry.first);
        }
        const Value &areas = member(root, "areas", Value::Type::Object);
        for (std::size_t index = 0; index < AREA_COUNT; ++index)
        {
            const std::string name = area_name(static_cast<Area>(index));
            layout.areas[index] = read_area(member(areas, name, Value::Type::Object), name);
        }
        only(areas, AREA_COUNT, "areas");
        for (const Value &entry : member(root, "floats", Value::Type::List).list)
        {
            layout.floats.push_back(read_float(entry));
        }
        only(root, 4, "the layout");
        const std::vector<std::string> problems = layout_problems(layout);
        if (!problems.empty())
        {
            fail(problems.front());
        }
        return layout;
    }
    std::string write_layout(const Layout &layout)
    {
        const std::string items = join(layout.items, [](const auto &entry)
                                       {
            const Item &item = entry.second;
            return quote(entry.first) + ":{\"kind\":" + (item.kind == Kind::Panel ? "\"panel\"" : "\"toolbar\"") +
                   ",\"mode\":" + quote(MODES[static_cast<std::size_t>(item.mode)].first) +
                   ",\"visible\":" + (item.visible ? "true" : "false") + "}"; });
        std::string areas;
        for (std::size_t index = 0; index < AREA_COUNT; ++index)
        {
            const AreaLayout &area = layout.areas[index];
            areas += std::string(index == 0 ? "" : ",") + quote(area_name(static_cast<Area>(index))) +
                     ":{\"lines\":[" + join(area.lines, write_ids) + "],\"stacks\":[" + join(area.stacks, write_stack) +
                     "],\"extent\":" + std::to_string(area.extent) + "}";
        }
        return "{\"version\":" + std::to_string(LAYOUT_VERSION) + ",\"items\":{" + items + "},\"areas\":{" + areas +
               "},\"floats\":[" + join(layout.floats, write_float) + "]}";
    }
}
