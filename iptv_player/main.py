"""Application entry point.

Bootstraps the Qt app with shared OpenGL contexts (required for the mpv render
API + QOpenGLWidget), makes libmpv loadable, validates login, and shows the
main window.

Run with::

    python -m iptv_player.main      # from the project root
    python run.py                   # convenience wrapper
"""

from __future__ import annotations

import faulthandler
import logging
import os
import sys
import tempfile
import threading
import traceback
from logging.handlers import RotatingFileHandler

# AA_ShareOpenGLContexts MUST be set before QApplication is constructed.
from PySide6.QtCore import (
    QCoreApplication,
    QEventLoop,
    QSharedMemory,
    Qt,
    QTimer,
    QtMsgType,
    qInstallMessageHandler,
)
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)

log = logging.getLogger("iptv_player")

LOG_FILENAME = "iptv.log"
CRASH_FILENAME = "crash.log"
_LOG_BYTES = 1_000_000
_LOG_BACKUPS = 3
_MAX_CRASH_DIALOGS = 3  # per session; later unhandled errors are only logged

_crash_file = None  # kept open for faulthandler (it writes from a signal handler)
_crash_dialogs = 0
_crash_dialog_open = False


def _resource_dir() -> str:
    """Directory holding bundled resources (PyInstaller _MEIPASS when frozen)."""
    if getattr(sys, "frozen", False):
        return getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def _app_icon_path() -> str | None:
    """Locate app.ico in dev or frozen layouts; None if not found."""
    candidates = [
        os.path.join(_resource_dir(), "iptv_player", "resources", "app.ico"),
        os.path.join(_resource_dir(), "resources", "app.ico"),
        os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "resources", "app.ico"
        ),
    ]
    for candidate in candidates:
        if os.path.exists(candidate):
            return candidate
    return None

_MPV_LEVELS = {
    "fatal": logging.CRITICAL,
    "error": logging.ERROR,
    "warn": logging.WARNING,
    "info": logging.INFO,
    "status": logging.INFO,
    "v": logging.DEBUG,
    "debug": logging.DEBUG,
    "trace": logging.DEBUG,
}


def _log_dir_candidates() -> list[str]:
    if sys.platform.startswith("win"):
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or ""
    else:
        base = os.environ.get("XDG_STATE_HOME") or os.path.join(
            os.path.expanduser("~"), ".local", "state"
        )
    out = [os.path.join(base, "IPTVPlayer", "logs")] if base else []
    out.append(os.path.join(tempfile.gettempdir(), "IPTVPlayer", "logs"))
    return out


def log_dir() -> str:
    """Directory holding ``iptv.log`` (+ rotations) and ``crash.log``.

    Windows: ``%LOCALAPPDATA%\\IPTVPlayer\\logs`` (machine-local, not roamed).
    Falls back to the temp dir if that can't be created.
    """
    for path in _log_dir_candidates():
        try:
            os.makedirs(path, exist_ok=True)
            return path
        except OSError:
            continue
    return tempfile.gettempdir()


def log_file_path() -> str:
    return os.path.join(log_dir(), LOG_FILENAME)


def open_log_folder() -> None:
    """Reveal the log folder in the OS file browser (for a Settings/Help link)."""
    path = log_dir()
    try:
        if sys.platform.startswith("win"):
            os.startfile(path)  # noqa: S606 - opening our own folder
        else:
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices

            QDesktopServices.openUrl(QUrl.fromLocalFile(path))
    except Exception:  # noqa: BLE001 - nothing useful to do on failure
        log.warning("Couldn't open the log folder %s", path, exc_info=True)


class _RedactingFormatter(logging.Formatter):
    """Masks Xtream credentials (``password=…``, ``/live/<user>/<pass>/``) in
    every formatted line, tracebacks included — mpv and requests both log
    full stream/API URLs."""

    def format(self, record: logging.LogRecord) -> str:
        from .xtream.client import redact

        return redact(super().format(record))


def _setup_logging() -> None:
    """Log to a rotating file always, and to stderr when there is one.

    The windowed build (PyInstaller ``console=False``) and pythonw have
    ``sys.stderr is None``: a StreamHandler there silently drops everything,
    so the file is the only record of what happened.
    """
    # Make the console UTF-8 tolerant so non-ASCII glyphs in messages (—, ⚠, …)
    # don't garble or raise UnicodeEncodeError on a Windows cp1252 console.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
        except (AttributeError, ValueError):
            pass

    level_name = os.environ.get("IPTV_LOG_LEVEL", "INFO").upper()
    level = getattr(logging, level_name, logging.INFO)
    root = logging.getLogger()
    root.setLevel(level)

    if sys.stderr is not None:
        console = logging.StreamHandler(sys.stderr)
        console.setFormatter(_RedactingFormatter(
            "%(asctime)s %(levelname)-7s %(name)s: %(message)s", datefmt="%H:%M:%S"
        ))
        root.addHandler(console)

    try:
        fh = RotatingFileHandler(
            log_file_path(),
            maxBytes=_LOG_BYTES,
            backupCount=_LOG_BACKUPS,
            encoding="utf-8",
            delay=True,
        )
        fh.setFormatter(_RedactingFormatter(
            "%(asctime)s %(levelname)-7s [%(threadName)s] %(name)s: %(message)s"
        ))
        root.addHandler(fh)
    except OSError as exc:  # pragma: no cover - read-only profile etc.
        if sys.stderr is not None:
            print(f"IPTV Player: file logging disabled ({exc})", file=sys.stderr)

    # Native crashes (libmpv / Qt / GL driver) never reach Python's excepthook;
    # faulthandler at least leaves the crashing thread's Python stack behind.
    #
    # all_threads MUST stay False on Windows: libmpv's LuaJIT scripts raise
    # SEH exception 0xE24C4A02 as routine control flow (several per channel
    # load), and faulthandler's vectored handler reports every such exception.
    # With all_threads=True it walks the frames of all *running* Python
    # threads without the GIL; that race faulted inside faulthandler itself
    # and killed the app on channel switches. Lua threads have no Python
    # frames, so a current-thread dump there is just a harmless header line.
    global _crash_file
    try:
        crash_path = os.path.join(log_dir(), CRASH_FILENAME)
        try:
            # Those benign headers accumulate; start fresh once it's big.
            if os.path.getsize(crash_path) > _LOG_BYTES:
                os.remove(crash_path)
        except OSError:
            pass
        _crash_file = open(  # noqa: SIM115 - must stay open for the process
            crash_path, "a", encoding="utf-8"
        )
        faulthandler.enable(file=_crash_file, all_threads=sys.platform != "win32")
    except (OSError, RuntimeError, ValueError):
        pass

    sys.excepthook = _excepthook
    threading.excepthook = _thread_excepthook
    _install_qt_message_handler()


def _log_banner() -> None:
    from PySide6 import __version__ as pyside_version

    from . import __version__

    log.info(
        "IPTV Player %s starting (python %s, PySide6 %s, frozen=%s, %s). Log: %s",
        __version__,
        sys.version.split()[0],
        pyside_version,
        getattr(sys, "frozen", False),
        sys.platform,
        log_file_path(),
    )


def _install_qt_message_handler() -> None:
    """Route Qt's own warnings (QSS parse errors, GL, platform plugin) into
    the log instead of a stderr that may not exist."""
    qlog = logging.getLogger("qt")
    levels = {
        QtMsgType.QtDebugMsg: logging.DEBUG,
        QtMsgType.QtInfoMsg: logging.INFO,
        QtMsgType.QtWarningMsg: logging.WARNING,
        QtMsgType.QtCriticalMsg: logging.ERROR,
        QtMsgType.QtFatalMsg: logging.CRITICAL,
    }

    def handler(mode, _context, message) -> None:
        qlog.log(levels.get(mode, logging.WARNING), "%s", message)

    qInstallMessageHandler(handler)


def _excepthook(exc_type, exc, tb) -> None:
    """Last-chance handler: PySide routes exceptions escaping a slot or an
    event override here. Log it, tell the user (at most a few times), and
    keep the app running instead of letting it vanish."""
    if issubclass(exc_type, KeyboardInterrupt):
        sys.__excepthook__(exc_type, exc, tb)
        return
    log.critical("Unhandled exception", exc_info=(exc_type, exc, tb))
    if threading.current_thread() is not threading.main_thread():
        return
    if QApplication.instance() is None:
        return
    from .xtream.client import redact

    details = redact("".join(traceback.format_exception(exc_type, exc, tb)))
    # Deferred: showing a modal from inside a paint/event handler re-enters it.
    QTimer.singleShot(0, lambda: _show_crash_dialog(details))


def _thread_excepthook(args) -> None:
    if args.exc_type is SystemExit:
        return
    log.critical(
        "Unhandled exception in thread %s",
        getattr(args.thread, "name", "?"),
        exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
    )


def _show_crash_dialog(details: str) -> None:
    global _crash_dialogs, _crash_dialog_open
    if _crash_dialog_open or _crash_dialogs >= _MAX_CRASH_DIALOGS:
        return
    _crash_dialogs += 1
    _crash_dialog_open = True
    try:
        box = QMessageBox(QApplication.activeWindow())
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("IPTV Player")
        box.setText("Something went wrong")
        box.setInformativeText(
            "IPTV Player hit an unexpected problem but is still running. "
            "If something stops working, restart the app.\n\n"
            f"Details were saved to:\n{log_file_path()}"
        )
        box.setDetailedText(details)
        open_btn = box.addButton("Open log folder", QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Ok)
        box.exec()
        if box.clickedButton() is open_btn:
            open_log_folder()
    except Exception:  # noqa: BLE001 - never let the reporter itself crash
        log.debug("Crash dialog failed.", exc_info=True)
    finally:
        _crash_dialog_open = False


def _prepare_libmpv() -> None:
    """Make libmpv-2.dll discoverable on Windows (app dir, project root, ./libmpv).

    Python 3.8+ no longer searches PATH for ctypes DLLs, so we register explicit
    DLL directories. python-mpv loads libmpv at import time.
    """
    if not sys.platform.startswith("win"):
        return
    pkg_dir = os.path.dirname(os.path.abspath(__file__))
    candidates = [
        pkg_dir,
        os.path.dirname(pkg_dir),  # project root (dev)
        os.path.join(pkg_dir, "libmpv"),
        os.path.join(os.path.dirname(pkg_dir), "libmpv"),
    ]
    if getattr(sys, "frozen", False):
        # PyInstaller: the bundled libmpv-2.dll lives next to the exe and/or in
        # the _MEIPASS / _internal payload dir.
        exe_dir = os.path.dirname(sys.executable)
        meipass = getattr(sys, "_MEIPASS", exe_dir)
        candidates = [
            exe_dir,
            meipass,
            os.path.join(exe_dir, "_internal"),
            os.path.join(meipass, "iptv_player"),
        ] + candidates
    existing = [d for d in candidates if os.path.isdir(d)]
    for directory in existing:
        try:
            os.add_dll_directory(directory)
        except (OSError, AttributeError):
            pass
    os.environ["PATH"] = os.pathsep.join(existing + [os.environ.get("PATH", "")])


def _set_windows_app_id() -> None:
    """Set an explicit AppUserModelID so Windows shows our taskbar icon.

    Without this, a pythonw-launched app inherits Python's taskbar icon and
    groups under it. Must run before any window is created.
    """
    if sys.platform.startswith("win"):
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                "IPTVPlayer.Personal.1"
            )
        except Exception:  # pragma: no cover - non-fatal cosmetic
            pass


def _import_mpv():
    try:
        import mpv  # noqa: F401

        return mpv, None
    except (OSError, ImportError) as exc:
        return None, exc


def _make_mpv_log_handler():
    mlog = logging.getLogger("mpv")

    def handler(level: str, component: str, message: str) -> None:
        mlog.log(
            _MPV_LEVELS.get(level, logging.INFO),
            "[%s] %s",
            component,
            (message or "").strip(),
        )

    return handler


def _font_dir() -> str:
    """Bundled font folder (same place theme._load_fonts looks)."""
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "resources", "fonts")


def _bundled_fonts() -> list[str]:
    try:
        return [f for f in os.listdir(_font_dir()) if f.lower().endswith((".ttf", ".otf"))]
    except OSError:
        return []


def _fatal(message: str) -> None:
    log.error(message)
    try:
        QMessageBox.critical(None, "IPTV Player", message)
    except Exception:  # pragma: no cover - no display
        print(message, file=sys.stderr)


_LIBMPV_HELP = (
    "libmpv could not be loaded.\n\n"
    "This app needs libmpv-2.dll (a.k.a. mpv-2.dll). Download a libmpv build "
    "(e.g. from the mpv-player-windows 'libmpv' packages on SourceForge), then "
    "place libmpv-2.dll next to the app (the iptv_player folder or the project "
    "root, or a 'libmpv' subfolder), or anywhere on your PATH.\n\n"
    "Details: {error}"
)


# Startup sign-in probe: short, bounded (connect, read) timeouts — the user is
# watching a splash, and an unreachable provider is handled by the main
# window's network banner anyway.
_STARTUP_AUTH_TIMEOUT = (4.0, 10.0)


def _save_config_quietly(cfg) -> bool:
    """save_config that never takes startup down.

    config.save_config has historically re-raised OSError (locked/redirected
    %APPDATA%, full disk, AV holding the .tmp); newer versions return a bool.
    Handle both: a settings write failing must not stop the app launching.
    """
    from .config import save_config

    try:
        ok = save_config(cfg)
    except OSError as exc:
        log.error("Couldn't save settings: %s", exc)
        return False
    return ok is not False


def _unique_profile_name(name: str, taken: set[str]) -> str:
    """``name``, or ``name (2)``, ``name (3)`` … — same rule as the in-app
    profile editor (favorites and history are keyed by nickname)."""
    if name not in taken:
        return name
    i = 2
    while f"{name} ({i})" in taken:
        i += 1
    return f"{name} ({i})"


def _replace_profile(profiles: list, old, new):
    """Swap ``old`` for the edited ``new`` in ``profiles`` and persist.

    Mirrors MainWindow._edit_profile: keeps the nickname unique and, when it
    changed, moves the profile's favorites / history / resume points to the
    new name (they're stored per nickname). Returns the stored profile.
    """
    from .config import rename_profile_data, save_profiles

    idx = next((i for i, p in enumerate(profiles) if p is old), None)
    if idx is None:
        idx = next(
            (i for i, p in enumerate(profiles)
             if p.name == old.name and p.host == old.host),
            None,
        )
    others = {p.name for i, p in enumerate(profiles) if i != idx}
    new.name = _unique_profile_name(new.name, others)
    if idx is None:
        profiles.append(new)
        if not save_profiles(profiles):
            log.warning("Couldn't save the fixed profile to profiles.json")
        return new
    old_name = profiles[idx].name
    profiles[idx] = new
    # profiles.json first: only once the new nickname is on disk may the
    # per-profile data (favorites / history / resume points) move to it.
    if save_profiles(profiles):
        if new.name != old_name and not rename_profile_data(old_name, new.name):
            log.warning("Couldn't move saved data from %r to %r", old_name, new.name)
    else:
        # Keep the fixed credentials for this session, but under the old
        # nickname so the data still keyed by it stays attached.
        log.warning("Couldn't save the fixed profile to profiles.json")
        new.name = old_name
    return new


def _activate_profile(cfg, profile) -> None:
    """Make ``profile`` the configured account (in memory + best-effort disk)."""
    from .config import XtreamConfig

    cfg.xtream = XtreamConfig(profile.host, profile.username, profile.password)
    cfg.state.active_profile = profile.name
    _save_config_quietly(cfg)


def _authenticate_with_splash(client, splash) -> tuple[str, object]:
    """Sign in off the GUI thread while the splash animates.

    Returns ``(kind, value)``: ``("ok", user_info)``, ``("auth", AuthError)``,
    ``("inactive", AccountInactiveError)``, ``("net", XtreamError)`` or
    ``("skip", None)`` if the user chose not to wait.
    """
    from .ui.workers import run_async
    from .xtream import AccountInactiveError, AuthError

    loop = QEventLoop()
    outcome: list[tuple[str, object]] = []

    def finish(kind: str, value: object) -> None:
        if not outcome:
            outcome.append((kind, value))
            loop.quit()

    def on_error(exc: Exception) -> None:
        if isinstance(exc, AccountInactiveError):
            finish("inactive", exc)
        elif isinstance(exc, AuthError):
            finish("auth", exc)
        else:  # unreachable / server error / anything else: start anyway
            finish("net", exc)

    on_skip = lambda: finish("skip", None)  # noqa: E731
    splash.skip_requested.connect(on_skip)
    splash.set_status("Signing in…")
    run_async(
        client.authenticate,
        _STARTUP_AUTH_TIMEOUT,
        on_result=lambda info: finish("ok", info),
        on_error=on_error,
    )
    if not outcome:
        loop.exec()
    splash.skip_requested.disconnect(on_skip)
    return outcome[0]


def _ensure_active_profile(app: QApplication, cfg):
    """Pick (or create) the active profile, validate it, return
    ``(client, user_info, splash)``.

    Migrates a single legacy account into a profile, prompts for a first profile
    if none exist, and on a sign-in failure lets the user fix that profile. The
    sign-in runs off the GUI thread behind a small "Connecting to…" splash.
    Network errors are non-fatal (we start anyway; the main window shows its
    network banner). ``user_info`` is None when sign-in didn't complete. The
    returned splash is still visible — the caller closes it once the main
    window is up. Returns None if the user cancels first-run setup / the fix.
    """
    from .config import bootstrap_profiles, get_active_profile, save_profiles
    from .ui.login import ConnectingSplash, ProfileDialog
    from .xtream import XtreamClient

    profiles = bootstrap_profiles(cfg)
    active = get_active_profile(profiles, cfg)

    user_info = None
    if active is None:
        dlg = ProfileDialog(title="Add your IPTV profile")
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return None
        active = dlg.profile
        profiles.append(active)
        save_profiles(profiles)
        user_info = dlg.user_info

    _activate_profile(cfg, active)
    client = XtreamClient(active.host, active.username, active.password)
    splash = ConnectingSplash(active.name, client.display_host)
    splash.show_centered()
    if user_info is not None:
        return client, user_info, splash  # already validated in the dialog

    kind, value = _authenticate_with_splash(client, splash)
    if kind == "ok":
        return client, value, splash
    if kind == "skip":
        log.info("Startup sign-in skipped by the user; starting without it.")
        return client, None, splash
    if kind == "net":
        log.warning("Startup auth could not reach server: %s", value)
        return client, None, splash

    splash.hide()
    if kind == "inactive":
        # The login is right; the subscription isn't active. A password form
        # would only make the user retype correct details — explain instead,
        # and still start (they may want another playlist, or to renew).
        box = QMessageBox(QMessageBox.Icon.Warning, "Subscription problem", "")
        box.setObjectName("StartupNotice")  # QSS: readable text width
        box.setText(f"“{active.name}” can't play right now")
        box.setInformativeText(str(value))
        cont = box.addButton("Continue", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Edit login…", QMessageBox.ButtonRole.ActionRole)
        box.setDefaultButton(cont)
        box.exec()
        if box.clickedButton() is cont:
            splash.show_centered()
            return client, None, splash
        cancel_quits = False
    else:
        cancel_quits = True

    dlg = ProfileDialog(
        profile=active,
        title="Fix profile",
        subtitle=f"Couldn't sign in to “{active.name}”. Check the details below.",
    )
    dlg.show_error(value)  # the exception: also outlines the culprit field
    if dlg.exec() != QDialog.DialogCode.Accepted:
        if cancel_quits:
            return None
        splash.show_centered()
        return client, None, splash
    fixed = _replace_profile(profiles, active, dlg.profile)
    _activate_profile(cfg, fixed)
    client.close()
    client = XtreamClient(fixed.host, fixed.username, fixed.password)
    splash.set_target(fixed.name, client.display_host)
    splash.show_centered()
    return client, dlg.user_info, splash


def main(argv: list[str] | None = None) -> int:
    args = list(argv) if argv is not None else sys.argv
    _setup_logging()
    _log_banner()
    _prepare_libmpv()
    _set_windows_app_id()

    # Hidden diagnostic: verify libmpv loads in this (possibly frozen) build,
    # then exit. Used to validate packaged installs without showing any UI.
    if "--selftest" in args:
        mod, err = _import_mpv()
        if mod is None:
            log.error("selftest: libmpv FAILED to load: %s", err)
            return 2
        log.info("selftest: libmpv loaded OK (frozen=%s)", getattr(sys, "frozen", False))
        # A packaging regression once shipped without the design's fonts
        # (silent fallback to Segoe UI / Consolas) — fail loudly instead.
        fonts = _bundled_fonts()
        if not fonts:
            log.error("selftest: no bundled .ttf fonts found in %s", _font_dir())
            return 3
        log.info("selftest: %d bundled fonts OK", len(fonts))
        return 0

    app = QApplication(args)
    app.setApplicationName("IPTV Player")
    app.setApplicationDisplayName("IPTV Player")
    icon_path = _app_icon_path()
    if icon_path:
        app.setWindowIcon(QIcon(icon_path))

    from .config import load_config
    from .ui import theme

    # Config first: the saved accent must be in place before the stylesheet is
    # applied and before any widget reads theme.ACCENT.
    cfg = load_config()
    theme.set_accent(cfg.ui.accent)
    theme.apply_theme(app)

    # Single-instance guard. The account allows only one stream at a time
    # (max_connections=1 on this panel), so a second instance would fight for
    # the connection and break playback — refuse to start a second one. On
    # Windows the segment is auto-released when the process dies (no stale lock).
    single = QSharedMemory("IPTVPlayer-single-instance-v1")
    if not single.create(1):
        if single.error() == QSharedMemory.SharedMemoryError.AlreadyExists:
            QMessageBox.warning(
                None,
                "IPTV Player already running",
                "IPTV Player is already open.\n\n"
                "Your account allows only one stream at a time, so a second "
                "window would fight for the connection and break playback. "
                "Use the window that's already open.",
            )
            return 0
        log.warning("Single-instance check inconclusive: %s", single.errorString())
    app._single_instance = single  # keep the segment alive for the process

    mpv_mod, err = _import_mpv()
    if mpv_mod is None:
        _fatal(_LIBMPV_HELP.format(error=err))
        return 1

    # Startup shows a splash, dialogs and message boxes before the main window
    # exists; closing one of those must not count as "last window closed".
    app.setQuitOnLastWindowClosed(False)
    result = _ensure_active_profile(app, cfg)
    if result is None:
        return 0
    client, user_info, splash = result
    splash.set_status("Loading your library…", can_skip=False)

    try:
        from .ui.main_window import MainWindow

        window = MainWindow(
            cfg,
            client,
            user_info=user_info,
            mpv_log_handler=_make_mpv_log_handler(),
        )
    except Exception as exc:  # noqa: BLE001 - show any startup failure clearly
        log.exception("Failed to construct main window.")
        splash.dismiss()
        _fatal(
            f"Failed to start the player:\n{exc}\n\n"
            "If this mentions libmpv/mpv, see the README for DLL setup.\n\n"
            f"Log file: {log_file_path()}"
        )
        return 1

    window.show()
    splash.dismiss()
    app.setQuitOnLastWindowClosed(True)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
