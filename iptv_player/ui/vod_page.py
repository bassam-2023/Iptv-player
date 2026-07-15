"""Movies / Series browse + detail pages (VOD).

Reuses the channel-tile placeholder pattern for posters (gradient block + call-
sign when cover art is missing). Pure UI: pages emit request signals and the main
window does the read-only Xtream fetches (categories / streams / info) via workers.
"""

from __future__ import annotations

import html
from collections.abc import Callable
from dataclasses import replace

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from . import theme
from .icons import nav_icon, osd_icon, paint_hue_block, placeholder_pixmap
from .textfmt import clean_name, hue_for, initials, quality_of

try:  # shiboken ships with PySide6; guards against touching deleted C++ widgets
    from shiboken6 import isValid as _qt_alive
except ImportError:  # pragma: no cover - fallback if the helper moves
    def _qt_alive(_obj) -> bool:
        return True

POSTER_W, POSTER_H = 182, 266
# Cap how many poster cards the grid builds at once. The "All" category can
# return tens of thousands of movies/series; without a ceiling a single click
# spawns that many heavy QFrame cards *and* one logo-fetch worker each, which
# freezes/exhausts the app. Mirrors the live-TV logo cap (_LOGO_LIMIT) and the
# TV-guide channel cap. The full list is still kept for search by the pages.
MAX_CARDS = 120
_LoaderT = Callable[[str, Callable], None]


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


def _cover(pixmap: QPixmap, size: QSize) -> QPixmap:
    return pixmap.scaled(
        size,
        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
        Qt.TransformationMode.SmoothTransformation,
    )


def _rating_str(rating) -> str:
    try:
        return f"{float(rating):.1f}"
    except (TypeError, ValueError):
        return ""


def _meta_line(item) -> str:
    parts = [
        getattr(item, "year", None),
        getattr(item, "genre", None) or getattr(item, "category", None),
    ]
    return clean_name(" · ".join(p for p in parts if p))


def _elide(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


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
    rating: str, star_size: int, value_font: QFont, tone: str | None, gap: int = 4
) -> QWidget:
    """Filled-star glyph (GOLD) + a mono rating value — the inline icon+number
    shape shared by the hero banner and the movie/series detail meta rows
    (poster cards paint their own version directly in ``PosterCard`` since
    that widget is custom-painted, not built from QLabels)."""
    cell = QWidget()
    row = QHBoxLayout(cell)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(gap)
    star = QLabel("★")
    star.setObjectName("MetaStar")
    star_font = QFont(theme.UI_FONT, star_size)
    star_font.setWeight(QFont.Weight.Bold)
    star.setFont(star_font)
    row.addWidget(star)
    row.addWidget(_meta_label(rating, "MetaMono", value_font, tone))
    return cell


# --------------------------------------------------------------------------- #
#  Shared backdrop/art painting — the design's poster()/moviesBrowse()/
#  movieDetail()/seriesDetail() all layer the same three effects over a flat
#  gradient: a faint diagonal stripe texture, a soft corner glow, and (for
#  full-bleed heroes) a legibility scrim. Centralised here so every hero/card
#  in this file paints identically instead of drifting apart.
# --------------------------------------------------------------------------- #
def _diagonal_stripe(p: QPainter, rect: QRectF, spacing: int = 14, alpha: int = 13) -> None:
    """A barely-there repeating diagonal hairline texture (never a fake photo —
    see DESIGN.md), approximating the design's ``repeating-linear-gradient``."""
    p.save()
    p.setClipRect(rect)
    pen = QPen(_tinted(theme.TEXT_HI, alpha))
    pen.setWidthF(1.0)
    p.setPen(pen)
    p.translate(rect.center())
    p.rotate(-30)
    span = int(rect.width() + rect.height())
    x = -span
    while x < span:
        p.drawLine(QPointF(x, -span), QPointF(x, span))
        x += spacing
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
    p.setClipRect(rect)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(glow))
    p.drawRect(rect)
    p.restore()


def _paint_art_block(p: QPainter, rect: QRectF, hue: int, caption: str) -> None:
    """Fallback poster/thumbnail art: the shared gradient+call-sign block
    (``icons.paint_hue_block`` — never a fake cover) plus the diagonal stripe
    and corner glow the design layers on top of it."""
    paint_hue_block(p, rect, rect, hue, caption, 38)
    _diagonal_stripe(p, rect)
    _corner_glow(
        p, rect, QColor.fromHsl(hue, 160, 140),
        QPointF(rect.right() - rect.width() * 0.15, rect.top() - rect.height() * 0.1),
        rect.width() * 0.6,
    )


def _paint_hero_backdrop(p: QPainter, rect: QRectF, pixmap: QPixmap | None) -> None:
    """Full-bleed hero art (movies/series library banner + detail backdrops):
    real backdrop art cover-scaled, else a violet gradient wash with the same
    stripe+glow treatment, always finished with a left-to-right legibility
    scrim plus a bottom fade into the page background."""
    if pixmap is not None and not pixmap.isNull():
        sp = _cover(pixmap, rect.size().toSize())
        p.drawPixmap(int(rect.left() + (rect.width() - sp.width()) / 2), int(rect.top()), sp)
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


# --------------------------------------------------------------------------- #
class PosterCard(QFrame):
    """The 182x266 poster art box only: cover art if it loaded, else a
    per-title-hue gradient block (never a fake cover — see DESIGN.md) with a
    quality chip, a plain (unboxed) rating readout, and — if the data model
    ever supplies a continue-watching fraction — a bottom progress bar. The
    name/year·genre caption is drawn by the sibling ``PosterTile`` *below*
    this box, matching the design's ``poster()`` layout where that text sits
    outside the 266px art rect rather than being baked into it."""

    clicked = Signal(object)

    def __init__(self, item, logo_loader: _LoaderT | None = None, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("PosterCard")
        self.setFixedSize(POSTER_W, POSTER_H)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._item = item
        self._poster: QPixmap | None = None
        self._hue = hue_for(item.name)
        self._initials = initials(item.name)
        self._quality = quality_of(item.name)
        self._rating = _rating_str(getattr(item, "rating", None))
        # Not part of Movie/Series today (no resume-position field yet) — read
        # defensively so a future continue-watching field "just works" here.
        self._progress = getattr(item, "progress", None)

        if getattr(item, "icon", None) and logo_loader:
            logo_loader(item.icon, self._set_poster)

    def _set_poster(self, pixmap: QPixmap) -> None:
        # The logo arrives asynchronously; this card may have been deleted in the
        # meantime (grid rebuilt on a category switch), so bail if so.
        if not _qt_alive(self):
            return
        if pixmap is not None and not pixmap.isNull():
            self._poster = pixmap
            self.update()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(
            event.position().toPoint()
        ):
            self.clicked.emit(self._item)
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)  # #PosterCard bg + border
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(0, 0, POSTER_W, POSTER_H)
        path = QPainterPath()
        path.addRoundedRect(rect, 12, 12)
        p.setClipPath(path)
        if self._poster is not None and not self._poster.isNull():
            sp = _cover(self._poster, QSize(POSTER_W, POSTER_H))
            p.drawPixmap(
                int((POSTER_W - sp.width()) / 2),
                int((POSTER_H - sp.height()) / 2),
                sp,
            )
        else:
            _paint_art_block(p, rect, self._hue, self._initials)
        scrim_h = 56
        scrim = QLinearGradient(0, POSTER_H - scrim_h, 0, POSTER_H)
        scrim.setColorAt(0.0, _tinted(theme.APP_BG, 0))
        scrim.setColorAt(1.0, _tinted(theme.APP_BG, 217))
        p.fillRect(QRectF(0, POSTER_H - scrim_h, POSTER_W, scrim_h), QBrush(scrim))
        if self._progress is not None:
            self._progress_bar(p)
        p.setClipping(False)
        if self._quality:
            self._quality_chip(p)
        if self._rating:
            bottom = POSTER_H - (12 if self._progress is not None else 9)
            self._rating_readout(p, 10, bottom)
        p.end()

    def _quality_chip(self, p: QPainter) -> None:
        text = "4K" if self._quality == "4k" else "HD"
        color = theme.GOLD if self._quality == "4k" else theme.TEXT
        p.setFont(theme.track(theme.mono(9, QFont.Weight.Bold), 2))
        w = p.fontMetrics().horizontalAdvance(text) + 12
        rect = QRectF(POSTER_W - 9 - w, 9, w, 17)
        path = QPainterPath()
        path.addRoundedRect(rect, 6, 6)
        p.fillPath(path, _tinted(theme.APP_BG, 178))
        p.setPen(QColor(color))
        p.drawText(rect, int(Qt.AlignmentFlag.AlignCenter), text)

    def _rating_readout(self, p: QPainter, x: float, bottom: float) -> None:
        """Icon + mono number, no pill background (the design floats this
        straight over the bottom scrim — unlike the quality chip above)."""
        star_font = QFont(theme.UI_FONT, 11)
        star_font.setWeight(QFont.Weight.Bold)
        p.setFont(star_font)
        fm = p.fontMetrics()
        star = "★"
        sw = fm.horizontalAdvance(star)
        row = QRectF(x, bottom - fm.height(), sw + 2, fm.height())
        p.setPen(QColor(theme.GOLD))
        p.drawText(row, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), star)
        num_font = theme.mono(11, QFont.Weight.Bold)
        p.setFont(num_font)
        num_rect = QRectF(x + sw + 4, bottom - fm.height(), 50, fm.height())
        p.setPen(QColor(theme.WHITE))
        p.drawText(
            num_rect, int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            self._rating,
        )

    def _progress_bar(self, p: QPainter) -> None:
        track = QRectF(0, POSTER_H - 4, POSTER_W, 4)
        p.fillRect(track, _tinted(theme.WHITE, 51))
        fill = QRectF(0, POSTER_H - 4, POSTER_W * max(0.0, min(1.0, self._progress)), 4)
        p.fillRect(fill, QColor(theme.ACCENT))


class PosterTile(QWidget):
    """``PosterCard`` plus the name / year·genre caption *below* it — split
    into two widgets because the design's ``poster()`` layout keeps that text
    outside the 266px art box (see ``PosterCard`` docstring)."""

    clicked = Signal(object)

    def __init__(self, item, logo_loader: _LoaderT | None = None, parent=None) -> None:
        super().__init__(parent)
        self.setFixedWidth(POSTER_W)
        self.card = PosterCard(item, logo_loader)
        self.card.clicked.connect(self.clicked)
        name = QLabel(_elide(clean_name(item.name), 28))
        name.setObjectName("PosterName")
        name.setToolTip(clean_name(item.name))
        meta = QLabel(_elide(_meta_line(item), 32))
        meta.setObjectName("PosterMeta")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.card)
        lay.addSpacing(9)
        lay.addWidget(name)
        lay.addSpacing(1)
        lay.addWidget(meta)


# --------------------------------------------------------------------------- #
class _FeaturedBanner(QFrame):
    play_requested = Signal(object)
    details_requested = Signal(object)

    def __init__(self, eyebrow: str, logo_loader: _LoaderT | None = None) -> None:
        super().__init__()
        self.setObjectName("FeaturedBanner")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedHeight(232)
        self._loader = logo_loader
        self._item = None
        self._backdrop: QPixmap | None = None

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
        self._title = QLabel("")
        self._title.setObjectName("FeaturedTitle")
        self._title.setWordWrap(True)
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
        play = QPushButton("  Play")
        play.setObjectName("WatchBtn")
        play.setIcon(osd_icon("play", theme.APP_BG, 14))
        play.setCursor(Qt.CursorShape.PointingHandCursor)
        play.clicked.connect(lambda: self._item and self.play_requested.emit(self._item))
        details = QPushButton("  Details")
        details.setObjectName("FeaturedDetailsBtn")
        details.setIcon(nav_icon("info", theme.WHITE, 14))
        details.setCursor(Qt.CursorShape.PointingHandCursor)
        details.clicked.connect(
            lambda: self._item and self.details_requested.emit(self._item)
        )
        btns = QHBoxLayout()
        btns.setSpacing(10)
        btns.addWidget(play)
        btns.addWidget(details)
        btns.addStretch(1)

        col = QVBoxLayout(self)
        col.setContentsMargins(36, 30, 36, 30)
        col.setSpacing(0)
        col.addStretch(1)
        col.addWidget(self._eyebrow)
        col.addSpacing(9)
        col.addWidget(self._title)
        col.addSpacing(10)
        col.addWidget(self._meta_host)
        col.addSpacing(18)
        col.addLayout(btns)

    def set_item(self, item) -> None:
        self._item = item
        self._backdrop = None
        self._title.setText(clean_name(item.name) if item else "")
        self._fill_meta(item)
        if item and getattr(item, "icon", None) and self._loader:
            self._loader(item.icon, self._set_backdrop)
        self.update()

    def _set_backdrop(self, pixmap: QPixmap) -> None:
        if not _qt_alive(self):
            return
        if pixmap is not None and not pixmap.isNull():
            self._backdrop = pixmap
            self.update()

    def _fill_meta(self, item) -> None:
        """Rebuild the meta row's segments (rating · year · genre) — matches
        the design's ``★ rating   year   ·   genre`` gap-10 flex row: a dot
        only *between* segments that are actually present, not a fixed dot
        count, since Movie/Series items don't always carry every field."""
        while self._meta_row.count():
            it = self._meta_row.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        if item is None:
            return
        segments: list[QWidget] = []
        rating = getattr(item, "rating", None)
        if rating:
            segments.append(
                _rating_cluster(_rating_str(rating), 13, theme.mono(12, QFont.Weight.DemiBold), None)
            )
        year = getattr(item, "year", None)
        if year:
            segments.append(_meta_label(str(year), "MetaMono", theme.mono(12, QFont.Weight.Medium)))
        gen = getattr(item, "genre", None) or getattr(item, "category", None)
        if gen:
            segments.append(_meta_label(clean_name(gen), "FeaturedMeta"))
        for i, seg in enumerate(segments):
            if i:
                self._meta_row.addWidget(_meta_dot())
            self._meta_row.addWidget(seg)
        self._meta_row.addStretch(1)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        # Full-bleed, edge-to-edge — no border/rounding, matching the design's
        # moviesBrowse()/seriesBrowse() hero (unlike a floating card).
        _paint_hero_backdrop(p, QRectF(self.rect()), self._backdrop)
        p.end()


# --------------------------------------------------------------------------- #
class MediaLibrary(QWidget):
    """Featured banner + genre chips + responsive poster grid (movies or series)."""

    item_chosen = Signal(object)
    category_chosen = Signal(object)  # category id, or None for "All"
    play_requested = Signal(object)

    def __init__(
        self,
        eyebrow: str,
        logo_loader: _LoaderT | None = None,
        title: str = "Browse",
    ) -> None:
        super().__init__()
        self.setObjectName("DashContent")
        self._loader = logo_loader
        self._title_text = title
        self._cards: list[PosterTile] = []
        self._all_items: list = []
        self._cols = 5

        self._banner = _FeaturedBanner(eyebrow, logo_loader)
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
        # natural width, matching the redesign's chip rail.
        self._chip_scroll = QScrollArea()
        self._chip_scroll.setObjectName("ChipScroll")
        self._chip_scroll.setWidgetResizable(True)
        self._chip_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._chip_scroll.setFixedHeight(46)
        self._chip_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self._chip_scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self._chip_scroll.setWidget(chip_host)

        self._grid = QGridLayout()
        self._grid.setSpacing(16)
        self._grid.setContentsMargins(0, 0, 0, 0)
        grid_host = QWidget()
        grid_host.setLayout(self._grid)
        self._grid_host = grid_host

        head_row = QHBoxLayout()
        head_row.setSpacing(10)
        title = QLabel(self._title_text)
        title.setObjectName("LibraryTitle")
        self._count = QLabel("")
        self._count.setObjectName("LibraryCount")
        head_row.addWidget(title, 0, Qt.AlignmentFlag.AlignBottom)
        head_row.addWidget(self._count, 0, Qt.AlignmentFlag.AlignBottom)
        head_row.addStretch(1)
        # Library search: filters the whole loaded list (not just the visible
        # MAX_CARDS slice), so it's also the only way to reach titles past the
        # card cap. Debounced — rebuilding a grid of poster cards per
        # keystroke is heavy.
        self._search = QLineEdit()
        self._search.setObjectName("LibrarySearch")
        self._search.setPlaceholderText(f"Search {self._title_text.lower()}…")
        self._search.setClearButtonEnabled(True)
        self._search.setFixedWidth(230)
        self._search.addAction(
            nav_icon("search", theme.TEXT_DIM, 14),
            QLineEdit.ActionPosition.LeadingPosition,
        )
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(250)
        self._search_timer.timeout.connect(self._apply_search)
        self._search.textChanged.connect(
            lambda _t: self._search_timer.start()
        )
        head_row.addWidget(self._search)
        # Static "sort" affordance matching the design's header-right control —
        # this provider's API has no server-side sort, so it's visual only
        # (same "decorative, matches position/style" convention as the TV
        # Guide's #EpgFilterChip).
        sort_chip = QFrame()
        sort_chip.setObjectName("LibrarySortChip")
        sort_row = QHBoxLayout(sort_chip)
        sort_row.setContentsMargins(13, 8, 13, 8)
        sort_row.setSpacing(8)
        sort_icon = QLabel()
        sort_icon.setPixmap(nav_icon("sort", theme.TEXT_DIM, 14).pixmap(14, 14))
        sort_label = QLabel("Recently added")
        sort_label.setObjectName("LibrarySortChipText")
        sort_row.addWidget(sort_icon)
        sort_row.addWidget(sort_label)
        head_row.addWidget(sort_chip)

        # The library section (header/chips/grid) gets the design's 36px side
        # padding; the banner above stays full-bleed (no side padding).
        section = QVBoxLayout()
        section.setContentsMargins(36, 20, 36, 20)
        section.setSpacing(0)
        section.addLayout(head_row)
        section.addSpacing(14)
        section.addWidget(self._chip_scroll)
        section.addSpacing(20)
        section.addWidget(grid_host)
        section.addStretch(1)

        body = QVBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addWidget(self._banner)
        body.addLayout(section)
        inner = QWidget()
        inner.setObjectName("DashContent")
        inner.setLayout(body)

        scroll = QScrollArea()
        scroll.setObjectName("DashScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(inner)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(scroll)

    def set_categories(self, categories) -> None:
        while self._chip_row.count():
            item = self._chip_row.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        defs = [("All", None)] + [(c.name, c.id) for c in categories]
        total = 0
        for index, (label, cid) in enumerate(defs):
            chip = QPushButton(clean_name(label))
            chip.setObjectName("GenreChip")
            chip.setCheckable(True)
            chip.setCursor(Qt.CursorShape.PointingHandCursor)
            chip.setChecked(index == 0)
            chip.ensurePolished()  # apply the QSS font/padding before measuring
            w = chip.sizeHint().width()
            chip.setFixedWidth(w)   # never let the row crush the label
            total += w + self._chip_row.spacing()
            chip.clicked.connect(lambda _=False, c=cid: self.category_chosen.emit(c))
            self._chip_group.addButton(chip)
            self._chip_row.addWidget(chip)
        self._chip_row.addStretch(1)
        # Force the row to keep its full width so the scroll area scrolls
        # horizontally instead of compressing the chips into the viewport.
        self._chip_host.setMinimumWidth(total + 8)

    def set_items(self, items) -> None:
        self._all_items = list(items)
        if self._all_items:
            featured = max(
                self._all_items, key=lambda m: getattr(m, "rating", 0) or 0
            )
            self._banner.set_item(featured)
        # A fresh item list means a fresh context (category switch / reload):
        # clear any stale query without re-triggering the debounce timer.
        self._search.blockSignals(True)
        self._search.clear()
        self._search.blockSignals(False)
        self._rebuild_grid(self._all_items)

    def _apply_search(self) -> None:
        """Filter the full loaded list by the search text (display-name match,
        same clean_name() normalization the cards themselves show)."""
        query = self._search.text().strip().lower()
        items = self._all_items
        if query:
            items = [
                it for it in items if query in clean_name(it.name).lower()
            ]
        self._rebuild_grid(items)

    def _rebuild_grid(self, items) -> None:
        while self._grid.count():
            item = self._grid.takeAt(0)
            # Grab the widget ONCE: after setParent(None) the taken layout
            # item no longer reports it (widget() -> None), so the chained
            # item.widget().deleteLater() pattern raises mid-loop and leaves
            # the rest of the old grid behind.
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        self._cards = []
        items = list(items)
        n = len(items)
        total = len(getattr(self, "_all_items", items))
        if n and n != total:
            self._count.setText(f"{n:,} of {total:,} titles")
        else:
            self._count.setText(f"{n:,} title{'s' if n != 1 else ''}" if n else "")
        # Only build cards for the first MAX_CARDS items: each card is a heavy
        # QFrame that also kicks off a logo-fetch worker, so an unbounded "All"
        # list (tens of thousands of items) would otherwise hang/crash the app.
        for it in items[:MAX_CARDS]:
            card = PosterTile(it, self._loader)
            card.clicked.connect(self.item_chosen)
            self._cards.append(card)
        self._relayout()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        cols = max(1, (self.width() - 72) // (POSTER_W + 16))
        if cols != self._cols:
            self._cols = cols
            self._relayout()

    def _relayout(self) -> None:
        for i, card in enumerate(self._cards):
            self._grid.addWidget(card, i // self._cols, i % self._cols)


# --------------------------------------------------------------------------- #
class _DetailBackdrop(QFrame):
    """Full-bleed hero panel behind a Movie/Series detail page's poster+info
    column — the same violet gradient/stripe/glow/scrim treatment as
    ``_FeaturedBanner``, just a different fixed height per screen (452 for a
    movie, 340 for a series) and reusing the item's own art as the backdrop
    image, matching the design's ``movieDetail()``/``seriesDetail()``."""

    def __init__(self, height: int, logo_loader: _LoaderT | None = None) -> None:
        super().__init__()
        self.setObjectName("DetailBackdrop")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedHeight(height)
        self._loader = logo_loader
        self._backdrop: QPixmap | None = None
        self.body = QVBoxLayout(self)

    def set_source(self, icon: str | None) -> None:
        self._backdrop = None
        self.update()
        if icon and self._loader:
            self._loader(icon, self._set_backdrop)

    def _set_backdrop(self, pixmap: QPixmap) -> None:
        if not _qt_alive(self):
            return
        if pixmap is not None and not pixmap.isNull():
            self._backdrop = pixmap
            self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        _paint_hero_backdrop(p, QRectF(self.rect()), self._backdrop)
        p.end()


def _avatar_pixmap(text: str, size: int) -> QPixmap:
    """Neutral (not per-name hue) circular avatar for cast initials — the
    design's cast avatars are a fixed dark gradient, unlike the colourful
    per-title art used everywhere else in this file."""
    pm = QPixmap(size, size)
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
    font = QFont(theme.UI_FONT, max(9, int(size * 0.3)))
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


class MovieDetail(QWidget):
    play_requested = Signal(object)
    item_chosen = Signal(object)
    back_requested = Signal()
    download_requested = Signal(object)  # movie

    def __init__(self, logo_loader: _LoaderT | None = None) -> None:
        super().__init__()
        self.setObjectName("DashContent")
        self._loader = logo_loader
        self._movie = None

        self._backdrop = _DetailBackdrop(452, logo_loader)
        back = QPushButton("‹  Back")
        back.setObjectName("HeaderIconBtn")
        back.setCursor(Qt.CursorShape.PointingHandCursor)
        back.clicked.connect(self.back_requested)

        self._poster = QLabel()
        self._poster.setObjectName("DetailPoster")
        self._poster.setFixedSize(190, 284)
        self._poster.setAlignment(Qt.AlignmentFlag.AlignCenter)
        theme.add_shadow(self._poster, blur=40, y=18, alpha=128)

        self._title = QLabel("")
        self._title.setObjectName("DetailTitle")
        self._title.setWordWrap(True)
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
        self._genre_row.setSpacing(7)
        genre_host = QWidget()
        genre_host.setLayout(self._genre_row)
        self._synopsis = QLabel("")
        self._synopsis.setObjectName("DetailSynopsis")
        self._synopsis.setWordWrap(True)
        self._synopsis.setTextFormat(Qt.TextFormat.RichText)
        self._synopsis.setMaximumWidth(620)  # design's maxWidth — forces wrap
        _force_ltr(self._synopsis)

        play = QPushButton("  Play")
        play.setObjectName("HeroResume")
        play.setIcon(osd_icon("play", theme.WHITE, 15))
        play.setCursor(Qt.CursorShape.PointingHandCursor)
        play.clicked.connect(lambda: self._movie and self.play_requested.emit(self._movie))
        # Movie-detail Play button opts into the slightly tighter [size="detail"]
        # HeroResume padding (13x30) — distinct from the default 14x30 used by
        # the Aurora hero / login screens, which must NOT get this property.
        play.setProperty("size", "detail")
        play.style().unpolish(play)
        play.style().polish(play)
        trailer = QPushButton("  Trailer")
        trailer.setObjectName("HeroSecondary")
        trailer.setIcon(nav_icon("film_strip", theme.TEXT_HI, 15))
        trailer.setCursor(Qt.CursorShape.PointingHandCursor)
        plus_btn = QPushButton()
        plus_btn.setObjectName("DetailIconBtn")
        plus_btn.setIcon(nav_icon("plus", theme.TEXT_HI, 18))
        plus_btn.setFixedSize(46, 46)
        plus_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        plus_btn.setToolTip("Add to My List")
        share_btn = QPushButton()
        share_btn.setObjectName("DetailIconBtn")
        share_btn.setIcon(nav_icon("share", theme.TEXT_HI, 17))
        share_btn.setFixedSize(46, 46)
        share_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        share_btn.setToolTip("Share")
        dl_btn = QPushButton()
        dl_btn.setObjectName("DetailIconBtn")
        dl_btn.setIcon(nav_icon("download", theme.TEXT_HI, 18))
        dl_btn.setFixedSize(46, 46)
        dl_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        dl_btn.setToolTip("Download")
        dl_btn.clicked.connect(
            lambda: self._movie is not None and self.download_requested.emit(self._movie)
        )
        self._secondary = QHBoxLayout()
        self._secondary.setSpacing(10)
        self._secondary.addWidget(play)
        self._secondary.addWidget(trailer)
        self._secondary.addWidget(plus_btn)
        self._secondary.addWidget(share_btn)
        self._secondary.addWidget(dl_btn)
        self._secondary.addStretch(1)

        info_col = QVBoxLayout()
        info_col.setSpacing(0)
        info_col.addWidget(self._title)
        info_col.addSpacing(14)
        info_col.addLayout(self._meta_row)
        info_col.addSpacing(14)
        info_col.addWidget(genre_host)
        info_col.addSpacing(14)
        info_col.addWidget(self._synopsis)
        info_col.addSpacing(20)
        info_col.addLayout(self._secondary)

        hero = QHBoxLayout()
        hero.setSpacing(28)
        hero.addWidget(self._poster, 0, Qt.AlignmentFlag.AlignBottom)
        hero.addLayout(info_col, 1)

        self._backdrop.body.setContentsMargins(40, 24, 40, 34)
        self._backdrop.body.addWidget(back, 0, Qt.AlignmentFlag.AlignLeft)
        self._backdrop.body.addStretch(1)
        self._backdrop.body.addLayout(hero)

        self._cast_row = QHBoxLayout()
        self._cast_row.setSpacing(24)
        cast_host = QWidget()
        cast_host.setLayout(self._cast_row)
        self._cast_title = QLabel("Cast")
        self._cast_title.setObjectName("DetailSectionTitle")

        self._more_row = QHBoxLayout()
        self._more_row.setSpacing(16)
        more_host = QWidget()
        more_host.setLayout(self._more_row)
        more_title = QLabel("More like this")
        more_title.setObjectName("DetailSectionTitle")

        body = QVBoxLayout()
        body.setContentsMargins(40, 16, 40, 24)
        body.setSpacing(13)
        body.addWidget(self._cast_title)
        body.addWidget(cast_host)
        body.addSpacing(13)
        body.addWidget(more_title)
        body.addWidget(more_host)
        body.addStretch(1)

        page = QVBoxLayout()
        page.setContentsMargins(0, 0, 0, 0)
        page.setSpacing(0)
        page.addWidget(self._backdrop)
        page.addLayout(body)
        inner = QWidget()
        inner.setObjectName("DashContent")
        inner.setLayout(page)
        scroll = QScrollArea()
        scroll.setObjectName("DashScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(inner)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(scroll)

    def set_movie(self, movie, info: dict, more: list) -> None:
        self._movie = movie
        self._title.setText(clean_name(movie.name))
        details = (info or {}).get("info", {}) if isinstance(info, dict) else {}
        rating = details.get("rating") or getattr(movie, "rating", None)
        year = getattr(movie, "year", None) or str(details.get("releasedate") or "")[:4]
        dur = details.get("duration")
        self._fill_meta(rating, year, dur)
        quality = quality_of(movie.name)
        if quality:
            self._quality_chip.setText("4K" if quality == "4k" else "HD")
            self._quality_chip.setVisible(True)
        else:
            self._quality_chip.setVisible(False)
        gen = details.get("genre") or getattr(movie, "genre", None) or getattr(
            movie, "category", None
        )
        self._fill_genres(gen)
        self._synopsis.setText(
            _rich_wrap(
                clean_name(details.get("plot") or details.get("description") or "")
                or "No synopsis available.",
                160,
            )
        )
        self._poster.setPixmap(
            placeholder_pixmap(movie.name, QSize(190, 284), 14, 40)
        )
        if getattr(movie, "icon", None) and self._loader:
            self._loader(movie.icon, self._set_poster)
        self._backdrop.set_source(getattr(movie, "icon", None))
        self._fill_cast(details.get("cast") or details.get("actors") or "")
        self._fill_more([m for m in (more or []) if m.id != movie.id][:10])

    def _set_poster(self, pixmap: QPixmap) -> None:
        if not _qt_alive(self):
            return
        if pixmap is not None and not pixmap.isNull():
            self._poster.setPixmap(
                _cover(pixmap, QSize(190, 284))
            )

    def _fill_meta(self, rating, year, dur) -> None:
        """Rebuild the meta row: star+rating, year, then — only if a runtime
        is known — a single dot + runtime, finally the quality chip. Matches
        the design's ``rating  year  ·  runtime  chip`` spacing exactly: the
        dot sits *only* between year and runtime, nowhere else (see
        design.html's movieDetail() meta row)."""
        while self._meta_row.count():
            it = self._meta_row.takeAt(0)
            w = it.widget()
            if w is not None and w is not self._quality_chip:
                w.deleteLater()
        has_prior = False
        if rating:
            self._meta_row.addWidget(
                _rating_cluster(_rating_str(rating), 14, theme.mono(13, QFont.Weight.Bold), "bright", 5)
            )
            has_prior = True
        if year:
            self._meta_row.addWidget(
                _meta_label(str(year), "MetaMono", theme.mono(12, QFont.Weight.Medium), "dim")
            )
            has_prior = True
        if dur:
            if has_prior:
                self._meta_row.addWidget(_meta_dot())
            self._meta_row.addWidget(_meta_label(str(dur), "DetailMeta"))
        self._meta_row.addWidget(self._quality_chip)
        self._meta_row.addStretch(1)

    def _fill_genres(self, gen: str | None) -> None:
        while self._genre_row.count():
            item = self._genre_row.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for g in _split_genres(gen):
            chip = QLabel(g)
            chip.setObjectName("DetailGenreChip")
            self._genre_row.addWidget(chip)
        self._genre_row.addStretch(1)

    def _fill_cast(self, cast_str: str) -> None:
        while self._cast_row.count():
            item = self._cast_row.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        names = [c.strip() for c in str(cast_str).split(",") if c.strip()][:6]
        self._cast_title.setVisible(bool(names))
        for nm in names:
            cell = QWidget()
            cl = QHBoxLayout(cell)
            cl.setContentsMargins(0, 0, 0, 0)
            cl.setSpacing(11)
            av = QLabel()
            av.setFixedSize(44, 44)
            av.setPixmap(_avatar_pixmap(initials(nm), 44))
            label = QLabel(_elide(nm, 20))
            label.setObjectName("CastName")
            cl.addWidget(av)
            cl.addWidget(label)
            self._cast_row.addWidget(cell)
        self._cast_row.addStretch(1)

    def _fill_more(self, items) -> None:
        while self._more_row.count():
            item = self._more_row.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for it in items:
            card = PosterTile(it, self._loader)
            card.clicked.connect(self.item_chosen)
            self._more_row.addWidget(card)
        self._more_row.addStretch(1)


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
        self.library = MediaLibrary("FEATURED FILM", logo_loader, title="Movies")
        self.detail = MovieDetail(logo_loader)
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

    def set_items(self, items) -> None:
        self._items = list(items)
        self.library.set_items(items)

    def items(self) -> list:
        return self._items

    def show_detail(self, movie, info: dict) -> None:
        self.detail.set_movie(movie, info, self._items)
        self._stack.setCurrentWidget(self.detail)

    def _show_library(self) -> None:
        self._stack.setCurrentWidget(self.library)


# --------------------------------------------------------------------------- #
class _Thumb(QWidget):
    """Episode thumbnail: cover/gradient + a circular play glyph + duration
    chip + (if known) a bottom progress bar."""

    def __init__(self, name, duration, icon=None, logo_loader=None, progress=None) -> None:
        super().__init__()
        self.setFixedSize(168, 95)
        self._cover: QPixmap | None = None
        self._hue = hue_for(name)
        self._initials = initials(name)
        self._dur = str(duration) if duration else ""
        # Not part of Episode today (no resume-position field yet) — read
        # defensively so a future continue-watching field "just works" here.
        self._progress = progress
        if icon and logo_loader:
            logo_loader(icon, self._set_cover)

    def _set_cover(self, pixmap: QPixmap) -> None:
        if not _qt_alive(self):
            return
        if pixmap is not None and not pixmap.isNull():
            self._cover = pixmap
            self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect())
        path = QPainterPath()
        path.addRoundedRect(rect, 10, 10)
        p.setClipPath(path)
        if self._cover is not None and not self._cover.isNull():
            sp = _cover(self._cover, self.size())
            p.drawPixmap(int((self.width() - sp.width()) / 2), 0, sp)
        else:
            paint_hue_block(p, rect, rect, self._hue, self._initials, 20)
            _diagonal_stripe(p, rect, spacing=13)
        p.fillRect(rect, _tinted(theme.APP_BG, 60))
        # centred play glyph, on a translucent circular backing
        cx, cy = self.width() / 2, self.height() / 2
        circle = QRectF(cx - 17, cy - 17, 34, 34)
        p.setBrush(_tinted(theme.APP_BG, 140))
        p.setPen(QPen(_tinted(theme.WHITE, 76), 1))
        p.drawEllipse(circle)
        p.setBrush(QColor(theme.WHITE))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPolygon(
            QPolygonF([
                QPointF(cx - 5, cy - 7), QPointF(cx - 5, cy + 7), QPointF(cx + 8, cy)
            ])
        )
        if self._dur:
            p.setClipping(False)
            p.setFont(theme.mono(9, QFont.Weight.DemiBold))
            w = p.fontMetrics().horizontalAdvance(self._dur) + 12
            chip = QRectF(self.width() - w - 7, self.height() - 22, w, 16)
            cpath = QPainterPath()
            cpath.addRoundedRect(chip, 5, 5)
            p.fillPath(cpath, _tinted(theme.APP_BG, 178))
            p.setPen(QColor(theme.WHITE))
            p.drawText(chip, int(Qt.AlignmentFlag.AlignCenter), self._dur)
        if self._progress is not None:
            p.setClipPath(path)
            track = QRectF(0, self.height() - 3, self.width(), 3)
            p.fillRect(track, _tinted(theme.TEXT_HI, 51))
            fill = QRectF(0, self.height() - 3, self.width() * max(0.0, min(1.0, self._progress)), 3)
            p.fillRect(fill, QColor(theme.ACCENT))
        p.end()


class _EpisodeRow(QFrame):
    clicked = Signal(object)
    download_requested = Signal(object)  # episode

    def __init__(self, episode, logo_loader=None, fallback_icon=None, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("EpisodeRow")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._ep = episode
        # Not part of Episode today (no resume-position/watched field yet) —
        # read defensively so a future continue-watching field "just works".
        progress = getattr(episode, "progress", None)
        in_progress = progress is not None and 0 < progress < 1
        self.setProperty("inProgress", in_progress)
        # Many panels omit per-episode stills — fall back to the series cover
        # (the show's real art, not a fake) so rows aren't all gradient blocks.
        thumb = _Thumb(
            episode.title, episode.duration,
            episode.icon or fallback_icon, logo_loader, progress,
        )
        title_row = QHBoxLayout()
        title_row.setSpacing(9)
        title = QLabel(f"E{episode.episode}   ·   {clean_name(episode.title)}")
        title.setObjectName("EpisodeTitle")
        _force_ltr(title)
        title_row.addWidget(title)
        if progress is not None and progress >= 1:
            badge = QLabel("Watched")
            badge.setObjectName("EpisodeWatched")
            icon_lbl = QLabel()
            icon_lbl.setPixmap(nav_icon("check_circle", theme.OK, 12).pixmap(12, 12))
            title_row.addWidget(icon_lbl)
            title_row.addWidget(badge)
        elif in_progress:
            resume = QLabel(f"{round(progress * 100)}%   ·   resume")
            resume.setObjectName("EpisodeResume")
            resume.setFont(theme.mono(10, QFont.Weight.DemiBold))
            title_row.addWidget(resume)
        title_row.addStretch(1)
        plot = QLabel()
        plot.setObjectName("EpisodePlot")
        plot.setWordWrap(True)
        plot.setTextFormat(Qt.TextFormat.RichText)
        plot.setMaximumWidth(660)  # design's maxWidth — forces wrap
        plot.setText(_rich_wrap(_elide(clean_name(episode.plot or ""), 160), 155))
        _force_ltr(plot)
        col = QVBoxLayout()
        col.setSpacing(5)
        col.addStretch(1)
        col.addLayout(title_row)
        col.addWidget(plot)
        col.addStretch(1)
        dl_btn = QPushButton()
        dl_btn.setObjectName("EpisodeDownloadBtn")
        dl_btn.setIcon(nav_icon("download", theme.TEXT_FAINT, 16))
        dl_btn.setIconSize(QSize(16, 16))
        dl_btn.setFixedSize(32, 32)
        dl_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        dl_btn.setToolTip("Download episode")
        # A child QPushButton consumes the press, so this never also triggers
        # the row's own click-to-play mouseReleaseEvent.
        dl_btn.clicked.connect(lambda: self.download_requested.emit(self._ep))
        more = QLabel()
        more.setPixmap(nav_icon("dots_vertical", theme.TEXT_FAINT, 18).pixmap(18, 18))
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 12, 12, 12)
        row.setSpacing(16)
        row.addWidget(thumb, 0, Qt.AlignmentFlag.AlignTop)
        row.addLayout(col, 1)
        row.addWidget(dl_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(more, 0, Qt.AlignmentFlag.AlignVCenter)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(
            event.position().toPoint()
        ):
            self.clicked.emit(self._ep)
        super().mouseReleaseEvent(event)


class SeriesDetail(QWidget):
    play_requested = Signal(object)   # Episode
    back_requested = Signal()
    download_requested = Signal(object)  # Episode

    def __init__(self, logo_loader: _LoaderT | None = None) -> None:
        super().__init__()
        self.setObjectName("DashContent")
        self._loader = logo_loader
        self._by_season: dict[int, list] = {}
        self._series_icon: str | None = None  # episode-thumb fallback art

        self._backdrop = _DetailBackdrop(340, logo_loader)
        back = QPushButton("‹  Back")
        back.setObjectName("HeaderIconBtn")
        back.setCursor(Qt.CursorShape.PointingHandCursor)
        back.clicked.connect(self.back_requested)

        self._poster = QLabel()
        self._poster.setObjectName("DetailPoster")
        self._poster.setFixedSize(176, 258)
        self._poster.setAlignment(Qt.AlignmentFlag.AlignCenter)
        theme.add_shadow(self._poster, blur=40, y=18, alpha=128)
        eyebrow = QLabel("SERIES")
        eyebrow.setObjectName("FeaturedEyebrow")
        _force_ltr(eyebrow)
        theme.track(eyebrow, 2)
        self._title = QLabel("")
        self._title.setObjectName("DetailTitle")
        self._title.setWordWrap(True)
        _force_ltr(self._title)
        theme.track(self._title, -1.2)
        # Meta row: star+rating / year / "N seasons" / genres as separate
        # segments (mixed mono/plain fonts+colors, see ``_meta_label``)
        # instead of one baked string — matches the design's inline flex-span
        # composition.
        self._meta_row = QHBoxLayout()
        self._meta_row.setSpacing(12)
        meta_host = QWidget()
        meta_host.setLayout(self._meta_row)
        self._synopsis = QLabel("")
        self._synopsis.setObjectName("DetailSynopsis")
        self._synopsis.setWordWrap(True)
        self._synopsis.setTextFormat(Qt.TextFormat.RichText)
        self._synopsis.setMaximumWidth(680)  # design's maxWidth — forces wrap
        _force_ltr(self._synopsis)
        self._resume = QPushButton("  Resume")
        self._resume.setObjectName("HeroResume")
        self._resume.setIcon(osd_icon("play", theme.WHITE, 14))
        self._resume.setCursor(Qt.CursorShape.PointingHandCursor)
        self._resume.clicked.connect(self._resume_clicked)
        # Series-detail Resume button opts into the tighter [size="series"]
        # HeroResume padding (12x26) — distinct from the default 14x30 used by
        # the Aurora hero / login screens, which must NOT get this property.
        self._resume.setProperty("size", "series")
        self._resume.style().unpolish(self._resume)
        self._resume.style().polish(self._resume)
        mylist = QPushButton("  My List")
        mylist.setObjectName("HeroSecondary")
        mylist.setIcon(nav_icon("plus", theme.TEXT_HI, 15))
        mylist.setCursor(Qt.CursorShape.PointingHandCursor)
        btns = QHBoxLayout()
        btns.setSpacing(10)
        btns.addWidget(self._resume)
        btns.addWidget(mylist)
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
        content = QVBoxLayout()
        content.setContentsMargins(40, 24, 40, 34)
        content.addWidget(back, 0, Qt.AlignmentFlag.AlignLeft)
        content.addStretch(1)
        content.addLayout(info_col)
        self._backdrop.body.addLayout(content)

        self._tab_row = QHBoxLayout()
        self._tab_row.setSpacing(8)
        self._tab_group = QButtonGroup(self)
        self._tab_group.setExclusive(True)
        tab_host = QWidget()
        tab_host.setLayout(self._tab_row)
        self._ep_count = QLabel("")
        self._ep_count.setObjectName("LibraryCount")
        tab_row_outer = QHBoxLayout()
        tab_row_outer.addWidget(tab_host)
        tab_row_outer.addStretch(1)
        tab_row_outer.addWidget(self._ep_count, 0, Qt.AlignmentFlag.AlignVCenter)

        self._ep_list = QVBoxLayout()
        self._ep_list.setSpacing(8)
        ep_host = QWidget()
        ep_host.setLayout(self._ep_list)

        body = QVBoxLayout()
        body.setContentsMargins(40, 18, 40, 26)
        body.setSpacing(0)
        body.addLayout(tab_row_outer)
        body.addSpacing(16)
        body.addWidget(ep_host)
        body.addStretch(1)

        page = QVBoxLayout()
        page.setContentsMargins(0, 0, 0, 0)
        page.setSpacing(0)
        page.addWidget(self._backdrop)
        page.addLayout(body)
        inner = QWidget()
        inner.setObjectName("DashContent")
        inner.setLayout(page)
        scroll = QScrollArea()
        scroll.setObjectName("DashScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(inner)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(scroll)

    def set_series(self, series, info: dict, episodes) -> None:
        self._title.setText(clean_name(series.name))
        details = (info or {}).get("info", {}) if isinstance(info, dict) else {}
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
        seasons = sorted(self._by_season)
        rating = details.get("rating") or getattr(series, "rating", None)
        year = getattr(series, "year", None) or str(details.get("releaseDate") or "")[:4]
        season_txt = (
            f"{len(seasons)} season{'s' if len(seasons) != 1 else ''}" if seasons else ""
        )
        gen = details.get("genre") or getattr(series, "genre", None)
        self._fill_meta(rating, year, season_txt, clean_name(gen) if gen else "")
        target = self._resume_target()
        self._resume.setText(
            f"  Resume S{target.season} · E{target.episode}" if target is not None else "  Resume"
        )
        self._synopsis.setText(
            _rich_wrap(
                clean_name(
                    details.get("plot")
                    or details.get("description")
                    or getattr(series, "plot", None)
                    or ""
                )
                or "No synopsis available.",
                160,
            )
        )
        self._poster.setPixmap(placeholder_pixmap(series.name, QSize(176, 258), 14, 38))
        if getattr(series, "icon", None) and self._loader:
            self._loader(series.icon, self._set_poster)

        while self._tab_row.count():
            it = self._tab_row.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        for index, season in enumerate(seasons):
            tab = QPushButton(f"Season {season}")
            tab.setObjectName("SeasonTab")
            tab.setCheckable(True)
            tab.setCursor(Qt.CursorShape.PointingHandCursor)
            tab.setChecked(index == 0)
            tab.clicked.connect(lambda _=False, s=season: self._show_season(s))
            self._tab_group.addButton(tab)
            self._tab_row.addWidget(tab)
        self._tab_row.addStretch(1)
        if seasons:
            self._show_season(seasons[0])

    def _set_poster(self, pixmap: QPixmap) -> None:
        if not _qt_alive(self):
            return
        if pixmap is not None and not pixmap.isNull():
            self._poster.setPixmap(_cover(pixmap, QSize(176, 258)))

    def _fill_meta(self, rating, year, season_txt: str, genre_txt: str) -> None:
        """Rebuild the meta row: star+rating, year, then a dot before each of
        "N seasons" / genres that's actually present — matches the design's
        ``rating  year  ·  N seasons  ·  genre`` spacing (see design.html's
        seriesDetail() meta row)."""
        while self._meta_row.count():
            it = self._meta_row.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        has_prior = False
        if rating:
            self._meta_row.addWidget(
                _rating_cluster(_rating_str(rating), 14, theme.mono(13, QFont.Weight.Bold), "bright", 5)
            )
            has_prior = True
        if year:
            self._meta_row.addWidget(
                _meta_label(str(year), "MetaMono", theme.mono(12, QFont.Weight.Medium), "dim")
            )
            has_prior = True
        for text in (season_txt, genre_txt):
            if not text:
                continue
            if has_prior:
                self._meta_row.addWidget(_meta_dot())
            self._meta_row.addWidget(_meta_label(text, "DetailMeta"))
            has_prior = True
        self._meta_row.addStretch(1)

    def _show_season(self, season: int) -> None:
        while self._ep_list.count():
            it = self._ep_list.takeAt(0)
            # Grab the widget ONCE: after setParent(None) the taken layout
            # item no longer reports it (widget() -> None), so the chained
            # it.widget().deleteLater() pattern raises on the first row and
            # eats exactly one episode per season click.
            w = it.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        for ep in self._by_season.get(season, []):
            row = _EpisodeRow(ep, self._loader, fallback_icon=self._series_icon)
            row.clicked.connect(self.play_requested)
            row.download_requested.connect(self.download_requested)
            self._ep_list.addWidget(row)

    def _resume_target(self):
        """The episode "Resume" plays — first episode of the first season.
        No resume-position field exists on ``Episode`` yet (see ``_Thumb``/
        ``_EpisodeRow`` docstrings), so this is the same naive pick the
        design's static mock implies, not a real continue-watching lookup."""
        for season in sorted(self._by_season):
            eps = self._by_season[season]
            if eps:
                return eps[0]
        return None

    def _resume_clicked(self) -> None:
        target = self._resume_target()
        if target is not None:
            self.play_requested.emit(target)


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
        self.library = MediaLibrary("FEATURED SERIES", logo_loader, title="Series")
        self.detail = SeriesDetail(logo_loader)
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

    def set_items(self, items) -> None:
        self._items = list(items)
        self.library.set_items(items)

    def items(self) -> list:
        return self._items

    def show_detail(self, series, info: dict, episodes) -> None:
        self.detail.set_series(series, info, episodes)
        self._stack.setCurrentWidget(self.detail)

    def _show_library(self) -> None:
        self._stack.setCurrentWidget(self.library)
