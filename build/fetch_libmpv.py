"""Download libmpv-2.dll to the project root (used by local + CI builds).

The 112 MB DLL is too big for git, so it's fetched at build time from the
shinchiro mpv-winbuild-cmake releases (the standard Windows libmpv source).
Uses the official standalone 7zr.exe to extract (shinchiro archives use the
BCJ2 filter, which pure-Python 7z libraries can't decode).

Run:  python build/fetch_libmpv.py   (no-op if libmpv-2.dll already exists)
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile

import requests

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(PROJECT_ROOT, "libmpv-2.dll")
RELEASES_API = "https://api.github.com/repos/shinchiro/mpv-winbuild-cmake/releases/latest"
SEVENZIP = "https://www.7-zip.org/a/7zr.exe"


def _latest_dev_asset() -> tuple[str, str]:
    resp = requests.get(RELEASES_API, timeout=60)
    resp.raise_for_status()
    rel = resp.json()
    for asset in rel["assets"]:
        name = asset["name"]
        if (
            name.startswith("mpv-dev-x86_64-")
            and "-v3-" not in name
            and "arm" not in name.lower()
        ):
            return name, asset["browser_download_url"]
    raise SystemExit("No mpv-dev-x86_64 asset found in the latest release.")


def main() -> int:
    if os.path.exists(OUT):
        print(f"libmpv-2.dll already present ({os.path.getsize(OUT) / 1e6:.0f} MB).")
        return 0

    name, url = _latest_dev_asset()
    print(f"Latest libmpv build: {name}")

    tmp = tempfile.gettempdir()
    zexe = os.path.join(tmp, "7zr.exe")
    if not os.path.exists(zexe):
        print("Fetching 7zr.exe…")
        data = requests.get(SEVENZIP, timeout=60)
        data.raise_for_status()
        with open(zexe, "wb") as fh:
            fh.write(data.content)

    archive = os.path.join(tmp, "mpv-dev.7z")
    print("Downloading libmpv archive…")
    with requests.get(url, stream=True, timeout=300) as resp:
        resp.raise_for_status()
        with open(archive, "wb") as fh:
            for chunk in resp.iter_content(1 << 16):
                fh.write(chunk)

    print("Extracting libmpv-2.dll…")
    subprocess.run(
        [zexe, "e", archive, "libmpv-2.dll", "-o" + PROJECT_ROOT, "-y"],
        check=True,
        stdout=subprocess.DEVNULL,
    )
    if not os.path.exists(OUT):
        raise SystemExit("Extraction did not produce libmpv-2.dll.")
    print(f"Done -> {OUT} ({os.path.getsize(OUT) / 1e6:.0f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
