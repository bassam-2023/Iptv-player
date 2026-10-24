"""Movies / Series browse + detail pages (VOD).

Reuses the channel-tile placeholder pattern for posters (gradient block + call-
sign when cover art is missing). Pure UI: pages emit request signals and the main
window does the read-only Xtream fetches (categories / streams / info) via workers.

Performance notes (these pages can hold tens of thousands of titles):
  * Every custom-painted art surface (poster cards, episode thumbs, detail
    posters, hero backdrops) renders ONCE into a device-pixel-ratio-aware
    cached pixmap and ``paintEvent`` only blits it — no smooth rescale of a
    full-size provider image ever runs inside a paint pass.
  * All image requests go through ``_ArtLoader``, which de-duplicates
    identical in-flight URLs (a detail page's poster + backdrop, or the
    featured banner + its own grid tile, share one download).
  * The library grid reuses its ``PosterTile`` widgets across searches /
    sorts / category reloads instead of destroying and refetching them.

Continue-watching data is supplied by the host through lookup hooks
(``set_progress_lookup`` / ``set_resume_lookup``) because the xtream models are
frozen dataclasses and can't carry per-user state.
"""

from __future__ import annotations

import html
import math
import time
from collections.abc import Callable
from dataclasses import replace
from functools import lru_cache

from PySide6.QtCore import QEvent, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QActionGroup,
    QBrush,
    QColor,
    QFont,
    QFontMetrics,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QScrollArea,
    QScrollBar,
    QSizePolicy,
    QStackedWidget,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from . import motion, theme, widgets
from .icons import nav_icon, osd_icon, paint_hue_block
from .poster_art import paint_poster_art, poster_pixmap
from .textfmt import clean_name, initials, quality_of

try:  # shiboken ships with PySide6; guards against touching deleted C++ widgets
    from shiboken6 import isValid as _qt_alive
except ImportError:  # pragma: no cover - fallback if the helper moves
    def _qt_alive(_obj) -> bool:
        return True

POSTER_W, POSTER_H = 182, 266
_POSTER_RATIO = POSTER_H / POSTER_W
# The library grid is justified: columns are counted against the minimum tile
# width, then tiles grow (up to the max) so the row spans the section exactly
# — no ragged right edge and no left inset at any window width.
_TILE_MIN_W, _TILE_MAX_W = 164, 214
_GRID_HGAP, _GRID_VGAP = 18, 26
_SECTION_PAD = theme.PAGE_GUTTER  # library section + banner side padding (V2)
# Page size of the poster grid. The "All" category can return tens of
# thousands of titles; building a card (and a poster fetch) for each would
# freeze the app, so the grid shows MAX_CARDS at a time and grows by another
# page on "Show more" / scrolling to the bottom. Search and sort always work
# on the full loaded list.
MAX_CARDS = 120
# The grid builds tiles in batches (MediaLibrary._build_step): the viewport's
# share at once, then at most this many — and roughly this long — per
# event-loop turn, so no single GUI stall grows with the page size.
_BUILD_BATCH = 24
# Tiles sit at the top-left of their (row-pitch tall) grid cells.
_CELL_ALIGN = Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft
_BUILD_BUDGET_S = 0.012
# Detail-hero synopsis cap (characters, trimmed on a word boundary).
_SYNOPSIS_CHARS = 420
# Rich-text line-height (%) of long-form copy. Qt multiplies the font's own
# line spacing (already ~1.29em), so these land at ~1.6em / ~1.55em (V10).
_SYNOPSIS_LH = 125
_EPISODE_PLOT_LH = 120
# Poster width in the movie detail's "More like this" rail.
_MORE_W = 168
# A played-through fraction at/above this counts as finished ("Watched").
_FINISHED = 0.95

_LoaderT = Callable[[str, Callable], None]
# Image-pool priority for a detail page's own art (backdrop, poster, episode
# stills): it starts before every grid poster still queued (priority 0).
_ART_PRIORITY = 1
# fn(kind, item_id) -> watched fraction 0..1, or None when never played.
# kind is "movie" / "series" (library posters) or "episode".
ProgressLookup = Callable[[str, int], "float | None"]
# fn(series_id) -> id of the episode most recently watched in that series.
ResumeLookup = Callable[[int], "int | None"]
_ANY = object()  # set_items(category=...) sentinel: "don't check the category"
_ACTIVATE_KEYS = (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space)


def _tinted(token: str, alpha: int) -> QColor:
    c = QColor(token)
    c.setAlpha(alpha)
    return c


def _force_ltr(label: QLabel) -> QLabel:
    """This app's chrome is LTR-only even though provider titles/plots are
    often Arabic/RTL. Qt's default ``AlignLeft`` is direction-dependent
    (``AlignLeading``) and — without ``AlignAbsolute`` — re-flows a
    detected-RTL paragraph to hug the right edge of the label's rect instead
    of staying left where the rest of the row/column is anchored. Apply this
    to any label showing a provider name/title/plot inside a wide (stretch=1)
    container; narrow fixed-width cards are low-risk and don't need it."""
    label.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
    label.setAlignment(
        label.alignment() | Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignAbsolute
    )
    return label


def _rich_wrap(text: str, line_height_pct: int) -> str:
    """Wrap plain provider text in a rich-text paragraph carrying CSS
    line-height — QLabel's plain word-wrap has no line-height concept, so
    long-form copy (synopsis / episode plot) needs real rich text instead of
    a bigger point size. Escapes the source text (provider plots can contain
    ``&``/``<``/``>``) and pins ``direction:ltr; text-align:left`` alongside
    the label-level AlignAbsolute + LTR fix (see ``_force_ltr``), since a
    rich-text paragraph re-derives its own bidi base direction from the text
    content and would otherwise re-open the same RTL-hugging bug on
    Arabic/mixed provider plots."""
    return (
        f"<p style='margin:0; line-height:{line_height_pct}%; "
        f"direction:ltr; text-align:left;'>{html.escape(text)}</p>"
    )


def _repolish(widget: QWidget) -> None:
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def _cover(pixmap: QPixmap, size: QSize) -> QPixmap:
    return pixmap.scaled(
        size,
        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )


def _draw_cover(p: QPainter, rect: QRectF, pixmap: QPixmap, dpr: float) -> None:
    """Cover-fit ``pixmap`` into ``rect`` at device resolution (crisp on
    HiDPI). Only ever called while rendering into a widget's cached pixmap."""
    target = QSize(max(1, round(rect.width() * dpr)), max(1, round(rect.height() * dpr)))
    sp = _cover(pixmap, target)
    sp.setDevicePixelRatio(dpr)
    w, h = sp.width() / dpr, sp.height() / dpr
    p.drawPixmap(
        QPointF(rect.left() + (rect.width() - w) / 2, rect.top() + (rect.height() - h) / 2), sp
    )


def _draw_ambient(p: QPainter, rect: QRectF, pixmap: QPixmap, dpr: float) -> None:
    """A heavily blurred cover-fit of ``pixmap`` — used when a *portrait*
    poster is the only art a hero has. Cover-scaling a 2:3 poster across a
    wide banner magnifies a thin crop into mush; a deliberate blur reads as
    ambient colour instead. The blur is a cheap down-then-up smooth resample."""
    small = pixmap.scaled(
        36, 36, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )
    _draw_cover(p, rect, small, dpr)


def _cached_render(
    widget: QWidget, render: Callable[[QPainter, QRectF, float], None],
    size: QSize | None = None,
) -> QPixmap:
    """Render ``widget``'s static art once into a DPR-aware pixmap and reuse
    it until the size/DPR changes or the owner drops ``widget._pc_key``
    (set it to ``None`` whenever the art's inputs change). ``size`` is the
    art's box when it is only part of the widget (a poster tile's art above
    its painted caption); default: the whole widget."""
    dpr = widget.devicePixelRatioF() or 1.0
    if size is None:
        key = (widget.width(), widget.height(), dpr)
    else:
        key = (size.width(), size.height(), dpr)
    if getattr(widget, "_pc_key", None) != key or getattr(widget, "_pc_pix", None) is None:
        pm = QPixmap(max(1, round(key[0] * dpr)), max(1, round(key[1] * dpr)))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        render(p, QRectF(0, 0, key[0], key[1]), dpr)
        p.end()
        widget._pc_pix = pm
        widget._pc_key = key
    return widget._pc_pix


class _CachedArt:
    """Mixin for widgets painting through ``_cached_render``: a stylesheet
    change (e.g. the accent colour switched in Settings) drops the cached
    art so progress bars/glows re-render in the new tokens.

    Also the art-arrival fade: ``_art_arrived()`` when a cover/poster loads
    re-renders the art on the next paint and cross-fades to it from what was
    on screen (motion.fade_in, ~180 ms, ``update()`` on this widget only —
    no QGraphicsEffect); ``_blit_art()`` in paintEvent draws it."""

    _ART_FADE_MS = 180

    def changeEvent(self, event) -> None:  # noqa: N802
        if event.type() == QEvent.Type.StyleChange:
            self._pc_key = None
        super().changeEvent(event)

    def _art_arrived(self) -> None:
        shown = getattr(self, "_pc_pix", None) if getattr(self, "_pc_key", None) else None
        self._pc_key = None
        fader = getattr(self, "_art_fade", None)
        if shown is not None and self.isVisible() and not self.visibleRegion().isEmpty():
            fader = self._art_fade = motion.fade_in(self, self._ART_FADE_MS)
            self._art_prev = shown if fader.running() else None
        else:
            # Nothing of this content on screen yet (cached art delivered
            # while the page/tile is being filled — show it at once, never
            # fade it in from black), or hidden / scrolled off / pooled:
            # nothing to watch, so no animation object and no repaints.
            if fader is not None:
                fader.finish()
            self._art_prev = None
        self.update()

    def _blit_art(self, p: QPainter, art: QPixmap) -> None:
        fader = getattr(self, "_art_fade", None)
        if fader is not None and fader.running():
            prev = self._art_prev
            if prev is not None:
                p.drawPixmap(0, 0, prev)  # e.g. the generative stand-in
            p.setOpacity(fader.value())
            p.drawPixmap(0, 0, art)
            p.setOpacity(1.0)
            return
        self._art_prev = None
        p.drawPixmap(0, 0, art)


def _rating_str(rating) -> str:
    try:
        value = float(rating)
    except (TypeError, ValueError):
        return ""
    return f"{value:.1f}" if value > 0 else ""


def _meta_line(item) -> str:
    parts = [
        getattr(item, "year", None),
        getattr(item, "genre", None) or getattr(item, "category", None),
    ]
    return clean_name(" · ".join(str(p) for p in parts if p))


def _clip_words(text: str, limit: int) -> str:
    """Trim long-form copy (episode plots) to ~``limit`` characters on a word
    boundary. Not used for single-line labels — those elide by pixel width
    (``_ElideLabel``)."""
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0].rstrip(" ,.;:-")
    return (cut or text[:limit]) + "…"


def _safe_progress(lookup: ProgressLookup | None, kind: str, item_id) -> float | None:
    """Ask the host's progress lookup, clamped to 0..1; never raises (a
    broken lookup must not take a page down with it)."""
    if lookup is None or item_id is None:
        return None
    try:
        value = lookup(kind, item_id)
    except Exception:  # noqa: BLE001 - host callback, defensive
        return None
    if value is None:
        return None
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return max(0.0, min(1.0, value))


# --------------------------------------------------------------------------- #
#  Image loading front — dedups identical in-flight requests
# --------------------------------------------------------------------------- #
class _ArtLoader:
    """Wraps the host's ``loader(url, callback)``. Identical URLs requested
    while one fetch is already in flight (detail poster + backdrop, featured
    banner + its own grid tile, a rebuilt row) share that single request.
    A request that never answers (the host drops failed fetches silently) is
    retried after ``_STALE_S`` instead of parking its waiters forever."""

    _STALE_S = 30.0

    def __init__(self, loader: _LoaderT) -> None:
        self.loader = loader
        self._waiting: dict[str, tuple[float, list[Callable]]] = {}

    def __call__(self, url: str | None, callback: Callable, priority: int = 0) -> None:
        """``priority`` > 0 asks the host to fetch this before queued
        lower-priority art; an identical request already queued (the grid
        tile of the title whose detail page just opened) is moved up."""
        if not url:
            return
        now = time.monotonic()
        pending = self._waiting.get(url)
        if pending is not None and now - pending[0] < self._STALE_S:
            pending[1].append(callback)
            if priority:  # the host dedups this onto its queued fetch and promotes it
                self.loader(url, lambda pix, u=url: self._deliver(u, pix), priority)
            return
        self._waiting[url] = (now, [callback] + (pending[1] if pending else []))
        deliver = lambda pix, u=url: self._deliver(u, pix)  # noqa: E731
        if priority:
            self.loader(url, deliver, priority)
        else:
            self.loader(url, deliver)

    def _deliver(self, url: str, pixmap) -> None:
        entry = self._waiting.pop(url, None)
        if entry is None:
            return
        for callback in entry[1]:
            try:
                callback(pixmap)
            except RuntimeError:  # the receiving widget's C++ side is gone
                pass


_ART_LOADERS: list[_ArtLoader] = []


def _art_loader(loader: _LoaderT | None) -> _ArtLoader | None:
    """One shared ``_ArtLoader`` per host loader, so Movies and Series (and
    their detail pages) dedup against each other too."""
    if loader is None or isinstance(loader, _ArtLoader):
        return loader
    for wrapped in _ART_LOADERS:
        if wrapped.loader == loader:
            return wrapped
    wrapped = _ArtLoader(loader)
    _ART_LOADERS.append(wrapped)
    return wrapped


# --------------------------------------------------------------------------- #
#  Small shared widgets / painters
# --------------------------------------------------------------------------- #
class _ElideLabel(QLabel):
    """Single-line label that elides with ``…`` by the real font metrics at
    its actual width (never a character count — proportional fonts make any
    fixed budget both too long and too short). The full text becomes the
    tooltip only when something was cut."""

    def __init__(self, text: str = "", parent=None) -> None:
        super().__init__(parent)
        self._full = ""
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setText(text)

    def setText(self, text: str) -> None:  # noqa: N802 - Qt override
        self._full = text or ""
        self._refit()

    def full_text(self) -> str:
        return self._full

    def _refit(self) -> None:
        width = self.contentsRect().width()
        shown = self._full
        if width > 0:
            shown = self.fontMetrics().elidedText(self._full, Qt.TextElideMode.ElideRight, width)
        QLabel.setText(self, shown)
        self.setToolTip(self._full if shown != self._full else "")

    def minimumSizeHint(self) -> QSize:  # noqa: N802 - Qt override
        return QSize(0, super().minimumSizeHint().height())

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._refit()

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._refit()


class _WrapLabel(QLabel):
    """Word-wrapped label whose height-for-width honours its maximum width.
    Stock QLabel answers for the full width the layout offers, so a capped
    measure (the design's 620px synopsis) was given too little height and
    its last lines were clipped."""

    def __init__(self, text: str = "", parent=None) -> None:
        super().__init__(text, parent)
        self.setWordWrap(True)

    def heightForWidth(self, width: int) -> int:  # noqa: N802 - Qt override
        return super().heightForWidth(min(width, self.maximumWidth()))


class _FitTitle(_WrapLabel):
    """Word-wrapped hero title that never outgrows its fixed-height hero:
    steps down through the ``fit`` sizes in theme.STYLESHEET
    (``#DetailTitle[fit="1"]`` …) until the text fits in ``max_lines``, then
    word-trims with ``…`` as a last resort (full title in the tooltip).
    Re-fits only when the text or the width actually changes."""

    _LEVELS = ("0", "1", "2")

    def __init__(self, max_lines: int = 2, parent=None) -> None:
        super().__init__("", parent)
        self._full = ""
        self._max_lines = max_lines
        self._fit_key = None

    def setText(self, text: str) -> None:  # noqa: N802 - Qt override
        self._full = text or ""
        self._fit_key = None
        self._refit()

    def _fits(self, text: str, width: int) -> bool:
        fm = self.fontMetrics()
        rect = fm.boundingRect(0, 0, width, 100000, int(Qt.TextFlag.TextWordWrap), text)
        return rect.height() <= fm.lineSpacing() * self._max_lines + 2

    def _refit(self) -> None:
        width = min(self.contentsRect().width(), self.maximumWidth())
        if width <= 40:
            QLabel.setText(self, self._full)
            return
        key = (self._full, width)
        if key == self._fit_key:
            return
        self._fit_key = key
        for level in self._LEVELS:
            if self.property("fit") != level:
                self.setProperty("fit", level)
                _repolish(self)
            if self._fits(self._full, width):
                QLabel.setText(self, self._full)
                self.setToolTip("")
                return
        words = self._full.split()
        lo, hi = 1, max(1, len(words) - 1)
        while lo < hi:  # longest word prefix that still fits with the ellipsis
            mid = (lo + hi + 1) // 2
            if self._fits(" ".join(words[:mid]) + "…", width):
                lo = mid
            else:
                hi = mid - 1
        QLabel.setText(self, " ".join(words[:lo]).rstrip(" ,:;-") + "…")
        self.setToolTip(self._full)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if event.oldSize().width() != event.size().width():
            self._refit()


class _HScroll(QScrollArea):
    """Horizontal rail (genre chips / season tabs / cast / "More like
    this"). Consumes only HORIZONTAL input — a tilt wheel, a touchpad swipe
    or Shift + wheel; a plain vertical wheel is ignored so it reaches the
    page, which must keep scrolling wherever the pointer is (V6). Mouse users
    page it with the hover paddles (``_rail_chrome``)."""

    def wheelEvent(self, event) -> None:  # noqa: N802
        bar = self.horizontalScrollBar()
        pixel, angle = event.pixelDelta(), event.angleDelta()
        if not pixel.isNull() and abs(pixel.x()) > abs(pixel.y()):
            dx = pixel.x()  # touchpad swipe: already in pixels
        elif abs(angle.x()) > abs(angle.y()):
            dx = angle.x()  # tilt wheel
        elif event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            dx = angle.y()
        else:
            dx = 0
        if dx and bar.maximum() > bar.minimum():
            bar.setValue(bar.value() - dx)
            event.accept()
            return
        event.ignore()


def _rail_chrome(scroll: QScrollArea, center_y: int | None = None) -> None:
    """Carousel chrome for a horizontal rail (V6/S10): no scrollbar, hover
    paddles + a right-edge fade (``widgets.attach_row_paddles``, centred on
    ``center_y`` px from the top — e.g. the middle of the poster art — or the
    rail's middle), eased tilt/Shift-wheel notches, and never a Tab stop
    itself (its chips/tiles are)."""
    scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    paddles = widgets.attach_row_paddles(scroll)
    if center_y is not None:
        paddles.set_center_y(center_y)
    motion.install_smooth_scroll(scroll, Qt.Orientation.Horizontal)


def _star_path(cx: float, cy: float, outer: float) -> QPainterPath:
    """A filled five-point star. Drawn, never the U+2605 glyph — neither
    bundled font has it, so the text star rendered as a tofu box."""
    inner = outer * 0.48
    path = QPainterPath()
    for i in range(10):
        ang = math.radians(-90 + i * 36)
        rad = outer if i % 2 == 0 else inner
        pt = QPointF(cx + rad * math.cos(ang), cy + rad * math.sin(ang))
        if i == 0:
            path.moveTo(pt)
        else:
            path.lineTo(pt)
    path.closeSubpath()
    return path


def _paint_star(p: QPainter, cx: float, cy: float, size: float, color: str) -> None:
    p.save()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(color))
    p.drawPath(_star_path(cx, cy, size / 2))
    p.restore()


@lru_cache(maxsize=16)
def _star_pixmap(size: int, color: str, dpr: float) -> QPixmap:
    pm = QPixmap(max(1, round(size * dpr)), max(1, round(size * dpr)))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    _paint_star(p, size / 2, size / 2 + size * 0.04, size, color)
    p.end()
    return pm


def _meta_label(
    text: str, object_name: str, font: QFont | None = None, tone: str | None = None
) -> QLabel:
    """One segment of a hero/detail meta row (rating, year, runtime, dot,
    genre...). The design inlines these as separate flex spans with mixed
    fonts/colors within one row — a single concatenated QLabel string can't
    vary font or color per segment, so each piece is its own label. ``tone``
    drives the ``#MetaMono[tone=...]`` colour variants in theme.STYLESHEET
    (unset/"dim"/"bright") since the same mono rating/year shape is colored
    differently on the featured banner vs. the movie/series detail pages."""
    label = QLabel(text)
    label.setObjectName(object_name)
    if tone:
        label.setProperty("tone", tone)
    if font is not None:
        label.setFont(font)
    return _force_ltr(label)


def _meta_dot() -> QLabel:
    return _meta_label("·", "MetaDot")


def _rating_cluster(
    rating: str, star_size: int, value_font: QFont, tone: str | None, gap: int = 5
) -> QWidget:
    """Drawn RATING star + a mono rating value — the inline icon+number shape
    shared by the hero banner and the movie/series detail meta rows (poster
    cards paint their own version directly in ``PosterCard``)."""
    cell = QWidget()
    row = QHBoxLayout(cell)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(gap)
    star = QLabel()
    star.setObjectName("MetaStar")
    dpr = cell.devicePixelRatioF() or 1.0
    star.setPixmap(_star_pixmap(star_size, theme.RATING, dpr))
    star.setFixedSize(star_size, star_size)
    row.addWidget(star, 0, Qt.AlignmentFlag.AlignVCenter)
    row.addWidget(_meta_label(rating, "MetaMono", value_font, tone), 0, Qt.AlignmentFlag.AlignVCenter)
    return cell


def _clear_layout(layout, keep: tuple = ()) -> None:
    """Remove and delete every widget in ``layout`` (except ``keep``). Grabs
    each widget ONCE: after setParent(None) a taken layout item no longer
    reports it, so the chained ``item.widget().deleteLater()`` idiom skips
    rows."""
    while layout.count():
        item = layout.takeAt(0)
        w = item.widget()
        if w is not None and w not in keep:
            w.setParent(None)
            w.deleteLater()


# --------------------------------------------------------------------------- #
#  Shared backdrop/art painting — the design's poster()/moviesBrowse()/
#  movieDetail()/seriesDetail() all layer the same three effects over a flat
#  gradient: a faint diagonal stripe texture, a soft corner glow, and (for
#  full-bleed heroes) a legibility scrim. Centralised here so every hero/card
#  in this file paints identically instead of drifting apart.
# --------------------------------------------------------------------------- #
# One seamless period of the stripe texture per (spacing, alpha, dpr, colour)
# — a handful of entries in practice (three call sites x the screens' DPRs).
_STRIPE_BRUSHES: dict[tuple, QBrush] = {}


def _stripe_brush(spacing: int, alpha: int, dpr: float) -> QBrush:
    """A texture brush holding ONE period of the diagonal hairlines, in
    DEVICE pixels: lines ``spacing`` px apart running ~30deg off vertical
    (top-left to bottom-right). The period is rounded to whole device pixels
    so the tile repeats without a seam — the angle moves by under a degree
    versus the old per-line stroke."""
    color = _tinted(theme.TEXT_HI, alpha)
    key = (spacing, alpha, round(dpr, 3), color.rgba())
    brush = _STRIPE_BRUSHES.get(key)
    if brush is None:
        s = spacing * dpr
        w = max(2, round(s / math.cos(math.radians(30))))  # horizontal period
        h = max(2, round(s / math.sin(math.radians(30))))  # vertical period
        img = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(0)
        tp = QPainter(img)
        tp.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(color)
        pen.setWidthF(dpr)
        tp.setPen(pen)
        # Over one vertical period a line drifts exactly one horizontal
        # period, so these three are every line crossing the tile (the outer
        # two only graze its corners — drawn so the antialiasing wraps).
        for k in (-1, 0, 1):
            tp.drawLine(QPointF(k * w, 0), QPointF(k * w + w, h))
        tp.end()
        brush = QBrush(img)
        _STRIPE_BRUSHES[key] = brush
    return brush


def _diagonal_stripe(p: QPainter, rect: QRectF, spacing: int = 14, alpha: int = 13) -> None:
    """A barely-there repeating diagonal hairline texture (never a fake photo —
    see DESIGN.md), approximating the design's ``repeating-linear-gradient``.

    One fill with a pre-rendered texture (``_stripe_brush``), anchored to
    ``rect``'s top-left: ~1 ms for a full-width banner, where stroking each
    hairline cost hundreds of ms on a wide hero. The fill runs in device
    pixels (painter scaled by 1/dpr) so the tile maps 1:1 and stays crisp."""
    device = p.device()
    dpr = (device.devicePixelRatioF() if device is not None else 1.0) or 1.0
    brush = _stripe_brush(spacing, alpha, dpr)
    p.save()
    p.scale(1 / dpr, 1 / dpr)
    dev = QRectF(rect.x() * dpr, rect.y() * dpr, rect.width() * dpr, rect.height() * dpr)
    p.setBrushOrigin(dev.topLeft())
    p.fillRect(dev, brush)
    p.restore()


def _corner_glow(p: QPainter, rect: QRectF, color: QColor, center: QPointF, radius: float) -> None:
    """A soft radial highlight in one corner (the design's ``radial-gradient``
    accent behind hero/poster art)."""
    c0 = QColor(color)
    c0.setAlpha(90)
    c1 = QColor(color)
    c1.setAlpha(0)
    glow = QRadialGradient(center, radius)
    glow.setColorAt(0.0, c0)
    glow.setColorAt(1.0, c1)
    p.save()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(glow))
    p.drawRect(rect)
    p.restore()


def _paint_art_block(p: QPainter, rect: QRectF, hue: int, caption: str, font_px: int = 38) -> None:
    """Fallback poster/thumbnail art: the shared gradient+call-sign block
    (``icons.paint_hue_block`` — never a fake cover) plus the diagonal stripe
    and corner glow the design layers on top of it."""
    paint_hue_block(p, rect, rect, hue, caption, font_px)
    _diagonal_stripe(p, rect)
    _corner_glow(
        p, rect, QColor.fromHsl(hue, 160, 140),
        QPointF(rect.right() - rect.width() * 0.15, rect.top() - rect.height() * 0.1),
        rect.width() * 0.6,
    )


def _is_landscape(pixmap: QPixmap | None) -> bool:
    return pixmap is not None and pixmap.height() > 0 and pixmap.width() / pixmap.height() >= 1.3


def _paint_hero_backdrop(
    p: QPainter, rect: QRectF, pixmap: QPixmap | None, dpr: float = 1.0,
    poster_inset: bool = False,
) -> None:
    """Full-bleed hero art (movies/series library banner + detail backdrops).
    Real landscape art is cover-fit as-is; a portrait poster (what most
    panels ship) becomes a blurred ambient wash, since magnifying a thin crop
    of it reads as a smear. No art: a violet gradient wash with the stripe +
    glow treatment. Always finished with a left-to-right legibility scrim and
    a bottom fade into the page background. ``poster_inset`` additionally
    shows the sharp poster on the right when the hero is wide enough to keep
    it clear of the text column (featured banner)."""
    has_art = pixmap is not None and not pixmap.isNull()
    if has_art and _is_landscape(pixmap):
        _draw_cover(p, rect, pixmap, dpr)
    elif has_art:
        _draw_ambient(p, rect, pixmap, dpr)
        p.fillRect(rect, _tinted(theme.APP_BG, 110))
        _diagonal_stripe(p, rect, spacing=16, alpha=8)
    else:
        grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
        grad.setColorAt(0.0, _tinted(theme.ACCENT_DEEP, 130))
        grad.setColorAt(1.0, QColor(theme.APP_BG))
        p.fillRect(rect, QBrush(grad))
        _diagonal_stripe(p, rect, spacing=16, alpha=10)
        _corner_glow(
            p, rect, QColor(theme.ACCENT_HI),
            QPointF(rect.right() - rect.width() * 0.08, rect.top() - rect.height() * 0.12),
            rect.width() * 0.4,
        )
    ltr = QLinearGradient(rect.left(), 0, rect.right(), 0)
    ltr.setColorAt(0.0, _tinted(theme.APP_BG, 255))
    ltr.setColorAt(0.12, _tinted(theme.APP_BG, 230))
    ltr.setColorAt(0.55, _tinted(theme.APP_BG, 120))
    ltr.setColorAt(0.9, _tinted(theme.APP_BG, 0))
    p.fillRect(rect, QBrush(ltr))
    bottom_h = min(rect.height() * 0.28, 100)
    bottom = QRectF(rect.left(), rect.bottom() - bottom_h, rect.width(), bottom_h)
    bgrad = QLinearGradient(0, bottom.top(), 0, bottom.bottom())
    bgrad.setColorAt(0.0, _tinted(theme.APP_BG, 0))
    bgrad.setColorAt(1.0, _tinted(theme.APP_BG, 255))
    p.fillRect(bottom, QBrush(bgrad))
    if poster_inset and has_art and not _is_landscape(pixmap):
        h = rect.height() - 52
        w = h / _POSTER_RATIO
        if rect.width() >= _SECTION_PAD + 600 + 48 + w + 56:
            box = QRectF(rect.right() - w - 56, rect.top() + 26, w, h)
            path = QPainterPath()
            path.addRoundedRect(box, 12, 12)
            for spread, alpha in ((10, 26), (5, 40)):  # soft contact shadow
                shadow = QPainterPath()
                shadow.addRoundedRect(box.adjusted(-spread, -spread + 6, spread, spread + 6), 16, 16)
                p.fillPath(shadow, _tinted(theme.APP_BG, alpha))
            p.save()
            p.setClipPath(path)
            _draw_cover(p, box, pixmap, dpr)
            p.restore()
            p.setPen(QPen(_tinted(theme.WHITE, 36), 1))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(box.adjusted(0.5, 0.5, -0.5, -0.5), 12, 12)


# --------------------------------------------------------------------------- #
#  Poster art + chrome painters (shared by PosterCard and PosterTile)
# --------------------------------------------------------------------------- #
def _render_poster(
    p: QPainter, rect: QRectF, dpr: float, poster: QPixmap | None, name: str,
    rating: str, progress: float | None, quality: str | None,
) -> None:
    """The static poster art box (rendered once into a cached pixmap): cover
    art if it loaded, else the generative stand-in (never a fake cover — see
    DESIGN.md), the quality chip, a plain (unboxed) rating readout and, when
    the host reports a continue-watching fraction, a bottom progress bar.
    ``rect`` starts at the origin (it is the cached pixmap's own box)."""
    w, h = rect.width(), rect.height()
    path = QPainterPath()
    path.addRoundedRect(rect, 12, 12)
    p.save()
    p.setClipPath(path)
    if poster is not None and not poster.isNull():
        _draw_cover(p, rect, poster, dpr)
    else:
        paint_poster_art(p, rect, name)
    if rating or progress is not None:
        scrim_h = 60
        scrim = QLinearGradient(0, h - scrim_h, 0, h)
        scrim.setColorAt(0.0, _tinted(theme.APP_BG, 0))
        scrim.setColorAt(1.0, _tinted(theme.APP_BG, 217))
        p.fillRect(QRectF(0, h - scrim_h, w, scrim_h), QBrush(scrim))
    if progress is not None and progress > 0:
        p.fillRect(QRectF(0, h - 4, w, 4), _tinted(theme.WHITE, 51))
        p.fillRect(QRectF(0, h - 4, w * progress, 4), QColor(theme.ACCENT))
    p.restore()
    if quality:
        _paint_quality_chip(p, w, quality)
    if rating:
        _paint_rating_readout(p, 10, h - (13 if progress else 10), rating)
    p.setPen(QPen(_tinted(theme.WHITE, 22), 1))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), 12, 12)


def _paint_quality_chip(p: QPainter, width: float, quality: str) -> None:
    # Signal colours per DESIGN.md: 4K -> GOLD, HD/FHD -> OK green.
    text = "4K" if quality == "4k" else "HD"
    color = theme.GOLD if quality == "4k" else theme.OK
    p.setFont(theme.track(theme.mono(9, QFont.Weight.Bold), 1))
    w = p.fontMetrics().horizontalAdvance(text) + 14
    rect = QRectF(width - 9 - w, 9, w, 18)
    path = QPainterPath()
    path.addRoundedRect(rect, 6, 6)
    p.fillPath(path, _tinted(theme.APP_BG, 190))
    p.setPen(QPen(_tinted(color, 110), 1))
    p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), 6, 6)
    p.setPen(QColor(color))
    p.drawText(rect, int(Qt.AlignmentFlag.AlignCenter), text)


def _paint_rating_readout(p: QPainter, x: float, bottom: float, rating: str) -> None:
    """Drawn star + mono number, no pill background (the design floats this
    straight over the bottom scrim — unlike the quality chip)."""
    p.setFont(theme.mono(11, QFont.Weight.Bold))
    fm = p.fontMetrics()
    line = QRectF(x, bottom - fm.height(), 120, fm.height())
    star = 12
    _paint_star(p, x + star / 2, line.center().y(), star, theme.RATING)
    p.setPen(QColor(theme.WHITE))
    p.drawText(
        line.adjusted(star + 5, 0, 0, 0),
        int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
        rating,
    )


def _paint_poster_chrome(p: QPainter, rect: QRectF, pressed: bool, ring: str) -> None:
    """Hover / pressed / keyboard-focus chrome over a poster's art box: a
    violet wash (darker when pressed), a 2px ``ring`` and the centred play
    disc (the design's poster hover affordance). ``p`` must antialias."""
    path = QPainterPath()
    path.addRoundedRect(rect, 12, 12)
    p.fillPath(path, _tinted(theme.APP_BG, 70) if pressed else _tinted(theme.ACCENT, 26))
    p.setPen(QPen(QColor(ring), 2))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 11, 11)
    d = max(40.0, min(62.0, rect.width() * 0.36))
    c = QPointF(rect.center().x(), rect.top() + rect.height() * 0.42)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(_tinted(theme.APP_BG, 90))
    p.drawEllipse(c + QPointF(0, 4), d / 2 + 2, d / 2 + 2)
    p.setBrush(_tinted(theme.TEXT_HI, 242))
    p.drawEllipse(c, d / 2, d / 2)
    tri = d * 0.36
    p.setBrush(QColor(theme.APP_BG))
    p.drawPolygon(QPolygonF([
        QPointF(c.x() - tri * 0.38, c.y() - tri * 0.55),
        QPointF(c.x() - tri * 0.38, c.y() + tri * 0.55),
        QPointF(c.x() + tri * 0.62, c.y()),
    ]))


# Caption look of the painted poster tiles, read from the QSS (see
# ``_caption_style``) once per UI font family.
_CAPTION_STYLE: dict[str, tuple] = {}


def _caption_style() -> tuple[QFont, int, QFont, int]:
    """(name font, name line height, meta font, meta line height) of the
    poster caption — taken from two probe labels polished by the app style
    sheet (``#PosterName`` / ``#PosterMeta``), so the painted caption keeps
    exactly the family/size/weight and line box the old label pair had."""
    key = theme.UI_FONT
    style = _CAPTION_STYLE.get(key)
    if style is None:
        parts: list = []
        for object_name in ("PosterName", "PosterMeta"):
            probe = QLabel("Ag")
            probe.setObjectName(object_name)
            probe.ensurePolished()
            parts += [QFont(probe.font()), probe.sizeHint().height()]
        style = tuple(parts)
        app = QApplication.instance()
        if app is not None and app.styleSheet():  # only once themed
            _CAPTION_STYLE[key] = style
    return style


def _tile_height(width: int) -> int:
    """Full height of a ``PosterTile`` (art + gap + name + gap + meta) at
    ``width`` — also the skeleton's footprint and the grid's row pitch."""
    _nf, name_h, _mf, meta_h = _caption_style()
    return (
        round(width * _POSTER_RATIO) + PosterTile._NAME_GAP + name_h
        + PosterTile._META_GAP + meta_h
    )


_GLOW_NAME = "PosterHoverGlow"


def _hover_glow(host: QWidget) -> QWidget:
    """The ONE accent glow a tile host shows under its hovered poster — an
    invisible, mouse-transparent anchor carrying a ``theme.add_shadow``
    underlay (a cached pre-blurred pixmap), moved under whichever tile is
    hot. Replaces a per-card QGraphicsDropShadowEffect, which re-rendered
    the hovered card offscreen on every repaint (e.g. each scroll step)."""
    glow = host.findChild(QWidget, _GLOW_NAME, Qt.FindChildOption.FindDirectChildrenOnly)
    if glow is None:
        glow = QWidget(host)
        glow.setObjectName(_GLOW_NAME)
        glow.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        glow.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        glow.hide()
    if glow.property("accent") != theme.ACCENT:  # first use / accent switched
        glow.setProperty("accent", theme.ACCENT)
        theme.add_shadow(glow, blur=30, y=0, alpha=95, radius=12, color=theme.ACCENT)
    return glow


# --------------------------------------------------------------------------- #
class PosterCard(_CachedArt, QFrame):
    """The poster art box only (``_render_poster``) — kept for standalone use;
    the library grid and rails use the self-painting ``PosterTile``, which
    draws this same art plus the caption below it.

    Everything static renders once into a cached pixmap; ``paintEvent`` only
    blits it plus the hover/pressed chrome, so scrolling never resamples
    artwork."""

    clicked = Signal(object)

    def __init__(
        self, item, logo_loader: _LoaderT | None = None, parent=None,
        progress: float | None = None, width: int = POSTER_W,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("PosterCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._item = item
        self._poster: QPixmap | None = None
        self._quality = quality_of(item.name)
        self._rating = _rating_str(getattr(item, "rating", None))
        self._progress = progress
        self._hot = False
        self._pressed = False
        self._pc_key = None
        self.set_card_width(width)
        loader = _art_loader(logo_loader)
        icon = getattr(item, "icon", None)
        if icon and loader:
            loader(icon, lambda pix, it=item: self._set_poster(pix, it))

    # -- state ----------------------------------------------------------- #
    def set_card_width(self, width: int) -> None:
        if width != self.width() or self.height() != round(width * _POSTER_RATIO):
            self.setFixedSize(width, round(width * _POSTER_RATIO))

    def set_item(self, item) -> None:
        """Swap in a fresh model object for the same title (a category reload
        yields new objects with the same id) without re-rendering art."""
        self._item = item
        rating = _rating_str(getattr(item, "rating", None))
        if rating != self._rating:
            self._rating = rating
            self._pc_key = None
            self.update()

    def set_progress(self, progress: float | None) -> None:
        if progress != self._progress:
            self._progress = progress
            self._pc_key = None
            self.update()

    def set_hot(self, hot: bool, pressed: bool = False) -> None:
        if (hot, pressed) != (self._hot, self._pressed):
            self._hot, self._pressed = hot, pressed
            self.update()

    def _set_poster(self, pixmap: QPixmap, item=None) -> None:
        # The art arrives asynchronously; this card may have been deleted
        # (grid evicted) or re-targeted since, so bail if so.
        if not _qt_alive(self) or (
            item is not None and getattr(item, "icon", None) != getattr(self._item, "icon", None)
        ):
            return
        if pixmap is not None and not pixmap.isNull():
            self._poster = pixmap
            self._art_arrived()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        # Standalone use (no PosterTile parent handling clicks).
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(
            event.position().toPoint()
        ):
            self.clicked.emit(self._item)
        super().mouseReleaseEvent(event)

    # -- painting -------------------------------------------------------- #
    def _render(self, p: QPainter, rect: QRectF, dpr: float) -> None:
        _render_poster(
            p, rect, dpr, self._poster, self._item.name,
            self._rating, self._progress, self._quality,
        )

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        self._blit_art(p, _cached_render(self, self._render))
        if self._hot or self._pressed:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            _paint_poster_chrome(p, QRectF(self.rect()), self._pressed, theme.ACCENT)
        p.end()


class PosterTile(_CachedArt, QWidget):
    """One self-painting library/rail tile: the poster art box
    (``_render_poster``, cached into a DPR-aware pixmap) with the name and
    year·genre caption painted *below* it — the design's ``poster()`` layout
    — plus the hover / pressed / keyboard-focus chrome.

    A single widget on purpose: a library page holds hundreds of these, and
    the old card + two-label composite cost four QSS-polished widgets and a
    dozen elide passes per tile. The caption keeps the ``#PosterName`` /
    ``#PosterMeta`` QSS look (``_caption_style``), elides by real font
    metrics once per width/text change, and shows the full text as a tooltip
    only when it was cut (computed on the ToolTip event itself).

    The whole tile is the hit target: hover/press paints an accent ring +
    wash + play disc over the art, turns the name accent and lifts the art
    with the host's shared accent glow (``_hover_glow``). Keyboard: Tab
    focus shows the same chrome with an ACCENT_HI ring, Enter/Space opens."""

    clicked = Signal(object)

    _NAME_GAP, _META_GAP = 9, 2  # art -> name, name -> meta (design spacing)
    _TEXT_FLAGS = int(
        Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignAbsolute | Qt.AlignmentFlag.AlignVCenter
    )

    def __init__(
        self, item, logo_loader: _LoaderT | None = None, parent=None,
        progress: float | None = None, width: int = POSTER_W,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("PosterTile")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setLayoutDirection(Qt.LayoutDirection.LeftToRight)  # see _force_ltr
        self._item = item
        self._poster: QPixmap | None = None
        self._name_full = clean_name(item.name)
        self._meta_full = _meta_line(item)
        self._quality = quality_of(item.name)
        self._rating = _rating_str(getattr(item, "rating", None))
        self._progress = progress
        self._hot = False
        self._pressed = False
        self._glow: QWidget | None = None
        self._pc_key = None
        self._cap_key = None
        self._name_shown = self._meta_shown = ""
        self._card_h = 0
        self.set_tile_width(width)
        loader = _art_loader(logo_loader)
        icon = getattr(item, "icon", None)
        if icon and loader:
            loader(icon, lambda pix, it=item: self._set_poster(pix, it))

    @property
    def item(self):
        return self._item

    # -- state ----------------------------------------------------------- #
    def set_item(self, item) -> None:
        """Swap in a fresh model object for the same title (a category reload
        yields new objects with the same id) without re-rendering art."""
        self._item = item
        rating = _rating_str(getattr(item, "rating", None))
        if rating != self._rating:
            self._rating = rating
            self._pc_key = None
            self.update()
        name, meta = clean_name(item.name), _meta_line(item)
        if (name, meta) != (self._name_full, self._meta_full):
            self._name_full, self._meta_full = name, meta
            self._cap_key = None
            self.update()

    def set_tile_width(self, width: int) -> None:
        card_h = round(width * _POSTER_RATIO)
        height = _tile_height(width)
        if (width, height) != (self.width(), self.height()) or card_h != self._card_h:
            self._card_h = card_h
            self.setFixedSize(width, height)

    def set_progress(self, progress: float | None) -> None:
        if progress != self._progress:
            self._progress = progress
            self._pc_key = None
            self.update()

    def _set_poster(self, pixmap: QPixmap, item=None) -> None:
        # The art arrives asynchronously; this tile may have been deleted
        # (grid evicted) or re-targeted since, so bail if so.
        if not _qt_alive(self) or (
            item is not None and getattr(item, "icon", None) != getattr(self._item, "icon", None)
        ):
            return
        if pixmap is not None and not pixmap.isNull():
            self._poster = pixmap
            self._art_arrived()

    def _set_hot(self, hot: bool) -> None:
        if hot != self._hot:
            self._hot = hot
            self.update()
        self._show_glow(hot)

    def _glow_rect(self) -> QRect:
        return QRect(self.x(), self.y(), self.width(), self._card_h)

    def _show_glow(self, show: bool) -> None:
        host = self.parentWidget()
        if show and host is not None and self.isVisible():
            glow = _hover_glow(host)
            glow.setGeometry(self._glow_rect())
            glow.stackUnder(self)
            glow.show()
            self._glow = glow
        elif self._glow is not None:
            glow, self._glow = self._glow, None
            if _qt_alive(glow) and glow.geometry() == self._glow_rect():
                glow.hide()  # still ours (no other tile took it since)

    # -- events ---------------------------------------------------------- #
    def enterEvent(self, event) -> None:  # noqa: N802
        self._set_hot(True)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._pressed = False
        self._set_hot(False)
        super().leaveEvent(event)

    def hideEvent(self, event) -> None:  # noqa: N802
        # A tile hidden by a search never gets its leaveEvent.
        self._pressed = False
        self._set_hot(False)
        super().hideEvent(event)

    def moveEvent(self, event) -> None:  # noqa: N802
        super().moveEvent(event)
        if self._glow is not None:  # re-laid out while hovered
            self._show_glow(True)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = True
            self._set_hot(True)
            self.update()
            event.accept()  # become the mouse grabber so the release lands here
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            inside = self.rect().contains(event.position().toPoint())
            self._pressed = False
            self.update()
            self._set_hot(inside)
            if inside:
                self.clicked.emit(self._item)
                return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in _ACTIVATE_KEYS and not event.isAutoRepeat():
            event.accept()
            self.clicked.emit(self._item)
            return
        super().keyPressEvent(event)

    def focusInEvent(self, event) -> None:  # noqa: N802
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event) -> None:  # noqa: N802
        super().focusOutEvent(event)
        self.update()

    def event(self, event) -> bool:  # noqa: A003 - Qt override
        if event.type() == QEvent.Type.ToolTip:
            # Full text only when the painted line was elided, and only over
            # that line (the old label pair's behaviour) — computed here, not
            # on every elide.
            self._ensure_caption()
            _nf, name_h, _mf, _mh = _caption_style()
            y = event.pos().y()
            name_top = self._card_h + self._NAME_GAP
            meta_top = name_top + name_h + self._META_GAP
            tip = ""
            if name_top <= y < name_top + name_h and self._name_shown != self._name_full:
                tip = self._name_full
            elif y >= meta_top and self._meta_shown != self._meta_full:
                tip = self._meta_full
            if tip:
                QToolTip.showText(event.globalPos(), tip, self)
            else:
                QToolTip.hideText()
                event.ignore()
            return True
        return super().event(event)

    # -- painting -------------------------------------------------------- #
    def _ensure_caption(self) -> None:
        name_font, _nh, meta_font, _mh = _caption_style()
        key = (self.width(), self._name_full, self._meta_full, name_font.key(), meta_font.key())
        if key != self._cap_key:
            self._cap_key = key
            elide = Qt.TextElideMode.ElideRight
            self._name_shown = QFontMetrics(name_font).elidedText(self._name_full, elide, self.width())
            self._meta_shown = QFontMetrics(meta_font).elidedText(self._meta_full, elide, self.width())

    def _render(self, p: QPainter, rect: QRectF, dpr: float) -> None:
        _render_poster(
            p, rect, dpr, self._poster, self._item.name,
            self._rating, self._progress, self._quality,
        )

    def paintEvent(self, event) -> None:  # noqa: N802
        w, card_h = self.width(), self._card_h
        focus = theme.focus_visible(self)
        p = QPainter(self)
        clip = event.rect()
        if clip.top() < card_h:
            self._blit_art(p, _cached_render(self, self._render, QSize(w, card_h)))
            if self._hot or self._pressed or focus:
                p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                _paint_poster_chrome(
                    p, QRectF(0, 0, w, card_h), self._pressed,
                    theme.ACCENT_HI if focus else theme.ACCENT,
                )
        if clip.bottom() >= card_h:
            self._ensure_caption()
            name_font, name_h, meta_font, meta_h = _caption_style()
            y = card_h + self._NAME_GAP
            p.setFont(name_font)
            hot = self._hot or self._pressed or focus
            p.setPen(QColor(theme.ACCENT_HI if hot else theme.TEXT_HI))
            p.drawText(QRect(0, y, w, name_h), self._TEXT_FLAGS, self._name_shown)
            p.setFont(meta_font)
            p.setPen(QColor(theme.TEXT_DIM))
            p.drawText(
                QRect(0, y + name_h + self._META_GAP, w, meta_h), self._TEXT_FLAGS, self._meta_shown
            )
        p.end()


class _SkeletonTile(QWidget):
    """Loading placeholder with a poster tile's footprint (art box + two
    caption bars) — shown in the grid while a category is being fetched so
    the page never sits blank."""

    def __init__(self, width: int = POSTER_W) -> None:
        super().__init__()
        self.set_tile_width(width)

    def set_tile_width(self, width: int) -> None:
        self.setFixedSize(width, _tile_height(width))

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w = self.width()
        card_h = round(w * _POSTER_RATIO)
        grad = QLinearGradient(0, 0, w, card_h)
        grad.setColorAt(0.0, QColor(theme.RAISED))
        grad.setColorAt(1.0, QColor(theme.CARD))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(grad))
        p.drawRoundedRect(QRectF(0, 0, w, card_h), 12, 12)
        p.setBrush(QColor(theme.CARD))
        p.drawRoundedRect(QRectF(0, card_h + 12, w * 0.72, 11), 5, 5)
        p.drawRoundedRect(QRectF(0, card_h + 30, w * 0.44, 9), 4, 4)
        p.end()


# --------------------------------------------------------------------------- #
class _FeaturedBanner(_CachedArt, QFrame):
    play_requested = Signal(object)
    details_requested = Signal(object)

    def __init__(
        self, eyebrow: str, logo_loader: _LoaderT | None = None,
        play_label: str = "Play", show_details: bool = True,
    ) -> None:
        super().__init__()
        self.setObjectName("FeaturedBanner")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedHeight(232)
        self._loader = _art_loader(logo_loader)
        self._item = None
        self._backdrop: QPixmap | None = None
        self._pc_key = None

        # Explicit absolute-left + LTR: this app's chrome is LTR-only even
        # though provider titles are often Arabic/RTL — without AlignAbsolute
        # a detected-RTL title re-flows to hug the far right of the whole
        # banner instead of staying in this left content column.
        _left = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignAbsolute
        self._eyebrow = QLabel(eyebrow)
        self._eyebrow.setObjectName("FeaturedEyebrow")
        self._eyebrow.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self._eyebrow.setAlignment(_left)
        theme.track(self._eyebrow, 2)
        self._title = _FitTitle(2)
        self._title.setObjectName("FeaturedTitle")
        self._title.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self._title.setAlignment(_left)
        self._title.setMaximumWidth(560)
        theme.track(self._title, -0.8)
        # Meta row: star+rating / year / genre as separate segments (mixed
        # mono/plain fonts+colors, see ``_meta_label``) rather than one baked
        # string — matches the design's inline flex-span composition.
        self._meta_row = QHBoxLayout()
        self._meta_row.setContentsMargins(0, 0, 0, 0)
        self._meta_row.setSpacing(10)
        self._meta_host = QWidget()
        self._meta_host.setLayout(self._meta_row)
        # White "Play" pill (design: solid #fff/#0A0C14, distinct from the
        # violet-gradient HeroResume used by the Movie/Series *detail* pages).
        self._play = QPushButton(f"  {play_label}")
        self._play.setObjectName("WatchBtn")
        self._play.setIcon(osd_icon("play", theme.WHITE, 14))
        self._play.setCursor(Qt.CursorShape.PointingHandCursor)
        self._play.clicked.connect(lambda: self._item and self.play_requested.emit(self._item))
        self._details = QPushButton("  Details")
        self._details.setObjectName("FeaturedDetailsBtn")
        self._details.setIcon(nav_icon("info", theme.WHITE, 14))
        self._details.setCursor(Qt.CursorShape.PointingHandCursor)
        self._details.clicked.connect(
            lambda: self._item and self.details_requested.emit(self._item)
        )
        self._details.setVisible(show_details)
        self._show_details = show_details
        btns = QHBoxLayout()
        btns.setSpacing(10)
        btns.addWidget(self._play)
        btns.addWidget(self._details)
        btns.addStretch(1)

        col = QVBoxLayout(self)
        col.setContentsMargins(_SECTION_PAD, 30, _SECTION_PAD, 30)
        col.setSpacing(0)
        col.addStretch(1)
        col.addWidget(self._eyebrow)
        col.addSpacing(9)
        col.addWidget(self._title)
        col.addSpacing(10)
        col.addWidget(self._meta_host)
        col.addSpacing(18)
        col.addLayout(btns)
        self.set_item(None)

    def item(self):
        return self._item

    def set_item(self, item) -> None:
        if item is not None and self._item is not None and item.id == self._item.id \
                and getattr(item, "icon", None) == getattr(self._item, "icon", None):
            self._item = item  # same title reloaded — keep art, no refetch
            return
        self._item = item
        self._backdrop = None
        self._pc_key = None
        self._title.setText(clean_name(item.name) if item else "")
        for w in (self._eyebrow, self._title, self._meta_host, self._play):
            w.setVisible(item is not None)
        self._details.setVisible(item is not None and self._show_details)
        self._fill_meta(item)
        if item is not None and getattr(item, "icon", None) and self._loader:
            # Tie the callback to THIS item: a slow fetch for the previous
            # featured title must not paint its art under the new title.
            self._loader(item.icon, lambda pix, it=item: self._set_backdrop(pix, it))
        self.update()

    def _set_backdrop(self, pixmap: QPixmap, item=None) -> None:
        if not _qt_alive(self) or (item is not None and item is not self._item):
            return
        if pixmap is not None and not pixmap.isNull():
            self._backdrop = pixmap
            self._art_arrived()  # cross-fade from the stand-in art

    def _fill_meta(self, item) -> None:
        """Rebuild the meta row's segments (rating · year · genre) — matches
        the design's ``★ rating   year   ·   genre`` gap-10 flex row: a dot
        only *between* segments that are actually present, not a fixed dot
        count, since Movie/Series items don't always carry every field."""
        _clear_layout(self._meta_row)
        if item is None:
            return
        segments: list[QWidget] = []
        rating = _rating_str(getattr(item, "rating", None))
        if rating:
            segments.append(
                _rating_cluster(rating, 13, theme.mono(12, QFont.Weight.DemiBold), None)
            )
        year = getattr(item, "year", None)
        if year:
            segments.append(_meta_label(str(year), "MetaMono", theme.mono(12, QFont.Weight.Medium)))
        gen = getattr(item, "genre", None) or getattr(item, "category", None)
        if gen and clean_name(gen):
            segments.append(_meta_label(clean_name(gen), "FeaturedMeta"))
        quality = quality_of(item.name)
        if quality:
            chip = QLabel("4K" if quality == "4k" else "HD")
            chip.setObjectName("DetailQualityChip")
            chip.setProperty("tone", "uhd" if quality == "4k" else "hd")
            chip.setFont(theme.mono(9, QFont.Weight.Bold))
            segments.append(chip)
        for i, seg in enumerate(segments):
            if i and not (seg.objectName() == "DetailQualityChip"):
                self._meta_row.addWidget(_meta_dot())
            self._meta_row.addWidget(seg, 0, Qt.AlignmentFlag.AlignVCenter)
        self._meta_row.addStretch(1)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._pc_key = None  # re-render at the new size on next paint

    def _render(self, p: QPainter, rect: QRectF, dpr: float) -> None:
        art = self._backdrop
        if art is None and self._item is not None:
            art = poster_pixmap(self._item.name)  # designed stand-in for a missing cover
        _paint_hero_backdrop(p, rect, art, dpr, poster_inset=True)

    def paintEvent(self, event) -> None:  # noqa: N802
        # Full-bleed, edge-to-edge — no border/rounding, matching the design's
        # moviesBrowse()/seriesBrowse() hero (unlike a floating card).
        p = QPainter(self)
        self._blit_art(p, _cached_render(self, self._render))
        p.end()


# --------------------------------------------------------------------------- #
class _GutterBar(QScrollBar):
    """The library page's vertical scrollbar, shown ALWAYS so the header,
    chip rail and grid never jump sideways by its width when a search or a
    short category stops the page from overflowing (S9). With nothing to
    scroll it paints nothing (the QSS track is transparent, but the handle
    would fill the whole groove), so the idle gutter is invisible."""

    def paintEvent(self, event) -> None:  # noqa: N802
        if self.maximum() > self.minimum():
            super().paintEvent(event)


class MediaLibrary(QWidget):
    """Featured banner + genre chips + responsive poster grid (movies or series).

    States: *loading* (skeleton tiles, "Loading…" count) until ``set_items``
    arrives; *ready* (grid, or an explanatory empty/no-results panel); and
    *error* via ``set_load_error``. The count label is never blank.

    The grid never builds a page of tiles in one go: ``_show_items`` reuses
    pooled tiles, creates the missing ones for the viewport immediately and
    the rest ``_BUILD_BATCH`` per event-loop turn (``_build_step``), so a
    category load, "Show more", a search or a sort never freezes the window.
    A newer view cancels an unfinished build (generation counter)."""

    item_chosen = Signal(object)
    category_chosen = Signal(object)  # category id, or None for "All"
    play_requested = Signal(object)

    def __init__(
        self,
        eyebrow: str,
        logo_loader: _LoaderT | None = None,
        title: str = "Browse",
        kind: str = "movie",
        play_label: str = "Play",
        show_details: bool = True,
    ) -> None:
        super().__init__()
        self.setObjectName("DashContent")
        self._loader = _art_loader(logo_loader)
        self._title_text = title
        self._noun = title.lower()
        self._kind = kind
        self._progress_lookup: ProgressLookup | None = None
        self._all_items: list = []
        self._order: list[int] = []          # indices into _all_items, sorted
        self._keys: list[str] | None = None  # lazy lowercase search keys
        self._items: list = []               # current (sorted+filtered) view
        self._limit = MAX_CARDS
        self._tiles: dict[tuple, PosterTile] = {}  # reusable, keyed by (id, name, nth copy)
        # Grid cells in order; None = a tile still queued by the build.
        self._shown: list[QWidget | None] = []
        self._placed_geom: tuple | None = None  # (cols, tile width) _shown was placed at
        self._build_gen = 0                     # bumps on every new view: cancels old builds
        self._build_queue: list[tuple] = []     # (cell, key, item), next one LAST
        self._skeletons: list[_SkeletonTile] = []
        self._grid_rows = 0  # rows given a minimum height by _place
        self._cols = 0
        self._tile_w = POSTER_W
        self._state = "loading"
        self._requested_cat = None
        self._sort_key = "added" if kind == "movie" else "default"
        self._autoload_pending = False

        self._banner = _FeaturedBanner(eyebrow, self._loader, play_label, show_details)
        self._banner.play_requested.connect(self.play_requested)
        self._banner.details_requested.connect(self.item_chosen)

        self._chip_row = QHBoxLayout()
        self._chip_row.setContentsMargins(0, 0, 0, 0)
        self._chip_row.setSpacing(8)
        self._chip_group = QButtonGroup(self)
        self._chip_group.setExclusive(True)
        chip_host = QWidget()
        chip_host.setObjectName("DashContent")
        chip_host.setLayout(self._chip_row)
        self._chip_host = chip_host
        # Genre chips can be many and long (provider category names); a single
        # row would crush them to nothing. Scroll horizontally so each keeps its
        # natural width, matching the redesign's chip rail — no scrollbar: hover
        # paddles + an edge fade (V6), Tab moves through the chips themselves.
        self._chip_scroll = _HScroll()
        self._chip_scroll.setObjectName("ChipScroll")
        self._chip_scroll.setWidgetResizable(True)
        self._chip_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._chip_scroll.setFixedHeight(40)
        self._chip_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._chip_scroll.setWidget(chip_host)
        _rail_chrome(self._chip_scroll)

        self._grid = QGridLayout()
        self._grid.setHorizontalSpacing(_GRID_HGAP)
        # Row gap is part of each row's pinned minimum height (see _place),
        # not layout spacing: empty rows get no spacing in a QGridLayout.
        self._grid.setVerticalSpacing(0)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        grid_host = QWidget()
        grid_host.setLayout(self._grid)
        self._grid_host = grid_host

        head_row = QHBoxLayout()
        head_row.setSpacing(10)
        title_lbl = QLabel(self._title_text)
        title_lbl.setObjectName("LibraryTitle")
        self._count = QLabel("Loading…")
        self._count.setObjectName("LibraryCount")
        self._count.setFont(theme.mono(10, QFont.Weight.Medium))
        head_row.addWidget(title_lbl, 0, Qt.AlignmentFlag.AlignBaseline)
        head_row.addWidget(self._count, 0, Qt.AlignmentFlag.AlignBaseline)
        head_row.addStretch(1)
        # Library search: filters the whole loaded list (not just the visible
        # page of cards). Debounced; filtering is a substring test over
        # precomputed keys and the grid reuses its tiles, so it stays snappy
        # on 40k-title catalogues. Fixed width: the box must not breathe with
        # the count label's text (S9).
        self._search = QLineEdit()
        self._search.setObjectName("LibrarySearch")
        self._search.setPlaceholderText(f"Search {self._noun}…")
        self._search.setClearButtonEnabled(True)
        self._search.setFixedWidth(220)
        self._search.addAction(
            nav_icon("search", theme.TEXT_DIM, 14),
            QLineEdit.ActionPosition.LeadingPosition,
        )
        self._search_glow = theme.FocusGlow(self._search) if hasattr(theme, "FocusGlow") else None
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(220)
        self._search_timer.timeout.connect(self._apply_view)
        self._search.textChanged.connect(lambda _t: self._search_timer.start())
        self._search.returnPressed.connect(self._apply_view)
        head_row.addWidget(self._search)
        # Real sort control (client-side — the provider API has no sort).
        self._sort_btn = QPushButton()
        self._sort_btn.setObjectName("LibrarySortBtn")
        self._sort_btn.setIcon(nav_icon("sort", theme.TEXT_DIM, 14))
        self._sort_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._sort_btn.setToolTip("Sort titles")
        self._sort_menu = QMenu(self._sort_btn)
        group = QActionGroup(self._sort_menu)
        group.setExclusive(True)
        self._sort_actions = {}
        options = [("added", "Recently added")] if kind == "movie" else []
        options += [
            ("rating", "Top rated"),
            ("year", "Newest releases"),
            ("name", "Title A–Z"),
            ("default", "Provider order"),
        ]
        for key, label in options:
            act = self._sort_menu.addAction(label)
            act.setCheckable(True)
            act.setChecked(key == self._sort_key)
            act.triggered.connect(lambda _=False, k=key: self._set_sort(k))
            group.addAction(act)
            self._sort_actions[key] = act
        self._sort_btn.setText(f"  {self._sort_actions[self._sort_key].text()}")
        self._sort_btn.clicked.connect(
            lambda: self._sort_menu.exec(
                self._sort_btn.mapToGlobal(self._sort_btn.rect().bottomLeft())
            )
        )
        head_row.addWidget(self._sort_btn)

        # Empty / no-results / error state in place of the grid (the page must
        # never be a silent void) — the app's one EmptyState composition (V13).
        self._empty = widgets.EmptyState(None, "", "", None)
        self._empty.action_clicked.connect(self._on_empty_action)
        self._empty_action = None
        self._empty.setVisible(False)

        # "Show more" — the grid shows MAX_CARDS at a time; this (and simply
        # scrolling to the bottom) reveals the next page.
        self._more_btn = QPushButton("")
        self._more_btn.setObjectName("LibraryMoreBtn")
        self._more_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._more_btn.clicked.connect(self._show_more)
        self._more_btn.setVisible(False)

        # The library section (header/chips/grid) sits on the page gutter
        # (theme.PAGE_GUTTER, shared by every sidebar page); the banner above
        # stays full-bleed (its text column uses the same gutter).
        section = QVBoxLayout()
        section.setContentsMargins(_SECTION_PAD, 22, _SECTION_PAD, 28)
        section.setSpacing(0)
        section.addLayout(head_row)
        section.addSpacing(12)
        section.addWidget(self._chip_scroll)
        section.addSpacing(16)
        section.addWidget(grid_host)
        section.addWidget(self._empty)
        section.addSpacing(24)
        section.addWidget(self._more_btn, 0, Qt.AlignmentFlag.AlignHCenter)
        section.addStretch(1)

        body = QVBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addWidget(self._banner)
        body.addLayout(section)
        inner = QWidget()
        inner.setObjectName("DashContent")
        inner.setLayout(body)

        self._scroll = QScrollArea()
        self._scroll.setObjectName("DashScroll")
        self._scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # layout only, never a Tab stop
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setVerticalScrollBar(_GutterBar(Qt.Orientation.Vertical))
        self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self._scroll.setWidget(inner)
        self._scroll.viewport().installEventFilter(self)
        self._scroll.verticalScrollBar().valueChanged.connect(self._maybe_autoload)
        motion.install_smooth_scroll(self._scroll)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(self._scroll)
        self.set_loading()

    # ------------------------------------------------------------------ #
    #  Public API
    # ------------------------------------------------------------------ #
    def set_progress_lookup(self, fn: ProgressLookup | None) -> None:
        self._progress_lookup = fn
        self.refresh_progress()

    def refresh_progress(self) -> None:
        """Re-query progress for the visible tiles (cheap dict lookups)."""
        for w in self._shown:
            if isinstance(w, PosterTile):
                w.set_progress(self._progress_for(w.item))

    def set_categories(self, categories) -> None:
        _clear_layout(self._chip_row)
        for b in self._chip_group.buttons():
            self._chip_group.removeButton(b)
        defs = [("All", None)] + [(c.name, c.id) for c in categories]
        total = 0
        for label, cid in defs:
            chip = QPushButton(clean_name(label) or label)
            chip.setObjectName("GenreChip")
            chip.setCheckable(True)
            chip.setCursor(Qt.CursorShape.PointingHandCursor)
            chip.setChecked(cid == self._requested_cat)
            chip.setProperty("cat", cid)
            chip.ensurePolished()  # apply the QSS font/padding before measuring
            w = chip.sizeHint().width()
            chip.setFixedWidth(w)   # never let the row crush the label
            total += w + self._chip_row.spacing()
            chip.clicked.connect(lambda _=False, c=cid: self._choose_category(c))
            self._chip_group.addButton(chip)
            self._chip_row.addWidget(chip)
        self._chip_row.addStretch(1)
        # Force the row to keep its full width so the scroll area scrolls
        # horizontally instead of compressing the chips into the viewport.
        self._chip_host.setMinimumWidth(total + 8)
        self._fix_tab_order()

    def set_loading(self) -> None:
        """Show the loading state (skeleton grid) until ``set_items``."""
        self._state = "loading"
        self._cancel_build()
        self._count.setText("Loading…")
        self._empty.setVisible(False)
        self._more_btn.setVisible(False)
        self._place_skeletons()

    def set_load_error(self, message: str = "") -> None:
        """The fetch for the current category failed — show a retry panel
        instead of pretending the category is empty."""
        self._state = "error"
        self._cancel_build()
        self._count.setText("Unavailable")
        self._place([])
        self._more_btn.setVisible(False)
        self._show_empty(
            "info",
            f"Couldn't load {self._noun}",
            message or "The provider didn't answer. Check your connection and try again.",
            "Try again", "retry",
        )

    def set_items(self, items, category=_ANY) -> None:
        """Show ``items``. Pass ``category`` (the id the fetch was for, None
        for All) to have a late answer for a previously-clicked genre chip
        dropped instead of overwriting the newer selection."""
        if category is not _ANY and category != self._requested_cat:
            return
        self._state = "ready"
        self._all_items = list(items)
        self._keys = None
        self._limit = MAX_CARDS
        if self._all_items:
            # Prefer a title that actually has artwork for the hero.
            featured = max(
                self._all_items,
                key=lambda m: (bool(getattr(m, "icon", None)), _num(getattr(m, "rating", 0))),
            )
            self._banner.set_item(featured)
        else:
            self._banner.set_item(None)
        # A fresh item list means a fresh context (category switch / reload):
        # clear any stale query without re-triggering the debounce timer.
        self._search.blockSignals(True)
        self._search.clear()
        self._search.blockSignals(False)
        # Back to the top FIRST, so the build's first batch is the screenful
        # the user is about to see (the stale view is dropped first so this
        # scroll can't trigger an autoload of the OLD list).
        self._items = []
        self._scroll.verticalScrollBar().setValue(0)
        self._resort()
        self._apply_view()

    # ------------------------------------------------------------------ #
    #  Category / sort / search
    # ------------------------------------------------------------------ #
    def _choose_category(self, cid) -> None:
        self._requested_cat = cid
        self.set_loading()
        self.category_chosen.emit(cid)

    def _set_sort(self, key: str) -> None:
        if key == self._sort_key:
            return
        self._sort_key = key
        self._sort_btn.setText(f"  {self._sort_actions[key].text()}")
        self._resort()
        self._limit = MAX_CARDS
        self._apply_view()

    def _resort(self) -> None:
        items = self._all_items
        idx = list(range(len(items)))
        key = self._sort_key
        if key == "added":
            idx.sort(key=lambda i: -_num(getattr(items[i], "added", 0)))
        elif key == "rating":
            idx.sort(key=lambda i: -_num(getattr(items[i], "rating", 0)))
        elif key == "year":
            idx.sort(key=lambda i: -_num(str(getattr(items[i], "year", "") or "")[:4]))
        elif key == "name":
            idx.sort(key=lambda i: clean_name(items[i].name).casefold())
        self._order = idx

    def _apply_view(self) -> None:
        """Filter the sorted full list by the search text (display-name
        match, same clean_name() normalization the cards show) and show it."""
        if self._state != "ready":
            return
        query = self._search.text().strip().lower()
        items = self._all_items
        if query:
            if self._keys is None:
                self._keys = [clean_name(it.name).lower() for it in items]
            keys = self._keys
            self._items = [items[i] for i in self._order if query in keys[i]]
        else:
            self._items = [items[i] for i in self._order]
        self._limit = MAX_CARDS
        self._show_items()

    def _show_more(self) -> None:
        if self._limit < len(self._items):
            self._limit += MAX_CARDS
            self._show_items()

    def _maybe_autoload(self, value: int) -> None:
        bar = self._scroll.verticalScrollBar()
        if (
            self._state == "ready" and self._limit < len(self._items)
            and bar.maximum() > 0 and value >= bar.maximum() - 480
            and not self._autoload_pending
            and not self._build_queue  # the current page is still filling in
        ):
            self._autoload_pending = True
            QTimer.singleShot(0, self._autoload)

    def _autoload(self) -> None:
        self._autoload_pending = False
        self._show_more()

    # ------------------------------------------------------------------ #
    #  Grid
    # ------------------------------------------------------------------ #
    def _progress_for(self, item) -> float | None:
        return _safe_progress(self._progress_lookup, self._kind, getattr(item, "id", None))

    def _show_items(self) -> None:
        """Show the first ``_limit`` items of the view. Pooled tiles are
        reused in place (a "Show more" leaves the first page untouched);
        missing ones are queued, visible cells first, and built by
        ``_build_step`` — the viewport's share right now, the rest in
        batches on the following event-loop turns."""
        visible = self._items[: self._limit]
        cells: list[QWidget | None] = []
        missing: list[tuple] = []
        seen: dict[tuple, int] = {}
        for i, it in enumerate(visible):
            # Providers sometimes list a title twice; each copy needs its own
            # tile (one widget can only sit in one grid cell).
            base = (getattr(it, "id", None), it.name)
            n = seen.get(base, 0)
            seen[base] = n + 1
            key = base + (n,)
            tile = self._tiles.get(key)
            if tile is None or not _qt_alive(tile):
                cells.append(None)
                missing.append((i, key, it))
            else:
                tile.set_item(it)
                tile.set_progress(self._progress_for(it))
                cells.append(tile)
        self._build_gen += 1
        self._update_chrome()  # first: the "Show more" / empty-state toggle resizes the page too
        self._place(cells)
        # Viewport cells first (stable sort keeps grid order within each
        # group); stored reversed so the build pops from the end in O(1).
        first, last = self._visible_cells()
        missing.sort(key=lambda m: not first <= m[0] < last)
        now = sum(1 for m in missing if first <= m[0] < last)
        self._build_queue = missing[::-1]
        self._build_step(self._build_gen, max(now, 1))

    def _visible_cells(self) -> tuple[int, int]:
        """[first, last) grid cell indices inside the viewport (plus a row
        of look-ahead below it) at the current scroll position."""
        cols = max(1, self._cols)
        pitch = _tile_height(self._tile_w) + _GRID_VGAP
        top = self._scroll.verticalScrollBar().value() - self._grid_host.y()
        row0 = max(0, top // pitch)
        rows = self._scroll.viewport().height() // pitch + 2
        return row0 * cols, (row0 + rows) * cols

    def _build_step(self, gen: int, count: int = _BUILD_BATCH) -> None:
        """Create up to ``count`` queued tiles (stopping early past
        ``_BUILD_BUDGET_S``) and slot them into their cells; re-queue itself
        for the next event-loop turn until the page is complete. A newer
        ``_show_items`` / loading / error state bumps ``_build_gen`` and this
        chain simply stops."""
        if gen != self._build_gen or not _qt_alive(self):
            return
        queue = self._build_queue
        cols = max(1, self._cols)
        deadline = time.perf_counter() + _BUILD_BUDGET_S
        made = 0
        while queue and made < count:
            cell, key, it = queue.pop()
            if cell >= len(self._shown) or self._shown[cell] is not None:
                continue
            tile = self._tiles.get(key)
            if tile is None or not _qt_alive(tile):
                tile = PosterTile(
                    it, self._loader, parent=self._grid_host,
                    progress=self._progress_for(it), width=self._tile_w,
                )
                tile.clicked.connect(self.item_chosen)
                self._tiles[key] = tile
            tile.set_tile_width(self._tile_w)
            self._shown[cell] = tile
            self._grid.addWidget(tile, cell // cols, cell % cols, _CELL_ALIGN)
            tile.show()
            made += 1
            if count == _BUILD_BATCH and time.perf_counter() > deadline:
                break
        if queue:
            QTimer.singleShot(0, lambda g=gen: self._build_step(g))
            return
        self._evict({id(w) for w in self._shown if w is not None})
        self._fix_tab_order()

    def _cancel_build(self) -> None:
        self._build_gen += 1
        self._build_queue = []

    def _place(self, cells: list) -> None:
        """Slot ``cells`` into the grid by index (None = a cell whose tile is
        still queued). Widgets already sitting in the right cell at the same
        column geometry are left alone — no remove/re-add/show churn for the
        first page on "Show more" or for unchanged results."""
        self._fit_columns()
        geom = (self._cols, self._tile_w)
        full = geom != self._placed_geom
        old = self._shown
        keep = {id(w) for w in cells if w is not None}
        grid = self._grid
        for i, w in enumerate(old):
            if w is None or (not full and i < len(cells) and cells[i] is w):
                continue
            grid.removeWidget(w)
            if id(w) not in keep:
                w.hide()
        cols = max(1, self._cols)
        for i, w in enumerate(cells):
            if w is None or (not full and i < len(old) and old[i] is w):
                continue
            w.set_tile_width(self._tile_w)
            grid.addWidget(w, i // cols, i % cols, _CELL_ALIGN)
            if w.isHidden():
                w.show()
        self._shown = list(cells)
        self._placed_geom = geom
        # Pin every row of the page to its final height up front — rows still
        # waiting for their tiles included — so batches only fill cells:
        # nothing reflows, and the page has its full scroll height at once.
        rows = math.ceil(len(cells) / cols)
        tile_h = _tile_height(self._tile_w)
        for r in range(max(rows, self._grid_rows)):
            if r < rows:
                grid.setRowMinimumHeight(r, tile_h + (_GRID_VGAP if r < rows - 1 else 0))
            else:
                grid.setRowMinimumHeight(r, 0)
        self._grid_rows = rows
        self._grid_host.setVisible(bool(cells))
        self._sync_layout()

    def _sync_layout(self) -> None:
        """Apply a changed grid size up the chain (grid -> page -> scroll
        area) NOW instead of over the next few event-loop turns, during which
        Qt squeezes the rows into the old height — tiles would be painted at
        overlapping interim positions, then jump."""
        self._grid.activate()
        page = self._scroll.widget()
        if page is not None and page.layout() is not None:
            page.layout().activate()
        QApplication.sendPostedEvents(self._scroll.viewport(), QEvent.Type.LayoutRequest.value)

    def _skeleton_count(self) -> int:
        """Whole rows of skeletons that fill the viewport (at least two), so
        the loading grid never ends in a ragged half row (V13)."""
        cols = max(1, self._cols)
        pitch = _tile_height(self._tile_w) + _GRID_VGAP
        rows = max(2, math.ceil(self._scroll.viewport().height() / pitch))
        return cols * rows

    def _place_skeletons(self) -> None:
        self._fit_columns()
        want = self._skeleton_count()
        while len(self._skeletons) < want:
            sk = _SkeletonTile(self._tile_w)
            sk.setParent(self._grid_host)
            self._skeletons.append(sk)
        self._place(self._skeletons[:want])

    def _evict(self, keep_ids: set[int]) -> None:
        """Bound the tile pool: once it holds far more than is on screen,
        delete the hidden ones (their posters stay in the host's cache)."""
        if len(self._tiles) <= max(3 * MAX_CARDS, 2 * len(keep_ids)):
            return
        for key, tile in list(self._tiles.items()):
            if id(tile) not in keep_ids:
                del self._tiles[key]
                tile.setParent(None)
                tile.deleteLater()

    def _fix_tab_order(self) -> None:
        """Tab walks the page in visual order — banner buttons, search, sort,
        genre chips, posters row by row, "Show more" — instead of the order
        widgets happened to be created in (rebuilt chips / grid tiles would
        otherwise sit at the END of the focus chain, S10)."""
        chain: list[QWidget] = [
            self._banner._play, self._banner._details, self._search, self._sort_btn,
        ]
        chain += self._chip_group.buttons()
        chain += [w for w in self._shown if isinstance(w, PosterTile)]
        chain.append(self._more_btn)
        for a, b in zip(chain, chain[1:]):
            QWidget.setTabOrder(a, b)

    def _update_chrome(self) -> None:
        n, total = len(self._items), len(self._all_items)
        query = self._search.text().strip()
        noun = self._noun if total != 1 else {"movies": "movie"}.get(self._noun, self._noun)
        if query:
            self._count.setText(f"{n:,} of {total:,} {self._noun}")
        else:
            self._count.setText(f"{total:,} {noun}")
        remaining = n - min(n, self._limit)
        self._more_btn.setVisible(remaining > 0)
        if remaining > 0:
            self._more_btn.setText(
                f"Show {min(MAX_CARDS, remaining):,} more   ·   {remaining:,} not shown"
            )
        if n:
            self._empty.setVisible(False)
        elif query:
            self._show_empty(
                "search", f"No results for “{query}”",
                f"Nothing in {self._noun} here matches that title. "
                "Check the spelling or try fewer words.",
                "Clear search", "clear",
            )
        elif self._requested_cat is not None:
            self._show_empty(
                self._kind if self._kind == "series" else "movie",
                "Nothing in this category",
                "The provider hasn't listed any titles here yet. Try another genre.",
                f"Show all {self._noun}", "all",
            )
        else:
            self._show_empty(
                self._kind if self._kind == "series" else "movie",
                f"No {self._noun} available",
                f"This provider doesn't list any {self._noun} for your account.",
                "Reload", "retry",
            )

    def _show_empty(self, icon: str, title: str, hint: str, action: str, key: str) -> None:
        self._empty.set_content(icon, title, hint, action)
        self._empty_action = key
        self._empty.setVisible(True)

    def _on_empty_action(self) -> None:
        action = self._empty_action
        if action == "clear":
            self._search.clear()
            self._apply_view()
        elif action == "all":
            for b in self._chip_group.buttons():
                if b.property("cat") is None:
                    b.setChecked(True)
            self._choose_category(None)
        elif action == "retry":
            self._choose_category(self._requested_cat)

    def _fit_columns(self) -> bool:
        """Justified grid: as many columns as fit at the minimum tile width,
        then widen tiles (capped) so the row spans the section exactly."""
        avail = self._scroll.viewport().width() - 2 * _SECTION_PAD
        avail = max(_TILE_MIN_W, avail)
        cols = max(1, (avail + _GRID_HGAP) // (_TILE_MIN_W + _GRID_HGAP))
        width = (avail - _GRID_HGAP * (cols - 1)) // cols
        while width > _TILE_MAX_W:
            nxt = (avail - _GRID_HGAP * cols) // (cols + 1)
            if nxt < _TILE_MIN_W:
                width = _TILE_MAX_W
                break
            cols, width = cols + 1, nxt
        width = int(width)
        changed = cols != self._cols or width != self._tile_w
        self._cols, self._tile_w = int(cols), width
        return changed

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is self._scroll.viewport() and event.type() == QEvent.Type.Resize:
            if self._state == "loading":
                self._place_skeletons()  # recount whole rows for the new size
            elif self._fit_columns() and self._shown:
                self._place(list(self._shown))
        return super().eventFilter(obj, event)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.refresh_progress()


def _num(value) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


# --------------------------------------------------------------------------- #
class _DetailBackdrop(_CachedArt, QFrame):
    """Full-bleed hero panel behind a Movie/Series detail page's poster+info
    column — the same gradient/stripe/glow/scrim treatment as
    ``_FeaturedBanner``, just a different fixed height per screen (452 for a
    movie, 340 for a series) and reusing the item's own art as the backdrop
    image, matching the design's ``movieDetail()``/``seriesDetail()``."""

    def __init__(self, height: int, logo_loader: _LoaderT | None = None) -> None:
        super().__init__()
        self.setObjectName("DetailBackdrop")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        # A floor, not a fixed height: a long synopsis/title grows the hero
        # instead of being clipped by it (the art re-renders at the new size).
        self.setMinimumHeight(height)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        self._loader = _art_loader(logo_loader)
        self._backdrop: QPixmap | None = None
        self._source: str | None = None
        self._pc_key = None
        self.body = QVBoxLayout(self)

    def set_source(self, icon: str | None) -> None:
        if icon == self._source and self._backdrop is not None:
            return  # same art (detail re-filled with richer info) — keep it
        self._source = icon
        self._backdrop = None
        self._pc_key = None
        self.update()
        if icon and self._loader:
            self._loader(icon, lambda pix, u=icon: self._set_backdrop(pix, u), _ART_PRIORITY)

    def set_pixmap(self, pixmap: QPixmap | None, source: str | None) -> None:
        """Share art the page already has (the poster fetch) — no refetch."""
        self._set_backdrop(pixmap, source)

    def _set_backdrop(self, pixmap: QPixmap, source=None) -> None:
        if not _qt_alive(self) or source != self._source:
            return  # a late answer for a previously-opened title
        if pixmap is not None and not pixmap.isNull() and pixmap is not self._backdrop:
            self._backdrop = pixmap
            self._art_arrived()  # cross-fade from the gradient stand-in

    def _render(self, p: QPainter, rect: QRectF, dpr: float) -> None:
        _paint_hero_backdrop(p, rect, self._backdrop, dpr)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        self._blit_art(p, _cached_render(self, self._render))
        p.end()


class _DetailPoster(_CachedArt, QWidget):
    """The detail page's sharp poster: real art or the gradient+call-sign
    block (with the same stripe/glow as grid posters), plus a resume bar.
    Painted into a cached DPR-aware pixmap like ``PosterCard``."""

    def __init__(self, width: int, height: int) -> None:
        super().__init__()
        self.setObjectName("DetailPoster")
        self.setFixedSize(width, height)
        self._name = ""
        self._pixmap: QPixmap | None = None
        self._progress: float | None = None
        self._pc_key = None
        theme.add_shadow(self, blur=40, y=18, alpha=128)

    def set_title(self, name: str) -> None:
        if name != self._name:
            self._name = name
            self._pixmap = None
            self._pc_key = None
            self.update()

    def set_pixmap(self, pixmap: QPixmap | None) -> None:
        if pixmap is not None and not pixmap.isNull() and pixmap is not self._pixmap:
            self._pixmap = pixmap
            self._art_arrived()  # cross-fade from the generative stand-in

    def set_progress(self, progress: float | None) -> None:
        if progress != self._progress:
            self._progress = progress
            self._pc_key = None
            self.update()

    def _render(self, p: QPainter, rect: QRectF, dpr: float) -> None:
        path = QPainterPath()
        path.addRoundedRect(rect, 14, 14)
        p.save()
        p.setClipPath(path)
        if self._pixmap is not None:
            _draw_cover(p, rect, self._pixmap, dpr)
        else:
            paint_poster_art(p, rect, self._name)
        if self._progress:
            h = rect.height()
            p.fillRect(QRectF(0, h - 5, rect.width(), 5), _tinted(theme.WHITE, 51))
            p.fillRect(QRectF(0, h - 5, rect.width() * self._progress, 5), QColor(theme.ACCENT))
        p.restore()
        p.setPen(QPen(_tinted(theme.WHITE, 26), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), 14, 14)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        self._blit_art(p, _cached_render(self, self._render))
        p.end()


def _avatar_pixmap(text: str, size: int, dpr: float = 1.0) -> QPixmap:
    """Neutral (not per-name hue) circular avatar for cast initials — the
    design's cast avatars are a fixed dark gradient, unlike the colourful
    per-title art used everywhere else in this file."""
    pm = QPixmap(round(size * dpr), round(size * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    rect = QRectF(0.5, 0.5, size - 1, size - 1)
    grad = QLinearGradient(rect.topLeft(), rect.bottomRight())
    grad.setColorAt(0.0, QColor(theme.TOGGLE_OFF))
    grad.setColorAt(1.0, QColor(theme.CARD))
    p.setBrush(QBrush(grad))
    p.setPen(QPen(_tinted(theme.WHITE, 26), 1))
    p.drawEllipse(rect)
    font = QFont(theme.UI_FONT, max(9, int(size * 0.24)))
    font.setWeight(QFont.Weight.Bold)
    p.setFont(font)
    p.setPen(QColor(theme.TEXT))
    p.drawText(rect, int(Qt.AlignmentFlag.AlignCenter), text)
    p.end()
    return pm


def _split_genres(text: str, limit: int = 4) -> list[str]:
    if not text:
        return []
    parts = [g.strip() for g in clean_name(text).replace("/", ",").split(",")]
    return [g for g in parts if g][:limit]


def _hero_button(label: str, icon, object_name: str, size: str | None = None) -> QPushButton:
    btn = QPushButton(label)
    btn.setObjectName(object_name)
    btn.setIcon(icon)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    if size:
        # HeroResume padding variants ([variant="detail"] 13x30, [variant="series"]
        # 12x26) — distinct from the default 14x30 used elsewhere.
        btn.setProperty("variant", size)  # not "size": that is QWidget's own QSize property
        _repolish(btn)
    return btn


def _rail(spacing: int, center_y: int | None = None) -> tuple[QHBoxLayout, _HScroll]:
    """A horizontal carousel row (cast / "More like this") that can never
    force the whole page wider than the window — no scrollbar; hover paddles
    + edge fade (``_rail_chrome``, paddles centred on ``center_y``)."""
    row = QHBoxLayout()
    row.setContentsMargins(0, 0, 0, 6)
    row.setSpacing(spacing)
    host = QWidget()
    host.setObjectName("RowInner")
    host.setLayout(row)
    scroll = _HScroll()
    scroll.setObjectName("RowScroll")
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    scroll.setWidget(host)
    _rail_chrome(scroll, center_y)
    return row, scroll


def _page_scroll(inner: QWidget) -> QScrollArea:
    """A detail page's vertical scroller: layout only (never a Tab stop —
    its buttons/tiles are, and Tab scrolls them into view), eased wheel."""
    scroll = QScrollArea()
    scroll.setObjectName("DashScroll")
    scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    scroll.setWidget(inner)
    motion.install_smooth_scroll(scroll)
    return scroll


class MovieDetail(QWidget):
    play_requested = Signal(object)
    item_chosen = Signal(object)
    back_requested = Signal()
    download_requested = Signal(object)  # movie

    def __init__(self, logo_loader: _LoaderT | None = None) -> None:
        super().__init__()
        self.setObjectName("DashContent")
        self._loader = _art_loader(logo_loader)
        self._movie = None
        self._more_ids: list = []
        self._progress_lookup: ProgressLookup | None = None

        self._backdrop = _DetailBackdrop(452, self._loader)
        back = QPushButton("  Back")
        back.setObjectName("HeaderIconBtn")
        back.setIcon(nav_icon("chevron_left", theme.TEXT_HI, 14))
        back.setCursor(Qt.CursorShape.PointingHandCursor)
        back.clicked.connect(self.back_requested)

        self._poster = _DetailPoster(190, 284)

        self._title = _FitTitle(2)
        self._title.setObjectName("DetailTitle")
        _force_ltr(self._title)
        theme.track(self._title, -1.2)
        # Meta row: star+rating / year / runtime as separate segments (mixed
        # mono/plain fonts+colors, see ``_meta_label``) plus the quality chip
        # — matches the design's inline flex-span composition rather than one
        # baked string.
        self._meta_row = QHBoxLayout()
        self._meta_row.setSpacing(12)
        self._quality_chip = QLabel("")
        self._quality_chip.setObjectName("DetailQualityChip")
        self._quality_chip.setFont(theme.mono(10, QFont.Weight.Bold))
        self._quality_chip.setVisible(False)
        self._genre_row = QHBoxLayout()
        # No stray default margins (V1): the chips start on the column's left
        # edge; the top margin is the row's own gap, so a title without genres
        # (row hidden) leaves no double gap.
        self._genre_row.setContentsMargins(0, 14, 0, 0)
        self._genre_row.setSpacing(7)
        genre_host = QWidget()
        genre_host.setLayout(self._genre_row)
        self._genre_host = genre_host
        self._synopsis = _WrapLabel("")
        self._synopsis.setObjectName("DetailSynopsis")
        self._synopsis.setTextFormat(Qt.TextFormat.RichText)
        self._synopsis.setMaximumWidth(620)  # design's maxWidth — forces wrap
        _force_ltr(self._synopsis)

        self._play = _hero_button(
            "  Play", osd_icon("play", theme.WHITE, 15), "HeroResume", "detail"
        )
        self._play.clicked.connect(lambda: self._movie and self.play_requested.emit(self._movie))
        # Only real actions here: Play/Resume + Download. (The design's
        # Trailer / My List / Share buttons had nothing behind them — this
        # provider exposes no trailers and the app has no VOD list — so they
        # are gone rather than clickable no-ops.)
        dl_btn = _hero_button("  Download", nav_icon("download", theme.TEXT_HI, 16), "HeroSecondary")
        dl_btn.setToolTip("Save this movie to disk")
        dl_btn.clicked.connect(
            lambda: self._movie is not None and self.download_requested.emit(self._movie)
        )
        self._dl_btn = dl_btn
        self._secondary = QHBoxLayout()
        self._secondary.setSpacing(10)
        self._secondary.addWidget(self._play)
        self._secondary.addWidget(dl_btn)
        self._secondary.addStretch(1)

        info_col = QVBoxLayout()
        info_col.setSpacing(0)
        info_col.addWidget(self._title)
        info_col.addSpacing(14)
        # The column spans the poster's height: spare height (short synopsis)
        # is shared evenly by these three stretches, instead of landing in
        # whichever row happens to be stretchable (it stretched the chips).
        info_col.addStretch(1)
        info_col.addLayout(self._meta_row)
        info_col.addWidget(genre_host)
        info_col.addSpacing(14)
        info_col.addStretch(1)
        info_col.addWidget(self._synopsis)
        info_col.addSpacing(20)
        info_col.addStretch(1)
        info_col.addLayout(self._secondary)

        hero = QHBoxLayout()
        hero.setSpacing(28)
        hero.addWidget(self._poster, 0, Qt.AlignmentFlag.AlignBottom)
        hero.addLayout(info_col, 1)

        self._backdrop.body.setContentsMargins(theme.PAGE_GUTTER, 24, theme.PAGE_GUTTER, 34)
        self._backdrop.body.addWidget(back, 0, Qt.AlignmentFlag.AlignLeft)
        self._backdrop.body.addStretch(1)
        self._backdrop.body.addLayout(hero)

        self._cast_row, cast_scroll = _rail(24)
        cast_scroll.setFixedHeight(58)
        self._cast_scroll = cast_scroll
        self._cast_title = QLabel("Cast")
        self._cast_title.setObjectName("DetailSectionTitle")

        # Paddles centred on the poster art, not the art + caption.
        self._more_row, more_scroll = _rail(16, round(_MORE_W * _POSTER_RATIO) // 2)
        self._more_scroll = more_scroll
        self._more_title = QLabel("More like this")
        self._more_title.setObjectName("DetailSectionTitle")

        body = QVBoxLayout()
        body.setContentsMargins(theme.PAGE_GUTTER, 16, theme.PAGE_GUTTER, 24)
        body.setSpacing(13)
        body.addWidget(self._cast_title)
        body.addWidget(cast_scroll)
        body.addSpacing(13)
        body.addWidget(self._more_title)
        body.addWidget(more_scroll)
        body.addStretch(1)

        page = QVBoxLayout()
        page.setContentsMargins(0, 0, 0, 0)
        page.setSpacing(0)
        page.addWidget(self._backdrop)
        page.addLayout(body)
        inner = QWidget()
        inner.setObjectName("DashContent")
        inner.setLayout(page)
        self._scroll = _page_scroll(inner)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(self._scroll)

    def set_progress_lookup(self, fn: ProgressLookup | None) -> None:
        self._progress_lookup = fn
        self.refresh_progress()

    def refresh_progress(self) -> None:
        if self._movie is None:
            return
        prog = _safe_progress(self._progress_lookup, "movie", self._movie.id)
        resumable = prog is not None and 0.0 < prog < _FINISHED
        self._poster.set_progress(prog if resumable else None)
        self._play.setText("  Resume" if resumable else "  Play")
        for i in range(self._more_row.count()):
            w = self._more_row.itemAt(i).widget()
            if isinstance(w, PosterTile):
                w.set_progress(_safe_progress(self._progress_lookup, "movie", w.item.id))

    def set_movie(self, movie, info: dict, more: list) -> None:
        same = self._movie is not None and self._movie.id == movie.id
        self._movie = movie
        if not same:
            self._scroll.verticalScrollBar().setValue(0)
        self._title.setText(clean_name(movie.name))
        details = (info or {}).get("info", {}) if isinstance(info, dict) else {}
        details = details if isinstance(details, dict) else {}
        rating = details.get("rating") or getattr(movie, "rating", None)
        year = getattr(movie, "year", None) or str(details.get("releasedate") or "")[:4]
        dur = details.get("duration")
        self._fill_meta(rating, year, dur)
        quality = quality_of(movie.name)
        if quality:
            self._quality_chip.setText("4K" if quality == "4k" else "HD")
            self._quality_chip.setProperty("tone", "uhd" if quality == "4k" else "hd")
            _repolish(self._quality_chip)
            self._quality_chip.setVisible(True)
        else:
            self._quality_chip.setVisible(False)
        gen = details.get("genre") or getattr(movie, "genre", None) or getattr(
            movie, "category", None
        )
        self._fill_genres(gen)
        plot = clean_name(details.get("plot") or details.get("description") or "")
        self._set_synopsis(
            plot, "Loading details…" if not info else "No synopsis available."
        )
        icon = getattr(movie, "icon", None)
        if not same:
            self._poster.set_title(movie.name)
            if icon and self._loader:
                self._loader(icon, lambda pix, m=movie: self._set_poster(pix, m), _ART_PRIORITY)
        # Backdrop shares the poster's URL — the _ArtLoader dedups the fetch.
        self._backdrop.set_source(icon)
        self._fill_cast(details.get("cast") or details.get("actors") or "")
        self._fill_more(self._similar(movie, more or []))
        self.refresh_progress()

    def _set_synopsis(self, plot: str, placeholder: str) -> None:
        # Hero copy is capped (~5 lines at the 620px measure); the full plot
        # stays one hover away.
        shown = _clip_words(plot, _SYNOPSIS_CHARS)
        self._synopsis.setProperty("placeholder", not plot)
        _repolish(self._synopsis)
        self._synopsis.setText(_rich_wrap(shown or placeholder, _SYNOPSIS_LH))
        self._synopsis.setToolTip(plot if shown != plot else "")

    def set_info_error(self, movie) -> None:
        """The detail fetch for ``movie`` failed — replace "Loading details…"
        with an honest message (Play/Download still work)."""
        if self._movie is not None and movie is not None and movie.id == self._movie.id:
            self._set_synopsis("", "Details couldn't be loaded from the provider.")

    @staticmethod
    def _similar(movie, pool: list) -> list:
        """Up to 10 other titles, same category first (the provider gives no
        real recommendations)."""
        cat = getattr(movie, "category_id", None)
        same = [m for m in pool if m.id != movie.id and getattr(m, "category_id", None) == cat]
        other = [m for m in pool if m.id != movie.id and getattr(m, "category_id", None) != cat]
        return (same + other)[:10]

    def _set_poster(self, pixmap: QPixmap, movie=None) -> None:
        if not _qt_alive(self) or (movie is not None and movie is not self._movie
                                    and getattr(movie, "id", None) != getattr(self._movie, "id", None)):
            return
        if pixmap is not None and not pixmap.isNull():
            self._poster.set_pixmap(pixmap)

    def _fill_meta(self, rating, year, dur) -> None:
        """Rebuild the meta row: star+rating, year, then — only if a runtime
        is known — a single dot + runtime, finally the quality chip. Matches
        the design's ``rating  year  ·  runtime  chip`` spacing exactly: the
        dot sits *only* between year and runtime, nowhere else (see
        design.html's movieDetail() meta row)."""
        _clear_layout(self._meta_row, keep=(self._quality_chip,))
        has_prior = False
        rating = _rating_str(rating)
        if rating:
            self._meta_row.addWidget(
                _rating_cluster(rating, 14, theme.mono(13, QFont.Weight.Bold), "bright", 6)
            )
            has_prior = True
        if year:
            self._meta_row.addWidget(
                _meta_label(str(year), "MetaMono", theme.mono(12, QFont.Weight.Medium), "dim")
            )
            has_prior = True
        dur = _runtime(dur)
        if dur:
            if has_prior:
                self._meta_row.addWidget(_meta_dot())
            self._meta_row.addWidget(_meta_label(dur, "MetaMono", theme.mono(12, QFont.Weight.Medium), "dim"))
        # Bordered chips keep their own height (AlignVCenter): the hero column
        # hands its spare height to these rows, which would stretch the box.
        self._meta_row.addWidget(self._quality_chip, 0, Qt.AlignmentFlag.AlignVCenter)
        self._meta_row.addStretch(1)

    def _fill_genres(self, gen: str | None) -> None:
        _clear_layout(self._genre_row)
        genres = _split_genres(gen)
        for g in genres:
            chip = QLabel(g)
            chip.setObjectName("DetailGenreChip")
            self._genre_row.addWidget(chip, 0, Qt.AlignmentFlag.AlignVCenter)
        self._genre_row.addStretch(1)
        self._genre_host.setVisible(bool(genres))

    def _fill_cast(self, cast_str: str) -> None:
        _clear_layout(self._cast_row)
        names = [c.strip() for c in str(cast_str).split(",") if c.strip()][:12]
        self._cast_title.setVisible(bool(names))
        self._cast_scroll.setVisible(bool(names))
        dpr = self.devicePixelRatioF() or 1.0
        for nm in names:
            cell = QWidget()
            cl = QHBoxLayout(cell)
            cl.setContentsMargins(0, 0, 0, 0)
            cl.setSpacing(11)
            av = QLabel()
            av.setFixedSize(44, 44)
            av.setPixmap(_avatar_pixmap(initials(nm), 44, dpr))
            label = _ElideLabel(nm)
            label.setObjectName("CastName")
            label.setFixedWidth(min(150, label.fontMetrics().horizontalAdvance(nm) + 4))
            cl.addWidget(av)
            cl.addWidget(label)
            self._cast_row.addWidget(cell)
        self._cast_row.addStretch(1)

    def _fill_more(self, items) -> None:
        ids = [(it.id, it.name) for it in items]
        if ids == self._more_ids:
            return  # detail re-filled with info for the same title — keep row
        self._more_ids = ids
        _clear_layout(self._more_row)
        self._more_title.setVisible(bool(items))
        self._more_scroll.setVisible(bool(items))
        tiles = []
        for it in items:
            card = PosterTile(it, self._loader, width=_MORE_W)
            card.clicked.connect(self.item_chosen)
            self._more_row.addWidget(card)
            tiles.append(card)
        self._more_row.addStretch(1)
        self._more_scroll.horizontalScrollBar().setValue(0)
        if items:
            # Tile + the row's bottom margin + a little room for the hover glow.
            self._more_scroll.setFixedHeight(_tile_height(_MORE_W) + 10)
        # Tab order: ... Play -> Download -> the rail's posters, left to right
        # (new tiles would otherwise land at the end of the window's chain).
        chain = [self._play, self._dl_btn, *tiles]
        for a, b in zip(chain, chain[1:]):
            QWidget.setTabOrder(a, b)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.refresh_progress()


def _runtime(dur) -> str:
    """Provider runtimes arrive as "02:11:00", "131 min", or seconds — show
    a compact "2h 11m" when it parses, the raw text otherwise."""
    if not dur:
        return ""
    text = str(dur).strip()
    parts = text.split(":")
    try:
        if len(parts) == 3:
            h, m = int(parts[0]), int(parts[1])
        elif len(parts) == 2:
            h, m = divmod(int(parts[0]), 60)
        else:
            # "131", "131 min", "7860" — a bare number is minutes, unless
            # it's too large to be (then it's seconds).
            digits = text.lower().replace("min", "").replace("mins", "").strip()
            value = int(float(digits))
            h, m = divmod(value // 60 if value >= 1000 else value, 60)
    except ValueError:
        return text
    if h == 0 and m == 0:
        return ""
    return f"{h}h {m:02d}m" if h else f"{m}m"


# --------------------------------------------------------------------------- #
class MoviesPage(QWidget):
    """Library <-> detail stack for movies."""

    load_requested = Signal()
    category_requested = Signal(object)
    info_requested = Signal(object)        # movie -> fetch get_vod_info
    play_requested = Signal(object)        # movie -> tune/play
    download_requested = Signal(object)    # movie -> save to disk

    def __init__(self, logo_loader: _LoaderT | None = None) -> None:
        super().__init__()
        self.setObjectName("DashContent")
        self._items: list = []
        loader = _art_loader(logo_loader)
        self.library = MediaLibrary("FEATURED FILM", loader, title="Movies", kind="movie")
        self.detail = MovieDetail(loader)
        self.library.item_chosen.connect(self.info_requested)
        self.library.category_chosen.connect(self.category_requested)
        self.library.play_requested.connect(self.play_requested)
        self.detail.play_requested.connect(self.play_requested)
        self.detail.item_chosen.connect(self.info_requested)
        self.detail.back_requested.connect(self._show_library)
        self.detail.download_requested.connect(self.download_requested)

        self._stack = QStackedWidget()
        self._stack.addWidget(self.library)
        self._stack.addWidget(self.detail)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(self._stack)

    def set_categories(self, categories) -> None:
        self.library.set_categories(categories)

    def set_items(self, items, category=_ANY) -> None:
        if category is not _ANY and category != self.library._requested_cat:
            return  # late answer for a genre the user already left
        self._items = list(items)
        self.library.set_items(self._items, category)

    def set_load_error(self, message: str = "") -> None:
        self.library.set_load_error(message)

    def set_progress_lookup(self, fn: ProgressLookup | None) -> None:
        self.library.set_progress_lookup(fn)
        self.detail.set_progress_lookup(fn)

    def refresh_progress(self) -> None:
        self.library.refresh_progress()
        self.detail.refresh_progress()

    def items(self) -> list:
        return self._items

    def show_detail(self, movie, info: dict) -> None:
        self.detail.set_movie(movie, info, self._items)
        self._stack.setCurrentWidget(self.detail)

    def set_detail_error(self, movie) -> None:
        self.detail.set_info_error(movie)

    def _show_library(self) -> None:
        self._stack.setCurrentWidget(self.library)


# --------------------------------------------------------------------------- #
class _Thumb(_CachedArt, QWidget):
    """Episode thumbnail: cover/gradient + a circular play glyph + duration
    chip + (if known) a bottom progress bar. Rendered once into a cached
    pixmap; hover only brightens the play disc."""

    def __init__(self, name, duration, icon=None, logo_loader=None, progress=None) -> None:
        super().__init__()
        self.setFixedSize(168, 95)
        self._cover: QPixmap | None = None
        self._name = name
        self._dur = _runtime(duration) or (str(duration) if duration else "")
        self._progress = progress
        self._hot = False
        self._pc_key = None
        loader = _art_loader(logo_loader)
        if icon and loader:
            loader(icon, self._set_cover, _ART_PRIORITY)

    def set_hot(self, hot: bool) -> None:
        if hot != self._hot:
            self._hot = hot
            self.update()

    def _set_cover(self, pixmap: QPixmap) -> None:
        if not _qt_alive(self):
            return
        if pixmap is not None and not pixmap.isNull():
            self._cover = pixmap
            self._art_arrived()

    def _render(self, p: QPainter, rect: QRectF, dpr: float) -> None:
        path = QPainterPath()
        path.addRoundedRect(rect, 10, 10)
        p.save()
        p.setClipPath(path)
        if self._cover is not None and not self._cover.isNull():
            _draw_cover(p, rect, self._cover, dpr)
        else:
            paint_poster_art(p, rect, self._name, show_title=False)
        p.fillRect(rect, _tinted(theme.APP_BG, 60))
        if self._progress:
            h, w = rect.height(), rect.width()
            p.fillRect(QRectF(0, h - 3, w, 3), _tinted(theme.TEXT_HI, 51))
            p.fillRect(QRectF(0, h - 3, w * self._progress, 3), QColor(theme.ACCENT))
        p.restore()
        if self._dur:
            p.setFont(theme.mono(9, QFont.Weight.DemiBold))
            w = p.fontMetrics().horizontalAdvance(self._dur) + 12
            chip = QRectF(rect.width() - w - 7, rect.height() - 23, w, 16)
            cpath = QPainterPath()
            cpath.addRoundedRect(chip, 5, 5)
            p.fillPath(cpath, _tinted(theme.APP_BG, 190))
            p.setPen(QColor(theme.WHITE))
            p.drawText(chip, int(Qt.AlignmentFlag.AlignCenter), self._dur)
        p.setPen(QPen(_tinted(theme.WHITE, 20), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), 10, 10)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self._blit_art(p, _cached_render(self, self._render))
        # centred play glyph, on a translucent circular backing
        cx, cy = self.width() / 2, self.height() / 2
        r = 18 if self._hot else 17
        circle = QRectF(cx - r, cy - r, 2 * r, 2 * r)
        p.setBrush(QColor(theme.ACCENT) if self._hot else _tinted(theme.APP_BG, 140))
        p.setPen(QPen(_tinted(theme.WHITE, 110 if self._hot else 76), 1))
        p.drawEllipse(circle)
        p.setBrush(QColor(theme.WHITE))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPolygon(
            QPolygonF([
                QPointF(cx - 5, cy - 7), QPointF(cx - 5, cy + 7), QPointF(cx + 8, cy)
            ])
        )
        p.end()


class _EpisodeRow(QFrame):
    clicked = Signal(object)
    download_requested = Signal(object)  # episode

    def __init__(
        self, episode, logo_loader=None, fallback_icon=None, parent=None,
        progress: float | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("EpisodeRow")
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)  # Tab + Enter/Space plays
        self.setToolTip("Play episode")
        self._ep = episode
        self._down = False
        finished = progress is not None and progress >= _FINISHED
        in_progress = progress is not None and 0 < progress < _FINISHED
        self.setProperty("inProgress", in_progress)
        # Many panels omit per-episode stills — fall back to the series cover
        # (the show's real art, not a fake) so rows aren't all gradient blocks.
        self._thumb = _Thumb(
            episode.title, episode.duration,
            episode.icon or fallback_icon, logo_loader,
            progress if in_progress else None,
        )
        title_row = QHBoxLayout()
        title_row.setSpacing(9)
        num = QLabel(f"E{episode.episode:02d}" if isinstance(episode.episode, int) else f"E{episode.episode}")
        num.setObjectName("EpisodeNum")
        num.setFont(theme.mono(10, QFont.Weight.Bold))
        title = _ElideLabel(clean_name(episode.title) or f"Episode {episode.episode}")
        title.setObjectName("EpisodeTitle")
        _force_ltr(title)
        title_row.addWidget(num, 0, Qt.AlignmentFlag.AlignVCenter)
        title_row.addWidget(title, 1)
        if finished:
            icon_lbl = QLabel()
            icon_lbl.setPixmap(nav_icon("check_circle", theme.TEXT_DIM, 13).pixmap(13, 13))
            badge = QLabel("Watched")
            badge.setObjectName("EpisodeWatched")
            title_row.addWidget(icon_lbl, 0, Qt.AlignmentFlag.AlignVCenter)
            title_row.addWidget(badge, 0, Qt.AlignmentFlag.AlignVCenter)
        elif in_progress:
            resume = QLabel(f"{round(progress * 100)}%  ·  resume")
            resume.setObjectName("EpisodeResume")
            resume.setFont(theme.mono(9, QFont.Weight.DemiBold))
            title_row.addWidget(resume, 0, Qt.AlignmentFlag.AlignVCenter)
        plot_text = clean_name(episode.plot or "")
        plot = _WrapLabel()
        plot.setObjectName("EpisodePlot")
        plot.setTextFormat(Qt.TextFormat.RichText)
        plot.setMaximumWidth(660)  # design's maxWidth — forces wrap
        plot.setText(_rich_wrap(_clip_words(plot_text, 180), _EPISODE_PLOT_LH))
        plot.setVisible(bool(plot_text))
        _force_ltr(plot)
        col = QVBoxLayout()
        col.setSpacing(6)
        col.addStretch(1)
        col.addLayout(title_row)
        col.addWidget(plot)
        col.addStretch(1)
        dl_btn = QPushButton()
        dl_btn.setObjectName("EpisodeDownloadBtn")
        dl_btn.setIcon(nav_icon("download", theme.TEXT_DIM, 16))
        dl_btn.setIconSize(QSize(16, 16))
        dl_btn.setFixedSize(34, 34)
        dl_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        dl_btn.setToolTip("Download episode")
        # A child QPushButton consumes the press, so this never also triggers
        # the row's own click-to-play mouseReleaseEvent.
        dl_btn.clicked.connect(lambda: self.download_requested.emit(self._ep))
        self.dl_btn = dl_btn
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 12, 14, 12)
        row.setSpacing(16)
        row.addWidget(self._thumb, 0, Qt.AlignmentFlag.AlignTop)
        row.addLayout(col, 1)
        row.addWidget(dl_btn, 0, Qt.AlignmentFlag.AlignVCenter)

    def _sync_hot(self, hovered: bool | None = None) -> None:
        hovered = self.underMouse() if hovered is None else hovered
        self._thumb.set_hot(hovered or theme.focus_visible(self))

    def enterEvent(self, event) -> None:  # noqa: N802
        self._sync_hot(True)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._set_down(False)
        self._sync_hot(False)
        super().leaveEvent(event)

    def focusInEvent(self, event) -> None:  # noqa: N802
        super().focusInEvent(event)
        self._sync_hot()

    def focusOutEvent(self, event) -> None:  # noqa: N802
        super().focusOutEvent(event)
        self._sync_hot()

    def _set_down(self, down: bool) -> None:
        if down != self._down:
            self._down = down
            self.update()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._set_down(True)
            event.accept()  # become the mouse grabber so the release lands here
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._set_down(False)
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(
            event.position().toPoint()
        ):
            self.clicked.emit(self._ep)
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in _ACTIVATE_KEYS and not event.isAutoRepeat():
            event.accept()
            self.clicked.emit(self._ep)
            return
        super().keyPressEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)  # the #EpisodeRow QSS card (hover = RAISED + accent line)
        focus = theme.focus_visible(self)
        if not (self._down or focus):
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        if self._down:  # pressed: the poster tiles' violet wash
            path = QPainterPath()
            path.addRoundedRect(rect, 12, 12)
            p.fillPath(path, _tinted(theme.ACCENT, 26))
        p.setPen(QPen(QColor(theme.ACCENT_HI if focus else theme.ACCENT), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(rect, 12, 12)
        p.end()


class SeriesDetail(QWidget):
    play_requested = Signal(object)   # Episode
    back_requested = Signal()
    download_requested = Signal(object)  # Episode

    def __init__(self, logo_loader: _LoaderT | None = None) -> None:
        super().__init__()
        self.setObjectName("DashContent")
        self._loader = _art_loader(logo_loader)
        self._series = None
        self._by_season: dict[int, list] = {}
        self._season: int | None = None
        self._series_icon: str | None = None  # episode-thumb fallback art
        self._progress_lookup: ProgressLookup | None = None
        self._resume_lookup: ResumeLookup | None = None
        self._shown_progress: dict = {}
        self._loading = False

        self._backdrop = _DetailBackdrop(340, self._loader)
        back = QPushButton("  Back")
        back.setObjectName("HeaderIconBtn")
        back.setIcon(nav_icon("chevron_left", theme.TEXT_HI, 14))
        back.setCursor(Qt.CursorShape.PointingHandCursor)
        back.clicked.connect(self.back_requested)
        self._back = back

        self._poster = _DetailPoster(150, 220)
        eyebrow = QLabel("SERIES")
        eyebrow.setObjectName("FeaturedEyebrow")
        _force_ltr(eyebrow)
        theme.track(eyebrow, 2)
        self._title = _FitTitle(2)
        self._title.setObjectName("DetailTitle")
        _force_ltr(self._title)
        theme.track(self._title, -1.2)
        # Meta row: star+rating / year / "N seasons" / genres as separate
        # segments (mixed mono/plain fonts+colors, see ``_meta_label``)
        # instead of one baked string — matches the design's inline flex-span
        # composition.
        self._meta_row = QHBoxLayout()
        self._meta_row.setContentsMargins(0, 0, 0, 0)  # no stray inset (V1)
        self._meta_row.setSpacing(12)
        meta_host = QWidget()
        meta_host.setLayout(self._meta_row)
        self._synopsis = _WrapLabel("")
        self._synopsis.setObjectName("DetailSynopsis")
        self._synopsis.setTextFormat(Qt.TextFormat.RichText)
        self._synopsis.setMaximumWidth(680)  # design's maxWidth — forces wrap
        _force_ltr(self._synopsis)
        self._resume = _hero_button(
            "  Play", osd_icon("play", theme.WHITE, 14), "HeroResume", "series"
        )
        self._resume.clicked.connect(self._resume_clicked)
        btns = QHBoxLayout()
        btns.setSpacing(10)
        btns.addWidget(self._resume)
        btns.addStretch(1)
        info_col = QVBoxLayout()
        info_col.setSpacing(0)
        info_col.addWidget(eyebrow)
        info_col.addSpacing(10)
        info_col.addWidget(self._title)
        info_col.addSpacing(13)
        info_col.addWidget(meta_host)
        info_col.addSpacing(13)
        info_col.addWidget(self._synopsis)
        info_col.addSpacing(18)
        info_col.addLayout(btns)
        hero = QHBoxLayout()
        hero.setSpacing(26)
        hero.addWidget(self._poster, 0, Qt.AlignmentFlag.AlignBottom)
        hero.addLayout(info_col, 1)
        content = QVBoxLayout()
        content.setContentsMargins(theme.PAGE_GUTTER, 24, theme.PAGE_GUTTER, 30)
        content.addWidget(back, 0, Qt.AlignmentFlag.AlignLeft)
        content.addStretch(1)
        content.addLayout(hero)
        self._backdrop.body.setContentsMargins(0, 0, 0, 0)
        self._backdrop.body.addLayout(content)

        self._tab_row = QHBoxLayout()
        self._tab_row.setContentsMargins(0, 0, 0, 0)
        self._tab_row.setSpacing(8)
        self._tab_group = QButtonGroup(self)
        self._tab_group.setExclusive(True)
        tab_host = QWidget()
        tab_host.setObjectName("RowInner")
        tab_host.setLayout(self._tab_row)
        self._tab_scroll = _HScroll()
        self._tab_scroll.setObjectName("ChipScroll")
        self._tab_scroll.setWidgetResizable(True)
        self._tab_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._tab_scroll.setFixedHeight(46)
        self._tab_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._tab_scroll.setWidget(tab_host)
        _rail_chrome(self._tab_scroll)  # many-season shows: paddles, no scrollbar
        self._tab_host = tab_host
        self._ep_count = QLabel("")
        self._ep_count.setObjectName("LibraryCount")
        self._ep_count.setFont(theme.mono(10, QFont.Weight.Medium))
        tab_row_outer = QHBoxLayout()
        tab_row_outer.setSpacing(16)
        tab_row_outer.addWidget(self._tab_scroll, 1)
        tab_row_outer.addWidget(self._ep_count, 0, Qt.AlignmentFlag.AlignVCenter)

        self._ep_list = QVBoxLayout()
        self._ep_list.setContentsMargins(0, 0, 0, 0)
        self._ep_list.setSpacing(8)
        ep_host = QWidget()
        ep_host.setLayout(self._ep_list)

        self._ep_state = QLabel("")
        self._ep_state.setObjectName("EmptyHint")
        self._ep_state.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._ep_state.setContentsMargins(0, 36, 0, 36)

        body = QVBoxLayout()
        body.setContentsMargins(theme.PAGE_GUTTER, 18, theme.PAGE_GUTTER, 26)
        body.setSpacing(0)
        body.addLayout(tab_row_outer)
        body.addSpacing(14)
        body.addWidget(ep_host)
        body.addWidget(self._ep_state)
        body.addStretch(1)

        page = QVBoxLayout()
        page.setContentsMargins(0, 0, 0, 0)
        page.setSpacing(0)
        page.addWidget(self._backdrop)
        page.addLayout(body)
        inner = QWidget()
        inner.setObjectName("DashContent")
        inner.setLayout(page)
        self._scroll = _page_scroll(inner)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(self._scroll)

    # -- continue-watching hooks ---------------------------------------- #
    def set_progress_lookup(self, fn: ProgressLookup | None) -> None:
        self._progress_lookup = fn
        self.refresh_progress()

    def set_resume_lookup(self, fn: ResumeLookup | None) -> None:
        self._resume_lookup = fn
        self.refresh_progress()

    def refresh_progress(self) -> None:
        """Re-evaluate the Resume target and, if any episode's progress in
        the open season changed, redraw that season's rows."""
        if self._series is None:
            return
        self._update_resume()
        if self._season is not None:
            current = {
                ep.id: self._episode_progress(ep) for ep in self._by_season.get(self._season, [])
            }
            if current != self._shown_progress:
                self._show_season(self._season)

    def _episode_progress(self, ep) -> float | None:
        return _safe_progress(self._progress_lookup, "episode", ep.id)

    # -- content --------------------------------------------------------- #
    def set_series(self, series, info: dict, episodes) -> None:
        same = self._series is not None and self._series.id == series.id
        self._series = series
        if not same:
            self._scroll.verticalScrollBar().setValue(0)
        self._title.setText(clean_name(series.name))
        details = (info or {}).get("info", {}) if isinstance(info, dict) else {}
        details = details if isinstance(details, dict) else {}
        self._loading = not info
        self._series_icon = getattr(series, "icon", None)
        self._by_season = {}
        sname = clean_name(series.name)
        for ep in episodes:
            # Episode alone can't say which series it belongs to — the player
            # overlay + download filenames need "Series — S01E03". Episode is
            # a frozen dataclass, so stamp via replace(), not setattr.
            if getattr(ep, "series_name", None) != sname:
                ep = replace(ep, series_name=sname)
            self._by_season.setdefault(ep.season, []).append(ep)
        for eps in self._by_season.values():
            eps.sort(key=lambda e: _num(e.episode))
        seasons = sorted(self._by_season)
        rating = details.get("rating") or getattr(series, "rating", None)
        year = getattr(series, "year", None) or str(details.get("releaseDate") or "")[:4]
        gen = details.get("genre") or getattr(series, "genre", None)
        self._fill_meta(rating, year, len(seasons), clean_name(gen) if gen else "")
        plot = clean_name(
            details.get("plot") or details.get("description") or getattr(series, "plot", None) or ""
        )
        shown = _clip_words(plot, _SYNOPSIS_CHARS)
        self._synopsis.setText(_rich_wrap(
            shown or ("Loading details…" if self._loading else "No synopsis available."),
            _SYNOPSIS_LH,
        ))
        self._synopsis.setToolTip(plot if shown != plot else "")
        icon = getattr(series, "icon", None)
        if not same:
            self._poster.set_title(series.name)
            if icon and self._loader:
                self._loader(icon, lambda pix, s=series: self._set_poster(pix, s), _ART_PRIORITY)
        self._backdrop.set_source(icon)

        _clear_layout(self._tab_row)
        for b in self._tab_group.buttons():
            self._tab_group.removeButton(b)
        target = self._resume_target()[0]
        start = target.season if target is not None else (seasons[0] if seasons else None)
        if not same or self._season not in self._by_season:
            self._season = start
        for season in seasons:
            tab = QPushButton(f"Season {season}")
            tab.setObjectName("SeasonTab")
            tab.setCheckable(True)
            tab.setCursor(Qt.CursorShape.PointingHandCursor)
            tab.setChecked(season == self._season)
            tab.clicked.connect(lambda _=False, s=season: self._show_season(s))
            self._tab_group.addButton(tab)
            self._tab_row.addWidget(tab)
        self._tab_row.addStretch(1)
        self._tab_scroll.setVisible(bool(seasons))
        self._update_resume()
        if self._season is not None:
            self._show_season(self._season)
        else:
            _clear_layout(self._ep_list)
            self._ep_count.setText("")
            self._ep_state.setText(
                "Loading episodes…" if self._loading else "No episodes available for this series yet."
            )
            self._ep_state.setVisible(True)

    def set_info_error(self, series) -> None:
        """The episode fetch for ``series`` failed — say so (with a retry
        hint) instead of sitting on "Loading episodes…" forever."""
        if self._series is None or series is None or series.id != self._series.id:
            return
        self._loading = False
        if not self._by_season:
            _clear_layout(self._ep_list)
            self._ep_count.setText("")
            self._ep_state.setText(
                "Couldn't load the episodes from the provider. Go back and open the series again."
            )
            self._ep_state.setVisible(True)

    def _set_poster(self, pixmap: QPixmap, series=None) -> None:
        if not _qt_alive(self) or (series is not None and self._series is not None
                                    and series.id != self._series.id):
            return
        if pixmap is not None and not pixmap.isNull():
            self._poster.set_pixmap(pixmap)

    def _fill_meta(self, rating, year, seasons: int, genre_txt: str) -> None:
        """Rebuild the meta row: star+rating, year, then a dot before each of
        "N seasons" / genres that's actually present — matches the design's
        ``rating  year  ·  N seasons  ·  genre`` spacing (see design.html's
        seriesDetail() meta row). The season count is a mono number + a word
        with its own small gap, like the rating cluster (V10): the UI font's
        3px word space next to a mono digit read as "4seasons"."""
        _clear_layout(self._meta_row)
        has_prior = False
        rating = _rating_str(rating)
        if rating:
            self._meta_row.addWidget(
                _rating_cluster(rating, 14, theme.mono(13, QFont.Weight.Bold), "bright", 6)
            )
            has_prior = True
        if year:
            self._meta_row.addWidget(
                _meta_label(str(year), "MetaMono", theme.mono(12, QFont.Weight.Medium), "dim")
            )
            has_prior = True
        if seasons:
            if has_prior:
                self._meta_row.addWidget(_meta_dot())
            cell = QWidget()
            pair = QHBoxLayout(cell)
            pair.setContentsMargins(0, 0, 0, 0)
            pair.setSpacing(5)
            pair.addWidget(
                _meta_label(str(seasons), "MetaMono", theme.mono(12, QFont.Weight.Medium)),
                0, Qt.AlignmentFlag.AlignVCenter,
            )
            pair.addWidget(
                _meta_label("season" if seasons == 1 else "seasons", "DetailMeta"),
                0, Qt.AlignmentFlag.AlignVCenter,
            )
            self._meta_row.addWidget(cell)
            has_prior = True
        if genre_txt:
            if has_prior:
                self._meta_row.addWidget(_meta_dot())
            self._meta_row.addWidget(_meta_label(genre_txt, "DetailMeta"))
        self._meta_row.addStretch(1)

    def _show_season(self, season: int) -> None:
        self._season = season
        for b in self._tab_group.buttons():
            if b.text() == f"Season {season}" and not b.isChecked():
                b.setChecked(True)
        _clear_layout(self._ep_list)
        eps = self._by_season.get(season, [])
        self._shown_progress = {}
        for ep in eps:
            prog = self._episode_progress(ep)
            self._shown_progress[ep.id] = prog
            row = _EpisodeRow(ep, self._loader, fallback_icon=self._series_icon, progress=prog)
            row.clicked.connect(self.play_requested)
            row.download_requested.connect(self.download_requested)
            self._ep_list.addWidget(row)
        n = len(eps)
        self._ep_count.setText(f"{n} episode{'s' if n != 1 else ''}")
        self._ep_state.setVisible(False)
        self._fix_tab_order()

    def _fix_tab_order(self) -> None:
        """Tab in visual order after a rebuild: Back, Play/Resume, the season
        tabs, then each episode row followed by its download button (rebuilt
        widgets would otherwise sit at the end of the focus chain, S10)."""
        chain: list[QWidget] = [self._back, self._resume, *self._tab_group.buttons()]
        for i in range(self._ep_list.count()):
            row = self._ep_list.itemAt(i).widget()
            if isinstance(row, _EpisodeRow):
                chain += [row, row.dl_btn]
        for a, b in zip(chain, chain[1:]):
            QWidget.setTabOrder(a, b)

    def _ordered(self) -> list:
        return [ep for s in sorted(self._by_season) for ep in self._by_season[s]]

    def _resume_target(self) -> tuple:
        """(episode, mode) the primary button plays. With the host's resume
        lookup: the most recently watched episode ("resume"), or the one after
        it when that was finished ("next"). Otherwise the first episode
        ("start")."""
        ordered = self._ordered()
        if not ordered:
            return None, "start"
        last_id = None
        if self._resume_lookup is not None and self._series is not None:
            try:
                last_id = self._resume_lookup(self._series.id)
            except Exception:  # noqa: BLE001 - host callback, defensive
                last_id = None
        if last_id is not None:
            for i, ep in enumerate(ordered):
                if ep.id == last_id:
                    prog = self._episode_progress(ep)
                    if prog is not None and prog >= _FINISHED:
                        if i + 1 < len(ordered):
                            return ordered[i + 1], "next"
                        return ep, "rewatch"
                    return ep, "resume"
        return ordered[0], "start"

    def _update_resume(self) -> None:
        target, mode = self._resume_target()
        self._resume.setEnabled(target is not None)
        if target is None:
            self._resume.setText("  Play")
            return
        tag = f"S{target.season} · E{target.episode}"
        label = {"resume": "Resume", "next": "Play next", "rewatch": "Watch again"}.get(mode, "Play")
        self._resume.setText(f"  {label}  {tag}")

    def _resume_clicked(self) -> None:
        target = self._resume_target()[0]
        if target is not None:
            self.play_requested.emit(target)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.refresh_progress()


class SeriesPage(QWidget):
    """Library <-> detail stack for series."""

    load_requested = Signal()
    category_requested = Signal(object)
    info_requested = Signal(object)        # series -> fetch get_series_info
    play_requested = Signal(object)        # episode -> play
    download_requested = Signal(object)    # episode -> save to disk

    def __init__(self, logo_loader: _LoaderT | None = None) -> None:
        super().__init__()
        self.setObjectName("DashContent")
        self._items: list = []
        loader = _art_loader(logo_loader)
        # A series can't play from the library — the banner's primary button
        # opens its episodes, so a separate "Details" button would duplicate it.
        self.library = MediaLibrary(
            "FEATURED SERIES", loader, title="Series", kind="series",
            play_label="Episodes", show_details=False,
        )
        self.detail = SeriesDetail(loader)
        self.library.item_chosen.connect(self.info_requested)
        self.library.category_chosen.connect(self.category_requested)
        self.library.play_requested.connect(self.info_requested)  # series can't play directly
        self.detail.play_requested.connect(self.play_requested)
        self.detail.back_requested.connect(self._show_library)
        self.detail.download_requested.connect(self.download_requested)

        self._stack = QStackedWidget()
        self._stack.addWidget(self.library)
        self._stack.addWidget(self.detail)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(self._stack)

    def set_categories(self, categories) -> None:
        self.library.set_categories(categories)

    def set_items(self, items, category=_ANY) -> None:
        if category is not _ANY and category != self.library._requested_cat:
            return  # late answer for a genre the user already left
        self._items = list(items)
        self.library.set_items(self._items, category)

    def set_load_error(self, message: str = "") -> None:
        self.library.set_load_error(message)

    def set_progress_lookup(self, fn: ProgressLookup | None) -> None:
        self.library.set_progress_lookup(fn)
        self.detail.set_progress_lookup(fn)

    def set_resume_lookup(self, fn: ResumeLookup | None) -> None:
        self.detail.set_resume_lookup(fn)

    def refresh_progress(self) -> None:
        self.library.refresh_progress()
        self.detail.refresh_progress()

    def items(self) -> list:
        return self._items

    def show_detail(self, series, info: dict, episodes) -> None:
        self.detail.set_series(series, info, episodes)
        self._stack.setCurrentWidget(self.detail)

    def set_detail_error(self, series) -> None:
        self.detail.set_info_error(series)

    def _show_library(self) -> None:
        self._stack.setCurrentWidget(self.library)
