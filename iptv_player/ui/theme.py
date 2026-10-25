"""Midnight-Violet — the app's single dark theme (see DESIGN.md).

Everything visual is defined here: colour tokens, fonts, the global QSS
(``STYLESHEET``) and the OSD bar's scoped QSS (``OSD_STYLE``). Both sheets are
*built* from the current tokens by _build_stylesheet() / _build_osd_style(), so
set_accent() can swap the accent family (Settings > Appearance) and every rule
follows. Widget files must reference tokens as ``theme.X`` at paint/build time
— never colour literals, and never a token value captured at import.

QSS can't do everything: soft drop-shadows use add_shadow() (a cached,
pre-blurred underlay widget — no QGraphicsEffect), the pulsing LIVE dot is
LiveDot, the inset selection rail is draw_active_rail(). Motion helpers
(smooth wheel scroll, eased bar scroll, page cross-fade) live in motion.py;
shared composite widgets (EmptyState, carousel paddles) in widgets.py.

Fonts: bundle Hanken Grotesk + JetBrains Mono .ttf files in
iptv_player/resources/fonts/ and they load automatically; otherwise it falls
back to Segoe UI / Consolas so the app still looks right unbundled.
"""

from __future__ import annotations

import math
import os
import tempfile
from collections import OrderedDict
from collections.abc import Callable

from PySide6.QtCore import QElapsedTimer, QEvent, QObject, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QGraphicsBlurEffect,
    QGraphicsDropShadowEffect,
    QGraphicsPixmapItem,
    QGraphicsScene,
    QLabel,
    QMenu,
    QProxyStyle,
    QPushButton,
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
TEXT_SOFT  = "#A7AEC0"   # between body and secondary (chip labels, field labels)
TEXT_DIM   = "#868DA0"   # secondary
TEXT_FAINT = "#737B90"   # tertiary (meta, placeholders) — >=4:1 on CARD, still legible
TEXT_DISABLED = "#565D70"  # disabled controls / purely decorative only — never content

# Signal colours
LIVE = "#FF4D6D"  # on-air / live dot
LIVE_HI = "#FF8298"  # readable text/icon tint on a LIVE-tinted chip/panel
LIVE_FILL = "rgba(255,77,109,46)"   # ~18% LIVE tint (LivePill / LiveChipRed family)
LIVE_LINE = "rgba(255,77,109,102)"  # ~40% LIVE border (LiveChipRed family)
OK   = "#36D399"  # HD / connected / active status
GOLD = "#E5B567"  # 4K badge

# Semantic (non-signal) colours. They may share a hue with a signal colour, but
# widgets must use THESE for these meanings so the signal tokens keep meaning
# only live / HD / 4K (DESIGN.md rule 3) and each can be retuned on its own.
DANGER = "#FF4D6D"       # errors, destructive actions, close-window hover
DANGER_HI = "#FF8298"    # readable error text on dark / on a DANGER tint
DANGER_SOFT = "#FFB3BE"  # destructive-row title text
DANGER_FILL = "rgba(255,77,109,26)"   # ~10% error tint (banners, danger rows)
DANGER_LINE = "rgba(255,77,109,80)"   # ~31% error border
RATING = "#E5B567"       # rating stars (warm, deliberately matches the art)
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
ACCENT_PRESS = "rgba(124,108,255,110)"  # button pressed fill
ACCENT_WASH = "rgba(124,108,255,20)"    # ~8% faint accent wash (in-progress rows)
# Glass secondary buttons over artwork (hero / banner / detail): translucent
# white that BRIGHTENS on hover — never an opaque slab (#SpotGlassBtn,
# #HeroSecondary, #FeaturedDetailsBtn).
GLASS       = "rgba(255,255,255,31)"    # ~12% idle glass fill
GLASS_HOVER = "rgba(255,255,255,48)"    # ~19% hovered glass fill

# Page layout keylines (px). Every sidebar page's content column starts at
# PAGE_GUTTER from the sidebar and PAGE_TOP below the title bar, so switching
# pages never makes the content's left edge jump (DESIGN.md "Spacing").
PAGE_GUTTER = 40
PAGE_TOP = 26
# Single-column pages (Settings, Search) cap their content at this width on
# the PAGE_GUTTER keyline, so lines stay readable on a wide window.
PAGE_MEASURE = 960

# Gradients
GRAD_HERO   = ("qlineargradient(x1:0, y1:0, x2:1, y2:1, "
               "stop:0 #1C1A40, stop:0.55 #15162A, stop:1 #121420)")
GRAD_ACCENT = ("qlineargradient(x1:0, y1:0, x2:1, y2:1, "
               "stop:0 #8B7BFF, stop:1 #6A57F5)")  # ~135deg diagonal (CSS linear-gradient(135deg, ...))
# Same direction, lighter (hover) / deeper (pressed) — a gradient CTA keeps its
# character through every state instead of flattening to a solid colour.
GRAD_ACCENT_HOVER = ("qlineargradient(x1:0, y1:0, x2:1, y2:1, "
                     "stop:0 #9A8CFF, stop:1 #7C6CFF)")
GRAD_ACCENT_PRESS = ("qlineargradient(x1:0, y1:0, x2:1, y2:1, "
                     "stop:0 #6A57F5, stop:1 #5B4BE0)")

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
    """A tabular mono font for times, stats, channel numbers, EPG, badges.

    ``size`` is in PIXELS — the same unit as every ``font-size`` in the QSS
    and the design spec (QFont(family, n) would be n *points*, ~1.33x larger)."""
    f = QFont(MONO_FONT)
    f.setPixelSize(max(1, int(round(size))))
    f.setWeight(weight)
    f.setStyleHint(QFont.StyleHint.Monospace)
    return f


def qcolor(token: str) -> QColor:
    """A colour token as a QColor — hex (``"#7C6CFF"``) or a QSS
    ``"rgba(r,g,b,a)"`` token with 0-255 alpha (``ACCENT_LINE``, ``BORDER``…,
    which ``QColor(str)`` can't parse). For painters that draw a token by
    hand; read the token at paint time (``theme.qcolor(theme.ACCENT_LINE)``)
    so set_accent() reaches it."""
    if token.startswith("rgba("):
        r, g, b, a = (int(float(x)) for x in token[5:-1].split(","))
        return QColor(r, g, b, a)
    return QColor(token)


def add_shadow(
    widget: QWidget, blur: int = 40, y: int = 14, alpha: int = 150,
    radius: float = 14, color: str | None = None,
) -> None:
    """Soft drop-shadow (QSS cannot do box-shadow). Call on cards / the hero /
    the floating OSD bar after you create them — before or after they have a
    parent (e.g. before ``layout.addWidget``) both work.

    ``radius`` should match the widget's QSS border-radius; ``color`` is the
    shadow tint (default black) and ``alpha`` its strength (0-255). Calling it
    again on the same widget just updates the parameters.

    Painted by a ``_ShadowUnderlay``: a mouse-transparent sibling stacked
    directly under ``widget`` in its parent, drawing a pre-blurred pixmap
    (generated once per size and cached). It follows ``widget``'s move/resize,
    show/hide, raise/lower and re-parenting. Unlike a
    QGraphicsDropShadowEffect it never re-renders or re-blurs ``widget``'s
    subtree when a child updates (clock, stats, spinner), so it is safe on
    overlays above the GL video. Note: it draws in the parent, so a parent
    that clips (or a page without room around the card) clips the shadow —
    exactly like the old effect did."""
    underlay = getattr(widget, "_theme_shadow", None)
    try:
        if underlay is not None and underlay._target is widget:
            underlay.configure(blur, y, alpha, radius, color)
            return
    except RuntimeError:  # stale wrapper (its C++ side was deleted)
        pass
    widget._theme_shadow = _ShadowUnderlay(widget, blur, y, alpha, radius, color)


# Pre-blurred shadow templates, keyed by (shape w, shape h, radius, blur,
# rgba, dpr) in logical px. Bounded LRU: a handful of card sizes in practice.
_SHADOW_TEMPLATES: OrderedDict = OrderedDict()
_SHADOW_TEMPLATE_MAX = 32
# QGraphicsBlurEffect radius that reproduces QGraphicsDropShadowEffect's
# falloff for the same nominal "blur" (measured: profiles match within a
# couple of alpha levels at blur 20/40/60, and fade out inside the margin).
_BLUR_TO_SHADOW = 0.4


def _shadow_template(w: int, h: int, radius: float, blur: int, rgba: int, dpr: float) -> QImage:
    """The blurred shadow of a ``w`` x ``h`` rounded rect, padded by ``blur``
    on every side, as a device-pixel QImage (no DPR set). Uses Qt's own blur
    (QGraphicsBlurEffect via a throw-away scene) so it matches the soft look
    of the QGraphicsDropShadowEffect it replaces."""
    key = (w, h, radius, blur, rgba, dpr)
    img = _SHADOW_TEMPLATES.get(key)
    if img is not None:
        _SHADOW_TEMPLATES.move_to_end(key)
        return img
    pw = max(1, round((w + 2 * blur) * dpr))
    ph = max(1, round((h + 2 * blur) * dpr))
    src = QImage(pw, ph, QImage.Format.Format_ARGB32_Premultiplied)
    src.fill(0)
    p = QPainter(src)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor.fromRgba(rgba))
    r = min(radius, w / 2, h / 2) * dpr
    p.drawRoundedRect(QRectF(blur * dpr, blur * dpr, w * dpr, h * dpr), r, r)
    p.end()
    if blur > 0:
        scene = QGraphicsScene()
        item = QGraphicsPixmapItem(QPixmap.fromImage(src))
        effect = QGraphicsBlurEffect()
        effect.setBlurRadius(blur * dpr * _BLUR_TO_SHADOW)
        item.setGraphicsEffect(effect)
        scene.addItem(item)
        img = QImage(pw, ph, QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(0)
        p = QPainter(img)
        scene.render(p, QRectF(0, 0, pw, ph), QRectF(0, 0, pw, ph))
        p.end()
    else:
        img = src
    _SHADOW_TEMPLATES[key] = img
    while len(_SHADOW_TEMPLATES) > _SHADOW_TEMPLATE_MAX:
        _SHADOW_TEMPLATES.popitem(last=False)
    return img


def _nine_slices(src: int, dst: int) -> list[tuple[int, int, int, int]]:
    """(src_pos, src_len, dst_pos, dst_len) runs that stretch the 1px middle
    line of a ``src``-long template to ``dst`` (dst >= src)."""
    if dst <= src:
        return [(0, src, 0, src)]
    mid = src // 2
    tail = src - mid - 1
    return [(0, mid, 0, mid), (mid, 1, mid, dst - mid - tail), (mid + 1, tail, dst - tail, tail)]


def _shadow_pixmap(w: int, h: int, radius: float, blur: int, rgba: int, dpr: float) -> QPixmap:
    """The full shadow for a ``w`` x ``h`` card (logical px, padded by
    ``blur``), composed from a size-capped template: past ``2*(radius+blur)``
    a rounded rect's shadow is a pure straight edge, so the template's middle
    row/column is stretched (nine-slice) — resizing a long OSD bar never
    re-blurs."""
    core = 2 * math.ceil(radius + blur) + 2
    tw, th = min(w, core), min(h, core)
    tpl = _shadow_template(tw, th, radius, blur, rgba, dpr)
    ow = max(1, round((w + 2 * blur) * dpr))
    oh = max(1, round((h + 2 * blur) * dpr))
    if (tpl.width(), tpl.height()) == (ow, oh):
        out = tpl
    else:
        out = QImage(ow, oh, QImage.Format.Format_ARGB32_Premultiplied)
        out.fill(0)
        p = QPainter(out)
        for sx, sw, dx, dw in _nine_slices(tpl.width(), ow):
            for sy, sh, dy, dh in _nine_slices(tpl.height(), oh):
                p.drawImage(QRect(dx, dy, dw, dh), tpl, QRect(sx, sy, sw, sh))
        p.end()
    pm = QPixmap.fromImage(out)
    pm.setDevicePixelRatio(dpr)
    return pm


class _ShadowUnderlay(QWidget):
    """The widget behind add_shadow(): a sibling of the target, stacked just
    under it, painting a cached pre-blurred pixmap. Mouse-transparent, never
    focusable, not part of any layout. Tracks the target through an event
    filter (Move/Resize/Show/Hide/ParentChange/ZOrderChange) and dies with
    it. While the target has no parent (or is a window) the underlay is
    parked, hidden, as the target's own child."""

    def __init__(self, target: QWidget, blur: int, y: int, alpha: int,
                 radius: float, color: str | None) -> None:
        super().__init__(target)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.hide()
        self._target = target
        self._pix: QPixmap | None = None
        self._pix_key: tuple | None = None
        self.configure(blur, y, alpha, radius, color)
        target.installEventFilter(self)
        target.destroyed.connect(self.deleteLater)
        self._attach()

    def configure(self, blur: int, y: int, alpha: int, radius: float, color: str | None) -> None:
        c = QColor(color) if color else QColor(0, 0, 0)
        c.setAlpha(max(0, min(255, int(alpha))))
        self._blur = max(0, int(round(blur)))
        self._y = int(round(y))
        self._radius = max(0.0, float(radius))
        self._rgba = c.rgba()
        self._pix_key = None
        self._sync_geometry()
        self.update()

    # -- tracking ------------------------------------------------------- #
    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        op = _SHADOW_EVENTS.get(event.type())
        if op is not None and obj is self._target:
            op(self)
        return False

    def _host(self) -> QWidget | None:
        t = self._target
        return None if t.isWindow() else t.parentWidget()

    def _attach(self) -> None:
        """(Re)parent next to the target and restack; park when parentless."""
        host = self._host()
        if host is None:
            if self.parentWidget() is not self._target:
                self.setParent(self._target)
            self.hide()
            return
        if self.parentWidget() is not host:
            self.setParent(host)  # setParent() hides; visibility synced below
        self.stackUnder(self._target)
        self._sync_geometry()
        self.setVisible(self._target.isVisible())

    def _restack(self) -> None:
        if self.parentWidget() is self._host() is not None:
            self.stackUnder(self._target)

    def _on_show(self) -> None:
        if self.parentWidget() is self._host() is not None:
            self._sync_geometry()
            self.stackUnder(self._target)
            self.show()

    def _on_hide(self) -> None:
        if self.parentWidget() is not self._target:
            self.hide()

    def _sync_geometry(self) -> None:
        if self.parentWidget() is self._target:
            return
        g = self._target.geometry()
        m = self._blur
        self.setGeometry(g.x() - m, g.y() - m + self._y, g.width() + 2 * m, g.height() + 2 * m)

    # -- painting ------------------------------------------------------- #
    def paintEvent(self, event) -> None:  # noqa: N802
        m = self._blur
        w, h = self.width() - 2 * m, self.height() - 2 * m
        if w <= 0 or h <= 0:
            return
        dpr = self.devicePixelRatioF() or 1.0
        key = (w, h, dpr)
        if key != self._pix_key or self._pix is None:
            self._pix = _shadow_pixmap(w, h, self._radius, m, self._rgba, dpr)
            self._pix_key = key
        p = QPainter(self)
        p.drawPixmap(0, 0, self._pix)
        p.end()


_SHADOW_EVENTS = {
    QEvent.Type.Move: _ShadowUnderlay._sync_geometry,
    QEvent.Type.Resize: _ShadowUnderlay._sync_geometry,
    QEvent.Type.Show: _ShadowUnderlay._on_show,
    QEvent.Type.Hide: _ShadowUnderlay._on_hide,
    QEvent.Type.ParentChange: _ShadowUnderlay._attach,
    QEvent.Type.ZOrderChange: _ShadowUnderlay._restack,
}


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
    ``@keyframes livepulse`` (1.6s, opacity 1 -> .35 -> 1, eased), used only
    on the LIVE indicators the design itself marks with that animation (the
    Spotlight hero's eyebrow pill and the player's now-playing card) — most
    other LIVE chips (carousel tiles, search rows) are static in the design
    too, so don't wire this in everywhere a dot appears.

    Cheap by construction: the dot paints its own alpha from a time phase
    and repaints only its own few pixels at ~20 fps (a slow pulse needs no
    more) — no QGraphicsOpacityEffect, which re-rendered the whole parent
    card (and, over the video, the window) on every animation tick. The
    timer runs only while the dot is visible (Qt sends hide events to
    children when an ancestor hides).

    ``schedule(fn)``, when given, defers each repaint: the dot hands it a
    callable that repaints, and ``schedule`` decides when to run it — over
    the GL video, just after the next video frame (video_container's
    ``_FrameSync.call_soon``), because a repaint landing inside a frame's
    repaint makes Qt repaint every overlay on the video."""

    _PERIOD_MS = 1600
    _TICK_MS = 50
    _LOW = 0.35  # opacity at the bottom of the pulse

    def __init__(
        self, color: str = LIVE, size: int = 6, parent: QWidget | None = None,
        *, schedule: Callable[[Callable[[], None]], None] | None = None,
    ) -> None:
        super().__init__(parent)
        self._color = QColor(color)
        self.setFixedSize(size, size)
        self._schedule = schedule
        self._alpha = self._color.alpha()
        self._clock = QElapsedTimer()
        self._clock.start()
        self._timer = QTimer(self)
        self._timer.setInterval(self._TICK_MS)
        self._timer.timeout.connect(self._tick)

    def _phase_alpha(self) -> int:
        """Current alpha: a cosine ease between 1 and _LOW over the period."""
        t = (self._clock.elapsed() % self._PERIOD_MS) / self._PERIOD_MS
        k = 0.5 + 0.5 * math.cos(2.0 * math.pi * t)  # 1 -> 0 -> 1
        return round(self._color.alpha() * (self._LOW + (1.0 - self._LOW) * k))

    def _tick(self) -> None:
        if self._phase_alpha() != self._alpha:
            if self._schedule is None:
                self._repaint()
            else:
                self._schedule(self._repaint)

    def _repaint(self) -> None:
        self._alpha = self._phase_alpha()  # the phase when it actually paints
        self.update()

    def showEvent(self, event) -> None:  # noqa: N802
        self._alpha = self._phase_alpha()
        self._timer.start()
        super().showEvent(event)

    def hideEvent(self, event) -> None:  # noqa: N802
        self._timer.stop()
        super().hideEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        c = QColor(self._color)
        c.setAlpha(self._alpha)
        p.setBrush(c)
        p.drawEllipse(self.rect())
        p.end()


class FocusGlow(QObject):
    """Border-hugging accent glow for text inputs on focus (design's
    ``box-shadow: 0 0 0 3px rgba(124,108,255,.14)`` on top of the existing 1px
    border-color swap, which QSS can't express). Install once and keep it
    alive: ``self._glow = theme.FocusGlow(my_line_edit)``."""

    def __init__(self, widget: QWidget, color: str | None = None, blur: int = 9, alpha: int = 90) -> None:
        super().__init__(widget)
        self._widget = widget
        self._color = color  # None -> the current ACCENT at focus time
        self._blur = blur
        self._alpha = alpha
        widget.installEventFilter(self)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is self._widget:
            if event.type() == QEvent.Type.FocusIn:
                add_glow(self._widget, self._color or ACCENT, blur=self._blur, alpha=self._alpha)
            elif event.type() == QEvent.Type.FocusOut:
                self._widget.setGraphicsEffect(None)
        return False


def draw_active_rail(painter: QPainter, rect, color: str | None = None, width: int = 3, inset: int = 8) -> None:
    """Paint the design's floating inset selection rail (a short rounded bar,
    not a full-bleed border) along the left edge of ``rect``. Call from a
    selected/checked item's paintEvent instead of a QSS ``border-left``."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(color or ACCENT))
    bar = QRectF(rect.left(), rect.top() + inset, width, rect.height() - 2 * inset)
    painter.drawRoundedRect(bar, width / 2, width / 2)
    painter.restore()


# --------------------------------------------------------------------------- #
#  Global stylesheet (objectNames match the existing UI — true drop-in)
# --------------------------------------------------------------------------- #
def _ui_asset_dir() -> str:
    return os.path.join(tempfile.gettempdir(), "IPTVPlayer-ui")


def _ui_asset(name: str) -> str:
    """Path (forward slashes, for QSS ``url()``) of a generated UI image —
    see ``_write_ui_assets``. Missing until a QApplication exists."""
    return os.path.join(_ui_asset_dir(), f"{name}-{ACCENT_KEY}.png").replace("\\", "/")


def _write_ui_assets() -> None:
    """Render the few images QSS can only take as files (menu check mark,
    submenu chevron) from the SVG icon set, tinted for the current accent."""
    from PySide6.QtGui import QGuiApplication

    if QGuiApplication.instance() is None:
        return
    from . import svg_icons  # local: svg_icons -> QtSvg, keep theme import-light

    try:
        os.makedirs(_ui_asset_dir(), exist_ok=True)
        for name, kind, color in (("check", "check_mark", ACCENT_HI), ("chevron", "chevron", TEXT_DIM)):
            path = _ui_asset(name)
            if not os.path.exists(path):
                pm = svg_icons.render(kind, color, 32, 1.0, stroke=2.6)
                if pm is not None:
                    pm.save(path, "PNG")
    except OSError:
        pass  # cosmetic only: menus fall back to Qt's default indicator


def _build_stylesheet() -> str:
    """The global QSS, rebuilt from the *current* tokens (so set_accent()
    can re-theme before widgets are built)."""
    return f"""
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
/* Channel pane title = the category as the provider names it (click: back) */
QPushButton#BrowserTitle {{
    color: {TEXT_HI}; background: transparent; border: 1px solid transparent; text-align: left;
    font-size: 20px; font-weight: 800; padding: 0 1px; min-width: 0; border-radius: 8px;
}}
QPushButton#BrowserTitle:hover {{ color: {ACCENT_HI}; }}
#BrowserMeta {{ color: {TEXT_FAINT}; background: transparent; padding-left: 2px; }}
QPushButton#LiveBackBtn {{
    background: {SURFACE}; color: {TEXT_HI}; border: 1px solid {BORDER}; border-radius: 12px;
    padding: 8px 14px 8px 10px; font-size: 13px; font-weight: 600; min-width: 0;
}}
QPushButton#LiveBackBtn:hover {{ background: {CARD}; border-color: {BORDER_STRONG}; }}
QPushButton#LiveBackBtn:pressed {{ background: {BORDER_STRONG}; }}
/* Live TV landing page: the category grid (live_browser.CategoryGrid) */
#LivePage, #LiveCategories {{ background: {APP_BG}; }}
#LiveCatTitle {{ color: {TEXT_HI}; background: transparent; font-size: 30px; font-weight: 800; }}
#LiveCatMeta {{ color: {TEXT_FAINT}; background: transparent; font-size: 13px; }}
#LiveCatSection {{
    color: {TEXT_FAINT}; background: transparent; font-size: 11px; font-weight: 700; letter-spacing: 1.4px;
}}
#LiveCatHint {{ color: {TEXT_FAINT}; background: transparent; font-size: 12px; }}
#LiveCatEmpty {{ color: {TEXT_DIM}; background: transparent; font-size: 14px; padding-top: 40px; }}
QLineEdit#LiveCatSearch {{
    background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 12px;
    padding: 10px 12px; color: {TEXT_HI}; font-size: 14px; selection-background-color: {ACCENT};
}}
QLineEdit#LiveCatSearch:focus {{ border-color: {ACCENT}; background: {CARD}; }}
QListWidget#CategoryTiles {{ background: transparent; border: none; outline: none; padding: 0; }}
QListWidget#CategoryTiles::item, QListWidget#CategoryTiles::item:hover,
QListWidget#CategoryTiles::item:selected {{
    background: transparent; border: none; margin: 0; padding: 0;
}}
/* Split view, right half: video on top, what's on under it (WatchInfo) */
#WatchColumn {{ background: {SURFACE}; }}
#WatchInfo {{ background: {SURFACE}; }}
#WatchName {{ color: {TEXT_HI}; background: transparent; font-size: 20px; font-weight: 700; }}
#WatchSub {{ color: {TEXT_FAINT}; background: transparent; font-size: 12px; }}
#WatchIdle {{ color: {TEXT_DIM}; background: transparent; font-size: 14px; padding: 24px; }}
#WatchCard {{ background: {CARD}; border: 1px solid {HAIRLINE}; border-radius: 16px; }}
#WatchLabelLive {{
    color: {LIVE}; background: transparent; font-size: 10px; font-weight: 700; letter-spacing: 1.3px;
}}
#WatchLabel {{
    color: {TEXT_FAINT}; background: transparent; font-size: 10px; font-weight: 700; letter-spacing: 1.3px;
}}
#WatchTimes {{ color: {TEXT_DIM}; background: transparent; font-family: "{MONO_FONT}"; font-size: 11px; }}
#WatchShow {{ color: {TEXT_HI}; background: transparent; font-size: 16px; font-weight: 600; }}
#WatchShow[muted="true"] {{ color: {TEXT_DIM}; font-weight: 500; }}
#WatchDesc {{ color: {TEXT_SOFT}; background: transparent; font-size: 13px; }}
#WatchNext {{ color: {TEXT_SOFT}; background: transparent; font-size: 13px; }}
#WatchSep {{ background: {HAIRLINE}; }}
QPushButton#WatchIconBtn {{
    background: {CARD}; border: 1px solid {BORDER_STRONG}; border-radius: 12px; padding: 0;
    min-width: 42px; max-width: 42px; min-height: 42px; max-height: 42px;
}}
QPushButton#WatchIconBtn:hover {{ background: {RAISED}; }}
QPushButton#WatchIconBtn:pressed {{ background: {BORDER_STRONG}; }}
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

/* Menus — a rounded glass card (frameless + translucent via
   _TabFocusStyle.polish, so the radius isn't drawn on a square window). */
QMenu {{
    background: transparent; color: {TEXT};
    border: 1px solid transparent;  /* the card itself is painted by _MenuCardPainter */
    border-radius: 14px; padding: 7px;
    font-size: 13px; font-weight: 500;
}}
QMenu::item {{
    padding: 9px 30px 9px 12px; border-radius: 9px;
    border: 1px solid transparent; margin: 1px 0;
}}
QMenu::item:selected {{ background: {ACCENT_FILL}; border-color: {ACCENT_LINE}; color: {TEXT_HI}; }}
QMenu::item:checked {{ color: {TEXT_HI}; font-weight: 600; background: {ACCENT_WASH}; }}
QMenu::item:checked:selected {{ background: {ACCENT_FILL}; }}
QMenu::item:disabled {{ color: {TEXT_DISABLED}; background: transparent; border-color: transparent; }}
QMenu::icon {{ padding-left: 10px; }}
QMenu::indicator {{ width: 16px; height: 16px; padding-left: 8px; }}
QMenu::indicator:checked {{ image: url({_ui_asset("check")}); }}
QMenu::indicator:unchecked {{ image: none; }}
QMenu::right-arrow {{ image: url({_ui_asset("chevron")}); width: 14px; height: 14px; padding-right: 8px; }}
QMenu::separator {{ height: 1px; background: {HAIRLINE}; margin: 6px 10px; }}
QMenu::scroller {{ height: 14px; background: transparent; }}
/* Header row (QWidgetAction) naming what the menu acts on. */
#MenuHeader {{ background: transparent; }}
#MenuHeaderTitle {{ color: {TEXT_HI}; font-size: 13px; font-weight: 700; background: transparent; }}
#MenuHeaderSub {{ color: {TEXT_DIM}; font-size: 11px; background: transparent; }}
#MenuHeaderNum {{
    color: {TEXT_HI}; background: {CARD}; border: 1px solid rgba(255,255,255,30);
    border-radius: 8px; padding: 4px 7px;
}}

/* Tooltips — a rounded card like the menus: _TabFocusStyle.polish makes the
   QTipLabel window frameless + translucent and _TipCardPainter paints the
   CARD fill + ACCENT_LINE hairline (radius 8) under the text; the QSS only
   keeps the box metrics + text colour. */
QToolTip {{
    background: transparent; color: {TEXT_HI};
    border: 1px solid transparent; border-radius: 8px; padding: 6px 9px;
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
    outline: none; /* no native dotted focus rect — rings come from QSS */
}}
QPushButton:hover {{ background-color: {ACCENT_HOVER}; border-color: {ACCENT_LINE}; color: {WHITE}; }}
QPushButton:pressed {{ background-color: {ACCENT_PRESS}; border-color: {ACCENT}; }}
QPushButton:default {{
    background: {GRAD_ACCENT}; border: 1px solid {ACCENT_HI};
    color: {WHITE}; font-weight: 700;
}}
QPushButton:default:hover {{ background: {GRAD_ACCENT_HOVER}; }}
QPushButton:default:pressed {{ background: {GRAD_ACCENT_PRESS}; border-color: {ACCENT}; }}
QPushButton:disabled {{
    color: {TEXT_DISABLED}; background-color: rgba(255,255,255,8);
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
    background-color: {WHITE_HOVER}; border: none;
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
/* QSS min-width beats setFixedSize(), so a bare `min-width: 0` let the layout
   squeeze these to their 16px sizeHint — pin the width here instead
   (min/max-width are content-box: border + padding come on top). */
QPushButton#WinMin, QPushButton#WinMax, QPushButton#WinClose {{
    background: transparent; border: none; border-radius: 0; padding: 0;
    min-width: 46px; max-width: 46px;
}}
QPushButton#WinMin:hover, QPushButton#WinMax:hover {{ background: {WHITE_HOVER}; }}
QPushButton#WinClose:hover {{ background: {_rgba(DANGER, 230)}; }}
QPushButton#WinMin:pressed, QPushButton#WinMax:pressed {{ background: {BORDER_STRONG}; }}
QPushButton#WinClose:pressed {{ background: {_rgba(DANGER, 170)}; }}

/* Now-playing overlay card (top-left of the video). Border uses a literal
   ~10%-white (not the generic {{BORDER}} ~8% token) to match the design's
   `rgba(255,255,255,.1)` on this card exactly — same literal the OSD bar
   below and the design's shared logo() helper both use, so the whole
   floating-over-video cluster reads as one consistent hairline weight. */
#NowPlayingCard {{
    background: {_rgba(SURFACE_DEEP, 168)};
    border: 1px solid {BORDER_STRONG}; border-radius: 14px;
}}
#NowPlayingLogo {{
    background: {SURFACE}; border: 1px solid {BORDER_STRONG}; border-radius: 10px;
}}
#NowPlayingLogo[vod="true"] {{ border-radius: 8px; }}  /* 30x44 poster slot */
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
    background: {_rgba(SURFACE_DEEP, 153)}; border: 1px solid {BORDER_STRONG};
    border-radius: 11px; padding: 0; min-width: 38px; max-width: 38px; /* 40px box */
}}
QPushButton#VideoGearBtn:hover {{ background: {ACCENT_HOVER}; border-color: {ACCENT_LINE}; }}

/* TV Guide / EPG grid (panes are custom-painted from tokens) */
#EpgScroll {{ background: {APP_BG}; border: none; }}
#EpgRuler, #EpgChannelCol, #EpgGrid {{ background: {APP_BG}; }}
#EpgCorner {{
    background: transparent; color: {TEXT_DIM};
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
    background: {CARD}; border: 1px solid {BORDER}; border-radius: 9px; padding: 0;
    min-width: 32px; max-width: 32px; /* 34px box */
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
    color: {TEXT_SOFT}; background: {CARD}; border: 1px solid {BORDER};
    border-radius: 9px; padding: 7px 15px; font-size: 12.5px; font-weight: 600; min-width: 0;
}}
QPushButton#GenreChip:hover {{ color: {TEXT_HI}; background: {RAISED}; border-color: {BORDER_STRONG}; }}
/* Selected chip/tab look (shared with #SeasonTab): solid ACCENT_HI pill. */
QPushButton#GenreChip:checked {{ color: {APP_BG}; background: {ACCENT_HI}; border-color: {ACCENT_HI}; }}
QPushButton#GenreChip:checked:hover {{ background: {_mix(WHITE, ACCENT_HI, 0.16)}; border-color: {_mix(WHITE, ACCENT_HI, 0.16)}; }}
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
#DetailBackdrop {{ background: transparent; border: none; }}
#DetailPoster {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 14px; }}
#DetailTitle {{ color: {TEXT_HI}; font-size: 44px; font-weight: 800; letter-spacing: -1.2px; }}
#DetailSectionTitle {{ color: {TEXT_HI}; font-size: 18px; font-weight: 700; }}
#LibraryTitle {{ color: {TEXT_HI}; font-size: 20px; font-weight: 800; }}
/* Meta-row segments (hero banner + movie/series detail): the design mixes
   plain-text and mono-numeric spans with different colours inline in one
   flex row, so each segment is its own QLabel rather than one baked-together
   string — #MetaMono's colour varies per context via a `tone` property
   (unset/"dim"/"bright") since the same mono rating/year shape is coloured
   differently on the hero banner vs. the movie/series detail pages. */
#DetailMeta {{ color: {TEXT}; font-size: 13px; font-weight: 500; }}
#MetaStar {{ color: {RATING}; }}
#MetaDot {{ color: {TEXT_FAINT}; font-size: 13px; font-weight: 500; }}
#MetaMono {{ color: {TEXT}; }}
#MetaMono[tone="dim"] {{ color: {TEXT_DIM}; }}
#MetaMono[tone="bright"] {{ color: {WHITE}; }}
#DetailQualityChip {{
    color: {GOLD}; background: transparent; border: 1px solid {_rgba(GOLD, 102)};
    border-radius: 5px; padding: 2px 6px; font-size: 10px; font-weight: 700;
}}
#DetailGenreChip {{
    color: {TEXT}; background: {BORDER}; border: 1px solid rgba(255,255,255,31);
    border-radius: 8px; padding: 4px 11px; font-size: 11px; font-weight: 600;
}}
#DetailSynopsis {{ color: {TEXT_SOFT}; font-size: 14px; }}
#CastName {{ color: {TEXT_HI}; font-size: 13px; font-weight: 600; }}
#EpisodeRow {{ background: transparent; border: 1px solid rgba(255,255,255,15); border-radius: 12px; }}
#EpisodeRow:hover {{ border-color: {ACCENT_LINE}; background: {RAISED}; }}
#EpisodeRow[inProgress="true"] {{
    background: {ACCENT_WASH}; border-color: {_rgba(ACCENT, 77)};
}}
#EpisodeTitle {{ color: {TEXT_HI}; font-size: 14px; font-weight: 700; }}
#EpisodeWatched {{ color: {TEXT_DIM}; font-size: 10px; font-weight: 600; }}
#EpisodeResume {{ color: {ACCENT_HI}; font-size: 10px; font-weight: 600; }}
#EpisodePlot {{ color: {TEXT_SOFT}; font-size: 12.5px; }}
/* Flat per-episode download icon button (right side of an #EpisodeRow). */
QPushButton#EpisodeDownloadBtn {{
    background: transparent; border: 1px solid transparent; border-radius: 8px; padding: 0;
    /* 32 content + 1px border = the 34x34 box set in code (QSS min/max beat
       setFixedSize, and a bare min-width:0 let the layout squeeze it). */
    min-width: 32px; max-width: 32px; min-height: 32px; max-height: 32px;
}}
QPushButton#EpisodeDownloadBtn:hover {{ background: {WHITE_HOVER}; }}
QPushButton#SeasonTab {{
    color: {TEXT_DIM}; background: transparent; border: 1px solid transparent;
    border-radius: 9px; padding: 8px 16px; font-size: 13px; font-weight: 600; min-width: 0;
}}
QPushButton#SeasonTab:hover {{ color: {TEXT_HI}; background: {WHITE_HOVER}; border-color: transparent; }}
QPushButton#SeasonTab:checked {{
    color: {APP_BG}; background: {ACCENT_HI}; border-color: {ACCENT_HI};
}}
QPushButton#SeasonTab:checked:hover {{ background: {_mix(WHITE, ACCENT_HI, 0.16)}; border-color: {_mix(WHITE, ACCENT_HI, 0.16)}; }}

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
/* checked: the fill + rail are home_page._NavPill, one widget behind the
   buttons that glides between entries — the button itself stays clear */
QPushButton#NavButton:checked {{
    background: transparent; color: {TEXT_HI}; font-weight: 700;
    border-left: 3px solid transparent;
}}
QPushButton#NavButton:checked:hover {{ background: {WHITE_HOVER}; }}
QPushButton#NavButton:disabled {{ color: {TEXT_DISABLED}; }}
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
    color: {TEXT_DIM}; background: transparent; border: 1px solid transparent;
    border-radius: 10px; font-size: 16px; min-width: 0; padding: 0;
}}
QPushButton#SidebarCollapse:hover {{ color: {TEXT_HI}; background: {WHITE_HOVER}; }}
/* Version label pinned at the very bottom of the sidebar (design: mono
   500/11px, TEXT_FAINT). */
#SidebarVersion {{ color: {TEXT_FAINT}; background: transparent; }}

/* ====================================================================== */
/*  Dashboard content                                                     */
/* ====================================================================== */
#DashScroll {{ background: {APP_BG}; border: none; }}
#DashContent {{ background: {APP_BG}; }}
#DashScroll > QWidget {{ background: {APP_BG}; }}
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
    color: {WHITE}; background: {GRAD_ACCENT};
    /* transparent 1px ring reserved for the white keyboard-focus border
       (padding is 1px less, so the box is the same size as border:none) */
    border: 1px solid transparent; border-radius: 12px;
    padding: 13px 29px; font-size: 15px; font-weight: 700;
}}
QPushButton#HeroResume:hover {{ background: {GRAD_ACCENT_HOVER}; }}
QPushButton#HeroResume:pressed {{ background: {GRAD_ACCENT_PRESS}; }}
QPushButton#HeroResume[variant="detail"] {{ padding: 12px 29px; }}
QPushButton#HeroResume[variant="series"] {{ padding: 11px 25px; }}

/* Add-playlist card */
#AddCardNew {{ background: transparent; border: 2px dashed {ACCENT_LINE}; border-radius: 14px; }}
#AddCardNew:hover {{ border: 2px dashed {ACCENT}; }}
#CardBadge {{
    color: {ON_OK}; background: {OK};
    border-radius: 5px; padding: 1px 6px; font-size: 8px; font-weight: 700;
}}

/* Horizontal scrollers */
#RowScroll {{ background: transparent; border: none; }}
#RowScroll > QWidget {{ background: transparent; }}
#RowInner {{ background: transparent; }}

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
#SearchGroup {{
    color: {TEXT_DIM}; font-size: 10px; font-weight: 700;
    padding: 14px 0px 6px 2px;
}}
#SearchRow {{ background: transparent; border: 1px solid transparent; border-radius: 12px; }}
#SearchRow:hover {{ background: {CARD}; }}
#SearchRow[first="true"] {{ background: {_rgba(ACCENT, 31)}; border: 1px solid {_rgba(ACCENT, 89)}; }}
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
        stop:0 {ACCENT_FILL}, stop:0.62 {SURFACE}, stop:1 {SURFACE});
    border: 1px solid {_rgba(ACCENT, 76)}; border-radius: 16px;
}}
#AccountName {{ color: {TEXT_HI}; font-size: 17px; font-weight: 700; }}
/* "Expires ..." / "Connections ..." meta pair: label in body font, value in
   mono — split into two QLabels per pair (see _meta_pair in home_page.py)
   since QSS/rich-text can't mix font-family + weight as cleanly as a helper. */
#AccountMetaLabel {{ color: {TEXT_DIM}; font-size: 12px; font-weight: 500; background: transparent; }}
#AccountMetaValue {{ color: {TEXT}; font-size: 12px; background: transparent; }}
/* Account-card "ACTIVE" badge: translucent green pill + a static dot — a
   different family from the solid #CardBadge used on playlist cards. */
#AccountBadge {{
    background: {_rgba(OK, 41)}; border: 1px solid {_rgba(OK, 102)};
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
    background: {_rgba(OK, 30)};
    border: 1px solid {_rgba(OK, 76)}; border-radius: 7px;
}}
#DecoderPill[hw="false"] {{
    background: {WHITE_HOVER}; border-color: {BORDER};
}}
#DecoderPillText {{ color: {OK}; background: transparent; }}
#DecoderPill[hw="false"] #DecoderPillText {{ color: {TEXT_DIM}; }}
QPushButton#AccentSwatch {{
    /* 26px content + 2px ring each side = the 30x30 circle set in code */
    min-width: 26px; max-width: 26px; min-height: 26px; max-height: 26px;
    padding: 0; border-radius: 15px; border: 2px solid transparent;
}}
QPushButton#AccentSwatch:checked {{ border: 2px solid {WHITE}; }}
/* Per-tone swatch fills come from ACCENT_PRESETS — see _qss_core(). */

/* Login / add-playlist card */
#LoginCard {{ background: {PANEL}; border: 1px solid rgba(255,255,255,23); border-radius: 20px; }}
#LoginTitle {{ color: {TEXT_HI}; font-size: 22px; font-weight: 800; letter-spacing: -0.3px; }}
#LoginSub {{ color: {TEXT_DIM}; font-size: 13px; font-weight: 500; }}
#LoginStatus {{ color: {DANGER_HI}; font-size: 12px; }}
#LoginFooter {{ color: {TEXT_DIM}; font-size: 12px; }}
#LoginFieldLabel {{ color: {TEXT_SOFT}; font-size: 11.5px; font-weight: 600; }}
#LoginFieldOptional {{ color: {TEXT_FAINT}; font-size: 10px; font-weight: 500; }}
QLineEdit#LoginField {{
    background-color: {SURFACE}; border: 1px solid {BORDER_STRONG};
    border-radius: 11px; padding: 12px 14px;
    color: {OSD_TEXT}; font-size: 13.5px; font-weight: 500;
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
#SettingsRowLabel {{ color: {OSD_TEXT}; font-size: 13.5px; font-weight: 600; background: transparent; }}
/* Pill toggle switch (Prefer HLS / Low latency) is a plain QWidget (see
   _ToggleSwitch in home_page.py) — it paints itself from theme tokens
   directly, no QSS needed here. */
/* App-grid action rows (icon + label + trailing caret) — a _Clickable frame,
   not a QPushButton, so the caret can sit flush right regardless of label
   length; see _app_action_row in home_page.py. */
#SettingsBtn {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: 11px; }}
#SettingsBtn:hover {{ border-color: {ACCENT_LINE}; background: {RAISED}; }}
#SettingsBtnText {{ color: {TEXT_HI}; font-size: 13.5px; font-weight: 600; background: transparent; }}
/* Danger row (Remove current profile) — its own red-tinted panel, a sibling
   of the App card rather than nested inside it (matches the design). */
#DangerBtn {{
    background: {_rgba(DANGER, 18)}; border: 1px solid {_rgba(DANGER, 76)};
    border-radius: 12px;
}}
#DangerBtn:hover {{ border-color: {DANGER}; }}
#DangerBtn:disabled {{ background: rgba(255,255,255,8); border-color: {BORDER}; }}
#DangerTitle {{ color: {DANGER_SOFT}; font-size: 13.5px; font-weight: 600; background: transparent; }}
#DangerHint {{ color: {TEXT_DIM}; font-size: 12px; font-weight: 500; background: transparent; }}
#DangerPill {{
    color: {DANGER_HI}; border: 1px solid {_rgba(DANGER, 102)}; border-radius: 10px;
    padding: 9px 16px; font-size: 12.5px; font-weight: 600; background: transparent;
}}
/* Disabled-row colours: see _qss_home() [off] rules. (A descendant rule
   keyed on the ANCESTOR's pseudo-state, e.g. '#DangerBtn:disabled
   #DangerTitle', is matched by Qt regardless of that state.) */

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
    background: {LIVE_FILL}; border: 1px solid {_rgba(LIVE, 115)};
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
QProgressBar#HeroProgress {{
    background: rgba(255,255,255,18); border: none;
    border-radius: 2px; max-height: 4px;
}}
QProgressBar#HeroProgress::chunk {{ background: {GRAD_ACCENT}; border-radius: 2px; }}
QPushButton#WatchBtn {{
    color: {WHITE}; background: {GRAD_ACCENT};
    border: 1px solid rgba(255,255,255,46); border-radius: 12px;
    padding: 11px 26px; font-size: 14px; font-weight: 700;
}}
QPushButton#WatchBtn:hover {{ background: {GRAD_ACCENT_HOVER}; }}
QPushButton#WatchBtn:pressed {{ background: {GRAD_ACCENT_PRESS}; }}
/* Movie/Series *detail*-page secondary buttons (Trailer / My List) — the
   featured-banner "Details" button is a distinct, slightly-smaller family
   (#FeaturedDetailsBtn below), not this one. */
QPushButton#HeroSecondary {{
    color: {TEXT_HI}; background: {GLASS};
    border: 1px solid rgba(255,255,255,41); border-radius: 12px;
    padding: 13px 22px; font-size: 14px; font-weight: 600;
}}
QPushButton#FeaturedDetailsBtn {{
    color: {WHITE}; background: {GLASS};
    border: 1px solid rgba(255,255,255,51); border-radius: 11px;
    padding: 11px 20px; font-size: 13px; font-weight: 600;
}}
/* Glass over artwork lifts (brighter glass) on hover — never an opaque slab. */
QPushButton#HeroSecondary:hover, QPushButton#FeaturedDetailsBtn:hover {{
    background: {GLASS_HOVER}; border-color: {ACCENT_LINE};
}}

/* ====================================================================== */
/*  Spotlight cinematic hero (paintEvent draws the art; QSS = chrome)      */
/* ====================================================================== */
#SpotHero {{ background: {APP_BG}; border: none; }}
#SpotSearchPill, #SpotProfileChip {{
    background: {_rgba(SURFACE_DEEP, 128)};
    border: 1px solid rgba(255,255,255,36); border-radius: 11px;
}}
#SpotSearchPill:hover, #SpotProfileChip:hover {{
    border-color: {ACCENT_LINE}; background: {_rgba(CARD, 180)};
}}
#SpotSearchText {{ color: {WIN_BTN_HI}; font-size: 13px; font-weight: 500; background: transparent; }}
#SpotProfileName {{ color: {TEXT_HI}; font-size: 13px; font-weight: 600; background: transparent; }}
#SpotProfileCaret {{ background: transparent; }}
#SpotEyebrow {{ color: {ACCENT_HI}; font-size: 10px; font-weight: 700; }}
#SpotTitle {{ color: {TEXT_HI}; font-size: 42px; font-weight: 800; }}
#SpotProgram {{ color: {OSD_TEXT}; font-size: 16px; font-weight: 600; }}
#SpotSub {{ color: {TEXT_SOFT}; font-size: 13px; font-weight: 500; }}
#SpotLogo {{
    background: rgba(255,255,255,12); border: 1px solid {BORDER}; border-radius: 12px;
}}
QPushButton#SpotWatch {{
    color: {WHITE}; background: {GRAD_ACCENT};
    border: 1px solid rgba(255,255,255,46); border-radius: 12px;
    padding: 13px 30px; font-size: 15px; font-weight: 700;
}}
QPushButton#SpotWatch:hover {{ background: {GRAD_ACCENT_HOVER}; }}
QPushButton#SpotWatch:pressed {{ background: {GRAD_ACCENT_PRESS}; }}
QPushButton#SpotGlassBtn {{
    color: {TEXT_HI}; background: {GLASS};
    border: 1px solid rgba(255,255,255,51); border-radius: 11px;
    padding: 13px 22px; font-size: 14px; font-weight: 600; min-width: 0;
}}
QPushButton#SpotGlassBtn:hover {{
    background: {GLASS_HOVER}; border-color: {ACCENT_LINE};
}}

/* Compact "Your playlists" cards (bottom of Spotlight home) */
#PlaylistCard {{ background: {CARD}; border: 1px solid {BORDER}; border-radius: 14px; }}
#PlaylistCard:hover {{ border-color: {ACCENT_LINE}; }}
#PlaylistCard[active="true"] {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {ACCENT_FILL}, stop:1 {CARD});
    border: 1px solid {ACCENT_LINE};
}}
#PlaylistName {{ color: {TEXT_HI}; font-size: 14px; font-weight: 700; }}
#PlaylistMeta {{ color: {TEXT_DIM}; }}
/* 40px icon block on a playlist card (ph-fill ph-stack) — gradient wash when
   that playlist is active, flat RAISED otherwise (design's p.active ternary). */
#PlaylistIcon {{ background: {RAISED}; border-radius: 11px; }}
#PlaylistIcon[active="true"] {{ background: {GRAD_ACCENT}; }}
#TileCol {{ background: transparent; }}

/* ====================================================================== */
/*  Landscape backdrop tiles (carousels)                                  */
/* ====================================================================== */
#BackdropTile {{ border-radius: 14px; }}
#TileNameLand {{ color: {TEXT_HI}; font-size: 13px; font-weight: 700; background: transparent; }}
/* Over-artwork chip: neutral dark (not red-tinted) so it reads against any
   backdrop hue — matches the design's `rgba(10,12,20,.72)` land() chip
   exactly. Static (no pulse) in the design; carries its own dot, unlike
   #LivePill/#LiveChipRed the dot here is just part of the label text since
   nothing in this chip ever animates. */
#LiveChip {{
    color: {WHITE}; background: {_rgba(APP_BG, 184)};
    border-radius: 6px; padding: 3px 7px; font-weight: 700;
}}
#HdChip {{
    color: {ON_OK}; background: {OK};
    border-radius: 6px; padding: 1px 7px; font-weight: 800;
}}
#UhdChip {{
    color: {ON_GOLD}; background: {GOLD};
    border-radius: 6px; padding: 1px 7px; font-weight: 800;
}}

/* ====================================================================== */
/*  Video overlays (zap banner, reconnect panel, toast)                   */
/* ====================================================================== */
QLabel#ZapBanner {{
    color: {TEXT_HI}; font-size: 20px; font-weight: 700;
    background: {_rgba(APP_BG, 200)}; border: 1px solid {BORDER};
    border-radius: 10px; padding: 8px 16px;
}}
#ReconnectPanel {{
    background: {_rgba(APP_BG, 205)}; border: 1px solid {ACCENT_LINE};
    border-radius: 14px;
}}
#ReconnectText {{ color: {TEXT_HI}; font-size: 18px; }}
QPushButton#ReconnectRetry {{
    color: {WHITE}; background: {GRAD_ACCENT}; border: 1px solid transparent;
    border-radius: 9px; padding: 8px 19px; font-size: 14px; font-weight: 700;
}}
QPushButton#ReconnectRetry:hover {{ background: {GRAD_ACCENT_HOVER}; }}
QPushButton#ReconnectRetry:pressed {{ background: {GRAD_ACCENT_PRESS}; }}
QLabel#Toast {{
    color: {TEXT_HI}; background: {_rgba(RAISED, 230)};
    border: 1px solid {ACCENT_LINE}; border-radius: 10px;
    padding: 9px 16px; font-size: 13px;
}}

/* ====================================================================== */
/*  Provider-unreachable banner (full-width strip under the title bar)    */
/* ====================================================================== */
QFrame#NetBanner {{
    background: {DANGER_FILL}; border-bottom: 1px solid {DANGER_LINE};
}}
#NetBannerText {{ color: {DANGER_HI}; font-size: 13px; font-weight: 600; }}
QPushButton#NetBannerRetry {{
    color: {WHITE}; background: {GRAD_ACCENT}; border: 1px solid transparent;
    border-radius: 8px; padding: 5px 17px; font-size: 13px; font-weight: 700;
}}
QPushButton#NetBannerRetry:hover {{ background: {GRAD_ACCENT_HOVER}; }}
QPushButton#NetBannerRetry:pressed {{ background: {GRAD_ACCENT_PRESS}; }}
QPushButton#NetBannerClose {{
    color: {TEXT_DIM}; background: transparent; border: 1px solid transparent; border-radius: 8px;
    font-size: 14px; padding: 3px 7px; min-width: 0;
}}
QPushButton#NetBannerClose:hover {{ color: {TEXT_HI}; background: {WHITE_HOVER}; }}
QPushButton#NetBannerClose:pressed {{ background: {BORDER_STRONG}; }}
""" + _qss_extensions()


STYLESHEET = ""  # assigned below, once every helper it calls is defined

# OSD "~Ns behind" live-delay readout (text + broadcast icon) — a local
# one-off tint, not part of the core accent/text ramp, matching the design's
# exact `color:'#7FD0FF'` on that one indicator.
DELAY_TINT = "#7FD0FF"

# OSD control-bar default label/icon colour (near-white, slightly cooler than
# TEXT_HI) — OSD_STYLE's label/button colour and icons.osd_icon's default,
# exposed here so widget files never need to hardcode the literal to paint an
# OSD glyph in the matching tone.
OSD_TEXT = "#E6EAF4"

# --------------------------------------------------------------------------- #
#  OSD control-bar stylesheet (scoped — set on the OsdBar in video_container.py)
#  Replaces the cyan `_OSD_STYLE` constant there:  self.setStyleSheet(OSD_STYLE)
# --------------------------------------------------------------------------- #
def _build_osd_style() -> str:
    """Scoped OSD QSS, rebuilt from the current tokens."""
    return f"""
QWidget#OsdBar {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 {_rgba(SURFACE, 184)}, stop:1 {_rgba(APP_BG, 230)});
    border: 1px solid {BORDER_STRONG};
    border-radius: 20px;
}}
QLabel {{ color: {OSD_TEXT}; background: transparent; }}
QLabel#DelayLabel {{ color: {DELAY_TINT}; }}
QLabel#OsdChannelLabel {{ font-weight: 600; }}
QPushButton {{
    color: {OSD_TEXT}; background: transparent;
    border: 1px solid transparent; border-radius: 12px;
    /* Icon buttons are exactly 38px (ctlBtn). QSS min/max sizes beat
       setFixedSize() and are content-box (padding + 1px border outside), so
       pin both ends here: the app sheet's min-width alone made these ~60px
       wide, and min-width:0 alone let the row squeeze them. The one text
       button, #OsdLowLat, releases the pin below. */
    padding: 0;
    min-width: 36px; max-width: 36px; min-height: 36px; max-height: 36px;
}}
QPushButton:hover {{ background: rgba(255,255,255,26); border-color: rgba(255,255,255,30); color: {WHITE}; }}
QPushButton:pressed {{ background: {ACCENT_PRESS}; border-color: {ACCENT_HI}; }}
QPushButton:checked {{
    background: {GRAD_ACCENT}; border-color: {ACCENT_HI}; color: {WHITE};
}}
QPushButton:checked:hover {{ background: {GRAD_ACCENT_HOVER}; }}
QPushButton:checked:pressed {{ background: {GRAD_ACCENT_PRESS}; }}
/* Play/pause: the design's solid white disc with a dark glyph. */
QPushButton#OsdPrimary, QPushButton#OsdPrimary[playing="true"] {{
    background: {TEXT_HI}; border: 1px solid {WHITE}; border-radius: 22px;
    min-width: 42px; max-width: 42px; min-height: 42px; max-height: 42px;
}}
QPushButton#OsdPrimary:hover, QPushButton#OsdPrimary[playing="true"]:hover {{ background: {WHITE}; border-color: {ACCENT_HI}; }}
QPushButton#OsdPrimary:pressed, QPushButton#OsdPrimary[playing="true"]:pressed {{ background: {TEXT}; }}
QPushButton#OsdLowLat {{
    border: 1px solid rgba(255,255,255,36); border-radius: 16px; padding: 7px 15px;
    min-width: 0; max-width: 1000px; min-height: 0; max-height: 1000px;
    color: {TEXT}; font-size: 12px; font-weight: 600;
}}
QPushButton#OsdLowLat:checked {{ color: {WHITE}; }}
QPushButton:disabled {{ color: {TEXT_FAINT}; background: rgba(255,255,255,10); border-color: rgba(255,255,255,20); }}
QLabel#OsdResLabel {{ color: {TEXT_DIM}; }}
/* Volume glyph: the design renders this as a bare 17px icon (no button box)
   left of the track, not a chromed secondary control like mute/pip/fullscreen
   are elsewhere in this bar — so it drops the generic QPushButton background/
   border/padding entirely. Still a real QPushButton (keeps the mute toggle
   click target), just flattened to match. */
QPushButton#OsdVolumeBtn {{
    background: transparent; border: none; padding: 0; border-radius: 13px;
    min-width: 26px; max-width: 26px; min-height: 26px; max-height: 26px;
}}
/* ...but it is still the mute toggle, so it answers the pointer with a soft
   disc (repaints only on hover/press, never per video frame). */
QPushButton#OsdVolumeBtn:hover {{ background: rgba(255,255,255,26); border: none; }}
QPushButton#OsdVolumeBtn:pressed {{ background: {ACCENT_PRESS}; border: none; }}
/* The slider WIDGET itself must be transparent, and ::add-page (the groove
   portion right of the handle) must be styled explicitly — once ::groove is
   styled, an unstyled add-page renders as an opaque black bar after the
   handle (classic Qt QSS gotcha). */
QSlider {{ background: transparent; border: none; }}
QSlider::groove:horizontal {{ height: 4px; background: rgba(255,255,255,46); border-radius: 2px; }}
QSlider::handle:horizontal {{ width: 12px; margin: -4px 0; border-radius: 6px; background: {WHITE}; }}
/* Hover / drag: an accent ring INSIDE the same 12px disc (border + smaller
   content box), so the handle never changes size and the value->pixel
   mapping never shifts under the pointer. */
QSlider::handle:horizontal:hover {{ width: 8px; border: 2px solid {ACCENT_HI}; background: {WHITE}; }}
QSlider::handle:horizontal:pressed {{ width: 8px; border: 2px solid {WHITE}; background: {ACCENT_HI}; }}
QSlider::sub-page:horizontal {{ background: {OSD_TEXT}; border-radius: 2px; }}
QSlider::add-page:horizontal {{ background: transparent; border-radius: 2px; }}
/* VOD seek timeline: slightly taller than the volume track, violet fill —
   reads as "the" scrubber rather than another volume-style control. (The
   generic QSlider/::add-page transparency rules above cover it too.) */
QSlider#SeekSlider::groove:horizontal {{
    height: 5px; background: rgba(255,255,255,40); border-radius: 2px;
}}
QSlider#SeekSlider::handle:horizontal {{
    width: 13px; margin: -4px 0; border-radius: 6px; background: {WHITE};
}}
QSlider#SeekSlider::handle:horizontal:hover {{ width: 9px; border: 2px solid {ACCENT_HI}; background: {WHITE}; }}
QSlider#SeekSlider::handle:horizontal:pressed {{ width: 9px; border: 2px solid {WHITE}; background: {ACCENT_HI}; }}
QSlider#SeekSlider::sub-page:horizontal {{ background: {GRAD_ACCENT}; border-radius: 2px; }}
QSlider#SeekSlider::groove:horizontal:disabled {{ background: rgba(255,255,255,22); }}
QSlider#SeekSlider::handle:horizontal:disabled {{ background: transparent; }}
QSlider#SeekSlider::sub-page:horizontal:disabled {{ background: {ACCENT_LINE}; border-radius: 2px; }}
QLabel#OsdTimeLabel {{ color: {TEXT}; }}
"""


OSD_STYLE = ""  # assigned below



# --------------------------------------------------------------------------- #
#  Accent presets (Settings > Appearance). Hues deliberately steer clear of the
#  reserved signal colours (LIVE red, OK green, GOLD) so an accent can never be
#  mistaken for an on-air / HD / 4K signal.
# --------------------------------------------------------------------------- #
ACCENT_PRESETS: dict[str, dict[str, str]] = {
    "violet": {"label": "Violet", "accent": "#7C6CFF", "hi": "#9A8CFF", "deep": "#5B4BE0",
               "grad0": "#8B7BFF", "grad1": "#6A57F5"},
    "blue":   {"label": "Blue",   "accent": "#4C8DFF", "hi": "#7AABFF", "deep": "#2F6BE0",
               "grad0": "#5C9AFF", "grad1": "#3A78F0"},
    "cyan":   {"label": "Cyan",   "accent": "#22B8CF", "hi": "#5AD2E3", "deep": "#1690A3",
               "grad0": "#34C5DB", "grad1": "#1BA2B8"},
    "magenta": {"label": "Magenta", "accent": "#D04FD6", "hi": "#E07FE4", "deep": "#A332AA",
                "grad0": "#DB63E0", "grad1": "#B63FBD"},
    "orange": {"label": "Orange", "accent": "#FF8A3D", "hi": "#FFAA70", "deep": "#E06A1F",
               "grad0": "#FF9A55", "grad1": "#F2772A"},
}
DEFAULT_ACCENT = "violet"
ACCENT_KEY = DEFAULT_ACCENT


def _rgba(hex_color: str, alpha: int) -> str:
    c = QColor(hex_color)
    return f"rgba({c.red()},{c.green()},{c.blue()},{alpha})"


def _mix(color: str, base: str, t: float) -> str:
    """``color`` blended over ``base`` at weight ``t`` (0..1), as #RRGGBB."""
    a, b = QColor(color), QColor(base)
    return QColor(
        round(b.red() + (a.red() - b.red()) * t),
        round(b.green() + (a.green() - b.green()) * t),
        round(b.blue() + (a.blue() - b.blue()) * t),
    ).name().upper()


def set_accent(key: str) -> str:
    """Switch the accent family (ACCENT/_HI/_DEEP/_FILL/_LINE/_HOVER and
    GRAD_ACCENT) and rebuild STYLESHEET/OSD_STYLE. Call BEFORE building
    widgets (main.py does, from the saved preference) — widgets that paint
    with theme.ACCENT read the token at construction/paint time. Unknown keys
    fall back to the default. Returns the key actually applied."""
    global ACCENT, ACCENT_HI, ACCENT_DEEP, ACCENT_FILL, ACCENT_LINE, ACCENT_HOVER
    global ACCENT_PRESS, ACCENT_WASH, GRAD_ACCENT, GRAD_ACCENT_HOVER, GRAD_ACCENT_PRESS
    global GRAD_HERO, ACCENT_KEY, STYLESHEET, OSD_STYLE
    key = key if key in ACCENT_PRESETS else DEFAULT_ACCENT
    p = ACCENT_PRESETS[key]
    ACCENT, ACCENT_HI, ACCENT_DEEP = p["accent"], p["hi"], p["deep"]
    ACCENT_FILL = _rgba(ACCENT, 36)
    ACCENT_LINE = _rgba(ACCENT, 102)
    ACCENT_HOVER = _rgba(ACCENT, 60)
    ACCENT_PRESS = _rgba(ACCENT, 110)
    ACCENT_WASH = _rgba(ACCENT, 20)
    grad = "qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {}, stop:1 {})"
    GRAD_ACCENT = grad.format(p["grad0"], p["grad1"])
    GRAD_ACCENT_HOVER = grad.format(ACCENT_HI, ACCENT)
    GRAD_ACCENT_PRESS = grad.format(p["grad1"], ACCENT_DEEP)
    # Deep accent-tinted wash for the hero billboard (violet -> ~#1C1A40).
    GRAD_HERO = ("qlineargradient(x1:0, y1:0, x2:1, y2:1, "
                 f"stop:0 {_mix(ACCENT, '#13142A', 0.085)}, "
                 f"stop:0.55 {_mix(ACCENT, '#13142A', 0.02)}, stop:1 #121420)")
    ACCENT_KEY = key
    _write_ui_assets()
    STYLESHEET = _build_stylesheet()
    OSD_STYLE = _build_osd_style()
    return key


# --------------------------------------------------------------------------- #
#  Per-area QSS extension points. Each returns an f-string evaluated against
#  the CURRENT tokens and is appended to STYLESHEET. Keep new rules for an
#  area inside that area's function (token references only, no literals).
# --------------------------------------------------------------------------- #
def _qss_core() -> str:
    """Global interaction states (pressed/focus/disabled) and shared widgets."""
    return f"""
QPushButton#AccentSwatch[tone="violet"] {{ background: {ACCENT_PRESETS["violet"]["accent"]}; }}
QPushButton#AccentSwatch[tone="blue"] {{ background: {ACCENT_PRESETS["blue"]["accent"]}; }}
QPushButton#AccentSwatch[tone="cyan"] {{ background: {ACCENT_PRESETS["cyan"]["accent"]}; }}
QPushButton#AccentSwatch[tone="magenta"] {{ background: {ACCENT_PRESETS["magenta"]["accent"]}; }}
QPushButton#AccentSwatch[tone="orange"] {{ background: {ACCENT_PRESETS["orange"]["accent"]}; }}
"""


def _qss_live() -> str:
    """Live TV page: channel browser column, channel list, status/empty states."""
    return f"""
/* Channel list rows are painted by _ChannelDelegate: neutralize the global
   QListWidget::item chrome so nothing (padding, rail, tint) sits underneath. */
QListWidget#ChannelList {{ padding: 4px 0 8px 0; }}
QListWidget#ChannelList::item,
QListWidget#ChannelList::item:hover,
QListWidget#ChannelList::item:selected {{
    background: transparent; border: none; margin: 0; padding: 0;
}}

/* Loading / empty / no-match / error state shown in place of the list
   (a widgets.EmptyState inside this transparent holder) */
#ChannelState {{ background: transparent; }}

/* Window-level notice ("Switched to Cabin", save failures) — the same
   raised glass chip as the video's #Toast, floated over any page. */
QLabel#WindowNotice {{
    color: {TEXT_HI}; background: {_rgba(RAISED, 240)};
    border: 1px solid {ACCENT_LINE}; border-radius: 12px;
    padding: 10px 18px; font-size: 13px; font-weight: 600;
}}
"""


def _qss_home() -> str:
    """Home dashboard, Favorites, Search, Settings, TV Guide."""
    return f"""
/* ---- clickable frames (_Clickable): hover extras. Held (`down`) and
   keyboard-focus (`focusVisible`) states live in _qss_states(). ---- */
#SeeAll {{ border-radius: 8px; }}
#SeeAll:hover {{ background: {ACCENT_FILL}; }}
#AddCardNew:hover {{ background: {ACCENT_WASH}; }}

/* ---- Home hero ---- */
#LivePill {{ padding: 4px 10px 4px 9px; }}
#SpotHero #UhdChip, #SpotHero #HdChip {{ padding: 3px 8px; border-radius: 7px; }}

/* VOD tile badge (MOVIE / S01E03): same neutral over-art chip as #LiveChip */
#TileBadge {{
    color: {WHITE}; background: {_rgba(APP_BG, 184)};
    border-radius: 6px; padding: 3px 7px; font-weight: 700;
}}

/* ---- empty states (widgets.EmptyState; the dashed card only paints when
   it is a styled frame — EmptyState(framed=True)) ---- */
#EmptyState {{ background: {SURFACE}; border: 1px dashed {BORDER_STRONG}; border-radius: 14px; }}
#EmptyIcon {{ background: {ACCENT_FILL}; border: 1px solid {ACCENT_LINE}; border-radius: 14px; }}
#EmptyTitle, #EmptyHint {{ background: transparent; }}

/* ---- carousels: in-tile second line + hover paddles (widgets.attach_row_paddles) ---- */
#TileMeta {{ color: {TEXT_DIM}; font-size: 11px; font-weight: 500; background: transparent; }}
QPushButton#RowPaddle {{
    background: {_rgba(RAISED, 235)}; border: 1px solid {BORDER_STRONG};
    border-radius: 18px; padding: 0;
    min-width: 34px; max-width: 34px; min-height: 34px; max-height: 34px; /* 36px disc */
}}
QPushButton#RowPaddle:hover {{ background: {_rgba(_mix(WHITE, RAISED, 0.10), 245)}; border-color: rgba(255,255,255,46); }}
QPushButton#RowPaddle:pressed {{ background: {ACCENT_PRESS}; border-color: {ACCENT}; }}

/* ---- global search ---- */
#SearchRow[selected="true"] {{ background: {_rgba(ACCENT, 31)}; border: 1px solid {_rgba(ACCENT, 89)}; }}
#SearchRow[selected="true"]:hover {{ background: {_rgba(ACCENT, 44)}; }}
#SearchRow[focusVisible="true"] {{ border: 1px solid {ACCENT}; }}
#SearchCount {{ color: {TEXT_DIM}; background: transparent; }}
#SearchMore {{ color: {TEXT_FAINT}; font-size: 12px; font-weight: 500; padding: 8px 4px 2px 4px; }}
#SearchGroup {{ padding: 0; }}

/* ---- settings ---- */
/* Danger row labels key on their OWN `off` property: a descendant rule on
   the parent's `:disabled` is not re-resolved reliably for the children. */
#DangerBtn #DangerTitle[off="false"] {{ color: {DANGER_SOFT}; }}
#DangerBtn #DangerHint[off="false"] {{ color: {TEXT_DIM}; }}
#DangerBtn #DangerPill[off="false"] {{ color: {DANGER_HI}; }}
#DangerBtn #DangerTitle[off="true"], #DangerBtn #DangerHint[off="true"],
#DangerBtn #DangerPill[off="true"] {{ color: {TEXT_DISABLED}; }}
QPushButton#AccentSwatch {{
    padding: 0; min-width: 26px; max-width: 26px; min-height: 26px; max-height: 26px;
}}
QPushButton#AccentSwatch:hover {{ border: 2px solid rgba(255,255,255,110); }}
QPushButton#AccentSwatch:checked:hover {{ border: 2px solid {WHITE}; }}
#AccentName {{ color: {TEXT}; font-size: 13px; font-weight: 600; background: transparent; }}
/* decoder pill: green only for real hardware decode; neutral chip for
   software / idle (keyed on the text's OWN property: a descendant rule on
   the pill's property never re-resolves for the child) */
#DecoderPill[state="sw"], #DecoderPill[state="idle"] {{
    background: {WHITE_HOVER}; border: 1px solid {BORDER_STRONG};
}}
#DecoderPill #DecoderPillText[state="hw"] {{ color: {OK}; }}
#DecoderPill #DecoderPillText[state="sw"] {{ color: {TEXT}; }}
#DecoderPill #DecoderPillText[state="idle"] {{ color: {TEXT_DIM}; }}
#AccountBadge {{ padding: 2px 8px 2px 7px; }}
#AccountBadge[ok="false"] {{ background: {WHITE_HOVER}; border: 1px solid {BORDER_STRONG}; }}
#AccountBadgeDot[ok="false"] {{ background: {TEXT_DIM}; }}
#AccountBadgeText[ok="false"] {{ color: {TEXT}; }}

/* ---- TV Guide ---- */
/* corner cell carries the same hairline as the ruler so the header divider
   runs the full width */
#EpgCorner {{ border-bottom: 1px solid {BORDER}; background: {SURFACE}; padding-left: 14px; }}
#EpgNowBtn {{ background: {ACCENT_FILL}; border: 1px solid {ACCENT_LINE}; border-radius: 9px; }}
#EpgNowBtn:hover {{ border-color: {ACCENT}; background: {ACCENT_HOVER}; }}
#EpgNowBtn[down="true"] {{ background: {ACCENT_PRESS}; }}
#EpgNowBtn:disabled {{ background: {CARD}; border-color: {BORDER}; }}
QPushButton#EpgNavBtn:disabled {{ background: transparent; border-color: {HAIRLINE}; }}
#EpgEmpty {{ color: {TEXT_DIM}; font-size: 14px; font-weight: 600; background: transparent; }}
#EpgPopup {{ background: {CARD}; border: 1px solid {ACCENT_LINE}; border-radius: 14px; }}
#EpgPopupChannel {{ color: {ACCENT_HI}; background: transparent; }}
#EpgPopupTitle {{ color: {TEXT_HI}; font-size: 16px; font-weight: 700; background: transparent; }}
#EpgPopupTime {{ color: {TEXT}; background: transparent; }}
#EpgPopupWhen {{ color: {TEXT_DIM}; background: transparent; }}
#EpgPopupDesc {{ color: {TEXT}; font-size: 12.5px; font-weight: 500; background: transparent; }}
QPushButton#EpgPopupWatch {{
    color: {WHITE}; background: {GRAD_ACCENT}; border: 1px solid transparent; border-radius: 10px;
    padding: 8px 15px; font-size: 13px; font-weight: 700; min-width: 0;
}}
QPushButton#EpgPopupWatch:hover {{ background: {GRAD_ACCENT_HOVER}; }}
QPushButton#EpgPopupWatch:pressed {{ background: {GRAD_ACCENT_PRESS}; }}
"""


def _qss_vod() -> str:
    """Movies / Series library + detail pages."""
    return f"""
/* Long hero titles step down a size (vod_page._FitTitle) instead of
   overflowing their fixed-height hero. */
#DetailTitle[fit="1"] {{ font-size: 36px; letter-spacing: -0.9px; }}
#DetailTitle[fit="2"] {{ font-size: 30px; letter-spacing: -0.6px; }}
#FeaturedTitle[fit="1"] {{ font-size: 28px; letter-spacing: -0.6px; }}
#FeaturedTitle[fit="2"] {{ font-size: 24px; letter-spacing: -0.4px; }}
#LibraryCount {{ color: {TEXT_DIM}; font-size: 12px; font-weight: 500; padding-left: 2px; }}
/* Header sort button — same family as the search box beside it. */
QPushButton#LibrarySortBtn {{
    color: {TEXT}; background: {CARD}; border: 1px solid {BORDER};
    border-radius: 10px; padding: 8px 14px; font-size: 12.5px; font-weight: 600; min-width: 0;
}}
QPushButton#LibrarySortBtn:hover {{ color: {TEXT_HI}; border-color: {ACCENT_LINE}; background: {RAISED}; }}
QPushButton#LibrarySortBtn:pressed {{ background: {ACCENT_FILL}; border-color: {ACCENT}; }}
/* Secondary buttons: "Load more" under the grid and the EmptyState action. */
QPushButton#LibraryMoreBtn, QPushButton#EmptyAction {{
    color: {TEXT_HI}; background: {CARD}; border: 1px solid {BORDER};
    border-radius: 11px; padding: 10px 22px; font-size: 13px; font-weight: 600; min-width: 0;
}}
QPushButton#LibraryMoreBtn:hover, QPushButton#EmptyAction:hover {{
    border-color: {ACCENT_LINE}; background: {RAISED};
}}
QPushButton#LibraryMoreBtn:pressed, QPushButton#EmptyAction:pressed {{
    background: {ACCENT_FILL}; border-color: {ACCENT};
}}
QPushButton#LibraryMoreBtn {{ color: {TEXT}; padding: 10px 26px; }}
/* Quality chip on the banner / detail meta rows: signal colours only —
   4K gold, HD green (DESIGN.md rule 3). */
#DetailQualityChip[tone="uhd"] {{ color: {GOLD}; border-color: {_rgba(GOLD, 102)}; }}
#DetailQualityChip[tone="hd"] {{ color: {OK}; border-color: {_rgba(OK, 102)}; }}
#EpisodeNum {{ color: {ACCENT_HI}; font-size: 11px; font-weight: 700; }}
QPushButton#HeroResume:disabled {{
    color: {TEXT_FAINT}; background: {CARD}; border: 1px solid {BORDER};
}}

/* Download progress card (download.DownloadDialog). */
#DownloadCard {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 16px; }}
#DownloadHead {{ color: {TEXT_HI}; font-size: 15px; font-weight: 700; }}
#DownloadHead[state="done"] {{ color: {ACCENT_HI}; }}
#DownloadHead[state="failed"] {{ color: {DANGER_HI}; }}
#DownloadName {{ color: {TEXT}; font-size: 13px; font-weight: 500; }}
#DownloadStats {{ color: {TEXT_DIM}; font-size: 11px; }}
#DownloadPct {{ color: {TEXT_HI}; font-size: 12px; }}
#DownloadNote {{ color: {TEXT_DIM}; font-size: 12px; }}
#DownloadNote[state="failed"] {{ color: {DANGER_HI}; }}
QProgressBar#DownloadBar {{ background: {CARD}; border: none; border-radius: 4px; }}
QProgressBar#DownloadBar::chunk {{ background: {GRAD_ACCENT}; border-radius: 4px; }}
QProgressBar#DownloadBar[state="failed"]::chunk {{ background: {TEXT_DISABLED}; }}
QPushButton#DownloadBtn, QPushButton#DownloadAltBtn {{
    color: {TEXT_HI}; background: {CARD}; border: 1px solid {BORDER};
    border-radius: 10px; padding: 8px 18px; font-size: 13px; font-weight: 600; min-width: 0;
}}
QPushButton#DownloadAltBtn {{ color: {TEXT}; background: transparent; border-color: transparent; }}
QPushButton#DownloadBtn:hover, QPushButton#DownloadAltBtn:hover {{
    border-color: {ACCENT_LINE}; background: {RAISED};
}}
QPushButton#DownloadBtn:pressed, QPushButton#DownloadAltBtn:pressed {{
    background: {ACCENT_FILL}; border-color: {ACCENT};
}}
"""


def _qss_player() -> str:
    """Video area overlays that live in the GLOBAL sheet (status/empty/error
    panels over the video). OSD-bar rules belong in _build_osd_style()."""
    glass = _rgba(SURFACE_DEEP, 222)
    return f"""
/* Letterbox black behind the video. Scoped by objectName: a selector-less
   sheet on the container would cascade into every overlay child and turn
   the glass panels below into opaque black slabs. */
QWidget#VideoSurface {{ background: #000000; }}

/* Centered "Tuning in to…" status: one glass pill + spinner. */
QFrame#VideoStatusPanel {{
    background: {glass}; border: 1px solid {BORDER_STRONG}; border-radius: 14px;
}}
#VideoStatusText {{ color: {TEXT_HI}; font-size: 14px; font-weight: 600; background: transparent; }}

/* Idle empty state (nothing loaded): icon disc + headline + dim hint. */
#VideoIdle {{ background: transparent; }}
#VideoIdleIcon {{
    background: {ACCENT_FILL}; border: 1px solid {ACCENT_LINE}; border-radius: 36px;
}}
#VideoIdleTitle {{ color: {TEXT_HI}; font-size: 19px; font-weight: 700; background: transparent; }}
#VideoIdleHint {{ color: {TEXT_DIM}; font-size: 13px; background: transparent; }}

/* Reconnect / failed / finished panel — same glass family as the card,
   status pill and OSD (overrides the base overlay rule). */
#ReconnectPanel {{
    background: {glass}; border: 1px solid {BORDER_STRONG}; border-radius: 16px;
}}
#ReconnectIcon {{
    background: {WHITE_HOVER}; border: 1px solid {BORDER_STRONG}; border-radius: 23px;
}}
#ReconnectText {{ color: {TEXT_HI}; font-size: 17px; font-weight: 700; background: transparent; }}
#ReconnectDetail {{ color: {TEXT_DIM}; font-size: 13px; background: transparent; }}
QLabel#ZapBanner {{
    background: {glass}; border: 1px solid {BORDER_STRONG}; border-radius: 12px;
    font-size: 18px;
}}
QLabel#Toast {{
    background: {_rgba(RAISED, 235)}; border: 1px solid {ACCENT_LINE}; border-radius: 12px;
}}
QPushButton#VideoGearBtn:pressed {{ background: {ACCENT_PRESS}; }}
QPushButton#VideoGearBtn::menu-indicator {{ image: none; width: 0; height: 0; }}

/* Designed dialogs (ui/dialogs.py) — floating glass card. */
#DialogCard {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {RAISED}, stop:1 {PANEL});
    border: 1px solid rgba(255,255,255,30); border-radius: 18px;
}}
#DialogHead {{ background: transparent; }}
QLabel#DialogIcon {{ background: {ACCENT_FILL}; border: 1px solid {ACCENT_LINE}; border-radius: 19px; }}
QLabel#DialogIcon[tone="warn"] {{ background: {_rgba(GOLD, 30)}; border-color: {_rgba(GOLD, 110)}; }}
QLabel#DialogIcon[tone="danger"] {{ background: {DANGER_FILL}; border-color: {DANGER_LINE}; }}
#DialogTitle {{ color: {TEXT_HI}; font-size: 17px; font-weight: 800; background: transparent; }}
#DialogText {{ color: {TEXT}; font-size: 13px; background: transparent; }}
#DialogTextDim {{ color: {TEXT_DIM}; font-size: 12.5px; background: transparent; }}
QPushButton#DialogClose {{
    background: transparent; border: none; border-radius: 9px; padding: 0;
    /* pin the 32x32 box set in code (a bare min-width:0 let it shrink to 16px) */
    min-width: 32px; max-width: 32px; min-height: 32px; max-height: 32px;
}}
QPushButton#DialogClose:hover {{ background: {WHITE_HOVER}; }}
#DialogCard QPushButton#HeroResume[variant="dialog"],
#DialogCard QPushButton#LoginCancelBtn[variant="dialog"],
#DialogCard QPushButton#DangerPill[variant="dialog"] {{
    padding: 9px 20px; font-size: 13px; font-weight: 700; border-radius: 11px; min-height: 20px;
}}
#DialogCard QPushButton#DangerPill[variant="dialog"] {{ color: {WHITE}; background: {_rgba(DANGER, 200)}; border: 1px solid {DANGER}; }}
#DialogCard QPushButton#DangerPill[variant="dialog"]:hover {{ background: {DANGER}; }}
#DialogCard QPushButton#DangerPill[variant="dialog"]:pressed {{ background: {_rgba(DANGER, 150)}; }}
QLabel#KeyCap {{
    color: {TEXT_HI}; background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #262B3C, stop:1 {CARD});
    border: 1px solid rgba(255,255,255,31); border-bottom: 3px solid {APP_BG};
    border-radius: 8px; padding: 5px 9px;
}}
QLabel#AccountTile {{
    color: {WHITE}; background: {GRAD_ACCENT}; border-radius: 14px; font-size: 22px; font-weight: 800;
}}
#AccountName {{ color: {TEXT_HI}; font-size: 18px; font-weight: 800; background: transparent; }}
QLabel#StatusChip {{ border-radius: 7px; padding: 3px 9px; }}
QLabel#StatusChip[tone="ok"] {{ color: {OK}; background: {_rgba(OK, 26)}; border: 1px solid {_rgba(OK, 110)}; }}
QLabel#StatusChip[tone="bad"] {{ color: {DANGER_HI}; background: {DANGER_FILL}; border: 1px solid {DANGER_LINE}; }}
#DialogPanel {{ background: {_rgba(APP_BG, 150)}; border: 1px solid {HAIRLINE}; border-radius: 12px; }}
#DialogKey {{ color: {TEXT_DIM}; font-size: 12.5px; background: transparent; }}
#DialogValue {{ color: {TEXT_HI}; background: transparent; }}

/* Top-right quality badges (4K = GOLD, FHD/HD = OK green, rest neutral) + clock. */
#VideoBadges {{ background: transparent; }}
QLabel#VideoBadge {{
    color: {TEXT_HI}; background: {_rgba(APP_BG, 140)};
    border: 1px solid rgba(255,255,255,56); border-radius: 8px; padding: 5px 10px;
}}
QLabel#VideoBadge[tone="uhd"] {{ color: #F2CC86; border-color: {_rgba(GOLD, 180)}; background: {_rgba(GOLD, 31)}; }}
QLabel#VideoBadge[tone="hd"] {{ color: {OK}; border-color: {_rgba(OK, 150)}; background: {_rgba(OK, 26)}; }}
QLabel#VideoClock {{ color: {TEXT_HI}; background: transparent; }}
"""


def _qss_startup() -> str:
    """Startup / account chrome: the login card's busy + error states, the
    "Connecting to…" splash, and the update dialog (track T5a)."""
    return f"""
#LoginStatus[tone="busy"] {{ color: {TEXT_DIM}; }}
#LoginStatus[tone="error"] {{ color: {DANGER_HI}; }}
QLineEdit#LoginField:disabled {{
    color: {TEXT_DIM}; background-color: {PANEL}; border-color: {HAIRLINE};
}}
QLineEdit#LoginField[invalid="true"] {{ border-color: {DANGER}; }}
#LoginCard QPushButton#HeroResume:disabled {{
    background: {ACCENT_DEEP}; color: {TEXT_HI}; border-color: transparent;
}}
#LoginCard QPushButton#LoginCancelBtn:disabled {{
    color: {TEXT_FAINT}; background: {HAIRLINE}; border-color: {HAIRLINE};
}}

#SplashCard {{ background: {PANEL}; border: 1px solid {BORDER_STRONG}; border-radius: 18px; }}
#SplashTitle {{ color: {TEXT_HI}; font-size: 17px; font-weight: 800; }}
#SplashHost {{ color: {TEXT_DIM}; }}
#SplashStatus {{ color: {TEXT}; font-size: 13px; font-weight: 500; }}
QPushButton#SplashSkip {{
    background: transparent; border: 1px solid transparent; border-radius: 8px;
    color: {ACCENT_HI}; font-size: 12.5px; font-weight: 600;
    padding: 4px 11px; min-width: 0;
}}
QPushButton#SplashSkip:hover {{ background: {ACCENT_FILL}; color: {TEXT_HI}; }}
QMessageBox#StartupNotice QLabel#qt_msgbox_informativelabel {{ min-width: 340px; }}

#UpdateStatus {{ color: {TEXT_DIM}; font-size: 12px; }}
#UpdateStatus[tone="error"] {{ color: {DANGER_HI}; }}
#UpdateTitle {{ color: {TEXT_HI}; font-size: 17px; font-weight: 800; }}
#UpdateSub {{ color: {TEXT_DIM}; font-size: 12.5px; }}
QTextEdit#UpdateNotes {{
    background: {PANEL}; border: 1px solid {HAIRLINE}; border-radius: 10px;
    color: {TEXT}; padding: 6px 8px;
}}
"""


def _qss_states() -> str:
    """Pressed + keyboard-focus states for every object-named button (T5b).

    Appended LAST, after every area's rules: ``QPushButton#X:pressed`` and an
    area's ``QPushButton#X:hover`` have equal specificity, so the later rule
    wins while the pointer is over a held button — pressed must come last.
    Focus rings key off ``[focusVisible="true"]`` (see _FocusVisibility — a
    QSS stand-in for CSS :focus-visible), not ``:focus``: they show only while
    the user is driving the UI from the keyboard, never after a click, on
    startup, or when code moves focus programmatically."""
    return f"""
/* ---- pressed: bordered neutral buttons dip into the accent ---- */
QPushButton#HeaderIconBtn:pressed, QPushButton#AccountPillBtn:pressed,
QPushButton#EpgNavBtn:pressed,
QPushButton#HeroSecondary:pressed, QPushButton#FeaturedDetailsBtn:pressed,
QPushButton#LoginCancelBtn:pressed, QPushButton#VideoGearBtn:pressed,
QPushButton#SpotGlassBtn:pressed, QPushButton#GenreChip:pressed,
QPushButton#SeasonTab:pressed {{
    background: {ACCENT_FILL}; border-color: {ACCENT};
}}
QPushButton#GenreChip:checked:pressed, QPushButton#SeasonTab:checked:pressed {{
    background: {ACCENT}; border-color: {ACCENT};
}}
/* ---- pressed: flat (borderless) buttons get a firmer neutral wash ---- */
QPushButton#NavButton:pressed, QPushButton#BrowserTitle:pressed,
QPushButton#EpisodeDownloadBtn:pressed, QPushButton#SidebarCollapse:pressed,
QPushButton#SplashSkip:pressed {{
    background: {BORDER_STRONG};
}}
QPushButton#NavButton:checked:pressed {{ background: {WHITE_HOVER}; }}
/* ---- pressed: primaries keep their gradient, just deeper ---- */
QPushButton#HeroResume:pressed, QPushButton#ReconnectRetry:pressed,
QPushButton#NetBannerRetry:pressed, QPushButton#EpgPopupWatch:pressed,
QPushButton#WatchBtn:pressed, QPushButton#SpotWatch:pressed {{
    background: {GRAD_ACCENT_PRESS};
}}
QPushButton#AccentSwatch:pressed {{ border: 2px solid {TEXT_DIM}; }}

/* ---- keyboard focus: a ring that never looks like hover, and never
   changes the box size (every ring colours an EXISTING 1px border —
   buttons that had none reserve a transparent one, padding -1px) ---- */
QPushButton[focusVisible="true"] {{ border-color: {ACCENT_LINE}; }}
QPushButton[focusVisible="true"]:default {{ border-color: {TEXT_HI}; }}
/* bordered neutral buttons: solid accent ring */
QPushButton#HeaderIconBtn[focusVisible="true"], QPushButton#AccountPillBtn[focusVisible="true"],
QPushButton#EpgNavBtn[focusVisible="true"],
QPushButton#HeroSecondary[focusVisible="true"], QPushButton#FeaturedDetailsBtn[focusVisible="true"],
QPushButton#LoginCancelBtn[focusVisible="true"], QPushButton#VideoGearBtn[focusVisible="true"],
QPushButton#SpotGlassBtn[focusVisible="true"], QPushButton#GenreChip[focusVisible="true"],
QPushButton#SeasonTab[focusVisible="true"], QPushButton#LibrarySortBtn[focusVisible="true"],
QPushButton#LibraryMoreBtn[focusVisible="true"],
QPushButton#EmptyAction[focusVisible="true"],
QPushButton#DownloadBtn[focusVisible="true"], QPushButton#DownloadAltBtn[focusVisible="true"] {{
    border-color: {ACCENT};
}}
/* a selected chip/tab is already accent-filled: ring it white */
QPushButton#GenreChip[focusVisible="true"]:checked,
QPushButton#SeasonTab[focusVisible="true"]:checked {{ border-color: {WHITE}; }}
/* flat (borderless-looking) buttons: hover wash + an accent hairline ring.
   NavButton's ring is painted by _NavButton.paintEvent (its left border is
   the rail's reserved space), so it only gets the wash here. */
QPushButton#NavButton[focusVisible="true"], QPushButton#BrowserTitle[focusVisible="true"],
QPushButton#LiveBackBtn[focusVisible="true"], QPushButton#WatchIconBtn[focusVisible="true"],
QPushButton#EpisodeDownloadBtn[focusVisible="true"], QPushButton#SidebarCollapse[focusVisible="true"],
QPushButton#SplashSkip[focusVisible="true"], QPushButton#NetBannerClose[focusVisible="true"] {{
    background: {WHITE_HOVER}; color: {TEXT_HI}; border-color: {ACCENT_LINE};
}}
QPushButton#NavButton[focusVisible="true"] {{ border-color: transparent; }}
QPushButton#NavButton[focusVisible="true"]:checked {{ background: {WHITE_HOVER}; }}
/* gradient / solid primaries: white ring on the reserved transparent border */
QPushButton#HeroResume[focusVisible="true"], QPushButton#ReconnectRetry[focusVisible="true"],
QPushButton#NetBannerRetry[focusVisible="true"], QPushButton#EpgPopupWatch[focusVisible="true"],
QPushButton#WatchBtn[focusVisible="true"], QPushButton#SpotWatch[focusVisible="true"],
QPushButton#DangerPill[focusVisible="true"] {{
    border-color: {WHITE};
}}
QPushButton#AccentSwatch[focusVisible="true"] {{ border: 2px solid {ACCENT_LINE}; }}
QPushButton#AccentSwatch[focusVisible="true"]:checked {{ border: 2px solid {ACCENT_HI}; }}

/* ---- _Clickable frames (home_page.py): held = down="true", keyboard focus ---- */
#PlaylistCard[down="true"], #SettingsBtn[down="true"],
#SpotSearchPill[down="true"], #SpotProfileChip[down="true"] {{
    background: {ACCENT_FILL}; border-color: {ACCENT};
}}
#AddCardNew[down="true"] {{ background: {ACCENT_WASH}; border: 2px dashed {ACCENT}; }}
#DangerBtn[down="true"] {{ background: {DANGER_FILL}; border-color: {DANGER}; }}
#SeeAll[down="true"] #SeeAllText {{ color: {TEXT_HI}; }}
#PlaylistCard[focusVisible="true"], #SettingsBtn[focusVisible="true"], #SpotSearchPill[focusVisible="true"],
#SpotProfileChip[focusVisible="true"] {{
    border-color: {ACCENT};
}}
#AddCardNew[focusVisible="true"] {{ border: 2px dashed {ACCENT}; }}
#DangerBtn[focusVisible="true"] {{ border-color: {DANGER}; }}
#SeeAll[focusVisible="true"] #SeeAllText {{ color: {TEXT_HI}; }}
"""


def _qss_extensions() -> str:
    return (
        _qss_core() + _qss_live() + _qss_home() + _qss_vod() + _qss_player()
        + _qss_startup() + _qss_states()
    )


# Builds STYLESHEET / OSD_STYLE and every accent-derived token from the default.
set_accent(ACCENT_KEY)


class _MenuCardPainter(QObject):
    """Paints every QMenu's rounded glass card. Qt skips a stylesheet
    background on a translucent popup on Windows (only the items and border
    drew), so the card is painted here, under the items, on each Paint."""

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.Paint and isinstance(obj, QMenu):
            p = QPainter(obj)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            r = QRectF(obj.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
            p.setPen(QColor(255, 255, 255, 30))
            p.setBrush(QColor(RAISED))
            p.drawRoundedRect(r, 14, 14)
            p.end()
        return False


_menu_card_painter: _MenuCardPainter | None = None


class _TipCardPainter(QObject):
    """Paints the tooltip's rounded card (CARD fill, ACCENT_LINE hairline,
    radius 8) under the label text — the QTipLabel window is made frameless
    + translucent in _TabFocusStyle.polish, and its QSS background is
    transparent, so the rounded corners show what is behind the tip instead
    of square CARD wedges."""

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.Paint:
            p = QPainter(obj)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            p.setPen(qcolor(ACCENT_LINE))
            p.setBrush(QColor(CARD))
            p.drawRoundedRect(QRectF(obj.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 8, 8)
            p.end()
        return False


_tip_card_painter: _TipCardPainter | None = None


def _dimmed_pixmap(pixmap: QPixmap, opacity: float = 0.35) -> QPixmap:
    """``pixmap`` at ``opacity`` (same size + DPR) — the app's disabled look
    for any icon/pixmap that has no explicit Disabled variant."""
    out = QPixmap(pixmap.size())
    out.setDevicePixelRatio(pixmap.devicePixelRatio())
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.setOpacity(opacity)
    p.drawPixmap(0, 0, pixmap)
    p.end()
    return out


class _TabFocusStyle(QProxyStyle):
    """Push buttons take focus from Tab only (not from clicks), so a mouse click
    never leaves a focus ring behind or steals focus from the video / list the
    user is driving with the keyboard — the ring means "keyboard is here".

    Also: rounded glass menus + tooltips (frameless translucent popups), and
    a dark-theme disabled icon look (35% opacity instead of Qt's default
    grey wash, which LIGHTENS glyphs on this palette)."""

    # Window caption buttons are mouse-only in every native app; left in the
    # tab chain, WinMin (the first focusable widget) grabbed the initial focus
    # on startup and showed a stray focus wash.
    _NO_FOCUS = frozenset({"WinMin", "WinMax", "WinClose"})

    def polish(self, arg):  # QStyle overload: QWidget / QPalette / QApplication
        if isinstance(arg, QMenu) and not arg.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground):
            # Rounded glass menus: a frameless, translucent popup lets the QSS
            # border-radius show instead of a square window behind it.
            arg.setWindowFlags(
                arg.windowFlags() | Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.NoDropShadowWindowHint
            )
            arg.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
            global _menu_card_painter
            if _menu_card_painter is None:
                _menu_card_painter = _MenuCardPainter()
            arg.installEventFilter(_menu_card_painter)
        elif (
            isinstance(arg, QLabel)
            and arg.metaObject().className() == "QTipLabel"
            and not arg.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        ):
            # Same treatment for tooltips (no native square drop shadow either).
            arg.setWindowFlags(
                arg.windowFlags() | Qt.WindowType.FramelessWindowHint
                | Qt.WindowType.NoDropShadowWindowHint
            )
            arg.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
            global _tip_card_painter
            if _tip_card_painter is None:
                _tip_card_painter = _TipCardPainter()
            arg.installEventFilter(_tip_card_painter)
        if isinstance(arg, QPushButton):
            if arg.objectName() in self._NO_FOCUS:
                arg.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            elif arg.focusPolicy() == Qt.FocusPolicy.StrongFocus:
                arg.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        return super().polish(arg)

    def generatedIconPixmap(self, mode, pixmap, option):  # noqa: N802
        # Qt derives a QIcon's Disabled pixmap (when the icon has none) and a
        # disabled QLabel's pixmap through here; its default grey wash makes
        # glyphs BRIGHTER on a dark palette. Dim instead. (icons.nav_icon /
        # osd_icon also ship an explicit TEXT_DISABLED variant.)
        if mode == QIcon.Mode.Disabled and not pixmap.isNull():
            return _dimmed_pixmap(pixmap)
        return super().generatedIconPixmap(mode, pixmap, option)


# event type -> _FocusVisibility handler; filled in after the class below.
_FOCUS_HANDLERS: dict = {}


class _FocusVisibility(QObject):
    """App-wide stand-in for CSS ``:focus-visible`` (QSS only has ``:focus``).

    Tracks whether the user's last input was the keyboard or the pointer and,
    on every focus change, sets a ``focusVisible`` dynamic property on the
    widget gaining focus: True only for keyboard-driven focus (Tab/Backtab/a
    shortcut, or programmatic focus moves right after a key press — e.g.
    arrow-key navigation between cards). Startup focus, click focus and focus
    moved by code after a click stay ring-less. Style with
    ``#Name[focusVisible="true"]``; self-painting widgets can ask
    :func:`focus_visible`."""

    _KEY_REASONS = (
        Qt.FocusReason.TabFocusReason,
        Qt.FocusReason.BacktabFocusReason,
        Qt.FocusReason.ShortcutFocusReason,
    )

    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self._keyboard = False

    # This filter sees EVERY event of EVERY widget (tens of thousands per
    # page build), so the hot path is one event.type() call and one dict
    # lookup (_FOCUS_HANDLERS, bound as a default arg); only the handful of
    # interesting types reach Python handlers below.
    def eventFilter(self, obj, event, _get=_FOCUS_HANDLERS.get) -> bool:  # noqa: N802
        handler = _get(event.type())
        if handler is not None:
            handler(self, obj, event)
        return False

    def _on_key(self, obj, event) -> None:
        self._keyboard = True

    def _on_pointer(self, obj, event) -> None:
        self._keyboard = False

    def _on_focus_in(self, obj, event) -> None:
        if isinstance(obj, QWidget):
            _set_focus_visible(obj, self._keyboard or event.reason() in self._KEY_REASONS)

    def _on_focus_out(self, obj, event) -> None:
        if isinstance(obj, QWidget):
            _set_focus_visible(obj, False)


_FOCUS_HANDLERS.update({
    QEvent.Type.KeyPress: _FocusVisibility._on_key,
    QEvent.Type.MouseButtonPress: _FocusVisibility._on_pointer,
    QEvent.Type.MouseButtonDblClick: _FocusVisibility._on_pointer,
    QEvent.Type.TouchBegin: _FocusVisibility._on_pointer,
    QEvent.Type.FocusIn: _FocusVisibility._on_focus_in,
    QEvent.Type.FocusOut: _FocusVisibility._on_focus_out,
})


def _set_focus_visible(widget: QWidget, visible: bool) -> None:
    if bool(widget.property("focusVisible")) == visible:
        return
    widget.setProperty("focusVisible", visible)
    # Re-evaluate the widget's QSS (and its direct child labels', for rules
    # such as `#SeeAll[focusVisible="true"] #SeeAllText`). Direct children
    # only: a focused scroll area must not repolish a whole page of labels.
    labels = widget.findChildren(QLabel, options=Qt.FindChildOption.FindDirectChildrenOnly)
    for w in (widget, *labels):
        style = w.style()
        style.unpolish(w)
        style.polish(w)
    widget.update()


def focus_visible(widget: QWidget) -> bool:
    """True while ``widget`` has keyboard-visible focus (see _FocusVisibility)
    — for widgets that paint their own focus ring."""
    return widget.hasFocus() and bool(widget.property("focusVisible"))


_focus_visibility: _FocusVisibility | None = None


def apply_theme(app: QApplication) -> None:
    """Apply the global font + unified violet stylesheet."""
    global _focus_visibility
    _load_fonts()
    if not isinstance(app.style(), _TabFocusStyle):
        app.setStyle(_TabFocusStyle())
    if _focus_visibility is None:
        _focus_visibility = _FocusVisibility(app)
        app.installEventFilter(_focus_visibility)
    app.setFont(QFont(UI_FONT, 10))
    global STYLESHEET
    _write_ui_assets()
    STYLESHEET = _build_stylesheet()
    app.setStyleSheet(STYLESHEET)
