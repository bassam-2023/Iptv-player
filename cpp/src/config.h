#pragma once
// config.toml (preferences and last-watched state) and the
// per-user JSON stores (profiles, favorites, recently watched). Same folder, same formats, same
// DPAPI prefix and entropy, so a Python install's data carries over and back.
//
// Durability rules every writer here follows:
// - Writes are atomic and durable: a unique temp file next to the target is flushed, then
//   replaces it, so a power cut leaves the old file or the new one, never a zero-length one.
// - A file that exists but can't be parsed is never silently overwritten: it is first copied to
//   <name>.corrupt-<timestamp>.bak and reported via takeCorruptNotices so the UI can say so.
// - Savers never throw into the UI; they log and return false.
// - Credentials are never logged.

#include <QJsonArray>
#include <QList>
#include <QString>

#include <memory>
#include <utility>

namespace config {

inline constexpr int kRecentLimit = 12;  // recently watched channels kept per profile
inline constexpr int kConfigSchema = 1;

struct XtreamConfig {
    QString host;
    QString username;
    QString password;
};

struct PlayerPrefs {
    bool lowLatency = true;  // close to live (small cache)
    int volume = 100;
    bool mute = false;
    QString hwdec = QStringLiteral("auto");  // never "auto-copy"
    QString streamFormat = QStringLiteral("ts");
};

struct UiPrefs {
    QString accent = QStringLiteral("violet");
};

struct Profile {
    QString name;
    QString host;
    QString username;
    QString password;

    bool isComplete() const { return !host.isEmpty() && !username.isEmpty() && !password.isEmpty(); }
};

struct AppState {
    QString lastCategoryId;
    qint64 lastStreamId = 0;
    QString activeProfile;
};

struct Extra;  // keys and tables this build doesn't know, kept for the next save

struct Config {
    Config();
    ~Config();
    Config(const Config &other);
    Config &operator=(const Config &other);

    // Legacy single-account block, only read to migrate a pre-profiles install and written back
    // only while that migration is pending.
    XtreamConfig xtream;
    PlayerPrefs player;
    AppState state;
    UiPrefs ui;
    QString path;
    int schema = kConfigSchema;
    std::unique_ptr<Extra> extra;
    bool legacyPending = false;
    // False when config.toml exists but couldn't be read and no backup could be made: saveConfig
    // then refuses to overwrite what may be the only copy.
    bool writable = true;

    bool isComplete() const { return !xtream.host.isEmpty() && !xtream.username.isEmpty() && !xtream.password.isEmpty(); }
};

// Paths. Windows: %APPDATA%\IPTVPlayer, created on first use.
QString userDataDir();
QString defaultConfigPath();
QString favoritesPath();
QString profilesPath();
QString recentPath();

// (original path, backup path) of unreadable files found since the last call, so the UI can warn
// once, and the message for them.
QList<std::pair<QString, QString>> takeCorruptNotices();
QString corruptNoticeText(const QList<std::pair<QString, QString>> &notices);

// Favorites and history are keyed by profile name, because stream ids differ between providers.
QJsonArray loadFavorites(const QString &profileName, const QString &path = {});
bool saveFavorites(const QString &profileName, const QJsonArray &items, const QString &path = {});
QJsonArray loadRecent(const QString &profileName, const QString &path = {});
bool saveRecent(const QString &profileName, const QJsonArray &items, const QString &path = {});
bool renameProfileData(const QString &oldName, const QString &newName);
bool deleteProfileData(const QString &name);

QList<Profile> loadProfiles(const QString &path = {});
bool saveProfiles(const QList<Profile> &profiles, const QString &path = {});
// The saved profiles, migrating a legacy [xtream] account and upgrading plaintext passwords.
QList<Profile> bootstrapProfiles(Config &cfg);
// The profile matching cfg's active one, else the first, else nullptr. Points into profiles.
const Profile *getActiveProfile(const QList<Profile> &profiles, const Config &cfg);

Config loadConfig(const QString &path = {});
bool saveConfig(const Config &cfg);

// For tests: forget what this session has backed up and could not decrypt.
void resetSessionStateForTests();

}  // namespace config
