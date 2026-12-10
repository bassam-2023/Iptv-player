"""The scrolling gate: a list with a 1080p50 test stream playing beside it. Hidden and muted, and the app sees only the local stand-in.

    python tests/compat/scroll_gate.py [rounds] [--app] [--pages]

Exits 1 unless the list meets the gate in every round: 355 FPS or better, cold and warm, with no mpv frames dropped. --app measures the
real window: its channel list and category grid, on local_provider.py's scroll data set (the rows the earlier Python app's bench
scrolled), and the category grid's gate is 345 FPS. Without it, the list is a stand-in of the same shape as a channel row.
--pages (with --app) also runs every other scene: Home, a rail, Favorites, Search and the Guide, and the sidebar's fold, the pill, the
brand fade, the page cross-fade and a nav click. Each was gated against the Python app in the same round: no more than 2% fewer
frames per second when scrolling, no more than 2 points less of the ideal frames in an animation (3% fewer frames for the nav click,
which has no ideal). With Python gone, the floor is the same margin below the lowest number Python reached in the rounds the port
was last compared in, tests/reference/scroll_python.json: Phase 7's three (docs/cpp-port/phase-7/scroll_rounds.json) and Phase 9's
three. That is weaker than a comparison in the same round, since it can't see the PC having a slow day, so read a missed floor
against the PC's state first.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CPP = os.path.dirname(os.path.dirname(HERE))
BENCH = os.environ.get("IPTV_BENCH_EXE") or os.path.join(CPP, "build", "iptv_bench.exe")
QT_BIN = os.path.join(CPP, "deps", "qt", "6.11.1", "msvc2022_64", "bin")
OUT = os.path.join(CPP, "build", "scroll_gate")
GATE_FPS = 355.0
GATE_GRID_FPS = 345.0
PAGE_SCROLLS = ("home", "rail", "favorites", "search", "guide_cold", "guide_warm")
PAGE_MOTIONS = ("fold_home", "fold_guide", "fold_settings", "fold_grid", "fold_live", "pill", "brand", "crossfade", "nav")
SCROLL_MARGIN = 0.98   # no more than 2% fewer frames per second than Python
MOTION_MARGIN = 2.0    # no more than 2 points less of the ideal frames
NAV_MARGIN = 0.97      # the nav click: no more than 3% fewer frames a run


def floors():
    """Each page scene's floor: the lowest Python number in the reference rounds, less the margin the same-round gate used."""
    with open(os.path.join(CPP, "tests", "reference", "scroll_python.json"), encoding="utf-8") as f:
        rounds = [r["python"] for r in json.load(f)["rounds"]]
    out = {}
    for key in PAGE_SCROLLS:
        out[key] = ("fps", min(r[key]["fps"] for r in rounds) * SCROLL_MARGIN)
    for key in PAGE_MOTIONS:
        if key == "nav":
            out[key] = ("frames_per_run", min(r[key]["frames_per_run"] for r in rounds) * NAV_MARGIN)
        else:
            out[key] = ("pct_of_ideal", min(r[key]["pct_of_ideal"] for r in rounds) - MOTION_MARGIN)
    return out


def leftovers():
    out = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True).stdout
    return sorted({line.split(",")[0].strip('"') for line in out.splitlines() if line.lower().startswith(('"iptv_bench', '"iptvplayer'))})


def show(name, side):
    row = side or {}
    print(f"  {name:18} {row.get('fps', 0):7} FPS   shown {row.get('shown_of_possible_pct', 0):5}%   frames {row.get('frames_moved', 0):5}   "
          f"frame p50 {row.get('frame_p50_ms', 0):5} p95 {row.get('frame_p95_ms', 0):5} max {row.get('frame_max_ms', 0):6} ms   "
          f"gap max {row.get('iv_max_ms', 0):6} ms   rows {row.get('rows', 0):4}   drops {row.get('mpv_drops')}", flush=True)


def show_motion(name, side):
    row = side or {}
    print(f"  {name:18} {row.get('frames_per_run', 0):6} of {row.get('ideal_frames_per_run', '-'):>5} frames a run = {row.get('pct_of_ideal', '-'):>5}%   "
          f"fps 1st half {row.get('fps_first_half', 0):6}   first {row.get('first_frame_ms', 0):5} ms   frame p95 {row.get('frame_p95_ms', 0):5}", flush=True)


def main():
    app = "--app" in sys.argv
    pages = app and "--pages" in sys.argv
    numbers = [a for a in sys.argv[1:] if a.isdigit()]
    rounds = int(numbers[0]) if numbers else 3
    busy = leftovers()
    if busy:
        print("stop these first, they would disturb the numbers:", busy)
        return 2
    floor = floors() if pages else {}
    os.makedirs(OUT, exist_ok=True)
    root = tempfile.mkdtemp(prefix="iptv_port_scroll_")
    env = dict(os.environ, APPDATA=root, LOCALAPPDATA=root, IPTV_PERF_HIDDEN="1", IPTV_ASSETS_DIR=os.path.join(CPP, "assets"), PATH=QT_BIN + os.pathsep + os.environ["PATH"])
    provider = subprocess.Popen([sys.executable, os.path.join(HERE, "local_provider.py"), *(["--dataset", "scroll"] if app else [])],
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    base = provider.stdout.readline().split()[3]
    failed = 0
    results = []
    try:
        for n in range(rounds):
            print(f"round {n + 1}", flush=True)
            cpp_path = os.path.join(OUT, f"cpp_{n}.json")
            if app:
                shutil.rmtree(os.path.join(root, "IPTVPlayer"), ignore_errors=True)
                subprocess.run([BENCH, "scrollapp", cpp_path, "--base", base, *([] if pages else ["--only", "channels,categories"])], env=env, cwd=CPP,
                               timeout=600 if pages else 180, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            else:
                subprocess.run([BENCH, "scroll", cpp_path, "--url", f"{base}/live/u/p/1.ts"], env=env, cwd=CPP, timeout=120, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            cpp = json.load(open(cpp_path)) if os.path.exists(cpp_path) else {}
            if not cpp.get("video_started"):
                print("  FAIL: the bench's video never started")
                failed += 1
            for key in ("channels_cold", "channels_warm") + (("categories",) if app else ()):
                show(key, cpp.get(key))
                row = cpp.get(key) or {}
                # The grid covers the video, which drops its frames meanwhile: the drop gate is the channel list's.
                if row.get("fps", 0) < (GATE_GRID_FPS if key == "categories" else GATE_FPS) or (key != "categories" and row.get("mpv_drops") not in (0,)):
                    print(f"  FAIL: {key} misses the gate")
                    failed += 1
            for key in PAGE_SCROLLS if pages else ():
                show(key, cpp.get(key))
                field, limit = floor[key]
                if (cpp.get(key) or {}).get(field, 0) < limit:
                    print(f"  FAIL: {key} scrolls slower than the floor, {limit:.1f} FPS")
                    failed += 1
            for key in PAGE_MOTIONS if pages else ():
                show_motion(key, cpp.get(key))
                field, limit = floor[key]
                if (cpp.get(key) or {}).get(field, 0) < limit:
                    print(f"  FAIL: {key} shows fewer frames than the floor, {field} {limit:.1f}")
                    failed += 1
            if app and cpp.get("checks_failed") != 0:
                print(f"  FAIL: {cpp.get('checks_failed')} pixel checks on the real window")
                failed += 1
            results.append({"cpp": cpp})
    finally:
        provider.terminate()
        json.dump({"floors": floor, "rounds": results}, open(os.path.join(OUT, "rounds.json"), "w"), indent=1)
    print("GATE MET" if not failed else f"GATE MISSED in {failed} runs")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
