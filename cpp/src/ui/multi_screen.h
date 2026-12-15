#pragma once
// Multi-screen: the Live TV video area holding one or two players side by side.
//
// With one screen the primary VideoContainer fills the area, exactly as before. With two, each screen gets a 16:9 slot, side by side and
// centred, and the selected one wears the room's gradient ring: list clicks, the hotkeys and Up/Down act on it. A press anywhere on a
// screen, its controls included, selects it.
//
// Channels can be dragged here from the channel list (MIME_STREAM carries the stream id). A drop lands on the screen under the cursor;
// with one screen, a drop on the right half opens the second screen with it.

#include <QWidget>

class QDragEnterEvent;
class QDragLeaveEvent;
class QDragMoveEvent;
class QDropEvent;
class VideoContainer;

class MultiScreen : public QWidget {
    Q_OBJECT
public:
    static constexpr const char *MIME_STREAM = "application/x-iptv-live-stream";
    static constexpr int RING = 3;  // the selected screen's ring, drawn in the slot's margin
    static constexpr int GAP = 2;   // between the two slots

    explicit MultiScreen(VideoContainer *primary, QWidget *parent = nullptr);

    void setSecond(VideoContainer *second);  // the second screen, made the first time it's needed
    void setDual(bool on);
    bool isDual() const { return m_dual; }
    void setSelected(int screen);  // 0 the primary, 1 the second
    int selected() const { return m_selected; }
    void setImmersive(bool on);    // fullscreen: no gap
    static int heightFor(int width);  // what two 16:9 screens need to fill this width
    QRect slotRect(int screen) const;  // where a screen sits, ring included

signals:
    void selectedChanged(int screen);
    // A channel was dropped: screen 0 or 1. With one screen, 1 means open the second screen with it.
    void streamDropped(qint64 streamId, int screen);

protected:
    void resizeEvent(QResizeEvent *event) override;
    void paintEvent(QPaintEvent *event) override;
    bool eventFilter(QObject *watched, QEvent *event) override;
    void dragEnterEvent(QDragEnterEvent *event) override;
    void dragMoveEvent(QDragMoveEvent *event) override;
    void dragLeaveEvent(QDragLeaveEvent *event) override;
    void dropEvent(QDropEvent *event) override;

private:
    void place();
    int dropTarget(const QPoint &pos) const;
    void showDropHint(int screen);

    VideoContainer *m_primary;
    VideoContainer *m_second = nullptr;
    QWidget *m_dropHint;
    bool m_dual = false;
    bool m_immersive = false;
    int m_selected = 0;
};
