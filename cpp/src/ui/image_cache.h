#pragma once
// A best-effort disk cache of downscaled logos.
//
// Location %LOCALAPPDATA%\IPTVPlayer\cache\img, same key and same format as Python, so an upgrade
// keeps its cache. Entries past 14 days are misses; the folder is bounded by one delayed
// background trim per session. An I/O error is a miss or a skipped write; a file that doesn't
// decode is deleted and refetched by the caller.
//
// load, store and trim do blocking disk I/O: worker threads only. scheduleTrim runs on the GUI thread.

#include <QByteArray>
#include <QImage>
#include <QString>

#include <atomic>
#include <optional>

namespace image_cache {

struct Stats {  // diagnostics for the perf harness
    std::atomic<int> hits{0};
    std::atomic<int> misses{0};
    std::atomic<int> expired{0};
    std::atomic<int> writes{0};
    std::atomic<int> corrupt{0};
    std::atomic<int> trimmed{0};
};
Stats &stats();

QString cacheDir();
std::optional<QImage> load(const QString &url, int maxEdge);
// original: the downloaded bytes when image IS that file undownscaled, written as they came.
void store(const QString &url, int maxEdge, const QImage &image, const QByteArray &original = {});
void trim(qint64 maxBytes = 200 * 1024 * 1024);
void scheduleTrim(int delayMs = 45'000);

}  // namespace image_cache
