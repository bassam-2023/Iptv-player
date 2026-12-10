"""Assemble cpp/dist/IPTVPlayer, the folder the installer ships, and report its size.

    python tools/package.py [--out DIR] [--stock-libmpv]

The package carries our own small libmpv (deps/libmpv). --stock-libmpv puts the stock LGPL build in its
place (deps/libmpv-stock): the fallback if a channel won't play with the small one.
"""
import argparse
import glob
import os
import shutil
import subprocess
import zlib

CPP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
QT = os.path.join(CPP, "deps", "qt", "6.11.1", "msvc2022_64")
LIBMPV = os.path.join(CPP, "deps", "libmpv", "libmpv-2.dll")
LIBMPV_STOCK = os.path.join(CPP, "deps", "libmpv-stock", "libmpv-2.dll")
VSWHERE = os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), "Microsoft Visual Studio", "Installer", "vswhere.exe")
QT_DLLS = ["Qt6Core", "Qt6Gui", "Qt6Widgets", "Qt6OpenGL", "Qt6OpenGLWidgets", "Qt6Svg"]
PLUGINS = {
    "platforms": ["qwindows"],
    "styles": ["qmodernwindowsstyle"],
    "imageformats": ["qjpeg", "qsvg", "qwebp", "qgif", "qico"],
    "iconengines": ["qsvgicon"],
}
CRT = ["MSVCP140.dll", "MSVCP140_1.dll", "MSVCP140_2.dll", "VCRUNTIME140.dll", "VCRUNTIME140_1.dll"]


def crt_dir() -> str:
    # Inside a Visual Studio prompt VCToolsRedistDir says where. Outside one, ask vswhere, as build.bat does: the edition differs
    # between a developer's PC (Community) and a CI runner (Enterprise).
    env = os.environ.get("VCToolsRedistDir")
    if env:
        pattern = os.path.join(env, "x64", "Microsoft.VC143.CRT")
    else:
        found = subprocess.run([VSWHERE, "-latest", "-products", "*", "-requires", "Microsoft.VisualStudio.Component.VC.Tools.x86.x64",
                                "-property", "installationPath"], capture_output=True, text=True, check=True).stdout.strip()
        pattern = os.path.join(found, "VC", "Redist", "MSVC", "14.*", "x64", "Microsoft.VC143.CRT")
    folders = sorted(glob.glob(pattern))
    if not folders:
        raise SystemExit(f"no Visual C++ runtime at {pattern}")
    return folders[-1]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(CPP, "dist", "IPTVPlayer"))
    ap.add_argument("--stock-libmpv", action="store_true", help="ship the stock LGPL libmpv instead of the small one")
    a = ap.parse_args()
    shutil.rmtree(a.out, ignore_errors=True)
    os.makedirs(a.out)
    shutil.copy(os.path.join(CPP, "build", "IPTVPlayer.exe"), a.out)
    shutil.copy(LIBMPV_STOCK if a.stock_libmpv else LIBMPV, os.path.join(a.out, "libmpv-2.dll"))
    for name in QT_DLLS:
        shutil.copy(os.path.join(QT, "bin", name + ".dll"), a.out)
    for folder, names in PLUGINS.items():
        os.makedirs(os.path.join(a.out, folder))
        for name in names:
            shutil.copy(os.path.join(QT, "plugins", folder, name + ".dll"), os.path.join(a.out, folder))
    crt = crt_dir()
    for name in CRT:
        shutil.copy(os.path.join(crt, name), a.out)
    shutil.copytree(os.path.join(CPP, "assets"), os.path.join(a.out, "assets"))
    shutil.copytree(os.path.join(CPP, "notices"), os.path.join(a.out, "licenses"))

    rows = []
    for base, _dirs, files in os.walk(a.out):
        for name in files:
            path = os.path.join(base, name)
            data = open(path, "rb").read()
            rows.append((len(data), len(zlib.compress(data, 6)), os.path.relpath(path, a.out)))
    total, zipped = sum(r[0] for r in rows), sum(r[1] for r in rows)
    print("libmpv:", "stock" if a.stock_libmpv else "small")
    print(f"TOTAL {total / 1e6:.1f} MB on disk, {zipped / 1e6:.1f} MB zipped, {len(rows)} files")
    for size, packed, rel in sorted(rows, reverse=True)[:10]:
        print(f"  {size / 1e6:7.2f} MB  (zipped {packed / 1e6:6.2f})  {rel}")


if __name__ == "__main__":
    main()
