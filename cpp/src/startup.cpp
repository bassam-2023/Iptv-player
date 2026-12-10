#include "startup.h"

#include "logging.h"
#include "perf_trace.h"
#include "ui/dialogs.h"
#include "ui/login.h"
#include "ui/workers.h"

#include <QEventLoop>
#include <QUrl>

#include <stdexcept>

namespace startup {

namespace {

// Startup's sign-in probe: short and bounded, because the user is watching a splash, and an unreachable provider is handled by the
// main window's network banner anyway.
const xtream::XtreamClient::Timeout kStartupAuthTimeout{4.0, 10.0};

enum class Outcome { Ok, Auth, Inactive, Net, Skip };

// The sign-in, off the GUI thread while the splash animates. Between start and wait() the GUI thread is free for other work.
class SignIn : public QObject {
public:
    SignIn(std::shared_ptr<xtream::XtreamClient> client, ConnectingSplash *splash)
    {
        connect(splash, &ConnectingSplash::skipRequested, this, [this] { finish(Outcome::Skip); });
        splash->setStatus(QStringLiteral("Signing in…"));
        workers::runAsync(
            this, [client] { return client->authenticate(kStartupAuthTimeout); },
            [this](const QJsonObject &info) {
                m_info = info;
                finish(Outcome::Ok);
            },
            [this](const std::exception_ptr &error) {
                m_error = error;
                try {
                    std::rethrow_exception(error);
                } catch (const xtream::AccountInactiveError &) {
                    finish(Outcome::Inactive);
                } catch (const xtream::AuthError &) {
                    finish(Outcome::Auth);
                } catch (...) {  // unreachable, a server error or anything else: start anyway
                    finish(Outcome::Net);
                }
            });
    }

    Outcome wait()
    {
        if (!m_outcome)
            m_loop.exec();
        return *m_outcome;
    }
    const QJsonObject &info() const { return m_info; }
    const std::exception_ptr &error() const { return m_error; }

private:
    void finish(Outcome outcome)
    {
        if (!m_outcome) {
            perf_trace::mark("signin_answer");
            m_outcome = outcome;
            m_loop.quit();
        }
    }

    QEventLoop m_loop;
    std::optional<Outcome> m_outcome;
    QJsonObject m_info;
    std::exception_ptr m_error;
};

// Settings failing to save must not stop the app launching.
void activateProfile(config::Config &cfg, const config::Profile &profile)
{
    cfg.xtream.host = profile.host;
    cfg.xtream.username = profile.username;
    cfg.xtream.password = profile.password;
    cfg.state.activeProfile = profile.name;
    if (!config::saveConfig(cfg))
        qCCritical(lcMain) << "Couldn't save settings.";
}

// Swaps the profile at index for the edited one and persists. Keeps the nickname unique and, when it changed, moves the profile's
// favorites, history and resume points to the new name, since they're stored per nickname. Returns the stored profile.
config::Profile replaceProfile(QList<config::Profile> &profiles, qsizetype index, config::Profile edited)
{
    QStringList others;
    for (qsizetype i = 0; i < profiles.size(); ++i)
        if (i != index)
            others << profiles.at(i).name;
    edited.name = uniqueProfileName(edited.name, others);
    const QString oldName = profiles.at(index).name;
    profiles[index] = edited;
    // profiles.json first: only once the new nickname is on disk may the data stored by nickname move to it.
    if (config::saveProfiles(profiles)) {
        if (edited.name != oldName && !config::renameProfileData(oldName, edited.name))
            qCWarning(lcMain).noquote() << QStringLiteral("Couldn't move saved data from '%1' to '%2'").arg(oldName, edited.name);
    } else {
        // Keep the fixed credentials for this session, but under the old nickname, so the data still stored by it stays attached.
        qCWarning(lcMain) << "Couldn't save the fixed profile to profiles.json";
        edited.name = oldName;
        profiles[index] = edited;
    }
    return edited;
}

// A hidden test run has nobody to answer a dialog, and shows none.
int runProfileDialog(ProfileDialog &dialog)
{
    if (perf_trace::hidden()) {
        qCWarning(lcMain).noquote() << "Dialog not shown in a hidden run:" << dialog.windowTitle();
        return QDialog::Rejected;
    }
    return dialog.exec();
}

QString describe(const std::exception_ptr &error)
{
    try {
        std::rethrow_exception(error);
    } catch (const std::exception &e) {
        return QString::fromUtf8(e.what());
    } catch (...) {
        return {};
    }
}

}  // namespace

QString uniqueProfileName(const QString &name, const QStringList &taken)
{
    if (!taken.contains(name))
        return name;
    int i = 2;
    while (taken.contains(QStringLiteral("%1 (%2)").arg(name, QString::number(i))))
        ++i;
    return QStringLiteral("%1 (%2)").arg(name, QString::number(i));
}

namespace {
bool g_realProviders = false;
}

void allowRealProviders()
{
    g_realProviders = true;
}

bool realProvidersAllowed()
{
    // A hidden run is a test or a bench, whatever started it and however: never a real account, never audible.
    return g_realProviders && !perf_trace::hidden();
}

std::optional<QString> refusedHost(const QString &host)
{
    if (realProvidersAllowed())
        return std::nullopt;
    const QString name = QUrl(xtream::XtreamClient::normalizeHost(host)).host();
    if (name == QLatin1String("127.0.0.1") || name == QLatin1String("localhost"))
        return std::nullopt;
    return QStringLiteral("This build only runs against the local stand-in provider, never a real account.");
}

bool earlyWindow()
{
    static const bool on = qEnvironmentVariable("IPTV_EARLY_WINDOW") != QLatin1String("0");
    return on;
}

bool glPreload()
{
    static const bool on = qEnvironmentVariable("IPTV_GL_PRELOAD") != QLatin1String("0");
    return on;
}

std::optional<Result> ensureActiveProfile(config::Config &cfg, const BuildWindow &buildWindow)
{
    QList<config::Profile> profiles = config::bootstrapProfiles(cfg);
    const config::Profile *found = config::getActiveProfile(profiles, cfg);
    qsizetype activeIndex = found ? found - profiles.constData() : -1;

    std::optional<QJsonObject> userInfo;
    config::Profile active;
    if (activeIndex < 0) {
        ProfileDialog dialog(nullptr, std::nullopt, QStringLiteral("Add your IPTV profile"));
        if (runProfileDialog(dialog) != QDialog::Accepted)
            return std::nullopt;
        active = *dialog.profile();
        profiles.append(active);
        activeIndex = profiles.size() - 1;
        config::saveProfiles(profiles);
        userInfo = dialog.userInfo();
    } else {
        active = profiles.at(activeIndex);
    }
    if (const std::optional<QString> refusal = refusedHost(active.host))
        throw std::runtime_error(refusal->toStdString());

    activateProfile(cfg, active);
    auto client = std::make_shared<xtream::XtreamClient>(active.host, active.username, active.password);
    auto *splash = new ConnectingSplash(active.name, client->displayHost());
    perf_trace::hide(splash);
    splash->showCentered();
    perf_trace::mark("splash_shown");
    const auto buildGuarded = [&] {
        try {
            return buildWindow(client, splash);
        } catch (...) {
            splash->dismiss();
            throw;
        }
    };
    if (userInfo)  // already validated in the dialog
        return Result{userInfo, splash, buildGuarded(), client};

    SignIn signIn(client, splash);
    Window *window = buildGuarded();
    if (earlyWindow()) {
        window->showEarly();
        splash->raise();  // its Skip link stays reachable
    }
    const Outcome outcome = signIn.wait();
    if (outcome == Outcome::Ok)
        return Result{signIn.info(), splash, window, client};
    if (outcome == Outcome::Skip) {
        qCInfo(lcMain) << "Startup sign-in skipped by the user; starting without it.";
        return Result{std::nullopt, splash, window, client};
    }
    if (outcome == Outcome::Net) {
        qCWarning(lcMain).noquote() << "Startup auth could not reach server:" << describe(signIn.error());
        return Result{std::nullopt, splash, window, client};
    }

    splash->hide();
    window->hideForDialog();
    bool cancelQuits = true;
    if (outcome == Outcome::Inactive) {
        // The login is right; the subscription isn't active. A password form would only make the user retype correct details, so
        // explain instead, and still start: they may want another playlist, or to renew.
        const std::optional<QString> choice = dialogs::choose(nullptr, QStringLiteral("Subscription problem"), QStringLiteral("“%1” can't play right now").arg(active.name),
                                                              {{QStringLiteral("Edit login…"), QStringLiteral("edit"), QStringLiteral("secondary")},
                                                               {QStringLiteral("Continue"), QStringLiteral("continue"), QStringLiteral("primary")}},
                                                              QStringLiteral("warning"), describe(signIn.error()), QStringLiteral("continue"));
        if (choice != QLatin1String("edit")) {
            splash->showCentered();
            return Result{std::nullopt, splash, window, client};
        }
        cancelQuits = false;
    }

    ProfileDialog dialog(nullptr, active, QStringLiteral("Fix profile"), QStringLiteral("Couldn't sign in to “%1”. Check the details below.").arg(active.name));
    dialog.showError(signIn.error());  // the exception: also outlines the culprit field
    if (runProfileDialog(dialog) != QDialog::Accepted) {
        if (cancelQuits) {
            window->closeUnshown();
            splash->dismiss();
            return std::nullopt;
        }
        splash->showCentered();
        return Result{std::nullopt, splash, window, client};
    }
    const config::Profile fixed = replaceProfile(profiles, activeIndex, *dialog.profile());
    activateProfile(cfg, fixed);
    auto fixedClient = std::make_shared<xtream::XtreamClient>(fixed.host, fixed.username, fixed.password);
    // The window was built for the old login; it switches to the fixed one, and closes the old client once its calls have ended.
    window->adoptFixedProfile(profiles, fixed, fixedClient, dialog.userInfo());
    splash->setTarget(fixed.name, fixedClient->displayHost());
    splash->showCentered();
    return Result{dialog.userInfo(), splash, window, fixedClient};
}

}  // namespace startup
