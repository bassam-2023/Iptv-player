"""TV Guide / EPG grid.

A frozen-pane timeline: a sticky 30-minute time ruler (top), a frozen channel
column (left), and a scrolling programme grid with an on-air highlight + a red
"now" line. The three panes share scrollbars. Programme rows are custom-painted
(not one QFrame per block) so a long channel list stays cheap.

Pure UI: it emits ``channel_chosen`` (tune) and ``epg_requested(stream_id)``
(lazy, viewport-only); the main window does the read-only EPG fetch.
"""

from __future__ import annotations

import datetime
import time

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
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
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from . import theme
from .icons import nav_icon, paint_hue_block
from .textfmt import clean_name, hue_for, initials

PX_PER_MIN = 5.5
COL_W = 222
ROW_H = 66
ROW_GAP = 8
ROW_STRIDE = ROW_H + ROW_GAP
RULER_H = 34
BACK_MIN = 30
FWD_MIN = 180
TOTAL_MIN = BACK_MIN + FWD_MIN
_TIMELINE_W = int(TOTAL_MIN * PX_PER_MIN)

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


def _name_font() -> QFont:
    """Channel name in the frozen column — design: weight 600 size 13px."""
    f = QFont(theme.UI_FONT, 13)
    f.setWeight(QFont.Weight.DemiBold)
    return f


def _title_font() -> QFont:
    """Programme block title — design: weight 600 size 12.5px."""
    f = QFont(theme.UI_FONT)
    f.setPointSizeF(12.5)
    f.setWeight(QFont.Weight.DemiBold)
    return f


def _sub_font() -> QFont:
    f = QFont(theme.UI_FONT, 10)
    f.setWeight(QFont.Weight.Medium)
    return f


class _RulerCanvas(QWidget):
    def __init__(self, guide: "EpgGuide") -> None:
        super().__init__()
        self._g = guide
        self.setObjectName("EpgRuler")
        self.setFixedSize(_TIMELINE_W, RULER_H)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(theme.SURFACE))
        p.setFont(theme.mono(11, QFont.Weight.DemiBold))
        ws = self._g._window_start
        first = ws - (ws % 1800)
        if first < ws:
            first += 1800
        t = first
        while t <= ws + TOTAL_MIN * 60:
            x = (t - ws) / 60 * PX_PER_MIN
            p.setPen(QPen(_tint(theme.WHITE, 30), 1))
            p.drawLine(int(x), 8, int(x), RULER_H)
            p.setPen(QColor(theme.TEXT_DIM))
            p.setFont(theme.mono(11, QFont.Weight.DemiBold))
            p.drawText(int(x) + 5, RULER_H - 10, _hhmm(t))
            t += 1800
        # 1px bottom border, continuing the "Channel" corner cell's border
        # across the whole ruler (design: rgba(255,255,255,.08)).
        p.setPen(QPen(_tint(theme.WHITE, 20), 1))
        p.drawLine(0, RULER_H - 1, self.width(), RULER_H - 1)
        p.end()


class _ColumnCanvas(QWidget):
    def __init__(self, guide: "EpgGuide") -> None:
        super().__init__()
        self._g = guide
        self.setObjectName("EpgChannelCol")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedWidth(COL_W)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self._g._tune_row(int(event.position().y() // ROW_STRIDE))

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(self.rect(), QColor(theme.SURFACE))
        name_font = _name_font()
        fm = QFontMetrics(name_font)
        num_font = theme.mono(11, QFont.Weight.DemiBold)
        for i, ch in enumerate(self._g._channels):
            y = i * ROW_STRIDE
            bs = _COL_LOGO
            by = y + (ROW_H - bs) // 2
            if ch.num:
                p.setPen(QColor(theme.TEXT_FAINT))
                p.setFont(num_font)
                p.drawText(
                    QRectF(0, y, _COL_NUM_W, ROW_H),
                    int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
                    str(ch.num),
                )
            block = QRectF(_COL_NUM_W + _COL_GAP, by, bs, bs)
            path = QPainterPath()
            # design's shared logo() helper uses a fixed 12px radius regardless
            # of tile size (not proportional to the 38px box) -- matches the
            # channel-tile/search-row logos elsewhere, not the 9px used by the
            # unrelated programme blocks below.
            path.addRoundedRect(block, 12, 12)
            p.save()
            p.setClipPath(path)
            paint_hue_block(p, block, block, hue_for(ch.name), initials(ch.name), 13)
            p.restore()
            p.setPen(QColor(theme.TEXT_HI))
            p.setFont(name_font)
            name = fm.elidedText(
                clean_name(ch.name),
                Qt.TextElideMode.ElideRight,
                COL_W - _COL_TEXT_X - _COL_PAD_R,
            )
            p.drawText(_COL_TEXT_X, y + 28, name)
            p.setPen(QColor(theme.TEXT_FAINT))
            p.setFont(_sub_font())
            p.drawText(_COL_TEXT_X, y + 45, "Live")
        p.end()


class _GridCanvas(QWidget):
    def __init__(self, guide: "EpgGuide") -> None:
        super().__init__()
        self._g = guide
        self.setObjectName("EpgGrid")
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self._g._tune_row(int(event.position().y() // ROW_STRIDE))

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(self.rect(), QColor(theme.APP_BG))
        ws = self._g._window_start
        now = int(time.time())
        title_font = _title_font()
        fm = QFontMetrics(title_font)

        def x_for(ts: int) -> float:
            return (ts - ws) / 60 * PX_PER_MIN

        # faint 30-min gridlines
        first = ws - (ws % 1800)
        if first < ws:
            first += 1800
        t = first
        p.setPen(QPen(_tint(theme.WHITE, 10), 1))
        while t <= ws + TOTAL_MIN * 60:
            x = int(x_for(t))
            p.drawLine(x, 0, x, self.height())
            t += 1800

        for i, ch in enumerate(self._g._channels):
            y = i * ROW_STRIDE
            progs = self._g._programmes.get(ch.id)
            if progs is None:
                continue
            if not progs:
                p.setPen(QColor(theme.TEXT_FAINT))
                p.setFont(theme.mono(10))
                p.drawText(12, y + ROW_H // 2 + 4, "No guide data")
                continue
            for prog in progs:
                x1 = x_for(prog.start)
                x2 = x_for(prog.end)
                if x2 <= 0 or x1 >= self.width():
                    continue
                x1c = max(0.0, x1)
                # 58px-tall block centred in the 66px row (design: height 58,
                # padding 9px 11px).
                rect = QRectF(x1c + 2, y + 4, max(10.0, (x2 - x1c) - 4), 58)
                path = QPainterPath()
                path.addRoundedRect(rect, 9, 9)
                on_air = prog.start <= now < prog.end
                p.fillPath(path, _tint(theme.ACCENT, 46) if on_air else QColor(theme.CARD))
                if on_air:
                    p.save()
                    p.setClipPath(path)
                    fill_w = x_for(now) - (x1c + 2)
                    p.fillRect(
                        QRectF(x1c + 2, y + 4, max(0.0, fill_w), 58),
                        _tint(theme.ACCENT, 41),
                    )
                    p.restore()
                p.setPen(
                    QPen(_tint(theme.ACCENT, 128) if on_air else _tint(theme.WHITE, 18), 1)
                )
                p.drawPath(path)
                p.save()
                p.setClipRect(rect)
                p.setPen(QColor(theme.TEXT_HI) if on_air else QColor(theme.TEXT))
                p.setFont(title_font)
                title = fm.elidedText(
                    clean_name(prog.title),
                    Qt.TextElideMode.ElideRight,
                    int(rect.width()) - 22,
                )
                p.drawText(int(rect.x()) + 11, int(rect.y()) + 20, title)
                p.setPen(QColor(theme.ACCENT_HI) if on_air else QColor(theme.TEXT_FAINT))
                p.setFont(theme.mono(10, QFont.Weight.Medium))
                p.drawText(
                    int(rect.x()) + 11,
                    int(rect.y()) + 39,
                    f"{_hhmm(prog.start)} – {_hhmm(prog.end)}",
                )
                p.restore()

        nx = x_for(now)
        if 0 <= nx <= self.width():
            # Soft glow behind the crisp now-line + dot (QSS has no
            # box-shadow; approximate with a wide translucent stroke and a
            # radial-gradient halo, design: 0 0 10px rgba(255,77,109,.7)).
            glow_pen = QPen(_tint(theme.LIVE, 50), 8)
            p.setPen(glow_pen)
            p.drawLine(int(nx), 0, int(nx), self.height())
            p.setPen(QPen(QColor(theme.LIVE), 2))
            p.drawLine(int(nx), 0, int(nx), self.height())
            halo = QRadialGradient(QPointF(nx, 4), 11)
            halo.setColorAt(0.0, _tint(theme.LIVE, 140))
            halo.setColorAt(1.0, _tint(theme.LIVE, 0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(halo))
            p.drawEllipse(QPointF(nx, 4), 11, 11)
            p.setBrush(QColor(theme.LIVE))
            p.drawEllipse(QPointF(nx, 4), 6, 6)
        p.end()


class EpgGuide(QWidget):
    channel_chosen = Signal(object)  # Stream
    epg_requested = Signal(int)      # stream_id (lazy, viewport-only)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("DashContent")
        self._channels: list = []
        self._programmes: dict[int, list] = {}
        self._requested: set[int] = set()
        self._window_start = int(time.time()) - BACK_MIN * 60

        self._ruler = _RulerCanvas(self)
        self._column = _ColumnCanvas(self)
        self._grid = _GridCanvas(self)

        self._ruler_sa = _frozen_scroll(self._ruler, h_scroll=True)
        self._ruler_sa.setFixedHeight(RULER_H)
        self._col_sa = _frozen_scroll(self._column, v_scroll=True)
        self._col_sa.setFixedWidth(COL_W)
        self._grid_sa = QScrollArea()
        self._grid_sa.setObjectName("EpgScroll")
        self._grid_sa.setWidgetResizable(False)
        self._grid_sa.setFrameShape(QScrollArea.Shape.NoFrame)
        self._grid_sa.setWidget(self._grid)

        corner = QLabel("CHANNEL")
        corner.setObjectName("EpgCorner")
        corner.setFixedSize(COL_W, RULER_H)
        corner.setAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)

        # ---- page header: title + date/count subtitle, a filter chip, and a
        # caret-left/Now-pill/caret-right day-nav trio (visual only — this
        # provider's EPG API has no date-scoped query, so day nav has no real
        # data behind it; showing a different day's programmes here would be
        # actively misleading, not just incomplete, so the carets are present
        # to match the design but intentionally not wired to anything). ---- #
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

        filter_chip = QWidget()
        filter_chip.setObjectName("EpgFilterChip")
        fc_row = QHBoxLayout(filter_chip)
        fc_row.setContentsMargins(13, 8, 13, 8)
        fc_row.setSpacing(7)
        fc_icon = QLabel()
        fc_icon.setPixmap(nav_icon("funnel", theme.TEXT_DIM, 14).pixmap(14, 14))
        fc_label = QLabel("All channels")
        fc_label.setObjectName("EpgFilterChipText")
        fc_row.addWidget(fc_icon)
        fc_row.addWidget(fc_label)

        self._now_pill = QWidget()
        self._now_pill.setObjectName("EpgNowPill")
        now_row = QHBoxLayout(self._now_pill)
        now_row.setContentsMargins(14, 8, 14, 8)
        now_row.setSpacing(6)
        self._now_label = QLabel("Now")
        self._now_label.setObjectName("EpgNowLabel")
        self._now_time = QLabel("--:--")
        self._now_time.setObjectName("EpgNowTime")
        self._now_time.setFont(theme.mono(11))
        now_row.addWidget(self._now_label)
        now_row.addWidget(self._now_time)
        day_prev = QPushButton()
        day_prev.setObjectName("EpgNavBtn")
        day_prev.setIcon(nav_icon("chevron_left", theme.TEXT_DIM, 14))
        day_prev.setIconSize(QSize(14, 14))
        day_prev.setFixedSize(34, 34)
        day_prev.setCursor(Qt.CursorShape.PointingHandCursor)
        day_prev.setToolTip("This provider only returns the current guide window")
        day_next = QPushButton()
        day_next.setObjectName("EpgNavBtn")
        day_next.setIcon(nav_icon("chevron", theme.TEXT_DIM, 14))
        day_next.setIconSize(QSize(14, 14))
        day_next.setFixedSize(34, 34)
        day_next.setCursor(Qt.CursorShape.PointingHandCursor)
        day_next.setToolTip("This provider only returns the current guide window")
        day_nav = QHBoxLayout()
        day_nav.setSpacing(5)
        day_nav.addWidget(day_prev)
        day_nav.addWidget(self._now_pill)
        day_nav.addWidget(day_next)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 18)
        header.setSpacing(8)
        header.addLayout(head_text)
        header.addStretch(1)
        header.addWidget(filter_chip, 0, Qt.AlignmentFlag.AlignVCenter)
        header.addLayout(day_nav)

        body = QWidget()
        grid = QGridLayout(body)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(0)
        grid.addWidget(corner, 0, 0)
        grid.addWidget(self._ruler_sa, 0, 1)
        grid.addWidget(self._col_sa, 1, 0)
        grid.addWidget(self._grid_sa, 1, 1)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 24, 28, 0)
        outer.setSpacing(0)
        outer.addLayout(header)
        outer.addWidget(body, 1)
        self._refresh_header()

        hbar = self._grid_sa.horizontalScrollBar()
        hbar.valueChanged.connect(self._ruler_sa.horizontalScrollBar().setValue)
        vbar = self._grid_sa.verticalScrollBar()
        vbar.valueChanged.connect(self._col_sa.verticalScrollBar().setValue)
        vbar.valueChanged.connect(self._request_visible)

        self._tick = QTimer(self)
        self._tick.setInterval(30000)
        self._tick.timeout.connect(self._on_tick)
        self._tick.start()

    # -- header -------------------------------------------------------- #
    def _refresh_header(self) -> None:
        now = datetime.datetime.now()
        date = now.strftime("%A, %d %B")
        count = len(self._channels)
        chans = f"showing {count} channel{'s' if count != 1 else ''}" if count else ""
        self._subtitle.setText(f"{date} · {chans}" if chans else date)
        self._now_time.setText(now.strftime("%H:%M"))

    # -- data ---------------------------------------------------------- #
    def set_channels(self, channels) -> None:
        self._channels = list(channels)
        self._programmes = {}
        self._requested = set()
        self._window_start = int(time.time()) - BACK_MIN * 60
        rows_h = max(1, len(self._channels)) * ROW_STRIDE - ROW_GAP
        self._column.setFixedSize(COL_W, rows_h)
        self._grid.setFixedSize(_TIMELINE_W, rows_h)
        self._refresh_header()
        self._ruler.update()
        self._column.update()
        self._grid.update()
        QTimer.singleShot(0, self._request_visible)

    def set_programmes(self, stream_id: int, programmes) -> None:
        self._programmes[stream_id] = list(programmes)
        self._grid.update()

    # -- interaction --------------------------------------------------- #
    def _tune_row(self, row: int) -> None:
        if 0 <= row < len(self._channels):
            self.channel_chosen.emit(self._channels[row])

    def _request_visible(self) -> None:
        if not self._channels:
            return
        top = self._grid_sa.verticalScrollBar().value()
        height = self._grid_sa.viewport().height()
        first = max(0, top // ROW_STRIDE)
        last = min(len(self._channels) - 1, (top + height) // ROW_STRIDE + 1)
        for i in range(first, last + 1):
            sid = self._channels[i].id
            if sid not in self._requested:
                self._requested.add(sid)
                self.epg_requested.emit(sid)

    def _on_tick(self) -> None:
        self._refresh_header()
        self._grid.update()
        self._ruler.update()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        QTimer.singleShot(0, self._request_visible)


def _hhmm(ts: int) -> str:
    try:
        return datetime.datetime.fromtimestamp(ts).strftime("%H:%M")
    except (ValueError, OSError, OverflowError):
        return ""


def _frozen_scroll(widget: QWidget, h_scroll=False, v_scroll=False) -> QScrollArea:
    sa = QScrollArea()
    sa.setObjectName("EpgScroll")
    sa.setWidgetResizable(False)
    sa.setFrameShape(QScrollArea.Shape.NoFrame)
    sa.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    sa.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    sa.setWidget(widget)
    return sa
