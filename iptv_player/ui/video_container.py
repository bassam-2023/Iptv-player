"""Video area: the mpv GL widget plus composited overlay widgets.

Overlays are children of this container (siblings drawn on top of the
``QOpenGLWidget`` by Qt's compositor):

* :class:`OsdBar`        — bottom control strip (skip-to-previous/next channel,
                           pause, mute+volume, behind-live readout, Low
                           Latency toggle, Picture-in-Picture, fullscreen),
                           auto-hides on mouse inactivity.
* :class:`ChannelLabel`  — top transient channel name shown on zap.
* :class:`ReconnectOverlay` — centered "Reconnecting…" / "Channel unavailable".
* :class:`Toast`         — transient warning (e.g. software-decode fallback).

The in-video channel name shows the live **resolution** to its right (the
left-hand channel list keeps just the name). A 1s timer refreshes the resolution
and the "~Ns behind" live readout.

Picture-in-Picture is driven by the main window (it reparents/reflags the top
window); this container handles the PiP-mode drag-to-move and the aspect-locked
resize from any edge or corner.
"""

from __future__ import annotations

import logging
import sys

from PySide6.QtCore import QEvent, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QCursor,
    QFont,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPixmap,
)
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSlider,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from . import theme
from .icons import nav_icon, osd_icon, placeholder_pixmap
from .textfmt import clean_name

log = logging.getLogger(__name__)

_OSD_HIDE_MS = 3000
_STATS_INTERVAL_MS = 1000


class BufferBar(QWidget):
    """Thin reactive bar showing buffer health.

    Live TV has no seekable timeline, so instead of a (meaningless) seek bar this
    visualizes how full the demuxer cache is relative to the readahead target —
    a neon fill that grows as the buffer builds.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(3)
        self._frac = 0.0

    def set_fraction(self, fraction: float) -> None:
        fraction = max(0.0, min(1.0, float(fraction)))
        if abs(fraction - self._frac) > 0.01:
            self._frac = fraction
            self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        # Clip everything to a rounded pill so the strip's ends never render
        # as square black-looking stubs overhanging the OSD bar's rounded
        # corners (the bar has border-radius 16; this strip sits flush on top).
        radius = self.height() / 2
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(self.rect()), radius, radius)
        p.setClipPath(clip)
        p.fillRect(self.rect(), QColor(255, 255, 255, 31))
        width = int(self.width() * self._frac)
        if width > 0:
            grad = QLinearGradient(0, 0, max(1, self.width()), 0)
            grad.setColorAt(0.0, QColor(theme.ACCENT_DEEP))
            grad.setColorAt(1.0, QColor(theme.ACCENT_HI))
            p.fillRect(0, 0, width, self.height(), QBrush(grad))
        p.end()


class _SeekSlider(QSlider):
    """Timeline slider that jumps straight to the clicked position (a plain
    QSlider only *pages* toward a groove click, which feels broken in a video
    scrubber). Moving the value under the cursor before the default handling
    means the press then grabs the handle, so click-and-drag scrubs naturally."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.setObjectName("SeekSlider")

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.maximum() > self.minimum():
            self.setValue(
                QStyle.sliderValueFromPosition(
                    self.minimum(),
                    self.maximum(),
                    int(event.position().x()),
                    self.width(),
                )
            )
        super().mousePressEvent(event)


def _fmt_time(seconds: float | None) -> str:
    """``h:mm:ss`` (or ``m:ss`` under an hour) for the VOD position readout."""
    if seconds is None or seconds < 0:
        return "--:--"
    s = int(seconds)
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def _dot_icon(color: str, diameter: int = 7, canvas: int = 13) -> QIcon:
    """A small static filled-circle icon (Low Latency pill status dot). Plain
    geometry, not a Phosphor glyph, so — like the resize-grip's painted tick
    marks and theme.LiveDot — it's drawn inline rather than added to icons.py."""
    pm = QPixmap(canvas, canvas)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(color))
    off = (canvas - diameter) // 2
    p.drawEllipse(off, off, diameter, diameter)
    p.end()
    return QIcon(pm)


class OsdBar(QWidget):
    """Bottom control strip. Talks to the controller; reflects its state."""

    fullscreen_requested = Signal()
    pip_requested = Signal()
    skip_back_requested = Signal()
    skip_forward_requested = Signal()

    def __init__(self, controller, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("OsdBar")
        self._controller = controller
        self._channel_name = ""
        self.setStyleSheet(theme.OSD_STYLE)
        # Matches the design's `0 16px 40px rgba(0,0,0,.5)` box-shadow exactly.
        theme.add_shadow(self, blur=40, y=16, alpha=128)

        # Primary (play/pause) vs. secondary (pip/fullscreen) icon sizes —
        # matches the design's ctlBtn(ic, big): big=18px, secondary=15px. The
        # volume glyph is a bare (unboxed) icon in the design, drawn at its
        # own 17px size rather than a ctlBtn secondary size.
        self._osd_icon_size = QSize(18, 18)
        self._osd_icon_size_sm = QSize(15, 15)
        self._osd_icon_size_vol = QSize(17, 17)
        self._compact = False

        self.btn_pause = QPushButton(self)
        self.btn_pause.setObjectName("OsdPrimary")
        self.btn_pause.setIcon(osd_icon("pause"))
        self.btn_pause.setIconSize(self._osd_icon_size)
        self.btn_pause.setFixedSize(44, 44)
        self.btn_pause.setToolTip("Play/Pause (Space)")
        # Two skip pairs share the design's ctlBtn slot, one per mode
        # (set_live_mode toggles them):
        #  - VOD (btn_back/btn_fwd): ±10s seek — movies/episodes are seekable.
        #  - Live (btn_skip_back/btn_skip_forward): live TV has no seekable
        #    timeline, so these are previous/next-CHANNEL shortcuts mirroring
        #    the Up/Down zap hotkeys.
        self.btn_back = QPushButton(self)
        self.btn_back.setIcon(osd_icon("skip_back"))
        self.btn_back.setIconSize(self._osd_icon_size_sm)
        self.btn_back.setFixedSize(38, 38)
        self.btn_back.setToolTip("Back 10 seconds (←)")
        self.btn_fwd = QPushButton(self)
        self.btn_fwd.setIcon(osd_icon("skip_forward"))
        self.btn_fwd.setIconSize(self._osd_icon_size_sm)
        self.btn_fwd.setFixedSize(38, 38)
        self.btn_fwd.setToolTip("Forward 10 seconds (→)")

        self.btn_skip_back = QPushButton(self)
        self.btn_skip_back.setIcon(osd_icon("skip_back"))
        self.btn_skip_back.setIconSize(self._osd_icon_size_sm)
        self.btn_skip_back.setFixedSize(38, 38)
        self.btn_skip_back.setToolTip("Previous channel (↑)")

        self.btn_skip_forward = QPushButton(self)
        self.btn_skip_forward.setIcon(osd_icon("skip_forward"))
        self.btn_skip_forward.setIconSize(self._osd_icon_size_sm)
        self.btn_skip_forward.setFixedSize(38, 38)
        self.btn_skip_forward.setToolTip("Next channel (↓)")

        # A bare filled speaker glyph in the design (no button chrome), 17px —
        # kept as a real (flat-styled) QPushButton so the existing mute-toggle
        # click behaviour is unchanged; see #OsdVolumeBtn in OSD_STYLE.
        self.btn_mute = QPushButton(self)
        self.btn_mute.setObjectName("OsdVolumeBtn")
        self.btn_mute.setIcon(osd_icon("volume"))
        self.btn_mute.setIconSize(self._osd_icon_size_vol)
        self.btn_mute.setFixedSize(22, 22)
        self.btn_mute.setToolTip("Mute (M)")

        self.slider_vol = QSlider(Qt.Orientation.Horizontal, self)
        self.slider_vol.setRange(0, 100)
        self.slider_vol.setFixedWidth(92)
        self.slider_vol.setToolTip("Volume")

        vol_row = QHBoxLayout()
        vol_row.setContentsMargins(0, 0, 0, 0)
        vol_row.setSpacing(10)
        vol_row.addWidget(self.btn_mute)
        vol_row.addWidget(self.slider_vol)

        self.lbl_channel = QLabel("", self)
        self.lbl_channel.setObjectName("OsdChannelLabel")
        # Yield horizontal space before the controls do, so the Low-Latency pill
        # and right-side controls never get clipped in a narrow video column.
        self.lbl_channel.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )

        # "~Ns behind" live readout — a broadcast icon + mono text, sits to the
        # LEFT of the Low Latency button (design's `#7FD0FF` one-off tint).
        self._delay_icon = QLabel(self)
        self._delay_icon.setPixmap(osd_icon("broadcast", theme.DELAY_TINT, 13).pixmap(13, 13))
        self.lbl_delay = QLabel("", self)
        self.lbl_delay.setObjectName("DelayLabel")
        self.lbl_delay.setFont(theme.mono(11, QFont.Weight.Medium))
        self.lbl_delay.setToolTip("Approximate delay behind the live edge")
        self._delay_has_data = False

        delay_row = QHBoxLayout()
        delay_row.setContentsMargins(0, 0, 0, 0)
        delay_row.setSpacing(5)
        delay_row.addWidget(self._delay_icon)
        delay_row.addWidget(self.lbl_delay)
        self.delay_box = QWidget(self)
        self.delay_box.setLayout(delay_row)
        self.delay_box.setToolTip("Approximate delay behind the live edge")

        # Low Latency pill: a static status dot (grey off / bright on) + label,
        # via the button's icon slot (see _dot_icon — QPushButton already
        # sizes/positions icon+text natively, so this avoids a fragile custom
        # child-layout-inside-a-QPushButton).
        self.btn_lowlat = QPushButton("Low Latency", self)
        self.btn_lowlat.setObjectName("OsdLowLat")
        self.btn_lowlat.setIconSize(QSize(13, 13))
        self.btn_lowlat.setCheckable(True)
        self.btn_lowlat.setToolTip(
            "Toggle buffering. OFF = deep cache (smooth, ~20s behind live). "
            "ON = close to live (jitter-vulnerable). Reloads the channel."
        )

        self.btn_pip = QPushButton(self)
        self.btn_pip.setIcon(osd_icon("pip"))
        self.btn_pip.setIconSize(self._osd_icon_size_sm)
        self.btn_pip.setFixedSize(38, 38)
        self.btn_pip.setToolTip("Picture-in-Picture: float a small, always-on-top window (P)")

        self.btn_full = QPushButton(self)
        self.btn_full.setIcon(osd_icon("fullscreen"))
        self.btn_full.setIconSize(self._osd_icon_size_sm)
        self.btn_full.setFixedSize(38, 38)
        self.btn_full.setToolTip("Fullscreen (F)")

        # Thin reactive buffer bar across the top of the control strip (live).
        self.buffer_bar = BufferBar(self)

        # Seek timeline (VOD): position — scrubber — duration, in the strip
        # where live mode shows the buffer bar. Hidden until a movie/episode
        # is playing (see set_live_mode).
        self.lbl_pos = QLabel("--:--", self)
        self.lbl_pos.setObjectName("OsdTimeLabel")
        self.lbl_pos.setFont(theme.mono(11, QFont.Weight.Medium))
        self.lbl_dur = QLabel("--:--", self)
        self.lbl_dur.setObjectName("OsdTimeLabel")
        self.lbl_dur.setFont(theme.mono(11, QFont.Weight.Medium))
        self.slider_seek = _SeekSlider(self)
        self.slider_seek.setRange(0, 1000)
        self._scrubbing = False
        self._duration: float | None = None
        seek_row = QHBoxLayout()
        seek_row.setContentsMargins(16, 12, 16, 0)
        seek_row.setSpacing(10)
        seek_row.addWidget(self.lbl_pos)
        seek_row.addWidget(self.slider_seek, 1)
        seek_row.addWidget(self.lbl_dur)
        self.seek_box = QWidget(self)
        self.seek_box.setLayout(seek_row)
        self.seek_box.hide()

        # Skip / play-pause / skip cluster: a tight ~4px gap inside the
        # group, distinct from the wider 12px gap between the bar's other
        # control groups. Both mode-specific pairs live in this cluster —
        # VOD's ±10s seek pair and live's channel-zap pair — _apply_mode
        # shows exactly one pair at a time, so it always renders as
        # [back] [play/pause] [forward].
        play_row = QHBoxLayout()
        play_row.setContentsMargins(0, 0, 0, 0)
        play_row.setSpacing(4)
        play_row.addWidget(self.btn_back)
        play_row.addWidget(self.btn_skip_back)
        play_row.addWidget(self.btn_pause)
        play_row.addWidget(self.btn_skip_forward)
        play_row.addWidget(self.btn_fwd)

        controls = QHBoxLayout()
        controls.setContentsMargins(16, 13, 16, 13)
        controls.setSpacing(12)
        controls.addLayout(play_row)
        controls.addLayout(vol_row)
        controls.addWidget(self.lbl_channel, 1)
        controls.addWidget(self.delay_box)
        controls.addWidget(self.btn_lowlat)
        controls.addWidget(self.btn_pip)
        controls.addWidget(self.btn_full)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.buffer_bar)
        layout.addWidget(self.seek_box)
        layout.addLayout(controls)
        self._live = True
        # Widgets to hide when the bar is too narrow (PiP/compact mode).
        # (delay_box has its own combined data+width+compact visibility rule —
        # see _refresh_delay_box; the skip pairs, Low Latency pill and seek row
        # combine compact with the live/VOD mode in _apply_mode.)
        self._compact_hidden = (
            self.slider_vol,
            self.lbl_channel,
        )

        # Wire to controller / signals.
        self.btn_pause.clicked.connect(self._on_pause)
        self.btn_back.clicked.connect(lambda: self._on_skip(-10))
        self.btn_fwd.clicked.connect(lambda: self._on_skip(10))
        self.btn_mute.clicked.connect(self._on_mute)
        self.slider_vol.valueChanged.connect(self._on_volume)
        self.btn_lowlat.toggled.connect(self._on_lowlat)
        self.btn_pip.clicked.connect(self.pip_requested)
        self.btn_full.clicked.connect(self.fullscreen_requested)
        self.slider_seek.sliderPressed.connect(self._on_seek_pressed)
        self.slider_seek.sliderMoved.connect(self._on_seek_moved)
        self.slider_seek.sliderReleased.connect(self._on_seek_released)
        self.btn_skip_back.clicked.connect(self.skip_back_requested)
        self.btn_skip_forward.clicked.connect(self.skip_forward_requested)

        self._apply_mode()
        self.sync_from_controller()

    # -- state sync ----------------------------------------------------- #
    def sync_from_controller(self) -> None:
        c = self._controller
        self.slider_vol.blockSignals(True)
        self.slider_vol.setValue(c.volume)
        self.slider_vol.blockSignals(False)
        self._refresh_mute(c.muted)
        self.btn_lowlat.blockSignals(True)
        self.btn_lowlat.setChecked(c.low_latency)
        self.btn_lowlat.blockSignals(False)
        self._refresh_lowlat(c.low_latency)
        self._refresh_pause(c.paused)

    def set_channel_name(self, name: str) -> None:
        self._channel_name = name
        self.lbl_channel.setText(name)
        self.lbl_delay.setText("")
        self._delay_has_data = False
        self._refresh_delay_box()

    def update_live_stats(self, size: tuple[int, int] | None, behind: float | None) -> None:
        """Refresh the in-video resolution suffix and the behind-live readout."""
        if size:
            w, h = size
            self.lbl_channel.setText(f"{self._channel_name}    {w}×{h}")
        else:
            self.lbl_channel.setText(self._channel_name)
        if behind is not None and behind >= 1:
            self.lbl_delay.setText(f"~{behind:.0f}s behind")
            self._delay_has_data = True
        else:
            self.lbl_delay.setText("")
            self._delay_has_data = False
        self._refresh_delay_box()

    def set_buffer(self, fraction: float) -> None:
        self.buffer_bar.set_fraction(fraction)

    # -- live vs. VOD mode ----------------------------------------------- #
    def set_live_mode(self, live: bool) -> None:
        """Live TV: buffer bar + behind-live + Low Latency. VOD: seek
        timeline + skip buttons (no live-only readouts)."""
        if live == self._live:
            return
        self._live = live
        if not live:
            self._duration = None
            self.lbl_pos.setText("--:--")
            self.lbl_dur.setText("--:--")
            self.slider_seek.setValue(0)
        self._apply_mode()

    def _apply_mode(self) -> None:
        live = self._live
        self.buffer_bar.setVisible(live)
        self.seek_box.setVisible(not live)
        # One skip pair at a time in the play cluster: ±10s seek for VOD,
        # previous/next-channel zap for live (both drop out in compact/PiP).
        for btn in (self.btn_back, self.btn_fwd):
            btn.setVisible(not live and not self._compact)
        for btn in (self.btn_skip_back, self.btn_skip_forward):
            btn.setVisible(live and not self._compact)
        self.btn_lowlat.setVisible(live and not self._compact)
        self._refresh_delay_box()

    def update_vod_stats(
        self, size: tuple[int, int] | None, pos: float | None, dur: float | None
    ) -> None:
        """Refresh the VOD timeline (position/duration + slider) each tick."""
        if size:
            w, h = size
            self.lbl_channel.setText(f"{self._channel_name}    {w}×{h}")
        else:
            self.lbl_channel.setText(self._channel_name)
        self._duration = dur
        self.lbl_dur.setText(_fmt_time(dur))
        if not self._scrubbing:
            self.lbl_pos.setText(_fmt_time(pos))
            if pos is not None and dur:
                self.slider_seek.blockSignals(True)
                self.slider_seek.setValue(int(max(0.0, min(1.0, pos / dur)) * 1000))
                self.slider_seek.blockSignals(False)

    def _on_seek_pressed(self) -> None:
        self._scrubbing = True
        self._on_seek_moved(self.slider_seek.value())

    def _on_seek_moved(self, value: int) -> None:
        # Preview the target time under the handle while scrubbing.
        if self._duration:
            self.lbl_pos.setText(_fmt_time(value / 1000 * self._duration))

    def _on_seek_released(self) -> None:
        self._scrubbing = False
        dur = self._duration or self._controller.duration()
        if dur:
            self._controller.seek_to(self.slider_seek.value() / 1000 * dur)

    def _on_skip(self, seconds: float) -> None:
        self._controller.seek(seconds)

    def set_compact(self, compact: bool) -> None:
        """Hide secondary controls so the bar fits a small PiP window."""
        self._compact = compact
        for w in self._compact_hidden:
            w.setVisible(not compact)
        self._apply_mode()

    def _refresh_pause(self, paused: bool) -> None:
        self.btn_pause.setIcon(osd_icon("play" if paused else "pause"))
        # Visual primary: violet gradient while playing, soft tint when paused.
        self.btn_pause.setProperty("playing", not paused)
        self.btn_pause.style().unpolish(self.btn_pause)
        self.btn_pause.style().polish(self.btn_pause)

    def _refresh_mute(self, muted: bool) -> None:
        self.btn_mute.setIcon(osd_icon("mute" if muted else "volume"))

    def _refresh_lowlat(self, on: bool) -> None:
        # State is shown by the checked (violet) styling, matching the redesign
        # pill — the label stays constant so it never clips in a narrow OSD.
        self.btn_lowlat.setChecked(on)
        # Status dot: dim grey off, bright when latency mode is on — mirrors
        # the design's dot next to the "Low Latency" label.
        dot_color = theme.TEXT_HI if on else theme.TEXT_FAINT
        self.btn_lowlat.setIcon(_dot_icon(dot_color))

    def _refresh_delay_box(self) -> None:
        """The "~Ns behind" readout only makes sense on live TV once there's
        delay data, and (like the Low Latency pill) drops out first in a
        narrow/compact OSD."""
        visible = (
            self._live
            and self._delay_has_data
            and not self._compact
            and self.width() >= 520
        )
        self.delay_box.setVisible(visible)

    def resizeEvent(self, event) -> None:  # noqa: N802
        # Drop the least-essential readout first so the Low Latency pill and
        # the PiP/fullscreen buttons never get clipped in a narrow video column.
        self._refresh_delay_box()
        super().resizeEvent(event)

    # -- actions -------------------------------------------------------- #
    def _on_pause(self) -> None:
        self._refresh_pause(self._controller.toggle_pause())

    def _on_mute(self) -> None:
        self._refresh_mute(self._controller.toggle_mute())

    def _on_volume(self, value: int) -> None:
        self._controller.set_volume(value)
        if value > 0 and self._controller.muted:
            self._refresh_mute(self._controller.toggle_mute())

    def _on_lowlat(self, checked: bool) -> None:
        self._refresh_lowlat(checked)
        self._controller.set_low_latency(checked)


class ChannelLabel(QLabel):
    """Transient top channel-name banner shown on zap."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ZapBanner")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hide()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)

    def flash(self, text: str, msec: int = 3000) -> None:
        self.setText(text)
        self.adjustSize()
        self.show()
        self.raise_()
        self._reposition()
        self._timer.start(msec)

    def _reposition(self) -> None:
        if self.parent() is None:
            return
        pw = self.parentWidget().width()
        self.move(max(0, (pw - self.width()) // 2), 24)


class ReconnectOverlay(QWidget):
    """Centered panel for reconnect status and final failure + retry."""

    def __init__(self, controller, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._controller = controller
        self.setObjectName("ReconnectPanel")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._label = QLabel("", self)
        self._label.setObjectName("ReconnectText")
        self._label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._retry = QPushButton("Retry", self)
        self._retry.setObjectName("ReconnectRetry")
        self._retry.clicked.connect(self._on_retry)
        self._retry.hide()

        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 22, 28, 22)
        lay.setSpacing(14)
        lay.addWidget(self._label, 0, Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self._retry, 0, Qt.AlignmentFlag.AlignCenter)
        self.hide()

    def show_reconnecting(self, attempt: int) -> None:
        self._retry.hide()
        self._label.setText(f"Reconnecting…  (attempt {attempt})")
        self._show()

    def show_failed(self) -> None:
        self._label.setText("Channel unavailable")
        self._retry.show()
        self._show()

    def hide_overlay(self) -> None:
        self.hide()

    def _on_retry(self) -> None:
        self.hide()
        self._controller.retry()

    def _show(self) -> None:
        self.adjustSize()
        self.show()
        self.raise_()
        self._reposition()

    def _reposition(self) -> None:
        if self.parentWidget() is None:
            return
        pw, ph = self.parentWidget().width(), self.parentWidget().height()
        self.move(max(0, (pw - self.width()) // 2), max(0, (ph - self.height()) // 2))


class Toast(QLabel):
    """Transient bottom-center warning (auto-hides)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Toast")
        self.setWordWrap(True)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hide()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)

    def flash(self, text: str, msec: int = 6000) -> None:
        self.setText(text)
        self.setFixedWidth(min(560, max(280, self.parentWidget().width() - 80)))
        self.adjustSize()
        self.show()
        self.raise_()
        self._reposition()
        self._timer.start(msec)

    def _reposition(self) -> None:
        if self.parentWidget() is None:
            return
        pw, ph = self.parentWidget().width(), self.parentWidget().height()
        self.move(max(0, (pw - self.width()) // 2), ph - self.height() - 80)


# All 8 resize directions for the frameless PiP window.
_RESIZE_DIRECTIONS = (
    "top", "bottom", "left", "right",
    "topleft", "topright", "bottomleft", "bottomright",
)

_RESIZE_CURSORS = {
    "left": Qt.CursorShape.SizeHorCursor,
    "right": Qt.CursorShape.SizeHorCursor,
    "top": Qt.CursorShape.SizeVerCursor,
    "bottom": Qt.CursorShape.SizeVerCursor,
    "topleft": Qt.CursorShape.SizeFDiagCursor,
    "bottomright": Qt.CursorShape.SizeFDiagCursor,
    "topright": Qt.CursorShape.SizeBDiagCursor,
    "bottomleft": Qt.CursorShape.SizeBDiagCursor,
}


class _ResizeHandle(QWidget):
    """One invisible edge/corner grip that resizes the PiP window (aspect-locked).

    Eight of these ring the window border. They sit above the video and OSD so
    they catch the border drag regardless of what's underneath. Only the
    bottom-right one paints a small visible grip, for discoverability.
    """

    _MIN_W = 240

    def __init__(self, container: "VideoContainer", direction: str) -> None:
        super().__init__(container)
        self._c = container
        self._dir = direction
        self.setCursor(QCursor(_RESIZE_CURSORS[direction]))
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.hide()
        self._start_global = None
        self._start_rect: QRect | None = None

    def paintEvent(self, event) -> None:  # noqa: N802
        if self._dir != "bottomright":
            return  # the rest are invisible (cursor-only)
        p = QPainter(self)
        w, h = self.width(), self.height()
        c = QColor(255, 255, 255, 95)
        p.fillRect(w - 10, h - 4, 7, 2, c)
        p.fillRect(w - 4, h - 10, 2, 7, c)
        p.end()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._start_global = event.globalPosition().toPoint()
            self._start_rect = self._c.window().geometry()
            event.accept()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._start_rect is None:
            return
        g = event.globalPosition().toPoint()
        dx = g.x() - self._start_global.x()
        dy = g.y() - self._start_global.y()
        self._c.window().setGeometry(self._compute(dx, dy))
        event.accept()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._start_rect = None

    def _compute(self, dx: int, dy: int) -> QRect:
        r = self._start_rect
        sl, st, sw, sh = r.x(), r.y(), r.width(), r.height()
        sr, sb = sl + sw, st + sh
        aspect = self._c.pip_aspect()
        min_w = self._MIN_W
        min_h = max(1, int(min_w / aspect))
        d = self._dir

        # Pure vertical edges drive height; everything else drives width.
        if d in ("top", "bottom"):
            h = sh + dy if d == "bottom" else sh - dy
            h = max(min_h, h)
            w = int(round(h * aspect))
        else:
            w = sw - dx if d in ("left", "topleft", "bottomleft") else sw + dx
            w = max(min_w, w)
            h = int(round(w / aspect))

        # Anchor the edges that aren't being dragged.
        if d in ("left", "topleft", "bottomleft"):
            x = sr - w
        else:
            x = sl
        if d in ("top", "topleft", "topright"):
            y = sb - h
        else:
            y = st
        return QRect(x, y, w, h)


class NowPlayingCard(QWidget):
    """Top-left video overlay: channel logo/initials + name + LIVE pill, the
    current programme, and a start—progress—end time row. Shows/hides with the
    OSD. Data is fed in by the main window (logo + EPG); no network here."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("NowPlayingCard")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._has_channel = False

        self._logo = QLabel(self)
        self._logo.setObjectName("NowPlayingLogo")
        self._logo.setFixedSize(44, 44)
        self._logo.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._name = QLabel("", self)
        self._name.setObjectName("NowPlayingName")
        # Small red-tint pulsing chip (design: padding 2x7/radius 6) — NOT
        # the bigger hero-style #LivePill (padding 4x10/radius 7).
        self._live = QWidget(self)
        self._live.setObjectName("LiveChipRed")
        live_row = QHBoxLayout(self._live)
        live_row.setContentsMargins(0, 0, 0, 0)
        live_row.setSpacing(4)
        live_row.addWidget(theme.LiveDot(theme.LIVE, 5))
        live_text = QLabel("LIVE")
        live_text.setObjectName("LiveChipRedText")
        live_text.setFont(theme.mono(9, QFont.Weight.Bold))
        live_row.addWidget(live_text)
        name_row = QHBoxLayout()
        name_row.setSpacing(9)
        name_row.addWidget(self._name)
        name_row.addWidget(self._live)
        name_row.addStretch(1)

        self._program = QLabel("", self)
        self._program.setObjectName("NowPlayingProgram")
        # marginTop:3px in the design — no uniform inter-row spacing (see
        # col.setSpacing(0) below), each row carries its own top margin.
        self._program.setContentsMargins(0, 3, 0, 0)

        self._start = QLabel("", self)
        self._start.setObjectName("NowPlayingTime")
        self._start.setFont(theme.mono(10))
        self._end = QLabel("", self)
        self._end.setObjectName("NowPlayingTime")
        self._end.setFont(theme.mono(10))
        self._progress = QProgressBar(self)
        self._progress.setObjectName("NowPlayingProgress")
        self._progress.setRange(0, 1000)
        self._progress.setTextVisible(False)
        self._progress.setFixedSize(130, 3)  # design: 130px x 3px track
        time_row = QHBoxLayout()
        time_row.setContentsMargins(0, 7, 0, 0)  # marginTop:7px in the design
        time_row.setSpacing(8)
        time_row.addWidget(self._start)
        time_row.addWidget(self._progress)  # fixed 130px — no stretch needed
        time_row.addWidget(self._end)
        self._time_box = QWidget(self)
        self._time_box.setLayout(time_row)

        col = QVBoxLayout()
        col.setSpacing(0)
        col.addLayout(name_row)
        col.addWidget(self._program)
        col.addWidget(self._time_box)

        root = QHBoxLayout(self)
        root.setContentsMargins(12, 12, 16, 12)  # design: 12px 16px 12px 12px
        root.setSpacing(13)
        # design: alignItems:'center' — the logo centers against the whole
        # (name+program+time) column, not just its top line.
        root.addWidget(self._logo, 0, Qt.AlignmentFlag.AlignVCenter)
        root.addLayout(col)
        self.setMaximumWidth(440)
        self.hide()

    def set_live(self, live: bool) -> None:
        """Show/hide the pulsing LIVE chip — hidden for VOD (movie/episode)
        playback, where nothing is 'live'."""
        self._live.setVisible(live)
        self.adjustSize()

    def set_channel(
        self, name: str, logo: QPixmap | None = None, live: bool = True
    ) -> None:
        self._has_channel = bool(name)
        self._name.setText(clean_name(name))
        self._live.setVisible(live)  # a movie/episode isn't "LIVE"
        if logo is not None and not logo.isNull():
            self.set_logo(logo)
        else:
            self._logo.setPixmap(placeholder_pixmap(name, QSize(44, 44), 10, 15))
        self.clear_program()
        self.adjustSize()

    def set_logo(self, logo: QPixmap) -> None:
        if logo is not None and not logo.isNull():
            self._logo.setPixmap(
                logo.scaled(
                    QSize(44, 44),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )

    def set_program(
        self, program: str | None, start: str, end: str, fraction: float
    ) -> None:
        if program:
            self._program.setText(clean_name(program))
            self._program.show()
            self._start.setText(start)
            self._end.setText(end)
            self._progress.setValue(int(max(0.0, min(1.0, fraction)) * 1000))
            self._time_box.show()
        else:
            self.clear_program()
        self.adjustSize()

    def clear_program(self) -> None:
        self._program.hide()
        self._time_box.hide()

    def has_channel(self) -> bool:
        return self._has_channel


class VideoContainer(QWidget):
    """Hosts the mpv GL widget and all overlays; manages OSD auto-hide + PiP."""

    fullscreen_requested = Signal()
    pip_requested = Signal()
    # Re-exposed from the OSD's skip-back/skip-forward buttons. This container
    # owns no channel list/zap logic itself (that lives in MainWindow's
    # existing `_zap(delta)`, also bound to the Up/Down hotkeys) — the owner
    # is expected to connect these the same way it already connects
    # fullscreen_requested/pip_requested, e.g.:
    #   video_container.skip_back_requested.connect(lambda: self._zap(-1))
    #   video_container.skip_forward_requested.connect(lambda: self._zap(1))
    skip_back_requested = Signal()
    skip_forward_requested = Signal()

    def __init__(self, video_widget: QWidget, controller, parent=None) -> None:
        super().__init__(parent)
        self.setStyleSheet("background-color: #000000;")
        self.setMouseTracking(True)

        self._controller = controller
        self.video = video_widget
        self.video.setParent(self)
        self.video.setMouseTracking(True)
        self.video.installEventFilter(self)

        self.osd = OsdBar(controller, self)
        self.channel_label = ChannelLabel(self)
        self.reconnect = ReconnectOverlay(controller, self)
        self.toast = Toast(self)
        self.now_playing = NowPlayingCard(self)
        # Small top-right utility button (reload channel / toggle HLS) — the
        # design's player screen keeps small icon buttons floating over the
        # video rather than a separate header strip; MainWindow attaches the
        # menu (this widget only owns the button + its placement).
        self.gear_btn = QPushButton(self)
        self.gear_btn.setObjectName("VideoGearBtn")
        self.gear_btn.setIcon(nav_icon("settings", theme.OSD_TEXT, 16))
        self.gear_btn.setIconSize(QSize(16, 16))
        self.gear_btn.setFixedSize(38, 38)
        self.gear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.gear_btn.setToolTip("Channel options")
        # Eight border resize grips (shown only in PiP).
        self._resize_handles = [_ResizeHandle(self, d) for d in _RESIZE_DIRECTIONS]

        self.osd.fullscreen_requested.connect(self.fullscreen_requested)
        self.osd.pip_requested.connect(self.pip_requested)
        self.osd.skip_back_requested.connect(self.skip_back_requested)
        self.osd.skip_forward_requested.connect(self.skip_forward_requested)

        # Auto-hide OSD after inactivity.
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self._maybe_hide_osd)
        self._fullscreen = False
        self._pip = False
        self._drag_offset = None

        # Keepalive repaints during a native (OS) window drag, so the video
        # keeps playing while Windows runs its modal move-loop.
        self._drag_keepalive = QTimer(self)
        self._drag_keepalive.setInterval(15)
        self._drag_keepalive.timeout.connect(self.video.update)

        # Live stats (resolution + behind-live) refresh loop.
        self._stats_timer = QTimer(self)
        self._stats_timer.setInterval(_STATS_INTERVAL_MS)
        self._stats_timer.timeout.connect(self._update_live_stats)
        self._stats_timer.start()

        # Controller / watchdog wiring.
        controller.channel_changed.connect(self._on_channel_changed)
        # Safety net: any user-initiated (re)load clears a showing overlay.
        controller.channel_changed.connect(self.reconnect.hide_overlay)
        controller.hwdec_warning.connect(self.toast.flash)
        controller.watchdog.reconnecting.connect(self.reconnect.show_reconnecting)
        controller.watchdog.recovered.connect(self.reconnect.hide_overlay)
        controller.watchdog.failed.connect(self.reconnect.show_failed)

        self._show_osd()

    # -- layout --------------------------------------------------------- #
    def _place_osd(self) -> None:
        """(Re)apply the OSD geometry — also needed outside resizeEvent, since
        the bar grows a seek row in VOD mode (its sizeHint height changes)."""
        bar_h = self.osd.sizeHint().height()
        # Floating OSD: inset from the edges so it reads as a rounded card (the
        # redesign's floating control bar). PiP is too small for margins.
        m = 0 if getattr(self, "_pip", False) else 18
        self.osd.setGeometry(m, self.height() - bar_h - m, self.width() - 2 * m, bar_h)

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt override)
        self.video.setGeometry(self.rect())
        self._place_osd()
        self.osd.raise_()
        self.channel_label.raise_()
        self.reconnect.raise_()
        self.toast.raise_()
        self.now_playing.move(18, 18)
        self.now_playing.raise_()
        self.gear_btn.move(self.width() - self.gear_btn.width() - 18, 18)
        self.gear_btn.raise_()
        self._layout_resize_handles()
        self.channel_label._reposition()
        self.reconnect._reposition()
        self.toast._reposition()
        super().resizeEvent(event)

    def _layout_resize_handles(self) -> None:
        """Position the 8 border grips around the window edge; raise above all."""
        t = 6   # edge thickness
        c = 14  # corner size
        w, h = self.width(), self.height()
        mid_w = max(0, w - 2 * c)
        mid_h = max(0, h - 2 * c)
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
        for handle in self._resize_handles:
            x, y, hw, hh = geos[handle._dir]
            handle.setGeometry(x, y, hw, hh)
            if self._pip:
                handle.raise_()

    # -- overlay activity ---------------------------------------------- #
    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is self.video:
            et = event.type()
            if (
                et == QEvent.Type.MouseButtonPress
                and self._pip
                and event.button() == Qt.MouseButton.LeftButton
            ):
                self._show_osd()
                if self._start_native_move():
                    return True
                # Fallback (non-Windows / failure): manual move via mouse-move.
                self._drag_offset = (
                    event.globalPosition().toPoint()
                    - self.window().frameGeometry().topLeft()
                )
                return True
            if et == QEvent.Type.MouseMove:
                if (
                    self._pip
                    and self._drag_offset is not None
                    and (event.buttons() & Qt.MouseButton.LeftButton)
                ):
                    self.window().move(
                        event.globalPosition().toPoint() - self._drag_offset
                    )
                    self._show_osd()
                    return True
                self._show_osd()
            elif et == QEvent.Type.MouseButtonRelease:
                self._drag_offset = None
            elif et == QEvent.Type.MouseButtonDblClick and not self._pip:
                self.fullscreen_requested.emit()
                return True
        return super().eventFilter(obj, event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        self._show_osd()
        super().mouseMoveEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if not self._pip:
            self.fullscreen_requested.emit()
        super().mouseDoubleClickEvent(event)

    def set_fullscreen(self, on: bool) -> None:
        self._fullscreen = on
        self._show_osd()

    # -- picture-in-picture -------------------------------------------- #
    def set_pip(self, on: bool) -> None:
        self._pip = on
        self.osd.set_compact(on)
        self._place_osd()  # compact mode changes the bar's height
        if on:
            self.now_playing.hide()  # too small for the now-playing card
            self.gear_btn.hide()
        for handle in self._resize_handles:
            handle.setVisible(on)
            if on:
                handle.raise_()
        self._drag_offset = None
        self._show_osd()

    def pip_aspect(self) -> float:
        size = self._controller.video_size()
        if size and size[1]:
            return size[0] / size[1]
        return 16 / 9

    def _start_native_move(self) -> bool:
        """Drag the window via the OS move-loop (smooth at full refresh rate).

        Windows moves the window in its own loop, decoupled from our vsync-paced
        paint loop, so dragging is buttery. The modal loop still dispatches timer
        messages, so a keepalive repaint timer keeps mpv frames flowing — the
        video does NOT pause. Returns False on non-Windows so the caller falls
        back to the manual (app-driven) move.
        """
        if not sys.platform.startswith("win"):
            return False
        try:
            import ctypes

            hwnd = int(self.window().winId())
            user32 = ctypes.windll.user32
        except Exception:  # pragma: no cover - non-Windows / no handle
            return False

        self._drag_keepalive.start()
        try:
            user32.ReleaseCapture()
            # WM_NCLBUTTONDOWN with HTCAPTION = "drag this window". Blocks until
            # the mouse is released (the OS runs the modal move-loop here).
            user32.SendMessageW(hwnd, 0x00A1, 0x0002, 0)
        except Exception:  # pragma: no cover - defensive
            log.debug("Native window move failed; using manual move.", exc_info=True)
            return False
        finally:
            self._drag_keepalive.stop()
        return True

    def _show_osd(self) -> None:
        # Only restack/repaint when actually transitioning hidden -> shown.
        # Doing the raises on every mouse-move made PiP window-dragging stutter.
        if self.osd.isHidden():
            self.osd.show()
            self.osd.raise_()
            if self._pip:
                for handle in self._resize_handles:
                    handle.raise_()
            else:
                if self.now_playing.has_channel():
                    self.now_playing.move(18, 18)
                    self.now_playing.show()
                    self.now_playing.raise_()
                self.gear_btn.show()
                self.gear_btn.raise_()
            self.unsetCursor()
        self._hide_timer.start(_OSD_HIDE_MS)

    def _maybe_hide_osd(self) -> None:
        if self._controller.paused:
            self._hide_timer.start(_OSD_HIDE_MS)
            return
        if self.osd.underMouse():
            self._hide_timer.start(_OSD_HIDE_MS)
            return
        self.osd.hide()
        self.now_playing.hide()
        self.gear_btn.hide()
        if self._fullscreen:
            self.setCursor(QCursor(Qt.CursorShape.BlankCursor))

    # -- controller callbacks ------------------------------------------ #
    def _on_channel_changed(self, stream) -> None:
        name = getattr(stream, "name", "")
        live = getattr(stream, "kind", "live") == "live"
        self.osd.set_live_mode(live)
        self._place_osd()  # the bar gains/loses the seek row between modes
        self.osd.set_channel_name(name)
        self.osd.sync_from_controller()
        if name:
            self.channel_label.flash(name)
            # logo + program fed by main window; no LIVE chip on VOD
            self.now_playing.set_channel(name, live=live)
            if not self._pip:
                # Reveal the card now; _show_osd only reveals it on a hidden->shown
                # transition, so a channel load while the OSD is already up needs an
                # explicit show (otherwise the card stays hidden until the next zap).
                if not self.osd.isHidden():
                    self.now_playing.move(18, 18)
                    self.now_playing.show()
                    self.now_playing.raise_()
                self._show_osd()

    def _update_live_stats(self) -> None:
        c = self._controller
        if c.current_stream is None:
            self.osd.update_live_stats(None, None)
            self.osd.set_buffer(0.0)
            return
        if not c.is_live:
            # VOD: drive the seek timeline instead of the live readouts.
            self.osd.update_vod_stats(c.video_size(), c.position(), c.duration())
            return
        behind = c.seconds_behind_live()
        self.osd.update_live_stats(c.video_size(), behind)
        # Buffer health relative to the active readahead target. Uses the raw
        # cache span, not seconds_behind_live(), which now includes live drift.
        buffered = c.buffered_seconds()
        target = 3.0 if c.low_latency else 20.0
        self.osd.set_buffer((buffered / target) if buffered else 0.0)
