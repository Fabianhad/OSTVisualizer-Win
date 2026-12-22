#include "dock/dock_widgets.hpp"
#include <QtGui/QCloseEvent>
#include <QtGui/QContextMenuEvent>
#include <QtGui/QCursor>
#include <QtGui/QEnterEvent>
#include <QtGui/QMouseEvent>
#include <QtGui/QPainter>
#include <QtGui/QPixmap>
#include <QtWidgets/QApplication>
#include <QtWidgets/QStyle>
#include <QtWidgets/QStyleOption>
#include <algorithm>
#ifdef _WIN32
#include <windows.h>
#endif
namespace ost_dock
{
    namespace
    {
        constexpr int RESIZE_BORDER = 5;
        constexpr int TITLE_PADDING = 4;
        constexpr int TAB_DRAG_FACTOR = 2;
        constexpr double INDICATOR_OPACITY = 0.45;
        constexpr double GHOST_OPACITY = 0.75;
        QString text_of(const std::string &id)
        {
            return QString::fromStdString(id);
        }
        void make_overlay(QWidget *widget, double opacity)
        {
            widget->setAttribute(Qt::WA_TransparentForMouseEvents);
            widget->setAttribute(Qt::WA_ShowWithoutActivating);
            widget->setFocusPolicy(Qt::NoFocus);
            widget->setWindowOpacity(opacity);
        }
        constexpr Qt::WindowFlags OVERLAY_FLAGS =
            Qt::ToolTip | Qt::FramelessWindowHint | Qt::WindowTransparentForInput | Qt::NoDropShadowWindowHint;
    }
    Qt::Edges resize_edges(const QSize &window, const QPoint &position)
    {
        Qt::Edges edges;
        if (QRect(QPoint(), window).contains(position))
        {
            edges.setFlag(Qt::LeftEdge, position.x() < RESIZE_BORDER);
            edges.setFlag(Qt::RightEdge, position.x() >= window.width() - RESIZE_BORDER);
            edges.setFlag(Qt::TopEdge, position.y() < RESIZE_BORDER);
            edges.setFlag(Qt::BottomEdge, position.y() >= window.height() - RESIZE_BORDER);
        }
        return edges;
    }
    Qt::CursorShape float_cursor(Qt::Edges edges)
    {
        const bool horizontal = edges & (Qt::LeftEdge | Qt::RightEdge);
        const bool vertical = edges & (Qt::TopEdge | Qt::BottomEdge);
        const bool falling = edges == (Qt::LeftEdge | Qt::TopEdge) || edges == (Qt::RightEdge | Qt::BottomEdge);
        return horizontal && vertical ? (falling ? Qt::SizeFDiagCursor : Qt::SizeBDiagCursor)
               : horizontal           ? Qt::SizeHorCursor
               : vertical             ? Qt::SizeVerCursor
                                      : Qt::ArrowCursor;
    }
    ToolGrip::ToolGrip(DockHost *host, const std::string &id, QWidget *parent) : QWidget(parent), host_(host), id_(id)
    {
        setObjectName("dockGrip:" + text_of(id));
        setCursor(Qt::SizeAllCursor);
    }
    void ToolGrip::setHorizontal(bool horizontal)
    {
        horizontal_ = horizontal;
        update();
    }
    void ToolGrip::paintEvent(QPaintEvent *)
    {
        QPainter painter(this);
        QStyleOption option;
        option.initFrom(this);
        option.state.setFlag(QStyle::State_Horizontal, horizontal_);
        style()->drawPrimitive(QStyle::PE_IndicatorToolBarHandle, &option, &painter, this);
    }
    void ToolGrip::mousePressEvent(QMouseEvent *event)
    {
        if (event->button() == Qt::LeftButton)
        {
            host_->armDrag(this, {id_}, event->globalPosition().toPoint(), QApplication::startDragDistance());
        }
    }
    void ToolGrip::mouseMoveEvent(QMouseEvent *event)
    {
        host_->dragMove(event->globalPosition().toPoint(), event->buttons());
    }
    void ToolGrip::mouseReleaseEvent(QMouseEvent *event)
    {
        if (event->button() == Qt::LeftButton)
        {
            host_->dragRelease(event->globalPosition().toPoint());
        }
    }
    void ToolGrip::mouseDoubleClickEvent(QMouseEvent *event)
    {
        if (event->button() == Qt::LeftButton && host_->model().item(id_).mode == Mode::Floating)
        {
            host_->redock({id_});
        }
    }
    void ToolGrip::contextMenuEvent(QContextMenuEvent *event)
    {
        host_->requestItemMenu(event->globalPos());
    }
    ToolBarFrame::ToolBarFrame(DockHost *host, const std::string &id, const QString &title, QToolBar *toolbar)
        : QWidget(host), host_(host), toolbar_(toolbar), grip_(new ToolGrip(host, id, this))
    {
        setObjectName("dockToolbar:" + text_of(id));
        setAccessibleName(title);
        grip_->setToolTip(title);
        grip_->setAccessibleName(title);
        toolbar->setParent(this);
        toolbar->show();
        orientation_ = toolbar->orientation();
        grip_->setHorizontal(orientation_ == Qt::Horizontal);
    }
    int ToolBarFrame::gripExtent() const
    {
        return std::max(8, style()->pixelMetric(QStyle::PM_ToolBarHandleExtent, nullptr, this));
    }
    void ToolBarFrame::setOrientation(Qt::Orientation orientation)
    {
        orientation_ = orientation;
        if (toolbar_ && toolbar_->orientation() != orientation)
        {
            toolbar_->setOrientation(orientation);
        }
        grip_->setHorizontal(orientation == Qt::Horizontal);
        place();
    }
    QSize ToolBarFrame::hintFor(Qt::Orientation orientation) const
    {
        const QSize inner = toolbar_ ? toolbar_->sizeHint() : QSize();
        return orientation == Qt::Horizontal ? QSize(inner.width() + gripExtent(), inner.height())
                                             : QSize(inner.width(), inner.height() + gripExtent());
    }
    QSize ToolBarFrame::sizeHint() const
    {
        return hintFor(orientation_);
    }
    Extent ToolBarFrame::extent() const
    {
        const QSize hint = sizeHint();
        const QSize least = toolbar_ ? toolbar_->minimumSizeHint() : QSize();
        const bool horizontal = orientation_ == Qt::Horizontal;
        return {
            horizontal ? hint.width() : hint.height(),
            horizontal ? hint.height() : hint.width(),
            gripExtent() + (horizontal ? least.width() : least.height())};
    }
    void ToolBarFrame::place()
    {
        const int grip = gripExtent();
        const bool horizontal = orientation_ == Qt::Horizontal;
        grip_->setGeometry(horizontal ? QRect(0, 0, grip, height()) : QRect(0, 0, width(), grip));
        if (toolbar_)
        {
            toolbar_->setGeometry(horizontal ? rect().adjusted(grip, 0, 0, 0) : rect().adjusted(0, grip, 0, 0));
        }
    }
    bool ToolBarFrame::event(QEvent *event)
    {
        if (event->type() == QEvent::LayoutRequest || event->type() == QEvent::StyleChange)
        {
            host_->frameHintChanged();
        }
        return QWidget::event(event);
    }
    void ToolBarFrame::resizeEvent(QResizeEvent *)
    {
        place();
    }
    GlyphButton::GlyphButton(QWidget *parent) : QAbstractButton(parent)
    {
        setFocusPolicy(Qt::TabFocus);
        setCursor(Qt::ArrowCursor);
    }
    void GlyphButton::setGlyph(Glyph glyph, const QString &text)
    {
        glyph_ = glyph;
        setToolTip(text);
        setAccessibleName(text);
        update();
    }
    QSize GlyphButton::sizeHint() const
    {
        const int side = std::max(16, fontMetrics().height());
        return {side, side};
    }
    void GlyphButton::enterEvent(QEnterEvent *)
    {
        update();
    }
    void GlyphButton::leaveEvent(QEvent *)
    {
        update();
    }
    void GlyphButton::paintEvent(QPaintEvent *)
    {
        QPainter painter(this);
        painter.setRenderHint(QPainter::Antialiasing);
        if (underMouse() || isDown())
        {
            painter.fillRect(rect(), palette().color(isDown() ? QPalette::Mid : QPalette::Midlight));
        }
        const double side = std::min(width(), height());
        painter.translate((width() - side) / 2, (height() - side) / 2);
        painter.scale(side / 16, side / 16);
        painter.setPen(QPen(palette().color(QPalette::ButtonText), 1.3));
        switch (glyph_)
        {
        case Glyph::Close:
            painter.drawLine(QPointF(4.5, 4.5), QPointF(11.5, 11.5));
            painter.drawLine(QPointF(11.5, 4.5), QPointF(4.5, 11.5));
            break;
        case Glyph::Detach:
            painter.drawRect(QRectF(3.5, 6.5, 6, 6));
            painter.drawPolyline(QPolygonF({QPointF(6.5, 6.5), QPointF(6.5, 3.5), QPointF(12.5, 3.5), QPointF(12.5, 9.5), QPointF(9.5, 9.5)}));
            break;
        case Glyph::Attach:
            painter.drawRect(QRectF(3.5, 3.5, 9, 9));
            painter.drawLine(QPointF(6.5, 3.5), QPointF(6.5, 12.5));
            break;
        case Glyph::Hide:
        case Glyph::Pin:
            if (glyph_ == Glyph::Pin)
            {
                painter.translate(0, 16);
                painter.rotate(-90);
            }
            painter.drawRect(QRectF(6, 3.5, 4, 5));
            painter.drawLine(QPointF(4, 8.5), QPointF(12, 8.5));
            painter.drawLine(QPointF(8, 8.5), QPointF(8, 13));
            break;
        }
        if (hasFocus())
        {
            painter.resetTransform();
            QStyleOptionFocusRect option;
            option.initFrom(this);
            style()->drawPrimitive(QStyle::PE_FrameFocusRect, &option, &painter, this);
        }
    }
    TitleBar::TitleBar(DockHost *host, StackWidget *stack)
        : QWidget(stack), host_(host), stack_(stack), hide_(new GlyphButton(this)), detach_(new GlyphButton(this)),
          close_(new GlyphButton(this))
    {
        connect(hide_, &QAbstractButton::clicked, this, [this]()
                { host_->setAutoHidden(stack_->current(), stack_->mode() != Mode::AutoHidden); });
        connect(detach_, &QAbstractButton::clicked, this, [this]()
                {
            const Ids ids = stack_->ids();
            if (stack_->mode() == Mode::Floating)
            {
                host_->redock(ids);
            }
            else
            {
                host_->floatItems(ids, QRect(mapToGlobal(QPoint(24, 24)), stack_->size()));
            } });
        connect(close_, &QAbstractButton::clicked, this, [this]()
                { host_->setItemVisible(stack_->current(), false); });
    }
    void TitleBar::refresh()
    {
        const QString id = text_of(stack_->current());
        const DockTexts &texts = host_->texts();
        setObjectName("dockTitle:" + id);
        setAccessibleName(host_->titleOf(stack_->current()));
        hide_->setObjectName("dockHide:" + id);
        detach_->setObjectName("dockDetach:" + id);
        close_->setObjectName("dockClose:" + id);
        const bool hidden = stack_->mode() == Mode::AutoHidden;
        const bool floating = stack_->mode() == Mode::Floating;
        hide_->setGlyph(hidden ? GlyphButton::Glyph::Pin : GlyphButton::Glyph::Hide, hidden ? texts.pin : texts.hide);
        detach_->setGlyph(
            floating ? GlyphButton::Glyph::Attach : GlyphButton::Glyph::Detach, floating ? texts.attach : texts.detach);
        close_->setGlyph(GlyphButton::Glyph::Close, texts.close);
        update();
    }
    QSize TitleBar::sizeHint() const
    {
        const QSize button = close_->sizeHint();
        return {3 * button.width() + 8 * TITLE_PADDING, button.height() + TITLE_PADDING};
    }
    void TitleBar::paintEvent(QPaintEvent *)
    {
        QPainter painter(this);
        painter.fillRect(rect(), palette().color(QPalette::Button));
    }
    void TitleBar::resizeEvent(QResizeEvent *)
    {
        int right = width() - TITLE_PADDING / 2;
        for (GlyphButton *button : {close_, detach_, hide_})
        {
            const QSize size = button->sizeHint();
            right -= size.width();
            button->setGeometry(QRect(QPoint(right, (height() - size.height()) / 2), size));
        }
    }
    void TitleBar::mousePressEvent(QMouseEvent *event)
    {
        if (event->button() == Qt::LeftButton)
        {
            host_->armDrag(this, stack_->ids(), event->globalPosition().toPoint(), QApplication::startDragDistance());
        }
    }
    void TitleBar::mouseMoveEvent(QMouseEvent *event)
    {
        host_->dragMove(event->globalPosition().toPoint(), event->buttons());
    }
    void TitleBar::mouseReleaseEvent(QMouseEvent *event)
    {
        if (event->button() == Qt::LeftButton)
        {
            host_->dragRelease(event->globalPosition().toPoint());
        }
    }
    void TitleBar::mouseDoubleClickEvent(QMouseEvent *event)
    {
        if (event->button() == Qt::LeftButton)
        {
            detach_->click();
        }
    }
    void TitleBar::contextMenuEvent(QContextMenuEvent *event)
    {
        host_->requestItemMenu(event->globalPos());
    }
    PanelTabs::PanelTabs(DockHost *host, StackWidget *stack) : QTabBar(stack), host_(host), stack_(stack)
    {
        setDrawBase(false);
        setExpanding(false);
        setElideMode(Qt::ElideRight);
        setUsesScrollButtons(true);
    }
    void PanelTabs::mousePressEvent(QMouseEvent *event)
    {
        QTabBar::mousePressEvent(event);
        const int index = tabAt(event->position().toPoint());
        if (event->button() == Qt::LeftButton && index >= 0)
        {
            host_->armDrag(
                this,
                {tabData(index).toString().toStdString()},
                event->globalPosition().toPoint(),
                QApplication::startDragDistance() * TAB_DRAG_FACTOR);
        }
    }
    void PanelTabs::mouseMoveEvent(QMouseEvent *event)
    {
        host_->dragMove(event->globalPosition().toPoint(), event->buttons());
    }
    void PanelTabs::mouseReleaseEvent(QMouseEvent *event)
    {
        QTabBar::mouseReleaseEvent(event);
        if (event->button() == Qt::LeftButton)
        {
            host_->dragRelease(event->globalPosition().toPoint());
        }
    }
    StackWidget::StackWidget(DockHost *host, QWidget *parent) : QWidget(parent), host_(host)
    {
        title_ = new TitleBar(host, this);
        tabs_ = new PanelTabs(host, this);
        connect(tabs_, &QTabBar::currentChanged, this, [this](int index)
                {
            if (!updating_ && index >= 0)
            {
                current_ = tabs_->tabData(index).toString().toStdString();
                showCurrent();
                host_->setCurrentPanel(current_);
            } });
    }
    void StackWidget::setPanels(const Ids &ids, const std::string &current, Mode mode)
    {
        updating_ = true;
        ids_ = ids;
        current_ = current;
        mode_ = mode;
        if (mode == Mode::Floating)
        {
            setCursor(Qt::ArrowCursor);
        }
        else
        {
            unsetCursor();
        }
        while (tabs_->count() > static_cast<int>(ids.size()))
        {
            tabs_->removeTab(tabs_->count() - 1);
        }
        for (int index = 0; index < static_cast<int>(ids.size()); ++index)
        {
            const std::string &id = ids[index];
            const QString title = host_->titleOf(id);
            if (index >= tabs_->count())
            {
                tabs_->addTab(title);
            }
            tabs_->setTabText(index, title);
            tabs_->setTabData(index, text_of(id));
            if (id == current)
            {
                tabs_->setCurrentIndex(index);
            }
            QWidget *content = host_->contentOf(id);
            if (content && content->parentWidget() != this)
            {
                content->setParent(this);
            }
        }
        tabs_->setObjectName("dockTabs:" + text_of(ids.front()));
        tabs_->setVisible(ids.size() > 1);
        updating_ = false;
        showCurrent();
    }
    void StackWidget::showCurrent()
    {
        for (const std::string &id : ids_)
        {
            QWidget *content = host_->contentOf(id);
            if (content && content->parentWidget() == this)
            {
                content->setVisible(id == current_);
            }
        }
        title_->refresh();
        place();
    }
    const Ids &StackWidget::ids() const
    {
        return ids_;
    }
    const std::string &StackWidget::current() const
    {
        return current_;
    }
    Mode StackWidget::mode() const
    {
        return mode_;
    }
    QRect StackWidget::titleArea() const
    {
        const int tabs = ids_.size() > 1 ? tabs_->sizeHint().height() : 0;
        return {0, 0, width(), title_->sizeHint().height() + tabs};
    }
    QSize StackWidget::minimumSizeHint() const
    {
        QSize inner;
        for (const std::string &id : ids_)
        {
            if (const QWidget *content = host_->contentOf(id))
            {
                inner = inner.expandedTo(content->minimumSizeHint()).expandedTo(content->minimumSize());
            }
        }
        return {
            std::max(title_->sizeHint().width(), inner.width()),
            titleArea().height() + std::max(24, inner.height())};
    }
    void StackWidget::place()
    {
        const int title = title_->sizeHint().height();
        const int top = titleArea().height();
        title_->setGeometry(0, 0, width(), title);
        tabs_->setGeometry(0, title, width(), top - title);
        for (const std::string &id : ids_)
        {
            QWidget *content = host_->contentOf(id);
            if (content && content->parentWidget() == this)
            {
                content->setGeometry(0, top, width(), std::max(0, height() - top));
            }
        }
    }
    void StackWidget::resizeEvent(QResizeEvent *)
    {
        place();
    }
    FloatWindow::FloatWindow(DockHost *host) : QFrame(host, Qt::Tool | Qt::FramelessWindowHint), host_(host)
    {
        setObjectName("dockFloat");
        setAttribute(Qt::WA_ShowWithoutActivating);
        setFrameShape(QFrame::StyledPanel);
        setMouseTracking(true);
    }
    int FloatWindow::border() const
    {
        return resizable_ ? RESIZE_BORDER : std::max(1, frameWidth());
    }
    void FloatWindow::setContent(QWidget *content, const Ids &ids, bool resizable)
    {
        content_ = content;
        ids_ = ids;
        resizable_ = resizable;
        if (content->parentWidget() != this)
        {
            content->setParent(this);
        }
        content->setGeometry(rect().adjusted(border(), border(), -border(), -border()));
        content->show();
        setWindowTitle(host_->titleOf(ids.front()));
    }
    QWidget *FloatWindow::content() const
    {
        return content_ && content_->parentWidget() == this ? content_.data() : nullptr;
    }
    const Ids &FloatWindow::ids() const
    {
        return ids_;
    }
    QSize FloatWindow::outerSize(const QSize &inner) const
    {
        return inner + QSize(2 * border(), 2 * border());
    }
    QSize FloatWindow::minimumSizeHint() const
    {
        return content() ? outerSize(content()->minimumSizeHint()) : QSize(1, 1);
    }
    void FloatWindow::closeEvent(QCloseEvent *event)
    {
        event->ignore();
        const Ids ids = ids_;
        if (!resizable_)
        {
            host_->redock(ids);
            return;
        }
        for (const std::string &id : ids)
        {
            host_->setItemVisible(id, false);
        }
    }
    void FloatWindow::resizeEvent(QResizeEvent *event)
    {
        QFrame::resizeEvent(event);
        if (content())
        {
            content()->setGeometry(rect().adjusted(border(), border(), -border(), -border()));
        }
    }
    Qt::Edges FloatWindow::edgesAt(const QPoint &position) const
    {
        return resizable_ ? resize_edges(size(), position) : Qt::Edges();
    }
    void FloatWindow::updateCursor(const QPoint &global)
    {
        setCursor(float_cursor(edgesAt(mapFromGlobal(global))));
    }
    void FloatWindow::mousePressEvent(QMouseEvent *event)
    {
        const Qt::Edges edges = edgesAt(event->position().toPoint());
        if (event->button() == Qt::LeftButton && edges)
        {
            host_->startResize(this, edges, event->globalPosition().toPoint());
        }
    }
    void FloatWindow::mouseMoveEvent(QMouseEvent *event)
    {
        if (event->buttons() == Qt::NoButton)
        {
            updateCursor(event->globalPosition().toPoint());
        }
        host_->resizeMove(event->globalPosition().toPoint(), event->buttons());
    }
    void FloatWindow::mouseReleaseEvent(QMouseEvent *event)
    {
        if (event->button() == Qt::LeftButton)
        {
            host_->resizeRelease();
            updateCursor(event->globalPosition().toPoint());
        }
    }
    void FloatWindow::enterEvent(QEnterEvent *event)
    {
        updateCursor(event->globalPosition().toPoint());
    }
    void FloatWindow::leaveEvent(QEvent *)
    {
        unsetCursor();
    }
    bool FloatWindow::nativeEvent(const QByteArray &type, void *message, qintptr *result)
    {
#ifdef _WIN32
        const MSG *native = static_cast<const MSG *>(message);
        if (!resizable_ && native->message == WM_MOUSEACTIVATE)
        {
            const QWidget *child = childAt(mapFromGlobal(QCursor::pos()));
            if (!child || !(child->focusPolicy() & Qt::ClickFocus))
            {
                *result = MA_NOACTIVATE;
                return true;
            }
        }
#endif
        return QFrame::nativeEvent(type, message, result);
    }
    SplitHandle::SplitHandle(DockHost *host) : QWidget(host), host_(host)
    {
        setObjectName("dockSplitter");
    }
    int SplitHandle::thickness(const QWidget *widget)
    {
        return std::max(4, widget->style()->pixelMetric(QStyle::PM_SplitterWidth, nullptr, widget));
    }
    bool SplitHandle::horizontalLine() const
    {
        return is_vertical(area_) == (index_ >= 0);
    }
    void SplitHandle::setTarget(Area area, int index)
    {
        area_ = area;
        index_ = index;
        setCursor(horizontalLine() ? Qt::SplitVCursor : Qt::SplitHCursor);
        update();
    }
    void SplitHandle::paintEvent(QPaintEvent *)
    {
        QPainter painter(this);
        QStyleOption option;
        option.initFrom(this);
        option.state.setFlag(QStyle::State_Horizontal, !horizontalLine());
        style()->drawControl(QStyle::CE_Splitter, &option, &painter, this);
    }
    void SplitHandle::mousePressEvent(QMouseEvent *event)
    {
        if (event->button() == Qt::LeftButton)
        {
            host_->startSplit(area_, index_, event->globalPosition().toPoint());
        }
    }
    void SplitHandle::mouseMoveEvent(QMouseEvent *event)
    {
        host_->splitMove(event->globalPosition().toPoint(), event->buttons());
    }
    void SplitHandle::mouseReleaseEvent(QMouseEvent *event)
    {
        if (event->button() == Qt::LeftButton)
        {
            host_->splitRelease();
        }
    }
    EdgeButton::EdgeButton(DockHost *host, const std::string &id) : QAbstractButton(host), host_(host)
    {
        setObjectName("dockEdge:" + text_of(id));
        setFocusPolicy(Qt::TabFocus);
        setText(host->titleOf(id));
        connect(this, &QAbstractButton::clicked, this, [this, id]()
                {
            if (host_->openSlideId() == id)
            {
                host_->closeSlide();
            }
            else
            {
                host_->openSlide(id);
            } });
    }
    void EdgeButton::setVertical(bool vertical)
    {
        vertical_ = vertical;
        update();
    }
    QSize EdgeButton::sizeHint() const
    {
        const QSize size(fontMetrics().horizontalAdvance(text()) + 4 * TITLE_PADDING, fontMetrics().height() + TITLE_PADDING);
        return vertical_ ? size.transposed() : size;
    }
    void EdgeButton::paintEvent(QPaintEvent *)
    {
        QPainter painter(this);
        painter.fillRect(rect(), palette().color(underMouse() || isDown() ? QPalette::Midlight : QPalette::Button));
        painter.setPen(palette().color(QPalette::ButtonText));
        QRect room = rect();
        if (vertical_)
        {
            painter.translate(width(), 0);
            painter.rotate(90);
            room = QRect(0, 0, height(), width());
        }
        painter.drawText(room, Qt::AlignCenter, fontMetrics().elidedText(text(), Qt::ElideRight, room.width()));
        if (hasFocus())
        {
            painter.resetTransform();
            QStyleOptionFocusRect option;
            option.initFrom(this);
            style()->drawPrimitive(QStyle::PE_FrameFocusRect, &option, &painter, this);
        }
    }
    void EdgeButton::contextMenuEvent(QContextMenuEvent *event)
    {
        host_->requestItemMenu(event->globalPos());
    }
    DropIndicator::DropIndicator(QWidget *parent) : QWidget(parent, OVERLAY_FLAGS)
    {
        setObjectName("dockIndicator");
        make_overlay(this, INDICATOR_OPACITY);
    }
    void DropIndicator::paintEvent(QPaintEvent *)
    {
        QPainter painter(this);
        painter.fillRect(rect(), palette().color(QPalette::Highlight));
    }
    DragGhost::DragGhost(QWidget *parent, const QPixmap &pixmap) : QWidget(parent, OVERLAY_FLAGS), pixmap_(pixmap)
    {
        setObjectName("dockGhost");
        make_overlay(this, GHOST_OPACITY);
        resize(pixmap.deviceIndependentSize().toSize());
    }
    void DragGhost::paintEvent(QPaintEvent *)
    {
        QPainter painter(this);
        painter.drawPixmap(0, 0, pixmap_);
    }
}
