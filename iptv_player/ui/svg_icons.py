"""The app's line-icon set, as inline SVG (24x24 grid, round caps/joins).

One consistent family (2px strokes on a 24 grid, rounded ends) replaces the
older hand-painted QPainter glyphs. ``render()`` rasterises a glyph at the
screen's devicePixelRatio, tinted with any colour; ``icons.nav_icon`` /
``icons.osd_icon`` call it first and only fall back to the painted glyphs for
a kind that isn't defined here.

Bodies use ``C`` as the colour placeholder. Stroke-only shapes inherit the
root's ``stroke``; shapes that must be solid say ``fill="C"`` themselves.
"""

from __future__ import annotations

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

# kind -> SVG body (inside a 24x24 viewBox)
_BODIES: dict[str, str] = {
    # ---- navigation ------------------------------------------------------ #
    "home": '<path d="M3.5 10.8 12 3.8l8.5 7V19a1.5 1.5 0 0 1-1.5 1.5h-4.5v-6h-5v6H5A1.5 1.5 0 0 1 3.5 19z"/>',
    "live": '<rect x="3" y="7" width="18" height="13" rx="3"/><path d="m8 2.8 4 4.2 4-4.2"/>',
    "movie": '<rect x="3" y="4" width="18" height="16" rx="3"/><path d="M3 9h18M8 4l2 5M14 4l2 5"/>',
    "series": '<rect x="3" y="8" width="18" height="12.5" rx="3"/><path d="M6 5h12M8.5 2.5h7"/>',
    "star": '<path d="m12 3 2.7 5.6 6.1.8-4.5 4.2 1.2 6L12 16.7l-5.5 2.9 1.2-6-4.5-4.2 6.1-.8z"/>',
    "star_fill": '<path d="m12 3 2.7 5.6 6.1.8-4.5 4.2 1.2 6L12 16.7l-5.5 2.9 1.2-6-4.5-4.2 6.1-.8z" fill="C"/>',
    "search": '<circle cx="11" cy="11" r="6.5"/><path d="m16 16 4.5 4.5"/>',
    "settings": (
        '<circle cx="12" cy="12" r="3"/>'
        '<path d="M12 2.8l1.7 2.3 2.8-.6.7 2.8 2.7 1-1 2.7L20.6 13l-2.3 1.7.6 2.8-2.8.7-1 2.7-2.7-1L12 21.2'
        'l-1.7-2.3-2.8.6-.7-2.8-2.7-1 1-2.7L3.4 11l2.3-1.7-.6-2.8 2.8-.7 1-2.7 2.7 1z"/>'
    ),
    "guide": '<rect x="3" y="4" width="18" height="16" rx="3"/><path d="M3 9.5h18M9 9.5V20M15 9.5V20"/>',
    "clock": '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>',
    "tag": '<path d="M3.5 12V5A1.5 1.5 0 0 1 5 3.5h7l8.5 8.5-8.5 8.5z"/><circle cx="8.3" cy="8.3" r="1.4"/>',
    "globe": '<circle cx="12" cy="12" r="8.5"/><path d="M3.5 12h17M12 3.5c2.4 2.3 3.6 5.1 3.6 8.5s-1.2 6.2-3.6 8.5c-2.4-2.3-3.6-5.1-3.6-8.5s1.2-6.2 3.6-8.5z"/>',
    "user": '<circle cx="12" cy="8.5" r="4"/><path d="M4.5 20.5a7.5 7.5 0 0 1 15 0"/>',
    "lock": '<rect x="4.5" y="10.5" width="15" height="10" rx="2.5"/><path d="M8 10.5V7.5a4 4 0 0 1 8 0v3"/>',
    "menu": '<path d="M4.5 7h15M4.5 12h15M4.5 17h15"/>',
    "chevron": '<path d="m9.5 6 6 6-6 6"/>',
    "chevron_left": '<path d="m14.5 6-6 6 6 6"/>',
    "caret": '<path d="m7 10 5 5 5-5"/>',
    "funnel": '<path d="M4 5h16l-6.2 7.4v5.8L10.2 20v-7.6z"/>',
    "shield": '<path d="M12 3.2 4.8 6v5.6c0 4.3 3 7.9 7.2 9.2 4.2-1.3 7.2-4.9 7.2-9.2V6z"/><path d="m9 12 2.2 2.2L15.2 10"/>',
    "stack": '<path d="m12 3.5 8.5 4.5-8.5 4.5L3.5 8z"/><path d="m3.5 12.5 8.5 4.5 8.5-4.5"/><path d="m3.5 16.5 8.5 4.5 8.5-4.5"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "plus_circle": '<circle cx="12" cy="12" r="8.5"/><path d="M12 8.5v7M8.5 12h7"/>',
    "info": '<circle cx="12" cy="12" r="8.5"/><path d="M12 11v5.2"/><circle cx="12" cy="7.9" r="1.1" fill="C" stroke="none"/>',
    "subtitles": '<rect x="3" y="5" width="18" height="14" rx="3"/><path d="M7 12h3.5M13.5 12H17M7 15.5h6.5"/>',
    "eye": '<path d="M2.8 12S6.2 5.5 12 5.5 21.2 12 21.2 12 17.8 18.5 12 18.5 2.8 12 2.8 12z"/><circle cx="12" cy="12" r="2.8"/>',
    "x": '<path d="M6.5 6.5l11 11M17.5 6.5l-11 11"/>',
    "sort": '<path d="M7.5 4.5v15M4 16l3.5 3.5L11 16M16.5 19.5v-15M13 8l3.5-3.5L20 8"/>',
    "dots_vertical": '<circle cx="12" cy="5.5" r="1.6" fill="C" stroke="none"/><circle cx="12" cy="12" r="1.6" fill="C" stroke="none"/><circle cx="12" cy="18.5" r="1.6" fill="C" stroke="none"/>',
    "film_strip": '<rect x="3.5" y="3.5" width="17" height="17" rx="3"/><path d="M7.5 3.5v17M16.5 3.5v17M3.5 8.5h4M3.5 12h4M3.5 15.5h4M16.5 8.5h4M16.5 12h4M16.5 15.5h4"/>',
    "share": '<path d="M12 3.5v11M8 7.5l4-4 4 4M5.5 12v6.5A1.5 1.5 0 0 0 7 20h10a1.5 1.5 0 0 0 1.5-1.5V12"/>',
    "check_circle": '<circle cx="12" cy="12" r="8.5"/><path d="m8.3 12.3 2.5 2.5 5-5.2"/>',
    "trash": '<path d="M4.5 7h15M10 11v6M14 11v6M6.5 7l.9 11.6A1.5 1.5 0 0 0 8.9 20h6.2a1.5 1.5 0 0 0 1.5-1.4L17.5 7M9.5 7V4.5h5V7"/>',
    "download": '<path d="M12 4v11M7.5 10.5 12 15l4.5-4.5M5 19.5h14"/>',
    "refresh": '<path d="M19.5 12a7.5 7.5 0 1 1-2.2-5.3L19.5 9"/><path d="M19.5 4v5h-5"/>',
    "keyboard": '<rect x="2.5" y="6" width="19" height="12" rx="2.5"/><path d="M6.5 10h.01M10 10h.01M14 10h.01M17.5 10h.01M8 14h8"/>',
    "lightning": '<path d="M13.2 2.5 4.8 13.5h6.4l-1 8 8.4-11h-6.4z" fill="C"/>',
    "check_mark": '<path d="m5 12.5 4.5 4.5L19 7.5"/>',
    # ---- category glyphs (Live TV category picker; see icons.category_kind)
    "cat_sports": '<circle cx="12" cy="12" r="8.5"/><path d="m12 7.6 3.6 2.6-1.4 4.2H9.8l-1.4-4.2z"/><path d="M12 3.5v4.1M15.6 10.2l4.2-1.4M14.2 14.4l2.6 3.6M9.8 14.4l-2.6 3.6M8.4 10.2 4.2 8.8"/>',
    "cat_news": '<rect x="3" y="5" width="14.5" height="14" rx="2"/><path d="M17.5 9H20a.8.8 0 0 1 .8.8V17a2 2 0 0 1-3.3 1.5M6.5 9h7.5M6.5 12.5h7.5M6.5 16h4.5"/>',
    "cat_kids": '<circle cx="12" cy="12" r="8.5"/><path d="M8.8 14.2a4.2 4.2 0 0 0 6.4 0M9.2 10h.01M14.8 10h.01"/>',
    "cat_music": '<path d="M9 17.5V5.8l10.5-2.3v11.8"/><circle cx="6.6" cy="17.5" r="2.4"/><circle cx="17.1" cy="15.3" r="2.4"/>',
    "cat_entertainment": '<path d="M11 3.8l1.9 5 5 1.9-5 1.9-1.9 5-1.9-5-5-1.9 5-1.9z"/><path d="M18.5 15.5v5M16 18h5"/>',
    "cat_international": '<path d="M3.5 6h9.5M8.2 4v2M5.8 6c.8 3.1 2.9 5.4 5.7 6.6M10.8 6c-.9 3.4-3.4 6-6.8 7.3"/><path d="m12.8 20.5 3.6-8.6 3.6 8.6M14.1 17.6h4.6"/>',
    "cat_uhd": '<rect x="2.5" y="5.5" width="19" height="13" rx="3"/><path d="M6.5 9.5v3h3.2M9.7 9.5v5.2M13.2 9.5v5.2M17.2 9.5l-3.2 2.6 3.2 2.6"/>',
    "cat_religion": '<path d="M12 3.5v17M7.5 8.5h9"/>',
    "cat_adult": '<circle cx="12" cy="12" r="8.5"/><path d="M8.5 8.5l7 7"/>',
    "star_outline": '<path d="m12 3 2.7 5.6 6.1.8-4.5 4.2 1.2 6L12 16.7l-5.5 2.9 1.2-6-4.5-4.2 6.1-.8z"/>',
    # ---- player / OSD --------------------------------------------------- #
    "play": '<path d="M7.5 5.2v13.6a.8.8 0 0 0 1.2.7l11-6.8a.8.8 0 0 0 0-1.4l-11-6.8a.8.8 0 0 0-1.2.7z" fill="C" stroke="none"/>',
    "pause": '<rect x="6" y="4.5" width="4.2" height="15" rx="1.3" fill="C" stroke="none"/><rect x="13.8" y="4.5" width="4.2" height="15" rx="1.3" fill="C" stroke="none"/>',
    "skip_back": '<path d="M18.5 5.5v13a.7.7 0 0 1-1.1.6L8.8 12.6a.7.7 0 0 1 0-1.2l8.6-6.5a.7.7 0 0 1 1.1.6z" fill="C"/><path d="M5.5 5v14"/>',
    "skip_forward": '<path d="M5.5 5.5v13a.7.7 0 0 0 1.1.6l8.6-6.5a.7.7 0 0 0 0-1.2L6.6 4.9a.7.7 0 0 0-1.1.6z" fill="C"/><path d="M18.5 5v14"/>',
    "volume": '<path d="M4 9.2h3.6L12.5 5v14l-4.9-4.2H4z" fill="C"/><path d="M16 9a4.4 4.4 0 0 1 0 6M18.6 6.4a8.2 8.2 0 0 1 0 11.2"/>',
    "mute": '<path d="M4 9.2h3.6L12.5 5v14l-4.9-4.2H4z" fill="C"/><path d="m16 9.5 5 5M21 9.5l-5 5"/>',
    "pip": '<rect x="2.5" y="4.5" width="19" height="15" rx="2.8"/><rect x="12" y="11.5" width="7" height="5.5" rx="1.2" fill="C" stroke="none"/>',
    "fullscreen": '<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/>',
    "broadcast": '<circle cx="12" cy="12" r="2" fill="C" stroke="none"/><path d="M8.6 8.6a4.8 4.8 0 0 0 0 6.8M15.4 8.6a4.8 4.8 0 0 1 0 6.8M5.7 5.7a8.9 8.9 0 0 0 0 12.6M18.3 5.7a8.9 8.9 0 0 1 0 12.6"/>',
    "windows": '<path d="M3 5.2 10.5 4v7.3H3zM11.5 3.9 21 2.5v8.8h-9.5zM3 12.3h7.5v7.4L3 18.6zM11.5 12.3H21v9.2l-9.5-1.4z" fill="C" stroke="none"/>',
}

# Glyphs drawn edge-to-edge in the video OSD read best slightly larger.
_TIGHT = {"play", "pause", "skip_back", "skip_forward", "volume", "mute", "pip", "fullscreen", "broadcast"}


def has(kind: str) -> bool:
    return kind in _BODIES


def svg_markup(kind: str, color: str, stroke: float = 2.0) -> str:
    """The standalone SVG document for ``kind`` tinted ``color``."""
    body = _BODIES[kind].replace('"C"', f'"{color}"')
    # A little breathing room so the family sits at the optical weight of
    # the old painted glyphs (they used ~70% of the box).
    box = "0 0 24 24" if kind in _TIGHT else "-1 -1 26 26"
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{box}" fill="none" stroke="{color}" '
        f'stroke-width="{stroke}" stroke-linecap="round" stroke-linejoin="round">{body}</svg>'
    )


def render(kind: str, color: str, size: int, dpr: float, stroke: float = 2.0) -> QPixmap | None:
    """``kind`` as a transparent ``size`` x ``size`` (logical) pixmap at
    ``dpr``, or None if the kind is unknown / the SVG fails to parse."""
    if kind not in _BODIES:
        return None
    renderer = QSvgRenderer(QByteArray(svg_markup(kind, color, stroke).encode("utf-8")))
    if not renderer.isValid():
        return None
    px = max(1, round(size * dpr))
    pm = QPixmap(px, px)
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    renderer.render(p, QRectF(0, 0, size, size))
    p.end()
    return pm
