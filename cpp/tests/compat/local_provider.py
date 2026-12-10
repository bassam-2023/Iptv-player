"""A local stand-in for an Xtream panel, so startup / channel-switch timings
don't depend on the real provider (its DNS, its load, the account's single
connection) and never touch the real account.

    from local_provider import LocalProvider, make_profile_dir
    with LocalProvider() as lp:
        make_profile_dir(appdata_dir, lp)   # %APPDATA%\\IPTVPlayer for a "Local" profile
        ...                                 # run the app with APPDATA=appdata_dir

It answers the player_api.php calls the app makes (sign-in, live categories,
live streams, short EPG) after the delays measured on the real provider, and
serves /live/<user>/<pass>/<id>.ts from a generated 1080p50 H.264 test stream
(like the provider's channels): first byte after FIRST_BYTE_S, a ~2 s burst,
then real-time pace, looping. Its 440 Hz tone is never heard: the profile
written by make_profile_dir is muted.

Test media (gitignored, never committed) is looked up by media_path(): in
IPTV_MEDIA_DIR if set, then cpp/tests/media/, then tools/perf/media/ at the
repo root (where the files lived before), then the same folder in the main
checkout when this tree is a git worktree under .claude/worktrees/. The 1080p
stream is made with ffmpeg from PATH on first use, into cpp/tests/media/. The
4K HEVC file (test4k_pq.ts) can't be made here: copy it into one of those
folders.
"""

from __future__ import annotations

import http.server
import json
import os
import socketserver
import struct
import subprocess
import sys
import threading
import time
import zlib
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
CPP = os.path.dirname(os.path.dirname(HERE))
REPO = os.path.dirname(CPP)
MEDIA_NAME = "test1080_h264.ts"
MEDIA_SECS = 20


def media_dirs() -> list[str]:
    dirs = [os.environ.get("IPTV_MEDIA_DIR", ""), os.path.join(CPP, "tests", "media"), os.path.join(REPO, "tools", "perf", "media")]
    parts = os.path.normpath(REPO).split(os.sep)
    if len(parts) > 3 and parts[-3:-1] == [".claude", "worktrees"]:  # a worktree: the main checkout is three folders up
        dirs.append(os.path.join(os.sep.join(parts[:-3]), "tools", "perf", "media"))
    return [d for d in dirs if d]


def media_path(name: str) -> str | None:
    """The first copy of a test media file in media_dirs(), or None."""
    for folder in media_dirs():
        if os.path.exists(os.path.join(folder, name)):
            return os.path.join(folder, name)
    return None

# Delays measured on the real provider (seconds).
DELAYS = {"auth": 0.20, "get_live_categories": 0.12, "get_live_streams": 0.15,
          "get_live_streams_all": 1.2, "get_short_epg": 0.10}
FIRST_BYTE_S = 0.45  # stream request -> first byte (redirect + panel)

# Failure modes, by stream id, for testing the player's watchdog: drop, stall, replay old video,
# refuse with an HTTP error, or fail the first requests and then work.
MODE_DROP = 900001       # plays 8 s, then the connection closes
MODE_STALL = 900002      # plays 8 s, then no more data on an open connection
MODE_REPLAY = 900003     # every 6 s of playing, re-sends the last 3 s
MODE_RECOVER = 900004    # the first 2 requests get HTTP 503, later ones play
MODE_HTTP = {900403: 403, 900404: 404, 900509: 509}

LAST_CAT = "665"
LAST_ID = 163571
CATEGORIES = [{"category_id": LAST_CAT, "category_name": "SPORTS 4K", "parent_id": 0}] + [
    {"category_id": str(700 + i), "category_name": f"Category {i + 1}", "parent_id": 0}
    for i in range(72)]
STREAMS = [{"num": n + 1, "name": f"SPORTS {n + 1} 4k+" if n else "SPORTS 1 4k+", "stream_type": "live",
            "stream_id": LAST_ID + n, "stream_icon": "", "epg_channel_id": None,
            "category_id": LAST_CAT} for n in range(24)]
STREAMS += [{"num": 25 + n, "name": f"Channel {n + 1}", "stream_type": "live", "stream_id": 200000 + n,
             "stream_icon": "", "epg_channel_id": None, "category_id": str(700 + n % 72)}
            for n in range(6000)]


# Opt-in (--dataset scroll): the rows the scroll benches measure (iptv_bench scrollapp, scroll_gate.py), the same the earlier Python app's
# scroll bench handed its window in process: 150 categories, 800 channels in the first, each with a logo and two programmes.
SCROLL_CATEGORIES = [{"category_id": str(i), "category_name": f"{'UK' if i % 3 else 'AR'} | Category number {i}", "parent_id": 0}
                     for i in range(150)]
SCROLL_CATEGORIES[1]["category_name"] = "UK | SPORTS PREMIUM beIN / Sky / TNT Sports Ultra HD 4K Backup Feeds (Events Only)"
SCROLL_STREAMS = [{"num": i + 1, "name": f"Channel number {i + 1}{' 4K' if i % 7 == 0 else ' HD' if i % 3 == 0 else ''}",
                   "stream_type": "live", "stream_id": i + 1, "stream_icon": "/img/%d.png" % i, "epg_channel_id": f"e{i}",
                   "category_id": "0"} for i in range(800)]


# Opt-in (--dataset shots): what app_shots.py photographs the window on (iptv_bench shots --app), the same the earlier Python app's
# photograph bench handed its window, so tests/reference/app_shots stays valid: 60 categories, 400 channels in the first with logos, and
# the TV Guide's programmes.
SHOTS_CATEGORIES = [{"category_id": str(i), "category_name": f"{'UK' if i % 3 else 'AR'} | Category number {i}", "parent_id": 0}
                    for i in range(60)]
SHOTS_CATEGORIES[1]["category_name"] = "UK | SPORTS PREMIUM beIN / Sky / TNT Sports Ultra HD 4K Backup Feeds (Events Only)"
SHOTS_STREAMS = SCROLL_STREAMS[:400]


def _scroll_epg(stream_id: int) -> dict:
    import base64

    # A month long, as the scroll bench's pixel checks need them: the same third of the way through as half-hour ones, so rows paint the same,
    # but a progress bar doesn't move between a row's paint and a check's repaint seconds later.
    now, length = int(time.time()), 30 * 86400
    rows = []
    for k in range(2):
        title = base64.b64encode(f"Programme {stream_id} part {k + 1}".encode()).decode()
        rows.append({"title": title, "start_timestamp": str(now - length // 3 + k * length),
                     "stop_timestamp": str(now + 2 * length // 3 + k * length), "description": ""})
    return {"epg_listings": rows}


# The photograph bench's frozen clock (appclock.h), which its guide is laid out around.
SHOTS_FROZEN = 1_800_000_000


def _shots_guide(stream_id: int) -> dict:
    """The TV Guide in the shots data set: nothing for every fifth channel, so "no guide data" shows too, else 14 programmes from two
    hours before the frozen clock."""
    import base64

    if stream_id % 5 == 0:
        return {"epg_listings": []}
    t = SHOTS_FROZEN - 7200
    rows = []
    for k in range(14):
        span = (20 + (stream_id * 7 + k * 13) % 50) * 60
        rows.append({"title": base64.b64encode(f"Programme {stream_id} part {k + 1}".encode()).decode(),
                     "start_timestamp": str(t), "stop_timestamp": str(t + span),
                     "description": base64.b64encode(b"About this programme.").decode()})
        t += span
    return {"epg_listings": rows}


def _scroll_guide(stream_id: int) -> dict:
    """The TV Guide in the scroll data set: a day around now, programmes of mixed lengths."""
    import base64

    t = int(time.time()) - 7200
    rows = []
    for k in range(14):
        span = (20 + (stream_id * 7 + k * 13) % 50) * 60
        rows.append({"title": base64.b64encode(f"Programme {stream_id} part {k + 1}".encode()).decode(),
                     "start_timestamp": str(t), "stop_timestamp": str(t + span),
                     "description": base64.b64encode(b"A description of the programme.").decode()})
        t += span
    return {"epg_listings": rows}


def ensure_media() -> str:
    found = media_path(MEDIA_NAME)
    if found:
        return found
    MEDIA = os.path.join(CPP, "tests", "media", MEDIA_NAME)
    if not os.path.exists(MEDIA):
        os.makedirs(os.path.dirname(MEDIA), exist_ok=True)
        subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
             "-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=50",
             "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
             "-t", str(MEDIA_SECS), "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
             "-b:v", "8M", "-maxrate", "8M", "-bufsize", "16M", "-g", "50", "-keyint_min", "50",
             "-sc_threshold", "0", "-c:a", "aac", "-b:a", "128k", "-f", "mpegts", MEDIA],
            check=True)
    return MEDIA


_TRACE = os.environ.get("IPTV_STANDIN_LOG", "")
_TRACE_LOCK = threading.Lock()


def _stamp(t: float) -> str:
    return time.strftime("%H:%M:%S", time.localtime(t)) + f".{int(t * 1000) % 1000:03d}"


def _trace(line: str) -> None:
    with _TRACE_LOCK, open(_TRACE, "a", encoding="utf-8") as f:
        f.write(line + "\n")


class _Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    data: bytes = b""
    dataset = "default"
    base = ""
    auth_extra = 0.0  # opt-in: a slower sign-in answer, on top of DELAYS["auth"]
    expires = ""  # opt-in: the account's exp_date, in place of the data set's own
    lock = threading.Lock()
    requests: dict[int, int] = {}

    def _json(self, obj, delay: float) -> None:
        time.sleep(delay)
        body = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        url = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        try:
            if url.path == "/player_api.php" and self.dataset == "shots" and q.get("action") in (
                    "get_live_categories", "get_live_streams", "get_short_epg", "get_simple_data_table"):
                action = q["action"]
                if action == "get_live_categories":
                    self._json(SHOTS_CATEGORIES, 0.0)
                elif action == "get_live_streams":
                    # Every category answers with all of them, as the reference pictures were taken.
                    self._json([dict(s, stream_icon=self.base + s["stream_icon"]) for s in SHOTS_STREAMS], 0.0)
                elif action == "get_simple_data_table":
                    self._json(_shots_guide(int(q.get("stream_id") or 0)), 0.0)
                else:
                    self._json({"epg_listings": []}, 0.0)
            elif url.path == "/player_api.php" and self.dataset == "scroll" and q.get("action") in (
                    "get_live_categories", "get_live_streams", "get_short_epg", "get_simple_data_table"):
                action = q["action"]
                if action == "get_live_categories":
                    self._json(SCROLL_CATEGORIES, 0.0)
                elif action == "get_live_streams":
                    cat = q.get("category_id")
                    rows = [dict(s, stream_icon=self.base + s["stream_icon"]) for s in SCROLL_STREAMS if not cat or s["category_id"] == cat]
                    self._json(rows, 0.0)
                elif action == "get_simple_data_table":
                    self._json(_scroll_guide(int(q.get("stream_id") or 0)), 0.0)
                else:
                    self._json(_scroll_epg(int(q.get("stream_id") or 0)), 0.0)
            elif url.path == "/player_api.php":
                action = q.get("action", "auth")
                if action == "auth":
                    # The shots data set's own expiry, which the Settings page shows in the reference pictures.
                    expires = self.expires or ("1900000000" if self.dataset == "shots" else "1893456000")
                    self._json({"user_info": {"auth": 1, "username": "u", "status": "Active", "exp_date": expires,
                                              "max_connections": "1", "active_cons": "0"},
                                "server_info": {"url": "127.0.0.1"}}, DELAYS["auth"] + self.auth_extra)
                elif action == "get_live_categories":
                    self._json(CATEGORIES, DELAYS["get_live_categories"])
                elif action == "get_live_streams":
                    cat = q.get("category_id")
                    if cat:
                        self._json([s for s in STREAMS if s["category_id"] == cat], DELAYS["get_live_streams"])
                    else:
                        self._json(STREAMS, DELAYS["get_live_streams_all"])
                elif action == "get_short_epg":
                    self._json({"epg_listings": []}, DELAYS["get_short_epg"])
                else:
                    self._json([], 0.05)
            elif url.path.startswith("/live/"):
                self._stream()
            elif url.path.startswith("/img/"):
                self._logo(int("".join(c for c in url.path if c.isdigit()) or 0))
            else:
                self.send_error(404)
        except (ConnectionError, OSError):
            pass

    def _logo(self, n: int) -> None:
        """A 256x256 channel logo: one colour per ``n``, with a darker stripe."""
        r, g, b = (n * 67) % 200 + 40, (n * 131) % 200 + 40, (n * 29) % 200 + 40
        rows = b""
        for y in range(256):
            shade = 2 if 96 <= y < 160 else 1
            rows += b"\0" + bytes((r // shade, g // shade, b // shade)) * 256
        ihdr = struct.pack(">IIBBBBB", 256, 256, 8, 2, 0, 0, 0)

        def chunk(kind: bytes, data: bytes) -> bytes:
            return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

        body = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(rows, 1))
                + chunk(b"IEND", b""))
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _stream(self) -> None:
        if not _TRACE:
            self._serve_stream()
            return
        # Off by default (IPTV_STANDIN_LOG=<file>): one line per stream request, from arrival to close, in wall-clock time.
        port, t_in = self.client_address[1], time.time()
        _trace(f"{_stamp(t_in)} port {port} GET {self.path} {self.headers.get('Range') or ''}".rstrip())
        self._sent = 0
        self._first = 0.0
        how = "served to the end"
        try:
            self._serve_stream()
        except (ConnectionError, OSError) as e:
            how = f"{type(e).__name__}: {e}"
            raise
        finally:
            first = f"first byte {_stamp(self._first)}" if self._first else "no body"
            _trace(f"{_stamp(time.time())} port {port} closed after {time.time() - t_in:.3f} s, {first}, {self._sent} bytes ({how})")

    def _serve_stream(self) -> None:
        name = self.path.rsplit("/", 1)[-1].split(".")[0]
        sid = int(name) if name.isdigit() else 0
        time.sleep(FIRST_BYTE_S)
        if sid in MODE_HTTP:
            self.send_error(MODE_HTTP[sid])
            return
        if sid == MODE_RECOVER:
            with _Handler.lock:
                _Handler.requests[sid] = _Handler.requests.get(sid, 0) + 1
                if _Handler.requests[sid] <= 2:
                    self.send_error(503)
                    return
        self.send_response(200)
        self.send_header("Content-Type", "video/mp2t")
        self.end_headers()
        data, rate = self.data, len(self.data) / MEDIA_SECS
        burst, chunk = int(rate * 2), 188 * 350
        t0, sent, offset, replayed_at = time.perf_counter(), 0, 0, 0.0
        while True:
            pos = (sent + offset) % len(data)
            self.wfile.write(data[pos:pos + chunk])
            sent += min(chunk, len(data) - pos)
            if _TRACE:
                self._first = self._first or time.time()
                self._sent = sent
            played = time.perf_counter() - t0
            if sid == MODE_DROP and played > 8:
                return
            if sid == MODE_STALL and played > 8:
                time.sleep(600)
                return
            if sid == MODE_REPLAY and played - replayed_at > 6:
                replayed_at = played
                offset -= (int(rate * 3) // 188) * 188  # back 3 s, on a TS packet boundary
            if sent > burst:
                ahead = (sent - burst) / rate - (time.perf_counter() - t0)
                if ahead > 0:
                    time.sleep(ahead)

    def log_message(self, *_a):
        pass


class _Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True


class _WideServer(_Server):
    # socketserver's default listen backlog is 5: a client opening more connections at once than that waits about 500 ms for Windows to
    # retry the rest. The app fetching EPG and logos over HTTP opens up to 10 (the earlier Python benches got theirs in process). The
    # default data set keeps the old backlog, so startup baselines measured on it stay comparable.
    request_queue_size = 64


class LocalProvider:
    def __init__(self, dataset: str = "default", auth_extra: float = 0.0, expires: str = "") -> None:
        """auth_extra: seconds the sign-in answer takes beyond the real provider's measured delay; 0 unless a bench asks.
        expires: the account's exp_date (a Unix time), for a check on a subscription about to end."""
        _Handler.data = open(ensure_media(), "rb").read()
        _Handler.auth_extra = auth_extra
        _Handler.expires = expires
        self._srv = (_Server if dataset == "default" else _WideServer)(("127.0.0.1", 0), _Handler)
        self.base = f"http://127.0.0.1:{self._srv.server_address[1]}"
        _Handler.dataset, _Handler.base = dataset, self.base

    def __enter__(self) -> "LocalProvider":
        threading.Thread(target=self._srv.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *_exc) -> None:
        self._srv.shutdown()
        self._srv.server_close()


def make_profile_dir(appdata: str, provider: LocalProvider) -> str:
    """Write a muted "Local" profile (pointing at ``provider``) as after a
    normal session — last channel LAST_ID in LAST_CAT, a watch history of 4
    rows and 3 favorites — into ``appdata``\\IPTVPlayer. The files are
    tests/reference/local_profile.json, which the earlier Python app's own
    writers made; its password is DPAPI-protected afresh for the current user
    (profile_files.py). Returns that folder."""
    sys.path.insert(0, HERE)
    import profile_files

    files = profile_files.load(os.path.join(CPP, "tests", "reference", "local_profile.json"))
    profile_files.write_folder(files, appdata, {"@@BASE@@": provider.base})
    return os.path.join(appdata, "IPTVPlayer")


if __name__ == "__main__":
    with LocalProvider(sys.argv[sys.argv.index("--dataset") + 1] if "--dataset" in sys.argv else "default") as lp:
        print("Local provider at", lp.base, "- Ctrl+C to stop", flush=True)
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
