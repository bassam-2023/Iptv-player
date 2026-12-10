#pragma once
// What python-mpv is to the Python app: one libmpv instance, its event thread, and its properties.
//
// The difference that matters: nothing here makes the GUI thread wait for mpv. Writes and commands
// are asynchronous, and reads return the last value mpv reported, kept up to date on the event
// thread. In Python, synchronous property reads blocked the GUI thread for about 200 ms while mpv
// reloaded a stream. Per-frame properties like time-pos also never wake the GUI thread.

#include "player/mpv_api.h"

#include <QByteArray>
#include <QList>
#include <QMutex>
#include <QObject>
#include <QString>
#include <QVariantList>

#include <atomic>
#include <optional>
#include <thread>
#include <utility>

// What mpv last reported. An unavailable property has no value: time-pos before the first frame, say.
struct PlayerProps {
    std::optional<double> timePos;
    bool eofReached = false;
    bool coreIdle = false;
    bool pausedForCache = false;
    std::optional<double> cacheDuration;
    QString hwdecCurrent;
    QString videoCodec;
    std::optional<qint64> width;
    std::optional<qint64> height;
    std::optional<double> containerFps;
    std::optional<double> estimatedVfFps;
    QString gamma;
    std::optional<double> volume;
    bool mute = false;
    QVariantList trackList;
};

using MpvOptions = QList<std::pair<QByteArray, QByteArray>>;

class MpvClient : public QObject {
    Q_OBJECT
public:
    // Options apply before mpv initializes. If it can't start, valid() is false.
    explicit MpvClient(const MpvOptions &options, QObject *parent = nullptr);
    ~MpvClient() override;

    bool valid() const { return m_handle != nullptr; }
    mpv_handle *handle() const { return m_handle; }

    PlayerProps props() const;
    std::optional<double> timePos() const;
    QString netHint() const;  // the last HTTP or network error mpv logged since clearNetHint
    void clearNetHint();

    // Asynchronous and in order with each other. Values are mpv's own text form ("yes", "12.5").
    void setProperty(const char *name, const QByteArray &value);
    quint64 loadFile(const QByteArray &url);  // loadfile <url> replace; the id comes back in commandReply
    void stopPlayback();

    void shutdown();  // stops the event thread and destroys mpv; idempotent

signals:
    // Every one of these arrives on the thread this object lives on, in the order mpv reported them.
    void fileStarted(qint64 playlistEntryId);
    void fileLoaded();
    void playbackRestart();
    void fileEnded(qint64 playlistEntryId, const QString &reason, const QString &fileError);
    void commandReply(quint64 id, qint64 playlistEntryId, int error);

private:
    void eventLoop();
    void handlePropertyChange(const mpv_event_property &change);
    void handleLogMessage(const mpv_event_log_message &message);

    mpv_handle *m_handle = nullptr;
    std::thread m_thread;
    std::atomic_bool m_stopping{false};
    std::atomic<quint64> m_nextCommand{1};
    mutable QMutex m_lock;
    PlayerProps m_props;
    QString m_netHint;
};
