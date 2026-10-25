"""Live TV browsing: the full-page category grid and the watch column.

Live TV is two screens (MainWindow stacks them):

* ``CategoryGrid`` — every provider category as a tile, full page, in the
  provider's own order and under the provider's own names ("UK | SPORTS"
  stays "UK | SPORTS"), with Favorites / Recently watched / All channels
  pinned above and one search box (filters the tiles; Enter with no tile
  left searches the channels instead).
* the split view — the category's channels on the left half (MainWindow's
  channel pane) and ``WatchColumn`` on the right half: the live video on top
  at 16:9 and ``WatchInfo`` under it (channel, what's on now with its
  progress and description, what's on next).

Neither widget owns channel data: the grid emits ``category_chosen(id)`` and
the host drives its headless category model; ``WatchInfo`` is fed the
playing channel and its short-EPG listings.
"""

from __future__ import annotations

import base64
import time
from datetime import datetime

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListView,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QStyle,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

from . import motion, theme
from .icons import category_kind, logo_tile, nav_icon, osd_icon, placeholder_pixmap
from .textfmt import clean_name, hue_for

# Sentinel ids shared with MainWindow's headless category model.
FAV_ID = "__favorites__"
RECENT_ID = "__recent__"
ALL_ID = None

TILE_COLS = 3  # category tiles per row (fewer only when they'd get narrower than TILE_MIN_W)
TILE_MIN_W = 300
TILE_H = 108
TILE_GAP = 16
MARQUEE_SPEED = 36.0  # px/s a name too long for its tile scrolls right-to-left
MARQUEE_PAUSE = 1.6  # s it rests at the start of each pass
MARQUEE_GAP = 56  # px between the name and its repeat
_ROLE_CAT = Qt.ItemDataRole.UserRole + 1
_ACTION = "__search_channels__"  # the "Search channels for …" tile


def provider_name(name: str) -> str:
    """A category name exactly as the provider wrote it (whitespace tidied)."""
    shown = " ".join((name or "").split())
    return shown or clean_name(name or "") or "Untitled"


def _alpha(token: str, a: int) -> QColor:
    c = QColor(theme.qcolor(token))
    c.setAlpha(a)
    return c


def _font(px: float, weight=QFont.Weight.Normal, spacing: float = 0.0) -> QFont:
    f = QFont(theme.UI_FONT)
    f.setPixelSize(max(1, round(px)))
    f.setWeight(weight)
    if spacing:
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, spacing)
    return f


def _paint_eq(p: QPainter, rect: QRectF) -> None:
    """Three small equalizer bars — "the playing channel is in here"."""
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(theme.qcolor(theme.ACCENT_HI))
    bw, gap = 2.5, 1.75
    for i, frac in enumerate((0.55, 1.0, 0.75)):
        h = rect.height() * frac
        p.drawRoundedRect(QRectF(rect.left() + i * (bw + gap), rect.bottom() - h, bw, h), 1.2, 1.2)


_TEXT_FLAGS = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignAbsolute | Qt.AlignmentFlag.AlignVCenter)


def _text(p: QPainter, rect: QRectF, text: str, font: QFont, color: QColor | str,
          flags: int = _TEXT_FLAGS, elide: bool = True) -> float:
    p.setFont(font)
    p.setPen(color if isinstance(color, QColor) else theme.qcolor(color))
    fm = QFontMetrics(font)
    shown = fm.elidedText(text, Qt.TextElideMode.ElideRight, max(0, int(rect.width()))) if elide else text
    p.drawText(rect, flags, shown)
    return fm.horizontalAdvance(shown)


def _tint(name: str) -> QColor:
    """Icon tint for a category tile: a stable hue per country/code prefix,
    so a provider's "UK | …" tiles share a colour."""
    prefix = name.split("|")[0].strip() if "|" in name.strip("| ") else name
    return QColor.fromHsl(hue_for(prefix or name), 120, 160)


# --------------------------------------------------------------------------- #
# Category grid
# --------------------------------------------------------------------------- #
class _TileDelegate(QStyledItemDelegate):
    """Paints one category tile: tinted icon, provider name, channel count."""

    def __init__(self, grid: CategoryGrid) -> None:
        super().__init__(grid)
        self._grid = grid
        self._icons: dict[tuple[str, str, int], QPixmap] = {}

    def _icon(self, kind: str, color: str, size: int) -> QPixmap:
        key = (kind, color, size)
        pm = self._icons.get(key)
        if pm is None:
            pm = nav_icon(kind, color, size).pixmap(size, size)
            self._icons[key] = pm
        return pm

    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        return self._grid.cell_size()

    def paint(self, p: QPainter, option, index) -> None:
        cat_id = index.data(_ROLE_CAT)
        name = index.data(Qt.ItemDataRole.DisplayRole) or ""
        r = QRectF(option.rect).adjusted(TILE_GAP / 2, TILE_GAP / 2, -TILE_GAP / 2, -TILE_GAP / 2)
        hov = bool(option.state & QStyle.StateFlag.State_MouseOver)
        focus = bool(option.state & QStyle.StateFlag.State_HasFocus) and self._grid.list_has_focus()
        action = cat_id == _ACTION
        playing = not action and cat_id == self._grid.playing_category()
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        path = QPainterPath()
        path.addRoundedRect(r, 14, 14)
        p.fillPath(path, theme.qcolor(theme.RAISED if hov else theme.CARD))
        if playing:
            p.fillPath(path, theme.qcolor(theme.ACCENT_FILL))
        if playing or focus:
            pen = QPen(theme.qcolor(theme.ACCENT if focus else theme.ACCENT_LINE), 1.5)
        else:
            pen = QPen(_alpha(theme.WHITE, 34 if hov else 16), 1)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), 13.5, 13.5)
        ib = QRectF(r.left() + 18, r.center().y() - 28, 56, 56)
        if action:
            col = QColor(theme.qcolor(theme.ACCENT_HI))
            kind = "search"
        else:
            col = _tint(name)
            kind = category_kind(name)
        wash = QColor(col)
        wash.setAlpha(36)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(wash)
        p.drawRoundedRect(ib, 16, 16)
        p.drawPixmap(QPointF(ib.center().x() - 13, ib.center().y() - 13), self._icon(kind, col.name(), 26))
        tx = ib.right() + 18
        right = r.right() - 18
        if playing:
            _paint_eq(p, QRectF(right - 12, r.center().y() - 6, 12, 12))
        elif hov:
            p.drawPixmap(QPointF(right - 18, r.center().y() - 9), self._icon("chevron", theme.TEXT_SOFT, 18))
        name_rect = QRectF(tx, r.center().y() - 26, right - 28 - tx, 28)
        meta_y = r.center().y() + 5
        self._name(p, name_rect, name, index.row(), theme.ACCENT_HI if action else theme.TEXT_HI)
        if action:
            _text(p, QRectF(tx, meta_y, name_rect.width(), 20), "Search every channel", _font(13), theme.TEXT_DIM)
        else:
            count = self._grid.count_for(cat_id)
            meta = "" if count is None else f"{count:,} channel{'' if count == 1 else 's'}"
            w = _text(p, QRectF(tx, meta_y, name_rect.width(), 20), meta, theme.mono(12), theme.TEXT_DIM)
            if playing:
                _text(p, QRectF(tx + w + (12 if w else 0), meta_y, 100, 20), "playing",
                      _font(13, QFont.Weight.Medium), theme.ACCENT_HI)
        p.restore()

    def _name(self, p: QPainter, rect: QRectF, name: str, row: int, color: str) -> None:
        """The category name; one too long for the tile scrolls right-to-left
        (a seamless loop with a short rest), never elides."""
        font = _font(18, QFont.Weight.DemiBold)
        width = QFontMetrics(font).horizontalAdvance(name)
        if width <= rect.width():
            _text(p, rect, name, font, color, elide=False)
            return
        self._grid.note_marquee(row)
        x = rect.left() - self._grid.marquee_offset(width)
        p.save()
        p.setClipRect(rect.adjusted(0, -4, 0, 4))
        p.setFont(font)
        p.setPen(theme.qcolor(color))
        for dx in (0, width + MARQUEE_GAP):
            p.drawText(QRectF(x + dx, rect.top(), width + 4, rect.height()), _TEXT_FLAGS, name)
        p.restore()

    def helpEvent(self, event, view, option, index) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.ToolTip:
            from PySide6.QtWidgets import QToolTip

            name = index.data(Qt.ItemDataRole.DisplayRole) or ""
            QToolTip.showText(event.globalPos(), name, view)
            return True
        return super().helpEvent(event, view, option, index)


class _TileList(QListWidget):
    """The grid itself: an icon-mode list whose cell width tracks the width
    (TILE_COLS columns, fewer when a tile would be under TILE_MIN_W)."""

    def __init__(self, grid: CategoryGrid) -> None:
        super().__init__(grid)
        self._grid = grid
        self.setObjectName("CategoryTiles")
        self.setViewMode(QListView.ViewMode.IconMode)
        self.setFlow(QListView.Flow.LeftToRight)
        self.setWrapping(True)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setMovement(QListView.Movement.Static)
        self.setUniformItemSizes(True)
        self.setSpacing(0)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.verticalScrollBar().setSingleStep(TILE_H // 2)
        self.setMouseTracking(True)
        self.viewport().setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
        motion.install_smooth_scroll(self)

    def resizeEvent(self, event) -> None:  # noqa: N802
        # Qt wraps icon-mode rows inside the viewport minus the *style's*
        # scrollbar extent (wider than the themed 9 px bar), so size the
        # cells to that, not to viewport().width().
        bar = self.style().pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent, None, self.verticalScrollBar())
        self._grid.relayout(self.maximumViewportSize().width() - bar)
        super().resizeEvent(event)


class _PinTile(QAbstractButton):
    """One of the pinned shortcuts above the grid (Favorites, …)."""

    def __init__(self, icon: str, title: str, tint: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._icon, self._title, self._tint = icon, title, tint
        self._meta = ""
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(84)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def set_meta(self, text: str) -> None:
        if text != self._meta:
            self._meta = text
            self.update()

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(240, 84)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        hov = self.underMouse()
        path = QPainterPath()
        path.addRoundedRect(r, 16, 16)
        p.fillPath(path, theme.qcolor(theme.RAISED if hov else theme.CARD))
        g = QLinearGradient(r.topLeft(), r.bottomRight())
        g.setColorAt(0, _alpha(self._tint, 52 if hov else 40))
        g.setColorAt(1, _alpha(self._tint, 0))
        p.fillPath(path, g)
        focus = self.hasFocus() and self.property("focusVisible") is not False
        p.setPen(QPen(theme.qcolor(theme.ACCENT) if focus else _alpha(self._tint, 90 if hov else 60),
                      1.5 if focus else 1))
        p.drawPath(path)
        ib = QRectF(r.left() + 18, r.center().y() - 23, 46, 46)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_alpha(self._tint, 40))
        p.drawRoundedRect(ib, 14, 14)
        p.drawPixmap(QPointF(ib.center().x() - 11, ib.center().y() - 11),
                     nav_icon(self._icon, self._tint, 22).pixmap(22, 22))
        tx = ib.right() + 16
        tw = r.right() - 44 - tx
        _text(p, QRectF(tx, r.top() + 19, tw, 24), self._title, _font(16.5, QFont.Weight.Bold), theme.TEXT_HI)
        _text(p, QRectF(tx, r.top() + 45, tw, 18), self._meta, theme.mono(11.5), theme.TEXT_DIM)
        p.drawPixmap(QPointF(r.right() - 32, r.center().y() - 8),
                     nav_icon("chevron", theme.TEXT_SOFT if hov else theme.TEXT_FAINT, 16).pixmap(16, 16))
        p.end()


class _SearchKeys(QObject):
    """Down moves into the grid, Enter opens the first tile, Esc clears."""

    def __init__(self, grid: CategoryGrid) -> None:
        super().__init__(grid)
        self._grid = grid

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if event.type() != QEvent.Type.KeyPress:
            return False
        key = event.key()
        if key == Qt.Key.Key_Down:
            self._grid.focus_tiles()
            return True
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._grid.activate_first()
            return True
        if key == Qt.Key.Key_Escape and obj.text():
            obj.clear()
            return True
        return False


class CategoryGrid(QWidget):
    """The Live TV landing page. Feed it ``set_categories``; it emits
    ``category_chosen(id)`` (``FAV_ID`` / ``RECENT_ID`` / ``ALL_ID`` = None /
    a provider category id) and ``channel_search_requested(text)``."""

    category_chosen = Signal(object)
    channel_search_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("LiveCategories")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._cats: list[tuple[object, str]] = []  # (id, provider name), provider order
        self._names: dict = {}
        self._counts: dict = {}
        self._total: int | None = None
        self._playing: object = "__none__"
        self._query = ""
        self._cell = QSize(TILE_MIN_W + TILE_GAP, TILE_H + TILE_GAP)
        self._marquee_rows: set[int] = set()
        self._marquee_t0 = time.monotonic()
        self._marquee = QTimer(self)
        self._marquee.setTimerType(Qt.TimerType.PreciseTimer)
        self._marquee.setInterval(16)
        self._marquee.timeout.connect(self._marquee_tick)

        col = QVBoxLayout(self)
        col.setContentsMargins(34, 26, 34, 0)
        col.setSpacing(0)

        head = QHBoxLayout()
        head.setContentsMargins(6, 0, 6, 0)
        head.setSpacing(16)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        title = QLabel("Live TV")
        title.setObjectName("LiveCatTitle")
        self._meta = QLabel("")
        self._meta.setObjectName("LiveCatMeta")
        titles.addWidget(title)
        titles.addWidget(self._meta)
        head.addLayout(titles, 1)
        self._search = QLineEdit()
        self._search.setObjectName("LiveCatSearch")
        self._search.setPlaceholderText("Search categories or channels")
        self._search.setClearButtonEnabled(True)
        self._search.addAction(nav_icon("search", theme.TEXT_FAINT, 16), QLineEdit.ActionPosition.LeadingPosition)
        self._search.setMaximumWidth(380)
        self._search.setMinimumWidth(220)
        self._search.textChanged.connect(self._on_query)
        self._keys = _SearchKeys(self)
        self._search.installEventFilter(self._keys)
        head.addWidget(self._search, 1, Qt.AlignmentFlag.AlignVCenter)
        col.addLayout(head)
        col.addSpacing(22)

        pins = QHBoxLayout()
        pins.setContentsMargins(6, 0, 6, 0)
        pins.setSpacing(TILE_GAP)
        self._pin_fav = _PinTile("star_fill", "Favorites", theme.RATING)
        self._pin_recent = _PinTile("clock", "Recently watched", theme.ACCENT_HI)
        self._pin_all = _PinTile("live", "All channels", theme.OK)
        for pin, cat_id in ((self._pin_fav, FAV_ID), (self._pin_recent, RECENT_ID), (self._pin_all, ALL_ID)):
            pin.clicked.connect(lambda _=False, c=cat_id: self.category_chosen.emit(c))
            pins.addWidget(pin, 1)
        col.addLayout(pins)
        col.addSpacing(24)

        sec = QHBoxLayout()
        sec.setContentsMargins(8, 0, 8, 0)
        self._section = QLabel("ALL CATEGORIES")
        self._section.setObjectName("LiveCatSection")
        hint = QLabel("In your provider's order")
        hint.setObjectName("LiveCatHint")
        sec.addWidget(self._section)
        sec.addStretch(1)
        sec.addWidget(hint)
        col.addLayout(sec)
        col.addSpacing(6)

        self._list = _TileList(self)
        self._list.setItemDelegate(_TileDelegate(self))
        self._list.itemClicked.connect(self._on_item)
        self._list.itemActivated.connect(self._on_item)
        col.addWidget(self._list, 1)

        self._empty = QLabel("")
        self._empty.setObjectName("LiveCatEmpty")
        self._empty.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        self._empty.hide()
        col.addWidget(self._empty, 1)
        self._update_meta()

    # -- data ------------------------------------------------------------- #
    def set_categories(self, categories) -> None:
        self._cats = [(c.id, provider_name(c.name)) for c in categories]
        self._names = dict(self._cats)
        self._rebuild()

    def set_counts(self, counts: dict, total: int | None = None) -> None:
        self._counts = dict(counts)
        self._total = total
        self._pin_all.set_meta(self._channels_text(total))
        self._update_meta()
        self._list.viewport().update()

    def set_pin_counts(self, favorites: int, recent: int) -> None:
        self._pin_fav.set_meta(self._channels_text(favorites))
        self._pin_recent.set_meta(self._channels_text(recent))

    def set_playing_category(self, cat_id) -> None:
        if cat_id != self._playing:
            self._playing = cat_id
            self._list.viewport().update()

    def display_name(self, cat_id) -> str:
        """The provider's name for ``cat_id`` ('' for the pseudo categories)."""
        return self._names.get(cat_id, "")

    def count_for(self, cat_id) -> int | None:
        return self._counts.get(cat_id)

    def playing_category(self):
        return self._playing

    def focus_search(self) -> None:
        self._search.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self._search.selectAll()

    def scroll_to_category(self, cat_id) -> None:
        """Bring ``cat_id``'s tile into view (and make it the keyboard cursor)."""
        for row in range(self._list.count()):
            item = self._list.item(row)
            if item.data(_ROLE_CAT) == cat_id and not item.isHidden():
                self._list.setCurrentItem(item)
                self._list.scrollToItem(item, QAbstractItemView.ScrollHint.EnsureVisible)
                return

    @staticmethod
    def _channels_text(n: int | None) -> str:
        if n is None:
            return ""
        return f"{n:,} channel{'' if n == 1 else 's'}"

    def _update_meta(self) -> None:
        parts = [f"{len(self._cats):,} categor{'y' if len(self._cats) == 1 else 'ies'}"]
        if self._total:
            parts.append(self._channels_text(self._total))
        self._meta.setText("  ·  ".join(parts))

    def _rebuild(self) -> None:
        self._list.setUpdatesEnabled(False)
        self._list.clear()
        for cat_id, name in self._cats:
            item = QListWidgetItem(name)
            item.setData(_ROLE_CAT, cat_id)
            item.setSizeHint(self._cell)
            self._list.addItem(item)
        action = QListWidgetItem("")
        action.setData(_ROLE_CAT, _ACTION)
        action.setSizeHint(self._cell)
        self._list.addItem(action)
        self._list.setUpdatesEnabled(True)
        self._update_meta()
        self._apply_query()

    # -- search ----------------------------------------------------------- #
    def _on_query(self, text: str) -> None:
        self._query = text.strip()
        self._apply_query()

    def _apply_query(self) -> None:
        q = self._query.casefold()
        shown = 0
        self._list.setUpdatesEnabled(False)
        for row in range(self._list.count()):
            item = self._list.item(row)
            cat_id = item.data(_ROLE_CAT)
            if cat_id == _ACTION:
                item.setText(f"Search channels for “{self._query}”")
                item.setHidden(not q)
                continue
            hide = bool(q) and q not in item.text().casefold()
            item.setHidden(hide)
            shown += not hide
        self._list.setUpdatesEnabled(True)
        n = len(self._cats)
        self._section.setText(f"MATCHING CATEGORIES  ·  {shown}" if q else f"ALL CATEGORIES  ·  {n}")
        self._empty.setVisible(not q and not n)
        self._empty.setText("Loading categories…")

    def activate_first(self) -> None:
        """Enter in the search box: open the highlighted / first shown tile
        (the "Search channels" tile when no category matches)."""
        cur = self._list.currentItem()
        if cur is None or cur.isHidden():
            cur = next((self._list.item(r) for r in range(self._list.count())
                        if not self._list.item(r).isHidden()), None)
        if cur is not None:
            self._on_item(cur)

    def focus_tiles(self) -> None:
        if self._list.currentItem() is None or self._list.currentItem().isHidden():
            for r in range(self._list.count()):
                if not self._list.item(r).isHidden():
                    self._list.setCurrentRow(r)
                    break
        self._list.setFocus(Qt.FocusReason.TabFocusReason)

    def list_has_focus(self) -> bool:
        return self._list.hasFocus()

    def _on_item(self, item: QListWidgetItem) -> None:
        cat_id = item.data(_ROLE_CAT)
        if cat_id == _ACTION:
            if self._query:
                self.channel_search_requested.emit(self._query)
            return
        self.category_chosen.emit(cat_id)

    # -- layout ----------------------------------------------------------- #
    def cell_size(self) -> QSize:
        return self._cell

    def relayout(self, width: int) -> None:
        """Columns: as many TILE_MIN_W tiles as fit; the cells share the rest."""
        width = max(1, width - 1)
        cols = max(1, min(TILE_COLS, (width + TILE_GAP) // (TILE_MIN_W + TILE_GAP)))
        cell = QSize(width // cols, TILE_H + TILE_GAP)
        if cell != self._cell:
            self._cell = cell
            self._marquee_rows.clear()  # which names overflow changes with the width
            self._list.setGridSize(cell)
            for row in range(self._list.count()):
                self._list.item(row).setSizeHint(cell)

    # -- scrolling names -------------------------------------------------- #
    def note_marquee(self, row: int) -> None:
        """Paint hook: ``row``'s name overflows — keep it moving."""
        self._marquee_rows.add(row)
        if not self._marquee.isActive():
            self._marquee.start()

    def marquee_offset(self, text_width: float) -> float:
        loop = text_width + MARQUEE_GAP
        t = (time.monotonic() - self._marquee_t0) % (MARQUEE_PAUSE + loop / MARQUEE_SPEED)
        return 0.0 if t < MARQUEE_PAUSE else (t - MARQUEE_PAUSE) * MARQUEE_SPEED

    def _marquee_tick(self) -> None:
        """Repaint just the overflowing tiles that are on screen; idle (timer
        stopped) when none are, or while the page is hidden."""
        lst = self._list
        if not lst.isVisible():
            self._marquee.stop()
            return
        view = lst.viewport().rect()
        live = set()
        for row in self._marquee_rows:
            item = lst.item(row)
            if item is None or item.isHidden():
                continue
            rect = lst.visualItemRect(item)
            if rect.intersects(view):
                live.add(row)
                lst.viewport().update(rect)
        self._marquee_rows = live
        if not live:
            self._marquee.stop()


# --------------------------------------------------------------------------- #
# Watch column: video on top, what's on under it
# --------------------------------------------------------------------------- #
def decode_listings(listings) -> list[tuple[int, int, str, str]]:
    """Short-EPG listings as sorted (start, stop, title, description)."""
    rows: list[tuple[int, int, str, str]] = []
    if not isinstance(listings, list):
        return rows

    def _b64(raw) -> str:
        if not raw:
            return ""
        try:
            return base64.b64decode(raw).decode("utf-8", "replace").strip()
        except (ValueError, TypeError):
            return str(raw).strip()

    for item in listings:
        if not isinstance(item, dict):
            continue
        try:
            start = int(item.get("start_timestamp"))
            stop = int(item.get("stop_timestamp"))
        except (TypeError, ValueError):
            continue
        rows.append((start, stop, clean_name(_b64(item.get("title"))), " ".join(_b64(item.get("description")).split())))
    rows.sort()
    return rows


def _hhmm(ts: float) -> str:
    try:
        return datetime.fromtimestamp(ts).strftime("%H:%M")
    except (ValueError, OSError, OverflowError):
        return ""


class _Progress(QWidget):
    """A thin rounded progress bar (fraction 0..1)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._frac = 0.0
        self.setFixedHeight(4)

    def set_fraction(self, frac: float) -> None:
        frac = max(0.0, min(1.0, frac))
        if abs(frac - self._frac) > 1e-4:
            self._frac = frac
            self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        r = QRectF(self.rect())
        p.setBrush(_alpha(theme.WHITE, 26))
        p.drawRoundedRect(r, 2, 2)
        if self._frac > 0:
            p.setBrush(theme.qcolor(theme.ACCENT))
            p.drawRoundedRect(QRectF(0, 0, max(4.0, r.width() * self._frac), r.height()), 2, 2)
        p.end()


class WatchInfo(QWidget):
    """Under the video: the channel (logo, name, number · category, favorite
    + fullscreen buttons), then a card with what's on now (times, progress,
    time left, description) and what's on next. Feed it ``set_channel`` and
    ``set_listings``; it re-reads the clock itself once a minute."""

    favorite_clicked = Signal()
    fullscreen_clicked = Signal()

    LOGO = 56

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("WatchInfo")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._rows: list[tuple[int, int, str, str]] = []
        self._name = ""

        col = QVBoxLayout(self)
        col.setContentsMargins(24, 20, 24, 20)
        col.setSpacing(16)

        head = QHBoxLayout()
        head.setSpacing(14)
        self._logo = QLabel()
        self._logo.setFixedSize(self.LOGO, self.LOGO)
        head.addWidget(self._logo, 0, Qt.AlignmentFlag.AlignVCenter)
        names = QVBoxLayout()
        names.setSpacing(2)
        self._title = QLabel("")
        self._title.setObjectName("WatchName")
        self._title.setMinimumWidth(1)
        self._sub = QLabel("")
        self._sub.setObjectName("WatchSub")
        self._sub.setMinimumWidth(1)
        names.addStretch(1)
        names.addWidget(self._title)
        names.addWidget(self._sub)
        names.addStretch(1)
        head.addLayout(names, 1)
        self._fs_btn = QPushButton()
        self._fs_btn.setObjectName("WatchIconBtn")
        self._fs_btn.setIcon(osd_icon("fullscreen", theme.TEXT_HI, 18))
        self._fs_btn.setToolTip("Fullscreen (F)")
        self._fs_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._fs_btn.clicked.connect(self.fullscreen_clicked)
        self._fav_btn = QPushButton()
        self._fav_btn.setObjectName("WatchIconBtn")
        self._fav_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._fav_btn.clicked.connect(self.favorite_clicked)
        head.addWidget(self._fs_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        head.addWidget(self._fav_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        col.addLayout(head)

        self._card = QWidget()
        self._card.setObjectName("WatchCard")
        self._card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        card = QVBoxLayout(self._card)
        card.setContentsMargins(20, 16, 20, 16)
        card.setSpacing(8)
        top = QHBoxLayout()
        self._on_now = QLabel("ON NOW")
        self._on_now.setObjectName("WatchLabelLive")
        self._times = QLabel("")
        self._times.setObjectName("WatchTimes")
        top.addWidget(self._on_now)
        top.addStretch(1)
        top.addWidget(self._times)
        card.addLayout(top)
        self._show = QLabel("")
        self._show.setObjectName("WatchShow")
        self._show.setMinimumWidth(1)
        card.addWidget(self._show)
        prog = QHBoxLayout()
        prog.setSpacing(10)
        self._bar = _Progress()
        self._left = QLabel("")
        self._left.setObjectName("WatchTimes")
        prog.addWidget(self._bar, 1, Qt.AlignmentFlag.AlignVCenter)
        prog.addWidget(self._left)
        card.addLayout(prog)
        self._desc = QLabel("")
        self._desc.setObjectName("WatchDesc")
        self._desc.setWordWrap(True)
        self._desc.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self._desc.setMinimumWidth(1)
        card.addWidget(self._desc)
        self._next_sep = QWidget()
        self._next_sep.setObjectName("WatchSep")
        self._next_sep.setFixedHeight(1)
        self._next_sep.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        card.addSpacing(4)
        card.addWidget(self._next_sep)
        card.addSpacing(4)
        self._next_label = QLabel("UP NEXT")
        self._next_label.setObjectName("WatchLabel")
        card.addWidget(self._next_label)
        self._next_rows: list[tuple[QLabel, QLabel]] = []
        for _ in range(3):
            row = QHBoxLayout()
            row.setSpacing(14)
            t = QLabel("")
            t.setObjectName("WatchTimes")
            t.setFixedWidth(44)
            s = QLabel("")
            s.setObjectName("WatchNext")
            s.setMinimumWidth(1)
            row.addWidget(t)
            row.addWidget(s, 1)
            card.addLayout(row)
            self._next_rows.append((t, s))
        col.addWidget(self._card)
        col.addStretch(1)

        self._idle = QLabel("Pick a channel from the list to start watching.")
        self._idle.setObjectName("WatchIdle")
        self._idle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._idle.setWordWrap(True)
        col.insertWidget(0, self._idle)

        self._tick = QTimer(self)
        self._tick.setInterval(30_000)
        self._tick.timeout.connect(self._refresh)
        self.set_channel(None)

    # -- feed ------------------------------------------------------------- #
    def set_channel(self, name: str | None, sub: str = "", logo: QPixmap | None = None,
                    favorite: bool = False) -> None:
        """The playing channel (None = nothing playing). Clears the listings."""
        on = bool(name)
        self._idle.setVisible(not on)
        for w in (self._logo, self._title, self._sub, self._fs_btn, self._fav_btn, self._card):
            w.setVisible(on)
        self._name = name or ""
        self._rows = []
        self._title.setText(self._name)
        self._title.setToolTip(self._name)
        self._sub.setText(sub)
        self.set_logo(logo)
        self.set_favorite(favorite)
        self._refresh()
        if on:
            self._tick.start()
        else:
            self._tick.stop()

    def set_logo(self, logo: QPixmap | None) -> None:
        if not self._name:
            self._logo.clear()
            return
        if logo is not None and not logo.isNull():
            self._logo.setPixmap(logo_tile(logo, self.LOGO, 14, 6))
        else:
            self._logo.setPixmap(placeholder_pixmap(self._name, QSize(self.LOGO, self.LOGO), 14, 19))

    def set_favorite(self, on: bool) -> None:
        self._fav_btn.setIcon(nav_icon("star_fill" if on else "star", theme.RATING if on else theme.TEXT_HI, 18))
        self._fav_btn.setToolTip("Remove from Favorites" if on else "Add to Favorites")

    def set_listings(self, listings) -> None:
        self._rows = decode_listings(listings)
        self._refresh()

    def name(self) -> str:
        return self._name

    # -- view ------------------------------------------------------------- #
    def _refresh(self) -> None:
        now = time.time()
        current = None
        upcoming: list[tuple[int, int, str, str]] = []
        for row in self._rows:
            if row[0] <= now < row[1]:
                current = row
            elif row[0] >= now:
                upcoming.append(row)
        if current is not None:
            start, stop, title, desc = current
            self._on_now.setText("ON NOW")
            self._show.setText(title or "Untitled programme")
            self._show.setToolTip(title)
            self._times.setText(f"{_hhmm(start)} – {_hhmm(stop)}")
            span = max(1, stop - start)
            self._bar.set_fraction((now - start) / span)
            left = max(0, int((stop - now) // 60))
            self._left.setText(f"{left}m left" if left < 60 else f"{left // 60}h {left % 60:02d}m left")
            self._desc.setText(desc)
            self._desc.setVisible(bool(desc))
            self._bar.setVisible(True)
            self._left.setVisible(True)
        else:
            self._on_now.setText("ON NOW")
            self._show.setText("No programme information")
            self._show.setToolTip("")
            self._times.setText("")
            self._desc.setVisible(False)
            self._bar.setVisible(False)
            self._left.setVisible(False)
        self._show.setProperty("muted", current is None)
        self._show.style().unpolish(self._show)
        self._show.style().polish(self._show)
        for i, (t, s) in enumerate(self._next_rows):
            if i < len(upcoming):
                t.setText(_hhmm(upcoming[i][0]))
                s.setText(upcoming[i][2] or "Untitled programme")
                s.setToolTip(upcoming[i][2])
            t.setVisible(i < len(upcoming))
            s.setVisible(i < len(upcoming))
        has_next = bool(upcoming)
        self._next_sep.setVisible(has_next)
        self._next_label.setVisible(has_next)


class WatchColumn(QWidget):
    """Right half of the split view: ``video`` on top at 16:9 (as tall as the
    width allows, leaving ``WatchInfo`` at least INFO_MIN px), the info under
    it. ``set_immersive(True)`` (fullscreen / PiP / a movie) hides the info and
    lets the video fill the column."""

    INFO_MIN = 300

    def __init__(self, video: QWidget, info: WatchInfo, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("WatchColumn")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._video, self._info = video, info
        self._immersive = False
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        col.addWidget(video)
        col.addWidget(info, 1)

    def set_immersive(self, on: bool) -> None:
        if on == self._immersive:
            return
        self._immersive = on
        self._info.setVisible(not on)
        self._fit()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._fit()

    def _fit(self) -> None:
        if self._immersive:
            self._video.setMinimumHeight(0)
            self._video.setMaximumHeight(16_777_215)
            return
        h = min(round(self.width() * 9 / 16), max(120, self.height() - self.INFO_MIN))
        if self._video.minimumHeight() != h or self._video.maximumHeight() != h:
            self._video.setFixedHeight(h)
