#include <nanobind/nanobind.h>
#include <nanobind/stl/string.h>
#include <nanobind/stl/tuple.h>
#include <nanobind/stl/vector.h>
#include <QtCore/QPointer>
#include <QtCore/QtGlobal>
#include <QtWidgets/QApplication>
#include <cstdint>
#include <stdexcept>
#include <tuple>
#include "dock/dock_host.hpp"
#include "dock/dock_widgets.hpp"
#include "dock_digest.h"
namespace nb = nanobind;
using namespace ost_dock;
namespace
{
     constexpr int API_VERSION = 3;
     using RectValues = std::tuple<int, int, int, int>;
     using ScreenValues = std::tuple<std::string, RectValues, int>;
     Rect rect_from(const RectValues &values)
     {
          return {std::get<0>(values), std::get<1>(values), std::get<2>(values), std::get<3>(values)};
     }
     RectValues rect_values(const Rect &rect)
     {
          return {rect.x, rect.y, rect.w, rect.h};
     }
     Screen screen_from(const ScreenValues &values)
     {
          return {std::get<0>(values), rect_from(std::get<1>(values)), std::get<2>(values)};
     }
     QString text(const std::string &value)
     {
          return QString::fromStdString(value);
     }
     template <typename Widget>
     Widget *widget_at(std::uintptr_t address)
     {
          QObject *object = reinterpret_cast<QObject *>(address);
          Widget *widget = object ? qobject_cast<Widget *>(object) : nullptr;
          if (!widget)
          {
               throw std::invalid_argument("the address is not a widget of the expected type");
          }
          return widget;
     }
     const char *mode_name(Mode mode)
     {
          return mode == Mode::Docked ? "docked" : mode == Mode::Floating ? "floating"
                                                                          : "auto_hidden";
     }
     const char *drop_name(DropKind kind)
     {
          constexpr const char *NAMES[] = {"float", "line", "new_line", "new_stack", "tab", "stay"};
          return NAMES[static_cast<int>(kind)];
     }
     class HostHandle
     {
     public:
          explicit HostHandle(std::uintptr_t parent)
          {
               if (!qApp)
               {
                    throw std::runtime_error("a dock host needs a running QApplication");
               }
               host_ = new DockHost(widget_at<QWidget>(parent));
          }
          DockHost &get() const
          {
               if (!host_)
               {
                    throw std::runtime_error("the dock host was already deleted");
               }
               return *host_;
          }
          bool alive() const
          {
               return !host_.isNull();
          }

     private:
          QPointer<DockHost> host_;
     };
}
NB_MODULE(ost_dock, m)
{
     if (std::string(qVersion()) != QT_VERSION_STR)
     {
          throw std::runtime_error(
              std::string("ost_dock was built with Qt ") + QT_VERSION_STR + " but PySide6 runs Qt " + qVersion() +
              "; install the matching Qt SDK and rebuild it with scripts/setup-cpp.ps1");
     }
     m.doc() = "Dockable toolbars and panels: layout model and Qt widgets";
     m.attr("API_VERSION") = API_VERSION;
     m.attr("LAYOUT_VERSION") = LAYOUT_VERSION;
     m.attr("QT_VERSION") = QT_VERSION_STR;
     m.attr("SOURCE_DIGEST") = OST_DOCK_SOURCE_DIGEST;
     nb::class_<LayoutModel>(m, "LayoutModel")
         .def(nb::init<>())
         .def("add_toolbar", [](LayoutModel &model, const std::string &id, const std::string &area, bool new_line)
              { model.add_toolbar(id, area_from_name(area), new_line); }, nb::arg("id"), nb::arg("area"), nb::arg("new_line") = false)
         .def("add_panel", [](LayoutModel &model, const std::string &id, const std::string &area, const std::string &tab_with)
              { model.add_panel(id, area_from_name(area), tab_with); }, nb::arg("id"), nb::arg("area"), nb::arg("tab_with") = "")
         .def("remember_default", &LayoutModel::remember_default)
         .def("reset", &LayoutModel::reset)
         .def("save", &LayoutModel::save)
         .def("restore", &LayoutModel::restore, nb::arg("text"))
         .def("problems", &LayoutModel::problems)
         .def("mode", [](const LayoutModel &model, const std::string &id)
              { return mode_name(model.item(id).mode); })
         .def("area", [](const LayoutModel &model, const std::string &id)
              { return area_name(model.area_of(id)); })
         .def("shown", &LayoutModel::shown)
         .def("set_visible", &LayoutModel::set_visible)
         .def("dock_toolbar", [](LayoutModel &model, const std::string &id, const std::string &area, int line, const std::string &before, bool new_line)
              { model.dock_toolbar(id, area_from_name(area), line, before, new_line); }, nb::arg("id"), nb::arg("area"), nb::arg("line"), nb::arg("before") = "", nb::arg("new_line") = false)
         .def("dock_panels", [](LayoutModel &model, const Ids &ids, const std::string &area, int stack)
              { model.dock_panels(ids, area_from_name(area), stack); }, nb::arg("ids"), nb::arg("area"), nb::arg("stack"))
         .def("tab_panels", &LayoutModel::tab_panels, nb::arg("ids"), nb::arg("target"))
         .def("float_items", [](LayoutModel &model, const Ids &ids, const RectValues &rect, const ScreenValues &screen)
              { model.float_items(ids, rect_from(rect), screen_from(screen)); }, nb::arg("ids"), nb::arg("rect"), nb::arg("screen") = ScreenValues{"", {0, 0, 0, 0}, 100})
         .def("redock", &LayoutModel::redock, nb::arg("ids"))
         .def("set_auto_hidden", &LayoutModel::set_auto_hidden)
         .def("set_current", &LayoutModel::set_current)
         .def("set_weights", [](LayoutModel &model, const std::string &area, const std::vector<int> &weights)
              { model.set_weights(area_from_name(area), weights); })
         .def("set_weight", &LayoutModel::set_weight)
         .def("set_extent", [](LayoutModel &model, const std::string &area, int extent)
              { model.set_extent(area_from_name(area), extent); });
     m.def("arrange_lines", [](const std::vector<std::vector<std::tuple<int, int, int>>> &lines, int available)
           {
        std::vector<std::vector<Extent>> extents;
        for (const auto &line : lines)
        {
            extents.emplace_back();
            for (const auto &[main, cross, minimum] : line)
            {
                extents.back().push_back({main, cross, minimum});
            }
        }
        std::vector<std::tuple<int, int, int, int, int, int>> result;
        for (const Placed &place : arrange_lines(extents, available))
        {
            result.emplace_back(place.line, place.row, place.main_pos, place.main_len, place.cross_pos, place.cross_len);
        }
        return result; }, nb::arg("lines"), nb::arg("available"));
     m.def("arrange_panels", [](const std::vector<std::tuple<int, int, int>> &panels, int available)
           {
        std::vector<PanelLength> lengths;
        for (const auto &[weight, minimum, stretch] : panels)
        {
            lengths.push_back({weight, minimum, stretch});
        }
        return arrange_panels(lengths, available); }, nb::arg("panels"), nb::arg("available"));
     m.def("place_float", [](const RectValues &rect, const ScreenValues &saved, const std::vector<ScreenValues> &screens)
           {
        std::vector<Screen> known;
        for (const ScreenValues &screen : screens)
        {
            known.push_back(screen_from(screen));
        }
        return rect_values(place_float(rect_from(rect), screen_from(saved), known)); }, nb::arg("rect"), nb::arg("saved"), nb::arg("screens"));
     m.def("toolbar_target", [](const RectValues &host, const std::vector<std::tuple<std::string, std::string, int, RectValues>> &bars, const std::string &dragged, int x, int y)
           {
        DropMap map;
        map.host = rect_from(host);
        for (const auto &[id, area, line, rect] : bars)
        {
            map.bars.push_back({id, area_from_name(area), line, rect_from(rect)});
        }
        const DropTarget target = toolbar_target(map, dragged, x, y);
        return std::make_tuple(std::string(drop_name(target.kind)), std::string(area_name(target.area)), target.index, target.target, rect_values(target.indicator)); }, nb::arg("host"), nb::arg("bars"), nb::arg("dragged"), nb::arg("x"), nb::arg("y"));
     m.def("float_cursor", [](const std::tuple<int, int> &size, const std::tuple<int, int> &position)
           {
        const QSize window(std::get<0>(size), std::get<1>(size));
        const QPoint point(std::get<0>(position), std::get<1>(position));
        return static_cast<int>(float_cursor(resize_edges(window, point))); }, nb::arg("size"), nb::arg("position"));
     nb::class_<HostHandle>(m, "DockHost")
         .def(nb::init<std::uintptr_t>(), nb::arg("parent"))
         .def("address", [](const HostHandle &handle)
              { return reinterpret_cast<std::uintptr_t>(static_cast<QWidget *>(&handle.get())); })
         .def("alive", &HostHandle::alive)
         .def("set_central", [](HostHandle &handle, std::uintptr_t widget)
              { handle.get().setCentral(widget_at<QWidget>(widget)); })
         .def("set_texts", [](HostHandle &handle, const std::string &close, const std::string &detach, const std::string &attach, const std::string &hide, const std::string &pin)
              { handle.get().setTexts({text(close), text(detach), text(attach), text(hide), text(pin)}); }, nb::arg("close"), nb::arg("detach"), nb::arg("attach"), nb::arg("hide"), nb::arg("pin"))
         .def("host_toolbar", [](HostHandle &handle, const std::string &id, const std::string &title, std::uintptr_t toolbar, const std::string &area, bool new_line)
              { handle.get().addToolbar(id, text(title), widget_at<QToolBar>(toolbar), area_from_name(area), new_line); }, nb::arg("id"), nb::arg("title"), nb::arg("toolbar"), nb::arg("area"), nb::arg("new_line"))
         .def("host_panel", [](HostHandle &handle, const std::string &id, const std::string &title, std::uintptr_t content, const std::string &area, const std::string &tab_with, int least_width, int stretch)
              { handle.get().addPanel(id, text(title), widget_at<QWidget>(content), area_from_name(area), tab_with, {least_width, stretch}); }, nb::arg("id"), nb::arg("title"), nb::arg("content"), nb::arg("area"), nb::arg("tab_with"), nb::arg("least_width"), nb::arg("stretch"))
         .def("set_area_extent", [](HostHandle &handle, const std::string &area, int extent)
              { handle.get().setAreaExtent(area_from_name(area), extent); })
         .def("set_panel_length", [](HostHandle &handle, const std::string &id, int length)
              { handle.get().setPanelLength(id, length); })
         .def("remember_default", [](HostHandle &handle)
              { handle.get().rememberDefault(); })
         .def("reset", [](HostHandle &handle)
              { handle.get().resetLayout(); })
         .def("save", [](const HostHandle &handle)
              { return handle.get().saveLayout(); })
         .def("restore", [](HostHandle &handle, const std::string &value)
              { handle.get().restoreLayout(value); })
         .def("problems", [](const HostHandle &handle)
              { return handle.get().model().problems(); })
         .def("mode", [](const HostHandle &handle, const std::string &id)
              { return mode_name(handle.get().model().item(id).mode); })
         .def("area", [](const HostHandle &handle, const std::string &id)
              { return area_name(handle.get().model().area_of(id)); })
         .def("item_visible", [](const HostHandle &handle, const std::string &id)
              { return handle.get().model().item(id).visible; })
         .def("item_shown", [](const HostHandle &handle, const std::string &id)
              { return handle.get().model().shown(id); })
         .def("set_item_visible", [](HostHandle &handle, const std::string &id, bool visible)
              { handle.get().setItemVisible(id, visible); })
         .def("float_items", [](HostHandle &handle, const Ids &ids, const RectValues &rect)
              { handle.get().floatItems(ids, to_qrect(rect_from(rect))); })
         .def("redock", [](HostHandle &handle, const Ids &ids)
              { handle.get().redock(ids); })
         .def("set_auto_hidden", [](HostHandle &handle, const std::string &id, bool hidden)
              { handle.get().setAutoHidden(id, hidden); })
         .def("set_current", [](HostHandle &handle, const std::string &id)
              { handle.get().setCurrentPanel(id); })
         .def("open_slide", [](HostHandle &handle, const std::string &id)
              { handle.get().openSlide(id); })
         .def("slide_item", [](const HostHandle &handle)
              { return handle.get().openSlideId(); })
         .def("interacting", [](const HostHandle &handle)
              { return handle.get().interacting(); })
         .def("item_rect", [](const HostHandle &handle, const std::string &id)
              { return rect_values(to_rect(handle.get().itemRect(id))); });
}
