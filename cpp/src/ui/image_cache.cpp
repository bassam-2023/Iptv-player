#include "ui/image_cache.h"

#include "logging.h"
#include "ui/workers.h"

#include <QCoreApplication>
#include <QCryptographicHash>
#include <QDateTime>
#include <QDir>
#include <QDirIterator>
#include <QFile>
#include <QFileInfo>
#include <QStandardPaths>
#include <QThread>
#include <QTimer>

#include <windows.h>

#include <algorithm>
#include <atomic>
#include <cstdint>
#include <vector>

namespace image_cache {

namespace {

constexpr qint64 kMaxAgeS = 14 * 86400;       // older entries are refetched
constexpr double kTrimTo = 0.9;               // headroom so every session doesn't trim again
constexpr qint64 kTmpStaleS = 3600;           // a .tmp this old is a crashed or killed write
constexpr qsizetype kMaxOriginal = 2 * 1024 * 1024;  // bigger originals are re-encoded
constexpr int kJpegQuality = 88;
const auto kSuffix = QStringLiteral(".img");

std::atomic_bool g_dirReady{false};
bool g_trimScheduled = false;

QString pathFor(const QString &url, int maxEdge)
{
    const QByteArray key = (url + QLatin1Char('@') + QString::number(maxEdge)).toUtf8();
    const QByteArray hash = QCryptographicHash::hash(key, QCryptographicHash::Sha1).toHex();
    return cacheDir() + QLatin1Char('/') + QString::fromLatin1(hash) + kSuffix;
}

// True when the image really uses transparency: opaque PNGs decode to an alpha format too, and
// those are far smaller and faster as JPEG.
bool hasAlpha(const QImage &image)
{
    if (!image.hasAlphaChannel())
        return false;
    const QImage alpha = image.convertToFormat(QImage::Format_Alpha8);
    for (int y = 0; y < alpha.height(); ++y) {
        const uchar *row = alpha.constScanLine(y);
        for (int x = 0; x < alpha.width(); ++x)
            if (row[x] != 0xFF)
                return true;
    }
    return false;
}

}  // namespace

Stats &stats()
{
    static Stats s;
    return s;
}

QString cacheDir()
{
    static const QString dir = [] {
        QString base = qEnvironmentVariable("LOCALAPPDATA");
        if (base.isEmpty())
            base = qEnvironmentVariable("APPDATA");
        if (base.isEmpty())
            base = QDir::tempPath();
        return QDir::fromNativeSeparators(base) + QStringLiteral("/IPTVPlayer/cache/img");
    }();
    return dir;
}

std::optional<QImage> load(const QString &url, int maxEdge)
{
    if (url.isEmpty())
        return std::nullopt;
    const QString path = pathFor(url, maxEdge);
    QFile file(path);
    if (!file.open(QIODevice::ReadOnly)) {
        stats().misses++;
        return std::nullopt;
    }
    const qint64 age = file.fileTime(QFileDevice::FileModificationTime).secsTo(QDateTime::currentDateTime());
    if (age > kMaxAgeS || age < -86400) {  // stale, or a clock jump
        stats().expired++;
        return std::nullopt;
    }
    const QByteArray data = file.readAll();
    file.close();
    QImage image;
    if (data.isEmpty() || !image.loadFromData(data) || image.isNull()) {
        stats().corrupt++;
        QFile::remove(path);
        return std::nullopt;
    }
    stats().hits++;
    return image;
}

void store(const QString &url, int maxEdge, const QImage &image, const QByteArray &original)
{
    if (url.isEmpty() || image.isNull())
        return;
    const QString path = pathFor(url, maxEdge);
    const QString tmp = QStringLiteral("%1.%2-%3.tmp")
                            .arg(path, QString::number(QCoreApplication::applicationPid()),
                                 QString::number(reinterpret_cast<quintptr>(QThread::currentThreadId())));
    if (!g_dirReady.load()) {
        QDir().mkpath(cacheDir());
        g_dirReady = true;
    }
    bool ok = false;
    if (!original.isEmpty() && original.size() <= kMaxOriginal) {
        QFile out(tmp);
        ok = out.open(QIODevice::WriteOnly) && out.write(original) == original.size();
    } else if (hasAlpha(image)) {
        ok = image.save(tmp, "PNG");
    } else {
        ok = image.save(tmp, "JPG", kJpegQuality);
    }
    // Readers never see a half-written file.
    if (ok)
        ok = MoveFileExW(reinterpret_cast<const wchar_t *>(QDir::toNativeSeparators(tmp).utf16()),
                         reinterpret_cast<const wchar_t *>(QDir::toNativeSeparators(path).utf16()), MOVEFILE_REPLACE_EXISTING);
    if (ok) {
        stats().writes++;
    } else {
        g_dirReady = false;  // e.g. the folder was deleted: recreate next time
        qCDebug(lcImageCache) << "Image cache write skipped.";
        QFile::remove(tmp);
    }
}

void trim(qint64 maxBytes)
{
    struct Entry {
        qint64 modified;
        qint64 size;
        QString path;
    };
    std::vector<Entry> files;
    qint64 total = 0;
    const qint64 now = QDateTime::currentSecsSinceEpoch();
    QDirIterator it(cacheDir(), QDir::Files | QDir::NoSymLinks);
    while (it.hasNext()) {
        it.next();
        const QFileInfo info = it.fileInfo();
        const qint64 modified = info.lastModified().toSecsSinceEpoch();
        const qint64 age = now - modified;
        const QString name = info.fileName();
        if (name.endsWith(QLatin1String(".tmp"))) {
            if (age > kTmpStaleS)
                QFile::remove(info.filePath());
            continue;
        }
        if (!name.endsWith(kSuffix))
            continue;
        if (age > kMaxAgeS) {
            QFile::remove(info.filePath());  // a miss anyway: it'd be refetched and rewritten
            stats().trimmed++;
            continue;
        }
        files.push_back({modified, info.size(), info.filePath()});
        total += info.size();
    }
    if (total <= maxBytes)
        return;
    std::sort(files.begin(), files.end(), [](const Entry &a, const Entry &b) { return a.modified < b.modified; });
    const qint64 goal = static_cast<qint64>(static_cast<double>(maxBytes) * kTrimTo);
    for (const Entry &entry : files) {
        if (total <= goal)
            break;
        QFile::remove(entry.path);
        total -= entry.size;
        stats().trimmed++;
    }
    qCDebug(lcImageCache).noquote() << QStringLiteral("Image cache trimmed to %1 MB.").arg(static_cast<double>(total) / 1048576.0, 0, 'f', 1);
}

void scheduleTrim(int delayMs)
{
    if (g_trimScheduled)
        return;
    g_trimScheduled = true;
    QTimer::singleShot(delayMs, QCoreApplication::instance(), [] {
        workers::runAsync(
            QCoreApplication::instance(), [] { trim(); }, [] {}, [](const std::exception_ptr &) {});
    });
}

}  // namespace image_cache
