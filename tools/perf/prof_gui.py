"""Offscreen perf harness for the IPTV player.

Usage:  python perf_harness.py [out.json] [--shots DIR]

Builds the real MainWindow with a stubbed mpv + a fake Xtream provider of
realistic size (15k live channels, 6k movies, 2.5k series) whose icons are
served by a local HTTP server, then times the hot user paths and paint cost.
Never touches the network or the user's real profile (APPDATA -> temp dir).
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
_tmp = tempfile.mkdtemp(prefix="iptv_perf_")
# Windows keeps the profile in APPDATA/LOCALAPPDATA, Linux in the XDG dirs
for _k in ("APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME", "XDG_STATE_HOME"):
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


import cProfile, pstats  # noqa: E401,E402
PROFILE = {"movies_open_ms", "series_open_ms", "show_home_ms", "movie_detail_open_ms", "series_detail_open_ms", "mainwindow_construct_ms", "live_select_all_15k_ms", "play_stream_ms"}


def timed(name: str):
    class _T:
        def __enter__(self):
            self.pr = cProfile.Profile() if name in PROFILE else None
            if self.pr:
                self.pr.enable()
            self.t = time.perf_counter()

        def __exit__(self, *a):
            RESULTS[name] = round((time.perf_counter() - self.t) * 1000, 1)
            if self.pr:
                self.pr.disable()
                with open(f"prof_{name}.txt", "w") as fh:
                    st = pstats.Stats(self.pr, stream=fh)
                    st.sort_stats("cumulative").print_stats(40)
                    st.sort_stats("tottime").print_stats(30)

    return _T()


# --------------------------------------------------------------------------- #
# local image server: /img/<n>.png -> a 512x512 PNG (or 300x450 poster)
# --------------------------------------------------------------------------- #
def _png(w: int, h: int, hue: int) -> bytes:
    img = QImage(w, h, QImage.Format.Format_ARGB32)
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


_LOGO = [_png(512, 512, h * 37) for h in range(8)]
_POSTER = [_png(400, 600, h * 53) for h in range(8)]


class _H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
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


srv = _TS(("127.0.0.1", 0), _H)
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


class FakeMpvWidget(QWidget):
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


mw.MpvGlWidget = FakeMpvWidget

random.seed(7)
WORDS = ["Sport", "News", "Cinema", "Kids", "Music", "Doc", "Max", "HD", "4K", "UHD", "Plus",
         "One", "Two", "Arena", "World", "Prime", "Gold", "Action", "Drama", "beIN", "Sky"]
N_CATS, N_LIVE, N_MOV, N_SER = 250, 15000, 6000, 2500
CATS = [Category(str(i), f"{random.choice(WORDS)} {random.choice(WORDS)} {i}") for i in range(N_CATS)]
LIVE = [Stream(id=i + 1, name=f"{random.choice(WORDS)} {random.choice(WORDS)} {i}",
               category=CATS[i % N_CATS].name, icon=None, epg_id=f"e{i}",
               num=i + 1, category_id=CATS[i % N_CATS].id) for i in range(N_LIVE)]
VCATS = [Category(str(1000 + i), f"Genre {random.choice(WORDS)} {i}") for i in range(60)]
MOVIES = [Movie(id=50000 + i, name=f"{random.choice(WORDS)} {random.choice(WORDS)} Movie {i}",
                category=VCATS[i % 60].name, icon=None,
                category_id=VCATS[i % 60].id, rating=round(random.uniform(4, 9), 1),
                year=str(1990 + i % 35), added=1_700_000_000 + i, container="mkv")
          for i in range(N_MOV)]
SCATS = [Category(str(2000 + i), f"Series {random.choice(WORDS)} {i}") for i in range(40)]
SERIES = [Series(id=90000 + i, name=f"{random.choice(WORDS)} Show {i}", category=SCATS[i % 40].name,
                 icon=None, category_id=SCATS[i % 40].id,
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
                               "movie_image": None}}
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
with timed("show_home_ms"):
    w._show_home()
    settle()
pump(30)
grab_cost(w, "home_after_play")

# Movies library (6k across 60 genres; All first)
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

with timed("movie_detail_open_ms"):
    w._open_movie_detail(MOVIES[3])
    settle()
pump(100)
grab_cost(w, "movie_detail")

with timed("series_open_ms"):
    w._home._open_series()
    wait_until(lambda: getattr(w._home.series_page.library, "_items", None) or False, 15000)
    settle()
pump(50)
grab_cost(w, "series_library")
with timed("series_detail_open_ms"):
    w._open_series_detail(SERIES[2])
    settle()
pump(150)
grab_cost(w, "series_detail")

# Search: type a query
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
w._show_home()
pump(1500)
grab_cost(w, "home_with_logos")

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
