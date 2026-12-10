#pragma once
// Small motion helpers (see DESIGN.md "Motion").
//
// None of these use a QGraphicsEffect: an effect re-renders its widget's whole subtree offscreen on
// every repaint and, over the GL video, forces a full window composition per frame. Everything here
// animates a plain value and calls update() or QScrollBar::setValue() only while it is moving.
//
// Wheel smoothing and programmatic scrolls of the same bar share one animation, so they retarget each
// other instead of fighting. Any value change they did not make (a handle drag, the keyboard,
// ensureVisible, setValue from code) stops it. Everything that moves advances once per display
// refresh (FrameClock), so it runs at the screen's rate, whatever that is.

#include <QObject>
#include <QPixmap>

#include <functional>
#include <optional>

class QAbstractScrollArea;
class QScreen;
class QScrollBar;
class QStackedWidget;
class QWheelEvent;
class QWidget;

namespace motion {

// Anything the clock moves. It places itself for the time now, and leaves with FrameClock::remove.
class Glide {
public:
    virtual ~Glide() = default;
    virtual void advance(double now) = 0;
    virtual bool isScrollBar() const { return false; }
};

// Ticks what is moving on the GUI thread, once per display refresh, and says what time the current
// frame shows. The clock's thread parks when nothing moves.
//
// A thread on a high-resolution waitable timer rather than a QTimer: on Windows Qt's precise timers
// are winmm timers, and measured with a channel playing they go 15 ms apart for long stretches, 64 FPS
// however short the interval, even under timeBeginPeriod. For the same reason not a QVariantAnimation:
// Qt's animation driver ticks at about 60 Hz at best. Ticks that find the last one unhandled are
// dropped, not queued.
//
// Time comes in steps of the refresh grid. A frame shows the position of the refresh it belongs to,
// however late the GUI thread gets to it, so a steady glide moves the same distance every refresh.
class FrameClock : public QObject {
    Q_OBJECT
public:
    static FrameClock *instance();

    void add(Glide *glide, QScreen *screen);
    void remove(Glide *glide);
    double now() const;  // the current frame's time: the latest refresh, in seconds
    bool parked() const;  // nothing moves and the thread sleeps

    // At exit, before the application goes: the thread must not post to it.
    void shutdown();

signals:
    void scrolling(bool active);  // a scroll bar started gliding, or the last one landed

private:
    FrameClock();
    void noteScrolling();
    void sync();
    void run();
    void onTick();

    struct Private;
    Private *d;
};

FrameClock *frameClock();

double outCubic(double t);
double outQuart(double t);

// A value eased over a duration, a step per display refresh: what a QVariantAnimation does, at the
// screen's rate instead of at about 60 Hz. onValue gets each step and the exact end value, then
// onFinished runs. stop() just stops, it calls neither. Starting it again restarts it. The owner
// (the widget that moves) owns it.
class ClockAnimation : public QObject, public Glide {
    Q_OBJECT
public:
    using Ease = double (*)(double);

    ClockAnimation(QWidget *owner, int durationMs, std::function<void(double)> onValue, std::function<void()> onFinished = {},
                   Ease ease = outCubic);
    ~ClockAnimation() override;

    void start(double from = 0.0, double to = 1.0);
    void stop();
    bool running() const { return m_running; }
    void advance(double now) override;

private:
    QWidget *m_owner;
    double m_durationS;
    std::function<void(double)> m_onValue;
    std::function<void()> m_onFinished;
    Ease m_ease;
    double m_start = 0.0;
    double m_end = 1.0;
    double m_t0 = 0.0;
    bool m_running = false;
};

// Scroll bar to target (clamped to its range) with an eased glide: a carousel paddle click, say. A
// second call while gliding retargets smoothly; any other move of the bar cancels the glide.
// durationMs <= 0 jumps.
void animateBar(QScrollBar *bar, int target, int durationMs = 260);

// Where bar is heading: the in-flight glide's target, or its value. Base relative steps on this, so
// rapid clicks and notches accumulate instead of restarting from mid-glide.
int scrollTarget(QScrollBar *bar);

// Stops a running glide of bar, if there is one.
bool barGliding(QScrollBar *bar);

// Wheel-notch smoothing for one scroll area, a QObject child of it. Filters the viewport's wheel events:
// - mouse-wheel notches in this controller's orientation become an eased glide, each notch adding to
//   the in-flight target, so a fast spin doesn't stutter;
// - touchpad pixelDelta events, Ctrl/Alt-wheel and, for a vertical area, Shift-wheel or a horizontal
//   tilt pass through to Qt;
// - at the bar's end the event isn't swallowed, so an outer page can scroll. While still gliding toward
//   that end, further notches are absorbed.
// A horizontal controller (carousels) animates a tilt wheel or Shift + wheel, and lets a plain vertical
// wheel through to the page.
class SmoothScroll : public QObject {
    Q_OBJECT
public:
    SmoothScroll(QAbstractScrollArea *area, Qt::Orientation orientation, int durationMs, std::optional<int> stepPx);

    QScrollBar *bar() const;
    void configure(int durationMs, std::optional<int> stepPx);
    void setEnabled(bool enabled) { m_enabled = enabled; }
    void remove();  // the area goes back to Qt's stepped wheel

protected:
    bool eventFilter(QObject *watched, QEvent *event) override;

private:
    bool wheel(QWheelEvent *event);

    QAbstractScrollArea *m_area;
    bool m_vertical;
    int m_durationMs;
    std::optional<int> m_stepPx;
    bool m_enabled = true;
};

// Makes wheel notches over area glide. stepPx is the distance per notch (default: Qt's
// wheelScrollLines * singleStep, the distance the stepped wheel moved). A second call on the same area
// reconfigures the existing controller. Use it on pixel-scrolled areas, not per-item lists.
SmoothScroll *installSmoothScroll(QAbstractScrollArea *area, Qt::Orientation orientation = Qt::Vertical, int durationMs = 300,
                                  std::optional<int> stepPx = std::nullopt);

// widget as it looks on the window, on the page background: an opaque picture, so its text comes out as
// on the window, and a blend takes a fraction of a millisecond. Repainting the page itself takes 10-14.
QPixmap snapshot(QWidget *widget);

// setCurrentIndex with a quick fade: the outgoing page is pictured before switching, the switch happens
// at once, and a mouse-transparent overlay fades from that picture to one of the new page, then deletes
// itself. A plain switch when enabled is false (pass false whenever either page hosts the GL video),
// when the stack isn't visible, or when the index doesn't change. A call during a fade finishes it first.
void crossfade(QStackedWidget *stack, int index, int durationMs = 150, bool enabled = true);
void finishCrossfade(QStackedWidget *stack);
// For the photograph bench: stops a running cross-fade where it is (false if none), and sets how much of the outgoing page shows.
bool holdCrossfadeForTests(QStackedWidget *stack);
void setCrossfadeLevelForTests(QStackedWidget *stack, double level);
std::optional<double> crossfadeLevelForTests(QStackedWidget *stack);  // how much of the outgoing page shows, if a fade runs

}  // namespace motion
