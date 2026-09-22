"""Load/save ``config.toml`` (preferences + last-watched state) and the per-user
JSON stores (profiles, favorites, recently-watched, resume positions).

Reading uses stdlib :mod:`tomllib` (Python 3.11+). Writing is done with a tiny
hand-rolled serializer so we don't add a TOML-writer dependency.

Durability rules every writer here follows:

* Writes are atomic *and* durable: a unique temp file next to the target is
  flushed + fsync'd, then ``os.replace``'d over it (:func:`_atomic_write`).
* A file that exists but can't be parsed is never silently overwritten: it is
  first copied aside to ``<name>.corrupt-<timestamp>.bak`` and reported via
  :func:`take_corrupt_notices` so the UI can tell the user.
* Savers never raise into the UI; they log and return ``False`` on failure.

Profile passwords are encrypted at rest with Windows DPAPI (user scope, see
:func:`_protect`); legacy plaintext is read transparently and upgraded on the
next save. Credentials are never logged.
"""

from __future__ import annotations

import base64
import ctypes
import datetime as _dt
import json
import logging
import math
import os
import re
import shutil
import sys
import tempfile
import time
from dataclasses import dataclass, field

try:
    import tomllib
except ModuleNotFoundError as exc:  # pragma: no cover - we target 3.11+
    raise RuntimeError(
        "Python 3.11+ is required (stdlib 'tomllib' is missing)."
    ) from exc

log = logging.getLogger(__name__)

CONFIG_FILENAME = "config.toml"
FAVORITES_FILENAME = "favorites.json"
PROFILES_FILENAME = "profiles.json"
RECENT_FILENAME = "recent.json"
PROGRESS_FILENAME = "progress.json"
APP_DATA_DIRNAME = "IPTVPlayer"
RECENT_LIMIT = 12  # how many recently-watched channels to keep per profile
PROGRESS_LIMIT = 300  # how many movie/episode resume positions to keep per profile

# config.toml layout version. Bump when a key changes meaning, and branch on
# ``Config.schema`` in load_config. Unknown keys/tables are carried across a
# load/save cycle regardless, so a downgrade never wipes a newer build's data.
CONFIG_SCHEMA = 1


# --------------------------------------------------------------------------- #
# Dataclasses
# --------------------------------------------------------------------------- #
@dataclass
class XtreamConfig:
    host: str = ""
    username: str = ""
    password: str = ""


@dataclass
class PlayerPrefs:
    low_latency: bool = True  # default ON -> close to live (small cache)
    volume: int = 100
    mute: bool = False
    # "auto" picks the best HW decoder per GPU (nvdec on NVIDIA, d3d11va on
    # AMD/Intel) so the app is portable; never "auto-copy". NVIDIA users may
    # prefer "nvdec" explicitly.
    hwdec: str = "auto"
    stream_format: str = "ts"  # "ts" default, "m3u8" per-channel fallback


@dataclass
class UiPrefs:
    accent: str = "violet"  # key into theme.ACCENT_PRESETS


@dataclass
class Profile:
    """One saved IPTV account ("playlist") the user can switch between."""

    name: str
    host: str
    username: str
    password: str

    def is_complete(self) -> bool:
        return bool(self.host and self.username and self.password)


@dataclass
class AppState:
    last_category_id: str = ""
    last_stream_id: int = 0
    active_profile: str = ""  # name of the currently selected profile


@dataclass
class Config:
    # Legacy single-account block. profiles.json is the credential store; this
    # is only read to migrate a pre-profiles install and is written back to
    # config.toml only while that migration is still pending (legacy_pending).
    xtream: XtreamConfig = field(default_factory=XtreamConfig)
    player: PlayerPrefs = field(default_factory=PlayerPrefs)
    state: AppState = field(default_factory=AppState)
    ui: UiPrefs = field(default_factory=UiPrefs)
    path: str = ""
    schema: int = CONFIG_SCHEMA
    # Keys/tables this build doesn't know (hand edits, a newer build's
    # settings) — re-emitted verbatim by save_config instead of being dropped.
    extra: dict = field(default_factory=dict, repr=False)
    # True while config.toml holds legacy [xtream] credentials that have not
    # yet safely landed in profiles.json; bootstrap_profiles clears it.
    legacy_pending: bool = False
    # False when config.toml exists but couldn't be read and no backup could be
    # made — save_config then refuses to overwrite what may be the only copy.
    writable: bool = field(default=True, repr=False)

    def is_complete(self) -> bool:
        """True when we have enough to attempt a login."""
        x = self.xtream
        return bool(x.host and x.username and x.password)


# --------------------------------------------------------------------------- #
# Paths
# --------------------------------------------------------------------------- #
def _package_dir() -> str:
    return os.path.dirname(os.path.abspath(__file__))


def user_data_dir() -> str:
    """Per-user, writable directory for config + favorites.

    Windows: ``%APPDATA%\\IPTVPlayer``. This is essential once the app is
    installed (the program folder is read-only and a frozen build has no
    writable source dir). Falls back to the package dir if the location can't
    be created (e.g. running from source without env vars).
    """
    if sys.platform.startswith("win"):
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    elif sys.platform == "darwin":
        base = os.path.join(os.path.expanduser("~"), "Library", "Application Support")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(
            os.path.expanduser("~"), ".config"
        )
    path = os.path.join(base, APP_DATA_DIRNAME)
    try:
        os.makedirs(path, exist_ok=True)
    except OSError:
        return _package_dir()
    return path


def default_config_path() -> str:
    """Location of config.toml in the per-user data dir."""
    return os.path.join(user_data_dir(), CONFIG_FILENAME)


def favorites_path() -> str:
    """Location of favorites.json in the per-user data dir."""
    return os.path.join(user_data_dir(), FAVORITES_FILENAME)


def migrate_legacy_data() -> None:
    """One-time copy of the data files from the old next-to-code location to
    the user data dir, so an existing (dev) install keeps its login + favorites.
    """
    data_dir = user_data_dir()
    legacy_dir = _package_dir()
    if os.path.abspath(data_dir) == os.path.abspath(legacy_dir):
        return  # fallback case: same dir, nothing to migrate
    for filename in (
        CONFIG_FILENAME,
        FAVORITES_FILENAME,
        PROFILES_FILENAME,
        RECENT_FILENAME,
        PROGRESS_FILENAME,
    ):
        new = os.path.join(data_dir, filename)
        old = os.path.join(legacy_dir, filename)
        if os.path.exists(old) and not os.path.exists(new):
            try:
                shutil.copy2(old, new)
                log.info("Migrated %s to %s", filename, data_dir)
            except OSError as exc:
                log.warning("Could not migrate %s: %s", filename, exc)


def profiles_path() -> str:
    """Location of profiles.json in the per-user data dir."""
    return os.path.join(user_data_dir(), PROFILES_FILENAME)


def progress_path() -> str:
    """Location of progress.json (movie/episode resume positions)."""
    return os.path.join(user_data_dir(), PROGRESS_FILENAME)


def recent_path() -> str:
    """Location of recent.json (recently-watched history) in the data dir."""
    return os.path.join(user_data_dir(), RECENT_FILENAME)


def _host_label(host: str) -> str:
    """A short, recognizable name derived from a host URL."""
    return host.split("://")[-1].strip("/") or "Profile"


# --------------------------------------------------------------------------- #
# Durable I/O helpers
# --------------------------------------------------------------------------- #
def _try_remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def _atomic_write(path: str, text: str) -> bool:
    """Durably replace ``path`` with ``text``. Returns False (and logs) on failure.

    A unique temp file in the same directory is written, flushed and fsync'd
    before ``os.replace`` — so a power cut leaves either the old file or the
    new one, never a zero-length one — and is removed again if anything fails.
    ``os.replace`` is retried briefly because on Windows an antivirus/backup
    agent can hold the target open for a moment. mkstemp creates the file
    owner-only (0600) on POSIX, which is what credential files want.
    """
    directory = os.path.dirname(os.path.abspath(path))
    try:
        fd, tmp = tempfile.mkstemp(
            dir=directory, prefix=os.path.basename(path) + ".", suffix=".tmp"
        )
    except OSError as exc:
        log.error("Failed to write %s: %s", path, exc)
        return False
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        for attempt in range(3):
            try:
                os.replace(tmp, path)
                break
            except PermissionError:
                if attempt == 2:
                    raise
                time.sleep(0.05 * (attempt + 1))
    except OSError as exc:
        log.error("Failed to write %s: %s", path, exc)
        _try_remove(tmp)
        return False
    return True


def _write_json(path: str, data: object, indent: int = 2) -> bool:
    return _atomic_write(path, json.dumps(data, ensure_ascii=False, indent=indent) + "\n")


# Unreadable files found this session. _backups: abspath -> (signature, backup
# path or None if the copy failed). _notices: (path, backup) not yet shown.
_backups: dict[str, tuple[tuple[int, int], str | None]] = {}
_notices: list[tuple[str, str]] = []


def _file_sig(path: str) -> tuple[int, int]:
    try:
        st = os.stat(path)
        return st.st_size, st.st_mtime_ns
    except OSError:
        return -1, -1


def _backup_unreadable(path: str, reason: object, notify: bool = True) -> bool:
    """Copy an existing-but-unusable file aside before anything overwrites it.

    Returns True when a backup exists (made now or earlier for the same file
    contents), False when the copy failed — callers must then NOT overwrite
    ``path``, since it may be the only copy of the user's data.
    """
    key = os.path.abspath(path)
    sig = _file_sig(path)
    done = _backups.get(key)
    if done is not None and done[0] == sig:
        return done[1] is not None
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup = f"{path}.corrupt-{stamp}.bak"
    n = 2
    while os.path.exists(backup):
        backup = f"{path}.corrupt-{stamp}-{n}.bak"
        n += 1
    try:
        shutil.copy2(path, backup)
    except OSError as exc:
        log.error("Could not read %s (%s) and could not back it up: %s", path, reason, exc)
        _backups[key] = (sig, None)
        return False
    log.error("Could not read %s (%s); kept a copy at %s", path, reason, backup)
    _backups[key] = (sig, backup)
    if notify:
        _notices.append((path, backup))
    return True


def take_corrupt_notices() -> list[tuple[str, str]]:
    """Return (and forget) the unreadable data files found since the last call,
    as ``(original_path, backup_path)`` pairs, so the UI can warn the user once:
    e.g. "Your saved playlists couldn't be read; the old file was kept as …".
    """
    out = list(_notices)
    _notices.clear()
    return out


def corrupt_notice_text(notices: list[tuple[str, str]]) -> str:
    """A user-facing message for :func:`take_corrupt_notices` results."""
    labels = {
        PROFILES_FILENAME: "saved playlists",
        FAVORITES_FILENAME: "favorites",
        RECENT_FILENAME: "watch history",
        PROGRESS_FILENAME: "resume positions",
        CONFIG_FILENAME: "settings",
    }
    lines = []
    for original, backup in notices:
        what = labels.get(os.path.basename(original), os.path.basename(original))
        lines.append(f"• Your {what} couldn't be read. The old file was kept as:\n  {backup}")
    return "\n\n".join(lines)


class _Unreadable:
    """Sentinel for a file that exists but couldn't be used. ``safe`` is True
    when a backup copy exists, i.e. the caller may overwrite the original."""

    __slots__ = ("safe",)

    def __init__(self, safe: bool) -> None:
        self.safe = safe


_MISSING = object()


def _read_json(path: str, notify: bool = True) -> object:
    """Parsed JSON at ``path``; ``_MISSING`` if the file doesn't exist; an
    ``_Unreadable`` if it exists but can't be read/parsed."""
    if not os.path.exists(path):
        return _MISSING
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except ValueError as exc:  # bad JSON / bad UTF-8: corrupt -> back it up
        return _Unreadable(_backup_unreadable(path, exc, notify))
    except OSError as exc:
        # A lock/permission error isn't corruption: nothing to back up, but the
        # file may be fine, so callers must not overwrite it either.
        log.error("Failed to read %s: %s", path, exc)
        return _Unreadable(False)


def _load_keyed(path: str) -> dict | None:
    """The ``{profile: ...}`` dict in ``path`` for a read-modify-write, or None
    when the existing file must not be overwritten (unreadable, no backup)."""
    data = _read_json(path)
    if data is _MISSING:
        return {}
    if isinstance(data, dict):
        return data
    if isinstance(data, _Unreadable):
        return {} if data.safe else None
    # Valid JSON but not the keyed layout (e.g. a legacy flat list): keep a
    # copy before the keyed rewrite replaces it.
    return {} if _backup_unreadable(path, "unexpected layout", notify=False) else None


# --------------------------------------------------------------------------- #
# Favorites / recently-watched / resume positions (keyed by profile name)
# --------------------------------------------------------------------------- #
# Favorites are stored per-profile, keyed by profile name, because stream ids
# differ between providers:  { "<profile name>": [ {stream}, ... ], ... }
def load_favorites(profile_name: str, path: str | None = None) -> list[dict]:
    """Load a profile's favorites (list of plain dicts). Missing -> []."""
    data = _read_json(path or favorites_path())
    if isinstance(data, dict):
        items = data.get(profile_name)
        return items if isinstance(items, list) else []
    if isinstance(data, list):
        # Legacy flat list from the single-account days that bootstrap never
        # migrated (profiles.json already existed): adopt it for this profile.
        # The next save_favorites rewrites the file keyed, keeping a backup.
        return [d for d in data if isinstance(d, dict)]
    return []  # missing / unreadable


def save_favorites(profile_name: str, items: list[dict], path: str | None = None) -> bool:
    """Atomically write ``profile_name``'s favorites into the keyed JSON file.
    Returns False if nothing was written."""
    path = path or favorites_path()
    data = _load_keyed(path)
    if data is None:
        return False
    data[profile_name] = items
    return _write_json(path, data)


# Recently-watched is stored per-profile (keyed by profile name) just like
# favorites, most-recent-first:  { "<profile name>": [ {stream}, ... ], ... }
def load_recent(profile_name: str, path: str | None = None) -> list[dict]:
    """Load a profile's recently-watched channels (list of dicts). Missing -> []."""
    data = _read_json(path or recent_path())
    if isinstance(data, dict):
        items = data.get(profile_name)
        return items if isinstance(items, list) else []
    return []


def save_recent(profile_name: str, items: list[dict], path: str | None = None) -> bool:
    """Atomically write ``profile_name``'s recently-watched into the keyed file.
    Returns False if nothing was written."""
    path = path or recent_path()
    data = _load_keyed(path)
    if data is None:
        return False
    data[profile_name] = items[:RECENT_LIMIT]
    return _write_json(path, data)


# Movie/episode resume positions, per profile (keyed by profile name like
# favorites/recent):  { "<profile>": { "<key>": {entry}, ... }, ... }
# <key> is "movie:<vod id>" or "episode:<episode id>". An entry is a plain dict:
#   kind "movie"|"episode", id int, pos float (s), dur float (s), t int (unix
#   time of the last update), name str, icon str|None, container str|None,
#   and for episodes: series_id int, series_name str, season int, episode int.
def progress_key(kind: str, item_id: int) -> str:
    return f"{kind}:{int(item_id)}"


def load_progress(profile_name: str, path: str | None = None) -> dict[str, dict]:
    """Load a profile's resume positions. Missing/invalid -> {}."""
    data = _read_json(path or progress_path())
    items = data.get(profile_name) if isinstance(data, dict) else None
    if not isinstance(items, dict):
        return {}
    return {k: v for k, v in items.items() if isinstance(v, dict)}


def save_progress(profile_name: str, entries: dict[str, dict], path: str | None = None) -> bool:
    """Atomically write a profile's resume positions, keeping the newest
    PROGRESS_LIMIT entries (by their ``t`` timestamp). Returns False on failure."""
    path = path or progress_path()
    data = _load_keyed(path)
    if data is None:
        return False
    def stamp(kv) -> float:
        t = kv[1].get("t")  # hand-edited / foreign entries may hold null or a string
        return t if isinstance(t, (int, float)) else 0

    newest = sorted(entries.items(), key=stamp, reverse=True)
    data[profile_name] = dict(newest[:PROGRESS_LIMIT])
    return _write_json(path, data, indent=1)


def rename_profile_data(old_name: str, new_name: str) -> bool:
    """Move a profile's per-name data (favorites, history, resume positions)
    when its nickname changes, so a renamed playlist keeps its stars and
    history. Returns False if any file that held the old name wasn't updated."""
    if old_name == new_name:
        return True
    ok = True
    for path in (favorites_path(), recent_path(), progress_path()):
        data = _read_json(path)
        if isinstance(data, _Unreadable):
            ok = False
            continue
        if not (isinstance(data, dict) and old_name in data):
            continue
        data[new_name] = data.pop(old_name)
        ok = _write_json(path, data) and ok
    return ok


def delete_profile_data(name: str) -> bool:
    """Drop a removed profile's favorites, history and resume positions.
    Returns False if a file that held ``name`` couldn't be rewritten."""
    ok = True
    for path in (favorites_path(), recent_path(), progress_path()):
        data = _read_json(path)
        if isinstance(data, dict) and name in data:
            del data[name]
            ok = _write_json(path, data) and ok
    return ok


# --------------------------------------------------------------------------- #
# Password protection at rest (Windows DPAPI, user scope)
# --------------------------------------------------------------------------- #
_DPAPI_PREFIX = "dpapi:"
# Extra entropy ties the blobs to this app: another program running as the same
# user can't just call CryptUnprotectData on them without also knowing this.
_DPAPI_ENTROPY = b"IPTVPlayer/profiles/v1"
_CRYPTPROTECT_UI_FORBIDDEN = 0x1
_dpapi_warned = False
# Blobs that exist on disk but couldn't be decrypted here (e.g. the data dir was
# copied from another Windows account). Keyed by (name, host, username), so a
# re-save writes the original blob back instead of an empty password.
_undecryptable: dict[tuple[str, str, str], str] = {}


if sys.platform.startswith("win"):
    from ctypes import wintypes

    class _DataBlob(ctypes.Structure):
        _fields_ = [
            ("cbData", wintypes.DWORD),
            ("pbData", ctypes.POINTER(ctypes.c_ubyte)),
        ]

    def _blob(data: bytes) -> tuple[_DataBlob, object]:
        buf = (ctypes.c_ubyte * max(1, len(data))).from_buffer_copy(data or b"\0")
        return _DataBlob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))), buf

    def _dpapi(data: bytes, protect: bool) -> bytes:
        crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
        fn.argtypes = [
            ctypes.POINTER(_DataBlob), ctypes.c_void_p, ctypes.POINTER(_DataBlob),
            ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_DataBlob),
        ]
        fn.restype = wintypes.BOOL
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree.restype = ctypes.c_void_p
        blob_in, _keep_in = _blob(data)
        entropy, _keep_ent = _blob(_DPAPI_ENTROPY)
        out = _DataBlob()
        if not fn(
            ctypes.byref(blob_in), None, ctypes.byref(entropy), None, None,
            _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(out),
        ):
            raise OSError(ctypes.get_last_error(), "DPAPI call failed")
        try:
            return ctypes.string_at(out.pbData, out.cbData)
        finally:
            kernel32.LocalFree(ctypes.cast(out.pbData, ctypes.c_void_p))
else:  # pragma: no cover - DPAPI is Windows-only; other platforms store plaintext
    def _dpapi(data: bytes, protect: bool) -> bytes:
        raise OSError("DPAPI is only available on Windows")


def _protect(secret: str) -> str:
    """Encrypt ``secret`` for storage. Falls back to plaintext (logged once)
    where DPAPI isn't available, so the app keeps working everywhere."""
    global _dpapi_warned
    if not secret:
        return ""
    try:
        blob = _dpapi(secret.encode("utf-8"), protect=True)
    except (OSError, AttributeError) as exc:
        if not _dpapi_warned:
            log.warning("Password encryption unavailable (%s); storing plaintext.", exc)
            _dpapi_warned = True
        return secret
    return _DPAPI_PREFIX + base64.b64encode(blob).decode("ascii")


def _unprotect(stored: str) -> str | None:
    """Decrypt a stored password. Legacy plaintext passes through unchanged;
    returns None if an encrypted value can't be decrypted on this machine."""
    if not stored.startswith(_DPAPI_PREFIX):
        return stored
    try:
        raw = base64.b64decode(stored[len(_DPAPI_PREFIX):], validate=True)
        return _dpapi(raw, protect=False).decode("utf-8")
    except (OSError, ValueError, AttributeError) as exc:
        log.error("Could not decrypt a saved password (%s)", exc)
        return None


# --------------------------------------------------------------------------- #
# Profiles
# --------------------------------------------------------------------------- #
def _read_profiles(path: str) -> tuple[list[Profile], str, bool]:
    """(profiles, state, has_plaintext). state: "ok" | "missing" | "unreadable"."""
    data = _read_json(path)
    if data is _MISSING:
        return [], "missing", False
    if isinstance(data, _Unreadable):
        return [], "unreadable", False
    if isinstance(data, dict) and isinstance(data.get("profiles"), list):
        data = data["profiles"]  # a future {"schema": n, "profiles": [...]} layout
    if not isinstance(data, list):
        _backup_unreadable(path, "unexpected layout")
        return [], "unreadable", False
    out: list[Profile] = []
    plaintext = False
    for d in data:
        if not (isinstance(d, dict) and d.get("host")):
            continue
        host = str(d.get("host", ""))
        name = str(d.get("name") or _host_label(host))
        username = str(d.get("username", ""))
        stored = str(d.get("password", "") or "")
        password = _unprotect(stored)
        if password is None:
            _undecryptable[(name, host, username)] = stored
            password = ""
        elif stored and not stored.startswith(_DPAPI_PREFIX):
            plaintext = True
        out.append(Profile(name=name, host=host, username=username, password=password))
    return out, "ok", plaintext


def load_profiles(path: str | None = None) -> list[Profile]:
    """Load all saved IPTV profiles (passwords decrypted). Missing/invalid -> [];
    an unreadable file is backed up first (see take_corrupt_notices)."""
    return _read_profiles(path or profiles_path())[0]


def save_profiles(profiles: list[Profile], path: str | None = None) -> bool:
    """Atomically write the profile list as JSON, passwords encrypted.
    Returns False if nothing was written."""
    path = path or profiles_path()
    current = _read_json(path)
    if isinstance(current, _Unreadable) and not current.safe:
        log.error("Not overwriting unreadable %s (no backup could be made)", path)
        return False
    if current is not _MISSING and not isinstance(current, (list, _Unreadable)) and not (
        isinstance(current, dict) and isinstance(current.get("profiles"), list)
    ):
        # Valid JSON in a layout we don't understand: keep a copy first.
        if not _backup_unreadable(path, "unexpected layout"):
            return False
    items = []
    for p in profiles:
        stored = _protect(p.password)
        if not p.password:
            stored = _undecryptable.get((p.name, p.host, p.username), "")
        items.append(
            {"name": p.name, "host": p.host, "username": p.username, "password": stored}
        )
    return _write_json(path, items)


def bootstrap_profiles(cfg: "Config") -> list[Profile]:
    """Return the saved profiles, migrating the single legacy [xtream] account
    (and any legacy flat favorites) into the first profile on first run, and
    upgrading plaintext passwords to encrypted ones."""
    path = profiles_path()
    profiles, state, plaintext = _read_profiles(path)
    if profiles:
        cfg.legacy_pending = False  # profiles.json is the credential store
        if plaintext:
            save_profiles(profiles, path)  # one-time plaintext -> DPAPI upgrade
    elif cfg.xtream.host and cfg.xtream.username:
        # First run after the multi-profile update — or profiles.json was
        # unreadable (already backed up by _read_profiles): rebuild from the
        # legacy block so the user still gets straight in.
        name = _host_label(cfg.xtream.host)
        profiles = [
            Profile(
                name=name,
                host=cfg.xtream.host,
                username=cfg.xtream.username,
                password=cfg.xtream.password,
            )
        ]
        if save_profiles(profiles, path):
            cfg.legacy_pending = False  # safely migrated; drop it from config.toml
        if not cfg.state.active_profile:
            cfg.state.active_profile = name
        if state == "missing":
            _migrate_legacy_favorites(name)
    return profiles


def get_active_profile(profiles: list[Profile], cfg: "Config") -> Profile | None:
    """The profile matching cfg.state.active_profile, else the first, else None."""
    for profile in profiles:
        if profile.name == cfg.state.active_profile:
            return profile
    return profiles[0] if profiles else None


def _migrate_legacy_favorites(profile_name: str, path: str | None = None) -> None:
    path = path or favorites_path()
    data = _read_json(path, notify=False)
    if isinstance(data, list) and data:  # legacy flat list -> assign to this profile
        save_favorites(profile_name, data, path)


# --------------------------------------------------------------------------- #
# Load
# --------------------------------------------------------------------------- #
# Keys each known table owns; anything else is preserved in Config.extra.
_KNOWN_KEYS = {
    "xtream": {"host", "username", "password"},
    "player": {"low_latency", "volume", "mute", "hwdec", "stream_format"},
    "state": {"last_category_id", "last_stream_id", "active_profile"},
    "ui": {"accent"},
}


def load_config(path: str | None = None) -> Config:
    """Load config from ``path`` (or the default). Missing/unreadable -> defaults
    (an unreadable file is backed up first, see take_corrupt_notices)."""
    if path is None:
        migrate_legacy_data()  # bring forward any legacy next-to-code data once
        path = default_config_path()
    cfg = Config(path=path)
    if not os.path.exists(path):
        log.info("No config at %s; using defaults.", path)
        return cfg

    try:
        with open(path, "rb") as fh:
            data = tomllib.load(fh)
    except ValueError as exc:  # TOMLDecodeError, or bad UTF-8
        cfg.writable = _backup_unreadable(path, exc)
        return cfg
    except OSError as exc:
        # Locked/permission error: the file may be fine, so don't let this
        # session's defaults overwrite it.
        log.error("Failed to read config %s: %s", path, exc)
        cfg.writable = False
        return cfg

    cfg.schema = _clamp_int(data.get("schema", 0), 0, 10_000, 0)
    if cfg.schema > CONFIG_SCHEMA:
        log.warning(
            "config.toml is from a newer version (schema %s > %s); unknown "
            "settings will be preserved.", cfg.schema, CONFIG_SCHEMA,
        )

    x = _table(data, "xtream")
    cfg.xtream = XtreamConfig(
        host=str(x.get("host", "")),
        username=str(x.get("username", "")),
        password=str(x.get("password", "")),
    )
    cfg.legacy_pending = bool(cfg.xtream.host and cfg.xtream.username)

    p = _table(data, "player")
    cfg.player = PlayerPrefs(
        low_latency=bool(p.get("low_latency", True)),
        volume=_clamp_int(p.get("volume", 100), 0, 100, 100),
        mute=bool(p.get("mute", False)),
        hwdec=str(p.get("hwdec", "auto") or "auto"),
        stream_format=str(p.get("stream_format", "ts") or "ts"),
    )

    s = _table(data, "state")
    cfg.state = AppState(
        last_category_id=str(s.get("last_category_id", "")),
        last_stream_id=_clamp_int(s.get("last_stream_id", 0), 0, 2**31, 0),
        active_profile=str(s.get("active_profile", "")),
    )

    u = _table(data, "ui")
    cfg.ui = UiPrefs(accent=str(u.get("accent", "violet") or "violet"))

    # Everything this build doesn't own, kept for the next save.
    extra: dict = {}
    for key, value in data.items():
        if key == "schema":
            continue
        known = _KNOWN_KEYS.get(key)
        if known is None:
            extra[key] = value
        elif isinstance(value, dict):
            rest = {k: v for k, v in value.items() if k not in known}
            if rest:
                extra[key] = rest
    cfg.extra = extra
    return cfg


def _table(data: dict, name: str) -> dict:
    value = data.get(name)
    return value if isinstance(value, dict) else {}


# --------------------------------------------------------------------------- #
# Save
# --------------------------------------------------------------------------- #
def save_config(cfg: Config) -> bool:
    """Atomically write ``cfg`` to its path as TOML. Never raises: returns
    False (and logs) if the file couldn't be written."""
    path = cfg.path or default_config_path()
    if not cfg.writable:
        log.error("Not overwriting unreadable %s (no backup could be made)", path)
        return False
    try:
        text = _render_toml(cfg)
    except Exception as exc:  # a malformed preserved value must not crash a save
        log.error("Failed to render config: %s", exc)
        return False
    if not _atomic_write(path, text):
        return False
    log.info("Saved config to %s", path)
    return True


def _render_toml(cfg: Config) -> str:
    extra = cfg.extra or {}

    def own(table: str, lines: list[str]) -> list[str]:
        rest = extra.get(table)
        if isinstance(rest, dict):
            _toml_table_body(rest, table, lines)
        return lines

    lines = [
        "# IPTV player settings. Account credentials live in profiles.json",
        "# (passwords encrypted). DO NOT COMMIT (see .gitignore).",
        f"schema = {max(int(cfg.schema), CONFIG_SCHEMA)}",
    ]
    for key, value in extra.items():  # unknown top-level scalars before any table
        if not isinstance(value, dict):
            lines.append(f"{_key(key)} = {_value(value)}")
    lines.append("")
    if cfg.legacy_pending:
        # Only until bootstrap_profiles has safely moved the account into
        # profiles.json — afterwards the credentials are never written here.
        lines += own("xtream", [
            "[xtream]",
            f"host = {_s(cfg.xtream.host)}",
            f"username = {_s(cfg.xtream.username)}",
            f"password = {_s(cfg.xtream.password)}",
        ]) + [""]
    lines += own("player", [
        "[player]",
        f"low_latency = {_b(cfg.player.low_latency)}",
        f"volume = {int(cfg.player.volume)}",
        f"mute = {_b(cfg.player.mute)}",
        f"hwdec = {_s(cfg.player.hwdec)}",
        f"stream_format = {_s(cfg.player.stream_format)}",
    ]) + [""]
    lines += own("state", [
        "[state]",
        f"active_profile = {_s(cfg.state.active_profile)}",
        f"last_category_id = {_s(cfg.state.last_category_id)}",
        f"last_stream_id = {int(cfg.state.last_stream_id)}",
    ]) + [""]
    lines += own("ui", [
        "[ui]",
        f"accent = {_s(cfg.ui.accent)}",
    ]) + [""]
    for key, value in extra.items():
        if isinstance(value, dict) and key not in _KNOWN_KEYS:
            lines.append(f"[{_key(key)}]")
            _toml_table_body(value, _key(key), lines)
            lines.append("")
    return "\n".join(lines)


def _toml_table_body(table: dict, header: str, lines: list[str]) -> None:
    """Append ``table``'s scalar keys, then its sub-tables as [header.sub]."""
    for key, value in table.items():
        if not isinstance(value, dict):
            lines.append(f"{_key(key)} = {_value(value)}")
    for key, value in table.items():
        if isinstance(value, dict):
            sub = f"{header}.{_key(key)}"
            lines.append("")
            lines.append(f"[{sub}]")
            _toml_table_body(value, sub, lines)


# --------------------------------------------------------------------------- #
# Tiny TOML value serializers
# --------------------------------------------------------------------------- #
_BARE_KEY = re.compile(r"^[A-Za-z0-9_-]+$")


def _key(key: object) -> str:
    text = str(key)
    return text if _BARE_KEY.match(text) else _s(text)


def _value(value: object) -> str:
    """Serialize any value tomllib can produce (for preserved unknown keys)."""
    if isinstance(value, bool):
        return _b(value)
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if math.isnan(value):
            return "nan"
        if math.isinf(value):
            return "inf" if value > 0 else "-inf"
        return repr(value)
    if isinstance(value, (_dt.datetime, _dt.date, _dt.time)):
        return value.isoformat()
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_value(v) for v in value) + "]"
    if isinstance(value, dict):  # inline table (e.g. inside an array)
        inner = ", ".join(f"{_key(k)} = {_value(v)}" for k, v in value.items())
        return "{ " + inner + " }" if inner else "{}"
    return _s(value)


def _s(value: object) -> str:
    """Serialize a TOML basic string with full escaping."""
    text = "" if value is None else str(value)
    out = ['"']
    for ch in text:
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif ord(ch) < 0x20 or ord(ch) == 0x7F:
            out.append(f"\\u{ord(ch):04X}")
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def _b(value: object) -> str:
    return "true" if value else "false"


def _clamp_int(value: object, lo: int, hi: int, default: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))
