"""In-app auto-update via GitHub Releases.

On launch (and from Help → Check for updates) the app asks the GitHub Releases
API whether a newer version than :data:`iptv_player.__version__` exists. If so,
the UI offers to download the release's installer ``.exe`` and run it; the
installer closes the running app, updates in place, and relaunches.

The repo is public, so the version check is unauthenticated (≈60 req/hr/IP —
ample). Credentials never touch GitHub; only the app code + installers do.
"""

from __future__ import annotations

import logging
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass

import requests

from . import __version__

log = logging.getLogger(__name__)

# Owner/repo for the update feed. Change here if the repo moves.
GITHUB_REPO = "bassam-2023/Iptv-player"

_API_LATEST = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
_RELEASES_PAGE = f"https://github.com/{GITHUB_REPO}/releases/latest"
_HEADERS = {
    "Accept": "application/vnd.github+json",
    "User-Agent": "IPTVPlayer-Updater",
}
# Inno Setup flags for a quiet in-place update (see build/installer.iss). The
# installer's own [Run] postinstall entry relaunches the app, so we don't ask
# the restart manager to do it (avoids a double launch).
_INSTALLER_ARGS = ["/SILENT", "/CLOSEAPPLICATIONS"]


@dataclass(frozen=True)
class UpdateInfo:
    version: str  # e.g. "1.1.0"
    notes: str  # release notes (markdown)
    download_url: str | None  # installer .exe asset, or None -> open page
    page_url: str  # the release web page


def current_version() -> str:
    return __version__


def _parse_version(text: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", text or "")
    return tuple(int(n) for n in nums[:4]) or (0,)


def is_newer(candidate: str, base: str) -> bool:
    """True if version string ``candidate`` is newer than ``base``."""
    a, b = _parse_version(candidate), _parse_version(base)
    n = max(len(a), len(b))
    a += (0,) * (n - len(a))
    b += (0,) * (n - len(b))
    return a > b


def check_for_update(timeout: float = 10.0) -> UpdateInfo | None:
    """Return :class:`UpdateInfo` if a newer release exists, else ``None``.

    Returns ``None`` for "no newer version" and for "no releases / repo not
    found yet" (HTTP 404). Raises :class:`requests.RequestException` on real
    network failures so the caller can decide whether to surface them.
    """
    resp = requests.get(_API_LATEST, headers=_HEADERS, timeout=timeout)
    if resp.status_code == 404:
        log.info("No published release found for %s (yet).", GITHUB_REPO)
        return None
    resp.raise_for_status()
    data = resp.json()

    tag = str(data.get("tag_name") or "")
    if not tag or not is_newer(tag, current_version()):
        return None

    download_url = None
    for asset in data.get("assets", []) or []:
        if str(asset.get("name") or "").lower().endswith(".exe"):
            download_url = asset.get("browser_download_url")
            break

    return UpdateInfo(
        version=tag.lstrip("vV"),
        notes=str(data.get("body") or "").strip(),
        download_url=download_url,
        page_url=str(data.get("html_url") or _RELEASES_PAGE),
    )


def download_installer(url: str, progress_cb=None, timeout: float = 30.0) -> str:
    """Stream the installer to %TEMP% and return its path.

    ``progress_cb(downloaded_bytes, total_bytes)`` is called as data arrives
    (total is 0 if the server doesn't send Content-Length). Call from a worker
    thread; if progress_cb touches the GUI it must marshal to the GUI thread.
    """
    dest = os.path.join(tempfile.gettempdir(), "IPTVPlayer-Setup-update.exe")
    with requests.get(url, stream=True, headers=_HEADERS, timeout=timeout) as resp:
        resp.raise_for_status()
        total = int(resp.headers.get("Content-Length") or 0)
        done = 0
        with open(dest, "wb") as fh:
            for chunk in resp.iter_content(64 * 1024):
                if not chunk:
                    continue
                fh.write(chunk)
                done += len(chunk)
                if progress_cb:
                    progress_cb(done, total)
    return dest


def launch_installer(path: str) -> None:
    """Launch the downloaded installer detached. The app should quit after this
    so the installer can replace files in place and relaunch."""
    subprocess.Popen([path, *_INSTALLER_ARGS], close_fds=True)


def releases_page() -> str:
    return _RELEASES_PAGE
