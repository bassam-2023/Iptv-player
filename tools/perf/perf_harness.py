"""Offscreen perf harness for the IPTV player.

Usage:  python perf_harness.py [out.json] [--shots DIR]

Builds the real MainWindow with a stubbed mpv + a fake Xtream provider of
realistic size (15k live channels, 6k movies, 2.5k series) whose icons are
served by a local HTTP server, then times the hot user paths and paint cost.
Never touches the network or the user's real profile (APPDATA, LOCALAPPDATA
and the XDG config/state dirs -> a temp dir).

Environment:
  IPTV_PERF_DATA_DIR   reuse this dir instead of a fresh temp dir, so a second
                       run starts with the first run's on-disk image cache. The
                       image server then keeps its port across runs (cache keys
                       include the URL).
  IPTV_PERF_CORRUPT=N  before booting, overwrite the cached files of N row logos
                       with garbage; the run reports whether they were detected,
                       deleted and fetched again.
"""
from __future__ import annotations

import http.server
import json
import os
import random
import socketserver
import statistics
import sys
import tempfile
import threading
import time
from unittest.mock import MagicMock

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
sys.path.insert(0, ROOT)
os.environ["QT_QPA_PLATFORM"] = "offscreen"
_DATA_ENV = ("APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME", "XDG_STATE_HOME")
_REAL_ENV = {k: os.environ.get(k) for k in _DATA_ENV}


def _real_data_dirs() -> list[str]:
    """Where the app keeps the user's real profile, logs and image cache."""
    home = os.path.expanduser("~")
    bases = [_REAL_ENV["APPDATA"], _REAL_ENV["LOCALAPPDATA"],
             _REAL_ENV["XDG_CONFIG_HOME"] or os.path.join(home, ".config"),
             _REAL_ENV["XDG_STATE_HOME"] or os.path.join(home, ".local", "state"),
             tempfile.gettempdir()]  # log + image-cache fallback without LOCALAPPDATA
    return sorted({os.path.join(b, "IPTVPlayer") for b in bases if b})


def _snapshot(dirs: list[str]) -> dict[str, tuple[float, int]]:
    out = {}
    for d in dirs:
        for base, _sub, files in os.walk(d):
            for f in files:
                p = os.path.join(base, f)
                try:
                    st = os.stat(p)
                except OSError:
                    continue
                out[p] = (st.st_mtime, st.st_size)
    return out


_REAL_DIRS = _real_data_dirs()
_REAL_BEFORE = _snapshot(_REAL_DIRS)
_tmp = os.environ.get("IPTV_PERF_DATA_DIR")
if _tmp:
    _tmp = os.path.abspath(_tmp)
    if any(os.path.abspath(v) == _tmp for v in _REAL_ENV.values() if v) or \
            os.path.join(_tmp, "IPTVPlayer") in _REAL_DIRS:
        sys.exit("IPTV_PERF_DATA_DIR must not be a real profile location")
    os.makedirs(_tmp, exist_ok=True)
else:
    _tmp = tempfile.mkdtemp(prefix="iptv_perf_")
for _k in _DATA_ENV:
    os.environ[_k] = _tmp

T0 = time.perf_counter()
sys.modules["mpv"] = MagicMock()

from PySide6.QtCore import QBuffer, QByteArray, QCoreApplication, QIODevice, Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
app = QApplication(["perf"])
T_QT = time.perf_counter() - T0

RESULTS: dict[str, float] = {}
ERRORS: list[str] = []
QT_WARNINGS: list[str] = []


def _hook(et, ev, tb):  # PySide routes exceptions escaping slots/events here
    import traceback
    ERRORS.append("".join(traceback.format_exception(et, ev, tb))[-1500:])


sys.excepthook = _hook
from PySide6.QtCore import QtMsgType, qInstallMessageHandler  # noqa: E402


def _qt_msg(mode, _ctx, msg):
    if mode in (QtMsgType.QtWarningMsg, QtMsgType.QtCriticalMsg, QtMsgType.QtFatalMsg):
        QT_WARNINGS.append(str(msg)[:300])


qInstallMessageHandler(_qt_msg)
SHOTS = None
if "--shots" in sys.argv:
    SHOTS = sys.argv[sys.argv.index("--shots") + 1]
    os.makedirs(SHOTS, exist_ok=True)


def pump(ms: float = 0) -> None:
    end = time.perf_counter() + ms / 1000
    while True:
        app.processEvents()
        if time.perf_counter() >= end:
            break
        time.sleep(0.002)


def settle(rounds: int = 4) -> None:
    for _ in range(rounds):
        app.processEvents()


def timed(name: str):
    class _T:
        def __enter__(self):
            self.t = time.perf_counter()

        def __exit__(self, *a):
            RESULTS[name] = round((time.perf_counter() - self.t) * 1000, 1)

    return _T()


# --------------------------------------------------------------------------- #
# local image server: /img/<n>.png -> a 512x512 PNG (or 300x450 poster)
# --------------------------------------------------------------------------- #
def _png(w: int, h: int, hue: int, dark: bool = False) -> bytes:
    img = QImage(w, h, QImage.Format.Format_ARGB32)
    if dark:  # a black wordmark-style logo on transparency (needs the light plate)
        img.fill(QColor(0, 0, 0, 0))
        p = QPainter(img)
        p.setBrush(QColor("#111318"))
        p.setPen(QColor("#111318"))
        p.drawRoundedRect(w // 8, h // 3, w * 3 // 4, h // 3, 20, 20)
        p.end()
    else:
        img.fill(QColor.fromHsl(hue % 360, 160, 120))
        p = QPainter(img)
        p.setPen(QColor("white"))
        p.drawEllipse(w // 4, h // 4, w // 2, h // 2)
        p.end()
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return bytes(ba)


_LOGO = [_png(512, 512, h * 37, dark=h == 7) for h in range(8)]
_POSTER = [_png(400, 600, h * 53) for h in range(8)]


SERVED = [0]  # image requests answered (a warm disk cache should cut these)
_SERVED_LOCK = threading.Lock()


class _H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        with _SERVED_LOCK:
            SERVED[0] += 1
        n = int("".join(c for c in self.path if c.isdigit()) or 0)
        body = (_POSTER if "poster" in self.path else _LOGO)[n % 8]
        time.sleep(0.01)
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


class _TS(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True


def _serve() -> _TS:
    """The image server. With IPTV_PERF_DATA_DIR it reuses the previous run's
    port, so the image URLs (and their disk-cache keys) stay the same."""
    port_file = os.path.join(_tmp, "perf_port.txt")
    if os.environ.get("IPTV_PERF_DATA_DIR"):
        try:
            with open(port_file) as fh:
                return _TS(("127.0.0.1", int(fh.read().strip())), _H)
        except (OSError, ValueError):
            pass  # first run, or the port is taken: the cache will miss
    s = _TS(("127.0.0.1", 0), _H)
    with open(port_file, "w") as fh:
        fh.write(str(s.server_address[1]))
    return s


srv = _serve()
threading.Thread(target=srv.serve_forever, daemon=True).start()
IMG = f"http://127.0.0.1:{srv.server_address[1]}"

# --------------------------------------------------------------------------- #
# app imports (timed)
# --------------------------------------------------------------------------- #
t = time.perf_counter()
from iptv_player.config import Profile, load_config, save_profiles  # noqa: E402
import iptv_player.config as _cfgmod  # noqa: E402

_cfgmod.migrate_legacy_data = lambda: None  # never copy the old dev config (it holds credentials) into the temp dir
from iptv_player.ui import main_window as mw  # noqa: E402

# Never query GitHub / open an UpdateDialog from a harness run.
mw.MainWindow._check_for_updates = lambda self, silent=True: None
from iptv_player.ui import theme  # noqa: E402
from iptv_player.xtream.models import Category, Episode, Movie, Programme, Series, Stream  # noqa: E402

RESULTS["import_main_window_ms"] = round((time.perf_counter() - t) * 1000, 1)
RESULTS["qt_boot_ms"] = round(T_QT * 1000, 1)

# --------------------------------------------------------------------------- #
# image pipeline instrumentation (passive: changes no timing or ordering)
# --------------------------------------------------------------------------- #
from iptv_player.ui import image_cache  # noqa: E402

_MAIN = threading.main_thread()
IMG_IO = {"gui_thread_io": 0, "trim_calls": 0, "trim_gui_thread": 0}
_hit = threading.local()
_orig_load, _orig_store, _orig_trim = image_cache.load, image_cache.store, image_cache.trim


def _load(url, max_edge):
    if threading.current_thread() is _MAIN:
        IMG_IO["gui_thread_io"] += 1
    img = _orig_load(url, max_edge)
    _hit.disk = img is not None
    return img


def _store(*a, **k):
    if threading.current_thread() is _MAIN:
        IMG_IO["gui_thread_io"] += 1
    return _orig_store(*a, **k)


def _trim(*a, **k):
    IMG_IO["trim_calls"] += 1
    if threading.current_thread() is _MAIN:
        IMG_IO["trim_gui_thread"] += 1
    return _orig_trim(*a, **k)


image_cache.load, image_cache.store, image_cache.trim = _load, _store, _trim
_orig_schedule_trim = image_cache.schedule_trim
# the app trims 45 s after the window shows; the scenario runs ~10 s
image_cache.schedule_trim = lambda delay_ms=0: _orig_schedule_trim(1500)

PHASE = ["boot", time.perf_counter()]
POOL_THREADS: set[int] = set()  # native ids of image-pool threads (thread churn)
ART: list[tuple[str, float, float, float, bool]] = []  # phase, t_phase, t_queued, t_done, from_disk
_orig_run_async = mw.run_async


def _run_async(fn, *args, pool="default", **kw):
    if pool != "image":
        return _orig_run_async(fn, *args, pool=pool, **kw)
    phase, t_phase, t_q = PHASE[0], PHASE[1], time.perf_counter()

    def _timed(*a, **k):
        POOL_THREADS.add(threading.get_native_id())
        _hit.disk = False
        try:
            return fn(*a, **k)
        finally:
            ART.append((phase, t_phase, t_q, time.perf_counter(), _hit.disk))

    return _orig_run_async(_timed, *args, pool=pool, **kw)


mw.run_async = _run_async


def phase(name: str) -> None:
    PHASE[:] = [name, time.perf_counter()]


CORRUPT: list[str] = []
_n_corrupt = int(os.environ.get("IPTV_PERF_CORRUPT", "0") or 0)
if _n_corrupt:
    for _i in range(200):  # the first rows of "All channels"
        _p = image_cache._path(f"{IMG}/logo{_i}.png", mw._ROW_LOGO * 2)
        if os.path.exists(_p):
            with open(_p, "wb") as _fh:
                _fh.write(b"not an image")
            CORRUPT.append(_p)
            if len(CORRUPT) >= _n_corrupt:
                break


FRAME_PENDING = [False]  # a simulated video frame is requested but not painted yet


class FakeMpvWidget(QWidget):
    # Like QOpenGLWidget: emitted once a frame has been composed (here: right
    # after the fake frame's paint), which is when _FrameSync runs overlay repaints.
    from PySide6.QtCore import Signal as _Signal
    frameSwapped = _Signal()

    def __init__(self, options, parent=None):
        super().__init__(parent)
        m = MagicMock()
        m.width = 3840
        m.height = 2160
        m.time_pos = 12.0
        m.duration = 5400.0
        m.demuxer_cache_duration = 3.0
        m.pause = False
        m.core_idle = False
        m.hwdec_current = "nvdec"
        m.video_codec = "hevc"
        m.track_list = []
        m.video_params = {"w": 3840, "h": 2160, "gamma": "pq"}
        m.container_fps = 50.0
        self.mpv = m

    def shutdown(self):
        pass

    def frame_pending(self) -> bool:  # like MpvGlWidget.frame_pending
        return FRAME_PENDING[0]

    def paintEvent(self, event):  # noqa: N802
        from PySide6.QtCore import QTimer as _QTimer
        FRAME_PENDING[0] = False
        _QTimer.singleShot(0, self.frameSwapped.emit)  # "after composition"


mw.MpvGlWidget = FakeMpvWidget

random.seed(7)
WORDS = ["Sport", "News", "Cinema", "Kids", "Music", "Doc", "Max", "HD", "4K", "UHD", "Plus",
         "One", "Two", "Arena", "World", "Prime", "Gold", "Action", "Drama", "beIN", "Sky"]
N_CATS, N_LIVE, N_MOV, N_SER = 250, 15000, 6000, 2500
CATS = [Category(str(i), f"{random.choice(WORDS)} {random.choice(WORDS)} {i}") for i in range(N_CATS)]
LONG_CAT = CATS[3] = Category("3", "UK | SPORTS ★ PREMIUM ★ beIN / Sky / TNT Sports Ultra HD 4K Backup Feeds (Events Only)")
LIVE = [Stream(id=i + 1, name=f"{random.choice(WORDS)} {random.choice(WORDS)} {i}",
               category=CATS[i % N_CATS].name, icon=f"{IMG}/logo{i}.png", epg_id=f"e{i}",
               num=i + 1, category_id=CATS[i % N_CATS].id) for i in range(N_LIVE)]
VCATS = [Category(str(1000 + i), f"Genre {random.choice(WORDS)} {i}") for i in range(60)]
MOVIES = [Movie(id=50000 + i, name=f"{random.choice(WORDS)} {random.choice(WORDS)} Movie {i}",
                category=VCATS[i % 60].name, icon=f"{IMG}/poster{i}.png",
                category_id=VCATS[i % 60].id, rating=round(random.uniform(4, 9), 1),
                year=str(1990 + i % 35), added=1_700_000_000 + i, container="mkv")
          for i in range(N_MOV)]
SCATS = [Category(str(2000 + i), f"Series {random.choice(WORDS)} {i}") for i in range(40)]
SERIES = [Series(id=90000 + i, name=f"{random.choice(WORDS)} Show {i}", category=SCATS[i % 40].name,
                 icon=f"{IMG}/poster{i}.png", category_id=SCATS[i % 40].id,
                 rating=7.5, year="2020", plot="A plot " * 20, genre="Drama")
          for i in range(N_SER)]


class FakeClient:
    display_host = "fake.example"

    def __init__(self, *a, **k):
        self.calls: list[str] = []

    def close(self):
        pass

    def authenticate(self, timeout=None):
        return {"username": "u", "status": "Active", "exp_date": "1900000000",
                "max_connections": "1", "active_cons": "0"}

    def get_categories(self):
        self.calls.append("cats")
        return list(CATS)

    def get_streams(self, category_id=None):
        self.calls.append(f"streams:{category_id}")
        if category_id is None:
            return list(LIVE)
        return [s for s in LIVE if s.category_id == str(category_id)]

    def get_short_epg(self, stream_id, limit=4):
        now = int(time.time())
        import base64
        return [{"title": base64.b64encode(f"Programme {stream_id}".encode()).decode(),
                 "start_timestamp": str(now - 600), "stop_timestamp": str(now + 1800),
                 "description": ""}]

    def get_simple_data_table(self, stream_id):
        now = int(time.time()) // 1800 * 1800
        return [Programme(f"Show {stream_id}-{k}", now + k * 1800, now + (k + 1) * 1800)
                for k in range(-2, 10)]

    def get_vod_categories(self):
        return list(VCATS)

    def get_vod_streams(self, category_id=None):
        if category_id is None:
            return list(MOVIES)
        return [m for m in MOVIES if m.category_id == str(category_id)]

    def get_vod_info(self, vod_id):
        return {"info": {"plot": "Plot " * 40, "cast": "A, B, C, D", "genre": "Drama",
                         "duration": "01:40:00", "rating": "7.1"}}

    def get_series_categories(self):
        return list(SCATS)

    def get_series(self, category_id=None):
        if category_id is None:
            return list(SERIES)
        return [s for s in SERIES if s.category_id == str(category_id)]

    def get_series_info(self, series_id):
        return {"info": {"plot": "Plot"}, "episodes": {
            str(s): [{"id": str(series_id * 100 + s * 20 + e), "title": f"Ep {e}",
                      "episode_num": e, "season": s, "container_extension": "mkv",
                      "info": {"duration": "00:45:00", "plot": "p",
                               "movie_image": f"{IMG}/poster{e}.png"}}
                     for e in range(1, 13)] for s in range(1, 5)}}

    def parse_episodes(self, info):
        from iptv_player.xtream.client import XtreamClient
        return XtreamClient.parse_episodes(info)

    def build_url(self, stream, fmt="ts"):
        return f"http://fake/live/{stream.id}.{fmt}"

    def build_vod_url(self, movie):
        return f"http://fake/movie/{movie.id}.mkv"

    def build_series_url(self, ep):
        return f"http://fake/series/{ep.id}.mkv"


def grab_cost(widget, name: str, n: int = 5) -> None:
    times = []
    for _ in range(n):
        t = time.perf_counter()
        pm = widget.grab()
        times.append((time.perf_counter() - t) * 1000)
    RESULTS[f"paint_{name}_ms"] = round(statistics.median(times), 1)
    if SHOTS:
        pm.save(os.path.join(SHOTS, f"{name}.png"))


def wait_until(pred, timeout_ms=20000) -> bool:
    end = time.perf_counter() + timeout_ms / 1000
    while time.perf_counter() < end:
        app.processEvents()
        if pred():
            return True
        time.sleep(0.001)
    return False


# --------------------------------------------------------------------------- #
# scenario
# --------------------------------------------------------------------------- #
with timed("theme_apply_ms"):
    cfg = load_config()
    theme.set_accent(cfg.ui.accent)
    theme.apply_theme(app)

prof = Profile(name="Perf", host="http://fake.example", username="u", password="p")
save_profiles([prof])
cfg.state.active_profile = "Perf"

client = FakeClient()
phase("home_first")
with timed("mainwindow_construct_ms"):
    w = mw.MainWindow(cfg, client, user_info=client.authenticate())
with timed("mainwindow_show_ms"):
    w.resize(1600, 900)
    w.show()
    pump()

with timed("first_categories_ready_ms"):
    wait_until(lambda: w.list_cat.count() > 2)
pump(50)
grab_cost(w, "home_dashboard")

# Live TV: All channels (15k)
phase("live")
w._home._go_live()
pump(30)
all_row = next((i for i in range(w.list_cat.count())
                if "All" in (w.list_cat.item(i).text() or "")), 1)
with timed("live_select_all_15k_ms"):
    w.list_cat.setCurrentRow(all_row)
    wait_until(lambda: len(w._channels) >= N_LIVE)
    settle()
grab_cost(w, "live_tv")

# scroll channel list: 40 page-steps, each followed by a repaint
lst = getattr(w, "list_chan", None)
if lst is not None:
    sb = lst.verticalScrollBar()
    times = []
    for k in range(40):
        t = time.perf_counter()
        sb.setValue(sb.value() + sb.pageStep())
        lst.viewport().repaint()
        app.processEvents()
        times.append((time.perf_counter() - t) * 1000)
    RESULTS["live_scroll_step_median_ms"] = round(statistics.median(times), 2)
    RESULTS["live_scroll_step_max_ms"] = round(max(times), 2)

# filter typing
times = []
for ch in "sport":
    t = time.perf_counter()
    w.ed_filter.setText(w.ed_filter.text() + ch)
    app.processEvents()
    times.append((time.perf_counter() - t) * 1000)
RESULTS["live_filter_keystroke_max_ms"] = round(max(times), 1)
w._filter_timer.stop() if hasattr(w, "_filter_timer") else None
with timed("live_filter_apply_ms"):
    w._apply_channel_filter()
    settle()
pump(100)

w.ed_filter.clear()
pump(400)

# play a channel (fake mpv)
with timed("play_stream_ms"):
    w._play_stream(LIVE[5])
    w.controller.playback_started.emit()
    settle()
pump(20)
grab_cost(w, "player_playing")

# zap 20 times
times = []
for _ in range(20):
    t = time.perf_counter()
    w._zap(1)
    app.processEvents()
    times.append((time.perf_counter() - t) * 1000)
RESULTS["zap_median_ms"] = round(statistics.median(times), 2)
RESULTS["zap_max_ms"] = round(max(times), 2)

# Home again (recent row now populated)
phase("home_after_play")
with timed("show_home_ms"):
    w._show_home()
    settle()
pump(30)
grab_cost(w, "home_after_play")

# Movies library (6k across 60 genres; All first)
phase("movies")
with timed("movies_open_ms"):
    w._home._open_movies()
    wait_until(lambda: getattr(w._home.movies_page.library, "_items", None) or False, 15000)
    settle()
pump(50)
grab_cost(w, "movies_library")
lib = w._home.movies_page.library
scroll = getattr(lib, "_scroll", None) or getattr(lib, "scroll", None)
if scroll is not None:
    sb = scroll.verticalScrollBar()
    times = []
    for k in range(25):
        t = time.perf_counter()
        sb.setValue(sb.value() + max(200, sb.pageStep()))
        scroll.viewport().repaint()
        app.processEvents()
        times.append((time.perf_counter() - t) * 1000)
    RESULTS["movies_scroll_step_median_ms"] = round(statistics.median(times), 2)
    RESULTS["movies_scroll_step_max_ms"] = round(max(times), 2)

# genre switch timings
if VCATS:
    times = []
    for c in VCATS[:5]:
        t = time.perf_counter()
        w._load_movies_category(c.id)
        settle(8)
        times.append((time.perf_counter() - t) * 1000)
    RESULTS["movies_genre_switch_median_ms"] = round(statistics.median(times), 1)

phase("movie_detail")
with timed("movie_detail_open_ms"):
    w._open_movie_detail(MOVIES[3])
    settle()
pump(100)
grab_cost(w, "movie_detail")

phase("series")
with timed("series_open_ms"):
    w._home._open_series()
    wait_until(lambda: getattr(w._home.series_page.library, "_items", None) or False, 15000)
    settle()
pump(50)
grab_cost(w, "series_library")
phase("series_detail")
with timed("series_detail_open_ms"):
    w._open_series_detail(SERIES[2])
    settle()
pump(150)
grab_cost(w, "series_detail")

# Search: type a query
phase("search")
with timed("search_open_ms"):
    w._home._open_search()
    settle()
pump(50)
search_edit = getattr(w._home, "_search_input", None)  # the page's DashSearch field
if search_edit is not None:
    times = []
    for ch in "sport":
        t = time.perf_counter()
        search_edit.setText(search_edit.text() + ch)
        app.processEvents()
        times.append((time.perf_counter() - t) * 1000)
    pump(500)
    RESULTS["search_keystroke_max_ms"] = round(max(times), 1)
    with timed("search_settle_ms"):
        pump(400)
grab_cost(w, "search")

# Guide
with timed("guide_open_ms"):
    w._home._open_guide()
    settle()
pump(300)
grab_cost(w, "guide")

with timed("settings_open_ms"):
    w._home._nav_settings.click()  # the sidebar's own path (page + nav state)
    settle()
pump(250)  # past the 150 ms page cross-fade
grab_cost(w, "settings")

# image pipeline: how long until all on-screen home logos arrive
phase("home_end")
w._show_home()
pump(1500)
grab_cost(w, "home_with_logos")

# screenshots of states the timed scenario doesn't show (after all timings)
if SHOTS:
    w._home._go_live()
    pump(30)
    long_row = next(i for i in range(w.list_cat.count())
                    if w.list_cat.item(i).data(Qt.ItemDataRole.UserRole) == LONG_CAT.id)
    w.list_cat.setCurrentRow(long_row)
    wait_until(lambda: len(w._channels) == N_LIVE // N_CATS)
    pump(300)
    grab_cost(w, "live_long_category", n=1)
    w.ed_filter.setText("zzz no such channel")
    w._apply_channel_filter()
    pump(50)
    grab_cost(w, "live_nomatch", n=1)
    w.ed_filter.clear()
    w._apply_channel_filter()

# let every queued fetch finish (and the shortened trim run) before reading the stats
wait_until(lambda: not w._card_logo_waiters and not w._icon_fetching
           and IMG_IO["trim_calls"] >= 1, 10000)
pump(100)
image_cache.schedule_trim()  # once per session: a second call must not trim again
pump(1700)
RESULTS["img_server_requests"] = SERVED[0]
RESULTS["img_pool_threads_created"] = len(POOL_THREADS)
for k, v in image_cache.stats.items():
    RESULTS[f"img_cache_{k}"] = v
for k, v in IMG_IO.items():
    RESULTS[f"img_{k}"] = v
RESULTS["img_cache_files"] = sum(1 for e in os.scandir(image_cache.cache_dir())
                                 if e.name.endswith(".img")) if os.path.isdir(image_cache.cache_dir()) else 0
RESULTS["img_cache_dir_is_temp"] = int(image_cache.cache_dir().startswith(_tmp))
by_phase: dict[str, list] = {}
for ph, t_ph, t_q, t_done, disk in ART:
    by_phase.setdefault(ph, []).append((t_q, t_done, disk, t_ph))
for ph, rows in by_phase.items():
    RESULTS[f"art_{ph}_fetches"] = len(rows)
    RESULTS[f"art_{ph}_from_disk"] = sum(1 for r in rows if r[2])
    RESULTS[f"art_{ph}_latency_median_ms"] = round(statistics.median((d - q) * 1000 for q, d, _x, _p in rows), 1)
    RESULTS[f"art_{ph}_all_done_ms"] = round(max((d - p) * 1000 for _q, d, _x, p in rows), 1)
if CORRUPT:
    RESULTS["img_corrupt_planted"] = len(CORRUPT)
    RESULTS["img_corrupt_refetched_ok"] = sum(1 for p in CORRUPT if not QImage(p).isNull())
# Player overlays with the OSD up (last, so no earlier timing shifts).
# 1) No video frames: the overlays' OWN repaint traffic, per widget.
# 2) A simulated 50 fps video (the fake video widget updated every 20 ms):
#    window syncs/s. On the real GPU every sync is one composition of the
#    video texture + overlays, so syncs above 50/s are overlay-only
#    compositions (the target is ~50: overlay repaints ride the frames).
from collections import Counter  # noqa: E402
from PySide6.QtCore import QEvent, QObject, QTimer  # noqa: E402

PAINTS: Counter = Counter()
SYNCS = [0]
# Deferred overlay repaints (_FrameSync batches) issued while a video frame is
# pending, so both land in one window repaint. On the real GPU each such
# repaint makes Qt repaint the whole video area in raster (every overlay), so
# _FrameSync must run them between frames, never inside one.
# Target: 0. (Paint counts can't show this offscreen: the fake video is plain
# raster and repaints the overlays above it on every frame anyway.)
# Window syncs above 50/s under the simulated 50 fps video are overlay
# repaints of their own — intended (~66/s: 50 frames + ~16 LIVE-dot ticks);
# never "fix" that by folding them into the frames.
MERGED = [0]
COUNT_MERGED = [False]


def _frame_tick() -> None:
    FRAME_PENDING[0] = True
    vc.video.update()


class _PaintCounter(QObject):
    def eventFilter(self, obj, ev):  # noqa: N802
        t = ev.type()
        if t == QEvent.Type.Paint:
            PAINTS[f"{type(obj).__name__}#{obj.objectName()}"] += 1
        elif t == QEvent.Type.UpdateRequest and obj is w:
            SYNCS[0] += 1
        return False


w._home._go_live()
w._play_stream(LIVE[7])
w.controller.playback_started.emit()
w.controller.watchdog.stop()  # the fake mpv never advances: no "Reconnecting…"
vc = w.video_container
_orig_run = vc._frame_sync._run


def _counted_run() -> None:
    if COUNT_MERGED[0] and FRAME_PENDING[0]:
        MERGED[0] += 1
    _orig_run()


vc._frame_sync._run = _counted_run
vc.reconnect.hide_overlay()
vc.clear_status()
keep = QTimer()
keep.setInterval(250)  # same as gpu_bench: keep the OSD up
keep.timeout.connect(vc._show_osd)
vc._show_osd()
keep.start()
pump(600)
_pc = _PaintCounter()
app.installEventFilter(_pc)
t_osd = time.perf_counter()
pump(3000)
el = time.perf_counter() - t_osd
app.removeEventFilter(_pc)
keep.stop()
RESULTS["osd_overlay_syncs_per_s"] = round(SYNCS[0] / el, 1)
RESULTS["osd_overlay_paints_per_s"] = round(sum(PAINTS.values()) / el, 1)
for k, v in PAINTS.most_common(12):
    RESULTS[f"osd_paint_{k}"] = round(v / el, 1)
frames = QTimer()
frames.setTimerType(Qt.TimerType.PreciseTimer)
frames.setInterval(20)
frames.timeout.connect(_frame_tick)
SYNCS[0] = 0
frames.start()
keep.start()
pump(300)
MERGED[0] = 0
COUNT_MERGED[0] = True
app.installEventFilter(_pc)
t_osd = time.perf_counter()
n0, s0 = 0, SYNCS[0]
pump(3000)
el = time.perf_counter() - t_osd
app.removeEventFilter(_pc)
COUNT_MERGED[0] = False
frames.stop()
keep.stop()
RESULTS["osd_video50_window_syncs_per_s"] = round((SYNCS[0] - s0) / el, 1)
RESULTS["osd_video50_overlay_repaints_inside_frames_per_s"] = round(MERGED[0] / el, 1)
RESULTS["osd_visible"] = int(vc.osd.isVisible() and vc.now_playing.isVisible())
if SHOTS:
    grab_cost(vc, "player_osd", n=1)

# player paths: VOD card (poster slot + second line), PiP and fullscreen round
# trips; screenshots only, but exceptions here count like everywhere else
def _player_shot(name: str) -> None:
    w.controller.playback_started.emit()
    w.controller.watchdog.stop()
    vc.reconnect.hide_overlay()
    vc.clear_status()
    vc._show_osd()
    pump(400)
    vc._update_live_stats()
    pump(50)
    if SHOTS:
        grab_cost(vc, name, n=1)


w._play_media(MOVIES[3], resume=False)
_player_shot("player_vod")
w._play_media(Episode(id=777001, title="The Long Night", season=2, episode=5, container="mkv",
                  duration="00:52:00", icon=f"{IMG}/poster5.png", series_name="Arena Show 2"),
              resume=False)
_player_shot("player_episode")
w._play_stream(LIVE[9])
_player_shot("player_live")
w._set_pip(True)
pump(200)
_player_shot("player_pip")
w._set_pip(False)
pump(200)
w._set_fullscreen(True)
pump(200)
_player_shot("player_fullscreen")
w._set_fullscreen(False)
pump(200)
RESULTS["osd_name_shown_with_card"] = int(vc.osd.lbl_channel.isVisible() and vc.now_playing.isVisible())

_after = _snapshot(_REAL_DIRS)
RESULTS["real_profile_files_written"] = sum(1 for p, v in _after.items() if _REAL_BEFORE.get(p) != v)

RESULTS["total_wall_s"] = round(time.perf_counter() - T0, 2)
RESULTS["home_logo_cache_entries"] = len(w._home_logo_cache)

RESULTS["slot_exceptions"] = len(ERRORS)
RESULTS["qt_warnings"] = len(QT_WARNINGS)
for e in ERRORS[:5]:
    print("EXCEPTION: " + e, file=sys.stderr)
for q in sorted(set(QT_WARNINGS))[:15]:
    print("QT WARNING: " + q, file=sys.stderr)
out = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("--") else None
txt = json.dumps(RESULTS, indent=1)
print(txt)
if out:
    with open(out, "w") as fh:
        fh.write(txt)
w._closing = True
os._exit(0)
