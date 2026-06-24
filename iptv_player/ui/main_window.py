"""Main window: category/channel browser + embedded video, OSD, hotkeys.

Layout (three glass columns):  [ Categories ] [ Channels ] [ Video + overlays ]

The window owns the mpv GL widget, the :class:`PlayerController`, and the
:class:`VideoContainer`. It handles channel selection, hotkeys, fullscreen, and
persistence of the last-watched channel + player prefs.
"""

from __future__ import annotations

import datetime
import logging
import sys

import requests
from PySide6.QtCore import QRect, QSize, Qt, QTimer
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .. import updater
from ..config import (
    Config,
    Profile,
    XtreamConfig,
    get_active_profile,
    load_favorites,
    load_profiles,
    save_config,
    save_favorites,
    save_profiles,
)
from ..player.controller import PlayerController, build_mpv_options
from ..player.gl_widget import MpvGlWidget
from ..xtream import XtreamClient, XtreamError
from ..xtream.models import Stream
from .home_page import HomePage
from .icons import category_icon, channel_icon, favorite_icon
from .login import ProfileDialog
from .update_dialog import UpdateDialog
from .video_container import VideoContainer
from .workers import run_async

log = logging.getLogger(__name__)

_LOGO_LIMIT = 80  # cap eager logo fetches per category
_LOGO_SIZE = 32
_ROLE_ID = Qt.ItemDataRole.UserRole
_FAV_CAT = "__favorites__"  # sentinel category id for the Favorites pseudo-category


def _fetch_icon_bytes(url: str, session: requests.Session) -> bytes | None:
    try:
        resp = session.get(url, timeout=8)
        resp.raise_for_status()
        ctype = resp.headers.get("Content-Type", "")
        if "image" not in ctype and not url.lower().endswith(
            (".png", ".jpg", ".jpeg", ".gif", ".webp")
        ):
            return None
        return resp.content
    except requests.RequestException:
        return None


class MainWindow(QMainWindow):
    def __init__(
        self,
        config: Config,
        client: XtreamClient,
        user_info: dict | None = None,
        mpv_log_handler=None,
    ) -> None:
        super().__init__()
        self._config = config
        self._client = client
        self._user_info = user_info or {}
        self._stream_format = config.player.stream_format or "ts"

        self._categories: list = []
        self._channels: list[Stream] = []
        self._channel_generation = 0
        self._is_fullscreen = False
        self._icon_cache: dict[str, QPixmap] = {}
        self._icon_session = requests.Session()
        self._cat_icon = category_icon()
        self._chan_icon = channel_icon()
        self._fav_icon = favorite_icon()

        # Profiles (saved IPTV accounts). main() guarantees one active profile.
        self._profiles: list[Profile] = load_profiles()
        self._active_profile = get_active_profile(self._profiles, config)

        # Favorites are per-profile (stream ids differ between providers).
        self._favorites: list[Stream] = [
            self._dict_to_stream(d) for d in load_favorites(self._profile_name())
        ]
        self._fav_ids: set[int] = {s.id for s in self._favorites}

        # Restore targets (resolved after the relevant fetch completes).
        self._pending_restore_cat = config.state.last_category_id or None
        self._pending_restore_stream = config.state.last_stream_id or None

        self.resize(1280, 760)
        self._update_title()

        # --- player core ------------------------------------------------ #
        options = build_mpv_options(config.player, log_handler=mpv_log_handler)
        self.video_widget = MpvGlWidget(options)
        self.controller = PlayerController(self.video_widget.mpv, config.player)
        self.video_container = VideoContainer(self.video_widget, self.controller)
        self.video_container.fullscreen_requested.connect(self._toggle_fullscreen)
        self.video_container.pip_requested.connect(self._toggle_pip)
        self.video_container.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._is_pip = False
        self._pre_pip_geometry = None
        self._pre_pip_maximized = False

        self._update_dialog: UpdateDialog | None = None

        self._build_ui()
        self._wire_controller()

        self._load_categories()
        # Resume the last channel straight away; show Home only when there's none.
        if self._config.state.last_stream_id:
            self._show_player()
        else:
            self._show_home()
        # Quietly check GitHub for a newer release a few seconds after launch.
        QTimer.singleShot(4000, lambda: self._check_for_updates(silent=True))

    # ------------------------------------------------------------------ #
    # UI construction
    # ------------------------------------------------------------------ #
    def _build_ui(self) -> None:
        self.list_cat = QListWidget()
        self.list_cat.setUniformItemSizes(True)
        self.list_cat.setIconSize(QSize(20, 20))
        self.list_cat.currentItemChanged.connect(self._on_category_changed)

        self.ed_filter = QLineEdit()
        self.ed_filter.setObjectName("Filter")
        self.ed_filter.setPlaceholderText("Filter channels…")
        self.ed_filter.setClearButtonEnabled(True)
        self.ed_filter.textChanged.connect(self._apply_channel_filter)

        self.list_chan = QListWidget()
        self.list_chan.setUniformItemSizes(True)
        self.list_chan.setIconSize(QSize(24, 24))
        self.list_chan.itemClicked.connect(self._on_channel_clicked)
        self.list_chan.itemActivated.connect(self._on_channel_clicked)
        self.list_chan.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list_chan.customContextMenuRequested.connect(self._on_channel_menu)

        cat_panel = self._glass_panel("CATEGORIES", [self.list_cat])
        chan_panel = self._glass_panel("CHANNELS", [self.ed_filter, self.list_chan])

        # Categories + Channels are two columns inside a side splitter; the side
        # splitter is hidden as a unit in fullscreen / PiP (kept as left_panel).
        self.left_panel = QSplitter(Qt.Orientation.Horizontal)
        self.left_panel.addWidget(cat_panel)
        self.left_panel.addWidget(chan_panel)
        self.left_panel.setHandleWidth(10)
        self.left_panel.setSizes([230, 320])

        outer = QSplitter(Qt.Orientation.Horizontal)
        outer.addWidget(self.left_panel)
        outer.addWidget(self.video_container)
        outer.setHandleWidth(10)
        outer.setStretchFactor(0, 0)
        outer.setStretchFactor(1, 1)
        outer.setSizes([560, 900])

        content = QWidget()
        content.setObjectName("Root")
        self._root_layout = QHBoxLayout(content)
        self._root_layout.setContentsMargins(12, 12, 12, 12)
        self._root_layout.addWidget(outer)

        # Player page = slim header strip + the 3-column content.
        self._header = self._build_player_header()
        self._player_page = QWidget()
        player_layout = QVBoxLayout(self._player_page)
        player_layout.setContentsMargins(0, 0, 0, 0)
        player_layout.setSpacing(0)
        player_layout.addWidget(self._header)
        player_layout.addWidget(content, 1)

        # Home / start page.
        self._home = HomePage(updater.current_version())
        self._wire_home()

        # Stack: Home (0) and Player (1).
        self._stack = QStackedWidget()
        self._stack.addWidget(self._home)
        self._stack.addWidget(self._player_page)
        self.setCentralWidget(self._stack)

        # Status bar: message (left) + decoder indicator (right).
        self._status_decode = QLabel("decode: —")
        self.statusBar().addPermanentWidget(self._status_decode)
        self.statusBar().showMessage("Ready")

        self._refresh_home()
        self._update_title()

    def _build_player_header(self) -> QWidget:
        header = QWidget()
        header.setObjectName("PlayerHeader")
        row = QHBoxLayout(header)
        row.setContentsMargins(10, 6, 10, 6)
        row.setSpacing(8)

        btn_home = QPushButton("⌂  Home")
        btn_home.clicked.connect(self._show_home)
        self._header_profile = QLabel("")
        self._header_profile.setObjectName("HeaderProfile")

        btn_gear = QPushButton("⚙")
        gear_menu = QMenu(self)
        act_reload = gear_menu.addAction("Reload channel")
        act_reload.triggered.connect(self.controller._reload_current)
        self.act_hls = gear_menu.addAction("Use HLS (.m3u8) for current channel")
        self.act_hls.setCheckable(True)
        self.act_hls.setChecked(self._stream_format == "m3u8")
        self.act_hls.toggled.connect(
            lambda on: self._set_stream_format("m3u8" if on else "ts")
        )
        btn_gear.setMenu(gear_menu)

        row.addWidget(btn_home)
        row.addWidget(self._header_profile)
        row.addStretch(1)
        row.addWidget(btn_gear)
        return header

    def _wire_home(self) -> None:
        h = self._home
        h.profile_chosen.connect(self._on_home_profile_chosen)
        h.add_profile_requested.connect(self._add_profile)
        h.remove_profile_requested.connect(self._remove_current_profile)
        h.continue_requested.connect(self._show_player)
        h.format_changed.connect(self._set_stream_format)
        h.check_updates_requested.connect(lambda: self._check_for_updates(silent=False))
        h.account_requested.connect(self._show_account)
        h.hotkeys_requested.connect(self._show_hotkeys)

    def _refresh_home(self) -> None:
        self._home.set_profiles(self._profiles, self._profile_name())
        cur = self.controller.current_stream
        self._home.set_continue(cur.name if cur else None)
        self._home.set_format(self._stream_format)
        if getattr(self, "_header_profile", None) is not None:
            self._header_profile.setText(self._profile_name())

    def _show_home(self) -> None:
        if self._is_fullscreen:
            self._set_fullscreen(False)
        if self._is_pip:
            self._set_pip(False)
        self._refresh_home()
        self._stack.setCurrentWidget(self._home)

    def _show_player(self) -> None:
        self._stack.setCurrentWidget(self._player_page)
        self.video_container.setFocus()

    def _on_home_profile_chosen(self, profile: Profile) -> None:
        if self._active_profile is not None and profile.name == self._active_profile.name:
            self._show_player()
            return
        self._switch_profile(profile, on_applied=self._show_player)

    def _glass_panel(self, title: str, widgets: list[QWidget]) -> QFrame:
        """Wrap a header + widgets in a rounded translucent 'glass' frame."""
        frame = QFrame()
        frame.setObjectName("GlassPanel")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)
        header = QLabel(title)
        header.setObjectName("PanelHeader")
        layout.addWidget(header)
        for widget in widgets:
            stretch = 1 if isinstance(widget, QListWidget) else 0
            layout.addWidget(widget, stretch)
        return frame

    # ------------------------------------------------------------------ #
    # Profiles (multiple IPTV accounts / playlists)
    # ------------------------------------------------------------------ #
    def _profile_name(self) -> str:
        if self._active_profile is not None:
            return self._active_profile.name
        return self._config.state.active_profile or ""

    def _update_title(self) -> None:
        name = self._profile_name()
        self.setWindowTitle(f"IPTV Player — {name}" if name else "IPTV Player")
        if getattr(self, "_header_profile", None) is not None:
            self._header_profile.setText(name)

    def _switch_profile(self, profile: Profile, on_applied=None) -> None:
        if self._active_profile is not None and profile.name == self._active_profile.name:
            if on_applied:
                on_applied()
            return
        self.statusBar().showMessage(f"Switching to {profile.name}…")
        client = XtreamClient(profile.host, profile.username, profile.password)

        def _ok(info) -> None:
            self._apply_profile(profile, client, info)
            if on_applied:
                on_applied()

        run_async(
            client.authenticate,
            on_result=_ok,
            on_error=lambda exc: self._on_switch_error(profile, exc),
        )

    def _on_switch_error(self, profile: Profile, exc: Exception) -> None:
        log.warning("Profile switch to %r failed: %s", profile.name, exc)
        self.statusBar().showMessage(f"Couldn't switch to {profile.name}")
        QMessageBox.warning(
            self, "Switch failed", f"Couldn't sign in to '{profile.name}':\n{exc}"
        )
        self._refresh_home()  # restore the highlight on the active profile

    def _apply_profile(self, profile: Profile, client: XtreamClient, user_info) -> None:
        """Make ``profile`` active: swap client, reload favorites + categories."""
        try:
            self.controller.stop()  # stop the previous account's stream
        except Exception:  # pragma: no cover
            pass
        self._active_profile = profile
        self._client = client
        self._user_info = user_info or {}
        self._config.xtream = XtreamConfig(profile.host, profile.username, profile.password)
        self._config.state.active_profile = profile.name
        self._config.state.last_category_id = ""
        self._config.state.last_stream_id = 0
        save_config(self._config)

        self._favorites = [self._dict_to_stream(d) for d in load_favorites(profile.name)]
        self._fav_ids = {s.id for s in self._favorites}
        self._pending_restore_cat = None
        self._pending_restore_stream = None

        self._channels = []
        self.list_chan.clear()
        self._channel_generation += 1  # invalidate any in-flight stream fetches
        self.video_container.osd.set_channel_name("")
        self._update_title()
        self._refresh_home()
        self._load_categories()
        self.statusBar().showMessage(f"Switched to {profile.name}")

    def _add_profile(self) -> None:
        dlg = ProfileDialog(self, title="Add IPTV profile")
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        new = dlg.profile
        existing = {p.name for p in self._profiles}
        if new.name in existing:
            i = 2
            while f"{new.name} ({i})" in existing:
                i += 1
            new.name = f"{new.name} ({i})"
        self._profiles.append(new)
        save_profiles(self._profiles)
        client = XtreamClient(new.host, new.username, new.password)
        self._apply_profile(new, client, dlg.user_info)  # already validated

    def _remove_current_profile(self) -> None:
        if len(self._profiles) <= 1 or self._active_profile is None:
            return
        cur = self._active_profile
        if (
            QMessageBox.question(
                self,
                "Remove profile",
                f"Remove profile '{cur.name}'?\nIts favorites will also be removed.",
            )
            != QMessageBox.StandardButton.Yes
        ):
            return
        nxt = next(
            p for p in self._profiles if not (p.name == cur.name and p.host == cur.host)
        )
        client = XtreamClient(nxt.host, nxt.username, nxt.password)

        def _on_ok(info) -> None:
            self._profiles = [
                p for p in self._profiles if not (p.name == cur.name and p.host == cur.host)
            ]
            save_profiles(self._profiles)
            save_favorites(cur.name, [])  # drop the removed profile's favorites
            self._apply_profile(nxt, client, info)
            self.statusBar().showMessage(f"Removed '{cur.name}', now on '{nxt.name}'")

        # Validate the target BEFORE removing, so a failure leaves us untouched.
        run_async(
            client.authenticate,
            on_result=_on_ok,
            on_error=lambda exc: self._on_switch_error(nxt, exc),
        )

    def _wire_controller(self) -> None:
        self.controller.state_changed.connect(self.statusBar().showMessage)
        self.controller.hwdec_ok.connect(self._on_hwdec_ok)
        self.controller.hwdec_warning.connect(self._on_hwdec_warning)

    # ------------------------------------------------------------------ #
    # Updates (GitHub Releases)
    # ------------------------------------------------------------------ #
    def _check_for_updates(self, silent: bool = True) -> None:
        if not silent:
            self.statusBar().showMessage("Checking for updates…")
        run_async(
            updater.check_for_update,
            on_result=lambda info: self._on_update_result(info, silent),
            on_error=lambda exc: self._on_update_error(exc, silent),
        )

    def _on_update_result(self, info, silent: bool) -> None:
        if info is None:
            if not silent:
                QMessageBox.information(
                    self,
                    "Up to date",
                    f"You're on the latest version (v{updater.current_version()}).",
                )
            return
        if self._update_dialog is not None:
            self._update_dialog.close()
        # Modeless prompt; keep a reference so it isn't garbage-collected.
        self._update_dialog = UpdateDialog(info, self)
        self._update_dialog.show()

    def _on_update_error(self, exc: Exception, silent: bool) -> None:
        log.warning("Update check failed: %s", exc)
        if not silent:
            QMessageBox.warning(
                self,
                "Update check failed",
                f"Couldn't check for updates:\n{exc}",
            )

    # ------------------------------------------------------------------ #
    # Categories
    # ------------------------------------------------------------------ #
    def _load_categories(self) -> None:
        self.statusBar().showMessage("Loading categories…")
        run_async(
            self._client.get_categories,
            on_result=self._on_categories,
            on_error=self._on_net_error,
        )

    def _on_categories(self, categories: list) -> None:
        self._categories = categories
        self.list_cat.blockSignals(True)
        self.list_cat.clear()
        fav_item = QListWidgetItem(self._fav_icon, self._fav_label())
        fav_item.setData(_ROLE_ID, _FAV_CAT)
        self.list_cat.addItem(fav_item)
        all_item = QListWidgetItem(self._cat_icon, "All channels")
        all_item.setData(_ROLE_ID, None)
        self.list_cat.addItem(all_item)
        for cat in categories:
            item = QListWidgetItem(self._cat_icon, cat.name)
            item.setData(_ROLE_ID, cat.id)
            self.list_cat.addItem(item)
        self.list_cat.blockSignals(False)
        self.statusBar().showMessage(f"{len(categories)} categories")

        # Choose initial category: restored, else first real one, else Favorites.
        # Rows: 0=Favorites, 1=All channels, 2+=categories.
        target_row = 0
        if self._pending_restore_cat:
            for row in range(self.list_cat.count()):
                if self.list_cat.item(row).data(_ROLE_ID) == self._pending_restore_cat:
                    target_row = row
                    break
        elif categories:
            target_row = 2  # first real category (skip Favorites + heavy "All")
        self.list_cat.setCurrentRow(target_row)  # triggers _on_category_changed

    def _on_category_changed(self, current: QListWidgetItem, _prev) -> None:
        if current is None:
            return
        cat_id = current.data(_ROLE_ID)
        if cat_id == _FAV_CAT:
            self._show_favorites()
        else:
            self._load_streams(cat_id)

    # ------------------------------------------------------------------ #
    # Channels
    # ------------------------------------------------------------------ #
    def _load_streams(self, category_id) -> None:
        self._channel_generation += 1
        gen = self._channel_generation
        self.statusBar().showMessage("Loading channels…")
        run_async(
            lambda: self._client.get_streams(category_id),
            on_result=lambda streams: self._on_streams(streams, gen),
            on_error=self._on_net_error,
        )

    def _on_streams(self, streams: list[Stream], gen: int) -> None:
        if gen != self._channel_generation:
            return  # a newer category selection superseded this fetch
        self._channels = streams
        self._populate_channels(gen, f"{len(streams)} channels")

    def _show_favorites(self) -> None:
        """Show the favorites list locally (no server fetch)."""
        self._channel_generation += 1
        gen = self._channel_generation
        self._channels = list(self._favorites)
        self._populate_channels(gen, f"{len(self._channels)} favorites")

    def _populate_channels(self, gen: int, status: str) -> None:
        """Fill the channel list from self._channels (shared by streams + favs)."""
        self.list_chan.clear()
        for stream in self._channels:
            item = QListWidgetItem(self._chan_icon, stream.name)
            item.setData(_ROLE_ID, stream.id)
            self.list_chan.addItem(item)
        self.statusBar().showMessage(status)
        self._apply_channel_filter()
        self._load_logos(gen)

        # Restore last-watched channel (once).
        if self._pending_restore_stream:
            row = self._row_for_stream_id(self._pending_restore_stream)
            self._pending_restore_stream = None
            self._pending_restore_cat = None
            if row is not None:
                self.list_chan.setCurrentRow(row)
                self._play_stream(self._channels[row])

    def _row_for_stream_id(self, stream_id: int) -> int | None:
        for row, stream in enumerate(self._channels):
            if stream.id == stream_id:
                return row
        return None

    def _on_channel_clicked(self, item: QListWidgetItem) -> None:
        row = self.list_chan.row(item)
        if 0 <= row < len(self._channels):
            self._play_stream(self._channels[row])

    def _play_stream(self, stream: Stream) -> None:
        url = self._client.build_url(stream, self._stream_format)
        self.controller.load(stream, url)
        self._config.state.last_stream_id = stream.id
        if stream.category_id:
            self._config.state.last_category_id = stream.category_id

    # ------------------------------------------------------------------ #
    # Favorites (right-click a channel)
    # ------------------------------------------------------------------ #
    def _on_channel_menu(self, pos) -> None:
        item = self.list_chan.itemAt(pos)
        if item is None:
            return
        row = self.list_chan.row(item)
        if not (0 <= row < len(self._channels)):
            return
        stream = self._channels[row]
        is_fav = stream.id in self._fav_ids
        menu = QMenu(self)
        action = menu.addAction(
            "★  Remove from Favorites" if is_fav else "★  Add to Favorites"
        )
        action.triggered.connect(lambda _=False, s=stream: self._toggle_favorite(s))
        menu.exec(self.list_chan.viewport().mapToGlobal(pos))

    def _toggle_favorite(self, stream: Stream) -> None:
        if stream.id in self._fav_ids:
            self._fav_ids.discard(stream.id)
            self._favorites = [s for s in self._favorites if s.id != stream.id]
        else:
            self._fav_ids.add(stream.id)
            self._favorites.append(stream)
        save_favorites(
            self._profile_name(), [self._stream_to_dict(s) for s in self._favorites]
        )
        self._update_fav_category_label()
        # Refresh if the Favorites view is currently showing.
        current = self.list_cat.currentItem()
        if current is not None and current.data(_ROLE_ID) == _FAV_CAT:
            self._show_favorites()

    def _fav_label(self) -> str:
        return f"★ Favorites ({len(self._favorites)})"

    def _update_fav_category_label(self) -> None:
        if self.list_cat.count() and self.list_cat.item(0).data(_ROLE_ID) == _FAV_CAT:
            self.list_cat.item(0).setText(self._fav_label())

    @staticmethod
    def _dict_to_stream(d: dict) -> Stream:
        return Stream(
            id=int(d.get("id", 0)),
            name=str(d.get("name", "")),
            category=str(d.get("category", "")),
            icon=d.get("icon"),
            epg_id=d.get("epg_id"),
            kind=str(d.get("kind", "live")),
            num=d.get("num"),
            category_id=d.get("category_id"),
        )

    @staticmethod
    def _stream_to_dict(s: Stream) -> dict:
        return {
            "id": s.id,
            "name": s.name,
            "category": s.category,
            "icon": s.icon,
            "epg_id": s.epg_id,
            "kind": s.kind,
            "num": s.num,
            "category_id": s.category_id,
        }

    # ------------------------------------------------------------------ #
    # Native title bar dark mode (we kept the OS title bar)
    # ------------------------------------------------------------------ #
    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        # Re-applied on every show so it survives the window-handle recreation
        # that PiP's frameless/always-on-top toggle causes.
        self._apply_dark_titlebar()

    def _apply_dark_titlebar(self) -> None:
        if not sys.platform.startswith("win"):
            return
        try:
            import ctypes

            hwnd = int(self.winId())
            value = ctypes.c_int(1)
            dwmapi = ctypes.windll.dwmapi
            # DWMWA_USE_IMMERSIVE_DARK_MODE = 20 (Win10 20H1+/11); 19 on older.
            if dwmapi.DwmSetWindowAttribute(
                hwnd, 20, ctypes.byref(value), ctypes.sizeof(value)
            ) != 0:
                dwmapi.DwmSetWindowAttribute(
                    hwnd, 19, ctypes.byref(value), ctypes.sizeof(value)
                )
            # Nudge the non-client area to repaint with the new attribute.
            swp = 0x0001 | 0x0002 | 0x0004 | 0x0020  # NOSIZE|NOMOVE|NOZORDER|FRAMECHANGED
            ctypes.windll.user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, swp)
        except Exception:  # pragma: no cover - cosmetic, non-fatal
            log.debug("Could not apply dark title bar", exc_info=True)

    def _apply_channel_filter(self, *_args) -> None:
        text = self.ed_filter.text().strip().lower()
        for row in range(self.list_chan.count()):
            item = self.list_chan.item(row)
            item.setHidden(bool(text) and text not in item.text().lower())

    def _zap(self, delta: int) -> None:
        count = self.list_chan.count()
        if count == 0:
            return
        # Base the move on the channel that's actually playing (the list's
        # current row can drift out of sync after filtering / programmatic load).
        row = -1
        current = self.controller.current_stream
        if current is not None:
            found = self._row_for_stream_id(current.id)
            if found is not None:
                row = found
        if row < 0:
            row = self.list_chan.currentRow()
        if row < 0:
            row = -1 if delta > 0 else 0
        target = row
        for _ in range(count):
            target = (target + delta) % count
            if not self.list_chan.item(target).isHidden():
                break
        else:
            return
        self.list_chan.setCurrentRow(target)
        if 0 <= target < len(self._channels):
            self._play_stream(self._channels[target])

    # ------------------------------------------------------------------ #
    # Logos (lazy, best-effort)
    # ------------------------------------------------------------------ #
    def _load_logos(self, gen: int) -> None:
        for row, stream in enumerate(self._channels[:_LOGO_LIMIT]):
            if not stream.icon:
                continue
            cached = self._icon_cache.get(stream.icon)
            if cached is not None:
                self._apply_icon(gen, row, cached)
                continue
            url = stream.icon
            run_async(
                _fetch_icon_bytes,
                url,
                self._icon_session,
                on_result=lambda data, u=url, r=row: self._on_icon(gen, r, u, data),
                on_error=lambda _e: None,
            )

    def _on_icon(self, gen: int, row: int, url: str, data: bytes | None) -> None:
        if not data:
            return
        pix = QPixmap()
        if not pix.loadFromData(data):
            return
        pix = pix.scaled(
            _LOGO_SIZE,
            _LOGO_SIZE,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self._icon_cache[url] = pix
        self._apply_icon(gen, row, pix)

    def _apply_icon(self, gen: int, row: int, pix: QPixmap) -> None:
        if gen != self._channel_generation:
            return
        if 0 <= row < self.list_chan.count():
            self.list_chan.item(row).setIcon(QIcon(pix))

    # ------------------------------------------------------------------ #
    # Decoder indicator
    # ------------------------------------------------------------------ #
    def _on_hwdec_ok(self, name: str) -> None:
        self._status_decode.setText(f"decode: {name} (HW)")
        self._status_decode.setStyleSheet("color: #2faa55; font-weight: 600;")

    def _on_hwdec_warning(self, message: str) -> None:
        self._status_decode.setText("decode: SOFTWARE ⚠")
        self._status_decode.setStyleSheet("color: #d05050; font-weight: 700;")
        log.warning(message)

    # ------------------------------------------------------------------ #
    # Format toggle / dialogs
    # ------------------------------------------------------------------ #
    def _set_stream_format(self, fmt: str) -> None:
        fmt = "m3u8" if fmt == "m3u8" else "ts"
        changed = fmt != self._stream_format
        self._stream_format = fmt
        self._config.player.stream_format = fmt
        # Keep the two controls (gear menu + Home checkbox) in sync.
        if getattr(self, "act_hls", None) is not None:
            self.act_hls.blockSignals(True)
            self.act_hls.setChecked(fmt == "m3u8")
            self.act_hls.blockSignals(False)
        self._home.set_format(fmt)
        current = self.controller.current_stream
        if changed and current is not None:
            self._play_stream(current)

    @staticmethod
    def _format_expiry(exp) -> str:
        """Xtream exp_date is a Unix timestamp (or null for unlimited)."""
        if exp in (None, "", "null", "0", 0):
            return "Never (unlimited)"
        try:
            return datetime.datetime.fromtimestamp(int(exp)).strftime("%d %b %Y, %H:%M")
        except (TypeError, ValueError, OSError, OverflowError):
            return str(exp)

    def _show_account(self) -> None:
        info = self._user_info
        if not info:
            QMessageBox.information(
                self,
                "Account info",
                f"Profile: {self._profile_name() or '—'}\n\nNo account info available yet.",
            )
            return
        lines = [
            f"Profile: {self._profile_name() or '—'}",
            f"Status: {info.get('status', '?')}",
            f"Expires: {self._format_expiry(info.get('exp_date'))}",
            f"Trial: {info.get('is_trial', '?')}",
            f"Active connections: {info.get('active_cons', '?')}",
            f"Max connections: {info.get('max_connections', '?')}",
        ]
        QMessageBox.information(self, "Account info", "\n".join(lines))

    def _show_hotkeys(self) -> None:
        QMessageBox.information(
            self,
            "Hotkeys",
            "Space — pause/play\n"
            "F — toggle fullscreen\n"
            "P — Picture-in-Picture (small always-on-top window)\n"
            "M — mute\n"
            "Up / Down — previous / next channel (when the video has focus)\n"
            "Esc — exit fullscreen / PiP\n"
            "Double-click video — toggle fullscreen",
        )

    # ------------------------------------------------------------------ #
    # Fullscreen
    # ------------------------------------------------------------------ #
    def _set_chrome_compact(self, compact: bool) -> None:
        """Drop the window padding so the video is truly edge-to-edge in
        fullscreen / PiP; restore it in the normal windowed layout."""
        margin = 0 if compact else 12
        self._root_layout.setContentsMargins(margin, margin, margin, margin)

    def _toggle_fullscreen(self) -> None:
        self._set_fullscreen(not self._is_fullscreen)

    def _set_fullscreen(self, on: bool) -> None:
        if on == self._is_fullscreen:
            return
        if on and self._is_pip:
            self._set_pip(False)
        if on:
            self._stack.setCurrentWidget(self._player_page)
        self._is_fullscreen = on
        self._header.setVisible(not on)
        self.statusBar().setVisible(not on)
        self.left_panel.setVisible(not on)
        self.video_container.set_fullscreen(on)
        self._set_chrome_compact(on)
        if on:
            self.showFullScreen()
            self.video_container.setFocus()
        else:
            self.showNormal()

    # ------------------------------------------------------------------ #
    # Picture-in-Picture (small frameless always-on-top floating player)
    # ------------------------------------------------------------------ #
    def _toggle_pip(self) -> None:
        self._set_pip(not self._is_pip)

    def _set_pip(self, on: bool) -> None:
        if on == self._is_pip:
            return
        if on and self._is_fullscreen:
            self._set_fullscreen(False)
        if on:
            self._stack.setCurrentWidget(self._player_page)
        self._is_pip = on
        self._set_chrome_compact(on)

        if on:
            # Remember how to restore (incl. whether the app was maximized).
            self._pre_pip_maximized = self.isMaximized()
            self._pre_pip_geometry = self.normalGeometry()
            self._header.setVisible(False)
            self.statusBar().setVisible(False)
            self.left_panel.setVisible(False)
            self.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
            self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
            self.video_container.set_pip(True)
            # Small 16:9-ish window anchored bottom-right of the screen.
            width = 480
            height = max(1, int(width / self.video_container.pip_aspect()))
            screen = self.screen() or QApplication.primaryScreen()
            if screen is not None:
                geo = screen.availableGeometry()
                rect = QRect(
                    geo.right() - width - 24,
                    geo.bottom() - height - 24,
                    width,
                    height,
                )
            else:  # pragma: no cover - headless fallback
                rect = QRect(0, 0, width, height)
            # Clear maximized/fullscreen state FIRST, otherwise setGeometry is
            # ignored and the frameless window stays (almost) full-screen.
            self.setWindowState(Qt.WindowState.WindowNoState)
            self.show()  # re-show is required after changing window flags
            self.setGeometry(rect)  # applied after show() so it actually sticks
            self.video_container.setFocus()
        else:
            self.video_container.set_pip(False)
            self.setWindowFlag(Qt.WindowType.FramelessWindowHint, False)
            self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, False)
            self._header.setVisible(True)
            self.statusBar().setVisible(True)
            self.left_panel.setVisible(True)
            if self._pre_pip_maximized:
                self.showMaximized()  # back to the maximized app
            else:
                self.show()
                if self._pre_pip_geometry is not None:
                    self.setGeometry(self._pre_pip_geometry)

    # ------------------------------------------------------------------ #
    # Hotkeys (focus-respecting so lists/filter keep their keys)
    # ------------------------------------------------------------------ #
    def keyPressEvent(self, event) -> None:  # noqa: N802
        key = event.key()
        if key == Qt.Key.Key_Space:
            self.controller.toggle_pause()
            self.video_container.osd.sync_from_controller()
        elif key == Qt.Key.Key_F:
            self._toggle_fullscreen()
        elif key == Qt.Key.Key_P:
            self._toggle_pip()
        elif key == Qt.Key.Key_M:
            self.controller.toggle_mute()
            self.video_container.osd.sync_from_controller()
        elif key == Qt.Key.Key_Up:
            self._zap(-1)
        elif key == Qt.Key.Key_Down:
            self._zap(1)
        elif key == Qt.Key.Key_Escape:
            if self._is_fullscreen:
                self._set_fullscreen(False)
            elif self._is_pip:
                self._set_pip(False)
        else:
            super().keyPressEvent(event)
            return
        event.accept()

    # ------------------------------------------------------------------ #
    # Errors / shutdown
    # ------------------------------------------------------------------ #
    def _on_net_error(self, exc: Exception) -> None:
        msg = str(exc) if isinstance(exc, XtreamError) else f"{type(exc).__name__}: {exc}"
        self.statusBar().showMessage(msg)
        log.error("Network error: %s", msg)

    def closeEvent(self, event) -> None:  # noqa: N802
        # Persist last-watched channel + prefs.
        current_item = self.list_cat.currentItem()
        if current_item is not None and current_item.data(_ROLE_ID):
            self._config.state.last_category_id = current_item.data(_ROLE_ID)
        if self.controller.current_stream is not None:
            self._config.state.last_stream_id = self.controller.current_stream.id
        try:
            save_config(self._config)
        except OSError:
            log.exception("Failed to save config on exit.")

        # Tear down playback cleanly (render context before mpv).
        try:
            self.controller.stop()
        except Exception:  # pragma: no cover
            pass
        try:
            self.video_widget.shutdown()
        except Exception:  # pragma: no cover
            pass
        super().closeEvent(event)
