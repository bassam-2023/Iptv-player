#include "ui/motion.h"

#include "ui/theme.h"

#include <QAbstractScrollArea>
#include <QApplication>
#include <QCoreApplication>
#include <QList>
#include <QMutex>
#include <QPainter>
#include <QPaintEvent>
#include <QScreen>
#include <QScrollBar>
#include <QStackedWidget>
#include <QTimer>
#include <QWheelEvent>

#include <windows.h>

#include <dwmapi.h>

#include <algorithm>
#include <atomic>
#include <cmath>
#include <thread>

namespace motion {

namespace {

// The helpers below have no meta-object of their own, and each has a name only it uses.
template <class T>
T *childNamed(QObject *parent, const QString &name)
{
    return static_cast<T *>(parent->findChild<QObject *>(name, Qt::FindDirectChildrenOnly));
}


constexpr double kResyncS = 0.25;  // how often the thread re-reads the display's timing
constexpr double kEarlyS = 0.0004;  // a high-resolution wait wakes up to this much late; start that much ahead

double perfFrequency()
{
    static const double frequency = [] {
        LARGE_INTEGER f;
        QueryPerformanceFrequency(&f);
        return static_cast<double>(f.QuadPart);
    }();
    return frequency;
}

double perfSeconds()
{
    LARGE_INTEGER c;
    QueryPerformanceCounter(&c);
    return static_cast<double>(c.QuadPart) / perfFrequency();
}

struct Grid {
    double start;
    double period;
};

// (refresh period, time of a refresh) in perfSeconds, from the desktop compositor, if it can say.
std::optional<Grid> dwmRefresh()
{
    DWM_TIMING_INFO info{};
    info.cbSize = sizeof(info);
    if (FAILED(DwmGetCompositionTimingInfo(nullptr, &info)) || !info.rateRefresh.uiNumerator || !info.rateRefresh.uiDenominator)
        return std::nullopt;
    return Grid{static_cast<double>(info.qpcVBlank) / perfFrequency(),
                static_cast<double>(info.rateRefresh.uiDenominator) / static_cast<double>(info.rateRefresh.uiNumerator)};
}

}  // namespace

// ------------------------------------------------------------------------ the clock --- //

struct FrameClock::Private {
    QList<Glide *> glides;
    bool scrolling = false;
    std::atomic<double> hz{60.0};
    mutable QMutex gridLock;
    Grid grid{perfSeconds(), 1.0 / 60.0};
    std::atomic_bool tickPending{false};
    std::atomic_bool awake{false};
    std::atomic_bool quit{false};
    HANDLE wake = nullptr;
    HANDLE timer = nullptr;
    std::thread thread;

    Grid currentGrid() const
    {
        QMutexLocker guard(&gridLock);
        return grid;
    }
};

FrameClock *FrameClock::instance()
{
    static FrameClock *clock = new FrameClock;  // lives until exit: the thread uses it to the end
    return clock;
}

FrameClock::FrameClock() : d(new Private)
{
    d->wake = CreateEventW(nullptr, TRUE, FALSE, nullptr);
    d->timer = CreateWaitableTimerExW(nullptr, nullptr, CREATE_WAITABLE_TIMER_HIGH_RESOLUTION, TIMER_ALL_ACCESS);
}

void FrameClock::add(Glide *glide, QScreen *screen)
{
    if (!d->glides.contains(glide)) {
        d->glides.append(glide);
        noteScrolling();
    }
    if (screen)
        d->hz = screen->refreshRate();
    if (!d->awake) {
        sync();
        d->awake = true;
        SetEvent(d->wake);
        if (!d->thread.joinable())
            d->thread = std::thread([this] { run(); });
    }
}

void FrameClock::remove(Glide *glide)
{
    if (d->glides.removeOne(glide))
        noteScrolling();
    if (d->glides.isEmpty() && d->awake) {
        d->awake = false;
        ResetEvent(d->wake);
    }
}

bool FrameClock::parked() const
{
    return d->glides.isEmpty() && !d->awake;
}

void FrameClock::noteScrolling()
{
    const bool active = std::any_of(d->glides.cbegin(), d->glides.cend(), [](const Glide *g) { return g->isScrollBar(); });
    if (active != d->scrolling) {
        d->scrolling = active;
        emit scrolling(active);
    }
}

double FrameClock::now() const
{
    const Grid grid = d->currentGrid();
    return grid.start + std::floor((perfSeconds() + kEarlyS - grid.start) / grid.period) * grid.period;
}

// Re-reads the refresh grid: the rate of the window's screen, in step with the compositor's clock
// when that runs at the same rate. It may be another monitor's.
void FrameClock::sync()
{
    double period = 1.0 / qMax(24.0, d->hz.load() > 0 ? d->hz.load() : 60.0);
    double start = perfSeconds();
    const std::optional<Grid> dwm = dwmRefresh();
    if (dwm && std::abs(dwm->period - period) < period * 0.05) {
        period = dwm->period;
        start = dwm->start;
    }
    QMutexLocker guard(&d->gridLock);
    d->grid = {start, period};
}

void FrameClock::run()
{
    double resync = 0.0;
    while (true) {
        WaitForSingleObject(d->wake, INFINITE);
        if (d->quit)
            return;
        const double now = perfSeconds();
        if (now >= resync) {
            sync();
            resync = now + kResyncS;
        }
        const Grid grid = d->currentGrid();
        const double ahead = now + kEarlyS - grid.start;
        const double wait = (std::floor(ahead / grid.period) + 1) * grid.period - ahead;
        LARGE_INTEGER due;
        due.QuadPart = -static_cast<LONGLONG>(wait * 1e7);  // relative, in 100 ns units
        SetWaitableTimer(d->timer, &due, 0, nullptr, nullptr, FALSE);
        WaitForSingleObject(d->timer, INFINITE);
        if (d->quit)
            return;
        if (d->awake && !d->tickPending.exchange(true))
            QMetaObject::invokeMethod(this, [this] { onTick(); }, Qt::QueuedConnection);
    }
}

void FrameClock::onTick()
{
    d->tickPending = false;
    // Repaint at once, and anything already waiting first: a scroll repaint that joins a video frame's
    // makes Qt repaint the whole video area too, which misses the next refresh.
    QCoreApplication::sendPostedEvents(nullptr, QEvent::UpdateRequest);
    const double t = now();
    const QList<Glide *> moving = d->glides;
    for (Glide *glide : moving) {
        // One glide's step can delete another, whose destructor takes it off the list.
        if (d->glides.contains(glide))
            glide->advance(t);
    }
    QCoreApplication::sendPostedEvents(nullptr, QEvent::UpdateRequest);
}

void FrameClock::shutdown()
{
    d->quit = true;
    SetEvent(d->wake);
    if (d->thread.joinable())
        d->thread.join();
}

FrameClock *frameClock()
{
    return FrameClock::instance();
}

double outCubic(double t)
{
    const double u = 1.0 - t;
    return 1.0 - u * u * u;
}

double outQuart(double t)
{
    const double u = 1.0 - t;
    return 1.0 - u * u * u * u;
}

// ------------------------------------------------------------------- ClockAnimation --- //

ClockAnimation::ClockAnimation(QWidget *owner, int durationMs, std::function<void(double)> onValue, std::function<void()> onFinished,
                               Ease ease)
    : QObject(owner),
      m_owner(owner),
      m_durationS(durationMs / 1000.0),
      m_onValue(std::move(onValue)),
      m_onFinished(std::move(onFinished)),
      m_ease(ease)
{
}

ClockAnimation::~ClockAnimation()
{
    FrameClock::instance()->remove(this);
}

void ClockAnimation::start(double from, double to)
{
    m_start = from;
    m_end = to;
    m_t0 = FrameClock::instance()->now();
    m_running = true;
    FrameClock::instance()->add(this, m_owner->screen());
}

void ClockAnimation::stop()
{
    m_running = false;
    FrameClock::instance()->remove(this);
}

void ClockAnimation::advance(double now)
{
    const double t = (now - m_t0) / m_durationS;
    if (t >= 1.0) {
        stop();
        m_onValue(m_end);
        if (m_onFinished)
            m_onFinished();
        return;
    }
    m_onValue(m_start + (m_end - m_start) * m_ease(t));
}

// --------------------------------------------------------------- the scroll-bar glide --- //

namespace {

const auto kBarAnimatorName = QStringLiteral("motion_bar_animator");

// One glide per scroll bar: a cubic (Hermite) ease from where the bar is to the target, that starts at
// the bar's current speed and ends at rest.
//
// A new target while gliding (the next wheel notch, a second paddle click) starts a new segment from
// the current position and speed, so a fast wheel spin is one continuous motion instead of a restart
// per notch. A glide from rest starts at kStartSpeed x the segment's average speed: gentle, unlike
// OutCubic's 3x, which covers most of the distance in the first frames and reads as a jump. Speed is
// capped at 3x the average, as a Hermite ease ending at rest never overshoots below that. Evaluates the
// curve by the frame's time, so a slow frame never slows the scroll down.
class BarAnimator : public QObject, public Glide {
public:
    static constexpr double kStartSpeed = 1.6;
    static constexpr double kMaxSpeed = 3.0;

    explicit BarAnimator(QScrollBar *bar) : QObject(bar), m_bar(bar)
    {
        setObjectName(kBarAnimatorName);
        connect(bar, &QScrollBar::valueChanged, this, [this](int) {
            if (!m_own && m_target)
                stop();  // someone else moved the bar: they win
        });
        connect(bar, &QScrollBar::sliderPressed, this, [this] { stop(); });
        connect(bar, &QScrollBar::rangeChanged, this, [this](int lo, int hi) { onRange(lo, hi); });
    }

    ~BarAnimator() override { FrameClock::instance()->remove(this); }

    static BarAnimator *of(QScrollBar *bar)
    {
        if (auto *existing = childNamed<BarAnimator>(bar, kBarAnimatorName))
            return existing;
        return new BarAnimator(bar);
    }

    bool isScrollBar() const override { return true; }
    bool running() const { return m_target.has_value(); }
    int target() const { return m_target ? *m_target : m_bar->value(); }

    void scrollTo(double wanted, int durationMs)
    {
        const int target = qBound(m_bar->minimum(), static_cast<int>(std::lrint(wanted)), m_bar->maximum());
        if (durationMs <= 0) {
            stop();
            set(target);
            return;
        }
        FrameClock *clock = FrameClock::instance();
        const double now = clock->now();
        double pos = m_bar->value();
        double vel = 0.0;
        if (m_target)
            state((now - m_t0) * 1000.0, &pos, &vel);
        const double dist = target - pos;
        if (std::abs(dist) < 0.5) {
            stop();
            set(target);
            return;
        }
        const double avg = dist / durationMs;
        // Already moving this way: carry the speed on, and the curve speeds up smoothly if the new
        // target needs it. From rest or reversing: a gentle start.
        const double ratio = vel * dist > 0 ? qMin(kMaxSpeed, vel / avg) : kStartSpeed;
        m_p0 = pos;
        m_p1 = target;
        m_dur = durationMs;
        m_v0 = ratio * avg;
        m_target = target;
        m_t0 = now;
        clock->add(this, m_bar->screen());
    }

    void stop()
    {
        m_target.reset();
        FrameClock::instance()->remove(this);
    }

    void advance(double now) override
    {
        if (!m_target) {
            FrameClock::instance()->remove(this);
            return;
        }
        const double t = (now - m_t0) * 1000.0;
        if (t >= m_dur) {
            set(*m_target);  // before stop(): "scrolling" ends with the last step
            stop();
            return;
        }
        double pos = 0.0;
        double vel = 0.0;
        state(t, &pos, &vel);
        set(static_cast<int>(std::lrint(pos)));
    }

private:
    // Position and speed in px/ms on the current segment at tMs.
    void state(double tMs, double *pos, double *vel) const
    {
        const double d = m_dur;
        const double s = qBound(0.0, tMs / d, 1.0);
        const double s2 = s * s;
        const double s3 = s2 * s;
        const double m = m_v0 * d;
        *pos = (2 * s3 - 3 * s2 + 1) * m_p0 + (s3 - 2 * s2 + s) * m + (3 * s2 - 2 * s3) * m_p1;
        *vel = ((6 * s2 - 6 * s) * m_p0 + (3 * s2 - 4 * s + 1) * m + (6 * s - 6 * s2) * m_p1) / d;
    }

    void set(int value)
    {
        if (value == m_bar->value())
            return;
        m_own = true;
        m_bar->setValue(value);
        m_own = false;
    }

    void onRange(int lo, int hi)
    {
        if (m_target && (*m_target < lo || *m_target > hi)) {
            const double left = m_dur - (FrameClock::instance()->now() - m_t0) * 1000.0;
            scrollTo(qBound(lo, *m_target, hi), qMax(60, static_cast<int>(left)));
        }
    }

    QScrollBar *m_bar;
    std::optional<int> m_target;
    bool m_own = false;
    // The current segment: from p0 to p1 over dur ms from time t0, leaving p0 at v0 px/ms.
    double m_p0 = 0.0;
    double m_p1 = 0.0;
    double m_v0 = 0.0;
    double m_dur = 1.0;
    double m_t0 = 0.0;
};

const auto kSmoothScrollName = QStringLiteral("motion_smooth_scroll");

}  // namespace

void animateBar(QScrollBar *bar, int target, int durationMs)
{
    BarAnimator::of(bar)->scrollTo(target, durationMs);
}

int scrollTarget(QScrollBar *bar)
{
    if (auto *animator = childNamed<BarAnimator>(bar, kBarAnimatorName))
        return animator->target();
    return bar->value();
}

bool barGliding(QScrollBar *bar)
{
    auto *animator = childNamed<BarAnimator>(bar, kBarAnimatorName);
    return animator && animator->running();
}

// ---------------------------------------------------------------------- smooth wheel --- //

SmoothScroll::SmoothScroll(QAbstractScrollArea *area, Qt::Orientation orientation, int durationMs, std::optional<int> stepPx)
    : QObject(area), m_area(area), m_vertical(orientation == Qt::Vertical), m_durationMs(durationMs), m_stepPx(stepPx)
{
    setObjectName(kSmoothScrollName);
    area->viewport()->installEventFilter(this);
}

QScrollBar *SmoothScroll::bar() const
{
    return m_vertical ? m_area->verticalScrollBar() : m_area->horizontalScrollBar();
}

void SmoothScroll::configure(int durationMs, std::optional<int> stepPx)
{
    m_durationMs = durationMs;
    m_stepPx = stepPx;
}

bool SmoothScroll::eventFilter(QObject *, QEvent *event)
{
    if (event->type() == QEvent::Wheel && m_enabled)
        return wheel(static_cast<QWheelEvent *>(event));
    return false;
}

bool SmoothScroll::wheel(QWheelEvent *event)
{
    if (!event->pixelDelta().isNull())
        return false;  // touchpad or high-precision: already smooth, Qt's path
    const Qt::KeyboardModifiers mods = event->modifiers();
    if (mods & (Qt::ControlModifier | Qt::AltModifier))
        return false;
    const QPoint angle = event->angleDelta();
    const bool horizontalTilt = angle.x() != 0 && std::abs(angle.x()) >= std::abs(angle.y());
    int delta = 0;
    if (m_vertical) {
        if (horizontalTilt || (mods & Qt::ShiftModifier))
            return false;
        delta = angle.y();
    } else if (horizontalTilt) {
        delta = angle.x();
    } else if (mods & Qt::ShiftModifier) {
        delta = angle.y();
    } else {
        return false;  // a plain wheel over a carousel: the page scrolls
    }
    if (delta == 0)
        return false;
    QScrollBar *b = bar();
    if (!b->isEnabled() || b->maximum() <= b->minimum())
        return false;
    BarAnimator *animator = BarAnimator::of(b);
    const int base = animator->target();
    const int step = m_stepPx.value_or(QApplication::wheelScrollLines() * qMax(1, b->singleStep()));
    const int target = qBound(b->minimum(), static_cast<int>(std::lrint(base - delta / 120.0 * step)), b->maximum());
    if (target == base) {
        if (animator->running()) {
            event->accept();
            return true;  // still gliding to this end: absorb, don't jump
        }
        return false;  // truly at the end: let Qt chain to the outer page
    }
    animator->scrollTo(target, m_durationMs);
    event->accept();
    return true;
}

void SmoothScroll::remove()
{
    m_area->viewport()->removeEventFilter(this);
    deleteLater();
}

SmoothScroll *installSmoothScroll(QAbstractScrollArea *area, Qt::Orientation orientation, int durationMs, std::optional<int> stepPx)
{
    if (auto *existing = childNamed<SmoothScroll>(area, kSmoothScrollName)) {
        existing->configure(durationMs, stepPx);
        return existing;
    }
    return new SmoothScroll(area, orientation, durationMs, stepPx);
}

// ------------------------------------------------------------- pictures, the page fade --- //

QPixmap snapshot(QWidget *widget)
{
    qreal dpr = widget->devicePixelRatioF();
    if (dpr <= 0)
        dpr = 1.0;
    QPixmap picture(qMax(1, static_cast<int>(std::lrint(widget->width() * dpr))), qMax(1, static_cast<int>(std::lrint(widget->height() * dpr))));
    picture.setDevicePixelRatio(dpr);
    picture.fill(theme::qcolor(theme::APP_BG));
    widget->render(&picture);
    return picture;
}

namespace {

const auto kFadeName = QStringLiteral("motion_crossfade");

// A picture of the outgoing page fading into a picture of the already current, live new page. Opaque,
// so nothing under it repaints while it runs; mouse-transparent; deletes itself. The new page's picture
// is taken once the event loop is back, as whoever switched the page may fill it right after.
class FadeOverlay : public QWidget {
public:
    FadeOverlay(QStackedWidget *stack, QPixmap outgoing, int durationMs) : QWidget(stack), m_stack(stack), m_outgoing(std::move(outgoing))
    {
        setObjectName(kFadeName);
        setAttribute(Qt::WA_TransparentForMouseEvents, true);
        setAttribute(Qt::WA_OpaquePaintEvent, true);
        setFocusPolicy(Qt::NoFocus);
        setGeometry(stack->rect());
        m_animation = new ClockAnimation(
            this, durationMs,
            [this](double value) {
                m_opacity = value;
                update();
            },
            [this] { finish(); });
        stack->installEventFilter(this);
        raise();
        show();
        QTimer::singleShot(0, this, [this] { begin(); });
    }

    void finish()
    {
        if (m_finished)
            return;
        m_finished = true;
        m_animation->stop();
        m_stack->removeEventFilter(this);
        hide();
        deleteLater();
    }

    void holdForTests() { m_animation->stop(); }
    void setLevelForTests(double level)
    {
        m_opacity = level;
        update();
    }
    double levelForTests() const { return m_opacity; }

protected:
    bool eventFilter(QObject *watched, QEvent *event) override
    {
        if (watched == m_stack && event->type() == QEvent::Resize)
            finish();  // the picture no longer matches the layout
        return false;
    }

    void paintEvent(QPaintEvent *) override
    {
        QPainter p(this);
        if (!m_incoming.isNull()) {
            p.drawPixmap(0, 0, m_incoming);
            p.setOpacity(m_opacity);
        }
        p.drawPixmap(0, 0, m_outgoing);
    }

private:
    void begin()
    {
        if (m_finished)
            return;
        QCoreApplication::sendPostedEvents(nullptr, QEvent::LayoutRequest);
        QWidget *page = m_stack->currentWidget();
        if (!page || page->size() != size()) {
            finish();
            return;
        }
        m_incoming = snapshot(page);
        m_animation->start(1.0, 0.0);
    }

    QStackedWidget *m_stack;
    QPixmap m_outgoing;
    QPixmap m_incoming;
    double m_opacity = 1.0;
    bool m_finished = false;
    ClockAnimation *m_animation = nullptr;
};

}  // namespace

void finishCrossfade(QStackedWidget *stack)
{
    if (auto *fade = childNamed<FadeOverlay>(stack, kFadeName))
        fade->finish();
}

bool holdCrossfadeForTests(QStackedWidget *stack)
{
    auto *fade = childNamed<FadeOverlay>(stack, kFadeName);
    if (fade)
        fade->holdForTests();
    return fade != nullptr;
}

std::optional<double> crossfadeLevelForTests(QStackedWidget *stack)
{
    if (auto *fade = childNamed<FadeOverlay>(stack, kFadeName))
        return fade->levelForTests();
    return std::nullopt;
}

void setCrossfadeLevelForTests(QStackedWidget *stack, double level)
{
    if (auto *fade = childNamed<FadeOverlay>(stack, kFadeName))
        fade->setLevelForTests(level);
}

void crossfade(QStackedWidget *stack, int index, int durationMs, bool enabled)
{
    finishCrossfade(stack);
    if (!enabled || durationMs <= 0 || !stack->isVisible() || index == stack->currentIndex() || index < 0 || index >= stack->count()) {
        stack->setCurrentIndex(index);
        return;
    }
    QWidget *page = stack->currentWidget();
    if (!page || page->width() <= 0 || page->height() <= 0) {
        stack->setCurrentIndex(index);
        return;
    }
    QPixmap outgoing = snapshot(page);
    stack->setCurrentIndex(index);
    new FadeOverlay(stack, std::move(outgoing), durationMs);
}

}  // namespace motion
