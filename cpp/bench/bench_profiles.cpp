// Settings > Danger zone > Remove, end to end in the real window: with two playlists the key is on, a confirmed click removes the
// active one (its favorites with it) and switches to the other; with one left the key is off and its row says why. Hidden and muted,
// on the local stand-in; the confirm dialog is answered by dialogs::setConfirmAnswerForTests instead of being shown.
//
//   IPTV_PERF_HIDDEN=1 iptv_bench removeprofile BASE      prints one JSON line, exit 0 if every check holds

#include "config.h"
#include "player/controller.h"
#include "player/gl_widget.h"
#include "player/mpv_api.h"
#include "ui/dialogs.h"
#include "ui/main_window.h"
#include "ui/theme.h"
#include "xtream/client.h"

#include <QApplication>
#include <QElapsedTimer>
#include <QEventLoop>
#include <QFile>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QLabel>
#include <QPushButton>
#include <QTimer>

#include <windows.h>

#include <cstdio>
#include <functional>

namespace {

void spin(int ms)
{
    QEventLoop loop;
    QTimer::singleShot(ms, &loop, &QEventLoop::quit);
    loop.exec();
}

bool waitFor(const std::function<bool()> &condition, int ms)
{
    QElapsedTimer clock;
    clock.start();
    while (!condition() && clock.elapsed() < ms)
        spin(20);
    return condition();
}

QString hintOf(QWidget *key)
{
    for (QWidget *w = key; w; w = w->parentWidget())
        if (auto *hint = w->findChild<QLabel *>(QStringLiteral("SettingsRowHint")); hint && w->findChildren<QAbstractButton *>().contains(qobject_cast<QAbstractButton *>(key)))
            return hint->text();
    return {};
}

int run(const QString &base)
{
    config::Config cfg = config::loadConfig();
    cfg.player.mute = true;
    const config::Profile one{QStringLiteral("One"), base, QStringLiteral("u"), QStringLiteral("p")};
    const config::Profile two{QStringLiteral("Two"), base, QStringLiteral("u2"), QStringLiteral("p")};
    config::saveProfiles({one, two});
    cfg.state.activeProfile = one.name;
    config::saveConfig(cfg);
    config::saveFavorites(one.name, QJsonArray{QJsonObject{{QStringLiteral("id"), 1}, {QStringLiteral("name"), QStringLiteral("A channel")}, {QStringLiteral("kind"), QStringLiteral("live")}}});

    auto client = std::make_shared<xtream::XtreamClient>(one.host, one.username, one.password);
    MainWindow w(&cfg, client);
    w.setAccountInfo(client->authenticate());
    w.showForStart();
    w.startAfterSignIn();
    auto *key = w.findChild<QAbstractButton *>(QStringLiteral("RemoveProfileKey"));
    QJsonObject out;
    bool ok = key != nullptr;
    if (key) {
        waitFor([&] { return key->isEnabled(); }, 5000);
        out.insert(QStringLiteral("two_enabled"), key->isEnabled());
        out.insert(QStringLiteral("two_hint"), hintOf(key));
        out.insert(QStringLiteral("favorites_before"), config::loadFavorites(one.name).size());
        ok = ok && key->isEnabled();

        dialogs::setConfirmAnswerForTests(true);
        key->click();
        const bool removed = waitFor([&] {
            const QList<config::Profile> left = config::loadProfiles();
            return left.size() == 1 && left.first().name == two.name;
        }, 10000);
        dialogs::setConfirmAnswerForTests(std::nullopt);
        spin(600);
        QJsonArray names;
        for (const config::Profile &p : config::loadProfiles())
            names.append(p.name);
        out.insert(QStringLiteral("removed"), removed);
        out.insert(QStringLiteral("profiles_after"), names);
        out.insert(QStringLiteral("active_after"), cfg.state.activeProfile);
        out.insert(QStringLiteral("favorites_after"), config::loadFavorites(one.name).size());
        out.insert(QStringLiteral("one_enabled"), key->isEnabled());
        out.insert(QStringLiteral("one_hint"), hintOf(key));
        ok = ok && removed && cfg.state.activeProfile == two.name && config::loadFavorites(one.name).isEmpty() && !key->isEnabled()
            && hintOf(key).contains(QStringLiteral("only playlist"));
    }
    out.insert(QStringLiteral("ok"), ok);
    printf("%s\n", QJsonDocument(out).toJson(QJsonDocument::Compact).constData());
    fflush(stdout);
    w.controller()->stop();
    w.videoWidget()->shutdown();
    return ok ? 0 : 1;
}

}  // namespace

int benchProfiles(int argc, char **argv)
{
    SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX | SEM_NOOPENFILEERRORBOX);
    if (argc != 3) {
        fputs("usage: iptv_bench removeprofile BASE\n", stderr);
        return 64;
    }
    QCoreApplication::setAttribute(Qt::AA_ShareOpenGLContexts);
    QApplication app(argc, argv);
    app.setQuitOnLastWindowClosed(false);
    theme::setAccent(QString::fromLatin1(theme::DEFAULT_ACCENT));
    theme::applyTheme(&app);
    QString error;
    if (!loadMpvApi(qEnvironmentVariable("IPTV_LIBMPV", QCoreApplication::applicationDirPath() + QStringLiteral("/../deps/libmpv/libmpv-2.dll")), &error))
        return 2;
    const int code = run(QString::fromLocal8Bit(argv[2]));
    fflush(nullptr);
    TerminateProcess(GetCurrentProcess(), static_cast<UINT>(code));
    return code;
}
