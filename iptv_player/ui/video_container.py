"""Video area: the mpv GL widget plus composited overlay widgets.

Overlays are children of this container (siblings drawn on top of the
``QOpenGLWidget`` by Qt's compositor):

* :class:`OsdBar`        — bottom control strip (skip-to-previous/next channel,
                           pause, mute+volume, behind-live readout, Low
                           Latency toggle, Picture-in-Picture, fullscreen),
                           auto-hides on mouse inactivity. Sheds secondary
                           controls in tiers as its real width shrinks.
* :class:`NowPlayingCard` — top-left channel/programme card.
* :class:`ChannelLabel`  — transient channel-name banner (PiP / narrow only —
                           elsewhere the now-playing card already names it).
* :class:`StatusPanel`   — centered "Connecting…" glass panel + spinner.
* :class:`IdleState`     — centered empty state while nothing is loaded.
* :class:`ReconnectOverlay` — centered "Reconnecting…" / "Channel
                           unavailable" / "Couldn't play" panel + Retry.
* :class:`Toast`         — transient warning (e.g. software-decode fallback).

The in-video channel name shows the live **resolution** to its right (the
left-hand channel list keeps just the name). A 1s timer — running only while
something is loaded and the video is on screen — refreshes the resolution
and the "~Ns behind" live readout.

Picture-in-Picture is driven by the main window (it reparents/reflags the top
window); this container handles the PiP-mode drag-to-move and the aspect-locked
resize from any edge or corner.
"""

from __future__ import annotations

import logging
import sys
import time

from PySide6.QtCore import QEvent, QObject, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QCursor,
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
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSlider,
    QSpacerItem,
    QStyle,
    QStyleOption,
    QVBoxLayout,
    QWidget,
)

from . import theme
from .icons import device_pixel_ratio, logo_tile, nav_icon, osd_icon, placeholder_pixmap
from .textfmt import clean_name

log = logging.getLogger(__name__)

_OSD_HIDE_MS = 3000
_STATS_INTERVAL_MS = 1000
# Inset of the floating overlays (OSD bar, now-playing card, gear) from the
# video's edges; tighter when the video column itself is narrow.
_EDGE = 18
_EDGE_TIGHT = 10


class _ElidedLabel(QLabel):
    """A QLabel that elides its text with "…" to whatever width the layout
    gives it (a plain QLabel hard-clips mid-glyph). ``sizeHint`` still
    reports the full text so layouts offer it room when there is some;
    ``minimumSizeHint`` is ~0 so it yields first when there isn't. Text is
    kept left-anchored (``AlignAbsolute``) so an RTL provider name doesn't
    re-flow to the far edge. The full text is the tooltip whenever elided."""

    _MIN_PAINT = 28  # below this, draw nothing rather than a lone "…"

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._full = ""
        self.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignAbsolute
            | Qt.AlignmentFlag.AlignVCenter
        )
        self.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self.setText(text)

    def setText(self, text: str) -> None:  # noqa: N802 (Qt override)
        text = text or ""
        if text == self._full:
            return
        self._full = text
        super().setText(text)  # keeps sizeHint/accessibility on the full text
        self._sync_tooltip()

    def full_text(self) -> str:
        return self._full

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(0, super().minimumSizeHint().height())

    def resizeEvent(self, event) -> None:  # noqa: N802
        self._sync_tooltip()
        super().resizeEvent(event)

    def _sync_tooltip(self) -> None:
        elided = self.fontMetrics().horizontalAdvance(self._full) > self.contentsRect().width()
        self.setToolTip(self._full if elided else "")

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        opt = QStyleOption()
        opt.initFrom(self)
        # Any QSS background/border still paints through the style.
        self.style().drawPrimitive(QStyle.PrimitiveElement.PE_Widget, opt, p, self)
        rect = self.contentsRect()
        if rect.width() >= self._MIN_PAINT and self._full:
            text = self.fontMetrics().elidedText(
                self._full, Qt.TextElideMode.ElideRight, rect.width()
            )
            self.style().drawItemText(
                p, rect, int(self.alignment()), self.palette(), self.isEnabled(),
                text, self.foregroundRole(),
            )
        p.end()


class _FrameSync(QObject):
    """Runs deferred overlay repaints between video frames, never inside one.

    The video is a render-to-texture QOpenGLWidget. When a raster update
    over it lands in the same window repaint as a video frame, Qt repaints
    the video widget's whole area in raster — every overlay on it (OSD bar,
    badges, card, shadow underlays, grips) — not just the few dirty pixels.
    Measured on the GPU (4K stream, OSD up): folding the LIVE-dot pulse into
    the frames' repaints cost a full-area repaint on EVERY tick and saved no
    compositions; issued between frames, the same repaints touch only their
    own pixels (0 full-area repaints).

    So ``call_soon(fn)`` runs ``fn`` (something that calls ``update()``) on
    the next ``frameSwapped`` — emitted after every window composition, the
    video's or anyone else's — unless a video frame is already on its way
    (``frame_pending()``): the repaint would join that frame's window repaint,
    so it waits for the next swap instead. With no swaps at all (paused or
    stalled video, nothing else repainting) ``fn`` runs after
    ``_MAX_WAIT_MS``, which also bounds the wait. Each callable runs once per
    batch however often it was queued.

    (Measured alternative, rejected: flushing the repaint synchronously right
    away to close the last few-ms race made GUI lag worse — median p99 12.5
    vs 2.0 ms — because the composition then blocks on the swap in-line.
    Full-area repaints while the user scrolls the channel list during
    playback come from Qt itself, not from these overlays.)"""

    _MAX_WAIT_MS = 40

    def __init__(self, owner: QWidget, video: QWidget) -> None:
        super().__init__(owner)
        self._pending: dict = {}  # ordered set of callables
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(self._MAX_WAIT_MS)
        self._timer.timeout.connect(self._run)
        self._frame_pending = getattr(video, "frame_pending", lambda: False)
        swapped = getattr(video, "frameSwapped", None)  # QOpenGLWidget only
        if swapped is not None:
            swapped.connect(self._on_swapped)

    def call_soon(self, fn) -> None:
        self._pending[fn] = None
        if not self._timer.isActive():
            self._timer.start()

    def _on_swapped(self) -> None:
        if self._pending and not self._frame_pending():
            self._run()

    def _run(self) -> None:
        self._timer.stop()
        pending, self._pending = self._pending, {}
        for fn in pending:
            try:
                fn()
            except RuntimeError:  # the receiving widget's C++ side is gone
                pass


class _Spinner(QWidget):
    """Small indeterminate spinner (a rotating accent arc over a faint
    track). Animates only while visible; colours are read from the theme at
    paint time so an accent change applies immediately."""

    def __init__(self, size: int = 20, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(size, size)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._angle = 0
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._step)

    def _step(self) -> None:
        self._angle = (self._angle + 7) % 360
        self.update()

    def showEvent(self, event) -> None:  # noqa: N802
        self._timer.start()
        super().showEvent(event)

    def hideEvent(self, event) -> None:  # noqa: N802
        self._timer.stop()
        super().hideEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w = max(2.0, self.width() / 9)
        r = QRectF(self.rect()).adjusted(w, w, -w, -w)
        track = QColor(theme.TEXT_HI)
        track.setAlpha(34)
        pen = QPen(track, w)
        p.setPen(pen)
        p.drawEllipse(r)
        pen = QPen(QColor(theme.ACCENT_HI), w)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.drawArc(r, int((90 - self._angle) * 16), int(-110 * 16))
        p.end()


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
        # Rounded pill: the strip is inset inside the OSD bar (see OsdBar's
        # layout), so its ends read as a deliberate track, not a stray line.
        radius = self.height() / 2
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(self.rect()), radius, radius)
        p.setClipPath(clip)
        track = QColor(theme.TEXT_HI)
        track.setAlpha(26)
        p.fillRect(self.rect(), track)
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
    means the press then grabs the handle, so click-and-drag scrubs naturally.
    Disabled (inert, handle hidden) until the duration is known."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.setObjectName("SeekSlider")

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if (
            self.isEnabled()
            and event.button() == Qt.MouseButton.LeftButton
            and self.maximum() > self.minimum()
        ):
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
    dpr = device_pixel_ratio()
    pm = QPixmap(round(canvas * dpr), round(canvas * dpr))
    pm.setDevicePixelRatio(dpr)  # crisp at 125-200% scaling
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

    # Room kept for the channel name before the next tier of controls drops.
    _NAME_RESERVE = 110

    def __init__(self, controller, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("OsdBar")
        # A QWidget *subclass* only paints its QSS background/border/radius
        # with WA_StyledBackground — without it the glass panel never draws.
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._controller = controller
        self._channel_name = ""
        self._res_text = ""
        # V9: what the now-playing card / a quality badge already shows
        # (set_shown_elsewhere); the OSD leaves those readouts out.
        self._title_elsewhere = False
        self._res_elsewhere = False
        self.setStyleSheet(theme.OSD_STYLE)
        # Matches the design's `0 16px 40px rgba(0,0,0,.5)` box-shadow exactly.
        theme.add_shadow(self, blur=40, y=16, alpha=128, radius=20)  # #OsdBar r20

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
        self.btn_pause.setIcon(osd_icon("pause", theme.APP_BG))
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
        self.btn_mute.setFixedSize(26, 26)
        self.btn_mute.setToolTip("Mute (M)")

        self.slider_vol = QSlider(Qt.Orientation.Horizontal, self)
        self.slider_vol.setRange(0, 100)
        self.slider_vol.setFixedWidth(92)
        self.slider_vol.setToolTip("Volume")

        vol_row = QHBoxLayout()
        vol_row.setContentsMargins(0, 0, 0, 0)
        vol_row.setSpacing(8)
        self._vol_row = vol_row
        vol_row.addWidget(self.btn_mute)
        vol_row.addWidget(self.slider_vol)

        # Channel name (elided to whatever room is left) + a dim mono
        # resolution readout beside it. The name yields width before any
        # control does; a stretch after the pair keeps the right-hand group
        # pinned right even when the name is short or hidden.
        self.lbl_channel = _ElidedLabel("", self)
        self.lbl_channel.setObjectName("OsdChannelLabel")
        self.lbl_res = QLabel("", self)
        self.lbl_res.setObjectName("OsdResLabel")
        self.lbl_res.setFont(theme.mono(10, QFont.Weight.Medium))
        self.lbl_res.hide()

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
        # Never squeezed below its label: _refit drops it whole instead.
        self.btn_lowlat.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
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

        # Thin reactive buffer bar across the top of the control strip (live),
        # inset from the rounded corners.
        self.buffer_bar = BufferBar(self)
        self._buffer_row = QHBoxLayout()
        self._buffer_row.setContentsMargins(20, 9, 20, 0)
        self._buffer_row.addWidget(self.buffer_bar)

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
        self.slider_seek.setEnabled(False)  # until the duration is known
        self._scrubbing = False
        self._duration: float | None = None
        self._finished = False
        seek_row = QHBoxLayout()
        seek_row.setContentsMargins(18, 12, 18, 0)
        seek_row.setSpacing(12)
        seek_row.addWidget(self.lbl_pos)
        seek_row.addWidget(self.slider_seek, 1)
        seek_row.addWidget(self.lbl_dur)
        self.seek_box = QWidget(self)
        self.seek_box.setLayout(seek_row)
        self.seek_box.hide()

        # Skip / play-pause / skip cluster: a tight ~4px gap inside the
        # group, distinct from the wider 12px gap between the bar's other
        # control groups. Both mode-specific pairs live in this cluster —
        # VOD's ±10s seek pair and live's channel-zap pair — _refit shows
        # at most one pair at a time, so it renders as [back] [play] [fwd].
        play_row = QHBoxLayout()
        play_row.setContentsMargins(0, 0, 0, 0)
        play_row.setSpacing(4)
        self._play_row = play_row
        play_row.addWidget(self.btn_back)
        play_row.addWidget(self.btn_skip_back)
        play_row.addWidget(self.btn_pause)
        play_row.addWidget(self.btn_skip_forward)
        play_row.addWidget(self.btn_fwd)

        controls = QHBoxLayout()
        controls.setContentsMargins(16, 10, 16, 12)
        controls.setSpacing(12)
        controls.addLayout(play_row)
        controls.addLayout(vol_row)
        controls.addWidget(self.lbl_channel)
        controls.addWidget(self.lbl_res)
        controls.addStretch(1)
        controls.addWidget(self.delay_box)
        controls.addWidget(self.btn_lowlat)
        controls.addWidget(self.btn_pip)
        controls.addWidget(self.btn_full)
        self._controls = controls

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addLayout(self._buffer_row)
        layout.addWidget(self.seek_box)
        layout.addLayout(controls)
        self._live = True

        # The OSD never takes keyboard focus: a focused button would swallow
        # Space/arrow hotkeys meant for the player (Space would "click" the
        # last-clicked fullscreen button instead of pausing).
        for w in (self.btn_pause, self.btn_back, self.btn_fwd, self.btn_skip_back,
                  self.btn_skip_forward, self.btn_mute, self.slider_vol,
                  self.btn_lowlat, self.btn_pip, self.btn_full, self.slider_seek):
            w.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            if isinstance(w, QPushButton):
                w.setCursor(Qt.CursorShape.PointingHandCursor)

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
        self._set_resolution(None)
        self.lbl_delay.setText("")
        self._delay_has_data = False
        self._refit()

    def _set_resolution(self, size: tuple[int, int] | None) -> None:
        text = f"{size[0]}×{size[1]}" if size else ""
        if text != self._res_text:
            self._res_text = text
            self.lbl_res.setText(text)
            self._refit()

    def set_shown_elsewhere(self, title: bool, res: bool) -> None:
        """Leave out the channel name while the now-playing card shows it
        and the WxH readout while a quality badge shows the tier — every
        text run over the video is overlay area to compose, and saying it
        twice is noise."""
        if (title, res) != (self._title_elsewhere, self._res_elsewhere):
            self._title_elsewhere, self._res_elsewhere = title, res
            self._refit()

    def update_live_stats(self, size: tuple[int, int] | None, behind: float | None) -> None:
        """Refresh the in-video resolution readout and the behind-live readout."""
        self._set_resolution(size)
        has_data = behind is not None and behind >= 1
        self.lbl_delay.setText(f"~{behind:.0f}s behind" if has_data else "")
        if has_data != self._delay_has_data:
            self._delay_has_data = has_data
            self._refit()

    def set_buffer(self, fraction: float) -> None:
        self.buffer_bar.set_fraction(fraction)

    # -- live vs. VOD mode ----------------------------------------------- #
    def set_live_mode(self, live: bool) -> None:
        """Live TV: buffer bar + behind-live + Low Latency. VOD: seek
        timeline + skip buttons (no live-only readouts)."""
        if live == self._live:
            return
        self._live = live
        self._apply_mode()

    def reset_timeline(self) -> None:
        """Blank the VOD timeline for a new load (called on EVERY channel
        change — going straight from movie A to movie B must not show, or
        seek within, A's duration)."""
        self._duration = None
        self._scrubbing = False
        self._finished = False
        self.lbl_pos.setText("--:--")
        self.lbl_dur.setText("--:--")
        self.slider_seek.blockSignals(True)
        self.slider_seek.setValue(0)
        self.slider_seek.blockSignals(False)
        self.slider_seek.setEnabled(False)
        self.buffer_bar.set_fraction(0.0)

    def _apply_mode(self) -> None:
        live = self._live
        self.buffer_bar.setVisible(live)
        self.seek_box.setVisible(not live)
        # Tighter top padding under the thin buffer strip; the VOD seek row
        # brings its own.
        m = 16 if not self._compact else 10
        self._controls.setContentsMargins(
            m, 10 if live else 8, m, 12 if not self._compact else 8
        )
        self._buffer_row.setContentsMargins(20 if not self._compact else 12, 9, 20 if not self._compact else 12, 0)
        self._refit()

    def update_vod_stats(
        self, size: tuple[int, int] | None, pos: float | None, dur: float | None
    ) -> None:
        """Refresh the VOD timeline (position/duration + slider) each tick."""
        if self._finished:
            return
        self._set_resolution(size)
        if dur is not None and dur <= 0:
            dur = None
        self._duration = dur
        # Inert until there's a real duration to seek within (a scrub that
        # silently snaps back reads as broken).
        if not self._scrubbing:
            self.slider_seek.setEnabled(bool(dur))
        self.lbl_dur.setText(_fmt_time(dur))
        if not self._scrubbing:
            self.lbl_pos.setText(_fmt_time(pos))
            if pos is not None and dur:
                self.slider_seek.blockSignals(True)
                self.slider_seek.setValue(int(max(0.0, min(1.0, pos / dur)) * 1000))
                self.slider_seek.blockSignals(False)

    def mark_finished(self) -> None:
        """Park the timeline at the end once a movie/episode has played out
        (the last 1s tick usually lands a moment before EOF)."""
        if self._duration:
            self.lbl_pos.setText(_fmt_time(self._duration))
            self.slider_seek.blockSignals(True)
            self.slider_seek.setValue(self.slider_seek.maximum())
            self.slider_seek.blockSignals(False)
        self.slider_seek.setEnabled(False)
        # mpv unloads the file at EOF (time-pos/duration go None): freeze
        # the readout here until the next load resets it.
        self._finished = True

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
        if dur:  # backstop: the slider is disabled while dur is unknown
            self._controller.seek_to(self.slider_seek.value() / 1000 * dur)

    def _on_skip(self, seconds: float) -> None:
        self._controller.seek(seconds)

    def set_compact(self, compact: bool) -> None:
        """Force the most compact tier (PiP): only play/pause, mute, PiP and
        fullscreen stay."""
        self._compact = compact
        self._apply_mode()

    # -- width tiers ------------------------------------------------------ #
    def _refit(self) -> None:
        """Show as many controls as the bar's real width allows.

        Everything is fixed-size except the channel name, so a too-narrow
        bar used to squeeze the fixed buttons on top of each other. Instead,
        drop whole groups — least useful first — until what's left fits with
        some room for the name: resolution → behind-live → name → volume
        slider → Low Latency → skip pair → mute → PiP. Play/pause and
        fullscreen always stay. Compact (PiP) starts at the skip-pair tier.
        """
        live = self._live
        # Pin the Low Latency pill to its label's natural size (re-read each
        # time: a re-polish/accent change can alter the font metrics). QSS
        # min-width would otherwise let the row squeeze it to "Low Lat".
        hint = self.btn_lowlat.sizeHint()
        if self.btn_lowlat.size() != hint or self.btn_lowlat.minimumSize() != hint:
            self.btn_lowlat.setFixedSize(hint)
        sp = self._controls.spacing()
        m = self._controls.contentsMargins()
        avail = self.width() - m.left() - m.right()
        skip = (self.btn_skip_back, self.btn_skip_forward) if live else (self.btn_back, self.btn_fwd)
        unused = (self.btn_back, self.btn_fwd) if live else (self.btn_skip_back, self.btn_skip_forward)
        for btn in unused:
            btn.setVisible(False)

        # (key, extra width when shown, is it wanted at all in this mode)
        # Widths include the spacing each group adds to the row.
        tiers = [
            ("res", self.lbl_res.sizeHint().width() + sp,
             bool(self._res_text) and not self._res_elsewhere),
            ("delay", self.delay_box.sizeHint().width() + sp, live and self._delay_has_data),
            # The name goes early, and not at all while the now-playing card
            # shows it (set_shown_elsewhere).
            ("name", sp, not self._title_elsewhere),
            ("vol", self.slider_vol.width() + self._vol_row.spacing(), True),
            ("lowlat", self.btn_lowlat.sizeHint().width() + sp, live),
            ("skip", 2 * (38 + self._play_row.spacing()), True),
            ("mute", self.btn_mute.width() + sp, True),
            ("pip", self.btn_pip.width() + sp, True),
        ]
        # Always present: play/pause + fullscreen (+ the gap between them).
        base = self.btn_pause.width() + sp + self.btn_full.width()
        shown = {key: wanted for key, _w, wanted in tiers}
        if self._compact:
            for key in ("res", "delay", "vol", "lowlat", "skip", "name"):
                shown[key] = False

        def needed() -> int:
            total = base + sum(w for key, w, _ in tiers if shown[key])
            if shown["name"]:
                total += self._NAME_RESERVE
            return total

        for key, _w, _wanted in tiers:
            if avail <= 0 or needed() <= avail:
                break
            shown[key] = False

        self.lbl_res.setVisible(shown["res"])
        self.delay_box.setVisible(shown["delay"])
        self.slider_vol.setVisible(shown["vol"])
        self.btn_lowlat.setVisible(shown["lowlat"])
        for btn in skip:
            btn.setVisible(shown["skip"])
        self.lbl_channel.setVisible(shown["name"])
        self.btn_mute.setVisible(shown["mute"])
        self.btn_pip.setVisible(shown["pip"])

    def _refresh_pause(self, paused: bool) -> None:
        self.btn_pause.setIcon(osd_icon("play" if paused else "pause", theme.APP_BG))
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

    def resizeEvent(self, event) -> None:  # noqa: N802
        self._refit()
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
    """Transient top channel-name banner shown on zap (only where the
    now-playing card can't show — PiP or a very narrow video)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ZapBanner")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hide()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)

    def flash(self, text: str, msec: int = 3000) -> None:
        pw = self.parentWidget().width() if self.parentWidget() else 400
        avail = max(80, pw - 2 * _EDGE_TIGHT)
        fm = self.fontMetrics()
        # QSS padding (16px each side) + border live outside the text width.
        text = fm.elidedText(text, Qt.TextElideMode.ElideRight, max(40, avail - 36))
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
        self.move(max(0, (pw - self.width()) // 2), 16)


def _center_in_parent(w: QWidget, dy: int = 0) -> None:
    parent = w.parentWidget()
    if parent is None:
        return
    pw, ph = parent.width(), parent.height()
    w.move(max(0, (pw - w.width()) // 2), max(0, (ph - w.height()) // 2 + dy))


class StatusPanel(QFrame):
    """Centered glass panel with an optional spinner — "Connecting to…",
    "Loading channels…". Driven by VideoContainer.show_status()."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("VideoStatusPanel")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._spinner = _Spinner(20, self)
        self._label = _ElidedLabel("", self)
        self._label.setObjectName("VideoStatusText")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(18, 13, 22, 13)
        lay.setSpacing(12)
        lay.addWidget(self._spinner, 0, Qt.AlignmentFlag.AlignVCenter)
        lay.addWidget(self._label, 1)
        theme.add_shadow(self, blur=36, y=12, alpha=120, radius=14)  # #VideoStatusPanel r14
        self.hide()

    def set_status(self, text: str, busy: bool) -> None:
        self._label.setText(text)
        self._spinner.setVisible(busy)
        self._fit()

    def _fit(self) -> None:
        parent = self.parentWidget()
        cap = 520 if parent is None else max(160, min(520, parent.width() - 2 * _EDGE))
        self.setMaximumWidth(cap)
        self.adjustSize()
        _center_in_parent(self)


class IdleState(QWidget):
    """Empty state while nothing is loaded: a soft accent glow, an icon disc,
    a headline and a dim hint, centered on the (black) video surface."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("VideoIdle")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._icon = QLabel(self)
        self._icon.setObjectName("VideoIdleIcon")
        self._icon.setFixedSize(72, 72)
        self._icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._title = QLabel("", self)
        self._title.setObjectName("VideoIdleTitle")
        self._title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._title.setWordWrap(True)
        self._hint = QLabel("", self)
        self._hint.setObjectName("VideoIdleHint")
        self._hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._hint.setWordWrap(True)
        self._text_col = QWidget(self)
        col = QVBoxLayout(self._text_col)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(6)
        col.addWidget(self._title)
        col.addWidget(self._hint)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 24, 24, 24)
        lay.setSpacing(18)
        lay.addStretch(1)
        lay.addWidget(self._icon, 0, Qt.AlignmentFlag.AlignHCenter)
        lay.addWidget(self._text_col, 0, Qt.AlignmentFlag.AlignHCenter)
        lay.addStretch(1)
        self.set_text(
            "Pick a channel to start watching",
            "Choose one from the list — then use ↑ / ↓ to flip between channels.",
        )
        self.hide()

    def set_text(self, title: str, hint: str) -> None:
        self._title.setText(title)
        self._hint.setText(hint)
        self._hint.setVisible(bool(hint) and self.width() >= 260)  # see resizeEvent
        self._fit_text()
        # Icon colour read now (not at import) so an accent change applies.
        self._icon.setPixmap(nav_icon("live", theme.ACCENT_HI, 34).pixmap(34, 34))

    def resizeEvent(self, event) -> None:  # noqa: N802
        self._fit_text()
        # Too small for the full treatment (PiP-sized / a squeezed video
        # column): drop the hint first, then the headline, keeping the icon.
        self._text_col.setVisible(self.height() >= 200 and self.width() >= 170)
        self._hint.setVisible(bool(self._hint.text()) and self.width() >= 260)
        self._icon.setVisible(self.height() >= 110)
        super().resizeEvent(event)

    def _fit_text(self) -> None:
        # Word-wrapped labels inside an AlignHCenter'd item don't get
        # height-for-width from the layout (the hint's 2nd line was clipped),
        # so size the column explicitly for its width.
        width = max(120, min(380, self.width() - 48))
        self._text_col.setFixedWidth(width)
        for label in (self._title, self._hint):
            label.setFixedHeight(label.heightForWidth(width))

    def paintEvent(self, event) -> None:  # noqa: N802
        # Soft radial accent glow behind the icon — reads as "ready", not
        # as a dead black rectangle.
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        c = QPointF(self.width() / 2, self.height() / 2 - 20)
        radius = max(120.0, min(self.width(), self.height()) * 0.6)
        grad = QRadialGradient(c, radius)
        glow = QColor(theme.ACCENT)
        glow.setAlpha(40)
        grad.setColorAt(0.0, glow)
        glow.setAlpha(12)
        grad.setColorAt(0.45, glow)
        glow.setAlpha(0)
        grad.setColorAt(1.0, glow)
        p.fillRect(self.rect(), QBrush(grad))
        p.end()


class ReconnectOverlay(QWidget):
    """Centered panel for reconnect progress, final failure (+ Retry), and
    a finished movie/episode (+ Play again). Modes: "reconnecting",
    "failed", "finished" — ``mode`` is None while hidden."""

    def __init__(self, controller, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._controller = controller
        self.mode: str | None = None
        self.setObjectName("ReconnectPanel")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        self._spinner = _Spinner(28, self)
        self._icon = QLabel(self)
        self._icon.setObjectName("ReconnectIcon")
        self._icon.setFixedSize(46, 46)
        self._icon.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._label = QLabel("", self)
        self._label.setObjectName("ReconnectText")
        self._label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._label.setWordWrap(True)
        self._detail = QLabel("", self)
        self._detail.setObjectName("ReconnectDetail")
        self._detail.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._detail.setWordWrap(True)

        self._retry = QPushButton("Retry", self)
        self._retry.setObjectName("ReconnectRetry")
        self._retry.setCursor(Qt.CursorShape.PointingHandCursor)
        self._retry.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._retry.clicked.connect(self._on_retry)
        self._retry.hide()
        self._on_action = None  # show_failed's custom action (None = Retry)
        self._action_icon = "refresh"

        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 24)
        lay.setSpacing(0)
        lay.addWidget(self._spinner, 0, Qt.AlignmentFlag.AlignHCenter)
        lay.addWidget(self._icon, 0, Qt.AlignmentFlag.AlignHCenter)
        lay.addSpacing(14)
        lay.addWidget(self._label)
        lay.addSpacing(6)
        lay.addWidget(self._detail)
        # Gap above the action button — collapsed when there is no button
        # (reconnecting), or the panel keeps an empty band at the bottom.
        self._btn_gap = QSpacerItem(0, 18, QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        lay.addItem(self._btn_gap)
        lay.addWidget(self._retry, 0, Qt.AlignmentFlag.AlignHCenter)
        theme.add_shadow(self, blur=44, y=16, alpha=140, radius=16)  # #ReconnectPanel r16
        self.hide()

    def show_reconnecting(self, attempt: int) -> None:
        total = getattr(self._controller.watchdog, "max_attempts", 0)
        detail = f"Attempt {attempt} of {total}" if total else f"Attempt {attempt}"
        self._set("reconnecting", "Reconnecting…", detail, None)

    def show_failed(self, title: str = "Channel unavailable", detail: str | None = None,
                    action: str = "Retry", on_action=None, action_icon: str = "refresh") -> None:
        """The failure panel. ``on_action`` replaces the default Retry
        (e.g. "Switch to <backup feed>"); ``action_icon`` is its nav icon."""
        if detail is None:
            detail = (self._controller.last_error
                      or "The channel isn't responding. It may be offline right now.")
        self._on_action = on_action
        self._action_icon = action_icon
        self._set("failed", title, detail, action, icon="info")

    def show_finished(self, name: str) -> None:
        self._on_action = None
        self._action_icon = "refresh"
        self._set("finished", "Finished", clean_name(name) if name else "", "Play again",
                  icon="check_circle")

    def _set(self, mode: str, title: str, detail: str, action: str | None,
             icon: str | None = None) -> None:
        self.mode = mode
        self._label.setText(title)
        self._detail.setText(detail)
        self._detail.setVisible(bool(detail))
        self._spinner.setVisible(mode == "reconnecting")
        self._icon.setVisible(icon is not None)
        if icon is not None:
            self._icon.setPixmap(nav_icon(icon, theme.TEXT, 22).pixmap(22, 22))
        if action:
            self._retry.setText(action)
            self._retry.setIcon(nav_icon(self._action_icon, theme.WHITE, 16))
            self._retry.setIconSize(QSize(16, 16))
        self._retry.setVisible(bool(action))
        self._btn_gap.changeSize(0, 18 if action else 0,
                                 QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        for lay in self.findChildren(QLayout):
            lay.invalidate()
        self.layout().invalidate()
        self._show()

    def hide_overlay(self) -> None:
        self.mode = None
        self.hide()

    def _on_retry(self) -> None:
        action = self._on_action
        self.hide_overlay()
        if action is not None:
            action()
        else:
            self._controller.retry()

    def _show(self) -> None:
        self._fit()
        self.show()
        self.raise_()

    def _fit(self) -> None:
        parent = self.parentWidget()
        width = 380 if parent is None else max(200, min(380, parent.width() - 2 * _EDGE))
        self.setFixedWidth(width)
        lay = self.layout()
        height = lay.totalHeightForWidth(width) if lay.hasHeightForWidth() else lay.totalSizeHint().height()
        self.setFixedHeight(max(height, lay.totalMinimumSize().height()))
        _center_in_parent(self)

    def _reposition(self) -> None:
        # isHidden, not isVisible: a resize while the player page is off
        # screen must still re-center a panel that will show on return.
        if not self.isHidden():
            self._fit()


class Toast(QLabel):
    """Transient warning (auto-hides), floated just above the OSD bar."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Toast")
        self.setWordWrap(True)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hide()
        self._bottom = 96  # distance from the parent's bottom edge
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)

    def flash(self, text: str, msec: int = 6000) -> None:
        self.setText(text)
        self.setFixedWidth(min(560, max(220, self.parentWidget().width() - 2 * _EDGE)))
        self.adjustSize()
        self.show()
        self.raise_()
        self._reposition()
        self._timer.start(msec)

    def set_bottom_offset(self, px: int) -> None:
        self._bottom = px
        if not self.isHidden():
            self._reposition()

    def _reposition(self) -> None:
        if self.parentWidget() is None:
            return
        pw, ph = self.parentWidget().width(), self.parentWidget().height()
        self.move(max(0, (pw - self.width()) // 2), max(0, ph - self.height() - self._bottom))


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
        if direction == "bottomright":  # the one visible grip brightens on hover
            self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.hide()
        self._start_global = None
        self._start_rect: QRect | None = None

    def paintEvent(self, event) -> None:  # noqa: N802
        if self._dir != "bottomright":
            return  # the rest are invisible (cursor-only)
        p = QPainter(self)
        w, h = self.width(), self.height()
        c = QColor(theme.TEXT_HI)
        c.setAlpha(230 if self.underMouse() or self._start_rect is not None else 95)
        p.fillRect(w - 10, h - 4, 7, 2, c)
        p.fillRect(w - 4, h - 10, 2, 7, c)
        p.end()

    def event(self, event) -> bool:  # noqa: A003
        if self._dir == "bottomright" and event.type() in (
            QEvent.Type.HoverEnter, QEvent.Type.HoverLeave
        ):
            self.update()
        return super().event(event)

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
        if self._dir == "bottomright":
            self.update()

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


def _number_tile(text: str, size: int) -> QPixmap:
    """A glass tile with the channel number in bold mono (logical ``size``)."""
    dpr = device_pixel_ratio()
    pm = QPixmap(round(size * dpr), round(size * dpr))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    rect = QRectF(0.5, 0.5, size - 1, size - 1)
    p.setPen(QPen(QColor(255, 255, 255, 40), 1))
    p.setBrush(QColor(theme.RAISED))
    p.drawRoundedRect(rect, 10, 10)
    px = 16 if len(text) <= 3 else (13 if len(text) == 4 else 11)
    p.setFont(theme.mono(px, QFont.Weight.Bold))
    p.setPen(QColor(theme.WHITE))
    p.drawText(rect, int(Qt.AlignmentFlag.AlignCenter), text[:5])
    p.end()
    return pm


class VideoBadges(QWidget):
    """Top-right video overlay (left of the gear): resolution tier badge
    (4K gold / FHD·HD green — the design's signal colours), HDR and frame-rate
    badges, and a wall clock. Mouse-transparent; follows the gear button's
    visibility (see ``VideoContainer._sync_badges``)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("VideoBadges")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self._res = self._badge()
        self._hdr = self._badge("HDR")
        self._fps = self._badge()
        for b in (self._res, self._hdr, self._fps):
            row.addWidget(b, 0, Qt.AlignmentFlag.AlignVCenter)
        self._clock = QLabel(self)
        self._clock.setObjectName("VideoClock")
        self._clock.setFont(theme.mono(14, QFont.Weight.Medium))
        self._clock.setContentsMargins(6, 0, 0, 0)
        row.addWidget(self._clock, 0, Qt.AlignmentFlag.AlignVCenter)
        self._key = None
        self._tick = QTimer(self)
        self._tick.setInterval(10_000)
        self._tick.timeout.connect(self._update_clock)
        self._update_clock()
        self.set_video(None, None, False)

    def _badge(self, text: str = "") -> QLabel:
        b = QLabel(text, self)
        b.setObjectName("VideoBadge")
        b.setFont(theme.track(theme.mono(11, QFont.Weight.Bold), 1))
        b.setAlignment(Qt.AlignmentFlag.AlignCenter)
        return b

    def _update_clock(self) -> None:
        self._clock.setText(time.strftime("%H:%M"))

    def showEvent(self, event) -> None:  # noqa: N802
        self._update_clock()
        self._tick.start()
        super().showEvent(event)

    def hideEvent(self, event) -> None:  # noqa: N802
        self._tick.stop()
        super().hideEvent(event)

    def set_video(self, size: tuple[int, int] | None, fps: float | None, hdr: bool) -> None:
        tier = None
        if size:
            w, h = size
            if h >= 2000 or w >= 3500:
                tier = ("4K", "uhd")
            elif h >= 1000 or w >= 1900:
                tier = ("FHD", "hd")
            elif h >= 700 or w >= 1200:
                tier = ("HD", "hd")
            else:
                tier = ("SD", "")
        fps_text = f"{round(fps)} FPS" if fps else ""
        key = (tier, fps_text, bool(hdr and size))
        if key == self._key:
            return
        self._key = key
        self._res.setVisible(tier is not None)
        if tier:
            self._res.setText(tier[0])
            self._res.setProperty("tone", tier[1])
            self._res.style().unpolish(self._res)
            self._res.style().polish(self._res)
        self._hdr.setVisible(key[2])
        self._fps.setText(fps_text)
        self._fps.setVisible(bool(fps_text))
        self.layout().invalidate()
        self.adjustSize()


def _rounded_art(pix: QPixmap, size: QSize, radius: float, cover: bool) -> QPixmap:
    """``pix`` fitted into a ``size`` tile with rounded corners, at the
    screen's pixel ratio: ``cover`` crops it to fill the tile (the VOD
    poster), otherwise it is fitted whole and centred."""
    dpr = device_pixel_ratio()
    w, h = size.width(), size.height()
    out = QPixmap(round(w * dpr), round(h * dpr))
    out.setDevicePixelRatio(dpr)
    out.fill(Qt.GlobalColor.transparent)
    mode = (Qt.AspectRatioMode.KeepAspectRatioByExpanding if cover
            else Qt.AspectRatioMode.KeepAspectRatio)
    scaled = pix.scaled(out.size(), mode, Qt.TransformationMode.SmoothTransformation)
    sw, sh = scaled.width() / dpr, scaled.height() / dpr
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    clip = QPainterPath()
    clip.addRoundedRect(QRectF(0, 0, w, h), radius, radius)
    p.setClipPath(clip)
    p.drawPixmap(QRectF((w - sw) / 2, (h - sh) / 2, sw, sh), scaled, QRectF(scaled.rect()))
    p.end()
    return out


def _fmt_runtime(seconds: float) -> str:
    """``1h 40m`` / ``45m`` for the VOD card's second line."""
    mins = max(1, round(seconds / 60))
    return f"{mins // 60}h {mins % 60:02d}m" if mins >= 60 else f"{mins}m"


class NowPlayingCard(QWidget):
    """Top-left video overlay: channel logo/initials + name + LIVE pill, the
    current programme, and a start—progress—end time row. Shows/hides with the
    OSD. Data is fed in by the main window (logo + EPG); no network here.

    VOD (V9): a 2:3 poster slot instead of the square logo, and one quiet
    second line — "Movie · 1993 · 1h 40m" / "S1 · E3 · Pilot" — instead of
    the programme + time row (``set_vod_details`` / ``set_runtime``)."""

    MAX_WIDTH = 440
    MIN_WIDTH = 240  # below this the owner hides the card instead
    # Art slots (#NowPlayingLogo, 1px border, radius 10 / 8 in QSS).
    _LOGO = QSize(44, 44)
    _POSTER = QSize(30, 44)

    def __init__(self, parent: QWidget | None = None, frame_sync: _FrameSync | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("NowPlayingCard")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._has_channel = False
        self._vod = False
        self._vod_parts: list[str] | None = None
        self._vod_runtime = False  # append the runtime once mpv knows it
        self._runtime = ""

        self._logo = QLabel(self)
        self._logo.setObjectName("NowPlayingLogo")
        self._logo.setFixedSize(self._LOGO)
        self._logo.setAlignment(Qt.AlignmentFlag.AlignCenter)

        # Long names/programmes elide with "…" to the card's width instead of
        # being hard-clipped mid-word (VOD titles are routinely 60+ chars).
        self._name = _ElidedLabel("", self)
        self._name.setObjectName("NowPlayingName")
        # Small red-tint pulsing chip (design: padding 2x7/radius 6) — NOT
        # the bigger hero-style #LivePill (padding 4x10/radius 7). A QFrame,
        # not a plain QWidget, so its QSS padding/border actually apply.
        self._live = QFrame(self)
        self._live.setObjectName("LiveChipRed")
        self._live.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        live_row = QHBoxLayout(self._live)
        live_row.setContentsMargins(0, 0, 0, 0)
        live_row.setSpacing(4)
        # The pulse repaints just after a video frame (see _FrameSync).
        dot = theme.LiveDot(theme.LIVE, 5, schedule=frame_sync.call_soon if frame_sync else None)
        live_row.addWidget(dot, 0, Qt.AlignmentFlag.AlignVCenter)
        live_text = QLabel("LIVE")
        live_text.setObjectName("LiveChipRedText")
        live_text.setFont(theme.mono(9, QFont.Weight.Bold))
        live_row.addWidget(live_text)
        name_row = QHBoxLayout()
        name_row.setSpacing(9)
        name_row.addWidget(self._name)
        name_row.addWidget(self._live, 0, Qt.AlignmentFlag.AlignVCenter)
        name_row.addStretch(1)

        self._program = _ElidedLabel("", self)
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
        time_row.addWidget(self._progress, 0, Qt.AlignmentFlag.AlignVCenter)
        time_row.addWidget(self._end)
        time_row.addStretch(1)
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
        root.addLayout(col, 1)
        self.setMaximumWidth(self.MAX_WIDTH)
        theme.add_shadow(self, blur=36, y=12, alpha=110, radius=14)  # #NowPlayingCard r14
        self.hide()

    def set_max_width(self, width: int) -> None:
        """Cap the card to the room the video column actually has."""
        width = max(self.MIN_WIDTH, min(self.MAX_WIDTH, width))
        if width != self.maximumWidth():
            self.setMaximumWidth(width)
            self._fit_content()

    def set_live(self, live: bool) -> None:
        """Show/hide the pulsing LIVE chip — hidden for VOD (movie/episode)
        playback, where nothing is 'live'."""
        self._live.setVisible(live)
        self._fit_content()

    def set_channel(
        self, name: str, logo: QPixmap | None = None, live: bool = True,
        number: int | None = None,
    ) -> None:
        self._has_channel = bool(name)
        self._name.setText(clean_name(name))
        self._live.setVisible(live)  # a movie/episode isn't "LIVE"
        self._set_vod(not live)
        if logo is not None and not logo.isNull():
            self.set_logo(logo)
        elif live and number:
            # The design's mono channel-number tile until a real logo lands.
            self._logo.setPixmap(_number_tile(str(number), 44))
        elif live:
            self._logo.setPixmap(placeholder_pixmap(name, self._LOGO, 10, 15))
        else:
            self._logo.setPixmap(placeholder_pixmap(name, self._POSTER, 8, 12))
        self.clear_program()
        self._fit_content()

    def _set_vod(self, vod: bool) -> None:
        """Square logo slot (live) or 2:3 poster slot (movie / episode)."""
        self._vod_parts, self._runtime = None, ""
        if vod == self._vod:
            return
        self._vod = vod
        self._logo.setFixedSize(self._POSTER if vod else self._LOGO)
        self._logo.setProperty("vod", vod)
        self._logo.style().unpolish(self._logo)
        self._logo.style().polish(self._logo)

    def set_vod_details(self, title: str, parts: list[str], runtime: bool = True) -> None:
        """VOD: the card's title (the movie, or the series of an episode)
        and its second line from ``parts`` ("Movie", "1993"), joined by
        " · "; ``runtime`` appends the length once mpv knows it."""
        if title:
            self._name.setText(clean_name(title))
        self._vod_parts = [p for p in parts if p]
        self._vod_runtime = runtime
        self._show_vod_line()

    def set_runtime(self, seconds: float | None) -> None:
        """The playing title's duration (VOD stats tick); shown once."""
        if self._vod_parts is None or not self._vod_runtime or self._runtime or not seconds:
            return
        self._runtime = _fmt_runtime(seconds)
        self._show_vod_line()

    def _show_vod_line(self) -> None:
        line = " · ".join(self._vod_parts + ([self._runtime] if self._runtime else []))
        self._program.setText(line)
        self._program.setVisible(bool(line))
        self._time_box.hide()
        self._fit_content()

    def clear(self) -> None:
        """Forget the channel (nothing loaded any more) and hide."""
        self._has_channel = False
        self._name.setText("")
        self._vod_parts, self._runtime = None, ""
        self.clear_program()
        self.hide()

    def set_logo(self, logo: QPixmap) -> None:
        """A real logo (the shared logo tile: fitted whole, light plate when
        it is dark) or, for VOD, the poster (cover-cropped) — inside the
        slot's 1px border, corners rounded to match it."""
        if logo is None or logo.isNull():
            return
        if self._vod:
            inner = QSize(self._POSTER.width() - 2, self._POSTER.height() - 2)
            self._logo.setPixmap(_rounded_art(logo, inner, 7, cover=True))
        else:
            self._logo.setPixmap(logo_tile(logo, self._LOGO.width() - 2, 9, inset=4))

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
        self._fit_content()

    def clear_program(self) -> None:
        self._program.hide()
        self._time_box.hide()

    def has_channel(self) -> bool:
        return self._has_channel

    def _fit_content(self) -> None:
        # Layouts cache their size hints until the next event-loop pass —
        # and invalidating the top one leaves the nested rows' caches — so a
        # bare adjustSize() right after hiding the programme rows (or
        # switching to a short VOD title) kept the previous card's size.
        for lay in self.findChildren(QLayout):
            lay.invalidate()
        self.layout().invalidate()
        self.adjustSize()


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
        # Letterbox black comes from theme (`QWidget#VideoSurface`). It must
        # NOT be a selector-less local stylesheet: that cascades into every
        # overlay child and turns the glass panels into opaque black slabs.
        self.setObjectName("VideoSurface")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setMouseTracking(True)

        self._controller = controller
        self.video = video_widget
        self.video.setParent(self)
        self.video.setMouseTracking(True)
        self.video.installEventFilter(self)

        self.idle_state = IdleState(self)
        self.osd = OsdBar(controller, self)
        self.channel_label = ChannelLabel(self)
        self.status_panel = StatusPanel(self)
        self.reconnect = ReconnectOverlay(controller, self)
        self.toast = Toast(self)
        # Overlay repaints that can wait a frame run just after one (see
        # _FrameSync: inside a frame's repaint they'd repaint every overlay).
        self._frame_sync = _FrameSync(self, self.video)
        self.now_playing = NowPlayingCard(self, self._frame_sync)
        # Small top-right utility button (reload channel / toggle HLS) — the
        # design's player screen keeps small icon buttons floating over the
        # video rather than a separate header strip; MainWindow attaches the
        # menu (this widget only owns the button + its placement).
        self.gear_btn = QPushButton(self)
        self.gear_btn.setObjectName("VideoGearBtn")
        self.gear_btn.setIcon(nav_icon("settings", theme.OSD_TEXT, 17))
        self.gear_btn.setIconSize(QSize(17, 17))
        self.gear_btn.setFixedSize(40, 40)
        self.gear_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.gear_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.gear_btn.setToolTip("Channel options")
        # Quality badges + clock ride along left of the gear (same show/hide
        # lifecycle — mirrored from the gear's own events, see eventFilter).
        self.badges = VideoBadges(self)
        self.badges.hide()
        self.gear_btn.installEventFilter(self)
        self.now_playing.installEventFilter(self)  # its width decides badge room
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
        self._idle = False
        self._status_text: str | None = None
        self._drag_offset = None

        # Keepalive repaints during a native (OS) window drag, so the video
        # keeps playing while Windows runs its modal move-loop.
        self._drag_keepalive = QTimer(self)
        self._drag_keepalive.setInterval(15)
        self._drag_keepalive.timeout.connect(self.video.update)

        # Live stats (resolution + behind-live / VOD timeline) refresh loop.
        # Runs only while something is loaded, this view is on screen AND
        # the OSD (which shows every readout it feeds) is up — see
        # _sync_stats_timer.
        # Each tick's label/bar repaints run just after the next video frame.
        self._stats_timer = QTimer(self)
        self._stats_timer.setInterval(_STATS_INTERVAL_MS)
        self._stats_timer.timeout.connect(
            lambda: self._frame_sync.call_soon(self._update_live_stats)
        )

        # Controller / watchdog wiring.
        controller.channel_changed.connect(self._on_channel_changed)
        # Safety net: any user-initiated (re)load clears a showing overlay.
        controller.channel_changed.connect(self.reconnect.hide_overlay)
        controller.hwdec_warning.connect(self.toast.flash)
        controller.watchdog.reconnecting.connect(self._on_reconnecting)
        controller.watchdog.recovered.connect(self._on_recovered)
        controller.watchdog.failed.connect(self._on_watchdog_failed)
        # Newer controller signals (tolerate an older controller build).
        for sig, slot in (
            ("playback_started", self._on_playback_started),
            ("playback_error", self._on_playback_error),
            ("playback_finished", self._on_playback_finished),
            ("stopped", self._on_stopped),
        ):
            if hasattr(controller, sig):
                getattr(controller, sig).connect(slot)

        # Nothing is loaded yet: start on the empty state.
        self.set_idle(controller.current_stream is None)
        if not self._idle:
            self._show_osd()

    # -- theming ---------------------------------------------------------- #
    def refresh_theme(self) -> None:
        """Re-apply the (possibly re-accented) scoped OSD sheet and the
        icons that bake a theme colour. Call after theme.set_accent() if the
        accent is switched without rebuilding the window."""
        self.osd.setStyleSheet(theme.OSD_STYLE)
        self.osd._refresh_lowlat(self._controller.low_latency)
        self.gear_btn.setIcon(nav_icon("settings", theme.OSD_TEXT, 17))
        self.idle_state.set_text(self.idle_state._title.text(), self.idle_state._hint.text())
        self.update()

    # -- layout --------------------------------------------------------- #
    def _edge(self) -> int:
        """Overlay inset from the video edges (0 in PiP, tighter when the
        video column is narrow)."""
        if self._pip:
            return 0
        return _EDGE if self.width() >= 560 else _EDGE_TIGHT

    def _place_osd(self) -> None:
        """(Re)apply the OSD geometry — also needed outside resizeEvent, since
        the bar grows a seek row in VOD mode (its sizeHint height changes)."""
        bar_h = self.osd.sizeHint().height()
        # Floating OSD: inset from the edges so it reads as a rounded card (the
        # redesign's floating control bar). PiP is too small for margins.
        m = self._edge()
        self.osd.setGeometry(m, self.height() - bar_h - m, max(0, self.width() - 2 * m), bar_h)
        # Keep transient toasts clear of the bar.
        self.toast.set_bottom_offset(bar_h + m + 12)

    def _card_room(self) -> int:
        """Width available to the now-playing card beside the gear button."""
        m = self._edge()
        return self.width() - 2 * m - self.gear_btn.width() - 12

    def _card_fits(self) -> bool:
        return not self._pip and self._card_room() >= NowPlayingCard.MIN_WIDTH

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt override)
        self.video.setGeometry(self.rect())
        self.idle_state.setGeometry(self.rect())
        self._place_osd()
        m = self._edge()
        self.now_playing.set_max_width(self._card_room())
        self.now_playing.move(m, m)
        self.gear_btn.move(self.width() - self.gear_btn.width() - m, m)
        if not self._card_fits():
            self.now_playing.hide()
        elif self.now_playing.isHidden() and self.now_playing.has_channel():
            # Grew back past the threshold (e.g. the window re-showing at its
            # full size after PiP passes through a tiny intermediate size).
            self._reveal_overlays()
        self._restack()
        self._layout_resize_handles()
        self.channel_label._reposition()
        self.reconnect._reposition()
        if not self.status_panel.isHidden():
            self.status_panel._fit()
        self.toast._reposition()
        super().resizeEvent(event)

    def _restack(self) -> None:
        """Z-order, bottom to top: video, idle state, OSD/card/gear, banner,
        status, reconnect panel, toast (resize grips on top in PiP)."""
        self.idle_state.raise_()
        self.osd.raise_()
        self.now_playing.raise_()
        self.gear_btn.raise_()
        self.badges.raise_()
        self.channel_label.raise_()
        self.status_panel.raise_()
        self.reconnect.raise_()
        self.toast.raise_()
        if self._pip:
            for handle in self._resize_handles:
                handle.raise_()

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

    # -- visibility: stats polling only while on screen ------------------ #
    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._sync_stats_timer()

    def hideEvent(self, event) -> None:  # noqa: N802
        super().hideEvent(event)
        self._sync_stats_timer()

    def _sync_stats_timer(self) -> None:
        want = (
            self.isVisible() and self._controller.current_stream is not None
            and not self.osd.isHidden()
        )
        if want and not self._stats_timer.isActive():
            self._stats_timer.start()
            self._update_live_stats()  # don't wait a whole tick to fill in
        elif not want and self._stats_timer.isActive():
            self._stats_timer.stop()

    # -- overlay activity ---------------------------------------------- #
    def _sync_badges(self) -> None:
        """Place the quality badges left of the gear and show them exactly
        when the gear shows — unless they'd collide with the now-playing card
        or there's nothing to say yet. Also tells the OSD which readouts the
        card / badges already carry (V9), judged for the OSD-up state so the
        answer doesn't flip as the overlays auto-hide."""
        b, g = self.badges, self.gear_btn
        b.adjustSize()
        x = g.x() - b.width() - 10
        b.move(x, g.y() + (g.height() - b.height()) // 2)
        card = self.now_playing
        beside_card = x > card.geometry().right() + 16
        has_content = b._key is not None and any(w.isVisibleTo(b) for w in (b._res, b._fps))
        want = g.isVisible() and (card.isHidden() or beside_card) and has_content
        if want != b.isVisible():
            b.setVisible(want)
        if want:
            b.raise_()
        card_up = card.has_channel() and self._card_fits()
        res_badge = (not self._pip and has_content and b._res.isVisibleTo(b)
                     and (beside_card or not card_up))
        self.osd.set_shown_elsewhere(card_up, res_badge)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is self.gear_btn or obj is self.now_playing:
            if event.type() in (QEvent.Type.Show, QEvent.Type.Hide, QEvent.Type.Move,
                                QEvent.Type.Resize):
                self._sync_badges()
            return False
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
                if not self._idle:
                    self.fullscreen_requested.emit()
                return True
        return super().eventFilter(obj, event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        self._show_osd()
        super().mouseMoveEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if not self._pip and not self._idle:
            self.fullscreen_requested.emit()
        super().mouseDoubleClickEvent(event)

    def set_fullscreen(self, on: bool) -> None:
        self._fullscreen = on
        self._show_osd()

    # -- status / empty states ------------------------------------------ #
    # Public contract used by MainWindow.
    def show_status(self, text: str, busy: bool = True) -> None:
        """Show a centered status panel over the video, e.g. "Loading
        channels…" or "Connecting to BBC One…". ``busy`` adds a spinner.
        Replaces any status already showing; cleared by clear_status() or
        automatically once playback actually starts."""
        self._status_text = text
        self.status_panel.set_status(text, busy)
        # A failure/reconnect panel says more than a generic status would.
        if self.reconnect.mode is not None:
            self.status_panel.hide()
        else:
            self.status_panel.show()
            self.status_panel.raise_()
        self._sync_idle_visibility()

    def clear_status(self) -> None:
        """Hide the status panel (no-op if none is showing)."""
        self._status_text = None
        self.status_panel.hide()
        self._sync_idle_visibility()

    def set_idle(self, idle: bool, title: str | None = None, hint: str | None = None) -> None:
        """Show/hide the idle empty state used when nothing is loaded at all
        ("Pick a channel to start watching"). ``title``/``hint`` override the
        default copy (e.g. for a Movies context). While idle the OSD, gear,
        now-playing card and buffer strip stay hidden."""
        if title is not None or hint is not None:
            self.idle_state.set_text(
                title if title is not None else self.idle_state._title.text(),
                hint if hint is not None else self.idle_state._hint.text(),
            )
        self._idle = bool(idle)
        if self._idle:
            self._hide_timer.stop()
            self.osd.hide()
            self.now_playing.hide()
            self.gear_btn.hide()
            self.unsetCursor()
            self._sync_stats_timer()
        self._sync_idle_visibility()

    def is_idle(self) -> bool:
        return self._idle

    def _sync_idle_visibility(self) -> None:
        # A status panel ("Loading channels…") replaces the idle copy rather
        # than stacking a second centered block on top of it.
        show = self._idle and self._status_text is None
        self.idle_state.setVisible(show)
        if show:
            # (Created right after the video, so it already stacks above the
            # video and below every other overlay.)
            self.idle_state.setGeometry(self.rect())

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
        # resizeEvent re-places the card/gear for the new edge inset, but the
        # window may not change size on the way out — do it here too.
        m = self._edge()
        self.now_playing.move(m, m)
        self.gear_btn.move(self.width() - self.gear_btn.width() - m, m)
        self._show_osd()
        # _show_osd only restacks on a hidden->shown transition and the OSD
        # is usually already up (PiP shows it on every mouse move), so bring
        # the card + gear back explicitly on the way out.
        self._reveal_overlays()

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
        if self._idle:
            return  # nothing to control while nothing is loaded
        # Only restack/repaint when actually transitioning hidden -> shown.
        # Doing the raises on every mouse-move made PiP window-dragging stutter.
        if self.osd.isHidden():
            self.osd.show()
            self.osd.raise_()
            if self._pip:
                for handle in self._resize_handles:
                    handle.raise_()
            else:
                self._reveal_overlays()
            self.unsetCursor()
            self._sync_stats_timer()  # fresh readouts the moment it shows
        self._hide_timer.start(_OSD_HIDE_MS)

    def _reveal_overlays(self) -> None:
        """Show the now-playing card + gear alongside a visible OSD. The one
        place that decides it, so channel changes, OSD reveal and leaving
        PiP can't drift apart."""
        if self._idle or self._pip or self.osd.isHidden():
            return
        if self.now_playing.has_channel() and self._card_fits():
            m = self._edge()
            self.now_playing.move(m, m)
            self.now_playing.show()
            self.now_playing.raise_()
        self.gear_btn.show()
        self.gear_btn.raise_()

    def _maybe_hide_osd(self) -> None:
        if self._controller.paused:
            self._hide_timer.start(_OSD_HIDE_MS)
            return
        if self.osd.underMouse() or self.gear_btn.underMouse() or (
            self.gear_btn.menu() is not None and self.gear_btn.menu().isVisible()
        ):
            self._hide_timer.start(_OSD_HIDE_MS)
            return
        self.osd.hide()
        self.now_playing.hide()
        self.gear_btn.hide()
        self._sync_stats_timer()  # nothing on screen to refresh
        if self._fullscreen:
            self.setCursor(QCursor(Qt.CursorShape.BlankCursor))

    # -- controller callbacks ------------------------------------------ #
    def _on_channel_changed(self, stream) -> None:
        if stream is None:
            self._on_stopped()
            return
        name = getattr(stream, "name", "") or ""
        display = clean_name(name) if name else ""
        live = getattr(stream, "kind", "live") == "live"
        # First, so show_status below doesn't defer to a stale failure panel.
        self.reconnect.hide_overlay()
        self.set_idle(False)
        self.osd.set_live_mode(live)
        self.osd.reset_timeline()
        self._place_osd()  # the bar gains/loses the seek row between modes
        self.osd.set_channel_name(display)
        self.osd.sync_from_controller()
        self._sync_stats_timer()
        if name:
            # logo + program fed by main window; no LIVE chip on VOD
            self.now_playing.set_channel(name, live=live, number=getattr(stream, "num", None))
            if not self._card_fits():
                # The card names the channel; only flash the banner where the
                # card can't show (PiP / a very narrow video column).
                self.channel_label.flash(display)
            self._show_osd()
            self._reveal_overlays()
        self._sync_badges()  # the OSD's name/res tiers follow the new card
        if not getattr(self._controller, "has_started", False):
            verb = "Tuning in to" if live else "Loading"
            self.show_status(f"{verb} {display}…" if display else "Connecting…")

    def _on_playback_started(self) -> None:
        self.clear_status()
        # A late start after a VOD "couldn't play" (slow server) supersedes
        # it. (Live reconnect progress is cleared by the watchdog itself.)
        if self.reconnect.mode in ("failed", "finished"):
            self.reconnect.hide_overlay()

    def _on_playback_error(self, message: str) -> None:
        self.clear_status()
        self.reconnect.show_failed("Couldn't play this title", message)

    def _on_playback_finished(self) -> None:
        self.clear_status()
        stream = self._controller.current_stream
        self.reconnect.show_finished(getattr(stream, "name", "") if stream else "")
        self.osd.mark_finished()
        self._show_osd()

    def _on_reconnecting(self, attempt: int) -> None:
        self.clear_status()
        self.reconnect.show_reconnecting(attempt)

    def _on_recovered(self) -> None:
        if self.reconnect.mode in ("reconnecting", "failed"):
            self.reconnect.hide_overlay()

    def _on_watchdog_failed(self) -> None:
        self.clear_status()
        self.reconnect.show_failed()

    def _on_stopped(self) -> None:
        """Nothing is loaded any more: blank every readout, go idle."""
        self.clear_status()
        self.reconnect.hide_overlay()
        self.channel_label.hide()
        self.now_playing.clear()
        self.osd.set_channel_name("")
        self.osd.reset_timeline()
        self.osd.set_buffer(0.0)
        self._sync_stats_timer()
        self.set_idle(True)

    def _update_live_stats(self) -> None:
        c = self._controller
        if c.current_stream is None:
            self._sync_stats_timer()
            return
        fmt = getattr(c, "video_format", None)
        fps, hdr = fmt() if fmt else (None, False)
        self.badges.set_video(c.video_size(), fps, hdr)
        self._sync_badges()
        if not c.is_live:
            # VOD: drive the seek timeline instead of the live readouts.
            dur = c.duration()
            self.osd.update_vod_stats(c.video_size(), c.position(), dur)
            self.now_playing.set_runtime(dur)
            return
        behind = c.seconds_behind_live()
        self.osd.update_live_stats(c.video_size(), behind)
        # Buffer health relative to the active readahead target. Uses the raw
        # cache span, not seconds_behind_live(), which now includes live drift.
        buffered = c.buffered_seconds()
        target = 3.0 if c.low_latency else 20.0
        self.osd.set_buffer((buffered / target) if buffered else 0.0)
