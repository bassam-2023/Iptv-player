#include "updater.h"

#include "jsonutil.h"
#include "logging.h"
#include "xtream/http.h"

#include <QCryptographicHash>
#include <QDateTime>
#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QJsonValue>
#include <QLocale>
#include <QProcess>
#include <QRegularExpression>
#include <QTemporaryDir>
#include <QUrl>

#include <vector>

namespace updater {

namespace {

// Owner/repo for the update feed. Change here if the repo moves.
#define IPTV_GITHUB_REPO "bassam-2023/Iptv-player"

// Inno Setup flags for a quiet in-place update. The installer's own [Run] entry relaunches the app, so the restart manager isn't
// asked to, which avoids a double launch.
const QStringList &installerArgs()
{
    static const QStringList args{QStringLiteral("/SILENT"), QStringLiteral("/CLOSEAPPLICATIONS")};
    return args;
}

const auto kAcceptHeader = QStringLiteral("Accept: application/vnd.github+json\r\n");
const auto kAgentHeader = QStringLiteral("User-Agent: IPTVPlayer-Updater\r\n");
const auto kTempPrefix = QStringLiteral("IPTVPlayer-update-");

// str.splitlines(): every line boundary Python knows, with no empty last line.
QStringList splitLines(const QString &text)
{
    QStringList lines;
    qsizetype start = 0;
    for (qsizetype i = 0; i < text.size(); ++i) {
        const char16_t c = text.at(i).unicode();
        const bool boundary = c == u'\n' || c == u'\r' || c == 0x0B || c == 0x0C || c == 0x1C || c == 0x1D || c == 0x1E || c == 0x85 || c == 0x2028 || c == 0x2029;
        if (!boundary)
            continue;
        lines << text.mid(start, i - start);
        if (c == u'\r' && i + 1 < text.size() && text.at(i + 1) == u'\n')
            ++i;
        start = i + 1;
    }
    if (start < text.size())
        lines << text.mid(start);
    return lines;
}

const QRegularExpression &sha256Pattern()
{
    static const QRegularExpression re(QStringLiteral("\\b([0-9a-fA-F]{64})\\b"), QRegularExpression::UseUnicodePropertiesOption);
    return re;
}

// A number of any length, for comparing: no leading zeros.
QStringList versionParts(const QString &text)
{
    static const QRegularExpression digits(QStringLiteral("\\d+"), QRegularExpression::UseUnicodePropertiesOption);
    QStringList parts;
    auto it = digits.globalMatch(text);
    while (it.hasNext() && parts.size() < 4) {
        QString value;
        for (const QChar c : it.next().captured(0))
            value += QChar(static_cast<char16_t>(u'0' + c.digitValue()));
        while (value.size() > 1 && value.startsWith(QLatin1Char('0')))
            value.remove(0, 1);
        parts << value;
    }
    if (parts.isEmpty())
        parts << QStringLiteral("0");
    return parts;
}

int compareNumbers(const QString &a, const QString &b)
{
    if (a.size() != b.size())
        return a.size() < b.size() ? -1 : 1;
    return a.compare(b);
}

QString checkFailureText(xtream::HttpResult::Failure failure)
{
    switch (failure) {
    case xtream::HttpResult::TlsFailed:
        return QStringLiteral("A secure connection to the update server failed.");
    case xtream::HttpResult::ConnectTimeout:
    case xtream::HttpResult::ReadTimeout:
        return QStringLiteral("The update server didn't answer in time.");
    case xtream::HttpResult::InvalidUrl:
        return QStringLiteral("The update address isn't valid.");
    default:
        return QStringLiteral("Couldn't reach the update server.");
    }
}

std::optional<QString> fetchChecksum(const QString &url, const QString &name, double timeout)
{
    xtream::HttpSession session;
    xtream::HttpSession::Options options;
    options.connectTimeout = options.readTimeout = timeout;
    options.headers = kAgentHeader;
    options.secureRedirectsOnly = true;
    const xtream::HttpResult result = session.getOnce(url, options);
    if (!result.ok() || result.status >= 400) {
        qCWarning(lcMain).noquote() << "Couldn't fetch the release checksum file:" << (result.ok() ? QStringLiteral("HTTP %1").arg(result.status) : checkFailureText(result.failure));
        return std::nullopt;
    }
    return digestFromText(QString::fromUtf8(result.body).left(65536), name);
}

}  // namespace

const Feed &productionFeed()
{
    static const Feed feed{QStringLiteral("https://api.github.com/repos/" IPTV_GITHUB_REPO "/releases/latest"),
                           QStringLiteral("https://github.com/" IPTV_GITHUB_REPO "/releases/latest"), false};
    return feed;
}

QString currentVersion()
{
    return QStringLiteral(IPTV_VERSION);
}

QString releasesPage()
{
    return productionFeed().releasesPage;
}

bool isNewer(const QString &candidate, const QString &base)
{
    QStringList a = versionParts(candidate);
    QStringList b = versionParts(base);
    const qsizetype n = qMax(a.size(), b.size());
    while (a.size() < n)
        a << QStringLiteral("0");
    while (b.size() < n)
        b << QStringLiteral("0");
    for (qsizetype i = 0; i < n; ++i) {
        const int order = compareNumbers(a.at(i), b.at(i));
        if (order != 0)
            return order > 0;
    }
    return false;
}

bool isTrustedUrl(const QString &url, const Feed &feed)
{
    if (url.isEmpty())
        return false;
    // The parser the download itself goes through: what's checked is what's fetched. It's stricter than Python's urlsplit, which
    // takes a host from "https://evil.example\@github.com/" while refusing nothing.
    const QUrl parsed(url, QUrl::StrictMode);
    if (!parsed.isValid())
        return false;
    const QString host = parsed.host().toLower();
    if (feed.allowLocalHttp && parsed.scheme() == QLatin1String("http") && host == QLatin1String("127.0.0.1"))
        return true;
    if (parsed.scheme() != QLatin1String("https"))
        return false;
    // Release downloads redirect to *.githubusercontent.com.
    return host == QLatin1String("github.com") || host == QLatin1String("objects.githubusercontent.com") || host.endsWith(QLatin1String(".githubusercontent.com"));
}

std::optional<QJsonObject> pickInstaller(const QJsonArray &assets)
{
    // What the build produces: IPTVPlayer-Setup-<version>.exe.
    static const QRegularExpression installer(QStringLiteral("^IPTVPlayer-Setup-.*\\.exe$"), QRegularExpression::CaseInsensitiveOption);
    std::vector<QJsonObject> exes;
    for (const QJsonValue &value : assets) {
        const QJsonObject asset = value.toObject();
        if (jsonutil::strOr(asset[QLatin1String("name")], {}).toLower().endsWith(QLatin1String(".exe")))
            exes.push_back(asset);
    }
    for (const QJsonObject &asset : exes)
        if (installer.match(jsonutil::strOr(asset[QLatin1String("name")], {})).hasMatch())
            return asset;
    if (!exes.empty())
        return exes.front();  // older releases
    return std::nullopt;
}

std::optional<QString> digestFromAsset(const QJsonObject &asset)
{
    static const QRegularExpression hex(QRegularExpression::anchoredPattern(QStringLiteral("[0-9a-fA-F]{64}")));
    const QString raw = jsonutil::strOr(asset[QLatin1String("digest")], {});
    const qsizetype colon = raw.indexOf(QLatin1Char(':'));
    if (colon < 0)
        return std::nullopt;
    const QString value = raw.mid(colon + 1);
    if (raw.left(colon).toLower() == QLatin1String("sha256") && hex.match(value).hasMatch())
        return value.toLower();
    return std::nullopt;
}

std::optional<QString> digestFromText(const QString &text, const QString &name)
{
    const QStringList lines = splitLines(text);
    const QString lowerName = name.toLower();
    for (const QString &line : lines) {
        const QRegularExpressionMatch match = sha256Pattern().match(line);
        if (match.hasMatch() && !name.isEmpty() && line.toLower().contains(lowerName))
            return match.captured(1).toLower();
    }
    // A lone digest in a single-file .sha256 asset.
    QStringList digests;
    auto it = sha256Pattern().globalMatch(text);
    while (it.hasNext()) {
        const QString digest = it.next().captured(1).toLower();
        if (!digests.contains(digest))
            digests << digest;
    }
    if (digests.size() == 1 && lines.size() <= 2)
        return digests.first();
    return std::nullopt;
}

QString safeFilename(const QString &name)
{
    // os.path.basename on Windows: after the last slash of either kind, and after a drive's colon.
    QString base = name;
    if (base.size() >= 2 && base.at(1) == QLatin1Char(':') && base.at(0).isLetter() && base.at(0).unicode() < 128)
        base.remove(0, 2);
    base = base.mid(qMax(base.lastIndexOf(QLatin1Char('/')), base.lastIndexOf(QLatin1Char('\\'))) + 1);
    static const QRegularExpression unsafe(QStringLiteral("[^A-Za-z0-9._-]+"));
    base.replace(unsafe, QStringLiteral("_"));
    return base.toLower().endsWith(QLatin1String(".exe")) ? base : QStringLiteral("IPTVPlayer-Setup.exe");
}

std::optional<UpdateInfo> parseRelease(const QJsonObject &release, const QString &version, const Feed &feed)
{
    const QString tag = jsonutil::strOr(release[QLatin1String("tag_name")], {});
    if (tag.isEmpty() || !isNewer(tag, version))
        return std::nullopt;

    QJsonArray assets;
    for (const QJsonValue &value : release[QLatin1String("assets")].toArray())
        if (value.isObject())
            assets.append(value);

    UpdateInfo info;
    QString trimmedTag = tag;
    while (trimmedTag.startsWith(QLatin1Char('v')) || trimmedTag.startsWith(QLatin1Char('V')))
        trimmedTag.remove(0, 1);
    info.version = trimmedTag;
    const QString body = jsonutil::strOr(release[QLatin1String("body")], {});
    info.notes = body.trimmed();
    info.pageUrl = jsonutil::strOr(release[QLatin1String("html_url")], feed.releasesPage);

    if (const std::optional<QJsonObject> installer = pickInstaller(assets)) {
        const QString url = jsonutil::truthy((*installer)[QLatin1String("browser_download_url")]) ? jsonutil::str((*installer)[QLatin1String("browser_download_url")]) : QString();
        if (isTrustedUrl(url, feed))
            info.downloadUrl = url;
        else
            qCWarning(lcMain).noquote() << "Ignoring installer asset from an unexpected host:" << url;
        info.assetName = jsonutil::strOr((*installer)[QLatin1String("name")], {});
        const std::optional<qint64> size = jsonutil::toInt((*installer)[QLatin1String("size")]);
        if (size && *size != 0)
            info.size = size;
        info.sha256 = digestFromAsset(*installer);
        if (!info.sha256)
            info.sha256 = digestFromText(body, info.assetName);
        if (!info.sha256) {
            const QString wanted = info.assetName.toLower() + QLatin1String(".sha256");
            for (const QJsonValue &value : std::as_const(assets)) {
                const QJsonObject asset = value.toObject();
                const QString name = jsonutil::strOr(asset[QLatin1String("name")], {}).toLower();
                if (name == QLatin1String("sha256sums") || name == QLatin1String("sha256sums.txt") || name == wanted) {
                    const QString sums = jsonutil::truthy(asset[QLatin1String("browser_download_url")]) ? jsonutil::str(asset[QLatin1String("browser_download_url")]) : QString();
                    if (isTrustedUrl(sums, feed)) {
                        info.checksumUrl = sums;
                        break;
                    }
                }
            }
        }
    }
    return info;
}

std::optional<UpdateInfo> checkForUpdate(double timeout, const Feed &feed)
{
    cleanupOldDownloads();
    xtream::HttpSession session;
    xtream::HttpSession::Options options;
    options.connectTimeout = options.readTimeout = timeout;
    options.headers = kAcceptHeader + kAgentHeader;
    options.secureRedirectsOnly = true;
    const xtream::HttpResult result = session.getOnce(feed.apiLatest, options);
    if (!result.ok())
        throw UpdateCheckError(checkFailureText(result.failure));
    if (result.status == 404) {
        qCInfo(lcMain) << "No published release found (yet).";
        return std::nullopt;
    }
    if (result.status >= 400)
        throw UpdateCheckError(QStringLiteral("The update server answered with an error (HTTP %1).").arg(result.status));
    QJsonValue data;
    if (!jsonutil::parse(result.body, &data) || !data.isObject())
        throw UpdateCheckError(QStringLiteral("The update server's answer wasn't understood."));
    return parseRelease(data.toObject(), currentVersion(), feed);
}

QString downloadInstaller(const QString &url, const Progress &progress, double timeout, const std::optional<UpdateInfo> &info, const Cancelled &cancelled, const Feed &feed)
{
    if (!isTrustedUrl(url, feed))
        throw UpdateError(QStringLiteral("The update download link isn't from GitHub — not downloading it."));
    const std::optional<qint64> expectedSize = info ? info->size : std::nullopt;
    std::optional<QString> expectedSha = info ? info->sha256 : std::nullopt;
    if (info && !expectedSha && info->checksumUrl)
        expectedSha = fetchChecksum(*info->checksumUrl, info->assetName, timeout);

    QTemporaryDir temp(QDir::tempPath() + QLatin1Char('/') + kTempPrefix + QStringLiteral("XXXXXX"));
    if (!temp.isValid())
        throw UpdateError(QStringLiteral("Couldn't save the installer: %1").arg(temp.errorString()));
    temp.setAutoRemove(false);
    const QString workdir = temp.path();
    const QString final = workdir + QLatin1Char('/') + safeFilename(info ? info->assetName : QString());
    const QString part = final + QLatin1String(".part");
    const auto cleanUp = [&workdir] { QDir(workdir).removeRecursively(); };

    try {
        QCryptographicHash digest(QCryptographicHash::Sha256);
        qint64 done = 0;
        qint64 total = 0;
        bool wasCancelled = false;
        bool writeFailed = false;
        QFile file(part);
        if (!file.open(QIODevice::WriteOnly))
            throw UpdateError(QStringLiteral("Couldn't save the installer: %1").arg(file.errorString()));

        xtream::HttpSession session;
        xtream::HttpSession::Options options;
        options.connectTimeout = options.readTimeout = timeout;
        options.headers = kAcceptHeader + kAgentHeader;
        options.secureRedirectsOnly = true;
        options.onHeaders = [&](qint64 contentLength) { total = contentLength > 0 ? contentLength : expectedSize.value_or(0); };
        options.onData = [&](const char *bytes, qsizetype size) {
            if (cancelled && cancelled()) {
                wasCancelled = true;
                return false;
            }
            if (file.write(bytes, size) != size) {
                writeFailed = true;
                return false;
            }
            digest.addData(QByteArrayView(bytes, size));
            done += size;
            if (progress)
                progress(done, total);
            return true;
        };
        const xtream::HttpResult result = session.getOnce(url, options);
        if (wasCancelled)
            throw UpdateCancelled(QStringLiteral("Download cancelled."));
        if (writeFailed)
            throw UpdateError(QStringLiteral("Couldn't save the installer: %1").arg(file.errorString()));
        switch (result.failure) {
        case xtream::HttpResult::None:
            break;
        case xtream::HttpResult::ConnectTimeout:
        case xtream::HttpResult::ReadTimeout:
            throw UpdateError(QStringLiteral("The download timed out. Check your connection and try again."));
        case xtream::HttpResult::TlsFailed:
            throw UpdateError(QStringLiteral("The download failed (SSLError)."));
        case xtream::HttpResult::InvalidUrl:
            throw UpdateError(QStringLiteral("The download failed (InvalidURL)."));
        default:
            throw UpdateError(QStringLiteral("The download failed (ConnectionError)."));
        }
        if (result.status >= 400)
            throw UpdateError(QStringLiteral("The download failed (HTTPError)."));
        if (!isTrustedUrl(result.finalUrl, feed))
            throw UpdateError(QStringLiteral("The update download was redirected away from GitHub."));
        file.close();
        if (file.error() != QFile::NoError)
            throw UpdateError(QStringLiteral("Couldn't save the installer: %1").arg(file.errorString()));

        const qint64 want = expectedSize.value_or(total);
        if (want != 0 && done != want) {
            const QLocale commas(QLocale::English);
            throw UpdateError(QStringLiteral("The download was incomplete (%1 of %2 bytes). Please try again.").arg(commas.toString(done), commas.toString(want)));
        }
        const QString actualSha = QString::fromLatin1(digest.result().toHex());
        if (expectedSha) {
            if (actualSha != expectedSha->toLower())
                throw UpdateError(QStringLiteral("The downloaded installer failed its integrity check (SHA-256 mismatch), so it was deleted. Please try again later."));
            qCInfo(lcMain).noquote() << "Installer verified (sha256" << actualSha + QLatin1String(").");
        } else {
            qCWarning(lcMain).noquote() << "Release publishes no SHA-256 for" << (info ? info->assetName : url) << QStringLiteral("; verified size only (sha256 %1).").arg(actualSha);
        }
        if (!QFile::rename(part, final))
            throw UpdateError(QStringLiteral("Couldn't save the installer: it couldn't be renamed."));
        return final;
    } catch (...) {
        cleanUp();
        throw;
    }
}

void discardDownload(const QString &path)
{
    if (path.isEmpty())
        return;
    const QFileInfo file(path);
    QDir folder = file.dir();
    if (folder.dirName().startsWith(kTempPrefix))
        folder.removeRecursively();
    else
        QFile::remove(path);
}

void cleanupOldDownloads(double maxAgeSeconds)
{
    const QDir root(QDir::tempPath());
    const QDateTime now = QDateTime::currentDateTimeUtc();
    const QFileInfoList entries = root.entryInfoList({kTempPrefix + QLatin1Char('*')}, QDir::AllEntries | QDir::NoDotAndDotDot | QDir::Hidden | QDir::System);
    for (const QFileInfo &entry : entries) {
        if (!entry.fileName().startsWith(kTempPrefix))
            continue;
        if (static_cast<double>(entry.lastModified().msecsTo(now)) / 1000.0 > maxAgeSeconds) {
            if (entry.isDir())
                QDir(entry.absoluteFilePath()).removeRecursively();
            else
                QFile::remove(entry.absoluteFilePath());
        }
    }
}

void launchInstaller(const QString &path)
{
    const QFileInfo file(path);
    if (path.isEmpty() || !file.isFile() || !path.toLower().endsWith(QLatin1String(".exe")))
        throw UpdateError(QStringLiteral("The downloaded installer is missing."));
    // The working folder is the installer's own private one, not wherever the app was started from: DLL search-order hygiene.
    if (!QProcess::startDetached(path, installerArgs(), file.absolutePath()))
        throw UpdateError(QStringLiteral("The installer couldn't be started."));
}

}  // namespace updater
