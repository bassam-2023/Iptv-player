// Startup with a robot at the keyboard for tests/compat/signin_flows.py, on the offscreen platform, so nothing can reach the screen.
// The robot and the trace it writes mirror the Python app's robot line for line, whose traces are tests/reference/signin_flows.
//
//   iptv_bench signin SCENARIO TRACE

#include "config.h"
#include "startup.h"
#include "ui/dialogs.h"
#include "ui/login.h"
#include "ui/theme.h"
#include "xtream/client.h"

#include <QAction>
#include <QApplication>
#include <QFile>
#include <QJsonArray>
#include <QJsonDocument>
#include <QJsonObject>
#include <QKeyEvent>
#include <QLabel>
#include <QLineEdit>
#include <QPushButton>
#include <QTimer>

#include <windows.h>

#include <vector>

namespace {

QJsonObject snapshot(QWidget *w)
{
    if (auto *d = qobject_cast<ProfileDialog *>(w)) {
        const std::pair<const char *, QLineEdit *> fields[] = {{"name", d->edName}, {"host", d->edHost}, {"user", d->edUser}, {"pass", d->edPass}};
        QJsonValue focus;
        QString selected;
        QJsonArray invalid;
        QJsonObject texts;
        QJsonObject enabled;
        for (const auto &[key, edit] : fields) {
            if (d->focusWidget() == edit) {
                focus = QString::fromLatin1(key);
                if (edit != d->edPass)
                    selected = edit->selectedText();
            }
            if (edit->property("invalid").toBool())
                invalid.append(QString::fromLatin1(key));
            texts.insert(QLatin1String(key), edit->text());
            enabled.insert(QLatin1String(key), edit->isEnabled());
        }
        return {{QLatin1String("dialog"), QStringLiteral("profile")},
                {QLatin1String("title"), d->windowTitle()},
                {QLatin1String("head"), d->findChild<QLabel *>(QStringLiteral("LoginTitle"))->text()},
                {QLatin1String("sub"), d->findChild<QLabel *>(QStringLiteral("LoginSub"))->text()},
                {QLatin1String("status"), d->lblStatus->text()},
                {QLatin1String("status_shown"), !d->lblStatus->isHidden()},
                {QLatin1String("tone"), d->lblStatus->property("tone").toString()},
                {QLatin1String("invalid"), invalid},
                {QLatin1String("focus"), focus},
                {QLatin1String("selected"), selected},
                {QLatin1String("fields"), texts},
                {QLatin1String("echo"), static_cast<int>(d->edPass->echoMode())},
                {QLatin1String("enabled"), enabled},
                {QLatin1String("ok"), d->btnOk->text()},
                {QLatin1String("ok_enabled"), d->btnOk->isEnabled()},
                {QLatin1String("cancel_enabled"), d->btnCancel->isEnabled()}};
    }
    if (auto *d = qobject_cast<dialogs::CardDialog *>(w)) {
        QJsonArray texts;
        const QList<QLabel *> labels = d->findChildren<QLabel *>();
        for (const QLabel *label : labels) {
            const QString name = label->objectName();
            if (name == QLatin1String("DialogText") || name == QLatin1String("DialogTextDim") || name == QLatin1String("DialogTitle"))
                texts.append(QJsonArray{name, label->text()});
        }
        QJsonArray buttons;
        const QList<QPushButton *> found = d->findChildren<QPushButton *>();
        for (const QPushButton *button : found)
            buttons.append(QJsonArray{button->text(), button->objectName(), button->isDefault()});
        return {{QLatin1String("dialog"), QStringLiteral("card")}, {QLatin1String("title"), d->windowTitle()}, {QLatin1String("texts"), texts}, {QLatin1String("buttons"), buttons}};
    }
    return {{QLatin1String("dialog"), QString::fromLatin1(w->metaObject()->className())}};
}

bool idle(QWidget *w)
{
    auto *d = qobject_cast<ProfileDialog *>(w);
    return !d || d->btnOk->isEnabled();
}

void runStep(QWidget *w, const QJsonObject &step)
{
    const QString kind = step[QLatin1String("do")].toString();
    auto *profile = qobject_cast<ProfileDialog *>(w);
    if (kind == QLatin1String("fill")) {
        const std::pair<const char *, QLineEdit *> fields[] = {{"name", profile->edName}, {"host", profile->edHost}, {"user", profile->edUser}, {"pass", profile->edPass}};
        for (const auto &[key, edit] : fields) {
            if (step.contains(QLatin1String(key))) {
                edit->selectAll();
                edit->insert(step[QLatin1String(key)].toString());
            }
        }
    } else if (kind == QLatin1String("click")) {
        const QString button = step[QLatin1String("button")].toString();
        if (button == QLatin1String("ok"))
            profile->btnOk->click();
        else if (button == QLatin1String("cancel"))
            profile->btnCancel->click();
        else if (button == QLatin1String("x"))
            w->findChild<QPushButton *>(QStringLiteral("LoginClose"))->click();
        else if (button == QLatin1String("dialog_x"))
            w->findChild<QPushButton *>(QStringLiteral("DialogClose"))->click();
    } else if (kind == QLatin1String("choose")) {
        const QList<QPushButton *> buttons = w->findChildren<QPushButton *>();
        for (QPushButton *button : buttons) {
            if (button->text() == step[QLatin1String("label")].toString()) {
                button->click();
                break;
            }
        }
    } else if (kind == QLatin1String("key")) {
        QKeyEvent press(QEvent::KeyPress, Qt::Key_Escape, Qt::NoModifier);
        QApplication::sendEvent(w, &press);
    } else if (kind == QLatin1String("eye")) {
        profile->edPass->actions().last()->trigger();
    }
}

ConnectingSplash *splashOf()
{
    const QList<QWidget *> windows = QApplication::topLevelWidgets();
    for (QWidget *window : windows)
        if (auto *splash = qobject_cast<ConnectingSplash *>(window))
            return splash;
    return nullptr;
}

class StubWindow : public startup::Window {
public:
    QJsonArray client;
    bool closed = false;
    QJsonValue adopted;

    bool visible = false;

    void closeUnshown() override { closed = true; }
    void showEarly() override { visible = true; }
    void hideForDialog() override { visible = false; }
    void adoptFixedProfile(const QList<config::Profile> &profiles, const config::Profile &profile, std::shared_ptr<xtream::XtreamClient> fixed, const std::optional<QJsonObject> &info) override
    {
        QJsonArray names;
        for (const config::Profile &p : profiles)
            names.append(p.name);
        adopted = QJsonObject{{QLatin1String("names"), names},
                              {QLatin1String("profile"), QJsonArray{profile.name, profile.host, profile.username, profile.password}},
                              {QLatin1String("client"), QJsonArray{fixed->host(), fixed->username()}},
                              {QLatin1String("info"), info ? QJsonValue(*info) : QJsonValue()}};
    }
};

QJsonObject diskState()
{
    const QList<config::Profile> profiles = config::loadProfiles();
    const config::Config fresh = config::loadConfig();
    QJsonArray list;
    QJsonObject favorites;
    for (const config::Profile &p : profiles) {
        list.append(QJsonArray{p.name, p.host, p.username, p.password});
        favorites.insert(p.name, config::loadFavorites(p.name));
    }
    return {{QLatin1String("profiles"), list},
            {QLatin1String("active"), fresh.state.activeProfile},
            {QLatin1String("account"), QJsonArray{fresh.xtream.host, fresh.xtream.username, fresh.xtream.password}},
            {QLatin1String("favorites"), favorites}};
}

}  // namespace

int benchSignin(int argc, char **argv)
{
    SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX | SEM_NOOPENFILEERRORBOX);
    if (argc != 4) {
        fputs("usage: iptv_bench signin SCENARIO TRACE\n", stderr);
        return 64;
    }
    qputenv("QT_QPA_PLATFORM", "offscreen");
    QApplication app(argc, argv);
    QFile scenarioFile(QString::fromLocal8Bit(argv[2]));
    if (!scenarioFile.open(QIODevice::ReadOnly))
        return 2;
    const QJsonObject scenario = QJsonDocument::fromJson(scenarioFile.readAll()).object();

    config::Config cfg = config::loadConfig();
    theme::setAccent(cfg.ui.accent);
    theme::applyTheme(&app);
    app.setQuitOnLastWindowClosed(false);

    std::vector<std::unique_ptr<StubWindow>> windows;
    QJsonArray trace;
    QJsonArray steps = scenario[QLatin1String("steps")].toArray();
    QWidget *settleWidget = nullptr;
    int settleTicks = 0;
    QTimer timer;
    timer.setInterval(15);
    QObject::connect(&timer, &QTimer::timeout, &app, [&] {
        if (steps.isEmpty()) {
            QWidget *w = QApplication::activeModalWidget();
            if (w && idle(w)) {
                trace.append(QJsonObject{{QLatin1String("unexpected"), snapshot(w)}});
                qobject_cast<QDialog *>(w)->reject();
            }
            return;
        }
        const QJsonObject step = steps.first().toObject();
        const QString kind = step[QLatin1String("do")].toString();
        if (kind == QLatin1String("skip")) {
            if (ConnectingSplash *splash = splashOf()) {
                auto *link = splash->findChild<QPushButton *>(QStringLiteral("SplashSkip"));
                if (link && link->isVisible()) {
                    steps.removeFirst();
                    trace.append(QJsonObject{{QLatin1String("splash"),
                                              QJsonObject{{QLatin1String("title"), splash->findChild<QLabel *>(QStringLiteral("SplashTitle"))->text()},
                                                          {QLatin1String("status"), splash->findChild<QLabel *>(QStringLiteral("SplashStatus"))->text()}}}});
                    link->click();
                }
            }
            return;
        }
        if (kind == QLatin1String("close_splash")) {
            ConnectingSplash *splash = splashOf();
            if (splash && splash->isVisible()) {
                steps.removeFirst();
                splash->close();
                trace.append(QJsonObject{{QLatin1String("splash_still_shown"), splash->isVisible()}});
            }
            return;
        }
        QWidget *w = QApplication::activeModalWidget();
        if (!w)
            return;
        // Never in Python's trace: a main window left on screen, and usable, behind a sign-in dialog.
        for (const auto &window : windows)
            if (window->visible && !trace.contains(QJsonObject{{QLatin1String("window_visible_behind_dialog"), true}}))
                trace.append(QJsonObject{{QLatin1String("window_visible_behind_dialog"), true}});
        // A dialog just shown has no focus until its window activates, which takes longer in a slower build.
        if (settleWidget != w) {
            settleWidget = w;
            settleTicks = 0;
        }
        ++settleTicks;
        if (settleTicks < 3 || !(w->isActiveWindow() || settleTicks >= 60) || !(idle(w) || step[QLatin1String("busy_ok")].toBool()))
            return;
        steps.removeFirst();
        trace.append(QJsonObject{{QLatin1String("step"), kind}, {QLatin1String("state"), snapshot(w)}});
        runStep(w, step);
    });
    timer.start();

    const startup::BuildWindow build = [&](std::shared_ptr<xtream::XtreamClient> client, ConnectingSplash *) -> startup::Window * {
        windows.push_back(std::make_unique<StubWindow>());
        windows.back()->client = QJsonArray{client->host(), client->username()};
        return windows.back().get();
    };
    const std::optional<startup::Result> result = startup::ensureActiveProfile(cfg, build);
    timer.stop();

    QJsonObject out{{QLatin1String("steps_left"), steps.size()}, {QLatin1String("trace"), trace}, {QLatin1String("result"), QJsonValue()}};
    if (!windows.empty()) {
        const StubWindow &window = *windows.front();
        out.insert(QLatin1String("window"), QJsonObject{{QLatin1String("built"), static_cast<int>(windows.size())},
                                                        {QLatin1String("client"), window.client},
                                                        {QLatin1String("closed"), window.closed},
                                                        {QLatin1String("adopted"), window.adopted}});
    }
    if (result) {
        ConnectingSplash *splash = result->splash;
        out.insert(QLatin1String("result"),
                   QJsonObject{{QLatin1String("user_info"), result->userInfo ? QJsonValue(*result->userInfo) : QJsonValue()},
                               {QLatin1String("splash"), QJsonObject{{QLatin1String("title"), splash->findChild<QLabel *>(QStringLiteral("SplashTitle"))->text()},
                                                                     {QLatin1String("host"), splash->findChild<QLabel *>(QStringLiteral("SplashHost"))->text()},
                                                                     {QLatin1String("status"), splash->findChild<QLabel *>(QStringLiteral("SplashStatus"))->text()},
                                                                     {QLatin1String("shown"), splash->isVisible()}}}});
    }
    out.insert(QLatin1String("disk"), diskState());
    QFile traceFile(QString::fromLocal8Bit(argv[3]));
    if (!traceFile.open(QIODevice::WriteOnly))
        return 2;
    traceFile.write(QJsonDocument(out).toJson());
    traceFile.close();
    fflush(nullptr);
    TerminateProcess(GetCurrentProcess(), 0);
    return 0;
}
