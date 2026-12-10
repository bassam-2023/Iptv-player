#include "config.h"

#include "jsonutil.h"
#include "logging.h"

#include <QCoreApplication>
#include <QDateTime>
#include <QDir>
#include <QFile>
#include <QFileInfo>
#include <QHash>
#include <QJsonObject>
#include <QMutex>
#include <QRandomGenerator>
#include <QRegularExpression>
#include <QSet>
#include <QThread>

#include <windows.h>

#include <dpapi.h>
#include <wincrypt.h>

// Exceptions on, for toml::parse's errors, which stop at the end of loadConfig.
#pragma warning(push, 0)
#include "toml.hpp"
#pragma warning(pop)

#include <charconv>
#include <cmath>
#include <optional>
#include <sstream>

namespace config {

struct Extra {
    toml::table table;
};

Config::Config() : extra(std::make_unique<Extra>()) {}
Config::~Config() = default;
Config::Config(const Config &other)
    : xtream(other.xtream),
      player(other.player),
      state(other.state),
      ui(other.ui),
      path(other.path),
      schema(other.schema),
      extra(std::make_unique<Extra>(*other.extra)),
      legacyPending(other.legacyPending),
      writable(other.writable)
{
}
Config &Config::operator=(const Config &other)
{
    if (this != &other) {
        xtream = other.xtream;
        player = other.player;
        state = other.state;
        ui = other.ui;
        path = other.path;
        schema = other.schema;
        extra = std::make_unique<Extra>(*other.extra);
        legacyPending = other.legacyPending;
        writable = other.writable;
    }
    return *this;
}

namespace {

const auto kDataDirName = QStringLiteral("IPTVPlayer");
const auto kDpapiPrefix = QStringLiteral("dpapi:");
// Extra entropy ties the blobs to this app: another program running as the same user can't call
// CryptUnprotectData on them without also knowing this.
const char kDpapiEntropy[] = "IPTVPlayer/profiles/v1";

QMutex g_lock;  // the session tables below; workers save history while the GUI thread loads

// Unreadable files found this session. path -> (signature, backup path or empty if the copy failed).
struct BackupEntry {
    QPair<qint64, qint64> signature;
    QString backup;
};
QHash<QString, BackupEntry> g_backups;
QList<std::pair<QString, QString>> g_notices;
// Blobs that couldn't be decrypted here (the data dir came from another Windows account), so a
// re-save writes the original blob back instead of an empty password.
QHash<QString, QString> g_undecryptable;

QString undecryptableKey(const QString &name, const QString &host, const QString &username)
{
    return name + QChar(0) + host + QChar(0) + username;
}

const wchar_t *wide(const QString &s)
{
    return reinterpret_cast<const wchar_t *>(s.utf16());
}

QString hostLabel(const QString &host)
{
    QString out = host.section(QLatin1String("://"), -1);
    while (out.startsWith(QLatin1Char('/')))
        out.remove(0, 1);
    while (out.endsWith(QLatin1Char('/')))
        out.chop(1);
    return out.isEmpty() ? QStringLiteral("Profile") : out;
}

// ------------------------------------------------------------------ durable I/O --- //

bool atomicWrite(const QString &path, const QByteArray &text)
{
    const QFileInfo info(path);
    const QString directory = QDir::toNativeSeparators(info.absolutePath());
    const QString target = QDir::toNativeSeparators(info.absoluteFilePath());
    QString tmp;
    HANDLE file = INVALID_HANDLE_VALUE;
    for (int attempt = 0; attempt < 100 && file == INVALID_HANDLE_VALUE; ++attempt) {
        QString suffix;
        for (int i = 0; i < 8; ++i)
            suffix += QLatin1Char("abcdefghijklmnopqrstuvwxyz0123456789_"[QRandomGenerator::global()->bounded(37)]);
        tmp = directory + QLatin1Char('\\') + info.fileName() + QLatin1Char('.') + suffix + QLatin1String(".tmp");
        file = CreateFileW(wide(tmp), GENERIC_WRITE, 0, nullptr, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, nullptr);
        if (file == INVALID_HANDLE_VALUE && GetLastError() != ERROR_FILE_EXISTS)
            break;
    }
    if (file == INVALID_HANDLE_VALUE) {
        qCCritical(lcConfig).noquote() << QStringLiteral("Failed to write %1: error %2").arg(path, QString::number(GetLastError()));
        return false;
    }
    DWORD written = 0;
    const bool wrote = WriteFile(file, text.constData(), static_cast<DWORD>(text.size()), &written, nullptr)
        && written == static_cast<DWORD>(text.size()) && FlushFileBuffers(file);
    CloseHandle(file);
    if (!wrote) {
        qCCritical(lcConfig).noquote() << QStringLiteral("Failed to write %1").arg(path);
        DeleteFileW(wide(tmp));
        return false;
    }
    // Retried briefly because an antivirus or backup agent can hold the target for a moment.
    for (int attempt = 0; attempt < 3; ++attempt) {
        if (MoveFileExW(wide(tmp), wide(target), MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH))
            return true;
        const DWORD error = GetLastError();
        if ((error != ERROR_ACCESS_DENIED && error != ERROR_SHARING_VIOLATION) || attempt == 2) {
            qCCritical(lcConfig).noquote() << QStringLiteral("Failed to write %1: error %2").arg(path, QString::number(error));
            break;
        }
        QThread::msleep(50 * static_cast<unsigned long>(attempt + 1));
    }
    DeleteFileW(wide(tmp));
    return false;
}

bool writeJson(const QString &path, const QJsonValue &data)
{
    return atomicWrite(path, jsonutil::dumps(data));
}

QPair<qint64, qint64> fileSignature(const QString &path)
{
    const QFileInfo info(path);
    if (!info.exists())
        return {-1, -1};
    return {info.size(), info.lastModified().toMSecsSinceEpoch()};
}

// Copy an existing-but-unusable file aside before anything overwrites it. True when a backup
// exists, false when the copy failed: callers must then not overwrite it, since it may be the only
// copy of the user's data.
bool backupUnreadable(const QString &path, const QString &reason, bool notify = true)
{
    const QString key = QFileInfo(path).absoluteFilePath();
    const QPair<qint64, qint64> signature = fileSignature(path);
    QMutexLocker guard(&g_lock);
    const auto done = g_backups.constFind(key);
    if (done != g_backups.constEnd() && done->signature == signature)
        return !done->backup.isEmpty();
    const QString stamp = QDateTime::currentDateTime().toString(QStringLiteral("yyyyMMdd-HHmmss"));
    QString backup = QStringLiteral("%1.corrupt-%2.bak").arg(path, stamp);
    for (int n = 2; QFile::exists(backup); ++n)
        backup = QStringLiteral("%1.corrupt-%2-%3.bak").arg(path, stamp, QString::number(n));
    if (!QFile::copy(path, backup)) {
        qCCritical(lcConfig).noquote() << QStringLiteral("Could not read %1 (%2) and could not back it up").arg(path, reason);
        g_backups.insert(key, {signature, {}});
        return false;
    }
    qCCritical(lcConfig).noquote() << QStringLiteral("Could not read %1 (%2); kept a copy at %3").arg(path, reason, backup);
    g_backups.insert(key, {signature, backup});
    if (notify)
        g_notices.append({path, backup});
    return true;
}

struct ReadJson {
    enum State { Missing, Unreadable, Ok } state = Missing;
    bool safe = false;  // Unreadable: a backup exists, so the original may be overwritten
    QJsonValue value;
};

ReadJson readJson(const QString &path, bool notify = true)
{
    ReadJson out;
    QFile file(path);
    if (!file.exists())
        return out;
    if (!file.open(QIODevice::ReadOnly)) {
        // A lock or permission error isn't corruption: nothing to back up, but the file may be
        // fine, so callers must not overwrite it either.
        qCCritical(lcConfig).noquote() << QStringLiteral("Failed to read %1: %2").arg(path, file.errorString());
        out.state = ReadJson::Unreadable;
        return out;
    }
    const QByteArray text = file.readAll();
    file.close();
    if (!jsonutil::isValidUtf8(text) || !jsonutil::parse(text, &out.value)) {
        out.state = ReadJson::Unreadable;
        out.safe = backupUnreadable(path, QStringLiteral("not valid JSON"), notify);
        return out;
    }
    out.state = ReadJson::Ok;
    return out;
}

// The {profile: ...} object in path for a read-modify-write, or nothing when the existing file
// must not be overwritten (unreadable, no backup).
std::optional<QJsonObject> loadKeyed(const QString &path)
{
    const ReadJson data = readJson(path);
    if (data.state == ReadJson::Missing)
        return QJsonObject();
    if (data.state == ReadJson::Ok && data.value.isObject())
        return data.value.toObject();
    if (data.state == ReadJson::Unreadable)
        return data.safe ? std::optional<QJsonObject>(QJsonObject()) : std::nullopt;
    // Valid JSON but not the keyed layout (e.g. a legacy flat list): keep a copy first.
    if (backupUnreadable(path, QStringLiteral("unexpected layout"), false))
        return QJsonObject();
    return std::nullopt;
}

// ---------------------------------------------------------------------- DPAPI --- //

bool dpapi(const QByteArray &data, bool protect, QByteArray *out)
{
    DATA_BLOB in{static_cast<DWORD>(data.size()), reinterpret_cast<BYTE *>(const_cast<char *>(data.constData()))};
    DATA_BLOB entropy{static_cast<DWORD>(sizeof(kDpapiEntropy) - 1),
                      reinterpret_cast<BYTE *>(const_cast<char *>(kDpapiEntropy))};
    DATA_BLOB result{};
    const BOOL ok = protect ? CryptProtectData(&in, nullptr, &entropy, nullptr, nullptr, CRYPTPROTECT_UI_FORBIDDEN, &result)
                            : CryptUnprotectData(&in, nullptr, &entropy, nullptr, nullptr, CRYPTPROTECT_UI_FORBIDDEN, &result);
    if (!ok)
        return false;
    *out = QByteArray(reinterpret_cast<const char *>(result.pbData), static_cast<qsizetype>(result.cbData));
    LocalFree(result.pbData);
    return true;
}

QString protect(const QString &secret)
{
    if (secret.isEmpty())
        return {};
    QByteArray blob;
    if (!dpapi(secret.toUtf8(), true, &blob)) {
        qCWarning(lcConfig) << "Password encryption unavailable; storing plaintext.";
        return secret;
    }
    return kDpapiPrefix + QString::fromLatin1(blob.toBase64());
}

// Legacy plaintext passes through; nothing if an encrypted value can't be decrypted on this machine.
std::optional<QString> unprotect(const QString &stored)
{
    if (!stored.startsWith(kDpapiPrefix))
        return stored;
    const auto decoded = QByteArray::fromBase64Encoding(stored.mid(kDpapiPrefix.size()).toLatin1(),
                                                        QByteArray::AbortOnBase64DecodingErrors);
    QByteArray secret;
    if (!decoded || !dpapi(decoded.decoded, false, &secret)) {
        qCCritical(lcConfig) << "Could not decrypt a saved password";
        return std::nullopt;
    }
    return QString::fromUtf8(secret);
}

// ------------------------------------------------------------------- profiles --- //

struct ReadProfiles {
    QList<Profile> profiles;
    enum State { Ok, Missing, Unreadable } state = Ok;
    bool plaintext = false;
};

ReadProfiles readProfiles(const QString &path)
{
    ReadProfiles out;
    const ReadJson data = readJson(path);
    if (data.state == ReadJson::Missing) {
        out.state = ReadProfiles::Missing;
        return out;
    }
    if (data.state == ReadJson::Unreadable) {
        out.state = ReadProfiles::Unreadable;
        return out;
    }
    QJsonValue list = data.value;
    if (list.isObject() && list.toObject().value(QLatin1String("profiles")).isArray())
        list = list.toObject().value(QLatin1String("profiles"));  // a future {"schema": n, "profiles": [...]} layout
    if (!list.isArray()) {
        backupUnreadable(path, QStringLiteral("unexpected layout"));
        out.state = ReadProfiles::Unreadable;
        return out;
    }
    const QJsonArray array = list.toArray();
    for (const QJsonValue &item : array) {
        const QJsonObject o = item.toObject();
        if (!item.isObject() || !jsonutil::truthy(o.value(QLatin1String("host"))))
            continue;
        const QString host = jsonutil::str(o.value(QLatin1String("host")));
        const QString name = jsonutil::strOr(o.value(QLatin1String("name")), hostLabel(host));
        const QJsonValue user = o.value(QLatin1String("username"));
        const QString username = user.isUndefined() ? QString() : jsonutil::str(user);
        const QString stored = jsonutil::strOr(o.value(QLatin1String("password")), {});
        std::optional<QString> password = unprotect(stored);
        if (!password) {
            QMutexLocker guard(&g_lock);
            g_undecryptable.insert(undecryptableKey(name, host, username), stored);
            password = QString();
        } else if (!stored.isEmpty() && !stored.startsWith(kDpapiPrefix)) {
            out.plaintext = true;
        }
        out.profiles.append({name, host, username, *password});
    }
    return out;
}

void migrateLegacyFavorites(const QString &profileName)
{
    const QString path = favoritesPath();
    const ReadJson data = readJson(path, false);
    if (data.state == ReadJson::Ok && data.value.isArray() && !data.value.toArray().isEmpty())
        saveFavorites(profileName, data.value.toArray(), path);
}

// ------------------------------------------------------------------------ TOML --- //

// Keys each known table owns; anything else is preserved in Config::extra.
const QHash<QString, QSet<QString>> &knownKeys()
{
    static const QHash<QString, QSet<QString>> keys{
        {QStringLiteral("xtream"), {QStringLiteral("host"), QStringLiteral("username"), QStringLiteral("password")}},
        {QStringLiteral("player"),
         {QStringLiteral("low_latency"), QStringLiteral("volume"), QStringLiteral("mute"), QStringLiteral("hwdec"),
          QStringLiteral("stream_format")}},
        {QStringLiteral("state"),
         {QStringLiteral("last_category_id"), QStringLiteral("last_stream_id"), QStringLiteral("active_profile")}},
        {QStringLiteral("ui"), {QStringLiteral("accent")}},
    };
    return keys;
}

QString fromStd(std::string_view s)
{
    return QString::fromUtf8(s.data(), static_cast<qsizetype>(s.size()));
}

QString pythonFloat(double d)
{
    if (std::isnan(d))
        return QStringLiteral("nan");
    if (std::isinf(d))
        return d > 0 ? QStringLiteral("inf") : QStringLiteral("-inf");
    char buffer[64];
    const auto end = std::to_chars(buffer, buffer + sizeof(buffer), d).ptr;
    QString out = QString::fromLatin1(buffer, end - buffer);
    if (!out.contains(QLatin1Char('.')) && !out.contains(QLatin1Char('e')))
        out += QLatin1String(".0");
    return out;
}

// Dates and times, in TOML's own form.
QString dateText(const toml::node &node)
{
    std::ostringstream text;
    if (auto v = node.value_exact<toml::date_time>())
        text << *v;
    else if (auto d = node.value_exact<toml::date>())
        text << *d;
    else if (auto t = node.value_exact<toml::time>())
        text << *t;
    return QString::fromStdString(text.str());
}

// bool(value), str(value) and int(value) over a TOML node, as the Python loader applies them to
// whatever a hand edit left there.
bool truthy(const toml::node *node, bool fallback)
{
    if (!node)
        return fallback;
    if (auto v = node->value<bool>())
        return *v;
    if (auto v = node->value<int64_t>())
        return *v != 0;
    if (auto v = node->value<double>())
        return *v != 0.0;
    if (auto v = node->value<std::string>())
        return !v->empty();
    if (const toml::array *a = node->as_array())
        return !a->empty();
    if (const toml::table *t = node->as_table())
        return !t->empty();
    return true;
}

QString str(const toml::node *node, const QString &fallback)
{
    if (!node)
        return fallback;
    if (auto v = node->value_exact<std::string>())
        return fromStd(*v);
    if (auto v = node->value_exact<bool>())
        return *v ? QStringLiteral("True") : QStringLiteral("False");
    if (auto v = node->value_exact<int64_t>())
        return QString::number(*v);
    if (auto v = node->value_exact<double>())
        return pythonFloat(*v);
    return dateText(*node);
}

qint64 clampInt(const toml::node *node, qint64 lo, qint64 hi, qint64 fallback)
{
    std::optional<qint64> value;
    if (node) {
        if (auto v = node->value_exact<int64_t>())
            value = *v;
        else if (auto b = node->value_exact<bool>())
            value = *b ? 1 : 0;
        else if (auto d = node->value_exact<double>()) {
            if (!std::isnan(*d) && !std::isinf(*d))
                value = static_cast<qint64>(*d);
        } else if (auto s = node->value_exact<std::string>()) {
            bool ok = false;
            const qint64 parsed = fromStd(*s).trimmed().toLongLong(&ok);
            if (ok)
                value = parsed;
        }
    }
    return value ? qBound(lo, *value, hi) : fallback;
}

const toml::table *subTable(const toml::table &data, const char *name)
{
    const toml::node *node = data.get(name);
    return node ? node->as_table() : nullptr;
}

const toml::node *field(const toml::table *table, const char *key)
{
    return table ? table->get(key) : nullptr;
}

// --- serializers, the same output as config.py's --- //

QString quoted(const QString &text)
{
    QString out = QStringLiteral("\"");
    for (QChar c : text) {
        const ushort u = c.unicode();
        if (c == QLatin1Char('\\'))
            out += QLatin1String("\\\\");
        else if (c == QLatin1Char('"'))
            out += QLatin1String("\\\"");
        else if (c == QLatin1Char('\n'))
            out += QLatin1String("\\n");
        else if (c == QLatin1Char('\r'))
            out += QLatin1String("\\r");
        else if (c == QLatin1Char('\t'))
            out += QLatin1String("\\t");
        else if (u < 0x20 || u == 0x7F)
            out += QStringLiteral("\\u%1").arg(u, 4, 16, QLatin1Char('0')).toUpper().replace(QLatin1String("\\U"), QLatin1String("\\u"));
        else
            out += c;
    }
    out += QLatin1Char('"');
    return out;
}

QString keyText(std::string_view key)
{
    const QString text = fromStd(key);
    static const QRegularExpression bare(QStringLiteral("^[A-Za-z0-9_-]+$"));
    return bare.match(text).hasMatch() ? text : quoted(text);
}

QString valueText(const toml::node &node)
{
    if (auto v = node.value_exact<bool>())
        return *v ? QStringLiteral("true") : QStringLiteral("false");
    if (auto v = node.value_exact<int64_t>())
        return QString::number(*v);
    if (auto v = node.value_exact<double>())
        return pythonFloat(*v);
    if (auto v = node.value_exact<std::string>())
        return quoted(fromStd(*v));
    if (const toml::array *a = node.as_array()) {
        QStringList parts;
        for (const toml::node &item : *a)
            parts << valueText(item);
        return QLatin1Char('[') + parts.join(QLatin1String(", ")) + QLatin1Char(']');
    }
    if (const toml::table *t = node.as_table()) {  // inline table, e.g. inside an array
        if (t->empty())
            return QStringLiteral("{}");
        QStringList parts;
        for (const auto &[key, value] : *t)
            parts << keyText(key.str()) + QLatin1String(" = ") + valueText(value);
        return QLatin1String("{ ") + parts.join(QLatin1String(", ")) + QLatin1String(" }");
    }
    return dateText(node);
}

void tableBody(const toml::table &table, const QString &header, QStringList &lines)
{
    for (const auto &[key, value] : table)
        if (!value.is_table())
            lines << keyText(key.str()) + QLatin1String(" = ") + valueText(value);
    for (const auto &[key, value] : table) {
        if (const toml::table *sub = value.as_table()) {
            const QString name = header + QLatin1Char('.') + keyText(key.str());
            lines << QString();
            lines << QLatin1Char('[') + name + QLatin1Char(']');
            tableBody(*sub, name, lines);
        }
    }
}

QByteArray renderToml(const Config &cfg)
{
    const toml::table &extra = cfg.extra->table;
    const auto own = [&extra](const char *table, QStringList lines) {
        if (const toml::table *rest = subTable(extra, table))
            tableBody(*rest, QString::fromLatin1(table), lines);
        return lines;
    };
    const auto flag = [](bool b) { return b ? QStringLiteral("true") : QStringLiteral("false"); };

    QStringList lines{
        QStringLiteral("# IPTV player settings. Account credentials live in profiles.json"),
        QStringLiteral("# (passwords encrypted). DO NOT COMMIT (see .gitignore)."),
        QStringLiteral("schema = %1").arg(qMax(cfg.schema, kConfigSchema)),
    };
    for (const auto &[key, value] : extra)  // unknown top-level scalars before any table
        if (!value.is_table())
            lines << keyText(key.str()) + QLatin1String(" = ") + valueText(value);
    lines << QString();
    if (cfg.legacyPending) {
        // Only until bootstrapProfiles has safely moved the account into profiles.json.
        lines << own("xtream", {QStringLiteral("[xtream]"), QStringLiteral("host = ") + quoted(cfg.xtream.host),
                                QStringLiteral("username = ") + quoted(cfg.xtream.username),
                                QStringLiteral("password = ") + quoted(cfg.xtream.password)});
        lines << QString();
    }
    lines << own("player", {QStringLiteral("[player]"), QStringLiteral("low_latency = ") + flag(cfg.player.lowLatency),
                            QStringLiteral("volume = %1").arg(cfg.player.volume), QStringLiteral("mute = ") + flag(cfg.player.mute),
                            QStringLiteral("hwdec = ") + quoted(cfg.player.hwdec),
                            QStringLiteral("stream_format = ") + quoted(cfg.player.streamFormat)});
    lines << QString();
    lines << own("state", {QStringLiteral("[state]"), QStringLiteral("active_profile = ") + quoted(cfg.state.activeProfile),
                           QStringLiteral("last_category_id = ") + quoted(cfg.state.lastCategoryId),
                           QStringLiteral("last_stream_id = %1").arg(cfg.state.lastStreamId)});
    lines << QString();
    lines << own("ui", {QStringLiteral("[ui]"), QStringLiteral("accent = ") + quoted(cfg.ui.accent)});
    lines << QString();
    for (const auto &[key, value] : extra) {
        if (const toml::table *t = value.as_table()) {
            if (knownKeys().contains(fromStd(key.str())))
                continue;
            const QString name = keyText(key.str());
            lines << QLatin1Char('[') + name + QLatin1Char(']');
            tableBody(*t, name, lines);
            lines << QString();
        }
    }
    return lines.join(QLatin1Char('\n')).toUtf8();
}

}  // namespace

// ----------------------------------------------------------------------- paths --- //

QString userDataDir()
{
    QString base = qEnvironmentVariable("APPDATA");
    if (base.isEmpty())
        base = QDir::homePath();
    const QString path = QDir(base).filePath(kDataDirName);
    if (QDir().mkpath(path))
        return path;
    return QFileInfo(QCoreApplication::applicationFilePath()).absolutePath();
}

QString defaultConfigPath()
{
    return QDir(userDataDir()).filePath(QStringLiteral("config.toml"));
}

QString favoritesPath()
{
    return QDir(userDataDir()).filePath(QStringLiteral("favorites.json"));
}

QString profilesPath()
{
    return QDir(userDataDir()).filePath(QStringLiteral("profiles.json"));
}

QString recentPath()
{
    return QDir(userDataDir()).filePath(QStringLiteral("recent.json"));
}

// ------------------------------------------------------------- corrupt notices --- //

QList<std::pair<QString, QString>> takeCorruptNotices()
{
    QMutexLocker guard(&g_lock);
    return std::exchange(g_notices, {});
}

QString corruptNoticeText(const QList<std::pair<QString, QString>> &notices)
{
    QStringList lines;
    for (const auto &[original, backup] : notices) {
        const QString file = QFileInfo(original).fileName();
        QString what = file;
        if (file == QLatin1String("profiles.json"))
            what = QStringLiteral("saved playlists");
        else if (file == QLatin1String("favorites.json"))
            what = QStringLiteral("favorites");
        else if (file == QLatin1String("recent.json"))
            what = QStringLiteral("watch history");
        else if (file == QLatin1String("config.toml"))
            what = QStringLiteral("settings");
        lines << QStringLiteral("• Your %1 couldn't be read. The old file was kept as:\n  %2").arg(what, backup);
    }
    return lines.join(QLatin1String("\n\n"));
}

// ------------------------------------------------------ favorites and history --- //

QJsonArray loadFavorites(const QString &profileName, const QString &path)
{
    const ReadJson data = readJson(path.isEmpty() ? favoritesPath() : path);
    if (data.state != ReadJson::Ok)
        return {};
    if (data.value.isObject()) {
        const QJsonValue items = data.value.toObject().value(profileName);
        return items.isArray() ? items.toArray() : QJsonArray();
    }
    if (data.value.isArray()) {
        // A legacy flat list that bootstrap never migrated: adopt it for this profile. The next
        // saveFavorites rewrites the file keyed, keeping a backup.
        QJsonArray out;
        const QJsonArray array = data.value.toArray();
        for (const QJsonValue &item : array)
            if (item.isObject())
                out.append(item);
        return out;
    }
    return {};
}

bool saveFavorites(const QString &profileName, const QJsonArray &items, const QString &path)
{
    const QString target = path.isEmpty() ? favoritesPath() : path;
    std::optional<QJsonObject> data = loadKeyed(target);
    if (!data)
        return false;
    data->insert(profileName, items);
    return writeJson(target, *data);
}

QJsonArray loadRecent(const QString &profileName, const QString &path)
{
    const ReadJson data = readJson(path.isEmpty() ? recentPath() : path);
    if (data.state == ReadJson::Ok && data.value.isObject()) {
        const QJsonValue items = data.value.toObject().value(profileName);
        return items.isArray() ? items.toArray() : QJsonArray();
    }
    return {};
}

bool saveRecent(const QString &profileName, const QJsonArray &items, const QString &path)
{
    const QString target = path.isEmpty() ? recentPath() : path;
    std::optional<QJsonObject> data = loadKeyed(target);
    if (!data)
        return false;
    QJsonArray kept;
    for (qsizetype i = 0; i < items.size() && i < kRecentLimit; ++i)
        kept.append(items[i]);
    data->insert(profileName, kept);
    return writeJson(target, *data);
}

bool renameProfileData(const QString &oldName, const QString &newName)
{
    if (oldName == newName)
        return true;
    bool ok = true;
    for (const QString &path : {favoritesPath(), recentPath()}) {
        const ReadJson data = readJson(path);
        if (data.state == ReadJson::Unreadable) {
            ok = false;
            continue;
        }
        if (data.state != ReadJson::Ok || !data.value.isObject() || !data.value.toObject().contains(oldName))
            continue;
        QJsonObject object = data.value.toObject();
        object.insert(newName, object.take(oldName));
        ok = writeJson(path, object) && ok;
    }
    return ok;
}

bool deleteProfileData(const QString &name)
{
    bool ok = true;
    for (const QString &path : {favoritesPath(), recentPath()}) {
        const ReadJson data = readJson(path);
        if (data.state == ReadJson::Ok && data.value.isObject() && data.value.toObject().contains(name)) {
            QJsonObject object = data.value.toObject();
            object.remove(name);
            ok = writeJson(path, object) && ok;
        }
    }
    return ok;
}

// -------------------------------------------------------------------- profiles --- //

QList<Profile> loadProfiles(const QString &path)
{
    return readProfiles(path.isEmpty() ? profilesPath() : path).profiles;
}

bool saveProfiles(const QList<Profile> &profiles, const QString &path)
{
    const QString target = path.isEmpty() ? profilesPath() : path;
    const ReadJson current = readJson(target);
    if (current.state == ReadJson::Unreadable && !current.safe) {
        qCCritical(lcConfig).noquote() << QStringLiteral("Not overwriting unreadable %1 (no backup could be made)").arg(target);
        return false;
    }
    if (current.state == ReadJson::Ok && !current.value.isArray()
        && !(current.value.isObject() && current.value.toObject().value(QLatin1String("profiles")).isArray())) {
        // Valid JSON in a layout we don't understand: keep a copy first.
        if (!backupUnreadable(target, QStringLiteral("unexpected layout")))
            return false;
    }
    QJsonArray items;
    for (const Profile &p : profiles) {
        QString stored = protect(p.password);
        if (p.password.isEmpty()) {
            QMutexLocker guard(&g_lock);
            stored = g_undecryptable.value(undecryptableKey(p.name, p.host, p.username));
        }
        QJsonObject item;
        item.insert(QLatin1String("name"), p.name);
        item.insert(QLatin1String("host"), p.host);
        item.insert(QLatin1String("username"), p.username);
        item.insert(QLatin1String("password"), stored);
        items.append(item);
    }
    return writeJson(target, items);
}

QList<Profile> bootstrapProfiles(Config &cfg)
{
    const QString path = profilesPath();
    ReadProfiles read = readProfiles(path);
    if (!read.profiles.isEmpty()) {
        cfg.legacyPending = false;  // profiles.json is the credential store
        if (read.plaintext)
            saveProfiles(read.profiles, path);  // one-time plaintext -> DPAPI upgrade
    } else if (!cfg.xtream.host.isEmpty() && !cfg.xtream.username.isEmpty()) {
        // First run after the multi-profile update, or profiles.json was unreadable (already backed
        // up): rebuild from the legacy block so the user still gets straight in.
        const QString name = hostLabel(cfg.xtream.host);
        read.profiles = {{name, cfg.xtream.host, cfg.xtream.username, cfg.xtream.password}};
        if (saveProfiles(read.profiles, path))
            cfg.legacyPending = false;  // safely migrated; drop it from config.toml
        if (cfg.state.activeProfile.isEmpty())
            cfg.state.activeProfile = name;
        if (read.state == ReadProfiles::Missing)
            migrateLegacyFavorites(name);
    }
    return read.profiles;
}

const Profile *getActiveProfile(const QList<Profile> &profiles, const Config &cfg)
{
    for (const Profile &profile : profiles)
        if (profile.name == cfg.state.activeProfile)
            return &profile;
    return profiles.isEmpty() ? nullptr : &profiles.first();
}

// ------------------------------------------------------------------ load, save --- //

Config loadConfig(const QString &requested)
{
    const QString path = requested.isEmpty() ? defaultConfigPath() : requested;
    Config cfg;
    cfg.path = path;
    QFile file(path);
    if (!file.exists()) {
        qCInfo(lcConfig).noquote() << QStringLiteral("No config at %1; using defaults.").arg(path);
        return cfg;
    }
    if (!file.open(QIODevice::ReadOnly)) {
        // Locked or a permission error: the file may be fine, so this session's defaults must not
        // overwrite it.
        qCCritical(lcConfig).noquote() << QStringLiteral("Failed to read config %1: %2").arg(path, file.errorString());
        cfg.writable = false;
        return cfg;
    }
    const QByteArray text = file.readAll();
    file.close();

    toml::table data;
    try {
        data = toml::parse(std::string_view(text.constData(), static_cast<size_t>(text.size())));
    } catch (const toml::parse_error &error) {
        cfg.writable = backupUnreadable(path, QString::fromUtf8(error.description().data(),
                                                                static_cast<qsizetype>(error.description().size())));
        return cfg;
    }

    cfg.schema = static_cast<int>(clampInt(data.get("schema"), 0, 10'000, 0));
    if (cfg.schema > kConfigSchema)
        qCWarning(lcConfig).noquote() << QStringLiteral("config.toml is from a newer version (schema %1 > %2); unknown settings will be preserved.")
                                             .arg(cfg.schema)
                                             .arg(kConfigSchema);

    const toml::table *x = subTable(data, "xtream");
    cfg.xtream.host = str(field(x, "host"), {});
    cfg.xtream.username = str(field(x, "username"), {});
    cfg.xtream.password = str(field(x, "password"), {});
    cfg.legacyPending = !cfg.xtream.host.isEmpty() && !cfg.xtream.username.isEmpty();

    const toml::table *p = subTable(data, "player");
    cfg.player.lowLatency = truthy(field(p, "low_latency"), true);
    cfg.player.volume = static_cast<int>(clampInt(field(p, "volume"), 0, 100, 100));
    cfg.player.mute = truthy(field(p, "mute"), false);
    const toml::node *hwdec = field(p, "hwdec");
    cfg.player.hwdec = truthy(hwdec, false) ? str(hwdec, {}) : QStringLiteral("auto");
    const toml::node *format = field(p, "stream_format");
    cfg.player.streamFormat = truthy(format, false) ? str(format, {}) : QStringLiteral("ts");

    const toml::table *s = subTable(data, "state");
    cfg.state.lastCategoryId = str(field(s, "last_category_id"), {});
    cfg.state.lastStreamId = clampInt(field(s, "last_stream_id"), 0, Q_INT64_C(2147483648), 0);
    cfg.state.activeProfile = str(field(s, "active_profile"), {});

    const toml::node *accent = field(subTable(data, "ui"), "accent");
    cfg.ui.accent = truthy(accent, false) ? str(accent, {}) : QStringLiteral("violet");

    // Everything this build doesn't own, kept for the next save.
    for (const auto &[key, value] : data) {
        const QString name = fromStd(key.str());
        if (name == QLatin1String("schema"))
            continue;
        const auto known = knownKeys().constFind(name);
        if (known == knownKeys().constEnd()) {
            cfg.extra->table.insert(key, value);
        } else if (const toml::table *t = value.as_table()) {
            toml::table rest;
            for (const auto &[inner, innerValue] : *t)
                if (!known->contains(fromStd(inner.str())))
                    rest.insert(inner, innerValue);
            if (!rest.empty())
                cfg.extra->table.insert(key, std::move(rest));
        }
    }
    return cfg;
}

bool saveConfig(const Config &cfg)
{
    const QString path = cfg.path.isEmpty() ? defaultConfigPath() : cfg.path;
    if (!cfg.writable) {
        qCCritical(lcConfig).noquote() << QStringLiteral("Not overwriting unreadable %1 (no backup could be made)").arg(path);
        return false;
    }
    if (!atomicWrite(path, renderToml(cfg)))
        return false;
    qCInfo(lcConfig).noquote() << QStringLiteral("Saved config to %1").arg(path);
    return true;
}

void resetSessionStateForTests()
{
    QMutexLocker guard(&g_lock);
    g_backups.clear();
    g_notices.clear();
    g_undecryptable.clear();
}

}  // namespace config
