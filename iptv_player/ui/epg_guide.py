"""TV Guide / EPG grid.

A frozen-pane timeline: a sticky 30-minute time ruler (top), a frozen channel
column (left), and a scrolling programme grid with an on-air highlight + a red
"now" line. The three panes share scrollbars. Programme rows are custom-painted
(not one QFrame per block) so a long channel list stays cheap: every canvas
paints only the rows inside the exposed rect, with fonts/metrics built once.

Interaction: clicking a channel (left column) or the programme that is on air
tunes that channel; clicking any other programme opens a small detail card
(title, times, description, "Watch channel"); double-clicking a row always
tunes. Everything acts on RELEASE inside the same target, so a mis-click can
be aborted by dragging off it — a stray click never steals the connection.

Pure UI: it emits ``channel_chosen`` (tune) and ``epg_requested(stream_id)``
(lazy, viewport-only); the main window does the read-only EPG fetch.
"""

from __future__ import annotations

import datetime
import math
import time

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetrics,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from . import motion, theme
from .icons import logo_tile, nav_icon, placeholder_pixmap
from .textfmt import clean_name

PX_PER_MIN = 5.5          # minimum horizontal scale; widened to fill the pane
COL_W = 222
ROW_H = 66
ROW_GAP = 8
ROW_STRIDE = ROW_H + ROW_GAP
RULER_H = 34
BACK_MIN = 30
FWD_MIN = 180
TOTAL_MIN = BACK_MIN + FWD_MIN
_TIMELINE_W = int(TOTAL_MIN * PX_PER_MIN)
_BLOCK_H = 58              # programme block inside the 66px row
_STALE_S = 20              # a fetch unanswered this long reads as "no data"
_PULSE_MS = 90             # skeleton shimmer frame interval

# Left-column layout inside COL_W: channel number, gap, logo, gap, name/sub.
_COL_NUM_W = 28
_COL_GAP = 11
_COL_LOGO = 38
_COL_PAD_R = 14
_COL_TEXT_X = _COL_NUM_W + _COL_GAP + _COL_LOGO + _COL_GAP


def _tint(token: str, alpha: int) -> QColor:
    c = QColor(token)
    c.setAlpha(alpha)
    return c


def _over(base: QColor | str, top: QColor | str, alpha: int) -> QColor:
    """``top`` at ``alpha`` (0-255) composited onto the opaque ``base`` —
    the same colour a translucent fill shows over that background, but
    OPAQUE: the now-line painted under the programme cards stays hidden
    behind them instead of striking through their titles."""
    b, t, a = QColor(base), QColor(top), alpha / 255.0
    return QColor(
        round(b.red() + (t.red() - b.red()) * a),
        round(b.green() + (t.green() - b.green()) * a),
        round(b.blue() + (t.blue() - b.blue()) * a),
    )


def _ui_font(px: int, weight: QFont.Weight) -> QFont:
    """Body-family font sized in PIXELS (the design's unit) — point sizes
    rendered the guide's names/titles ~30% too large."""
    f = QFont(theme.UI_FONT)
    f.setPixelSize(px)
    f.setWeight(weight)
    return f


class _Fonts:
    """Every font + metric the canvases need, built once per guide."""

    def __init__(self) -> None:
        self.name = _ui_font(13, QFont.Weight.DemiBold)
        self.name_fm = QFontMetrics(self.name)
        self.sub = _ui_font(11, QFont.Weight.Medium)
        self.sub_fm = QFontMetrics(self.sub)
        self.title = _ui_font(13, QFont.Weight.DemiBold)
        self.title_fm = QFontMetrics(self.title)
        self.time = theme.mono(10, QFont.Weight.Medium)
        self.num = theme.mono(11, QFont.Weight.DemiBold)
        self.ruler = theme.mono(11, QFont.Weight.DemiBold)
        self.ruler_fm = QFontMetrics(self.ruler)
        self.now_tag = theme.mono(10, QFont.Weight.Bold)
        self.now_tag_fm = QFontMetrics(self.now_tag)
        self.note = theme.mono(10, QFont.Weight.Medium)


def _row_span(rect: QRect, count: int) -> range:
    """Row indices intersecting ``rect`` (paint culling)."""
    if count <= 0:
        return range(0)
    first = max(0, rect.top() // ROW_STRIDE)
    last = min(count - 1, rect.bottom() // ROW_STRIDE)
    return range(first, last + 1)


class _RulerCanvas(QWidget):
    def __init__(self, guide: "EpgGuide") -> None:
        super().__init__()
        self._g = guide
        self.setObjectName("EpgRuler")
        self.setFixedSize(_TIMELINE_W, RULER_H)

    def paintEvent(self, event) -> None:  # noqa: N802
        g = self._g
        f = g._fonts
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(event.rect(), QColor(theme.SURFACE))
        p.setFont(f.ruler)
        ws = g._window_start
        first = ws - (ws % 1800)
        if first < ws:
            first += 1800
        tick_pen = QPen(_tint(theme.WHITE, 30), 1)
        label = QColor(theme.TEXT_DIM)
        # "now" tag riding the ruler above the red now-line; half-hour
        # labels it would cover are skipped
        now = int(time.time())
        nx = g._x_for(now)
        tag = None
        if 0 <= nx <= self.width():
            now_text = _hhmm(now)
            tw = f.now_tag_fm.horizontalAdvance(now_text) + 12
            tag = QRectF(max(0.0, min(self.width() - tw, nx - tw / 2)), 7, tw, 18)
        t = first
        while t <= ws + TOTAL_MIN * 60:
            x = int(g._x_for(t))
            p.setPen(tick_pen)
            p.drawLine(x, 8, x, RULER_H)
            if tag is None or not tag.adjusted(-4, 0, 4, 0).intersects(
                QRectF(x + 5, 7, f.ruler_fm.horizontalAdvance("00:00"), 20)
            ):
                p.setPen(label)
                p.drawText(x + 5, RULER_H - 10, _hhmm(t))
            t += 1800
        if tag is not None:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(theme.LIVE))
            p.drawRoundedRect(tag, 6, 6)
            p.setPen(QColor(theme.WHITE))
            p.setFont(f.now_tag)
            p.drawText(tag, int(Qt.AlignmentFlag.AlignCenter), now_text)
        # 1px bottom border; the "CHANNEL" corner cell carries the same
        # hairline (#EpgCorner), so the header divider spans the full width.
        p.setPen(QPen(_tint(theme.WHITE, 20), 1))
        p.drawLine(0, RULER_H - 1, self.width(), RULER_H - 1)
        p.end()


class _ColumnCanvas(QWidget):
    """Frozen channel column. Click (release inside the same row) tunes."""

    def __init__(self, guide: "EpgGuide") -> None:
        super().__init__()
        self._g = guide
        self.setObjectName("EpgChannelCol")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)
        self.setFixedWidth(COL_W)
        self._press_row = -1

    def _row_at(self, event) -> int:
        y = event.position().y()
        row = int(y // ROW_STRIDE)
        return row if 0 <= y and (y % ROW_STRIDE) < ROW_H else -1

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_row = self._row_at(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        row, self._press_row = self._press_row, -1
        if event.button() == Qt.MouseButton.LeftButton and row >= 0 and row == self._row_at(event):
            self._g._tune_row(row)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        self._g._set_hover(self._row_at(event))

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._g._set_hover(-1)
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        g = self._g
        f = g._fonts
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        p.fillRect(event.rect(), QColor(theme.SURFACE))
        text_w = COL_W - _COL_TEXT_X - _COL_PAD_R
        for i in _row_span(event.rect(), len(g._channels)):
            ch = g._channels[i]
            name = g._names[i]
            y = i * ROW_STRIDE
            playing = ch.id == g._current_id
            if i == g._hover_row or playing:
                path = QPainterPath()
                path.addRoundedRect(QRectF(4, y + 2, COL_W - 8, ROW_H - 4), 11, 11)
                p.fillPath(path, _tint(theme.ACCENT, 34) if playing else _tint(theme.WHITE, 12))
            if playing:
                theme.draw_active_rail(p, QRect(0, y + 2, COL_W, ROW_H - 4))
            if ch.num:
                p.setPen(QColor(theme.ACCENT_HI if playing else theme.TEXT_FAINT))
                p.setFont(f.num)
                p.drawText(
                    QRectF(8, y, _COL_NUM_W, ROW_H),
                    int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
                    str(ch.num),
                )
            by = y + (ROW_H - _COL_LOGO) // 2
            # the channel's real logo (same tile as the Live list), else the
            # cached per-name placeholder (12px radius, like every fallback)
            logo = g._logo_for(ch)
            p.drawPixmap(
                _COL_NUM_W + _COL_GAP, by,
                logo_tile(logo, _COL_LOGO, 12) if logo is not None
                else placeholder_pixmap(ch.name, QSize(_COL_LOGO, _COL_LOGO), 12, 13),
            )
            p.setPen(QColor(theme.TEXT_HI))
            p.setFont(f.name)
            p.drawText(
                _COL_TEXT_X, y + 29,
                f.name_fm.elidedText(name, Qt.TextElideMode.ElideRight, text_w),
            )
            p.setFont(f.sub)
            if playing:
                p.setPen(QColor(theme.ACCENT_HI))
                sub = "Now playing"
            else:
                p.setPen(QColor(theme.TEXT_FAINT))
                sub = g._now_title(ch.id) or "Live"
            p.drawText(
                _COL_TEXT_X, y + 46,
                f.sub_fm.elidedText(sub, Qt.TextElideMode.ElideRight, text_w),
            )
        p.end()


class _GridCanvas(QWidget):
    """Programme timeline. Click the on-air block (or double-click the row)
    to tune; click any other block for its details; hover for a tooltip."""

    def __init__(self, guide: "EpgGuide") -> None:
        super().__init__()
        self._g = guide
        self.setObjectName("EpgGrid")
        self.setMouseTracking(True)
        self._press: tuple[int, object] | None = None
        self._hover_prog = None

    # -- hit testing --------------------------------------------------- #
    def _hit(self, pos) -> tuple[int, object]:
        """(row, programme-or-None) under ``pos``; row -1 = in a gap."""
        y = pos.y()
        row = int(y // ROW_STRIDE)
        if y < 0 or (y % ROW_STRIDE) >= ROW_H or not (0 <= row < len(self._g._channels)):
            return -1, None
        progs = self._g._programmes.get(self._g._channels[row].id) or []
        x = pos.x()
        for prog in progs:
            if self._g._x_for(prog.start) <= x < self._g._x_for(prog.end):
                return row, prog
        return row, None

    # -- mouse ----------------------------------------------------------- #
    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._press = self._hit(event.position())

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        press, self._press = self._press, None
        if event.button() != Qt.MouseButton.LeftButton or press is None:
            return
        row, prog = self._hit(event.position())
        if row < 0 or (row, prog) != press or prog is None:
            return
        now = time.time()
        if prog.start <= now < prog.end:
            self._g._tune_row(row)
        else:
            self._g._show_details(row, prog, self.mapToGlobal(event.position().toPoint()))

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            row, _prog = self._hit(event.position())
            if row >= 0:
                self._g._close_details()
                self._g._tune_row(row)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        row, prog = self._hit(event.position())
        self._g._set_hover(row)
        if prog is not self._hover_prog:
            self._hover_prog = prog
            if row >= 0:
                self.update(self._g._row_rect(row, self.width()))
        self.setCursor(
            Qt.CursorShape.PointingHandCursor if prog is not None
            else Qt.CursorShape.ArrowCursor
        )

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._g._set_hover(-1)
        if self._hover_prog is not None:
            self._hover_prog = None
            self.update()
        super().leaveEvent(event)

    def event(self, event) -> bool:  # noqa: A003
        if event.type() == QEvent.Type.ToolTip:
            row, prog = self._hit(event.pos())
            if prog is not None:
                QToolTip.showText(event.globalPos(), _prog_tooltip(prog), self)
            else:
                QToolTip.hideText()
                event.ignore()
            return True
        return super().event(event)

    # -- paint ------------------------------------------------------------ #
    def paintEvent(self, event) -> None:  # noqa: N802
        g = self._g
        f = g._fonts
        clip = event.rect()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(clip, QColor(theme.APP_BG))
        ws = g._window_start
        now = int(time.time())
        width = self.width()

        # faint 30-min gridlines
        first = ws - (ws % 1800)
        if first < ws:
            first += 1800
        t = first
        p.setPen(QPen(_tint(theme.WHITE, 10), 1))
        while t <= ws + TOTAL_MIN * 60:
            x = int(g._x_for(t))
            if clip.left() - 1 <= x <= clip.right() + 1:
                p.drawLine(x, clip.top(), x, clip.bottom() + 1)
            t += 1800

        # The now-line runs BEHIND the (opaque) programme cards: it shows in
        # the gutters and row gaps and never strikes through an on-air title.
        # Only the ruler dot is painted on top, after the rows.
        nx = g._x_for(now)
        now_visible = 0 <= nx <= width and clip.left() - 12 <= nx <= clip.right() + 12
        if now_visible:
            # Soft glow behind the crisp line (QSS has no box-shadow; a wide
            # translucent stroke, design: 0 0 10px rgba(255,77,109,.7)).
            p.setPen(QPen(_tint(theme.LIVE, 50), 8))
            p.drawLine(int(nx), clip.top(), int(nx), clip.bottom() + 1)
            p.setPen(QPen(QColor(theme.LIVE), 2))
            p.drawLine(int(nx), clip.top(), int(nx), clip.bottom() + 1)

        pulse = 0.5 + 0.5 * math.sin(time.monotonic() * 4.2)
        loading_visible = False
        # Card fills are pre-blended onto the row background (opaque), so
        # the line underneath stays hidden. A hovered row has its own set.
        fills = g._card_fills(False)
        air_line = _tint(theme.ACCENT, 128)
        hover_line = _tint(theme.ACCENT_HI, 170)
        rest_line = _tint(theme.WHITE, 18)
        hi, body, dim = QColor(theme.TEXT_HI), QColor(theme.TEXT), QColor(theme.TEXT_FAINT)
        accent_hi = QColor(theme.ACCENT_HI)
        for i in _row_span(clip, len(g._channels)):
            ch = g._channels[i]
            y = i * ROW_STRIDE
            row_fills = fills
            if i == g._hover_row:
                p.fillRect(QRectF(clip.left(), y, clip.width(), ROW_H), _tint(theme.WHITE, 6))
                row_fills = g._card_fills(True)
            card, past_fill, air_fill, air_prog, none_fill = row_fills
            progs = g._programmes.get(ch.id)
            if progs is None and g._is_stale(ch.id):
                progs = []
            if progs is None:
                loading_visible = True
                self._paint_skeleton(p, y, width, clip, pulse)
                continue
            if not progs:
                self._paint_no_data(p, y, width, clip, none_fill)
                continue
            for prog in progs:
                x1 = g._x_for(prog.start)
                x2 = g._x_for(prog.end)
                if x2 <= clip.left() or x1 >= clip.right() + 1 or x2 <= 0 or x1 >= width:
                    continue
                x1c = max(0.0, x1)
                rect = QRectF(x1c + 2, y + 4, max(6.0, (x2 - x1c) - 4), _BLOCK_H)
                path = QPainterPath()
                path.addRoundedRect(rect, 9, 9)
                on_air = prog.start <= now < prog.end
                past = prog.end <= now
                p.fillPath(path, air_fill if on_air else (past_fill if past else card))
                if on_air:
                    p.save()
                    p.setClipPath(path)
                    p.fillRect(
                        QRectF(rect.x(), rect.y(), max(0.0, g._x_for(now) - rect.x()), _BLOCK_H),
                        air_prog,
                    )
                    p.restore()
                hovered = prog is self._hover_prog
                p.setPen(QPen(
                    hover_line if hovered else (air_line if on_air else rest_line), 1
                ))
                p.drawPath(path)
                if rect.width() < 34:
                    continue  # a sliver: no room for text
                p.save()
                p.setClipRect(rect.adjusted(1, 1, -1, -1))
                p.setPen(hi if on_air or hovered else (dim if past else body))
                p.setFont(f.title)
                p.drawText(
                    int(rect.x()) + 11, int(rect.y()) + 22,
                    f.title_fm.elidedText(
                        g._prog_title(prog), Qt.TextElideMode.ElideRight, int(rect.width()) - 22
                    ),
                )
                p.setPen(accent_hi if on_air else dim)
                p.setFont(f.time)
                p.drawText(
                    int(rect.x()) + 11, int(rect.y()) + 41,
                    f"{_hhmm(prog.start)} – {_hhmm(prog.end)}",
                )
                p.restore()

        if now_visible and clip.top() <= 16:
            # the dot (radial-gradient halo) caps the line, over the cards
            halo = QRadialGradient(QPointF(nx, 4), 11)
            halo.setColorAt(0.0, _tint(theme.LIVE, 140))
            halo.setColorAt(1.0, _tint(theme.LIVE, 0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(halo))
            p.drawEllipse(QPointF(nx, 4), 11, 11)
            p.setBrush(QColor(theme.LIVE))
            p.drawEllipse(QPointF(nx, 4), 6, 6)
        p.end()
        g._set_pulsing(loading_visible)

    def _paint_skeleton(self, p: QPainter, y: int, width: int, clip: QRect, pulse: float) -> None:
        """Loading row: placeholder blocks (the on-air one ends a little past
        now, then 30-min slots) with shimmering title/time bars."""
        g = self._g
        now = time.time()
        slot = 1800
        edges = [0.0]
        t = (int(now) // slot + 1) * slot
        while g._x_for(t) < width:
            edges.append(g._x_for(t))
            t += slot
        edges.append(float(width))
        block = _tint(theme.CARD, int(120 + 60 * pulse))
        bar = _tint(theme.WHITE, int(10 + 12 * pulse))
        for x1, x2 in zip(edges, edges[1:]):
            if x2 <= clip.left() or x1 >= clip.right() + 1 or x2 - x1 < 12:
                continue
            rect = QRectF(x1 + 2, y + 4, (x2 - x1) - 4, _BLOCK_H)
            path = QPainterPath()
            path.addRoundedRect(rect, 9, 9)
            p.fillPath(path, block)
            bw = min(rect.width() - 22, 150)
            if bw > 16:
                p.fillRect(QRectF(rect.x() + 11, rect.y() + 13, bw, 9), bar)
                p.fillRect(QRectF(rect.x() + 11, rect.y() + 33, min(bw, 78), 7), bar)

    def _paint_no_data(self, p: QPainter, y: int, width: int, clip: QRect, fill: QColor) -> None:
        """Channel without guide data: one quiet full-width block whose label
        stays in view however far the timeline is scrolled."""
        rect = QRectF(2, y + 4, width - 4, _BLOCK_H)
        path = QPainterPath()
        path.addRoundedRect(rect, 9, 9)
        p.fillPath(path, fill)
        pen = QPen(_tint(theme.WHITE, 22), 1, Qt.PenStyle.DashLine)
        p.setPen(pen)
        p.drawPath(path)
        p.setPen(QColor(theme.TEXT_FAINT))
        p.setFont(self._g._fonts.note)
        x = max(int(rect.x()) + 14, clip.left() + 14)
        p.drawText(x, int(rect.y()) + _BLOCK_H // 2 + 4, "No guide data for this channel")


class _PillButton(QFrame):
    """A QSS-styled frame that clicks on a left release inside it (a
    QPushButton can't lay out mixed body/mono labels). Exposes ``down``."""

    clicked = Signal()

    def __init__(self, object_name: str) -> None:
        super().__init__()
        self.setObjectName(object_name)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self._pressed = False

    def _set_down(self, down: bool) -> None:
        if bool(self.property("down")) != down:
            self.setProperty("down", down)
            self.style().unpolish(self)
            self.style().polish(self)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = True
            self._set_down(True)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        fire = (
            self._pressed and event.button() == Qt.MouseButton.LeftButton
            and self.rect().contains(event.position().toPoint())
        )
        self._pressed = False
        self._set_down(False)
        if fire:
            self.clicked.emit()

    def changeEvent(self, event) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() == QEvent.Type.EnabledChange:
            self.setCursor(
                Qt.CursorShape.PointingHandCursor if self.isEnabled()
                else Qt.CursorShape.ArrowCursor
            )
            for w in (self, *self.findChildren(QLabel)):
                w.style().unpolish(w)
                w.style().polish(w)


class _DetailCard(QFrame):
    """Programme detail popover (future / past programmes)."""

    watch = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setObjectName("EpgPopup")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedWidth(340)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(6)
        self._channel = QLabel("")
        self._channel.setObjectName("EpgPopupChannel")
        self._channel.setFont(theme.mono(10, QFont.Weight.Bold))
        theme.track(self._channel, 1)
        self._title = QLabel("")
        self._title.setObjectName("EpgPopupTitle")
        self._title.setWordWrap(True)
        self._time = QLabel("")
        self._time.setObjectName("EpgPopupTime")
        self._time.setFont(theme.mono(11, QFont.Weight.Medium))
        self._when = QLabel("")
        self._when.setObjectName("EpgPopupWhen")
        self._when.setFont(theme.mono(10, QFont.Weight.Bold))
        self._desc = QLabel("")
        self._desc.setObjectName("EpgPopupDesc")
        self._desc.setWordWrap(True)
        self._btn = QPushButton("  Watch channel")
        self._btn.setObjectName("EpgPopupWatch")
        self._btn.setIcon(nav_icon("live", theme.WHITE, 14))
        self._btn.setIconSize(QSize(14, 14))
        self._btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._btn.clicked.connect(self.watch)
        lay.addWidget(self._channel)
        lay.addWidget(self._title)
        lay.addWidget(self._time)
        lay.addWidget(self._when)
        lay.addWidget(self._desc)
        lay.addSpacing(6)
        lay.addWidget(self._btn, 0, Qt.AlignmentFlag.AlignLeft)

    def show_for(self, channel: str, prog, pos: QPoint) -> None:
        self._channel.setText(channel.upper())
        self._title.setText(clean_name(prog.title) or "Untitled")
        mins = max(0, int((prog.end - prog.start) // 60))
        now = time.time()
        if prog.end <= now:
            when = "Ended"
        else:
            left = int((prog.start - now) // 60)
            when = (
                f"Starts in {left // 60}h {left % 60:02d}m" if left >= 60
                else f"Starts in {max(1, left)} min"
            )
        self._time.setText(f"{_hhmm(prog.start)} – {_hhmm(prog.end)}  ·  {mins} min")
        self._when.setText(when.upper())
        desc = clean_name(getattr(prog, "description", "") or "")
        self._desc.setText(desc)
        self._desc.setVisible(bool(desc))
        self.adjustSize()
        screen = self.screen().availableGeometry() if self.screen() else None
        x, y = pos.x() + 12, pos.y() + 12
        if screen is not None:
            x = min(x, screen.right() - self.width() - 8)
            y = min(y, screen.bottom() - self.height() - 8)
        self.move(x, y)
        self.show()


class EpgGuide(QWidget):
    channel_chosen = Signal(object)  # Stream
    epg_requested = Signal(int)      # stream_id (lazy, viewport-only)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("DashContent")
        self._fonts = _Fonts()
        self._channels: list = []
        self._names: list[str] = []
        self._programmes: dict[int, list] = {}
        self._requested: dict[int, float] = {}   # stream_id -> request time
        self._ppm = PX_PER_MIN
        self._window_start = _window_start()
        self._hover_row = -1
        self._current_id: int | None = None
        self._details: _DetailCard | None = None
        self._details_row = -1
        self._fills_cache: dict[tuple, tuple[QColor, ...]] = {}
        # small channel logos from the host (set_logo_source): lookup(url)
        # -> cached pixmap or None, request(url) -> fetch it (visible rows)
        self._logo_lookup = None
        self._logo_request = None

        self._ruler = _RulerCanvas(self)
        self._column = _ColumnCanvas(self)
        self._grid = _GridCanvas(self)

        self._ruler_sa = _frozen_scroll(self._ruler)
        self._ruler_sa.setFixedHeight(RULER_H)
        self._col_sa = _frozen_scroll(self._column)
        self._col_sa.setFixedWidth(COL_W)
        self._grid_sa = QScrollArea()
        self._grid_sa.setObjectName("EpgScroll")
        self._grid_sa.setWidgetResizable(False)
        self._grid_sa.setFrameShape(QScrollArea.Shape.NoFrame)
        self._grid_sa.setWidget(self._grid)
        self._grid_sa.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # layout only, never a Tab stop
        self._grid_sa.viewport().installEventFilter(self)
        # Wheel notches glide. A wheel over the channel column is handed to
        # the grid (eventFilter), so ONE controller drives both panes.
        motion.install_smooth_scroll(self._grid_sa)
        self._col_sa.viewport().installEventFilter(self)

        corner = QLabel("CHANNEL")
        corner.setObjectName("EpgCorner")
        corner.setFixedSize(COL_W, RULER_H)
        corner.setAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)

        # ---- page header: title + date/count subtitle, a filter chip, and a
        # caret-left / Now / caret-right trio. The provider's EPG has no
        # date-scoped query, so the carets page the ~3.5h window by an hour
        # and "Now" jumps back to the on-air slot (disabled when the whole
        # window already fits). ---- #
        self._title = QLabel("TV Guide")
        self._title.setObjectName("EpgTitle")
        theme.track(self._title, -0.4)
        self._subtitle = QLabel("")
        self._subtitle.setObjectName("EpgSubtitle")
        head_text = QVBoxLayout()
        head_text.setContentsMargins(0, 0, 0, 0)
        head_text.setSpacing(2)
        head_text.addWidget(self._title)
        head_text.addWidget(self._subtitle)

        filter_chip = QFrame()
        filter_chip.setObjectName("EpgFilterChip")
        filter_chip.setFixedHeight(34)
        filter_chip.setToolTip("Channels from the list you're browsing in Live TV")
        fc_row = QHBoxLayout(filter_chip)
        fc_row.setContentsMargins(13, 0, 13, 0)
        fc_row.setSpacing(7)
        fc_icon = QLabel()
        fc_icon.setPixmap(nav_icon("funnel", theme.TEXT_DIM, 14).pixmap(14, 14))
        fc_label = QLabel("All channels")
        fc_label.setObjectName("EpgFilterChipText")
        fc_row.addWidget(fc_icon)
        fc_row.addWidget(fc_label)

        self._now_pill = _PillButton("EpgNowBtn")
        self._now_pill.setFixedHeight(34)
        self._now_pill.setToolTip("Jump to what's on now")
        self._now_pill.clicked.connect(self._scroll_to_now)
        now_row = QHBoxLayout(self._now_pill)
        now_row.setContentsMargins(14, 0, 14, 0)
        now_row.setSpacing(6)
        self._now_label = QLabel("Now")
        self._now_label.setObjectName("EpgNowLabel")
        self._now_time = QLabel("--:--")
        self._now_time.setObjectName("EpgNowTime")
        self._now_time.setFont(theme.mono(11))
        now_row.addWidget(self._now_label)
        now_row.addWidget(self._now_time)
        self._day_prev = self._nav_btn("chevron_left", "Earlier")
        self._day_prev.clicked.connect(lambda: self._page(-1))
        self._day_next = self._nav_btn("chevron", "Later")
        self._day_next.clicked.connect(lambda: self._page(1))
        day_nav = QHBoxLayout()
        day_nav.setSpacing(5)
        day_nav.addWidget(self._day_prev)
        day_nav.addWidget(self._now_pill)
        day_nav.addWidget(self._day_next)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 18)
        header.setSpacing(8)
        header.addLayout(head_text)
        header.addStretch(1)
        header.addWidget(filter_chip, 0, Qt.AlignmentFlag.AlignVCenter)
        header.addLayout(day_nav)

        # empty state (no channels yet) shown in place of the grid body
        self._empty = QLabel("Loading channels…")
        self._empty.setObjectName("EpgEmpty")
        self._empty.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._body = QWidget()
        grid = QGridLayout(self._body)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(0)
        grid.addWidget(corner, 0, 0)
        grid.addWidget(self._ruler_sa, 0, 1)
        grid.addWidget(self._col_sa, 1, 0)
        grid.addWidget(self._grid_sa, 1, 1)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(theme.PAGE_GUTTER, theme.PAGE_TOP, theme.PAGE_GUTTER, 0)
        outer.setSpacing(0)
        outer.addLayout(header)
        outer.addWidget(self._body, 1)
        outer.addWidget(self._empty, 1)
        self._body.hide()
        self._refresh_header()

        # Frozen panes follow the grid AND drive it back.
        hbar = self._grid_sa.horizontalScrollBar()
        rbar = self._ruler_sa.horizontalScrollBar()
        hbar.valueChanged.connect(rbar.setValue)
        rbar.valueChanged.connect(hbar.setValue)
        hbar.rangeChanged.connect(lambda *_: self._sync_nav())
        hbar.valueChanged.connect(lambda *_: self._sync_nav())
        vbar = self._grid_sa.verticalScrollBar()
        cbar = self._col_sa.verticalScrollBar()
        vbar.valueChanged.connect(cbar.setValue)
        cbar.valueChanged.connect(vbar.setValue)
        vbar.valueChanged.connect(self._request_visible)

        self._tick = QTimer(self)
        self._tick.setInterval(30000)
        self._tick.timeout.connect(self._on_tick)
        self._pulse = QTimer(self)
        self._pulse.setInterval(_PULSE_MS)
        self._pulse.timeout.connect(self._grid.update)

    def _nav_btn(self, icon: str, tip: str) -> QPushButton:
        b = QPushButton()
        b.setObjectName("EpgNavBtn")
        b.setIcon(nav_icon(icon, theme.TEXT_DIM, 14))
        b.setIconSize(QSize(14, 14))
        b.setFixedSize(34, 34)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setToolTip(tip)
        return b

    # -- geometry ------------------------------------------------------- #
    def _x_for(self, ts: float) -> float:
        return (ts - self._window_start) / 60 * self._ppm

    def _row_rect(self, row: int, width: int) -> QRect:
        return QRect(0, row * ROW_STRIDE, width, ROW_H)

    def _card_fills(self, hovered: bool) -> tuple[QColor, ...]:
        """Opaque programme-card fills (upcoming, past, on-air, on-air
        elapsed, no-data) pre-blended onto the row background — plain or
        hovered. Cached per accent (the accent can change at runtime)."""
        key = (theme.APP_BG, theme.CARD, theme.ACCENT, hovered)
        fills = self._fills_cache.get(key)
        if fills is None:
            base = _over(theme.APP_BG, theme.WHITE, 6) if hovered else QColor(theme.APP_BG)
            air = _over(base, theme.ACCENT, 46)
            fills = (
                QColor(theme.CARD),
                _over(base, theme.CARD, 150),
                air,
                _over(air, theme.ACCENT, 64),  # elapsed part: the in-card "now" cue
                _over(base, theme.CARD, 90),
            )
            self._fills_cache[key] = fills
        return fills

    def _relayout(self) -> None:
        """Size the canvases: the timeline widens to fill the pane (never
        narrower than PX_PER_MIN), and each frozen pane is padded by the
        grid's scrollbar thickness so both scroll to the same maximum."""
        vw = self._grid_sa.viewport().width()
        if vw >= _TIMELINE_W:
            self._ppm, tw = vw / TOTAL_MIN, vw  # exactly fills: no 1px scroll
        else:
            self._ppm, tw = PX_PER_MIN, _TIMELINE_W
        rows_h = max(1, len(self._channels)) * ROW_STRIDE - ROW_GAP
        pad_w = max(0, self._grid_sa.width() - vw)
        pad_h = max(0, self._grid_sa.height() - self._grid_sa.viewport().height())
        if self._grid.size() != QSize(tw, rows_h):
            self._grid.setFixedSize(tw, rows_h)
        self._ruler.setFixedSize(tw + pad_w, RULER_H)
        self._column.setFixedSize(COL_W, rows_h + pad_h)
        self._ruler.update()
        self._grid.update()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._relayout()

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.Wheel and obj is self._col_sa.viewport():
            QApplication.sendEvent(self._grid_sa.viewport(), event)
            return True
        if obj is self._grid_sa.viewport() and event.type() == QEvent.Type.Resize:
            QTimer.singleShot(0, self._relayout)
            if self.isVisible():  # a taller viewport reveals unrequested rows
                QTimer.singleShot(0, self._request_visible)
        return super().eventFilter(obj, event)

    # -- header -------------------------------------------------------- #
    def _refresh_header(self) -> None:
        now = datetime.datetime.now()
        date = now.strftime("%A, %d %B")
        count = len(self._channels)
        chans = f"showing {count} channel{'s' if count != 1 else ''}" if count else ""
        self._subtitle.setText(f"{date} · {chans}" if chans else date)
        self._now_time.setText(now.strftime("%H:%M"))

    def _sync_nav(self) -> None:
        bar = self._grid_sa.horizontalScrollBar()
        scrollable = bar.maximum() > 0
        self._day_prev.setEnabled(scrollable and bar.value() > 0)
        self._day_next.setEnabled(scrollable and bar.value() < bar.maximum())
        self._now_pill.setEnabled(scrollable)

    def _page(self, step: int) -> None:
        bar = self._grid_sa.horizontalScrollBar()
        bar.setValue(bar.value() + int(step * 60 * self._ppm))

    def _scroll_to_now(self) -> None:
        # on-air slot a little in from the left edge
        x = self._x_for(time.time()) - 20 * self._ppm
        self._grid_sa.horizontalScrollBar().setValue(max(0, int(x)))

    # -- data ---------------------------------------------------------- #
    def set_channels(self, channels) -> None:
        channels = list(channels)
        same = [getattr(c, "id", None) for c in channels] == [c.id for c in self._channels]
        self._channels = channels
        self._names = [clean_name(c.name) for c in channels]
        self._window_start = _window_start()
        # keep guide data for channels still listed (reopening the guide
        # doesn't refetch everything); drop the rest, plus empty results
        # (a failed or blank fetch) so reopening the guide retries them
        keep = {c.id for c in channels}
        self._programmes = {k: v for k, v in self._programmes.items() if k in keep and v}
        self._requested = {k: v for k, v in self._requested.items() if k in self._programmes}
        self._hover_row = -1
        self._close_details()
        self._body.setVisible(bool(channels))
        self._empty.setVisible(not channels)
        self._relayout()
        self._refresh_header()
        self._column.update()
        if not same:
            self._grid_sa.verticalScrollBar().setValue(0)
        QTimer.singleShot(0, self._request_visible)

    def set_programmes(self, stream_id: int, programmes) -> None:
        self._programmes[stream_id] = sorted(programmes, key=lambda pr: pr.start)
        self._requested.setdefault(stream_id, time.time())
        for row, ch in enumerate(self._channels):
            if ch.id == stream_id:
                self._grid.update(self._row_rect(row, self._grid.width()))
                self._column.update(self._row_rect(row, COL_W))
                break

    def set_logo_source(self, lookup, request) -> None:
        """Real logos for the channel column: ``lookup(url)`` returns the
        host's cached pixmap or None; ``request(url)`` fetches it — asked
        only for rows on screen; ``logo_arrived(url)`` repaints them."""
        self._logo_lookup, self._logo_request = lookup, request

    def _logo_for(self, channel):
        icon = getattr(channel, "icon", None)
        if not icon or self._logo_lookup is None:
            return None
        return self._logo_lookup(icon)

    def logo_arrived(self, url: str) -> None:
        for row in self._visible_rows():
            if getattr(self._channels[row], "icon", None) == url:
                self._column.update(self._row_rect(row, COL_W))

    def _visible_rows(self) -> range:
        if not self._channels:
            return range(0)
        top = self._grid_sa.verticalScrollBar().value()
        height = self._grid_sa.viewport().height()
        first = max(0, top // ROW_STRIDE)
        last = min(len(self._channels) - 1, (top + height) // ROW_STRIDE + 1)
        return range(first, last + 1)

    def set_current(self, stream_id: int | None) -> None:
        """Highlight the channel that is playing (accent row + rail)."""
        if stream_id != self._current_id:
            self._current_id = stream_id
            self._column.update()

    def _prog_title(self, prog) -> str:
        return clean_name(prog.title) or "Untitled"  # clean_name is lru_cached

    def _now_title(self, stream_id: int) -> str:
        now = time.time()
        for prog in self._programmes.get(stream_id) or ():
            if prog.start <= now < prog.end:
                return self._prog_title(prog)
        return ""

    def _is_stale(self, stream_id: int) -> bool:
        t = self._requested.get(stream_id)
        return t is not None and time.time() - t > _STALE_S

    # -- interaction --------------------------------------------------- #
    def _tune_row(self, row: int) -> None:
        if 0 <= row < len(self._channels):
            self.channel_chosen.emit(self._channels[row])

    def _set_hover(self, row: int) -> None:
        if row == self._hover_row:
            return
        for r in (self._hover_row, row):
            if r >= 0:
                self._grid.update(self._row_rect(r, self._grid.width()))
                self._column.update(self._row_rect(r, COL_W))
        self._hover_row = row

    def _show_details(self, row: int, prog, global_pos: QPoint) -> None:
        if self._details is None:
            self._details = _DetailCard(self)
            self._details.watch.connect(self._on_details_watch)
        self._details_row = row
        self._details.show_for(self._names[row], prog, global_pos)

    def _close_details(self) -> None:
        if self._details is not None and self._details.isVisible():
            self._details.hide()

    def _on_details_watch(self) -> None:
        self._close_details()
        self._tune_row(self._details_row)

    def _set_pulsing(self, on: bool) -> None:
        if on and self.isVisible():
            if not self._pulse.isActive():
                self._pulse.start()
        elif self._pulse.isActive():
            self._pulse.stop()

    def _request_visible(self) -> None:
        """EPG (and logos) for the rows on screen only."""
        now = time.time()
        for i in self._visible_rows():
            ch = self._channels[i]
            if ch.id not in self._requested:
                self._requested[ch.id] = now
                self.epg_requested.emit(ch.id)
            icon = getattr(ch, "icon", None)
            if icon and self._logo_request is not None and self._logo_lookup(icon) is None:
                self._logo_request(icon)  # the host drops repeats / known failures

    def _on_tick(self) -> None:
        # roll the window forward once "now" drifts past its back margin
        ws = _window_start()
        if ws != self._window_start:
            self._window_start = ws
        self._refresh_header()
        self._grid.update()
        self._ruler.update()
        self._column.update()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._tick.start()
        self._on_tick()
        QTimer.singleShot(0, self._relayout)
        QTimer.singleShot(0, self._request_visible)

    def hideEvent(self, event) -> None:  # noqa: N802
        super().hideEvent(event)
        self._tick.stop()
        self._pulse.stop()
        self._close_details()


def _window_start() -> int:
    """Left edge of the timeline: BACK_MIN before now, floored to the half
    hour so the first slot is whole (no clipped 'sliver' block)."""
    return (int(time.time()) - BACK_MIN * 60) // 1800 * 1800


def _hhmm(ts: int) -> str:
    try:
        return datetime.datetime.fromtimestamp(ts).strftime("%H:%M")
    except (ValueError, OSError, OverflowError):
        return ""


def _prog_tooltip(prog) -> str:
    title = clean_name(prog.title) or "Untitled"
    desc = clean_name(getattr(prog, "description", "") or "")
    if len(desc) > 220:
        desc = desc[:219] + "…"
    head = f"<b>{_esc(title)}</b><br>{_hhmm(prog.start)} – {_hhmm(prog.end)}"
    return head + (f"<br><br>{_esc(desc)}" if desc else "")


def _esc(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _frozen_scroll(widget: QWidget) -> QScrollArea:
    sa = QScrollArea()
    sa.setObjectName("EpgScroll")
    sa.setWidgetResizable(False)
    sa.setFrameShape(QScrollArea.Shape.NoFrame)
    sa.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    sa.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    sa.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    sa.setWidget(widget)
    return sa
