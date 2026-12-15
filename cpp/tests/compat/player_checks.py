"""The player on real streams, hidden and muted, against tests/compat/local_provider.py and a local
4K file. Nothing here touches a real provider.

    python tests/compat/player_checks.py watchdog [http]   the reference's signals in each failure mode
    python tests/compat/player_checks.py gpu        4K HEVC: 0 dropped, delayed or mistimed
    python tests/compat/player_checks.py soak MIN   memory stays flat while switching channels
    python tests/compat/player_checks.py soakapp MIN  the real window for a long time: memory, GDI and USER objects stay flat
    python tests/compat/player_checks.py survives   rapid switches, window rebuild, minimized, pause, stop
    python tests/compat/player_checks.py osd        no full-area repaints under the OSD over playing 4K video
    python tests/compat/player_checks.py multi      multi-screen: two live streams side by side in the real window
    python tests/compat/player_checks.py handles MIN  handles over time, with the small and the stock libmpv
    python tests/compat/player_checks.py zap        channel switching on the stand-in, against fixed limits

The watchdog's reference (tests/reference/watchdog.json) is the earlier Python player's signals and messages in the same failure
modes, which the port matched (its last state is the git tag python-final). Media: see local_provider.media_path. Exits 1 on a
failed check.
"""
import ctypes
import http.server
import json
import os
import shutil
import socketserver
import statistics
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CPP = os.path.dirname(os.path.dirname(HERE))
# IPTV_BENCH_EXE: another build of it, such as AddressSanitizer's.
BENCH = os.environ.get("IPTV_BENCH_EXE") or os.path.join(CPP, "build", "iptv_bench.exe")
QT_BIN = os.path.join(CPP, "deps", "qt", "6.11.1", "msvc2022_64", "bin")
OUT = os.path.join(CPP, "build", "player_checks")
REFERENCE = os.path.join(CPP, "tests", "reference")
sys.path.insert(0, HERE)
ctypes.windll.kernel32.SetErrorMode(3)
FAILED = []


def check(name, ok, detail=""):
    print(("ok    " if ok else "FAIL  ") + name + (f"  ({detail})" if detail else ""), flush=True)
    if not ok:
        FAILED.append(name)


ROOTS = []


def temp_root():
    root = tempfile.mkdtemp(prefix="iptv_port_player_")
    ROOTS.append(root)
    return root


def bench_env(root):
    return dict(os.environ, APPDATA=root, LOCALAPPDATA=root, IPTV_PERF_HIDDEN="1", PATH=QT_BIN + os.pathsep + os.environ["PATH"])


def media(name):
    from local_provider import media_dirs, media_path

    path = media_path(name)
    if path is None:
        raise SystemExit(f"no {name} in any of {media_dirs()}")
    return path


# ----------------------------------------------------------------------- the checks --- #
def run_watchdog():
    from local_provider import LocalProvider, _Handler

    with open(os.path.join(REFERENCE, "watchdog.json"), encoding="utf-8") as f:
        scenarios = json.load(f)
    if "http" in sys.argv:
        scenarios = [s for s in scenarios if s["scenario"].startswith("HTTP")]
    os.makedirs(OUT, exist_ok=True)
    root = temp_root()
    env = bench_env(root)
    with LocalProvider() as lp:
        for ref in scenarios:
            name, sid, secs, attempts = ref["scenario"], ref["stream_id"], ref["seconds"], ref["attempts"]
            url = f"{lp.base}/live/u/p/{sid}.ts"
            _Handler.requests.clear()
            path = os.path.join(OUT, f"watchdog_{sid}_cpp.json")
            if os.path.exists(path):
                os.remove(path)
            subprocess.run([BENCH, "watchdog", url, str(secs), str(attempts), path], env=env, cwd=CPP, timeout=secs + 60,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            cpp = json.load(open(path, encoding="utf-8")) if os.path.exists(path) else {"events": []}
            got = [e["event"] for e in cpp["events"]]
            check(f"{name}: the reference's signals", got == ref["events"] and bool(got), f"reference {ref['events']}, c++ {got}")
            check(f"{name}: the reference's reason shown", cpp.get("last_error", "") == ref["last_error"],
                  f"reference '{ref['last_error']}', c++ '{cpp.get('last_error')}'")
            print("      times  reference", [round(t, 1) for t in ref["times_s"]], " c++", [round(e["t"], 1) for e in cpp["events"]], flush=True)


class _Media(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"
    data = b""
    rate = 26_000_000 / 8 * 1.15  # real time for the 25 Mb/s encode, with 15% to spare, as a live endpoint sends it

    def do_GET(self):  # noqa: N802
        self.send_response(200)
        self.send_header("Content-Type", "video/mp2t")
        self.end_headers()
        t0 = time.perf_counter()
        sent, chunk = 0, 188 * 700
        burst = int(self.rate * 2)
        try:
            while sent < len(self.data):
                self.wfile.write(self.data[sent:sent + chunk])
                sent += chunk
                if sent > burst:
                    ahead = (sent - burst) / self.rate - (time.perf_counter() - t0)
                    if ahead > 0:
                        time.sleep(ahead)
        except (ConnectionError, OSError):
            pass

    def log_message(self, *_a):
        pass


class _Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True


def run_gpu():
    _Media.data = open(media("test4k_pq.ts"), "rb").read()
    srv = _Server(("127.0.0.1", 0), _Media)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    os.makedirs(OUT, exist_ok=True)
    path = os.path.join(OUT, "gpu.json")
    root = temp_root()
    try:
        subprocess.run([BENCH, "gpu", f"http://127.0.0.1:{srv.server_address[1]}/4k.ts", "12", path], env=bench_env(root), cwd=CPP, timeout=90,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    finally:
        srv.shutdown()
    r = json.load(open(path))
    print(json.dumps(r, indent=1))
    check("really played 4K on the GPU", r["played"] and r["hwdec_current"] == "nvdec" and r["width"] == 3840)
    check("0 dropped", r["frame_drop_count"] == 0 and r["decoder_frame_drop_count"] == 0)
    check("0 delayed", r["vo_delayed_frame_count"] == 0)
    check("0 mistimed", r["mistimed_frame_count"] == 0)
    check("muted", r["muted"])


def run_soak(minutes):
    from local_provider import LocalProvider

    os.makedirs(OUT, exist_ok=True)
    path = os.path.join(OUT, f"soak_{minutes}min.json")
    root = temp_root()
    with LocalProvider() as lp:
        subprocess.run([BENCH, "soak", lp.base, str(minutes), path], env=bench_env(root), cwd=CPP, timeout=minutes * 60 + 120,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    r = json.load(open(path))
    samples = r["samples"]
    mb = [s["private_mb"] for s in samples]
    handles = [s["handles"] for s in samples]
    third = max(1, len(mb) // 3)
    early, late = statistics.mean(mb[third:2 * third]), statistics.mean(mb[-third:])
    print(f"{r['switches']} switches, {r['started']} started, private bytes {mb[0]:.0f} -> {early:.0f} -> {late:.0f} MB, "
          f"handles {handles[0]} -> {handles[-1]}", flush=True)
    check("every channel switch started", r["started"] >= r["switches"] - 1, f"{r['started']} of {r['switches']}")
    check("memory stays flat", late <= early * 1.03, f"{early:.1f} -> {late:.1f} MB")
    # Not flat in the earlier Python player either: about 1.7 handles per load there and here, with both libmpv builds, so it's
    # outside the app's code ("handles" below measures both libmpv builds). This holds it to that.
    per_load = (handles[-1] - handles[0]) / max(1, r["started"] - 1)
    check("handles grow no faster than the Python player's did", per_load <= 2.5, f"{per_load:.2f} per load")


def run_soak_app(minutes):
    """The real window for a long time: zaps, scrolls and category switches, hidden and muted."""
    from local_provider import LocalProvider

    os.makedirs(OUT, exist_ok=True)
    path = os.path.join(OUT, f"soakapp_{minutes}min.json")
    root = temp_root()
    env = dict(bench_env(root), IPTV_ASSETS_DIR=os.path.join(CPP, "assets"))
    with LocalProvider() as lp:
        r = subprocess.run([BENCH, "soakapp", path, "--base", lp.base, "--minutes", str(minutes)], env=env, cwd=CPP, timeout=minutes * 60 + 300,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    check("the window ran to the end", r.returncode == 0 and os.path.exists(path), f"exit {r.returncode}")
    if not os.path.exists(path):
        return
    r = json.load(open(path))
    samples = r["samples"]
    third = max(1, len(samples) // 3)
    for key, unit, slack in (("private_mb", "MB", 1.05), ("gdi", "GDI objects", 1.05), ("user", "USER objects", 1.05)):
        values = [s[key] for s in samples]
        early, late = statistics.mean(values[third:2 * third]), statistics.mean(values[-third:])
        print(f"{key}: {values[0]:.0f} -> {early:.0f} -> {late:.0f} {unit}", flush=True)
        check(f"{unit} stay flat", late <= early * slack + 2, f"{early:.1f} -> {late:.1f}")
    handles = [s["handles"] for s in samples]
    per_load = (handles[-1] - handles[0]) / max(1, r["started"] - 1)
    print(f"{r['switches']} switches, {r['started']} started, handles {handles[0]} -> {handles[-1]}", flush=True)
    check("every channel switch started", r["started"] >= r["switches"] - 1, f"{r['started']} of {r['switches']}")
    check("handles grow no faster than the Python player's did", per_load <= 2.5, f"{per_load:.2f} per load")


def run_osd():
    """The OSD measurement on the real window, the 4K test file playing under the OSD. The full-area count must be 0; the earlier
    Python app's was 0 too."""
    from local_provider import LocalProvider

    os.makedirs(OUT, exist_ok=True)
    cpp_path = os.path.join(OUT, "osd_cpp.json")
    root = temp_root()
    env = dict(bench_env(root), IPTV_ASSETS_DIR=os.path.join(CPP, "assets"))
    with LocalProvider() as lp:
        subprocess.run([BENCH, "osdapp", cpp_path, "--base", lp.base, "--media", media("test4k_pq.ts")], env=env, cwd=CPP, timeout=300,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    cpp = json.load(open(cpp_path))
    for key in ("osd_full_area_repaints_per_s", "osd_busy_full_area_repaints_per_s"):
        print(f"{key}: {cpp.get(key)}", flush=True)
    check("the video played", cpp.get("video_started") is True)
    check("the OSD was up", cpp.get("osd_visible") is True)
    check("no full-area repaints under the OSD", cpp.get("osd_full_area_repaints_per_s") == 0, str(cpp.get("osd_full_area_repaints_per_s")))


def run_multi():
    """Multi-screen on the real window: both screens play, the keys, clicks and drops reach the right one, and a refusal is explained.
    Its photographs stay in OUT/multi."""
    from local_provider import MODE_HTTP, LocalProvider

    shots = os.path.join(OUT, "multi")
    os.makedirs(shots, exist_ok=True)
    env = dict(bench_env(temp_root()), IPTV_ASSETS_DIR=os.path.join(CPP, "assets"))
    refused = next(sid for sid, status in MODE_HTTP.items() if status == 403)
    with LocalProvider() as lp:
        r = subprocess.run([BENCH, "multiapp", shots, "--base", lp.base, "--refused", str(refused)], env=env, cwd=CPP, timeout=240,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
    print(r.stdout, flush=True)
    check("multi-screen", r.returncode == 0, f"exit {r.returncode}")


def run_handles(minutes):
    """Handles over time with each libmpv, side by side. The earlier Python player measured about 1.7 per start the same way."""
    from local_provider import LocalProvider

    os.makedirs(OUT, exist_ok=True)
    root = temp_root()
    # deps/libmpv is the small DLL the package ships; deps/libmpv-stock the stock LGPL fallback.
    stock = os.path.join(CPP, "deps", "libmpv-stock", "libmpv-2.dll")
    runs = {
        "with the small LGPL libmpv": ([BENCH, "soak"], {}),
        "with the stock LGPL libmpv": ([BENCH, "soak"], {"IPTV_LIBMPV": stock}),
    }
    with LocalProvider() as lp:
        children = {}
        for name, (args, extra) in runs.items():
            path = os.path.join(OUT, f"handles_{len(children)}.json")
            children[name] = (subprocess.Popen([*args, lp.base, str(minutes), path], env={**bench_env(root), **extra}, cwd=CPP,
                                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL), path)
        for name, (child, path) in children.items():
            child.wait(minutes * 60 + 120)
            r = json.load(open(path))
            h = [s["handles"] for s in r["samples"]]
            loads = r["started"]
            print(f"{name}: {r['switches']} switches, {loads} starts, handles {h[0]} -> {h[-1]}, "
                  f"{(h[-1] - h[0]) / max(1, loads - 1):.2f} per start", flush=True)


def zap_limits():
    """The switch's limits in ms: first frame, moving. They were the Python player's median in the same round plus 5% plus one step:
    a switch here lands at about 505 ms or about 567 ms, and anything else on the PC (Windows Update, another GPU decode) moves a whole
    round to the slower one; with 5% alone the check failed 4 of 10 rounds where nothing was wrong, with the step 0 of 25
    (docs/cpp-port/phase-8.md). With Python gone, the base is the lower of the Python medians in Phase 9's final round
    (tests/reference/zap_python_phase9.json; first frame 627.9 and 631.3 ms as docs/cpp-port/phase-9.md gives them, moving 705.7 and
    624.5 ms): 719 ms for the first frame and 716 ms for moving."""
    with open(os.path.join(REFERENCE, "zap_python_phase9.json"), encoding="utf-8") as f:
        rounds = json.load(f)["rounds"]
    step_ms = 60
    return (min(r["first_frame_median_ms"] for r in rounds) * 1.05 + step_ms,
            min(r["moving_median_ms"] for r in rounds) * 1.05 + step_ms)


def run_zap():
    import local_provider
    from local_provider import LocalProvider

    os.makedirs(OUT, exist_ok=True)
    root = temp_root()
    rows = []
    first_limit, moving_limit = zap_limits()
    for round_number in (1, 2):
        cpp_path = os.path.join(OUT, f"zap_cpp_{round_number}.json")
        # Kept for explaining a slow or failed switch afterwards: the bench's log (controller, watchdog, mpv at info, timestamped)
        # and the stand-in's view of every stream request, on the same wall clock.
        log_path = os.path.join(OUT, f"zap_cpp_{round_number}.log")
        standin_path = os.path.join(OUT, f"zap_standin_{round_number}.log")
        if os.path.exists(standin_path):
            os.remove(standin_path)
        local_provider._TRACE = standin_path
        env = dict(bench_env(root), QT_FORCE_STDERR_LOGGING="1", QT_MESSAGE_PATTERN="%{time hh:mm:ss.zzz} %{category} %{message}")
        try:
            with LocalProvider() as lp, open(log_path, "w", encoding="utf-8") as log:
                subprocess.run([BENCH, "zap", lp.base, "3", "5", cpp_path], env=env, cwd=CPP, timeout=300,
                               stdout=subprocess.DEVNULL, stderr=log)
        finally:
            local_provider._TRACE = ""
        cpp = json.load(open(cpp_path))
        slow = [(n, round(s["first_frame_ms"])) for n, s in enumerate(cpp.get("per_switch", [])) if not 0 < s["first_frame_ms"] <= 2000]
        if slow:
            print(f"round {round_number}: switches failed or over 2 s (switch, ms): {slow}; see {log_path} and {standin_path}", flush=True)
        print(f"round {round_number}: first frame {cpp['first_frame_median_ms']:.0f} ms (limit {first_limit:.0f}), "
              f"moving {cpp['moving_median_ms']:.0f} ms (limit {moving_limit:.0f}), failed {cpp['failed']}", flush=True)
        rows.append(cpp)
    check("no switch failed", all(c["failed"] == 0 for c in rows))
    # 0 < value: a failed run reports -1, which must not read as very fast.
    check("first frame within the limit", all(0 < c["first_frame_median_ms"] <= first_limit for c in rows))
    check("moving within the limit", all(0 < c["moving_median_ms"] <= moving_limit for c in rows))


def run_survives():
    from local_provider import LocalProvider

    os.makedirs(OUT, exist_ok=True)
    path = os.path.join(OUT, "survives.json")
    root = temp_root()
    with LocalProvider() as lp:
        subprocess.run([BENCH, "survives", lp.base, path], env=bench_env(root), cwd=CPP, timeout=120,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    r = json.load(open(path))
    for name, ok in r.items():
        if isinstance(ok, bool):
            check(name.replace("_", " "), ok)
    print("frames dropped in 3 s minimized:", r.get("minimized_drops"), flush=True)
    path = os.path.join(OUT, "glcontext.json")
    with LocalProvider() as lp:
        subprocess.run([BENCH, "glcontext", lp.base, path], env=bench_env(root), cwd=CPP, timeout=60,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    r = json.load(open(path)) if os.path.exists(path) else {"glcontext wrote nothing": False}
    for name, ok in r.items():
        check("lost GL context: " + name.replace("_", " "), ok)


def main():
    what = sys.argv[1] if len(sys.argv) > 1 else ""
    if what == "watchdog":
        run_watchdog()
    elif what == "gpu":
        run_gpu()
    elif what == "survives":
        run_survives()
    elif what == "zap":
        run_zap()
    elif what == "osd":
        run_osd()
    elif what == "multi":
        run_multi()
    elif what == "soakapp":
        run_soak_app(int(sys.argv[2]) if len(sys.argv) > 2 else 10)
    elif what == "handles":
        run_handles(int(sys.argv[2]) if len(sys.argv) > 2 else 6)
    elif what == "soak":
        run_soak(int(sys.argv[2]) if len(sys.argv) > 2 else 30)
    else:
        print(__doc__)
        return 64
    for root in ROOTS:
        shutil.rmtree(root, ignore_errors=True)
    print("ALL OK" if not FAILED else f"FAILED: {len(FAILED)}")
    return 1 if FAILED else 0


if __name__ == "__main__":
    sys.exit(main())
