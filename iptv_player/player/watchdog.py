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
  not user-paused, or EOF, start reconnecting. Buffering-aware: if playback
  isn't progressing but mpv is paused-for-cache *and* the demuxer cache is
  still growing (a live rebuffer with data actually flowing), that's not
  treated as a stall — a separate buffering counter tracks it instead, and
  only after ~30s of continuous buffering with no playback do we fall through
  to the stall path and reconnect. Progress is forward-only. A backward
  time-pos jump of up to ``REPLAY_MAX_S`` is a *replay* (the provider's
  server re-sending video it already sent — what a broken source looks like
  from here); a longer one is a timestamp reset (new timeline), not counted.
  One replay of ``REPLAY_BIG_S`` or more, or ``REPLAY_COUNT`` replays within
  ``REPLAY_WINDOW_S``, means the stream is looping: the first time this load
  → reconnect; again on the same load → ``unhealthy`` so the caller can
  switch format/source (a plain reconnect lands on the same loop).
* **reconnecting** — having issued a reload, keep polling: if playback is
  progressing for ``recover_ticks`` consecutive seconds → ``recovered`` and back
  to monitoring. Otherwise, once the current attempt's window elapses, issue the
  next reload with a longer backoff (1, 2, 4, 8, 16s capped). After
  ``max_attempts`` give up → ``failed``. Same buffering-awareness applies here:
  a growing cache while paused-for-cache holds off the next reload (without
  killing the fill in progress) for up to 20 extra seconds per attempt.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable

from PySide6.QtCore import QObject, QTimer, Signal

log = logging.getLogger(__name__)


class ReconnectWatchdog(QObject):
    """Monitors playback health and reloads the stream on stall/EOF."""

    # Backward jumps up to this many seconds are replays; longer ones are a
    # new timestamp base (encoder restart / PTS reset), not a loop.
    REPLAY_MAX_S = 600.0
    # A replay this long is unmistakable on its own (seen: 30 s and 200 s
    # loops when a provider's source died mid-match).
    REPLAY_BIG_S = 20.0
    # ...otherwise this many replays within REPLAY_WINDOW_S.
    REPLAY_COUNT = 2
    REPLAY_WINDOW_S = 300.0

    # attempt number (1-based) — UI shows the "Reconnecting…" overlay
    reconnecting = Signal(int)
    recovered = Signal()
    # gave up after max_attempts — UI shows "Channel unavailable"
    failed = Signal()
    # stream keeps looping/replaying old content — caller should consider a
    # different source/format
    unhealthy = Signal()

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
        # Sticky give-up: set once max_attempts is exhausted, cleared only by
        # start() (a fresh, user- or app-initiated load).
        self._gave_up = False
        self._attempt = 0
        self._stall_count = 0
        self._progress_count = 0
        self._grace = 0
        self._wait = 0
        self._attempt_window = 0
        self._last_time_pos: float | None = None
        self._last_cache_duration: float | None = None
        # Consecutive seconds of paused-for-cache buffering (with the cache
        # still growing) while playback isn't progressing. Distinct from
        # _stall_count so a live rebuffer doesn't get treated as a dead stream.
        self._buffering_count = 0
        # Per-attempt cap on how many extra seconds a growing cache can hold
        # off the next reconnect attempt (reset per _issue_attempt).
        self._reconnect_buffering_extra = 0
        # monotonic times of replays (short backward time-pos jumps) seen
        # while monitoring on this load — a looping stream jumps back each
        # cycle; pruned to REPLAY_WINDOW_S.
        self._replays: list[float] = []
        # Loop-triggered reconnects per load (reset only in start(), so a
        # loop → recover → loop cycle on the same URL still escalates).
        self._loop_reconnects = 0

        self._poll = QTimer(self)
        self._poll.setInterval(1000)
        self._poll.timeout.connect(self._tick)

    # ------------------------------------------------------------------ #
    # Control
    # ------------------------------------------------------------------ #
    def start(self) -> None:
        """Enable monitoring (call once playback is the active state)."""
        self._enabled = True
        self._loop_reconnects = 0  # fresh load (possibly a new URL/format)
        self._replays = []
        self.reset()

    @property
    def enabled(self) -> bool:
        """True while monitoring (False when stopped or after giving up)."""
        return self._enabled

    @property
    def gave_up(self) -> bool:
        """True once reconnecting failed for good (until the next start())."""
        return self._gave_up

    def notify_ended(self) -> None:
        """The player reported the stream ended / failed to open (mpv
        end-file). Reconnect right away rather than waiting out the stall
        detector; ignored while stopped, given up, or already reconnecting
        (the current attempt's window handles it)."""
        if self._enabled and not self._reconnecting:
            log.warning("Watchdog: stream ended/failed (end-file) — reconnecting.")
            self._begin_reconnect()

    @property
    def is_reconnecting(self) -> bool:
        """True while a reconnect attempt is in progress (read-only).

        Named distinctly from the ``reconnecting`` Signal above (which is
        already used elsewhere as a Qt signal) to avoid shadowing it.
        """
        return self._reconnecting

    def stop(self) -> None:
        """Disable monitoring and cancel any pending reconnect."""
        self._enabled = False
        self._reconnecting = False
        self._gave_up = False
        self._poll.stop()

    def reset(self) -> None:
        """Restart monitoring with a fresh grace window.

        Called on every fresh (re)load / Low-Latency toggle. If a reconnect was
        in progress, that old attempt is abandoned — emit ``recovered`` so any
        showing "Reconnecting…" overlay is cleared (we're no longer trying to
        recover the previous state).
        """
        # A fresh cycle also retires a "gave up" state, so the failure panel
        # can never outlive the state it describes.
        was_reconnecting = self._reconnecting or self._gave_up
        self._reconnecting = False
        self._gave_up = False
        self._attempt = 0
        self._stall_count = 0
        self._progress_count = 0
        self._grace = self.grace_seconds
        self._wait = 0
        self._last_time_pos = None
        self._last_cache_duration = None
        self._buffering_count = 0
        self._reconnect_buffering_extra = 0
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
        paused_for_cache = bool(self._read("paused_for_cache", False))
        cache_duration = self._read("demuxer_cache_duration")
        try:
            cache_duration = float(cache_duration) if cache_duration is not None else None
        except (TypeError, ValueError):
            cache_duration = None
        cache_growing = (
            cache_duration is not None
            and self._last_cache_duration is not None
            and cache_duration > self._last_cache_duration + 0.05
        )
        self._last_cache_duration = cache_duration
        # Forward-only: a backward jump is NOT progress — a looping stream
        # (silent reconnect replaying old panel-buffer content) jumps time-pos
        # backwards each cycle and must not look healthy.
        progressing = (
            time_pos is not None
            and self._last_time_pos is not None
            and time_pos > self._last_time_pos + 0.01
        )
        back = (
            self._last_time_pos - time_pos
            if time_pos is not None and self._last_time_pos is not None
            else 0.0
        )
        jumped_back = back > 1.0
        if jumped_back and not self._reconnecting:
            log.warning(
                "Watchdog: time-pos jumped backwards %.1fs → %.1fs (%s).",
                self._last_time_pos,
                time_pos,
                "replay" if back <= self.REPLAY_MAX_S else "timestamp reset",
            )
        self._last_time_pos = time_pos

        if self._reconnecting:
            # Reloads legitimately jump time-pos backwards — don't count those.
            self._tick_reconnecting(paused, progressing, idle, eof, paused_for_cache, cache_growing)
        else:
            self._tick_monitoring(
                paused, progressing, idle, eof, paused_for_cache, cache_growing,
                back if jumped_back else 0.0,
            )

    def _tick_monitoring(
        self,
        paused: bool,
        progressing: bool,
        idle: bool,
        eof: bool,
        paused_for_cache: bool,
        cache_growing: bool,
        replay_s: float,
    ) -> None:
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
        if 0.0 < replay_s <= self.REPLAY_MAX_S:
            # A looping stream plays forward between jumps, so replays are
            # remembered for REPLAY_WINDOW_S — ordinary progress doesn't
            # clear them, and neither does a reconnect (a reload that lands
            # on the same loop must escalate, not start counting over).
            now = time.monotonic()
            self._replays = [t for t in self._replays if now - t < self.REPLAY_WINDOW_S]
            self._replays.append(now)
            if replay_s >= self.REPLAY_BIG_S or len(self._replays) >= self.REPLAY_COUNT:
                self._replays = []
                self._loop_reconnects += 1
                if self._loop_reconnects >= 2:
                    log.warning(
                        "Watchdog: stream still replaying old video after a reconnect "
                        "(loop %d this load) — flagging unhealthy.",
                        self._loop_reconnects,
                    )
                    # Caller switches format/source (start()/load() resets us);
                    # reloading the same URL would land on the same loop.
                    self.unhealthy.emit()
                    return
                log.warning(
                    "Watchdog: stream is replaying old video (%.1fs back) — reconnecting.",
                    replay_s,
                )
                self._begin_reconnect()
            return
        if progressing and not idle:
            self._stall_count = 0
            self._buffering_count = 0
            return
        # Not progressing. If mpv is paused-for-cache and the cache is still
        # growing, data is flowing — this is a live rebuffer, not a dead
        # stream. Track it separately and only escalate after a long buffer.
        if paused_for_cache and cache_growing:
            self._buffering_count += 1
            if self._buffering_count >= 30:
                log.warning(
                    "Watchdog: buffering %ds with no playback (cache still "
                    "growing) — treating as stalled, reconnecting.",
                    self._buffering_count,
                )
                self._begin_reconnect()
            return
        self._stall_count += 1
        if self._stall_count >= self.stall_seconds:
            log.warning(
                "Watchdog: playback stalled %ds (idle=%s) — reconnecting.",
                self._stall_count,
                idle,
            )
            self._begin_reconnect()

    def _tick_reconnecting(
        self,
        paused: bool,
        progressing: bool,
        idle: bool,
        eof: bool,
        paused_for_cache: bool,
        cache_growing: bool,
    ) -> None:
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
                self._buffering_count = 0
                self._grace = self.grace_seconds
                self.recovered.emit()
            return
        # Not progressing yet. A growing cache while paused-for-cache means a
        # buffer fill is in progress — don't kill it with another reload, but
        # only for up to 20 extra seconds per attempt.
        if paused_for_cache and cache_growing and self._reconnect_buffering_extra < 20:
            self._reconnect_buffering_extra += 1
            self._progress_count = 0
            return
        # Wait out this attempt's window, then try again.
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
            # Terminal until the next start(): a later reset() (drift resync,
            # Low Latency toggle) must not quietly re-arm polling and restart
            # the whole reconnect cycle behind the "unavailable" panel.
            self._reconnecting = False
            self._enabled = False
            self._gave_up = True
            self._poll.stop()
            self.failed.emit()
            return
        backoff = min(self.backoff_cap, 2 ** (self._attempt - 1))
        self._attempt_window = self.recovery_window + backoff
        self._wait = 0
        self._progress_count = 0
        self._reconnect_buffering_extra = 0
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
