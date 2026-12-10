#include "logging.h"

#include "xtream/redact.h"

#include <QCoreApplication>
#include <QDateTime>
#include <QDir>
#include <QFile>
#include <QMutex>
#include <QStandardPaths>
#include <QThread>

#include <cstdio>

Q_LOGGING_CATEGORY(lcMain, "iptv_player")
Q_LOGGING_CATEGORY(lcConfig, "iptv_player.config")
Q_LOGGING_CATEGORY(lcXtream, "iptv_player.xtream.client")
Q_LOGGING_CATEGORY(lcImageCache, "iptv_player.ui.image_cache")
Q_LOGGING_CATEGORY(lcController, "iptv_player.player.controller")
Q_LOGGING_CATEGORY(lcWatchdog, "iptv_player.player.watchdog")
Q_LOGGING_CATEGORY(lcGlWidget, "iptv_player.player.gl_widget")
Q_LOGGING_CATEGORY(lcMpv, "mpv")

namespace applog {

namespace {

constexpr qint64 kLogBytes = 1'000'000;
constexpr int kLogBackups = 3;

enum Level { Debug = 10, Info = 20, Warning = 30, Error = 40, Critical = 50 };

QMutex g_lock;
QFile g_file;
int g_level = Info;
bool g_fileFailed = false;

int levelOf(QtMsgType type)
{
    switch (type) {
    case QtDebugMsg:
        return Debug;
    case QtInfoMsg:
        return Info;
    case QtWarningMsg:
        return Warning;
    case QtCriticalMsg:
        return Error;
    case QtFatalMsg:
        return Critical;
    }
    return Warning;
}

const char *levelName(int level)
{
    switch (level) {
    case Debug:
        return "DEBUG";
    case Info:
        return "INFO";
    case Warning:
        return "WARNING";
    case Error:
        return "ERROR";
    default:
        return "CRITICAL";
    }
}

QString threadName()
{
    QThread *thread = QThread::currentThread();
    if (QCoreApplication *app = QCoreApplication::instance(); app && thread == app->thread())
        return QStringLiteral("MainThread");
    const QString name = thread ? thread->objectName() : QString();
    if (!name.isEmpty())
        return name;
    return QStringLiteral("Thread-%1").arg(reinterpret_cast<quintptr>(QThread::currentThreadId()));
}

// RotatingFileHandler: iptv.log -> iptv.log.1 -> ... -> iptv.log.3
void rollOver(const QString &path)
{
    g_file.close();
    QFile::remove(path + QStringLiteral(".%1").arg(kLogBackups));
    for (int i = kLogBackups - 1; i >= 1; --i)
        QFile::rename(path + QStringLiteral(".%1").arg(i), path + QStringLiteral(".%1").arg(i + 1));
    QFile::rename(path, path + QStringLiteral(".1"));
}

void writeFile(const QByteArray &line)
{
    if (g_fileFailed)
        return;
    const QString path = logFilePath();
    if (!g_file.isOpen()) {
        g_file.setFileName(path);
        if (!g_file.open(QIODevice::Append | QIODevice::Unbuffered)) {
            g_fileFailed = true;
            return;
        }
    }
    if (g_file.size() + line.size() > kLogBytes) {
        rollOver(path);
        g_file.setFileName(path);
        if (!g_file.open(QIODevice::Append | QIODevice::Unbuffered)) {
            g_fileFailed = true;
            return;
        }
    }
    g_file.write(line);
}

void handler(QtMsgType type, const QMessageLogContext &context, const QString &message)
{
    const int level = levelOf(type);
    if (level < g_level && type != QtFatalMsg)
        return;
    const QByteArray category(context.category ? context.category : "");
    const bool ours = category.startsWith("iptv_player") || category == "mpv";
    const QString name = ours ? QString::fromLatin1(category) : QStringLiteral("qt");
    const QString stamp = QDateTime::currentDateTime().toString(QStringLiteral("yyyy-MM-dd HH:mm:ss,zzz"));
    const QByteArray text = xtream::redact(message).toUtf8();
    const QByteArray line = stamp.toLatin1() + ' ' + QByteArray(levelName(level)).leftJustified(7, ' ') + " ["
        + threadName().toUtf8() + "] " + name.toUtf8() + ": " + text + '\n';

    QMutexLocker guard(&g_lock);
    writeFile(line);
    if (stderr && _fileno(stderr) >= 0) {
        fwrite(line.constData(), 1, static_cast<size_t>(line.size()), stderr);
        fflush(stderr);
    }
}

QString baseDir()
{
    const QString local = qEnvironmentVariable("LOCALAPPDATA");
    return local.isEmpty() ? qEnvironmentVariable("APPDATA") : local;
}

}  // namespace

QString logDir()
{
    const QString base = baseDir();
    if (!base.isEmpty()) {
        const QString path = base + QStringLiteral("/IPTVPlayer/logs");
        if (QDir().mkpath(path))
            return path;
    }
    const QString temp = QDir::tempPath() + QStringLiteral("/IPTVPlayer/logs");
    return QDir().mkpath(temp) ? temp : QDir::tempPath();
}

QString logFilePath()
{
    static const QString path = logDir() + QLatin1Char('/') + QLatin1String(kLogFilename);
    return path;
}

void setup()
{
    const QByteArray wanted = qgetenv("IPTV_LOG_LEVEL").toUpper();
    if (wanted == "DEBUG")
        g_level = Debug;
    else if (wanted == "WARNING")
        g_level = Warning;
    else if (wanted == "ERROR")
        g_level = Error;
    else if (wanted == "CRITICAL")
        g_level = Critical;
    if (g_level > Debug)
        QLoggingCategory::setFilterRules(QStringLiteral("*.debug=false"));
    qInstallMessageHandler(handler);
}

}  // namespace applog
