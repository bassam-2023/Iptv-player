// Child modes for tests/compat/two_way.py, which holds the references recorded from the Python app. Passwords
// only ever leave this process as a SHA-256, so nothing here writes a credential to disk.

#include "config.h"
#include "xtream/client.h"

#include <QCoreApplication>
#include <QCryptographicHash>
#include <QFile>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>

#include <cstdio>

namespace {

QString fingerprint(const QString &secret)
{
    return QString::fromLatin1(QCryptographicHash::hash(secret.toUtf8(), QCryptographicHash::Sha256).toHex());
}

QJsonValue orNull(const QString &s)
{
    return s.isEmpty() ? QJsonValue() : QJsonValue(s);
}

bool writeOut(const char *path, const QJsonObject &o)
{
    QFile f(QString::fromLocal8Bit(path));
    if (!f.open(QIODevice::WriteOnly))
        return false;
    f.write(QJsonDocument(o).toJson());
    return true;
}

int read(const char *out)
{
    config::Config cfg = config::loadConfig();
    const QList<config::Profile> profiles = config::loadProfiles();
    QJsonArray profileRows;
    QJsonObject favorites;
    QJsonObject recent;
    for (const config::Profile &p : profiles) {
        QJsonObject row;
        row.insert(QLatin1String("name"), p.name);
        row.insert(QLatin1String("host"), p.host);
        row.insert(QLatin1String("username"), fingerprint(p.username));
        row.insert(QLatin1String("password"), fingerprint(p.password));
        profileRows.append(row);
        favorites.insert(p.name, config::loadFavorites(p.name));
        recent.insert(p.name, config::loadRecent(p.name));
    }
    QJsonObject player;
    player.insert(QLatin1String("low_latency"), cfg.player.lowLatency);
    player.insert(QLatin1String("volume"), cfg.player.volume);
    player.insert(QLatin1String("mute"), cfg.player.mute);
    player.insert(QLatin1String("hwdec"), cfg.player.hwdec);
    player.insert(QLatin1String("stream_format"), cfg.player.streamFormat);
    QJsonObject state;
    state.insert(QLatin1String("last_category_id"), cfg.state.lastCategoryId);
    state.insert(QLatin1String("last_stream_id"), cfg.state.lastStreamId);
    state.insert(QLatin1String("active_profile"), cfg.state.activeProfile);
    QJsonObject o;
    o.insert(QLatin1String("player"), player);
    o.insert(QLatin1String("state"), state);
    o.insert(QLatin1String("accent"), cfg.ui.accent);
    o.insert(QLatin1String("schema"), cfg.schema);
    o.insert(QLatin1String("profiles"), profileRows);
    o.insert(QLatin1String("favorites"), favorites);
    o.insert(QLatin1String("recent"), recent);
    o.insert(QLatin1String("notices"), static_cast<int>(config::takeCorruptNotices().size()));
    return writeOut(out, o) ? 0 : 1;
}

// Load everything and save it again: what an upgrade followed by a normal session does to the files.
int rewrite()
{
    config::Config cfg = config::loadConfig();
    const QList<config::Profile> profiles = config::loadProfiles();
    bool ok = config::saveConfig(cfg) && config::saveProfiles(profiles);
    for (const config::Profile &p : profiles) {
        ok = config::saveFavorites(p.name, config::loadFavorites(p.name)) && ok;
        ok = config::saveRecent(p.name, config::loadRecent(p.name)) && ok;
    }
    return ok ? 0 : 1;
}

// What two_way.py's cpp_writes then checks.
int write()
{
    config::Config cfg = config::loadConfig();
    cfg.player.lowLatency = false;
    cfg.player.volume = 61;
    cfg.player.mute = true;
    cfg.player.hwdec = QStringLiteral("d3d11va");
    cfg.player.streamFormat = QStringLiteral("m3u8");
    cfg.state.activeProfile = QStringLiteral("Çafé \"quoted\"");
    cfg.state.lastCategoryId = QStringLiteral("665");
    cfg.state.lastStreamId = 2147483647;
    cfg.ui.accent = QStringLiteral("rose");
    bool ok = config::saveConfig(cfg);
    ok = config::saveProfiles({{QStringLiteral("Çafé \"quoted\""), QStringLiteral("http://h:80"), QStringLiteral("üser"), QStringLiteral("pä ss")},
                               {QStringLiteral("Second"), QStringLiteral("https://i"), QStringLiteral("u2"), QStringLiteral("p2")}})
        && ok;
    QJsonObject row;
    row.insert(QLatin1String("id"), 163571);
    row.insert(QLatin1String("name"), QStringLiteral("قناة \"1\"\n"));
    row.insert(QLatin1String("category"), QStringLiteral("SPORTS"));
    row.insert(QLatin1String("icon"), QJsonValue());
    row.insert(QLatin1String("epg_id"), QJsonValue());
    row.insert(QLatin1String("kind"), QStringLiteral("live"));
    row.insert(QLatin1String("num"), 1);
    row.insert(QLatin1String("category_id"), QStringLiteral("665"));
    ok = config::saveFavorites(QStringLiteral("Çafé \"quoted\""), {row}) && ok;
    QJsonObject watched = row;
    watched.insert(QLatin1String("watched_at"), 1793000000);
    ok = config::saveRecent(QStringLiteral("Çafé \"quoted\""), {watched}) && ok;
    return ok ? 0 : 1;
}

QJsonObject streamRow(const Stream &s)
{
    QJsonObject o;
    o.insert(QLatin1String("id"), s.id);
    o.insert(QLatin1String("name"), s.name);
    o.insert(QLatin1String("category"), s.category);
    o.insert(QLatin1String("icon"), orNull(s.icon));
    o.insert(QLatin1String("epg_id"), orNull(s.epgId));
    o.insert(QLatin1String("kind"), s.kind);
    o.insert(QLatin1String("num"), s.num ? QJsonValue(*s.num) : QJsonValue());
    o.insert(QLatin1String("category_id"), orNull(s.categoryId));
    return o;
}

int client(const char *base, const char *out)
{
    xtream::XtreamClient c(QString::fromLocal8Bit(base), QStringLiteral("u"), QStringLiteral("p"));
    QJsonObject o;
    const auto attempt = [&o](const char *name, auto call) {
        try {
            o.insert(QLatin1String(name), call());
        } catch (const xtream::XtreamError &e) {
            o.insert(QLatin1String(name), QStringLiteral("ERROR: ") + e.message());
        }
    };
    attempt("auth_status", [&] { return QJsonValue(c.authenticate().value(QLatin1String("status"))); });
    attempt("categories", [&] {
        QJsonArray rows;
        const QList<Category> categories = c.getCategories();
        for (const Category &x : categories) {
            QJsonObject row;
            row.insert(QLatin1String("id"), x.id);
            row.insert(QLatin1String("name"), x.name);
            rows.append(row);
        }
        return QJsonValue(rows);
    });
    attempt("streams", [&] {
        QJsonArray rows;
        const QList<Stream> streams = c.getStreams();
        for (const Stream &s : streams)
            rows.append(streamRow(s));
        return QJsonValue(rows);
    });
    attempt("short_epg", [&] { return QJsonValue(c.getShortEpg(1, 4)); });
    attempt("table", [&] {
        QJsonArray rows;
        const QList<Programme> programmes = c.getSimpleDataTable(1);
        for (const Programme &p : programmes) {
            QJsonObject row;
            row.insert(QLatin1String("title"), p.title);
            row.insert(QLatin1String("start"), p.start);
            row.insert(QLatin1String("end"), p.end);
            row.insert(QLatin1String("description"), p.description);
            rows.append(row);
        }
        return QJsonValue(rows);
    });
    c.close();
    return writeOut(out, o) ? 0 : 1;
}

}  // namespace

int compatMode(int argc, char **argv)
{
    if (argc < 2)
        return -1;
    const QByteArray mode(argv[1]);
    if (!mode.startsWith("--compat-"))
        return -1;
    QCoreApplication app(argc, argv);
    if (mode == "--compat-read" && argc == 3)
        return read(argv[2]);
    if (mode == "--compat-rewrite")
        return rewrite();
    if (mode == "--compat-write")
        return write();
    if (mode == "--compat-client" && argc == 4)
        return client(argv[2], argv[3]);
    fprintf(stderr, "bad compat mode\n");
    return 64;
}
