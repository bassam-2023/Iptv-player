#include "player/watchdog.h"

#include "logging.h"

#include <chrono>

ReconnectWatchdog::ReconnectWatchdog(std::function<PlayerProps()> read, std::function<void()> reload, std::function<bool()> userPaused,
                                     QObject *parent)
    : ReconnectWatchdog(std::move(read), std::move(reload), std::move(userPaused), Options{}, parent)
{
}

ReconnectWatchdog::ReconnectWatchdog(std::function<PlayerProps()> read, std::function<void()> reload, std::function<bool()> userPaused,
                                     Options options, QObject *parent)
    : QObject(parent),
      m_read(std::move(read)),
      m_reload(std::move(reload)),
      m_userPaused(userPaused ? std::move(userPaused) : [] { return false; }),
      m_now([] { return std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count(); }),
      m_options(options)
{
    m_poll.setInterval(1000);
    connect(&m_poll, &QTimer::timeout, this, &ReconnectWatchdog::tick);
}

void ReconnectWatchdog::start()
{
    m_enabled = true;
    m_loopReconnects = 0;  // a fresh load, possibly a new URL or format
    m_replays.clear();
    reset();
}

void ReconnectWatchdog::notifyEnded()
{
    if (m_enabled && !m_reconnecting) {
        qCWarning(lcWatchdog) << "Watchdog: stream ended/failed (end-file) — reconnecting.";
        beginReconnect();
    }
}

void ReconnectWatchdog::stop()
{
    m_enabled = false;
    m_reconnecting = false;
    m_gaveUp = false;
    m_poll.stop();
}

void ReconnectWatchdog::reset()
{
    // A fresh cycle also retires a "gave up" state, so the failure panel can never outlive the
    // state it describes.
    const bool wasReconnecting = m_reconnecting || m_gaveUp;
    m_reconnecting = false;
    m_gaveUp = false;
    m_attempt = 0;
    m_stallCount = 0;
    m_progressCount = 0;
    m_grace = m_options.graceSeconds;
    m_wait = 0;
    m_lastTimePos.reset();
    m_lastCacheDuration.reset();
    m_bufferingCount = 0;
    m_reconnectBufferingExtra = 0;
    if (wasReconnecting)
        emit recovered();
    if (m_enabled && !m_poll.isActive())
        m_poll.start();
}

void ReconnectWatchdog::tick()
{
    if (!m_enabled)
        return;
    const bool paused = m_userPaused();
    const PlayerProps p = m_read();
    const std::optional<double> timePos = p.timePos;
    const bool cacheGrowing = p.cacheDuration && m_lastCacheDuration && *p.cacheDuration > *m_lastCacheDuration + 0.05;
    m_lastCacheDuration = p.cacheDuration;
    // Forward-only: a looping stream jumps time-pos backwards each cycle and must not look healthy.
    const bool progressing = timePos && m_lastTimePos && *timePos > *m_lastTimePos + 0.01;
    const double back = timePos && m_lastTimePos ? *m_lastTimePos - *timePos : 0.0;
    const bool jumpedBack = back > 1.0;
    if (jumpedBack && !m_reconnecting)
        qCWarning(lcWatchdog).noquote() << QStringLiteral("Watchdog: time-pos jumped backwards %1s → %2s (%3).")
                                               .arg(QString::number(*m_lastTimePos, 'f', 1), QString::number(*timePos, 'f', 1),
                                                    back <= kReplayMaxS ? QStringLiteral("replay") : QStringLiteral("timestamp reset"));
    m_lastTimePos = timePos;

    if (m_reconnecting)
        tickReconnecting(paused, progressing, p.coreIdle, p.eofReached, p.pausedForCache, cacheGrowing);  // reloads jump back legitimately
    else
        tickMonitoring(paused, progressing, p.coreIdle, p.eofReached, p.pausedForCache, cacheGrowing, jumpedBack ? back : 0.0);
}

void ReconnectWatchdog::tickMonitoring(bool paused, bool progressing, bool idle, bool eof, bool pausedForCache, bool cacheGrowing,
                                       double replayS)
{
    if (paused) {
        m_stallCount = 0;
        return;
    }
    if (m_grace > 0) {
        --m_grace;
        return;
    }
    if (eof) {
        qCWarning(lcWatchdog) << "Watchdog: EOF reached — reconnecting.";
        beginReconnect();
        return;
    }
    if (replayS > 0.0 && replayS <= kReplayMaxS) {
        // A looping stream plays forward between jumps, so replays are remembered for the whole
        // window: ordinary progress doesn't clear them, and neither does a reconnect.
        const double now = m_now();
        m_replays.removeIf([&](double t) { return now - t >= kReplayWindowS; });
        m_replays.append(now);
        if (replayS >= kReplayBigS || m_replays.size() >= kReplayCount) {
            m_replays.clear();
            ++m_loopReconnects;
            if (m_loopReconnects >= 2) {
                qCWarning(lcWatchdog).noquote() << QStringLiteral("Watchdog: stream still replaying old video after a reconnect "
                                                                  "(loop %1 this load) — flagging unhealthy.")
                                                       .arg(m_loopReconnects);
                // The caller switches format or source; reloading the same URL lands on the same loop.
                emit unhealthy();
                return;
            }
            qCWarning(lcWatchdog).noquote() << QStringLiteral("Watchdog: stream is replaying old video (%1s back) — reconnecting.")
                                                   .arg(QString::number(replayS, 'f', 1));
            beginReconnect();
        }
        return;
    }
    if (progressing && !idle) {
        m_stallCount = 0;
        m_bufferingCount = 0;
        return;
    }
    // Not progressing. Paused for cache with the cache still growing: data is flowing, so this is
    // a live rebuffer. Track it separately and only escalate after a long one.
    if (pausedForCache && cacheGrowing) {
        ++m_bufferingCount;
        if (m_bufferingCount >= 30) {
            qCWarning(lcWatchdog).noquote() << QStringLiteral("Watchdog: buffering %1s with no playback (cache still growing) — treating as stalled, reconnecting.")
                                                   .arg(m_bufferingCount);
            beginReconnect();
        }
        return;
    }
    ++m_stallCount;
    if (m_stallCount >= m_options.stallSeconds) {
        qCWarning(lcWatchdog).noquote() << QStringLiteral("Watchdog: playback stalled %1s (idle=%2) — reconnecting.")
                                               .arg(QString::number(m_stallCount), idle ? QStringLiteral("True") : QStringLiteral("False"));
        beginReconnect();
    }
}

void ReconnectWatchdog::tickReconnecting(bool paused, bool progressing, bool idle, bool eof, bool pausedForCache, bool cacheGrowing)
{
    // Don't fight a user pause while mid-reconnect; just wait it out.
    if (paused)
        return;
    if (progressing && !idle && !eof) {
        ++m_progressCount;
        if (m_progressCount >= m_options.recoverTicks) {
            qCInfo(lcWatchdog).noquote() << QStringLiteral("Watchdog: playback recovered on attempt %1.").arg(m_attempt);
            m_reconnecting = false;
            m_attempt = 0;
            m_stallCount = 0;
            m_progressCount = 0;
            m_bufferingCount = 0;
            m_grace = m_options.graceSeconds;
            emit recovered();
        }
        return;
    }
    // A growing cache while paused for cache means a buffer fill is under way: don't kill it with
    // another reload, for up to 20 extra seconds per attempt.
    if (pausedForCache && cacheGrowing && m_reconnectBufferingExtra < 20) {
        ++m_reconnectBufferingExtra;
        m_progressCount = 0;
        return;
    }
    m_progressCount = 0;
    ++m_wait;
    if (m_wait >= m_attemptWindow)
        issueAttempt();
}

void ReconnectWatchdog::beginReconnect()
{
    if (m_reconnecting)
        return;
    m_reconnecting = true;
    m_attempt = 0;
    m_progressCount = 0;
    issueAttempt();
}

void ReconnectWatchdog::issueAttempt()
{
    ++m_attempt;
    if (m_attempt > m_options.maxAttempts) {
        qCCritical(lcWatchdog).noquote() << QStringLiteral("Watchdog: giving up after %1 attempts.").arg(m_options.maxAttempts);
        // Terminal until the next start(): a later reset() must not quietly re-arm polling and
        // restart the whole reconnect cycle behind the "unavailable" panel.
        m_reconnecting = false;
        m_enabled = false;
        m_gaveUp = true;
        m_poll.stop();
        emit failed();
        return;
    }
    const int backoff = qMin(m_options.backoffCap, 1 << qMin(m_attempt - 1, 20));
    m_attemptWindow = m_options.recoveryWindow + backoff;
    m_wait = 0;
    m_progressCount = 0;
    m_reconnectBufferingExtra = 0;
    qCInfo(lcWatchdog).noquote() << QStringLiteral("Watchdog: reconnect attempt %1 (reload; watch %2s for recovery).")
                                        .arg(QString::number(m_attempt), QString::number(m_attemptWindow));
    emit reconnecting(m_attempt);
    m_reload();
}
