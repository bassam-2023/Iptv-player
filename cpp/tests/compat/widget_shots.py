"""24 scenes drawn by iptv_bench shots (the title bar, empty states, the menus, the dialogs, the login, the update dialog, the splash, a
rail, a shadow, poster art, placeholders and every glyph) and compared pixel by pixel with tests/reference/widget_shots, text included.
Nothing is shown: every window is clipped to one pixel, and grab() renders it off screen.

    python tests/compat/widget_shots.py [--report DIR]

The reference is this app's own drawing of the scenes in the Ambient look (DESIGN.md), taken when the look was matched to the design's
frames; before it, the earlier Python app's (the git tag python-final). Exits 1 if a scene differs by more than 2 levels out of 255 in
any channel, alpha included: the noise floor of drawing the same code twice.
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
REFERENCE = os.path.join(CPP, "tests", "reference", "widget_shots")
NOISE = 2  # levels out of 255


def main():
    report = sys.argv[sys.argv.index("--report") + 1] if "--report" in sys.argv else None
    root = tempfile.mkdtemp(prefix="iptv_port_shots_")
    try:
        cpp_dir = os.path.join(root, "cpp")
        env = dict(os.environ, APPDATA=root, LOCALAPPDATA=root, IPTV_ASSETS_DIR=os.path.join(CPP, "assets"), PATH=QT_BIN + os.pathsep + os.environ["PATH"])
        subprocess.run([BENCH, "shots", cpp_dir], env=env, cwd=CPP, timeout=120, check=True)
        args = [BENCH, "compare", REFERENCE, cpp_dir, "--alpha", "--noise", str(NOISE)] + (["--report", report] if report else [])
        return subprocess.run(args, env=env, cwd=CPP, timeout=300).returncode
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
