#include "player/controller.h"

#include "logging.h"

#include <QVariantMap>

namespace {

constexpr qint64 kMib = 1024 * 1024;

// How long after a load to check the decoder, and how many times to retry while the stream is
// still connecting (no video codec yet).
constexpr int kHwdecCheckMs = 2500;
constexpr int kHwdecMaxRetries = 4;

// How far behind the live edge before forcing a resync by reloading. Deep cache intentionally sits
// further behind live, so it gets a looser limit.
constexpr double kDriftLimitLowLatency = 15.0;
constexpr double kDriftLimitDeepCache = 45.0;
constexpr int kDriftPollMs = 1000;

// Start detection: a fallback for mpv's playback-restart event, which is the primary cue.
constexpr int kStartProbeMs = 250;

struct Buffering {
    const char *readahead;
    const char *cacheSecs;
    qint64 maxBytes;
    qint64 maxBackBytes;
    const char *pauseWait;
};

// Toggle off: deep cache, stutter-proof, can sit ~20 s behind live.
const Buffering kDeepCache{"20", "30", 256 * kMib, 64 * kMib, "5"};
// Toggle on, the default: low latency, close to live, jitter-vulnerable.
const Buffering kLowLatency{"3", "5", 64 * kMib, 32 * kMib, "3"};

bool isSoftware(const QString &decoder)
{
    const QString name = decoder.toLower();
    return name.isEmpty() || name == QLatin1String("no") || name == QLatin1String("none") || name == QLatin1String("unknown");
}

int clampVolume(int value)
{
    return qBound(0, value, 100);
}

}  // namespace

MpvOptions buildMpvOptions(const config::PlayerPrefs &prefs)
{
    QByteArray hwdec = prefs.hwdec.trimmed().toUtf8();
    if (hwdec.isEmpty())
        hwdec = "nvdec";
    if (hwdec == "auto-copy") {
        qCWarning(lcController) << "hwdec 'auto-copy' forces a GPU->RAM copy; using 'nvdec' instead.";
        hwdec = "nvdec";
    }
    return {
        {"vo", "libmpv"},  // required for the render API
        {"hwdec", hwdec},  // a real GPU decode path
        {"idle", "yes"},   // keep the core alive between channels
        {"force-window", "no"},
        // ffmpeg-level reconnect for plain HTTP fetches, which helps HLS segments. Deliberately NOT
        // reconnect_streamed=1: on live TS a silent in-demuxer reconnect makes the Xtream panel
        // re-serve minutes-old ring-buffer content, the "plays old content, then loops" bug. A drop
        // must surface as EOF so the watchdog does a clean reload instead.
        {"stream-lavf-o", "reconnect=1,reconnect_delay_max=5"},
        // MPEG-TS over HTTP behaves better with a forgiving demuxer.
        {"demuxer-lavf-probe-info", "nostreams"},
        // Without it mpv's ytdl_hook runs yt-dlp after every failed load, a second connection the account doesn't allow. A libmpv
        // without Lua (ours) has no such option and refuses it, which MpvClient logs once and ignores.
        {"ytdl", "no"},
    };
}

QString describeLoadError(const QString &fileError, const QString &netHint)
{
    const QString hint = netHint.toLower();
    const QString error = fileError.toLower();
    const auto hintHasAny = [&hint](std::initializer_list<const char *> words) {
        for (const char *word : words)
            if (hint.contains(QLatin1String(word)))
                return true;
        return false;
    };
    if (hint.contains(QLatin1String("404")))
        return QStringLiteral("This channel isn't available on the server (404 Not Found).");
    if (hintHasAny({"401", "403", "406", "429", "509", "512", "456", "458"}))
        return QStringLiteral("The server refused the connection. Your account may be in use on another device, or the subscription may have expired.");
    if (hintHasAny({"refused", "timed out", "timeout", "resolve", "unreachable"}))
        return QStringLiteral("Couldn't reach the server. Check your connection and try again.");
    if (error.contains(QLatin1String("unrecognized")) || error.contains(QLatin1String("unknown format")))
        return QStringLiteral("This stream's format isn't supported.");
    if (error.contains(QLatin1String("no audio or video")))
        return QStringLiteral("The stream contained no playable audio or video.");
    if (error.contains(QLatin1String("not supported")) || error.contains(QLatin1String("unsupported")))
        return QStringLiteral("This stream isn't supported.");
    return QStringLiteral("The server couldn't deliver this stream.");
}

PlayerController::PlayerController(MpvClient *mpv, config::PlayerPrefs *prefs, QObject *parent)
    : QObject(parent), m_mpv(mpv), m_prefs(prefs), m_lowLatency(prefs->lowLatency)
{
    m_mpv->setProperty("volume", QByteArray::number(clampVolume(prefs->volume)));
    m_mpv->setProperty("mute", prefs->mute ? "yes" : "no");
    applyBuffering();
    m_volumeGlide.setInterval(VOLUME_STEP_MS);
    m_volumeGlide.setTimerType(Qt::PreciseTimer);
    connect(&m_volumeGlide, &QTimer::timeout, this, &PlayerController::stepVolume);

    m_watchdog = new ReconnectWatchdog(
        [this] { return m_mpv->props(); }, [this] { reloadCurrent(); }, [this] { return m_userPaused; }, this);
    connect(m_watchdog, &ReconnectWatchdog::unhealthy, this, &PlayerController::onStreamUnhealthy);
    connect(m_watchdog, &ReconnectWatchdog::failed, this, &PlayerController::onStreamUnhealthy);
    connect(m_watchdog, &ReconnectWatchdog::failed, this, &PlayerController::onWatchdogFailed);

    m_driftTimer.setInterval(kDriftPollMs);
    connect(&m_driftTimer, &QTimer::timeout, this, &PlayerController::tickDrift);
    m_startProbe.setInterval(kStartProbeMs);
    connect(&m_startProbe, &QTimer::timeout, this, &PlayerController::probeStarted);

    connect(m_mpv, &MpvClient::fileStarted, this, &PlayerController::onFileStarted);
    connect(m_mpv, &MpvClient::playbackRestart, this, &PlayerController::onPlaybackRestart);
    connect(m_mpv, &MpvClient::fileEnded, this, &PlayerController::onFileEnded);
    connect(m_mpv, &MpvClient::commandReply, this, &PlayerController::onCommandReply);
}

// ------------------------------------------------------------------ channel loading --- //

void PlayerController::load(const Stream &stream, const QString &url)
{
    m_currentStream = stream;
    m_currentUrl = url;
    m_userPaused = false;
    m_hwdecRetries = 0;
    m_lastError.clear();
    qCInfo(lcController).noquote() << QStringLiteral("Loading channel '%1' (id=%2).").arg(stream.name, QString::number(stream.id));
    m_mpv->setProperty("pause", "no");
    if (!play(url)) {
        emit stateChanged(QStringLiteral("Failed to load %1").arg(stream.name));
        return;
    }
    emit channelChanged(stream);
    emit stateChanged(QStringLiteral("Loading %1…").arg(stream.name));
    m_watchdog->start();
    resetDriftBaseline();
    m_driftTimer.start();
    scheduleHwdecCheck();
}

bool PlayerController::play(const QString &url)
{
    m_started = false;
    m_probePos.reset();
    m_mpv->clearNetHint();
    const quint64 command = m_mpv->loadFile(url.toUtf8());
    if (command == 0) {
        qCCritical(lcController) << "mpv refused loadfile.";
        return false;
    }
    m_loadCommand = command;  // until its reply, any end-file is about the file being replaced
    m_entryId = -1;
    m_startProbe.start();
    return true;
}

void PlayerController::scheduleHwdecCheck()
{
    const int seq = ++m_hwdecSeq;
    QTimer::singleShot(kHwdecCheckMs, this, [this, seq] { verifyHwdec(seq); });
}

void PlayerController::reloadCurrent()
{
    if (!m_currentUrl.isEmpty())
        play(m_currentUrl);
    resetDriftBaseline();  // a reload reconnects at the live edge
}

void PlayerController::retry()
{
    if (m_currentStream && !m_currentUrl.isEmpty()) {
        const Stream stream = *m_currentStream;
        const QString url = m_currentUrl;
        load(stream, url);
    }
}

void PlayerController::onStreamUnhealthy()
{
    if (m_currentStream)
        emit streamUnhealthy(*m_currentStream);
}

void PlayerController::onWatchdogFailed()
{
    // The watchdog gave up for good: stop the drift monitor too, or its resync-by-reload would
    // quietly restart the whole reconnect cycle behind the "Channel unavailable" panel.
    m_driftTimer.stop();
    m_startProbe.stop();
}

// ----------------------------------------------------------------------- mpv events --- //

void PlayerController::onCommandReply(quint64 id, qint64 entry, int error)
{
    if (id != m_loadCommand)
        return;
    m_loadCommand = 0;
    if (error < 0) {
        qCCritical(lcController).noquote() << "mpv loadfile failed:" << QString::fromUtf8(mpvapi.error_string(error));
        if (m_currentStream)
            emit stateChanged(QStringLiteral("Failed to load %1").arg(m_currentStream->name));
        return;
    }
    m_entryId = entry;
}

void PlayerController::onFileStarted(qint64 entry)
{
    m_startedEntry = entry;
}

void PlayerController::onPlaybackRestart()
{
    // The first frame. A late playback-restart from the file this load just replaced must not count:
    // mpv's events arrive in order, so the new file's start-file has come first if this one is its own.
    if (m_loadCommand != 0 || m_entryId < 0 || m_startedEntry != m_entryId)
        return;
    markStarted();
}

void PlayerController::onFileEnded(qint64 entry, const QString &reason, const QString &fileError)
{
    if (!m_currentStream)
        return;
    // While the loadfile awaits its reply, an end-file can only be about the file it replaces: the
    // new file can't have ended before the command finished.
    if (m_loadCommand != 0 || entry != m_entryId)
        return;
    if (reason == QLatin1String("error"))
        onLoadError(fileError);
    else if (reason == QLatin1String("eof"))
        m_watchdog->notifyEnded();  // a live stream "ending" is a dropped connection
}

void PlayerController::onLoadError(const QString &fileError)
{
    const QString hint = m_mpv->netHint();
    m_lastError = describeLoadError(fileError, hint);
    qCWarning(lcController).noquote() << QStringLiteral("Load failed for '%1': %2 (mpv: %3; net: %4)")
                                             .arg(m_currentStream->name, m_lastError, fileError.isEmpty() ? QStringLiteral("?") : fileError,
                                                  hint.isEmpty() ? QStringLiteral("-") : hint);
    m_startProbe.stop();
    m_watchdog->notifyEnded();
}

void PlayerController::probeStarted()
{
    if (!m_currentStream) {
        m_startProbe.stop();
        return;
    }
    // The fallback for a playback-restart that never comes: this load's own file, with time-pos
    // actually moving. time-pos alone appears when the container opens, before there's a picture.
    if (m_loadCommand != 0 || m_startedEntry != m_entryId)
        return;
    const std::optional<double> pos = m_mpv->timePos();
    if (!pos)
        return;
    if (!m_probePos)
        m_probePos = pos;
    else if (*pos > *m_probePos + 0.05)
        markStarted();
}

void PlayerController::markStarted()
{
    m_startProbe.stop();
    if (m_started || !m_currentStream)
        return;
    m_started = true;
    m_lastError.clear();
    if (m_watchdog->gaveUp()) {
        // The last reload connected after the watchdog gave up: the channel is playing again, so
        // monitor it again. start() also retires the "Channel unavailable" state.
        qCInfo(lcController) << "Channel came back after the watchdog gave up; monitoring again.";
        m_watchdog->start();
        resetDriftBaseline();
        m_driftTimer.start();
    }
    emit playbackStarted();
}

// ------------------------------------------------------ hardware-decode verification --- //

void PlayerController::verifyHwdec(int seq)
{
    // A check from an earlier channel is dropped instead of reporting on what plays now.
    if (seq != m_hwdecSeq || !m_currentStream)
        return;
    const PlayerProps p = m_mpv->props();
    if (!isSoftware(p.hwdecCurrent)) {
        qCInfo(lcController).noquote() << QStringLiteral("Hardware decode active: %1 (codec=%2).").arg(p.hwdecCurrent, p.videoCodec);
        emit hwdecOk(p.hwdecCurrent);
        return;
    }
    if (p.videoCodec.isEmpty()) {
        // Still connecting, or not delivering video at all. Keep retrying for a while...
        if (m_hwdecRetries < kHwdecMaxRetries) {
            ++m_hwdecRetries;
            QTimer::singleShot(kHwdecCheckMs, this, [this, seq] { verifyHwdec(seq); });
            return;
        }
        // ...still nothing. This isn't a software-decode problem, so don't blame the GPU: the
        // watchdog's "Reconnecting…" overlay already covers it.
        qCWarning(lcController).noquote() << QStringLiteral("No video after %1 checks (codec=None) — stream not delivering data, not a decode issue.")
                                                 .arg(m_hwdecRetries);
        return;
    }
    qCWarning(lcController).noquote() << QStringLiteral("SOFTWARE DECODE — hwdec='%1', codec='%2'. 4K HEVC may stutter; check the libmpv build / GPU drivers.")
                                             .arg(p.hwdecCurrent, p.videoCodec);
    // Viewer-facing, as a toast over the video: plain words, no glyphs the bundled fonts lack.
    emit hwdecWarning(QStringLiteral("Software decoding (%1) — the GPU isn't decoding this stream, so 4K may stutter. Updating graphics drivers usually fixes it.")
                          .arg(p.videoCodec.toUpper()));
}

// ----------------------------------------------------- buffering, Low Latency toggle --- //

void PlayerController::setLowLatency(bool enabled, bool reload)
{
    m_lowLatency = enabled;
    m_prefs->lowLatency = enabled;
    applyBuffering();
    qCInfo(lcController).noquote() << QStringLiteral("Low Latency %1.").arg(enabled ? QStringLiteral("ON") : QStringLiteral("OFF"));
    emit stateChanged(enabled ? QStringLiteral("Low Latency ON (close to live)") : QStringLiteral("Low Latency OFF (deep cache)"));
    if (reload && !m_currentUrl.isEmpty()) {
        reloadCurrent();
        // A user-initiated reload re-arms monitoring from scratch, even after the watchdog gave up:
        // start(), not reset(), which is a no-op once give-up has disabled it.
        m_watchdog->start();
        resetDriftBaseline();
        m_driftTimer.start();
        m_hwdecRetries = 0;
        scheduleHwdecCheck();
    }
}

void PlayerController::applyBuffering()
{
    const Buffering &profile = m_lowLatency ? kLowLatency : kDeepCache;
    m_mpv->setProperty("cache", "yes");
    m_mpv->setProperty("demuxer-readahead-secs", profile.readahead);
    m_mpv->setProperty("cache-secs", profile.cacheSecs);
    m_mpv->setProperty("demuxer-max-bytes", QByteArray::number(profile.maxBytes));
    m_mpv->setProperty("demuxer-max-back-bytes", QByteArray::number(profile.maxBackBytes));
    // Start on the first decodable frame instead of first filling cache-pause-wait seconds: measured
    // on the real provider, a channel switch drops from ~2.6 s to ~1.0 s.
    m_mpv->setProperty("cache-pause-initial", "no");
    // Rebuffer hysteresis: once a stall pauses for cache, wait for a real cushion before resuming.
    m_mpv->setProperty("cache-pause-wait", profile.pauseWait);
}

// ------------------------------------------------------------------ transport, audio --- //

bool PlayerController::togglePause()
{
    m_userPaused = !m_userPaused;
    m_mpv->setProperty("pause", m_userPaused ? "yes" : "no");
    if (!m_userPaused)
        resetDriftBaseline();  // pausing legitimately accumulates wall-clock drift
    return m_userPaused;
}

int PlayerController::setVolume(int volume)
{
    m_volumeGlide.stop();
    return applyVolume(volume);
}

int PlayerController::applyVolume(int volume)
{
    const int clamped = clampVolume(volume);
    m_mpv->setProperty("volume", QByteArray::number(clamped));
    m_prefs->volume = clamped;
    return clamped;
}

void PlayerController::glideVolume(int delta)
{
    m_volumeTarget = clampVolume((m_volumeGlide.isActive() ? m_volumeTarget : volume()) + delta);
    if (m_volumeTarget != volume() && !m_volumeGlide.isActive())
        m_volumeGlide.start();
}

void PlayerController::stepVolume()
{
    const int now = volume();
    if (now != m_volumeTarget) {
        applyVolume(now + (m_volumeTarget > now ? 1 : -1));
        emit volumeGlided();
    }
    if (volume() == m_volumeTarget)
        m_volumeGlide.stop();
}

int PlayerController::volume() const
{
    return clampVolume(m_prefs->volume);
}

// The pref is the truth, as for volume: mpv's mute property only catches up when its change event arrives, so reading it right after
// a toggle gave the old state (the icon stuck) and a second quick tap flipped from that stale state (mute and icon out of step).
bool PlayerController::toggleMute()
{
    const bool nowMuted = !m_prefs->mute;
    m_mpv->setProperty("mute", nowMuted ? "yes" : "no");
    m_prefs->mute = nowMuted;
    return nowMuted;
}

bool PlayerController::muted() const
{
    return m_prefs->mute;
}

void PlayerController::stop()
{
    m_watchdog->stop();
    m_driftTimer.stop();
    m_startProbe.stop();
    ++m_hwdecSeq;  // cancels pending decoder checks
    m_mpv->stopPlayback();
    const bool hadStream = m_currentStream.has_value();
    m_currentStream.reset();
    m_currentUrl.clear();
    m_loadCommand = 0;
    m_entryId = -1;
    m_userPaused = false;
    m_started = false;
    m_lastError.clear();
    m_drift = 0.0;
    if (hadStream)
        emit stopped();
}

// ------------------------------------------------------------------- audio, subtitles --- //

QList<TrackInfo> PlayerController::tracks(const QString &kind) const
{
    QList<TrackInfo> out;
    const QVariantList list = m_mpv->props().trackList;
    for (const QVariant &value : list) {
        const QVariantMap t = value.toMap();
        if (t.value(QStringLiteral("type")).toString() != kind || !t.contains(QStringLiteral("id")))
            continue;
        TrackInfo info;
        info.id = t.value(QStringLiteral("id")).toLongLong();
        info.lang = t.value(QStringLiteral("lang")).toString();
        info.title = t.value(QStringLiteral("title")).toString();
        if (info.title.isEmpty()) {
            QStringList bits{info.lang.isEmpty() ? QStringLiteral("Track %1").arg(info.id) : info.lang.toUpper()};
            const QString codec = t.value(QStringLiteral("codec")).toString();
            if (!codec.isEmpty())
                bits << codec.toUpper();
            QVariant channels = t.value(QStringLiteral("demux-channel-count"));
            if (!channels.isValid() || channels.toInt() == 0)
                channels = t.value(QStringLiteral("audio-channels"));
            if (kind == QLatin1String("audio") && channels.toInt() != 0)
                bits << QStringLiteral("%1ch").arg(channels.toInt());
            if (t.value(QStringLiteral("external")).toBool())
                bits << QStringLiteral("external");
            info.title = bits.join(QStringLiteral(" · "));
        }
        info.selected = t.value(QStringLiteral("selected")).toBool();
        info.isDefault = t.value(QStringLiteral("default")).toBool();
        out << info;
    }
    return out;
}

QList<TrackInfo> PlayerController::audioTracks() const
{
    return tracks(QStringLiteral("audio"));
}

QList<TrackInfo> PlayerController::subtitleTracks() const
{
    return tracks(QStringLiteral("sub"));
}

void PlayerController::setAudioTrack(qint64 id)
{
    m_mpv->setProperty("aid", QByteArray::number(id));
}

void PlayerController::setSubtitleTrack(std::optional<qint64> id)
{
    if (!id) {
        m_mpv->setProperty("sid", "no");
    } else {
        m_mpv->setProperty("sid", QByteArray::number(*id));
        m_mpv->setProperty("sub-visibility", "yes");
    }
}

// ------------------------------------------------------------------------ live stats --- //

std::optional<std::pair<qint64, qint64>> PlayerController::videoSize() const
{
    const PlayerProps p = m_mpv->props();
    if (p.width && p.height && *p.width != 0 && *p.height != 0)
        return std::make_pair(*p.width, *p.height);
    return std::nullopt;
}

std::pair<std::optional<double>, bool> PlayerController::videoFormat() const
{
    const PlayerProps p = m_mpv->props();
    std::optional<double> fps;
    if (p.containerFps && *p.containerFps > 1)
        fps = p.containerFps;
    else if (p.estimatedVfFps && *p.estimatedVfFps > 1)
        fps = p.estimatedVfFps;
    return {fps, p.gamma == QLatin1String("pq") || p.gamma == QLatin1String("hlg")};
}

std::optional<double> PlayerController::secondsBehindLive() const
{
    // The larger of the two: how much is buffered ahead, and the measured drift, which also captures
    // stalls the cache span would hide.
    const std::optional<double> cache = bufferedSeconds();
    if (!cache)
        return m_drift;
    return qMax(m_drift, *cache);
}

std::optional<double> PlayerController::bufferedSeconds() const
{
    return m_mpv->props().cacheDuration;
}

// --------------------------------------------------------------------- live-drift monitor --- //

void PlayerController::resetDriftBaseline()
{
    // The base position is captured lazily on the next tick: time-pos is absent while connecting.
    m_driftClock.start();
    m_driftBasePos.reset();
    m_drift = 0.0;  // don't report stale drift while re-baselining
}

void PlayerController::tickDrift()
{
    if (!m_watchdog->enabled()) {
        // Gave up or stopped: a drift "resync" would silently restart the reconnect cycle behind the
        // "Channel unavailable" panel.
        m_driftTimer.stop();
        return;
    }
    if (m_userPaused || m_watchdog->isReconnecting()) {
        resetDriftBaseline();
        return;
    }
    const std::optional<double> timePos = m_mpv->timePos();
    if (!timePos)
        return;
    if (!m_driftBasePos) {
        m_driftBasePos = timePos;
        m_driftClock.start();
        return;
    }
    const double elapsed = static_cast<double>(m_driftClock.elapsed()) / 1000.0;
    const double advanced = *timePos - *m_driftBasePos;
    if (advanced < -2.0) {
        // time-pos jumped backwards: a timestamp discontinuity, not drift. Re-baseline instead of
        // computing a bogus huge drift and triggering a resync storm.
        qCInfo(lcController).noquote() << QStringLiteral("Drift monitor: time-pos discontinuity (%1s backwards) — re-baselining.")
                                              .arg(QString::number(-advanced, 'f', 1));
        resetDriftBaseline();
        return;
    }
    const double drift = qMax(0.0, elapsed - advanced);
    m_drift = drift;
    const double limit = m_lowLatency ? kDriftLimitLowLatency : kDriftLimitDeepCache;
    if (drift > limit && m_driftChecks) {
        qCWarning(lcController).noquote() << QStringLiteral("Live drift %1s exceeds limit %2s — resyncing to live edge.")
                                                 .arg(QString::number(drift, 'f', 1), QString::number(limit, 'f', 1));
        emit stateChanged(QStringLiteral("Behind live by ~%1s — resyncing to live…").arg(static_cast<int>(drift)));
        reloadCurrent();
        m_watchdog->reset();
    }
}
