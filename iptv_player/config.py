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
APP_DATA_DIRNAME = "IPTVPlayer"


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
    low_latency: bool = False  # default OFF -> deep cache, smoothness first
    volume: int = 100
    mute: bool = False
    # "auto" picks the best HW decoder per GPU (nvdec on NVIDIA, d3d11va on
    # AMD/Intel) so the app is portable; never "auto-copy". NVIDIA users may
    # prefer "nvdec" explicitly.
    hwdec: str = "auto"
    stream_format: str = "ts"  # "ts" default, "m3u8" per-channel fallback


@dataclass
class AppState:
    last_category_id: str = ""
    last_stream_id: int = 0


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


def load_favorites(path: str | None = None) -> list[dict]:
    """Load the favorite-channel list (list of plain dicts). Missing -> []."""
    path = path or favorites_path()
    if not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        log.error("Failed to read favorites %s: %s", path, exc)
        return []
    return data if isinstance(data, list) else []


def save_favorites(items: list[dict], path: str | None = None) -> None:
    """Atomically write the favorites list as JSON."""
    path = path or favorites_path()
    tmp = f"{path}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(items, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except OSError as exc:
        log.error("Failed to save favorites %s: %s", path, exc)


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
        low_latency=bool(p.get("low_latency", False)),
        volume=_clamp_int(p.get("volume", 100), 0, 100, 100),
        mute=bool(p.get("mute", False)),
        hwdec=str(p.get("hwdec", "auto") or "auto"),
        stream_format=str(p.get("stream_format", "ts") or "ts"),
    )

    s = data.get("state", {}) or {}
    cfg.state = AppState(
        last_category_id=str(s.get("last_category_id", "")),
        last_stream_id=_clamp_int(s.get("last_stream_id", 0), 0, 2**31, 0),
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
