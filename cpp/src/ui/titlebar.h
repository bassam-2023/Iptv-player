#pragma once
// The window's header, which is also its frameless title bar: the brand and the profile, the page links, and the caption buttons, over
// the room's glow. Purely presentational: the move, resize and window-state logic lives in the main window, which connects to these
// signals.

#include <QIcon>
#include <QPushButton>
#include <QWidget>

#include <optional>

class QLabel;

// Windows' own handling of a frameless window: Aero Snap (drag it to the top, a side or a corner), Win+arrow keys and the minimize
// animation. Windows offers them only to a window whose style has a sizable frame and a caption, so a snappable window gets those, and
// WM_NCCALCSIZE keeps the whole window client area: the frame is never drawn, and Qt's geometry stays the window's.
namespace frameless {
// Adds the styles, or drops them (PiP, fullscreen), now. Does nothing before the native window exists.
void setSnappable(QWidget *window, bool on);
// For the window's nativeEvent: no frame in WM_NCCALCSIZE, a maximize that stops at the taskbar, and the styles kept as setSnappable
// left them through Qt's own style changes. True when the message is answered.
bool handleMessage(void *message, qintptr *result, bool snappable);
}  // namespace frameless

// A window-control button that swaps its glyph colour on hover.
class WinButton : public QPushButton {
    Q_OBJECT
public:
    // The glyph's box: its lines span about 10 px of it, a native caption glyph's size, readable next to the header's 40 px keys.
    static constexpr int GLYPH = 18;

    WinButton(const QString &kind, const QString &objectName, const std::optional<QString> &hoverColor = std::nullopt);
    void setKindIcon(const QIcon &off, const std::optional<QIcon> &on = std::nullopt);

protected:
    void enterEvent(QEnterEvent *event) override;
    void leaveEvent(QEvent *event) override;

private:
    QIcon m_off;
    QIcon m_on;
};

class TitleBar : public QWidget {
    Q_OBJECT
public:
    explicit TitleBar(QWidget *parent = nullptr);

    static constexpr int HEIGHT = 56;

    void setProfile(const QString &name);
    void setNav(QWidget *nav);            // the page links, after the brand
    void setTrailing(QWidget *trailing);  // before the caption buttons
    void setMaximized(bool maximized);
    void refreshTheme();  // re-draws the accent-tinted app mark after setAccent

signals:
    void minimizeClicked();
    void maximizeClicked();
    void closeClicked();
    void dragRequested();
    void doubleClicked();

protected:
    void mousePressEvent(QMouseEvent *event) override;
    void mouseMoveEvent(QMouseEvent *event) override;
    void mouseReleaseEvent(QMouseEvent *event) override;
    void mouseDoubleClickEvent(QMouseEvent *event) override;
    void paintEvent(QPaintEvent *event) override;

private:
    std::optional<QPoint> m_pressAt;  // where a left press began, until it becomes a drag
    class QHBoxLayout *m_row;
    QLabel *m_name;
    QLabel *m_profile;
    int m_navAt = 0;  // the layout index the page links go in
    WinButton *m_btnMin;
    WinButton *m_btnMax;
    WinButton *m_btnClose;
};
