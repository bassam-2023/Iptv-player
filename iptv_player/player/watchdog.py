"""App-level reconnect watchdog (poll-driven, with exponential backoff).

Xtream ``.ts`` streams drop, and we park on a channel for hours, so a polling
watchdog is the real safety net (the ffmpeg-level ``reconnect=1`` options are
only a first line of defense).

A single 1s QTimer drives everything — there is no separate "check recovery
later" one-shot. That matters: recovery is detected by the **same poll** that
detects stalls, so the "Reconnecting…" overlay is cleared the instant playback
is confirmed progressing again, regardless of how the stream came back.

States:
* **monitoring** — watch ``time-pos`` progress / ``core-idle`` / ``eof``. After a
  grace window (initial buffering), if no progress for ``stall_seconds`` while
  not user-paused, or EOF, start reconnecting.
* **reconnecting** — having issued a reload, keep polling: if playback is
  progressing for ``recover_ticks`` consecutive seconds → ``recovered`` and back
  to monitoring. Otherwise, once the current attempt's window elapses, issue the
  next reload with a longer backoff (1, 2, 4, 8, 16s capped). After
  ``max_attempts`` give up → ``failed``.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from PySide6.QtCore import QObject, QTimer, Signal

log = logging.getLogger(__name__)


class ReconnectWatchdog(QObject):
    """Monitors playback health and reloads the stream on stall/EOF."""

    # attempt number (1-based) — UI shows the "Reconnecting…" overlay
    reconnecting = Signal(int)
    recovered = Signal()
    # gave up after max_attempts — UI shows "Channel unavailable"
    failed = Signal()

    def __init__(
        self,
        mpv_instance,
        reload_cb: Callable[[], None],
        user_paused_cb: Callable[[], bool] | None = None,
        parent: QObject | None = None,
        *,
        stall_seconds: int = 8,
        grace_seconds: int = 6,
        max_attempts: int = 7,
        backoff_cap: int = 16,
        recovery_window: int = 5,
        recover_ticks: int = 2,
    ) -> None:
        super().__init__(parent)
        self.mpv = mpv_instance
        self._reload_cb = reload_cb
        self._user_paused_cb = user_paused_cb or (lambda: False)

        self.stall_seconds = stall_seconds
        self.grace_seconds = grace_seconds
        self.max_attempts = max_attempts
        self.backoff_cap = backoff_cap
        # Seconds to watch for recovery after a reload before trying again
        # (added on top of the per-attempt backoff). Generous enough to let a
        # deep cache start playing.
        self.recovery_window = recovery_window
        # Consecutive "progressing" seconds required to declare recovery.
        self.recover_ticks = recover_ticks

        self._enabled = False
        self._reconnecting = False
        self._attempt = 0
        self._stall_count = 0
        self._progress_count = 0
        self._grace = 0
        self._wait = 0
        self._attempt_window = 0
        self._last_time_pos: float | None = None

        self._poll = QTimer(self)
        self._poll.setInterval(1000)
        self._poll.timeout.connect(self._tick)

    # ------------------------------------------------------------------ #
    # Control
    # ------------------------------------------------------------------ #
    def start(self) -> None:
        """Enable monitoring (call once playback is the active state)."""
        self._enabled = True
        self.reset()

    def stop(self) -> None:
        """Disable monitoring and cancel any pending reconnect."""
        self._enabled = False
        self._reconnecting = False
        self._poll.stop()

    def reset(self) -> None:
        """Restart monitoring with a fresh grace window.

        Called on every fresh (re)load / Low-Latency toggle. If a reconnect was
        in progress, that old attempt is abandoned — emit ``recovered`` so any
        showing "Reconnecting…" overlay is cleared (we're no longer trying to
        recover the previous state).
        """
        was_reconnecting = self._reconnecting
        self._reconnecting = False
        self._attempt = 0
        self._stall_count = 0
        self._progress_count = 0
        self._grace = self.grace_seconds
        self._wait = 0
        self._last_time_pos = None
        if was_reconnecting:
            self.recovered.emit()
        if self._enabled and not self._poll.isActive():
            self._poll.start()

    # ------------------------------------------------------------------ #
    # Polling
    # ------------------------------------------------------------------ #
    def _read(self, prop: str, default=None):
        try:
            return getattr(self.mpv, prop)
        except Exception:
            return default

    def _tick(self) -> None:
        if not self._enabled:
            return
        paused = bool(self._user_paused_cb())
        time_pos = self._read("time_pos")
        eof = bool(self._read("eof_reached", False))
        idle = bool(self._read("core_idle", False))
        progressing = (
            time_pos is not None
            and self._last_time_pos is not None
            and time_pos != self._last_time_pos
        )
        self._last_time_pos = time_pos

        if self._reconnecting:
            self._tick_reconnecting(paused, progressing, idle, eof)
        else:
            self._tick_monitoring(paused, progressing, idle, eof)

    def _tick_monitoring(self, paused: bool, progressing: bool, idle: bool, eof: bool) -> None:
        if paused:
            self._stall_count = 0
            return
        if self._grace > 0:
            self._grace -= 1
            return
        if eof:
            log.warning("Watchdog: EOF reached — reconnecting.")
            self._begin_reconnect()
            return
        if progressing and not idle:
            self._stall_count = 0
            return
        self._stall_count += 1
        if self._stall_count >= self.stall_seconds:
            log.warning(
                "Watchdog: playback stalled %ds (idle=%s) — reconnecting.",
                self._stall_count,
                idle,
            )
            self._begin_reconnect()

    def _tick_reconnecting(self, paused: bool, progressing: bool, idle: bool, eof: bool) -> None:
        # Don't fight a user pause while we're mid-reconnect; just wait it out.
        if paused:
            return
        if progressing and not idle and not eof:
            self._progress_count += 1
            if self._progress_count >= self.recover_ticks:
                log.info("Watchdog: playback recovered on attempt %d.", self._attempt)
                self._reconnecting = False
                self._attempt = 0
                self._stall_count = 0
                self._progress_count = 0
                self._grace = self.grace_seconds
                self.recovered.emit()
            return
        # Not progressing yet — wait out this attempt's window, then try again.
        self._progress_count = 0
        self._wait += 1
        if self._wait >= self._attempt_window:
            self._issue_attempt()

    # ------------------------------------------------------------------ #
    # Reconnect attempts
    # ------------------------------------------------------------------ #
    def _begin_reconnect(self) -> None:
        if self._reconnecting:
            return
        self._reconnecting = True
        self._attempt = 0
        self._progress_count = 0
        self._issue_attempt()

    def _issue_attempt(self) -> None:
        self._attempt += 1
        if self._attempt > self.max_attempts:
            log.error("Watchdog: giving up after %d attempts.", self.max_attempts)
            self._reconnecting = False
            self._poll.stop()
            self.failed.emit()
            return
        backoff = min(self.backoff_cap, 2 ** (self._attempt - 1))
        self._attempt_window = self.recovery_window + backoff
        self._wait = 0
        self._progress_count = 0
        log.info(
            "Watchdog: reconnect attempt %d (reload; watch %ds for recovery).",
            self._attempt,
            self._attempt_window,
        )
        self.reconnecting.emit(self._attempt)
        try:
            self._reload_cb()
        except Exception:  # pragma: no cover - defensive
            log.exception("Watchdog: reload callback failed.")
