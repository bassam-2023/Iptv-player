"""Midnight-Violet — unified dark theme for IPTV Player (redesign handoff).

DROP-IN REPLACEMENT for iptv_player/ui/theme.py.

This replaces the previous *two* palettes (the cyan "neo-glass" player theme and
the green "streaming dashboard" Home theme) with one cohesive violet system that
covers every screen. Selector names (objectNames) are unchanged, so it restyles
your existing widgets with no Python-layout changes required.

What still needs new Python (NOT stylesheet — see the handoff doc):
  • Spotlight hero, the horizontal card carousels, and the TV-Guide/EPG grid are
    NEW widgets. QSS only colours what already exists.
  • Soft drop-shadows  -> use add_shadow() below (QSS has no box-shadow).
  • The pulsing LIVE dot -> a small QPropertyAnimation (snippet in the doc).

Fonts: bundle Hanken Grotesk + JetBrains Mono .ttf files in
iptv_player/resources/fonts/ and they load automatically; otherwise it falls
back to Segoe UI / Consolas so the app still looks right unbundled.
"""

from __future__ import annotations

import os

from PySide6.QtCore import Qt, QEvent, QObject, QPropertyAnimation, QRectF
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPainter
from PySide6.QtWidgets import (
    QApplication,
    QGraphicsDropShadowEffect,
    QGraphicsOpacityEffect,
    QWidget,
)

# --------------------------------------------------------------------------- #
#  TOKENS — the whole system in one place
# --------------------------------------------------------------------------- #
# Surfaces (near-black, faint violet undertone)
APP_BG   = "#0A0C14"   # window / page background
SURFACE  = "#11131D"   # sidebar, inputs
SURFACE_DEEP = "#0D0F18"  # darker-than-SURFACE tone; Live TV channel-browser column bg
CARD     = "#161A26"   # cards, channel tiles, menus
RAISED   = "#1D2230"   # hover / raised surface
PANEL    = "#0E1119"   # card/panel background (e.g. behind the login card)

# Accent — violet
ACCENT      = "#7C6CFF"  # primary
ACCENT_HI   = "#9A8CFF"  # bright (hover / icons)
ACCENT_DEEP = "#5B4BE0"  # deep (gradient end)

# Text ramp
TEXT_HI    = "#F3F4FA"   # headings
TEXT       = "#C5CAD8"   # body
TEXT_DIM   = "#868DA0"   # secondary
TEXT_FAINT = "#565D70"   # tertiary / disabled

# Signal colours
LIVE = "#FF4D6D"  # on-air / live dot
LIVE_HI = "#FF8298"  # readable text/icon tint on a LIVE-tinted chip/panel
LIVE_FILL = "rgba(255,77,109,46)"   # ~18% LIVE tint (LivePill / LiveChipRed family)
LIVE_LINE = "rgba(255,77,109,102)"  # ~40% LIVE border (LiveChipRed family)
OK   = "#36D399"  # HD / connected / active status
GOLD = "#E5B567"  # 4K badge
ON_OK   = "#052016"  # readable text on an OK (green) chip
ON_GOLD = "#201708"  # readable text on a GOLD (4K) chip
WHITE = "#FFFFFF"  # pure-white icon/thumb fills (gradient buttons, toggle thumb)
TOGGLE_OFF = "#2A3042"  # pill-toggle track, unchecked state

# Title bar (custom frameless chrome)
TITLE_SEP = "#3a4051"  # the "—" between app name and profile
WIN_BTN    = "#6b7180"  # minimize/maximize glyphs
WIN_BTN_HI = "#9aa0b0"  # close glyph

# Lines & tints  (Qt rgba alpha is 0-255)
BORDER      = "rgba(255,255,255,20)"    # ~8%  hairline border
BORDER_STRONG = "rgba(255,255,255,26)"  # ~10% hairline border (floating-over-video chrome)
HAIRLINE    = "rgba(255,255,255,14)"    # ~5%  divider
WHITE_HOVER = "rgba(255,255,255,16)"    # ~6%  neutral hover
ACCENT_FILL = "rgba(124,108,255,36)"    # ~14% accent tint (selected/checked)
ACCENT_LINE = "rgba(124,108,255,102)"   # ~40% accent border
ACCENT_HOVER = "rgba(124,108,255,60)"   # button hover fill

# Gradients
GRAD_HERO   = ("qlineargradient(x1:0, y1:0, x2:1, y2:1, "
               "stop:0 #1C1A40, stop:0.55 #15162A, stop:1 #121420)")
GRAD_ACCENT = ("qlineargradient(x1:0, y1:0, x2:1, y2:1, "
               "stop:0 #8B7BFF, stop:1 #6A57F5)")  # ~135deg diagonal (CSS linear-gradient(135deg, ...))

# Type family names — overwritten by _load_fonts() at apply time.
UI_FONT = "Segoe UI"
MONO_FONT = "Consolas"

_FONT_DIR = os.path.join(os.path.dirname(__file__), "..", "resources", "fonts")


# --------------------------------------------------------------------------- #
#  Fonts
# --------------------------------------------------------------------------- #
def _load_fonts() -> None:
    """Register bundled .ttf/.otf and pick Hanken Grotesk + JetBrains Mono."""
    global UI_FONT, MONO_FONT
    try:
        if os.path.isdir(_FONT_DIR):
            for name in os.listdir(_FONT_DIR):
                if name.lower().endswith((".ttf", ".otf")):
                    QFontDatabase.addApplicationFont(os.path.join(_FONT_DIR, name))
        families = set(QFontDatabase.families())
        if "Hanken Grotesk" in families:
            UI_FONT = "Hanken Grotesk"
        if "JetBrains Mono" in families:
            MONO_FONT = "JetBrains Mono"
    except Exception:  # pragma: no cover - cosmetic, never fatal
        pass


def mono(size: int = 12, weight: QFont.Weight = QFont.Weight.Medium) -> QFont:
    """A tabular mono font for times, stats, channel numbers, EPG, badges."""
    f = QFont(MONO_FONT, size)
    f.setWeight(weight)
    f.setStyleHint(QFont.StyleHint.Monospace)
    return f


def add_shadow(widget: QWidget, blur: int = 40, y: int = 14, alpha: int = 150) -> None:
    """Soft drop-shadow (QSS cannot do box-shadow). Call on cards / the hero /
    the floating OSD bar after you create them."""
    effect = QGraphicsDropShadowEffect(widget)
    effect.setBlurRadius(blur)
    effect.setXOffset(0)
    effect.setYOffset(y)
    effect.setColor(QColor(0, 0, 0, alpha))
    widget.setGraphicsEffect(effect)


def add_glow(widget: QWidget, color: str, blur: int = 10, alpha: int = 200) -> None:
    """Symmetric colored halo (QGraphicsDropShadowEffect with no offset), e.g.
    the violet ring around a selected Settings > Appearance accent swatch."""
    effect = QGraphicsDropShadowEffect(widget)
    effect.setBlurRadius(blur)
    effect.setXOffset(0)
    effect.setYOffset(0)
    c = QColor(color)
    c.setAlpha(alpha)
    effect.setColor(c)
    widget.setGraphicsEffect(effect)


def track(widget_or_font: QWidget | QFont, px: float) -> QFont:
    """Apply absolute letter-spacing (Qt Style Sheets silently ignore CSS
    letter-spacing). Pass a QLabel/QWidget to set+apply its font in place, or
    a QFont to get back a spaced copy. Mirrors the manual
    QFont.setLetterSpacing(AbsoluteSpacing, ...) calls already used in
    home_page.py."""
    if isinstance(widget_or_font, QFont):
        f = QFont(widget_or_font)
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, px)
        return f
    f = widget_or_font.font()
    f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, px)
    widget_or_font.setFont(f)
    return f


class LiveDot(QWidget):
    """A small filled circle that pulses opacity on a loop — the design's
    ``@keyframes livepulse`` (2s, opacity 1 -> .35 -> 1), used only on the
    LIVE indicators the design itself marks with that animation (the
    Spotlight hero's eyebrow pill and the player's now-playing card) — most
    other LIVE chips (carousel tiles, search rows) are static in the design
    too, so don't wire this in everywhere a dot appears."""

    def __init__(self, color: str = LIVE, size: int = 6, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._color = color
        self.setFixedSize(size, size)
        effect = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(effect)
        self._anim = QPropertyAnimation(effect, b"opacity", self)
        self._anim.setDuration(1600)
        self._anim.setStartValue(1.0)
        self._anim.setKeyValueAt(0.5, 0.35)
        self._anim.setEndValue(1.0)
        self._anim.setLoopCount(-1)
        self._anim.start()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(self._color))
        p.drawEllipse(self.rect())
        p.end()


class FocusGlow(QObject):
    """Border-hugging accent glow for text inputs on focus (design's
    ``box-shadow: 0 0 0 3px rgba(124,108,255,.14)`` on top of the existing 1px
    border-color swap, which QSS can't express). Install once and keep it
    alive: ``self._glow = theme.FocusGlow(my_line_edit)``."""

    def __init__(self, widget: QWidget, color: str = ACCENT, blur: int = 9, alpha: int = 90) -> None:
        super().__init__(widget)
        self._widget = widget
        self._color = color
        self._blur = blur
        self._alpha = alpha
        widget.installEventFilter(self)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is self._widget:
            if event.type() == QEvent.Type.FocusIn:
                add_glow(self._widget, self._color, blur=self._blur, alpha=self._alpha)
            elif event.type() == QEvent.Type.FocusOut:
                self._widget.setGraphicsEffect(None)
        return False


def draw_active_rail(painter: QPainter, rect, color: str = ACCENT, width: int = 3, inset: int = 8) -> None:
    """Paint the design's floating inset selection rail (a short rounded bar,
    not a full-bleed border) along the left edge of ``rect``. Call from a
    selected/checked item's paintEvent instead of a QSS ``border-left``."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color))
    bar = QRectF(rect.left(), rect.top() + inset, width, rect.height() - 2 * inset)
    painter.drawRoundedRect(bar, width / 2, width / 2)
    painter.restore()


# --------------------------------------------------------------------------- #
#  Global stylesheet (objectNames match the existing UI — true drop-in)
# --------------------------------------------------------------------------- #
STYLESHEET = f"""
QMainWindow, QDialog {{ background: {APP_BG}; }}
#Root, #HomePage {{ background: {APP_BG}; }}
QWidget {{ color: {TEXT}; }}

/* Channel / category lists */
QListWidget {{ background: transparent; border: none; outline: 0; padding: 2px; }}
QListWidget::item {{
    color: {TEXT}; padding: 8px 11px; margin: 2px 4px;
    border-radius: 10px; border-left: 3px solid transparent;
}}
QListWidget::item:hover {{ background: {WHITE_HOVER}; color: {TEXT_HI}; }}
QListWidget::item:selected {{
    background: {ACCENT_FILL};
    border-left: 3px solid {ACCENT};
    color: {TEXT_HI};
}}

/* ====================================================================== */
/*  Live TV channel browser (flat column; rail painted via                */
/*  draw_active_rail(), not QSS border-left — see theme.py docstring)     */
/* ====================================================================== */
#ChannelBrowser {{
    background: {SURFACE_DEEP}; border: none; border-right: 1px solid {BORDER};
    border-radius: 0;
}}
QPushButton#BrowserCatBtn {{
    color: {TEXT_HI}; background: transparent; border: none; text-align: left;
    font-size: 17px; font-weight: 700; padding: 4px 2px; min-width: 0; border-radius: 8px;
}}
QPushButton#BrowserCatBtn:hover {{ color: {TEXT_HI}; background: {WHITE_HOVER}; }}
#BrowserCatCaret {{ color: {TEXT_DIM}; background: transparent; }}
/* Custom rich channel-row item widget (logo + name + programme + live dot),
   used inside the existing QListWidget in place of QListWidget::item. The
   3px transparent border-left reserves the design's floating inset-rail
   slot — draw_active_rail() paints the actual bar on top when selected, so
   this stays 0-visual-effect and never doubles up with the paint helper. */
#ChannelRow {{
    background: transparent; border-radius: 11px; padding: 9px 11px;
    border-left: 3px solid transparent;
}}
#ChannelRow:hover {{ background: {WHITE_HOVER}; }}
#ChannelRow[selected="true"] {{
    background: {ACCENT_FILL};
    border-top: 1px solid {ACCENT_LINE}; border-right: 1px solid {ACCENT_LINE};
    border-bottom: 1px solid {ACCENT_LINE};
}}
#ChannelRowName {{ color: {TEXT}; font-size: 13.5px; font-weight: 600; background: transparent; }}
#ChannelRow[selected="true"] #ChannelRowName {{ color: {TEXT_HI}; }}
#ChannelRowProgram {{ color: {TEXT_DIM}; font-size: 11.5px; font-weight: 500; background: transparent; }}

/* Filter box */
QLineEdit#Filter {{
    background: {CARD}; border: 1px solid {BORDER};
    border-radius: 10px; padding: 8px 11px;
    color: {TEXT}; selection-background-color: {ACCENT};
}}
QLineEdit#Filter:focus {{ border: 1px solid {ACCENT}; }}

/* Slim scrollbars */
QScrollBar:vertical {{ background: transparent; width: 9px; margin: 4px 2px; }}
QScrollBar::handle:vertical {{
    background: rgba(255,255,255,32); border-radius: 4px; min-height: 32px;
}}
QScrollBar::handle:vertical:hover {{ background: {ACCENT_LINE}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
QScrollBar:horizontal {{ background: transparent; height: 9px; margin: 2px 4px; }}
QScrollBar::handle:horizontal {{
    background: rgba(255,255,255,32); border-radius: 4px; min-width: 32px;
}}
QScrollBar::handle:horizontal:hover {{ background: {ACCENT_LINE}; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{ background: transparent; }}

QSplitter::handle {{ background: transparent; }}
QSplitter::handle:horizontal {{ width: 10px; }}

/* Menus / status */
QMenuBar {{ background: transparent; color: {TEXT_DIM}; }}
QMenuBar::item {{ background: transparent; padding: 6px 12px; }}
QMenuBar::item:selected {{ background: {WHITE_HOVER}; border-radius: 6px; color: {TEXT_HI}; }}
QMenu {{
    background: {CARD}; border: 1px solid {BORDER};
    border-radius: 10px; padding: 6px;
}}
QMenu::item {{ padding: 7px 22px; border-radius: 7px; }}
QMenu::item:selected {{ background: {ACCENT_FILL}; color: {TEXT_HI}; }}

QStatusBar {{ background: transparent; color: {TEXT_DIM}; }}
QStatusBar::item {{ border: 0; }}

QToolTip {{
    background: {CARD}; color: {TEXT_HI};
    border: 1px solid {ACCENT_LINE}; border-radius: 8px; padding: 6px 9px;
}}

/* Dialogs + message boxes */
QMessageBox, QDialog {{ background-color: {APP_BG}; }}
QMessageBox QLabel, QDialog QLabel {{ color: {TEXT}; background: transparent; }}

/* Generic buttons (dialogs / message boxes — the OSD is scoped separately) */
QPushButton {{
    color: {TEXT_HI};
    background-color: {WHITE_HOVER};
    border: 1px solid {BORDER};
    border-radius: 10px;
    padding: 9px 18px; min-width: 84px;
}}
QPushButton:hover {{ background-color: {ACCENT_HOVER}; border-color: {ACCENT_LINE}; color: #ffffff; }}
QPushButton:pressed {{ background-color: rgba(124,108,255,120); }}
QPushButton:default {{
    background: {GRAD_ACCENT}; border: 1px solid {ACCENT_HI};
    color: #ffffff; font-weight: 700;
}}
QPushButton:default:hover {{ background: {ACCENT_HI}; color: #0A0C14; }}
QPushButton:disabled {{
    color: {TEXT_FAINT}; background-color: rgba(255,255,255,8);
    border-color: {HAIRLINE};
}}

/* Text inputs */
QLineEdit {{
    background-color: {SURFACE}; border: 1px solid {BORDER};
    border-radius: 10px; padding: 9px 12px;
    color: {TEXT_HI}; selection-background-color: {ACCENT};
}}
QLineEdit:focus {{ border-color: {ACCENT}; }}
QTextEdit, QPlainTextEdit {{
    background-color: {SURFACE}; border: 1px solid {BORDER};
    border-radius: 10px; color: {TEXT};
    selection-background-color: {ACCENT};
}}
QProgressBar {{
    background-color: rgba(255,255,255,16); border: none;
    border-radius: 4px; height: 8px; text-align: center; color: {TEXT};
}}
QProgressBar::chunk {{ background: {GRAD_ACCENT}; border-radius: 4px; }}

/* ====================================================================== */
/*  Custom frameless title bar                                            */
/* ====================================================================== */
#TitleBar {{ background: {APP_BG}; border-bottom: 1px solid {HAIRLINE}; }}
#TitleAppName {{ color: {TEXT}; font-size: 12px; font-weight: 600; }}
#TitleSep {{ color: {TITLE_SEP}; font-size: 12px; }}
#TitleProfile {{ color: {TEXT_DIM}; font-size: 12px; font-weight: 500; }}
/* Native caption-button look: 46x40 (set in code), square corners, flush to
   the window's top-right — a deliberate usability override of the design's
   smaller 34x28 rounded pills. */
QPushButton#WinMin, QPushButton#WinMax, QPushButton#WinClose {{
    background: transparent; border: none; border-radius: 0; min-width: 0; padding: 0;
}}
QPushButton#WinMin:hover, QPushButton#WinMax:hover {{ background: {WHITE_HOVER}; }}
QPushButton#WinClose:hover {{ background: rgba(255,77,109,230); }}

/* Now-playing overlay card (top-left of the video). Border uses a literal
   ~10%-white (not the generic {{BORDER}} ~8% token) to match the design's
   `rgba(255,255,255,.1)` on this card exactly — same literal the OSD bar
   below and the design's shared logo() helper both use, so the whole
   floating-over-video cluster reads as one consistent hairline weight. */
#NowPlayingCard {{
    background: rgba(13,15,24,168);
    border: 1px solid {BORDER_STRONG}; border-radius: 14px;
}}
#NowPlayingLogo {{
    background: {SURFACE}; border: 1px solid {BORDER_STRONG}; border-radius: 10px;
}}
#NowPlayingName {{ color: {TEXT_HI}; font-size: 16px; font-weight: 700; }}
#NowPlayingProgram {{ color: {TEXT}; font-size: 12.5px; font-weight: 500; }}
#NowPlayingTime {{ color: {TEXT_DIM}; }}
QProgressBar#NowPlayingProgress {{
    background: rgba(255,255,255,18); border: none; border-radius: 1px; max-height: 3px;
}}
QProgressBar#NowPlayingProgress::chunk {{ background: {ACCENT_HI}; border-radius: 1px; }}

/* Floating utility button, top-right of the video (reload / HLS toggle) —
   same literal border as #NowPlayingCard/#OsdBar, see comment above. */
QPushButton#VideoGearBtn {{
    background: rgba(13,15,24,153); border: 1px solid {BORDER_STRONG};
    border-radius: 11px; min-width: 0; padding: 0;
}}
QPushButton#VideoGearBtn:hover {{ background: {ACCENT_HOVER}; border-color: {ACCENT_LINE}; }}

/* TV Guide / EPG grid (panes are custom-painted from tokens) */
#EpgScroll {{ background: {APP_BG}; border: none; }}
#EpgRuler, #EpgChannelCol, #EpgGrid {{ background: {APP_BG}; }}
#EpgCorner {{
    background: transparent; color: {TEXT_FAINT};
    border: none;
    font-size: 10px; font-weight: 700; letter-spacing: 1px;
}}
#EpgTitle {{ color: {TEXT_HI}; font-size: 24px; font-weight: 800; letter-spacing: -0.4px; }}
#EpgSubtitle {{ color: {TEXT_DIM}; font-size: 13px; font-weight: 500; }}
#EpgNowPill {{ background: {ACCENT_FILL}; border: 1px solid {ACCENT_LINE}; border-radius: 9px; }}
#EpgNowLabel {{ color: {TEXT_HI}; font-size: 12.5px; font-weight: 700; }}
#EpgNowTime {{ color: {ACCENT_HI}; }}
#EpgFilterChip {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: 10px; }}
#EpgFilterChipText {{ color: {TEXT}; font-size: 12.5px; font-weight: 600; }}
QPushButton#EpgNavBtn {{
    background: {CARD}; border: 1px solid {BORDER}; border-radius: 9px; min-width: 0; padding: 0;
}}
QPushButton#EpgNavBtn:hover {{ border-color: {ACCENT_LINE}; background: {RAISED}; }}

/* Movies / Series (VOD) library + detail */
#PosterCard {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: 12px; }}
#PosterCard:hover {{ border: 1px solid {ACCENT_LINE}; }}
#PosterName {{ color: {TEXT_HI}; font-size: 13px; font-weight: 600; }}
#PosterMeta {{ color: {TEXT_DIM}; font-size: 11.5px; font-weight: 500; }}
#FeaturedBanner {{ background: transparent; border: none; }}
#FeaturedEyebrow {{ color: {ACCENT_HI}; font-size: 10px; font-weight: 700; letter-spacing: 2px; }}
#FeaturedTitle {{ color: {TEXT_HI}; font-size: 34px; font-weight: 800; letter-spacing: -0.8px; }}
#FeaturedMeta {{ color: {TEXT}; font-size: 13px; font-weight: 500; }}
QPushButton#GenreChip {{
    color: #A7AEC0; background: {CARD}; border: 1px solid {BORDER};
    border-radius: 9px; padding: 7px 15px; font-size: 12.5px; font-weight: 600; min-width: 0;
}}
QPushButton#GenreChip:hover {{ color: {TEXT_HI}; border-color: {ACCENT_LINE}; }}
QPushButton#GenreChip:checked {{ color: #0A0C14; background: {ACCENT_HI}; border-color: {ACCENT_HI}; }}
#ChipScroll {{ background: transparent; border: none; }}
#LibraryCount {{ color: {TEXT_DIM}; font-size: 13px; font-weight: 500; }}
/* Library search box (Movies/Series header, right of the title) — same
   family as the Live TV #Filter box. */
QLineEdit#LibrarySearch {{
    background: {CARD}; border: 1px solid {BORDER};
    border-radius: 10px; padding: 8px 12px;
    color: {TEXT}; font-size: 12.5px;
    selection-background-color: {ACCENT};
}}
QLineEdit#LibrarySearch:focus {{ border: 1px solid {ACCENT}; }}
#LibrarySortChip {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: 10px; }}
#LibrarySortChipText {{ color: {TEXT}; font-size: 12.5px; font-weight: 600; }}
#DetailBackdrop {{ background: transparent; border: none; }}
#DetailPoster {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 14px; }}
#DetailTitle {{ color: {TEXT_HI}; font-size: 44px; font-weight: 800; letter-spacing: -1.2px; }}
#DetailSectionTitle {{ color: {TEXT_HI}; font-size: 15px; font-weight: 700; }}
#LibraryTitle {{ color: {TEXT_HI}; font-size: 20px; font-weight: 800; }}
/* Meta-row segments (hero banner + movie/series detail): the design mixes
   plain-text and mono-numeric spans with different colours inline in one
   flex row, so each segment is its own QLabel rather than one baked-together
   string — #MetaMono's colour varies per context via a `tone` property
   (unset/"dim"/"bright") since the same mono rating/year shape is coloured
   differently on the hero banner vs. the movie/series detail pages. */
#DetailMeta {{ color: {TEXT}; font-size: 13px; font-weight: 500; }}
#MetaStar {{ color: {GOLD}; }}
#MetaDot {{ color: {TEXT_FAINT}; font-size: 13px; font-weight: 500; }}
#MetaMono {{ color: {TEXT}; }}
#MetaMono[tone="dim"] {{ color: {TEXT_DIM}; }}
#MetaMono[tone="bright"] {{ color: {WHITE}; }}
#DetailQualityChip {{
    color: {GOLD}; background: transparent; border: 1px solid rgba(229,181,103,102);
    border-radius: 5px; padding: 2px 6px; font-size: 10px; font-weight: 700;
}}
#DetailGenreChip {{
    color: {TEXT}; background: {BORDER}; border: 1px solid rgba(255,255,255,31);
    border-radius: 8px; padding: 4px 11px; font-size: 11px; font-weight: 600;
}}
#DetailSynopsis {{ color: #AEB4C4; font-size: 14px; }}
#CastName {{ color: {TEXT_HI}; font-size: 13px; font-weight: 600; }}
#CastRole {{ color: {TEXT_DIM}; font-size: 11.5px; font-weight: 500; }}
QPushButton#DetailIconBtn {{
    background: {BORDER_STRONG}; border: 1px solid rgba(255,255,255,41);
    border-radius: 12px; min-width: 0; padding: 0;
}}
QPushButton#DetailIconBtn:hover {{ border-color: {ACCENT_LINE}; background: {RAISED}; }}
#EpisodeRow {{ background: transparent; border: 1px solid rgba(255,255,255,15); border-radius: 12px; }}
#EpisodeRow:hover {{ border-color: {ACCENT_LINE}; background: {RAISED}; }}
#EpisodeRow[inProgress="true"] {{
    background: rgba(124,108,255,20); border-color: rgba(124,108,255,77);
}}
#EpisodeTitle {{ color: {TEXT_HI}; font-size: 14px; font-weight: 700; }}
#EpisodeWatched {{ color: {OK}; font-size: 10px; font-weight: 600; }}
#EpisodeResume {{ color: {ACCENT_HI}; font-size: 10px; font-weight: 600; }}
#EpisodePlot {{ color: #9aa1b2; font-size: 12.5px; }}
/* Flat per-episode download icon button (right side of an #EpisodeRow). */
QPushButton#EpisodeDownloadBtn {{
    background: transparent; border: none; border-radius: 8px;
    min-width: 0; padding: 0;
}}
QPushButton#EpisodeDownloadBtn:hover {{ background: {WHITE_HOVER}; }}
QPushButton#SeasonTab {{
    color: {TEXT_DIM}; background: transparent; border: 1px solid transparent;
    border-radius: 9px; padding: 8px 16px; font-size: 13px; font-weight: 600; min-width: 0;
}}
QPushButton#SeasonTab:hover {{ color: {TEXT_HI}; border-color: {ACCENT_LINE}; }}
QPushButton#SeasonTab:checked {{
    color: {TEXT_HI}; background: {ACCENT_FILL}; border-color: {ACCENT_LINE};
}}

/* ====================================================================== */
/*  Sidebar                                                               */
/* ====================================================================== */
#Sidebar {{ background: {SURFACE}; border-right: 1px solid {BORDER}; }}
#SidebarBrand {{ background: transparent; }}
#BrandWord {{ color: {TEXT_HI}; font-size: 15px; font-weight: 800; }}
#BrandSub {{ color: {TEXT_DIM}; font-size: 8px; font-weight: 600; }}
#SidebarDivider {{ background: {BORDER}; border: none; max-height: 1px; }}
QPushButton#NavButton {{
    text-align: left; color: {TEXT_DIM};
    background: transparent; border: none; border-left: 3px solid transparent;
    border-radius: 10px; padding: 9px 11px;
    font-size: 14px; font-weight: 500; min-width: 0;
}}
QPushButton#NavButton:hover {{ background: {WHITE_HOVER}; color: {TEXT_HI}; }}
QPushButton#NavButton:checked {{
    background: {ACCENT_FILL}; color: {TEXT_HI}; font-weight: 700;
    border-left: 3px solid transparent;
}}
QPushButton#NavButton:disabled {{ color: {TEXT_FAINT}; }}
/* NavButton's checked-state rail is now painted by draw_active_rail() (the
   design's floating inset bar, not a full-bleed border) — the border-left
   above stays transparent purely to reserve layout space so callers can
   call draw_active_rail() from NavButton.paintEvent() without a text
   reflow. See draw_active_rail() docstring. */
QLabel#SoonBadge {{
    color: {ACCENT_HI}; background: {ACCENT_FILL};
    border: 1px solid {ACCENT_LINE}; border-radius: 7px;
    font-size: 9px; font-weight: 800; letter-spacing: 1px; padding: 1px 6px;
}}
QPushButton#SidebarCollapse {{
    color: {TEXT_DIM}; background: transparent; border: none;
    font-size: 16px; min-width: 0; padding: 4px 6px;
}}
QPushButton#SidebarCollapse:hover {{ color: {TEXT_HI}; }}
/* Version label pinned at the very bottom of the sidebar (design: mono
   500/11px, TEXT_FAINT) — a distinct rule from #DashSubtitle so it can't
   drift when that one changes for the dashboard header. */
#SidebarVersion {{ color: {TEXT_FAINT}; background: transparent; }}

/* ====================================================================== */
/*  Dashboard content                                                     */
/* ====================================================================== */
#DashScroll {{ background: {APP_BG}; border: none; }}
#DashContent {{ background: {APP_BG}; }}
#DashScroll > QWidget {{ background: {APP_BG}; }}
#DashSubtitle {{ color: {TEXT_DIM}; font-size: 14px; }}
#SectionTitle {{ color: {TEXT_HI}; font-size: 18px; font-weight: 700; }}
#PageTitle {{ color: {TEXT_HI}; font-size: 24px; font-weight: 800; }}
#PageSubtitle {{ color: {TEXT_DIM}; font-size: 13px; font-weight: 500; }}
#SeeAll {{ background: transparent; }}
#SeeAllText {{ color: {ACCENT_HI}; font-size: 12px; font-weight: 600; background: transparent; }}
#StatCard {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: 14px; }}
#StatLabel {{ color: {TEXT_DIM}; font-size: 11px; font-weight: 700; letter-spacing: 1px; }}
#StatValue {{ color: {TEXT_HI}; }}
QPushButton#HeaderIconBtn {{
    color: {TEXT_HI}; background: {CARD}; border: 1px solid {BORDER};
    border-radius: 11px; padding: 9px 13px; font-size: 14px; font-weight: 600; min-width: 0;
}}
QPushButton#HeaderIconBtn:hover {{ border-color: {ACCENT_LINE}; background: {RAISED}; }}

/* Primary violet-gradient CTA (hero/login/detail Play-Resume buttons) */
QPushButton#HeroResume {{
    color: #ffffff; background: {GRAD_ACCENT};
    border: none; border-radius: 12px;
    padding: 14px 30px; font-size: 15px; font-weight: 700;
}}
QPushButton#HeroResume:hover {{ background: {ACCENT_HI}; }}
QPushButton#HeroResume[size="detail"] {{ padding: 13px 30px; }}
QPushButton#HeroResume[size="series"] {{ padding: 12px 26px; }}

/* Cards (playlists) + add-card */
#Card {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: 14px; }}
#Card:hover {{ border: 1px solid {ACCENT_LINE}; background: {RAISED}; }}
#AddCardNew {{ background: transparent; border: 2px dashed {ACCENT_LINE}; border-radius: 14px; }}
#AddCardNew:hover {{ border: 2px dashed {ACCENT}; }}
#CardTitle {{ color: {TEXT_HI}; font-size: 16px; font-weight: 700; }}
#CardMeta {{ color: {TEXT_DIM}; font-size: 13px; }}
#CardBadge {{
    color: #06210f; background: {OK};
    border-radius: 5px; padding: 1px 6px; font-size: 8px; font-weight: 700;
}}
#AddGlyph {{ color: {ACCENT_HI}; font-size: 26px; font-weight: 800; }}
#AddLabel {{ color: {TEXT_DIM}; font-size: 14px; font-weight: 600; }}
QPushButton#CardEdit {{
    color: {TEXT_DIM}; background: {CARD}; border: 1px solid {BORDER};
    border-radius: 8px; font-size: 13px; padding: 0; min-width: 0;
}}
QPushButton#CardEdit:hover {{ color: {TEXT_HI}; border-color: {ACCENT_LINE}; background: {RAISED}; }}

/* Horizontal scrollers */
#RowScroll {{ background: transparent; border: none; }}
#RowScroll > QWidget {{ background: transparent; }}
#RowInner {{ background: transparent; }}
#RowScroll QScrollBar:horizontal {{ background: transparent; height: 8px; margin: 2px 4px; }}
#RowScroll QScrollBar::handle:horizontal {{
    background: rgba(255,255,255,28); border-radius: 4px; min-width: 40px;
}}
#RowScroll QScrollBar::handle:horizontal:hover {{ background: {ACCENT_LINE}; }}
#RowScroll QScrollBar::add-line:horizontal,
#RowScroll QScrollBar::sub-line:horizontal {{ width: 0; }}

/* Empty states */
#EmptyTitle {{ color: {TEXT_HI}; font-size: 15px; font-weight: 700; }}
#EmptyHint {{ color: {TEXT_DIM}; font-size: 13px; }}

/* Search + Settings sub-pages */
QLineEdit#DashSearch {{
    background: {CARD}; border: 1px solid {ACCENT_LINE}; border-radius: 13px;
    padding: 14px 17px; font-size: 15px; font-weight: 500; color: {TEXT_HI};
    selection-background-color: {ACCENT};
}}
QLineEdit#DashSearch:focus {{ border: 1px solid {ACCENT}; }}
QListWidget#SearchResults {{ background: transparent; border: none; }}
QListWidget#SearchResults::item {{
    color: {TEXT_HI}; padding: 11px 13px; margin: 3px 0;
    border-radius: 12px; border: 1px solid transparent;
}}
QListWidget#SearchResults::item:hover {{ background: {CARD}; }}
QListWidget#SearchResults::item:selected {{
    background: {ACCENT_FILL}; border: 1px solid {ACCENT_LINE};
}}
#SearchGroup {{
    color: {TEXT_FAINT}; font-size: 10px; font-weight: 700;
    padding: 14px 0px 6px 2px;
}}
#SearchRow {{ background: transparent; border: 1px solid transparent; border-radius: 12px; }}
#SearchRow:hover {{ background: {CARD}; }}
#SearchRow[first="true"] {{ background: rgba(124,108,255,31); border: 1px solid rgba(124,108,255,89); }}
#SearchRowLogo {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 10px; }}
/* Category/playlist result rows: an icon block (squares-four / stack) in
   place of a per-name gradient logo — matches the design's `res()` else-branch. */
#SearchRowIconBlock {{ background: {RAISED}; border-radius: 11px; }}
#SearchRowName {{ color: {TEXT_HI}; font-size: 14px; font-weight: 600; }}
#SearchRowMeta {{ color: {TEXT_DIM}; font-size: 12px; font-weight: 500; }}
#SearchRowSwitch {{ color: {TEXT_DIM}; font-size: 11px; font-weight: 600; background: transparent; }}

/* Settings — account card, decoder pill, appearance */
#AccountCard {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 rgba(124,108,255,36), stop:0.62 {SURFACE}, stop:1 {SURFACE});
    border: 1px solid rgba(124,108,255,76); border-radius: 16px;
}}
#AccountName {{ color: {TEXT_HI}; font-size: 17px; font-weight: 700; }}
#AccountMeta {{ color: {TEXT_DIM}; }}
/* "Expires ..." / "Connections ..." meta pair: label in body font, value in
   mono — split into two QLabels per pair (see _meta_pair in home_page.py)
   since QSS/rich-text can't mix font-family + weight as cleanly as a helper. */
#AccountMetaLabel {{ color: {TEXT_DIM}; font-size: 12px; font-weight: 500; background: transparent; }}
#AccountMetaValue {{ color: {TEXT}; font-size: 12px; background: transparent; }}
/* Account-card "ACTIVE" badge: translucent green pill + a static dot — a
   different family from the solid #CardBadge used on playlist cards. */
#AccountBadge {{
    background: rgba(54,211,153,41); border: 1px solid rgba(54,211,153,102);
    border-radius: 6px; padding: 2px 8px;
}}
#AccountBadgeDot {{ background: {OK}; border-radius: 3px; }}
#AccountBadgeText {{ color: {OK}; background: transparent; }}
/* "Account info" / "Edit" pill buttons on the account card — a dedicated
   objectName so this doesn't share (and can't drift from) vod_page.py's
   #HeaderIconBtn back-button styling. */
QPushButton#AccountPillBtn {{
    color: {TEXT}; background: {CARD}; border: 1px solid {BORDER_STRONG};
    border-radius: 10px; padding: 9px 15px; font-size: 12.5px; font-weight: 600; min-width: 0;
}}
QPushButton#AccountPillBtn:hover {{ border-color: {ACCENT_LINE}; background: {RAISED}; }}
#DecoderPill {{
    background: rgba(54,211,153,30);
    border: 1px solid rgba(54,211,153,76); border-radius: 7px;
}}
#DecoderPill[hw="false"] {{
    background: rgba(255,255,255,16); border-color: {BORDER};
}}
#DecoderPillText {{ color: {OK}; background: transparent; }}
#DecoderPill[hw="false"] #DecoderPillText {{ color: {TEXT_DIM}; }}
QPushButton#AccentSwatch {{
    min-width: 30px; max-width: 30px; min-height: 30px; max-height: 30px;
    border-radius: 15px; border: 2px solid transparent;
}}
QPushButton#AccentSwatch:checked {{ border: 2px solid #ffffff; }}
QPushButton#AccentSwatch[tone="violet"] {{ background: {ACCENT}; }}
QPushButton#AccentSwatch[tone="green"] {{ background: {OK}; }}
QPushButton#AccentSwatch[tone="gold"] {{ background: {GOLD}; }}
QPushButton#AccentSwatch[tone="rose"] {{ background: {LIVE}; }}
QPushButton#AccentSwatch[tone="blue"] {{ background: #4D8CFF; }}
/* Density: one bordered group container; segments themselves carry no border
   of their own, only a background swap — matches the design's seg() control. */
#DensityGroup {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: 10px; }}
QPushButton#DensitySeg {{
    color: #A7AEC0; background: transparent; border: none;
    padding: 8px 0; font-size: 12.5px; font-weight: 600; min-width: 0; border-radius: 8px;
}}
QPushButton#DensitySeg:checked {{ color: #0A0C14; background: {ACCENT_HI}; }}

/* Login / add-playlist card */
#LoginCard {{ background: {PANEL}; border: 1px solid rgba(255,255,255,23); border-radius: 20px; }}
#LoginTitle {{ color: {TEXT_HI}; font-size: 22px; font-weight: 800; letter-spacing: -0.3px; }}
#LoginSub {{ color: {TEXT_DIM}; font-size: 13px; font-weight: 500; }}
#LoginStatus {{ color: {LIVE}; font-size: 12px; }}
#LoginFooter {{ color: {TEXT_FAINT}; font-size: 12px; }}
#LoginFieldLabel {{ color: #A7AEC0; font-size: 11.5px; font-weight: 600; }}
#LoginFieldOptional {{ color: {TEXT_FAINT}; font-size: 10px; font-weight: 500; }}
QLineEdit#LoginField {{
    background-color: {SURFACE}; border: 1px solid {BORDER_STRONG};
    border-radius: 11px; padding: 12px 14px;
    color: #E6EAF4; font-size: 13.5px; font-weight: 500;
    selection-background-color: {ACCENT};
}}
QLineEdit#LoginField:focus {{ border: 1px solid {ACCENT}; }}
QPushButton#LoginCancelBtn {{
    color: {TEXT_HI}; background: {BORDER_STRONG};
    border: 1px solid {BORDER}; border-radius: 12px;
    padding: 14px 18px; font-size: 15px; font-weight: 600;
}}
QPushButton#LoginCancelBtn:hover {{ background: rgba(255,255,255,38); border-color: {ACCENT_LINE}; }}
#SettingsCard {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 16px; }}
#SettingsRowTitle {{ color: {TEXT_HI}; font-size: 15px; font-weight: 700; }}
#SettingsRowHint {{ color: {TEXT_DIM}; font-size: 12px; font-weight: 500; }}
/* A single row inside Playback/Appearance: label+hint (left) & a control
   (right), 11px vertical padding + a hairline bottom border — matches the
   design's srow(); the last row in a card omits the border. */
#SettingsRow {{ background: transparent; border: none; border-bottom: 1px solid {HAIRLINE}; }}
#SettingsRow[last="true"] {{ border-bottom: none; }}
#SettingsRowLabel {{ color: #E6EAF4; font-size: 13.5px; font-weight: 600; background: transparent; }}
/* Pill toggle switch (Prefer HLS / Low latency) is a plain QWidget (see
   _ToggleSwitch in home_page.py) — it paints itself from theme tokens
   directly, no QSS needed here. */
#HomePage QCheckBox {{ color: {TEXT_HI}; font-size: 14px; spacing: 8px; }}
#HomePage QCheckBox::indicator {{
    width: 18px; height: 18px; border-radius: 5px;
    border: 1px solid {TEXT_DIM}; background: {CARD};
}}
#HomePage QCheckBox::indicator:checked {{ background: {ACCENT}; border: 1px solid {ACCENT}; }}
/* App-grid action rows (icon + label + trailing caret) — a _Clickable frame,
   not a QPushButton, so the caret can sit flush right regardless of label
   length; see _app_action_row in home_page.py. */
#SettingsBtn {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: 11px; }}
#SettingsBtn:hover {{ border-color: {ACCENT_LINE}; background: {RAISED}; }}
#SettingsBtnText {{ color: {TEXT_HI}; font-size: 13.5px; font-weight: 600; background: transparent; }}
/* Danger row (Remove current profile) — its own red-tinted panel, a sibling
   of the App card rather than nested inside it (matches the design). */
#DangerBtn {{
    background: rgba(255,77,109,18); border: 1px solid rgba(255,77,109,76);
    border-radius: 12px;
}}
#DangerBtn:hover {{ border-color: {LIVE}; }}
#DangerBtn:disabled {{ background: rgba(255,255,255,8); border-color: {BORDER}; }}
#DangerTitle {{ color: #FFB3BE; font-size: 13.5px; font-weight: 600; background: transparent; }}
#DangerHint {{ color: {TEXT_DIM}; font-size: 12px; font-weight: 500; background: transparent; }}
#DangerPill {{
    color: {LIVE_HI}; border: 1px solid rgba(255,77,109,102); border-radius: 10px;
    padding: 9px 16px; font-size: 12.5px; font-weight: 600; background: transparent;
}}
#DangerBtn:disabled #DangerTitle,
#DangerBtn:disabled #DangerHint,
#DangerBtn:disabled #DangerPill {{ color: {TEXT_FAINT}; }}

/* ====================================================================== */
/*  Spotlight billboard hero (paintEvent draws backdrop + scrim)          */
/* ====================================================================== */
#HeroBillboard {{
    background: {GRAD_HERO};
    border: 1px solid {ACCENT_LINE};
    border-radius: 20px;
}}
/* Hero's LIVE eyebrow pill: a translucent red TINT + tinted text, not a
   solid red fill — matches the design's `rgba(255,77,109,.18)` pill exactly
   (the pill container carries this; the dot inside is a theme.LiveDot and
   pulses, the text is a plain QLabel and doesn't). */
#LivePill {{
    background: {LIVE_FILL}; border: 1px solid rgba(255,77,109,115);
    border-radius: 7px; padding: 4px 10px;
}}
#LivePillText {{ color: {LIVE_HI}; font-size: 10px; font-weight: 700; background: transparent; }}
/* Smaller sibling used by the now-playing card + search rows (design's
   `padding:'2px 7px', borderRadius:'6px'` red-tint chip). Now-playing's dot
   pulses (theme.LiveDot); the search-row chip is fully static in the design. */
#LiveChipRed {{
    background: {LIVE_FILL}; border: 1px solid {LIVE_LINE};
    border-radius: 6px; padding: 2px 7px;
}}
#LiveChipRedText {{ color: {LIVE_HI}; font-size: 9px; font-weight: 700; background: transparent; }}
/* Same red-tint chip but a single static QLabel ("* LIVE" bullet+text, no
   separate dot widget) — search rows, which the design also never pulses. */
#LiveChipRedFlat {{
    color: {LIVE_HI}; background: {LIVE_FILL}; border: 1px solid {LIVE_LINE};
    border-radius: 6px; padding: 2px 7px; font-size: 9px; font-weight: 700;
}}
#HeroBigTitle {{ color: {TEXT_HI}; font-size: 32px; font-weight: 800; }}
#HeroNowNext {{ color: {TEXT}; font-size: 13px; }}
#HeroNowNextDim {{ color: {TEXT_DIM}; font-size: 12px; }}
QProgressBar#HeroProgress {{
    background: rgba(255,255,255,18); border: none;
    border-radius: 2px; max-height: 4px;
}}
QProgressBar#HeroProgress::chunk {{ background: {GRAD_ACCENT}; border-radius: 2px; }}
QPushButton#WatchBtn {{
    color: {APP_BG}; background: {TEXT_HI};
    border: none; border-radius: 11px;
    padding: 11px 24px; font-size: 14px; font-weight: 700;
}}
QPushButton#WatchBtn:hover {{ background: {WHITE}; }}
/* Movie/Series *detail*-page secondary buttons (Trailer / My List) — the
   featured-banner "Details" button is a distinct, slightly-smaller family
   (#FeaturedDetailsBtn below), not this one. */
QPushButton#HeroSecondary {{
    color: {TEXT_HI}; background: {BORDER_STRONG};
    border: 1px solid rgba(255,255,255,41); border-radius: 12px;
    padding: 13px 22px; font-size: 14px; font-weight: 600;
}}
QPushButton#HeroSecondary:hover {{
    border-color: {ACCENT_LINE}; background: {RAISED};
}}
QPushButton#FeaturedDetailsBtn {{
    color: {WHITE}; background: rgba(255,255,255,31);
    border: 1px solid rgba(255,255,255,51); border-radius: 11px;
    padding: 11px 20px; font-size: 13px; font-weight: 600;
}}
QPushButton#FeaturedDetailsBtn:hover {{ border-color: {ACCENT_LINE}; background: {RAISED}; }}

/* ====================================================================== */
/*  Spotlight cinematic hero (paintEvent draws the art; QSS = chrome)      */
/* ====================================================================== */
#SpotHero {{ background: {APP_BG}; border: none; }}
#SpotSearchPill, #SpotProfileChip {{
    background: rgba(13,15,24,128);
    border: 1px solid rgba(255,255,255,36); border-radius: 11px;
}}
#SpotSearchPill:hover, #SpotProfileChip:hover {{
    border-color: {ACCENT_LINE}; background: rgba(20,24,38,180);
}}
#SpotSearchText {{ color: #9aa0b0; font-size: 13px; font-weight: 500; background: transparent; }}
#SpotProfileName {{ color: {TEXT_HI}; font-size: 13px; font-weight: 600; background: transparent; }}
#SpotProfileCaret {{ background: transparent; }}
#SpotEyebrow {{ color: {ACCENT_HI}; font-size: 10px; font-weight: 700; }}
#SpotTitle {{ color: {TEXT_HI}; font-size: 42px; font-weight: 800; }}
#SpotProgram {{ color: #E6E9F2; font-size: 16px; font-weight: 600; }}
#SpotSub {{ color: #A7AEC0; font-size: 13px; font-weight: 500; }}
#SpotLogo {{
    background: rgba(255,255,255,12); border: 1px solid {BORDER}; border-radius: 12px;
}}
QPushButton#SpotWatch {{
    color: {APP_BG}; background: #ffffff; border: none; border-radius: 11px;
    padding: 13px 28px; font-size: 15px; font-weight: 700;
}}
QPushButton#SpotWatch:hover {{ background: #ffffff; }}
QPushButton#SpotGlassBtn {{
    color: {TEXT_HI}; background: rgba(255,255,255,31);
    border: 1px solid rgba(255,255,255,51); border-radius: 11px;
    padding: 13px 22px; font-size: 14px; font-weight: 600; min-width: 0;
}}
QPushButton#SpotGlassBtn:hover {{
    background: rgba(255,255,255,48); border-color: {ACCENT_LINE};
}}

/* Compact "Your playlists" cards (bottom of Spotlight home) */
#PlaylistCard {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: 14px; }}
#PlaylistCard:hover {{ border-color: {ACCENT_LINE}; }}
#PlaylistCard[active="true"] {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {ACCENT_FILL}, stop:1 {CARD});
    border: 1px solid {ACCENT_LINE};
}}
#PlaylistName {{ color: {TEXT_HI}; font-size: 14px; font-weight: 700; }}
#PlaylistMeta {{ color: {TEXT_FAINT}; }}
/* 40px icon block on a playlist card (ph-fill ph-stack) — gradient wash when
   that playlist is active, flat RAISED otherwise (design's p.active ternary). */
#PlaylistIcon {{ background: {RAISED}; border-radius: 11px; }}
#PlaylistIcon[active="true"] {{ background: {GRAD_ACCENT}; }}
#TileCol {{ background: transparent; }}
#TileCaption {{ color: {TEXT_DIM}; font-size: 12px; background: transparent; }}

/* ====================================================================== */
/*  Landscape backdrop tiles (carousels)                                  */
/* ====================================================================== */
#BackdropTile {{ border-radius: 14px; }}
#TileNameLand {{ color: {TEXT_HI}; font-size: 13px; font-weight: 700; background: transparent; }}
#TileTime {{ color: {TEXT_DIM}; font-size: 11px; background: transparent; }}
/* Over-artwork chip: neutral dark (not red-tinted) so it reads against any
   backdrop hue — matches the design's `rgba(10,12,20,.72)` land() chip
   exactly. Static (no pulse) in the design; carries its own dot, unlike
   #LivePill/#LiveChipRed the dot here is just part of the label text since
   nothing in this chip ever animates. */
#LiveChip {{
    color: #ffffff; background: rgba(10,12,20,184);
    border-radius: 6px; padding: 3px 7px; font-weight: 700;
}}
#HdChip {{
    color: #052016; background: {OK};
    border-radius: 6px; padding: 1px 7px; font-weight: 800;
}}
#UhdChip {{
    color: #201708; background: {GOLD};
    border-radius: 6px; padding: 1px 7px; font-weight: 800;
}}

/* ====================================================================== */
/*  Video overlays (zap banner, reconnect panel, toast)                   */
/* ====================================================================== */
QLabel#ZapBanner {{
    color: {TEXT_HI}; font-size: 20px; font-weight: 700;
    background: rgba(10,12,20,200); border: 1px solid {BORDER};
    border-radius: 10px; padding: 8px 16px;
}}
#ReconnectPanel {{
    background: rgba(10,12,20,205); border: 1px solid {ACCENT_LINE};
    border-radius: 14px;
}}
#ReconnectText {{ color: {TEXT_HI}; font-size: 18px; }}
QPushButton#ReconnectRetry {{
    color: #ffffff; background: {GRAD_ACCENT}; border: none;
    border-radius: 9px; padding: 9px 20px; font-size: 14px; font-weight: 700;
}}
QPushButton#ReconnectRetry:hover {{ background: {ACCENT_HI}; }}
QLabel#Toast {{
    color: {TEXT_HI}; background: rgba(29,34,48,230);
    border: 1px solid {ACCENT_LINE}; border-radius: 10px;
    padding: 9px 16px; font-size: 13px;
}}

/* ====================================================================== */
/*  Provider-unreachable banner (full-width strip under the title bar)    */
/* ====================================================================== */
QFrame#NetBanner {{
    background: rgba(255,77,109,26); border-bottom: 1px solid rgba(255,77,109,80);
}}
#NetBannerText {{ color: {LIVE_HI}; font-size: 13px; font-weight: 600; }}
QPushButton#NetBannerRetry {{
    color: {WHITE}; background: {GRAD_ACCENT}; border: none;
    border-radius: 8px; padding: 6px 18px; font-size: 13px; font-weight: 700;
}}
QPushButton#NetBannerRetry:hover {{ background: {ACCENT_HI}; }}
QPushButton#NetBannerClose {{
    color: {TEXT_DIM}; background: transparent; border: none;
    font-size: 14px; padding: 4px 8px;
}}
QPushButton#NetBannerClose:hover {{ color: {TEXT_HI}; }}
"""

# OSD "~Ns behind" live-delay readout (text + broadcast icon) — a local
# one-off tint, not part of the core accent/text ramp, matching the design's
# exact `color:'#7FD0FF'` on that one indicator.
DELAY_TINT = "#7FD0FF"

# OSD control-bar default label/icon colour (near-white, slightly cooler than
# TEXT_HI) — matches OSD_STYLE's QLabel/QPushButton `color: #E6EAF4` below and
# icons.py's private `_OSD` default, exposed here so widget files never need
# to hardcode the literal to paint an OSD glyph in the matching tone.
OSD_TEXT = "#E6EAF4"

# --------------------------------------------------------------------------- #
#  OSD control-bar stylesheet (scoped — set on the OsdBar in video_container.py)
#  Replaces the cyan `_OSD_STYLE` constant there:  self.setStyleSheet(OSD_STYLE)
# --------------------------------------------------------------------------- #
OSD_STYLE = f"""
QWidget#OsdBar {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(16,19,30,184), stop:1 rgba(10,12,20,230));
    border: 1px solid {BORDER_STRONG};
    border-radius: 16px;
}}
QLabel {{ color: #E6EAF4; background: transparent; }}
QLabel#DelayLabel {{ color: {DELAY_TINT}; }}
QLabel#OsdChannelLabel {{ font-weight: 600; }}
QPushButton {{
    color: #E6EAF4; background: rgba(255,255,255,20);
    border: 1px solid rgba(255,255,255,36); border-radius: 11px;
    padding: 7px 12px; min-width: 34px;
}}
QPushButton:hover {{ background: {ACCENT_HOVER}; border-color: {ACCENT_HI}; color: #ffffff; }}
QPushButton:checked {{
    background: {GRAD_ACCENT}; border-color: {ACCENT_HI}; color: #ffffff;
}}
QPushButton#OsdPrimary {{ background: {ACCENT_FILL}; border: 1px solid {ACCENT_LINE}; }}
QPushButton#OsdPrimary[playing="true"] {{
    background: {GRAD_ACCENT}; border-color: {ACCENT_HI};
}}
QPushButton#OsdPrimary:hover {{ background: {ACCENT_HOVER}; border-color: {ACCENT_HI}; }}
QPushButton#OsdLowLat {{
    border-radius: 10px; padding: 8px 13px;
    color: {TEXT}; font-size: 12px; font-weight: 600;
}}
QPushButton#OsdLowLat:checked {{ color: #ffffff; }}
/* Volume glyph: the design renders this as a bare 17px icon (no button box)
   left of the track, not a chromed secondary control like mute/pip/fullscreen
   are elsewhere in this bar — so it drops the generic QPushButton background/
   border/padding entirely. Still a real QPushButton (keeps the mute toggle
   click target), just flattened to match. */
QPushButton#OsdVolumeBtn {{ background: transparent; border: none; padding: 0; min-width: 0; }}
QPushButton#OsdVolumeBtn:hover {{ background: transparent; border: none; }}
/* The slider WIDGET itself must be transparent, and ::add-page (the groove
   portion right of the handle) must be styled explicitly — once ::groove is
   styled, an unstyled add-page renders as an opaque black bar after the
   handle (classic Qt QSS gotcha). */
QSlider {{ background: transparent; border: none; }}
QSlider::groove:horizontal {{ height: 4px; background: rgba(255,255,255,46); border-radius: 2px; }}
QSlider::handle:horizontal {{ width: 12px; margin: -4px 0; border-radius: 6px; background: #ffffff; }}
QSlider::sub-page:horizontal {{ background: #E6EAF4; border-radius: 2px; }}
QSlider::add-page:horizontal {{ background: transparent; border-radius: 2px; }}
/* VOD seek timeline: slightly taller than the volume track, violet fill —
   reads as "the" scrubber rather than another volume-style control. (The
   generic QSlider/::add-page transparency rules above cover it too.) */
QSlider#SeekSlider::groove:horizontal {{
    height: 5px; background: rgba(255,255,255,40); border-radius: 2px;
}}
QSlider#SeekSlider::handle:horizontal {{
    width: 13px; margin: -4px 0; border-radius: 6px; background: #ffffff;
}}
QSlider#SeekSlider::sub-page:horizontal {{ background: {GRAD_ACCENT}; border-radius: 2px; }}
QLabel#OsdTimeLabel {{ color: {TEXT}; }}
"""


def apply_theme(app: QApplication) -> None:
    """Apply the global font + unified violet stylesheet."""
    _load_fonts()
    app.setFont(QFont(UI_FONT, 10))
    app.setStyleSheet(STYLESHEET)
