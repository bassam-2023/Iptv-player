"""Startup's resume of the last channel in the packaged app, hidden and muted, against tests/compat/local_provider.py only.

    python tests/compat/resume_checks.py

The last category opened needn't hold the last channel: browsing another category while a channel plays is the usual case. The
channel must then keep playing, and the window must land on Live TV. Refuses to run while IPTV Player is open, because a run shares
its single-instance guard.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CPP = os.path.dirname(os.path.dirname(HERE))
EXE = os.path.join(CPP, "dist", "IPTVPlayer", "IPTVPlayer.exe")
sys.path.insert(0, HERE)

failed = 0


def check(name, ok, detail=""):
    global failed
    print(f"{'ok  ' if ok else 'FAIL'}  {name}{'' if ok or not detail else f'  ({detail})'}", flush=True)
    failed += 0 if ok else 1


def running():
    out = subprocess.run(["tasklist", "/FO", "CSV", "/NH", "/FI", "IMAGENAME eq IPTVPlayer.exe"], capture_output=True, text=True).stdout
    return "IPTVPlayer.exe" in out


def marks(trace):
    """The trace's marks in order, as (name, seconds since the first)."""
    if not os.path.exists(trace):
        return []
    rows = []
    with open(trace, errors="replace") as f:
        for line in f:
            try:
                rows.append(json.loads(line))
            except ValueError:
                pass
    return [(r["m"], r["t"] - rows[0]["t"]) for r in rows]


def run(root, seconds=20):
    """Starts the app on root's profile, until it has been playing for 2 s or seconds run out. Returns its marks."""
    trace = os.path.join(root, "trace.txt")
    env = dict(os.environ, APPDATA=root, LOCALAPPDATA=root, IPTV_PERF_HIDDEN="1", IPTV_PERF_TRACE=trace)
    app = subprocess.Popen([EXE], env=env, cwd=os.path.dirname(EXE), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            names = [m for m, _ in marks(trace)]
            if "first_frame" in names and "channels_listed" in names:
                time.sleep(2)  # long enough for a stop to show in the trace's absence of anything after, and in the log
                break
            time.sleep(0.1)
    finally:
        subprocess.run(["taskkill", "/PID", str(app.pid), "/T", "/F"], capture_output=True)
        app.wait(10)
    time.sleep(0.5)  # the guard's shared memory goes with the process
    return marks(trace)


def set_last_category(root, category):
    path = os.path.join(root, "IPTVPlayer", "config.toml")
    with open(path, encoding="utf-8") as f:
        text = f.read()
    lines = [f'last_category_id = "{category}"' if line.startswith("last_category_id") else line for line in text.splitlines()]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def main():
    if running():
        print("IPTV Player is open: a run shares its single-instance guard. Close it first.")
        return 2
    from local_provider import LAST_CAT, LocalProvider, make_profile_dir

    work = tempfile.mkdtemp(prefix="iptv_port_resume_")
    try:
        with LocalProvider() as lp:
            for label, category in (("its own category last", LAST_CAT), ("another category last", "700")):
                root = os.path.join(work, category)
                os.makedirs(root)
                make_profile_dir(root, lp)
                set_last_category(root, category)
                got = run(root)
                names = [m for m, _ in got]
                at = dict(got)
                listed, frame = at.get("channels_listed"), at.get("first_frame")
                # A stop after the list arrives shows as no first frame only if the list came first, so the order is part of the check.
                check(f"{label}: the channel plays after the list arrives", listed is not None and frame is not None and listed < frame,
                      f"listed {listed}, first frame {frame}")
                pages = [m for m in names if m.startswith("page_")]
                check(f"{label}: the window lands on Live TV", pages[-1:] == ["page_live"], ",".join(pages))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print("ALL OK" if not failed else f"FAILED: {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
