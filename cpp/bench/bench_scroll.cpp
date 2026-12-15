// The scroll benches, measured as the Python app's scroll bench and scroll check did: a list as Live TV's channel list is set
// up, with the frame clock and video playing beside it. The JSON keys match, so results compare directly. Hidden and muted: the
// window is clipped to one pixel under every other window, as the Python app's bench did.
//
//   iptv_bench scroll OUT [--url URL] [--secs 4] [--notches 12] [--size 1920x1040]
//   iptv_bench check

#include "config.h"
#include "perf_trace.h"
#include "player/controller.h"
#include "ui/main_window.h"
#include "ui/video_container.h"
#include "player/gl_widget.h"
#include "ui/live_browser.h"
#include "ui/multi_screen.h"
#include "ui/motion.h"
#include "ui/textfmt.h"
#include "ui/theme.h"
#include "ui/titlebar.h"
#include "ui/widgets.h"
#include "appclock.h"
#include "home_probe.h"

#include <QApplication>
#include <QBackingStore>
#include <QCursor>
#include <QDragEnterEvent>
#include <QMimeData>
#include <QDir>
#include <QElapsedTimer>
#include <QEventLoop>
#include <QFile>
#include <QHBoxLayout>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLabel>
#include <QMainWindow>
#include <QPainter>
#include <QPainterPath>
#include <QPaintEvent>
#include <QPushButton>
#include <QScreen>
#include <QScrollArea>
#include <QScrollBar>
#include <QStackedWidget>
#include <QStyledItemDelegate>
#include <QTimer>
#include <QVBoxLayout>
#include <QWheelEvent>

#include <windows.h>

#include <dwmapi.h>
#include <psapi.h>

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <numeric>
#include <vector>

namespace {

constexpr int kRowPitch = 72;  // what Live TV's list uses (main_window.cpp)
constexpr int kRows = 800;  // as the Python app's scroll bench

double perfSeconds()
{
    static const double frequency = [] {
        LARGE_INTEGER f;
        QueryPerformanceFrequency(&f);
        return static_cast<double>(f.QuadPart);
    }();
    LARGE_INTEGER c;
    QueryPerformanceCounter(&c);
    return static_cast<double>(c.QuadPart) / frequency;
}

void spin(int ms)
{
    QEventLoop loop;
    QTimer timer;
    timer.setSingleShot(true);
    timer.setTimerType(Qt::PreciseTimer);
    QObject::connect(&timer, &QTimer::timeout, &loop, &QEventLoop::quit);
    timer.start(ms);
    loop.exec();
}

// Clipped to one pixel, under every other window: an ordinary GL window with just its first pixel visible. A window re-created
// by Qt must never appear unclipped, hence the guard.
void hideClipped(QWidget *w)
{
    w->setWindowFlags(w->windowFlags() | Qt::Tool | Qt::WindowStaysOnBottomHint | Qt::WindowDoesNotAcceptFocus);
    w->setAttribute(Qt::WA_ShowWithoutActivating, true);
    // First show at opacity 0: it may re-create the native window, which would drop a region set earlier.
    w->setWindowOpacity(0.0);
    w->show();
    QApplication::processEvents();
    auto clip = [w, hwndSeen = WId(0)]() mutable {
        const WId hwnd = w->winId();
        if (hwnd != hwndSeen) {
            hwndSeen = hwnd;
            SetWindowRgn(reinterpret_cast<HWND>(hwnd), CreateRectRgn(0, 0, 1, 1), TRUE);
        }
    };
    clip();
    w->setWindowOpacity(1.0);  // no longer layered: a layered window is another present path
    auto *guard = new QTimer(w);
    guard->setInterval(20);
    QObject::connect(guard, &QTimer::timeout, w, clip);
    guard->start();
}

// Moves the window so the area's viewport centre is under the mouse, as a user scrolling has it.
void underCursor(QWidget *top, QAbstractScrollArea *area)
{
    QWidget *vp = area->viewport();
    top->move(QCursor::pos() - vp->mapTo(top, vp->rect().center()));
    spin(30);
}

void wheel(QAbstractScrollArea *area, int delta, Qt::KeyboardModifiers modifiers = Qt::NoModifier)
{
    QWidget *vp = area->viewport();
    const QPointF pos(vp->rect().center());
    QWheelEvent event(pos, QPointF(vp->mapToGlobal(pos.toPoint())), QPoint(0, 0), QPoint(0, delta), Qt::NoButton, modifiers, Qt::NoScrollPhase, false);
    QApplication::sendEvent(vp, &event);
}

// A row costing about what a channel row costs: a card, a tile and two lines of text.
class RowDelegate : public QStyledItemDelegate {
public:
    double paintSeconds = 0.0;
    int rows = 0;
    int hovered = -1;

    QSize sizeHint(const QStyleOptionViewItem &, const QModelIndex &) const override { return QSize(100, kRowPitch); }

    void paint(QPainter *p, const QStyleOptionViewItem &option, const QModelIndex &index) const override
    {
        const double t0 = perfSeconds();
        const QRect r = option.rect.adjusted(6, 2, -6, -2);
        p->save();
        p->setRenderHint(QPainter::Antialiasing, true);
        if (option.state & QStyle::State_MouseOver) {
            const_cast<RowDelegate *>(this)->hovered = index.row();
            p->setPen(Qt::NoPen);
            p->setBrush(theme::qcolor(theme::WHITE_HOVER));
            p->drawRoundedRect(r, 12, 12);
        }
        const QRectF tile(r.left() + 10, r.top() + 14, 44, 44);
        p->setPen(Qt::NoPen);
        p->setBrush(QColor::fromHsl(textfmt::hueFor(index.data().toString()), 120, 80));
        p->drawRoundedRect(tile, 10, 10);
        const QString name = index.data().toString();
        QFont title(theme::UI_FONT);
        title.setPixelSize(14);
        title.setWeight(QFont::DemiBold);
        p->setFont(title);
        p->setPen(QColor(theme::TEXT_HI));
        p->drawText(QRectF(r.left() + 66, r.top() + 12, r.width() - 130, 22), Qt::AlignLeft | Qt::AlignVCenter, name);
        QFont sub(theme::UI_FONT);
        sub.setPixelSize(12);
        p->setFont(sub);
        p->setPen(QColor(theme::TEXT_DIM));
        p->drawText(QRectF(r.left() + 66, r.top() + 36, r.width() - 130, 20), Qt::AlignLeft | Qt::AlignVCenter, QStringLiteral("Programme on air, row %1").arg(index.row()));
        p->restore();
        auto *self = const_cast<RowDelegate *>(this);
        self->paintSeconds += perfSeconds() - t0;
        self->rows += 1;
    }
};

struct Frame {
    double start;
    double end;
    int bar;
    double delegateMs;
    int rows;
    double flushMs;
};

class BenchList : public FastList {
public:
    using FastList::FastList;
    double *paintEnd = nullptr;

protected:
    void paintEvent(QPaintEvent *event) override
    {
        FastList::paintEvent(event);
        if (paintEnd)
            *paintEnd = perfSeconds();
    }
};

class BenchWindow : public QMainWindow {
public:
    std::vector<Frame> *frames = nullptr;
    QScrollBar *bar = nullptr;
    RowDelegate *delegate = nullptr;
    double paintEnd = 0.0;

protected:
    bool event(QEvent *e) override
    {
        if (!frames || e->type() != QEvent::UpdateRequest)
            return QMainWindow::event(e);
        delegate->paintSeconds = 0.0;
        delegate->rows = 0;
        const double t0 = perfSeconds();
        paintEnd = t0;
        const bool handled = QMainWindow::event(e);
        const double t1 = perfSeconds();
        frames->push_back({t0, t1, bar->value(), delegate->paintSeconds * 1000.0, delegate->rows, (t1 - paintEnd) * 1000.0});
        return handled;
    }
};

double pct(const std::vector<double> &sorted, double q)
{
    const size_t i = qMin(sorted.size() - 1, static_cast<size_t>(static_cast<double>(sorted.size()) * q));
    return std::round(sorted[i] * 100.0) / 100.0;
}

// The Python app's scroll bench's stats(), key for key, so old numbers compare.
QJsonObject stats(const std::vector<Frame> &frames)
{
    std::vector<Frame> moved;
    bool first = true;
    int prev = 0;
    for (const Frame &f : frames) {
        if (!first && f.bar != prev)
            moved.push_back(f);
        prev = f.bar;
        first = false;
    }
    QJsonObject out;
    if (moved.size() < 3) {
        out.insert(QLatin1String("frames_moved"), static_cast<int>(moved.size()));
        return out;
    }
    std::vector<double> iv;
    for (size_t i = 1; i < moved.size(); ++i)
        iv.push_back((moved[i].end - moved[i - 1].end) * 1000.0);
    const double mean = std::accumulate(iv.begin(), iv.end(), 0.0) / static_cast<double>(iv.size());
    double variance = 0.0;
    for (double v : iv)
        variance += (v - mean) * (v - mean);
    variance /= static_cast<double>(iv.size());
    std::sort(iv.begin(), iv.end());

    // Which refresh each frame was ready for: 1 between neighbours means a new frame for every refresh, 0 two frames for one
    // refresh, 2+ a refresh that repeated the previous picture.
    double period = 1.0 / QApplication::primaryScreen()->refreshRate();
    double refreshAt = moved[0].end;
    DWM_TIMING_INFO info{};
    info.cbSize = sizeof(info);
    if (SUCCEEDED(DwmGetCompositionTimingInfo(nullptr, &info)) && info.rateRefresh.uiNumerator && info.rateRefresh.uiDenominator) {
        LARGE_INTEGER f;
        QueryPerformanceFrequency(&f);
        period = static_cast<double>(info.rateRefresh.uiDenominator) / info.rateRefresh.uiNumerator;
        refreshAt = static_cast<double>(info.qpcVBlank) / static_cast<double>(f.QuadPart);
    }
    std::vector<qint64> refreshes;
    for (const Frame &f : moved)
        refreshes.push_back(static_cast<qint64>(std::floor((f.end - refreshAt) / period)));
    qint64 span = 0;
    int withNew = 0;
    int perfect = 0;
    int stepsCounted = 0;
    qint64 possible = 0;
    for (size_t i = 1; i < refreshes.size(); ++i) {
        const qint64 k = refreshes[i] - refreshes[i - 1];
        if (k >= 8)
            continue;  // 8+: the list's end, not a miss
        span += k;
        ++stepsCounted;
        withNew += k >= 1 ? 1 : 0;
        perfect += k == 1 ? 1 : 0;
        possible += qMax<qint64>(1, qMin<qint64>(k, std::abs(moved[i].bar - moved[i - 1].bar)));  // a slow glide has fewer whole pixels than refreshes
    }
    std::vector<double> steps;
    for (size_t i = 1; i < moved.size(); ++i)
        steps.push_back(std::abs(moved[i].bar - moved[i - 1].bar));
    std::sort(steps.begin(), steps.end());
    std::vector<double> cost;
    std::vector<double> flush;
    double delegateTotal = 0.0;
    double rowsTotal = 0.0;
    for (const Frame &f : moved) {
        cost.push_back((f.end - f.start) * 1000.0);
        flush.push_back(f.flushMs);
        delegateTotal += f.delegateMs;
        rowsTotal += f.rows;
    }
    std::sort(cost.begin(), cost.end());
    std::sort(flush.begin(), flush.end());
    const auto r1 = [](double v) { return std::round(v * 10.0) / 10.0; };
    const auto r2 = [](double v) { return std::round(v * 100.0) / 100.0; };
    out.insert(QLatin1String("fps"), r1(static_cast<double>(moved.size() - 1) / (moved.back().end - moved.front().end)));
    out.insert(QLatin1String("refreshes_with_new_frame_pct"), r1(100.0 * withNew / static_cast<double>(qMax<qint64>(1, span))));
    out.insert(QLatin1String("shown_of_possible_pct"), r1(100.0 * withNew / static_cast<double>(qMax<qint64>(1, possible))));
    out.insert(QLatin1String("perfect_steps_pct"), r1(100.0 * perfect / qMax(1, stepsCounted)));
    out.insert(QLatin1String("frames_moved"), static_cast<int>(moved.size()));
    out.insert(QLatin1String("repaints_total"), static_cast<int>(frames.size()));
    out.insert(QLatin1String("iv_p50_ms"), pct(iv, 0.5));
    out.insert(QLatin1String("iv_p95_ms"), pct(iv, 0.95));
    out.insert(QLatin1String("iv_p99_ms"), pct(iv, 0.99));
    out.insert(QLatin1String("iv_max_ms"), r1(iv.back()));
    out.insert(QLatin1String("iv_stdev_ms"), r2(std::sqrt(variance)));
    out.insert(QLatin1String("step_p50_px"), pct(steps, 0.5));
    out.insert(QLatin1String("step_p95_px"), pct(steps, 0.95));
    out.insert(QLatin1String("step_max_px"), steps.back());
    out.insert(QLatin1String("frame_p50_ms"), pct(cost, 0.5));
    out.insert(QLatin1String("frame_p95_ms"), pct(cost, 0.95));
    out.insert(QLatin1String("frame_max_ms"), r1(cost.back()));
    out.insert(QLatin1String("delegate_ms"), r2(delegateTotal / static_cast<double>(moved.size())));
    out.insert(QLatin1String("rows"), r1(rowsTotal / static_cast<double>(moved.size())));
    out.insert(QLatin1String("flush_p50_ms"), pct(flush, 0.5));
    out.insert(QLatin1String("flush_p95_ms"), pct(flush, 0.95));
    out.insert(QLatin1String("flush_p99_ms"), pct(flush, 0.99));
    out.insert(QLatin1String("flush_max_ms"), r1(flush.back()));
    std::vector<size_t> byGap;
    for (size_t i = 1; i < moved.size(); ++i)
        byGap.push_back(i);
    std::sort(byGap.begin(), byGap.end(), [&](size_t a, size_t b) { return moved[a].end - moved[a - 1].end > moved[b].end - moved[b - 1].end; });
    QJsonArray gaps;
    for (size_t k = 0; k < qMin<size_t>(4, byGap.size()); ++k) {
        const size_t i = byGap[k];
        const Frame &b = moved[i];
        gaps.append(QJsonObject{{QLatin1String("at_ms"), static_cast<qint64>(std::lrint((b.end - moved[0].end) * 1000.0))},
                                {QLatin1String("gap_ms"), r1((b.end - moved[i - 1].end) * 1000.0)},
                                {QLatin1String("frame_ms"), r1((b.end - b.start) * 1000.0)},
                                {QLatin1String("flush_ms"), r1(b.flushMs)},
                                {QLatin1String("rows"), b.rows},
                                {QLatin1String("bar"), b.bar}});
    }
    out.insert(QLatin1String("worst_gaps"), gaps);
    // No gap can show a slow first frame, having no frame before it.
    out.insert(QLatin1String("first_moved"), QJsonObject{{QLatin1String("frame_ms"), r2((moved[0].end - moved[0].start) * 1000.0)},
                                                         {QLatin1String("delegate_ms"), r2(moved[0].delegateMs)},
                                                         {QLatin1String("flush_ms"), r2(moved[0].flushMs)},
                                                         {QLatin1String("rows"), moved[0].rows}});
    return out;
}

void fillList(QListWidget *list)
{
    list->setUniformItemSizes(true);
    list->setHorizontalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
    list->setVerticalScrollMode(QAbstractItemView::ScrollPerPixel);
    list->verticalScrollBar()->setSingleStep(kRowPitch / 2);
    motion::installSmoothScroll(list);
    list->setMouseTracking(true);
    QStringList names;
    names.reserve(kRows);
    for (int i = 0; i < kRows; ++i)
        names << QStringLiteral("Channel number %1%2").arg(QString::number(i + 1), i % 7 == 0 ? QStringLiteral(" 4K") : i % 3 == 0 ? QStringLiteral(" HD") : QString());
    list->addItems(names);
}

template <class Window>
QJsonObject runScroll(Window *window, QAbstractScrollArea *area, int secs, double notches, int direction, MpvClient *mpv, bool horizontal = false)
{
    QScrollBar *bar = horizontal ? area->horizontalScrollBar() : area->verticalScrollBar();
    const Qt::KeyboardModifiers modifiers = horizontal ? Qt::ShiftModifier : Qt::NoModifier;
    window->bar = bar;
    std::vector<Frame> frames;
    window->frames = &frames;
    const auto drops = [mpv]() -> qint64 {
        if (!mpv || !mpv->valid())
            return 0;
        char *value = mpvapi.get_property_string(mpv->handle(), "frame-drop-count");
        const qint64 out = value ? QByteArray(value).toLongLong() : 0;
        if (value)
            mpvapi.free(value);
        return out;
    };
    const qint64 dropsBefore = drops();
    int state = direction;
    const auto notch = [&] {
        if (bar->value() >= bar->maximum())
            state = -1;
        else if (bar->value() <= bar->minimum())
            state = 1;
        wheel(area, -120 * state, modifiers);
    };
    QTimer timer;
    timer.setTimerType(Qt::PreciseTimer);
    timer.setInterval(static_cast<int>(std::lrint(1000.0 / notches)));
    QObject::connect(&timer, &QTimer::timeout, notch);
    notch();
    timer.start();
    spin(secs * 1000);
    timer.stop();
    spin(450);  // let the glide land
    window->frames = nullptr;
    QJsonObject out = stats(frames);
    out.insert(QLatin1String("range_px"), bar->maximum() - bar->minimum());
    out.insert(QLatin1String("mpv_drops"), mpv ? QJsonValue(drops() - dropsBefore) : QJsonValue());
    return out;
}

QString argValue(int argc, char **argv, const char *name, const QString &fallback)
{
    for (int i = 2; i + 1 < argc; ++i)
        if (qstrcmp(argv[i], name) == 0)
            return QString::fromLocal8Bit(argv[i + 1]);
    return fallback;
}

int scrollBench(int argc, char **argv)
{
    const char *outPath = argv[2];
    const QString url = argValue(argc, argv, "--url", {});
    const int secs = argValue(argc, argv, "--secs", QStringLiteral("4")).toInt();
    const double notches = argValue(argc, argv, "--notches", QStringLiteral("12")).toDouble();
    const QStringList size = argValue(argc, argv, "--size", QStringLiteral("1920x1040")).split(QLatin1Char('x'));

    BenchWindow window;
    window.resize(size[0].toInt(), size[1].toInt());
    window.move(0, 0);
    auto *root = new QWidget;
    root->setObjectName(QStringLiteral("Root"));
    window.setCentralWidget(root);
    auto *row = new QHBoxLayout(root);
    row->setContentsMargins(0, 0, 0, 0);
    row->setSpacing(0);
    auto *list = new BenchList(theme::SURFACE_DEEP, kRowPitch);
    list->setObjectName(QStringLiteral("ChannelList"));
    list->paintEnd = &window.paintEnd;
    auto *delegate = new RowDelegate;
    delegate->setParent(list);
    list->setItemDelegate(delegate);
    window.delegate = delegate;
    fillList(list);
    row->addWidget(list, 1);

    config::PlayerPrefs prefs;
    prefs.mute = true;  // the test stream is a tone
    prefs.hwdec = QStringLiteral("nvdec");
    prefs.lowLatency = true;
    MpvGlWidget *video = nullptr;
    PlayerController *controller = nullptr;
    if (!url.isEmpty()) {
        video = new MpvGlWidget(buildMpvOptions(prefs));
        row->addWidget(video, 1);
        controller = new PlayerController(video->mpv(), &prefs, &window);
        controller->setDriftChecks(false);
    }
    hideClipped(&window);

    QJsonObject result;
    result.insert(QLatin1String("size"), QJsonArray{window.width(), window.height()});
    result.insert(QLatin1String("hide"), QStringLiteral("region"));
    result.insert(QLatin1String("notches_per_s"), notches);
    result.insert(QLatin1String("video"), video != nullptr);
    result.insert(QLatin1String("screen_hz"), QApplication::primaryScreen()->refreshRate());
    result.insert(QLatin1String("wheel_step_channels_px"), QApplication::wheelScrollLines() * list->verticalScrollBar()->singleStep());
    spin(800);
    if (controller) {
        bool started = false;
        // Disconnected once started: a later restart must not write to this block's flag.
        const QMetaObject::Connection once = QObject::connect(controller, &PlayerController::playbackStarted, [&] { started = true; });
        Stream stream;
        stream.id = 1;
        stream.name = QStringLiteral("Test");
        QElapsedTimer clock;
        clock.start();
        while (!video->hasRenderContext() && clock.elapsed() < 10000)
            spin(20);
        controller->load(stream, url);
        while (!started && clock.elapsed() < 15000)
            spin(20);
        QObject::disconnect(once);
        result.insert(QLatin1String("video_started"), started);
        spin(1500);
    }
    list->verticalScrollBar()->setValue(0);
    underCursor(&window, list);
    spin(800);
    result.insert(QLatin1String("channels_cold"), runScroll(&window, list, secs, notches, 1, video ? video->mpv() : nullptr));
    spin(800);
    result.insert(QLatin1String("channels_warm"), runScroll(&window, list, secs, notches, -1, video ? video->mpv() : nullptr));

    QFile file(QString::fromLocal8Bit(outPath));
    if (!file.open(QIODevice::WriteOnly))
        return 1;
    file.write(QJsonDocument(result).toJson());
    file.close();
    if (controller)
        controller->stop();
    if (video)
        video->shutdown();
    motion::frameClock()->shutdown();
    fflush(nullptr);
    TerminateProcess(GetCurrentProcess(), 0);
    return 0;
}

// ------------------------------------------------------------------- the real window --- //
// The real MainWindow on the scroll data set of tests/compat/local_provider.py, which is what the Python app's scroll bench handed the Python
// window: the same rows, so the numbers compare. Each repaint of the window is timed; this window's delegate isn't instrumented, so delegate_ms,
// rows and flush aren't measured here (-1).
class TimedWindow : public MainWindow {
public:
    using MainWindow::MainWindow;
    std::vector<Frame> *frames = nullptr;
    QScrollBar *bar = nullptr;
    std::function<int()> probe;  // what a frame shows, for an animation: stands in for the scroll bar

protected:
    bool event(QEvent *e) override
    {
        if (!frames || e->type() != QEvent::UpdateRequest)
            return MainWindow::event(e);
        const double t0 = perfSeconds();
        const bool handled = MainWindow::event(e);
        frames->push_back({t0, perfSeconds(), probe ? probe() : bar->value(), -1.0, -1, -1.0});
        return handled;
    }
};

double outCubic(double t)
{
    return 1.0 - std::pow(1.0 - t, 3);
}

double outQuart(double t)
{
    return 1.0 - std::pow(1.0 - t, 4);
}

// New pictures a perfect display shows: refreshes where the position, in whole pixels or 8-bit opacity, changes.
int idealFrames(double durationMs, double distance, double (*ease)(double))
{
    const int n = std::max(1, static_cast<int>(durationMs / 1000.0 * QApplication::primaryScreen()->refreshRate()));
    long last = 0;
    int count = 0;
    for (int i = 1; i <= n; ++i) {
        const long pos = std::lrint(distance * ease(static_cast<double>(i) / n));
        if (pos != last) {
            ++count;
            last = pos;
        }
    }
    return count;
}

// The Python app's scroll bench's run_motion, key for key: trigger(i) every periodMs for secs; probe says what's on screen; ideal is what a perfect
// display shows, per kind of run, as they take turns.
QJsonObject runMotion(TimedWindow *window, int secs, int periodMs, const std::function<void(int)> &trigger, const std::function<int()> &probe,
                      const std::vector<int> &ideal = {})
{
    std::vector<Frame> frames;
    window->probe = probe;
    window->frames = &frames;
    struct Run {
        double start;
        double triggered;
        size_t firstIndex;
        int before;
    };
    std::vector<Run> runs;
    const double end = perfSeconds() + secs;
    for (int i = 0; perfSeconds() < end; ++i) {
        const int before = probe();
        const double start = perfSeconds();
        const size_t firstIndex = frames.size();
        trigger(i);
        const double triggered = perfSeconds();
        spin(periodMs);
        runs.push_back({start, triggered, firstIndex, before});
    }
    window->frames = nullptr;
    window->probe = nullptr;
    std::vector<int> perRun;
    std::vector<double> firstHalf, intervals, firsts, triggers;
    std::vector<Frame> movedAll;
    long idealTotal = 0;
    for (size_t n = 0; n < runs.size(); ++n) {
        const size_t endIndex = n + 1 < runs.size() ? runs[n + 1].firstIndex : frames.size();
        std::vector<Frame> moved;
        int prev = runs[n].before;
        for (size_t k = runs[n].firstIndex; k < endIndex; ++k) {
            if (frames[k].bar != prev) {
                moved.push_back(frames[k]);
                prev = frames[k].bar;
            }
        }
        triggers.push_back((runs[n].triggered - runs[n].start) * 1000.0);
        perRun.push_back(static_cast<int>(moved.size()));
        movedAll.insert(movedAll.end(), moved.begin(), moved.end());
        if (!ideal.empty())
            idealTotal += ideal[n % ideal.size()];
        if (moved.size() < 3)
            continue;
        firsts.push_back((moved[0].end - runs[n].start) * 1000.0);
        for (size_t k = 1; k < moved.size(); ++k)
            intervals.push_back((moved[k].end - moved[k - 1].end) * 1000.0);
        const double half = moved.front().end + (moved.back().end - moved.front().end) / 2;
        std::vector<double> early;
        for (const Frame &f : moved)
            if (f.end <= half)
                early.push_back(f.end);
        if (early.size() > 1 && early.back() > early.front())
            firstHalf.push_back(static_cast<double>(early.size() - 1) / (early.back() - early.front()));
    }
    const auto mean = [](const std::vector<double> &v) { return std::accumulate(v.begin(), v.end(), 0.0) / static_cast<double>(v.size()); };
    const auto median = [](std::vector<double> v) {
        std::sort(v.begin(), v.end());
        const size_t m = v.size() / 2;
        return v.size() % 2 ? v[m] : (v[m - 1] + v[m]) / 2.0;
    };
    const auto r1 = [](double v) { return std::round(v * 10.0) / 10.0; };
    QJsonObject out;
    out.insert(QLatin1String("runs"), static_cast<int>(runs.size()));
    std::vector<double> perRunD(perRun.begin(), perRun.end());
    out.insert(QLatin1String("frames_per_run"), perRunD.empty() ? 0.0 : r1(mean(perRunD)));
    if (!ideal.empty()) {
        out.insert(QLatin1String("ideal_frames_per_run"), r1(static_cast<double>(idealTotal) / std::max<size_t>(1, runs.size())));
        const double sum = std::accumulate(perRunD.begin(), perRunD.end(), 0.0);
        out.insert(QLatin1String("pct_of_ideal"), r1(100.0 * sum / std::max<long>(1, idealTotal)));
    }
    if (!firstHalf.empty())
        out.insert(QLatin1String("fps_first_half"), r1(mean(firstHalf)));
    if (!intervals.empty()) {
        std::sort(intervals.begin(), intervals.end());
        out.insert(QLatin1String("iv_p50_ms"), pct(intervals, 0.5));
        out.insert(QLatin1String("iv_p95_ms"), pct(intervals, 0.95));
        out.insert(QLatin1String("iv_max_ms"), r1(intervals.back()));
    }
    if (!firsts.empty())
        out.insert(QLatin1String("first_frame_ms"), r1(median(firsts)));
    out.insert(QLatin1String("trigger_ms"), r1(median(triggers)));
    if (!movedAll.empty()) {
        std::vector<double> cost;
        for (const Frame &f : movedAll)
            cost.push_back((f.end - f.start) * 1000.0);
        std::sort(cost.begin(), cost.end());
        out.insert(QLatin1String("frame_p50_ms"), pct(cost, 0.5));
        out.insert(QLatin1String("frame_p95_ms"), pct(cost, 0.95));
        out.insert(QLatin1String("frame_max_ms"), r1(cost.back()));
    }
    out.insert(QLatin1String("repaints_total"), static_cast<int>(frames.size()));
    return out;
}

bool waitFor(const std::function<bool()> &condition, int ms)
{
    QElapsedTimer clock;
    clock.start();
    while (clock.elapsed() < ms) {
        if (condition())
            return true;
        spin(20);
    }
    return condition();
}

int g_failed = 0;
void check(const char *name, bool ok, const QString &detail = {});
void pixelCheck(QWidget *top, QWidget *surface, const char *name);

int scrollApp(int argc, char **argv)
{
    const char *outPath = argv[2];
    const QString base = argValue(argc, argv, "--base", {});
    const int secs = argValue(argc, argv, "--secs", QStringLiteral("4")).toInt();
    const double notches = argValue(argc, argv, "--notches", QStringLiteral("12")).toDouble();
    const bool video = argValue(argc, argv, "--video", QStringLiteral("1")) == QLatin1String("1");
    const QStringList only = argValue(argc, argv, "--only",
                                      QStringLiteral("channels,categories,home,rail,favorites,search,guide,fold_home,fold_guide,fold_settings,fold_grid,fold_live,pill,brand,crossfade,nav"))
                                 .split(QLatin1Char(','));

    config::Config cfg = config::loadConfig();
    config::Profile profile{QStringLiteral("Bench"), base, QStringLiteral("u"), QStringLiteral("p")};
    config::saveProfiles({profile});
    cfg.state.activeProfile = profile.name;
    cfg.state.lastStreamId = 0;
    cfg.player.mute = true;  // the test stream is a tone
    // Home's shelves and the Favorites page: a user who has been at it for a while.
    const auto saved = [&base](int n) {
        return QJsonObject{{QLatin1String("id"), n + 1},
                           {QLatin1String("name"), QStringLiteral("Channel number %1%2").arg(n + 1).arg(n % 7 == 0 ? QStringLiteral(" 4K") : n % 3 == 0 ? QStringLiteral(" HD") : QString())},
                           {QLatin1String("category"), QStringLiteral("AR | Category number 0")},
                           {QLatin1String("icon"), QStringLiteral("%1/img/%2.png").arg(base).arg(n)},
                           {QLatin1String("epg_id"), QStringLiteral("e%1").arg(n)},
                           {QLatin1String("kind"), QStringLiteral("live")},
                           {QLatin1String("num"), n + 1},
                           {QLatin1String("category_id"), QStringLiteral("0")}};
    };
    QJsonArray recent;
    for (int n = 0; n < 12; ++n) {
        QJsonObject row = saved(n);
        row.insert(QLatin1String("watched_at"), appclock::nowSecs() - n * 3600);
        recent.append(row);
    }
    config::saveRecent(profile.name, recent);
    QJsonArray favorites;
    for (int n = 100; n < 160; ++n)
        favorites.append(saved(n));
    config::saveFavorites(profile.name, favorites);
    auto client = std::make_shared<xtream::XtreamClient>(base, profile.username, profile.password);

    TimedWindow window(&cfg, client);
    window.resize(1920, 1040);
    window.move(0, 0);
    hideClipped(&window);

    QJsonObject result;
    result.insert(QLatin1String("size"), QJsonArray{window.width(), window.height()});
    result.insert(QLatin1String("hide"), QStringLiteral("region"));
    result.insert(QLatin1String("notches_per_s"), notches);
    result.insert(QLatin1String("video"), video);
    result.insert(QLatin1String("screen_hz"), QApplication::primaryScreen()->refreshRate());
    result.insert(QLatin1String("wheel_step_channels_px"), QApplication::wheelScrollLines() * window.channelList()->verticalScrollBar()->singleStep());

    spin(800);
    window.showCategories();
    spin(200);
    window.openCategory(QStringLiteral("0"));
    if (!waitFor([&] { return window.channelList()->count() == 800; }, 15000))
        result.insert(QLatin1String("error"), QStringLiteral("channels never listed"));
    spin(600);
    MpvClient *mpv = video ? window.videoWidget()->mpv() : nullptr;
    if (video && !window.channels().isEmpty()) {
        bool started = false;
        // Disconnected once started: the scenes after this restart playback, and must not write to this block's flag.
        const QMetaObject::Connection once = QObject::connect(window.controller(), &PlayerController::playbackStarted, &window, [&] { started = true; });
        window.playStream(window.channels().first());
        result.insert(QLatin1String("video_started"), waitFor([&] { return started; }, 15000));
        QObject::disconnect(once);
        spin(1500);
    }
    window.controller()->setDriftChecks(false);

    if (only.contains(QStringLiteral("channels"))) {
        QListWidget *list = window.channelList();
        list->verticalScrollBar()->setValue(0);
        underCursor(&window, list);
        spin(800);  // the first screen's logos and EPG
        result.insert(QLatin1String("channels_cold"), runScroll(&window, list, secs, notches, 1, mpv));  // rows seen for the first time
        spin(800);
        result.insert(QLatin1String("channels_warm"), runScroll(&window, list, secs, notches, -1, mpv));  // back over the same rows
        pixelCheck(&window, list->viewport(), "the real channel list: the moved pixels equal a full repaint");
        list->verticalScrollBar()->setValue(0);
    }
    if (only.contains(QStringLiteral("categories"))) {
        window.showCategories();
        spin(300);
        QListWidget *grid = window.categoryGrid()->list();
        grid->verticalScrollBar()->setValue(0);
        underCursor(&window, grid);
        spin(300);
        result.insert(QLatin1String("categories"), runScroll(&window, grid, secs, notches, 1, mpv));
        pixelCheck(&window, grid->viewport(), "the real category grid: the moved pixels equal a full repaint");
    }

    // Home and its pages
    HomePageProbe home(window.homePage());
    const auto onPage = [&](int index, int waitMs = 500) {
        home.showPage(index);
        spin(waitMs);
    };
    const auto toHome = [&] {
        window.showHome();
        spin(400);
    };
    const QStringList pageScenes{QStringLiteral("home"), QStringLiteral("rail"), QStringLiteral("favorites"), QStringLiteral("search"), QStringLiteral("guide"),
                                 QStringLiteral("fold_home"), QStringLiteral("fold_guide"), QStringLiteral("fold_settings"), QStringLiteral("pill"),
                                 QStringLiteral("brand"), QStringLiteral("crossfade"), QStringLiteral("nav")};
    if (std::any_of(pageScenes.begin(), pageScenes.end(), [&](const QString &s) { return only.contains(s); })) {
        window.loadSearchIndex();
        waitFor([&] { return window.hasSearchIndex(); }, 15000);
        toHome();
        waitFor([&] { return home.dashTilesLoaded(); }, 15000);  // the tiles' logos land
        spin(300);
        result.insert(QLatin1String("home_tiles"), home.tileCounts());
    }
    if (only.contains(QStringLiteral("home"))) {
        QScrollArea *dash = home.dash();
        dash->verticalScrollBar()->setValue(0);
        underCursor(&window, dash);
        spin(300);
        result.insert(QLatin1String("home"), runScroll(&window, dash, secs, notches, 1, mpv));
        dash->verticalScrollBar()->setValue(0);
    }
    if (only.contains(QStringLiteral("rail"))) {
        QScrollArea *rail = home.favRow();
        rail->horizontalScrollBar()->setValue(0);
        underCursor(&window, rail);
        spin(300);
        result.insert(QLatin1String("rail"), runScroll(&window, rail, secs, notches, 1, mpv, true));
        rail->horizontalScrollBar()->setValue(0);
    }
    if (only.contains(QStringLiteral("favorites"))) {
        onPage(2);
        waitFor([&] { return home.favTilesLoaded(); }, 15000);
        QScrollArea *scroll = home.favScroll();
        scroll->verticalScrollBar()->setValue(0);
        underCursor(&window, scroll);
        spin(300);
        result.insert(QLatin1String("favorites"), runScroll(&window, scroll, secs, notches, 1, mpv));
        scroll->verticalScrollBar()->setValue(0);
    }
    if (only.contains(QStringLiteral("search"))) {
        onPage(3);
        home.setSearchFilter(QStringLiteral("channel"));
        home.searchInput()->setText(QStringLiteral("channel"));
        home.runSearch();
        spin(800);
        QScrollArea *scroll = home.resultsScroll();
        underCursor(&window, scroll);
        spin(300);
        result.insert(QLatin1String("search"), runScroll(&window, scroll, secs, notches, 1, mpv));
        home.searchInput()->clear();
        home.setSearchFilter(QStringLiteral("all"));
    }
    if (only.contains(QStringLiteral("guide"))) {
        home.openGuide();
        waitFor([&] { return home.guideReady(); }, 15000);
        spin(800);
        QScrollArea *scroll = home.guideScroll();
        scroll->verticalScrollBar()->setValue(0);
        underCursor(&window, scroll);
        spin(500);
        result.insert(QLatin1String("guide_cold"), runScroll(&window, scroll, secs, notches, 1, mpv));  // rows seen for the first time
        spin(800);
        result.insert(QLatin1String("guide_warm"), runScroll(&window, scroll, secs, notches, -1, mpv));  // back over the same rows
        scroll->verticalScrollBar()->setValue(0);
    }
    const std::vector<int> foldIdeal{idealFrames(260, 232 - 62, outCubic)};
    const auto runFold = [&] {
        QJsonObject out = runMotion(&window, secs, 480, [&](int) { home.collapseClicked(); }, [&] { return home.sidebarWidthNow(); }, foldIdeal);
        if (home.collapsed()) {  // back to how it started
            home.collapseClicked();
            spin(400);
        }
        return out;
    };
    if (only.contains(QStringLiteral("fold_home"))) {
        toHome();
        result.insert(QLatin1String("fold_home"), runFold());
    }
    if (only.contains(QStringLiteral("fold_guide"))) {
        onPage(5, 800);
        result.insert(QLatin1String("fold_guide"), runFold());
    }
    if (only.contains(QStringLiteral("fold_settings"))) {
        onPage(4);
        result.insert(QLatin1String("fold_settings"), runFold());
    }
    if (only.contains(QStringLiteral("pill"))) {
        toHome();
        const int distance = std::abs(home.nav("home")->y() - home.nav("search")->y());
        result.insert(QLatin1String("pill"), runMotion(&window, secs, 360, [&](int i) { home.pillGlideTo(i % 2 == 0 ? "search" : "home"); },
                                                       [&] { return home.pillY(); }, {idealFrames(210, distance, outQuart)}));
        home.pillGlideTo("home");
        spin(300);
    }
    if (only.contains(QStringLiteral("brand"))) {
        toHome();
        result.insert(QLatin1String("brand"), runMotion(&window, secs, 360, [&](int) { home.brandFadeIn(); }, [&] { return home.brandLevel(); },
                                                        {idealFrames(240, 255, outCubic)}));
        spin(300);
    }
    if (only.contains(QStringLiteral("crossfade"))) {
        toHome();
        result.insert(QLatin1String("crossfade"), runMotion(&window, secs, 360, [&](int i) { home.showPage(i % 2 == 0 ? 4 : 0); },
                                                            [&] { return home.fadeLevel(); }, {idealFrames(150, 255, outCubic)}));
        toHome();
    }
    if (only.contains(QStringLiteral("nav"))) {
        toHome();
        result.insert(QLatin1String("nav"), runMotion(&window, secs, 480, [&](int i) { home.clickNav(i % 2 == 0 ? "settings" : "home"); },
                                                      [&] { return home.pillY() * 1000 + home.fadeLevel(); }));
        toHome();
    }
    if (only.contains(QStringLiteral("fold_grid"))) {
        window.showCategories();
        spin(600);
        result.insert(QLatin1String("fold_grid"), runFold());
    }
    if (only.contains(QStringLiteral("fold_live"))) {  // last: it needs the video on screen
        window.showPlayer();
        spin(1000);
        result.insert(QLatin1String("fold_live"), runFold());
    }
    result.insert(QLatin1String("checks_failed"), g_failed);

    QFile file(QString::fromLocal8Bit(outPath));
    if (!file.open(QIODevice::WriteOnly))
        return 1;
    file.write(QJsonDocument(result).toJson());
    file.close();
    window.controller()->stop();
    window.videoWidget()->shutdown();
    motion::frameClock()->shutdown();
    fflush(nullptr);
    TerminateProcess(GetCurrentProcess(), 0);
    return 0;
}

// The real window for a long time: a channel switch every 30 s through the list, a scroll, and every tenth switch another category. What a
// leak or a crash in the window's own code would show: memory, handles and GDI and USER objects over time.
int soakApp(int argc, char **argv)
{
    const char *outPath = argv[2];
    const QString base = argValue(argc, argv, "--base", {});
    const int minutes = argValue(argc, argv, "--minutes", QStringLiteral("10")).toInt();

    config::Config cfg = config::loadConfig();
    config::Profile profile{QStringLiteral("Soak"), base, QStringLiteral("u"), QStringLiteral("p")};
    config::saveProfiles({profile});
    cfg.state.activeProfile = profile.name;
    cfg.state.lastStreamId = 0;
    cfg.player.mute = true;  // the test stream is a tone
    auto client = std::make_shared<xtream::XtreamClient>(base, profile.username, profile.password);
    MainWindow window(&cfg, client);
    window.resize(1600, 900);
    hideClipped(&window);
    spin(800);
    window.showCategories();
    window.openCategory(QStringLiteral("665"));
    waitFor([&] { return window.channelList()->count() > 0; }, 15000);

    int switches = 0;
    int started = 0;
    QObject::connect(window.controller(), &PlayerController::playbackStarted, &window, [&] { ++started; });
    const auto zap = [&] {
        if (switches > 0 && switches % 10 == 0)
            window.openCategory(switches % 20 == 0 ? QStringLiteral("665") : QStringLiteral("700"));
        if (window.channelList()->count() > 0 && !window.channels().isEmpty()) {
            window.zap(1);
            wheel(window.channelList(), -120);
        }
        ++switches;
    };
    if (!window.channels().isEmpty())
        window.playStream(window.channels().first());
    QElapsedTimer clock;
    clock.start();
    QJsonArray samples;
    const auto sample = [&] {
        PROCESS_MEMORY_COUNTERS_EX counters{};
        GetProcessMemoryInfo(GetCurrentProcess(), reinterpret_cast<PROCESS_MEMORY_COUNTERS *>(&counters), sizeof(counters));
        DWORD handles = 0;
        GetProcessHandleCount(GetCurrentProcess(), &handles);
        samples.append(QJsonObject{{QLatin1String("t_s"), static_cast<double>(clock.elapsed()) / 1000.0},
                                   {QLatin1String("private_mb"), static_cast<double>(counters.PrivateUsage) / 1048576.0},
                                   {QLatin1String("handles"), static_cast<qint64>(handles)},
                                   {QLatin1String("gdi"), static_cast<qint64>(GetGuiResources(GetCurrentProcess(), GR_GDIOBJECTS))},
                                   {QLatin1String("user"), static_cast<qint64>(GetGuiResources(GetCurrentProcess(), GR_USEROBJECTS))}});
    };
    QTimer switcher;
    switcher.setInterval(30000);
    QObject::connect(&switcher, &QTimer::timeout, zap);
    switcher.start();
    QTimer sampler;
    sampler.setInterval(30000);
    QObject::connect(&sampler, &QTimer::timeout, sample);
    sampler.start();
    spin(minutes * 60000);
    sample();
    QJsonObject result{{QLatin1String("switches"), switches}, {QLatin1String("started"), started}, {QLatin1String("samples"), samples}};
    QFile file(QString::fromLocal8Bit(outPath));
    if (!file.open(QIODevice::WriteOnly))
        return 1;
    file.write(QJsonDocument(result).toJson());
    file.close();
    window.controller()->stop();
    window.videoWidget()->shutdown();
    motion::frameClock()->shutdown();
    fflush(nullptr);
    TerminateProcess(GetCurrentProcess(), 0);
    return 0;
}

// The Python app's GPU bench's OSD measurement on the real window: the OSD and now-playing card kept up over a playing 4K stream, counting the
// main window's repaints that cover nearly the whole video area. A raster update landing inside a video frame's repaint makes Qt repaint every
// overlay on the video: it must stay at 0. Then the same with the channel list scrolling, a number to compare, not a gate.
class FullAreaCounter : public QObject {
public:
    QWidget *window = nullptr;
    QWidget *video = nullptr;
    int fullArea = 0;
    QHash<QString, int> paints;

protected:
    bool eventFilter(QObject *watched, QEvent *event) override
    {
        if (event->type() != QEvent::Paint)
            return false;
        auto *widget = qobject_cast<QWidget *>(watched);
        if (!widget)
            return false;
        paints[QString::fromLatin1(widget->metaObject()->className()) + QLatin1Char('#') + widget->objectName()] += 1;
        if (widget == window) {
            // Coverage, not the bounding box: two small far-apart dirty rects in one repaint aren't a full-area repaint.
            const QRect area(video->mapTo(window, QPoint(0, 0)), video->size());
            qint64 left = 0;
            for (const QRect &r : QRegion(area).subtracted(static_cast<QPaintEvent *>(event)->region()))
                left += static_cast<qint64>(r.width()) * r.height();
            if (left < 0.1 * area.width() * area.height())
                ++fullArea;
        }
        return false;
    }
};

int osdApp(int argc, char **argv)
{
    const char *outPath = argv[2];
    const QString base = argValue(argc, argv, "--base", {});
    const QString media = argValue(argc, argv, "--media", {});
    const int secs = argValue(argc, argv, "--secs", QStringLiteral("12")).toInt();

    config::Config cfg = config::loadConfig();
    config::Profile profile{QStringLiteral("Bench"), base, QStringLiteral("u"), QStringLiteral("p")};
    config::saveProfiles({profile});
    cfg.state.activeProfile = profile.name;
    cfg.state.lastStreamId = 0;
    cfg.player.mute = true;
    cfg.player.hwdec = QStringLiteral("nvdec");
    auto client = std::make_shared<xtream::XtreamClient>(base, profile.username, profile.password);
    MainWindow window(&cfg, client);
    window.resize(1600, 900);
    window.move(0, 0);
    hideClipped(&window);
    spin(800);
    window.showCategories();
    window.openCategory(QStringLiteral("665"));
    waitFor([&] { return window.channelList()->count() > 0; }, 15000);
    window.showPlayer();
    spin(300);

    // The 4K file in place of the stand-in's stream, as the Python app's GPU bench played it.
    bool started = false;
    QObject::connect(window.controller(), &PlayerController::playbackStarted, &window, [&] { started = true; });
    Stream stream = window.channels().value(0);
    window.controller()->load(stream, media);
    QJsonObject result{{QLatin1String("video_started"), waitFor([&] { return started; }, 20000)}};
    window.controller()->setDriftChecks(false);
    spin(2000);

    FullAreaCounter counter;
    counter.window = &window;
    counter.video = window.videoWidget();
    VideoContainer *vc = window.videoContainer();
    QTimer keep;
    keep.setInterval(250);
    QObject::connect(&keep, &QTimer::timeout, vc, &VideoContainer::showOsd);
    vc->showOsd();
    keep.start();
    spin(600);
    qApp->installEventFilter(&counter);
    QElapsedTimer clock;
    clock.start();
    spin(secs * 1000 / 2);
    const double elapsed = static_cast<double>(clock.elapsed()) / 1000.0;
    qApp->removeEventFilter(&counter);
    result.insert(QLatin1String("osd_full_area_repaints_per_s"), std::round(counter.fullArea / elapsed * 10.0) / 10.0);
    result.insert(QLatin1String("osd_visible"), vc->osd->isVisible());
    QJsonObject perWidget;
    for (auto it = counter.paints.constBegin(); it != counter.paints.constEnd(); ++it)
        perWidget.insert(it.key(), std::round(it.value() / elapsed * 10.0) / 10.0);
    result.insert(QLatin1String("osd_paint_events_per_s"), perWidget);

    // Busy: the channel list scrolls under the OSD meanwhile.
    counter.fullArea = 0;
    counter.paints.clear();
    vc->showOsd();
    int direction = 1;
    QTimer scroller;
    scroller.setTimerType(Qt::PreciseTimer);
    scroller.setInterval(83);
    QObject::connect(&scroller, &QTimer::timeout, [&] {
        QScrollBar *bar = window.channelList()->verticalScrollBar();
        if (bar->value() >= bar->maximum())
            direction = -1;
        else if (bar->value() <= bar->minimum())
            direction = 1;
        wheel(window.channelList(), -120 * direction);
    });
    scroller.start();
    qApp->installEventFilter(&counter);
    clock.restart();
    spin(secs * 1000 / 4);
    const double busy = static_cast<double>(clock.elapsed()) / 1000.0;
    qApp->removeEventFilter(&counter);
    scroller.stop();
    keep.stop();
    result.insert(QLatin1String("osd_busy_full_area_repaints_per_s"), std::round(counter.fullArea / busy * 10.0) / 10.0);

    QFile file(QString::fromLocal8Bit(outPath));
    if (!file.open(QIODevice::WriteOnly))
        return 1;
    file.write(QJsonDocument(result).toJson());
    file.close();
    window.controller()->stop();
    window.videoWidget()->shutdown();
    motion::frameClock()->shutdown();
    fflush(nullptr);
    TerminateProcess(GetCurrentProcess(), 0);
    return 0;
}

// ------------------------------------------------------------------------------ the checks --- //

void check(const char *name, bool ok, const QString &detail)
{
    printf("%s  %s%s\n", ok ? "ok  " : "FAIL", name, ok || detail.isEmpty() ? "" : qPrintable(QStringLiteral("  (%1)").arg(detail)));
    fflush(stdout);
    if (!ok)
        ++g_failed;
}

QImage inStore(QWidget *top, QWidget *widget)
{
    auto *store = dynamic_cast<QImage *>(top->backingStore()->paintDevice());
    if (!store)
        return {};
    return store->copy(QRect(widget->mapTo(top, QPoint(0, 0)), widget->size()));
}

class PaintCounter : public QObject {
public:
    int paints = 0;

protected:
    bool eventFilter(QObject *, QEvent *event) override
    {
        if (event->type() == QEvent::Paint)
            ++paints;
        return false;
    }
};

void pixelCheck(QWidget *top, QWidget *surface, const char *name)
{
    spin(700);  // the glide lands, then the hover settles
    const QImage moved = inStore(top, surface);
    // What a viewport shows may be all its opaque child's: an update of the viewport then repaints nothing at all, and the two
    // pictures would match whatever the scroll did. So the child gets the update too, and the repaints are counted.
    PaintCounter repainted;
    QList<QWidget *> painted = surface->findChildren<QWidget *>(Qt::FindDirectChildrenOnly);
    painted << surface;
    for (QWidget *w : painted) {
        w->installEventFilter(&repainted);
        w->update();
    }
    spin(100);
    for (QWidget *w : painted)
        w->removeEventFilter(&repainted);
    const QImage fresh = inStore(top, surface);
    QString detail = QStringLiteral("%1 repaints").arg(repainted.paints);
    if (!moved.isNull() && moved.size() == fresh.size() && moved != fresh) {
        int differing = 0;
        QRect box;
        for (int y = 0; y < moved.height(); ++y)
            for (int x = 0; x < moved.width(); ++x)
                if (moved.pixel(x, y) != fresh.pixel(x, y)) {
                    ++differing;
                    box |= QRect(x, y, 1, 1);
                }
        detail += QStringLiteral(", %1 px differ in %2,%3 %4x%5").arg(differing).arg(box.x()).arg(box.y()).arg(box.width()).arg(box.height());
        const QString dir = qEnvironmentVariable("IPTV_BENCH_DIFF_DIR");
        if (!dir.isEmpty()) {
            moved.save(dir + QStringLiteral("/moved.png"));
            fresh.save(dir + QStringLiteral("/fresh.png"));
        }
    }
    check(name, !moved.isNull() && repainted.paints > 0 && moved == fresh, detail);
}

int checks()
{
    motion::FrameClock *clock = motion::frameClock();
    QMainWindow window;
    window.resize(1500, 800);
    window.move(0, 0);
    auto *root = new QWidget;
    root->setObjectName(QStringLiteral("Root"));
    window.setCentralWidget(root);
    auto *rootRow = new QHBoxLayout(root);
    rootRow->setContentsMargins(0, 0, 0, 0);
    auto *chan = new FastList(theme::SURFACE_DEEP, kRowPitch);
    auto *chanRows = new RowDelegate;
    chanRows->setParent(chan);
    chan->setItemDelegate(chanRows);
    fillList(chan);
    rootRow->addWidget(chan, 1);

    // A page: an opaque scrolled area, with a rail in it.
    auto *stack = new QStackedWidget;
    rootRow->addWidget(stack, 2);
    auto *page = new QScrollArea;
    page->setWidgetResizable(true);
    page->setFrameShape(QFrame::NoFrame);
    auto *pageContent = new SolidContent(theme::APP_BG);
    auto *pageCol = new QVBoxLayout(pageContent);
    auto *rail = new QScrollArea;
    rail->setFixedHeight(180);
    rail->setFrameShape(QFrame::NoFrame);
    auto *railContent = new SolidContent(theme::APP_BG);
    auto *railRow = new QHBoxLayout(railContent);
    for (int i = 0; i < 30; ++i) {
        auto *card = new QLabel(QStringLiteral("Card %1").arg(i));
        card->setFixedSize(200, 150);
        card->setAlignment(Qt::AlignCenter);
        railRow->addWidget(card);
    }
    rail->setWidget(railContent);
    RowPaddles *paddles = attachRowPaddles(rail, 208);
    motion::installSmoothScroll(rail, Qt::Horizontal);
    pageCol->addWidget(rail);
    for (int i = 0; i < 60; ++i)
        pageCol->addWidget(new QLabel(QStringLiteral("A line of the page, number %1").arg(i)));
    page->setWidget(pageContent);
    motion::installSmoothScroll(page);
    stack->addWidget(page);
    auto *other = new SolidContent(theme::SURFACE);
    new QVBoxLayout(other);
    other->layout()->addWidget(new QLabel(QStringLiteral("The other page")));
    stack->addWidget(other);
    hideClipped(&window);
    spin(500);

    QScrollBar *bar = chan->verticalScrollBar();
    const int step = QApplication::wheelScrollLines() * bar->singleStep();
    const auto idle = [clock] { return clock->parked(); };

    // ---------------------------------------------------------------- the frame clock
    wheel(chan, -120);
    check("a glide wakes the clock", !idle());
    spin(500);
    check("a notch lands exactly one step on", bar->value() == step, QString::number(bar->value()));
    check("the clock parks when the glide ends", idle());

    for (int i = 0; i < 5; ++i) {
        wheel(chan, -120);
        spin(30);
    }
    spin(500);
    check("quick notches add up", bar->value() == 6 * step, QString::number(bar->value()));

    wheel(chan, -120);
    spin(40);
    bar->setValue(0);
    check("moving the bar by hand stops the glide", idle());
    spin(120);
    check("...and the glide stays stopped", bar->value() == 0, QString::number(bar->value()));

    wheel(chan, -120);
    spin(40);
    emit bar->sliderPressed();
    check("grabbing the handle stops the glide", idle());
    bar->setValue(0);

    bar->setValue(bar->maximum() - 10);
    spin(50);
    wheel(chan, -120);
    spin(450);
    check("a glide stops at the end of the list", bar->value() == bar->maximum() && idle(), QString::number(bar->value()));
    bar->setValue(0);

    {
        auto *doomed = new FastList(theme::APP_BG, 40);
        for (int i = 0; i < 200; ++i)
            doomed->addItem(QString::number(i));
        doomed->resize(300, 300);
        QScrollBar *doomedBar = doomed->verticalScrollBar();
        doomedBar->setRange(0, 5000);
        motion::animateBar(doomedBar, 4000);
        check("a glide on a list about to be deleted is running", !idle());
        delete doomed;
        spin(60);
        check("deleting a list mid-glide is survived", idle());
    }

    bar->setValue(500);
    motion::animateBar(bar, 2000, 200);
    spin(60);
    const int mid = bar->value();
    check("animate_bar glides", mid > 500 && mid < 2000, QString::number(mid));
    spin(300);
    check("animate_bar lands", bar->value() == 2000, QString::number(bar->value()));
    bar->setValue(0);

    bool scrollingOn = false;
    bool scrollingOff = false;
    const QMetaObject::Connection watch = QObject::connect(clock, &motion::FrameClock::scrolling, [&](bool active) { (active ? scrollingOn : scrollingOff) = true; });
    wheel(chan, -120);
    spin(500);
    QObject::disconnect(watch);
    check("the clock says when a bar glides, and when it lands", scrollingOn && scrollingOff);
    bar->setValue(0);

    // -------------------------------------------------------------------- ClockAnimation
    {
        QList<double> values;
        int finished = 0;
        auto *animation = new motion::ClockAnimation(
            &window, 120, [&](double v) { values << v; }, [&] { ++finished; });
        animation->start(0.0, 10.0);
        check("a clock animation runs", animation->running() && !idle());
        spin(300);
        check("...lands exactly on its end value", !values.isEmpty() && values.last() == 10.0, QString::number(values.isEmpty() ? -1 : values.last()));
        check("...finishes once", finished == 1, QString::number(finished));
        check("...in many steps", values.size() > 20, QString::number(values.size()));
        check("...and the clock parks", idle());
        const qsizetype before = values.size();
        animation->start(0.0, 1.0);
        spin(30);
        animation->stop();
        const qsizetype stoppedAt = values.size();
        spin(150);
        check("stop() stops it, calling neither callback", values.size() == stoppedAt && finished == 1 && stoppedAt >= before);
        delete animation;
    }
    {
        auto *owner = new QWidget(&window);
        auto *animation = new motion::ClockAnimation(owner, 500, [](double) {});
        animation->start();
        delete owner;
        spin(60);
        check("deleting what moves is survived", idle());
    }

    // ------------------------------------------------------------------------- the list
    for (int i = 0; i < 6; ++i) {
        wheel(chan, -120);
        spin(40);
    }
    pixelCheck(&window, chan->viewport(), "channels: the moved pixels equal a full repaint");

    chan->setCurrentRow(150);
    chan->scrollToItem(chan->item(150), QAbstractItemView::PositionAtCenter);
    spin(100);
    check("scrollToItem still works", chan->visualItemRect(chan->item(150)).intersects(chan->viewport()->rect()));
    pixelCheck(&window, chan->viewport(), "after scrollToItem: the moved pixels equal a full repaint");

    // Two rows repainted far apart, with a scroll in between: runs of rows, no row painted twice.
    chan->update(chan->indexAt(QPoint(5, 5)));
    wheel(chan, -120);
    spin(40);
    chan->update(chan->indexAt(chan->viewport()->rect().center()));
    spin(60);
    pixelCheck(&window, chan->viewport(), "rows repainted mid-scroll: the moved pixels equal a full repaint");

    {
        int settled = 0;
        const QMetaObject::Connection c = QObject::connect(chan, &FastList::settled, [&] { ++settled; });
        wheel(chan, -120);
        spin(40);
        wheel(chan, -120);
        spin(700);
        QObject::disconnect(c);
        check("the list says once when it has stopped moving", settled == 1, QString::number(settled));
    }

    {
        // The bar repaints only when a step moves its handle to another pixel.
        PaintCounter counter;
        auto *listBar = qobject_cast<SolidScrollBar *>(chan->verticalScrollBar());
        check("the list's bar is the solid one", listBar != nullptr);
        check("the solid bar stays opaque after polishing", listBar && listBar->testAttribute(Qt::WA_OpaquePaintEvent));
        if (listBar) {
            listBar->installEventFilter(&counter);
            const int start = listBar->value();
            for (int i = 1; i <= 60; ++i) {
                listBar->setValue(start + i);
                QCoreApplication::sendPostedEvents(nullptr, QEvent::UpdateRequest);
            }
            spin(50);
            listBar->removeEventFilter(&counter);
            check("the bar repaints a fraction of the steps", counter.paints < 10, QString::number(counter.paints));
        }
    }

    // The real mouse is the user's: an attempt only counts if it stayed still.
    {
        QWidget *vp = chan->viewport();
        bool stayedStill = false;
        for (int attempt = 0; attempt < 8 && !stayedStill; ++attempt) {
            window.move(QCursor::pos() - vp->mapTo(&window, vp->rect().center()));
            spin(120);
            vp->setAttribute(Qt::WA_UnderMouse, true);  // the window is clipped to one pixel, so Qt never saw the mouse enter it
            const QPoint mouse = QCursor::pos();
            chanRows->hovered = -1;
            for (int i = 0; i < 3; ++i) {
                wheel(chan, -120);
                spin(40);
            }
            spin(600);  // the glide, and the hover settling
            vp->update();
            spin(60);
            if (QCursor::pos() == mouse) {
                stayedStill = true;
                const int under = chan->indexAt(vp->mapFromGlobal(mouse)).row();
                check("the row under a still mouse gets its hover look when the list stops", chanRows->hovered == under && under >= 0,
                      QStringLiteral("hover %1 under the mouse %2").arg(chanRows->hovered).arg(under));
            }
        }
        if (!stayedStill) {
            printf("skip  the row under a still mouse gets its hover look when the list stops  (the mouse never stayed still)\n");
            fflush(stdout);
        }
        vp->setAttribute(Qt::WA_UnderMouse, false);
        bar->setValue(0);
        window.move(0, 0);
        spin(50);
    }

    // ---------------------------------------------------------------------- pages, rails
    check("what a page scrolls is opaque", pageContent->testAttribute(Qt::WA_OpaquePaintEvent));
    for (int i = 0; i < 4; ++i) {
        wheel(page, -120);
        spin(40);
    }
    pixelCheck(&window, page->viewport(), "a page: the moved pixels equal a full repaint");
    page->verticalScrollBar()->setValue(0);
    spin(60);

    QScrollBar *railBar = rail->horizontalScrollBar();
    const auto paddleX = [&](const char *which) {
        const QList<QAbstractButton *> buttons = railContent->findChildren<QAbstractButton *>(QStringLiteral("RowPaddle"), Qt::FindDirectChildrenOnly);
        return buttons.value(qstrcmp(which, "left") == 0 ? 0 : 1)->mapTo(rail->viewport(), QPoint(0, 0)).x();
    };
    const int rightBefore = paddleX("right");
    motion::animateBar(railBar, 900, 150);
    spin(40);
    const int rightMid = paddleX("right");
    spin(300);
    check("a rail glides", railBar->value() == 900, QString::number(railBar->value()));
    check("a rail's paddles stay put on screen as it moves", rightBefore == rightMid && rightMid == paddleX("right"));
    pixelCheck(&window, rail->viewport(), "a rail: the moved pixels equal a full repaint");
    motion::animateBar(railBar, 0, 0);
    spin(50);
    paddles->page(1);
    const int paged = motion::scrollTarget(railBar);
    paddles->page(1);
    check("paddle clicks accumulate", motion::scrollTarget(railBar) > paged, QString::number(motion::scrollTarget(railBar)));
    spin(400);
    motion::animateBar(railBar, 0, 0);

    // ---------------------------------------------------------------------- the page fade
    check("a picture has the widget's size", motion::snapshot(page).deviceIndependentSize().toSize() == page->size());
    motion::crossfade(stack, 1);
    check("a page switch is current at once", stack->currentIndex() == 1);
    QWidget *fade = stack->findChild<QWidget *>(QStringLiteral("motion_crossfade"), Qt::FindDirectChildrenOnly);
    check("...under something opaque, so it doesn't repaint", fade && fade->testAttribute(Qt::WA_OpaquePaintEvent));
    spin(30);
    motion::crossfade(stack, 0);
    check("a switch during a fade ends that fade, on the last page", stack->currentIndex() == 0);
    spin(300);
    check("the fade is gone when it ends", !stack->findChild<QWidget *>(QStringLiteral("motion_crossfade"), Qt::FindDirectChildrenOnly));
    motion::crossfade(stack, 1);
    spin(30);
    window.resize(1400, 780);
    spin(60);
    check("resizing during a fade ends it", !stack->findChild<QWidget *>(QStringLiteral("motion_crossfade"), Qt::FindDirectChildrenOnly));
    window.resize(1500, 800);
    motion::crossfade(stack, 0, 150, false);
    check("a fade asked not to is a plain switch", stack->currentIndex() == 0 && !stack->findChild<QWidget *>(QStringLiteral("motion_crossfade"), Qt::FindDirectChildrenOnly));
    spin(100);
    check("the clock is parked at the end", idle());

    printf("%s\n", g_failed == 0 ? "ALL OK" : "FAILED");
    fflush(stdout);
    const int code = g_failed == 0 ? 0 : 1;
    motion::frameClock()->shutdown();
    TerminateProcess(GetCurrentProcess(), static_cast<UINT>(code));
    return code;
}


// ----------------------------------------------------------------------------- window snap --- //
// The frameless window snaps like any other (frameless::setSnappable): Aero Snap's styles are on while it may snap and off while it may
// not, no frame shows for them, Qt's geometry stays the window's, and a maximize stops at the taskbar. The window is invisible
// (hideClipped) and never activated; the drag itself needs a real mouse, so that part is for a person to try.
class SnapWindow : public QMainWindow {
public:
    bool snappable = true;

protected:
    void showEvent(QShowEvent *event) override
    {
        QMainWindow::showEvent(event);
        frameless::setSnappable(this, snappable);
    }
    bool nativeEvent(const QByteArray &type, void *message, qintptr *result) override
    {
        return frameless::handleMessage(message, result, snappable) || QMainWindow::nativeEvent(type, message, result);
    }
};

int snapChecks()
{
    SnapWindow window;
    window.setWindowFlag(Qt::FramelessWindowHint, true);
    window.setMinimumSize(900, 580);
    window.setCentralWidget(new QWidget);
    window.resize(1200, 700);
    window.move(80, 60);
    hideClipped(&window);
    spin(100);
    const auto hwnd = [&window] { return reinterpret_cast<HWND>(window.winId()); };
    const auto style = [&hwnd] { return static_cast<DWORD>(GetWindowLongPtrW(hwnd(), GWL_STYLE)); };
    const DWORD snapStyles = WS_THICKFRAME | WS_CAPTION | WS_MAXIMIZEBOX;
    check("the snap styles are on", (style() & snapStyles) == snapStyles, QString::number(style(), 16));

    const auto frameAndGeometry = [&](const char *when) {
        RECT win{};
        RECT client{};
        GetWindowRect(hwnd(), &win);
        GetClientRect(hwnd(), &client);
        check(qPrintable(QStringLiteral("no frame shows: the client is the whole window (%1)").arg(QLatin1String(when))),
              client.right == win.right - win.left && client.bottom == win.bottom - win.top,
              QStringLiteral("window %1x%2, client %3x%4").arg(win.right - win.left).arg(win.bottom - win.top).arg(client.right).arg(client.bottom));
        POINT origin{0, 0};
        ClientToScreen(hwnd(), &origin);
        const qreal dpr = window.devicePixelRatioF();
        const QPoint at = window.mapToGlobal(QPoint(0, 0));
        const bool same = qAbs(origin.x - qRound(at.x() * dpr)) <= 1 && qAbs(origin.y - qRound(at.y() * dpr)) <= 1
                          && qAbs(client.right - qRound(window.width() * dpr)) <= 1 && qAbs(client.bottom - qRound(window.height() * dpr)) <= 1;
        check(qPrintable(QStringLiteral("Qt's geometry is the window's (%1)").arg(QLatin1String(when))), same,
              QStringLiteral("native %1,%2 %3x%4; Qt %5,%6 %7x%8 at dpr %9").arg(origin.x).arg(origin.y).arg(client.right).arg(client.bottom)
                  .arg(at.x()).arg(at.y()).arg(window.width()).arg(window.height()).arg(dpr));
    };
    frameAndGeometry("normal");

    // A maximize: what the window answers Windows before it is maximized, the snap to the top included.
    MONITORINFO monitor{};
    monitor.cbSize = sizeof(monitor);
    GetMonitorInfoW(MonitorFromWindow(hwnd(), MONITOR_DEFAULTTONEAREST), &monitor);
    const RECT work = monitor.rcWork;
    const auto askMax = [&hwnd] {
        MINMAXINFO mmi{};
        mmi.ptMaxPosition = {-12345, -12345};
        mmi.ptMaxSize = {-12345, -12345};
        SendMessageW(hwnd(), WM_GETMINMAXINFO, 0, reinterpret_cast<LPARAM>(&mmi));
        return mmi;
    };
    window.snappable = false;  // Qt's own answer, for the record
    const MINMAXINFO qtOwn = askMax();
    window.snappable = true;
    const MINMAXINFO mmi = askMax();
    printf("      screens %lld; monitor %ld,%ld %ldx%ld; work %ld,%ld %ldx%ld; Qt alone: max at %ld,%ld size %ldx%ld\n",
           static_cast<long long>(QGuiApplication::screens().size()), monitor.rcMonitor.left, monitor.rcMonitor.top,
           monitor.rcMonitor.right - monitor.rcMonitor.left, monitor.rcMonitor.bottom - monitor.rcMonitor.top, work.left, work.top,
           work.right - work.left, work.bottom - work.top, qtOwn.ptMaxPosition.x, qtOwn.ptMaxPosition.y, qtOwn.ptMaxSize.x, qtOwn.ptMaxSize.y);
    check("a maximize fills the work area and stops at the taskbar",
          mmi.ptMaxPosition.x == work.left - monitor.rcMonitor.left && mmi.ptMaxPosition.y == work.top - monitor.rcMonitor.top
              && mmi.ptMaxSize.x == work.right - work.left && mmi.ptMaxSize.y == work.bottom - work.top,
          QStringLiteral("max at %1,%2 size %3x%4").arg(mmi.ptMaxPosition.x).arg(mmi.ptMaxPosition.y).arg(mmi.ptMaxSize.x).arg(mmi.ptMaxSize.y));
    check("the minimum size still holds", mmi.ptMinTrackSize.x >= qRound(900 * window.devicePixelRatioF()) - 1,
          QString::number(mmi.ptMinTrackSize.x));

    // PiP: the flags change and the window may be re-created; it doesn't snap. Back from it, it does again.
    window.snappable = false;
    window.setWindowFlag(Qt::WindowStaysOnTopHint, true);
    window.show();
    frameless::setSnappable(&window, false);
    spin(100);
    check("no snap styles while it may not snap", !(style() & (WS_THICKFRAME | WS_CAPTION)), QString::number(style(), 16));
    window.snappable = true;
    window.setWindowFlag(Qt::WindowStaysOnTopHint, false);
    window.show();
    spin(100);
    check("the snap styles are back after", (style() & snapStyles) == snapStyles, QString::number(style(), 16));
    frameAndGeometry("after");
    // Qt's own style change, with no re-show: the styles stay.
    SetWindowLongPtrW(hwnd(), GWL_STYLE, static_cast<LONG_PTR>(style() & ~DWORD(WS_THICKFRAME | WS_CAPTION)));
    check("Qt's style changes keep them", (style() & snapStyles) == snapStyles, QString::number(style(), 16));

    printf("%s\n", g_failed == 0 ? "ALL OK" : "FAILED");
    fflush(stdout);
    const int code = g_failed == 0 ? 0 : 1;
    motion::frameClock()->shutdown();
    TerminateProcess(GetCurrentProcess(), static_cast<UINT>(code));
    return code;
}

// Multi-screen on the real window with two live streams from the stand-in: opening, picking, both playing, the keys, drops, the
// provider's refusal, fullscreen's layout and closing. Photographs go to the folder OUT. No real drag: it would take the user's mouse.
int multiApp(int argc, char **argv)
{
    const QDir out(QString::fromLocal8Bit(argv[2]));
    const QString base = argValue(argc, argv, "--base", {});
    config::Config cfg = config::loadConfig();
    config::Profile profile{QStringLiteral("Bench"), base, QStringLiteral("u"), QStringLiteral("p")};
    config::saveProfiles({profile});
    cfg.state.activeProfile = profile.name;
    cfg.state.lastStreamId = 0;
    cfg.player.mute = true;
    auto client = std::make_shared<xtream::XtreamClient>(base, profile.username, profile.password);
    MainWindow w(&cfg, client);
    w.resize(1600, 900);
    w.move(0, 0);
    hideClipped(&w);
    spin(800);
    w.showCategories();
    w.openCategory(QStringLiteral("665"));
    waitFor([&] { return w.channelList()->count() > 4; }, 15000);
    w.showPlayer();
    spin(300);

    const auto shot = [&](const char *name) { w.grab().save(out.filePath(QString::fromLatin1(name) + QStringLiteral(".png"))); };
    const auto key = [&](int k, const QString &text = {}) {
        QKeyEvent press(QEvent::KeyPress, k, Qt::NoModifier, text);
        QApplication::sendEvent(&w, &press);
    };
    const auto click = [](QWidget *on, const QPoint &at) {
        for (const QEvent::Type type : {QEvent::MouseButtonPress, QEvent::MouseButtonRelease}) {
            QMouseEvent e(type, at, on->mapToGlobal(QPointF(at)), Qt::LeftButton, type == QEvent::MouseButtonPress ? Qt::LeftButton : Qt::NoButton, Qt::NoModifier);
            QApplication::sendEvent(on, &e);
        }
    };
    const auto clickRow = [&](int row) { click(w.channelList()->viewport(), w.channelList()->visualItemRect(w.channelList()->item(row)).center()); };
    const auto drop = [&](qint64 id, const QPoint &at) {
        QMimeData mime;
        mime.setData(QLatin1String(MultiScreen::MIME_STREAM), QByteArray::number(id));
        QDragEnterEvent enter(at, Qt::CopyAction, &mime, Qt::LeftButton, Qt::NoModifier);
        QApplication::sendEvent(w.multiScreen(), &enter);
        QDropEvent e(at, Qt::CopyAction, &mime, Qt::LeftButton, Qt::NoModifier);
        QApplication::sendEvent(w.multiScreen(), &e);
        spin(50);
        return enter.isAccepted() && e.isAccepted();
    };
    const auto idOf = [](PlayerController *c) { return c && c->currentStream() ? c->currentStream()->id : qint64(0); };
    const auto rowId = [&](int row) { return w.channels().at(row).id; };
    MultiScreen *screens = w.multiScreen();

    check("one screen to start, filling the area", !screens->isDual() && w.videoContainer()->geometry() == screens->rect() && !w.secondController());
    clickRow(0);
    check("a click plays on the only screen", idOf(w.controller()) == rowId(0));
    check("the left screen plays", waitFor([&] { return w.controller()->hasStarted(); }, 15000));

    key(Qt::Key_S, QStringLiteral("s"));
    spin(400);
    check("S opens the second screen, selected", screens->isDual() && screens->selected() == 1 && w.secondContainer()->isVisible());
    const QRect a = screens->slotRect(0), b = screens->slotRect(1);
    check("equal halves, side by side", a.size() == b.size() && a.right() < b.left() && a.top() == b.top() && screens->rect().contains(a) && screens->rect().contains(b));
    check("the two screens fill the window's width", screens->width() == w.width() && b.right() - a.left() + 1 >= w.width() - 4, QString::number(b.right() - a.left() + 1));
    check("the channels are under them", w.channelList()->mapTo(&w, QPoint()).y() > screens->mapTo(&w, QPoint(0, screens->height())).y() && w.channelList()->viewport()->height() > 150);
    shot("1_second_empty");
    clickRow(2);
    check("the next click fills the second screen", idOf(w.secondController()) == rowId(2) && idOf(w.controller()) == rowId(0));
    check("the right screen plays", waitFor([&] { return w.secondController()->hasStarted(); }, 15000));
    const QImage l1 = w.videoWidget()->grabFramebuffer(), r1 = w.secondContainer()->video->grabFramebuffer();
    spin(1500);
    const QImage l2 = w.videoWidget()->grabFramebuffer(), r2 = w.secondContainer()->video->grabFramebuffer();
    check("both pictures move at once", l1 != l2 && r1 != r2);
    check("neither shows an error", w.videoContainer()->reconnect->mode() == ReconnectOverlay::Mode::Hidden && w.secondContainer()->reconnect->mode() == ReconnectOverlay::Mode::Hidden);
    w.videoContainer()->showOsd();
    w.secondContainer()->showOsd();
    check("each screen has its own volume", w.videoContainer()->osd->volume->isVisible() && w.secondContainer()->osd->volume->isVisible());
    shot("2_both_playing");

    const int leftVolume = w.controller()->volume(), rightVolume = w.secondController()->volume();
    key(Qt::Key_Minus);
    spin(300);
    check("the volume keys move only the selected screen", w.controller()->volume() == leftVolume && w.secondController()->volume() == rightVolume - 5);
    check("the second volume isn't saved", cfg.player.volume == leftVolume);
    key(Qt::Key_Down);
    check("Down changes the selected screen's channel", idOf(w.secondController()) == rowId(3) && idOf(w.controller()) == rowId(0));
    click(w.videoWidget(), QPoint(20, 20));
    check("a press on the left screen selects it", screens->selected() == 0);
    clickRow(1);
    check("a click then goes left", idOf(w.controller()) == rowId(1) && idOf(w.secondController()) == rowId(3));
    check("a drop on the right screen plays there", drop(rowId(4), b.center()) && idOf(w.secondController()) == rowId(4) && screens->selected() == 1);

    screens->setImmersive(true);
    spin(100);
    const QRect fa = screens->slotRect(0), fb = screens->slotRect(1);
    check("fullscreen's layout: the halves touch", fb.left() == fa.right() + 1 && fa.height() <= screens->height());
    screens->setImmersive(false);

    Stream refused = w.channels().at(0);
    refused.id = argValue(argc, argv, "--refused", {}).toLongLong();
    w.playSecond(refused);
    const bool gaveUp = waitFor([&] { return w.secondContainer()->reconnect->mode() == ReconnectOverlay::Mode::Failed; }, 30000);
    check("a refused second stream says why, within 30 s", gaveUp && w.secondContainer()->reconnect->label->text() == QLatin1String("Second stream refused"), w.secondContainer()->reconnect->label->text() + QLatin1Char('/') + w.secondController()->lastError());
    shot("3_refused");

    key(Qt::Key_S, QStringLiteral("s"));
    spin(300);
    check("S closes it and stops its stream", !screens->isDual() && !w.secondController()->currentStream() && !w.secondContainer()->isVisible());
    check("the left screen plays on, full size", w.controller()->hasStarted() && w.videoContainer()->geometry() == screens->rect() && w.watchInfo()->isVisible());
    shot("4_closed");
    check("a drop on the right half opens multi-screen", drop(rowId(2), QPoint(screens->width() - 40, 60)) && screens->isDual() && idOf(w.secondController()) == rowId(2));
    check("it plays when opened again", waitFor([&] { return w.secondController()->hasStarted(); }, 15000));
    w.resize(900, 580);
    spin(400);
    const QRect sa = screens->slotRect(0), sb = screens->slotRect(1);
    check("the smallest window still fits both", screens->rect().contains(sa) && screens->rect().contains(sb) && sa.right() < sb.left());
    shot("5_small");

    w.close();
    check("the window closes with two players", !w.isVisible());
    printf("%s\n", g_failed ? "FAILED" : "ALL OK");
    fflush(nullptr);
    TerminateProcess(GetCurrentProcess(), g_failed ? 1 : 0);
    return 0;
}

}  // namespace

int benchScroll(int argc, char **argv)
{
    SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX | SEM_NOOPENFILEERRORBOX);
    QCoreApplication::setAttribute(Qt::AA_ShareOpenGLContexts);
    QApplication app(argc, argv);
    theme::setAccent(QString::fromLatin1(theme::DEFAULT_ACCENT));
    theme::applyTheme(&app);
    const QByteArray mode(argv[1]);
    if (mode == "check")
        return checks();
    if (mode == "snap")
        return snapChecks();
    if ((mode == "scroll" || mode == "scrollapp" || mode == "soakapp" || mode == "osdapp" || mode == "multiapp") && argc >= 3) {
        QString error;
        const QString dll = qEnvironmentVariable("IPTV_LIBMPV", QCoreApplication::applicationDirPath() + QStringLiteral("/../deps/libmpv/libmpv-2.dll"));
        if (!loadMpvApi(dll, &error)) {
            fprintf(stderr, "%s\n", error.toUtf8().constData());
            return 2;
        }
        if (mode == "soakapp")
            return soakApp(argc, argv);
        if (mode == "multiapp")
            return multiApp(argc, argv);
        if (mode == "osdapp")
            return osdApp(argc, argv);
        return mode == "scrollapp" ? scrollApp(argc, argv) : scrollBench(argc, argv);
    }
    fputs("usage: iptv_bench scroll OUT [--url URL] [--secs 4] [--notches 12] [--size WxH] | iptv_bench check\n", stderr);
    return 64;
}
