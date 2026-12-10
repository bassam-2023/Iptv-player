"""Fetch the port's pinned build dependencies into cpp/deps. Every archive is checked by SHA-256.

    python tools/fetch_deps.py

Needs py7zr (pip install py7zr). Nothing here is a system install: delete cpp/deps to undo it.

Qt 6.11.1 is the version the reference pictures in tests/reference were drawn with, so they stay valid. aqtinstall 3.3.0 can't
read 6.11's repository, which has one folder per compiler, so the official archives are read
directly. libmpv comes from third_party/libmpv in two builds: our own small LGPL build (tools/libmpv),
which benches, tests and the package use, in deps/libmpv; and the stock zhongfly LGPL build it was
checked against, kept as the fallback (package.py --stock-libmpv), in deps/libmpv-stock.
"""
import hashlib
import io
import os
import shutil
import sys
import urllib.request
import zipfile

import py7zr

CPP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEPS = os.path.join(CPP, "deps")

QT_BASE = "https://download.qt.io/online/qtsdkrepository/windows_x86/desktop/qt6_6111/qt6_6111_msvc2022_64"
QT_BUILD = "6.11.1-0-202605090529"
QT_SUFFIX = "-Windows-Windows_11_24H2-MSVC2022-Windows-Windows_11_24H2-X86_64.7z"
QT_PACKAGES = {
    "qtbase": ("qt.qt6.6111.win64_msvc2022_64", "7f97edc3937fec7383eb865e010ed5128155bf9c80a563abca450860f3e9bef5"),
    "qtsvg": ("qt.qt6.6111.win64_msvc2022_64", "1d75ccf1f1a8fc78612c2c78bc2448f8f68949096d38ff9afe21980e0cb3d9b5"),
    "qtimageformats": ("qt.qt6.6111.addons.qtimageformats.win64_msvc2022_64",
                       "8ba70600a3343fa0f1101fd304be32a58c3fe85fc6c6b316115e9d03a1be560a"),
}

# folder in deps: (archive in third_party/libmpv, its SHA-256, libmpv-2.dll's SHA-256)
LIBMPV = {
    "libmpv": ("libmpv-2-small-858e0e5087-1.zip",
               "63cbaf4948c7739921355d52c598331669a6b9263a94fd6a9042f5fc41f8dddb",
               "a86be4e30ba5192107ca7342944dd2426eda53bb9ee03d8b92c1f659dc7def37"),
    "libmpv-stock": ("libmpv-2-lgpl-20261104-git-858e0e5087.zip",
                     "07753054cf0a8bf8ac77f99d3bd1cd12ed6d2398b2f69130661121fb0681e9a5",
                     "d1b28a7ee8080537bb95ccf9ff63594faa8960e29a178c0c8c11ace67d1b3d64"),
}

INNO_VERSION = "6.7.1"
INNO_URL = f"https://www.nuget.org/api/v2/package/Tools.InnoSetup/{INNO_VERSION}"
INNO_SHA256 = "00a5a07e8a4bd3a30364cb579d744677b37adfc22e365099cb01b8bd1e651828"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def download(url: str, want: str) -> bytes:
    print("downloading", url.rsplit("/", 1)[-1], flush=True)
    with urllib.request.urlopen(url, timeout=120) as response:
        data = response.read()
    got = sha256(data)
    if got != want:
        raise SystemExit(f"SHA-256 mismatch for {url}: got {got}, want {want}")
    return data


def fetch_qt() -> None:
    root = os.path.join(DEPS, "qt", "6.11.1", "msvc2022_64")
    if os.path.exists(os.path.join(root, "bin", "Qt6Core.dll")):
        return
    os.makedirs(root, exist_ok=True)
    for name, (folder, digest) in QT_PACKAGES.items():
        data = download(f"{QT_BASE}/{folder}/{QT_BUILD}{name}{QT_SUFFIX}", digest)
        with py7zr.SevenZipFile(io.BytesIO(data)) as archive:
            archive.extractall(root)


def fetch_libmpv() -> None:
    for folder, (archive_name, archive_sha, dll_sha) in LIBMPV.items():
        out = os.path.join(DEPS, folder)
        dll = os.path.join(out, "libmpv-2.dll")
        if os.path.exists(dll):
            got = sha256(open(dll, "rb").read())
            if got == dll_sha:
                continue
            # deps/libmpv held the stock DLL before the small one shipped.
            print(f"deps/{folder}/libmpv-2.dll is {got[:12]}..., not the pinned {dll_sha[:12]}...: replacing it", flush=True)
            os.remove(dll)
        data = open(os.path.join(CPP, "third_party", "libmpv", archive_name), "rb").read()
        if sha256(data) != archive_sha:
            raise SystemExit(f"third_party/libmpv/{archive_name} doesn't match its pinned SHA-256")
        os.makedirs(out, exist_ok=True)
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            archive.extractall(out)
        if sha256(open(dll, "rb").read()) != dll_sha:
            raise SystemExit(f"deps/{folder}/libmpv-2.dll doesn't match its pinned SHA-256")


def fetch_inno() -> None:
    out = os.path.join(DEPS, "innosetup")
    if os.path.exists(os.path.join(out, "tools", "ISCC.exe")):
        return
    data = download(INNO_URL, INNO_SHA256)
    shutil.rmtree(out, ignore_errors=True)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        archive.extractall(out)


def main() -> int:
    fetch_qt()
    fetch_libmpv()
    fetch_inno()
    print("deps ready in", DEPS)
    return 0


if __name__ == "__main__":
    sys.exit(main())
