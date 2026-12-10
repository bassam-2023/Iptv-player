#pragma once
// The app-level reconnect watchdog, poll-driven, with
// exponential backoff. Xtream .ts streams drop and we park on a channel for hours, so this is the
// real safety net. tests/test_watchdog.cpp holds it to the Python one, tick by tick.
//
// A single 1 s timer drives everything, so recovery is seen by the same poll that sees stalls.
//
// Monitoring: after a grace window, no forward progress for stallSeconds while not paused, or EOF,
// starts reconnecting. If mpv is paused for cache and the cache is still growing, that's a live
// rebuffer and not a dead stream, and only about 30 s of it counts as a stall. A backward time-pos
// jump of up to kReplayMaxS is a replay, the provider re-sending video it already sent. One replay of
// kReplayBigS or more, or kReplayCount within kReplayWindowS, means the stream is looping: reconnect
// the first time, and flag it unhealthy the next time on the same load, because a plain reconnect
// lands on the same loop.
//
// Reconnecting: playing for recoverTicks seconds in a row means recovered. Otherwise, when this
// attempt's window ends, the next reload comes with a longer backoff (1, 2, 4, 8, 16 s). After
// maxAttempts it gives up. A growing cache holds off the next reload for up to 20 s per attempt.

#include "player/mpv_client.h"

#include <QList>
#include <QObject>
#include <QTimer>

#include <functional>
#include <optional>

class ReconnectWatchdog : public QObject {
    Q_OBJECT
public:
    static constexpr double kReplayMaxS = 600.0;
    static constexpr double kReplayBigS = 20.0;
    static constexpr int kReplayCount = 2;
    static constexpr double kReplayWindowS = 300.0;

    struct Options {
        int stallSeconds = 8;
        int graceSeconds = 6;
        int maxAttempts = 7;
        int backoffCap = 16;
        int recoveryWindow = 5;  // seconds to watch after a reload, on top of the backoff
        int recoverTicks = 2;    // consecutive progressing seconds that mean recovered
    };

    ReconnectWatchdog(std::function<PlayerProps()> read, std::function<void()> reload, std::function<bool()> userPaused,
                      QObject *parent = nullptr);
    ReconnectWatchdog(std::function<PlayerProps()> read, std::function<void()> reload, std::function<bool()> userPaused,
                      Options options, QObject *parent = nullptr);

    void start();  // a fresh load: enable monitoring, forget loops
    void stop();
    void reset();  // a fresh grace window; abandons any reconnect in progress
    void notifyEnded();  // the player reported end-file: reconnect now, don't wait for the stall

    bool enabled() const { return m_enabled; }
    bool gaveUp() const { return m_gaveUp; }
    bool isReconnecting() const { return m_reconnecting; }

    void setMaxAttempts(int attempts) { m_options.maxAttempts = attempts; }
    int maxAttempts() const { return m_options.maxAttempts; }

    // The timer's slot. Public for tests, which also set the clock.
    void tick();
    void setClockForTests(std::function<double()> now) { m_now = std::move(now); }

signals:
    void reconnecting(int attempt);
    void recovered();
    void failed();
    void unhealthy();

private:
    void tickMonitoring(bool paused, bool progressing, bool idle, bool eof, bool pausedForCache, bool cacheGrowing, double replayS);
    void tickReconnecting(bool paused, bool progressing, bool idle, bool eof, bool pausedForCache, bool cacheGrowing);
    void beginReconnect();
    void issueAttempt();

    std::function<PlayerProps()> m_read;
    std::function<void()> m_reload;
    std::function<bool()> m_userPaused;
    std::function<double()> m_now;
    Options m_options;

    bool m_enabled = false;
    bool m_reconnecting = false;
    bool m_gaveUp = false;  // set once maxAttempts is exhausted, cleared only by start()
    int m_attempt = 0;
    int m_stallCount = 0;
    int m_progressCount = 0;
    int m_grace = 0;
    int m_wait = 0;
    int m_attemptWindow = 0;
    std::optional<double> m_lastTimePos;
    std::optional<double> m_lastCacheDuration;
    int m_bufferingCount = 0;
    int m_reconnectBufferingExtra = 0;
    QList<double> m_replays;   // when, pruned to kReplayWindowS
    int m_loopReconnects = 0;  // per load: loop, recover, loop on the same URL still escalates
    QTimer m_poll;
};
