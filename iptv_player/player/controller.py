"""High-level playback control over a single libmpv instance.

Responsibilities:
* Build mpv startup options (hwdec, robustness, idle).
* Load / reload a channel (single instance, fast-start, hard-cut).
* Verify the **active decoder is hardware** and warn loudly on software fallback
  (software 4K HEVC decode is the #1 cause of stutter).
* The "Low Latency" buffering toggle (deep cache vs small cache) — flipping it
  reloads the current channel so the demuxer cache actually re-sizes.
* Own the reconnect watchdog and surface its signals.
"""

from __future__ import annotations

import logging

from PySide6.QtCore import QElapsedTimer, QObject, QTimer, Signal

from .watchdog import ReconnectWatchdog
from ..xtream.models import Stream

log = logging.getLogger(__name__)

_MIB = 1024 * 1024

# Toggle OFF: deep cache, stutter-proof, can sit ~20s behind live.
DEEP_CACHE: dict[str, object] = {
    "cache": "yes",
    "demuxer-readahead-secs": 20,
    "cache-secs": 30,
    "demuxer-max-bytes": 256 * _MIB,
    "demuxer-max-back-bytes": 64 * _MIB,
    # Rebuffer hysteresis: once a stall pauses playback for cache, wait for a
    # real cushion before resuming instead of immediately thrashing play/pause.
    "cache-pause-initial": "yes",
    "cache-pause-wait": 5,
}

# Toggle ON (default): low latency, close to live, jitter-vulnerable.
LOW_LATENCY: dict[str, object] = {
    "cache": "yes",
    "demuxer-readahead-secs": 3,
    "cache-secs": 5,
    "demuxer-max-bytes": 64 * _MIB,
    "demuxer-max-back-bytes": 32 * _MIB,
    "cache-pause-initial": "yes",
    "cache-pause-wait": 3,
}

# How long after a load to check the decoder, and how many times to retry while
# the stream is still connecting (no video codec yet).
_HWDEC_CHECK_MS = 2500
_HWDEC_MAX_RETRIES = 4

_HW_NONE = {"", "no", "none", "unknown"}

# Live-drift monitor: how far behind the live edge (seconds of wall-clock time
# not matched by advancing time-pos) before we force a resync by reloading.
# Deep cache intentionally sits further behind live, so it gets a looser limit.
_DRIFT_LIMIT_LOW_LATENCY = 15.0
_DRIFT_LIMIT_DEEP_CACHE = 45.0
_DRIFT_POLL_MS = 1000


def build_mpv_options(prefs, log_handler=None, loglevel: str = "info") -> dict:
    """Assemble the mpv constructor kwargs from user prefs.

    ``vo='libmpv'`` is mandatory for the render API. ``hwdec`` is a full GPU path
    (never ``auto-copy``). Low-latency tuning is applied separately via the
    toggle, NOT here, so the deep-cache default wins at startup.
    """
    hwdec = (getattr(prefs, "hwdec", "nvdec") or "nvdec").strip()
    if hwdec == "auto-copy":
        log.warning("hwdec 'auto-copy' forces a GPU->RAM copy; using 'nvdec' instead.")
        hwdec = "nvdec"

    options: dict[str, object] = {
        "vo": "libmpv",  # required for MpvRenderContext
        "hwdec": hwdec,  # nvdec (or auto) — a real GPU decode path
        "idle": "yes",  # keep core alive between channels
        "force_window": "no",
        # ffmpeg-level reconnect for plain HTTP fetches (helps HLS segment
        # requests). Deliberately NOT reconnect_streamed=1: on live TS a silent
        # in-demuxer reconnect makes the Xtream panel re-serve minutes-old
        # ring-buffer content — the "plays old content, then loops" bug. A drop
        # must surface as EOF so the watchdog does a clean reload instead.
        "stream_lavf_o": "reconnect=1,reconnect_delay_max=5",
        # MPEG-TS over HTTP behaves better with a forgiving demuxer.
        "demuxer_lavf_probe_info": "nostreams",
    }
    if log_handler is not None:
        options["log_handler"] = log_handler
        options["loglevel"] = loglevel
    return options


class PlayerController(QObject):
    """Wraps an mpv instance with channel/buffering/decoder/watchdog control."""

    hwdec_ok = Signal(str)  # decoder name, e.g. "nvdec"
    hwdec_warning = Signal(str)  # software-fallback message
    state_changed = Signal(str)  # human-readable status line
    channel_changed = Signal(object)  # the Stream now loading/playing
    # The current stream keeps looping/failing — the caller should consider a
    # different source/format (e.g. per-channel HLS fallback). Payload = Stream.
    stream_unhealthy = Signal(object)

    def __init__(self, mpv_instance, prefs, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.mpv = mpv_instance
        self._prefs = prefs
        self._low_latency = bool(getattr(prefs, "low_latency", False))
        self._current_stream: Stream | None = None
        self._current_url: str | None = None
        self._is_live = True  # live TV vs. seekable VOD (movie/episode)
        self._user_paused = False
        self._hwdec_retries = 0

        # Live-drift tracking: wall-clock elapsed vs. time-pos advance since the
        # last baseline. See _tick_drift().
        self._drift_clock = QElapsedTimer()
        self._drift_base_pos: float | None = None
        self._drift = 0.0

        # Apply initial volume/mute and buffering profile.
        self._set_property("volume", _clamp(getattr(prefs, "volume", 100), 0, 100))
        self._set_property("mute", bool(getattr(prefs, "mute", False)))
        self._apply_buffering()

        self.watchdog = ReconnectWatchdog(
            self.mpv,
            reload_cb=self._reload_current,
            user_paused_cb=lambda: self._user_paused,
            parent=self,
        )
        # Additive: watchdog.failed also still drives the "Channel unavailable"
        # overlay via its existing UI connections.
        self.watchdog.unhealthy.connect(self._on_stream_unhealthy)
        self.watchdog.failed.connect(self._on_stream_unhealthy)

        self._drift_timer = QTimer(self)
        self._drift_timer.setInterval(_DRIFT_POLL_MS)
        self._drift_timer.timeout.connect(self._tick_drift)

    # ------------------------------------------------------------------ #
    # Channel loading
    # ------------------------------------------------------------------ #
    def load(self, stream: Stream, url: str) -> None:
        """Load a channel / movie / episode by URL (hard-cut replace)."""
        self._current_stream = stream
        self._current_url = url
        self._is_live = getattr(stream, "kind", "live") == "live"
        self._user_paused = False
        self._hwdec_retries = 0
        name = getattr(stream, "name", "?")
        log.info("Loading %s %r (id=%s).",
                 "channel" if self._is_live else "media", name, stream.id)
        self._set_property("pause", False)
        try:
            self.mpv.play(url)  # loadfile <url> replace
        except Exception:  # pragma: no cover - defensive
            log.exception("mpv.play failed for %s", name)
            self.state_changed.emit(f"Failed to load {name}")
            return
        self.channel_changed.emit(stream)
        self.state_changed.emit(f"Loading {name}…")
        if self._is_live:
            self.watchdog.start()
            self._reset_drift_baseline()
            self._drift_timer.start()
        else:
            # VOD is a fixed file: the live watchdog/drift monitor would treat
            # EOF, pauses and seeks as stalls and "resync" by reloading —
            # restarting the movie. Neither belongs here.
            self.watchdog.stop()
            self._drift_timer.stop()
        QTimer.singleShot(_HWDEC_CHECK_MS, self.verify_hwdec)

    def _reload_current(self) -> None:
        """Re-issue play() for the current URL (used by toggle + watchdog)."""
        if self._current_url:
            try:
                self.mpv.play(self._current_url)
            except Exception:  # pragma: no cover
                log.exception("mpv.play failed on reload.")
        # A reload reconnects at the live edge — drift resets from here.
        self._reset_drift_baseline()

    def retry(self) -> None:
        """Manual retry after the watchdog gave up (re-arms everything)."""
        if self._current_stream and self._current_url:
            self.load(self._current_stream, self._current_url)

    def _on_stream_unhealthy(self) -> None:
        """Watchdog says the stream keeps looping or is unrecoverable — let the
        owner decide on a different source/format for this channel."""
        if self._current_stream is not None:
            self.stream_unhealthy.emit(self._current_stream)

    @property
    def current_stream(self) -> Stream | None:
        return self._current_stream

    @property
    def is_live(self) -> bool:
        """True for live TV, False for seekable VOD (movie/episode)."""
        return self._is_live

    # ------------------------------------------------------------------ #
    # Seeking (VOD only — live TS streams aren't seekable)
    # ------------------------------------------------------------------ #
    def seek(self, seconds: float) -> None:
        """Skip relative to the current position (negative = back)."""
        if self._is_live:
            return
        try:
            self.mpv.command("seek", seconds, "relative")
        except Exception:  # pragma: no cover - not seekable yet
            log.debug("Relative seek %+.0fs failed.", seconds, exc_info=True)

    def seek_to(self, position: float) -> None:
        """Jump to an absolute position in seconds."""
        if self._is_live:
            return
        try:
            self.mpv.command("seek", max(0.0, float(position)), "absolute")
        except Exception:  # pragma: no cover - not seekable yet
            log.debug("Absolute seek to %.0fs failed.", position, exc_info=True)

    def position(self) -> float | None:
        """Current playback position in seconds, or None if unknown."""
        value = self._get_property("time_pos")
        try:
            return float(value) if value is not None else None
        except (TypeError, ValueError):
            return None

    def duration(self) -> float | None:
        """Total duration in seconds (VOD), or None if unknown/live."""
        value = self._get_property("duration")
        try:
            return float(value) if value is not None else None
        except (TypeError, ValueError):
            return None

    # ------------------------------------------------------------------ #
    # Hardware-decode verification
    # ------------------------------------------------------------------ #
    def verify_hwdec(self) -> None:
        """Check the *active* decoder; warn visibly if it's software."""
        current = self._get_property("hwdec_current")
        vcodec = self._get_property("video_codec")

        name = str(current or "").lower()
        if name not in _HW_NONE:
            log.info("Hardware decode active: %s (codec=%s).", current, vcodec)
            self.hwdec_ok.emit(str(current))
            return

        # No hardware decoder reported yet.
        if not vcodec:
            # No video codec known -> the stream is still connecting, or it isn't
            # delivering video at all. Keep retrying for a while...
            if self._hwdec_retries < _HWDEC_MAX_RETRIES:
                self._hwdec_retries += 1
                QTimer.singleShot(_HWDEC_CHECK_MS, self.verify_hwdec)
                return
            # ...still nothing. This is NOT a software-decode problem — the
            # stream just isn't delivering data (channel down / blocked / the
            # single allowed connection is busy). Don't blame the GPU; the
            # watchdog's "Reconnecting…" overlay already covers it.
            log.warning("No video after %d checks (codec=None) — stream not "
                        "delivering data, not a decode issue.", self._hwdec_retries)
            return

        # A video codec IS present but it's decoding on the CPU -> real warning.
        msg = (
            f"⚠ SOFTWARE DECODE — hwdec='{current}', codec='{vcodec}'. "
            "4K HEVC may stutter. Check libmpv build / GPU drivers."
        )
        log.warning(msg)
        self.hwdec_warning.emit(msg)

    # ------------------------------------------------------------------ #
    # Buffering / Low Latency toggle
    # ------------------------------------------------------------------ #
    @property
    def low_latency(self) -> bool:
        return self._low_latency

    def set_low_latency(self, enabled: bool, reload: bool = True) -> None:
        """Switch buffering profile. Reloads the current channel so demuxer-cache
        properties actually re-size (they only fully apply on the next load)."""
        enabled = bool(enabled)
        self._low_latency = enabled
        self._prefs.low_latency = enabled
        self._apply_buffering()
        log.info("Low Latency %s.", "ON" if enabled else "OFF")
        self.state_changed.emit(
            "Low Latency ON (close to live)" if enabled else "Low Latency OFF (deep cache)"
        )
        # Live-only: reloading VOD would restart the movie from the beginning
        # (and the buffering profile barely matters for a fixed file anyway).
        if reload and self._current_url and self._is_live:
            self._reload_current()
            self.watchdog.reset()
            self._reset_drift_baseline()
            self._hwdec_retries = 0
            QTimer.singleShot(_HWDEC_CHECK_MS, self.verify_hwdec)

    def _apply_buffering(self) -> None:
        profile = LOW_LATENCY if self._low_latency else DEEP_CACHE
        for key, value in profile.items():
            self._set_property(key, value)

    # ------------------------------------------------------------------ #
    # Transport / audio
    # ------------------------------------------------------------------ #
    def toggle_pause(self) -> bool:
        self._user_paused = not self._user_paused
        self._set_property("pause", self._user_paused)
        if not self._user_paused:
            # Unpausing: pause legitimately accumulates wall-clock drift, so
            # start a fresh baseline rather than resyncing instantly.
            self._reset_drift_baseline()
        return self._user_paused

    @property
    def paused(self) -> bool:
        return self._user_paused

    def set_volume(self, volume: int) -> int:
        vol = _clamp(volume, 0, 100)
        self._set_property("volume", vol)
        self._prefs.volume = vol
        return vol

    @property
    def volume(self) -> int:
        return _clamp(self._get_property("volume") or self._prefs.volume, 0, 100)

    def toggle_mute(self) -> bool:
        muted = not bool(self._get_property("mute"))
        self._set_property("mute", muted)
        self._prefs.mute = muted
        return muted

    @property
    def muted(self) -> bool:
        return bool(self._get_property("mute"))

    def stop(self) -> None:
        self.watchdog.stop()
        self._drift_timer.stop()
        try:
            self.mpv.command("stop")
        except Exception:  # pragma: no cover
            pass

    # ------------------------------------------------------------------ #
    # Live stats (resolution + how far behind the live edge)
    # ------------------------------------------------------------------ #
    def video_size(self) -> tuple[int, int] | None:
        """Decoded video resolution (w, h), or None if not yet known."""
        w = self._get_property("width")
        h = self._get_property("height")
        try:
            if w and h:
                return int(w), int(h)
        except (TypeError, ValueError):
            pass
        return None

    def seconds_behind_live(self) -> float | None:
        """Approximate seconds behind the live edge.

        Combines two signals, taking the larger (worse) of the two:
        * mpv's ``demuxer-cache-duration`` — the span of data buffered ahead of
          the playback position (≈ readahead: ~3-5s in Low Latency, ~20-30s with
          deep cache).
        * The measured live-drift (see ``_tick_drift``): wall-clock time elapsed
          vs. time-pos actually advanced since the last resync baseline. Unlike
          the cache span, this captures drift accumulated from stalls that the
          cache-duration alone would hide.
        """
        cache_duration = self.buffered_seconds()
        if cache_duration is None:
            return self._drift
        return max(self._drift, cache_duration)

    def buffered_seconds(self) -> float | None:
        """Span of data buffered ahead of playback (``demuxer-cache-duration``),
        or None if unknown. Use this — not ``seconds_behind_live`` — for buffer
        health, which shouldn't be inflated by accumulated live drift."""
        value = self._get_property("demuxer_cache_duration")
        try:
            return float(value) if value is not None else None
        except (TypeError, ValueError):
            return None

    def playback_fraction(self) -> float | None:
        """Read-only position/duration fraction for seekable (VOD) content —
        None for live streams (no duration) or before playback starts."""
        pos = self._get_property("time_pos")
        duration = self._get_property("duration")
        try:
            if pos is None or not duration:
                return None
            return max(0.0, min(1.0, float(pos) / float(duration)))
        except (TypeError, ValueError, ZeroDivisionError):
            return None

    # ------------------------------------------------------------------ #
    # Live-drift monitor
    # ------------------------------------------------------------------ #
    def _reset_drift_baseline(self) -> None:
        """Restart the drift baseline (base position captured lazily on the
        next tick, since time-pos is None while the stream is connecting)."""
        self._drift_clock.start()
        self._drift_base_pos = None
        self._drift = 0.0  # don't report stale drift while re-baselining

    def _tick_drift(self) -> None:
        if self._user_paused or self.watchdog.is_reconnecting:
            # Neither state should accumulate drift; restart cleanly so the
            # baseline picks up fresh once normal playback resumes.
            self._reset_drift_baseline()
            return

        time_pos = self._get_property("time_pos")
        if time_pos is None:
            return
        try:
            time_pos = float(time_pos)
        except (TypeError, ValueError):
            return

        if self._drift_base_pos is None:
            self._drift_base_pos = time_pos
            self._drift_clock.start()
            return

        elapsed = self._drift_clock.elapsed() / 1000.0
        advanced = time_pos - self._drift_base_pos
        if advanced < -2.0:
            # time-pos jumped backwards: a timestamp discontinuity (demuxer
            # reconnect / PTS reset), not drift. Re-baseline instead of
            # computing a bogus huge drift and triggering a resync storm.
            log.info(
                "Drift monitor: time-pos discontinuity (%.1fs backwards) — re-baselining.",
                -advanced,
            )
            self._reset_drift_baseline()
            return
        drift = max(0.0, elapsed - advanced)
        self._drift = drift

        limit = _DRIFT_LIMIT_LOW_LATENCY if self._low_latency else _DRIFT_LIMIT_DEEP_CACHE
        if drift > limit:
            log.warning(
                "Live drift %.1fs exceeds limit %.1fs — resyncing to live edge.",
                drift,
                limit,
            )
            self.state_changed.emit(f"Behind live by ~{int(drift)}s — resyncing to live…")
            self._reload_current()
            self.watchdog.reset()
            return

    # ------------------------------------------------------------------ #
    # Property helpers (mpv names use hyphens; tolerate errors)
    # ------------------------------------------------------------------ #
    def _set_property(self, name: str, value) -> None:
        try:
            self.mpv[name.replace("_", "-")] = value
        except Exception:  # pragma: no cover - some props are write-when-idle
            log.debug("Could not set mpv property %s=%r", name, value, exc_info=True)

    def _get_property(self, name: str):
        try:
            return getattr(self.mpv, name)
        except Exception:
            return None


def _clamp(value, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return lo
    return max(lo, min(hi, n))
