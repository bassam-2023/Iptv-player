"""Time a packaged IPTVPlayer.exe from launch to the first video frame
(hidden + muted), per startup stage, against the local stand-in provider.

    python tools/exe_startup.py <path/to/IPTVPlayer.exe> out.json [--runs 10] [--gate]

The stand-in is tests/compat/local_provider.py: a panel with the real
provider's measured delays and a local 1080p test stream, and a muted "Local"
profile. No real account or DNS is involved: a hidden run refuses any other
host anyway. (--local, which used to choose the stand-in over the real
provider, is still accepted and does nothing.)

LOCALAPPDATA (image cache, logs) is a temp dir shared by all runs, after one
unmeasured warm-up run: this is a warm start, like the second launch of the
day. The app writes the stage marks of src/perf_trace.h; the launch time is
taken here, just before CreateProcess. Hidden mode itself costs one
native-window rebuild (~40 ms) inside "mw_built -> window_shown".

--gate: exit 1 unless every run reached the first frame and the medians meet
the plan's gates (docs/cpp-port/PLAN.md): the window in 750 ms or less, the
first frame in 1450 ms or less.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

STAGES = ["main_start", "qt_app", "mpv_loaded", "mw_imported", "mw_built", "signed_in",
          "window_shown", "categories", "channels_listed", "first_frame"]
GATE_WINDOW_MS = 750.0
GATE_FIRST_FRAME_MS = 1450.0
COMPAT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tests", "compat")


def _running() -> bool:
    out = subprocess.run(["tasklist"], capture_output=True, text=True).stdout.lower()
    return "iptvplayer.exe" in out


def run_once(exe: str, root: str, template: str, timeout: float) -> dict:
    trace = os.path.join(root, "trace.jsonl")
    if os.path.exists(trace):
        os.remove(trace)
    roaming = os.path.join(root, "roaming")
    shutil.rmtree(roaming, ignore_errors=True)
    shutil.copytree(template, os.path.join(roaming, "IPTVPlayer"))
    env = dict(os.environ, APPDATA=roaming, LOCALAPPDATA=os.path.join(root, "local"),
               IPTV_PERF_TRACE=trace, IPTV_PERF_HIDDEN="1")
    os.makedirs(env["LOCALAPPDATA"], exist_ok=True)
    t0 = time.time()
    proc = subprocess.Popen([exe], env=env, cwd=os.path.dirname(exe))
    marks: dict[str, float] = {}
    deadline = t0 + timeout
    while time.time() < deadline and "first_frame" not in marks and proc.poll() is None:
        time.sleep(0.02)
        if os.path.exists(trace):
            for line in open(trace, encoding="utf-8"):
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                marks.setdefault(rec["m"], rec["t"])
    subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
    proc.wait(10)
    return {k: round((v - t0) * 1000, 1) for k, v in marks.items()}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("exe")
    ap.add_argument("out")
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--timeout", type=float, default=60.0)
    ap.add_argument("--local", action="store_true", help="accepted for old command lines; the stand-in is always used")
    ap.add_argument("--gate", action="store_true", help="exit 1 unless the medians meet the plan's startup gates")
    a = ap.parse_args()
    if _running():
        print("IPTVPlayer.exe is running - close it first (a run shares its single-instance guard).")
        return 2
    exe = os.path.abspath(a.exe)
    root = tempfile.mkdtemp(prefix="iptv_exe_startup_")
    sys.path.insert(0, COMPAT)
    from local_provider import LocalProvider, make_profile_dir

    provider = LocalProvider().__enter__()
    try:
        template = make_profile_dir(os.path.join(root, "template"), provider)
        print("warm-up run…", flush=True)
        run_once(exe, root, template, a.timeout)
        runs = []
        for i in range(a.runs):
            time.sleep(1.0)
            r = run_once(exe, root, template, a.timeout)
            print(f"run {i + 1}: " + ", ".join(f"{k}={r[k]:.0f}" for k in STAGES if k in r), flush=True)
            runs.append(r)
    finally:
        provider.__exit__(None, None, None)
        shutil.rmtree(root, ignore_errors=True)
    median = {k: round(statistics.median(r[k] for r in runs), 1)
              for k in STAGES if all(k in r for r in runs)}
    result = {"exe": exe, "provider": "local", "runs": runs,
              "median_ms": dict(sorted(median.items(), key=lambda kv: kv[1])),
              "complete_runs": sum("first_frame" in r for r in runs)}
    json.dump(result, open(a.out, "w"), indent=2)
    print("median ms:", json.dumps(result["median_ms"]))
    if not a.gate:
        return 0
    window, first = median.get("window_shown"), median.get("first_frame")
    ok = (result["complete_runs"] == len(runs) and window is not None and first is not None
          and window <= GATE_WINDOW_MS and first <= GATE_FIRST_FRAME_MS)
    print(f"{'GATE MET' if ok else 'GATE MISSED'}: window {window} ms (gate {GATE_WINDOW_MS:.0f}), first frame {first} ms "
          f"(gate {GATE_FIRST_FRAME_MS:.0f}), {result['complete_runs']} of {len(runs)} runs complete")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
