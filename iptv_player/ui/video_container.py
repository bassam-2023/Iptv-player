"""Video area: the mpv GL widget plus composited overlay widgets.

Overlays are children of this container (siblings drawn on top of the
``QOpenGLWidget`` by Qt's compositor):

* :class:`OsdBar`        — bottom control strip (pause, mute+volume, behind-live
                           readout, Low Latency toggle, Picture-in-Picture,
                           fullscreen), auto-hides on mouse inactivity.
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

from PySide6.QtCore import QEvent, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QCursor, QLinearGradient, QPainter
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

log = logging.getLogger(__name__)

_OSD_HIDE_MS = 3000
_STATS_INTERVAL_MS = 1000

_GLOW = (0x38, 0xE1, 0xFF)  # neon cyan

_OSD_STYLE = """
QWidget#OsdBar {
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(14,20,30,140), stop:1 rgba(9,13,20,222));
    border-top: 1px solid rgba(120,200,255,45);
}
QLabel { color: #d9e2f0; background: transparent; }
QLabel#DelayLabel { color: #7fd8ff; }
QPushButton {
    color: #e6eef9;
    background: rgba(255,255,255,16);
    border: 1px solid rgba(255,255,255,32);
    border-radius: 9px;
    padding: 6px 12px;
    min-width: 34px;
}
QPushButton:hover {
    background: rgba(80,180,255,55);
    border-color: rgba(120,210,255,150);
    color: #ffffff;
}
QPushButton:checked {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #2f8fd6, stop:1 #38e1ff);
    border-color: #7fe6ff;
    color: #06121a;
}
QSlider::groove:horizontal {
    height: 4px; background: rgba(255,255,255,55); border-radius: 2px;
}
QSlider::handle:horizontal {
    width: 12px; margin: -5px 0; border-radius: 6px; background: #eaf6ff;
}
QSlider::sub-page:horizontal {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #4d8cff, stop:1 #38e1ff);
    border-radius: 2px;
}
"""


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
        p.fillRect(self.rect(), QColor(255, 255, 255, 20))
        width = int(self.width() * self._frac)
        if width > 0:
            grad = QLinearGradient(0, 0, max(1, self.width()), 0)
            grad.setColorAt(0.0, QColor(0x4D, 0x8C, 0xFF))
            grad.setColorAt(1.0, QColor(*_GLOW))
            p.fillRect(0, 0, width, self.height(), QBrush(grad))
        p.end()


class OsdBar(QWidget):
    """Bottom control strip. Talks to the controller; reflects its state."""

    fullscreen_requested = Signal()
    pip_requested = Signal()

    def __init__(self, controller, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("OsdBar")
        self._controller = controller
        self._channel_name = ""
        self.setStyleSheet(_OSD_STYLE)

        self.btn_pause = QPushButton("⏸", self)
        self.btn_pause.setToolTip("Play/Pause (Space)")
        self.btn_mute = QPushButton("🔊", self)
        self.btn_mute.setToolTip("Mute (M)")

        self.slider_vol = QSlider(Qt.Orientation.Horizontal, self)
        self.slider_vol.setRange(0, 100)
        self.slider_vol.setFixedWidth(120)
        self.slider_vol.setToolTip("Volume")

        self.lbl_channel = QLabel("", self)
        self.lbl_channel.setStyleSheet("font-weight: 600;")

        # "~Ns behind" live readout — sits to the LEFT of the Low Latency button.
        self.lbl_delay = QLabel("", self)
        self.lbl_delay.setObjectName("DelayLabel")
        self.lbl_delay.setToolTip("Approximate delay behind the live edge")

        self.btn_lowlat = QPushButton("Low Latency: OFF", self)
        self.btn_lowlat.setCheckable(True)
        self.btn_lowlat.setToolTip(
            "Toggle buffering. OFF = deep cache (smooth, ~20s behind live). "
            "ON = close to live (jitter-vulnerable). Reloads the channel."
        )

        self.btn_pip = QPushButton("⧉", self)
        self.btn_pip.setToolTip("Picture-in-Picture: float a small, always-on-top window (P)")

        self.btn_full = QPushButton("⛶", self)
        self.btn_full.setToolTip("Fullscreen (F)")

        # Thin reactive buffer bar across the top of the control strip.
        self.buffer_bar = BufferBar(self)

        controls = QHBoxLayout()
        controls.setContentsMargins(12, 8, 12, 8)
        controls.setSpacing(10)
        controls.addWidget(self.btn_pause)
        controls.addWidget(self.btn_mute)
        controls.addWidget(self.slider_vol)
        controls.addWidget(self.lbl_channel, 1)
        controls.addWidget(self.lbl_delay)
        controls.addWidget(self.btn_lowlat)
        controls.addWidget(self.btn_pip)
        controls.addWidget(self.btn_full)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.buffer_bar)
        layout.addLayout(controls)
        # Widgets to hide when the bar is too narrow (PiP/compact mode).
        self._compact_hidden = (
            self.slider_vol,
            self.lbl_channel,
            self.lbl_delay,
            self.btn_lowlat,
        )

        # Wire to controller / signals.
        self.btn_pause.clicked.connect(self._on_pause)
        self.btn_mute.clicked.connect(self._on_mute)
        self.slider_vol.valueChanged.connect(self._on_volume)
        self.btn_lowlat.toggled.connect(self._on_lowlat)
        self.btn_pip.clicked.connect(self.pip_requested)
        self.btn_full.clicked.connect(self.fullscreen_requested)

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

    def update_live_stats(self, size: tuple[int, int] | None, behind: float | None) -> None:
        """Refresh the in-video resolution suffix and the behind-live readout."""
        if size:
            w, h = size
            self.lbl_channel.setText(f"{self._channel_name}    {w}×{h}")
        else:
            self.lbl_channel.setText(self._channel_name)
        if behind is not None and behind >= 1:
            self.lbl_delay.setText(f"~{behind:.0f}s behind")
        else:
            self.lbl_delay.setText("")

    def set_buffer(self, fraction: float) -> None:
        self.buffer_bar.set_fraction(fraction)

    def set_compact(self, compact: bool) -> None:
        """Hide secondary controls so the bar fits a small PiP window."""
        for w in self._compact_hidden:
            w.setVisible(not compact)

    def _refresh_pause(self, paused: bool) -> None:
        self.btn_pause.setText("▶" if paused else "⏸")

    def _refresh_mute(self, muted: bool) -> None:
        self.btn_mute.setText("🔇" if muted else "🔊")

    def _refresh_lowlat(self, on: bool) -> None:
        self.btn_lowlat.setText(f"Low Latency: {'ON' if on else 'OFF'}")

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
        self.setStyleSheet(
            "color: #ffffff; font-size: 20px; font-weight: 700;"
            "background-color: rgba(15,15,18,190); border-radius: 8px;"
            "padding: 8px 16px;"
        )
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
        self.setStyleSheet(
            "background-color: rgba(10,10,12,200); border-radius: 12px;"
        )
        self._label = QLabel("", self)
        self._label.setStyleSheet("color: #ffffff; font-size: 18px;")
        self._label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._retry = QPushButton("Retry", self)
        self._retry.setStyleSheet(
            "color:#fff; background:#2d7d46; border:none; border-radius:6px;"
            "padding:8px 18px; font-size:14px;"
        )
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
        self.setStyleSheet(
            "color:#fff; background-color: rgba(150,40,40,225); border-radius:8px;"
            "padding:8px 16px; font-size:13px;"
        )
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


class VideoContainer(QWidget):
    """Hosts the mpv GL widget and all overlays; manages OSD auto-hide + PiP."""

    fullscreen_requested = Signal()
    pip_requested = Signal()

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
        # Eight border resize grips (shown only in PiP).
        self._resize_handles = [_ResizeHandle(self, d) for d in _RESIZE_DIRECTIONS]

        self.osd.fullscreen_requested.connect(self.fullscreen_requested)
        self.osd.pip_requested.connect(self.pip_requested)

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
    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt override)
        self.video.setGeometry(self.rect())
        bar_h = self.osd.sizeHint().height()
        self.osd.setGeometry(0, self.height() - bar_h, self.width(), bar_h)
        self.osd.raise_()
        self.channel_label.raise_()
        self.reconnect.raise_()
        self.toast.raise_()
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
        if self._fullscreen:
            self.setCursor(QCursor(Qt.CursorShape.BlankCursor))

    # -- controller callbacks ------------------------------------------ #
    def _on_channel_changed(self, stream) -> None:
        name = getattr(stream, "name", "")
        self.osd.set_channel_name(name)
        self.osd.sync_from_controller()
        if name:
            self.channel_label.flash(name)

    def _update_live_stats(self) -> None:
        c = self._controller
        if c.current_stream is None:
            self.osd.update_live_stats(None, None)
            self.osd.set_buffer(0.0)
            return
        behind = c.seconds_behind_live()
        self.osd.update_live_stats(c.video_size(), behind)
        # Buffer health relative to the active readahead target.
        target = 3.0 if c.low_latency else 20.0
        self.osd.set_buffer((behind / target) if behind else 0.0)
