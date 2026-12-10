// Config and JSON stores on their own: durability, corrupt files, keyed data, DPAPI. Reading and
// writing against the files the Python app wrote and read is in tests/compat/two_way.py.

#include "config.h"
#include "tests.h"

#include <QDir>
#include <QFile>
#include <QJsonDocument>
#include <QJsonObject>
#include <QTemporaryDir>
#include <QTest>

using namespace config;

namespace {

QByteArray readAll(const QString &path)
{
    QFile f(path);
    return f.open(QIODevice::ReadOnly) ? f.readAll() : QByteArray();
}

void writeAll(const QString &path, const QByteArray &data)
{
    QFile f(path);
    QVERIFY(f.open(QIODevice::WriteOnly | QIODevice::Truncate));
    f.write(data);
}

QJsonObject row(qint64 id)
{
    QJsonObject o;
    o.insert(QLatin1String("id"), id);
    o.insert(QLatin1String("name"), QStringLiteral("Channel é %1").arg(id));
    return o;
}

}  // namespace

class TestConfig : public QObject {
    Q_OBJECT
private:
    std::unique_ptr<QTemporaryDir> m_tmp;
    QString m_dataDir;

private slots:
    void init()
    {
        m_tmp = std::make_unique<QTemporaryDir>();
        QVERIFY(m_tmp->isValid());
        qputenv("APPDATA", QDir::toNativeSeparators(m_tmp->path()).toLocal8Bit());
        m_dataDir = QDir(m_tmp->path()).filePath(QStringLiteral("IPTVPlayer"));
        QVERIFY(QDir().mkpath(m_dataDir));
        resetSessionStateForTests();
    }

    void defaultsWithoutAFile()
    {
        const Config cfg = loadConfig();
        QVERIFY(cfg.writable);
        QVERIFY(cfg.player.lowLatency);
        QCOMPARE(cfg.player.volume, 100);
        QCOMPARE(cfg.player.hwdec, QStringLiteral("auto"));
        QCOMPARE(cfg.ui.accent, QStringLiteral("violet"));
    }

    void savesAndReloads()
    {
        Config cfg = loadConfig();
        cfg.player.volume = 37;
        cfg.player.mute = true;
        cfg.player.hwdec = QStringLiteral("nvdec");
        cfg.state.activeProfile = QStringLiteral("Mÿ \"list\"\t\\x");
        cfg.state.lastCategoryId = QStringLiteral("665");
        cfg.state.lastStreamId = 163571;
        cfg.ui.accent = QStringLiteral("rose");
        QVERIFY(saveConfig(cfg));
        const Config again = loadConfig();
        QCOMPARE(again.player.volume, 37);
        QVERIFY(again.player.mute);
        QCOMPARE(again.player.hwdec, QStringLiteral("nvdec"));
        QCOMPARE(again.state.activeProfile, cfg.state.activeProfile);
        QCOMPARE(again.state.lastCategoryId, QStringLiteral("665"));
        QCOMPARE(again.state.lastStreamId, 163571);
        QCOMPARE(again.ui.accent, QStringLiteral("rose"));
        // No temp file left behind.
        QVERIFY(QDir(m_dataDir).entryList({QStringLiteral("*.tmp")}, QDir::Files).isEmpty());
    }

    void keepsWhatItDoesntKnow()
    {
        writeAll(defaultConfigPath(), "schema = 1\n"
                 "future_scalar = \"keep me\"\n"
                 "[player]\n"
                 "volume = 150\n"
                 "future_player_key = 3.5\n"
                 "[player.deep]\n"
                 "x = [1, 2, {a = true}]\n"
                 "[newer_table]\n"
                 "when = 2026-11-05T10:00:00Z\n"
                 "list = [\"a\", \"b\"]\n"
                 "");
        Config cfg = loadConfig();
        QCOMPARE(cfg.player.volume, 100);  // clamped
        QVERIFY(saveConfig(cfg));
        const QByteArray text = readAll(defaultConfigPath());
        for (const char *expected : {"future_scalar = \"keep me\"", "future_player_key = 3.5", "[player.deep]", "x = [1, 2, { a = true }]",
                                     "[newer_table]", "list = [\"a\", \"b\"]", "2026-11-05T10:00:00Z"})
            QVERIFY2(text.contains(expected), expected);
        // Reads back the same, and stays stable through a second round.
        Config second = loadConfig();
        QVERIFY(saveConfig(second));
        QCOMPARE(readAll(defaultConfigPath()), text);
    }

    void oddValuesFollowPython()
    {
        writeAll(defaultConfigPath(), "\n"
                 "[player]\n"
                 "low_latency = 0\n"
                 "mute = \"yes\"\n"
                 "volume = \"42\"\n"
                 "hwdec = \"\"\n"
                 "[state]\n"
                 "last_stream_id = -5\n"
                 "active_profile = 12\n"
                 "");
        const Config cfg = loadConfig();
        QVERIFY(!cfg.player.lowLatency);
        QVERIFY(cfg.player.mute);
        QCOMPARE(cfg.player.volume, 42);
        QCOMPARE(cfg.player.hwdec, QStringLiteral("auto"));
        QCOMPARE(cfg.state.lastStreamId, 0);
        QCOMPARE(cfg.state.activeProfile, QStringLiteral("12"));
    }

    void corruptConfigIsBackedUp()
    {
        const QByteArray garbage = "this is = = not toml [[[";
        writeAll(defaultConfigPath(), garbage);
        Config cfg = loadConfig();
        QVERIFY(cfg.writable);  // a backup exists, so it may be overwritten
        const auto notices = takeCorruptNotices();
        QCOMPARE(notices.size(), 1);
        QCOMPARE(readAll(notices[0].second), garbage);
        QVERIFY(corruptNoticeText(notices).contains(QLatin1String("Your settings couldn't be read")));
        QVERIFY(takeCorruptNotices().isEmpty());
    }

    void corruptJsonIsBackedUpOnce()
    {
        writeAll(favoritesPath(), "{broken");
        QVERIFY(loadFavorites(QStringLiteral("A")).isEmpty());
        QVERIFY(loadFavorites(QStringLiteral("A")).isEmpty());
        const auto notices = takeCorruptNotices();
        QCOMPARE(notices.size(), 1);
        QVERIFY(saveFavorites(QStringLiteral("A"), {row(1)}));
        QCOMPARE(loadFavorites(QStringLiteral("A")).size(), 1);
        QCOMPARE(readAll(notices[0].second), QByteArray("{broken"));
    }

    void invalidUtf8IsCorrupt()
    {
        writeAll(recentPath(), "{\"A\": [\"\xFF\xFE\"]}");
        QVERIFY(loadRecent(QStringLiteral("A")).isEmpty());
        QCOMPARE(takeCorruptNotices().size(), 1);
    }

    void favoritesAreKeyedByProfile()
    {
        QVERIFY(saveFavorites(QStringLiteral("A"), {row(1), row(2)}));
        QVERIFY(saveFavorites(QStringLiteral("B"), {row(3)}));
        QCOMPARE(loadFavorites(QStringLiteral("A")).size(), 2);
        QCOMPARE(loadFavorites(QStringLiteral("B")).at(0).toObject().value(QLatin1String("id")).toInteger(), 3);
        QVERIFY(loadFavorites(QStringLiteral("C")).isEmpty());
        const QByteArray text = readAll(favoritesPath());
        QVERIFY2(text.contains("Channel é 1"), "UTF-8, not escaped");
        QVERIFY(text.endsWith("\n"));
    }

    void legacyFlatFavoritesAreAdopted()
    {
        writeAll(favoritesPath(), "[{\"id\": 9}, \"junk\"]");
        QCOMPARE(loadFavorites(QStringLiteral("Any")).size(), 1);
        QVERIFY(saveFavorites(QStringLiteral("Any"), {row(9)}));
        QVERIFY(QDir(m_dataDir).entryList({QStringLiteral("favorites.json.corrupt-*.bak")}, QDir::Files).size() == 1);
        QVERIFY(takeCorruptNotices().isEmpty());  // not a corruption the user needs to hear about
    }

    void recentIsCapped()
    {
        QJsonArray many;
        for (int i = 0; i < 20; ++i)
            many.append(row(i));
        QVERIFY(saveRecent(QStringLiteral("A"), many));
        QCOMPARE(loadRecent(QStringLiteral("A")).size(), kRecentLimit);
    }

    void renameMovesData()
    {
        QVERIFY(saveFavorites(QStringLiteral("Old"), {row(1)}));
        QVERIFY(saveRecent(QStringLiteral("Old"), {row(2)}));
        QVERIFY(renameProfileData(QStringLiteral("Old"), QStringLiteral("New")));
        QVERIFY(loadFavorites(QStringLiteral("Old")).isEmpty());
        QCOMPARE(loadFavorites(QStringLiteral("New")).size(), 1);
        QCOMPARE(loadRecent(QStringLiteral("New")).size(), 1);
    }

    void deleteDropsData()
    {
        QVERIFY(saveFavorites(QStringLiteral("Gone"), {row(1)}));
        QVERIFY(saveFavorites(QStringLiteral("Stay"), {row(2)}));
        QVERIFY(deleteProfileData(QStringLiteral("Gone")));
        QVERIFY(loadFavorites(QStringLiteral("Gone")).isEmpty());
        QCOMPARE(loadFavorites(QStringLiteral("Stay")).size(), 1);
    }

    void passwordsAreEncryptedAtRest()
    {
        const QList<Profile> profiles{{QStringLiteral("A"), QStringLiteral("http://h"), QStringLiteral("u"), QStringLiteral("s3cret é")}};
        QVERIFY(saveProfiles(profiles));
        const QByteArray text = readAll(profilesPath());
        QVERIFY(!text.contains("s3cret"));
        QVERIFY(text.contains("dpapi:"));
        const QList<Profile> again = loadProfiles();
        QCOMPARE(again.size(), 1);
        QCOMPARE(again[0].password, QStringLiteral("s3cret é"));
    }

    void plaintextIsUpgraded()
    {
        writeAll(profilesPath(), "[{\"name\": \"A\", \"host\": \"http://h\", \"username\": \"u\", \"password\": \"plain\"}]");
        Config cfg = loadConfig();
        const QList<Profile> profiles = bootstrapProfiles(cfg);
        QCOMPARE(profiles[0].password, QStringLiteral("plain"));
        QVERIFY(!readAll(profilesPath()).contains("plain"));
    }

    void undecryptablePasswordIsKept()
    {
        const QByteArray blob = "dpapi:" + QByteArray("not-a-real-blob-from-this-account").toBase64();
        const QByteArray text = "[{\"name\": \"A\", \"host\": \"http://h\", \"username\": \"u\", \"password\": \"" + blob + "\"}]";
        writeAll(profilesPath(), text);
        const QList<Profile> profiles = loadProfiles();
        QCOMPARE(profiles.size(), 1);
        QVERIFY(profiles[0].password.isEmpty());
        QVERIFY(saveProfiles(profiles));
        QVERIFY2(readAll(profilesPath()).contains(blob), "the original blob must survive a save");
    }

    void legacyAccountMigrates()
    {
        writeAll(defaultConfigPath(), "\n"
                 "[xtream]\n"
                 "host = \"http://legacy.example:8080/\"\n"
                 "username = \"u\"\n"
                 "password = \"p\"\n"
                 "");
        writeAll(favoritesPath(), "[{\"id\": 4}]");
        Config cfg = loadConfig();
        QVERIFY(cfg.legacyPending);
        const QList<Profile> profiles = bootstrapProfiles(cfg);
        QCOMPARE(profiles.size(), 1);
        QCOMPARE(profiles[0].name, QStringLiteral("legacy.example:8080"));
        QVERIFY(!cfg.legacyPending);
        QCOMPARE(cfg.state.activeProfile, QStringLiteral("legacy.example:8080"));
        QCOMPARE(loadFavorites(QStringLiteral("legacy.example:8080")).size(), 1);
        QVERIFY(saveConfig(cfg));
        QVERIFY2(!readAll(defaultConfigPath()).contains("[xtream]"), "credentials must leave config.toml");
    }

    void activeProfileFallsBackToTheFirst()
    {
        Config cfg;
        const QList<Profile> profiles{{QStringLiteral("A"), QStringLiteral("h"), QStringLiteral("u"), QStringLiteral("p")},
                                      {QStringLiteral("B"), QStringLiteral("h"), QStringLiteral("u"), QStringLiteral("p")}};
        QCOMPARE(getActiveProfile({}, cfg), nullptr);
        QCOMPARE(getActiveProfile(profiles, cfg)->name, QStringLiteral("A"));
        cfg.state.activeProfile = QStringLiteral("B");
        QCOMPARE(getActiveProfile(profiles, cfg)->name, QStringLiteral("B"));
    }
};

static RegisterTest<TestConfig> registerConfig;

#include "test_config.moc"
