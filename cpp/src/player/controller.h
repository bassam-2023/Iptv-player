#pragma once
// Playback control over one libmpv instance. Loads a
// channel, verifies the decoder is really hardware, switches the Low Latency buffering, owns the
// reconnect watchdog and resyncs a stream that drifts too far behind live.

#include "config.h"
#include "player/mpv_client.h"
#include "player/watchdog.h"
#include "xtream/models.h"

#include <QElapsedTimer>
#include <QObject>
#include <QTimer>

#include <optional>
#include <utility>

// The mpv options for these preferences. vo=libmpv is mandatory for the render API, and hwdec is a
// full GPU path, never auto-copy. Low Latency is applied separately, not here.
MpvOptions buildMpvOptions(const config::PlayerPrefs &prefs);

// mpv's terse file_error, plus the last network error it logged, as a sentence a viewer can act on.
QString describeLoadError(const QString &fileError, const QString &netHint);

struct TrackInfo {
    qint64 id = 0;
    QString title;
    QString lang;
    bool selected = false;
    bool isDefault = false;
};

class PlayerController : public QObject {
    Q_OBJECT
public:
    // For benches: a clipped window's video drifts, and the reload after 15 s of that isn't what they measure.
    void setDriftChecks(bool on) { m_driftChecks = on; }

    PlayerController(MpvClient *mpv, config::PlayerPrefs *prefs, QObject *parent = nullptr);

    void load(const Stream &stream, const QString &url);  // hard-cut replace
    void retry();                                         // the failure panel's Retry, the gear menu's Reload
    void stop();

    const std::optional<Stream> &currentStream() const { return m_currentStream; }
    const QString &lastError() const { return m_lastError; }  // why the current load last failed
    bool hasStarted() const { return m_started; }             // the current load has played its first frame

    bool lowLatency() const { return m_lowLatency; }
    void setLowLatency(bool enabled, bool reload = true);

    bool togglePause();
    bool paused() const { return m_userPaused; }
    int setVolume(int volume);  // at once (a drag): stops a glide
    // Moves the volume by delta one step at a time, through every number, a step every VOLUME_STEP_MS: the +/- keys and the wheel.
    // Another call while it glides moves the target on. volumeGlided() follows each step.
    void glideVolume(int delta);
    int volume() const;  // what was last set, not mpv's echo of it, which lags a moment behind
    static constexpr int VOLUME_STEP_MS = 10;
    bool toggleMute();
    bool muted() const;

    QList<TrackInfo> audioTracks() const;
    QList<TrackInfo> subtitleTracks() const;
    void setAudioTrack(qint64 id);
    void setSubtitleTrack(std::optional<qint64> id);  // nothing turns subtitles off

    std::optional<std::pair<qint64, qint64>> videoSize() const;
    std::pair<std::optional<double>, bool> videoFormat() const;  // fps, and whether it's HDR (PQ or HLG)
    std::optional<double> secondsBehindLive() const;
    std::optional<double> bufferedSeconds() const;

    ReconnectWatchdog *watchdog() const { return m_watchdog; }

signals:
    void hwdecOk(const QString &decoder);
    void hwdecWarning(const QString &message);
    void stateChanged(const QString &status);
    void channelChanged(const Stream &stream);
    // The stream keeps looping or failing: consider another source or format, like per-channel HLS.
    void streamUnhealthy(const Stream &stream);
    void playbackStarted();  // once per load, when the first frame actually plays
    void stopped();
    void volumeGlided();  // a glide's step: show the new level

private:
    bool play(const QString &url);
    void scheduleHwdecCheck();
    void verifyHwdec(int seq);
    void reloadCurrent();
    void onStreamUnhealthy();
    void onWatchdogFailed();
    void onFileStarted(qint64 entry);
    void onPlaybackRestart();
    void onFileEnded(qint64 entry, const QString &reason, const QString &fileError);
    void onCommandReply(quint64 id, qint64 entry, int error);
    void onLoadError(const QString &fileError);
    void probeStarted();
    void markStarted();
    void applyBuffering();
    void resetDriftBaseline();
    void tickDrift();
    int applyVolume(int volume);
    void stepVolume();
    QList<TrackInfo> tracks(const QString &kind) const;

    MpvClient *m_mpv;
    config::PlayerPrefs *m_prefs;
    bool m_lowLatency;
    std::optional<Stream> m_currentStream;
    QString m_currentUrl;
    bool m_userPaused = false;
    int m_hwdecRetries = 0;
    int m_hwdecSeq = 0;  // bumped only by a fresh load, so a reconnect can't cancel its decoder check
    bool m_started = false;
    QString m_lastError;

    // Which file the current load is, so a late event from the file it replaced is ignored.
    quint64 m_loadCommand = 0;       // the loadfile awaiting its reply, 0 if none
    qint64 m_entryId = -1;           // that load's playlist entry, once known
    qint64 m_startedEntry = -1;      // the entry mpv last said it started
    std::optional<double> m_probePos;  // time-pos when the start probe first saw it

    bool m_driftChecks = true;
    QElapsedTimer m_driftClock;
    std::optional<double> m_driftBasePos;
    double m_drift = 0.0;
    QTimer m_driftTimer;
    QTimer m_startProbe;
    QTimer m_volumeGlide;
    int m_volumeTarget = 0;
    ReconnectWatchdog *m_watchdog;
};
