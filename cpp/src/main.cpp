// The application's entry point. Logging, crash handling, the theme, the single-instance guard,
// libmpv, sign-in behind a splash while the window builds, and the first show.
//
// A normal start is the normal app: the user's provider, the user's mute setting. A hidden run (IPTV_PERF_HIDDEN=1, what every test
// and bench sets) only talks to the local stand-in and is never audible, whatever its arguments. --real-provider, which the beta's
// shortcut still passes, is accepted and changes nothing.

#include "config.h"
#include "crash_handler.h"
#include "logging.h"
#include "perf_trace.h"
#include "player/mpv_api.h"
#include "startup.h"
#include "ui/dialogs.h"
#include "ui/login.h"
#include "ui/motion.h"
#include "ui/main_window.h"
#include "ui/theme.h"
#include "ui/workers.h"
#include "xtream/client.h"

#include <QApplication>
#include <QDir>
#include <QFile>
#include <QIcon>
#include <QJsonDocument>
#include <QJsonObject>
#include <QMessageBox>
#include <QSharedMemory>
#include <QWindow>

#include <windows.h>

#include <shobjidl.h>

#include <memory>
#include <optional>
#include <stdexcept>
#include <thread>

namespace {

const auto kLibmpvHelp = QStringLiteral(
    "libmpv could not be loaded.\n\nThis app needs libmpv-2.dll next to it. Reinstalling IPTV Player puts it back.\n\nDetails: %1");

int fatal(const QString &message)
{
    qCCritical(lcMain).noquote() << message;
    if (!perf_trace::hidden())
        QMessageBox::critical(nullptr, QStringLiteral("IPTV Player"), message);
    return 1;
}

// An explicit AppUserModelID, so Windows shows our taskbar icon. Must run before any window exists.
void setWindowsAppId()
{
    SetCurrentProcessExplicitAppUserModelID(L"IPTVPlayer.Personal.1");
}

// A hidden diagnostic: libmpv loads in this build and the design's fonts shipped, then exit. Validates packaged installs
// without showing any UI.
int selftest(int argc, char **argv)
{
    QCoreApplication core(argc, argv);
    QString why;
    if (!loadMpvApi(QCoreApplication::applicationDirPath() + QLatin1String("/libmpv-2.dll"), &why)) {
        qCCritical(lcMain).noquote() << "selftest: libmpv FAILED to load:" << why;
        return 2;
    }
    qCInfo(lcMain) << "selftest: libmpv loaded OK";
    const QStringList fonts = QDir(theme::assetsDir() + QStringLiteral("/fonts")).entryList({QStringLiteral("*.ttf"), QStringLiteral("*.otf")}, QDir::Files);
    if (fonts.isEmpty()) {
        qCCritical(lcMain) << "selftest: no bundled fonts found";
        return 3;
    }
    qCInfo(lcMain).noquote() << QStringLiteral("selftest: %1 bundled fonts OK").arg(fonts.size());
    return 0;
}

// Loads the OpenGL driver on a side thread while Qt starts, with a throwaway WGL context on a hidden dummy window, so the window's
// first real context finds the vendor driver already in: measured about 55 ms off the window and the first frame.
void preloadGlDriver()
{
    perf_trace::mark("gl_preload_start");
    HMODULE gl = LoadLibraryW(L"opengl32.dll");
    if (!gl)
        return;
    using CreateContext = HGLRC(WINAPI *)(HDC);
    using MakeCurrent = BOOL(WINAPI *)(HDC, HGLRC);
    using DeleteContext = BOOL(WINAPI *)(HGLRC);
    const auto create = reinterpret_cast<CreateContext>(GetProcAddress(gl, "wglCreateContext"));
    const auto makeCurrent = reinterpret_cast<MakeCurrent>(GetProcAddress(gl, "wglMakeCurrent"));
    const auto remove = reinterpret_cast<DeleteContext>(GetProcAddress(gl, "wglDeleteContext"));
    if (!create || !makeCurrent || !remove)
        return;
    WNDCLASSW wc{};
    wc.style = CS_OWNDC;
    wc.lpfnWndProc = DefWindowProcW;
    wc.hInstance = GetModuleHandleW(nullptr);
    wc.lpszClassName = L"IPTVPlayerGlPreload";
    RegisterClassW(&wc);
    HWND hwnd = CreateWindowExW(0, wc.lpszClassName, L"", WS_POPUP, 0, 0, 1, 1, nullptr, nullptr, wc.hInstance, nullptr);  // never shown
    if (!hwnd)
        return;
    HDC dc = GetDC(hwnd);
    PIXELFORMATDESCRIPTOR pfd{};
    pfd.nSize = sizeof(pfd);
    pfd.nVersion = 1;
    pfd.dwFlags = PFD_DRAW_TO_WINDOW | PFD_SUPPORT_OPENGL | PFD_DOUBLEBUFFER;
    pfd.iPixelType = PFD_TYPE_RGBA;
    pfd.cColorBits = 32;
    pfd.cDepthBits = 24;
    pfd.cStencilBits = 8;
    const int format = ChoosePixelFormat(dc, &pfd);
    if (format && SetPixelFormat(dc, format, &pfd)) {
        if (HGLRC ctx = create(dc)) {
            makeCurrent(dc, ctx);
            makeCurrent(nullptr, nullptr);
            remove(ctx);
        }
    }
    ReleaseDC(hwnd, dc);
    DestroyWindow(hwnd);
    UnregisterClassW(wc.lpszClassName, wc.hInstance);
    perf_trace::mark("gl_preload_end");
}

// Traced runs only: marks the main window's first expose and first painted widget, which split the first show into its parts.
class FirstShowMarks : public QObject {
public:
    FirstShowMarks(QWidget *window, QObject *parent) : QObject(parent), m_window(window) {}

protected:
    bool eventFilter(QObject *object, QEvent *event) override
    {
        if (event->type() == QEvent::Expose && object->isWindowType() && static_cast<QObject *>(m_window->windowHandle()) == object)
            perf_trace::mark("mw_expose");
        else if (event->type() == QEvent::PlatformSurface && object->isWindowType() && static_cast<QObject *>(m_window->windowHandle()) == object)
            perf_trace::mark("mw_surface_event");
        else if (event->type() == QEvent::Paint && object->isWidgetType() && static_cast<QWidget *>(object)->window() == m_window)
            perf_trace::mark("mw_first_paint");
        return false;
    }

private:
    QWidget *m_window;
};

}  // namespace

int main(int argc, char **argv)
{
    perf_trace::mark("main_start");
    // Joined on every way out of main, so the process never exits with the driver half loaded. Not for the selftest, which shows nothing,
    // nor with IPTV_GL_PRELOAD=0.
    struct Joined {
        std::thread thread;
        ~Joined()
        {
            if (thread.joinable())
                thread.join();
        }
    } glPreload{(argc > 1 && qstrcmp(argv[1], "--selftest") == 0) || !startup::glPreload() ? std::thread() : std::thread(preloadGlDriver)};
    if (perf_trace::hidden())
        SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX | SEM_NOOPENFILEERRORBOX);
    applog::setup();
    crash_handler::install(applog::logDir());
    setWindowsAppId();
    QCoreApplication::setAttribute(Qt::AA_ShareOpenGLContexts);  // before QApplication: the mpv render API needs it

    if (argc > 1 && qstrcmp(argv[1], "--selftest") == 0)
        return selftest(argc, argv);

    QApplication app(argc, argv);
    perf_trace::mark("qt_app");
    app.setApplicationName(QStringLiteral("IPTV Player"));
    app.setApplicationDisplayName(QStringLiteral("IPTV Player"));
    qCInfo(lcMain).noquote() << QStringLiteral("IPTV Player %1 starting (Qt %2). Log: %3")
                                    .arg(QStringLiteral(IPTV_VERSION), QString::fromLatin1(qVersion()), applog::logFilePath());
    const QString assets = theme::assetsDir();
    app.setWindowIcon(QIcon(assets + QLatin1String("/app.ico")));

    // Config first: the saved accent must be in place before the stylesheet applies and before any widget reads it.
    config::Config cfg = config::loadConfig();
    perf_trace::mark("config_loaded");
    theme::setAccent(QString::fromLatin1(theme::DEFAULT_ACCENT));  // fixed: Settings no longer offers others
    theme::applyTheme(&app);
    perf_trace::mark("theme_applied");
    // A hidden run is a test or a bench: it talks to the local stand-in alone and is never audible (the stand-in's test stream is a
    // tone). realProvidersAllowed() stays false in one even if allowed. Any other start is the user's. --real-provider is ignored.
    if (!perf_trace::hidden())
        startup::allowRealProviders();
    if (!startup::realProvidersAllowed())
        cfg.player.mute = true;

    // The account allows only one stream at a time (max_connections=1 on this panel), so a second instance would fight for the
    // connection and break playback. On Windows the segment is released when the process dies, so there's no stale lock.
    QSharedMemory single(QStringLiteral("IPTVPlayer-single-instance-v1"));
    if (!single.create(1)) {
        if (single.error() == QSharedMemory::AlreadyExists) {
            qCWarning(lcMain) << "Already running.";
            dialogs::message(nullptr, QStringLiteral("IPTV Player is already running"),
                             QStringLiteral("IPTV Player is already open.\n\nYour account allows only one stream at a time, so a second window "
                                            "would fight for the connection and break playback. Use the window that's already open."),
                             QStringLiteral("warning"));
            return 0;
        }
        qCWarning(lcMain).noquote() << "Single-instance check inconclusive:" << single.errorString();
    }

    MainWindow *window = nullptr;
    QString error;
    if (!loadMpvApi(QCoreApplication::applicationDirPath() + QLatin1String("/libmpv-2.dll"), &error))
        return fatal(kLibmpvHelp.arg(error));
    perf_trace::mark("mpv_loaded");

    // Startup shows a splash and dialogs before the main window exists: closing one must not count as the last window closed.
    app.setQuitOnLastWindowClosed(false);

    const startup::BuildWindow buildWindow = [&](std::shared_ptr<xtream::XtreamClient> client, ConnectingSplash *) -> startup::Window * {
        perf_trace::mark("mw_imported");
        window = new MainWindow(&cfg, std::move(client));
        perf_trace::mark("mw_built");
        if (perf_trace::enabled())
            app.installEventFilter(new FirstShowMarks(window, &app));
        return window;
    };

    std::optional<startup::Result> result;
    try {
        result = startup::ensureActiveProfile(cfg, buildWindow);
    } catch (const std::exception &e) {
        return fatal(QStringLiteral("Failed to start the player:\n%1\n\nLog file: %2").arg(QString::fromUtf8(e.what()), applog::logFilePath()));
    }
    if (!result)
        return 0;
    perf_trace::mark("signed_in");
    window->setAccountInfo(result->userInfo);

    window->showForStart();
    window->startAfterSignIn();
    result->splash->dismiss();
    app.setQuitOnLastWindowClosed(true);
    const int rc = app.exec();

    motion::frameClock()->shutdown();
    if (result->client)
        result->client->close();
    workers::shutdown(1000);
    return rc;
}
