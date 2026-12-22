#pragma once
#include "dock/layout_model.hpp"
#include <QtCore/QPointer>
#include <QtCore/QRect>
#include <QtCore/QString>
#include <QtWidgets/QToolBar>
#include <QtWidgets/QWidget>
#include <map>
#include <optional>
#include <string>
#include <vector>
namespace ost_dock
{
    class ToolBarFrame;
    class StackWidget;
    class FloatWindow;
    class SplitHandle;
    class EdgeButton;
    class DropIndicator;
    class DragGhost;
    struct DockTexts
    {
        QString close;
        QString detach;
        QString attach;
        QString hide;
        QString pin;
    };
    struct PanelRules
    {
        int least_width = 0;
        int stretch = 0;
    };
    class DockHost : public QWidget
    {
        Q_OBJECT
    public:
        explicit DockHost(QWidget *parent);
        ~DockHost() override;
        void setCentral(QWidget *widget);
        void setTexts(const DockTexts &texts);
        void addToolbar(const std::string &id, const QString &title, QToolBar *toolbar, Area area, bool new_line);
        void addPanel(
            const std::string &id,
            const QString &title,
            QWidget *content,
            Area area,
            const std::string &tab_with,
            const PanelRules &rules);
        void rememberDefault();
        void resetLayout();
        std::string saveLayout() const;
        void restoreLayout(const std::string &text);
        void setItemVisible(const std::string &id, bool visible);
        void setItemAvailable(const std::string &id, bool available);
        void floatItems(const Ids &ids, const QRect &rect);
        void redock(const Ids &ids);
        void setAutoHidden(const std::string &id, bool hidden);
        void setCurrentPanel(const std::string &id);
        void setAreaExtent(Area area, int extent);
        void setPanelLength(const std::string &id, int length);
        void openSlide(const std::string &id);
        void closeSlide();
        const LayoutModel &model() const;
        const DockTexts &texts() const;
        QString titleOf(const std::string &id) const;
        QWidget *contentOf(const std::string &id) const;
        std::string openSlideId() const;
        bool interacting() const;
        QRect itemRect(const std::string &id) const;

        void armDrag(QWidget *source, const Ids &ids, const QPoint &global, int distance);
        void dragMove(const QPoint &global, Qt::MouseButtons buttons);
        void dragRelease(const QPoint &global);
        void startSplit(Area area, int index, const QPoint &global);
        void splitMove(const QPoint &global, Qt::MouseButtons buttons);
        void splitRelease();
        void startResize(FloatWindow *window, Qt::Edges edges, const QPoint &global);
        void resizeMove(const QPoint &global, Qt::MouseButtons buttons);
        void resizeRelease();
        void cancelInteraction();
        void requestItemMenu(const QPoint &global);
        void frameHintChanged();
        QSize sizeHint() const override;
        QSize minimumSizeHint() const override;
    Q_SIGNALS:
        void layoutChanged();
        void itemVisibilityChanged(const QString &id, bool visible);
        void itemMenuRequested(const QPoint &position);

    protected:
        bool event(QEvent *event) override;
        bool eventFilter(QObject *watched, QEvent *event) override;
        void resizeEvent(QResizeEvent *event) override;
        void showEvent(QShowEvent *event) override;
        void hideEvent(QHideEvent *event) override;

    private:
        enum class Interaction
        {
            None,
            Armed,
            Drag,
            Split,
            Resize,
        };
        struct ToolbarEntry
        {
            QString title;
            QPointer<QToolBar> toolbar;
            QPointer<ToolBarFrame> frame;
        };
        struct PanelEntry
        {
            QString title;
            QPointer<QWidget> content;
            PanelRules rules;
        };
        struct DockedStack
        {
            QPointer<StackWidget> widget;
            Area area = Area::Left;
            int index = 0;
        };
        PanelLength lengthOf(const DockedStack &stack) const;
        int leastExtent(const DockedStack &stack) const;
        QSize centralLeast() const;
        int extentIn(Area area, const QRect &room, int reserved) const;
        bool takesEscape() const;
        void changed();
        void project();
        void projectToolbars();
        void projectPanels();
        void relayout();
        QRect layoutToolbars(QRect room);
        QRect layoutEdges(QRect room);
        QRect layoutPanels(QRect room);
        void placeHandle(std::size_t &used, Area area, int index, const QRect &rect);
        void syncWindows();
        void syncFilter();
        void announceVisibility();
        StackWidget *stackFor(std::vector<StackWidget *> &pool, const Ids &ids);
        FloatWindow *windowFor(std::vector<FloatWindow *> &pool, const Ids &ids);
        QSize floatSize(const Ids &ids) const;
        void startDrag(const QPoint &global);
        DropTarget hitTest(const QPoint &global) const;
        void applyDrop(const QPoint &global);
        void endInteraction();
        void watchScreen(QScreen *screen);
        LayoutModel model_;
        DockTexts texts_;
        QPointer<QWidget> central_;
        std::map<std::string, ToolbarEntry> toolbars_;
        std::map<std::string, PanelEntry> panels_;
        std::vector<DockedStack> stacks_;
        std::vector<QPointer<FloatWindow>> windows_;
        std::vector<QPointer<SplitHandle>> handles_;
        std::map<std::string, QPointer<EdgeButton>> edge_buttons_;
        QPointer<FloatWindow> slide_window_;
        std::string slide_id_;
        QRect slide_room_;
        std::map<std::string, bool> announced_;
        QPointer<DropIndicator> indicator_;
        QPointer<DragGhost> ghost_;
        QPointer<QWidget> watched_window_;
        Interaction interaction_ = Interaction::None;
        QPointer<QWidget> drag_source_;
        Ids drag_ids_;
        QPoint press_;
        int drag_distance_ = 0;
        QPoint drag_offset_;
        QSize drag_size_;
        QPointer<FloatWindow> moved_window_;
        QRect start_rect_;
        Qt::Edges resize_edges_;
        Area split_area_ = Area::Left;
        int split_index_ = -1;
        std::vector<int> split_sizes_;
        std::vector<int> split_weights_;
        std::vector<int> split_least_;
        std::vector<int> split_stretch_;
        int split_extent_ = 0;
        DropTarget target_;
        DropMap map_;
        std::array<int, AREA_COUNT> least_extents_{};
        std::array<int, AREA_COUNT> least_lengths_{};
        bool projecting_ = false;
        bool cursor_set_ = false;
        bool filtering_ = false;
    };
    Rect to_rect(const QRect &rect);
    QRect to_qrect(const Rect &rect);
    std::vector<Screen> current_screens();
}
