// The updater and its dialog: the release parsing against tests/fixtures/updater.json (recorded from the Python app), and every way a download can go
// against a local server. All in a private temp folder: this never touches the machine's real temp, and it runs a small stand-in
// instead of a real installer.

#include "stub_server.h"
#include "tests.h"
#include "ui/update_dialog.h"
#include "updater.h"
#include "xtream/client.h"

#include <QCoreApplication>
#include <QCryptographicHash>
#include <QDesktopServices>
#include <QDir>
#include <QFile>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLabel>
#include <QMainWindow>
#include <QProgressBar>
#include <QPushButton>
#include <QTemporaryDir>
#include <QTest>
#include <QUrl>

#include <atomic>

using namespace updater;

namespace {

QJsonObject fixture(const char *name)
{
    QFile f(QStringLiteral(IPTV_TEST_FIXTURES "/") + QLatin1String(name));
    if (!f.open(QIODevice::ReadOnly))
        return {};
    return QJsonDocument::fromJson(f.readAll()).object();
}

QByteArray sha256Hex(const QByteArray &data)
{
    return QCryptographicHash::hash(data, QCryptographicHash::Sha256).toHex();
}

template <class E>
QString failureOf(const std::function<void()> &call)
{
    try {
        call();
    } catch (const E &e) {
        return e.message();
    } catch (const std::exception &e) {
        return QStringLiteral("WRONG TYPE: ") + QString::fromUtf8(e.what());
    }
    return QStringLiteral("NO ERROR");
}

QJsonValue optionalText(const std::optional<QString> &value)
{
    return value ? QJsonValue(*value) : QJsonValue();
}

// Records the URLs that would have gone to the browser.
class UrlCatcher : public QObject {
    Q_OBJECT
public slots:
    void open(const QUrl &url) { opened << url; }

public:
    QList<QUrl> opened;
};

}  // namespace

class TestUpdater : public QObject {
    Q_OBJECT
private:
    StubServer m_server;
    Feed m_feed;
    QTemporaryDir m_temp;
    QByteArray m_oldTmp;
    QByteArray m_oldTemp;
    QByteArray m_payload;
    UrlCatcher m_urls;

    int downloadFolders() const
    {
        return static_cast<int>(QDir(QDir::tempPath()).entryList({QStringLiteral("IPTVPlayer-update-*")}, QDir::Dirs | QDir::NoDotAndDotDot).size());
    }

    UpdateInfo infoFor(const QString &url) const
    {
        UpdateInfo info;
        info.version = QStringLiteral("9.9.9");
        info.notes = QStringLiteral("**Better** things");
        info.downloadUrl = url;
        info.pageUrl = QStringLiteral("https://github.com/example/releases/9.9.9");
        info.assetName = QStringLiteral("IPTVPlayer-Setup-9.9.9.exe");
        info.size = m_payload.size();
        info.sha256 = QString::fromLatin1(sha256Hex(m_payload));
        return info;
    }

    QString installerRecord() const { return QDir(m_temp.path()).filePath(QStringLiteral("installer_ran.txt")); }

private slots:
    void initTestCase()
    {
        QVERIFY(m_temp.isValid());
        m_oldTmp = qgetenv("TMP");
        m_oldTemp = qgetenv("TEMP");
        // Under the temporary folder itself: that folder's own name doesn't start with the prefix under test.
        const QString inner = QDir(m_temp.path()).filePath(QStringLiteral("tmp"));
        QVERIFY(QDir().mkpath(inner));
        const QByteArray native = QDir::toNativeSeparators(inner).toLocal8Bit();
        qputenv("TMP", native);
        qputenv("TEMP", native);
        QCOMPARE(QDir::cleanPath(QDir::tempPath()), QDir::cleanPath(inner));
        qputenv("IPTV_FAKE_INSTALLER_OUT", QDir::toNativeSeparators(installerRecord()).toLocal8Bit());

        m_feed.apiLatest = m_server.base() + QStringLiteral("/latest");
        m_feed.releasesPage = m_server.base() + QStringLiteral("/releases");
        m_feed.allowLocalHttp = true;

        // What's downloaded and started in these tests: a program that only notes how it was started.
        QFile program(QStringLiteral(IPTV_FAKE_INSTALLER));
        QVERIFY(program.open(QIODevice::ReadOnly));
        m_payload = program.readAll();
        QVERIFY(m_payload.size() > 1000);

        QDesktopServices::setUrlHandler(QStringLiteral("https"), &m_urls, "open");
        QDesktopServices::setUrlHandler(QStringLiteral("http"), &m_urls, "open");
    }

    void cleanupTestCase()
    {
        QDesktopServices::unsetUrlHandler(QStringLiteral("https"));
        QDesktopServices::unsetUrlHandler(QStringLiteral("http"));
        qputenv("TMP", m_oldTmp);
        qputenv("TEMP", m_oldTemp);
        qunsetenv("IPTV_FAKE_INSTALLER_OUT");
    }

    void init()
    {
        QFile::remove(installerRecord());
        QDir temp(QDir::tempPath());
        const QStringList left = temp.entryList({QStringLiteral("IPTVPlayer-update-*")}, QDir::Dirs | QDir::NoDotAndDotDot);
        for (const QString &name : left)
            QDir(temp.filePath(name)).removeRecursively();
    }

    // ------------------------------------------------------------------ against Python
    void versionsMatchPython()
    {
        const QJsonArray rows = fixture("updater.json")[QLatin1String("is_newer")].toArray();
        QVERIFY(rows.size() >= 20);
        for (const QJsonValue &value : rows) {
            const QJsonArray row = value.toArray();
            QVERIFY2(isNewer(row[0].toString(), row[1].toString()) == row[2].toBool(), qPrintable(row[0].toString() + QLatin1String(" / ") + row[1].toString()));
        }
    }

    void trustedHostsMatchPython()
    {
        const QJsonArray rows = fixture("updater.json")[QLatin1String("trusted")].toArray();
        QVERIFY(rows.size() >= 20);
        for (const QJsonValue &value : rows) {
            const QJsonObject row = value.toObject();
            const QString url = row[QLatin1String("url")].toString();
            if (row[QLatin1String("stricter")].toBool())
                QVERIFY2(!isTrustedUrl(url), qPrintable(url));  // Python's urlsplit reads a host out of this; the fetch couldn't
            else
                QVERIFY2(isTrustedUrl(url) == row[QLatin1String("python")].toBool(), qPrintable(url));
        }
        // And a test feed's one extra: nothing else.
        QVERIFY(!isTrustedUrl(QStringLiteral("http://127.0.0.1:1/x")));
        QVERIFY(isTrustedUrl(QStringLiteral("http://127.0.0.1:1/x"), m_feed));
        QVERIFY(!isTrustedUrl(QStringLiteral("http://localhost:1/x"), m_feed));
        QVERIFY(!isTrustedUrl(QStringLiteral("http://github.com/x"), m_feed));
    }

    void assetRulesMatchPython()
    {
        const QJsonObject data = fixture("updater.json");
        const QJsonArray picks = data[QLatin1String("pick")].toArray();
        QVERIFY(picks.size() >= 5);
        for (const QJsonValue &value : picks) {
            const QJsonObject row = value.toObject();
            const std::optional<QJsonObject> found = pickInstaller(row[QLatin1String("assets")].toArray());
            const QString name = found ? (*found)[QLatin1String("name")].toString() : QString();
            QCOMPARE(name, row[QLatin1String("picked")].toString());
        }
        const QJsonArray digests = data[QLatin1String("digest_asset")].toArray();
        QVERIFY(digests.size() >= 6);
        for (const QJsonValue &value : digests) {
            const QJsonObject row = value.toObject();
            QCOMPARE(optionalText(digestFromAsset(row[QLatin1String("asset")].toObject())), row[QLatin1String("digest")]);
        }
        const QJsonArray texts = data[QLatin1String("digest_text")].toArray();
        QVERIFY(texts.size() >= 8);
        for (const QJsonValue &value : texts) {
            const QJsonObject row = value.toObject();
            QCOMPARE(optionalText(digestFromText(row[QLatin1String("text")].toString(), row[QLatin1String("name")].toString())), row[QLatin1String("digest")]);
        }
        const QJsonArray names = data[QLatin1String("safe_filename")].toArray();
        QVERIFY(names.size() >= 8);
        for (const QJsonValue &value : names) {
            const QJsonArray row = value.toArray();
            QCOMPARE(safeFilename(row[0].toString()), row[1].toString());
        }
    }

    void releasesMatchPython()
    {
        const QJsonArray rows = fixture("updater.json")[QLatin1String("releases")].toArray();
        QVERIFY(rows.size() >= 20);
        for (const QJsonValue &value : rows) {
            const QJsonObject row = value.toObject();
            const std::optional<UpdateInfo> info = parseRelease(row[QLatin1String("release")].toObject(), QStringLiteral("3.0.0"));
            const QJsonObject want = row[QLatin1String("info")].toObject();
            const QByteArray label = row[QLatin1String("label")].toString().toUtf8();
            QVERIFY2(info.has_value() == !want.isEmpty(), label.constData());
            if (!info)
                continue;
            QVERIFY2(info->version == want[QLatin1String("version")].toString(), label.constData());
            QVERIFY2(info->notes == want[QLatin1String("notes")].toString(), label.constData());
            QVERIFY2(optionalText(info->downloadUrl) == want[QLatin1String("download_url")], label.constData());
            QVERIFY2(info->pageUrl == want[QLatin1String("page_url")].toString(), label.constData());
            QVERIFY2(info->assetName == want[QLatin1String("asset_name")].toString(), label.constData());
            QVERIFY2((info->size ? QJsonValue(*info->size) : QJsonValue()) == want[QLatin1String("size")], label.constData());
            QVERIFY2(optionalText(info->sha256) == want[QLatin1String("sha256")], label.constData());
            QVERIFY2(optionalText(info->checksumUrl) == want[QLatin1String("checksum_url")], label.constData());
        }
    }

    // ------------------------------------------------------------------ the check
    void checkOverHttp()
    {
        const auto release = [](const char *tag) {
            return QJsonDocument(QJsonObject{{QLatin1String("tag_name"), QString::fromLatin1(tag)}, {QLatin1String("assets"), QJsonArray()}}).toJson();
        };
        Answer newer;
        newer.body = release("v99.0.0");
        m_server.setHandler([&](const QByteArray &) { return newer; });
        const std::optional<UpdateInfo> found = checkForUpdate(5.0, m_feed);
        QVERIFY(found.has_value());
        QCOMPARE(found->version, QStringLiteral("99.0.0"));
        QVERIFY(!found->downloadUrl);
        QCOMPARE(found->pageUrl, m_feed.releasesPage);
        QVERIFY(m_server.lastHeaders().contains("User-Agent: IPTVPlayer-Updater"));
        QVERIFY(m_server.lastHeaders().contains("Accept: application/vnd.github+json"));
        QCOMPARE(m_server.lastHeaders().count("User-Agent:"), qsizetype(1));

        Answer same;
        same.body = release(IPTV_VERSION);
        m_server.setHandler([&](const QByteArray &) { return same; });
        QVERIFY(!checkForUpdate(5.0, m_feed));

        Answer missing;
        missing.status = 404;
        m_server.setHandler([&](const QByteArray &) { return missing; });
        QVERIFY(!checkForUpdate(5.0, m_feed));  // no releases yet isn't a failure

        Answer busy;
        busy.status = 403;
        m_server.setHandler([&](const QByteArray &) { return busy; });
        QCOMPARE(failureOf<UpdateCheckError>([&] { checkForUpdate(5.0, m_feed); }), QStringLiteral("The update server answered with an error (HTTP 403)."));

        Answer junk;
        junk.body = "<html>";
        m_server.setHandler([&](const QByteArray &) { return junk; });
        QCOMPARE(failureOf<UpdateCheckError>([&] { checkForUpdate(5.0, m_feed); }), QStringLiteral("The update server's answer wasn't understood."));

        Answer list;
        list.body = "[1, 2]";
        m_server.setHandler([&](const QByteArray &) { return list; });
        QCOMPARE(failureOf<UpdateCheckError>([&] { checkForUpdate(5.0, m_feed); }), QStringLiteral("The update server's answer wasn't understood."));

        Feed nowhere = m_feed;
        nowhere.apiLatest = QStringLiteral("http://127.0.0.1:1/latest");
        QCOMPARE(failureOf<UpdateCheckError>([&] { checkForUpdate(5.0, nowhere); }), QStringLiteral("Couldn't reach the update server."));
    }

    // ------------------------------------------------------------------ the download
    void downloadsAndVerifies()
    {
        Answer asset;
        asset.body = m_payload;
        m_server.setHandler([&](const QByteArray &) { return asset; });
        const QString url = m_server.base() + QStringLiteral("/asset.exe");
        qint64 lastDone = 0;
        qint64 lastTotal = 0;
        const QString path = downloadInstaller(url, [&](qint64 done, qint64 total) { lastDone = done; lastTotal = total; }, 10.0, infoFor(url), {}, m_feed);
        QCOMPARE(QFileInfo(path).fileName(), QStringLiteral("IPTVPlayer-Setup-9.9.9.exe"));
        QVERIFY(QFileInfo(path).dir().dirName().startsWith(QLatin1String("IPTVPlayer-update-")));
        QCOMPARE(QDir::cleanPath(QFileInfo(path).dir().absolutePath()).section(QLatin1Char('/'), 0, -2), QDir::cleanPath(QDir::tempPath()));
        QFile file(path);
        QVERIFY(file.open(QIODevice::ReadOnly));
        QCOMPARE(file.readAll(), m_payload);
        file.close();
        QVERIFY(!QFile::exists(path + QLatin1String(".part")));
        QCOMPARE(lastDone, qint64(m_payload.size()));
        QCOMPARE(lastTotal, qint64(m_payload.size()));
        discardDownload(path);
        QCOMPARE(downloadFolders(), 0);
    }

    void refusesAnUntrustedLink()
    {
        m_server.setHandler([](const QByteArray &) { return Answer{}; });
        QCOMPARE(failureOf<UpdateError>([&] { downloadInstaller(QStringLiteral("https://evil.example/IPTVPlayer-Setup.exe")); }),
                 QStringLiteral("The update download link isn't from GitHub — not downloading it."));
        QCOMPARE(failureOf<UpdateError>([&] { downloadInstaller(m_server.base() + QStringLiteral("/x.exe")); }),  // the real feed: no local http
                 QStringLiteral("The update download link isn't from GitHub — not downloading it."));
        QCOMPARE(m_server.requests(), 0);
        QCOMPARE(downloadFolders(), 0);
    }

    void aBadFileIsDeleted_data()
    {
        QTest::addColumn<int>("kind");
        QTest::addColumn<QString>("message");
        QTest::newRow("wrong digest") << 0 << QStringLiteral("The downloaded installer failed its integrity check (SHA-256 mismatch), so it was deleted. Please try again later.");
        QTest::newRow("wrong size") << 1 << QStringLiteral("The download was incomplete (1,000 of 2,000 bytes). Please try again.");
        QTest::newRow("server error") << 2 << QStringLiteral("The download failed (HTTPError).");
        QTest::newRow("redirected away") << 3 << QStringLiteral("The update download was redirected away from GitHub.");
        QTest::newRow("no answer") << 4 << QStringLiteral("The download timed out. Check your connection and try again.");
    }

    void aBadFileIsDeleted()
    {
        QFETCH(int, kind);
        QFETCH(QString, message);
        const QString url = m_server.base() + QStringLiteral("/asset.exe");
        UpdateInfo info = infoFor(url);
        Answer answer;
        answer.body = QByteArray(1000, 'x');
        double timeout = 10.0;
        switch (kind) {
        case 0:
            info.size.reset();
            break;
        case 1:
            info.size = 2000;
            info.sha256.reset();
            break;
        case 2:
            answer.status = 500;
            break;
        case 3:
            // Still answers from this server, under a host name the test feed doesn't trust.
            answer.status = 302;
            answer.extraHeaders = "Location: http://localhost:" + QByteArray::number(m_server.port()) + "/elsewhere.exe\r\n";
            break;
        default:
            answer.neverAnswer = true;
            timeout = 0.5;
            break;
        }
        Answer landed;
        landed.body = QByteArray(1000, 'x');
        m_server.setHandler([&](const QByteArray &target) { return target.startsWith("/elsewhere") ? landed : answer; });
        QCOMPARE(failureOf<UpdateError>([&] { downloadInstaller(url, {}, timeout, info, {}, m_feed); }), message);
        QCOMPARE(downloadFolders(), 0);
    }

    void aDroppedConnectionIsAFailure()
    {
        Answer answer;
        answer.body = QByteArray(1000, 'x');
        answer.claimLength = 5000;  // then the server hangs up
        m_server.setHandler([&](const QByteArray &) { return answer; });
        const QString url = m_server.base() + QStringLiteral("/asset.exe");
        UpdateInfo info = infoFor(url);
        info.size.reset();
        info.sha256.reset();
        const QString failure = failureOf<UpdateError>([&] { downloadInstaller(url, {}, 5.0, info, {}, m_feed); });
        QVERIFY2(failure.contains(QLatin1String("incomplete")) || failure.contains(QLatin1String("download failed")), qPrintable(failure));
        QCOMPARE(downloadFolders(), 0);
    }

    void cancelStopsAtTheNextChunk()
    {
        Answer asset;
        asset.body = QByteArray(4 * 1024 * 1024, 'x');
        m_server.setHandler([&](const QByteArray &) { return asset; });
        const QString url = m_server.base() + QStringLiteral("/asset.exe");
        UpdateInfo info = infoFor(url);
        info.size = asset.body.size();
        info.sha256.reset();
        std::atomic_bool stop = false;
        qint64 reached = 0;
        QCOMPARE(failureOf<UpdateCancelled>([&] {
                     downloadInstaller(url, [&](qint64 done, qint64) { reached = done; stop = true; }, 10.0, info, [&] { return stop.load(); }, m_feed);
                 }),
                 QStringLiteral("Download cancelled."));
        QVERIFY(reached > 0 && reached < asset.body.size());
        QCOMPARE(downloadFolders(), 0);
    }

    void digestFromASumsFile()
    {
        const QString url = m_server.base() + QStringLiteral("/asset.exe");
        Answer asset;
        asset.body = m_payload;
        Answer sums;
        sums.body = sha256Hex(m_payload) + "  IPTVPlayer-Setup-9.9.9.exe\n" + QByteArray(64, 'a') + "  other.exe\n";
        m_server.setHandler([&](const QByteArray &target) { return target.startsWith("/sums") ? sums : asset; });
        UpdateInfo info = infoFor(url);
        info.sha256.reset();
        info.checksumUrl = m_server.base() + QStringLiteral("/sums");
        const QString path = downloadInstaller(url, {}, 10.0, info, {}, m_feed);
        QVERIFY(QFile::exists(path));
        discardDownload(path);

        sums.body = QByteArray(64, 'b') + "  IPTVPlayer-Setup-9.9.9.exe\n";
        QVERIFY(failureOf<UpdateError>([&] { downloadInstaller(url, {}, 10.0, info, {}, m_feed); }).contains(QLatin1String("SHA-256 mismatch")));

        // The file can't be fetched: Python goes on with the size alone, and says so in the log.
        sums.status = 404;
        const QString sizeOnly = downloadInstaller(url, {}, 10.0, info, {}, m_feed);
        QVERIFY(QFile::exists(sizeOnly));
        discardDownload(sizeOnly);
        QCOMPARE(downloadFolders(), 0);
    }

    void discardOnlyTakesItsOwnFolder()
    {
        const QDir temp(QDir::tempPath());
        const QString other = temp.filePath(QStringLiteral("not-ours"));
        QVERIFY(QDir().mkpath(other));
        const QString keep = QDir(other).filePath(QStringLiteral("keep.txt"));
        const QString file = QDir(other).filePath(QStringLiteral("a.exe"));
        for (const QString &path : {keep, file}) {
            QFile f(path);
            QVERIFY(f.open(QIODevice::WriteOnly));
        }
        discardDownload(file);
        QVERIFY(!QFile::exists(file));
        QVERIFY(QFile::exists(keep));  // just the file: the folder isn't one of ours
        discardDownload({});
        QVERIFY(QDir(other).removeRecursively());
    }

    void cleanupTakesOnlyOldDownloads()
    {
        const QDir temp(QDir::tempPath());
        const QString old = temp.filePath(QStringLiteral("IPTVPlayer-update-old"));
        const QString fresh = temp.filePath(QStringLiteral("IPTVPlayer-update-fresh"));
        const QString other = temp.filePath(QStringLiteral("IPTVPlayer-other-old"));
        for (const QString &folder : {old, fresh, other}) {
            QVERIFY(QDir().mkpath(folder));
            QFile f(QDir(folder).filePath(QStringLiteral("a")));
            QVERIFY(f.open(QIODevice::WriteOnly));
        }
        const QDateTime longAgo = QDateTime::currentDateTime().addDays(-3);
        for (const QString &folder : {old, other}) {
            QFile handle(folder);
            QVERIFY(handle.open(QIODevice::ReadOnly) || true);
            handle.close();
        }
        // A folder's time can be set through its handle only, so age the folder with the Windows call Qt uses.
        QVERIFY(setFolderTime(old, longAgo));
        QVERIFY(setFolderTime(other, longAgo));
        cleanupOldDownloads();
        QVERIFY(!QFile::exists(old));
        QVERIFY(QFile::exists(fresh));
        QVERIFY(QFile::exists(other));
        QVERIFY(QDir(fresh).removeRecursively());
        QVERIFY(QDir(other).removeRecursively());
    }

    // ------------------------------------------------------------------ the launch
    void launchNeedsARealExe()
    {
        QCOMPARE(failureOf<UpdateError>([] { launchInstaller({}); }), QStringLiteral("The downloaded installer is missing."));
        QCOMPARE(failureOf<UpdateError>([] { launchInstaller(QStringLiteral("C:/nowhere/at/all.exe")); }), QStringLiteral("The downloaded installer is missing."));
        const QString text = QDir(QDir::tempPath()).filePath(QStringLiteral("a.txt"));
        {
            QFile f(text);
            QVERIFY(f.open(QIODevice::WriteOnly));
        }
        QCOMPARE(failureOf<UpdateError>([&] { launchInstaller(text); }), QStringLiteral("The downloaded installer is missing."));
        QFile::remove(text);
    }

    void launchStartsItDetachedInItsOwnFolder()
    {
        Answer asset;
        asset.body = m_payload;
        m_server.setHandler([&](const QByteArray &) { return asset; });
        const QString url = m_server.base() + QStringLiteral("/asset.exe");
        const QString path = downloadInstaller(url, {}, 10.0, infoFor(url), {}, m_feed);
        launchInstaller(path);
        QTRY_VERIFY_WITH_TIMEOUT(QFile::exists(installerRecord()), 5000);
        const auto recorded = [this] {
            QFile record(installerRecord());
            return record.open(QIODevice::ReadOnly) ? QString::fromUtf8(record.readAll()) : QString();
        };
        QTRY_VERIFY_WITH_TIMEOUT(!recorded().isEmpty(), 2000);
        const QString text = recorded();
        QVERIFY2(text.contains(QLatin1String("/SILENT /CLOSEAPPLICATIONS")), qPrintable(text));
        QVERIFY2(text.contains(QDir::toNativeSeparators(QFileInfo(path).dir().absolutePath()), Qt::CaseInsensitive), qPrintable(text));
        // It has ended: the file is free again. (The macro evaluates its condition once more on success.)
        QTRY_VERIFY_WITH_TIMEOUT(QFile::remove(path) || !QFile::exists(path), 5000);
        discardDownload(path);
    }

    // ------------------------------------------------------------------ the dialog
    void dialogShowsTheRelease()
    {
        UpdateInfo info = infoFor(m_server.base() + QStringLiteral("/asset.exe"));
        UpdateDialog dialog(info, nullptr, m_feed);
        QCOMPARE(dialog.findChild<QLabel *>(QStringLiteral("UpdateTitle"))->text(), QStringLiteral("IPTV Player 9.9.9 is available"));
        QVERIFY(dialog.findChild<QLabel *>(QStringLiteral("UpdateSub"))->text().startsWith(QStringLiteral("You have " IPTV_VERSION ".")));
        QVERIFY(dialog.btnUpdate->isDefault());
        QVERIFY(!dialog.btnLater->autoDefault());
        QVERIFY(!dialog.btnGithub->autoDefault());
        dialog.show();
        QVERIFY(!dialog.progress->isVisible());
        QVERIFY(!dialog.status->isVisible());
    }

    void dialogDownloadsLaunchesAndClosesTheApp()
    {
        Answer asset;
        asset.body = m_payload;
        m_server.setHandler([&](const QByteArray &) { return asset; });
        QMainWindow app;
        app.show();
        auto *dialog = new UpdateDialog(infoFor(m_server.base() + QStringLiteral("/asset.exe")), &app, m_feed);
        dialog->show();
        dialog->btnUpdate->click();
        QVERIFY(!dialog->btnUpdate->isEnabled());
        QCOMPARE(dialog->btnLater->text(), QStringLiteral("Cancel download"));
        QTRY_VERIFY_WITH_TIMEOUT(!app.isVisible(), 10000);
        QCOMPARE(dialog->result(), int(QDialog::Accepted));
        QTRY_VERIFY_WITH_TIMEOUT(QFile::exists(installerRecord()), 5000);
    }

    void dialogCancelStopsTheDownloadAndLaunchesNothing()
    {
        Answer asset;
        asset.body = m_payload;
        asset.delayMs = 400;
        m_server.setHandler([&](const QByteArray &) { return asset; });
        UpdateDialog dialog(infoFor(m_server.base() + QStringLiteral("/asset.exe")), nullptr, m_feed);
        dialog.show();
        dialog.btnUpdate->click();
        QTest::qWait(50);
        dialog.btnLater->click();  // "Cancel download"
        QCOMPARE(dialog.result(), int(QDialog::Rejected));
        QVERIFY(!dialog.isVisible());
        QTRY_COMPARE_WITH_TIMEOUT(downloadFolders(), 0, 5000);
        QTest::qWait(600);
        QVERIFY(!QFile::exists(installerRecord()));
    }

    void dialogEscCancelsToo()
    {
        Answer asset;
        asset.body = m_payload;
        asset.delayMs = 300;
        m_server.setHandler([&](const QByteArray &) { return asset; });
        UpdateDialog dialog(infoFor(m_server.base() + QStringLiteral("/asset.exe")), nullptr, m_feed);
        dialog.show();
        dialog.btnUpdate->click();
        QTest::qWait(30);
        dialog.reject();
        QTRY_COMPARE_WITH_TIMEOUT(downloadFolders(), 0, 5000);
        QTest::qWait(500);
        QVERIFY(!QFile::exists(installerRecord()));
    }

    void dialogReportsAFailureAndOffersARetry()
    {
        Answer bad;
        bad.body = QByteArray(m_payload.size(), 'x');  // the right size, the wrong bytes
        m_server.setHandler([&](const QByteArray &) { return bad; });
        UpdateDialog dialog(infoFor(m_server.base() + QStringLiteral("/asset.exe")), nullptr, m_feed);
        dialog.show();
        dialog.btnUpdate->click();
        QTRY_VERIFY_WITH_TIMEOUT(dialog.btnUpdate->isEnabled(), 10000);
        QVERIFY(dialog.status->text().startsWith(QLatin1String("Update failed: The downloaded installer failed its integrity check")));
        QCOMPARE(dialog.status->property("tone").toString(), QStringLiteral("error"));
        QCOMPARE(dialog.btnUpdate->text(), QStringLiteral("Try again"));
        QCOMPARE(dialog.btnLater->text(), QStringLiteral("Later"));
        QVERIFY(!dialog.progress->isVisible());
        QVERIFY(!QFile::exists(installerRecord()));
        QCOMPARE(downloadFolders(), 0);

        Answer good;
        good.body = m_payload;
        m_server.setHandler([&](const QByteArray &) { return good; });
        dialog.btnUpdate->click();
        QTRY_VERIFY_WITH_TIMEOUT(!dialog.isVisible(), 10000);
        QCOMPARE(dialog.result(), int(QDialog::Accepted));
        QTRY_VERIFY_WITH_TIMEOUT(QFile::exists(installerRecord()), 5000);
    }

    void dialogProgressText()
    {
        Answer asset;
        asset.body = m_payload;
        asset.delayMs = 300;
        m_server.setHandler([&](const QByteArray &) { return asset; });
        UpdateDialog dialog(infoFor(m_server.base() + QStringLiteral("/asset.exe")), nullptr, m_feed);
        dialog.show();
        dialog.btnUpdate->click();
        QCOMPARE(dialog.status->text(), QStringLiteral("Starting download…"));
        QCOMPARE(dialog.progress->maximum(), 0);
        emit dialog.downloadProgress(1048576, 4 * 1048576);
        QTRY_COMPARE(dialog.status->text(), QStringLiteral("Downloading…  25%   (1.0 of 4.0 MB)"));
        QCOMPARE(dialog.progress->maximum(), 4 * 1048576);
        emit dialog.downloadProgress(3 * 1048576 / 2, 0);
        QTRY_COMPARE(dialog.status->text(), QStringLiteral("Downloading…  1.5 MB"));
        QCOMPARE(dialog.progress->maximum(), 0);
        dialog.reject();
        QTRY_COMPARE_WITH_TIMEOUT(downloadFolders(), 0, 5000);
    }

    void dialogWithoutAnInstallerOpensThePage()
    {
        m_urls.opened.clear();
        UpdateInfo info = infoFor(QStringLiteral("unused"));
        info.downloadUrl.reset();
        UpdateDialog dialog(info, nullptr, m_feed);
        dialog.show();
        dialog.btnGithub->click();
        QCOMPARE(m_urls.opened, QList<QUrl>{QUrl(info.pageUrl)});
        QVERIFY(dialog.isVisible());
        dialog.btnUpdate->click();
        QCOMPARE(m_urls.opened.size(), 2);
        QCOMPARE(dialog.result(), int(QDialog::Rejected));
        QVERIFY(!dialog.isVisible());
    }

private:
    static bool setFolderTime(const QString &folder, const QDateTime &when);
};

static RegisterTest<TestUpdater> registerUpdater;

#include <windows.h>

bool TestUpdater::setFolderTime(const QString &folder, const QDateTime &when)
{
    const QString native = QDir::toNativeSeparators(folder);
    HANDLE handle = CreateFileW(reinterpret_cast<const wchar_t *>(native.utf16()), FILE_WRITE_ATTRIBUTES, FILE_SHARE_READ | FILE_SHARE_WRITE, nullptr, OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS, nullptr);
    if (handle == INVALID_HANDLE_VALUE)
        return false;
    const qint64 intervals = (when.toMSecsSinceEpoch() + 11644473600000LL) * 10000LL;
    FILETIME time;
    time.dwLowDateTime = static_cast<DWORD>(intervals & 0xFFFFFFFF);
    time.dwHighDateTime = static_cast<DWORD>(intervals >> 32);
    const bool ok = SetFileTime(handle, nullptr, nullptr, &time) != 0;
    CloseHandle(handle);
    return ok;
}

#include "test_updater.moc"
