"""Display-only text helpers.

Providers stuff channel/category names with emoji and dingbats and rarely ship
usable logos. These helpers clean names **for display only** (the raw provider
string is always kept for matching, favorites, and URL building) and derive a
stable per-name hue + call-sign for the "gradient block + initials" placeholder
(see DESIGN.md — never fake a logo).
"""

from __future__ import annotations

import re
import unicodedata

# zero-width joiner + variation selectors that glue emoji sequences together
_ZERO_WIDTH = "‍︎️"
_SPLIT = re.compile(r"[\s\-_/|]+")
_WS = re.compile(r"\s+")


def _is_symbol(ch: str) -> bool:
    cp = ord(ch)
    if 0x1F000 <= cp <= 0x1FAFF:  # emoji & pictographs
        return True
    if 0x1F3FB <= cp <= 0x1F3FF:  # skin-tone modifiers
        return True
    # So = "Symbol, other" (star, check, gear, play …); Sk = modifier symbols
    return unicodedata.category(ch) in ("So", "Sk")


def clean_name(text: str) -> str:
    """Strip emoji / dingbats and tidy whitespace — for DISPLAY only."""
    if not text:
        return text
    kept = [ch for ch in text if ch not in _ZERO_WIDTH and not _is_symbol(ch)]
    cleaned = _WS.sub(" ", "".join(kept)).strip(" \t-–—|:•·*.")
    return cleaned or text.strip()


def initials(name: str, maxlen: int = 3) -> str:
    """A 2-3 letter uppercase call-sign for the placeholder block."""
    cleaned = clean_name(name)
    words = [w for w in _SPLIT.split(cleaned) if w]
    if not words:
        return "?"
    if len(words) == 1:
        letters = "".join(c for c in words[0] if c.isalnum())
        return (letters[:maxlen] or words[0][:maxlen]).upper()
    picked = "".join(w[0] for w in words[:maxlen] if w[0].isalnum())
    return picked.upper() or "?"


def hue_for(name: str) -> int:
    """A stable 0-359 hue derived from the name (deterministic across runs)."""
    base = clean_name(name) or name
    acc = 0
    for ch in base:
        acc = (acc * 31 + ord(ch)) & 0xFFFFFFFF
    return acc % 360


def quality_of(name: str) -> str | None:
    """Best-effort quality chip key from a name: '4k' / 'hd' / None."""
    upper = f" {name.upper()} "
    if "4K" in upper or "UHD" in upper:
        return "4k"
    if "FHD" in upper or "HD" in upper or "HEVC" in upper:
        return "hd"
    return None
