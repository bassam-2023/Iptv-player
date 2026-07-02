"""Load/save ``config.toml`` (credentials + preferences + last-watched state).

Reading uses stdlib :mod:`tomllib` (Python 3.11+). Writing is done with a tiny
hand-rolled serializer so we don't add a TOML-writer dependency. Credentials are
written with ``0600`` perms where the OS supports it and are never logged.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import sys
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
APP_DATA_DIRNAME = "IPTVPlayer"
RECENT_LIMIT = 12  # how many recently-watched channels to keep per profile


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
    xtream: XtreamConfig = field(default_factory=XtreamConfig)
    player: PlayerPrefs = field(default_factory=PlayerPrefs)
    state: AppState = field(default_factory=AppState)
    path: str = ""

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
    """One-time copy of config/favorites from the old next-to-code location to
    the user data dir, so an existing (dev) install keeps its login + favorites.
    """
    data_dir = user_data_dir()
    legacy_dir = _package_dir()
    if os.path.abspath(data_dir) == os.path.abspath(legacy_dir):
        return  # fallback case: same dir, nothing to migrate
    for filename in (CONFIG_FILENAME, FAVORITES_FILENAME):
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


def recent_path() -> str:
    """Location of recent.json (recently-watched history) in the data dir."""
    return os.path.join(user_data_dir(), RECENT_FILENAME)


def _host_label(host: str) -> str:
    """A short, recognizable name derived from a host URL."""
    return host.split("://")[-1].strip("/") or "Profile"


# Favorites are stored per-profile, keyed by profile name, because stream ids
# differ between providers:  { "<profile name>": [ {stream}, ... ], ... }
def load_favorites(profile_name: str, path: str | None = None) -> list[dict]:
    """Load a profile's favorites (list of plain dicts). Missing -> []."""
    path = path or favorites_path()
    if not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        log.error("Failed to read favorites %s: %s", path, exc)
        return []
    if isinstance(data, dict):
        items = data.get(profile_name)
        return items if isinstance(items, list) else []
    return []  # legacy flat list -> migrated into a profile at bootstrap


def save_favorites(profile_name: str, items: list[dict], path: str | None = None) -> None:
    """Atomically write ``profile_name``'s favorites into the keyed JSON file."""
    path = path or favorites_path()
    data: dict = {}
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                loaded = json.load(fh)
            if isinstance(loaded, dict):
                data = loaded
        except (OSError, ValueError):
            data = {}
    data[profile_name] = items
    tmp = f"{path}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except OSError as exc:
        log.error("Failed to save favorites %s: %s", path, exc)


# Recently-watched is stored per-profile (keyed by profile name) just like
# favorites, most-recent-first:  { "<profile name>": [ {stream}, ... ], ... }
def load_recent(profile_name: str, path: str | None = None) -> list[dict]:
    """Load a profile's recently-watched channels (list of dicts). Missing -> []."""
    path = path or recent_path()
    if not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        log.error("Failed to read recent %s: %s", path, exc)
        return []
    if isinstance(data, dict):
        items = data.get(profile_name)
        return items if isinstance(items, list) else []
    return []


def save_recent(profile_name: str, items: list[dict], path: str | None = None) -> None:
    """Atomically write ``profile_name``'s recently-watched into the keyed file."""
    path = path or recent_path()
    data: dict = {}
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                loaded = json.load(fh)
            if isinstance(loaded, dict):
                data = loaded
        except (OSError, ValueError):
            data = {}
    data[profile_name] = items[:RECENT_LIMIT]
    tmp = f"{path}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except OSError as exc:
        log.error("Failed to save recent %s: %s", path, exc)


def rename_profile_data(old_name: str, new_name: str) -> None:
    """Move a profile's per-name data (favorites + recently-watched) when its
    nickname changes, so a renamed playlist keeps its stars and history."""
    if old_name == new_name:
        return
    for path in (favorites_path(), recent_path()):
        if not os.path.exists(path):
            continue
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            continue
        if not (isinstance(data, dict) and old_name in data):
            continue
        data[new_name] = data.pop(old_name)
        tmp = f"{path}.tmp"
        try:
            with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
                json.dump(data, fh, ensure_ascii=False, indent=2)
            os.replace(tmp, path)
        except OSError as exc:
            log.error("Failed to rename profile data in %s: %s", path, exc)


def load_profiles(path: str | None = None) -> list[Profile]:
    """Load all saved IPTV profiles. Missing/invalid -> []."""
    path = path or profiles_path()
    if not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        log.error("Failed to read profiles %s: %s", path, exc)
        return []
    out: list[Profile] = []
    if isinstance(data, list):
        for d in data:
            if isinstance(d, dict) and d.get("host"):
                host = str(d.get("host", ""))
                out.append(
                    Profile(
                        name=str(d.get("name") or _host_label(host)),
                        host=host,
                        username=str(d.get("username", "")),
                        password=str(d.get("password", "")),
                    )
                )
    return out


def save_profiles(profiles: list[Profile], path: str | None = None) -> None:
    """Atomically write the profile list as JSON."""
    path = path or profiles_path()
    items = [
        {"name": p.name, "host": p.host, "username": p.username, "password": p.password}
        for p in profiles
    ]
    tmp = f"{path}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(items, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except OSError as exc:
        log.error("Failed to save profiles %s: %s", path, exc)


def bootstrap_profiles(cfg: "Config") -> list[Profile]:
    """Return the saved profiles, migrating the single legacy [xtream] account
    (and any legacy flat favorites) into the first profile on first run."""
    profiles = load_profiles()
    if not profiles and cfg.xtream.host and cfg.xtream.username:
        name = _host_label(cfg.xtream.host)
        profiles = [
            Profile(
                name=name,
                host=cfg.xtream.host,
                username=cfg.xtream.username,
                password=cfg.xtream.password,
            )
        ]
        save_profiles(profiles)
        if not cfg.state.active_profile:
            cfg.state.active_profile = name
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
    if not os.path.exists(path):
        return
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return
    if isinstance(data, list) and data:  # legacy flat list -> assign to this profile
        save_favorites(profile_name, data, path)


# --------------------------------------------------------------------------- #
# Load
# --------------------------------------------------------------------------- #
def load_config(path: str | None = None) -> Config:
    """Load config from ``path`` (or the default). Missing file -> defaults."""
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
    except (OSError, tomllib.TOMLDecodeError) as exc:
        log.error("Failed to read config %s: %s", path, exc)
        return cfg

    x = data.get("xtream", {}) or {}
    cfg.xtream = XtreamConfig(
        host=str(x.get("host", "")),
        username=str(x.get("username", "")),
        password=str(x.get("password", "")),
    )

    p = data.get("player", {}) or {}
    cfg.player = PlayerPrefs(
        low_latency=bool(p.get("low_latency", True)),
        volume=_clamp_int(p.get("volume", 100), 0, 100, 100),
        mute=bool(p.get("mute", False)),
        hwdec=str(p.get("hwdec", "auto") or "auto"),
        stream_format=str(p.get("stream_format", "ts") or "ts"),
    )

    s = data.get("state", {}) or {}
    cfg.state = AppState(
        last_category_id=str(s.get("last_category_id", "")),
        last_stream_id=_clamp_int(s.get("last_stream_id", 0), 0, 2**31, 0),
        active_profile=str(s.get("active_profile", "")),
    )
    return cfg


# --------------------------------------------------------------------------- #
# Save
# --------------------------------------------------------------------------- #
def save_config(cfg: Config) -> None:
    """Atomically write ``cfg`` to its path as TOML."""
    path = cfg.path or default_config_path()
    text = _render_toml(cfg)
    tmp = f"{path}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except OSError as exc:
        log.error("Failed to save config %s: %s", path, exc)
        raise
    # Best-effort tighten perms (no-op on most Windows setups).
    if not sys.platform.startswith("win"):
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    log.info("Saved config to %s", path)


def _render_toml(cfg: Config) -> str:
    lines = [
        "# IPTV player config — contains credentials. DO NOT COMMIT (see .gitignore).",
        "",
        "[xtream]",
        f"host = {_s(cfg.xtream.host)}",
        f"username = {_s(cfg.xtream.username)}",
        f"password = {_s(cfg.xtream.password)}",
        "",
        "[player]",
        f"low_latency = {_b(cfg.player.low_latency)}",
        f"volume = {int(cfg.player.volume)}",
        f"mute = {_b(cfg.player.mute)}",
        f"hwdec = {_s(cfg.player.hwdec)}",
        f"stream_format = {_s(cfg.player.stream_format)}",
        "",
        "[state]",
        f"active_profile = {_s(cfg.state.active_profile)}",
        f"last_category_id = {_s(cfg.state.last_category_id)}",
        f"last_stream_id = {int(cfg.state.last_stream_id)}",
        "",
    ]
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
# Tiny TOML value serializers
# --------------------------------------------------------------------------- #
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
