"""In-app auto-update via GitHub Releases.

On launch (and from Help → Check for updates) the app asks the GitHub Releases
API whether a newer version than :data:`iptv_player.__version__` exists. If so,
the UI offers to download the release's installer ``.exe`` and run it; the
installer closes the running app, updates in place, and relaunches.

The repo is public, so the version check is unauthenticated (≈60 req/hr/IP —
ample). Credentials never touch GitHub; only the app code + installers do.

The installer is only ever launched after it has been fully downloaded into a
fresh private temp folder and verified: the byte count must match the release
asset, and its SHA-256 must match the digest GitHub publishes for the asset
(or a ``SHA256SUMS`` / ``<name>.sha256`` asset on the release) when one is
available. A partial or mismatched file is deleted, never run.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import shutil
import subprocess
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urlsplit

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

# Release assets are only downloaded from GitHub itself (release downloads
# redirect to *.githubusercontent.com, which requests follows).
_TRUSTED_HOSTS = ("github.com", "objects.githubusercontent.com")
# The installer build/installer.iss produces: IPTVPlayer-Setup-<version>.exe
_INSTALLER_RE = re.compile(r"^IPTVPlayer-Setup-.*\.exe$", re.IGNORECASE)
_SHA256_RE = re.compile(r"\b([0-9a-fA-F]{64})\b")
_TEMP_PREFIX = "IPTVPlayer-update-"
_CHUNK = 64 * 1024


class UpdateError(Exception):
    """A download/verification failure; ``str()`` is user-presentable."""


class UpdateCancelled(UpdateError):
    """The user cancelled the download."""


@dataclass(frozen=True)
class UpdateInfo:
    version: str  # e.g. "1.1.0"
    notes: str  # release notes (markdown)
    download_url: str | None  # installer .exe asset, or None -> open page
    page_url: str  # the release web page
    asset_name: str = ""  # installer file name, e.g. IPTVPlayer-Setup-1.1.0.exe
    size: int | None = None  # asset size in bytes, as published
    sha256: str | None = None  # lowercase hex digest, when the release has one
    checksum_url: str | None = None  # SHA256SUMS / .sha256 asset to fetch lazily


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


def _is_trusted_url(url: str | None) -> bool:
    if not url:
        return False
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    return parts.scheme == "https" and (
        host in _TRUSTED_HOSTS or host.endswith(".githubusercontent.com")
    )


def _pick_installer(assets: list[dict]) -> dict | None:
    """The release's installer asset: the IPTVPlayer-Setup-*.exe the build
    produces, else (older releases) the first .exe."""
    exes = [a for a in assets if str(a.get("name") or "").lower().endswith(".exe")]
    for asset in exes:
        if _INSTALLER_RE.match(str(asset.get("name") or "")):
            return asset
    return exes[0] if exes else None


def _digest_from_asset(asset: dict) -> str | None:
    """GitHub's own per-asset digest (``"sha256:<hex>"``), when present."""
    raw = str(asset.get("digest") or "")
    algo, _, value = raw.partition(":")
    if algo.lower() == "sha256" and re.fullmatch(r"[0-9a-fA-F]{64}", value):
        return value.lower()
    return None


def _digest_from_text(text: str, name: str) -> str | None:
    """Find ``name``'s SHA-256 in a sums file / release notes.

    Accepts ``<hex>  <name>`` lines (sha256sum format) or a lone hex digest in
    a single-file ``.sha256`` asset.
    """
    lines = (text or "").splitlines()
    for line in lines:
        m = _SHA256_RE.search(line)
        if m and name and name.lower() in line.lower():
            return m.group(1).lower()
    digests = {m.group(1).lower() for m in _SHA256_RE.finditer(text or "")}
    if len(digests) == 1 and len(lines) <= 2:
        return digests.pop()
    return None


def check_for_update(timeout: float = 10.0) -> UpdateInfo | None:
    """Return :class:`UpdateInfo` if a newer release exists, else ``None``.

    Returns ``None`` for "no newer version" and for "no releases / repo not
    found yet" (HTTP 404). Raises :class:`requests.RequestException` on real
    network failures so the caller can decide whether to surface them.
    """
    cleanup_old_downloads()
    resp = requests.get(_API_LATEST, headers=_HEADERS, timeout=timeout)
    if resp.status_code == 404:
        log.info("No published release found for %s (yet).", GITHUB_REPO)
        return None
    resp.raise_for_status()
    data = resp.json()

    tag = str(data.get("tag_name") or "")
    if not tag or not is_newer(tag, current_version()):
        return None

    assets = [a for a in (data.get("assets") or []) if isinstance(a, dict)]
    installer = _pick_installer(assets)
    download_url = name = sha256 = checksum_url = None
    size = None
    if installer is not None:
        url = installer.get("browser_download_url")
        if _is_trusted_url(url):
            download_url = url
        else:
            log.warning("Ignoring installer asset from an unexpected host: %s", url)
        name = str(installer.get("name") or "")
        try:
            size = int(installer.get("size")) or None
        except (TypeError, ValueError):
            size = None
        body = str(data.get("body") or "")
        sha256 = _digest_from_asset(installer) or _digest_from_text(body, name)
        if sha256 is None:
            for asset in assets:
                aname = str(asset.get("name") or "").lower()
                if aname in ("sha256sums", "sha256sums.txt", f"{name.lower()}.sha256"):
                    url = asset.get("browser_download_url")
                    if _is_trusted_url(url):
                        checksum_url = url
                        break

    return UpdateInfo(
        version=tag.lstrip("vV"),
        notes=str(data.get("body") or "").strip(),
        download_url=download_url,
        page_url=str(data.get("html_url") or _RELEASES_PAGE),
        asset_name=name or "",
        size=size,
        sha256=sha256,
        checksum_url=checksum_url,
    )


def _fetch_checksum(url: str, name: str, timeout: float) -> str | None:
    try:
        resp = requests.get(url, headers={"User-Agent": _HEADERS["User-Agent"]}, timeout=timeout)
        resp.raise_for_status()
    except requests.RequestException as exc:
        log.warning("Couldn't fetch the release checksum file: %s", exc)
        return None
    return _digest_from_text(resp.text[:65536], name)


def _safe_filename(name: str) -> str:
    base = os.path.basename(name or "")
    base = re.sub(r"[^A-Za-z0-9._-]+", "_", base)
    return base if base.lower().endswith(".exe") else "IPTVPlayer-Setup.exe"


def download_installer(
    url: str,
    progress_cb: Callable[[int, int], None] | None = None,
    timeout: float = 30.0,
    *,
    info: UpdateInfo | None = None,
    cancelled: Callable[[], bool] | None = None,
) -> str:
    """Download the installer into a fresh private temp folder, verify it, and
    return its path.

    ``progress_cb(downloaded_bytes, total_bytes)`` is called as data arrives
    (total is 0 if unknown). ``cancelled()`` is polled per chunk; returning
    True aborts with :class:`UpdateCancelled`. With ``info`` the byte count is
    checked against the published asset size and the SHA-256 against the
    release's digest when one is published. On any failure the partial file
    and its folder are removed and :class:`UpdateError` is raised — the caller
    never gets a path to an unverified file. Call from a worker thread.
    """
    if not _is_trusted_url(url):
        raise UpdateError("The update download link isn't from GitHub — not downloading it.")
    expected_size = info.size if info else None
    expected_sha = info.sha256 if info else None
    if info and not expected_sha and info.checksum_url:
        expected_sha = _fetch_checksum(info.checksum_url, info.asset_name, timeout)

    workdir = tempfile.mkdtemp(prefix=_TEMP_PREFIX)
    final = os.path.join(workdir, _safe_filename(info.asset_name if info else ""))
    part = final + ".part"
    try:
        digest = hashlib.sha256()
        done = 0
        try:
            with requests.get(url, stream=True, headers=_HEADERS, timeout=timeout) as resp:
                resp.raise_for_status()
                total = int(resp.headers.get("Content-Length") or 0) or (expected_size or 0)
                if not _is_trusted_url(resp.url):
                    raise UpdateError("The update download was redirected away from GitHub.")
                with open(part, "wb") as fh:
                    for chunk in resp.iter_content(_CHUNK):
                        if cancelled is not None and cancelled():
                            raise UpdateCancelled("Download cancelled.")
                        if not chunk:
                            continue
                        fh.write(chunk)
                        digest.update(chunk)
                        done += len(chunk)
                        if progress_cb:
                            progress_cb(done, total)
        except requests.Timeout as exc:
            raise UpdateError("The download timed out. Check your connection and try again.") from exc
        except requests.RequestException as exc:
            raise UpdateError(f"The download failed ({type(exc).__name__}).") from exc
        except OSError as exc:
            raise UpdateError(f"Couldn't save the installer: {exc.strerror or exc}") from exc

        want = expected_size or total
        if want and done != want:
            raise UpdateError(
                f"The download was incomplete ({done:,} of {want:,} bytes). Please try again."
            )
        actual_sha = digest.hexdigest()
        if expected_sha:
            if actual_sha != expected_sha.lower():
                raise UpdateError(
                    "The downloaded installer failed its integrity check "
                    "(SHA-256 mismatch), so it was deleted. Please try again later."
                )
            log.info("Installer verified (sha256 %s).", actual_sha)
        else:
            log.warning(
                "Release publishes no SHA-256 for %s; verified size only (sha256 %s).",
                info.asset_name if info else url,
                actual_sha,
            )
        os.replace(part, final)
        return final
    except BaseException:
        shutil.rmtree(workdir, ignore_errors=True)
        raise


def discard_download(path: str | None) -> None:
    """Delete a downloaded installer (and its private temp folder)."""
    if not path:
        return
    folder = os.path.dirname(path)
    if os.path.basename(folder).startswith(_TEMP_PREFIX):
        shutil.rmtree(folder, ignore_errors=True)
    else:
        try:
            os.remove(path)
        except OSError:
            pass


def cleanup_old_downloads(max_age_s: float = 24 * 3600) -> None:
    """Best-effort removal of installer folders left by earlier updates (the
    running installer keeps its own folder locked, so it's only cleaned up
    on a later launch)."""
    root = tempfile.gettempdir()
    now = time.time()
    try:
        names = os.listdir(root)
    except OSError:
        return
    for entry in names:
        if not entry.startswith(_TEMP_PREFIX):
            continue
        path = os.path.join(root, entry)
        try:
            if now - os.path.getmtime(path) > max_age_s:
                shutil.rmtree(path, ignore_errors=True)
        except OSError:
            continue


def launch_installer(path: str) -> None:
    """Launch the downloaded, verified installer detached. The app should quit
    after this so the installer can replace files in place and relaunch."""
    if not (path and os.path.isfile(path) and path.lower().endswith(".exe")):
        raise UpdateError("The downloaded installer is missing.")
    # cwd = the installer's own private folder, not wherever the app was
    # started from (DLL search-order hygiene).
    subprocess.Popen(
        [path, *_INSTALLER_ARGS], close_fds=True, cwd=os.path.dirname(path)
    )


def releases_page() -> str:
    return _RELEASES_PAGE
