"""QOpenGLWidget that renders libmpv frames via the modern render API.

This is the fiddly core. Key invariants (all required — see the build spec's
"Known technical pitfalls"):

* Uses ``MpvRenderContext(api_type='opengl', ...)`` with ``MpvGlGetProcAddressFn``
  for ``get_proc_address`` — NOT the deprecated ``opengl_cb`` API.
* mpv's update callback fires on **mpv's render thread**, not Qt's GUI thread.
  We marshal the redraw onto the GUI thread via a queued Qt signal, then call
  ``update()``. Touching GL from the callback thread would crash / render nothing.
* Renders into the widget's ``defaultFramebufferObject()`` with ``flip_y=True``
  (mpv's GL output is Y-flipped vs Qt's framebuffer).
* ``QCoreApplication.setAttribute(AA_ShareOpenGLContexts)`` must be set before
  ``QApplication`` is constructed — done in ``main.py``.

Frames stay on the GPU (NVDEC -> GL texture, no copy back to system RAM), so Qt
can composite overlay widgets cleanly on top.
"""

from __future__ import annotations

import logging

from PySide6.QtCore import Signal, Slot
from PySide6.QtGui import QOpenGLContext
from PySide6.QtOpenGLWidgets import QOpenGLWidget

import mpv

log = logging.getLogger(__name__)


def _get_proc_address(_ctx, name) -> int:
    """Resolve a GL function pointer for mpv using the current Qt GL context.

    ``name`` arrives from mpv as ``bytes``. Returns an integer address (0 on
    failure). Works across PySide6 (returns int) and PyQt-style (sip.voidptr).
    """
    glctx = QOpenGLContext.currentContext()
    if glctx is None:
        return 0
    if isinstance(name, str):
        name = name.encode("utf-8")
    addr = glctx.getProcAddress(name)
    try:
        return int(addr)
    except (TypeError, ValueError):
        return 0


class MpvGlWidget(QOpenGLWidget):
    """Owns the ``mpv.MPV`` instance and its GL render context."""

    # Emitted from mpv's render thread; delivered (queued) on the GUI thread.
    _frame_ready = Signal()

    def __init__(self, mpv_options: dict, parent=None) -> None:
        super().__init__(parent)
        # The ctypes proc-address callback must outlive the render context, so
        # keep a strong reference on the instance.
        self._proc_addr_fn = mpv.MpvGlGetProcAddressFn(_get_proc_address)
        self._render_ctx: "mpv.MpvRenderContext | None" = None
        self._shutting_down = False
        # Coalesces mpv update callbacks: at most one queued repaint request
        # at a time, so a briefly busy GUI thread (a big list rebuild) doesn't
        # come back to a backlog of stale frame signals. A plain bool store is
        # atomic under the GIL; worst case is one extra (harmless) repaint.
        self._update_pending = False
        # True from the GUI-side repaint request until that frame is rendered
        # (paintGL) — see frame_pending().
        self._frame_due = False

        self.mpv = mpv.MPV(**mpv_options)

        # Cross-thread, auto-becomes-queued because emitter (mpv thread) and
        # receiver (GUI thread) differ.
        self._frame_ready.connect(self._request_update)

    # ------------------------------------------------------------------ #
    # QOpenGLWidget overrides
    # ------------------------------------------------------------------ #
    def initializeGL(self) -> None:
        # Called initially with a current GL context — and AGAIN if that context
        # is recreated (e.g. the top-level window is rebuilt when toggling
        # frameless/always-on-top for Picture-in-Picture). The previous render
        # context is freed via the old context's aboutToBeDestroyed signal, so
        # _render_ctx should be None here; drop any stray handle defensively.
        if self._render_ctx is not None:
            log.warning("initializeGL: stale render context present; dropping it.")
            self._render_ctx = None
        self._render_ctx = mpv.MpvRenderContext(
            self.mpv,
            "opengl",
            opengl_init_params={"get_proc_address": self._proc_addr_fn},
        )
        self._render_ctx.update_cb = self._on_mpv_update
        ctx = self.context()
        if ctx is not None:
            # Free the render context right before this GL context is destroyed,
            # while it's still valid to make current (window recreate / app exit).
            ctx.aboutToBeDestroyed.connect(self._free_render_ctx)
        log.info("mpv render context initialized (OpenGL).")

    def paintGL(self) -> None:
        self._frame_due = False
        ctx = self._render_ctx
        if ctx is None or self._shutting_down:
            return
        ratio = self.devicePixelRatioF()
        width = max(1, int(round(self.width() * ratio)))
        height = max(1, int(round(self.height() * ratio)))
        # block_for_target_time=False: by default render() sleeps until the
        # frame's display time, and paintGL runs on the GUI thread — at 50 fps
        # that parked the event loop inside render() ~17 ms of every 20 ms, so
        # the whole UI ran at video rate while playing. mpv's VO thread
        # already hands frames over on schedule (update callback), and Qt's
        # vsync'd swap does the rest: measured on 4K HEVC, frame pacing is
        # unchanged (0 dropped / delayed / mistimed) and paintGL drops to <1 ms.
        ctx.render(
            flip_y=True,
            block_for_target_time=False,
            opengl_fbo={
                "w": width,
                "h": height,
                "fbo": self.defaultFramebufferObject(),
            },
        )

    # ------------------------------------------------------------------ #
    # Redraw marshalling
    # ------------------------------------------------------------------ #
    def _on_mpv_update(self, *_args) -> None:
        """mpv render-thread callback: ask the GUI thread to repaint."""
        if not self._shutting_down and not self._update_pending:
            self._update_pending = True
            self._frame_ready.emit()

    @Slot()
    def _request_update(self) -> None:
        """GUI thread: trigger a repaint (drain mpv even while minimized)."""
        self._update_pending = False
        if self._render_ctx is None or self._shutting_down:
            return
        self._frame_due = True
        win = self.window()
        if win is not None and win.isMinimized():
            # update() won't repaint a minimized window, but mpv still expects a
            # render() after each update callback or it stalls. Render directly.
            self.makeCurrent()
            try:
                self.paintGL()
            except Exception:  # pragma: no cover - defensive
                log.exception("Direct paint while minimized failed.")
            finally:
                self.doneCurrent()
        else:
            self.update()

    def frame_pending(self) -> bool:
        """True while a new mpv frame is signalled or queued for repaint but
        not rendered yet. Overlay repaints issued now would land in the same
        window repaint as that frame (the player's _FrameSync waits instead)."""
        return self._update_pending or self._frame_due

    # ------------------------------------------------------------------ #
    # Teardown
    # ------------------------------------------------------------------ #
    def _free_render_ctx(self) -> None:
        """Free the mpv render context with the GL context current. Idempotent.

        Used both on the GL context's aboutToBeDestroyed signal (window recreate
        / app exit) and from shutdown(). Freeing here — while the context is
        still valid to make current — is what keeps libmpv from crashing when the
        GL context goes away.
        """
        ctx = self._render_ctx
        if ctx is None:
            return
        self._render_ctx = None
        try:
            self.makeCurrent()
        except Exception:  # pragma: no cover
            pass
        try:
            ctx.update_cb = None
        except Exception:  # pragma: no cover
            pass
        try:
            ctx.free()
        except Exception:  # pragma: no cover
            log.exception("Error freeing mpv render context.")
        finally:
            try:
                self.doneCurrent()
            except Exception:  # pragma: no cover
                pass

    def shutdown(self) -> None:
        """Free the render context then terminate mpv. Idempotent."""
        if self._shutting_down:
            return
        self._shutting_down = True
        self._free_render_ctx()
        try:
            self.mpv.terminate()
        except Exception:  # pragma: no cover
            log.exception("Error terminating mpv.")
