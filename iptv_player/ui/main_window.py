"""Main window: category/channel browser + embedded video, OSD, hotkeys.

Layout (flat, edge-to-edge):  [ #ChannelBrowser column ] [ Video + overlays ]

The window owns the mpv GL widget, the :class:`PlayerController`, and the
:class:`VideoContainer`. It handles channel selection, hotkeys, fullscreen, and
persistence of the last-watched channel + player prefs.
"""

from __future__ import annotations

import base64
import datetime
import logging
import os
import re
import sys
import time

import requests
from PySide6.QtCore import QEvent, QObject, QRect, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QPainter, QPalette, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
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
    QVBoxLayout,
    QWidget,
)

from .. import updater
from ..config import (
    RECENT_LIMIT,
    Config,
    Profile,
    XtreamConfig,
    get_active_profile,
    load_favorites,
    load_profiles,
    load_recent,
    rename_profile_data,
    save_config,
    save_favorites,
    save_profiles,
    save_recent,
)
from ..player.controller import PlayerController, build_mpv_options
from ..player.gl_widget import MpvGlWidget
from ..xtream import XtreamClient, XtreamError
from ..xtream.models import Stream
from . import theme
from .home_page import HomePage
from .icons import category_icon, favorite_icon, nav_icon, placeholder_pixmap
from .login import ProfileDialog
from .textfmt import clean_name
from .download import DownloadDialog
from .titlebar import TitleBar
from .update_dialog import UpdateDialog
from .video_container import VideoContainer
from .workers import run_async

log = logging.getLogger(__name__)

_LOGO_LIMIT = 80  # cap eager logo fetches per category

# Edge-resize grips for the frameless window: key -> (Qt.Edge flags, cursor).
_GRIP_EDGES = {
    "top": (Qt.Edge.TopEdge, Qt.CursorShape.SizeVerCursor),
    "bottom": (Qt.Edge.BottomEdge, Qt.CursorShape.SizeVerCursor),
    "left": (Qt.Edge.LeftEdge, Qt.CursorShape.SizeHorCursor),
    "right": (Qt.Edge.RightEdge, Qt.CursorShape.SizeHorCursor),
    "topleft": (Qt.Edge.TopEdge | Qt.Edge.LeftEdge, Qt.CursorShape.SizeFDiagCursor),
    "topright": (Qt.Edge.TopEdge | Qt.Edge.RightEdge, Qt.CursorShape.SizeBDiagCursor),
    "bottomleft": (Qt.Edge.BottomEdge | Qt.Edge.LeftEdge, Qt.CursorShape.SizeBDiagCursor),
    "bottomright": (Qt.Edge.BottomEdge | Qt.Edge.RightEdge, Qt.CursorShape.SizeFDiagCursor),
}


class _WindowGrip(QWidget):
    """A thin, invisible border strip that resizes the top-level window via
    Qt's native system-resize (no manual WM_NCHITTEST/ctypes involved)."""

    def __init__(self, window: QWidget, edge_key: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._window = window
        self._edges, cursor = _GRIP_EDGES[edge_key]
        self.setCursor(QCursor(cursor))

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            handle = self._window.windowHandle()
            if handle is not None and handle.startSystemResize(self._edges):
                return
        super().mousePressEvent(event)
_LOGO_SIZE = 32
_ROLE_ID = Qt.ItemDataRole.UserRole
_FAV_CAT = "__favorites__"  # sentinel category id for the Favorites pseudo-category


class _ClickForward(QObject):
    """Forwards a left-click on ``widget`` to ``callback`` via
    installEventFilter() — the officially-supported way to intercept events
    on a stock (non-subclassed) widget instance in PySide6; instance-level
    monkey-patching of mousePressEvent does NOT get called by Qt's C++ event
    dispatch here, unlike a real QWidget subclass override. Same technique
    theme.FocusGlow already uses in this codebase. Used to make the small
    caret glyph next to #BrowserCatBtn open the same category menu."""

    def __init__(self, widget: QWidget, callback) -> None:
        super().__init__(widget)
        self._callback = callback
        widget.installEventFilter(self)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if (
            event.type() == QEvent.Type.MouseButtonPress
            and event.button() == Qt.MouseButton.LeftButton
        ):
            self._callback()
        return False


def _elide(text: str, limit: int) -> str:
    """Truncate with an ellipsis at a safe character budget for a narrow,
    fixed-width row — the same one-off helper pattern vod_page.py /
    home_page.py already use for poster/search-row names, rather than
    word-wrap, since provider channel names are single-line here."""
    return text if len(text) <= limit else text[: limit - 1] + "…"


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


class _ChannelRow(QFrame):
    """Rich per-item widget for ``list_chan`` (set via ``setItemWidget``):
    a 38px logo/initials block, the channel name, and a lazily-filled
    now-playing line. Selection/hover chrome is entirely its own — the
    native ``QListWidget::item`` background is neutralized for this list
    (see the ``#ChannelList`` scoped stylesheet in ``_build_ui``) — and the
    selected-state floating rail is painted here via
    ``theme.draw_active_rail()`` instead of a QSS border-left, matching the
    sidebar's ``_NavButton`` pattern in home_page.py."""

    _LOGO = 38

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ChannelRow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        self._logo = QLabel()
        self._logo.setFixedSize(self._LOGO, self._LOGO)

        self._name = QLabel()
        self._name.setObjectName("ChannelRowName")
        self._name.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self._name.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignAbsolute)

        # Programme line always reserves its row of space (even when empty)
        # so a late-arriving EPG result never reflows/resizes the row —
        # "omit gracefully" means blank, not a placeholder string.
        self._program = QLabel()
        self._program.setObjectName("ChannelRowProgram")
        self._program.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self._program.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignAbsolute)

        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(2)
        text_col.addWidget(self._name)
        text_col.addWidget(self._program)

        row = QHBoxLayout(self)
        row.setContentsMargins(11, 9, 11, 9)
        row.setSpacing(11)
        row.addWidget(self._logo)
        row.addLayout(text_col, 1)

    def set_channel(self, name: str) -> None:
        self._name.setText(_elide(name, 28))
        # placeholder_pixmap gets the full (un-elided) name — its hue/initials
        # must stay deterministic per real channel name, not per display text.
        self._logo.setPixmap(placeholder_pixmap(name or "?", QSize(self._LOGO, self._LOGO), 10, 14))

    def set_logo_pixmap(self, pix: QPixmap) -> None:
        self._logo.setPixmap(
            pix.scaled(
                self._LOGO,
                self._LOGO,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )

    def set_program(self, title: str | None) -> None:
        self._program.setText(_elide(title, 34) if title else "")

    def set_selected(self, selected: bool) -> None:
        self.setProperty("selected", "true" if selected else "false")
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        if self.property("selected") == "true":
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            theme.draw_active_rail(painter, self.rect())
            painter.end()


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
        # Channels force-switched to HLS after looping/failing on .ts
        # (per-session, per-profile — cleared on profile switch).
        self._hls_fallback_ids: set[int] = set()

        self._categories: list = []
        self._channels: list[Stream] = []
        self._channel_generation = 0
        self._is_fullscreen = False
        self._net_error_active = False  # provider-unreachable banner state
        # True while a movie/episode plays: the live channel browser is
        # hidden (it lists live channels, not the playing item) and the OSD
        # drops its live-only controls. Cleared by playing a live channel or
        # explicitly navigating to Live TV from the sidebar.
        self._vod_mode = False
        self._downloads: list[DownloadDialog] = []  # keep-alive for modeless dialogs
        self._icon_cache: dict[str, QPixmap] = {}
        self._icon_session = requests.Session()
        self._cat_icon = category_icon()
        self._fav_icon = favorite_icon()
        # Live TV channel-row now-playing text: cached by stream id (lazy,
        # visible-rows-only fetch — see _load_visible_epg) + in-flight set
        # so scrolling back and forth never re-fetches.
        self._epg_cache: dict[int, str | None] = {}
        self._epg_fetching: set[int] = set()
        self._chan_row_widgets: list[_ChannelRow] = []

        # Profiles (saved IPTV accounts). main() guarantees one active profile.
        self._profiles: list[Profile] = load_profiles()
        self._active_profile = get_active_profile(self._profiles, config)

        # Favorites are per-profile (stream ids differ between providers).
        self._favorites: list[Stream] = [
            self._dict_to_stream(d) for d in load_favorites(self._profile_name())
        ]
        self._fav_ids: set[int] = {s.id for s in self._favorites}

        # Recently-watched history (per-profile) for the dashboard.
        self._recent: list[Stream] = []
        self._recent_when: dict[int, int] = {}
        self._load_recent(self._profile_name())
        # Lazily-loaded full channel list for dashboard global search.
        self._search_index: list[Stream] | None = None
        self._vod_loaded = False     # movies fetched once per active profile
        self._series_loaded = False  # series fetched once per active profile
        self._decoder_text = "—"     # current decoder, mirrored to Settings
        self._decoder_hw = False
        self._featured_stream = None  # the Spotlight hero's featured channel
        # Larger logos for dashboard tiles, keyed by URL.
        self._home_logo_cache: dict[str, QPixmap] = {}

        # Restore targets (resolved after the relevant fetch completes).
        self._pending_restore_cat = config.state.last_category_id or None
        self._pending_restore_stream = config.state.last_stream_id or None

        # Frameless window: the redesign replaces the native OS title bar
        # with a custom one (see TitleBar / _build_ui). "Maximize" is tracked
        # ourselves (manual full-availableGeometry sizing) rather than via
        # real Qt/OS maximize, which sidesteps the WM_NCCALCSIZE dance a
        # frameless window would otherwise need to avoid covering the taskbar.
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
        self._is_win_maximized = False
        self._pre_maximize_geometry = None

        # Wider than before the persistent sidebar: it now shows on every
        # page (Live TV included), so the default window needs the extra
        # ~230px to keep the same video/OSD width it had previously.
        self.resize(1500, 800)
        self._update_title()

        # --- player core ------------------------------------------------ #
        options = build_mpv_options(config.player, log_handler=mpv_log_handler)
        self.video_widget = MpvGlWidget(options)
        self.controller = PlayerController(self.video_widget.mpv, config.player)
        self.video_container = VideoContainer(self.video_widget, self.controller)
        self.video_container.fullscreen_requested.connect(self._toggle_fullscreen)
        self.video_container.pip_requested.connect(self._toggle_pip)
        self.video_container.skip_back_requested.connect(lambda: self._zap(-1))
        self.video_container.skip_forward_requested.connect(lambda: self._zap(1))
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
        # list_cat stays alive as a headless data model (categories + current
        # selection) — it's never added to a layout / never shown; the
        # visible UI is the #BrowserCatBtn dropdown built below, which drives
        # the exact same currentRow -> currentItemChanged ->
        # _on_category_changed codepath the old visible list used.
        self.list_cat = QListWidget(self)
        self.list_cat.setUniformItemSizes(True)
        self.list_cat.setIconSize(QSize(20, 20))
        self.list_cat.currentItemChanged.connect(self._on_category_changed)
        self.list_cat.currentItemChanged.connect(self._sync_cat_button_text)
        self.list_cat.hide()

        self.ed_filter = QLineEdit()
        self.ed_filter.setObjectName("Filter")
        self.ed_filter.setPlaceholderText("Filter channels…")
        self.ed_filter.setClearButtonEnabled(True)
        self.ed_filter.textChanged.connect(self._apply_channel_filter)
        self.ed_filter.addAction(
            nav_icon("search", theme.TEXT_FAINT, 15), QLineEdit.ActionPosition.LeadingPosition
        )
        filter_pal = self.ed_filter.palette()
        filter_pal.setColor(QPalette.ColorRole.PlaceholderText, QColor(theme.TEXT_FAINT))
        self.ed_filter.setPalette(filter_pal)

        self.list_chan = QListWidget()
        self.list_chan.setObjectName("ChannelList")
        self.list_chan.setUniformItemSizes(True)
        self.list_chan.itemClicked.connect(self._on_channel_clicked)
        self.list_chan.itemActivated.connect(self._on_channel_clicked)
        self.list_chan.currentItemChanged.connect(self._sync_channel_selection)
        self.list_chan.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list_chan.customContextMenuRequested.connect(self._on_channel_menu)
        self.list_chan.verticalScrollBar().valueChanged.connect(
            lambda _v: self._load_visible_epg()
        )
        # The design's selected/hover look is painted entirely by the
        # #ChannelRow item widget (background + theme.draw_active_rail());
        # neutralize the native ::item chrome for this one list only (no
        # color literals here — transparent/none, not a themed hex/rgba —
        # so this stays within the "no hard-coded colors" rule) so it can't
        # show through behind the custom row.
        self.list_chan.setStyleSheet(
            "QListWidget#ChannelList::item, QListWidget#ChannelList::item:hover, "
            "QListWidget#ChannelList::item:selected { background: transparent; "
            "border: none; border-radius: 0; padding: 0; margin: 3px 8px; }"
        )

        # Category header: current category name + caret, opens a themed
        # QMenu (QMenu is already globally styled) listing list_cat's rows.
        self._cat_btn = QPushButton("")
        self._cat_btn.setObjectName("BrowserCatBtn")
        self._cat_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        # Provider category names are sometimes Arabic/RTL — force LTR chrome
        # so "text-align: left" resolves to the physical left edge (see
        # DESIGN.md's AlignAbsolute rule; QPushButton has no setAlignment(),
        # so layoutDirection is the equivalent fix here).
        self._cat_btn.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self._cat_btn.clicked.connect(self._open_category_menu)
        cat_caret = QLabel()
        cat_caret.setObjectName("BrowserCatCaret")
        cat_caret.setPixmap(nav_icon("caret", theme.TEXT_DIM, 14).pixmap(14, 14))
        cat_caret.setCursor(Qt.CursorShape.PointingHandCursor)
        self._cat_caret_forward = _ClickForward(cat_caret, self._open_category_menu)
        cat_row = QHBoxLayout()
        cat_row.setContentsMargins(0, 0, 0, 0)
        cat_row.setSpacing(6)
        cat_row.addWidget(self._cat_btn, 1)
        cat_row.addWidget(cat_caret, 0, Qt.AlignmentFlag.AlignVCenter)

        header = QWidget()
        header_col = QVBoxLayout(header)
        header_col.setContentsMargins(16, 18, 16, 12)
        header_col.setSpacing(12)
        header_col.addLayout(cat_row)
        header_col.addWidget(self.ed_filter)

        # Flat Live TV channel-browser column: SURFACE_DEEP bg, no radius,
        # 1px right border (theme.py's #ChannelBrowser rule) — no card, no
        # splitter handle, flush edge-to-edge with the video stage. Kept as
        # "left_panel" (not renamed) since fullscreen/PiP toggle its
        # visibility by that attribute name.
        self.left_panel = QWidget()
        self.left_panel.setObjectName("ChannelBrowser")
        self.left_panel.setFixedWidth(316)
        browser_col = QVBoxLayout(self.left_panel)
        browser_col.setContentsMargins(0, 0, 0, 0)
        browser_col.setSpacing(0)
        browser_col.addWidget(header)
        browser_col.addWidget(self.list_chan, 1)

        # Live TV page = the browser column + video stage, installed into
        # HomePage's persistent-sidebar shell as PAGE_LIVE — the design keeps
        # the sidebar visible on every screen, Live TV included, rather than
        # swapping to a separate top-level page. Zero page margins / no
        # splitter: everything is flush edge-to-edge per the design.
        live_page = QWidget()
        live_page.setObjectName("Root")
        self._root_layout = QHBoxLayout(live_page)
        self._root_layout.setContentsMargins(0, 0, 0, 0)
        self._root_layout.setSpacing(0)
        self._root_layout.addWidget(self.left_panel)
        self._root_layout.addWidget(self.video_container, 1)

        # Small utility button floating over the video (top-right): reload
        # the current channel / toggle HLS — the design's player screen has
        # no separate header strip, just small icon buttons over the video.
        gear_menu = QMenu(self)
        act_reload = gear_menu.addAction("Reload channel")
        act_reload.triggered.connect(self.controller._reload_current)
        self.act_hls = gear_menu.addAction("Use HLS (.m3u8) for current channel")
        self.act_hls.setCheckable(True)
        self.act_hls.setChecked(self._stream_format == "m3u8")
        self.act_hls.toggled.connect(
            lambda on: self._set_stream_format("m3u8" if on else "ts")
        )
        self.video_container.gear_btn.setMenu(gear_menu)

        # Home page owns the persistent sidebar + every content page
        # (dashboard, Live TV, Favorites, Search, Settings, Guide, VOD…).
        self._home = HomePage(updater.current_version(), logo_loader=self._load_card_logo)
        self._home.set_live_page(live_page)
        self._wire_home()

        # Custom frameless title bar sits above everything.
        self._titlebar = TitleBar()
        self._titlebar.minimize_clicked.connect(self.showMinimized)
        self._titlebar.maximize_clicked.connect(self._toggle_maximize)
        self._titlebar.close_clicked.connect(self.close)
        self._titlebar.drag_requested.connect(self._on_titlebar_drag)
        self._titlebar.double_clicked.connect(self._toggle_maximize)

        root = QWidget()
        root_col = QVBoxLayout(root)
        root_col.setContentsMargins(0, 0, 0, 0)
        root_col.setSpacing(0)
        root_col.addWidget(self._titlebar)
        self._net_banner = self._build_net_banner()
        root_col.addWidget(self._net_banner)
        root_col.addWidget(self._home, 1)
        self.setCentralWidget(root)

        # Border resize grips float above everything (children of the window
        # itself, not the central widget, so they're never clipped by it).
        self._edge_grips = {key: _WindowGrip(self, key, self) for key in _GRIP_EDGES}
        self._layout_edge_grips()

        self._refresh_home()
        self._update_title()

    def _build_net_banner(self) -> QFrame:
        """Full-width 'provider unreachable' strip under the title bar.

        Hidden by default; shown by _on_net_error when a categories/channels
        fetch fails (the empty-app case), hidden again on any successful load.
        """
        banner = QFrame()
        banner.setObjectName("NetBanner")
        row = QHBoxLayout(banner)
        row.setContentsMargins(16, 8, 12, 8)
        row.setSpacing(12)

        self._net_banner_text = QLabel("")
        self._net_banner_text.setObjectName("NetBannerText")
        btn_retry = QPushButton("Retry")
        btn_retry.setObjectName("NetBannerRetry")
        btn_retry.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_retry.clicked.connect(self._retry_after_net_error)
        btn_close = QPushButton("✕")
        btn_close.setObjectName("NetBannerClose")
        btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_close.clicked.connect(self._hide_net_banner)

        row.addWidget(self._net_banner_text, 1)
        row.addWidget(btn_retry)
        row.addWidget(btn_close)
        banner.hide()
        return banner

    def _show_net_banner(self, message: str) -> None:
        self._net_error_active = True
        self._net_banner_text.setText(message)
        # Never over the video in fullscreen/PiP; reappears on exit if unresolved.
        self._net_banner.setVisible(not self._is_fullscreen and not self._is_pip)

    def _hide_net_banner(self) -> None:
        self._net_error_active = False
        self._net_banner.hide()

    def _retry_after_net_error(self) -> None:
        self._hide_net_banner()
        self._load_categories()  # cascades: categories → restore/select → channels

    def _wire_home(self) -> None:
        h = self._home
        h.profile_chosen.connect(self._on_home_profile_chosen)
        h.add_profile_requested.connect(self._add_profile)
        h.edit_profile_requested.connect(self._edit_profile)
        h.remove_profile_requested.connect(self._remove_current_profile)
        h.continue_requested.connect(self._on_home_continue)
        h.live_tv_requested.connect(self._on_live_tv_nav)
        h.channel_chosen.connect(self._on_home_channel_chosen)
        h.category_opened.connect(self._on_search_category)
        h.search_index_requested.connect(self._load_search_index)
        h.guide_requested.connect(self._load_guide)
        h.guide_epg_requested.connect(self._fetch_guide_epg)
        mp = h.movies_page
        mp.load_requested.connect(self._load_movies)
        mp.category_requested.connect(self._load_movies_category)
        mp.info_requested.connect(self._open_movie_detail)
        mp.play_requested.connect(self._play_media)
        mp.download_requested.connect(self._download_media)
        sp = h.series_page
        sp.load_requested.connect(self._load_series)
        sp.category_requested.connect(self._load_series_category)
        sp.info_requested.connect(self._open_series_detail)
        sp.play_requested.connect(self._play_media)
        sp.download_requested.connect(self._download_media)
        h.favorite_toggled.connect(self._toggle_featured_favorite)
        h.format_changed.connect(self._set_stream_format)
        h.low_latency_changed.connect(self._on_settings_low_latency)
        h.check_updates_requested.connect(lambda: self._check_for_updates(silent=False))
        h.account_requested.connect(self._show_account)
        h.hotkeys_requested.connect(self._show_hotkeys)

    def _refresh_home(self) -> None:
        self._home.set_profiles(self._profiles, self._profile_name())
        self._home.set_active_meta(len(self._categories) if self._categories else None)

        cur = self.controller.current_stream
        resume = cur or (self._recent[0] if self._recent else None)
        self._featured_stream = resume
        if resume is not None:
            # Home hero: the program comes from EPG (set_now_next); until then show
            # the channel's category — never the resolution string.
            subtitle = clean_name(getattr(resume, "category", "") or "") or "Live now"
            self._home.set_continue(resume.name, subtitle)
            if getattr(resume, "icon", None):
                self._home.set_continue_logo(resume.icon)
            if getattr(resume, "kind", "live") == "live":
                self._fetch_hero_epg(resume)  # EPG is meaningless for VOD
        else:
            self._home.set_continue(None)
        self._push_home_stats()

        self._home.set_recent(
            [(s, self._relative_time(self._recent_when.get(s.id))) for s in self._recent]
        )
        self._home.set_favorites(self._favorites)
        # "Trending in {current category}" = the channels we already have loaded.
        cur_cat = self.list_cat.currentItem()
        self._home.set_trending(
            cur_cat.text() if cur_cat is not None else "", list(self._channels[:18])
        )
        self._home.set_format(self._stream_format)
        self._home.set_low_latency(self._config.player.low_latency)
        self._home.set_decoder(self._decoder_text, self._decoder_hw)
        info = self._user_info or {}
        self._home.set_account(
            self._profile_name(),
            info.get("status"),
            self._format_expiry(info.get("exp_date")) if info else None,
            (f"{info.get('active_cons', '?')} / {info.get('max_connections', '?')}"
             if info else None),
        )
        if getattr(self, "_titlebar", None) is not None:
            self._titlebar.set_profile(self._profile_name())

    def _on_settings_low_latency(self, on: bool) -> None:
        self.controller.set_low_latency(on)
        self.video_container.osd.sync_from_controller()

    def _toggle_featured_favorite(self) -> None:
        stream = getattr(self, "_featured_stream", None)
        if stream is not None:
            self._toggle_favorite(stream)
            self._home.set_favorites(self._favorites)  # refresh the home row

    def _show_home(self) -> None:
        if self._is_fullscreen:
            self._set_fullscreen(False)
        if self._is_pip:
            self._set_pip(False)
        self._refresh_home()
        self._load_search_index()  # populates the Channels stat + powers search
        self._home.show_dashboard()

    def _show_player(self) -> None:
        self._home.show_live()
        self.video_container.setFocus()

    def _on_home_profile_chosen(self, profile: Profile) -> None:
        if self._active_profile is not None and profile.name == self._active_profile.name:
            self._show_player()
            return
        self._switch_profile(profile, on_applied=self._show_player)

    def _on_home_continue(self) -> None:
        """Resume: keep the live channel if any, else replay the most recent."""
        if self.controller.current_stream is None and self._recent:
            self._on_home_channel_chosen(self._recent[0])
            return
        self._show_player()

    def _on_home_channel_chosen(self, stream: Stream) -> None:
        """Quick-launch a channel picked from the dashboard (recent/fav/search)."""
        self._play_stream(stream)
        row = self._row_for_stream_id(stream.id)
        if row is not None:
            self.list_chan.setCurrentRow(row)
        self._show_player()

    def _on_search_category(self, category) -> None:
        """Open a category (picked in Search) in the Live TV browser."""
        for row in range(self.list_cat.count()):
            if self.list_cat.item(row).data(_ROLE_ID) == category.id:
                self.list_cat.setCurrentRow(row)
                break
        self._show_player()

    # ------------------------------------------------------------------ #
    # Dashboard helpers: recent history, logos, global search
    # ------------------------------------------------------------------ #
    def _load_recent(self, profile_name: str) -> None:
        raw = load_recent(profile_name)
        self._recent = [self._dict_to_stream(d) for d in raw]
        self._recent_when = {
            int(d.get("id", 0)): int(d.get("watched_at", 0) or 0) for d in raw
        }

    def _record_recent(self, stream: Stream) -> None:
        self._recent = [s for s in self._recent if s.id != stream.id]
        self._recent.insert(0, stream)
        self._recent = self._recent[:RECENT_LIMIT]
        self._recent_when[stream.id] = int(time.time())
        save_recent(self._profile_name(), self._recent_dicts())

    def _recent_dicts(self) -> list[dict]:
        out = []
        for s in self._recent:
            d = self._stream_to_dict(s)
            d["watched_at"] = self._recent_when.get(s.id, 0)
            out.append(d)
        return out

    @staticmethod
    def _relative_time(ts: int | None) -> str:
        if not ts:
            return ""
        delta = max(0, int(time.time()) - int(ts))
        if delta < 60:
            return "just now"
        if delta < 3600:
            return f"{delta // 60}m ago"
        if delta < 86400:
            return f"{delta // 3600}h ago"
        return f"{delta // 86400}d ago"

    def _load_card_logo(self, url: str, callback) -> None:
        """Fetch (and cache) a full-size channel logo for the dashboard tiles."""
        cached = self._home_logo_cache.get(url)
        if cached is not None:
            callback(cached)
            return

        def _done(data: bytes | None) -> None:
            if not data:
                return
            pix = QPixmap()
            if pix.loadFromData(data):
                self._home_logo_cache[url] = pix
                callback(pix)

        run_async(
            _fetch_icon_bytes,
            url,
            self._icon_session,
            on_result=_done,
            on_error=lambda _e: None,
        )

    def _load_search_index(self) -> None:
        if self._search_index is not None:
            self._home.set_search_index(self._search_index)
            return
        run_async(
            lambda: self._client.get_streams(None),
            on_result=self._on_search_index,
            on_error=lambda _e: None,
        )

    def _on_search_index(self, streams: list[Stream]) -> None:
        self._search_index = streams
        self._home.set_search_index(streams)
        self._push_home_stats()

    def _push_home_stats(self) -> None:
        """Feed the dashboard's 4-card stats row with real counts."""
        channels = len(self._search_index) if self._search_index is not None else None
        categories = len(self._categories) if self._categories else None
        self._home.set_stats(
            channels, categories, len(self._favorites), len(self._recent)
        )

    # ------------------------------------------------------------------ #
    # TV Guide (EPG grid) — channels + lazy per-row programmes
    # ------------------------------------------------------------------ #
    def _load_guide(self) -> None:
        channels = list(self._channels or self._search_index or [])
        self._home.set_guide_channels(channels[:120])
        if not channels:
            self._load_search_index()  # nothing loaded yet; fetch the full list

    def _fetch_guide_epg(self, stream_id: int) -> None:
        run_async(
            lambda: self._client.get_simple_data_table(stream_id),
            on_result=lambda progs: self._home.set_guide_programmes(stream_id, progs),
            on_error=lambda _e: self._home.set_guide_programmes(stream_id, []),
        )

    # ------------------------------------------------------------------ #
    # Movies / VOD (read-only browse + play)
    # ------------------------------------------------------------------ #
    def _load_movies(self) -> None:
        if getattr(self, "_vod_loaded", False):
            return
        self._vod_loaded = True
        run_async(
            self._client.get_vod_categories,
            on_result=self._home.movies_page.set_categories,
            on_error=lambda _e: None,
        )
        self._load_movies_category(None)

    def _load_movies_category(self, category_id) -> None:
        run_async(
            lambda: self._client.get_vod_streams(category_id),
            on_result=self._home.movies_page.set_items,
            on_error=lambda _e: self._home.movies_page.set_items([]),
        )

    def _open_movie_detail(self, movie) -> None:
        self._home.movies_page.show_detail(movie, {})  # immediate, then enrich
        run_async(
            lambda: self._client.get_vod_info(movie.id),
            on_result=lambda info: self._home.movies_page.show_detail(movie, info),
            on_error=lambda _e: None,
        )

    def _vod_display_title(self, item) -> str:
        """Human title for a playing movie/episode (used by the now-playing
        card, OSD label and download filenames)."""
        if hasattr(item, "season"):  # Episode
            series = getattr(item, "series_name", "")
            tag = f"S{item.season:02d}E{item.episode:02d}"
            title = clean_name(item.title)
            if series and title:
                return f"{series} — {tag} · {title}"
            return f"{tag} · {title}" if title else tag
        return clean_name(item.name)

    def _play_media(self, item) -> None:
        """Play a VOD movie / episode through the existing player (not live)."""
        if hasattr(item, "season"):  # Episode
            url = self._client.build_series_url(item)
        else:  # Movie
            url = self._client.build_vod_url(item)
        # Wrap in a Stream shim: it carries the rich display title
        # ("Series — S01E03 · Title") through the controller/OSD/now-playing
        # pipeline, and .kind="vod"/"series" drives the VOD presentation
        # (seek timeline, no LIVE chip, no live-only OSD controls).
        shim = Stream(
            id=item.id,
            name=self._vod_display_title(item),
            category=getattr(item, "category", ""),
            icon=getattr(item, "icon", None),
            kind="series" if hasattr(item, "season") else "vod",
        )
        self.controller.load(shim, url)
        # Poster/still for the now-playing overlay (EPG doesn't apply to VOD).
        if getattr(item, "icon", None):
            self._load_card_logo(item.icon, self.video_container.now_playing.set_logo)
        self._show_player()
        self._set_vod_presentation(True)

    def _download_media(self, item) -> None:
        """Download a movie/episode to disk (file picker → background stream
        with its own modeless progress dialog)."""
        if hasattr(item, "season"):  # Episode
            url = self._client.build_series_url(item)
        else:  # Movie
            url = self._client.build_vod_url(item)
        title = self._vod_display_title(item)
        ext = (getattr(item, "container", None) or "mp4").lstrip(".")
        safe = re.sub(r'[\\/:*?"<>|]+', " ", title).strip() or "download"
        suggested = os.path.join(
            os.path.join(os.path.expanduser("~"), "Downloads"), f"{safe}.{ext}"
        )
        # The account allows a single connection: a download occupies it just
        # like a playing stream, so warn before starting one during playback.
        if self.controller.current_stream is not None:
            answer = QMessageBox.question(
                self,
                "Download while playing?",
                "Your IPTV account allows one connection at a time.\n"
                "Downloading now may interrupt playback, or the download "
                "may fail until you stop watching.\n\nStart the download anyway?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        path, _filter = QFileDialog.getSaveFileName(
            self, "Save download as", suggested, f"Video (*.{ext});;All files (*.*)"
        )
        if not path:
            return
        dialog = DownloadDialog(title, url, path, self)
        self._downloads.append(dialog)  # parented too — list is belt & braces
        dialog.show()

    def _set_vod_presentation(self, on: bool) -> None:
        """Hide/show the live channel browser around the video. The browser
        lists live channels — leaving it up next to a playing movie reads as
        if the movie were one of them."""
        self._vod_mode = on
        if not self._is_fullscreen and not self._is_pip:
            self.left_panel.setVisible(not on)

    def _on_live_tv_nav(self) -> None:
        """Sidebar 'Live TV' while a movie plays: bring the channel browser
        back so a channel can be picked (the movie keeps playing until then)."""
        if self._vod_mode:
            self._set_vod_presentation(False)
        self._show_player()

    # ------------------------------------------------------------------ #
    # Series (read-only browse + play)
    # ------------------------------------------------------------------ #
    def _load_series(self) -> None:
        if getattr(self, "_series_loaded", False):
            return
        self._series_loaded = True
        run_async(
            self._client.get_series_categories,
            on_result=self._home.series_page.set_categories,
            on_error=lambda _e: None,
        )
        self._load_series_category(None)

    def _load_series_category(self, category_id) -> None:
        run_async(
            lambda: self._client.get_series(category_id),
            on_result=self._home.series_page.set_items,
            on_error=lambda _e: self._home.series_page.set_items([]),
        )

    def _open_series_detail(self, series) -> None:
        self._home.series_page.show_detail(series, {}, [])  # immediate shell

        def _done(info) -> None:
            episodes = XtreamClient.parse_episodes(info)
            self._home.series_page.show_detail(series, info, episodes)

        run_async(
            lambda: self._client.get_series_info(series.id),
            on_result=_done,
            on_error=lambda _e: None,
        )

    def _fetch_hero_epg(self, stream: Stream) -> None:
        """Best-effort now/next for the dashboard hero (read-only EPG metadata —
        never opens a stream, so it's safe alongside the one live connection)."""
        sid = stream.id
        self._hero_epg_target = sid
        run_async(
            lambda: self._client.get_short_epg(sid, 3),
            on_result=lambda listings: self._on_hero_epg(sid, listings),
            on_error=lambda _e: None,
        )

    def _on_hero_epg(self, sid: int, listings) -> None:
        if getattr(self, "_hero_epg_target", None) != sid:
            return  # a newer hero superseded this fetch
        now_t, next_t, frac = self._parse_now_next(listings)
        if now_t or next_t:
            self._home.set_now_next(now_t, next_t, frac)

    def _fetch_now_playing(self, stream: Stream) -> None:
        """Feed the player's now-playing overlay: logo + current programme
        (both read-only — the logo is cached, EPG is metadata, no stream)."""
        card = self.video_container.now_playing
        if getattr(stream, "icon", None):
            self._load_card_logo(stream.icon, card.set_logo)
        sid = stream.id
        self._now_playing_target = sid
        run_async(
            lambda: self._client.get_short_epg(sid, 4),
            on_result=lambda listings: self._on_now_playing_epg(sid, listings),
            on_error=lambda _e: None,
        )

    def _on_now_playing_epg(self, sid: int, listings) -> None:
        if getattr(self, "_now_playing_target", None) != sid:
            return
        cur = self.controller.current_stream
        if cur is None or cur.id != sid:
            return
        title, start, end, frac = self._now_programme(listings)
        self.video_container.now_playing.set_program(title, start, end, frac)

    @staticmethod
    def _epg_rows(listings) -> list[tuple[int, int, str]]:
        """Decode + sort short-EPG listings into (start, stop, title) rows."""
        rows: list[tuple[int, int, str]] = []
        if not isinstance(listings, list):
            return rows
        for item in listings:
            if not isinstance(item, dict):
                continue
            try:
                start = int(item.get("start_timestamp"))
                stop = int(item.get("stop_timestamp"))
            except (TypeError, ValueError):
                continue
            raw = item.get("title") or ""
            try:
                title = base64.b64decode(raw).decode("utf-8", "replace").strip()
            except (ValueError, TypeError):
                title = str(raw)
            rows.append((start, stop, title))
        rows.sort()
        return rows

    @staticmethod
    def _hhmm(ts: int) -> str:
        try:
            return datetime.datetime.fromtimestamp(ts).strftime("%H:%M")
        except (ValueError, OSError, OverflowError):
            return ""

    @staticmethod
    def _now_programme(listings) -> tuple[str | None, str, str, float]:
        """Current programme as (title, start_hhmm, end_hhmm, fraction)."""
        now = int(time.time())
        for start, stop, title in MainWindow._epg_rows(listings):
            if start <= now < stop:
                frac = (now - start) / (stop - start) if stop > start else 0.0
                return (
                    title,
                    MainWindow._hhmm(start),
                    MainWindow._hhmm(stop),
                    max(0.0, min(1.0, frac)),
                )
        return (None, "", "", 0.0)

    @staticmethod
    def _parse_now_next(listings) -> tuple[str | None, str | None, float]:
        rows = MainWindow._epg_rows(listings)
        if not rows:
            return (None, None, 0.0)
        now = int(time.time())
        current = upcoming = None
        for i, (start, stop, title) in enumerate(rows):
            if start <= now < stop:
                current = (start, stop, title)
                if i + 1 < len(rows):
                    upcoming = rows[i + 1]
                break
        if current is None:
            for row in rows:
                if row[0] >= now:
                    upcoming = row
                    break
        if current:
            start, stop, title = current
            frac = (now - start) / (stop - start) if stop > start else 0.0
            return (title, upcoming[2] if upcoming else None, max(0.0, min(1.0, frac)))
        if upcoming:
            return (None, upcoming[2], 0.0)
        return (None, None, 0.0)

    # ------------------------------------------------------------------ #
    # Category dropdown (list_cat stays a headless data model — see
    # _build_ui) + lazy per-row EPG for the flat channel browser
    # ------------------------------------------------------------------ #
    def _open_category_menu(self) -> None:
        """The '#BrowserCatBtn' click handler: a themed QMenu (QMenu is
        already globally styled) listing every row of the headless list_cat
        model. Picking one just drives list_cat's currentRow, i.e. the exact
        same currentItemChanged -> _on_category_changed codepath the old
        visible category list used to trigger by click — no forked logic."""
        menu = QMenu(self)
        for row in range(self.list_cat.count()):
            item = self.list_cat.item(row)
            action = menu.addAction(item.icon(), item.text())
            action.triggered.connect(lambda _checked=False, r=row: self.list_cat.setCurrentRow(r))
        menu.exec(self._cat_btn.mapToGlobal(self._cat_btn.rect().bottomLeft()))

    def _sync_cat_button_text(self, current: QListWidgetItem, _prev) -> None:
        """Keep the visible '#BrowserCatBtn' label in sync with list_cat's
        current row — a separate slot from _on_category_changed so that
        method's existing signature/behavior stays untouched."""
        if current is not None:
            self._cat_btn.setText(current.text())

    def _sync_channel_selection(
        self, current: QListWidgetItem | None, previous: QListWidgetItem | None
    ) -> None:
        """Drive the custom #ChannelRow 'selected' look (background + the
        floating theme.draw_active_rail() bar) off Qt's own current-item
        tracking, which setCurrentRow()/clicking/keyboard nav already update
        exactly as before — this only changes what repaints, not any
        selection/keyboard-nav behavior."""
        if previous is not None:
            prow = self.list_chan.row(previous)
            if 0 <= prow < len(self._chan_row_widgets):
                self._chan_row_widgets[prow].set_selected(False)
        if current is not None:
            crow = self.list_chan.row(current)
            if 0 <= crow < len(self._chan_row_widgets):
                self._chan_row_widgets[crow].set_selected(True)

    def _load_visible_epg(self) -> None:
        """Lazily fetch the current-programme line for #ChannelRow items
        scrolled into view — get_short_epg is read-only metadata (never
        opens a stream, safe alongside the one live connection), cached by
        stream id so re-scrolling never re-fetches, and routed through the
        same run_async background-worker pattern as _fetch_hero_epg /
        _fetch_now_playing."""
        rows = self._chan_row_widgets
        if not rows:
            return
        viewport = self.list_chan.viewport()
        top = self.list_chan.indexAt(viewport.rect().topLeft())
        bottom = self.list_chan.indexAt(viewport.rect().bottomLeft())
        if not top.isValid() and not bottom.isValid():
            # Nothing resolvably visible (e.g. the filter currently hides
            # every row) — bail rather than guess "the whole list", which
            # would mass-fetch EPG for every channel at once.
            return
        start = top.row() if top.isValid() else 0
        end = bottom.row() if bottom.isValid() else len(rows) - 1
        end = min(end, len(rows) - 1)
        gen = self._channel_generation
        for row in range(start, end + 1):
            if row >= len(self._channels):
                break
            sid = self._channels[row].id
            if sid in self._epg_cache:
                rows[row].set_program(self._epg_cache[sid])
                continue
            if sid in self._epg_fetching:
                continue
            self._epg_fetching.add(sid)
            run_async(
                lambda sid=sid: self._client.get_short_epg(sid, 3),
                on_result=lambda listings, sid=sid, gen=gen: self._on_row_epg(sid, gen, listings),
                on_error=lambda _e, sid=sid: self._epg_fetching.discard(sid),
            )

    def _on_row_epg(self, sid: int, gen: int, listings) -> None:
        self._epg_fetching.discard(sid)
        if gen != self._channel_generation:
            return  # a newer category/profile selection superseded this fetch
        title, _start, _end, _frac = self._now_programme(listings)
        self._epg_cache[sid] = title
        # This provider is known to sometimes return empty EPG for a channel;
        # that's not an error — set_program("" ) just leaves the line blank.
        row = self._row_for_stream_id(sid)
        if row is not None and row < len(self._chan_row_widgets):
            self._chan_row_widgets[row].set_program(title)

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
        if getattr(self, "_titlebar", None) is not None:
            self._titlebar.set_profile(name)

    def _switch_profile(self, profile: Profile, on_applied=None) -> None:
        if self._active_profile is not None and profile.name == self._active_profile.name:
            if on_applied:
                on_applied()
            return
        self._set_status(f"Switching to {profile.name}…")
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
        self._set_status(f"Couldn't switch to {profile.name}")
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
        self._hls_fallback_ids.clear()  # stream ids are per-provider
        self._load_recent(profile.name)
        self._search_index = None    # re-fetched lazily for the new account
        self._vod_loaded = False     # movies reload for the new account
        self._series_loaded = False  # series reload for the new account
        self._pending_restore_cat = None
        self._pending_restore_stream = None

        self._channels = []
        self.list_chan.clear()
        self._chan_row_widgets = []
        # Stream ids are per-provider — cached EPG text from the old account
        # could otherwise land on a coincidentally-same-id channel here.
        self._epg_cache.clear()
        self._epg_fetching.clear()
        self._channel_generation += 1  # invalidate any in-flight stream fetches
        self.video_container.osd.set_channel_name("")
        self._update_title()
        self._refresh_home()
        self._load_categories()
        self._set_status(f"Switched to {profile.name}")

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

    def _edit_profile(self, profile: Profile) -> None:
        """Edit a saved playlist's nickname / host / username / password."""
        idx = next((i for i, p in enumerate(self._profiles) if p is profile), None)
        if idx is None:
            idx = next(
                (i for i, p in enumerate(self._profiles) if p.name == profile.name), None
            )
        if idx is None:
            return
        dlg = ProfileDialog(self, profile=profile, title=f"Edit '{profile.name}'")
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        updated = dlg.profile  # validated, host normalized
        old_name = profile.name

        # Keep nicknames unique across the other profiles.
        others = {p.name for j, p in enumerate(self._profiles) if j != idx}
        if updated.name in others:
            i = 2
            while f"{updated.name} ({i})" in others:
                i += 1
            updated.name = f"{updated.name} ({i})"

        renamed = updated.name != old_name
        creds_changed = (
            updated.host != profile.host
            or updated.username != profile.username
            or updated.password != profile.password
        )
        is_active = old_name == self._profile_name()

        if renamed:
            rename_profile_data(old_name, updated.name)  # move favorites + history
        self._profiles[idx] = updated
        save_profiles(self._profiles)

        if is_active:
            self._active_profile = updated
            self._config.state.active_profile = updated.name
            self._client = XtreamClient(updated.host, updated.username, updated.password)
            self._user_info = dlg.user_info or self._user_info
            self._config.xtream = XtreamConfig(
                updated.host, updated.username, updated.password
            )
            # Favorites / recently-watched may have moved to the new nickname.
            self._favorites = [
                self._dict_to_stream(d) for d in load_favorites(self._profile_name())
            ]
            self._fav_ids = {s.id for s in self._favorites}
            self._load_recent(self._profile_name())
            self._update_title()
            if creds_changed:
                # Different account/login -> drop the old stream and reload.
                try:
                    self.controller.stop()
                except Exception:  # pragma: no cover
                    pass
                self._config.state.last_stream_id = 0
                self._config.state.last_category_id = ""
                self._search_index = None
                self._channels = []
                self.list_chan.clear()
                self._chan_row_widgets = []
                self._epg_cache.clear()
                self._epg_fetching.clear()
                self._channel_generation += 1
                self.video_container.osd.set_channel_name("")
                self._pending_restore_cat = None
                self._pending_restore_stream = None
                self._load_categories()
            save_config(self._config)
        self._refresh_home()
        self._set_status(f"Saved '{updated.name}'")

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
            self._set_status(f"Removed '{cur.name}', now on '{nxt.name}'")

        # Validate the target BEFORE removing, so a failure leaves us untouched.
        run_async(
            client.authenticate,
            on_result=_on_ok,
            on_error=lambda exc: self._on_switch_error(nxt, exc),
        )

    def _set_status(self, message: str) -> None:
        """Best-effort status text — the design has no status bar on any
        screen (removed along with the decode-color label; decoder state is
        already shown by Settings' green NVDEC pill), so this is log-only."""
        log.debug(message)

    def _wire_controller(self) -> None:
        self.controller.state_changed.connect(self._set_status)
        self.controller.hwdec_ok.connect(self._on_hwdec_ok)
        self.controller.hwdec_warning.connect(self._on_hwdec_warning)
        self.controller.stream_unhealthy.connect(self._on_stream_unhealthy)

    def _on_stream_unhealthy(self, stream: Stream) -> None:
        """The .ts stream keeps looping/replaying old content — fall back to
        the provider's HLS endpoint for this channel (fresh segments, near the
        live edge) and retry once. If already on HLS, leave it to the existing
        'Channel unavailable' overlay."""
        current = self.controller.current_stream
        if current is None or current.id != stream.id:
            return  # user already zapped away
        if self._stream_format == "m3u8" or stream.id in self._hls_fallback_ids:
            return  # already on HLS — don't retry in a loop
        self._hls_fallback_ids.add(stream.id)
        log.warning(
            "Stream %r (id=%s) unhealthy on .ts — falling back to HLS.",
            stream.name,
            stream.id,
        )
        # No status bar in this design — _set_status logs; the user-visible
        # cue is the zap banner flash when the HLS retry loads.
        self._set_status(f"{stream.name}: stream unstable — switching to HLS…")
        # Deferred one event-loop turn: this handler can run BEFORE the
        # overlay's own watchdog.failed slot (connection order), and retrying
        # synchronously would let a stale "Channel unavailable" overlay be
        # painted after the fresh load. Deferring lets every failed/unhealthy
        # slot finish first; the retry's channel_changed then hides the overlay.
        def _retry() -> None:
            cur = self.controller.current_stream
            if cur is not None and cur.id == stream.id:
                self._play_stream(stream)

        QTimer.singleShot(0, _retry)

    # ------------------------------------------------------------------ #
    # Updates (GitHub Releases)
    # ------------------------------------------------------------------ #
    def _check_for_updates(self, silent: bool = True) -> None:
        if not silent:
            self._set_status("Checking for updates…")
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
        self._set_status("Loading categories…")
        run_async(
            self._client.get_categories,
            on_result=self._on_categories,
            on_error=self._on_net_error,
        )

    def _on_categories(self, categories: list) -> None:
        self._hide_net_banner()  # provider is answering again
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
            item = QListWidgetItem(self._cat_icon, clean_name(cat.name))
            item.setData(_ROLE_ID, cat.id)
            self.list_cat.addItem(item)
        self.list_cat.blockSignals(False)
        self._set_status(f"{len(categories)} categories")
        self._home.set_active_meta(len(categories) if categories else None)
        self._home.set_search_categories(categories)
        self._push_home_stats()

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
        self._set_status("Loading channels…")
        run_async(
            lambda: self._client.get_streams(category_id),
            on_result=lambda streams: self._on_streams(streams, gen),
            on_error=self._on_net_error,
        )

    def _on_streams(self, streams: list[Stream], gen: int) -> None:
        if gen != self._channel_generation:
            return  # a newer category selection superseded this fetch
        self._hide_net_banner()  # provider is answering again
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
        self._chan_row_widgets = []
        for stream in self._channels:
            name = clean_name(stream.name)
            # item.setText() is never painted (setItemWidget takes over all
            # visual rendering below) — it's kept purely as the searchable
            # text _apply_channel_filter already reads via item.text().
            item = QListWidgetItem(name)
            item.setData(_ROLE_ID, stream.id)
            row_widget = _ChannelRow()
            row_widget.set_channel(name)
            row_widget.set_program(self._epg_cache.get(stream.id))
            item.setSizeHint(row_widget.sizeHint())
            self.list_chan.addItem(item)
            self.list_chan.setItemWidget(item, row_widget)
            self._chan_row_widgets.append(row_widget)
        self._set_status(status)
        self._apply_channel_filter()  # also triggers the initial visible-row EPG fetch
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
        if self._vod_mode:
            self._set_vod_presentation(False)
        fmt = "m3u8" if stream.id in self._hls_fallback_ids else self._stream_format
        url = self._client.build_url(stream, fmt)
        self.controller.load(stream, url)
        self._config.state.last_stream_id = stream.id
        if stream.category_id:
            self._config.state.last_category_id = stream.category_id
        self._record_recent(stream)
        self._fetch_now_playing(stream)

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
        # The list item carries the star ICON; the text stays emoji-free.
        return f"Favorites ({len(self._favorites)})"

    def _update_fav_category_label(self) -> None:
        if self.list_cat.count() and self.list_cat.item(0).data(_ROLE_ID) == _FAV_CAT:
            label = self._fav_label()
            self.list_cat.item(0).setText(label)
            current = self.list_cat.currentItem()
            if current is not None and current.data(_ROLE_ID) == _FAV_CAT:
                self._cat_btn.setText(label)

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
    # Frameless window chrome: drag, maximize/restore, edge resize
    # ------------------------------------------------------------------ #
    def _toggle_maximize(self) -> None:
        if self._is_win_maximized:
            self._is_win_maximized = False
            self._titlebar.set_maximized(False)
            if self._pre_maximize_geometry is not None:
                self.setGeometry(self._pre_maximize_geometry)
        else:
            self._pre_maximize_geometry = self.geometry()
            self._enter_maximized()

    def _enter_maximized(self) -> None:
        screen = self.screen() or QApplication.primaryScreen()
        if screen is not None:
            self.setGeometry(screen.availableGeometry())
        self._is_win_maximized = True
        self._titlebar.set_maximized(True)

    def _on_titlebar_drag(self) -> None:
        if self._is_win_maximized:
            self._toggle_maximize()  # restore first so the window follows the cursor
        self._native_move()

    def _native_move(self) -> bool:
        """Drag the whole window via the OS move-loop (see VideoContainer's
        identical PiP-drag trick for why: smooth, and lets Aero Snap work)."""
        if not sys.platform.startswith("win"):
            return False
        try:
            import ctypes

            hwnd = int(self.winId())
            user32 = ctypes.windll.user32
            user32.ReleaseCapture()
            user32.SendMessageW(hwnd, 0x00A1, 0x0002, 0)  # WM_NCLBUTTONDOWN/HTCAPTION
        except Exception:  # pragma: no cover - defensive
            log.debug("Native window move failed.", exc_info=True)
            return False
        return True

    def _layout_edge_grips(self) -> None:
        """Position the thin border-resize grips (see _WindowGrip below) —
        the frameless window has no OS-drawn frame to grab for resizing."""
        t, c = 6, 14  # edge thickness / corner size
        w, h = self.width(), self.height()
        mid_w, mid_h = max(0, w - 2 * c), max(0, h - 2 * c)
        geos = {
            "top": (c, 0, mid_w, t),
            "bottom": (c, h - t, mid_w, t),
            "left": (0, c, t, mid_h),
            "right": (w - t, c, t, mid_h),
            "topleft": (0, 0, c, c),
            "topright": (w - c, 0, c, c),
            "bottomleft": (0, h - c, c, c),
            "bottomright": (w - c, h - c, c, c),
        }
        # PiP has its own aspect-locked resize handles (video_container.py);
        # the free-resize window grips would fight with them.
        visible = not self._is_fullscreen and not self._is_win_maximized and not self._is_pip
        for key, grip in self._edge_grips.items():
            grip.setGeometry(*geos[key])
            grip.setVisible(visible)
            grip.raise_()

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt override)
        super().resizeEvent(event)
        self._layout_edge_grips()
        self._load_visible_epg()  # a taller/shorter window may reveal new rows

    def _apply_channel_filter(self, *_args) -> None:
        text = self.ed_filter.text().strip().lower()
        for row in range(self.list_chan.count()):
            item = self.list_chan.item(row)
            item.setHidden(bool(text) and text not in item.text().lower())
        self._load_visible_epg()  # filtering changes which rows are visible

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
        if 0 <= row < len(self._chan_row_widgets):
            self._chan_row_widgets[row].set_logo_pixmap(pix)

    # ------------------------------------------------------------------ #
    # Decoder indicator
    # ------------------------------------------------------------------ #
    def _on_hwdec_ok(self, name: str) -> None:
        # No status-bar decode label any more (design has no status bar on
        # any screen) — the decoder state lives solely in Settings' green
        # NVDEC pill via self._home.set_decoder(), already correct/untouched.
        self._decoder_text, self._decoder_hw = f"{name} (HW)", True
        self._home.set_decoder(self._decoder_text, True)

    def _on_hwdec_warning(self, message: str) -> None:
        self._decoder_text, self._decoder_hw = "Software", False
        self._home.set_decoder(self._decoder_text, False)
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
        # ts/m3u8 only applies to live URLs — don't rebuild a playing movie/
        # episode into a bogus /live/ URL.
        if changed and current is not None and getattr(current, "kind", "live") == "live":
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
            "Left / Right — skip 10s back / forward (movies and episodes)\n"
            "Esc — exit fullscreen / PiP\n"
            "Double-click video — toggle fullscreen",
        )

    # ------------------------------------------------------------------ #
    # Fullscreen
    # ------------------------------------------------------------------ #
    def _set_chrome_compact(self, compact: bool) -> None:
        """Live TV's page margins are always zero now (the flat #ChannelBrowser
        column sits flush edge-to-edge with the video, no GlassPanel/splitter
        padding) — kept as a no-op-ish method so the fullscreen/PiP call
        sites below don't need to change."""
        self._root_layout.setContentsMargins(0, 0, 0, 0)

    def _toggle_fullscreen(self) -> None:
        self._set_fullscreen(not self._is_fullscreen)

    def _set_fullscreen(self, on: bool) -> None:
        if on == self._is_fullscreen:
            return
        if on and self._is_pip:
            self._set_pip(False)
        if on:
            self._home.show_live()
        self._is_fullscreen = on
        self._titlebar.setVisible(not on)
        self._net_banner.setVisible(not on and self._net_error_active)
        self._home.set_chrome_visible(not on)
        self.left_panel.setVisible(not on and not self._vod_mode)
        self.video_container.set_fullscreen(on)
        self._set_chrome_compact(on)
        self._layout_edge_grips()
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
            self._home.show_live()
        self._is_pip = on
        self._set_chrome_compact(on)
        # PiP has its own aspect-locked resize handles (video_container.py);
        # the free-resize window grips would fight with them.
        for grip in self._edge_grips.values():
            grip.setVisible(not on)

        if on:
            # Remember how to restore (incl. whether the app was maximized).
            self._pre_pip_maximized = self._is_win_maximized
            self._pre_pip_geometry = self.normalGeometry()
            self._titlebar.setVisible(False)
            self._net_banner.setVisible(False)
            self._home.set_chrome_visible(False)
            self.left_panel.setVisible(False)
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
            self._is_win_maximized = False
            self.setWindowState(Qt.WindowState.WindowNoState)
            self.show()  # re-show is required after changing window flags
            self.setGeometry(rect)  # applied after show() so it actually sticks
            self.video_container.setFocus()
        else:
            self.video_container.set_pip(False)
            self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, False)
            self._titlebar.setVisible(True)
            self._net_banner.setVisible(self._net_error_active)
            self._home.set_chrome_visible(True)
            self.left_panel.setVisible(not self._vod_mode)
            if self._pre_pip_maximized:
                self.show()
                self._enter_maximized()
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
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_Right) and not self.controller.is_live:
            # VOD only — live TS streams aren't seekable.
            self.controller.seek(-10 if key == Qt.Key.Key_Left else 10)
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
        self._set_status(msg)
        log.error("Network error: %s", msg)
        host = (getattr(self._client, "host", "") or "").split("://")[-1].strip("/")
        detail = msg if len(msg) <= 140 else msg[:137] + "…"
        self._show_net_banner(
            f"Can't reach the provider ({host}) — the server may be down.  {detail}"
        )

    def closeEvent(self, event) -> None:  # noqa: N802
        # Persist last-watched channel + prefs.
        current_item = self.list_cat.currentItem()
        if current_item is not None and current_item.data(_ROLE_ID):
            self._config.state.last_category_id = current_item.data(_ROLE_ID)
        current = self.controller.current_stream
        # Live channels only: a movie/episode id would be restored as a live
        # stream id at next launch and tune a random (or dead) channel.
        if current is not None and getattr(current, "kind", "live") == "live":
            self._config.state.last_stream_id = current.id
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
