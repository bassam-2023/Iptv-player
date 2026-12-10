"""The real window photographed in 44 states by iptv_bench shots --app and compared pixel by pixel with tests/reference/app_shots:
Home, the page fade, Favorites, Search, Settings, the Guide, Live TV, the player full screen and in Picture-in-Picture, and the video's
and the pages' loading, empty and error states. Hidden: the window is clipped to one pixel under every other window, and it sees only
the local stand-in.

    python tests/compat/app_shots.py [--report DIR]

The reference is this app's own photographs in the Ambient look (DESIGN.md), taken when the look was matched to the design's frames;
before it, the earlier Python app's (the git tag python-final). A change to the look means new photographs: check them against the
design, then replace the reference. Photographing the same code twice can give a few pixels at 1 or 2 levels out of 255 on scrolled
pages: favorites_scrolled, home_scrolled and rail_moved_then_page_scrolled. Those three may differ by that much; every other state
must be identical. --report keeps, for each failing state, the reference, the new picture and a map of the differing pixels.
"""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
CPP = os.path.dirname(os.path.dirname(HERE))
BENCH = os.environ.get("IPTV_BENCH_EXE") or os.path.join(CPP, "build", "iptv_bench.exe")
QT_BIN = os.path.join(CPP, "deps", "qt", "6.11.1", "msvc2022_64", "bin")
REFERENCE = os.path.join(CPP, "tests", "reference", "app_shots")
NOISE = 2
NOISY = ("favorites_scrolled", "home_scrolled", "rail_moved_then_page_scrolled")
# The sidebar shows the app's version. The reference was photographed showing 2.0.0, so the window is told to show that.
REFERENCE_VERSION = "2.0.0"


def main():
    report = sys.argv[sys.argv.index("--report") + 1] if "--report" in sys.argv else None
    work = tempfile.mkdtemp(prefix="iptv_port_app_shots_")
    try:
        shots = os.path.join(work, "cpp")
        home = os.path.join(work, "home")
        os.makedirs(home)
        provider = subprocess.Popen([sys.executable, os.path.join(HERE, "local_provider.py"), "--dataset", "shots"],
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        try:
            base = provider.stdout.readline().split()[3]
            env = dict(os.environ, APPDATA=home, LOCALAPPDATA=home, IPTV_PERF_HIDDEN="1", IPTV_ASSETS_DIR=os.path.join(CPP, "assets"),
                       PATH=QT_BIN + os.pathsep + os.environ["PATH"])
            r = subprocess.run([BENCH, "shots", shots, "--app", base, "--version", REFERENCE_VERSION], cwd=CPP, env=env, timeout=300,
                               capture_output=True, text=True, errors="replace")
            print("c++: exit", r.returncode, r.stderr[-400:].strip(), flush=True)
        finally:
            provider.terminate()
        args = [BENCH, "compare", REFERENCE, shots, "--noise", str(NOISE), "--noisy", ",".join(NOISY)] + (["--report", report] if report else [])
        return subprocess.run(args, cwd=CPP, env=dict(os.environ, PATH=QT_BIN + os.pathsep + os.environ["PATH"])).returncode
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
