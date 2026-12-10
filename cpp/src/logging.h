#pragma once
// The app's logging: a rotating iptv.log in the same folder and
// format, with credentials masked in every line.

#include <QLoggingCategory>
#include <QString>

Q_DECLARE_LOGGING_CATEGORY(lcMain)        // iptv_player
Q_DECLARE_LOGGING_CATEGORY(lcConfig)      // iptv_player.config
Q_DECLARE_LOGGING_CATEGORY(lcXtream)      // iptv_player.xtream.client
Q_DECLARE_LOGGING_CATEGORY(lcImageCache)  // iptv_player.ui.image_cache
Q_DECLARE_LOGGING_CATEGORY(lcController)  // iptv_player.player.controller
Q_DECLARE_LOGGING_CATEGORY(lcWatchdog)    // iptv_player.player.watchdog
Q_DECLARE_LOGGING_CATEGORY(lcGlWidget)    // iptv_player.player.gl_widget
Q_DECLARE_LOGGING_CATEGORY(lcMpv)         // mpv

namespace applog {

inline constexpr auto kLogFilename = "iptv.log";
inline constexpr auto kCrashFilename = "crash.log";

// Windows: %LOCALAPPDATA%\IPTVPlayer\logs, falling back to the temp dir if that can't be made.
QString logDir();
QString logFilePath();
void setup();  // installs the handler; lines before this go nowhere

}  // namespace applog
