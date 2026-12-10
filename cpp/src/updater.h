#pragma once
// In-app updates through GitHub Releases.
//
// The app asks the Releases API whether a newer version exists. If so, the UI offers to download the release's installer and
// run it; the installer closes the running app, updates in place and relaunches. Credentials never touch GitHub.
//
// The installer is only ever launched after it has been fully downloaded into a fresh private temp folder and verified: the
// byte count must match the release asset, and its SHA-256 must match the digest GitHub publishes for the asset (or a
// SHA256SUMS or <name>.sha256 asset on the release) when one is available. A partial or mismatched file is deleted, never run.

#include <QJsonArray>
#include <QJsonObject>
#include <QString>

#include <exception>
#include <functional>
#include <optional>

namespace updater {

// A download or verification failure. message() is safe to show the user.
class UpdateError : public std::exception {
public:
    explicit UpdateError(QString message) : m_message(std::move(message)), m_utf8(m_message.toUtf8()) {}
    const QString &message() const { return m_message; }
    const char *what() const noexcept override { return m_utf8.constData(); }

private:
    QString m_message;
    QByteArray m_utf8;
};

class UpdateCancelled : public UpdateError {
    using UpdateError::UpdateError;
};

// The version check itself failed: the network, or a server that wasn't making sense.
class UpdateCheckError : public UpdateError {
    using UpdateError::UpdateError;
};

struct UpdateInfo {
    QString version;                    // "1.1.0"
    QString notes;                      // release notes, in markdown
    std::optional<QString> downloadUrl; // the installer asset; without one, open the page
    QString pageUrl;                    // the release's web page
    QString assetName;                  // IPTVPlayer-Setup-1.1.0.exe
    std::optional<qint64> size;         // the asset's size in bytes, as published
    std::optional<QString> sha256;      // lowercase hex digest, when the release has one
    std::optional<QString> checksumUrl; // a SHA256SUMS or .sha256 asset, fetched when needed
};

// Where updates come from. There is one in the app: productionFeed(). Tests hand their own to reach a local server, so no
// environment variable or setting can point a real install anywhere else.
struct Feed {
    QString apiLatest;
    QString releasesPage;
    bool allowLocalHttp = false;
};
const Feed &productionFeed();

QString currentVersion();
QString releasesPage();

bool isNewer(const QString &candidate, const QString &base);
bool isTrustedUrl(const QString &url, const Feed &feed = productionFeed());

std::optional<QJsonObject> pickInstaller(const QJsonArray &assets);
std::optional<QString> digestFromAsset(const QJsonObject &asset);
std::optional<QString> digestFromText(const QString &text, const QString &name);
QString safeFilename(const QString &name);

// What a release from the API offers against version, or nothing if it isn't newer.
std::optional<UpdateInfo> parseRelease(const QJsonObject &release, const QString &version, const Feed &feed = productionFeed());

// A newer release, or nothing for "no newer version" and "no releases yet" (HTTP 404). Throws UpdateCheckError on real failures,
// so the caller can decide whether to show them. Call from a worker thread.
std::optional<UpdateInfo> checkForUpdate(double timeout = 10.0, const Feed &feed = productionFeed());

using Progress = std::function<void(qint64 done, qint64 total)>;
using Cancelled = std::function<bool()>;

// Downloads the installer into a fresh private temp folder, verifies it, and returns its path. progress may be called from this
// thread for each chunk (total 0 if unknown); cancelled is polled per chunk. On any failure the partial file and its folder are
// removed and UpdateError is thrown: the caller never gets a path to an unverified file. Call from a worker thread.
QString downloadInstaller(const QString &url, const Progress &progress = {}, double timeout = 30.0, const std::optional<UpdateInfo> &info = std::nullopt,
                          const Cancelled &cancelled = {}, const Feed &feed = productionFeed());

void discardDownload(const QString &path);
// Removes installer folders left by earlier updates. The running installer keeps its own folder locked, so it goes on a later launch.
void cleanupOldDownloads(double maxAgeSeconds = 24 * 3600);
// Starts the verified installer detached. The app should quit after this, so the installer can replace files and relaunch.
void launchInstaller(const QString &path);

}  // namespace updater
