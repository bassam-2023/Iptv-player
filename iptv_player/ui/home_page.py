"""Home / dashboard: a premium streaming-style start screen.

Layout:  [ left sidebar nav ] [ content stack ]

The content stack holds the dashboard (continue-watching hero, playlists,
recently-watched, favorites), plus Favorites / Search / Settings / Coming-Soon
sub-pages reached from the sidebar. It is pure UI: it emits signals that
:class:`MainWindow` wires to its existing playback / profile handlers, so no
stream-loading or playback logic lives here.
"""

from __future__ import annotations

import datetime
from collections.abc import Callable

from PySide6.QtCore import QPoint, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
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
    QListWidget,
    QListWidgetItem,
    QMenu,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from . import theme
from .epg_guide import EpgGuide
from .icons import (
    category_icon,
    channel_icon,
    nav_icon,
    osd_icon,
    paint_hue_block,
    placeholder_pixmap,
)
from .textfmt import clean_name, hue_for, initials, quality_of
from .vod_page import MoviesPage, SeriesPage

SIDEBAR_W = 232
SIDEBAR_W_COLLAPSED = 62
_CARD_W, _CARD_H = 232, 128  # landscape carousel tile
_SPOT_H = 360                # cinematic hero height
_HERO_LOGO = QSize(150, 86)
_ROLE = Qt.ItemDataRole.UserRole

# content-stack page indices
(PAGE_DASH, PAGE_LIVE, PAGE_FAV, PAGE_SEARCH, PAGE_SETTINGS, PAGE_GUIDE,
 PAGE_MOVIES, PAGE_SERIES) = range(8)


class _Clickable(QFrame):
    """A frame that emits ``clicked`` on a left-click release inside its bounds."""

    clicked = Signal()

    def __init__(self, object_name: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName(object_name)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._pressed = False

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = True
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if (
            self._pressed
            and event.button() == Qt.MouseButton.LeftButton
            and self.rect().contains(event.position().toPoint())
        ):
            self.clicked.emit()
        self._pressed = False
        super().mouseReleaseEvent(event)


def _tinted(token: str, alpha: int) -> QColor:
    """A theme colour at a given 0–255 alpha (keeps colours in theme.py)."""
    c = QColor(token)
    c.setAlpha(alpha)
    return c


class _Billboard(QFrame):
    """Spotlight hero. QSS paints the GRAD_HERO base; if a backdrop pixmap is
    set (VOD posters later) it's cover-painted with a bottom scrim instead."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("HeroBillboard")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._backdrop: QPixmap | None = None

    def set_backdrop(self, pixmap: QPixmap | None) -> None:
        self._backdrop = pixmap
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        if self._backdrop is None or self._backdrop.isNull():
            super().paintEvent(event)  # QSS GRAD_HERO background
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()), 20, 20)
        p.setClipPath(path)
        scaled = self._backdrop.scaled(
            self.size(),
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        p.drawPixmap(
            (self.width() - scaled.width()) // 2,
            (self.height() - scaled.height()) // 2,
            scaled,
        )
        grad = QLinearGradient(0, 0, 0, self.height())
        grad.setColorAt(0.0, _tinted(theme.APP_BG, 40))
        grad.setColorAt(0.55, _tinted(theme.APP_BG, 150))
        grad.setColorAt(1.0, _tinted(theme.APP_BG, 235))
        p.fillRect(self.rect(), QBrush(grad))
        p.setClipping(False)
        p.setPen(_tinted(theme.ACCENT, 110))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 20, 20)
        p.end()


class _SpotlightHero(QFrame):
    """Full-bleed cinematic hero: featured-channel art (gradient + initials, or a
    real backdrop) painted with stripes, a radial glow and scrims, plus a floating
    utility bar (top) and a bottom-left content block. Presentation only — it emits
    signals the HomePage wires to existing handlers."""

    watch_clicked = Signal()
    guide_clicked = Signal()
    favorite_clicked = Signal()
    search_clicked = Signal()
    profile_clicked = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("SpotHero")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setMinimumHeight(_SPOT_H)
        self._backdrop: QPixmap | None = None
        self._hue = hue_for("IPTV Player")
        self._has_content = False

        root = QVBoxLayout(self)
        root.setContentsMargins(40, 18, 40, 34)
        root.setSpacing(0)

        # --- floating utility bar (top-right) -------------------------- #
        util = QHBoxLayout()
        util.setSpacing(10)
        util.addStretch(1)
        # search pill — translucent field-style chip
        self._search_pill = _Clickable("SpotSearchPill")
        self._search_pill.setMinimumWidth(220)
        self._search_pill.clicked.connect(self.search_clicked)
        sp_row = QHBoxLayout(self._search_pill)
        sp_row.setContentsMargins(14, 9, 14, 9)
        sp_row.setSpacing(9)
        sp_icon = QLabel()
        sp_icon.setPixmap(nav_icon("search", theme.TEXT, 15).pixmap(15, 15))
        sp_text = QLabel("Search channels…")
        sp_text.setObjectName("SpotSearchText")
        sp_row.addWidget(sp_icon, 0, Qt.AlignmentFlag.AlignVCenter)
        sp_row.addWidget(sp_text)
        sp_row.addStretch(1)
        # profile chip — gradient avatar + name + caret
        self._profile_chip = _Clickable("SpotProfileChip")
        self._profile_chip.clicked.connect(self.profile_clicked)
        pc_row = QHBoxLayout(self._profile_chip)
        pc_row.setContentsMargins(8, 7, 12, 7)
        pc_row.setSpacing(8)
        self._profile_avatar = QLabel()
        self._profile_avatar.setFixedSize(26, 26)
        self._profile_name = QLabel("—")
        self._profile_name.setObjectName("SpotProfileName")
        pc_caret = QLabel()
        pc_caret.setPixmap(nav_icon("caret", theme.TEXT, 12).pixmap(12, 12))
        pc_caret.setObjectName("SpotProfileCaret")
        pc_row.addWidget(self._profile_avatar, 0, Qt.AlignmentFlag.AlignVCenter)
        pc_row.addWidget(self._profile_name)
        pc_row.addWidget(pc_caret, 0, Qt.AlignmentFlag.AlignVCenter)
        util.addWidget(self._search_pill)
        util.addWidget(self._profile_chip)
        root.addLayout(util)
        root.addStretch(1)

        # --- bottom-left content block --------------------------------- #
        eyebrow_row = QHBoxLayout()
        eyebrow_row.setSpacing(10)
        self._live = QWidget()
        self._live.setObjectName("LivePill")
        live_row = QHBoxLayout(self._live)
        live_row.setContentsMargins(0, 0, 0, 0)
        live_row.setSpacing(5)
        live_row.addWidget(theme.LiveDot(theme.LIVE, 6))
        live_text = QLabel("LIVE")
        live_text.setObjectName("LivePillText")
        ltf = theme.mono(10, QFont.Weight.Bold)
        ltf.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1)
        live_text.setFont(ltf)
        live_row.addWidget(live_text)
        eyebrow = QLabel("FEATURED NOW")
        eyebrow.setObjectName("SpotEyebrow")
        ef = eyebrow.font()
        ef.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 2)
        eyebrow.setFont(ef)
        eyebrow_row.addWidget(self._live)
        eyebrow_row.addWidget(eyebrow)
        eyebrow_row.addStretch(1)

        self._logo = QLabel()
        self._logo.setObjectName("SpotLogo")
        self._logo.setFixedSize(52, 52)
        self._logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        # Absolute-left + LTR: provider channel names are often RTL (Arabic);
        # without this an RTL title hugs the right edge of its own column
        # instead of sitting next to the logo (see _FeaturedBanner for the
        # same fix applied to the Movies/Series featured banner).
        _left = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignAbsolute
        self._title = QLabel("Nothing playing yet")
        self._title.setObjectName("SpotTitle")
        self._title.setWordWrap(True)
        self._title.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self._title.setAlignment(_left | Qt.AlignmentFlag.AlignVCenter)
        tf = self._title.font()
        tf.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, -1.2)
        self._title.setFont(tf)
        title_row = QHBoxLayout()
        title_row.setSpacing(16)
        title_row.addWidget(self._logo, 0, Qt.AlignmentFlag.AlignVCenter)
        title_row.addWidget(self._title, 1, Qt.AlignmentFlag.AlignVCenter)

        self._program = QLabel("")
        self._program.setObjectName("SpotProgram")
        self._program.setWordWrap(True)
        self._program.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self._program.setAlignment(_left)
        self._sub = QLabel("")
        self._sub.setObjectName("SpotSub")
        self._sub.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self._sub.setAlignment(_left)
        self._progress = QProgressBar()
        self._progress.setObjectName("HeroProgress")
        self._progress.setRange(0, 1000)
        self._progress.setTextVisible(False)
        self._progress.setFixedHeight(4)
        self._progress.setMaximumWidth(420)
        self._progress.hide()

        self._watch = QPushButton("  Watch live")
        self._watch.setObjectName("SpotWatch")
        self._watch.setIcon(osd_icon("play", theme.APP_BG, 15))
        self._watch.setCursor(Qt.CursorShape.PointingHandCursor)
        self._watch.clicked.connect(self.watch_clicked)
        self._fav = QPushButton("  Favorite")
        self._fav.setObjectName("SpotGlassBtn")
        self._fav.setIcon(nav_icon("star", theme.WHITE, 15))
        self._fav.setCursor(Qt.CursorShape.PointingHandCursor)
        self._fav.clicked.connect(self.favorite_clicked)
        self._guide_btn = QPushButton("  Guide")
        self._guide_btn.setObjectName("SpotGlassBtn")
        self._guide_btn.setIcon(nav_icon("guide", theme.WHITE, 15))
        self._guide_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._guide_btn.clicked.connect(self.guide_clicked)
        btns = QHBoxLayout()
        btns.setSpacing(11)
        btns.addWidget(self._watch)
        btns.addWidget(self._fav)
        btns.addWidget(self._guide_btn)
        btns.addStretch(1)

        block = QVBoxLayout()
        block.setSpacing(10)
        block.addLayout(eyebrow_row)
        block.addLayout(title_row)
        block.addWidget(self._program)
        block.addWidget(self._sub)
        block.addWidget(self._progress)
        block.addSpacing(4)
        block.addLayout(btns)
        host = QWidget()
        host.setLayout(block)
        host.setMaximumWidth(640)
        wrap = QHBoxLayout()
        wrap.setContentsMargins(0, 0, 0, 0)
        wrap.addWidget(host)
        wrap.addStretch(1)
        root.addLayout(wrap)

    # -- data ---------------------------------------------------------- #
    def set_profile(self, name: str) -> None:
        label = clean_name(name) or "—"
        self._profile_name.setText(label)
        self._profile_avatar.setPixmap(
            placeholder_pixmap(name or "?", QSize(26, 26), 8, 12)
        )

    def set_featured(self, name: str | None, logo: QPixmap | None) -> None:
        self._has_content = bool(name)
        self._hue = hue_for(name or "IPTV Player")
        self._title.setText(clean_name(name) if name else "Nothing playing yet")
        self._live.setVisible(self._has_content)
        self._watch.setVisible(self._has_content)
        self._fav.setVisible(self._has_content)
        if logo is not None and not logo.isNull():
            self.set_logo(logo)
        else:
            self._logo.setPixmap(
                placeholder_pixmap(name or "IPTV", QSize(52, 52), 14, 18)
            )
        self.update()

    def set_logo(self, logo: QPixmap) -> None:
        if logo is not None and not logo.isNull():
            self._logo.setPixmap(
                logo.scaled(
                    QSize(52, 52),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )

    def set_program(self, program: str, sub: str, fraction, live: bool) -> None:
        self._program.setText(program or "")
        self._sub.setText(sub or "")
        if fraction is not None and fraction > 0:
            self._progress.setValue(int(max(0.0, min(1.0, fraction)) * 1000))
            self._progress.show()
        else:
            self._progress.hide()

    def set_backdrop(self, pixmap: QPixmap | None) -> None:
        self._backdrop = pixmap
        self.update()

    # -- paint --------------------------------------------------------- #
    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w, h = self.width(), self.height()
        rect = self.rect()
        has_bg = self._backdrop is not None and not self._backdrop.isNull()
        if has_bg:
            sp = self._backdrop.scaled(
                self.size(),
                Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            p.drawPixmap((w - sp.width()) // 2, (h - sp.height()) // 2, sp)
            p.fillRect(rect, _tinted(theme.APP_BG, 140))  # ~55% wash
        else:
            base = QLinearGradient(0, 0, w, h)
            base.setColorAt(0.0, QColor.fromHsl(self._hue, 110, 56))
            base.setColorAt(1.0, QColor.fromHsl(self._hue, 120, 24))
            p.fillRect(rect, QBrush(base))
        # diagonal stripe texture
        p.setPen(QPen(QColor(255, 255, 255, 10), 1))
        x = -h
        while x < w:
            p.drawLine(x, h, x + h, 0)
            x += 15
        # radial glow top-right
        glow = QRadialGradient(w * 0.9, -70, 400)
        glow.setColorAt(0.0, QColor.fromHsl(self._hue, 150, 46, 102))
        glow.setColorAt(1.0, QColor.fromHsl(self._hue, 150, 46, 0))
        p.fillRect(rect, QBrush(glow))
        # left -> right scrim (keeps the bottom-left content readable)
        left = QLinearGradient(0, 0, w, 0)
        left.setColorAt(0.0, _tinted(theme.APP_BG, 215))
        left.setColorAt(0.48, _tinted(theme.APP_BG, 120))
        left.setColorAt(0.80, _tinted(theme.APP_BG, 0))
        p.fillRect(rect, QBrush(left))
        # bottom scrim
        bottom = QLinearGradient(0, h - 130, 0, h)
        bottom.setColorAt(0.0, _tinted(theme.APP_BG, 0))
        bottom.setColorAt(1.0, _tinted(theme.APP_BG, 235))
        p.fillRect(QRectF(0, h - 130, w, 130), QBrush(bottom))
        p.end()


class _BackdropTile(QFrame):
    """Landscape carousel card art: gradient/logo backdrop + scrim + name + chips
    (visual only — the clickable wrapper is built in ``_make_tile``)."""

    def __init__(
        self,
        name: str,
        live: bool = True,
        quality: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("BackdropTile")
        self.setFixedSize(_CARD_W, _CARD_H)
        self._pix: QPixmap | None = None
        self._hue = hue_for(name)
        self._initials = initials(name)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(0)
        top = QHBoxLayout()
        top.setSpacing(6)
        if live:
            chip = QLabel("● LIVE")
            chip.setObjectName("LiveChip")
            chip.setFont(theme.mono(9, QFont.Weight.Bold))
            top.addWidget(chip)
        top.addStretch(1)
        if quality in ("4k", "hd"):
            q = QLabel("4K" if quality == "4k" else "HD")
            q.setObjectName("UhdChip" if quality == "4k" else "HdChip")
            q.setFont(theme.mono(8, QFont.Weight.Bold))
            top.addWidget(q)
        lay.addLayout(top)
        lay.addStretch(1)
        nm = QLabel(_elide(clean_name(name), 30))
        nm.setObjectName("TileNameLand")
        nm.setWordWrap(True)
        nm.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        nm.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignAbsolute)
        lay.addWidget(nm)

    def set_backdrop(self, pixmap: QPixmap | None) -> None:
        self._pix = pixmap
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()), 14, 14)
        p.setClipPath(path)
        if self._pix is not None and not self._pix.isNull():
            # real logo: neutral base + contained logo (never stretched)
            base = QLinearGradient(0, 0, self.width(), self.height())
            base.setColorAt(0.0, _tinted(theme.ACCENT_DEEP, 70))
            base.setColorAt(1.0, QColor(theme.CARD))
            p.fillRect(self.rect(), QBrush(base))
            box = QSize(int(self.width() * 0.82), int(self.height() * 0.60))
            sp = self._pix.scaled(
                box,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            x = (self.width() - sp.width()) // 2
            y = max(8, (int(self.height() * 0.62) - sp.height()) // 2 + 4)
            p.drawPixmap(x, y, sp)
        else:
            # no logo: vivid per-channel gradient + call-sign initials
            paint_hue_block(
                p,
                QRectF(self.rect()),
                QRectF(0, 0, self.width(), self.height() * 0.66),
                self._hue,
                self._initials,
                28,
            )
        # bottom scrim so the name reads
        scrim = QLinearGradient(0, 0, 0, self.height())
        scrim.setColorAt(0.0, _tinted(theme.APP_BG, 0))
        scrim.setColorAt(0.5, _tinted(theme.APP_BG, 60))
        scrim.setColorAt(1.0, _tinted(theme.APP_BG, 220))
        p.fillRect(self.rect(), QBrush(scrim))
        # hairline border
        p.setClipping(False)
        p.setPen(_tinted(theme.WHITE, 28))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 14, 14)
        p.end()


def _search_meta(kind: str, obj) -> str:
    if kind == "channel":
        return clean_name(getattr(obj, "category", "") or "Live")
    if kind == "category":
        return "Category"
    if kind == "playlist":
        return _host_label(getattr(obj, "host", ""))
    if kind == "movie":
        bits = [getattr(obj, "year", None), getattr(obj, "category", None)]
        return clean_name(" · ".join(b for b in bits if b)) or "Movie"
    if kind == "series":
        return clean_name(getattr(obj, "genre", None) or "Series")
    return ""


class _SearchRow(QFrame):
    """A grouped search result: logo/initials + name + meta (+ LIVE for channels)."""

    clicked = Signal(str, object)

    def __init__(self, kind: str, obj, highlighted: bool = False, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("SearchRow")
        self.setProperty("first", highlighted)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._kind = kind
        self._obj = obj
        name = clean_name(getattr(obj, "name", str(obj)))
        if kind in ("category", "playlist"):
            # category/playlist rows: a 40px icon block (squares-four / stack)
            # instead of a per-name gradient — matches the design's res() else.
            logo = QFrame()
            logo.setObjectName("SearchRowIconBlock")
            logo.setFixedSize(40, 40)
            icon_lay = QVBoxLayout(logo)
            icon_lay.setContentsMargins(0, 0, 0, 0)
            icon_lbl = QLabel()
            icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            icon_kind = "stack" if kind == "playlist" else "guide"
            icon_lbl.setPixmap(nav_icon(icon_kind, theme.ACCENT_HI, 18).pixmap(18, 18))
            icon_lay.addWidget(icon_lbl)
        else:
            logo = QLabel()
            logo.setObjectName("SearchRowLogo")
            logo.setFixedSize(40, 40)
            logo.setPixmap(placeholder_pixmap(name, QSize(40, 40), 10, 15))
        _left = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignAbsolute
        title = QLabel(_elide(name, 52))
        title.setObjectName("SearchRowName")
        title.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        title.setAlignment(_left)
        meta = QLabel(_elide(_search_meta(kind, obj), 60))
        meta.setObjectName("SearchRowMeta")
        meta.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        meta.setAlignment(_left)
        col = QVBoxLayout()
        col.setSpacing(2)
        col.addWidget(title)
        col.addWidget(meta)
        row = QHBoxLayout(self)
        row.setContentsMargins(13, 11, 13, 11)
        row.setSpacing(13)
        row.addWidget(logo)
        row.addLayout(col, 1)
        if kind == "channel":
            # Red-tint (not neutral-dark like the carousel tile chip) and
            # static — the design doesn't pulse this one either.
            chip = QLabel("● LIVE")
            chip.setObjectName("LiveChipRedFlat")
            chip.setFont(theme.mono(9, QFont.Weight.Bold))
            row.addWidget(chip, 0, Qt.AlignmentFlag.AlignVCenter)
        elif kind == "playlist":
            switch = QLabel("Switch")
            switch.setObjectName("SearchRowSwitch")
            row.addWidget(switch, 0, Qt.AlignmentFlag.AlignVCenter)
        caret = QLabel()
        caret.setPixmap(nav_icon("chevron", theme.TEXT_FAINT, 15).pixmap(15, 15))
        row.addWidget(caret, 0, Qt.AlignmentFlag.AlignVCenter)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(
            event.position().toPoint()
        ):
            self.clicked.emit(self._kind, self._obj)
        super().mouseReleaseEvent(event)


class _NavButton(QPushButton):
    """A sidebar entry: icon + label, with an optional floating 'SOON' badge.

    The icon carries both a checked/unchecked pixmap (QIcon On/Off state) so
    it re-tints to ACCENT_HI when active and TEXT_DIM when idle, exactly like
    the design's row() — Qt applies the matching state automatically for a
    checkable button, no extra wiring needed."""

    def __init__(self, kind: str, label: str, badge: str | None = None) -> None:
        icon = QIcon()
        icon.addPixmap(
            nav_icon(kind, theme.TEXT_DIM, 18).pixmap(18, 18),
            QIcon.Mode.Normal, QIcon.State.Off,
        )
        icon.addPixmap(
            nav_icon(kind, theme.ACCENT_HI, 18).pixmap(18, 18),
            QIcon.Mode.Normal, QIcon.State.On,
        )
        super().__init__(icon, "  " + label)
        self.setObjectName("NavButton")
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setIconSize(QSize(18, 18))
        self.setToolTip(label)
        self._label = label
        self._badge = None
        if badge:
            self._badge = QLabel(badge, self)
            self._badge.setObjectName("SoonBadge")
            self._badge.adjustSize()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self._badge is not None:
            self._badge.move(
                self.width() - self._badge.width() - 12,
                (self.height() - self._badge.height()) // 2,
            )

    def set_collapsed(self, collapsed: bool) -> None:
        self.setText("" if collapsed else "  " + self._label)
        if self._badge is not None:
            self._badge.setVisible(not collapsed)

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        if self.isChecked():
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            theme.draw_active_rail(painter, self.rect())
            painter.end()


class HomePage(QWidget):
    # profile / playlist
    profile_chosen = Signal(object)         # Profile
    add_profile_requested = Signal()
    edit_profile_requested = Signal(object)  # Profile
    remove_profile_requested = Signal()
    # playback navigation
    continue_requested = Signal()
    favorite_toggled = Signal()             # toggle favourite on the featured stream
    live_tv_requested = Signal()
    channel_chosen = Signal(object)         # Stream (quick launch)
    category_opened = Signal(object)        # Category (open in Live TV from search)
    search_index_requested = Signal()       # ask the host to load the full channel list
    guide_requested = Signal()              # TV Guide opened — load its channels
    guide_epg_requested = Signal(int)       # lazy per-channel EPG (stream_id)
    # settings / about
    format_changed = Signal(str)            # "ts" / "m3u8"
    low_latency_changed = Signal(bool)
    check_updates_requested = Signal()
    account_requested = Signal()
    hotkeys_requested = Signal()

    def __init__(
        self,
        version: str,
        logo_loader: Callable[[str, Callable], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("HomePage")
        self._logo_loader = logo_loader
        self._logo_gen = 0
        self._collapsed = False

        self._profiles: list = []
        self._active_name = ""
        self._active_categories: int | None = None
        self._favorites: list = []
        self._recent: list = []          # list[(Stream, when_label)]
        self._search_index: list = []
        self._search_fallback: list = []
        self._search_categories: list = []
        self._search_filter = "all"
        self._chan_icon = channel_icon()
        self._cat_icon = category_icon()

        self._playlist_cards: list[QWidget] = []

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._build_sidebar(version))
        root.addWidget(self._build_content(), 1)

        self._nav_home.setChecked(True)
        self._show_page(PAGE_DASH)

    # ------------------------------------------------------------------ #
    # Sidebar
    # ------------------------------------------------------------------ #
    def _build_sidebar(self, version: str) -> QWidget:
        bar = QFrame()
        bar.setObjectName("Sidebar")
        bar.setFixedWidth(SIDEBAR_W)
        self._sidebar = bar

        col = QVBoxLayout(bar)
        col.setContentsMargins(14, 18, 14, 18)
        col.setSpacing(4)

        # brand row: logo + title + collapse toggle
        brand = QWidget()
        brand.setObjectName("SidebarBrand")
        brow = QHBoxLayout(brand)
        brow.setContentsMargins(0, 0, 0, 0)
        brow.setSpacing(11)
        logo = QLabel()
        pix = QApplication.windowIcon().pixmap(34, 34)
        if not pix.isNull():
            logo.setPixmap(pix)
        # two-line wordmark: "IPTV." (accent dot) over tracked mono "PLAYER"
        word = QLabel("IPTV<span style='color:%s;'>.</span>" % theme.ACCENT)
        word.setObjectName("BrandWord")
        word.setTextFormat(Qt.TextFormat.RichText)
        sub = QLabel("PLAYER")
        sub.setObjectName("BrandSub")
        sf = theme.mono(8, QFont.Weight.DemiBold)
        sf.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 3)
        sub.setFont(sf)
        self._brand_title = word
        self._brand_sub = sub
        lockup = QVBoxLayout()
        lockup.setContentsMargins(0, 0, 0, 0)
        lockup.setSpacing(2)
        lockup.addWidget(word)
        lockup.addWidget(sub)
        collapse = QPushButton(nav_icon("menu"), "")
        collapse.setObjectName("SidebarCollapse")
        collapse.setIconSize(QSize(18, 18))
        collapse.setCursor(Qt.CursorShape.PointingHandCursor)
        collapse.setToolTip("Collapse / expand")
        collapse.clicked.connect(self._toggle_collapsed)
        brow.addWidget(logo)
        brow.addLayout(lockup)
        brow.addStretch(1)
        brow.addWidget(collapse)
        col.addWidget(brand)
        col.addSpacing(8)

        self._nav_group = QButtonGroup(self)
        self._nav_group.setExclusive(True)

        # Sidebar items match the design's nav list exactly: Home, Live TV,
        # Movies, Series, Favorites, Search (+ Settings below the divider).
        # TV Guide has no persistent entry in the design — it's reached only
        # via the Home hero's "Guide" button (see _open_guide).
        self._nav_home = _NavButton("home", "Home")
        self._nav_home.clicked.connect(lambda: self._show_page(PAGE_DASH))
        self._nav_live = _NavButton("live", "Live TV")
        self._nav_live.clicked.connect(self._go_live)
        self._nav_movies = _NavButton("movie", "Movies")
        self._nav_movies.clicked.connect(self._open_movies)
        self._nav_series = _NavButton("series", "Series")
        self._nav_series.clicked.connect(self._open_series)
        self._nav_fav = _NavButton("star", "Favorites")
        self._nav_fav.clicked.connect(lambda: self._show_page(PAGE_FAV))
        self._nav_search = _NavButton("search", "Search")
        self._nav_search.clicked.connect(self._open_search)

        for btn in (
            self._nav_home,
            self._nav_live,
            self._nav_movies,
            self._nav_series,
            self._nav_fav,
            self._nav_search,
        ):
            self._nav_group.addButton(btn)

        col.addWidget(self._nav_home)
        col.addWidget(self._nav_live)
        col.addWidget(self._nav_movies)
        col.addWidget(self._nav_series)
        col.addWidget(self._nav_fav)
        col.addWidget(self._nav_search)

        col.addStretch(1)
        divider = QFrame()
        divider.setObjectName("SidebarDivider")
        divider.setFixedHeight(1)
        col.addWidget(divider)
        col.addSpacing(6)

        self._nav_settings = _NavButton("settings", "Settings")
        self._nav_settings.clicked.connect(lambda: self._show_page(PAGE_SETTINGS))
        self._nav_group.addButton(self._nav_settings)
        col.addWidget(self._nav_settings)

        self._ver_label = QLabel(f"v{version}")
        self._ver_label.setObjectName("SidebarVersion")
        self._ver_label.setFont(theme.mono(11, QFont.Weight.Medium))
        theme.track(self._ver_label, 1)
        self._ver_label.setContentsMargins(11, 8, 11, 0)
        col.addWidget(self._ver_label)

        self._nav_buttons = [
            self._nav_home,
            self._nav_live,
            self._nav_movies,
            self._nav_series,
            self._nav_fav,
            self._nav_search,
            self._nav_settings,
        ]
        return bar

    def _toggle_collapsed(self) -> None:
        self._collapsed = not self._collapsed
        self._sidebar.setFixedWidth(
            SIDEBAR_W_COLLAPSED if self._collapsed else SIDEBAR_W
        )
        self._brand_title.setVisible(not self._collapsed)
        self._brand_sub.setVisible(not self._collapsed)
        self._ver_label.setVisible(not self._collapsed)
        for btn in self._nav_buttons:
            btn.set_collapsed(self._collapsed)

    # ------------------------------------------------------------------ #
    # Content stack
    # ------------------------------------------------------------------ #
    def _build_content(self) -> QWidget:
        self._stack = QStackedWidget()
        self._stack.addWidget(self._build_dashboard())   # PAGE_DASH
        self._live_placeholder = QWidget()
        self._stack.addWidget(self._live_placeholder)         # PAGE_LIVE
        self._stack.addWidget(self._build_favorites_page())  # PAGE_FAV
        self._stack.addWidget(self._build_search_page())     # PAGE_SEARCH
        self._stack.addWidget(self._build_settings_page())   # PAGE_SETTINGS
        self._guide = EpgGuide()                              # PAGE_GUIDE
        self._guide.channel_chosen.connect(self.channel_chosen)
        self._guide.epg_requested.connect(self.guide_epg_requested)
        self._stack.addWidget(self._guide)
        self.movies_page = MoviesPage(self._logo_loader)      # PAGE_MOVIES
        self._stack.addWidget(self.movies_page)
        self.series_page = SeriesPage(self._logo_loader)      # PAGE_SERIES
        self._stack.addWidget(self.series_page)
        return self._stack

    def _show_page(self, index: int) -> None:
        self._stack.setCurrentIndex(index)

    def set_live_page(self, widget: QWidget) -> None:
        """Install the host's Live TV (channel browser + video) widget into
        the persistent-sidebar shell, replacing the placeholder page."""
        self._stack.removeWidget(self._live_placeholder)
        self._stack.insertWidget(PAGE_LIVE, widget)
        self._live_placeholder.deleteLater()
        self._live_placeholder = widget

    def show_live(self) -> None:
        """Public: switch to the Live TV page (host calls this directly when
        it already knows to go live — channel_chosen, continue, search
        category — so it must NOT re-emit live_tv_requested, or the host's
        own live_tv_requested handler calling back into this would recurse)."""
        self._nav_live.setChecked(True)
        self._show_page(PAGE_LIVE)

    def _go_live(self) -> None:
        """Internal: sidebar/carousel-link navigation to Live TV — unlike
        show_live(), this also tells the host (so it can focus the video)."""
        self.show_live()
        self.live_tv_requested.emit()

    def set_chrome_visible(self, visible: bool) -> None:
        """Hide/show the persistent sidebar (fullscreen / PiP go edge-to-edge)."""
        self._sidebar.setVisible(visible)

    def show_dashboard(self) -> None:
        """Public: switch to the Home dashboard page."""
        self._nav_home.setChecked(True)
        self._show_page(PAGE_DASH)

    def _open_guide(self) -> None:
        # The design has no dedicated "TV Guide" nav item — Guide is reached
        # from the Home hero and keeps "Live TV" highlighted in the sidebar.
        self._nav_live.setChecked(True)
        self._show_page(PAGE_GUIDE)
        self.guide_requested.emit()

    def _open_movies(self) -> None:
        self._nav_movies.setChecked(True)
        self._show_page(PAGE_MOVIES)
        self.movies_page.load_requested.emit()

    def _open_series(self) -> None:
        self._nav_series.setChecked(True)
        self._show_page(PAGE_SERIES)
        self.series_page.load_requested.emit()

    def set_guide_channels(self, channels) -> None:
        self._guide.set_channels(channels)

    def set_guide_programmes(self, stream_id: int, programmes) -> None:
        self._guide.set_programmes(stream_id, programmes)

    def _open_favorites(self) -> None:
        self._nav_fav.setChecked(True)
        self._show_page(PAGE_FAV)

    def _open_search(self) -> None:
        self._nav_search.setChecked(True)
        self._show_page(PAGE_SEARCH)
        self.search_index_requested.emit()
        self._search_input.setFocus()
        self._search_input.selectAll()

    # ---- dashboard -------------------------------------------------- #
    def _build_dashboard(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setObjectName("DashScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)

        content = QWidget()
        content.setObjectName("DashContent")
        body = QVBoxLayout(content)
        body.setContentsMargins(0, 0, 0, 30)   # hero bleeds to top/left/right
        body.setSpacing(0)

        # full-bleed cinematic hero
        self._hero = _SpotlightHero()
        self._hero.watch_clicked.connect(self._on_hero_clicked)
        self._hero.guide_clicked.connect(self._open_guide)
        self._hero.favorite_clicked.connect(self.favorite_toggled)
        self._hero.search_clicked.connect(self._open_search)
        self._hero.profile_clicked.connect(self._open_profile_menu)
        body.addWidget(self._hero)

        # everything below the hero keeps a 40px side gutter
        rows = QWidget()
        rb = QVBoxLayout(rows)
        rb.setContentsMargins(40, 8, 40, 0)
        rb.setSpacing(22)

        self._recent_section = _section("Continue watching", link=True)
        self._recent_section.link_clicked.connect(self._go_live)
        rb.addWidget(self._recent_section)
        self._recent_row, self._recent_strip = _h_scroller()
        rb.addWidget(self._recent_row)

        self._fav_section = _section("Your favorites", link=True)
        self._fav_section.link_clicked.connect(self._open_favorites)
        rb.addWidget(self._fav_section)
        self._fav_row, self._fav_strip = _h_scroller()
        rb.addWidget(self._fav_row)
        self._fav_empty = _empty_state(
            "No favorites yet", "Star channels to access them quickly"
        )
        rb.addWidget(self._fav_empty)

        self._trend_section = _section("Trending", link=True)
        self._trend_section.link_clicked.connect(self._go_live)
        rb.addWidget(self._trend_section)
        self._trend_row, self._trend_strip = _h_scroller()
        rb.addWidget(self._trend_row)
        self._trend_section.hide()
        self._trend_row.hide()

        rb.addWidget(_section("Your playlists"))
        self._playlist_row, self._playlist_strip = _h_scroller(96)
        rb.addWidget(self._playlist_row)

        body.addWidget(rows)
        body.addStretch(1)
        scroll.setWidget(content)
        return scroll

    def _on_hero_clicked(self) -> None:
        if getattr(self._hero, "_has_content", False):
            self.continue_requested.emit()
        else:
            self._go_live()

    def _on_guide_clicked(self) -> None:
        self._open_guide()

    def _open_profile_menu(self) -> None:
        """Profile switcher popped under the hero's profile chip."""
        menu = QMenu(self)
        for profile in self._profiles:
            mark = "●  " if profile.name == self._active_name else "      "
            act = menu.addAction(mark + profile.name)
            act.triggered.connect(
                lambda _=False, p=profile: self.profile_chosen.emit(p)
            )
        menu.addSeparator()
        add = menu.addAction("＋  Add playlist")
        add.triggered.connect(self.add_profile_requested)
        chip = self._hero._profile_chip
        menu.exec(chip.mapToGlobal(QPoint(0, chip.height() + 4)))

    def _build_stats_row(self) -> QWidget:
        defs = [
            ("channels", "live", "Channels"),
            ("categories", "category", "Categories"),
            ("favorites", "star", "Favorites"),
            ("recent", "clock", "Recently watched"),
        ]
        self._stat_values: dict[str, QLabel] = {}
        row = QHBoxLayout()
        row.setSpacing(14)
        for key, icon_kind, label in defs:
            card = QFrame()
            card.setObjectName("StatCard")
            col = QVBoxLayout(card)
            col.setContentsMargins(18, 16, 18, 16)
            col.setSpacing(8)
            top = QHBoxLayout()
            top.setSpacing(7)
            icon = QLabel()
            icon.setPixmap(_stat_icon(icon_kind))
            cap = QLabel(label.upper())
            cap.setObjectName("StatLabel")
            top.addWidget(icon)
            top.addWidget(cap)
            top.addStretch(1)
            value = QLabel("—")
            value.setObjectName("StatValue")
            value.setFont(theme.mono(26, QFont.Weight.Bold))
            col.addLayout(top)
            col.addWidget(value)
            theme.add_shadow(card, blur=20, y=7, alpha=90)
            self._stat_values[key] = value
            row.addWidget(card)
        host = QWidget()
        host.setLayout(row)
        return host

    # ---- favorites page --------------------------------------------- #
    def _build_favorites_page(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setObjectName("DashScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        content.setObjectName("DashContent")
        body = QVBoxLayout(content)
        body.setContentsMargins(34, 26, 34, 30)
        body.setSpacing(16)
        body.addWidget(_section("Favorites"))
        self._fav_grid = QGridLayout()
        self._fav_grid.setSpacing(14)
        host = QWidget()
        host.setLayout(self._fav_grid)
        body.addWidget(host)
        self._fav_page_empty = _empty_state(
            "No favorites yet", "Right-click a channel in Live TV to add it here"
        )
        body.addWidget(self._fav_page_empty)
        body.addStretch(1)
        scroll.setWidget(content)
        return scroll

    # ---- search page ------------------------------------------------ #
    def _build_search_page(self) -> QWidget:
        page = QWidget()
        page.setObjectName("DashContent")
        body = QVBoxLayout(page)
        body.setContentsMargins(34, 26, 34, 24)
        body.setSpacing(12)
        body.addWidget(_page_header("Search"))
        self._search_input = QLineEdit()
        self._search_input.setObjectName("DashSearch")
        self._search_input.setPlaceholderText("Search channels, categories, playlists…")
        self._search_glow = theme.FocusGlow(self._search_input)
        self._search_input.addAction(
            nav_icon("search", theme.ACCENT_HI, 19), QLineEdit.ActionPosition.LeadingPosition
        )
        clear_action = self._search_input.addAction(
            nav_icon("x", theme.TEXT_DIM, 11), QLineEdit.ActionPosition.TrailingPosition
        )
        clear_action.setVisible(False)
        clear_action.triggered.connect(self._search_input.clear)
        self._search_input.textChanged.connect(lambda t: clear_action.setVisible(bool(t)))
        self._search_input.textChanged.connect(self._run_search)
        body.addWidget(self._search_input)

        self._filter_row = QHBoxLayout()
        self._filter_row.setSpacing(8)
        self._filter_group = QButtonGroup(self)
        self._filter_group.setExclusive(True)
        for index, (label, key) in enumerate([
            ("All", "all"), ("Channels", "channel"), ("Categories", "category"),
            ("Playlists", "playlist"), ("Movies", "movie"), ("Series", "series"),
        ]):
            chip = QPushButton(label)
            chip.setObjectName("GenreChip")
            chip.setCheckable(True)
            chip.setCursor(Qt.CursorShape.PointingHandCursor)
            chip.setChecked(index == 0)
            chip.clicked.connect(lambda _=False, k=key: self._set_search_filter(k))
            self._filter_group.addButton(chip)
            self._filter_row.addWidget(chip)
        self._filter_row.addStretch(1)
        body.addLayout(self._filter_row)

        self._search_hint = QLabel("Start typing to search channels, categories, "
                                   "playlists, movies and series.")
        self._search_hint.setObjectName("EmptyHint")
        body.addWidget(self._search_hint)

        self._results_host = QWidget()
        self._results_host.setObjectName("DashContent")
        self._results_box = QVBoxLayout(self._results_host)
        self._results_box.setContentsMargins(0, 4, 0, 0)
        self._results_box.setSpacing(4)
        scroll = QScrollArea()
        scroll.setObjectName("DashScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(self._results_host)
        body.addWidget(scroll, 1)
        return page

    def _set_search_filter(self, key: str) -> None:
        self._search_filter = key
        self._run_search(self._search_input.text())

    def _run_search(self, text: str) -> None:
        _clear_layout(self._results_box)
        query = clean_name(text).strip().lower()
        self._search_hint.setVisible(not query)
        if not query:
            return
        flt = self._search_filter
        groups: list[tuple[str, str, list]] = []
        if flt in ("all", "channel"):
            pool = self._search_index or self._search_fallback
            seen: set[int] = set()
            hits = []
            for s in pool:
                if query in clean_name(s.name).lower() and s.id not in seen:
                    seen.add(s.id)
                    hits.append(s)
                    if len(hits) >= 12:
                        break
            if hits:
                groups.append(("Channels", "channel", hits))
        if flt in ("all", "category"):
            hits = [c for c in self._search_categories
                    if query in clean_name(c.name).lower()][:12]
            if hits:
                groups.append(("Categories", "category", hits))
        if flt in ("all", "playlist"):
            hits = [p for p in self._profiles if query in p.name.lower()][:12]
            if hits:
                groups.append(("Playlists", "playlist", hits))
        if flt in ("all", "movie"):
            hits = [m for m in self.movies_page.items()
                    if query in clean_name(m.name).lower()][:12]
            if hits:
                groups.append(("Movies", "movie", hits))
        if flt in ("all", "series"):
            hits = [s for s in self.series_page.items()
                    if query in clean_name(s.name).lower()][:12]
            if hits:
                groups.append(("Series", "series", hits))

        if not groups:
            empty = QLabel("No matches found")
            empty.setObjectName("EmptyHint")
            self._results_box.addWidget(empty)
            self._results_box.addStretch(1)
            return
        first = True
        for label, kind, items in groups:
            header = QLabel(f"{label.upper()}  ·  {len(items)}")
            header.setObjectName("SearchGroup")
            hf = header.font()
            hf.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.2)
            header.setFont(hf)
            self._results_box.addWidget(header)
            for obj in items:
                row = _SearchRow(kind, obj, highlighted=first)
                row.clicked.connect(self._on_search_row)
                self._results_box.addWidget(row)
                first = False
        self._results_box.addStretch(1)

    def _on_search_row(self, kind: str, obj) -> None:
        if kind == "channel":
            self.channel_chosen.emit(obj)
        elif kind == "playlist":
            self.profile_chosen.emit(obj)
        elif kind == "category":
            self.category_opened.emit(obj)
        elif kind == "movie":
            self._nav_movies.setChecked(True)
            self._show_page(PAGE_MOVIES)
            self.movies_page.info_requested.emit(obj)
        elif kind == "series":
            self._nav_series.setChecked(True)
            self._show_page(PAGE_SERIES)
            self.series_page.info_requested.emit(obj)

    def set_search_categories(self, categories) -> None:
        self._search_categories = list(categories)

    # ---- settings page ---------------------------------------------- #
    def _build_settings_page(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setObjectName("DashScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        content.setObjectName("DashContent")
        body = QVBoxLayout(content)
        body.setContentsMargins(34, 26, 34, 30)
        body.setSpacing(16)
        body.addWidget(
            _page_header("Settings", "Playback, appearance and your account")
        )

        # --- account card ---------------------------------------------- #
        acc_card = QFrame()
        acc_card.setObjectName("AccountCard")
        accl = QHBoxLayout(acc_card)
        accl.setContentsMargins(20, 18, 20, 18)
        accl.setSpacing(16)
        self._acc_avatar = QLabel()
        self._acc_avatar.setFixedSize(52, 52)
        self._acc_avatar.setPixmap(placeholder_pixmap("?", QSize(52, 52), 14, 22))
        acc_info = QVBoxLayout()
        acc_info.setSpacing(7)
        acc_top = QHBoxLayout()
        acc_top.setSpacing(9)
        self._acc_name = QLabel("—")
        self._acc_name.setObjectName("AccountName")
        # ACTIVE badge: translucent green pill + a static dot (a different
        # family from the solid #CardBadge used on playlist cards below).
        self._acc_pill = QWidget()
        self._acc_pill.setObjectName("AccountBadge")
        ap_row = QHBoxLayout(self._acc_pill)
        ap_row.setContentsMargins(0, 0, 0, 0)
        ap_row.setSpacing(5)
        ap_dot = QLabel()
        ap_dot.setFixedSize(6, 6)
        ap_dot.setObjectName("AccountBadgeDot")
        ap_text = QLabel("ACTIVE")
        ap_text.setObjectName("AccountBadgeText")
        ap_text.setFont(theme.mono(9, QFont.Weight.Bold))
        ap_row.addWidget(ap_dot)
        ap_row.addWidget(ap_text)
        acc_top.addWidget(self._acc_name)
        acc_top.addWidget(self._acc_pill, 0, Qt.AlignmentFlag.AlignVCenter)
        acc_top.addStretch(1)
        self._acc_meta_host = QWidget()
        self._acc_meta_row = QHBoxLayout(self._acc_meta_host)
        self._acc_meta_row.setContentsMargins(0, 0, 0, 0)
        self._acc_meta_row.setSpacing(18)
        acc_info.addStretch(1)
        acc_info.addLayout(acc_top)
        acc_info.addWidget(self._acc_meta_host)
        acc_info.addStretch(1)
        acc_right = QVBoxLayout()
        acc_right.setSpacing(8)
        b_acc_info = QPushButton("Account info")
        b_acc_info.setObjectName("AccountPillBtn")
        b_acc_info.setCursor(Qt.CursorShape.PointingHandCursor)
        b_acc_info.clicked.connect(self.account_requested)
        b_acc_edit = QPushButton("Edit")
        b_acc_edit.setObjectName("AccountPillBtn")
        b_acc_edit.setCursor(Qt.CursorShape.PointingHandCursor)
        b_acc_edit.clicked.connect(self._emit_edit_active)
        acc_right.addWidget(b_acc_info)
        acc_right.addWidget(b_acc_edit)
        accl.addWidget(self._acc_avatar)
        accl.addLayout(acc_info, 1)
        accl.addLayout(acc_right)
        body.addWidget(acc_card)

        # --- playback card ------------------------------------------------ #
        play_card = QFrame()
        play_card.setObjectName("SettingsCard")
        pc = QVBoxLayout(play_card)
        pc.setContentsMargins(22, 20, 22, 20)
        pc.setSpacing(0)
        t = QLabel("Playback")
        t.setObjectName("SettingsRowTitle")
        pc.addWidget(t)
        pc.addSpacing(16)

        self.chk_hls = _ToggleSwitch()
        self.chk_hls.toggled.connect(
            lambda on: self.format_changed.emit("m3u8" if on else "ts")
        )
        pc.addWidget(_settings_row(
            "Prefer HLS (.m3u8)", "Switch on if a channel won't play", self.chk_hls
        ))

        self.chk_lowlat = _ToggleSwitch()
        self.chk_lowlat.toggled.connect(self.low_latency_changed)
        pc.addWidget(_settings_row(
            "Low latency", "Closer to live; may stutter", self.chk_lowlat
        ))

        self._dec_pill = QFrame()
        self._dec_pill.setObjectName("DecoderPill")
        dp_row = QHBoxLayout(self._dec_pill)
        dp_row.setContentsMargins(9, 4, 9, 4)
        dp_row.setSpacing(6)
        self._dec_icon = QLabel()
        dp_row.addWidget(self._dec_icon, 0, Qt.AlignmentFlag.AlignVCenter)
        self._dec_text = QLabel("—")
        self._dec_text.setObjectName("DecoderPillText")
        self._dec_text.setFont(theme.mono(10, QFont.Weight.Bold))
        dp_row.addWidget(self._dec_text)
        pc.addWidget(_settings_row(
            "Hardware decoding", "GPU accelerated", self._dec_pill, last=True
        ))
        body.addWidget(play_card)

        # --- appearance card (visual selection only) ------------------- #
        appr_card = QFrame()
        appr_card.setObjectName("SettingsCard")
        apc = QVBoxLayout(appr_card)
        apc.setContentsMargins(22, 20, 22, 20)
        apc.setSpacing(0)
        appr_t = QLabel("Appearance")
        appr_t.setObjectName("SettingsRowTitle")
        apc.addWidget(appr_t)
        apc.addSpacing(16)

        accent_wrap = QWidget()
        accent_row = QHBoxLayout(accent_wrap)
        accent_row.setContentsMargins(0, 0, 0, 0)
        accent_row.setSpacing(9)
        accent_group = QButtonGroup(self)
        accent_group.setExclusive(True)
        for index, tone in enumerate(["violet", "green", "gold", "rose", "blue"]):
            sw = QPushButton()
            sw.setObjectName("AccentSwatch")
            sw.setProperty("tone", tone)
            sw.setCheckable(True)
            sw.setCursor(Qt.CursorShape.PointingHandCursor)
            # Checked swatch gets a soft violet glow on top of the QSS white
            # ring (design's box-shadow: 0 0 0 2px #7C6CFF); swap it off the
            # previously-checked swatch instead of stacking effects.
            sw.toggled.connect(
                lambda checked, b=sw: theme.add_glow(b, theme.ACCENT)
                if checked else b.setGraphicsEffect(None)
            )
            accent_group.addButton(sw)
            accent_row.addWidget(sw)
            sw.setChecked(index == 0)
        apc.addWidget(_settings_row("Accent color", None, accent_wrap))

        density_wrap = QFrame()
        density_wrap.setObjectName("DensityGroup")
        density_wrap.setFixedWidth(220)
        dw_row = QHBoxLayout(density_wrap)
        dw_row.setContentsMargins(3, 3, 3, 3)
        dw_row.setSpacing(0)
        density_group = QButtonGroup(self)
        density_group.setExclusive(True)
        for index, label in enumerate(["Cozy", "Balanced", "Compact"]):
            seg = QPushButton(label)
            seg.setObjectName("DensitySeg")
            seg.setCheckable(True)
            seg.setChecked(index == 1)
            seg.setCursor(Qt.CursorShape.PointingHandCursor)
            density_group.addButton(seg)
            dw_row.addWidget(seg)
        apc.addWidget(_settings_row("Density", None, density_wrap, last=True))

        appr_note = QLabel("Accent and density are previews — full re-theming "
                           "lands in a later update.")
        appr_note.setObjectName("SettingsRowHint")
        apc.addSpacing(10)
        apc.addWidget(appr_note)
        body.addWidget(appr_card)

        # --- App card: a 2x2 icon-action grid ---------------------------- #
        act_card = QFrame()
        act_card.setObjectName("SettingsCard")
        ac = QVBoxLayout(act_card)
        ac.setContentsMargins(22, 20, 22, 20)
        ac.setSpacing(16)
        at = QLabel("App")
        at.setObjectName("SettingsRowTitle")
        ac.addWidget(at)
        grid = QGridLayout()
        grid.setSpacing(10)
        b_upd = _app_action_row("refresh", "Check for updates")
        b_upd.clicked.connect(self.check_updates_requested)
        b_keys = _app_action_row("keyboard", "Hotkeys")
        b_keys.clicked.connect(self.hotkeys_requested)
        b_add = _app_action_row("plus_circle", "Add a playlist")
        b_add.clicked.connect(self.add_profile_requested)
        # No dedicated "About" signal exists yet — reuse the account-info
        # entry point (info icon) here rather than the account card's own
        # duplicate button, matching the design's 2x2 grid without inventing
        # new behaviour.
        b_acct = _app_action_row("info", "Account info")
        b_acct.clicked.connect(self.account_requested)
        grid.addWidget(b_upd, 0, 0)
        grid.addWidget(b_keys, 0, 1)
        grid.addWidget(b_add, 1, 0)
        grid.addWidget(b_acct, 1, 1)
        ac.addLayout(grid)
        body.addWidget(act_card)

        # --- Danger row: its own red-tinted panel, sibling of the App card #
        self.btn_remove = _Clickable("DangerBtn")
        self.btn_remove.setCursor(Qt.CursorShape.PointingHandCursor)
        dr = QHBoxLayout(self.btn_remove)
        dr.setContentsMargins(16, 13, 16, 13)
        dr.setSpacing(10)
        d_icon = QLabel()
        d_icon.setPixmap(nav_icon("trash", theme.LIVE_HI, 17).pixmap(17, 17))
        dr.addWidget(d_icon, 0, Qt.AlignmentFlag.AlignVCenter)
        d_col = QVBoxLayout()
        d_col.setSpacing(2)
        d_title = QLabel("Remove current profile")
        d_title.setObjectName("DangerTitle")
        d_hint = QLabel("Deletes its favorites and history from this PC")
        d_hint.setObjectName("DangerHint")
        d_col.addWidget(d_title)
        d_col.addWidget(d_hint)
        dr.addLayout(d_col, 1)
        d_pill = QLabel("Remove")
        d_pill.setObjectName("DangerPill")
        dr.addWidget(d_pill, 0, Qt.AlignmentFlag.AlignVCenter)
        self.btn_remove.clicked.connect(self.remove_profile_requested)
        body.addWidget(self.btn_remove)

        body.addStretch(1)
        scroll.setWidget(content)
        return scroll

    # ------------------------------------------------------------------ #
    # Public API (called by MainWindow)
    # ------------------------------------------------------------------ #
    def set_profiles(self, profiles, active_name: str) -> None:
        self._profiles = list(profiles)
        self._active_name = active_name
        self._hero.set_profile(active_name)
        self._rebuild_playlists()
        self.btn_remove.setEnabled(len(self._profiles) > 1)

    def set_active_meta(self, categories: int | None) -> None:
        self._active_categories = categories
        self._rebuild_playlists()

    def _emit_edit_active(self) -> None:
        active = next(
            (p for p in self._profiles if p.name == self._active_name), None
        )
        if active is not None:
            self.edit_profile_requested.emit(active)

    def _quality_label(self) -> str:
        q = quality_of(getattr(self, "_featured_name", ""))
        return "4K" if q == "4k" else "HD" if q == "hd" else "Live now"

    def set_continue(self, name: str | None, subtitle: str = "") -> None:
        self._logo_gen += 1
        self._featured_name = name or ""
        self._hero.set_backdrop(None)
        if name:
            # placeholder logo now; a real logo arrives via set_continue_logo.
            self._hero.set_featured(name, None)
            # program line = category fallback (EPG overrides via set_now_next);
            # sub line = quality / "Live now" — never the resolution string.
            self._hero.set_program(
                clean_name(subtitle) or "Live now", self._quality_label(), None, True
            )
        else:
            self._hero.set_featured(None, None)
            self._hero.set_program(
                "Pick a channel from Live TV to get started", "", None, False
            )

    def set_continue_logo(self, url: str | None) -> None:
        if url:
            self._request_logo(url, self._hero.set_logo)

    def set_now_next(self, now: str | None, nxt: str | None, fraction: float) -> None:
        """Drive the hero's program/sub lines + progress from best-effort EPG
        (ignored once the hero is in the empty 'welcome' state)."""
        if not getattr(self._hero, "_has_content", False):
            return
        if now:
            sub = f"Up next · {clean_name(nxt)}" if nxt else self._quality_label()
            self._hero.set_program(clean_name(now), sub, fraction, True)
        elif nxt:
            self._hero.set_program(
                f"Up next · {clean_name(nxt)}", self._quality_label(), None, True
            )

    def set_trending(self, category: str | None, items) -> None:
        """Populate the 'Trending in {category}' carousel; hide it if empty."""
        self._trend_section.setText(
            f"Trending in {clean_name(category)}" if category else "Trending"
        )
        visible = bool(items)
        self._trend_section.setVisible(visible)
        self._trend_row.setVisible(visible)
        _clear_layout(self._trend_strip)
        for stream in items:
            self._trend_strip.addWidget(self._make_tile(stream))
        self._trend_strip.addStretch(1)

    def set_stats(
        self,
        channels: int | None,
        categories: int | None,
        favorites: int,
        recent: int,
    ) -> None:
        """Update the 4-card stats row + the header subtitle (favorites count)."""
        def fmt(v: int | None) -> str:
            return "—" if v is None else str(v)

        # Spotlight has no stat row / greeting; this stays a safe no-op there.
        if getattr(self, "_stat_values", None):
            self._stat_values["channels"].setText(fmt(channels))
            self._stat_values["categories"].setText(fmt(categories))
            self._stat_values["favorites"].setText(str(favorites))
            self._stat_values["recent"].setText(str(recent))
        if getattr(self, "_greeting", None) is not None:
            self._greeting.setText(_greeting_text())
            self._greet_sub.setText(
                f"{favorites} of your favorites are live right now"
                if favorites
                else "Pick up where you left off"
            )

    def set_recent(self, items) -> None:
        """items: list of (Stream, when_label)."""
        self._logo_gen += 1
        self._recent = list(items)
        _clear_layout(self._recent_strip)
        self._recent_section.setVisible(bool(items))
        self._recent_row.setVisible(bool(items))
        for stream, when in items:
            self._recent_strip.addWidget(self._make_tile(stream, when))
        self._recent_strip.addStretch(1)

    def set_favorites(self, streams) -> None:
        self._logo_gen += 1
        self._favorites = list(streams)
        # dashboard row
        _clear_layout(self._fav_strip)
        self._fav_row.setVisible(bool(streams))
        self._fav_empty.setVisible(not streams)
        for stream in streams:
            self._fav_strip.addWidget(self._make_tile(stream))
        self._fav_strip.addStretch(1)
        # favorites sub-page grid
        _clear_grid(self._fav_grid)
        self._fav_page_empty.setVisible(not streams)
        cols = 4
        for index, stream in enumerate(streams):
            tile = self._make_tile(stream)
            self._fav_grid.addWidget(tile, index // cols, index % cols)
        # keep a small fallback search pool until the full index loads
        self._search_fallback = list(streams) + [s for s, _ in self._recent]

    def set_search_index(self, streams) -> None:
        self._search_index = list(streams)

    def set_format(self, fmt: str) -> None:
        self.chk_hls.blockSignals(True)
        self.chk_hls.setChecked(fmt == "m3u8")
        self.chk_hls.blockSignals(False)

    def set_low_latency(self, on: bool) -> None:
        self.chk_lowlat.blockSignals(True)
        self.chk_lowlat.setChecked(bool(on))
        self.chk_lowlat.blockSignals(False)

    def set_decoder(self, text: str, hardware: bool) -> None:
        self._dec_text.setText(text or "—")
        self._dec_icon.setPixmap(
            nav_icon("lightning", theme.OK if hardware else theme.TEXT_DIM, 12).pixmap(12, 12)
        )
        self._dec_pill.setProperty("hw", bool(hardware))
        self._dec_pill.style().unpolish(self._dec_pill)
        self._dec_pill.style().polish(self._dec_pill)

    def set_account(self, name, status, expires, connections) -> None:
        self._acc_name.setText(clean_name(name) if name else "—")
        self._acc_avatar.setPixmap(
            placeholder_pixmap(name or "?", QSize(52, 52), 14, 22)
        )
        self._acc_pill.setVisible(bool(status))
        _clear_layout(self._acc_meta_row)
        if expires:
            self._acc_meta_row.addWidget(_meta_pair("Expires", str(expires)))
        if connections:
            self._acc_meta_row.addWidget(_meta_pair("Connections", str(connections)))
        self._acc_meta_row.addStretch(1)

    # ------------------------------------------------------------------ #
    # Builders for dynamic content
    # ------------------------------------------------------------------ #
    def _rebuild_playlists(self) -> None:
        if not hasattr(self, "_playlist_strip"):
            return
        _clear_layout(self._playlist_strip)
        for profile in self._profiles:
            self._playlist_strip.addWidget(self._make_playlist_card(profile))
        self._playlist_strip.addWidget(self._make_add_card())
        self._playlist_strip.addStretch(1)

    def _playlist_meta(self, profile, is_active: bool) -> str:
        if is_active:
            bits = []
            if self._search_index:
                bits.append(f"{len(self._search_index)} ch")
            if self._active_categories is not None:
                bits.append(f"{self._active_categories} cats")
            if bits:
                return " · ".join(bits)
        return _host_label(profile.host)

    def _make_playlist_card(self, profile) -> QWidget:
        is_active = profile.name == self._active_name
        card = _Clickable("PlaylistCard")
        card.setProperty("active", is_active)
        card.setFixedHeight(72)
        card.setMinimumWidth(228)
        card.clicked.connect(lambda p=profile: self.profile_chosen.emit(p))
        row = QHBoxLayout(card)
        row.setContentsMargins(14, 0, 16, 0)
        row.setSpacing(12)
        # 40px icon block (ph-fill ph-stack) — gradient wash when active,
        # flat RAISED otherwise; matches the design, not a per-name gradient.
        block = QFrame()
        block.setObjectName("PlaylistIcon")
        block.setProperty("active", is_active)
        block.setFixedSize(40, 40)
        block_lay = QVBoxLayout(block)
        block_lay.setContentsMargins(0, 0, 0, 0)
        block_icon = QLabel()
        block_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        block_icon.setPixmap(
            nav_icon("stack", theme.WHITE if is_active else theme.TEXT_DIM, 17).pixmap(17, 17)
        )
        block_lay.addWidget(block_icon)
        col = QVBoxLayout()
        col.setSpacing(3)
        top = QHBoxLayout()
        top.setSpacing(8)
        name = QLabel(_elide(profile.name, 16))
        name.setObjectName("PlaylistName")
        name.setToolTip(profile.name)
        top.addWidget(name)
        if is_active:
            badge = QLabel("ACTIVE")
            badge.setObjectName("CardBadge")
            top.addWidget(badge, 0, Qt.AlignmentFlag.AlignVCenter)
        top.addStretch(1)
        meta = QLabel(self._playlist_meta(profile, is_active))
        meta.setObjectName("PlaylistMeta")
        meta.setFont(theme.mono(11))
        col.addLayout(top)
        col.addWidget(meta)
        row.addWidget(block)
        row.addLayout(col, 1)
        return card

    def _make_add_card(self) -> QWidget:
        card = _Clickable("AddCardNew")
        card.setFixedSize(56, 72)
        card.setToolTip("Add a playlist")
        card.clicked.connect(self.add_profile_requested)
        lay = QVBoxLayout(card)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        glyph = QLabel()
        glyph.setAlignment(Qt.AlignmentFlag.AlignCenter)
        glyph.setPixmap(nav_icon("plus", theme.ACCENT_HI, 20).pixmap(20, 20))
        lay.addWidget(glyph)
        return card

    def _make_tile(self, stream, when: str | None = None) -> QWidget:
        live = getattr(stream, "kind", "live") == "live"
        col = _Clickable("TileCol")
        col.setToolTip(clean_name(stream.name))
        col.clicked.connect(lambda s=stream: self.channel_chosen.emit(s))
        cl = QVBoxLayout(col)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(5)
        tile = _BackdropTile(stream.name, live=live, quality=quality_of(stream.name))
        cl.addWidget(tile)
        if when:
            cap = QLabel(when)
            cap.setObjectName("TileCaption")
            cl.addWidget(cap)
        if getattr(stream, "icon", None):
            self._request_logo(stream.icon, tile.set_backdrop)
        return col

    def _request_logo(self, url: str, apply: Callable[[QPixmap], None]) -> None:
        """Fetch ``url`` then hand the QPixmap to ``apply`` (gen-guarded so a
        late result can't touch a tile that was rebuilt out from under us)."""
        if not url or self._logo_loader is None:
            return
        gen = self._logo_gen

        def done(pixmap) -> None:
            if gen != self._logo_gen or pixmap is None or pixmap.isNull():
                return
            try:
                apply(pixmap)
            except RuntimeError:
                pass

        self._logo_loader(url, done)


# --------------------------------------------------------------------------- #
# Small UI helpers
# --------------------------------------------------------------------------- #
class _SectionHeader(QWidget):
    """Carousel section title with an optional right-aligned 'See all ›' link."""

    link_clicked = Signal()

    def __init__(self, text: str, link: bool = False) -> None:
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self._title = QLabel(text)
        self._title.setObjectName("SectionTitle")
        row.addWidget(self._title)
        row.addStretch(1)
        self._link: _Clickable | None = None
        if link:
            chip = _Clickable("SeeAll")
            lr = QHBoxLayout(chip)
            lr.setContentsMargins(0, 0, 0, 0)
            lr.setSpacing(4)
            cap = QLabel("See all")
            cap.setObjectName("SeeAllText")
            arrow = QLabel()
            arrow.setPixmap(nav_icon("chevron", theme.ACCENT_HI, 11).pixmap(11, 11))
            lr.addWidget(cap)
            lr.addWidget(arrow, 0, Qt.AlignmentFlag.AlignVCenter)
            chip.clicked.connect(self.link_clicked)
            row.addWidget(chip, 0, Qt.AlignmentFlag.AlignVCenter)
            self._link = chip

    def setText(self, text: str) -> None:  # noqa: N802 (keeps QLabel call sites)
        self._title.setText(text)


def _section(text: str, link: bool = False) -> _SectionHeader:
    return _SectionHeader(text, link)


def _page_header(title: str, subtitle: str | None = None) -> QWidget:
    """A page-level heading (24px) with an optional muted subtitle."""
    box = QWidget()
    lay = QVBoxLayout(box)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(2)
    t = QLabel(title)
    t.setObjectName("PageTitle")
    lay.addWidget(t)
    if subtitle:
        sub = QLabel(subtitle)
        sub.setObjectName("PageSubtitle")
        lay.addWidget(sub)
    return box


def _greeting_text() -> str:
    hour = datetime.datetime.now().hour
    if hour < 12:
        return "Good morning"
    if hour < 18:
        return "Good afternoon"
    return "Good evening"


def _stat_icon(kind: str) -> QPixmap:
    if kind == "category":
        return category_icon(theme.ACCENT_HI, 16).pixmap(16, 16)
    return nav_icon(kind, theme.ACCENT_HI, 16).pixmap(16, 16)


def _settings_row(
    title: str, hint: str | None, control: QWidget, last: bool = False
) -> QWidget:
    """A Playback/Appearance settings row: label(+hint) on the left, a
    control on the right, 11px vertical padding and a hairline bottom
    border — the design's ``srow()``. ``last`` drops the border."""
    row = QFrame()
    row.setObjectName("SettingsRow")
    row.setProperty("last", last)
    lay = QHBoxLayout(row)
    lay.setContentsMargins(0, 11, 0, 11)
    lay.setSpacing(14)
    col = QVBoxLayout()
    col.setSpacing(2)
    t = QLabel(title)
    t.setObjectName("SettingsRowLabel")
    col.addWidget(t)
    if hint:
        h = QLabel(hint)
        h.setObjectName("SettingsRowHint")
        col.addWidget(h)
    lay.addLayout(col, 1)
    lay.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
    return row


def _meta_pair(label: str, value: str) -> QWidget:
    """'Expires <mono date>' / 'Connections <mono N/M>' — label in the body
    font, value in mono, as two QLabels (see #AccountMetaLabel/Value)."""
    host = QWidget()
    row = QHBoxLayout(host)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(4)
    lbl = QLabel(label)
    lbl.setObjectName("AccountMetaLabel")
    val = QLabel(value)
    val.setObjectName("AccountMetaValue")
    val.setFont(theme.mono(12, QFont.Weight.Medium))
    row.addWidget(lbl)
    row.addWidget(val)
    return host


def _app_action_row(icon_kind: str, label: str) -> _Clickable:
    """A Settings > App grid entry: icon + label + a trailing caret flush
    right — a _Clickable frame (not QPushButton) so the caret stays pinned
    regardless of label length, matching the design's ``sbtn()``."""
    row = _Clickable("SettingsBtn")
    row.setCursor(Qt.CursorShape.PointingHandCursor)
    lay = QHBoxLayout(row)
    lay.setContentsMargins(15, 13, 15, 13)
    lay.setSpacing(10)
    icon = QLabel()
    icon.setPixmap(nav_icon(icon_kind, theme.ACCENT_HI, 17).pixmap(17, 17))
    lay.addWidget(icon, 0, Qt.AlignmentFlag.AlignVCenter)
    text = QLabel(label)
    text.setObjectName("SettingsBtnText")
    lay.addWidget(text, 1)
    caret = QLabel()
    caret.setPixmap(nav_icon("chevron", theme.TEXT_FAINT, 14).pixmap(14, 14))
    lay.addWidget(caret, 0, Qt.AlignmentFlag.AlignVCenter)
    return row


class _ToggleSwitch(QWidget):
    """A pill on/off switch (44x26 track, 20px sliding thumb) — the design's
    ``toggle(on)`` control, used for 'Prefer HLS' and 'Low latency' in place
    of a QCheckBox. Exposes the same boolean-state surface a QCheckBox would
    (``toggled``/``setChecked``/``isChecked``/``blockSignals``) so it drops
    into the exact same wiring without touching behaviour."""

    toggled = Signal(bool)

    def __init__(self, checked: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._checked = checked
        self.setFixedSize(44, 26)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def isChecked(self) -> bool:  # noqa: N802 (keeps QCheckBox-style call sites)
        return self._checked

    def setChecked(self, checked: bool) -> None:  # noqa: N802
        checked = bool(checked)
        if checked == self._checked:
            return
        self._checked = checked
        self.update()
        self.toggled.emit(self._checked)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(
            event.position().toPoint()
        ):
            self.setChecked(not self._checked)
        super().mouseReleaseEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(theme.ACCENT if self._checked else theme.TOGGLE_OFF))
        p.drawRoundedRect(QRectF(0, 0, self.width(), self.height()), 13, 13)
        d = self.height() - 6
        x = self.width() - d - 3 if self._checked else 3
        p.setBrush(QColor(theme.WHITE))
        p.drawEllipse(QRectF(x, 3, d, d))
        p.end()


def _empty_state(title: str, hint: str) -> QWidget:
    box = QWidget()
    lay = QVBoxLayout(box)
    lay.setContentsMargins(4, 8, 4, 8)
    lay.setSpacing(3)
    t = QLabel(title)
    t.setObjectName("EmptyTitle")
    h = QLabel(hint)
    h.setObjectName("EmptyHint")
    lay.addWidget(t)
    lay.addWidget(h)
    return box


class _HScroll(QScrollArea):
    """A horizontal scroller that responds to a vertical mouse wheel / trackpad."""

    def wheelEvent(self, event) -> None:  # noqa: N802
        delta = event.angleDelta().y() or event.angleDelta().x()
        if delta:
            bar = self.horizontalScrollBar()
            bar.setValue(bar.value() - delta)
            event.accept()
        else:
            super().wheelEvent(event)


def _h_scroller(height: int = _CARD_H + 46) -> tuple[QScrollArea, QHBoxLayout]:
    scroll = _HScroll()
    scroll.setObjectName("RowScroll")
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    scroll.setFixedHeight(height)
    inner = QWidget()
    inner.setObjectName("RowInner")
    strip = QHBoxLayout(inner)
    strip.setContentsMargins(0, 2, 0, 2)
    strip.setSpacing(14)
    scroll.setWidget(inner)
    return scroll, strip


def _apply_fit(label: QLabel, pixmap: QPixmap, box: QSize) -> None:
    """Scale ``pixmap`` to fit ``box`` (keep aspect) and set it on ``label``."""
    label.setPixmap(
        pixmap.scaled(
            box,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    )


def _clear_layout(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            # Reparent now so the old widget stops rendering immediately;
            # deleteLater alone leaves it visible until the event loop runs,
            # which causes ghosting when a grid is rebuilt twice in a row.
            widget.setParent(None)
            widget.deleteLater()


def _clear_grid(grid) -> None:
    _clear_layout(grid)


def _host_label(host: str) -> str:
    return host.split("://")[-1].strip("/") or "Playlist"


def _elide(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"
