"""Small, dependency-free motion helpers (see DESIGN.md "Motion").

None of these use a QGraphicsEffect: an effect re-renders its widget's whole
subtree offscreen on every repaint (and, over the GL video, forces a full
window composition per frame). Everything here animates a plain value and
calls ``update()`` / ``QScrollBar.setValue()`` only while it is moving.

- ``install_smooth_scroll(area, orientation, duration_ms, step_px)`` — eased
  mouse-wheel NOTCHES for a scroll area (touchpads pass through untouched).
- ``animate_bar(bar, target, duration_ms)`` / ``scroll_target(bar)`` — eased
  programmatic scrolling (carousel paddles, "scroll to top").
- ``crossfade(stack, index, duration_ms, enabled)`` — page switch with a
  cheap fade of a snapshot of the outgoing page over the live new page.
- ``fade_in(widget, duration_ms)`` -> ``Fader`` — an opacity clock a widget's
  paintEvent reads, e.g. so an arriving logo/poster fades in.

Wheel smoothing and programmatic scrolls of the same bar share ONE animation
(``_BarAnimator``), so they retarget each other instead of fighting; any
value change they did not make (a handle drag, the keyboard, ``ensureVisible``,
``setValue`` from code) stops it.
"""

from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QElapsedTimer, QEvent, QObject, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtWidgets import QAbstractScrollArea, QApplication, QScrollBar, QStackedWidget, QWidget

_DIRECT = Qt.FindChildOption.FindDirectChildrenOnly


def _child(parent: QObject, name: str):
    """The helper object ``name`` previously attached to ``parent`` (helpers
    are QObject children, so they live exactly as long as their owner and
    survive Python wrapper churn), or None."""
    return parent.findChild(QObject, name, _DIRECT)


# --------------------------------------------------------------------------- #
#  Scroll-bar animation (shared by wheel smoothing + programmatic scrolls)
# --------------------------------------------------------------------------- #
class _BarAnimator(QObject):
    """One glide per QScrollBar: a cubic (Hermite) ease from where the bar is
    to the target that starts at the bar's CURRENT speed and ends at rest.

    A new target while gliding (the next wheel notch, a second paddle click)
    starts a new segment from the current position and speed, so a fast
    wheel spin is one continuous motion instead of a restart per notch. A
    glide from rest starts at ``_START_SPEED`` x the segment's average speed:
    gentle, unlike OutCubic's 3x, which covers most of the distance in the
    first frames and reads as a jump. Speed is capped at 3x the average (a
    Hermite ease ending at rest never overshoots below that). Driven by a
    precise ``_TICK_MS`` timer evaluating the curve by elapsed time, so a slow
    frame never slows the scroll down. Stops as soon as something else moves
    the bar or the user grabs the handle; keeps its target inside the bar's
    range when it changes."""

    NAME = "motion_bar_animator"
    _TICK_MS = 8
    _START_SPEED = 1.6
    _MAX_SPEED = 3.0

    def __init__(self, bar: QScrollBar) -> None:
        super().__init__(bar)
        self.setObjectName(self.NAME)
        self._bar = bar
        self._target: int | None = None
        self._own = False
        # current segment: from p0 to p1 over dur ms, leaving p0 at v0 px/ms
        self._p0 = self._p1 = self._v0 = 0.0
        self._dur = 1.0
        self._clock = QElapsedTimer()
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setInterval(self._TICK_MS)
        self._timer.timeout.connect(self._tick)
        bar.valueChanged.connect(self._on_value)
        bar.sliderPressed.connect(self.stop)
        bar.rangeChanged.connect(self._on_range)

    @classmethod
    def of(cls, bar: QScrollBar) -> _BarAnimator:
        anim = _child(bar, cls.NAME)
        return anim if anim is not None else cls(bar)

    def running(self) -> bool:
        return self._target is not None

    def target(self) -> int:
        """Where the bar is heading (its value when idle)."""
        return self._target if self._target is not None else self._bar.value()

    def _state(self, t_ms: float) -> tuple[float, float]:
        """(position, speed in px/ms) on the current segment at ``t_ms``."""
        d = self._dur
        s = min(1.0, max(0.0, t_ms / d))
        s2, s3 = s * s, s * s * s
        p0, p1, m = self._p0, self._p1, self._v0 * d
        pos = (2 * s3 - 3 * s2 + 1) * p0 + (s3 - 2 * s2 + s) * m + (3 * s2 - 2 * s3) * p1
        vel = ((6 * s2 - 6 * s) * p0 + (3 * s2 - 4 * s + 1) * m + (6 * s - 6 * s2) * p1) / d
        return pos, vel

    def scroll_to(self, target: float, duration_ms: int) -> None:
        bar = self._bar
        target = max(bar.minimum(), min(bar.maximum(), int(round(target))))
        if duration_ms <= 0:
            self.stop()
            self._set(target)
            return
        if self._target is not None:
            pos, vel = self._state(self._clock.elapsed())
        else:
            pos, vel = float(bar.value()), 0.0
        dist = target - pos
        if abs(dist) < 0.5:
            self.stop()
            self._set(target)
            return
        avg = dist / duration_ms
        if vel * dist > 0:
            # already moving this way: carry the speed on (the curve then
            # speeds up smoothly if the new target needs it — no kick)
            ratio = min(self._MAX_SPEED, vel / avg)
        else:
            ratio = self._START_SPEED  # from rest / reversing: a gentle start
        self._p0, self._p1, self._dur, self._v0 = pos, float(target), float(duration_ms), ratio * avg
        self._target = target
        self._clock.restart()
        if not self._timer.isActive():
            self._timer.start()

    def stop(self) -> None:
        self._target = None
        self._timer.stop()

    def _set(self, value: int) -> None:
        if value == self._bar.value():
            return
        self._own = True
        try:
            self._bar.setValue(value)
        finally:
            self._own = False

    def _tick(self) -> None:
        if self._target is None:
            self._timer.stop()
            return
        t = self._clock.elapsed()
        if t >= self._dur:
            target = self._target
            self.stop()
            self._set(target)
            return
        self._set(int(round(self._state(t)[0])))

    def _on_value(self, _value: int) -> None:
        if not self._own and self._target is not None:
            self.stop()  # someone else moved the bar: they win

    def _on_range(self, lo: int, hi: int) -> None:
        if self._target is not None and not lo <= self._target <= hi:
            left = self._dur - self._clock.elapsed()
            self.scroll_to(max(lo, min(hi, self._target)), max(60, int(left)))


def animate_bar(bar: QScrollBar, target: int, duration_ms: int = 260) -> None:
    """Scroll ``bar`` to ``target`` (clamped to its range) with an eased
    glide (see _BarAnimator) — e.g. a carousel paddle click. A second call while
    gliding retargets smoothly; any other move of the bar (drag, keyboard,
    ``setValue``) cancels the glide. ``duration_ms <= 0`` jumps."""
    _BarAnimator.of(bar).scroll_to(target, duration_ms)


def scroll_target(bar: QScrollBar) -> int:
    """Where ``bar`` is heading: the in-flight glide target, or its value.
    Base relative steps on this (``scroll_target(bar) + step``) so rapid
    clicks/notches accumulate instead of restarting from mid-glide."""
    anim = _child(bar, _BarAnimator.NAME)
    return anim.target() if anim is not None else bar.value()


# --------------------------------------------------------------------------- #
#  Smooth mouse-wheel scrolling
# --------------------------------------------------------------------------- #
class SmoothScroll(QObject):
    """Wheel-notch smoothing for one QAbstractScrollArea (returned by
    install_smooth_scroll; a QObject child of the area). Filters the
    viewport's Wheel events only:

    - mouse-wheel notches (``angleDelta``, no ``pixelDelta``) in this
      controller's orientation become an eased glide of the bar, each notch
      adding to the in-flight target (no stutter on fast spins);
    - touchpad / precise ``pixelDelta`` events, Ctrl/Alt-wheel and (for a
      vertical area) Shift-wheel or a horizontal tilt pass through to Qt;
    - at the bar's end in the wheel's direction the event is NOT swallowed,
      so Qt's default applies and an outer page can scroll (scroll chaining).
      While still gliding toward that end, further notches are absorbed.

    A horizontal controller (carousels) animates a tilt wheel or
    Shift + wheel and lets a plain vertical wheel through to the page."""

    NAME = "motion_smooth_scroll"

    def __init__(self, area: QAbstractScrollArea, orientation: Qt.Orientation,
                 duration_ms: int, step_px: int | None) -> None:
        super().__init__(area)
        self.setObjectName(self.NAME)
        self._area = area
        self._vertical = orientation == Qt.Orientation.Vertical
        self.duration_ms = int(duration_ms)
        self.step_px = step_px
        self.enabled = True
        area.viewport().installEventFilter(self)

    def bar(self) -> QScrollBar:
        a = self._area
        return a.verticalScrollBar() if self._vertical else a.horizontalScrollBar()

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.Wheel and self.enabled:
            return self._wheel(event)
        return False

    def _wheel(self, event) -> bool:
        if not event.pixelDelta().isNull():
            return False  # touchpad / high-precision: already smooth, Qt's path
        mods = event.modifiers()
        if mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier):
            return False
        angle = event.angleDelta()
        horizontal_tilt = angle.x() != 0 and abs(angle.x()) >= abs(angle.y())
        if self._vertical:
            if horizontal_tilt or mods & Qt.KeyboardModifier.ShiftModifier:
                return False
            delta = angle.y()
        elif horizontal_tilt:
            delta = angle.x()
        elif mods & Qt.KeyboardModifier.ShiftModifier:
            delta = angle.y()
        else:
            return False  # plain wheel over a carousel: the page scrolls
        if delta == 0:
            return False
        bar = self.bar()
        if not bar.isEnabled() or bar.maximum() <= bar.minimum():
            return False
        anim = _BarAnimator.of(bar)
        base = anim.target()
        step = self.step_px or QApplication.wheelScrollLines() * max(1, bar.singleStep())
        target = max(bar.minimum(), min(bar.maximum(), round(base - delta / 120.0 * step)))
        if target == base:
            if anim.running():
                event.accept()
                return True  # still gliding to this end: absorb, don't jump
            return False  # truly at the end: let Qt chain to the outer page
        anim.scroll_to(target, self.duration_ms)
        event.accept()
        return True

    def remove(self) -> None:
        """Uninstall (the area goes back to Qt's stepped wheel)."""
        self._area.viewport().removeEventFilter(self)
        self.deleteLater()


def install_smooth_scroll(
    area: QAbstractScrollArea,
    orientation: Qt.Orientation = Qt.Orientation.Vertical,
    duration_ms: int = 300,
    step_px: int | None = None,
) -> SmoothScroll:
    """Make mouse-wheel notches over ``area`` glide (a soft ease over
    ``duration_ms``, speed carried across notches — see _BarAnimator)
    instead of jumping. ``step_px`` is the distance per 120-unit notch
    (default: Qt's ``wheelScrollLines() * singleStep()``, i.e. the same
    distance the stepped wheel moved). Idempotent: a second call on the same
    area returns (and reconfigures) the existing controller. The controller
    is a child of ``area``, so it needs no other reference. Use it on
    pixel-scrolled page areas (QScrollArea / ScrollPerPixel views), not on
    per-item scrolled lists."""
    ctl = _child(area, SmoothScroll.NAME)
    if ctl is None:
        return SmoothScroll(area, orientation, duration_ms, step_px)
    ctl.duration_ms = int(duration_ms)
    ctl.step_px = step_px
    return ctl


# --------------------------------------------------------------------------- #
#  Page cross-fade
# --------------------------------------------------------------------------- #
class _FadeOverlay(QWidget):
    """Snapshot of the outgoing page painted over the (already current, live)
    new page with falling opacity; mouse-transparent; deletes itself."""

    NAME = "motion_crossfade"

    def __init__(self, stack: QStackedWidget, snapshot: QPixmap, geometry, duration_ms: int) -> None:
        super().__init__(stack)
        self.setObjectName(self.NAME)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._stack = stack
        self._pix = snapshot
        self._opacity = 1.0
        self._finished = False
        self.setGeometry(geometry)
        self._anim = QVariantAnimation(self)
        self._anim.setStartValue(1.0)
        self._anim.setEndValue(0.0)
        self._anim.setDuration(int(duration_ms))
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_value)
        self._anim.finished.connect(self.finish)
        stack.installEventFilter(self)
        self.raise_()
        self.show()
        self._anim.start()

    def _on_value(self, value) -> None:
        self._opacity = float(value)
        self.update()

    def finish(self) -> None:
        """End the fade now (idempotent)."""
        if self._finished:
            return
        self._finished = True
        self._anim.stop()
        self._stack.removeEventFilter(self)
        self.hide()
        self.deleteLater()

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is self._stack and event.type() == QEvent.Type.Resize:
            self.finish()  # the snapshot no longer matches the layout
        return False

    def paintEvent(self, event) -> None:  # noqa: N802
        if self._opacity <= 0.0:
            return
        p = QPainter(self)
        p.setOpacity(self._opacity)
        p.drawPixmap(0, 0, self._pix)
        p.end()


def crossfade(stack: QStackedWidget, index: int, duration_ms: int = 150, enabled: bool = True) -> None:
    """``stack.setCurrentIndex(index)`` with a quick fade: the outgoing page
    is grabbed to a pixmap BEFORE switching, the switch happens at once (the
    new page is live and takes input immediately), and a mouse-transparent
    overlay fades the snapshot out over it, then deletes itself.

    Falls back to a plain switch when ``enabled`` is False (the caller's
    call — pass False whenever either page hosts the GL video: grabbing a
    QOpenGLWidget is slow and the video must never sit under an overlay),
    when the stack isn't visible, or when the index doesn't change.
    Re-entrant: a call during a running fade finishes that fade first."""
    old = _child(stack, _FadeOverlay.NAME)
    if old is not None:
        old.finish()
    if (
        not enabled
        or duration_ms <= 0
        or not stack.isVisible()
        or index == stack.currentIndex()
        or not 0 <= index < stack.count()
    ):
        stack.setCurrentIndex(index)
        return
    page = stack.currentWidget()
    if page is None or page.width() <= 0 or page.height() <= 0:
        stack.setCurrentIndex(index)
        return
    snapshot = page.grab()
    geometry = page.geometry()
    stack.setCurrentIndex(index)
    _FadeOverlay(stack, snapshot, geometry, duration_ms)


# --------------------------------------------------------------------------- #
#  Per-widget fade-in clock
# --------------------------------------------------------------------------- #
class Fader(QObject):
    """An opacity clock for one widget: ``value()`` runs 0 -> 1 (OutCubic)
    over ``duration_ms`` after ``start()`` and is 1.0 when idle. While it
    runs it calls ``widget.update()`` on each animation frame (~60 Hz) — and
    never otherwise. The widget's paintEvent applies it, e.g.::

        p.setOpacity(self._fader.value()); p.drawPixmap(..., self._logo)

    Keep fades on small widgets (a tile, a poster) — not on anything that
    overlaps the video."""

    NAME = "motion_fader"

    def __init__(self, widget: QWidget, duration_ms: int = 180) -> None:
        super().__init__(widget)
        self.setObjectName(self.NAME)
        self._widget = widget
        self._value = 1.0
        self._anim = QVariantAnimation(self)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.setDuration(int(duration_ms))
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_value)

    def value(self) -> float:
        return self._value

    def running(self) -> bool:
        return self._anim.state() == QVariantAnimation.State.Running

    def set_duration(self, duration_ms: int) -> None:
        self._anim.setDuration(int(duration_ms))

    def start(self) -> None:
        """(Re)start from fully transparent."""
        self._anim.stop()
        self._value = 0.0
        self._anim.start()
        self._widget.update()

    def finish(self) -> None:
        """Jump to fully opaque."""
        self._anim.stop()
        if self._value != 1.0:
            self._value = 1.0
            self._widget.update()

    def _on_value(self, value) -> None:
        self._value = float(value)
        self._widget.update()


def fade_in(widget: QWidget, duration_ms: int = 180) -> Fader:
    """Start (or restart) ``widget``'s fade-in and return its ``Fader`` (one
    per widget, created on first use, a child of the widget). Call it when
    the widget's image arrives; read ``fader.value()`` in paintEvent. A
    widget that isn't visible gets no fade (value 1.0) — no hidden work."""
    fader = _child(widget, Fader.NAME)
    if fader is None:
        fader = Fader(widget, duration_ms)
    else:
        fader.set_duration(duration_ms)
    if widget.isVisible() and duration_ms > 0:
        fader.start()
    else:
        fader.finish()
    return fader


__all__ = [
    "Fader",
    "SmoothScroll",
    "animate_bar",
    "crossfade",
    "fade_in",
    "install_smooth_scroll",
    "scroll_target",
]
