// The player on real streams, hidden and muted. tests/compat/player_checks.py runs it, with the stand-in and the test
// stream's server, and holds the references and limits.
//
//   iptv_bench watchdog URL SECS ATTEMPTS OUT   what the watchdog does on a stream: signal by signal
//   iptv_bench gpu URL SECS OUT                 frame counts and GUI lag while playing
//   iptv_bench soak BASE MINUTES OUT            memory while switching channels for a long time
//   iptv_bench survives BASE OUT                rapid switches, window rebuild, minimized, pause, stop
//   iptv_bench zap BASE ROUNDS DWELL OUT        channel switching, as the Python app's zap bench measured it
//   iptv_bench glcontext BASE OUT               losing the GL context: a new render context, still playing
//   iptv_bench decode URL HWDEC SECS OUT        one stream with one hwdec setting: what decoded it, and did it play
//   iptv_bench mpvinfo OUT                      the libmpv's versions and its decoders, formats and protocols

#include "config.h"
#include "perf_trace.h"
#include "player/controller.h"
#include "player/gl_widget.h"
#include "xtream/client.h"

#include <QApplication>
#include <QElapsedTimer>
#include <QFile>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QOpenGLContext>
#include <QTimer>
#include <QVBoxLayout>
#include <QWidget>

#include <windows.h>

#include <psapi.h>

#include <algorithm>
#include <cstdio>
#include <vector>

namespace {

struct Rig {
    config::PlayerPrefs prefs;
    QWidget window;
    MpvGlWidget *video = nullptr;
    PlayerController *controller = nullptr;

    explicit Rig(QSize size, const QString &hwdec = QStringLiteral("nvdec"))
    {
        prefs.mute = true;  // the test stream is a tone
        prefs.hwdec = hwdec;
        prefs.lowLatency = true;
        auto *layout = new QVBoxLayout(&window);
        layout->setContentsMargins(0, 0, 0, 0);
        video = new MpvGlWidget(buildMpvOptions(prefs));
        layout->addWidget(video);
        window.resize(size);
        perf_trace::hide(&window);
        controller = new PlayerController(video->mpv(), &prefs, &window);
    }

    bool showAndWaitForRenderContext()
    {
        window.show();
        QElapsedTimer clock;
        clock.start();
        while (!video->hasRenderContext() && clock.elapsed() < 10000)
            QApplication::processEvents(QEventLoop::AllEvents, 20);
        return video->hasRenderContext();
    }

    QByteArray read(const char *name) const
    {
        char *value = mpvapi.get_property_string(video->mpv()->handle(), name);
        const QByteArray out = value ? QByteArray(value) : QByteArray();
        if (value)
            mpvapi.free(value);
        return out;
    }

    qint64 count(const char *name) const { return read(name).toLongLong(); }
    QByteArray read(const QByteArray &name) const { return read(name.constData()); }
    qint64 count(const QByteArray &name) const { return read(name).toLongLong(); }
};

double median(std::vector<double> values)
{
    std::sort(values.begin(), values.end());
    return values[values.size() / 2];
}

bool writeOut(const char *path, const QJsonObject &o)
{
    QFile f(QString::fromLocal8Bit(path));
    if (!f.open(QIODevice::WriteOnly))
        return false;
    f.write(QJsonDocument(o).toJson());
    return true;
}

void pump(int ms)
{
    QElapsedTimer clock;
    clock.start();
    while (clock.elapsed() < ms)
        QApplication::processEvents(QEventLoop::AllEvents, 10);
}

int watchdogRun(const QString &url, int secs, int attempts, const char *out)
{
    Rig rig(QSize(960, 540));
    if (!rig.showAndWaitForRenderContext())
        return 3;
    PlayerController *c = rig.controller;
    c->watchdog()->setMaxAttempts(attempts);
    QElapsedTimer clock;
    QJsonArray events;
    const auto record = [&](const QString &name) {
        QJsonObject row;
        row.insert(QLatin1String("t"), static_cast<double>(clock.elapsed()) / 1000.0);
        row.insert(QLatin1String("event"), name);
        events.append(row);
    };
    QObject::connect(c, &PlayerController::playbackStarted, [&] { record(QStringLiteral("started")); });
    QObject::connect(c, &PlayerController::streamUnhealthy, [&](const Stream &) { record(QStringLiteral("stream_unhealthy")); });
    QObject::connect(c->watchdog(), &ReconnectWatchdog::reconnecting, [&](int n) { record(QStringLiteral("reconnecting:%1").arg(n)); });
    QObject::connect(c->watchdog(), &ReconnectWatchdog::recovered, [&] { record(QStringLiteral("recovered")); });
    QObject::connect(c->watchdog(), &ReconnectWatchdog::failed, [&] { record(QStringLiteral("failed")); });
    Stream stream;
    stream.id = 1;
    stream.name = QStringLiteral("Test");
    clock.start();
    c->load(stream, url);
    pump(secs * 1000);
    QJsonObject result;
    result.insert(QLatin1String("events"), events);
    result.insert(QLatin1String("last_error"), c->lastError());
    c->stop();
    rig.video->shutdown();
    return writeOut(out, result) ? 0 : 1;
}

int gpuRun(const QString &url, int secs, const char *out)
{
    Rig rig(QSize(1600, 900));
    if (!rig.showAndWaitForRenderContext())
        return 3;
    PlayerController *c = rig.controller;
    QElapsedTimer started;
    started.start();
    double firstFrameMs = -1;
    QObject::connect(c, &PlayerController::playbackStarted, [&] { firstFrameMs = static_cast<double>(started.elapsed()); });
    Stream stream;
    stream.id = 1;
    stream.name = QStringLiteral("4K test");
    c->load(stream, url);
    QElapsedTimer clock;
    clock.start();
    while (firstFrameMs < 0 && clock.elapsed() < 20000)
        QApplication::processEvents(QEventLoop::AllEvents, 10);
    if (firstFrameMs < 0)
        return 4;
    pump(2500);  // settled: the same wait the Python app's GPU bench had before it counted

    const qint64 drop0 = rig.count("frame-drop-count");
    const qint64 delayed0 = rig.count("vo-delayed-frame-count");
    const qint64 mistimed0 = rig.count("mistimed-frame-count");
    const qint64 decoder0 = rig.count("decoder-frame-drop-count");
    int swaps = 0;
    QObject::connect(rig.video, &QOpenGLWidget::frameSwapped, [&] { ++swaps; });
    std::vector<double> lag;
    QElapsedTimer lagClock;
    lagClock.start();
    qint64 last = lagClock.nsecsElapsed();
    QTimer probe;
    probe.setTimerType(Qt::PreciseTimer);
    probe.setInterval(4);
    QObject::connect(&probe, &QTimer::timeout, [&] {
        const qint64 now = lagClock.nsecsElapsed();
        lag.push_back(std::max(0.0, static_cast<double>(now - last) / 1e6 - 4.0));
        last = now;
    });
    probe.start();
    pump(secs * 1000);
    probe.stop();
    std::sort(lag.begin(), lag.end());

    QJsonObject result;
    result.insert(QLatin1String("first_frame_ms"), firstFrameMs);
    result.insert(QLatin1String("hwdec_current"), QString::fromUtf8(rig.read("hwdec-current")));
    result.insert(QLatin1String("video_codec"), QString::fromUtf8(rig.read("video-codec")));
    result.insert(QLatin1String("width"), rig.count("width"));
    result.insert(QLatin1String("frame_drop_count"), rig.count("frame-drop-count") - drop0);
    result.insert(QLatin1String("decoder_frame_drop_count"), rig.count("decoder-frame-drop-count") - decoder0);
    result.insert(QLatin1String("vo_delayed_frame_count"), rig.count("vo-delayed-frame-count") - delayed0);
    result.insert(QLatin1String("mistimed_frame_count"), rig.count("mistimed-frame-count") - mistimed0);
    result.insert(QLatin1String("swaps_per_s"), static_cast<double>(swaps) / secs);
    result.insert(QLatin1String("gui_lag_p99_ms"), lag.empty() ? 0.0 : lag[lag.size() * 99 / 100]);
    result.insert(QLatin1String("muted"), rig.read("mute") == "yes");
    result.insert(QLatin1String("played"), swaps > 0 && !rig.read("hwdec-current").isEmpty());
    c->stop();
    rig.video->shutdown();
    return writeOut(out, result) ? 0 : 1;
}

// Channel switching, the way the Python app's zap bench measured it, so the numbers compare: from the switch
// to the first frame, and to the picture actually moving.
int zapRun(const QString &base, int rounds, int dwellS, const char *out)
{
    Rig rig(QSize(960, 540));
    if (!rig.showAndWaitForRenderContext())
        return 3;
    PlayerController *c = rig.controller;
    // IPTV_BENCH_MPV_LOG: mpv's own full log, with timestamps, for finding out why one switch was slow.
    if (const QByteArray log = qgetenv("IPTV_BENCH_MPV_LOG"); !log.isEmpty())
        rig.video->mpv()->setProperty("log-file", log + '.' + QByteArray::number(QCoreApplication::applicationPid()));
    const qint64 ids[] = {163571, 163572, 200000, 200001};
    Stream stream;
    stream.id = ids[0];
    stream.name = QStringLiteral("First");
    QJsonArray perSwitch;
    int started = 0;
    int filesStarted = 0;
    QObject::connect(c, &PlayerController::playbackStarted, [&] { ++started; });
    QObject::connect(rig.video->mpv(), &MpvClient::fileStarted, [&](qint64) { ++filesStarted; });
    c->load(stream, QStringLiteral("%1/live/u/p/%2.ts").arg(base, QString::number(stream.id)));
    pump(5000);
    std::vector<double> firstFrames;
    std::vector<double> moving;
    int failed = 0;
    for (int i = 0; i < 4 * rounds; ++i) {
        stream.id = ids[(i + 1) % 4];
        stream.name = QStringLiteral("Channel %1").arg(stream.id);
        const int before = started;
        const int filesBefore = filesStarted;
        QElapsedTimer clock;
        clock.start();
        qInfo("zap: switch %d to %lld", i, stream.id);
        c->load(stream, QStringLiteral("%1/live/u/p/%2.ts").arg(base, QString::number(stream.id)));
        double firstFrame = -1;
        double moved = -1;
        std::optional<double> firstPos;
        while (clock.elapsed() < 25000 && (moved < 0 || firstFrame < 0)) {
            QApplication::processEvents(QEventLoop::AllEvents, 2);
            if (firstFrame < 0 && started > before)
                firstFrame = static_cast<double>(clock.nsecsElapsed()) / 1e6;
            // As that bench did: from the new file's first time-pos, which comes before the first frame.
            if (filesStarted > filesBefore) {
                const std::optional<double> pos = rig.video->mpv()->timePos();
                if (pos && !firstPos)
                    firstPos = pos;
                else if (moved < 0 && pos && *pos >= *firstPos + 0.1)
                    moved = static_cast<double>(clock.nsecsElapsed()) / 1e6;
            }
        }
        qInfo("zap: switch %d first frame %.0f ms, moving %.0f ms", i, firstFrame, moved);
        QJsonObject row;
        row.insert(QLatin1String("id"), stream.id);
        row.insert(QLatin1String("first_frame_ms"), firstFrame);
        row.insert(QLatin1String("moving_ms"), moved);
        perSwitch.append(row);
        if (firstFrame < 0) {
            ++failed;
        } else {
            firstFrames.push_back(firstFrame);
            if (moved >= 0)
                moving.push_back(moved);
        }
        pump(dwellS * 1000);
    }
    QJsonObject result;
    result.insert(QLatin1String("switches"), 4 * rounds);
    result.insert(QLatin1String("failed"), failed);
    result.insert(QLatin1String("first_frame_median_ms"), firstFrames.empty() ? -1.0 : median(firstFrames));
    result.insert(QLatin1String("first_frame_max_ms"), firstFrames.empty() ? -1.0 : *std::max_element(firstFrames.begin(), firstFrames.end()));
    result.insert(QLatin1String("moving_median_ms"), moving.empty() ? -1.0 : median(moving));
    result.insert(QLatin1String("per_switch"), perSwitch);
    c->stop();
    rig.video->shutdown();
    return writeOut(out, result) ? 0 : 1;
}

// Behaviour the plan says must survive, on real playback. Prints its checks, exits 1 on a failure.
int survivesRun(const QString &base, const char *out)
{
    Rig rig(QSize(960, 540));
    PlayerController *c = rig.controller;
    QJsonObject result;
    int failures = 0;
    const auto check = [&](const char *name, bool ok) {
        result.insert(QLatin1String(name), ok);
        if (!ok)
            ++failures;
    };
    int started = 0;
    int reconnects = 0;
    QObject::connect(c, &PlayerController::playbackStarted, [&] { ++started; });
    QObject::connect(c->watchdog(), &ReconnectWatchdog::reconnecting, [&](int) { ++reconnects; });
    const auto stream = [&](qint64 id) {
        Stream s;
        s.id = id;
        s.name = QStringLiteral("Channel %1").arg(id);
        return s;
    };
    const auto url = [&](qint64 id) { return QStringLiteral("%1/live/u/p/%2.ts").arg(base, QString::number(id)); };

    // Nothing plays before the first show: there's no render context yet.
    check("no_render_context_before_show", !rig.video->hasRenderContext());
    if (!rig.showAndWaitForRenderContext())
        return 3;

    // Rapid switches: the late events of the files they replaced must not start or fail the new one.
    for (qint64 id = 1; id <= 5; ++id) {
        c->load(stream(id), url(id));
        pump(120);
    }
    const qint64 lastId = 6;
    c->load(stream(lastId), url(lastId));
    QElapsedTimer clock;
    clock.start();
    while (started == 0 && clock.elapsed() < 10000)
        QApplication::processEvents(QEventLoop::AllEvents, 10);
    check("rapid_switches_start_once", started == 1);
    pump(3000);
    check("rapid_switches_no_reconnect", reconnects == 0 && started == 1 && c->currentStream()->id == lastId);
    check("rapid_switches_keep_playing", c->hasStarted() && rig.video->mpv()->timePos().value_or(0) > 0.5);

    // Picture-in-Picture rebuilds the window with new flags, and the video must go on playing.
    int contexts = 0;
    int swaps = 0;
    QObject::connect(rig.video, &MpvGlWidget::renderReady, [&] { ++contexts; });
    QObject::connect(rig.video, &QOpenGLWidget::frameSwapped, [&] { ++swaps; });
    rig.window.setWindowFlag(Qt::FramelessWindowHint, true);
    perf_trace::hide(&rig.window);
    rig.window.show();
    pump(1000);
    const double beforeFlags = rig.video->mpv()->timePos().value_or(-1);
    swaps = 0;
    pump(2000);
    check("new_window_flags_keep_playing",
          rig.video->hasRenderContext() && rig.video->mpv()->timePos().value_or(-1) > beforeFlags && swaps > 10);
    result.insert(QLatin1String("contexts_after_new_flags"), contexts);

    // Moving to another top-level window. With the app's shared contexts Qt keeps the GL context
    // (glcontext below covers losing it), and the video must simply carry on.
    QWidget second;
    auto *secondLayout = new QVBoxLayout(&second);
    secondLayout->setContentsMargins(0, 0, 0, 0);
    second.resize(960, 540);
    perf_trace::hide(&second);
    second.show();
    secondLayout->addWidget(rig.video);
    rig.video->show();
    pump(1000);
    const double beforeMove = rig.video->mpv()->timePos().value_or(-1);
    swaps = 0;
    pump(2000);
    check("new_window_keeps_playing", rig.video->mpv()->timePos().value_or(-1) > beforeMove && swaps > 10);

    // A minimized window still renders after each mpv update, or mpv stalls.
    second.setWindowState(Qt::WindowMinimized);
    pump(800);
    const double minimizedAt = rig.video->mpv()->timePos().value_or(-1);
    const qint64 dropsAt = rig.count("frame-drop-count");
    pump(3000);
    check("minimized_keeps_playing", rig.video->mpv()->timePos().value_or(-1) > minimizedAt + 2.0);
    result.insert(QLatin1String("minimized_drops"), rig.count("frame-drop-count") - dropsAt);
    second.setWindowState(Qt::WindowNoState);
    pump(300);

    // Pause and stop.
    c->togglePause();
    pump(500);
    const double pausedAt = rig.video->mpv()->timePos().value_or(-1);
    pump(1000);
    check("pause_holds", qAbs(rig.video->mpv()->timePos().value_or(-2) - pausedAt) < 0.1);
    c->togglePause();
    pump(1000);
    check("resume_moves", rig.video->mpv()->timePos().value_or(-1) > pausedAt);
    c->stop();
    pump(500);
    check("stop_forgets_the_stream", !c->currentStream().has_value() && !c->hasStarted());
    check("stop_stays_stopped", !rig.video->mpv()->timePos().has_value());

    rig.video->shutdown();
    result.insert(QLatin1String("failures"), failures);
    writeOut(out, result);
    fflush(nullptr);
    TerminateProcess(GetCurrentProcess(), failures == 0 ? 0 : 1);  // the widgets' order is this function's, not an app's
    return failures == 0 ? 0 : 1;
}

// Losing the GL context. Without AA_ShareOpenGLContexts, moving the widget to another top-level
// window makes Qt destroy its context, so this is the one way to reach that path on purpose: the app
// sets that attribute and never gets here. The render context must go first, while it can still be
// made current, and a new one must come up. libmpv disables video when a render context goes, in
// Python too, so what must then work is a reload.
int glContextRun(const QString &base, const char *out)
{
    Rig rig(QSize(960, 540));
    if (!rig.showAndWaitForRenderContext())
        return 3;
    PlayerController *c = rig.controller;
    Stream stream;
    stream.id = 1;
    stream.name = QStringLiteral("Test");
    c->load(stream, QStringLiteral("%1/live/u/p/1.ts").arg(base));
    pump(2500);
    QJsonObject result;
    const auto check = [&](const char *name, bool ok) { result.insert(QLatin1String(name), ok); };
    check("playing_before", c->hasStarted());
    int contexts = 0;
    int destroyed = 0;
    QObject::connect(rig.video, &MpvGlWidget::renderReady, [&] { ++contexts; });
    QObject::connect(rig.video->context(), &QOpenGLContext::aboutToBeDestroyed, [&] { ++destroyed; });
    QWidget second;
    auto *layout = new QVBoxLayout(&second);
    layout->setContentsMargins(0, 0, 0, 0);
    second.resize(960, 540);
    perf_trace::hide(&second);
    second.show();
    layout->addWidget(rig.video);
    rig.video->show();
    QElapsedTimer clock;
    clock.start();
    while (contexts == 0 && clock.elapsed() < 5000)
        QApplication::processEvents(QEventLoop::AllEvents, 10);
    check("old_gl_context_went", destroyed >= 1);
    check("new_render_context_came_up", contexts >= 1 && rig.video->hasRenderContext());
    pump(500);
    int started = 0;
    QObject::connect(c, &PlayerController::playbackStarted, [&] { ++started; });
    c->retry();
    clock.restart();
    while (started == 0 && clock.elapsed() < 10000)
        QApplication::processEvents(QEventLoop::AllEvents, 10);
    int swaps = 0;
    QObject::connect(rig.video, &QOpenGLWidget::frameSwapped, [&] { ++swaps; });
    const double before = rig.video->mpv()->timePos().value_or(-1);
    pump(2000);
    check("a_reload_plays_again", started == 1 && rig.video->mpv()->timePos().value_or(-1) > before && swaps > 10);
    c->stop();
    rig.video->shutdown();
    writeOut(out, result);
    fflush(nullptr);
    TerminateProcess(GetCurrentProcess(), 0);
    return 0;
}

// One stream with one hwdec setting, for comparing two libmpv builds on the same streams.
int decodeRun(const QString &url, const QString &hwdec, int secs, const char *out)
{
    Rig rig(QSize(1280, 720), hwdec);
    if (!rig.showAndWaitForRenderContext())
        return 3;
    // IPTV_DECODE_SET="name=value;...": extra mpv properties for one test, such as tls-verify=no for a
    // local server's self-signed certificate. The app sets none of these.
    for (const QString &pair : qEnvironmentVariable("IPTV_DECODE_SET").split(QLatin1Char(';'), Qt::SkipEmptyParts)) {
        const qsizetype eq = pair.indexOf(QLatin1Char('='));
        if (eq > 0)
            mpvapi.set_property_string(rig.video->mpv()->handle(), pair.left(eq).toUtf8().constData(), pair.mid(eq + 1).toUtf8().constData());
    }
    PlayerController *c = rig.controller;
    QElapsedTimer started;
    started.start();
    double firstFrameMs = -1;
    QObject::connect(c, &PlayerController::playbackStarted, [&] { firstFrameMs = static_cast<double>(started.elapsed()); });
    Stream stream;
    stream.id = 1;
    stream.name = QStringLiteral("Decode test");
    c->load(stream, url);
    QElapsedTimer clock;
    clock.start();
    while (firstFrameMs < 0 && clock.elapsed() < 15000)
        QApplication::processEvents(QEventLoop::AllEvents, 10);
    QJsonObject result;
    result.insert(QLatin1String("started"), firstFrameMs >= 0);
    result.insert(QLatin1String("first_frame_ms"), firstFrameMs);
    int swaps = 0;
    QObject::connect(rig.video, &QOpenGLWidget::frameSwapped, [&] { ++swaps; });
    const double pos0 = rig.read("time-pos").toDouble();
    const qint64 decoded0 = rig.count("decoder-frame-drop-count");
    // A subtitle track, if there is one, is switched on, to see its decoder produce text.
    QByteArray subId;
    for (qint64 i = 0, n = rig.count("track-list/count"); i < n && subId.isEmpty(); ++i) {
        const QByteArray at = "track-list/" + QByteArray::number(i) + "/";
        if (rig.read(at + "type") == "sub")
            subId = rig.read(at + "id");
    }
    if (!subId.isEmpty())
        mpvapi.set_property_string(rig.video->mpv()->handle(), "sid", subId.constData());
    QJsonArray subTexts;
    QElapsedTimer playing;
    playing.start();
    while (playing.elapsed() < secs * 1000) {
        QApplication::processEvents(QEventLoop::AllEvents, 10);
        if (subId.isEmpty())
            continue;
        const QString text = QString::fromUtf8(rig.read("sub-text")).trimmed();
        if (!text.isEmpty() && (subTexts.isEmpty() || subTexts.last().toString() != text))
            subTexts.append(text);
    }
    result.insert(QLatin1String("sub_selected"), QString::fromUtf8(subId));
    result.insert(QLatin1String("sub_texts"), subTexts);
    result.insert(QLatin1String("time_advanced_s"), rig.read("time-pos").toDouble() - pos0);
    result.insert(QLatin1String("swaps"), swaps);
    result.insert(QLatin1String("hwdec_current"), QString::fromUtf8(rig.read("hwdec-current")));
    result.insert(QLatin1String("hwdec_interop"), QString::fromUtf8(rig.read("hwdec-interop")));
    result.insert(QLatin1String("video_codec"), QString::fromUtf8(rig.read("video-codec")));
    result.insert(QLatin1String("video_format"), QString::fromUtf8(rig.read("video-format")));
    result.insert(QLatin1String("audio_codec"), QString::fromUtf8(rig.read("audio-codec-name")));
    result.insert(QLatin1String("audio_format"), QString::fromUtf8(rig.read("audio-params/format")));
    result.insert(QLatin1String("file_format"), QString::fromUtf8(rig.read("file-format")));
    result.insert(QLatin1String("width"), rig.count("width"));
    result.insert(QLatin1String("height"), rig.count("height"));
    result.insert(QLatin1String("decoder_frame_drop_count"), rig.count("decoder-frame-drop-count") - decoded0);
    QJsonArray tracks;
    const qint64 count = rig.count("track-list/count");
    for (qint64 i = 0; i < count; ++i) {
        const QByteArray at = "track-list/" + QByteArray::number(i) + "/";
        QJsonObject t;
        t.insert(QLatin1String("type"), QString::fromUtf8(rig.read(at + "type")));
        t.insert(QLatin1String("codec"), QString::fromUtf8(rig.read(at + "codec")));
        t.insert(QLatin1String("selected"), rig.read(at + "selected") == "yes");
        tracks.append(t);
    }
    result.insert(QLatin1String("tracks"), tracks);
    result.insert(QLatin1String("last_error"), c->lastError());
    result.insert(QLatin1String("muted"), rig.read("mute") == "yes");
    c->stop();
    rig.video->shutdown();
    return writeOut(out, result) ? 0 : 1;
}

int mpvInfoRun(const char *out)
{
    Rig rig(QSize(320, 180));
    if (!rig.showAndWaitForRenderContext())
        return 3;
    QJsonObject result;
    for (const char *name : {"mpv-version", "ffmpeg-version", "libass-version"})
        result.insert(QLatin1String(name), QString::fromUtf8(rig.read(name)));
    QJsonArray decoders;
    const qint64 count = rig.count("decoder-list/count");
    for (qint64 i = 0; i < count; ++i)
        decoders.append(QString::fromUtf8(rig.read("decoder-list/" + QByteArray::number(i) + "/driver")));
    result.insert(QLatin1String("decoders"), decoders);
    for (const char *name : {"demuxer-lavf-list", "protocol-list", "hwdec-interop"})
        result.insert(QLatin1String(name), QString::fromUtf8(rig.read(name)));
    rig.video->shutdown();
    return writeOut(out, result) ? 0 : 1;
}

qint64 privateBytes()
{
    PROCESS_MEMORY_COUNTERS_EX counters{};
    GetProcessMemoryInfo(GetCurrentProcess(), reinterpret_cast<PROCESS_MEMORY_COUNTERS *>(&counters), sizeof(counters));
    return static_cast<qint64>(counters.PrivateUsage);
}

int soakRun(const QString &base, int minutes, const char *out)
{
    Rig rig(QSize(1280, 720));
    if (!rig.showAndWaitForRenderContext())
        return 3;
    xtream::XtreamClient client(base, QStringLiteral("u"), QStringLiteral("p"));
    PlayerController *c = rig.controller;
    QJsonArray samples;
    QElapsedTimer clock;
    clock.start();
    qint64 channel = 163571;
    int switches = 0;
    int started = 0;
    QObject::connect(c, &PlayerController::playbackStarted, [&] { ++started; });
    const auto zap = [&] {
        Stream stream;
        stream.id = channel++;
        stream.name = QStringLiteral("Soak %1").arg(stream.id);
        c->load(stream, client.buildUrl(stream));
        ++switches;
    };
    zap();
    QTimer switcher;
    switcher.setInterval(30000);
    QObject::connect(&switcher, &QTimer::timeout, zap);
    switcher.start();
    QTimer sampler;
    sampler.setInterval(30000);
    QObject::connect(&sampler, &QTimer::timeout, [&] {
        QJsonObject row;
        row.insert(QLatin1String("t_s"), static_cast<double>(clock.elapsed()) / 1000.0);
        row.insert(QLatin1String("private_mb"), static_cast<double>(privateBytes()) / 1048576.0);
        row.insert(QLatin1String("handles"), [] {
            DWORD handles = 0;
            GetProcessHandleCount(GetCurrentProcess(), &handles);
            return static_cast<qint64>(handles);
        }());
        samples.append(row);
    });
    sampler.start();
    pump(minutes * 60000);
    QJsonObject result;
    result.insert(QLatin1String("switches"), switches);
    result.insert(QLatin1String("started"), started);
    result.insert(QLatin1String("samples"), samples);
    c->stop();
    client.close();
    rig.video->shutdown();
    return writeOut(out, result) ? 0 : 1;
}

}  // namespace

int benchPlayer(int argc, char **argv)
{
    SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX | SEM_NOOPENFILEERRORBOX);
    const QByteArray mode(argv[1]);
    if (mode != "glcontext")
        QCoreApplication::setAttribute(Qt::AA_ShareOpenGLContexts);
    QApplication app(argc, argv);
    QString error;
    const QString dll = qEnvironmentVariable("IPTV_LIBMPV", QCoreApplication::applicationDirPath() + QStringLiteral("/../deps/libmpv/libmpv-2.dll"));
    if (!loadMpvApi(dll, &error)) {
        fprintf(stderr, "%s\n", error.toUtf8().constData());
        return 2;
    }
    if (mode == "watchdog" && argc == 6)
        return watchdogRun(QString::fromLocal8Bit(argv[2]), atoi(argv[3]), atoi(argv[4]), argv[5]);
    if (mode == "gpu" && argc == 5)
        return gpuRun(QString::fromLocal8Bit(argv[2]), atoi(argv[3]), argv[4]);
    if (mode == "soak" && argc == 5)
        return soakRun(QString::fromLocal8Bit(argv[2]), atoi(argv[3]), argv[4]);
    if (mode == "survives" && argc == 4)
        return survivesRun(QString::fromLocal8Bit(argv[2]), argv[3]);
    if (mode == "zap" && argc == 6)
        return zapRun(QString::fromLocal8Bit(argv[2]), atoi(argv[3]), atoi(argv[4]), argv[5]);
    if (mode == "glcontext" && argc == 4)
        return glContextRun(QString::fromLocal8Bit(argv[2]), argv[3]);
    if (mode == "decode" && argc == 6)
        return decodeRun(QString::fromLocal8Bit(argv[2]), QString::fromLocal8Bit(argv[3]), atoi(argv[4]), argv[5]);
    if (mode == "mpvinfo" && argc == 3)
        return mpvInfoRun(argv[2]);
    fputs("bad arguments\n", stderr);
    return 64;
}
