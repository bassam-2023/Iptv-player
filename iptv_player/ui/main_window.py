"""Main window: category/channel browser + embedded video, OSD, hotkeys.

Layout (flat, edge-to-edge):  [ #ChannelBrowser column ] [ Video + overlays ]

The window owns the mpv GL widget, the :class:`PlayerController`, and the
:class:`VideoContainer`. It handles channel selection, hotkeys, fullscreen, and
persistence of the last-watched channel + player prefs.
"""

from __future__ import annotations

import base64
import bisect
import datetime
import logging
import os
import re
import sys
import time
from collections import OrderedDict

import requests
from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, QRectF, QSize, Qt, QThreadPool, QTimer
from PySide6.QtGui import (
    QColor,
    QCursor,
    QFont,
    QFontMetrics,
    QImage,
    QPainter,
    QPainterPath,
    QPalette,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QAbstractSpinBox,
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
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionButton,
    QTextEdit,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from .. import updater
from ..config import (
    RECENT_LIMIT,
    Config,
    Profile,
    XtreamConfig,
    delete_profile_data,
    get_active_profile,
    load_favorites,
    load_profiles,
    load_progress,
    load_recent,
    progress_key,
    rename_profile_data,
    save_config,
    save_favorites,
    save_profiles,
    save_progress,
    save_recent,
    take_corrupt_notices,
    corrupt_notice_text,
)
from ..player.controller import PlayerController, build_mpv_options
from ..player.gl_widget import MpvGlWidget
from ..xtream import XtreamClient
from ..xtream.client import error_summary, make_session
from ..xtream.models import Episode, Movie, Stream
from . import download, image_cache, motion, theme
from .home_page import HomePage
from .live_browser import CategoryGrid, WatchColumn, WatchInfo
from .icons import (
    category_icon, favorite_icon, logo_tile, nav_icon, osd_icon, paint_hue_block,
    win_icon,
)
from . import dialogs
from .menus import add_header
from .login import ProfileDialog
from .textfmt import clean_name, hue_for, initials, quality_of
from .download import DownloadDialog
from .titlebar import TitleBar
from .update_dialog import UpdateDialog
from .video_container import VideoContainer
from .widgets import EmptyState
from .workers import clear_image_queue, promote, run_async

log = logging.getLogger(__name__)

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


_ROLE_ID = Qt.ItemDataRole.UserRole
_FAV_CAT = "__favorites__"  # sentinel category id for the Favorites pseudo-category
_RECENT_CAT = "__recent__"  # ... and for the Recently watched one
_PSEUDO_CATS = (_FAV_CAT, _RECENT_CAT)

# Live TV channel list (model/view): each QListWidgetItem only carries data and
# _ChannelDelegate paints the row, so a 15k-channel "All channels" costs one
# light item per channel and only the ~15 on-screen rows are ever painted.
_ROLE_PROGRAM = Qt.ItemDataRole.UserRole + 1  # now-playing title (None = unknown, "" = none)
# (start, stop, next title, next start) of the show on air, or None — the
# row's progress bar + "21:27 Next show" line.
_ROLE_EPG = Qt.ItemDataRole.UserRole + 2
_ROW_PITCH = 72  # row height: a 68px card + 2px gap above and below
_ROW_LOGO = 44  # logo / initials block edge (logical px)
_ROW_PREFETCH = 4  # rows above/below the viewport that also get EPG + logos
_VISIBLE_DEBOUNCE_MS = 120  # scroll/resize settle time before fetching
_FILTER_DEBOUNCE_MS = 150  # typing settle time before re-filtering
_EPG_MAX_INFLIGHT = 4  # concurrent row get_short_epg calls (shared global pool)
_EPG_EMPTY_TTL = 600  # s to trust an empty/failed EPG answer before refetching
_ICON_CACHE_MAX = 600  # downscaled row logos kept (LRU)
_CARD_LOGO_EDGE = 1280  # longest edge kept for dashboard/poster/backdrop art
_CARD_CACHE_BYTES = 96 * 1024 * 1024  # decoded-size budget for that art (LRU)
_FETCH_STALE_S = 30.0  # an in-flight marker older than this is presumed lost
_ART_PRIORITY = 1  # image-pool priority of the now-playing card's art (grid posters: 0)

# Session cache for provider catalogues (A8): answers are reused for this
# long, so hopping between chips / categories / pages doesn't refetch them.
# Only successes are cached; everything is dropped on a profile switch.
_CACHE_TTL_LIVE_S = 10 * 60
_CACHE_TTL_VOD_S = 30 * 60
_CACHE_MAX_ENTRIES = 48
_GUIDE_LIMIT = 1500  # channels handed to the TV Guide (it paints lazily)
_HOME_SAMPLE = 18  # tiles on Home's "From {category}" shelf
_COUNT_SUFFIX = re.compile(r"\s*\(\s*[\d,.]+\s*\)\s*$")  # "Favorites (5)" -> "Favorites"
_HERO_EPG_TTL_S = 60.0  # a Home revisit reuses the hero's now/next this long
# Movie / episode resume positions (config.load_progress / save_progress).
_PROGRESS_SAMPLE_MS = 5000  # how often the playing position is sampled
_PROGRESS_SAVE_S = 20.0  # at most one progress.json write per this many s
_RESUME_MIN_S = 30.0  # below this nothing is recorded / resumed
_RESUME_DONE_FRAC = 0.95  # at or past this the title counts as watched
_SAVE_DEBOUNCE_MS = 1500  # config.toml / recent.json write coalescing
_MIN_WINDOW = (900, 580)  # sidebar + channel column + a usable video stage
# PiP floor: below the PiP resize handles' own minimum (video_container.py)
# so they stay the real limit. Non-zero on purpose: a 0x0 minimum hands the
# floor back to the layout, which still sizes for the hidden chrome.
_PIP_MIN_WINDOW = (160, 90)
_CAPTION_BTNS_W = 3 * 46  # min/max/close cluster in the title bar (titlebar.py)
_TITLEBAR_H = 40


class _ElidingButton(QPushButton):
    """#BrowserTitle: a QPushButton whose label is elided (ElideRight) to
    its real content width — QPushButton never elides, so a long provider
    category name was sliced mid-glyph at the column edge. ``set_full_text``
    keeps the whole name (also the tooltip while it's elided); the visible
    text is re-fitted on every resize / font change. Horizontal size policy
    Ignored: the full name's sizeHint can't push the count / caret out of
    the fixed-width column."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._full = ""
        policy = self.sizePolicy()
        policy.setHorizontalPolicy(QSizePolicy.Policy.Ignored)
        self.setSizePolicy(policy)

    def full_text(self) -> str:
        return self._full

    def set_full_text(self, text: str) -> None:
        self._full = text or ""
        self._fit()

    def _fit(self) -> None:
        opt = QStyleOptionButton()
        self.initStyleOption(opt)
        # the QSS box (border + padding) is outside the contents rect
        avail = self.style().subElementRect(
            QStyle.SubElement.SE_PushButtonContents, opt, self
        ).width()
        shown = self.fontMetrics().elidedText(self._full, Qt.TextElideMode.ElideRight, max(0, avail))
        if shown != self.text():
            self.setText(shown)
        tip = self._full if shown != self._full else ""
        if tip != self.toolTip():
            self.setToolTip(tip)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._fit()

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._fit()  # the QSS font/padding arrives with polish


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


def _fetch_image(url: str, session: requests.Session, max_edge: int) -> QImage | None:
    """Worker-thread half of a logo/poster fetch: the downscaled copy from
    the on-disk image cache, else download, decode, downscale to
    ``max_edge`` px on the long side and cache it. QImage is safe off the
    GUI thread (QPixmap is not), so the GUI thread only pays
    QPixmap.fromImage(), never holds a full-resolution decode and never
    touches the disk."""
    img = image_cache.load(url, max_edge)
    if img is not None:
        return img
    data = _fetch_icon_bytes(url, session)
    if not data:
        return None
    img = QImage()
    if not img.loadFromData(data) or img.isNull():
        return None
    if max(img.width(), img.height()) > max_edge:
        img = img.scaled(
            max_edge,
            max_edge,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        image_cache.store(url, max_edge, img)
    else:
        image_cache.store(url, max_edge, img, original=data)  # as downloaded
    return img


_QCOLOR_CACHE: dict[str, QColor] = {}


def _qcolor(token: str) -> QColor:
    """QColor for a theme token string — ``#hex`` or the QSS ``rgba(r,g,b,a)``
    form (alpha 0-255), which QColor's own parser rejects. Cached per string,
    so an accent change (new token strings) simply adds entries."""
    color = _QCOLOR_CACHE.get(token)
    if color is None:
        m = re.fullmatch(r"\s*rgba\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)\s*", token)
        color = QColor(*(int(g) for g in m.groups())) if m else QColor(token)
        _QCOLOR_CACHE[token] = color
    return color


class _KeyFilter(QObject):
    """Routes key presses on ``widget`` to ``handler(event) -> bool`` (True =
    consumed) through an event filter (works on a stock widget instance).
    Gives the Live TV filter box list-navigation keys (Up/Down/Enter/Esc)."""

    def __init__(self, widget: QWidget, handler) -> None:
        super().__init__(widget)
        self._handler = handler
        widget.installEventFilter(self)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.KeyPress:
            return bool(self._handler(event))
        return False


class _ShowHook(QObject):
    """Calls ``callback()`` whenever ``widget`` is shown. The channel list is
    usually populated while another page is on screen (nothing is visible to
    fetch EPG/logos for), so the fetch has to re-run when Live TV appears."""

    def __init__(self, widget: QWidget, callback) -> None:
        super().__init__(widget)
        self._callback = callback
        widget.installEventFilter(self)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.Show:
            self._callback()
        return False


_QUALITY_TAIL = re.compile(r"\s*[\(\[]?\b(?:4k|uhd|fhd|hd|sd|hevc|h\.?265)\+?[\)\]]?\s*$", re.IGNORECASE)


class _ChannelDelegate(QStyledItemDelegate):
    """Paints a whole Live TV channel row itself — there is no per-row
    widget and no native item chrome underneath (the old setItemWidget
    design built ~5 widgets per channel and froze on big categories).

    Row (72 px) = rounded card: hover tint, or when selected/playing
    ACCENT_FILL + an ACCENT_LINE hairline + the floating
    theme.draw_active_rail() bar; a 44 px logo tile (or the per-name gradient
    + initials placeholder, cached per (name, DPR)); then three lines:
      1. the channel name (quality suffix moved into a 4K-gold / HD-green
         chip) and on the right the channel number (mono) with a small star
         for favorites — on hover a round star button (click = toggle
         favorite), on the playing row an equalizer marker;
      2. the programme on air (or a quiet category fallback);
      3. a thin progress bar, the next show's start (mono) and title.
    Names are always left-aligned (AlignAbsolute) even for RTL text.

    Item data: DisplayRole = cleaned name, _ROLE_PROGRAM = programme title
    (None = not known yet, "" = no programme), _ROLE_EPG = (start, stop,
    next title, next start) or None. Every line is always reserved, so
    nothing jumps as EPG answers stream in. ``stream_at(row)``,
    ``playing_id()``, ``logo_at(row)``, ``is_fav(id)`` and
    ``toggle_fav(stream)`` come from MainWindow — logos deliberately aren't
    stored on the items, so evicting one from the LRU really frees it.
    Colours are read from theme tokens at paint time."""

    _TEXT_FLAGS = int(
        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignAbsolute | Qt.AlignmentFlag.AlignVCenter
    )
    _PLACEHOLDER_MAX = 256
    _STAR_D = 26  # hover star button

    def __init__(self, stream_at, playing_id, logo_at, is_fav, toggle_fav,
                 parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._stream_at = stream_at
        self._playing_id = playing_id
        self._logo_at = logo_at
        self._is_fav = is_fav
        self._toggle_fav = toggle_fav
        self._placeholders: OrderedDict[tuple[str, float], QPixmap] = OrderedDict()
        self._fonts: tuple | None = None
        self._icons: dict[tuple[str, str, int], QPixmap] = {}
        self._star_hit_row = -1  # a press on the star: that release must not play

    # -- geometry / fonts ----------------------------------------------- #
    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        return QSize(0, _ROW_PITCH)

    @staticmethod
    def _card(rect: QRect) -> QRectF:
        return QRectF(rect).adjusted(8, 2, -8, -2)

    def _font_set(self, base: QFont) -> tuple:
        if self._fonts is None:
            def sized(px: int, weight) -> QFont:
                f = QFont(base)
                f.setPixelSize(px)
                f.setWeight(weight)
                return f

            self._fonts = (
                sized(14, QFont.Weight.DemiBold),   # name
                sized(12, QFont.Weight.Medium),     # programme
                theme.mono(11),                     # channel number
                sized(13, QFont.Weight.Bold),       # placeholder initials
                theme.mono(10),                     # next start time
                sized(11, QFont.Weight.Medium),     # next title
                theme.mono(8, QFont.Weight.Bold),   # quality chip
            )
        return self._fonts

    def _layout(self, rect: QRect) -> tuple[QRectF, QRectF, QRectF, QRectF]:
        """(logo box, name line, programme line, next line)."""
        card = self._card(rect)
        box = QRectF(card.left() + 12, card.center().y() - _ROW_LOGO / 2, _ROW_LOGO, _ROW_LOGO)
        left, right = box.right() + 12, card.right() - 12
        top = card.top() + 7
        return (box, QRectF(left, top, right - left, 19), QRectF(left, top + 20, right - left, 17),
                QRectF(left, top + 40, right - left, 13))

    def _star_rect(self, rect: QRect) -> QRectF:
        name = self._layout(rect)[1]
        d = self._STAR_D
        return QRectF(name.right() - d + 2, name.center().y() - d / 2 + 2, d, d)

    def _icon(self, kind: str, color: str, size: int) -> QPixmap:
        key = (kind, color, size)
        pix = self._icons.get(key)
        if pix is None:
            pix = nav_icon(kind, color, size).pixmap(size, size)
            self._icons[key] = pix
        return pix

    # -- placeholder art ------------------------------------------------ #
    def _placeholder(self, name: str, dpr: float, font: QFont) -> QPixmap:
        key = (name, dpr)
        pix = self._placeholders.get(key)
        if pix is not None:
            self._placeholders.move_to_end(key)
            return pix
        edge = max(1, round(_ROW_LOGO * dpr))
        pix = QPixmap(edge, edge)
        pix.setDevicePixelRatio(dpr)
        pix.fill(Qt.GlobalColor.transparent)
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        rect = QRectF(0, 0, _ROW_LOGO, _ROW_LOGO)
        path = QPainterPath()
        path.addRoundedRect(rect, 11, 11)
        p.setClipPath(path)
        # Gradient from the shared helper; the call-sign is drawn here with
        # an explicit pixel-size font so 3-letter initials always fit.
        paint_hue_block(p, rect, rect, hue_for(name), "", 1)
        p.setPen(QColor(255, 255, 255, 235))
        p.setFont(font)
        p.drawText(rect, int(Qt.AlignmentFlag.AlignCenter), initials(name))
        p.end()
        self._placeholders[key] = pix
        if len(self._placeholders) > self._PLACEHOLDER_MAX:
            self._placeholders.popitem(last=False)
        return pix

    @staticmethod
    def _paint_playing(painter: QPainter, rect: QRectF) -> None:
        """Three small equalizer bars — "this row is on air in the player"."""
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(_qcolor(theme.ACCENT_HI))
        bar_w, gap = 2.5, 1.75
        for i, frac in enumerate((0.55, 1.0, 0.75)):
            h = rect.height() * frac
            x = rect.left() + i * (bar_w + gap)
            painter.drawRoundedRect(QRectF(x, rect.bottom() - h, bar_w, h), 1.2, 1.2)

    def _text(self, painter: QPainter, rect: QRectF, text: str, font: QFont, color: str) -> float:
        painter.setFont(font)
        painter.setPen(_qcolor(color))
        fm = QFontMetrics(font)
        shown = fm.elidedText(text, Qt.TextElideMode.ElideRight, max(0, int(rect.width())))
        painter.drawText(rect, self._TEXT_FLAGS, shown)
        return fm.horizontalAdvance(shown)

    # -- painting ------------------------------------------------------- #
    def paint(self, painter: QPainter, option, index) -> None:
        stream = self._stream_at(index.row())
        name = index.data(Qt.ItemDataRole.DisplayRole) or ""
        program = index.data(_ROLE_PROGRAM)
        epg = index.data(_ROLE_EPG)
        logo = self._logo_at(index.row())
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hover = bool(option.state & QStyle.StateFlag.State_MouseOver)
        playing = stream is not None and stream.id == self._playing_id()
        fav = stream is not None and self._is_fav(stream.id)
        name_font, prog_font, num_font, ini_font, time_font, next_font, chip_font = (
            self._font_set(option.font))
        box, name_rect, prog_rect, next_rect = self._layout(option.rect)

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        card = self._card(option.rect)
        if selected or playing:
            painter.setPen(QPen(_qcolor(theme.ACCENT_LINE), 1))
            painter.setBrush(_qcolor(theme.ACCENT_FILL))
            painter.drawRoundedRect(card.adjusted(0.5, 0.5, -0.5, -0.5), 12, 12)
            theme.draw_active_rail(painter, card, inset=16)
        elif hover:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(_qcolor(theme.WHITE_HOVER))
            painter.drawRoundedRect(card, 12, 12)

        # Logo tile (the shared look: raised tile, light plate for a dark
        # logo — cached, one blit) or the gradient placeholder.
        if isinstance(logo, QPixmap) and not logo.isNull():
            painter.drawPixmap(box.topLeft(), logo_tile(logo, _ROW_LOGO, 11))
        else:
            device = painter.device()
            dpr = device.devicePixelRatioF() if device is not None else 1.0
            painter.drawPixmap(box.topLeft(), self._placeholder(name or "?", dpr, ini_font))

        # Right-hand trailer on the name line.
        trail = name_rect.right()
        if hover and stream is not None and not playing:
            star = self._star_rect(option.rect)
            painter.setPen(QPen(_qcolor(theme.BORDER_STRONG), 1))
            painter.setBrush(_qcolor(theme.WHITE_HOVER))
            painter.drawEllipse(star.adjusted(0.5, 0.5, -0.5, -0.5))
            icon = self._icon("star_fill" if fav else "star",
                              theme.RATING if fav else theme.TEXT_HI, 14)
            painter.drawPixmap(QPointF(star.center().x() - 7, star.center().y() - 7), icon)
            trail = star.left() - 8
        else:
            if playing:
                marker = QRectF(trail - 11, name_rect.center().y() - 5, 11, 10)
                self._paint_playing(painter, marker)
                trail -= 11 + 10
            elif stream is not None and stream.num not in (None, "", 0):
                num = str(stream.num)
                nw = QFontMetrics(num_font).horizontalAdvance(num)
                painter.setFont(num_font)
                painter.setPen(_qcolor(theme.TEXT_FAINT))
                painter.drawText(QRectF(trail - nw, name_rect.top(), nw, name_rect.height()),
                                 int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), num)
                trail -= nw + 8
            if fav:
                painter.drawPixmap(QPointF(trail - 11, name_rect.center().y() - 5.5),
                                   self._icon("star_fill", theme.RATING, 11))
                trail -= 11 + 6

        # Name + quality chip (4K gold / HD green; the suffix moves into it).
        quality = quality_of(name)
        shown = (_QUALITY_TAIL.sub("", name).strip() if quality else name) or name
        chip_text = "4K" if quality == "4k" else ("HD" if quality == "hd" else "")
        chip_w = QFontMetrics(chip_font).horizontalAdvance(chip_text) + 9 if chip_text else 0
        avail = max(0.0, trail - name_rect.left() - (chip_w + 7 if chip_w else 0))
        drawn = self._text(painter, QRectF(name_rect.left(), name_rect.top(), avail, name_rect.height()),
                           shown, name_font,
                           theme.TEXT_HI if (selected or hover or playing) else theme.TEXT)
        if chip_text:
            signal = theme.GOLD if chip_text == "4K" else theme.OK
            chip = QRectF(name_rect.left() + drawn + 7, name_rect.center().y() - 7, chip_w, 14)
            tint, line = QColor(_qcolor(signal)), QColor(_qcolor(signal))
            tint.setAlpha(30)
            line.setAlpha(110)
            painter.setPen(QPen(line, 1))
            painter.setBrush(tint)
            painter.drawRoundedRect(chip.adjusted(0.5, 0.5, -0.5, -0.5), 4, 4)
            painter.setFont(chip_font)
            painter.setPen(_qcolor(signal))
            painter.drawText(chip, int(Qt.AlignmentFlag.AlignCenter), chip_text)

        # Line 2: the programme on air, else (unknown yet / no EPG) a quiet
        # category line so every row has the same rhythm.
        line = program or (clean_name(stream.category or "") if stream is not None else "")
        if line:
            self._text(painter, prog_rect, line, prog_font,
                       (theme.TEXT if playing else theme.TEXT_SOFT) if program else theme.TEXT_FAINT)

        # Line 3: progress through the show + what's next.
        if program and isinstance(epg, tuple) and len(epg) == 4:
            start, stop, nxt_title, nxt_start = epg
            now = time.time()
            frac = max(0.0, min(1.0, (now - start) / max(1.0, stop - start)))
            # A wider row (the split view's half-window list) gets a longer bar.
            bar_w = max(46.0, min(150.0, next_rect.width() * 0.25))
            bar = QRectF(next_rect.left(), next_rect.center().y() - 1.5, bar_w, 3)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 255, 255, 26))
            painter.drawRoundedRect(bar, 1.5, 1.5)
            painter.setBrush(_qcolor(theme.ACCENT if playing else theme.TEXT_DIM))
            painter.drawRoundedRect(QRectF(bar.left(), bar.top(), max(3.0, bar.width() * frac), 3), 1.5, 1.5)
            x = bar.right() + 9
            if nxt_title:
                when = self._hhmm(nxt_start or stop)
                tw = self._text(painter, QRectF(x, next_rect.top(), 60, next_rect.height()),
                                when, time_font, theme.TEXT_DIM)
                x += tw + 6
                self._text(painter, QRectF(x, next_rect.top(), next_rect.right() - x, next_rect.height()),
                           nxt_title, next_font, theme.TEXT_FAINT)
            else:
                left = max(0, int((stop - now) // 60))
                self._text(painter, QRectF(x, next_rect.top(), next_rect.right() - x, next_rect.height()),
                           f"{left // 60}h {left % 60:02d}m left" if left >= 60 else f"{left}m left",
                           time_font, theme.TEXT_DIM)
        painter.restore()

    @staticmethod
    def _hhmm(ts: float) -> str:
        return datetime.datetime.fromtimestamp(ts).strftime("%H:%M")

    # -- star button ---------------------------------------------------- #
    def editorEvent(self, event, model, option, index) -> bool:  # noqa: N802
        etype = event.type()
        if etype in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease) \
                and event.button() == Qt.MouseButton.LeftButton:
            stream = self._stream_at(index.row())
            on_star = (stream is not None and stream.id != self._playing_id()
                       and self._star_rect(option.rect).contains(event.position()))
            if etype == QEvent.Type.MouseButtonPress:
                self._star_hit_row = index.row() if on_star else -1
                return on_star
            if on_star and self._star_hit_row == index.row():
                self._toggle_fav(stream)
                return True
        return super().editorEvent(event, model, option, index)

    def take_star_click(self, row: int) -> bool:
        """True (once) when the click on ``row`` was the star button — the
        view still reports it as a row click, which must not tune in."""
        hit = self._star_hit_row == row
        self._star_hit_row = -1
        return hit

    def helpEvent(self, event, view, option, index) -> bool:  # noqa: N802
        """Tooltip with the full name / programme — only when either is
        actually elided in the row."""
        if event.type() != QEvent.Type.ToolTip or not index.isValid():
            return super().helpEvent(event, view, option, index)
        name = index.data(Qt.ItemDataRole.DisplayRole) or ""
        program = index.data(_ROLE_PROGRAM) or ""
        name_font, prog_font = self._font_set(option.font)[:2]
        _box, name_rect, prog_rect, _next = self._layout(option.rect)
        # -60: the number / star / quality chip also eat width.
        clipped = (
            QFontMetrics(name_font).horizontalAdvance(name) > name_rect.width() - 60
            or QFontMetrics(prog_font).horizontalAdvance(program) > prog_rect.width()
        )
        if clipped:
            QToolTip.showText(event.globalPos(), f"{name}\n{program}" if program else name, view)
        else:
            QToolTip.hideText()
        return True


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
        # Channels whose feed got stuck (looping/unavailable) after the HLS
        # fallback this session — never offered as a backup copy.
        self._stuck_feed_ids: set[int] = set()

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
        self._watch_sid = None  # live channel WatchInfo shows (see _sync_watch_info)
        # Logos / posters: a tuned Session (32-connection pool, bounded
        # retries) shared by the image pool's threads; closed on exit.
        self._icon_session = make_session()
        # Bumped on every profile switch (and credential edit): every
        # provider answer captures it and is dropped if it changed, so the
        # old account's categories / catalogues never land in the new one.
        self._profile_gen = 0
        self._switch_seq = 0  # only the newest requested profile switch applies
        # Session cache of provider catalogues: key -> (monotonic time, data).
        self._catalog_cache: OrderedDict[tuple, tuple[float, object]] = OrderedDict()
        # Latest VOD request per page ("movies" / "series"): category loads
        # and detail loads compare against these before touching the page.
        self._vod_cat_seq: dict[str, int] = {"movies": 0, "series": 0}
        self._vod_cats_state: dict[str, str] = {"movies": "", "series": ""}  # "", "loading", "ok"
        self._detail_target: dict[str, int | None] = {"movies": None, "series": None}
        # episode id -> (series id, series name), learned from series details
        # (Episode has no series id of its own; resume positions need it).
        self._episode_series: dict[int, tuple[int, str]] = {}
        self._cat_icon = category_icon()
        self._fav_icon = favorite_icon()
        # --- Live TV channel list state (see _ChannelDelegate) ----------- #
        # Row index == index into self._channels; _row_by_id is its O(1)
        # reverse map, _chan_keys the casefolded names the filter matches,
        # _filter_rows the rows the filter currently shows (None = all).
        self._row_by_id: dict[int, int] = {}
        self._chan_keys: list[str] = []
        self._filter_rows: list[int] | None = None
        self._chan_state_gen = -1  # generation the "Loading channels" state belongs to
        # Row now-playing text, by stream id: (title or None, valid-until ts).
        # Fetched only for rows near the viewport, at most _EPG_MAX_INFLIGHT
        # at a time; the pending queue is replaced on every viewport change,
        # so rows scrolled past are never fetched. _epg_epoch bumps on a
        # profile switch so answers from the old provider are dropped.
        self._epg_cache: dict[int, tuple[str | None, float, tuple | None]] = {}
        self._epg_fetching: set[int] = set()
        self._epg_queue: list[int] = []
        self._epg_epoch = 0
        # Row logos: downscaled pixmaps by URL (LRU), URL -> fetch start time
        # for in-flight requests, and URLs that failed (not retried).
        self._icon_cache: OrderedDict[str, QPixmap] = OrderedDict()
        self._icon_fetching: dict[str, float] = {}
        self._icon_failed: set[str] = set()
        self._last_click_play: tuple[int, float] = (0, 0.0)

        # Profiles (saved IPTV accounts). main() guarantees one active profile.
        self._profiles: list[Profile] = load_profiles()
        self._active_profile = get_active_profile(self._profiles, config)

        # Favorites are per-profile (stream ids differ between providers).
        self._favorites: list[Stream] = self._load_favorite_streams(self._profile_name())
        self._fav_ids: set[int] = {s.id for s in self._favorites}

        # Recently-watched history (per-profile) for the dashboard; written
        # through a short debounce so fast zapping isn't a file write per key.
        self._recent: list[Stream] = []
        self._recent_when: dict[int, int] = {}
        self._load_recent(self._profile_name())
        self._recent_save_timer = QTimer(self)
        self._recent_save_timer.setSingleShot(True)
        self._recent_save_timer.setInterval(_SAVE_DEBOUNCE_MS)
        self._recent_save_timer.timeout.connect(self._flush_recent)
        # config.toml (player prefs, last channel) — saved when they change,
        # not only on a clean exit, so a crash or kill keeps them.
        self._config_save_timer = QTimer(self)
        self._config_save_timer.setSingleShot(True)
        self._config_save_timer.setInterval(_SAVE_DEBOUNCE_MS)
        self._config_save_timer.timeout.connect(self._flush_config)
        self._save_warned = False
        # Movie / episode resume positions (per profile). _vod_meta describes
        # the title playing now; _pending_resume is the position to seek to
        # once its first frame is up.
        self._progress: dict[str, dict] = load_progress(self._profile_name())
        self._progress_dirty = False
        self._progress_saved_at = 0.0
        self._vod_meta: dict | None = None
        self._pending_resume: tuple[str, int, float] | None = None
        self._progress_timer = QTimer(self)
        self._progress_timer.setInterval(_PROGRESS_SAMPLE_MS)
        self._progress_timer.timeout.connect(self._sample_progress)
        self._closing = False
        # Lazily-loaded full channel list for dashboard global search.
        self._search_index: list[Stream] | None = None
        self._search_index_gen: int | None = None  # profile gen of the fetch in flight
        self._guide_waiting = False  # Guide open, waiting for the full lineup
        self._decoder_text = "—"     # current decoder, mirrored to Settings
        self._decoder_hw = False
        self._featured_stream = None  # the Spotlight hero's featured channel
        # Larger logos / posters / backdrops for the dashboard, VOD pages and
        # the now-playing card, keyed by URL: downscaled to _CARD_LOGO_EDGE,
        # LRU-bounded by decoded size, cleared on profile switch. Concurrent
        # requests for one URL share a single fetch (_card_logo_waiters).
        self._home_logo_cache: OrderedDict[str, QPixmap] = OrderedDict()
        self._home_logo_bytes = 0
        self._card_logo_waiters: dict[str, tuple[float, list]] = {}

        # Restore targets (resolved after the relevant fetch completes).
        self._pending_restore_cat = config.state.last_category_id or None
        self._pending_restore_stream = config.state.last_stream_id or None

        # Frameless window: the redesign replaces the native OS title bar
        # with a custom one (see TitleBar / _build_ui). "Maximize" is tracked
        # ourselves (manual full-availableGeometry sizing) rather than via
        # real Qt/OS maximize, which sidesteps the WM_NCCALCSIZE dance a
        # frameless window would otherwise need to avoid covering the taskbar.
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
        # Can hold focus itself (startup / clicks on empty chrome), so the
        # media hotkeys work without parking focus on a sidebar button.
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self._is_win_maximized = False
        self._pre_maximize_geometry = None
        self._pre_fs_os_max = False  # OS-maximized when fullscreen was entered

        # Wider than before the persistent sidebar: it now shows on every
        # page (Live TV included), so the default window needs the extra
        # ~230px to keep the same video/OSD width it had previously.
        self.resize(1500, 800)
        # Floor: the sidebar + channel column are fixed-width, so without one
        # the video stage could be squeezed to nothing.
        self.setMinimumSize(*_MIN_WINDOW)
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
            # Idle video beside a list that's still loading read as broken.
            self.video_container.show_status("Loading channels…")
        else:
            self._show_home()
        # Quietly check GitHub for a newer release a few seconds after launch.
        QTimer.singleShot(4000, lambda: self._check_for_updates(silent=True))
        QTimer.singleShot(0, self._after_show)

    # ------------------------------------------------------------------ #
    # UI construction
    # ------------------------------------------------------------------ #
    def _build_ui(self) -> None:
        # list_cat stays alive as a headless data model (categories + current
        # selection) — it's never added to a layout / never shown; the
        # visible UI is the category rail built below (live_browser), which
        # drives the exact same currentRow -> currentItemChanged ->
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
        # Debounced: re-filtering a 15k-row list per keystroke made typing lag.
        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(_FILTER_DEBOUNCE_MS)
        self._filter_timer.timeout.connect(self._apply_channel_filter)
        self.ed_filter.textChanged.connect(lambda _t: self._filter_timer.start())
        # Up/Down/PgUp/PgDn move the list cursor, Enter plays it, Esc clears —
        # without this QLineEdit ignores Up/Down and they reached the window's
        # zap hotkeys, retuning the player while the user was filtering.
        self._filter_keys = _KeyFilter(self.ed_filter, self._on_filter_key)
        self.ed_filter.addAction(
            nav_icon("search", theme.TEXT_FAINT, 15), QLineEdit.ActionPosition.LeadingPosition
        )
        filter_pal = self.ed_filter.palette()
        filter_pal.setColor(QPalette.ColorRole.PlaceholderText, QColor(theme.TEXT_FAINT))
        self.ed_filter.setPalette(filter_pal)

        # Channel list: plain data items + _ChannelDelegate painting each row
        # (no item widgets — see the delegate). The native ::item chrome is
        # neutralized in theme._qss_live() so nothing paints underneath.
        self.list_chan = QListWidget()
        self.list_chan.setObjectName("ChannelList")
        self.list_chan.setUniformItemSizes(True)
        self.list_chan.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list_chan.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.list_chan.verticalScrollBar().setSingleStep(_ROW_PITCH // 2)
        # Wheel notches glide like the pages do (same 1.5-row distance per
        # notch, no longer an instant jump).
        motion.install_smooth_scroll(self.list_chan)
        self.list_chan.setMouseTracking(True)
        self.list_chan.viewport().setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.list_chan.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
        self._chan_delegate = _ChannelDelegate(
            self._stream_at_row, self._playing_live_id, self._row_logo,
            lambda sid: sid in self._fav_ids, self._toggle_favorite, self.list_chan,
        )
        self.list_chan.setItemDelegate(self._chan_delegate)
        self.list_chan.itemClicked.connect(self._on_channel_clicked)
        self.list_chan.itemActivated.connect(self._on_channel_clicked)
        self.list_chan.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list_chan.customContextMenuRequested.connect(self._on_channel_menu)
        # EPG/logo fetching follows the *resting* viewport: every scroll step
        # just restarts a short timer (it used to fire requests per pixel).
        self._visible_timer = QTimer(self)
        self._visible_timer.setSingleShot(True)
        self._visible_timer.setInterval(_VISIBLE_DEBOUNCE_MS)
        self._visible_timer.timeout.connect(self._load_visible_epg)
        self.list_chan.verticalScrollBar().valueChanged.connect(
            lambda _v: self._visible_timer.start()
        )
        self._list_show_hook = _ShowHook(self.list_chan, self._visible_timer.start)
        # Re-check on-screen rows once a minute so programme lines roll over
        # to the next show (expired cache entries are refetched).
        self._epg_tick = QTimer(self)
        self._epg_tick.setInterval(60_000)
        self._epg_tick.timeout.connect(self._schedule_visible_refresh)
        self._epg_tick.timeout.connect(lambda: self.list_chan.viewport().update())
        self._epg_tick.start()
        # Playing-row marker + selection follow playback wherever it starts.
        self.controller.channel_changed.connect(self._on_playing_changed)

        # Loading / empty / no-match / error state shown in place of the list:
        # the shared EmptyState, a little above the column's centre.
        self._chan_state = QWidget()
        self._chan_state.setObjectName("ChannelState")
        state_col = QVBoxLayout(self._chan_state)
        state_col.setContentsMargins(12, 0, 12, 48)
        state_col.setSpacing(0)
        self._chan_empty = EmptyState(None, top_margin=0)
        self._chan_empty.action_clicked.connect(self._on_channel_state_action)
        self._chan_state_action = None
        state_col.addStretch(2)
        state_col.addWidget(self._chan_empty)
        state_col.addStretch(3)
        self._chan_stack = QStackedWidget()
        self._chan_stack.addWidget(self.list_chan)
        self._chan_stack.addWidget(self._chan_state)
        # Delayed so a fast category load never flashes the loading state.
        self._chan_loading_timer = QTimer(self)
        self._chan_loading_timer.setSingleShot(True)
        self._chan_loading_timer.setInterval(180)
        self._chan_loading_timer.timeout.connect(self._show_channels_loading)

        # Channel pane header: "← Categories", the category as the provider
        # names it (title) over a quiet meta line ("24 channels" / "12 of 412
        # channels"), and the in-category filter.
        self._back_btn = QPushButton("Categories")
        self._back_btn.setObjectName("LiveBackBtn")
        self._back_btn.setIcon(nav_icon("chevron_left", theme.TEXT_HI, 16))
        self._back_btn.setIconSize(QSize(16, 16))
        self._back_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._back_btn.setToolTip("All categories (Esc)")
        self._back_btn.clicked.connect(self._show_categories)
        self._back_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._cat_btn = _ElidingButton()  # long names elide (full name in the tooltip)
        self._cat_btn.setObjectName("BrowserTitle")
        self._cat_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._cat_btn.setToolTip("All categories")
        # Provider category names are sometimes Arabic/RTL — force LTR chrome
        # so "text-align: left" resolves to the physical left edge (see
        # DESIGN.md's AlignAbsolute rule; QPushButton has no setAlignment(),
        # so layoutDirection is the equivalent fix here).
        self._cat_btn.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self._cat_btn.clicked.connect(self._show_categories)
        self._chan_count = QLabel("")
        self._chan_count.setObjectName("BrowserMeta")
        self._chan_count.setTextFormat(Qt.TextFormat.RichText)
        self.ed_filter.setMaximumWidth(280)
        self.ed_filter.setMinimumWidth(150)

        header = QWidget()
        header_row = QHBoxLayout(header)
        header_row.setContentsMargins(20, 20, 16, 14)
        header_row.setSpacing(14)
        header_row.addWidget(self._back_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        titles = QVBoxLayout()
        titles.setSpacing(0)
        titles.addWidget(self._cat_btn)
        titles.addWidget(self._chan_count)
        header_row.addLayout(titles, 1)
        header_row.addWidget(self.ed_filter, 1, Qt.AlignmentFlag.AlignVCenter)

        # Left half of the split view: the channel pane. Kept as
        # "left_panel" (not renamed) since fullscreen/PiP/movies hide it.
        self.left_panel = QWidget()
        self.left_panel.setObjectName("ChannelBrowser")
        browser_col = QVBoxLayout(self.left_panel)
        browser_col.setContentsMargins(0, 0, 0, 0)
        browser_col.setSpacing(0)
        browser_col.addWidget(header)
        browser_col.addWidget(self._chan_stack, 1)
        self._set_channel_state("loading")  # categories are fetched at startup

        # Right half: the video at 16:9 with what's on under it.
        self._watch_info = WatchInfo()
        self._watch_info.favorite_clicked.connect(self._watch_toggle_favorite)
        self._watch_info.fullscreen_clicked.connect(self._toggle_fullscreen)
        self._watch_col = WatchColumn(self.video_container, self._watch_info)

        split = QWidget()
        split.setObjectName("Root")
        self._root_layout = QHBoxLayout(split)
        self._root_layout.setContentsMargins(0, 0, 0, 0)
        self._root_layout.setSpacing(0)
        self._root_layout.addWidget(self.left_panel, 1)
        self._root_layout.addWidget(self._watch_col, 1)

        # Live TV landing page: every category, full page, provider order.
        self._cat_grid = CategoryGrid()
        self._cat_grid.category_chosen.connect(self._open_category)
        self._cat_grid.channel_search_requested.connect(self._search_all_channels)

        # Live TV page = categories | split view, installed into HomePage's
        # persistent-sidebar shell as PAGE_LIVE.
        live_page = QStackedWidget()
        live_page.setObjectName("LivePage")
        live_page.addWidget(self._cat_grid)
        live_page.addWidget(split)
        self._live_stack, self._live_split = live_page, split

        # Small utility button floating over the video (top-right): reload
        # the current channel / toggle HLS — the design's player screen has
        # no separate header strip, just small icon buttons over the video.
        gear_menu = QMenu(self)
        gear_menu.setMinimumWidth(290)
        dim = theme.TEXT_DIM
        # Header naming the channel/title the menu acts on (set on open).
        self._gear_header_act, self._gear_header = add_header(gear_menu, "")
        # retry() (not a bare re-play) re-emits channel_changed, which hides
        # a "Channel unavailable" panel, and re-arms the watchdog.
        self.act_reload = gear_menu.addAction(nav_icon("refresh", dim, 18), "Reload channel")
        self.act_reload.triggered.connect(lambda _=False: self.controller.retry())
        self.act_gear_fav = gear_menu.addAction(nav_icon("star", dim, 18), "Add to Favorites")
        self.act_gear_fav.triggered.connect(self._gear_toggle_favorite)
        self.act_hls = gear_menu.addAction(nav_icon("stack", dim, 18), "Use HLS (.m3u8) stream")
        self.act_hls.setCheckable(True)
        self.act_hls.setChecked(self._stream_format == "m3u8")
        self.act_hls.toggled.connect(
            lambda on: self._set_stream_format("m3u8" if on else "ts")
        )
        gear_menu.addSeparator()
        # Audio / subtitle tracks of the current file (filled on open —
        # the lists are empty until the file has loaded).
        self._audio_menu = gear_menu.addMenu(osd_icon("volume", dim, 18), "Audio track")
        self._sub_menu = gear_menu.addMenu(nav_icon("subtitles", dim, 18), "Subtitles")
        self._gear_track_sep = gear_menu.addSeparator()
        act_pip = gear_menu.addAction(osd_icon("pip", dim, 18), "Picture-in-Picture\tP")
        act_pip.triggered.connect(lambda _=False: self._toggle_pip())
        act_full = gear_menu.addAction(osd_icon("fullscreen", dim, 18), "Fullscreen\tF")
        act_full.triggered.connect(lambda _=False: self._toggle_fullscreen())
        act_keys = gear_menu.addAction(nav_icon("keyboard", dim, 18), "Keyboard shortcuts")
        act_keys.triggered.connect(lambda _=False: self._show_hotkeys())
        gear_menu.aboutToShow.connect(self._sync_gear_menu)
        self.video_container.gear_btn.setMenu(gear_menu)

        # Home page owns the persistent sidebar + every content page
        # (dashboard, Live TV, Favorites, Search, Settings, Guide, VOD…).
        self._home = HomePage(updater.current_version(), logo_loader=self._load_card_logo)
        # Search rows and the Guide's channel column show the same small
        # logos as the Live list: one LRU, one fetch path (visible rows only).
        self._home.set_row_logo_source(self._cached_row_logo, self._load_row_logo)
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

        # Window-level notice ("Switched to Cabin", "Couldn't save…"): floats
        # bottom-centre over whatever page is showing. Player notices use the
        # video's own toast instead (see _notify).
        self._notice = QLabel(root)
        self._notice.setObjectName("WindowNotice")
        self._notice.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._notice.setWordWrap(True)
        self._notice.hide()
        theme.add_shadow(self._notice, blur=30, y=10, alpha=140, radius=12)  # #WindowNotice r12
        self._notice_timer = QTimer(self)
        self._notice_timer.setSingleShot(True)
        self._notice_timer.timeout.connect(self._notice.hide)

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
        btn_close = QPushButton()
        btn_close.setObjectName("NetBannerClose")
        btn_close.setIcon(win_icon("close", theme.TEXT_DIM, 12))
        btn_close.setIconSize(QSize(12, 12))
        btn_close.setFixedSize(28, 28)
        btn_close.setToolTip("Dismiss")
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
        h.home_requested.connect(self._on_home_nav)
        h.channel_chosen.connect(self._on_home_channel_chosen)
        h.media_chosen.connect(self._play_media)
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
        mp.set_progress_lookup(self._progress_fraction)
        sp = h.series_page
        sp.load_requested.connect(self._load_series)
        sp.category_requested.connect(self._load_series_category)
        sp.info_requested.connect(self._open_series_detail)
        sp.play_requested.connect(self._play_media)
        sp.download_requested.connect(self._download_media)
        sp.set_progress_lookup(self._progress_fraction)
        sp.set_resume_lookup(self._series_resume_episode)
        h.favorite_toggled.connect(self._toggle_featured_favorite)
        h.format_changed.connect(self._set_stream_format)
        h.low_latency_changed.connect(self._on_settings_low_latency)
        h.accent_changed.connect(self._on_accent_changed)
        h.set_accent(self._config.ui.accent)
        h.check_updates_requested.connect(lambda: self._check_for_updates(silent=False))
        h.account_requested.connect(self._show_account)
        h.hotkeys_requested.connect(self._show_hotkeys)

    def _refresh_home(self) -> None:
        self._home.set_profiles(self._profiles, self._profile_name())
        self._home.set_active_meta(len(self._categories) if self._categories else None)

        # Hero: what's playing now; else the newest of "last live channel"
        # and "movie / episode left part-way through".
        cur = self.controller.current_stream
        resume_vod = self._continue_entries()[:1]
        last_live = self._recent[0] if self._recent else None
        featured = cur
        if featured is None:
            live_t = self._recent_when.get(last_live.id, 0) if last_live is not None else -1
            if resume_vod and resume_vod[0].get("t", 0) > live_t:
                featured = self._media_from_entry(resume_vod[0])
            else:
                featured = last_live
        self._featured_stream = featured
        if featured is None:
            self._home.set_continue(None)
        elif getattr(featured, "kind", "live") == "live":
            # Home hero: the program comes from EPG (set_now_next); until then show
            # the channel's category — never the resolution string.
            subtitle = clean_name(getattr(featured, "category", "") or "") or "Live now"
            self._home.set_continue(featured.name, subtitle)
            if getattr(featured, "icon", None):
                self._home.set_continue_logo(featured.icon)
            self._fetch_hero_epg(featured)
        else:
            # A movie / episode: playing now (a Stream shim) or resumable.
            kind, item_id = self._progress_ident(featured)
            frac = self._progress_fraction(kind, item_id) if kind else None
            title = featured.name if cur is not None else self._vod_display_title(featured)
            subtitle = "Playing now" if cur is not None else self._resume_label(kind, item_id)
            self._home.set_continue(title, subtitle, live=False, progress=frac)
            if getattr(featured, "icon", None):
                self._home.set_continue_logo(featured.icon)
        self._push_home_stats()

        recent_rows = self._recent_rows()
        self._home.set_recent(recent_rows, progress_lookup=self._tile_progress)
        self._home.set_favorites(self._favorites)
        on_home = {item.id for item, _when in recent_rows if getattr(item, "kind", "") == "live"}
        self._home.set_trending(*self._home_sample(on_home))
        self._home.set_format(self._stream_format)
        self._home.set_low_latency(self._config.player.low_latency)
        self._home.set_decoder(self._decoder_text, self._decoder_hw)
        info = self._user_info or {}
        self._home.set_account(
            self._profile_name(),
            info.get("status"),
            self._format_expiry(info.get("exp_date")) if info else None,
            (info.get("active_cons"), info.get("max_connections")) if info else None,
        )
        if getattr(self, "_titlebar", None) is not None:
            self._titlebar.set_profile(self._profile_name())

    def _home_sample(self, on_home: set[int]) -> tuple[str | None, list[Stream]]:
        """(label, channels) for Home's "From {category}" shelf: the first
        channels of the list Live TV shows — provider order, so the copy
        says where they come from, never "trending". Channels Home already
        has a tile for (Continue watching ``on_home`` / Favorites) are left
        out, and when that list IS the Favorites pseudo-category there is
        no shelf at all (it would repeat the Favorites shelf tile for tile).
        "All channels" gets the generic label. Stops after _HOME_SAMPLE
        picks, so a 15k list costs a handful of iterations."""
        cur_cat = self.list_cat.currentItem()
        cat_id = cur_cat.data(_ROLE_ID) if cur_cat is not None else None
        if cur_cat is None or cat_id in _PSEUDO_CATS or not self._channels:
            return None, []
        skip = self._fav_ids | on_home
        picks: list[Stream] = []
        for stream in self._channels:
            if stream.id not in skip:
                picks.append(stream)
                if len(picks) >= _HOME_SAMPLE:
                    break
        label = _COUNT_SUFFIX.sub("", cur_cat.text()) if cat_id is not None else ""
        return label, picks

    def _recent_rows(self) -> list[tuple[object, str]]:
        """'Continue watching': live history + part-watched movies/episodes,
        newest first, as (item, "5m ago")."""
        rows: list[tuple[int, object]] = [(self._recent_when.get(s.id, 0), s) for s in self._recent]
        rows += [(int(e.get("t", 0)), self._media_from_entry(e)) for e in self._continue_entries()]
        rows.sort(key=lambda r: r[0], reverse=True)
        return [(item, self._relative_time(t)) for t, item in rows[:RECENT_LIMIT]]

    def _on_home_nav(self) -> None:
        """Sidebar Home: the dashboard may be stale (played / starred
        something elsewhere since it was built)."""
        self._refresh_home()
        self._load_search_index()

    def _on_settings_low_latency(self, on: bool) -> None:
        self.controller.set_low_latency(on)
        self.video_container.osd.sync_from_controller()
        self._queue_config_save()

    def _on_accent_changed(self, key: str) -> None:
        """Settings > Appearance swatch: persist, rebuild the sheets, re-apply."""
        if key not in theme.ACCENT_PRESETS:
            return
        self._config.ui.accent = key
        self._queue_config_save()
        theme.set_accent(key)
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(theme.STYLESHEET)
        self.video_container.refresh_theme()
        self._titlebar.refresh_theme()
        self._home.set_accent(key)
        self.list_chan.viewport().update()  # the delegate reads tokens at paint time

    def _toggle_featured_favorite(self) -> None:
        stream = getattr(self, "_featured_stream", None)
        # The favorites store is a live-channel list: a movie/episode shim in
        # it would later be replayed as a (wrong) /live/ URL.
        if stream is not None and getattr(stream, "kind", "live") == "live":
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
        """Live TV's split view (channels | video) — where playback lives."""
        self._live_stack.setCurrentWidget(self._live_split)
        self._home.show_live()
        self.video_container.setFocus()

    def _show_categories(self) -> None:
        """Live TV's landing page: the full-page category grid (a channel
        keeps playing meanwhile; its tile shows it)."""
        if self._is_fullscreen or self._is_pip or self._vod_mode:
            return  # the video owns the page then
        self._live_stack.setCurrentWidget(self._cat_grid)
        self._home.show_live()
        self._cat_grid.scroll_to_category(self._current_category_id())
        self._cat_grid.focus_tiles()

    def _sync_live_chrome(self) -> None:
        """Fullscreen, PiP and movies give the whole page to the video: no
        channel pane, no info under it (and never the category grid)."""
        immersive = self._is_fullscreen or self._is_pip or self._vod_mode
        self.left_panel.setVisible(not immersive)
        self._watch_col.set_immersive(immersive)
        if immersive:
            self._live_stack.setCurrentWidget(self._live_split)

    def _on_home_profile_chosen(self, profile: Profile) -> None:
        if self._active_profile is not None and profile.name == self._active_profile.name:
            self._show_player()
            return
        self._switch_profile(profile, on_applied=self._show_player)

    def _on_home_continue(self) -> None:
        """Resume: keep whatever is playing, else replay the hero's item (the
        last live channel, or a movie/episode from where it was left)."""
        if self.controller.current_stream is None:
            featured = self._featured_stream
            if featured is not None and getattr(featured, "kind", "live") != "live":
                self._play_media(featured)
                return
            if featured is not None or self._recent:
                self._on_home_channel_chosen(featured or self._recent[0])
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
        """Live history. A malformed row (hand edit, sync conflict, old
        format) is skipped — it must never stop the app from starting."""
        self._recent, self._recent_when = [], {}
        for d in load_recent(profile_name):
            stream = self._dict_to_stream(d)
            if stream is None or stream.kind != "live" or stream.id in self._recent_when:
                continue
            try:
                when = int(d.get("watched_at", 0) or 0)
            except (TypeError, ValueError):
                when = 0
            self._recent.append(stream)
            self._recent_when[stream.id] = when

    def _load_favorite_streams(self, profile_name: str) -> list[Stream]:
        """Favorites as Streams — live channels only (a VOD row saved by an
        older build would replay as a bogus /live/ URL), bad rows skipped."""
        out, seen = [], set()
        for d in load_favorites(profile_name):
            stream = self._dict_to_stream(d)
            if stream is not None and stream.kind == "live" and stream.id not in seen:
                seen.add(stream.id)
                out.append(stream)
        return out

    def _record_recent(self, stream: Stream) -> None:
        self._recent = [s for s in self._recent if s.id != stream.id]
        self._recent.insert(0, stream)
        self._recent = self._recent[:RECENT_LIMIT]
        self._recent_when[stream.id] = int(time.time())
        self._sync_rail_pins()
        # Debounced: zapping through 20 channels is one write, not 20.
        self._recent_profile = self._profile_name()
        self._recent_save_timer.start()

    def _flush_recent(self) -> None:
        """Write the pending live-history change now (debounce target; also
        called before a profile switch / rename and on exit)."""
        self._recent_save_timer.stop()
        profile = getattr(self, "_recent_profile", None)
        if profile is None:
            return
        self._recent_profile = None
        if not save_recent(profile, self._recent_dicts()):
            self._warn_save_failed()

    # ------------------------------------------------------------------ #
    # Persistence helpers (debounced config save, save-failure notice)
    # ------------------------------------------------------------------ #
    def _queue_config_save(self, *_args) -> None:
        self._config_save_timer.start()

    def _flush_config(self) -> None:
        self._config_save_timer.stop()
        if not save_config(self._config):
            self._warn_save_failed()

    def _warn_save_failed(self) -> None:
        """Once per session: a settings / history write failed (already logged)."""
        if self._save_warned or self._closing:
            return
        self._save_warned = True
        self._notify(
            "Couldn't save settings — check that %APPDATA%\\IPTVPlayer is writable.", 8000
        )

    # ------------------------------------------------------------------ #
    # Movie / episode resume positions
    # ------------------------------------------------------------------ #
    @staticmethod
    def _progress_ident(item) -> tuple[str, int]:
        """(progress kind, id) for a Movie, an Episode or the player's VOD
        Stream shim (kind "vod" = movie, "series" = episode); ("", 0) for
        anything else (live channels, a Series)."""
        kind = getattr(item, "kind", "live")
        try:
            if hasattr(item, "season") or kind == "episode":
                return "episode", int(item.id)
            if kind in ("vod", "movie"):
                return "movie", int(item.id)
            if kind == "series" and isinstance(item, Stream):
                return "episode", int(item.id)
        except (TypeError, ValueError):
            pass
        return "", 0

    def _progress_fraction(self, kind: str, item_id) -> float | None:
        """Watched fraction 0..1 (page progress-bar hook). A series has no
        position of its own, so it reports None."""
        if kind not in ("movie", "episode"):
            return None
        try:
            entry = self._progress.get(progress_key(kind, int(item_id)))
            if not entry:
                return None
            pos, dur = float(entry.get("pos", 0)), float(entry.get("dur", 0))
        except (TypeError, ValueError):
            return None
        return max(0.0, min(1.0, pos / dur)) if dur > 0 else None

    def _tile_progress(self, item) -> float | None:
        """Home 'Continue watching' tile hook (live channels have none)."""
        kind, item_id = self._progress_ident(item)
        return self._progress_fraction(kind, item_id) if kind else None

    def _resume_label(self, kind: str, item_id: int) -> str:
        entry = self._progress.get(progress_key(kind, item_id)) if kind else None
        if not entry:
            return ""
        try:
            left = max(0, int(float(entry.get("dur", 0)) - float(entry.get("pos", 0))))
        except (TypeError, ValueError):
            return ""
        mins = max(1, left // 60)
        return f"{mins // 60}h {mins % 60:02d}m left" if mins >= 60 else f"{mins} min left"

    def _series_resume_episode(self, series_id: int) -> int | None:
        """SeriesDetail's Resume hook: the most recently watched episode."""
        best, best_t = None, -1.0
        for entry in self._progress.values():
            if entry.get("kind") != "episode" or entry.get("series_id") != series_id:
                continue
            t = entry.get("t", 0)
            if isinstance(t, (int, float)) and t > best_t:
                best, best_t = entry.get("id"), t
        return best if isinstance(best, int) else None

    def _continue_entries(self) -> list[dict]:
        """Part-watched movies/episodes (past the first 30 s, not finished),
        newest first."""
        out = []
        for entry in self._progress.values():
            try:
                pos, dur = float(entry.get("pos", 0)), float(entry.get("dur", 0))
                int(entry.get("id"))
                t = float(entry.get("t", 0))
            except (TypeError, ValueError):
                continue
            if entry.get("kind") in ("movie", "episode") and dur > 0 and (
                _RESUME_MIN_S <= pos < dur * _RESUME_DONE_FRAC
            ):
                out.append((t, entry))
        out.sort(key=lambda te: te[0], reverse=True)
        return [e for _t, e in out]

    def _media_from_entry(self, entry: dict):
        """Rebuild a playable Movie / Episode from a progress entry (the
        Continue-watching tiles and the hero replay it via _play_media)."""
        item_id = int(entry.get("id"))
        icon = entry.get("icon") or None
        container = entry.get("container") or None
        if entry.get("kind") == "episode":
            series_id = entry.get("series_id")
            series_name = str(entry.get("series_name") or "")
            if isinstance(series_id, int):
                self._episode_series[item_id] = (series_id, series_name)
            try:
                season, number = int(entry.get("season") or 0), int(entry.get("episode") or 0)
            except (TypeError, ValueError):
                season, number = 0, 0
            return Episode(
                id=item_id, title=str(entry.get("name") or ""), season=season,
                episode=number, container=container, icon=icon,
                series_name=series_name or None,
            )
        return Movie(id=item_id, name=str(entry.get("name") or ""), category="",
                     icon=icon, container=container)

    def _vod_meta_for(self, item) -> dict:
        """The static part of a progress entry for the title about to play."""
        if hasattr(item, "season"):  # Episode
            series_id, series_name = self._episode_series.get(item.id, (None, ""))
            meta = {
                "kind": "episode", "id": int(item.id), "name": item.title or "",
                "series_name": getattr(item, "series_name", None) or series_name,
                "season": int(item.season), "episode": int(item.episode),
            }
            if series_id is not None:
                meta["series_id"] = series_id
        else:
            meta = {"kind": "movie", "id": int(item.id), "name": item.name}
        meta["icon"] = getattr(item, "icon", None)
        meta["container"] = getattr(item, "container", None)
        return meta

    def _sample_progress(self, finished: bool = False) -> None:
        """Record where the playing movie/episode is (timer tick, and before
        anything replaces or stops it). Positions under 30 s aren't kept
        (restarting from the top forgets the title); 95 %+ counts as watched."""
        meta = self._vod_meta
        cur = self.controller.current_stream
        if meta is None or cur is None or getattr(cur, "kind", "live") == "live":
            return
        if cur.id != meta["id"]:
            return
        dur = self.controller.duration()
        pos = self.controller.position()
        if not dur or dur <= 0:
            return
        key = progress_key(meta["kind"], meta["id"])
        if finished or (pos is not None and pos >= dur * _RESUME_DONE_FRAC):
            pos = dur
        elif pos is None or not self.controller.has_started or self._pending_resume is not None:
            return  # not playing yet (or not yet at its resume point)
        elif pos < _RESUME_MIN_S:
            if self._progress.pop(key, None) is not None:
                self._progress_dirty = True
            return
        entry = dict(meta)
        entry.update(pos=round(float(pos), 1), dur=round(float(dur), 1), t=int(time.time()))
        self._progress[key] = entry
        self._progress_dirty = True
        if finished or time.monotonic() - self._progress_saved_at >= _PROGRESS_SAVE_S:
            self._flush_progress()

    def _flush_progress(self, profile: str | None = None) -> None:
        if not self._progress_dirty:
            return
        self._progress_dirty = False
        self._progress_saved_at = time.monotonic()
        if not save_progress(profile or self._profile_name(), self._progress):
            self._warn_save_failed()

    def _end_vod_session(self) -> None:
        """The playing movie/episode is about to be replaced or stopped:
        keep its position and refresh the pages' progress bars."""
        if self._vod_meta is None:
            return
        self._sample_progress()
        self._flush_progress()
        self._vod_meta = None
        self._pending_resume = None
        self._progress_timer.stop()
        self._refresh_progress_views()

    def _refresh_progress_views(self) -> None:
        self._home.movies_page.refresh_progress()
        self._home.series_page.refresh_progress()

    def _on_playback_started(self) -> None:
        """First frame is up: jump to the saved position if this title had one."""
        pending, self._pending_resume = self._pending_resume, None
        cur = self.controller.current_stream
        if pending is None or cur is None:
            return
        kind, item_id, pos = pending
        if cur.id == item_id and self._progress_ident(cur)[0] == kind:
            self.controller.seek_to(pos)
            self.video_container.toast.flash(f"Resuming from {self._clock(pos)}", 3500)

    def _on_playback_finished(self) -> None:
        """VOD reached its end: mark it watched (drops it from Continue watching)."""
        if self._vod_meta is not None:
            self._sample_progress(finished=True)
            self._refresh_progress_views()

    @staticmethod
    def _clock(seconds: float) -> str:
        s = max(0, int(seconds))
        h, rem = divmod(s, 3600)
        m, sec = divmod(rem, 60)
        return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"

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

    def _load_card_logo(self, url: str, callback, priority: int = 0) -> None:
        """Fetch (and cache) a logo / poster / backdrop for the dashboard,
        VOD pages and now-playing card; ``callback(pixmap)`` runs on success
        only. Decoded + downscaled off the GUI thread on the image pool;
        concurrent requests for the same URL share one fetch. ``priority``
        > 0 (art the user is looking at right now: a detail page, the
        now-playing card) jumps the queue of grid posters — a fetch of the
        same URL that is already queued is moved up with it."""
        if not url:
            return
        cached = self._home_logo_cache.get(url)
        if cached is not None:
            self._home_logo_cache.move_to_end(url)
            callback(cached)
            return
        now = time.monotonic()
        pending = self._card_logo_waiters.get(url)
        if pending is not None and now - pending[0] < _FETCH_STALE_S:
            pending[1].append(callback)
            if priority:
                promote(pending[2], priority)
            return
        mine = [now, [callback], None]  # [started, callbacks, job]
        self._card_logo_waiters[url] = mine
        epoch = self._epg_epoch  # bumps on profile switch

        def _release() -> tuple | None:
            # Only drop the entry this fetch created: after a profile switch
            # a newer request for the same URL may own the slot.
            if self._card_logo_waiters.get(url) is mine:
                return self._card_logo_waiters.pop(url)
            return None

        def _done(img: QImage | None) -> None:
            entry = _release()
            if epoch != self._epg_epoch or img is None or img.isNull():
                return
            pix = QPixmap.fromImage(img)
            self._cache_card_logo(url, pix)
            for cb in entry[1] if entry else ():
                try:
                    cb(pix)
                except RuntimeError:  # receiver widget already deleted
                    log.debug("Logo callback target gone for %s", url)

        mine[2] = run_async(
            _fetch_image,
            url,
            self._icon_session,
            _CARD_LOGO_EDGE,
            on_result=_done,
            on_error=lambda _e: _release(),
            pool="image",
            priority=priority,
        )

    def _cache_card_logo(self, url: str, pix: QPixmap) -> None:
        """LRU insert bounded by decoded size (_CARD_CACHE_BYTES)."""
        old = self._home_logo_cache.pop(url, None)
        if old is not None:
            self._home_logo_bytes -= old.width() * old.height() * 4
        self._home_logo_cache[url] = pix
        self._home_logo_bytes += pix.width() * pix.height() * 4
        while self._home_logo_bytes > _CARD_CACHE_BYTES and len(self._home_logo_cache) > 1:
            _url, gone = self._home_logo_cache.popitem(last=False)
            self._home_logo_bytes -= gone.width() * gone.height() * 4

    def _now_playing_logo_setter(self, stream_id: int, kind: str):
        """A logo callback that only lands if that item is STILL what's
        playing — a slow fetch from a channel zapped past (or a movie started
        since) must not overwrite the current now-playing card's logo."""

        def _apply(pix: QPixmap) -> None:
            cur = self.controller.current_stream
            if cur is not None and cur.id == stream_id and getattr(cur, "kind", "live") == kind:
                self.video_container.now_playing.set_logo(pix)
                if kind == "live":
                    self._watch_info.set_logo(pix)

        return _apply

    def _load_search_index(self) -> None:
        if self._search_index is not None:
            self._home.set_search_index(self._search_index)
            return
        if getattr(self, "_search_index_gen", None) == self._profile_gen:
            return  # already on its way for this profile
        self._search_index_gen = self._profile_gen
        client = self._client

        def _failed(_exc) -> None:
            self._search_index_gen = None  # let the next Home / Search visit retry

        self._cached_fetch(
            ("live", None),
            lambda: client.get_streams(None),
            self._on_search_index,
            _failed,
            ttl=_CACHE_TTL_LIVE_S,
        )

    def _on_search_index(self, streams: list[Stream]) -> None:
        self._search_index = streams
        self._home.set_search_index(streams)
        counts: dict = {}
        for st in streams:
            if st.category_id is not None:
                counts[st.category_id] = counts.get(st.category_id, 0) + 1
        self._cat_grid.set_counts(counts, total=len(streams))
        self._push_home_stats()
        if self._guide_waiting:
            self._load_guide()  # the Guide opened before the full lineup was known

    # ------------------------------------------------------------------ #
    # Session catalogue cache + provider-request guards
    # ------------------------------------------------------------------ #
    def _cached_fetch(self, key: tuple, fetch, on_result, on_error=None, ttl: float = 0.0) -> None:
        """run_async(fetch) through the session cache. A fresh cached answer
        is delivered synchronously; otherwise the answer is cached on
        success. Both callbacks are dropped if the profile changed while the
        request was in flight (so the old account's data never lands)."""
        hit = self._catalog_cache.get(key)
        if hit is not None and time.monotonic() - hit[0] < ttl:
            self._catalog_cache.move_to_end(key)
            on_result(hit[1])
            return
        gen = self._profile_gen

        def _ok(data) -> None:
            if gen != self._profile_gen:
                return
            self._catalog_cache[key] = (time.monotonic(), data)
            self._catalog_cache.move_to_end(key)
            while len(self._catalog_cache) > _CACHE_MAX_ENTRIES:
                self._catalog_cache.popitem(last=False)
            on_result(data)

        def _err(exc) -> None:
            if gen == self._profile_gen and on_error is not None:
                on_error(exc)

        run_async(fetch, on_result=_ok, on_error=_err)

    def _error_text(self, exc: Exception) -> str:
        """One user-facing line for a provider failure (never credentials)."""
        headline, detail = error_summary(exc)
        return f"{headline} — {detail}" if detail else headline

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
        """The Guide lists the full lineup (the search index), not whatever
        Live TV category happened to be open. Until the index arrives it
        shows the loaded category and is re-fed by _on_search_index."""
        if self._search_index is not None:
            self._guide_waiting = False
            channels = self._search_index
        else:
            self._guide_waiting = True
            channels = self._channels
            self._load_search_index()
        self._home.set_guide_channels(list(channels[:_GUIDE_LIMIT]))
        self._home.set_guide_current(self._playing_live_id())

    def _fetch_guide_epg(self, stream_id: int) -> None:
        client, gen = self._client, self._profile_gen

        def _deliver(progs) -> None:
            if gen == self._profile_gen:
                self._home.set_guide_programmes(stream_id, progs)

        run_async(
            lambda: client.get_simple_data_table(stream_id),
            on_result=_deliver,
            on_error=lambda _e: _deliver([]),
        )

    # ------------------------------------------------------------------ #
    # Movies / VOD (read-only browse + play)
    # ------------------------------------------------------------------ #
    def _vod_page(self, kind: str):
        return self._home.movies_page if kind == "movies" else self._home.series_page

    def _load_vod_library(self, kind: str) -> None:
        """First visit to Movies / Series for this profile: genre chips plus
        the current genre's titles. Only a *successful* categories fetch
        latches, so a failed visit is retried on the next one."""
        state = self._vod_cats_state[kind]
        if state in ("ok", "loading"):
            return
        self._vod_cats_state[kind] = "loading"
        page, client = self._vod_page(kind), self._client
        fetch = client.get_vod_categories if kind == "movies" else client.get_series_categories

        def _ok(cats) -> None:
            self._vod_cats_state[kind] = "ok"
            page.set_categories(cats)

        def _err(exc) -> None:
            self._vod_cats_state[kind] = ""
            log.warning("%s categories failed: %s", kind, self._error_text(exc))

        self._cached_fetch((kind, "cats"), fetch, _ok, _err, ttl=_CACHE_TTL_VOD_S)
        self._load_vod_category(kind, page.library._requested_cat)

    def _load_vod_category(self, kind: str, category_id) -> None:
        """One genre's titles. The newest request wins: a slow answer for a
        genre clicked earlier is dropped (by the page too, via category=)."""
        if self._vod_cats_state[kind] == "":
            # A retry from the error panel: the chips may have failed too.
            self._load_vod_library(kind)
            return
        self._vod_cat_seq[kind] += 1
        seq = self._vod_cat_seq[kind]
        page, client = self._vod_page(kind), self._client
        if kind == "movies":
            fetch = lambda: client.get_vod_streams(category_id)  # noqa: E731
        else:
            fetch = lambda: client.get_series(category_id)  # noqa: E731

        def _ok(items) -> None:
            if seq != self._vod_cat_seq[kind]:
                return
            page.set_items(items, category=category_id)
            self._home.refresh_search()  # VOD results can join a query on screen

        def _err(exc) -> None:
            if seq == self._vod_cat_seq[kind]:
                page.set_load_error(self._error_text(exc))

        self._cached_fetch((kind, "items", category_id), fetch, _ok, _err, ttl=_CACHE_TTL_VOD_S)

    def _reset_vod_pages(self) -> None:
        """Profile switch: forget every Movies/Series result so the next
        visit loads the new account's library (from "All")."""
        for kind in ("movies", "series"):
            self._vod_cats_state[kind] = ""
            self._vod_cat_seq[kind] += 1
            self._detail_target[kind] = None
            page = self._vod_page(kind)
            page.set_categories([])
            page.library._requested_cat = None  # back to "All" (no public setter)
            page.set_items([], category=None)  # drops the old banner + grid
            page.library.set_loading()
            page._show_library()
            if page.isVisible():
                self._load_vod_library(kind)  # the user is looking at it: reload now

    def _load_movies(self) -> None:
        self._load_vod_library("movies")

    def _load_movies_category(self, category_id) -> None:
        self._load_vod_category("movies", category_id)

    def _open_movie_detail(self, movie) -> None:
        page, client = self._home.movies_page, self._client
        page.show_detail(movie, {})  # immediate, then enrich
        self._detail_target["movies"] = movie.id

        def _current() -> bool:
            # still the title asked for, and the detail page still showing
            return self._detail_target["movies"] == movie.id and page.detail.isVisibleTo(page)

        def _ok(info) -> None:
            if _current():
                page.show_detail(movie, info if isinstance(info, dict) else {})

        def _err(exc) -> None:
            if _current():
                log.warning("Movie info failed: %s", self._error_text(exc))
                page.set_detail_error(movie)

        self._cached_fetch(
            ("movies", "info", movie.id), lambda: client.get_vod_info(movie.id), _ok, _err,
            ttl=_CACHE_TTL_VOD_S,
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

    def _play_media(self, item, resume: bool = True) -> None:
        """Play a VOD movie / episode through the existing player (not live),
        picking up where it was left unless it was (nearly) finished."""
        if hasattr(item, "season"):  # Episode
            url = self._client.build_series_url(item)
        elif getattr(item, "kind", "vod") in ("vod", "movie"):  # Movie
            url = self._client.build_vod_url(item)
        else:
            log.warning("Not a playable movie/episode: %r", item)
            return
        self._end_vod_session()  # keep the position of whatever played before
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
        meta = self._vod_meta_for(item)
        entry = self._progress.get(progress_key(meta["kind"], meta["id"])) or {}
        try:
            pos, dur = float(entry.get("pos", 0)), float(entry.get("dur", 0))
        except (TypeError, ValueError):
            pos = dur = 0.0
        self._pending_resume = (
            (meta["kind"], meta["id"], pos)
            if resume and dur > 0 and _RESUME_MIN_S <= pos < dur * _RESUME_DONE_FRAC
            else None
        )
        self.controller.load(shim, url)
        self._vod_meta = meta
        self._progress_timer.start()
        # Card: the movie / the series as the title, plus one quiet line
        # (V9) — the OSD leaves the name out while the card shows it.
        if hasattr(item, "season"):  # Episode
            series, title = getattr(item, "series_name", "") or "", clean_name(item.title)
            tag = f"S{item.season} · E{item.episode}"
            self.video_container.now_playing.set_vod_details(
                series or title, [tag, title if series else ""], runtime=False
            )
        else:
            self.video_container.now_playing.set_vod_details(
                item.name, ["Movie", getattr(item, "year", None) or ""]
            )
        # Poster/still for the now-playing overlay (EPG doesn't apply to VOD).
        if getattr(item, "icon", None):
            self._load_card_logo(
                item.icon, self._now_playing_logo_setter(shim.id, shim.kind), _ART_PRIORITY
            )
        self._show_player()
        self._set_vod_presentation(True)
        # The player lives on the Live TV page, but a movie isn't live TV:
        # keep the sidebar on the section it came from.
        nav = getattr(self._home, "_nav_series" if shim.kind == "series" else "_nav_movies", None)
        if nav is not None:
            nav.setChecked(True)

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
            if not dialogs.confirm(
                self,
                "Download while playing?",
                "Your IPTV account allows one connection at a time.\n"
                "Downloading now may interrupt playback, or the download "
                "may fail until you stop watching.\n\nStart the download anyway?",
                ok="Download anyway", cancel="Not now", kind="warning",
            ):
                return
        path, _filter = QFileDialog.getSaveFileName(
            self, "Save download as", suggested, f"Video (*.{ext});;All files (*.*)"
        )
        if not path:
            return
        # Dialogs track themselves (download.active_dialogs) and delete
        # themselves when closed; download.shutdown_all() stops them on exit.
        dialog = DownloadDialog(title, url, path, self)
        dialog.show()

    def _set_vod_presentation(self, on: bool) -> None:
        """Hide/show the live channel browser around the video. The browser
        lists live channels — leaving it up next to a playing movie reads as
        if the movie were one of them."""
        self._vod_mode = on
        self._sync_live_chrome()

    def _on_live_tv_nav(self) -> None:
        """Sidebar 'Live TV' while a movie plays: bring the channel browser
        back so a channel can be picked (the movie keeps playing until then)."""
        if self._vod_mode:
            self._set_vod_presentation(False)
        if self._playing_live_id() is not None:
            self._show_player()
        else:
            self._show_categories()

    # ------------------------------------------------------------------ #
    # Series (read-only browse + play)
    # ------------------------------------------------------------------ #
    def _load_series(self) -> None:
        self._load_vod_library("series")

    def _load_series_category(self, category_id) -> None:
        self._load_vod_category("series", category_id)

    def _open_series_detail(self, series) -> None:
        page, client = self._home.series_page, self._client
        page.show_detail(series, {}, [])  # immediate shell
        self._detail_target["series"] = series.id

        def _current() -> bool:
            return self._detail_target["series"] == series.id and page.detail.isVisibleTo(page)

        def _done(info) -> None:
            if not _current():
                return
            try:
                episodes = XtreamClient.parse_episodes(info)
            except Exception as exc:  # noqa: BLE001 - malformed provider payload
                log.warning("Couldn't parse episodes of %r: %s", series.name, exc)
                page.set_detail_error(series)
                return
            # Episodes don't carry their series id; resume positions need it.
            for ep in episodes:
                self._episode_series[ep.id] = (series.id, clean_name(series.name))
            page.show_detail(series, info if isinstance(info, dict) else {}, episodes)

        def _err(exc) -> None:
            if _current():
                log.warning("Series info failed: %s", self._error_text(exc))
                page.set_detail_error(series)

        self._cached_fetch(
            ("series", "info", series.id), lambda: client.get_series_info(series.id), _done,
            _err, ttl=_CACHE_TTL_VOD_S,
        )

    def _fetch_hero_epg(self, stream: Stream) -> None:
        """Best-effort now/next for the dashboard hero (read-only EPG metadata —
        never opens a stream, so it's safe alongside the one live connection)."""
        sid, client, gen = stream.id, self._client, self._profile_gen
        self._hero_epg_target = sid
        # Every Home visit refreshes the hero: reuse a recent answer for the
        # same channel instead of asking the provider again each time.
        memo = getattr(self, "_hero_epg_memo", None)
        if (
            memo is not None and memo[:2] == (sid, gen)
            and time.monotonic() - memo[2] < _HERO_EPG_TTL_S
        ):
            self._on_hero_epg(sid, memo[3])
            return

        def _got(listings) -> None:
            if gen != self._profile_gen:
                return  # the old account's answer
            self._hero_epg_memo = (sid, gen, time.monotonic(), listings)
            self._on_hero_epg(sid, listings)

        run_async(
            lambda: client.get_short_epg(sid, 3),
            on_result=_got,
            on_error=lambda _e: None,
        )

    def _on_hero_epg(self, sid: int, listings) -> None:
        if getattr(self, "_hero_epg_target", None) != sid:
            return  # a newer hero superseded this fetch
        now_t, next_t, frac, start, stop = self._parse_now_next(listings)
        if now_t or next_t:
            self._home.set_now_next(now_t, next_t, frac, start=start, end=stop)

    def _fetch_now_playing(self, stream: Stream) -> None:
        """Feed the player's now-playing overlay: logo + current programme
        (both read-only — the logo is cached, EPG is metadata, no stream)."""
        sid, client = stream.id, self._client
        self._now_playing_target = sid
        if getattr(stream, "icon", None):
            self._load_card_logo(
                stream.icon,
                self._now_playing_logo_setter(sid, getattr(stream, "kind", "live")),
                _ART_PRIORITY,
            )
        run_async(
            lambda: client.get_short_epg(sid, 4),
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
        if getattr(cur, "kind", "live") == "live":
            self._watch_info.set_listings(listings)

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
    def _parse_now_next(listings) -> tuple[str | None, str | None, float, int | None, int | None]:
        """(now title, next title, fraction elapsed, now start, now stop) —
        the times are None when nothing is on air."""
        rows = MainWindow._epg_rows(listings)
        if not rows:
            return (None, None, 0.0, None, None)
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
            return (
                title, upcoming[2] if upcoming else None, max(0.0, min(1.0, frac)), start, stop
            )
        if upcoming:
            return (None, upcoming[2], 0.0, None, None)
        return (None, None, 0.0, None, None)

    # ------------------------------------------------------------------ #
    # Category dropdown (list_cat stays a headless data model — see
    # _build_ui) + lazy per-row EPG for the flat channel browser
    # ------------------------------------------------------------------ #
    def _sync_cat_button_text(self, current: QListWidgetItem, _prev) -> None:
        """Keep the pane title ('#BrowserTitle') and the rail in sync with list_cat's
        current row — a separate slot from _on_category_changed so that
        method's existing signature/behavior stays untouched."""
        if current is not None:
            cat_id = current.data(_ROLE_ID)
            self._cat_btn.set_full_text(self._cat_grid.display_name(cat_id) or current.text())

    def _visible_rows(self, margin: int = _ROW_PREFETCH) -> list[int]:
        """Rows on screen (plus ``margin`` rows either side), skipping rows
        the filter hides. Bounded by what one viewport can show — never "to
        the end of the list" (that used to schedule thousands of EPG fetches
        when a filter left only a few rows visible)."""
        count = self.list_chan.count()
        if count == 0 or not self.list_chan.isVisible():
            return []
        top = self.list_chan.indexAt(QPoint(1, 1))
        per_page = self.list_chan.viewport().height() // _ROW_PITCH + 2
        shown = self._filter_rows
        if shown is None:
            start = top.row() if top.isValid() else 0
            return list(range(max(0, start - margin), min(count, start + per_page + margin)))
        if not shown:
            return []
        pos = bisect.bisect_left(shown, top.row()) if top.isValid() else 0
        return shown[max(0, pos - margin) : pos + per_page + margin]

    def _schedule_visible_refresh(self) -> None:
        self._visible_timer.start()

    def _load_visible_epg(self) -> None:
        """Fill the rows near the viewport: programme line (read-only
        get_short_epg metadata — never opens a stream, safe alongside the one
        live connection) and logo. Cached answers apply immediately; misses
        replace the pending EPG queue (so rows scrolled past are dropped)
        and are fetched a few at a time by _pump_epg."""
        rows = self._visible_rows()
        if not rows:
            self._epg_queue = []
            return
        now = time.time()
        need: list[int] = []
        for row in rows:
            if row >= len(self._channels):
                break
            stream = self._channels[row]
            item = self.list_chan.item(row)
            entry = self._epg_cache.get(stream.id)
            if entry is not None:
                title = entry[0] or ""
                if item.data(_ROLE_EPG) != entry[2]:
                    item.setData(_ROLE_EPG, entry[2])
                if item.data(_ROLE_PROGRAM) != title:
                    item.setData(_ROLE_PROGRAM, title)
            if (entry is None or entry[1] <= now) and stream.id not in self._epg_fetching:
                need.append(stream.id)
            if stream.icon and stream.icon not in self._icon_cache:
                self._load_row_logo(stream.icon)
        self._epg_queue = need
        self._pump_epg()

    def _pump_epg(self) -> None:
        epoch, client = self._epg_epoch, self._client
        while self._epg_queue and len(self._epg_fetching) < _EPG_MAX_INFLIGHT:
            sid = self._epg_queue.pop(0)
            if sid in self._epg_fetching:
                continue
            self._epg_fetching.add(sid)
            run_async(
                lambda sid=sid: client.get_short_epg(sid, 3),
                on_result=lambda listings, sid=sid: self._on_row_epg(sid, epoch, listings),
                on_error=lambda _e, sid=sid: self._on_row_epg(sid, epoch, None),
            )

    @staticmethod
    def _current_show(listings) -> tuple[str | None, float, tuple | None]:
        """(title of the show on air now or None, unix time it stops,
        (start, stop, next title, next start) or None)."""
        now = time.time()
        rows = MainWindow._epg_rows(listings)
        for i, (start, stop, title) in enumerate(rows):
            if start <= now < stop:
                nxt = rows[i + 1] if i + 1 < len(rows) else None
                info = (float(start), float(stop),
                        clean_name(nxt[2]) if nxt else "", float(nxt[0]) if nxt else 0.0)
                return (clean_name(title) or None, float(stop), info)
        return (None, now + _EPG_EMPTY_TTL, None)

    def _on_row_epg(self, sid: int, epoch: int, listings) -> None:
        if epoch != self._epg_epoch:
            return  # answer from the previous profile's provider
        self._epg_fetching.discard(sid)
        # Failures and empty answers are cached too (for _EPG_EMPTY_TTL):
        # some providers have no EPG for many channels, and re-asking on
        # every scroll would hammer them. "" leaves the line blank.
        title, until, info = self._current_show(listings)
        self._epg_cache[sid] = (title, until, info)
        row = self._row_by_id.get(sid)
        if row is not None:
            item = self.list_chan.item(row)
            if item is not None:
                if item.data(_ROLE_EPG) != info:
                    item.setData(_ROLE_EPG, info)
                if item.data(_ROLE_PROGRAM) != (title or ""):
                    item.setData(_ROLE_PROGRAM, title or "")
        self._pump_epg()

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
        self._notify(f"Switching to {clean_name(profile.name) or profile.name}…", 20000)
        client = XtreamClient(profile.host, profile.username, profile.password)
        self._switch_seq += 1
        seq = self._switch_seq

        def _ok(info) -> None:
            if seq != self._switch_seq:  # a newer switch was requested meanwhile
                self._close_client_later(client)
                return
            self._apply_profile(profile, client, info)
            if on_applied:
                on_applied()

        def _err(exc) -> None:
            self._close_client_later(client)
            if seq == self._switch_seq:
                self._on_switch_error(profile, exc)

        run_async(client.authenticate, on_result=_ok, on_error=_err)

    def _on_switch_error(self, profile: Profile, exc: Exception) -> None:
        headline, detail = error_summary(exc)
        log.warning("Profile switch to %r failed: %s", profile.name, headline)
        self._set_status(f"Couldn't switch to {profile.name}")
        self._notice.hide()
        dialogs.message(self, headline, f"Couldn't switch to '{profile.name}'.\n\n{detail}", "error")
        self._refresh_home()  # restore the highlight on the active profile

    def _close_client_later(self, client) -> None:
        """Close a discarded client once its in-flight calls had time to end
        (their answers are dropped by the profile generation anyway)."""
        if client is None or client is self._client:
            return
        close = getattr(client, "close", None)
        if close is not None:
            QTimer.singleShot(15000, close)

    def _invalidate_provider_state(self) -> None:
        """Everything scoped to the previous account/login goes: in-flight
        answers (profile generation), cached catalogues, channel list and
        its caches, search index, Movies/Series pages."""
        self._profile_gen += 1
        self._catalog_cache.clear()
        self._hls_fallback_ids.clear()  # stream ids are per-provider
        self._search_index = None    # re-fetched lazily for the new account
        self._search_index_gen = None
        self._guide_waiting = False
        self._pending_restore_cat = None
        self._pending_restore_stream = None
        self._episode_series.clear()
        clear_image_queue()  # queued logos/posters belong to the old provider
        self._reset_channel_list()
        self._channel_generation += 1  # invalidate any in-flight stream fetches
        self._reset_vod_pages()
        self.video_container.osd.set_channel_name("")

    def _apply_profile(self, profile: Profile, client: XtreamClient, user_info) -> None:
        """Make ``profile`` active: swap client, reload favorites + categories."""
        # Pending history / resume writes belong to the profile being left.
        self._end_vod_session()
        self._flush_recent()
        try:
            self.controller.stop()  # stop the previous account's stream
        except Exception:  # pragma: no cover
            log.debug("Stopping playback failed.", exc_info=True)
        old_client = self._client
        self._active_profile = profile
        self._client = client
        self._close_client_later(old_client)
        self._user_info = user_info or {}
        self._config.xtream = XtreamConfig(profile.host, profile.username, profile.password)
        self._config.state.active_profile = profile.name
        self._config.state.last_category_id = ""
        self._config.state.last_stream_id = 0

        self._favorites = self._load_favorite_streams(profile.name)
        self._fav_ids = {s.id for s in self._favorites}
        self._load_recent(profile.name)
        self._progress = load_progress(profile.name)
        self._progress_dirty = False
        self._invalidate_provider_state()

        self._update_title()
        self._refresh_home()
        self._refresh_progress_views()
        self._load_categories()
        # Last, so a failed write can't leave a half-switched profile.
        self._flush_config()
        self._set_status(f"Switched to {profile.name}")
        self._notify(f"Switched to {clean_name(profile.name) or profile.name}")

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
        if not save_profiles(self._profiles):
            self._warn_save_failed()
        client = XtreamClient(new.host, new.username, new.password)
        self._switch_seq += 1  # supersedes any switch still signing in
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

        if is_active:
            # Pending writes go out under the old nickname before any rename.
            # The movie keeps playing (and being tracked) unless the
            # credentials change below.
            self._sample_progress()
            self._flush_progress()
            self._flush_recent()
        old_profiles = list(self._profiles)
        self._profiles[idx] = updated
        # profiles.json first: only once the new nickname is saved may the
        # per-profile data (favorites / history / resume points) move to it.
        if not save_profiles(self._profiles):
            self._profiles = old_profiles
            dialogs.message(
                self, "Couldn't save playlist",
                "The changes couldn't be written to disk, so nothing was changed.\n"
                "Check that %APPDATA%\\IPTVPlayer is writable.", "error",
            )
            return
        if renamed and not rename_profile_data(old_name, updated.name):
            self._warn_save_failed()

        if is_active:
            self._active_profile = updated
            self._config.state.active_profile = updated.name
            self._user_info = dlg.user_info or self._user_info
            self._config.xtream = XtreamConfig(
                updated.host, updated.username, updated.password
            )
            # Favorites / recently-watched may have moved to the new nickname.
            self._favorites = self._load_favorite_streams(self._profile_name())
            self._fav_ids = {s.id for s in self._favorites}
            self._load_recent(self._profile_name())
            self._progress = load_progress(self._profile_name())
            self._update_title()
            if creds_changed:
                # Different account/login -> drop the old stream and reload.
                old_client = self._client
                self._client = XtreamClient(updated.host, updated.username, updated.password)
                self._close_client_later(old_client)
                # Its position was flushed above (and moved by the rename).
                self._vod_meta = None
                self._pending_resume = None
                self._progress_timer.stop()
                try:
                    self.controller.stop()
                except Exception:  # pragma: no cover
                    log.debug("Stopping playback failed.", exc_info=True)
                self._config.state.last_stream_id = 0
                self._config.state.last_category_id = ""
                self._invalidate_provider_state()
                self._load_categories()
            self._flush_config()
        self._refresh_home()
        self._set_status(f"Saved '{updated.name}'")
        self._notify(f"Saved “{clean_name(updated.name) or updated.name}”")

    def _remove_current_profile(self) -> None:
        if len(self._profiles) <= 1 or self._active_profile is None:
            return
        cur = self._active_profile
        if not dialogs.confirm(
            self,
            "Remove playlist",
            f"Remove '{cur.name}' from this PC?\nIts favorites, history and resume points go with it.",
            ok="Remove", danger=True,
        ):
            return
        nxt = next(
            p for p in self._profiles if not (p.name == cur.name and p.host == cur.host)
        )
        client = XtreamClient(nxt.host, nxt.username, nxt.password)

        self._switch_seq += 1
        seq = self._switch_seq
        self._notify(f"Switching to {clean_name(nxt.name) or nxt.name}…", 20000)

        def _on_ok(info) -> None:
            if seq != self._switch_seq:
                self._close_client_later(client)
                return
            remaining = [
                p for p in self._profiles if not (p.name == cur.name and p.host == cur.host)
            ]
            if not save_profiles(remaining):
                self._close_client_later(client)
                self._notice.hide()
                dialogs.message(
                    self, "Couldn't remove playlist",
                    "The playlist list couldn't be written to disk, so nothing was removed.\n"
                    "Check that %APPDATA%\\IPTVPlayer is writable.", "error",
                )
                return
            self._profiles = remaining
            self._apply_profile(nxt, client, info)
            # Its favorites, history and resume points go with it — a new
            # playlist given the same nickname must not inherit them.
            if not delete_profile_data(cur.name):
                self._warn_save_failed()
            self._set_status(f"Removed '{cur.name}', now on '{nxt.name}'")
            self._notify(
                f"Removed “{clean_name(cur.name) or cur.name}” — now on "
                f"“{clean_name(nxt.name) or nxt.name}”"
            )

        def _on_err(exc) -> None:
            self._close_client_later(client)
            if seq == self._switch_seq:
                self._on_switch_error(nxt, exc)

        # Validate the target BEFORE removing, so a failure leaves us untouched.
        run_async(client.authenticate, on_result=_on_ok, on_error=_on_err)

    def _set_status(self, message: str) -> None:
        """Log tap for status lines. What the user sees is routed elsewhere:
        playback states -> VideoContainer's status panel (it tracks the
        controller itself), Live TV list states -> the channel column,
        brief notices -> _notify()."""
        log.debug(message)

    def _notify(self, text: str, msec: int = 3500) -> None:
        """Brief notice: the video's toast while the player is on screen,
        else a floating window-level notice over the current page."""
        if self.video_container.isVisible() and not self._is_pip:
            self._notice.hide()
            self.video_container.toast.flash(text, msec)
            return
        if self._is_pip or self._is_fullscreen:
            return
        self._notice.setText(text)
        # Hug short text; wrap long text at ~520px.
        self._notice.setMinimumWidth(0)
        self._notice.setMaximumWidth(16777215)
        natural = self._notice.fontMetrics().horizontalAdvance(text) + 40
        self._notice.setFixedWidth(max(200, min(520, natural, self.width() - 64)))
        self._notice.adjustSize()
        self._place_notice()
        self._notice.show()
        self._notice.raise_()
        self._notice_timer.start(msec)

    def _place_notice(self) -> None:
        parent = self._notice.parentWidget()
        if parent is None:
            return
        self._notice.move(
            max(0, (parent.width() - self._notice.width()) // 2),
            max(0, parent.height() - self._notice.height() - 28),
        )

    def _on_controller_state(self, message: str) -> None:
        """controller.state_changed. "Loading…" / "Couldn't play…" are already
        on screen via the video's status / failure panels; the rest (Low
        Latency, resync-to-live) are one-off notices worth a toast."""
        self._set_status(message)
        if message.startswith(("Loading ", "Couldn't play ")):
            return
        if message.startswith("Failed to load "):
            self.video_container.clear_status()
        self._notify(message)

    def _wire_controller(self) -> None:
        self.controller.state_changed.connect(self._on_controller_state)
        self.controller.hwdec_ok.connect(self._on_hwdec_ok)
        self.controller.hwdec_warning.connect(self._on_hwdec_warning)
        self.controller.stream_unhealthy.connect(self._on_stream_unhealthy)
        self.controller.playback_started.connect(self._on_playback_started)
        self.controller.playback_finished.connect(self._on_playback_finished)
        # Prefs the OSD changes directly on the controller: persist them.
        osd = self.video_container.osd
        osd.slider_vol.valueChanged.connect(self._queue_config_save)
        osd.btn_mute.clicked.connect(self._queue_config_save)
        osd.btn_lowlat.clicked.connect(self._queue_config_save)

    def _on_stream_unhealthy(self, stream: Stream) -> None:
        """The stream keeps replaying old video (the provider's source broke
        and its server loops what it has) or can't be recovered at all.
        First fall back to the provider's HLS endpoint for this channel
        (fresh segments, a different server path) and retry once. If HLS is
        stuck too, offer another copy of the same channel — providers list
        several ("… 4k", "… 4k+", "… HD") and they rarely fail together."""
        current = self.controller.current_stream
        if current is None or current.id != stream.id:
            return  # user already zapped away
        if self._stream_format != "m3u8" and stream.id not in self._hls_fallback_ids:
            self._hls_fallback_ids.add(stream.id)
            log.warning(
                "Stream %r (id=%s) unhealthy on .ts — falling back to HLS.",
                stream.name,
                stream.id,
            )
            self._set_status(f"{stream.name}: stream unstable — switching to HLS…")
            self.video_container.toast.flash("Stream stuck — retrying over HLS…", 4000)
            # Deferred one event-loop turn: this handler can run BEFORE the
            # overlay's own watchdog.failed slot (connection order), and
            # retrying synchronously would let a stale "Channel unavailable"
            # overlay be painted after the fresh load. Deferring lets every
            # failed/unhealthy slot finish first; the retry's channel_changed
            # then hides the overlay.
            def _retry() -> None:
                cur = self.controller.current_stream
                if cur is not None and cur.id == stream.id:
                    self._play_stream(stream)

            QTimer.singleShot(0, _retry)
            return
        # Deferred for the same reason: our panel must land after the
        # overlay's own "Channel unavailable".
        QTimer.singleShot(0, lambda: self._offer_backup_feed(stream))

    _FEED_NOISE = frozenset(
        ("4k", "uhd", "fhd", "hd", "sd", "hevc", "h265", "h264", "hdr", "8k", "raw", "backup",
         "plus", "vip", "low", "multi", "audio")
    )

    @classmethod
    def _feed_key(cls, name: str) -> str:
        """A channel name without its quality/feed tags, so the copies of one
        channel compare equal: "BEIN SPORTS 1 4k+", "beIN Sports 1 HD" and
        "BEIN SPORTS 1 4k" -> "bein sport 1"."""
        low = clean_name(name or "").casefold()
        low = re.sub(r"\b([48])\s+k\b", r"\1k", low)  # "4 K" -> "4k"
        words = re.sub(r"[^\w]+", " ", low).split()
        words = ["sport" if w == "sports" else w for w in words]
        return " ".join(w for w in words if w not in cls._FEED_NOISE)

    def _backup_feeds(self, stream: Stream) -> list[Stream]:
        """Other copies of ``stream``'s channel (same _feed_key), from the
        full channel index when it's loaded, else the current list —
        provider order, never ones already found stuck this session."""
        key = self._feed_key(stream.name)
        if not key:
            return []
        pool = self._search_index if self._search_index else self._channels
        seen: set[int] = set()
        found: list[Stream] = []
        for cand in pool:
            if (cand.id == stream.id or cand.id in seen or cand.id in self._stuck_feed_ids
                    or getattr(cand, "kind", "live") != "live"):
                continue
            if self._feed_key(cand.name) == key:
                seen.add(cand.id)
                found.append(cand)
        return found

    def _offer_backup_feed(self, stream: Stream) -> None:
        cur = self.controller.current_stream
        if cur is None or cur.id != stream.id:
            return
        self._stuck_feed_ids.add(stream.id)
        looping = not self.controller.watchdog.gave_up
        name = clean_name(stream.name) or stream.name
        title = "This feed is stuck replaying" if looping else "Channel unavailable"
        backups = self._backup_feeds(stream)
        overlay = self.video_container.reconnect
        if not backups:
            log.warning("Stream %r (id=%s) stuck; no other copy of the channel found.",
                        stream.name, stream.id)
            overlay.show_failed(
                title,
                (f"The provider's stream for {name} is repeating old video. "
                 "Try again in a few minutes, or pick another channel.")
                if looping else None,
            )
            return
        backup = backups[0]
        other = clean_name(backup.name) or backup.name
        log.warning("Stream %r (id=%s) stuck — offering backup feed %r (id=%s).",
                    stream.name, stream.id, backup.name, backup.id)
        overlay.show_failed(
            title,
            (f"The provider's stream for {name} is repeating old video. "
             f"{other} is another copy of this channel.")
            if looping else
            f"{name} isn't responding. {other} is another copy of this channel.",
            action=f"Watch {other}",
            on_action=lambda b=backup: self._switch_to_backup(b),
            action_icon="live",
        )

    def _switch_to_backup(self, backup: Stream) -> None:
        self._play_stream(backup)
        row = self._row_for_stream_id(backup.id)
        if row is not None:
            self.list_chan.setCurrentRow(row)
        self.video_container.toast.flash(f"Switched to {clean_name(backup.name) or backup.name}", 3000)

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
                dialogs.message(
                    self, "You're up to date",
                    f"IPTV Player v{updater.current_version()} is the latest version.",
                )
            return
        if self._update_dialog is not None:
            self._update_dialog.close()  # cancels its download, if any
            self._update_dialog.deleteLater()
        # Modeless prompt; keep a reference so it isn't garbage-collected.
        self._update_dialog = UpdateDialog(info, self)
        self._update_dialog.show()

    def _on_update_error(self, exc: Exception, silent: bool) -> None:
        log.warning("Update check failed: %s", exc)
        if not silent:
            dialogs.message(self, "Update check failed", f"Couldn't check for updates:\n{exc}", "warning")

    # ------------------------------------------------------------------ #
    # Categories
    # ------------------------------------------------------------------ #
    def _load_categories(self) -> None:
        self._set_status("Loading categories…")
        client, gen = self._client, self._profile_gen
        if not self._channels:
            self._set_channel_state("loading")

        def _ok(categories) -> None:
            if gen == self._profile_gen:
                self._on_categories(categories)

        def _err(exc) -> None:
            if gen != self._profile_gen:
                return  # the old account's answer
            self._chan_loading_timer.stop()
            self._set_channel_state("error")
            if self._pending_restore_stream:
                self.video_container.clear_status()
            self._on_net_error(exc)

        # Deliberately uncached: startup / Retry / profile switch want it fresh.
        run_async(client.get_categories, on_result=_ok, on_error=_err)

    def _on_categories(self, categories: list) -> None:
        self._hide_net_banner()  # provider is answering again
        self._categories = categories
        self.list_cat.blockSignals(True)
        self.list_cat.clear()
        fav_item = QListWidgetItem(self._fav_icon, self._fav_label())
        fav_item.setData(_ROLE_ID, _FAV_CAT)
        self.list_cat.addItem(fav_item)
        recent_item = QListWidgetItem(self._cat_icon, "Recently watched")
        recent_item.setData(_ROLE_ID, _RECENT_CAT)
        self.list_cat.addItem(recent_item)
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
        self._cat_grid.set_categories(categories)
        self._sync_rail_pins()
        # Per-category counts come from the full channel index (one metadata
        # call, shared with Search / Home / Guide); after the first category
        # loads, so it never competes with it.
        QTimer.singleShot(1500, self._load_search_index)

        # Choose initial category: restored, else first real one, else Favorites.
        # Rows: 0=Favorites, 1=Recently watched, 2=All channels, 3+=categories.
        target_row = 0
        if self._pending_restore_cat:
            for row in range(self.list_cat.count()):
                if self.list_cat.item(row).data(_ROLE_ID) == self._pending_restore_cat:
                    target_row = row
                    break
            if not self._pending_restore_stream:
                # Nothing left to restore after this (a stream restore clears
                # it in _populate_channels): from here category picks save.
                self._pending_restore_cat = None
        elif categories:
            target_row = 3  # first real category (skip the pseudo ones + heavy "All")
        self.list_cat.setCurrentRow(target_row)  # triggers _on_category_changed

    def _on_category_changed(self, current: QListWidgetItem, _prev) -> None:
        if current is None:
            return
        cat_id = current.data(_ROLE_ID)
        if cat_id == _FAV_CAT:
            self._show_favorites()
        elif cat_id == _RECENT_CAT:
            self._show_recent()
        else:
            self._load_streams(cat_id)
        if cat_id and cat_id not in _PSEUDO_CATS and not self._pending_restore_cat:
            self._config.state.last_category_id = cat_id
            self._queue_config_save()

    # ------------------------------------------------------------------ #
    # Channels
    # ------------------------------------------------------------------ #
    def _load_streams(self, category_id) -> None:
        self._channel_generation += 1
        gen = self._channel_generation
        self._set_status("Loading channels…")
        self._chan_state_gen = gen
        self._chan_loading_timer.start()  # shows "Loading channels…" if slow
        client = self._client
        self._cached_fetch(
            ("live", category_id),
            lambda: client.get_streams(category_id),
            lambda streams: self._on_streams(streams, gen),
            lambda exc: self._on_streams_error(exc, gen),
            ttl=_CACHE_TTL_LIVE_S,
        )

    def _on_streams(self, streams: list[Stream], gen: int) -> None:
        if gen != self._channel_generation:
            return  # a newer category selection superseded this fetch
        self._hide_net_banner()  # provider is answering again
        self._channels = streams
        self._populate_channels(gen, f"{len(streams)} channels")

    def _on_streams_error(self, exc: Exception, gen: int) -> None:
        if gen != self._channel_generation:
            return  # a newer category (or profile) superseded this fetch
        self._chan_loading_timer.stop()
        self._set_channel_state("error")
        if self._pending_restore_stream:
            self._pending_restore_stream = None
            self.video_container.clear_status()
        self._on_net_error(exc)

    def _show_favorites(self) -> None:
        """Show the favorites list locally (no server fetch)."""
        self._channel_generation += 1
        gen = self._channel_generation
        self._channels = list(self._favorites)
        self._populate_channels(gen, f"{len(self._channels)} favorites")

    def _show_recent(self) -> None:
        """Recently watched live channels, newest first (local, no fetch)."""
        self._channel_generation += 1
        gen = self._channel_generation
        self._channels = [s for s in self._recent if getattr(s, "kind", "live") == "live"]
        self._populate_channels(gen, f"{len(self._channels)} recently watched")

    def _select_category(self, cat_id) -> None:
        """The category rail picked ``cat_id``: drive the headless category
        model (same currentRow -> _on_category_changed path as ever)."""
        for row in range(self.list_cat.count()):
            if self.list_cat.item(row).data(_ROLE_ID) == cat_id:
                if row != self.list_cat.currentRow():
                    self.list_cat.setCurrentRow(row)
                break

    def _open_category(self, cat_id) -> None:
        """A category tile was picked: its channels beside the video."""
        if self.ed_filter.text():
            self.ed_filter.clear()
        self._select_category(cat_id)
        self._live_stack.setCurrentWidget(self._live_split)
        self.list_chan.setFocus(Qt.FocusReason.OtherFocusReason)

    def _search_all_channels(self, text: str) -> None:
        """The grid's "Search channels for ...": All channels, filtered by ``text``."""
        self._select_category(None)
        self._live_stack.setCurrentWidget(self._live_split)
        self.ed_filter.setText(text)
        self._apply_channel_filter()
        self.ed_filter.setFocus(Qt.FocusReason.OtherFocusReason)

    def _sync_rail_pins(self) -> None:
        live_recent = sum(1 for s in self._recent if getattr(s, "kind", "live") == "live")
        self._cat_grid.set_pin_counts(len(self._favorites), live_recent)

    def _populate_channels(self, gen: int, status: str) -> None:
        """Fill the channel list from self._channels (shared by streams + favs).

        Items carry data only (the cleaned name; EPG/logo roles are filled
        lazily for on-screen rows) — _ChannelDelegate paints them — so even
        a 15k "All channels" list builds in well under a second."""
        self._chan_loading_timer.stop()
        names = [clean_name(s.name) for s in self._channels]
        self._row_by_id = {s.id: row for row, s in enumerate(self._channels)}
        self._chan_keys = [n.casefold() for n in names]
        self._filter_rows = None
        self._epg_queue = []
        self.list_chan.setUpdatesEnabled(False)
        self.list_chan.clear()
        self.list_chan.addItems(names)
        self.list_chan.setUpdatesEnabled(True)
        self._set_status(status)
        self._apply_channel_filter()  # re-applies any typed filter + state + EPG

        # Restore last-watched channel (once), else keep the playing channel
        # selected if it's in this category.
        if self._pending_restore_stream:
            row = self._row_for_stream_id(self._pending_restore_stream)
            self._pending_restore_stream = None
            self._pending_restore_cat = None
            if row is not None:
                self.list_chan.setCurrentRow(row)
                self._play_stream(self._channels[row])  # "Tuning in…" takes over
                return
            self.video_container.clear_status()  # the saved channel is gone
        playing = self._playing_live_id()
        row = self._row_for_stream_id(playing) if playing is not None else None
        if row is not None:
            self.list_chan.setCurrentRow(row)
            self.list_chan.scrollToItem(
                self.list_chan.item(row), QAbstractItemView.ScrollHint.PositionAtCenter
            )

    def _row_for_stream_id(self, stream_id: int) -> int | None:
        return self._row_by_id.get(stream_id)

    def _stream_at_row(self, row: int) -> Stream | None:
        return self._channels[row] if 0 <= row < len(self._channels) else None

    def _playing_live_id(self) -> int | None:
        """Id of the live channel in the player (None when idle / VOD)."""
        cur = self.controller.current_stream
        if cur is None or getattr(cur, "kind", "live") != "live":
            return None
        return cur.id

    def _on_playing_changed(self, stream) -> None:
        """controller.channel_changed: move the list cursor to the channel
        now on air (wherever playback was started from) and repaint the
        playing marker."""
        live = stream is not None and getattr(stream, "kind", "live") == "live"
        if live:
            row = self._row_for_stream_id(stream.id)
            if row is not None and row != self.list_chan.currentRow():
                self.list_chan.setCurrentRow(row)
        self.list_chan.viewport().update()
        self._sync_watch_info(stream)
        self._cat_grid.set_playing_category(getattr(stream, "category_id", None) if live else "__none__")
        self._home.set_guide_current(stream.id if live else None)

    def _sync_watch_info(self, stream) -> None:
        """Point the info under the video at the playing live channel (a
        re-emit for the same channel — retry — keeps its programme data)."""
        live = stream is not None and getattr(stream, "kind", "live") == "live"
        sid = stream.id if live else None
        if sid == self._watch_sid:
            if live:
                self._watch_info.set_favorite(sid in self._fav_ids)
            return
        self._watch_sid = sid
        if not live:
            self._watch_info.set_channel(None)
            return
        num = getattr(stream, "num", None)
        sub = "  ·  ".join(x for x in (
            f"Channel {num}" if num else "", self._cat_grid.display_name(stream.category_id)) if x)
        self._watch_info.set_channel(
            clean_name(stream.name) or stream.name, sub, self._cached_row_logo(stream.icon),
            stream.id in self._fav_ids,
        )

    def _watch_toggle_favorite(self) -> None:
        cur = self.controller.current_stream
        if cur is not None and getattr(cur, "kind", "live") == "live":
            self._toggle_favorite(cur)

    def _reset_channel_list(self) -> None:
        """Profile switch: drop the channel list and every provider-scoped
        cache (stream ids / logo URLs belong to the old account — cached EPG
        text could otherwise land on a coincidentally-same-id channel)."""
        self._channels = []
        self._row_by_id = {}
        self._chan_keys = []
        self._filter_rows = None
        self.list_chan.clear()
        self._epg_cache.clear()
        self._epg_fetching.clear()
        self._epg_queue = []
        self._epg_epoch += 1  # in-flight EPG / logo answers are now stale
        self._icon_cache.clear()
        self._icon_fetching.clear()
        self._icon_failed.clear()
        self._home_logo_cache.clear()
        self._home_logo_bytes = 0
        self._card_logo_waiters.clear()
        self._update_channel_count()
        self._set_channel_state("loading")

    # ------------------------------------------------------------------ #
    # Channel column states (loading / empty / no matches / error)
    # ------------------------------------------------------------------ #
    def _show_channels_loading(self) -> None:
        if self._chan_state_gen == self._channel_generation:
            self._set_channel_state("loading")

    def _set_channel_state(self, state: str | None) -> None:
        """Swap the list for a centred message (None = show the list)."""
        if state is None:
            self._chan_stack.setCurrentWidget(self.list_chan)
            return
        query = self.ed_filter.text().strip()
        cur_id = self._current_category_id()
        is_fav = cur_id == _FAV_CAT
        icon, title, hint, action, label = {
            "loading": ("live", "Loading channels…", "", None, ""),
            "error": (
                "globe",
                "Couldn't load channels",
                "The provider didn't answer. Check your connection and try again.",
                "retry",
                "Try again",
            ),
            "empty": (
                ("star", "No favorites yet", "Right-click any channel and choose "
                 "Add to Favorites to pin it here.", None, "")
                if is_fav
                else ("clock", "Nothing watched yet", "Channels you watch show up here.", None, "")
                if cur_id == _RECENT_CAT
                else ("live", "No channels in this category", "", None, "")
            ),
            "nomatch": (
                "search",
                f"No matches for “{query}”",
                "Try a shorter name, or clear the filter.",
                "clear",
                "Clear filter",
            ),
        }[state]
        self._chan_empty.set_content(icon, title, hint, label if action is not None else None)
        self._chan_state_action = action
        self._chan_stack.setCurrentWidget(self._chan_state)

    def _on_channel_state_action(self) -> None:
        if self._chan_state_action == "clear":
            self.ed_filter.clear()
            self._apply_channel_filter()
            self.ed_filter.setFocus()
        elif self._chan_state_action == "retry":
            current = self.list_cat.currentItem()
            if current is not None:
                self._on_category_changed(current, None)
            else:
                self._load_categories()

    def _current_category_id(self):
        current = self.list_cat.currentItem()
        return current.data(_ROLE_ID) if current is not None else None

    def _update_channel_count(self) -> None:
        """Meta line under the title: "Sports · 24 channels" (mono count),
        "12 of 412 channels" while filtering."""
        total = len(self._channels)
        shown = total if self._filter_rows is None else len(self._filter_rows)
        mono = f"font-family:'{theme.MONO_FONT}'; font-size:11px;"
        dot = f' <span style="color:{theme.TEXT_DISABLED};">&middot;</span> '
        if shown == total:
            count = f'<span style="{mono}">{total:,}</span>'
        else:
            count = f'<span style="{mono}">{shown:,}</span> of <span style="{mono}">{total:,}</span>'
        noun = "channel" if total == 1 else "channels"
        parts = [f"{count} {noun}"] if total else []
        self._chan_count.setText(
            f'<span style="color:{theme.TEXT_FAINT}; font-size:12px;">{dot.join(parts)}</span>'
            if parts else "")

    def _on_channel_clicked(self, item: QListWidgetItem) -> None:
        row = self.list_chan.row(item)
        if not (0 <= row < len(self._channels)) or self._chan_delegate.take_star_click(row):
            return
        stream = self._channels[row]
        # A double-click delivers clicked + activated (+ clicked): don't
        # restart the stream that the first click just started.
        last_id, last_t = self._last_click_play
        now = time.monotonic()
        if last_id == stream.id and now - last_t < 1.0 and self._playing_live_id() == stream.id:
            return
        self._last_click_play = (stream.id, now)
        self._play_stream(stream)

    def _play_stream(self, stream: Stream) -> None:
        if getattr(stream, "kind", "live") != "live":
            # build_url() is the /live/ endpoint: a movie id there tunes an
            # unrelated channel (the id spaces are independent).
            log.warning("Refusing to play non-live item %r as a channel.", stream)
            return
        self._end_vod_session()  # keep a movie's position before replacing it
        if self._vod_mode:
            self._set_vod_presentation(False)
        fmt = "m3u8" if stream.id in self._hls_fallback_ids else self._stream_format
        url = self._client.build_url(stream, fmt)
        self.controller.load(stream, url)
        self._config.state.last_stream_id = stream.id
        if stream.category_id:
            self._config.state.last_category_id = stream.category_id
        self._queue_config_save()  # last channel survives a crash / kill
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
        menu.setMinimumWidth(260)
        num = getattr(stream, "num", None)
        add_header(menu, stream.name, clean_name(stream.category or "") or "Live channel",
                   str(num) if num else initials(stream.name, 2))
        # Drawn icons, never a text star (U+2605 isn't in the bundled fonts
        # and rendered as a tofu box).
        playing = self._playing_live_id() == stream.id
        play = menu.addAction(osd_icon("play", theme.TEXT_DIM, 18),
                              "Playing now" if playing else "Play channel")
        play.setEnabled(not playing)
        play.triggered.connect(lambda _=False, s=stream: self._play_stream(s))
        if is_fav:
            action = menu.addAction(nav_icon("star_fill", theme.RATING, 18), "Remove from Favorites")
        else:
            action = menu.addAction(nav_icon("star", theme.TEXT_DIM, 18), "Add to Favorites")
        action.triggered.connect(lambda _=False, s=stream: self._toggle_favorite(s))
        menu.exec(self.list_chan.viewport().mapToGlobal(pos))

    def _toggle_favorite(self, stream: Stream) -> None:
        if getattr(stream, "kind", "live") != "live":
            return  # favorites are a live-channel list (see _toggle_featured_favorite)
        before, before_ids = list(self._favorites), set(self._fav_ids)
        if stream.id in self._fav_ids:
            self._fav_ids.discard(stream.id)
            self._favorites = [s for s in self._favorites if s.id != stream.id]
        else:
            self._fav_ids.add(stream.id)
            self._favorites.append(stream)
        if not save_favorites(
            self._profile_name(), [self._stream_to_dict(s) for s in self._favorites]
        ):
            # Nothing was written: don't show a star that won't survive a restart.
            self._favorites, self._fav_ids = before, before_ids
            self._notify("Couldn't save favorites — check that %APPDATA%\\IPTVPlayer "
                         "is writable.", 6000)
            return
        self._update_fav_category_label()
        self.list_chan.viewport().update()
        cur = self.controller.current_stream
        if cur is not None and cur.id == stream.id:
            self._watch_info.set_favorite(stream.id in self._fav_ids)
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
                self._cat_btn.set_full_text(label)
        self._sync_rail_pins()

    @staticmethod
    def _dict_to_stream(d) -> Stream | None:
        """A saved favorite / history row as a Stream, or None if the row is
        unusable (not a dict, no numeric id) — callers skip those."""
        if not isinstance(d, dict):
            return None
        try:
            sid = int(d.get("id"))
        except (TypeError, ValueError):
            return None
        if sid <= 0:
            return None
        icon, epg_id, cat_id = d.get("icon"), d.get("epg_id"), d.get("category_id")
        num = d.get("num")
        return Stream(
            id=sid,
            name=str(d.get("name") or ""),
            category=str(d.get("category") or ""),
            icon=icon if isinstance(icon, str) and icon else None,
            epg_id=str(epg_id) if epg_id not in (None, "") else None,
            kind=str(d.get("kind") or "live"),
            num=num if isinstance(num, int) else None,
            category_id=str(cat_id) if cat_id not in (None, "") else None,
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
    def _os_maximized(self) -> bool:
        return bool(self.windowState() & Qt.WindowState.WindowMaximized)

    def _toggle_maximize(self) -> None:
        if self._os_maximized():
            # Maximized by the OS (Win+Up, snap, taskbar menu): let it restore;
            # changeEvent re-syncs the chrome.
            self.showNormal()
            return
        if self._is_win_maximized:
            self._is_win_maximized = False
            self._titlebar.set_maximized(False)
            if self._pre_maximize_geometry is not None:
                self.setGeometry(self._clamped_to_screen(self._pre_maximize_geometry))
            self._layout_edge_grips()
        else:
            self._pre_maximize_geometry = self.geometry()
            self._enter_maximized()

    def _clamped_to_screen(self, rect: QRect) -> QRect:
        """``rect`` moved/shrunk onto a connected screen (the monitor it was
        saved on may have been unplugged since)."""
        screen = QApplication.screenAt(rect.center()) or self.screen() or QApplication.primaryScreen()
        if screen is None:
            return rect
        avail = screen.availableGeometry()
        w, h = min(rect.width(), avail.width()), min(rect.height(), avail.height())
        x = min(max(rect.x(), avail.left()), avail.right() - w + 1)
        y = min(max(rect.y(), avail.top()), avail.bottom() - h + 1)
        return QRect(x, y, w, h)

    def _enter_maximized(self) -> None:
        screen = self.screen() or QApplication.primaryScreen()
        if screen is not None:
            self.setGeometry(screen.availableGeometry())
        self._is_win_maximized = True
        self._titlebar.set_maximized(True)
        self._layout_edge_grips()

    def changeEvent(self, event) -> None:  # noqa: N802 (Qt override)
        """Keep the manual-maximize flag, the title bar glyph and the resize
        grips in step with maximize/restore the OS did on its own."""
        if (
            event.type() == QEvent.Type.WindowStateChange
            and not self._is_fullscreen
            and not self._is_pip
        ):
            if self._os_maximized():
                if not self._is_win_maximized:
                    self._pre_maximize_geometry = self.normalGeometry()
                self._is_win_maximized = True
            elif event.oldState() & Qt.WindowState.WindowMaximized:
                self._is_win_maximized = False
            self._titlebar.set_maximized(self._is_win_maximized)
            self._layout_edge_grips()
        super().changeEvent(event)

    def _on_titlebar_drag(self) -> None:
        if self._is_win_maximized and not self._os_maximized():
            # Restore first, keeping the grab point under the cursor (at the
            # same fraction of the title bar) so the window follows it.
            cursor = QCursor.pos()
            frac = (cursor.x() - self.x()) / max(1, self.width())
            self._toggle_maximize()
            geo = self.geometry()
            self.move(cursor.x() - int(geo.width() * frac), cursor.y() - _TITLEBAR_H // 2)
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
        # The caption buttons own the top-right corner (like native ones):
        # no top strip or corner grip over them, and the right edge starts
        # below the title bar — throwing the mouse into the corner must hit
        # Close, not start a resize.
        top_w = max(0, w - _CAPTION_BTNS_W - c)
        geos = {
            "top": (c, 0, top_w, t),
            "bottom": (c, h - t, mid_w, t),
            "left": (0, c, t, mid_h),
            "right": (w - t, _TITLEBAR_H, t, max(0, h - _TITLEBAR_H - c)),
            "topleft": (0, 0, c, c),
            "topright": (0, 0, 0, 0),
            "bottomleft": (0, h - c, c, c),
            "bottomright": (w - c, h - c, c, c),
        }
        # PiP has its own aspect-locked resize handles (video_container.py);
        # the free-resize window grips would fight with them.
        visible = not self._is_fullscreen and not self._is_win_maximized and not self._is_pip
        for key, grip in self._edge_grips.items():
            grip.setGeometry(*geos[key])
            grip.setVisible(visible and key != "topright")
            grip.raise_()

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt override)
        super().resizeEvent(event)
        self._layout_edge_grips()
        if self._notice.isVisible():
            self._place_notice()
        self._schedule_visible_refresh()  # a taller window may reveal new rows

    def _apply_channel_filter(self, *_args) -> None:
        """Show only rows whose cleaned name contains the typed text.

        Matches against the casefolded names precomputed in
        _populate_channels and only touches rows whose hidden state actually
        changes (set differences, then QListView.setRowHidden — no Python
        item wrapper per row), so re-filtering a 15k list is a cheap string
        scan. Then swaps in the right column state and refreshes the
        on-screen rows."""
        self._filter_timer.stop()
        text = self.ed_filter.text().strip().casefold()
        count = self.list_chan.count()
        shown = [r for r, key in enumerate(self._chan_keys) if text in key] if text else None
        prev = self._filter_rows
        if shown != prev:
            every = set(range(count))
            now_vis = set(shown) if shown is not None else every
            was_vis = set(prev) if prev is not None else every
            set_hidden = self.list_chan.setRowHidden
            self.list_chan.setUpdatesEnabled(False)
            for row in was_vis - now_vis:
                set_hidden(row, True)
            for row in now_vis - was_vis:
                set_hidden(row, False)
            self.list_chan.setUpdatesEnabled(True)
        self._filter_rows = shown
        if count == 0:
            self._set_channel_state("empty")
        elif shown == []:
            self._set_channel_state("nomatch")
        else:
            self._set_channel_state(None)
        self._update_channel_count()
        self._visible_timer.start()  # rows on screen changed: fetch EPG/logos

    def _shown_rows(self):
        """Rows the filter currently shows, in order (a range when unfiltered)."""
        return range(self.list_chan.count()) if self._filter_rows is None else self._filter_rows

    def _step_row(self, row: int | None, delta: int, wrap: bool) -> int | None:
        """The shown row ``delta`` positions from ``row`` (None = no current
        row: start from the first/last shown row). Clamps or wraps."""
        rows = self._shown_rows()
        n = len(rows)
        if n == 0:
            return None
        if row is None or row < 0:
            return rows[0] if delta > 0 else rows[-1]
        pos = bisect.bisect_left(rows, row)
        on_row = pos < n and rows[pos] == row
        if not on_row:
            # current row is filtered out: the next shown row is at ``pos``
            delta = delta - 1 if delta > 0 else delta
        target = pos + delta
        target = target % n if wrap else max(0, min(n - 1, target))
        return rows[target]

    def _on_filter_key(self, event) -> bool:
        """List navigation from inside the filter box: Up/Down/PgUp/PgDn move
        the list cursor (never the player), Enter plays the highlighted
        channel, Esc clears the filter (or hands focus to the list)."""
        key = event.key()
        if key in (
            Qt.Key.Key_Down, Qt.Key.Key_Up, Qt.Key.Key_PageDown, Qt.Key.Key_PageUp,
            Qt.Key.Key_Return, Qt.Key.Key_Enter,
        ) and self._filter_timer.isActive():
            # Act on what the user has typed so far; plain text keys leave
            # the debounce alone.
            self._apply_channel_filter()
        if key in (Qt.Key.Key_Down, Qt.Key.Key_Up, Qt.Key.Key_PageDown, Qt.Key.Key_PageUp):
            page = max(1, self.list_chan.viewport().height() // _ROW_PITCH - 1)
            delta = {
                Qt.Key.Key_Down: 1, Qt.Key.Key_Up: -1,
                Qt.Key.Key_PageDown: page, Qt.Key.Key_PageUp: -page,
            }[key]
            current = self.list_chan.currentRow()
            item = self.list_chan.item(current) if current >= 0 else None
            if item is None or item.isHidden():
                current = -1
            target = self._step_row(current, delta, wrap=False)
            if target is not None:
                self.list_chan.setCurrentRow(target)
                self.list_chan.scrollToItem(self.list_chan.item(target))
            return True
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            current = self.list_chan.currentRow()
            item = self.list_chan.item(current) if current >= 0 else None
            if item is None or item.isHidden():
                target = self._step_row(None, 1, wrap=False)
                item = self.list_chan.item(target) if target is not None else None
            if item is not None:
                self.list_chan.setCurrentItem(item)
                self._on_channel_clicked(item)
            return True
        if key == Qt.Key.Key_Escape:
            if self.ed_filter.text():
                self.ed_filter.clear()
                self._apply_channel_filter()
            else:
                self.list_chan.setFocus()
            return True
        return False

    def _zap(self, delta: int) -> None:
        """Previous/next channel among the rows the filter shows, based on the
        channel actually playing (the list cursor can drift after filtering or
        a programmatic load). Wraps around."""
        if not self._channels:
            return
        playing = self._playing_live_id()
        row = self._row_for_stream_id(playing) if playing is not None else None
        if row is None:
            row = self.list_chan.currentRow()
        target = self._step_row(row, delta, wrap=True)
        if target is None or not (0 <= target < len(self._channels)):
            return
        self.list_chan.setCurrentRow(target)
        self.list_chan.scrollToItem(self.list_chan.item(target))
        self._play_stream(self._channels[target])

    # ------------------------------------------------------------------ #
    # Row logos (lazy: only rows near the viewport, bounded LRU)
    # ------------------------------------------------------------------ #
    def _row_logo(self, row: int) -> QPixmap | None:
        """Downscaled logo for ``row`` if it's cached (delegate paint hook)."""
        stream = self._stream_at_row(row)
        return self._cached_row_logo(stream.icon) if stream is not None else None

    def _cached_row_logo(self, url: str | None) -> QPixmap | None:
        """The downscaled small logo for ``url`` if it's cached (Live rows,
        Search rows and the Guide's channel column share this LRU)."""
        if not url:
            return None
        pix = self._icon_cache.get(url)
        if pix is not None:
            self._icon_cache.move_to_end(url)
        return pix

    def _load_row_logo(self, url: str) -> None:
        """Fetch one row logo on the image pool (decoded + downscaled off the
        GUI thread). Failed URLs aren't retried this session; a marker older
        than _FETCH_STALE_S is presumed lost and may be retried."""
        if not url or url in self._icon_failed or url in self._icon_cache:
            return
        now = time.monotonic()
        started = self._icon_fetching.get(url)
        if started is not None and now - started < _FETCH_STALE_S:
            return
        self._icon_fetching[url] = now
        epoch = self._epg_epoch  # bumps on profile switch
        run_async(
            _fetch_image,
            url,
            self._icon_session,
            _ROW_LOGO * 2,  # enough source pixels for a crisp tile at 200%
            on_result=lambda img, u=url: self._on_row_logo(u, epoch, img),
            on_error=lambda _e, u=url: self._on_row_logo(u, epoch, None),
            pool="image",
        )

    def _on_row_logo(self, url: str, epoch: int, img) -> None:
        self._icon_fetching.pop(url, None)
        if epoch != self._epg_epoch:
            return
        if img is None or img.isNull():
            self._icon_failed.add(url)
            return
        self._icon_cache[url] = QPixmap.fromImage(img)
        self._icon_cache.move_to_end(url)
        while len(self._icon_cache) > _ICON_CACHE_MAX:
            self._icon_cache.popitem(last=False)
        self.list_chan.viewport().update()
        self._home.row_logo_arrived(url)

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
        if changed:
            self._queue_config_save()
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
        info = self._user_info or {}
        user = info.get("user_info") if isinstance(info.get("user_info"), dict) else info

        def val(key: str) -> str:
            v = user.get(key)
            return "—" if v in (None, "") else str(v)

        trial = user.get("is_trial")
        rows = [
            ("Expires", self._format_expiry(user.get("exp_date")) if user else "—"),
            ("Connections", f"{val('active_cons')} / {val('max_connections')} in use"),
            ("Trial", "Yes" if str(trial) in ("1", "true", "True") else ("No" if trial is not None else "—")),
            ("Server", getattr(self._client, "display_host", lambda: "—")() or "—"),
        ]
        dialogs.AccountDialog(self, self._profile_name() or "—",
                              str(user.get("status")) if user.get("status") else None, rows).exec()

    def _show_hotkeys(self) -> None:
        dialogs.HotkeysDialog(self).exec()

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
        self._sync_live_chrome()
        self.video_container.set_fullscreen(on)
        self._set_chrome_compact(on)
        self._layout_edge_grips()
        if on:
            self._pre_fs_os_max = self._os_maximized()
            self.showFullScreen()
            self.video_container.setFocus()
        elif self._pre_fs_os_max:
            # Back to the OS maximize (Win+Up / snap) it came from; showNormal
            # would leave the chrome flagged maximized on a normal window.
            self._pre_fs_os_max = False
            self.showMaximized()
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
            self._sync_live_chrome()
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
            # The app-window floor would clamp PiP to 900x580.
            self.setMinimumSize(*_PIP_MIN_WINDOW)
            self.show()  # re-show is required after changing window flags
            self.setGeometry(rect)  # applied after show() so it actually sticks
            self.video_container.setFocus()
        else:
            self.video_container.set_pip(False)
            self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, False)
            self._titlebar.setVisible(True)
            self._net_banner.setVisible(self._net_error_active)
            self._home.set_chrome_visible(True)
            self._sync_live_chrome()
            self.setMinimumSize(*_MIN_WINDOW)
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
        """Media hotkeys. Only keys no focused widget consumed reach here, but
        text fields ignore Up/Down (they used to zap channels while the user
        typed a search), so text-entry focus opts out of everything except
        Esc; and media keys only act while the player is actually on screen."""
        key = event.key()
        if key == Qt.Key.Key_Escape:
            if self._is_fullscreen:
                self._set_fullscreen(False)
            elif self._is_pip:
                self._set_pip(False)
            elif self._live_split.isVisible() and not self._vod_mode:
                self._show_categories()  # split view -> back to the categories
            else:
                super().keyPressEvent(event)
                return
            event.accept()
            return
        focus = QApplication.focusWidget()
        typing = isinstance(focus, (QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSpinBox))
        if typing or not self.video_container.isVisible() or event.modifiers() & (
            Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier
        ):
            super().keyPressEvent(event)
            return
        live = self.controller.is_live
        osd = self.video_container.osd
        if key == Qt.Key.Key_Space:
            self.controller.toggle_pause()
            osd.sync_from_controller()
        elif key == Qt.Key.Key_F:
            self._toggle_fullscreen()
        elif key == Qt.Key.Key_P:
            self._toggle_pip()
        elif key == Qt.Key.Key_M:
            self.controller.toggle_mute()
            osd.sync_from_controller()
            self._queue_config_save()
        elif key in (Qt.Key.Key_Up, Qt.Key.Key_Down) and live and not self._vod_mode:
            self._zap(-1 if key == Qt.Key.Key_Up else 1)
        elif key in (Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_Plus, Qt.Key.Key_Equal,
                     Qt.Key.Key_Minus):
            # Volume: +/- anywhere, Up/Down while a movie/episode plays (they
            # zap on live TV — never retune away from VOD).
            step = 5 if key in (Qt.Key.Key_Up, Qt.Key.Key_Plus, Qt.Key.Key_Equal) else -5
            self.controller.set_volume(self.controller.volume + step)
            osd.sync_from_controller()
            self._queue_config_save()
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_Right) and not live:
            # VOD only — live TS streams aren't seekable.
            self.controller.seek(-10 if key == Qt.Key.Key_Left else 10)
        else:
            super().keyPressEvent(event)
            return
        event.accept()

    # ------------------------------------------------------------------ #
    # Errors / shutdown
    # ------------------------------------------------------------------ #
    def _on_net_error(self, exc: Exception) -> None:
        # error_summary names the kind of failure ("Connection limit
        # reached" is not "the server is down") and never carries
        # credentials; a non-Xtream exception's text is only logged.
        msg = self._error_text(exc)
        self._set_status(msg)
        log.error("Network error: %s", msg)
        self._show_net_banner(msg if len(msg) <= 180 else msg[:177] + "…")

    # ------------------------------------------------------------------ #
    # Gear menu (reload / HLS / audio + subtitle tracks)
    # ------------------------------------------------------------------ #
    def _sync_gear_menu(self) -> None:
        cur = self.controller.current_stream
        live = cur is not None and getattr(cur, "kind", "live") == "live"
        if cur is None:
            self._gear_header.set("Nothing playing", "Pick a channel to start", None)
        else:
            name = getattr(cur, "name", "") or ""
            num = getattr(cur, "num", None)
            kind = getattr(cur, "kind", "live")
            sub = {"live": "Live channel", "vod": "Movie", "episode": "Episode"}.get(kind, "Now playing")
            if live and num:
                sub = f"Live · CH {num}"
            self._gear_header.set(name, sub, str(num) if live and num else initials(name or "?", 2))
        self.act_reload.setText("Reload channel" if live or cur is None else "Reload video")
        self.act_reload.setEnabled(cur is not None)
        self.act_hls.setVisible(live or cur is None)
        self.act_gear_fav.setVisible(live)
        if live:
            fav = cur.id in self._fav_ids
            self.act_gear_fav.setText("Remove from Favorites" if fav else "Add to Favorites")
            self.act_gear_fav.setIcon(
                nav_icon("star_fill", theme.RATING, 18) if fav else nav_icon("star", theme.TEXT_DIM, 18)
            )
        self._fill_track_menu(self._audio_menu, self.controller.audio_tracks(), None)
        self._fill_track_menu(self._sub_menu, self.controller.subtitle_tracks(), "Off")
        self._gear_track_sep.setVisible(
            self._audio_menu.menuAction().isVisible() or self._sub_menu.menuAction().isVisible()
        )

    def _gear_toggle_favorite(self) -> None:
        cur = self.controller.current_stream
        if cur is not None and getattr(cur, "kind", "live") == "live":
            self._toggle_favorite(cur)

    def _fill_track_menu(self, menu: QMenu, tracks: list[dict], off_label: str | None) -> None:
        """Checkable track list (+ an "Off" entry for subtitles). The menu is
        hidden when the file has nothing to choose between."""
        menu.clear()
        choosable = len(tracks) > (0 if off_label else 1)
        menu.menuAction().setVisible(choosable)
        if not choosable:
            return
        is_audio = off_label is None
        if off_label:
            off = menu.addAction(off_label)
            off.setCheckable(True)
            off.setChecked(not any(t.get("selected") for t in tracks))
            off.triggered.connect(lambda _=False: self.controller.set_subtitle_track(None))
            menu.addSeparator()
        for t in tracks:
            label = t.get("title") or f"Track {t.get('id')}"
            if t.get("default"):
                label += "  (default)"
            act = menu.addAction(label)
            act.setCheckable(True)
            act.setChecked(bool(t.get("selected")))
            tid = t.get("id")
            if is_audio:
                act.triggered.connect(lambda _=False, i=tid: self.controller.set_audio_track(i))
            else:
                act.triggered.connect(lambda _=False, i=tid: self.controller.set_subtitle_track(i))

    # ------------------------------------------------------------------ #
    # Startup follow-ups
    # ------------------------------------------------------------------ #
    def _after_show(self) -> None:
        """Once the window is up: initial keyboard focus, data-file warnings,
        and the account details if startup skipped the sign-in wait."""
        if self.video_container.isVisible():
            self.video_container.setFocus()
        else:
            self.setFocus()  # not a sidebar button: Space would toggle it
        # Keep the logo/poster disk cache bounded (once, well after startup).
        image_cache.schedule_trim()
        notices = take_corrupt_notices()
        if notices:
            dialogs.message(self, "Some saved data couldn't be read",
                            corrupt_notice_text(notices), "warning")
        if not self._user_info:
            client, gen = self._client, self._profile_gen

            def _ok(info) -> None:
                if gen == self._profile_gen and isinstance(info, dict):
                    self._user_info = info
                    self._refresh_home()

            run_async(client.authenticate, on_result=_ok, on_error=lambda _e: None)

    def closeEvent(self, event) -> None:  # noqa: N802
        running = [d for d in download.active_dialogs() if self._dialog_active(d)]
        if running and not self._closing:
            n = len(running)
            if not dialogs.confirm(
                self,
                "Downloads in progress",
                f"{n} download{'s are' if n != 1 else ' is'} still running.\n\n"
                "Quit anyway? Downloading the same title again later picks up "
                "where it stopped.",
                ok="Quit", cancel="Keep downloading", danger=True,
            ):
                event.ignore()
                return
        if self._closing:
            super().closeEvent(event)
            return
        self._closing = True
        # Persist: resume point of a playing movie, live history, last
        # channel + prefs (the debounced writers are flushed, not raced).
        self._end_vod_session()
        self._flush_recent()
        current_item = self.list_cat.currentItem()
        if current_item is not None and current_item.data(_ROLE_ID) not in (None, *_PSEUDO_CATS):
            self._config.state.last_category_id = current_item.data(_ROLE_ID)
        current = self.controller.current_stream
        # Live channels only: a movie/episode id would be restored as a live
        # stream id at next launch and tune a random (or dead) channel.
        if current is not None and getattr(current, "kind", "live") == "live":
            self._config.state.last_stream_id = current.id
        self._flush_config()
        for timer in (self._epg_tick, self._visible_timer, self._filter_timer,
                      self._progress_timer, self._notice_timer):
            timer.stop()

        # Queued (not started) background jobs would keep the process alive
        # after the window is gone — and with it the single-instance lock.
        clear_image_queue()
        QThreadPool.globalInstance().clear()
        # Tear down playback cleanly (render context before mpv).
        try:
            self.controller.stop()
        except Exception:  # pragma: no cover
            log.debug("Stopping playback failed.", exc_info=True)
        # Stop downloads (keeping their .part for a resume) before their
        # QThreads would be destroyed with this window.
        try:
            download.shutdown_all()
        except Exception:  # pragma: no cover
            log.exception("Stopping downloads failed.")
        try:
            self.video_widget.shutdown()
        except Exception:  # pragma: no cover
            log.debug("Video shutdown failed.", exc_info=True)
        for closer in (getattr(self._client, "close", None), self._icon_session.close):
            try:
                if closer is not None:
                    closer()
            except Exception:  # pragma: no cover
                log.debug("Closing an HTTP session failed.", exc_info=True)
        super().closeEvent(event)

    @staticmethod
    def _dialog_active(dialog) -> bool:
        try:
            return bool(dialog.is_active())
        except RuntimeError:  # its C++ side is already gone
            return False
