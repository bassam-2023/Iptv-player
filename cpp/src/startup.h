#pragma once
// Startup's sign-in: pick or create the active profile, validate it and build the main window,
// with a way out to fix a login that no longer works. It lives apart from main() so a test can drive it.

#include "config.h"
#include "xtream/client.h"

#include <QJsonObject>
#include <QList>

#include <functional>
#include <memory>
#include <optional>

class ConnectingSplash;

namespace startup {

// What startup needs from the main window.
class Window {
public:
    virtual ~Window() = default;
    virtual void closeUnshown() = 0;  // never shown: frees mpv, saves nothing new
    // The startup sign-in failed while this window was being built, and the user fixed the profile.
    virtual void adoptFixedProfile(const QList<config::Profile> &profiles, const config::Profile &profile, std::shared_ptr<xtream::XtreamClient> client,
                                   const std::optional<QJsonObject> &userInfo) = 0;
    // Shown as soon as it's built, before the sign-in answers, holding back what needs the answer (the last channel); hidden again
    // before a sign-in dialog, so it's never usable behind one.
    virtual void showEarly() {}
    virtual void hideForDialog() {}
};

// The window shows before the sign-in answer. On by default; IPTV_EARLY_WINDOW=0 turns it off (the switch goes once it's confirmed).
bool earlyWindow();

// The OpenGL driver loads on a side thread while Qt starts. On by default; IPTV_GL_PRELOAD=0 turns it off (the switch goes once it's
// confirmed).
bool glPreload();

using BuildWindow = std::function<Window *(std::shared_ptr<xtream::XtreamClient> client, ConnectingSplash *splash)>;

struct Result {
    std::optional<QJsonObject> userInfo;  // nothing when sign-in didn't complete
    ConnectingSplash *splash = nullptr;   // still visible: the caller closes it once the main window is up
    Window *window = nullptr;
    std::shared_ptr<xtream::XtreamClient> client;
};

// Migrates a single legacy account into a profile, prompts for a first profile if none exist, and on a sign-in failure lets the
// user fix that profile. The sign-in runs off the GUI thread behind a small "Connecting to..." splash, and the window is built
// during that round trip instead of after it: it starts no playback before it's shown, whatever the outcome. Network errors
// aren't fatal: the app starts anyway and the main window shows its network banner.
//
// Returns nothing if the user cancels first-run setup or the fix. Errors from buildWindow propagate.
std::optional<Result> ensureActiveProfile(config::Config &cfg, const BuildWindow &buildWindow);

// name, or "name (2)", "name (3)" and so on: favorites and history are stored per nickname.
QString uniqueProfileName(const QString &name, const QStringList &taken);

// Keeps tests off real accounts: an account allows one connection. Only the app's own main() calls allowRealProviders(), and only
// when it isn't a hidden run (IPTV_PERF_HIDDEN=1). Until then, and always in a hidden run, any host but 127.0.0.1 and localhost is
// refused and the player is muted, so iptv_tests, iptv_bench and every scripted start of the exe stay on the local stand-in.
// refusedHost says why host is refused, or nothing.
std::optional<QString> refusedHost(const QString &host);
void allowRealProviders();
bool realProvidersAllowed();  // false in a hidden run, whatever was allowed

}  // namespace startup
