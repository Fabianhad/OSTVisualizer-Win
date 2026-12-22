#pragma once
#include "dock/dock_host.hpp"
#include <QtWidgets/QAbstractButton>
#include <QtWidgets/QFrame>
#include <QtWidgets/QTabBar>
namespace ost_dock
{
    class ToolGrip : public QWidget
    {
    public:
        ToolGrip(DockHost *host, const std::string &id, QWidget *parent);
        void setHorizontal(bool horizontal);

    protected:
        void paintEvent(QPaintEvent *event) override;
        void mousePressEvent(QMouseEvent *event) override;
        void mouseMoveEvent(QMouseEvent *event) override;
        void mouseReleaseEvent(QMouseEvent *event) override;
        void mouseDoubleClickEvent(QMouseEvent *event) override;
        void contextMenuEvent(QContextMenuEvent *event) override;

    private:
        DockHost *host_;
        std::string id_;
        bool horizontal_ = true;
    };
    class ToolBarFrame : public QWidget
    {
    public:
        ToolBarFrame(DockHost *host, const std::string &id, const QString &title, QToolBar *toolbar);
        void setOrientation(Qt::Orientation orientation);
        QSize hintFor(Qt::Orientation orientation) const;
        Extent extent() const;
        QSize sizeHint() const override;

    protected:
        bool event(QEvent *event) override;
        void resizeEvent(QResizeEvent *event) override;

    private:
        void place();
        int gripExtent() const;
        DockHost *host_;
        QPointer<QToolBar> toolbar_;
        ToolGrip *grip_;
        Qt::Orientation orientation_ = Qt::Horizontal;
    };
    class GlyphButton : public QAbstractButton
    {
    public:
        enum class Glyph
        {
            Close,
            Detach,
            Attach,
            Hide,
            Pin,
        };
        explicit GlyphButton(QWidget *parent);
        void setGlyph(Glyph glyph, const QString &text);
        QSize sizeHint() const override;

    protected:
        void paintEvent(QPaintEvent *event) override;
        void enterEvent(QEnterEvent *event) override;
        void leaveEvent(QEvent *event) override;

    private:
        Glyph glyph_ = Glyph::Close;
    };
    class TitleBar : public QWidget
    {
    public:
        TitleBar(DockHost *host, StackWidget *stack);
        void refresh();
        QSize sizeHint() const override;

    protected:
        void paintEvent(QPaintEvent *event) override;
        void resizeEvent(QResizeEvent *event) override;
        void mousePressEvent(QMouseEvent *event) override;
        void mouseMoveEvent(QMouseEvent *event) override;
        void mouseReleaseEvent(QMouseEvent *event) override;
        void mouseDoubleClickEvent(QMouseEvent *event) override;
        void contextMenuEvent(QContextMenuEvent *event) override;

    private:
        DockHost *host_;
        StackWidget *stack_;
        GlyphButton *hide_;
        GlyphButton *detach_;
        GlyphButton *close_;
    };
    class PanelTabs : public QTabBar
    {
    public:
        PanelTabs(DockHost *host, StackWidget *stack);

    protected:
        void mousePressEvent(QMouseEvent *event) override;
        void mouseMoveEvent(QMouseEvent *event) override;
        void mouseReleaseEvent(QMouseEvent *event) override;

    private:
        DockHost *host_;
        StackWidget *stack_;
    };
    class StackWidget : public QWidget
    {
    public:
        StackWidget(DockHost *host, QWidget *parent);
        void setPanels(const Ids &ids, const std::string &current, Mode mode);
        const Ids &ids() const;
        const std::string &current() const;
        Mode mode() const;
        QRect titleArea() const;
        QSize minimumSizeHint() const override;

    protected:
        void resizeEvent(QResizeEvent *event) override;

    private:
        void showCurrent();
        void place();
        DockHost *host_;
        TitleBar *title_;
        PanelTabs *tabs_;
        Ids ids_;
        std::string current_;
        Mode mode_ = Mode::Docked;
        bool updating_ = false;
    };
    Qt::Edges resize_edges(const QSize &window, const QPoint &position);
    Qt::CursorShape float_cursor(Qt::Edges edges);
    class FloatWindow : public QFrame
    {
    public:
        explicit FloatWindow(DockHost *host);
        void setContent(QWidget *content, const Ids &ids, bool resizable);
        QWidget *content() const;
        const Ids &ids() const;
        QSize outerSize(const QSize &inner) const;
        QSize minimumSizeHint() const override;

    protected:
        void closeEvent(QCloseEvent *event) override;
        void resizeEvent(QResizeEvent *event) override;
        void mousePressEvent(QMouseEvent *event) override;
        void mouseMoveEvent(QMouseEvent *event) override;
        void mouseReleaseEvent(QMouseEvent *event) override;
        void enterEvent(QEnterEvent *event) override;
        void leaveEvent(QEvent *event) override;
        bool nativeEvent(const QByteArray &type, void *message, qintptr *result) override;

    private:
        int border() const;
        Qt::Edges edgesAt(const QPoint &position) const;
        void updateCursor(const QPoint &global);
        DockHost *host_;
        QPointer<QWidget> content_;
        Ids ids_;
        bool resizable_ = false;
    };
    class SplitHandle : public QWidget
    {
    public:
        explicit SplitHandle(DockHost *host);
        void setTarget(Area area, int index);
        static int thickness(const QWidget *widget);

    protected:
        void paintEvent(QPaintEvent *event) override;
        void mousePressEvent(QMouseEvent *event) override;
        void mouseMoveEvent(QMouseEvent *event) override;
        void mouseReleaseEvent(QMouseEvent *event) override;

    private:
        bool horizontalLine() const;
        DockHost *host_;
        Area area_ = Area::Left;
        int index_ = -1;
    };
    class EdgeButton : public QAbstractButton
    {
    public:
        EdgeButton(DockHost *host, const std::string &id);
        void setVertical(bool vertical);
        QSize sizeHint() const override;

    protected:
        void paintEvent(QPaintEvent *event) override;
        void contextMenuEvent(QContextMenuEvent *event) override;

    private:
        DockHost *host_;
        bool vertical_ = false;
    };
    class DropIndicator : public QWidget
    {
    public:
        explicit DropIndicator(QWidget *parent);

    protected:
        void paintEvent(QPaintEvent *event) override;
    };
    class DragGhost : public QWidget
    {
    public:
        DragGhost(QWidget *parent, const QPixmap &pixmap);

    protected:
        void paintEvent(QPaintEvent *event) override;

    private:
        QPixmap pixmap_;
    };
}
