#include "dock/dock_host.hpp"
#include "dock/dock_widgets.hpp"
#include <QtCore/QScopedValueRollback>
#include <QtGui/QKeyEvent>
#include <QtGui/QMouseEvent>
#include <QtGui/QScreen>
#include <QtWidgets/QAbstractSpinBox>
#include <QtWidgets/QApplication>
#include <QtWidgets/QLineEdit>
#include <algorithm>
#include <map>
#include <stdexcept>
namespace ost_dock
{
    namespace
    {
        constexpr int CENTRAL_MIN_WIDTH = 80;
        constexpr int CENTRAL_MIN_HEIGHT = 60;
        constexpr int PANEL_MIN_EXTENT = 60;
        constexpr int STACK_MIN_LENGTH = 40;
        constexpr int FLOAT_MIN_WIDTH = 160;
        constexpr int FLOAT_MIN_HEIGHT = 120;
        constexpr std::array<Area, AREA_COUNT> ORDER = {Area::Top, Area::Bottom, Area::Left, Area::Right};
        bool share_item(const Ids &left, const Ids &right)
        {
            return std::any_of(left.begin(), left.end(), [&](const std::string &id)
                               { return std::find(right.begin(), right.end(), id) != right.end(); });
        }
        bool leading(Area area)
        {
            return area == Area::Top || area == Area::Left;
        }
        QRect take_edge(QRect &room, Area area, int size)
        {
            QRect taken = room;
            switch (area)
            {
            case Area::Top:
                taken.setHeight(size);
                room.setTop(room.top() + size);
                break;
            case Area::Bottom:
                taken.setTop(room.bottom() + 1 - size);
                room.setBottom(room.bottom() - size);
                break;
            case Area::Left:
                taken.setWidth(size);
                room.setLeft(room.left() + size);
                break;
            case Area::Right:
                taken.setLeft(room.right() + 1 - size);
                room.setRight(room.right() - size);
                break;
            }
            return taken;
        }
    }
    Rect to_rect(const QRect &rect)
    {
        return {rect.x(), rect.y(), rect.width(), rect.height()};
    }
    QRect to_qrect(const Rect &rect)
    {
        return {rect.x, rect.y, rect.w, rect.h};
    }
    std::vector<Screen> current_screens()
    {
        std::vector<Screen> screens;
        std::map<QString, int> repeated;
        const QScreen *primary = QGuiApplication::primaryScreen();
        for (const QScreen *screen : QGuiApplication::screens())
        {
            const int count = repeated[screen->name()]++;
            Screen entry;
            entry.name = (count ? screen->name() + "#" + QString::number(count + 1) : screen->name()).toStdString();
            entry.rect = to_rect(screen->availableGeometry());
            entry.scale_percent = qRound(screen->devicePixelRatio() * 100);
            screens.insert(screen == primary ? screens.begin() : screens.end(), entry);
        }
        return screens;
    }
    DockHost::DockHost(QWidget *parent) : QWidget(parent)
    {
        setObjectName("dockHost");
        connect(qApp, &QGuiApplication::applicationStateChanged, this, [this](Qt::ApplicationState state)
                {
            if (state != Qt::ApplicationActive)
            {
                cancelInteraction();
            } });
        connect(qApp, &QGuiApplication::screenAdded, this, [this](QScreen *screen)
                {
            watchScreen(screen);
            syncWindows(); });
        connect(qApp, &QGuiApplication::screenRemoved, this, [this](QScreen *)
                {
            cancelInteraction();
            syncWindows(); });
        for (QScreen *screen : QGuiApplication::screens())
        {
            watchScreen(screen);
        }
    }
    DockHost::~DockHost()
    {
        projecting_ = true;
        endInteraction();
        qApp->removeEventFilter(this);
    }
    void DockHost::watchScreen(QScreen *screen)
    {
        connect(screen, &QScreen::availableGeometryChanged, this, [this]()
                { syncWindows(); });
    }
    void DockHost::setCentral(QWidget *widget)
    {
        if (central_ && central_ != widget)
        {
            throw std::invalid_argument("the dock host already has a central widget");
        }
        central_ = widget;
        widget->setParent(this);
        widget->show();
        relayout();
    }
    void DockHost::setTexts(const DockTexts &texts)
    {
        texts_ = texts;
        project();
    }
    void DockHost::addToolbar(
        const std::string &id, const QString &title, QToolBar *toolbar, Area area, bool new_line)
    {
        model_.add_toolbar(id, area, new_line);
        ToolbarEntry entry;
        entry.title = title;
        entry.toolbar = toolbar;
        toolbars_[id] = entry;
        toolbars_[id].frame = new ToolBarFrame(this, id, title, toolbar);
        announced_[id] = true;
        project();
    }
    void DockHost::addPanel(
        const std::string &id,
        const QString &title,
        QWidget *content,
        Area area,
        const std::string &tab_with,
        const PanelRules &rules)
    {
        model_.add_panel(id, area, tab_with);
        PanelEntry entry;
        entry.title = title;
        entry.content = content;
        entry.rules = rules;
        panels_[id] = entry;
        announced_[id] = true;
        project();
    }
    void DockHost::rememberDefault()
    {
        model_.remember_default();
    }
    void DockHost::resetLayout()
    {
        cancelInteraction();
        model_.reset();
        changed();
    }
    std::string DockHost::saveLayout() const
    {
        return model_.save();
    }
    void DockHost::restoreLayout(const std::string &text)
    {
        cancelInteraction();
        model_.restore(text);
        project();
        announceVisibility();
    }
    void DockHost::setItemVisible(const std::string &id, bool visible)
    {
        if (model_.item(id).visible == visible)
        {
            return;
        }
        model_.set_visible(id, visible);
        if (visible && model_.item(id).kind == Kind::Panel)
        {
            model_.set_current(id);
        }
        changed();
    }
    void DockHost::setItemAvailable(const std::string &id, bool available)
    {
        if (model_.item(id).available != available)
        {
            model_.set_available(id, available);
            project();
        }
    }
    void DockHost::floatItems(const Ids &ids, const QRect &rect)
    {
        const QPoint center = rect.center();
        const std::vector<Screen> screens = current_screens();
        Screen home = screens.empty() ? Screen{} : screens.front();
        for (const Screen &screen : screens)
        {
            if (screen.rect.contains(center.x(), center.y()))
            {
                home = screen;
            }
        }
        model_.float_items(ids, to_rect(rect), home);
        changed();
    }
    void DockHost::redock(const Ids &ids)
    {
        model_.redock(ids);
        changed();
    }
    void DockHost::setAutoHidden(const std::string &id, bool hidden)
    {
        model_.set_auto_hidden(id, hidden);
        changed();
    }
    void DockHost::setCurrentPanel(const std::string &id)
    {
        model_.set_current(id);
        if (interaction_ == Interaction::Armed)
        {
            Q_EMIT layoutChanged();
            return;
        }
        changed();
    }
    void DockHost::setAreaExtent(Area area, int extent)
    {
        model_.set_extent(area, extent);
        changed();
    }
    void DockHost::setPanelLength(const std::string &id, int length)
    {
        model_.set_weight(id, length);
        changed();
    }
    const LayoutModel &DockHost::model() const
    {
        return model_;
    }
    const DockTexts &DockHost::texts() const
    {
        return texts_;
    }
    QString DockHost::titleOf(const std::string &id) const
    {
        const auto panel = panels_.find(id);
        if (panel != panels_.end())
        {
            return panel->second.title;
        }
        const auto toolbar = toolbars_.find(id);
        return toolbar != toolbars_.end() ? toolbar->second.title : QString();
    }
    QWidget *DockHost::contentOf(const std::string &id) const
    {
        const auto panel = panels_.find(id);
        if (panel != panels_.end())
        {
            return panel->second.content;
        }
        const auto toolbar = toolbars_.find(id);
        return toolbar != toolbars_.end() ? toolbar->second.toolbar.data() : nullptr;
    }
    std::string DockHost::openSlideId() const
    {
        return slide_id_;
    }
    bool DockHost::interacting() const
    {
        return interaction_ != Interaction::None;
    }
    QRect DockHost::itemRect(const std::string &id) const
    {
        model_.item(id);
        const QWidget *content = contentOf(id);
        return content && content->isVisible() ? QRect(content->mapToGlobal(QPoint()), content->size()) : QRect();
    }
    void DockHost::changed()
    {
        project();
        announceVisibility();
        Q_EMIT layoutChanged();
    }
    void DockHost::announceVisibility()
    {
        for (auto &[id, announced] : announced_)
        {
            const bool visible = model_.item(id).visible;
            if (announced != visible)
            {
                announced = visible;
                Q_EMIT itemVisibilityChanged(QString::fromStdString(id), visible);
            }
        }
    }
    void DockHost::project()
    {
        if (projecting_)
        {
            return;
        }
        cancelInteraction();
        {
            const QScopedValueRollback<bool> guard(projecting_, true);
            projectToolbars();
            projectPanels();
        }
        relayout();
        syncWindows();
        updateGeometry();
    }
    StackWidget *DockHost::stackFor(std::vector<StackWidget *> &pool, const Ids &ids)
    {
        const auto found =
            std::find_if(pool.begin(), pool.end(), [&](StackWidget *stack)
                         { return share_item(stack->ids(), ids); });
        if (found == pool.end())
        {
            return new StackWidget(this, this);
        }
        StackWidget *stack = *found;
        pool.erase(found);
        return stack;
    }
    FloatWindow *DockHost::windowFor(std::vector<FloatWindow *> &pool, const Ids &ids)
    {
        const auto found =
            std::find_if(pool.begin(), pool.end(), [&](FloatWindow *window)
                         { return share_item(window->ids(), ids); });
        if (found == pool.end())
        {
            FloatWindow *window = new FloatWindow(this);
            windows_.emplace_back(window);
            return window;
        }
        FloatWindow *window = *found;
        pool.erase(found);
        return window;
    }
    void DockHost::projectToolbars()
    {
        for (auto &[id, entry] : toolbars_)
        {
            if (!entry.frame)
            {
                continue;
            }
            const bool floating = model_.item(id).mode == Mode::Floating;
            const bool vertical = !floating && is_vertical(model_.area_of(id));
            if (!(floating && model_.shown(id)) && entry.frame->parentWidget() != this)
            {
                entry.frame->setParent(this);
            }
            entry.frame->setOrientation(vertical ? Qt::Vertical : Qt::Horizontal);
            entry.frame->setVisible(model_.shown(id));
        }
    }
    void DockHost::projectPanels()
    {
        std::vector<StackWidget *> stack_pool;
        std::vector<FloatWindow *> window_pool;
        for (const DockedStack &stack : stacks_)
        {
            if (stack.widget)
            {
                stack_pool.push_back(stack.widget);
            }
        }
        for (const QPointer<FloatWindow> &window : windows_)
        {
            if (window)
            {
                window_pool.push_back(window);
                if (StackWidget *stack = dynamic_cast<StackWidget *>(window->content()))
                {
                    stack_pool.push_back(stack);
                }
            }
        }
        stacks_.clear();
        for (std::size_t index = 0; index < AREA_COUNT; ++index)
        {
            const auto &stacks = model_.layout().areas[index].stacks;
            for (std::size_t position = 0; position < stacks.size(); ++position)
            {
                const Ids shown = model_.shown_in_mode(stacks[position].tabs, Mode::Docked);
                if (shown.empty())
                {
                    continue;
                }
                StackWidget *stack = stackFor(stack_pool, shown);
                if (stack->parentWidget() != this)
                {
                    stack->setParent(this);
                }
                stack->setPanels(shown, model_.current_of(shown, stacks[position].current), Mode::Docked);
                stack->show();
                stacks_.push_back({stack, static_cast<Area>(index), static_cast<int>(position)});
            }
        }
        for (const FloatGroup &group : model_.layout().floats)
        {
            const Ids shown = model_.shown_in_mode(group.tabs, Mode::Floating);
            if (shown.empty())
            {
                continue;
            }
            FloatWindow *window = windowFor(window_pool, shown);
            const auto toolbar = toolbars_.find(shown.front());
            if (toolbar != toolbars_.end())
            {
                if (toolbar->second.frame)
                {
                    window->setContent(toolbar->second.frame, shown, false);
                }
                continue;
            }
            StackWidget *stack = stackFor(stack_pool, shown);
            stack->setPanels(shown, model_.current_of(shown, group.current), Mode::Floating);
            window->setContent(stack, shown, true);
        }
        if (!slide_id_.empty() && (!model_.shown(slide_id_) || model_.item(slide_id_).mode != Mode::AutoHidden))
        {
            closeSlide();
        }
        for (auto &[id, entry] : panels_)
        {
            const bool at_edge = model_.item(id).mode == Mode::AutoHidden && model_.shown(id);
            if (entry.content && !(model_.shown(id) && !at_edge) && id != slide_id_)
            {
                entry.content->hide();
                entry.content->setParent(this);
            }
            QPointer<EdgeButton> &button = edge_buttons_[id];
            if (at_edge && !button)
            {
                button = new EdgeButton(this, id);
            }
            if (button)
            {
                button->setVisible(at_edge);
            }
        }
        for (StackWidget *stack : stack_pool)
        {
            stack->hide();
            stack->deleteLater();
        }
        for (FloatWindow *window : window_pool)
        {
            window->hide();
            window->deleteLater();
            windows_.erase(std::remove(windows_.begin(), windows_.end(), window), windows_.end());
        }
    }
    void DockHost::relayout()
    {
        if (projecting_)
        {
            return;
        }
        map_ = {};
        least_extents_ = {};
        least_lengths_ = {};
        map_.host = to_rect(rect());
        QRect room = layoutToolbars(rect());
        room = layoutEdges(room);
        slide_room_ = room;
        room = layoutPanels(room);
        map_.center = to_rect(room);
        for (std::size_t index = 0; index < AREA_COUNT; ++index)
        {
            const AreaLayout &area = model_.layout().areas[index];
            map_.line_counts[index] = static_cast<int>(area.lines.size());
            map_.stack_counts[index] = static_cast<int>(area.stacks.size());
            map_.extents[index] = area.extent;
        }
        if (central_ && testAttribute(Qt::WA_Resized))
        {
            central_->setGeometry(room);
        }
    }
    QRect DockHost::layoutToolbars(QRect room)
    {
        for (const Area area : ORDER)
        {
            const bool vertical = is_vertical(area);
            std::vector<std::vector<Extent>> lines;
            std::vector<std::pair<std::string, ToolBarFrame *>> frames;
            for (const Ids &line : model_.layout().area(area).lines)
            {
                std::vector<Extent> extents;
                for (const std::string &id : model_.shown_in_mode(line, Mode::Docked))
                {
                    if (ToolBarFrame *frame = toolbars_[id].frame)
                    {
                        extents.push_back(frame->extent());
                        frames.emplace_back(id, frame);
                    }
                }
                lines.push_back(extents);
            }
            const std::vector<Placed> placed = arrange_lines(lines, vertical ? room.height() : room.width());
            if (placed.empty())
            {
                continue;
            }
            const int cross = placed.back().cross_pos + placed.back().cross_len;
            const QRect band = take_edge(room, area, cross);
            for (std::size_t index = 0; index < placed.size(); ++index)
            {
                const Placed &place = placed[index];
                const int offset = leading(area) ? place.cross_pos : cross - place.cross_pos - place.cross_len;
                const QRect spot = vertical ? QRect(band.x() + offset, band.y() + place.main_pos, place.cross_len, place.main_len)
                                            : QRect(band.x() + place.main_pos, band.y() + offset, place.main_len, place.cross_len);
                frames[index].second->setGeometry(spot);
                map_.bars.push_back({frames[index].first, area, place.line, to_rect(spot)});
            }
        }
        return room;
    }
    QRect DockHost::layoutEdges(QRect room)
    {
        for (const Area area : ORDER)
        {
            std::vector<EdgeButton *> buttons;
            int thickness = 0;
            for (const auto &[id, button] : edge_buttons_)
            {
                if (button && model_.item(id).mode == Mode::AutoHidden && model_.shown(id) && model_.area_of(id) == area)
                {
                    button->setVertical(is_vertical(area));
                    const QSize hint = button->sizeHint();
                    thickness = std::max(thickness, is_vertical(area) ? hint.width() : hint.height());
                    buttons.push_back(button);
                }
            }
            if (buttons.empty())
            {
                continue;
            }
            const QRect strip = take_edge(room, area, thickness);
            int position = 0;
            for (EdgeButton *button : buttons)
            {
                const QSize hint = button->sizeHint();
                button->setGeometry(
                    is_vertical(area) ? QRect(strip.x(), strip.y() + position, thickness, hint.height())
                                      : QRect(strip.x() + position, strip.y(), hint.width(), thickness));
                position += (is_vertical(area) ? hint.height() : hint.width()) + 2;
            }
        }
        return room;
    }
    void DockHost::placeHandle(std::size_t &used, Area area, int index, const QRect &rect)
    {
        if (used >= handles_.size())
        {
            handles_.emplace_back(new SplitHandle(this));
        }
        SplitHandle *handle = handles_[used++];
        if (handle)
        {
            handle->setTarget(area, index);
            handle->setGeometry(rect);
            handle->show();
        }
    }
    PanelLength DockHost::lengthOf(const DockedStack &stack) const
    {
        const QSize least = stack.widget->minimumSizeHint();
        PanelLength length;
        length.weight = model_.layout().area(stack.area).stacks[stack.index].weight;
        length.minimum = std::max(STACK_MIN_LENGTH, is_vertical(stack.area) ? least.height() : least.width());
        for (const std::string &id : stack.widget->ids())
        {
            length.stretch = std::max(length.stretch, panels_.at(id).rules.stretch);
        }
        return length;
    }
    int DockHost::leastExtent(const DockedStack &stack) const
    {
        const QSize least = stack.widget->minimumSizeHint();
        int extent = std::max(PANEL_MIN_EXTENT, is_vertical(stack.area) ? least.width() : least.height());
        for (const std::string &id : stack.widget->ids())
        {
            extent = is_vertical(stack.area) ? std::max(extent, panels_.at(id).rules.least_width) : extent;
        }
        return extent;
    }
    QSize DockHost::centralLeast() const
    {
        const QSize least(CENTRAL_MIN_WIDTH, CENTRAL_MIN_HEIGHT);
        return central_ ? least.expandedTo(central_->minimumSizeHint()).expandedTo(central_->minimumSize()) : least;
    }
    int DockHost::extentIn(Area area, const QRect &room, int reserved) const
    {
        const bool vertical = is_vertical(area);
        const int least = least_extents_[static_cast<std::size_t>(area)];
        const int space = (vertical ? room.width() : room.height()) - SplitHandle::thickness(this) - reserved;
        const int roomy = space - (vertical ? centralLeast().width() : centralLeast().height());
        const int tight = std::min(least, space - (vertical ? CENTRAL_MIN_WIDTH : CENTRAL_MIN_HEIGHT));
        return std::max(PANEL_MIN_EXTENT, std::min(std::max(model_.layout().area(area).extent, least), std::max(roomy, tight)));
    }
    QRect DockHost::layoutPanels(QRect room)
    {
        const int handle = SplitHandle::thickness(this);
        std::size_t used = 0;
        for (const DockedStack &stack : stacks_)
        {
            if (stack.widget)
            {
                int &least = least_extents_[static_cast<std::size_t>(stack.area)];
                least = std::max(least, leastExtent(stack));
            }
        }
        std::array<int, AREA_COUNT> reserved{};
        for (std::size_t index = 0; index < AREA_COUNT; ++index)
        {
            reserved[index] = least_extents_[index] ? least_extents_[index] + handle : 0;
        }
        for (const Area area : ORDER)
        {
            std::vector<const DockedStack *> stacks;
            std::vector<PanelLength> lengths;
            int &least_length = least_lengths_[static_cast<std::size_t>(area)];
            for (const DockedStack &stack : stacks_)
            {
                if (stack.area == area && stack.widget)
                {
                    stacks.push_back(&stack);
                    lengths.push_back(lengthOf(stack));
                    least_length += lengths.back().minimum + (lengths.size() > 1 ? handle : 0);
                }
            }
            if (stacks.empty())
            {
                continue;
            }
            const bool vertical = is_vertical(area);
            reserved[static_cast<std::size_t>(area)] = 0;
            const int other = vertical ? reserved[static_cast<std::size_t>(Area::Left)] + reserved[static_cast<std::size_t>(Area::Right)]
                                       : reserved[static_cast<std::size_t>(Area::Top)] + reserved[static_cast<std::size_t>(Area::Bottom)];
            const QRect column = take_edge(room, area, extentIn(area, room, other));
            placeHandle(used, area, -1, take_edge(room, area, handle));
            const int length = (vertical ? column.height() : column.width()) - handle * (static_cast<int>(stacks.size()) - 1);
            const std::vector<int> sizes = arrange_panels(lengths, length);
            int position = 0;
            for (std::size_t index = 0; index < stacks.size(); ++index)
            {
                const QRect spot = vertical ? QRect(column.x(), column.y() + position, column.width(), sizes[index])
                                            : QRect(column.x() + position, column.y(), sizes[index], column.height());
                StackWidget *widget = stacks[index]->widget;
                widget->setGeometry(spot);
                StackZone zone;
                zone.tabs = widget->ids();
                zone.area = area;
                zone.stack = stacks[index]->index;
                zone.rect = to_rect(spot);
                zone.title = to_rect(widget->titleArea().translated(spot.topLeft()));
                map_.stacks.push_back(zone);
                position += sizes[index];
                if (index + 1 < stacks.size())
                {
                    placeHandle(
                        used,
                        area,
                        static_cast<int>(index),
                        vertical ? QRect(column.x(), column.y() + position, column.width(), handle)
                                 : QRect(column.x() + position, column.y(), handle, column.height()));
                    position += handle;
                }
            }
        }
        for (std::size_t index = used; index < handles_.size(); ++index)
        {
            if (handles_[index])
            {
                handles_[index]->hide();
            }
        }
        return room;
    }
    void DockHost::syncWindows()
    {
        if (projecting_ || interaction_ == Interaction::Drag || interaction_ == Interaction::Resize)
        {
            return;
        }
        const std::vector<Screen> screens = current_screens();
        for (const FloatGroup &group : model_.layout().floats)
        {
            for (const QPointer<FloatWindow> &window : windows_)
            {
                if (!window || !share_item(window->ids(), group.tabs) || !window->content())
                {
                    continue;
                }
                Rect wanted = group.rect;
                if (const ToolBarFrame *frame = dynamic_cast<ToolBarFrame *>(window->content()))
                {
                    const QSize size = window->outerSize(frame->sizeHint());
                    wanted.w = size.width();
                    wanted.h = size.height();
                }
                window->setGeometry(to_qrect(place_float(wanted, group.screen, screens)));
                window->setVisible(isVisible());
            }
        }
    }
    void DockHost::frameHintChanged()
    {
        relayout();
        syncWindows();
    }
    bool DockHost::event(QEvent *event)
    {
        if (event->type() == QEvent::LayoutRequest)
        {
            relayout();
            updateGeometry();
        }
        return QWidget::event(event);
    }
    void DockHost::resizeEvent(QResizeEvent *)
    {
        closeSlide();
        relayout();
    }
    void DockHost::showEvent(QShowEvent *event)
    {
        if (!event->spontaneous())
        {
            relayout();
            syncWindows();
        }
    }
    void DockHost::hideEvent(QHideEvent *event)
    {
        if (!event->spontaneous())
        {
            cancelInteraction();
            closeSlide();
            syncWindows();
        }
    }
    QSize DockHost::minimumSizeHint() const
    {
        QSize size = centralLeast();
        const int handle = SplitHandle::thickness(this);
        const auto beside = [&](Area area)
        {
            const int least = least_extents_[static_cast<std::size_t>(area)];
            return least ? least + handle : 0;
        };
        const auto along = [&](Area area)
        { return least_lengths_[static_cast<std::size_t>(area)]; };
        size.rwidth() += std::max(beside(Area::Left), beside(Area::Right));
        size.setHeight(std::max({size.height(), along(Area::Left), along(Area::Right)}));
        size.rheight() += std::max(beside(Area::Top), beside(Area::Bottom));
        size.setWidth(std::max({size.width(), along(Area::Top), along(Area::Bottom)}));
        return size + (QSize(map_.host.w, map_.host.h) - slide_room_.size()).expandedTo(QSize(0, 0));
    }
    QSize DockHost::sizeHint() const
    {
        const QSize central = central_ ? central_->sizeHint() : QSize();
        return central.expandedTo(minimumSizeHint());
    }
    void DockHost::openSlide(const std::string &id)
    {
        if (model_.item(id).mode != Mode::AutoHidden || !model_.shown(id) || !isVisible())
        {
            return;
        }
        closeSlide();
        slide_id_ = id;
        if (!slide_window_)
        {
            slide_window_ = new FloatWindow(this);
            slide_window_->setObjectName("dockSlide");
        }
        StackWidget *stack = new StackWidget(this, slide_window_);
        stack->setPanels({id}, id, Mode::AutoHidden);
        slide_window_->setContent(stack, {id}, false);
        const Area area = model_.area_of(id);
        const int limit = is_vertical(area) ? slide_room_.width() : slide_room_.height();
        QRect room = slide_room_;
        QRect spot = take_edge(room, area, std::clamp(std::max(model_.layout().area(area).extent, is_vertical(area) ? panels_.at(id).rules.least_width : 1), 1, std::max(1, limit)));
        spot.moveTopLeft(mapToGlobal(spot.topLeft()));
        slide_window_->setGeometry(spot);
        slide_window_->show();
        slide_window_->raise();
        syncFilter();
    }
    void DockHost::closeSlide()
    {
        if (slide_id_.empty())
        {
            return;
        }
        const std::string id = slide_id_;
        slide_id_.clear();
        QWidget *content = contentOf(id);
        if (slide_window_)
        {
            slide_window_->hide();
            if (QWidget *stack = slide_window_->content())
            {
                if (content && content->parentWidget() == stack)
                {
                    content->hide();
                    content->setParent(this);
                }
                stack->hide();
                stack->deleteLater();
            }
        }
        syncFilter();
    }
    void DockHost::syncFilter()
    {
        const bool wanted = interaction_ != Interaction::None || !slide_id_.empty();
        if (wanted)
        {
            qApp->removeEventFilter(this);
            qApp->installEventFilter(this);
        }
        else if (filtering_)
        {
            qApp->removeEventFilter(this);
        }
        filtering_ = wanted;
    }
    bool DockHost::takesEscape() const
    {
        if (interaction_ != Interaction::None)
        {
            return true;
        }
        const QWidget *focus = QApplication::focusWidget();
        const bool editing = qobject_cast<const QLineEdit *>(focus) || qobject_cast<const QAbstractSpinBox *>(focus);
        return !editing && !QApplication::activeModalWidget() && !QApplication::activePopupWidget();
    }
    bool DockHost::eventFilter(QObject *watched, QEvent *event)
    {
        switch (event->type())
        {
        case QEvent::ShortcutOverride:
            if (static_cast<QKeyEvent *>(event)->key() == Qt::Key_Escape && takesEscape())
            {
                event->accept();
                return true;
            }
            break;
        case QEvent::KeyPress:
            if (static_cast<QKeyEvent *>(event)->key() == Qt::Key_Escape && takesEscape())
            {
                if (interaction_ != Interaction::None)
                {
                    cancelInteraction();
                }
                else
                {
                    closeSlide();
                }
                return true;
            }
            break;
        case QEvent::WindowBlocked:
            cancelInteraction();
            break;
        case QEvent::MouseMove:
            if (interaction_ != Interaction::None &&
                !(static_cast<QMouseEvent *>(event)->buttons() & Qt::LeftButton))
            {
                cancelInteraction();
            }
            break;
        case QEvent::Move:
            if (watched == window())
            {
                closeSlide();
            }
            break;
        case QEvent::MouseButtonPress:
            if (!slide_id_.empty() && watched->isWidgetType() && !QApplication::activeModalWidget())
            {
                const QWidget *widget = static_cast<QWidget *>(watched);
                const bool on_button = edge_buttons_[slide_id_] == widget;
                while (widget && widget != slide_window_)
                {
                    widget = widget->parentWidget();
                }
                if (!widget && !on_button)
                {
                    closeSlide();
                }
            }
            break;
        default:
            break;
        }
        return QWidget::eventFilter(watched, event);
    }
    void DockHost::armDrag(QWidget *source, const Ids &ids, const QPoint &global, int distance)
    {
        cancelInteraction();
        for (const std::string &id : ids)
        {
            if (model_.item(id).mode == Mode::AutoHidden)
            {
                return;
            }
        }
        interaction_ = Interaction::Armed;
        drag_source_ = source;
        drag_ids_ = ids;
        press_ = global;
        drag_distance_ = distance;
        syncFilter();
    }
    QSize DockHost::floatSize(const Ids &ids) const
    {
        const auto toolbar = toolbars_.find(ids.front());
        if (toolbar == toolbars_.end())
        {
            const QWidget *content = contentOf(ids.front());
            const QSize size = content && content->parentWidget() ? content->parentWidget()->size() : QSize();
            return size.expandedTo(QSize(FLOAT_MIN_WIDTH, FLOAT_MIN_HEIGHT));
        }
        return toolbar->second.frame ? toolbar->second.frame->size() : QSize(1, 1);
    }
    void DockHost::startDrag(const QPoint &global)
    {
        interaction_ = Interaction::Drag;
        const Ids group = model_.float_group_of(drag_ids_.front());
        moved_window_ = nullptr;
        for (const QPointer<FloatWindow> &window : windows_)
        {
            const bool whole = model_.shown_in_mode(group, Mode::Floating).size() == drag_ids_.size();
            if (window && !group.empty() && whole && share_item(window->ids(), drag_ids_))
            {
                moved_window_ = window;
            }
        }
        if (moved_window_)
        {
            start_rect_ = moved_window_->geometry();
            drag_offset_ = press_ - start_rect_.topLeft();
            drag_size_ = start_rect_.size();
        }
        else
        {
            const auto toolbar = toolbars_.find(drag_ids_.front());
            QWidget *content = contentOf(drag_ids_.front());
            QWidget *picture = toolbar != toolbars_.end() ? static_cast<QWidget *>(toolbar->second.frame.data())
                                                          : (content ? content->parentWidget() : nullptr);
            drag_size_ = floatSize(drag_ids_);
            drag_offset_ = QPoint(8, 8);
            if (picture)
            {
                const QPoint inside = press_ - picture->mapToGlobal(QPoint());
                drag_offset_ = QPoint(
                    std::clamp(inside.x(), 0, std::max(0, drag_size_.width() - 1)),
                    std::clamp(inside.y(), 0, std::max(0, drag_size_.height() - 1)));
                ghost_ = new DragGhost(this, picture->grab());
                ghost_->move(global - drag_offset_);
                ghost_->show();
            }
        }
        if (!cursor_set_)
        {
            QGuiApplication::setOverrideCursor(Qt::ClosedHandCursor);
            cursor_set_ = true;
        }
    }
    void DockHost::dragMove(const QPoint &global, Qt::MouseButtons buttons)
    {
        if (interaction_ != Interaction::Armed && interaction_ != Interaction::Drag)
        {
            return;
        }
        if (!(buttons & Qt::LeftButton) || !drag_source_)
        {
            cancelInteraction();
            return;
        }
        if (interaction_ == Interaction::Armed)
        {
            if ((global - press_).manhattanLength() < drag_distance_)
            {
                return;
            }
            startDrag(global);
        }
        if (moved_window_)
        {
            moved_window_->move(global - drag_offset_);
        }
        if (ghost_)
        {
            ghost_->move(global - drag_offset_);
        }
        target_ = hitTest(global);
        const bool show = target_.kind != DropKind::Float && target_.kind != DropKind::Stay;
        if (show)
        {
            if (!indicator_)
            {
                indicator_ = new DropIndicator(this);
            }
            QRect spot = to_qrect(target_.indicator);
            spot.moveTopLeft(mapToGlobal(spot.topLeft()));
            indicator_->setGeometry(spot);
        }
        if (indicator_ && indicator_->isVisible() != show)
        {
            indicator_->setVisible(show);
        }
    }
    DropTarget DockHost::hitTest(const QPoint &global) const
    {
        const QPoint local = mapFromGlobal(global);
        if (model_.item(drag_ids_.front()).kind == Kind::Toolbar)
        {
            return toolbar_target(map_, drag_ids_.front(), local.x(), local.y());
        }
        DropMap map = map_;
        for (const QPointer<FloatWindow> &window : windows_)
        {
            const StackWidget *stack = window ? dynamic_cast<StackWidget *>(window->content()) : nullptr;
            if (!stack || window == moved_window_)
            {
                continue;
            }
            StackZone zone;
            zone.tabs = stack->ids();
            zone.floating = true;
            zone.rect = to_rect(QRect(mapFromGlobal(window->pos()), window->size()));
            zone.title = to_rect(QRect(mapFromGlobal(window->pos()), QSize(window->width(), stack->y() + stack->titleArea().height())));
            map.stacks.insert(map.stacks.begin(), zone);
        }
        return panel_target(map, drag_ids_, local.x(), local.y());
    }
    void DockHost::dragRelease(const QPoint &global)
    {
        if (interaction_ == Interaction::Drag && drag_source_)
        {
            target_ = hitTest(global);
            applyDrop(global);
            return;
        }
        if (interaction_ == Interaction::Armed)
        {
            endInteraction();
        }
    }
    void DockHost::applyDrop(const QPoint &global)
    {
        const Ids ids = drag_ids_;
        const DropTarget target = target_;
        const QRect rect(global - drag_offset_, drag_size_);
        endInteraction();
        switch (target.kind)
        {
        case DropKind::Stay:
            syncWindows();
            return;
        case DropKind::Float:
            floatItems(ids, rect);
            return;
        case DropKind::Line:
            model_.dock_toolbar(ids.front(), target.area, target.index, target.target, false);
            break;
        case DropKind::NewLine:
            model_.dock_toolbar(ids.front(), target.area, target.index, "", true);
            break;
        case DropKind::NewStack:
            model_.dock_panels(ids, target.area, target.index);
            break;
        case DropKind::Tab:
            model_.tab_panels(ids, target.target);
            break;
        }
        changed();
    }
    void DockHost::endInteraction()
    {
        interaction_ = Interaction::None;
        drag_source_ = nullptr;
        moved_window_ = nullptr;
        if (indicator_)
        {
            indicator_->hide();
        }
        if (ghost_)
        {
            ghost_->hide();
            ghost_->deleteLater();
            ghost_ = nullptr;
        }
        if (cursor_set_)
        {
            QGuiApplication::restoreOverrideCursor();
            cursor_set_ = false;
        }
        syncFilter();
    }
    void DockHost::cancelInteraction()
    {
        const Interaction interaction = interaction_;
        if (interaction == Interaction::None)
        {
            return;
        }
        const QPointer<FloatWindow> window = moved_window_;
        endInteraction();
        if (interaction == Interaction::Split)
        {
            if (split_index_ < 0)
            {
                model_.set_extent(split_area_, split_extent_);
            }
            else
            {
                model_.set_weights(split_area_, split_weights_);
            }
            relayout();
        }
        else if (window)
        {
            window->setGeometry(start_rect_);
        }
    }
    void DockHost::startSplit(Area area, int index, const QPoint &global)
    {
        cancelInteraction();
        interaction_ = Interaction::Split;
        split_area_ = area;
        split_index_ = index;
        press_ = global;
        split_extent_ = model_.layout().area(area).extent;
        split_weights_.clear();
        split_sizes_.clear();
        split_least_.clear();
        split_stretch_.clear();
        for (const Stack &stack : model_.layout().area(area).stacks)
        {
            split_weights_.push_back(stack.weight);
        }
        for (const DockedStack &stack : stacks_)
        {
            if (stack.area == area && stack.widget)
            {
                split_sizes_.push_back(is_vertical(area) ? stack.widget->height() : stack.widget->width());
                const PanelLength length = lengthOf(stack);
                split_least_.push_back(length.minimum);
                split_stretch_.push_back(length.stretch);
                if (index < 0)
                {
                    start_rect_ = stack.widget->geometry();
                }
            }
        }
        syncFilter();
    }
    void DockHost::splitMove(const QPoint &global, Qt::MouseButtons buttons)
    {
        if (interaction_ != Interaction::Split)
        {
            return;
        }
        if (!(buttons & Qt::LeftButton))
        {
            cancelInteraction();
            return;
        }
        const QPoint moved = global - press_;
        const bool vertical = is_vertical(split_area_);
        if (split_index_ < 0)
        {
            const int distance = (vertical ? moved.x() : moved.y()) * (leading(split_area_) ? 1 : -1);
            const int start = vertical ? start_rect_.width() : start_rect_.height();
            const int most = start + (vertical ? map_.center.w - centralLeast().width() : map_.center.h - centralLeast().height()) +
                             (model_.layout().area(split_area_).extent - start);
            const int least = std::min(start, std::max(PANEL_MIN_EXTENT, least_extents_[static_cast<std::size_t>(split_area_)]));
            model_.set_extent(split_area_, std::clamp(start + distance, least, std::max(least, most)));
        }
        else
        {
            const int distance = vertical ? moved.y() : moved.x();
            const int before = split_sizes_[split_index_];
            const int after = split_sizes_[split_index_ + 1];
            const int least_before = std::min(split_least_[split_index_], before);
            const int least_after = std::min(split_least_[split_index_ + 1], after);
            const int next = std::clamp(before + distance, least_before, before + after - least_after);
            std::vector<int> weights = split_weights_;
            const int most = *std::max_element(split_stretch_.begin(), split_stretch_.end());
            const bool single = std::count(split_stretch_.begin(), split_stretch_.end(), most) == 1;
            std::size_t shown = 0;
            for (const DockedStack &stack : stacks_)
            {
                if (stack.area == split_area_ && stack.widget)
                {
                    const int position = static_cast<int>(shown);
                    if (!single || split_stretch_[shown] != most)
                    {
                        weights[stack.index] = position == split_index_       ? next
                                               : position == split_index_ + 1 ? before + after - next
                                                                              : split_sizes_[shown];
                    }
                    ++shown;
                }
            }
            model_.set_weights(split_area_, weights);
        }
        relayout();
    }
    void DockHost::splitRelease()
    {
        if (interaction_ == Interaction::Split)
        {
            endInteraction();
            Q_EMIT layoutChanged();
        }
    }
    void DockHost::startResize(FloatWindow *window, Qt::Edges edges, const QPoint &global)
    {
        cancelInteraction();
        interaction_ = Interaction::Resize;
        moved_window_ = window;
        resize_edges_ = edges;
        press_ = global;
        start_rect_ = window->geometry();
        syncFilter();
    }
    void DockHost::resizeMove(const QPoint &global, Qt::MouseButtons buttons)
    {
        if (interaction_ != Interaction::Resize || !moved_window_)
        {
            return;
        }
        if (!(buttons & Qt::LeftButton))
        {
            cancelInteraction();
            return;
        }
        const QPoint moved = global - press_;
        const QSize least = moved_window_->minimumSizeHint();
        QRect next = start_rect_;
        if (resize_edges_ & Qt::LeftEdge)
        {
            next.setLeft(std::min(start_rect_.left() + moved.x(), start_rect_.right() + 1 - least.width()));
        }
        if (resize_edges_ & Qt::RightEdge)
        {
            next.setWidth(std::max(start_rect_.width() + moved.x(), least.width()));
        }
        if (resize_edges_ & Qt::TopEdge)
        {
            next.setTop(std::min(start_rect_.top() + moved.y(), start_rect_.bottom() + 1 - least.height()));
        }
        if (resize_edges_ & Qt::BottomEdge)
        {
            next.setHeight(std::max(start_rect_.height() + moved.y(), least.height()));
        }
        moved_window_->setGeometry(next);
    }
    void DockHost::resizeRelease()
    {
        if (interaction_ == Interaction::Resize && moved_window_)
        {
            const Ids ids = model_.float_group_of(moved_window_->ids().front());
            const QRect rect = moved_window_->geometry();
            endInteraction();
            floatItems(ids, rect);
        }
    }
    void DockHost::requestItemMenu(const QPoint &global)
    {
        Q_EMIT itemMenuRequested(global);
    }
}
