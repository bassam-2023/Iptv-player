"""Install MSYS2's ffmpeg.exe into cpp/deps/msys-tools, apart from the build's own MSYS2, so none of its
libraries can reach the libmpv build. tests/compat/decode_checks.py uses it to make test streams in
every codec the custom libmpv keeps. A local developer tool: never shipped, never committed.

    python tools/libmpv/fetch_media_tool.py
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from fetch_toolchain import DEPS, msys  # noqa: E402

TOOLS = os.path.join(DEPS, "msys-tools")
BIN = os.path.join(TOOLS, "ucrt64", "bin")


def runs() -> bool:
    exe = os.path.join(BIN, "ffmpeg.exe")
    if not os.path.exists(exe):
        return False
    env = dict(os.environ, PATH=BIN + os.pathsep + os.environ["PATH"])
    return subprocess.run([exe, "-hide_banner", "-version"], env=env, capture_output=True).returncode == 0


def main() -> int:
    if not runs():
        os.makedirs(os.path.join(TOOLS, "var", "lib", "pacman"), exist_ok=True)
        root = "$(cygpath -u '" + TOOLS + "')"
        # -Syu, not -Sy: after an interrupted run, packages installed from an older database stay at their
        # old version (pacman doesn't upgrade an unversioned dependency), and ffmpeg.exe then can't find a
        # DLL a newer one provides (libz-1.dll once).
        msys(f"pacman -Syu --noconfirm --disable-download-timeout --root {root} --dbpath {root}/var/lib/pacman "
             "--noscriptlet mingw-w64-ucrt-x86_64-ffmpeg")
    if not runs():
        print("ffmpeg.exe doesn't run")
        return 1
    print("ffmpeg ready in", BIN)
    return 0


if __name__ == "__main__":
    sys.exit(main())
