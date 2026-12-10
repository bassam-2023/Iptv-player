"""Fetch the custom libmpv's sources into cpp/deps/libmpv-src, one folder each, every one pinned.

    python tools/libmpv/fetch_sources.py

mpv and FFmpeg are the commits the stock DLL was built from (its version strings say so), and libplacebo
is the tag it reports. Archives are checked by SHA-256, the git checkout by its commit.
"""
import hashlib
import io
import os
import shutil
import subprocess
import sys
import tarfile
import urllib.request

CPP = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SRC = os.path.join(CPP, "deps", "libmpv-src")

ARCHIVES = {
    "ffmpeg": ("https://github.com/FFmpeg/FFmpeg/archive/5048d707a3d57aaf91579116dbe64585a9715cd8.tar.gz", "210c34043e783d77ad36638e419c4558b9527d6caadb0071cbacd88ef89f8d7f"),
    "mpv": ("https://github.com/mpv-player/mpv/archive/858e0e50872b163a6fdf7a5477cd6d282d4d5f6f.tar.gz", "1b83a899f3380bc06df7083357b005b6fdb7b5169f75e2d39244c87693469036"),
    "libass": ("https://github.com/libass/libass/releases/download/0.17.5/libass-0.17.5.tar.xz", "2dca25c0e0c837ddf00b52011b3f82cac1e4ddd3ad018227806b0c2288864acc"),
    "harfbuzz": ("https://github.com/harfbuzz/harfbuzz/releases/download/15.0.0/harfbuzz-15.0.0.tar.xz", "968536e9abd782f07f7954044c0c4020199fcdd39b41d221ec42d2a3be4a44df"),
    "fribidi": ("https://github.com/fribidi/fribidi/releases/download/v1.0.17/fribidi-1.0.17.tar.xz", "6949dcde27d41cebad1fd741fcafc36d55a1020d2d872d4a6eb3914caabbada2"),
    "freetype": ("https://download.savannah.gnu.org/releases/freetype/freetype-2.14.3.tar.xz", "36bc4f1cc413335368ee656c42afca65c5a3987e8768cc28cf11ba775e785a5f"),
    "nv-codec-headers": ("https://github.com/FFmpeg/nv-codec-headers/releases/download/n13.1.15.0/nv-codec-headers-13.1.15.0.tar.gz", "52532ceade3d5c1af62624986f13cf01b63c910576b08c0c278756c5e4b41ad0"),
}
LIBPLACEBO = ("https://code.videolan.org/videolan/libplacebo.git", "v7.387.0", "275f7dea27924cdd34ab2e6c20e448b6bc4fab65")


def fetch_archive(name: str, url: str, want: str | None) -> None:
    out = os.path.join(SRC, name)
    if os.path.exists(os.path.join(out, ".fetched")):
        return
    print("downloading", url.rsplit("/", 1)[-1], flush=True)
    request = urllib.request.Request(url, headers={"User-Agent": "iptv-port-build"})
    with urllib.request.urlopen(request, timeout=300) as response:
        data = response.read()
    got = hashlib.sha256(data).hexdigest()
    if want is None:
        print(f"  UNPINNED {name}: {got}")
    elif got != want:
        raise SystemExit(f"SHA-256 mismatch for {name}: got {got}, want {want}")
    shutil.rmtree(out, ignore_errors=True)
    staging = out + ".unpack"
    shutil.rmtree(staging, ignore_errors=True)
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        tar.extractall(staging, filter="data")
    (top,) = os.listdir(staging)  # every archive holds one top folder
    os.rename(os.path.join(staging, top), out)
    os.rmdir(staging)
    open(os.path.join(out, ".fetched"), "w").write(got + "\n")


def fetch_libplacebo() -> None:
    url, tag, want = LIBPLACEBO
    out = os.path.join(SRC, "libplacebo")
    if not os.path.exists(os.path.join(out, ".fetched")):
        shutil.rmtree(out, ignore_errors=True)
        subprocess.run(["git", "-c", "advice.detachedHead=false", "clone", "--quiet", "--depth", "1", "--branch", tag,
                        "--recurse-submodules", "--shallow-submodules", url, out], check=True)
    commit = subprocess.run(["git", "-C", out, "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    if want is None:
        print(f"  UNPINNED libplacebo: {commit}")
    elif commit != want:
        raise SystemExit(f"libplacebo is at {commit}, want {want}")
    open(os.path.join(out, ".fetched"), "w").write(commit + "\n")


def main() -> int:
    os.makedirs(SRC, exist_ok=True)
    for name, (url, want) in ARCHIVES.items():
        fetch_archive(name, url, want)
    fetch_libplacebo()
    print("sources ready in", SRC)
    return 0


if __name__ == "__main__":
    sys.exit(main())
