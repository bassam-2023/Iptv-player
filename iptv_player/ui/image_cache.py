"""Best-effort on-disk cache of DOWNSCALED logos / posters.

Without it every launch re-downloaded and re-decoded every channel logo and
poster (a 512 px PNG logo costs ~1.7 ms of worker decode just to become a
76 px row tile). Now the image pool reads the small, already-downscaled copy
from disk instead.

- Location: ``%LOCALAPPDATA%\\IPTVPlayer\\cache\\img`` (machine-local, not
  roamed — same base as the logs), else the temp dir.
- Key: ``sha1(url + "@" + max_edge)`` — one URL at two sizes is two entries
  (row logos vs dashboard/poster art). Keyed by URL only, so a profile switch
  needs no clearing.
- Content: the image exactly as the app uses it. One that needed no
  downscale keeps the provider's original bytes; a downscaled one is
  re-encoded — PNG when it really has transparency, else JPEG q88. The
  format is sniffed on read, so one file name serves both.
- Freshness: entries older than ``_MAX_AGE_S`` are misses (refetched and
  rewritten), so a provider's changed logo shows up eventually.
- Size: bounded (``_MAX_BYTES``) by ONE delayed background trim per session
  (``schedule_trim``), oldest files first.
- Best-effort throughout: an I/O error is a miss / a skipped write; a file
  that doesn't decode is deleted (and refetched by the caller).

Threads: ``load`` / ``store`` / ``trim`` do blocking disk I/O — call them on
worker threads only (the GUI thread never touches the disk). QImage is safe
off the GUI thread. ``schedule_trim`` itself runs on the GUI thread.
"""

from __future__ import annotations

import hashlib
import logging
import os
import tempfile
import threading
import time

from PySide6.QtCore import QTimer
from PySide6.QtGui import QImage

from .workers import run_async

log = logging.getLogger(__name__)

_MAX_AGE_S = 14 * 86400          # older entries are refetched
_MAX_BYTES = 200 * 1024 * 1024   # trimmed back to _TRIM_TO of this
_TRIM_TO = 0.9                   # headroom so every session doesn't trim again
_TRIM_DELAY_MS = 45_000          # well after startup's own fetch burst
_TMP_STALE_S = 3600              # a .tmp this old is a crashed/killed write
_MAX_ORIGINAL = 2 * 1024 * 1024  # bigger originals are re-encoded instead
_JPEG_QUALITY = 88
_SUFFIX = ".img"

# Diagnostics only (read by the perf harness); updated without a lock.
stats = {"hits": 0, "misses": 0, "expired": 0, "writes": 0, "corrupt": 0, "trimmed": 0}

_dir: str | None = None
_dir_ready = False
_trim_scheduled = False


def cache_dir() -> str:
    """The cache directory (not created here)."""
    global _dir
    if _dir is None:
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or ""
        root = base if base else tempfile.gettempdir()
        _dir = os.path.join(root, "IPTVPlayer", "cache", "img")
    return _dir


def _path(url: str, max_edge: int) -> str:
    key = hashlib.sha1(f"{url}@{int(max_edge)}".encode("utf-8", "replace")).hexdigest()
    return os.path.join(cache_dir(), key + _SUFFIX)


def _remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:  # gone already, or open in another thread (Windows)
        pass


def load(url: str, max_edge: int) -> QImage | None:
    """The cached image for (url, max_edge), or None (miss / stale / bad)."""
    if not url:
        return None
    path = _path(url, max_edge)
    try:
        with open(path, "rb") as fh:
            age = time.time() - os.fstat(fh.fileno()).st_mtime
            if age > _MAX_AGE_S or age < -86400:  # stale (or a clock jump)
                stats["expired"] += 1
                return None
            data = fh.read()
    except OSError:  # mostly FileNotFoundError
        stats["misses"] += 1
        return None
    img = QImage()
    if not data or not img.loadFromData(data) or img.isNull():
        stats["corrupt"] += 1
        _remove(path)
        return None
    stats["hits"] += 1
    return img


def _has_alpha(img: QImage) -> bool:
    """True when the image really uses transparency — opaque PNGs decode to
    an alpha format too, and those are far smaller (and faster) as JPEG."""
    if not img.hasAlphaChannel():
        return False
    alpha = img.convertToFormat(QImage.Format.Format_Alpha8)
    w, h, bpl = alpha.width(), alpha.height(), alpha.bytesPerLine()
    raw = bytes(alpha.constBits())
    if bpl == w:
        return bool(raw.translate(None, b"\xff"))
    # rows are padded to 4 bytes; the padding isn't alpha
    return any(raw[r * bpl : r * bpl + w].translate(None, b"\xff") for r in range(h))


def store(url: str, max_edge: int, img: QImage, original: bytes | None = None) -> None:
    """Cache ``img`` for (url, max_edge). ``original``: the downloaded bytes
    when ``img`` IS that file undownscaled (written as-is, no re-encode)."""
    global _dir_ready
    if not url or img is None or img.isNull():
        return
    path = _path(url, max_edge)
    tmp = f"{path}.{os.getpid()}-{threading.get_ident()}.tmp"
    try:
        if not _dir_ready:
            os.makedirs(cache_dir(), exist_ok=True)
            _dir_ready = True
        if original is not None and len(original) <= _MAX_ORIGINAL:
            with open(tmp, "wb") as fh:
                fh.write(original)
        else:
            fmt, quality = ("PNG", -1) if _has_alpha(img) else ("JPG", _JPEG_QUALITY)
            if not img.save(tmp, fmt, quality):
                raise OSError("encode failed")
        os.replace(tmp, path)  # readers never see a half-written file
        stats["writes"] += 1
    except Exception as exc:  # noqa: BLE001 - best-effort: never fail a fetch
        _dir_ready = False  # e.g. the folder was deleted: recreate next time
        log.debug("Image cache write skipped: %s", exc)
        _remove(tmp)


def trim(max_bytes: int = _MAX_BYTES) -> None:
    """Drop expired entries and leftover .tmp files, then the oldest
    entries until the cache is back under ``_TRIM_TO`` of ``max_bytes``."""
    try:
        entries = list(os.scandir(cache_dir()))
    except OSError:
        return
    now = time.time()
    files: list[tuple[float, int, str]] = []
    total = 0
    for entry in entries:
        try:
            if not entry.is_file(follow_symlinks=False):
                continue
            st = entry.stat(follow_symlinks=False)
        except OSError:
            continue
        age = now - st.st_mtime
        if entry.name.endswith(".tmp"):
            if age > _TMP_STALE_S:
                _remove(entry.path)
            continue
        if not entry.name.endswith(_SUFFIX):
            continue
        if age > _MAX_AGE_S:
            _remove(entry.path)  # a miss anyway: it'd be refetched + rewritten
            stats["trimmed"] += 1
            continue
        files.append((st.st_mtime, st.st_size, entry.path))
        total += st.st_size
    if total <= max_bytes:
        return
    files.sort()
    goal = int(max_bytes * _TRIM_TO)
    for _mtime, size, path in files:
        if total <= goal:
            break
        _remove(path)
        total -= size
        stats["trimmed"] += 1
    log.debug("Image cache trimmed to %.1f MB.", total / 1048576)


def schedule_trim(delay_ms: int = _TRIM_DELAY_MS) -> None:
    """Once per session (GUI thread): run ``trim`` on the default worker
    pool after ``delay_ms`` — late enough not to compete with startup."""
    global _trim_scheduled
    if _trim_scheduled:
        return
    _trim_scheduled = True
    QTimer.singleShot(int(delay_ms), lambda: run_async(trim, on_error=lambda _e: None))
