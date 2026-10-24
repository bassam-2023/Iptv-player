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

# Start detection: poll time-pos this often until the first frame plays (a
# fallback for the mpv 'playback-restart' event, which is the primary cue).
_START_PROBE_MS = 250
# VOD liveness: a movie/episode that still hasn't produced a frame this long
# after load() is reported as failed (mpv may keep a dead HTTP connection
# open for its full network timeout without ever raising an end-file error).
_VOD_START_TIMEOUT_MS = 25000
# Retry/Reload of a movie/episode restarts it where it was, once it had played
# at least this far (matches the Continue-watching threshold). The restart
# counts as "started" only once time-pos is within _RESUME_TOLERANCE_S of that
# point (mpv lands on the keyframe before it), or after _RESUME_MAX_PROBES
# start probes if the server won't let it seek.
_RETRY_RESUME_MIN_S = 30.0
_RESUME_TOLERANCE_S = 10.0
_RESUME_MAX_PROBES = 20

# mpv event ids (libmpv client.h) we care about. python-mpv hands its event
# callbacks an MpvEvent whose ``event_id.value`` is one of these ints; the
# offscreen test stub passes the event *name* instead — _event_name() accepts
# either.
_EVENT_NAMES = {2: "log-message", 6: "start-file", 7: "end-file",
                8: "file-loaded", 21: "playback-restart"}
_EVENTS_WANTED = {"log-message", "end-file", "file-loaded", "playback-restart"}


def _lazy_decode(value):
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return value


def _event_name(event) -> str:
    eid = getattr(event, "event_id", None)
    value = getattr(eid, "value", eid)
    if isinstance(value, int):
        return _EVENT_NAMES.get(value, "")
    return str(value or "")


def describe_load_error(file_error: str | None, net_hint: str | None = None) -> str:
    """Turn mpv's terse ``file_error`` (plus the last network error line mpv
    logged, when there was one) into a sentence a viewer can act on."""
    hint = (net_hint or "").lower()
    err = (file_error or "").lower()
    if "404" in hint:
        return "This title isn't available on the server (404 Not Found)."
    if any(code in hint for code in ("401", "403", "406", "509", "456", "458")):
        return ("The server refused the connection. Your account may be in use "
                "on another device, or the subscription may have expired.")
    if any(k in hint for k in ("refused", "timed out", "timeout", "resolve", "unreachable")):
        return "Couldn't reach the server. Check your connection and try again."
    if "unrecognized" in err or "unknown format" in err:
        return "This file's format isn't supported."
    if "no audio or video" in err:
        return "The stream contained no playable audio or video."
    if "not supported" in err or "unsupported" in err:
        return "This stream isn't supported."
    return "The server couldn't deliver this stream."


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
    # Fired once per load, on the GUI thread, when the first frame actually
    # plays (mpv 'playback-restart', or time-pos appearing) — the cue to drop
    # any "Connecting…" status.
    playback_started = Signal()
    # A movie/episode failed to load (dead URL, refused connection, bad
    # format, or no frame within _VOD_START_TIMEOUT_MS). Payload = a
    # human-readable reason. Live TV doesn't emit this: the watchdog owns
    # live failures (reconnect → "Channel unavailable"); the reason is still
    # available there via ``last_error``.
    playback_error = Signal(str)
    # A movie/episode played to its end (VOD only).
    playback_finished = Signal()
    # stop() was called: nothing is loaded any more.
    stopped = Signal()
    # mpv event thread -> GUI thread hop (auto-queued: emitter and receiver
    # live on different threads). Payload = (event name, event dict).
    _mpv_event = Signal(str, object)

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
        # Bumped by every load/reload: stale start probes from an earlier
        # load see a different value and stop.
        self._load_seq = 0
        # Bumped only by a fresh load (load / Low Latency toggle / stop), not
        # by watchdog or drift reloads of the same stream: a reconnect right
        # after load() must not cancel that load's hardware-decode check.
        self._hwdec_seq = 0
        # mpv playlist-entry id of the current load (None if unknown), so a
        # late end-file for the *previous* file can't fail the new one.
        self._entry_id: int | None = None
        self._started = False
        # VOD restart point for retry() (see _RETRY_RESUME_MIN_S), the seek
        # fallback issued for it, and the start probes spent waiting on it.
        self._resume_at: float | None = None
        self._resume_seeked = False
        self._resume_probes = 0
        # Last non-None time-pos mpv reported (written on mpv's event thread,
        # a plain attribute store): after an end-file error time-pos is gone,
        # but retry() still needs to know where the viewer was.
        self._last_pos: float | None = None
        self._last_error: str | None = None
        # Last HTTP/network error line mpv logged — written on mpv's event
        # thread (a plain attribute store), read on the GUI thread.
        self._net_hint: str | None = None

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

        self.watchdog.failed.connect(self._on_watchdog_failed)

        self._drift_timer = QTimer(self)
        self._drift_timer.setInterval(_DRIFT_POLL_MS)
        self._drift_timer.timeout.connect(self._tick_drift)

        # Playback-start fallback probe + VOD liveness deadline (see
        # _START_PROBE_MS / _VOD_START_TIMEOUT_MS).
        self._start_probe = QTimer(self)
        self._start_probe.setInterval(_START_PROBE_MS)
        self._start_probe.timeout.connect(self._probe_started)
        self._vod_deadline = QTimer(self)
        self._vod_deadline.setSingleShot(True)
        self._vod_deadline.setInterval(_VOD_START_TIMEOUT_MS)
        self._vod_deadline.timeout.connect(self._on_vod_deadline)

        # mpv events arrive on python-mpv's own event thread: the callback
        # only filters + forwards through a Qt signal (queued to this, the GUI
        # thread) and never touches Qt objects or controller state itself.
        self._mpv_event.connect(self._on_mpv_event)
        try:
            self.mpv.register_event_callback(self._mpv_event_cb)
        except Exception:  # pragma: no cover - very old python-mpv
            log.warning("mpv event callbacks unavailable; load errors won't be reported.",
                        exc_info=True)
        try:
            self.mpv.observe_property("time-pos", self._on_time_pos)
        except Exception:  # pragma: no cover - defensive
            log.debug("Could not observe time-pos.", exc_info=True)

    # ------------------------------------------------------------------ #
    # Channel loading
    # ------------------------------------------------------------------ #
    def load(self, stream: Stream, url: str, *, start: float | None = None) -> None:
        """Load a channel / movie / episode by URL (hard-cut replace).

        ``start`` (VOD only): begin at this position in seconds; playback
        only counts as started once it gets there."""
        self._current_stream = stream
        self._current_url = url
        self._is_live = getattr(stream, "kind", "live") == "live"
        self._user_paused = False
        self._hwdec_retries = 0
        self._last_error = None
        self._resume_at = None if self._is_live or not start else float(start)
        self._last_pos = None
        name = getattr(stream, "name", "?")
        log.info("Loading %s %r (id=%s%s).",
                 "channel" if self._is_live else "media", name, stream.id,
                 f", from {self._resume_at:.0f}s" if self._resume_at else "")
        self._set_property("pause", False)
        if not self._play(url):
            self.state_changed.emit(f"Failed to load {name}")
            return
        self.channel_changed.emit(stream)
        self.state_changed.emit(f"Loading {name}…")
        if self._is_live:
            self._vod_deadline.stop()
            self.watchdog.start()
            self._reset_drift_baseline()
            self._drift_timer.start()
        else:
            # VOD is a fixed file: the live watchdog/drift monitor would treat
            # EOF, pauses and seeks as stalls and "resync" by reloading —
            # restarting the movie. Neither belongs here. VOD gets the
            # end-file error path + a start deadline instead.
            self.watchdog.stop()
            self._drift_timer.stop()
            self._vod_deadline.start()
        self._schedule_hwdec_check()

    def _play(self, url: str) -> bool:
        """loadfile-replace ``url`` and start a new load generation (resets
        start detection, remembers mpv's playlist-entry id). False if mpv
        rejected the command outright."""
        self._load_seq += 1
        self._started = False
        self._net_hint = None
        self._resume_seeked = False
        self._resume_probes = 0
        try:
            if self._resume_at is not None:
                # loadfile <url> replace, with a per-file start option.
                self.mpv.loadfile(url, "replace", start=f"{self._resume_at:.1f}")
            else:
                self.mpv.play(url)  # loadfile <url> replace
        except Exception:  # pragma: no cover - defensive
            log.exception("mpv.play failed for %s", url)
            return False
        # The replace has already swapped the playlist by the time loadfile
        # returns, so entry 0 is the file just queued. (Read the 'playlist'
        # property itself: python-mpv's mpv["..."] reads options/..., where
        # playlist/0/id doesn't exist.)
        self._entry_id = None
        try:
            playlist = self._get_property("playlist") or []
            first = playlist[0] if playlist else None
            entry = first.get("id") if isinstance(first, dict) else None
            self._entry_id = int(entry) if entry is not None else None
        except Exception:
            self._entry_id = None
        self._start_probe.start()
        return True

    def _schedule_hwdec_check(self) -> None:
        """Queue a fresh hardware-decode check (retiring any pending one)."""
        self._hwdec_seq += 1
        seq = self._hwdec_seq
        QTimer.singleShot(_HWDEC_CHECK_MS, lambda: self.verify_hwdec(seq))

    def _reload_current(self) -> None:
        """Re-issue play() for the current URL (used by toggle + watchdog)."""
        if self._current_url:
            self._play(self._current_url)
        # A reload reconnects at the live edge — drift resets from here.
        self._reset_drift_baseline()

    def retry(self) -> None:
        """Manual retry / reload (the failure panel's Retry, the gear menu's
        Reload): re-arms everything. A movie/episode that had got going
        restarts where it was rather than from 0:00."""
        if not (self._current_stream and self._current_url):
            return
        start = None
        if not self._is_live:
            if self._started:
                start = self.position()
                if start is None:
                    start = self._last_pos
            else:
                start = self._resume_at  # an earlier restart that never landed
            try:
                start = float(start) if start is not None else None
            except (TypeError, ValueError):
                start = None
            if start is not None and start < _RETRY_RESUME_MIN_S:
                start = None
        self.load(self._current_stream, self._current_url, start=start)

    def _on_stream_unhealthy(self) -> None:
        """Watchdog says the stream keeps looping or is unrecoverable — let the
        owner decide on a different source/format for this channel."""
        if self._current_stream is not None:
            self.stream_unhealthy.emit(self._current_stream)

    def _on_watchdog_failed(self) -> None:
        # The watchdog gave up for good: stop the drift monitor too, or its
        # resync-by-reload would quietly restart the whole reconnect cycle
        # behind the "Channel unavailable" panel.
        self._drift_timer.stop()
        self._start_probe.stop()

    @property
    def current_stream(self) -> Stream | None:
        return self._current_stream

    @property
    def is_live(self) -> bool:
        """True for live TV, False for seekable VOD (movie/episode)."""
        return self._is_live

    @property
    def last_error(self) -> str | None:
        """Human-readable reason the current load last failed, if mpv
        reported one (cleared on every load)."""
        return self._last_error

    @property
    def has_started(self) -> bool:
        """True once the current load has played its first frame."""
        return self._started

    # ------------------------------------------------------------------ #
    # mpv events (end-file errors/EOF, playback start)
    # ------------------------------------------------------------------ #
    def _mpv_event_cb(self, event) -> None:
        """python-mpv event thread. Filter cheaply, then hop to the GUI
        thread via a queued signal — never touch Qt objects here."""
        try:
            name = _event_name(event)
            if name not in _EVENTS_WANTED:
                return
            if name == "log-message":
                self._sniff_log(event)
                return
            data = {}
            if name == "end-file":
                try:
                    data = dict(event.as_dict(decoder=_lazy_decode) or {})
                except Exception:
                    data = {}
                # Older libmpv: reason/error only on the raw struct.
                raw = getattr(event, "data", None)
                if "reason" not in data and raw is not None and hasattr(raw, "reason"):
                    data["reason"] = {0: "eof", 1: "stop", 2: "stop", 3: "quit",
                                      4: "error", 5: "redirect"}.get(raw.reason, "")
            self._mpv_event.emit(name, data)
        except Exception:  # pragma: no cover - never raise into python-mpv
            log.debug("mpv event callback failed.", exc_info=True)

    def _sniff_log(self, event) -> None:
        """Remember the last HTTP/network error mpv logged, so a load error
        can say *why* (404 vs refused vs unreachable) — end-file only ever
        says "loading failed"."""
        raw = getattr(event, "data", None)
        try:
            level = str(getattr(raw, "level", "") or "")
            if level not in ("error", "warn", "fatal"):
                return
            text = str(getattr(raw, "text", "") or "")
        except Exception:
            return
        low = text.lower()
        if any(k in low for k in ("http error", "server returned", "connection refused",
                                  "timed out", "failed to resolve", "unreachable")):
            self._net_hint = text.strip()

    def _on_mpv_event(self, name: str, data) -> None:
        """GUI thread."""
        if name in ("playback-restart", "file-loaded"):
            # file-loaded only means the container opened; the first frame
            # (playback-restart) is what "started" means to a viewer.
            # Also require a real time-pos: a late playback-restart from the
            # file this load just replaced must not count.
            if name == "playback-restart":
                self._probe_started()
            return
        if name != "end-file" or self._current_stream is None:
            return
        entry = data.get("playlist_entry_id") if isinstance(data, dict) else None
        if entry is not None and self._entry_id is not None:
            try:
                if int(entry) != self._entry_id:
                    return  # a late event about the file we already replaced
            except (TypeError, ValueError):
                pass
        reason = str(data.get("reason", "") or "").lower()
        if reason == "error":
            self._on_load_error(str(data.get("file_error", "") or ""))
        elif reason == "eof":
            if self._is_live:
                # A live stream "ending" is a dropped connection: reconnect
                # now instead of waiting out the stall detector.
                self.watchdog.notify_ended()
            else:
                self._vod_deadline.stop()
                self._start_probe.stop()
                log.info("Finished %r.", getattr(self._current_stream, "name", "?"))
                self.playback_finished.emit()

    def _on_load_error(self, file_error: str, message: str | None = None) -> None:
        message = message or describe_load_error(file_error, self._net_hint)
        self._last_error = message
        name = getattr(self._current_stream, "name", "?")
        log.warning("Load failed for %r: %s (mpv: %s; net: %s)",
                    name, message, file_error or "?", self._net_hint or "-")
        self._start_probe.stop()
        if self._is_live:
            self.watchdog.notify_ended()
            return
        self._vod_deadline.stop()
        self.state_changed.emit(f"Couldn't play {name}")
        self.playback_error.emit(message)

    def _on_time_pos(self, _name, value) -> None:
        """python-mpv event thread: remember the last real position."""
        if value is not None:
            self._last_pos = value

    def _probe_started(self) -> None:
        if self._current_stream is None:
            self._start_probe.stop()
            return
        pos = self._get_property("time_pos")
        if pos is None:
            return
        if self._resume_at is not None and not self._started:
            try:
                short = float(pos) < self._resume_at - _RESUME_TOLERANCE_S
            except (TypeError, ValueError):
                short = False
            if short and self._resume_probes < _RESUME_MAX_PROBES:
                # The start option didn't take (yet): seek there once, and
                # hold "started" back so nothing samples a 0:00 position.
                if not self._resume_seeked:
                    self._resume_seeked = True
                    self.seek_to(self._resume_at)
                self._resume_probes += 1
                if not self._start_probe.isActive():
                    self._start_probe.start()
                return
            self._resume_at = None
        self._mark_started()

    def _mark_started(self) -> None:
        self._start_probe.stop()
        if self._started or self._current_stream is None:
            return
        self._started = True
        self._vod_deadline.stop()
        self._last_error = None
        if self._is_live and self.watchdog.gave_up:
            # The last reload connected after the watchdog gave up: the
            # channel is playing again, so monitor it again (start() also
            # retires the "Channel unavailable" state).
            log.info("Channel came back after the watchdog gave up; monitoring again.")
            self.watchdog.start()
            self._reset_drift_baseline()
            self._drift_timer.start()
        self.playback_started.emit()

    def _on_vod_deadline(self) -> None:
        if self._started or self._current_stream is None or self._is_live:
            return
        if self._net_hint:
            message = describe_load_error("", self._net_hint)
        else:
            message = "The server didn't respond. Please try again."
        self._on_load_error("timed out", message)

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
    def verify_hwdec(self, seq: int | None = None) -> None:
        """Check the *active* decoder; warn visibly if it's software.

        ``seq`` ties a scheduled check to the load that queued it: a check
        (or retry chain) from an earlier channel is dropped instead of
        reporting on whatever is playing now."""
        if seq is not None and seq != self._hwdec_seq:
            return
        if self._current_stream is None:
            return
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
                QTimer.singleShot(_HWDEC_CHECK_MS, lambda: self.verify_hwdec(seq))
                return
            # ...still nothing. This is NOT a software-decode problem — the
            # stream just isn't delivering data (channel down / blocked / the
            # single allowed connection is busy). Don't blame the GPU; the
            # watchdog's "Reconnecting…" overlay already covers it.
            log.warning("No video after %d checks (codec=None) — stream not "
                        "delivering data, not a decode issue.", self._hwdec_retries)
            return

        # A video codec IS present but it's decoding on the CPU -> real warning.
        log.warning("SOFTWARE DECODE — hwdec=%r, codec=%r. 4K HEVC may stutter; "
                    "check the libmpv build / GPU drivers.", current, vcodec)
        # Viewer-facing (shown as a toast over the video): plain words, no
        # glyphs the bundled fonts lack.
        codec = str(vcodec or "").upper()
        msg = (
            f"Software decoding{f' ({codec})' if codec else ''} — the GPU isn't "
            "decoding this stream, so 4K may stutter. Updating graphics drivers "
            "usually fixes it."
        )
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
            # A user-initiated reload re-arms monitoring from scratch — even
            # after the watchdog gave up (start(), not reset(), which is a
            # no-op once give-up has disabled it).
            self.watchdog.start()
            self._reset_drift_baseline()
            self._drift_timer.start()
            self._hwdec_retries = 0
            self._schedule_hwdec_check()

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
        value = self._get_property("volume")
        if value is None:  # (0 is a real volume, not "unknown")
            value = self._prefs.volume
        return _clamp(value, 0, 100)

    def toggle_mute(self) -> bool:
        muted = not bool(self._get_property("mute"))
        self._set_property("mute", muted)
        self._prefs.mute = muted
        return muted

    @property
    def muted(self) -> bool:
        return bool(self._get_property("mute"))

    def stop(self) -> None:
        """Stop playback and forget the current stream (so nothing reads a
        stopped channel as "playing": closeEvent's last-channel persistence,
        retry(), the OSD stats poll)."""
        self.watchdog.stop()
        self._drift_timer.stop()
        self._start_probe.stop()
        self._vod_deadline.stop()
        self._load_seq += 1  # cancels pending start probes
        self._hwdec_seq += 1  # ...and hwdec checks
        try:
            self.mpv.command("stop")
        except Exception:  # pragma: no cover
            pass
        had_stream = self._current_stream is not None
        self._current_stream = None
        self._current_url = None
        self._entry_id = None
        self._user_paused = False
        self._started = False
        self._resume_at = None
        self._last_pos = None
        self._last_error = None
        self._drift = 0.0
        if had_stream:
            self.stopped.emit()

    # ------------------------------------------------------------------ #
    # Audio / subtitle tracks
    # ------------------------------------------------------------------ #
    def _tracks(self, kind: str) -> list[dict]:
        tracks = self._get_property("track_list") or []
        out = []
        for t in tracks:
            if not isinstance(t, dict) or t.get("type") != kind:
                continue
            tid = t.get("id")
            if tid is None:
                continue
            lang = str(t.get("lang") or "")
            title = str(t.get("title") or "")
            if not title:
                bits = [lang.upper() if lang else f"Track {tid}"]
                codec = str(t.get("codec") or "")
                if codec:
                    bits.append(codec.upper())
                channels = t.get("demux-channel-count") or t.get("audio-channels")
                if kind == "audio" and channels:
                    bits.append(f"{channels}ch")
                if t.get("external"):
                    bits.append("external")
                title = " · ".join(bits)
            out.append({
                "id": int(tid),
                "title": title,
                "lang": lang,
                "selected": bool(t.get("selected")),
                "default": bool(t.get("default")),
            })
        return out

    def audio_tracks(self) -> list[dict]:
        """Audio tracks of the current file: ``[{id, title, lang, selected,
        default}]`` (title is synthesized from lang/codec when the file has
        none). Empty until the file has loaded."""
        return self._tracks("audio")

    def subtitle_tracks(self) -> list[dict]:
        """Subtitle tracks of the current file, same shape as audio_tracks()."""
        return self._tracks("sub")

    def set_audio_track(self, track_id: int) -> None:
        self._set_property("aid", int(track_id))

    def set_subtitle_track(self, track_id: int | None) -> None:
        """Select a subtitle track, or turn subtitles off with ``None``."""
        if track_id is None:
            self._set_property("sid", "no")
        else:
            self._set_property("sid", int(track_id))
            self._set_property("sub_visibility", True)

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

    def video_format(self) -> tuple[float | None, bool]:
        """(frames per second or None, HDR?) of the decoded video — feeds the
        in-video quality badges. HDR = a PQ / HLG transfer curve."""
        fps = None
        for prop in ("container_fps", "estimated_vf_fps"):
            try:
                value = float(self._get_property(prop) or 0)
            except (TypeError, ValueError):
                value = 0.0
            if value > 1:
                fps = value
                break
        params = self._get_property("video_params")
        gamma = params.get("gamma") if isinstance(params, dict) else None
        return fps, gamma in ("pq", "hlg")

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
        if not self.watchdog.enabled:
            # Gave up (or stopped): a drift "resync" would silently restart
            # the reconnect cycle behind the "Channel unavailable" panel.
            self._drift_timer.stop()
            return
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
