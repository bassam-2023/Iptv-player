#include "player/mpv_client.h"

#include "logging.h"
#include "perf_trace.h"

#include <QMutexLocker>
#include <QVariantMap>

#include <cstring>

namespace {

struct Observed {
    const char *name;
    mpv_format format;
};

const Observed kObserved[] = {
    {"time-pos", MPV_FORMAT_DOUBLE},
    {"eof-reached", MPV_FORMAT_FLAG},
    {"core-idle", MPV_FORMAT_FLAG},
    {"paused-for-cache", MPV_FORMAT_FLAG},
    {"demuxer-cache-duration", MPV_FORMAT_DOUBLE},
    {"hwdec-current", MPV_FORMAT_STRING},
    {"video-codec", MPV_FORMAT_STRING},
    {"width", MPV_FORMAT_INT64},
    {"height", MPV_FORMAT_INT64},
    {"container-fps", MPV_FORMAT_DOUBLE},
    {"estimated-vf-fps", MPV_FORMAT_DOUBLE},
    {"video-params/gamma", MPV_FORMAT_STRING},
    {"volume", MPV_FORMAT_DOUBLE},
    {"mute", MPV_FORMAT_FLAG},
    {"track-list", MPV_FORMAT_NODE},
};

QVariant nodeToVariant(const mpv_node &node)
{
    switch (node.format) {
    case MPV_FORMAT_STRING:
        return QString::fromUtf8(node.u.string);
    case MPV_FORMAT_FLAG:
        return node.u.flag != 0;
    case MPV_FORMAT_INT64:
        return QVariant::fromValue<qint64>(node.u.int64);
    case MPV_FORMAT_DOUBLE:
        return node.u.double_;
    case MPV_FORMAT_NODE_ARRAY: {
        QVariantList out;
        for (int i = 0; i < node.u.list->num; ++i)
            out << nodeToVariant(node.u.list->values[i]);
        return out;
    }
    case MPV_FORMAT_NODE_MAP: {
        QVariantMap out;
        for (int i = 0; i < node.u.list->num; ++i)
            out.insert(QString::fromUtf8(node.u.list->keys[i]), nodeToVariant(node.u.list->values[i]));
        return out;
    }
    default:
        return {};
    }
}

const char *endReason(mpv_end_file_reason reason)
{
    switch (reason) {
    case MPV_END_FILE_REASON_EOF:
        return "eof";
    case MPV_END_FILE_REASON_STOP:
        return "stop";
    case MPV_END_FILE_REASON_QUIT:
        return "quit";
    case MPV_END_FILE_REASON_ERROR:
        return "error";
    case MPV_END_FILE_REASON_REDIRECT:
        return "redirect";
    }
    return "";
}

}  // namespace

MpvClient::MpvClient(const MpvOptions &options, QObject *parent) : QObject(parent)
{
    mpv_handle *handle = mpvapi.create();
    if (!handle)
        return;
    // python-mpv sets this itself, so the Python app has always run with it.
    mpvapi.set_option_string(handle, "audio-display", "no");
    for (const auto &[key, value] : options)
        if (const int rc = mpvapi.set_option_string(handle, key.constData(), value.constData()); rc < 0)
            qCInfo(lcMpv).noquote() << QStringLiteral("libmpv has no use for option %1 (%2); ignored")
                                           .arg(QString::fromLatin1(key), QString::fromUtf8(mpvapi.error_string(rc)));
    if (mpvapi.initialize(handle) < 0) {
        mpvapi.terminate_destroy(handle);
        return;
    }
    mpvapi.request_log_messages(handle, "info");
    for (const Observed &property : kObserved)
        mpvapi.observe_property(handle, 0, property.name, property.format);
    m_handle = handle;
    m_thread = std::thread([this] { eventLoop(); });
}

MpvClient::~MpvClient()
{
    shutdown();
}

void MpvClient::shutdown()
{
    if (!m_handle)
        return;
    m_stopping = true;
    mpvapi.wakeup(m_handle);
    if (m_thread.joinable())
        m_thread.join();
    mpv_handle *handle = m_handle;
    m_handle = nullptr;
    mpvapi.terminate_destroy(handle);
}

PlayerProps MpvClient::props() const
{
    QMutexLocker guard(&m_lock);
    return m_props;
}

std::optional<double> MpvClient::timePos() const
{
    QMutexLocker guard(&m_lock);
    return m_props.timePos;
}

namespace {
// FFmpeg has one log for the whole process and mpv hands it to the first player alone, so a second player's "HTTP error 403" arrives on
// the first one's client. Its network errors are therefore kept for every client. Two loads failing at the same moment could swap
// reasons; a retry then sets them right.
QMutex ffmpegHintLock;
QString ffmpegHint;
}  // namespace

QString MpvClient::netHint() const
{
    {
        QMutexLocker guard(&m_lock);
        if (!m_netHint.isEmpty())
            return m_netHint;
    }
    QMutexLocker guard(&ffmpegHintLock);
    return ffmpegHint;
}

void MpvClient::clearNetHint()
{
    {
        QMutexLocker guard(&m_lock);
        m_netHint.clear();
    }
    QMutexLocker guard(&ffmpegHintLock);
    ffmpegHint.clear();
}

void MpvClient::setProperty(const char *name, const QByteArray &value)
{
    if (!m_handle)
        return;
    const char *text = value.constData();
    mpvapi.set_property_async(m_handle, 0, name, MPV_FORMAT_STRING, &text);  // mpv copies the value
}

quint64 MpvClient::loadFile(const QByteArray &url)
{
    if (!m_handle)
        return 0;
    const quint64 id = m_nextCommand++;
    const char *command[] = {"loadfile", url.constData(), "replace", nullptr};
    if (mpvapi.command_async(m_handle, id, command) < 0)
        return 0;
    return id;
}

void MpvClient::stopPlayback()
{
    if (!m_handle)
        return;
    const char *command[] = {"stop", nullptr};
    mpvapi.command_async(m_handle, m_nextCommand++, command);
}

void MpvClient::eventLoop()
{
    while (!m_stopping) {
        mpv_event *event = mpvapi.wait_event(m_handle, -1);
        switch (event->event_id) {
        case MPV_EVENT_PROPERTY_CHANGE:
            handlePropertyChange(*static_cast<mpv_event_property *>(event->data));
            break;
        case MPV_EVENT_LOG_MESSAGE:
            handleLogMessage(*static_cast<mpv_event_log_message *>(event->data));
            break;
        case MPV_EVENT_START_FILE: {
            {
                // Whatever time-pos says now is about the file being replaced.
                QMutexLocker guard(&m_lock);
                m_props.timePos.reset();
            }
            perf_trace::mark("mpv_start_file");
            emit fileStarted(static_cast<mpv_event_start_file *>(event->data)->playlist_entry_id);
            break;
        }
        case MPV_EVENT_END_FILE: {
            const auto *end = static_cast<mpv_event_end_file *>(event->data);
            const QString error = end->reason == MPV_END_FILE_REASON_ERROR ? QString::fromUtf8(mpvapi.error_string(end->error)) : QString();
            emit fileEnded(end->playlist_entry_id, QString::fromLatin1(endReason(end->reason)), error);
            break;
        }
        case MPV_EVENT_FILE_LOADED:
            perf_trace::mark("mpv_file_loaded");
            emit fileLoaded();
            break;
        case MPV_EVENT_PLAYBACK_RESTART:
            perf_trace::mark("mpv_playback_restart");
            emit playbackRestart();
            break;
        case MPV_EVENT_COMMAND_REPLY: {
            qint64 entry = -1;
            if (event->data && event->error >= 0) {
                const mpv_node &result = static_cast<mpv_event_command *>(event->data)->result;
                if (result.format == MPV_FORMAT_NODE_MAP) {
                    for (int i = 0; i < result.u.list->num; ++i)
                        if (qstrcmp(result.u.list->keys[i], "playlist_entry_id") == 0
                            && result.u.list->values[i].format == MPV_FORMAT_INT64)
                            entry = result.u.list->values[i].u.int64;
                }
            }
            emit commandReply(event->reply_userdata, entry, event->error);
            break;
        }
        case MPV_EVENT_SHUTDOWN:
            return;
        default:
            break;
        }
    }
}

void MpvClient::handlePropertyChange(const mpv_event_property &change)
{
    const auto number = [&change]() -> std::optional<double> {
        if (change.format == MPV_FORMAT_DOUBLE)
            return *static_cast<double *>(change.data);
        return std::nullopt;
    };
    const auto flag = [&change] { return change.format == MPV_FORMAT_FLAG && *static_cast<int *>(change.data) != 0; };
    const auto text = [&change] {
        return change.format == MPV_FORMAT_STRING ? QString::fromUtf8(*static_cast<char **>(change.data)) : QString();
    };
    const auto integer = [&change]() -> std::optional<qint64> {
        if (change.format == MPV_FORMAT_INT64)
            return *static_cast<qint64 *>(change.data);
        return std::nullopt;
    };
    const char *name = change.name;
    QVariantList tracks;
    const bool isTrackList = std::strcmp(name, "track-list") == 0;
    if (isTrackList && change.format == MPV_FORMAT_NODE)
        tracks = nodeToVariant(*static_cast<mpv_node *>(change.data)).toList();

    QMutexLocker guard(&m_lock);
    PlayerProps &p = m_props;
    if (std::strcmp(name, "time-pos") == 0) {
        p.timePos = number();
        if (p.timePos)
            perf_trace::mark("mpv_time_pos");
    }
    else if (std::strcmp(name, "eof-reached") == 0)
        p.eofReached = flag();
    else if (std::strcmp(name, "core-idle") == 0)
        p.coreIdle = flag();
    else if (std::strcmp(name, "paused-for-cache") == 0)
        p.pausedForCache = flag();
    else if (std::strcmp(name, "demuxer-cache-duration") == 0)
        p.cacheDuration = number();
    else if (std::strcmp(name, "hwdec-current") == 0)
        p.hwdecCurrent = text();
    else if (std::strcmp(name, "video-codec") == 0)
        p.videoCodec = text();
    else if (std::strcmp(name, "width") == 0)
        p.width = integer();
    else if (std::strcmp(name, "height") == 0)
        p.height = integer();
    else if (std::strcmp(name, "container-fps") == 0)
        p.containerFps = number();
    else if (std::strcmp(name, "estimated-vf-fps") == 0)
        p.estimatedVfFps = number();
    else if (std::strcmp(name, "video-params/gamma") == 0)
        p.gamma = text();
    else if (std::strcmp(name, "volume") == 0)
        p.volume = number();
    else if (std::strcmp(name, "mute") == 0)
        p.mute = flag();
    else if (isTrackList)
        p.trackList = tracks;
}

void MpvClient::handleLogMessage(const mpv_event_log_message &message)
{
    const QByteArray level(message.level);
    const QString text = QString::fromUtf8(message.text).trimmed();
    const QString line = QLatin1Char('[') + QString::fromUtf8(message.prefix) + QLatin1String("] ") + text;
    if (level == "fatal" || level == "error")
        qCCritical(lcMpv).noquote() << line;
    else if (level == "warn")
        qCWarning(lcMpv).noquote() << line;
    else if (level == "info" || level == "status")
        qCInfo(lcMpv).noquote() << line;
    else
        qCDebug(lcMpv).noquote() << line;

    // Remember the last network error, so a load error can say why: end-file only ever says
    // "loading failed".
    if (level != "error" && level != "warn" && level != "fatal")
        return;
    const QString low = text.toLower();
    for (const char *token : {"http error", "server returned", "connection refused", "timed out", "failed to resolve", "unreachable"}) {
        if (low.contains(QLatin1String(token))) {
            if (QByteArray(message.prefix).startsWith("ffmpeg")) {
                QMutexLocker guard(&ffmpegHintLock);
                ffmpegHint = text;
            } else {
                QMutexLocker guard(&m_lock);
                m_netHint = text;
            }
            return;
        }
    }
}
