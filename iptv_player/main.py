"""Application entry point.

Bootstraps the Qt app with shared OpenGL contexts (required for the mpv render
API + QOpenGLWidget), makes libmpv loadable, validates login, and shows the
main window.

Run with::

    python -m iptv_player.main      # from the project root
    python run.py                   # convenience wrapper
"""

from __future__ import annotations

import logging
import os
import sys

# AA_ShareOpenGLContexts MUST be set before QApplication is constructed.
from PySide6.QtCore import QCoreApplication, QSharedMemory, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)

log = logging.getLogger("iptv_player")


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


def _setup_logging() -> None:
    # Make the console UTF-8 tolerant so non-ASCII glyphs in messages (—, ⚠, …)
    # don't garble or raise UnicodeEncodeError on a Windows cp1252 console.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
        except (AttributeError, ValueError):
            pass

    level_name = os.environ.get("IPTV_LOG_LEVEL", "INFO").upper()
    level = getattr(logging, level_name, logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
        stream=sys.stderr,
    )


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


def _ensure_active_profile(app: QApplication, cfg):
    """Pick (or create) the active profile, validate it, return (client, info).

    Migrates a single legacy account into a profile, prompts for a first profile
    if none exist, and on a sign-in failure lets the user fix that profile.
    Network errors are non-fatal (we warn and start anyway). Returns None if the
    user cancels first-run setup.
    """
    from .config import (
        XtreamConfig,
        bootstrap_profiles,
        get_active_profile,
        save_config,
        save_profiles,
    )
    from .ui.login import ProfileDialog
    from .xtream import AuthError, XtreamClient, XtreamError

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

    cfg.xtream = XtreamConfig(active.host, active.username, active.password)
    cfg.state.active_profile = active.name
    save_config(cfg)

    client = XtreamClient(active.host, active.username, active.password)
    if user_info is not None:
        return client, user_info  # already validated in the dialog

    QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
    try:
        return client, client.authenticate()
    except AuthError as exc:
        QApplication.restoreOverrideCursor()
        QMessageBox.warning(None, "Profile sign-in failed", str(exc))
        dlg = ProfileDialog(profile=active, title="Fix profile")
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return None
        fixed = dlg.profile
        for i, p in enumerate(profiles):
            if p.name == active.name and p.host == active.host:
                profiles[i] = fixed
                break
        else:
            profiles.append(fixed)
        save_profiles(profiles)
        cfg.xtream = XtreamConfig(fixed.host, fixed.username, fixed.password)
        cfg.state.active_profile = fixed.name
        save_config(cfg)
        return (
            XtreamClient(fixed.host, fixed.username, fixed.password),
            dlg.user_info,
        )
    except XtreamError as exc:
        log.warning("Startup auth could not reach server: %s", exc)
        return client, None
    finally:
        QApplication.restoreOverrideCursor()


def main(argv: list[str] | None = None) -> int:
    args = list(argv) if argv is not None else sys.argv
    _setup_logging()
    _prepare_libmpv()
    _set_windows_app_id()

    # Hidden diagnostic: verify libmpv loads in this (possibly frozen) build,
    # then exit. Used to validate packaged installs without showing any UI.
    if "--selftest" in args:
        mod, err = _import_mpv()
        if mod is not None:
            log.info("selftest: libmpv loaded OK (frozen=%s)", getattr(sys, "frozen", False))
            return 0
        log.error("selftest: libmpv FAILED to load: %s", err)
        return 2

    app = QApplication(args)
    app.setApplicationName("IPTV Player")
    app.setApplicationDisplayName("IPTV Player")
    icon_path = _app_icon_path()
    if icon_path:
        app.setWindowIcon(QIcon(icon_path))

    from .ui.theme import apply_theme

    apply_theme(app)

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

    from .config import load_config

    cfg = load_config()

    result = _ensure_active_profile(app, cfg)
    if result is None:
        return 0
    client, user_info = result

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
        _fatal(
            f"Failed to start the player:\n{exc}\n\n"
            "If this mentions libmpv/mpv, see the README for DLL setup."
        )
        return 1

    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
