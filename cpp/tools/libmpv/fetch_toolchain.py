"""Fetch a portable MSYS2 into cpp/deps/msys64 and install the compilers the custom libmpv needs.

    python tools/libmpv/fetch_toolchain.py

Nothing here is a system install: MSYS2 runs from its folder, and deleting cpp/deps/msys64 undoes it.
The base archive is pinned by SHA-256; pacman checks every package's signature itself.
"""
import hashlib
import os
import subprocess
import sys
import tarfile
import urllib.request

CPP = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DEPS = os.path.join(CPP, "deps")
ROOT = os.path.join(DEPS, "msys64")
BASE_URL = "https://github.com/msys2/msys2-installer/releases/download/2026-09-27/msys2-base-x86_64-20260927.tar.xz"
BASE_SHA256 = "ea2f31a0b6ade63914ce441ffb022f0f6aa96982bfefa2326460a26d5fb01322"
PACKAGES = [
    "make", "diffutils", "patch",
    "mingw-w64-ucrt-x86_64-gcc", "mingw-w64-ucrt-x86_64-nasm", "mingw-w64-ucrt-x86_64-meson",
    "mingw-w64-ucrt-x86_64-ninja", "mingw-w64-ucrt-x86_64-pkgconf", "mingw-w64-ucrt-x86_64-python",
    "mingw-w64-ucrt-x86_64-zlib",
]


def msys(command: str) -> None:
    """Runs a command in MSYS2's own login shell, with none of this machine's PATH."""
    env = {k: v for k, v in os.environ.items() if k.upper() in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP", "USERNAME", "USERPROFILE", "COMSPEC")}
    windows = os.environ.get("SYSTEMROOT", r"C:\Windows")
    env.update(MSYSTEM="UCRT64", CHERE_INVOKING="1", MSYS2_PATH_TYPE="minimal",
               PATH=os.pathsep.join([os.path.join(windows, "System32"), windows, os.path.join(windows, "System32", "Wbem")]))
    subprocess.run([os.path.join(ROOT, "usr", "bin", "bash.exe"), "-lc", command], env=env, cwd=CPP, check=True)


def main() -> int:
    if not os.path.exists(os.path.join(ROOT, "usr", "bin", "bash.exe")):
        print("downloading", BASE_URL.rsplit("/", 1)[-1], flush=True)
        with urllib.request.urlopen(BASE_URL, timeout=300) as response:
            data = response.read()
        if hashlib.sha256(data).hexdigest() != BASE_SHA256:
            raise SystemExit("MSYS2's base archive doesn't match its pinned SHA-256")
        archive = os.path.join(DEPS, "msys2-base.tar.xz")
        os.makedirs(DEPS, exist_ok=True)
        with open(archive, "wb") as out:
            out.write(data)
        with tarfile.open(archive) as tar:
            tar.extractall(DEPS, filter="tar")  # the archive's top folder is msys64
        os.remove(archive)
        msys("true")  # first start: copies the skeleton files
    if not os.path.exists(os.path.join(ROOT, "etc", "pacman.d", "gnupg", "pubring.gpg")):
        msys("pacman-key --init && pacman-key --populate msys2")
    msys("pacman -Syuu --noconfirm --disable-download-timeout")
    msys("pacman -Syuu --noconfirm --disable-download-timeout")  # the first pass may only update pacman and the runtime
    msys("pacman -S --needed --noconfirm --disable-download-timeout " + " ".join(PACKAGES))
    print("toolchain ready in", ROOT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
