"""Real-GPU playback benchmark (Windows platform, real libmpv, NO provider).

Usage:  python gpu_bench.py out.json [--secs 12] [--hwdec nvdec] [--shot file.png]
                               [--size 1600x900] [--visible]

Unless --visible is given, the window is fully transparent (opacity 0),
click-through, never activated and without a taskbar button, so nothing shows
on screen while it still renders normally. Audio is always muted. The app's
startup update check is stubbed out (no network, no update dialog).

Plays a local 4K HEVC HDR MPEG-TS test file through the REAL MainWindow +
MpvGlWidget + PlayerController, served over a local HTTP server throttled to
real-time (like a live Xtream TS endpoint). APPDATA points at a temp dir and the
Xtream client is a fake, so the user's account/connection is never touched.

Measures: zap->first-frame latency, mpv dropped/delayed/mistimed frames, time
spent in paintGL on the GUI thread, and GUI event-loop lag (idle and while the
channel list is being scrolled).
"""
from __future__ import annotations

import http.server
import json
import os
import socketserver
import statistics
import sys
import tempfile
import threading
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
MEDIA = os.environ.get("IPTV_TEST_MEDIA") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "media", "test4k_pq.ts")
sys.path.insert(0, ROOT)
_tmp = tempfile.mkdtemp(prefix="iptv_gpu_")
# Windows keeps the profile in APPDATA/LOCALAPPDATA, Linux in the XDG dirs
for _k in ("APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME", "XDG_STATE_HOME"):
    os.environ[_k] = _tmp

args = sys.argv[1:]
OUT = args[0] if args and not args[0].startswith("--") else None
SECS = float(args[args.index("--secs") + 1]) if "--secs" in args else 12.0
HWDEC = args[args.index("--hwdec") + 1] if "--hwdec" in args else "nvdec"
SHOT = args[args.index("--shot") + 1] if "--shot" in args else None
VISIBLE = "--visible" in args  # default: transparent, click-through window
SIZE = tuple(int(x) for x in args[args.index("--size") + 1].split("x")) if "--size" in args else (1600, 900)

from iptv_player import main as appmain  # noqa: E402

appmain._prepare_libmpv()

from PySide6.QtCore import QCoreApplication, QElapsedTimer, Qt, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

QCoreApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
app = QApplication(["gpu_bench"])

from iptv_player.config import Profile, load_config, save_profiles  # noqa: E402
import iptv_player.config as _cfgmod  # noqa: E402

_cfgmod.migrate_legacy_data = lambda: None  # never copy the old dev config (it holds credentials) into the temp dir
from iptv_player.player import gl_widget as glw  # noqa: E402
from iptv_player.ui import main_window as mw  # noqa: E402
from iptv_player.ui import theme  # noqa: E402

# The 4 s startup update check would query GitHub and, if a newer release
# existed, open a visible UpdateDialog that takes focus — never in a bench.
mw.MainWindow._check_for_updates = lambda self, silent=True: None
from iptv_player.xtream.models import Category, Stream  # noqa: E402

ERRORS: list[str] = []


def _hook(et, ev, tb):
    import traceback
    txt = "".join(traceback.format_exception(et, ev, tb))[-1500:]
    ERRORS.append(txt)
    print("EXCEPTION:", txt, file=sys.stderr)


sys.excepthook = _hook

# ---------------------------------------------------------------- server --- #
DATA = open(MEDIA, "rb").read()
RATE = 26_000_000 / 8 * 1.15  # bytes/s, ~real-time for the 25 Mb/s encode


class _H(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def do_GET(self):  # noqa: N802
        self.send_response(200)
        self.send_header("Content-Type", "video/mp2t")
        self.end_headers()
        # burst the first ~2 s (panels do), then pace at ~real time
        t0 = time.perf_counter()
        sent, chunk = 0, 188 * 700
        burst = int(RATE * 2)
        try:
            while sent < len(DATA):
                self.wfile.write(DATA[sent:sent + chunk])
                sent += chunk
                if sent > burst:
                    ahead = (sent - burst) / RATE - (time.perf_counter() - t0)
                    if ahead > 0:
                        time.sleep(ahead)
        except (ConnectionError, OSError):
            pass

    def log_message(self, *a):
        pass


class _TS(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True


srv = _TS(("127.0.0.1", 0), _H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{srv.server_address[1]}"

CATS = [Category("1", "Sports"), Category("2", "News")]
LIVE = [Stream(id=i + 1, name=f"Test 4K HDR {i + 1}", category=CATS[i % 2].name,
               icon=None, epg_id=None, num=i + 1, category_id=CATS[i % 2].id)
        for i in range(400)]


class FakeClient:
    display_host = "local.test"

    def close(self):
        pass

    def authenticate(self, timeout=None):
        return {"username": "u", "status": "Active", "exp_date": "1900000000",
                "max_connections": "1", "active_cons": "0"}

    def get_categories(self):
        return list(CATS)

    def get_streams(self, category_id=None):
        return [s for s in LIVE if category_id is None or s.category_id == str(category_id)]

    def get_short_epg(self, stream_id, limit=4):
        return []

    def get_simple_data_table(self, stream_id):
        return []

    def get_vod_categories(self):
        return []

    def get_vod_streams(self, category_id=None):
        return []

    def get_series_categories(self):
        return []

    def get_series(self, category_id=None):
        return []

    def build_url(self, stream, fmt="ts"):
        return f"{BASE}/live/{stream.id}.ts"


# ---------------------------------------------------- paintGL accounting --- #
PAINT: list[float] = []
_orig_paint = glw.MpvGlWidget.paintGL


def _timed_paint(self):
    t = time.perf_counter()
    _orig_paint(self)
    PAINT.append((time.perf_counter() - t) * 1000)


NOBLOCK = "--noblock" in args
REPORT_SWAP = "--report-swap" in args
VSYNC = args[args.index("--video-sync") + 1] if "--video-sync" in args else None


def _paint_noblock(self):
    ctx = self._render_ctx
    if ctx is None or self._shutting_down:
        return
    ratio = self.devicePixelRatioF()
    ctx.render(flip_y=True, block_for_target_time=False, opengl_fbo={
        "w": max(1, int(round(self.width() * ratio))),
        "h": max(1, int(round(self.height() * ratio))),
        "fbo": self.defaultFramebufferObject()})


if NOBLOCK:
    _orig_paint = _paint_noblock
glw.MpvGlWidget.paintGL = _timed_paint
SWAPS = [0]

# ------------------------------------------------------------ the window --- #
cfg = load_config()
cfg.player.hwdec = HWDEC
cfg.player.low_latency = True
cfg.player.mute = True  # the test stream is a 440 Hz tone — never audible
theme.set_accent(cfg.ui.accent)
theme.apply_theme(app)
save_profiles([Profile(name="Bench", host="http://local.test", username="u", password="p")])
cfg.state.active_profile = "Bench"
cfg.state.last_stream_id = 0

client = FakeClient()
w = mw.MainWindow(cfg, client, user_info=client.authenticate())
w.resize(*SIZE)
if VISIBLE:
    w.move(40, 40)
    w.show()
    w.raise_()
else:
    # Hidden from the user but still a real, exposed GL window: fully
    # transparent, click-through, kept at the bottom, never activated and
    # without a taskbar button. (Parking it outside the desktop instead stops
    # Windows from painting it at all — 0 frames rendered.)
    w.setWindowFlag(Qt.WindowType.Tool, True)
    w.setWindowFlag(Qt.WindowType.WindowTransparentForInput, True)
    w.setWindowFlag(Qt.WindowType.WindowStaysOnBottomHint, True)
    w.setWindowFlag(Qt.WindowType.WindowDoesNotAcceptFocus, True)
    w.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
    w.setWindowOpacity(0.0)
    w.move(40, 40)
    w.show()
w.video_widget.mpv["mute"] = True
# Proof the run stayed invisible: any window of ours gaining focus is recorded.
FOCUSED: list[str] = []
app.focusWindowChanged.connect(
    lambda win: FOCUSED.append(win.objectName() or type(win).__name__) if win is not None else None
)
SWAP_T: list[float] = []


def _on_swap():
    SWAPS[0] += 1
    SWAP_T.append(time.perf_counter())


w.video_widget.frameSwapped.connect(_on_swap)
if REPORT_SWAP:
    def _rs():
        c = w.video_widget._render_ctx
        if c is not None:
            c.report_swap()
    w.video_widget.frameSwapped.connect(_rs)
if VSYNC:
    w.video_widget.mpv["video-sync"] = VSYNC
R_EXTRA = {"noblock": NOBLOCK, "report_swap": REPORT_SWAP, "video_sync_req": VSYNC}

R: dict[str, object] = {"hwdec_requested": HWDEC, **R_EXTRA}


def pump(ms: float) -> None:
    end = time.perf_counter() + ms / 1000
    while time.perf_counter() < end:
        app.processEvents()
        time.sleep(0.001)


def wait(pred, ms: float) -> bool:
    end = time.perf_counter() + ms / 1000
    while time.perf_counter() < end:
        app.processEvents()
        if pred():
            return True
        time.sleep(0.0005)
    return False


pump(800)
w._home._go_live()
pump(300)

# GUI event-loop lag probe: a 4 ms timer; lateness = gap - 4 ms.
LAG: list[float] = []
_et = QElapsedTimer()
_et.start()
_last = [_et.nsecsElapsed()]
probe = QTimer()
probe.setTimerType(Qt.TimerType.PreciseTimer)
probe.setInterval(4)


def _tick():
    now = _et.nsecsElapsed()
    LAG.append(max(0.0, (now - _last[0]) / 1e6 - 4.0))
    _last[0] = now


probe.timeout.connect(_tick)

started = [False]
w.controller.playback_started.connect(lambda: started.__setitem__(0, True))


def m(name, default=None):
    try:
        v = getattr(w.video_widget.mpv, name.replace("-", "_"))
        return default if v is None else v
    except Exception:  # noqa: BLE001
        return default


def zap_to(stream) -> float | None:
    started[0] = False
    t = time.perf_counter()
    w._play_stream(stream)
    ok = wait(lambda: started[0], 15000)
    return round((time.perf_counter() - t) * 1000, 1) if ok else None


# first tune (cold) + 4 zaps
lat = [zap_to(LIVE[0])]
pump(1500)
for s in LIVE[1:5]:
    lat.append(zap_to(s))
    pump(1200)
R["first_frame_cold_ms"] = lat[0]
R["zap_first_frame_ms"] = lat[1:]
R["zap_first_frame_median_ms"] = statistics.median([x for x in lat[1:] if x]) if any(lat[1:]) else None
R["hwdec_current"] = m("hwdec-current")
R["video_codec"] = m("video-codec")

# steady-state window (idle UI)
pump(2500)
d0, v0, mt0 = m("frame-drop-count", 0), m("vo-delayed-frame-count", 0), m("mistimed-frame-count", 0)
dd0 = m("decoder-frame-drop-count", 0)
PAINT.clear()
LAG.clear()
s0 = SWAPS[0]
_last[0] = _et.nsecsElapsed()
probe.start()
t0 = time.perf_counter()
pump(SECS * 1000 / 2)
el = time.perf_counter() - t0
probe.stop()


def lagstats(prefix):
    if not LAG:
        return
    q = sorted(LAG)
    R[f"{prefix}_gui_lag_p50_ms"] = round(q[len(q) // 2], 2)
    R[f"{prefix}_gui_lag_p99_ms"] = round(q[int(len(q) * 0.99)], 2)
    R[f"{prefix}_gui_lag_max_ms"] = round(q[-1], 2)
    R[f"{prefix}_ticks_per_s"] = round(len(q) / el, 1)


def _swapstats(prefix, ts):
    iv = [(b - a) * 1000 for a, b in zip(ts, ts[1:])]
    if len(iv) > 10:
        R[f"{prefix}_swap_iv_mean_ms"] = round(statistics.mean(iv), 2)
        R[f"{prefix}_swap_iv_stdev_ms"] = round(statistics.pstdev(iv), 2)
        R[f"{prefix}_swap_iv_off4ms_pct"] = round(100 * sum(abs(x - 20) > 4 for x in iv) / len(iv), 1)
        R[f"{prefix}_swap_iv_max_ms"] = round(max(iv), 1)


_swapstats("idle", [t for t in SWAP_T if t >= t0])
R["idle_swaps_per_s"] = round((SWAPS[0] - s0) / el, 1)
R["idle_paintgl_ms_per_s"] = round(sum(PAINT) / el, 1)
R["idle_paintgl_median_ms"] = round(statistics.median(PAINT), 2) if PAINT else None
R["idle_paintgl_max_ms"] = round(max(PAINT), 2) if PAINT else None
lagstats("idle")

# busy window: scroll the channel list continuously while the video plays
PAINT.clear()
LAG.clear()
s0 = SWAPS[0]
lst = w.list_chan
sb = lst.verticalScrollBar()
scroller = QTimer()
scroller.setInterval(16)
dirn = [1]


def _scroll():
    v = sb.value() + dirn[0] * 37
    if v >= sb.maximum() or v <= 0:
        dirn[0] *= -1
    sb.setValue(max(0, min(sb.maximum(), v)))


scroller.timeout.connect(_scroll)
scroller.start()
_last[0] = _et.nsecsElapsed()
probe.start()
t0 = time.perf_counter()
pump(SECS * 1000 / 2)
el = time.perf_counter() - t0
probe.stop()
scroller.stop()
_swapstats("busy", [t for t in SWAP_T if t >= t0])
R["busy_swaps_per_s"] = round((SWAPS[0] - s0) / el, 1)
R["busy_paintgl_ms_per_s"] = round(sum(PAINT) / el, 1)
lagstats("busy")

from collections import Counter  # noqa: E402
from PySide6.QtCore import QEvent, QObject  # noqa: E402

PAINTS = Counter()


FULL_AREA = [0]  # window repaints covering (nearly) the whole video area
from PySide6.QtCore import QPoint, QRect  # noqa: E402
from PySide6.QtGui import QRegion  # noqa: E402


def _uncovered_px(region: QRegion) -> int:
    return sum(r.width() * r.height() for r in region)


class _PaintCounter(QObject):
    def eventFilter(self, obj, ev):  # noqa: N802
        if ev.type() == QEvent.Type.Paint:
            PAINTS[f"{type(obj).__name__}#{obj.objectName()}"] += 1
            if obj is w:
                # A raster update landing inside a video frame's repaint makes
                # Qt repaint every overlay on the video: should stay at 0.
                # Coverage, not the bounding box: two small far-apart dirty
                # rects in one repaint are not a full-area repaint.
                vid = w.video_widget
                vrect = QRect(vid.mapTo(w, QPoint(0, 0)), vid.size())
                left = _uncovered_px(QRegion(vrect).subtracted(ev.region()))
                if left < 0.1 * vrect.width() * vrect.height():
                    FULL_AREA[0] += 1
        return False


_pc = _PaintCounter()
# OSD window: keep the OSD + now-playing card up over the playing video
PAINT.clear()
LAG.clear()
s0 = SWAPS[0]
vc = w.video_container
keep = QTimer()
keep.setInterval(250)
keep.timeout.connect(vc._show_osd)
vc._show_osd()
keep.start()
pump(600)
PAINTS.clear()
FULL_AREA[0] = 0
app.installEventFilter(_pc)
_last[0] = _et.nsecsElapsed()
probe.start()
t0 = time.perf_counter()
pump(SECS * 1000 / 2)
el = time.perf_counter() - t0
probe.stop()
keep.stop()
app.removeEventFilter(_pc)
R["osd_paint_events_per_s"] = {k: round(v / el, 1) for k, v in PAINTS.most_common(14)}
R["osd_full_area_repaints_per_s"] = round(FULL_AREA[0] / el, 1)
_swapstats("osd", [t for t in SWAP_T if t >= t0])
R["osd_swaps_per_s"] = round((SWAPS[0] - s0) / el, 1)
R["osd_paintgl_ms_per_s"] = round(sum(PAINT) / el, 1)
R["osd_visible"] = bool(getattr(vc, "osd", None) and vc.osd.isVisible())
lagstats("osd")
if SHOT:
    w.grab().save(SHOT.replace(".png", "_osd.png"))

# OSD up while the channel list scrolls. Reads ~14-17/s whatever the overlays
# do: list repaints coinciding with video frames make Qt repaint the video
# area by itself. A comparison number between runs, not a gate (unlike the
# OSD-only osd_full_area_repaints_per_s, which must be 0).
FULL_AREA[0] = 0
vc._show_osd()
keep.start()
scroller.start()
app.installEventFilter(_pc)
t0 = time.perf_counter()
pump(SECS * 1000 / 4)
el_b = time.perf_counter() - t0
app.removeEventFilter(_pc)
scroller.stop()
keep.stop()
R["osd_busy_full_area_repaints_per_s"] = round(FULL_AREA[0] / el_b, 1)

R["frame_drop_count"] = m("frame-drop-count", 0) - d0
R["decoder_frame_drop_count"] = m("decoder-frame-drop-count", 0) - dd0
R["vo_delayed_frame_count"] = m("vo-delayed-frame-count", 0) - v0
R["mistimed_frame_count"] = m("mistimed-frame-count", 0) - mt0
R["display_fps"] = m("display-fps")
R["estimated_display_fps"] = m("estimated-display-fps")
R["estimated_vf_fps"] = m("estimated-vf-fps")
R["video_sync"] = m("video-sync")
R["vsync_jitter"] = m("vsync-jitter")
R["container_fps"] = m("container-fps")
R["slot_exceptions"] = len(ERRORS)
_others = [t.objectName() or type(t).__name__ for t in app.topLevelWidgets()
           if t.isVisible() and t is not w]
_alpha = None
if sys.platform == "win32" and not VISIBLE:
    import ctypes
    from ctypes import wintypes
    _a, _f = ctypes.c_ubyte(), wintypes.DWORD()
    if ctypes.windll.user32.GetLayeredWindowAttributes(
        wintypes.HWND(int(w.winId())), None, ctypes.byref(_a), ctypes.byref(_f)
    ):
        _alpha = _a.value
R["window_focus_changes"] = FOCUSED
R["other_visible_windows"] = _others
R["native_alpha"] = _alpha
R["window_hidden"] = (not VISIBLE and not FOCUSED and not _others
                      and (_alpha in (0, None) if sys.platform != "win32" else _alpha == 0))
R["muted"] = bool(m("mute"))
if SHOT:
    w.grab().save(SHOT)
for e in ERRORS[:3]:
    print("EXCEPTION:", e, file=sys.stderr)
txt = json.dumps(R, indent=1, default=str)
print(txt)
if OUT:
    open(OUT, "w").write(txt)
w.close()
pump(300)
os._exit(0)
