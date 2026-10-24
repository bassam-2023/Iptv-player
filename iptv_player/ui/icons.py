"""Tiny programmatic line icons (no asset files) for list items.

Drawn with QPainter so they're crisp, theme-tinted, and dependency-free.
Every pixmap is rendered at the screen's devicePixelRatio (see ``_hidpi``), so
glyphs and placeholder art stay sharp at 125/150/200% Windows scaling instead
of being upscaled from a 1x bitmap.

Every QIcon built here also carries an explicit Disabled pixmap (the glyph in
``theme.TEXT_DISABLED``), so a disabled button's icon dims like its label
instead of Qt's default grey wash, which BRIGHTENS glyphs on a dark palette.

Logo helpers: ``image_tone(pixmap)`` (dominant colour + luma of a logo, for
tinting the tile/hero it sits on) and ``logo_plate_needed(luma)``.
"""

from __future__ import annotations

import math
import threading
from collections import OrderedDict
from functools import lru_cache

from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QGuiApplication,
    QIcon,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
)

from . import svg_icons, theme
from .textfmt import hue_for, initials

_DEFAULT = theme.TEXT_DIM
_NAV = theme.TEXT_DIM  # sidebar glyph tint (reads on both idle + active rows)


def device_pixel_ratio() -> float:
    """The highest devicePixelRatio of any connected screen (1.0 without a
    GUI app). Rendering at the highest ratio keeps art sharp on every monitor;
    Qt downsamples cleanly on a lower-DPR screen."""
    app = QGuiApplication.instance()
    if app is None:
        return 1.0
    ratios = [s.devicePixelRatio() for s in QGuiApplication.screens()]
    return max([1.0, *ratios])


def _hidpi(width: float, height: float) -> QPixmap:
    """A transparent pixmap of LOGICAL size width x height backed by
    width*dpr x height*dpr device pixels. QPainter works in logical
    coordinates on it (Qt applies the ratio), so drawing code is unchanged."""
    dpr = device_pixel_ratio()
    pm = QPixmap(max(1, round(width * dpr)), max(1, round(height * dpr)))
    pm.setDevicePixelRatio(dpr)
    pm.fill(Qt.GlobalColor.transparent)
    return pm


def _canvas(size: int) -> tuple[QPixmap, QPainter]:
    pm = _hidpi(size, size)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    return pm, p


def _disabled_variant(pm: QPixmap) -> QPixmap:
    """``pm``'s alpha shape filled with ``theme.TEXT_DISABLED`` (same size +
    DPR) — the Disabled-mode pixmap for single-colour glyphs."""
    out = QPixmap(pm.size())
    out.setDevicePixelRatio(pm.devicePixelRatio())
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.drawPixmap(0, 0, pm)
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    p.fillRect(out.rect(), QColor(theme.TEXT_DISABLED))
    p.end()
    return out


def _icon(pm: QPixmap) -> QIcon:
    """QIcon of ``pm`` plus its explicit Disabled pixmap (see module doc).
    Callers cache the result, so the variant is rendered once per glyph."""
    icon = QIcon(pm)
    icon.addPixmap(_disabled_variant(pm), QIcon.Mode.Disabled, QIcon.State.Off)
    return icon


# Keyword -> glyph for a provider category name (first match wins). Names are
# free text from the panel ("UK | SPORTS HD", "Arabic News", "KIDS 4K"...).
_CATEGORY_KINDS = (
    (("4k", "uhd", "2160"), "cat_uhd"),
    (("sport", "football", "soccer", "nba", "nfl", "ufc", "f1", "bein", "dazn", "golf", "tennis", "cricket"), "cat_sports"),
    (("news", "info"), "cat_news"),
    (("kid", "child", "cartoon", "junior", "family", "anime"), "cat_kids"),
    (("music", "radio", "mtv", "hits"), "cat_music"),
    (("movie", "cinema", "film", "vod", "box office"), "movie"),
    (("series", "show", "drama", "tv serie"), "series"),
    (("docu", "nature", "science", "history", "discovery", "geo"), "globe"),
    (("entertain", "general", "variety", "comedy", "reality", "life"), "cat_entertainment"),
    (("quran", "islam", "relig", "church", "christian"), "cat_religion"),
    (("adult", "xxx", "18+"), "cat_adult"),
    (("arab", "international", "world", "english", "french", "german", "turk", "india",
      "latino", "spanish", "africa", "asia", "euro", "uk", "usa", "|"), "cat_international"),
)


def category_kind(name: str) -> str:
    """The icon kind for a category ``name`` (``live`` when nothing matches)."""
    low = (name or "").casefold()
    for keys, kind in _CATEGORY_KINDS:
        if any(k in low for k in keys):
            return kind
    return "live"


def category_icon(color: str = _DEFAULT, size: int = 32) -> QIcon:
    """A stacked-layers glyph for categories."""
    pm, p = _canvas(size)
    pen = QPen(QColor(color))
    pen.setWidthF(2.2)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    s = size
    p.drawRoundedRect(QRectF(s * 0.22, s * 0.20, s * 0.56, s * 0.30), 4, 4)
    p.drawLine(int(s * 0.30), int(s * 0.62), int(s * 0.70), int(s * 0.62))
    p.drawLine(int(s * 0.35), int(s * 0.74), int(s * 0.65), int(s * 0.74))
    p.end()
    return _icon(pm)


def channel_icon(color: str = _DEFAULT, size: int = 32) -> QIcon:
    """A small screen-with-play glyph for channels (fallback when no logo)."""
    pm, p = _canvas(size)
    c = QColor(color)
    pen = QPen(c)
    pen.setWidthF(2.2)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    s = size
    p.drawRoundedRect(QRectF(s * 0.20, s * 0.26, s * 0.60, s * 0.42), 5, 5)
    tri = QPolygonF(
        [
            QPointF(s * 0.43, s * 0.38),
            QPointF(s * 0.43, s * 0.56),
            QPointF(s * 0.60, s * 0.47),
        ]
    )
    p.setBrush(c)
    p.setPen(Qt.PenStyle.NoPen)
    p.drawPolygon(tri)
    p.setPen(pen)
    p.drawLine(int(s * 0.40), int(s * 0.74), int(s * 0.60), int(s * 0.74))
    p.end()
    return _icon(pm)


def favorite_icon(color: str | None = None, size: int = 32) -> QIcon:
    """A filled five-point star for the Favorites category (``theme.RATING``
    by default — a star colour, not the GOLD 4K signal)."""
    color = color or theme.RATING
    pm, p = _canvas(size)
    cx = cy = size / 2.0
    outer = size * 0.34
    inner = outer * 0.42
    pts = []
    for i in range(10):
        ang = math.radians(-90 + i * 36)
        rad = outer if i % 2 == 0 else inner
        pts.append(QPointF(cx + rad * math.cos(ang), cy + rad * math.sin(ang)))
    p.setBrush(QColor(color))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawPolygon(QPolygonF(pts))
    p.end()
    return _icon(pm)


# --------------------------------------------------------------------------- #
# Sidebar navigation glyphs (outline line-icons)
# --------------------------------------------------------------------------- #
def _stroke(p: QPainter, color: str, width: float = 2.0) -> None:
    pen = QPen(QColor(color))
    pen.setWidthF(width)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)


def nav_icon(kind: str, color: str = _NAV, size: int = 22) -> QIcon:
    """Return a small outline glyph for a sidebar item by ``kind`` (with a
    TEXT_DISABLED Disabled variant)."""
    return QIcon(_nav_icon(kind, color, size, device_pixel_ratio()))


@lru_cache(maxsize=512)
def _nav_icon(kind: str, color: str, size: int, _dpr: float) -> QIcon:
    svg = svg_icons.render(kind, color, size, _dpr)
    if svg is not None:
        return _icon(svg)
    pm, p = _canvas(size)
    _stroke(p, color)
    s = size
    if kind == "home":
        roof = QPolygonF(
            [
                QPointF(s * 0.18, s * 0.50),
                QPointF(s * 0.50, s * 0.20),
                QPointF(s * 0.82, s * 0.50),
            ]
        )
        p.drawPolyline(roof)
        p.drawRect(QRectF(s * 0.28, s * 0.48, s * 0.44, s * 0.32))
    elif kind == "live":
        p.drawRoundedRect(QRectF(s * 0.16, s * 0.34, s * 0.68, s * 0.44), 4, 4)
        p.drawLine(int(s * 0.40), int(s * 0.34), int(s * 0.30), int(s * 0.18))
        p.drawLine(int(s * 0.60), int(s * 0.34), int(s * 0.70), int(s * 0.18))
    elif kind == "movie":
        # clapperboard: angled striped top bar hinged to a rounded body.
        p.drawRoundedRect(QRectF(s * 0.16, s * 0.40, s * 0.68, s * 0.42), 3, 3)
        p.save()
        p.translate(s * 0.16, s * 0.40)
        p.rotate(-14)
        bar = QRectF(0, -s * 0.20, s * 0.68, s * 0.20)
        p.drawRect(bar)
        for f in (0.2, 0.4, 0.6, 0.8):
            x = bar.width() * f
            p.drawLine(QPointF(x, bar.top()), QPointF(x - s * 0.07, bar.bottom()))
        p.restore()
    elif kind == "series":
        # monitor with a play triangle (MonitorPlay).
        screen = QRectF(s * 0.14, s * 0.18, s * 0.72, s * 0.46)
        p.drawRoundedRect(screen, 4, 4)
        cx = s * 0.50
        p.drawLine(QPointF(cx, s * 0.64), QPointF(cx, s * 0.76))
        p.drawLine(QPointF(s * 0.36, s * 0.80), QPointF(s * 0.64, s * 0.80))
        p.setBrush(QColor(color))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPolygon(
            QPolygonF(
                [
                    QPointF(s * 0.44, s * 0.30),
                    QPointF(s * 0.44, s * 0.52),
                    QPointF(s * 0.60, s * 0.41),
                ]
            )
        )
    elif kind == "star":
        cx = cy = s / 2.0
        outer = s * 0.32
        inner = outer * 0.45
        pts = []
        for i in range(10):
            ang = math.radians(-90 + i * 36)
            rad = outer if i % 2 == 0 else inner
            pts.append(QPointF(cx + rad * math.cos(ang), cy + rad * math.sin(ang)))
        pts.append(pts[0])
        p.drawPolyline(QPolygonF(pts))
    elif kind == "search":
        p.drawEllipse(QRectF(s * 0.22, s * 0.22, s * 0.40, s * 0.40))
        p.drawLine(int(s * 0.58), int(s * 0.58), int(s * 0.80), int(s * 0.80))
    elif kind == "settings":
        # gear-six: 6 chunky rounded teeth fused to a ring with a punched-out
        # hollow hub (CompositionMode_Clear) — rounder/chunkier than the old
        # 8-thin-spoke version, matching Phosphor's ph-gear-six silhouette.
        cx = cy = s / 2.0
        ring_r = s * 0.24
        hole_r = s * 0.11
        tooth_w = s * 0.15
        tooth_len = s * 0.13
        tooth_r = tooth_w * 0.45
        p.setBrush(QColor(color))
        p.setPen(Qt.PenStyle.NoPen)
        for i in range(6):
            p.save()
            p.translate(cx, cy)
            p.rotate(i * 60)
            p.drawRoundedRect(
                QRectF(-tooth_w / 2, -(ring_r + tooth_len), tooth_w, tooth_len + ring_r * 0.35),
                tooth_r, tooth_r,
            )
            p.restore()
        p.drawEllipse(QPointF(cx, cy), ring_r, ring_r)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
        p.drawEllipse(QPointF(cx, cy), hole_r, hole_r)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
    elif kind == "guide":
        # squares-four: 4 separate rounded squares in a 2x2 grid with a
        # visible gap — a grid/guide pictogram, not a single split card.
        sz = s * 0.30
        gap = s * 0.10
        x0 = y0 = s * 0.15
        x1 = x0 + sz + gap
        y1 = y0 + sz + gap
        for x, y in ((x0, y0), (x1, y0), (x0, y1), (x1, y1)):
            p.drawRoundedRect(QRectF(x, y, sz, sz), 3, 3)
    elif kind == "clock":
        p.drawEllipse(QRectF(s * 0.20, s * 0.20, s * 0.60, s * 0.60))
        p.drawLine(int(s * 0.50), int(s * 0.50), int(s * 0.50), int(s * 0.31))
        p.drawLine(int(s * 0.50), int(s * 0.50), int(s * 0.66), int(s * 0.58))
    elif kind == "tag":
        p.drawPolygon(
            QPolygonF([
                QPointF(s * 0.16, s * 0.30), QPointF(s * 0.54, s * 0.30),
                QPointF(s * 0.82, s * 0.50), QPointF(s * 0.54, s * 0.70),
                QPointF(s * 0.16, s * 0.70),
            ])
        )
        p.drawEllipse(QPointF(s * 0.30, s * 0.50), s * 0.045, s * 0.045)
    elif kind == "globe":
        p.drawEllipse(QRectF(s * 0.20, s * 0.20, s * 0.60, s * 0.60))
        p.drawEllipse(QRectF(s * 0.38, s * 0.20, s * 0.24, s * 0.60))
        p.drawLine(int(s * 0.20), int(s * 0.50), int(s * 0.80), int(s * 0.50))
    elif kind == "user":
        p.drawEllipse(QRectF(s * 0.36, s * 0.20, s * 0.28, s * 0.28))
        p.drawArc(QRectF(s * 0.24, s * 0.54, s * 0.52, s * 0.52), 0, 180 * 16)
    elif kind == "lock":
        p.drawRoundedRect(QRectF(s * 0.26, s * 0.46, s * 0.48, s * 0.34), 4, 4)
        p.drawArc(QRectF(s * 0.34, s * 0.22, s * 0.32, s * 0.42), 0, 180 * 16)
    elif kind == "menu":
        for y in (0.32, 0.50, 0.68):
            p.drawLine(int(s * 0.22), int(s * y), int(s * 0.78), int(s * y))
    elif kind == "chevron":
        p.drawPolyline(
            QPolygonF([
                QPointF(s * 0.42, s * 0.30),
                QPointF(s * 0.62, s * 0.50),
                QPointF(s * 0.42, s * 0.70),
            ])
        )
    elif kind == "chevron_left":
        p.drawPolyline(
            QPolygonF([
                QPointF(s * 0.58, s * 0.30),
                QPointF(s * 0.38, s * 0.50),
                QPointF(s * 0.58, s * 0.70),
            ])
        )
    elif kind == "funnel":
        p.drawPolyline(
            QPolygonF([
                QPointF(s * 0.20, s * 0.28), QPointF(s * 0.80, s * 0.28),
                QPointF(s * 0.58, s * 0.54), QPointF(s * 0.58, s * 0.76),
                QPointF(s * 0.42, s * 0.76), QPointF(s * 0.42, s * 0.54),
                QPointF(s * 0.20, s * 0.28),
            ])
        )
    elif kind == "caret":
        p.drawPolyline(
            QPolygonF([
                QPointF(s * 0.32, s * 0.42),
                QPointF(s * 0.50, s * 0.62),
                QPointF(s * 0.68, s * 0.42),
            ])
        )
    elif kind == "shield":
        p.drawPolygon(
            QPolygonF([
                QPointF(s * 0.50, s * 0.16),
                QPointF(s * 0.80, s * 0.28),
                QPointF(s * 0.80, s * 0.52),
                QPointF(s * 0.50, s * 0.84),
                QPointF(s * 0.20, s * 0.52),
                QPointF(s * 0.20, s * 0.28),
            ])
        )
        p.drawPolyline(
            QPolygonF([
                QPointF(s * 0.38, s * 0.48),
                QPointF(s * 0.47, s * 0.58),
                QPointF(s * 0.64, s * 0.36),
            ])
        )
    elif kind == "stack":
        p.drawRoundedRect(QRectF(s * 0.16, s * 0.46, s * 0.50, s * 0.30), 3, 3)
        p.drawRoundedRect(QRectF(s * 0.27, s * 0.33, s * 0.50, s * 0.30), 3, 3)
        p.drawRoundedRect(QRectF(s * 0.38, s * 0.20, s * 0.50, s * 0.30), 3, 3)
    elif kind == "plus":
        p.drawLine(QPointF(s * 0.50, s * 0.22), QPointF(s * 0.50, s * 0.78))
        p.drawLine(QPointF(s * 0.22, s * 0.50), QPointF(s * 0.78, s * 0.50))
    elif kind == "plus_circle":
        p.drawEllipse(QRectF(s * 0.14, s * 0.14, s * 0.72, s * 0.72))
        p.drawLine(QPointF(s * 0.50, s * 0.34), QPointF(s * 0.50, s * 0.66))
        p.drawLine(QPointF(s * 0.34, s * 0.50), QPointF(s * 0.66, s * 0.50))
    elif kind == "info":
        p.drawEllipse(QRectF(s * 0.14, s * 0.14, s * 0.72, s * 0.72))
        p.drawLine(QPointF(s * 0.50, s * 0.46), QPointF(s * 0.50, s * 0.68))
        p.setBrush(QColor(color))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(s * 0.50, s * 0.34), s * 0.045, s * 0.045)
    elif kind == "subtitles":
        p.drawRoundedRect(QRectF(s * 0.14, s * 0.26, s * 0.72, s * 0.48), 5, 5)
        p.drawLine(QPointF(s * 0.26, s * 0.44), QPointF(s * 0.56, s * 0.44))
        p.drawLine(QPointF(s * 0.26, s * 0.58), QPointF(s * 0.74, s * 0.58))
    elif kind == "eye":
        path = QPainterPath()
        path.moveTo(s * 0.12, s * 0.5)
        path.quadTo(s * 0.5, s * 0.22, s * 0.88, s * 0.5)
        path.quadTo(s * 0.5, s * 0.78, s * 0.12, s * 0.5)
        p.drawPath(path)
        p.drawEllipse(QRectF(s * 0.42, s * 0.40, s * 0.16, s * 0.16))
    elif kind == "x":
        p.drawLine(QPointF(s * 0.26, s * 0.26), QPointF(s * 0.74, s * 0.74))
        p.drawLine(QPointF(s * 0.74, s * 0.26), QPointF(s * 0.26, s * 0.74))
    elif kind == "sort":
        p.drawLine(QPointF(s * 0.34, s * 0.78), QPointF(s * 0.34, s * 0.22))
        p.drawPolyline(
            QPolygonF([
                QPointF(s * 0.22, s * 0.36), QPointF(s * 0.34, s * 0.22), QPointF(s * 0.46, s * 0.36),
            ])
        )
        p.drawLine(QPointF(s * 0.66, s * 0.22), QPointF(s * 0.66, s * 0.78))
        p.drawPolyline(
            QPolygonF([
                QPointF(s * 0.54, s * 0.64), QPointF(s * 0.66, s * 0.78), QPointF(s * 0.78, s * 0.64),
            ])
        )
    elif kind == "dots_vertical":
        p.setBrush(QColor(color))
        p.setPen(Qt.PenStyle.NoPen)
        for f in (0.26, 0.5, 0.74):
            p.drawEllipse(QPointF(s * 0.5, s * f), s * 0.055, s * 0.055)
    elif kind == "film_strip":
        # A rect split into three frames by two dividers — corner sprocket
        # notches (the "correct" film-strip detail) wash out to nothing at
        # the ~15px sizes this glyph is actually used at, so lean on the
        # divided-rectangle silhouette instead, which stays legible small.
        body = QRectF(s * 0.14, s * 0.20, s * 0.72, s * 0.60)
        p.drawRoundedRect(body, 2, 2)
        third = body.width() / 3.0
        p.drawLine(
            QPointF(body.left() + third, body.top()),
            QPointF(body.left() + third, body.bottom()),
        )
        p.drawLine(
            QPointF(body.left() + 2 * third, body.top()),
            QPointF(body.left() + 2 * third, body.bottom()),
        )
    elif kind == "share":
        p.drawEllipse(QPointF(s * 0.26, s * 0.50), s * 0.10, s * 0.10)
        p.drawEllipse(QPointF(s * 0.74, s * 0.26), s * 0.10, s * 0.10)
        p.drawEllipse(QPointF(s * 0.74, s * 0.74), s * 0.10, s * 0.10)
        p.drawLine(QPointF(s * 0.34, s * 0.44), QPointF(s * 0.66, s * 0.30))
        p.drawLine(QPointF(s * 0.34, s * 0.56), QPointF(s * 0.66, s * 0.70))
    elif kind == "check_circle":
        p.setBrush(QColor(color))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QRectF(s * 0.12, s * 0.12, s * 0.76, s * 0.76))
        check_pen = QPen(QColor(theme.WHITE))
        check_pen.setWidthF(2.0)
        check_pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        check_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(check_pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPolyline(
            QPolygonF([
                QPointF(s * 0.32, s * 0.52), QPointF(s * 0.44, s * 0.66), QPointF(s * 0.70, s * 0.34),
            ])
        )
    elif kind == "trash":
        p.drawLine(QPointF(s * 0.22, s * 0.32), QPointF(s * 0.78, s * 0.32))
        p.drawLine(QPointF(s * 0.40, s * 0.32), QPointF(s * 0.42, s * 0.20))
        p.drawLine(QPointF(s * 0.42, s * 0.20), QPointF(s * 0.58, s * 0.20))
        p.drawLine(QPointF(s * 0.58, s * 0.20), QPointF(s * 0.60, s * 0.32))
        p.drawPolyline(
            QPolygonF([
                QPointF(s * 0.26, s * 0.32), QPointF(s * 0.30, s * 0.80),
                QPointF(s * 0.70, s * 0.80), QPointF(s * 0.74, s * 0.32),
            ])
        )
        p.drawLine(QPointF(s * 0.42, s * 0.42), QPointF(s * 0.44, s * 0.70))
        p.drawLine(QPointF(s * 0.50, s * 0.42), QPointF(s * 0.50, s * 0.70))
        p.drawLine(QPointF(s * 0.58, s * 0.42), QPointF(s * 0.56, s * 0.70))
    elif kind == "download":
        # Phosphor download-simple: arrow down onto a tray line.
        p.drawLine(QPointF(s * 0.50, s * 0.16), QPointF(s * 0.50, s * 0.62))
        p.drawPolyline(
            QPolygonF([
                QPointF(s * 0.32, s * 0.46), QPointF(s * 0.50, s * 0.64),
                QPointF(s * 0.68, s * 0.46),
            ])
        )
        p.drawLine(QPointF(s * 0.20, s * 0.82), QPointF(s * 0.80, s * 0.82))
    elif kind == "refresh":
        p.drawArc(QRectF(s * 0.18, s * 0.18, s * 0.64, s * 0.64), 30 * 16, 300 * 16)
        p.setBrush(QColor(color))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPolygon(
            QPolygonF([
                QPointF(s * 0.80, s * 0.22), QPointF(s * 0.66, s * 0.20), QPointF(s * 0.76, s * 0.35),
            ])
        )
    elif kind == "keyboard":
        p.drawRoundedRect(QRectF(s * 0.12, s * 0.28, s * 0.76, s * 0.44), 4, 4)
        p.setBrush(QColor(color))
        p.setPen(Qt.PenStyle.NoPen)
        for rx in (0.24, 0.36, 0.48, 0.60, 0.72):
            p.drawRect(QRectF(s * rx - s * 0.02, s * 0.36 - s * 0.02, s * 0.04, s * 0.04))
        for rx in (0.24, 0.36, 0.48, 0.60, 0.72):
            p.drawRect(QRectF(s * rx - s * 0.02, s * 0.48 - s * 0.02, s * 0.04, s * 0.04))
        p.drawRoundedRect(QRectF(s * 0.28, s * 0.58, s * 0.44, s * 0.06), 2, 2)
    elif kind == "lightning":
        p.setBrush(QColor(color))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPolygon(
            QPolygonF([
                QPointF(s * 0.56, s * 0.12),
                QPointF(s * 0.26, s * 0.58),
                QPointF(s * 0.46, s * 0.58),
                QPointF(s * 0.40, s * 0.90),
                QPointF(s * 0.76, s * 0.42),
                QPointF(s * 0.54, s * 0.42),
            ])
        )
    p.end()
    return _icon(pm)


# --------------------------------------------------------------------------- #
# Video OSD control glyphs (filled / stroked, no emoji)
# --------------------------------------------------------------------------- #
def osd_icon(kind: str, color: str | None = None, size: int = 18) -> QIcon:
    """Filled/stroked control glyphs for the video OSD bar (default tint
    ``theme.OSD_TEXT``; with a TEXT_DISABLED Disabled variant)."""
    return QIcon(_osd_icon(kind, color or theme.OSD_TEXT, size, device_pixel_ratio()))


@lru_cache(maxsize=256)
def _osd_icon(kind: str, color: str, size: int, _dpr: float) -> QIcon:
    svg = svg_icons.render(kind, color, size, _dpr)
    if svg is not None:
        return _icon(svg)
    pm, p = _canvas(size)
    s = size
    c = QColor(color)
    if kind == "play":
        p.setBrush(c)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPolygon(
            QPolygonF(
                [
                    QPointF(s * 0.32, s * 0.24),
                    QPointF(s * 0.32, s * 0.76),
                    QPointF(s * 0.76, s * 0.50),
                ]
            )
        )
    elif kind == "pause":
        p.setBrush(c)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(QRectF(s * 0.30, s * 0.26, s * 0.13, s * 0.48), 2, 2)
        p.drawRoundedRect(QRectF(s * 0.57, s * 0.26, s * 0.13, s * 0.48), 2, 2)
    elif kind in ("volume", "mute"):
        p.setBrush(c)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPolygon(
            QPolygonF(
                [
                    QPointF(s * 0.18, s * 0.40),
                    QPointF(s * 0.31, s * 0.40),
                    QPointF(s * 0.44, s * 0.27),
                    QPointF(s * 0.44, s * 0.73),
                    QPointF(s * 0.31, s * 0.60),
                    QPointF(s * 0.18, s * 0.60),
                ]
            )
        )
        _stroke(p, color, 1.8)
        if kind == "volume":
            p.drawArc(QRectF(s * 0.40, s * 0.34, s * 0.26, s * 0.32), -55 * 16, 110 * 16)
            p.drawArc(QRectF(s * 0.40, s * 0.26, s * 0.42, s * 0.48), -52 * 16, 104 * 16)
        else:
            p.drawLine(int(s * 0.58), int(s * 0.40), int(s * 0.78), int(s * 0.60))
            p.drawLine(int(s * 0.78), int(s * 0.40), int(s * 0.58), int(s * 0.60))
    elif kind == "pip":
        _stroke(p, color, 1.8)
        p.drawRoundedRect(QRectF(s * 0.18, s * 0.24, s * 0.58, s * 0.42), 3, 3)
        p.setBrush(c)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(QRectF(s * 0.48, s * 0.46, s * 0.30, s * 0.22), 2, 2)
    elif kind == "fullscreen":
        _stroke(p, color, 1.9)
        n, f, k = 0.24, 0.76, 0.42
        p.drawLine(int(s * n), int(s * n), int(s * k), int(s * n))
        p.drawLine(int(s * n), int(s * n), int(s * n), int(s * k))
        p.drawLine(int(s * f), int(s * n), int(s * 0.58), int(s * n))
        p.drawLine(int(s * f), int(s * n), int(s * f), int(s * k))
        p.drawLine(int(s * n), int(s * f), int(s * k), int(s * f))
        p.drawLine(int(s * n), int(s * f), int(s * n), int(s * 0.58))
        p.drawLine(int(s * f), int(s * f), int(s * 0.58), int(s * f))
        p.drawLine(int(s * f), int(s * f), int(s * f), int(s * 0.58))
    elif kind == "skip_back":
        p.setBrush(c)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(QRectF(s * 0.16, s * 0.25, s * 0.08, s * 0.50), 1, 1)
        p.drawPolygon(
            QPolygonF(
                [
                    QPointF(s * 0.30, s * 0.50),
                    QPointF(s * 0.50, s * 0.28),
                    QPointF(s * 0.50, s * 0.72),
                ]
            )
        )
        p.drawPolygon(
            QPolygonF(
                [
                    QPointF(s * 0.50, s * 0.50),
                    QPointF(s * 0.70, s * 0.28),
                    QPointF(s * 0.70, s * 0.72),
                ]
            )
        )
    elif kind == "skip_forward":
        p.setBrush(c)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPolygon(
            QPolygonF(
                [
                    QPointF(s * 0.30, s * 0.28),
                    QPointF(s * 0.30, s * 0.72),
                    QPointF(s * 0.50, s * 0.50),
                ]
            )
        )
        p.drawPolygon(
            QPolygonF(
                [
                    QPointF(s * 0.50, s * 0.28),
                    QPointF(s * 0.50, s * 0.72),
                    QPointF(s * 0.70, s * 0.50),
                ]
            )
        )
        p.drawRoundedRect(QRectF(s * 0.76, s * 0.25, s * 0.08, s * 0.50), 1, 1)
    elif kind == "broadcast":
        cx, cy = s * 0.5, s * 0.5
        p.setBrush(c)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(cx, cy), s * 0.07, s * 0.07)
        _stroke(p, color, 1.8)
        for r in (s * 0.20, s * 0.34):
            rect = QRectF(cx - r, cy - r, r * 2, r * 2)
            p.drawArc(rect, -55 * 16, 110 * 16)
            p.drawArc(rect, 125 * 16, 110 * 16)
    p.end()
    return _icon(pm)


# --------------------------------------------------------------------------- #
# Custom title-bar window-control glyphs (minimize / maximize / restore / close)
# --------------------------------------------------------------------------- #
def win_icon(kind: str, color: str, size: int = 12) -> QIcon:
    """Small glyphs for the frameless window's min/max/restore/close buttons
    (and dialog close buttons)."""
    return QIcon(_win_icon(kind, color, size, device_pixel_ratio()))


@lru_cache(maxsize=64)
def _win_icon(kind: str, color: str, size: int, _dpr: float) -> QIcon:
    # Drawn in DEVICE pixels (the DPR is attached afterwards). The
    # axis-aligned min/max/restore glyphs are filled pixel rects with no
    # antialiasing — crisp, fully opaque 1px lines at 100/125% (2px from
    # 150%) instead of grey 2px smears at fractional coordinates. Only the
    # diagonal close X keeps antialiasing.
    n = max(1, round(size * _dpr))
    pm = QPixmap(n, n)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    c = QColor(color)
    lw = max(1, round(_dpr))

    def frame(x: int, y: int, side: int) -> None:
        p.fillRect(QRect(x, y, side, lw), c)
        p.fillRect(QRect(x, y + side - lw, side, lw), c)
        p.fillRect(QRect(x, y, lw, side), c)
        p.fillRect(QRect(x + side - lw, y, lw, side), c)

    if kind == "min":
        w = round(0.6 * n)
        p.fillRect(QRect((n - w) // 2, (n - lw) // 2, w, lw), c)
    elif kind == "max":
        side = round(0.56 * n)
        frame((n - side) // 2, (n - side) // 2, side)
    elif kind == "restore":
        side = round(0.48 * n)
        off = max(2, round(0.16 * n))
        x0 = (n - side - off) // 2
        frame(x0 + off, x0, side)  # back window (top-right)...
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
        p.fillRect(QRect(x0, x0 + off, side, side), Qt.GlobalColor.transparent)
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        frame(x0, x0 + off, side)  # ...occluded by the front one
    elif kind == "close":
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(c)
        pen.setWidthF(1.3 * _dpr)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        a, b = 0.24 * n, 0.76 * n
        p.drawLine(QPointF(a, a), QPointF(b, b))
        p.drawLine(QPointF(b, a), QPointF(a, b))
    p.end()
    pm.setDevicePixelRatio(_dpr)
    return _icon(pm)


# --------------------------------------------------------------------------- #
# Logo tone: tint tiles / the hero from the logo itself (V4/V5/V12)
# --------------------------------------------------------------------------- #
_TONE_CACHE: OrderedDict = OrderedDict()
_TONE_CACHE_MAX = 1024
_TONE_LOCK = threading.Lock()
_TONE_SIDE = 16
_TONE_MIN_ALPHA = 77  # 0.3 * 255: ignore soft edges / transparent padding


def image_tone(image: QPixmap | QImage) -> tuple[QColor, float]:
    """``(dominant colour, luma 0..1)`` of a logo / poster.

    Sampled on a 16x16 smooth downscale, ignoring pixels under 30% alpha.
    The colour is the saturation-weighted mean (a white wordmark on a red
    badge reads red), falling back to the plain mean for greyscale art; luma
    is the mean Rec.709 luma of the same pixels (0 black .. 1 white). Fully
    transparent art gives ``(QColor(theme.RAISED), 0.5)``.

    Memoised by ``cacheKey()`` (bounded LRU, thread-safe), so calling it from
    every paintEvent is fine. A QImage may be passed from a worker thread
    (e.g. right after decoding, next to the pixmap's url); a QPixmap only on
    the GUI thread. Typical use: wash a logo tile with
    ``QColor.fromHslF(c.hslHueF(), min(c.hslSaturationF(), .62), .30)`` and
    put a light plate behind the logo when ``logo_plate_needed(luma)``."""
    key = image.cacheKey()
    with _TONE_LOCK:
        hit = _TONE_CACHE.get(key)
        if hit is not None:
            _TONE_CACHE.move_to_end(key)
            return QColor(hit[0]), hit[1]
    tone = _measure_tone(image.toImage() if isinstance(image, QPixmap) else image)
    with _TONE_LOCK:
        _TONE_CACHE[key] = tone
        while len(_TONE_CACHE) > _TONE_CACHE_MAX:
            _TONE_CACHE.popitem(last=False)
    return QColor(tone[0]), tone[1]


def _measure_tone(img: QImage) -> tuple[QColor, float]:
    if img.isNull():
        return QColor(theme.RAISED), 0.5
    small = (
        img.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
        .scaled(_TONE_SIDE, _TONE_SIDE, Qt.AspectRatioMode.IgnoreAspectRatio,
                Qt.TransformationMode.SmoothTransformation)
        .convertToFormat(QImage.Format.Format_ARGB32)
    )
    raw = bytes(small.constBits())
    bpl = small.bytesPerLine()
    sw = sr = sg = sb = 0.0  # saturation-weighted sums
    aw = ar = ag = ab = 0.0  # alpha-weighted sums
    luma = 0.0
    for y in range(small.height()):
        row = y * bpl
        for x in range(small.width()):
            i = row + x * 4
            b, g, r, a = raw[i], raw[i + 1], raw[i + 2], raw[i + 3]  # little-endian ARGB32
            if a < _TONE_MIN_ALPHA:
                continue
            wa = a / 255.0
            hi, lo = max(r, g, b), min(r, g, b)
            ws = wa * (hi - lo) / 255.0
            sw += ws
            sr += r * ws
            sg += g * ws
            sb += b * ws
            aw += wa
            ar += r * wa
            ag += g * wa
            ab += b * wa
            luma += wa * (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255.0
    if aw <= 0.0:
        return QColor(theme.RAISED), 0.5
    if sw >= 0.05 * aw:  # enough colour to call it a hue
        color = QColor(round(sr / sw), round(sg / sw), round(sb / sw))
    else:
        color = QColor(round(ar / aw), round(ag / aw), round(ab / aw))
    return color, max(0.0, min(1.0, luma / aw))


def logo_plate_needed(luma: float) -> bool:
    """True when a logo is too dark to read on the app's dark tiles (mean
    luma < 0.25, e.g. a black news wordmark): paint it on a light plate
    (TEXT_HI at ~92%, radius ~9) instead of straight onto RAISED/CARD."""
    return luma < 0.25


_LOGO_TILES: OrderedDict = OrderedDict()
_LOGO_TILES_MAX = 400


def logo_tile(logo: QPixmap, edge: int, radius: float, inset: int = 4) -> QPixmap:
    """A real channel logo as a small rounded ``edge`` px tile — the ONE
    look for every logo slot (Live list rows, Search rows, the Guide's
    channel column, the now-playing card): the logo fitted whole inside an
    ``inset`` margin on a ``RAISED`` tile, or on a light ``TEXT_HI`` plate
    when it is too dark to read there (``logo_plate_needed``). Rendered at
    the screen's pixel ratio and cached per (logo, size), so painting it is
    a single blit. GUI thread only (QPixmap)."""
    dpr = device_pixel_ratio()
    key = (logo.cacheKey(), edge, radius, inset, dpr, theme.RAISED, theme.TEXT_HI)
    tile = _LOGO_TILES.get(key)
    if tile is not None:
        _LOGO_TILES.move_to_end(key)
        return tile
    tile = QPixmap(round(edge * dpr), round(edge * dpr))
    tile.setDevicePixelRatio(dpr)
    tile.fill(Qt.GlobalColor.transparent)
    p = QPainter(tile)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    box = QRectF(0, 0, edge, edge)
    _color, luma = image_tone(logo)
    back = QColor(theme.TEXT_HI)
    if logo_plate_needed(luma):
        back.setAlpha(235)
    else:
        back = QColor(theme.RAISED)
    path = QPainterPath()
    path.addRoundedRect(box, radius, radius)
    p.fillPath(path, back)
    inner = box.adjusted(inset, inset, -inset, -inset)
    size = logo.size().scaled(inner.size().toSize(), Qt.AspectRatioMode.KeepAspectRatio)
    if not size.isEmpty():
        scaled = logo.scaled(
            round(size.width() * dpr), round(size.height() * dpr),
            Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation,
        )
        target = QRectF(inner.center().x() - size.width() / 2,
                        inner.center().y() - size.height() / 2, size.width(), size.height())
        p.setClipPath(path)
        p.drawPixmap(target, scaled, QRectF(scaled.rect()))
    p.end()
    _LOGO_TILES[key] = tile
    while len(_LOGO_TILES) > _LOGO_TILES_MAX:
        _LOGO_TILES.popitem(last=False)
    return tile


# --------------------------------------------------------------------------- #
# "Gradient block + call-sign initials" placeholder (used wherever a real logo
# is missing — channel tiles, hero, now-playing card, VOD/series posters).
# --------------------------------------------------------------------------- #
def paint_hue_block(
    painter: QPainter, fill: QRectF, text_rect: QRectF, hue: int, text: str, font_px: int
) -> None:
    """Fill ``fill`` with a vivid per-name gradient and centre ``text`` in
    ``text_rect`` — never a fake logo (see DESIGN.md)."""
    grad = QLinearGradient(fill.topLeft(), fill.bottomRight())
    grad.setColorAt(0.0, QColor.fromHsl(hue, 150, 92))
    grad.setColorAt(1.0, QColor.fromHsl(hue, 140, 46))
    painter.fillRect(fill, QBrush(grad))
    ink = QColor(theme.WHITE)
    ink.setAlpha(235)
    painter.setPen(ink)
    font = QFont(theme.UI_FONT)
    font.setPixelSize(max(1, int(round(font_px))))  # pixels, like the QSS
    font.setWeight(QFont.Weight.Bold)
    painter.setFont(font)
    painter.drawText(text_rect, int(Qt.AlignmentFlag.AlignCenter), text)


def placeholder_pixmap(
    name: str, size: QSize, radius: int = 12, font_px: int = 22
) -> QPixmap:
    """A rounded gradient-block + initials pixmap for ``name`` (rendered at
    the screen's devicePixelRatio; logical size == ``size``)."""
    w, h = size.width(), size.height()
    if w * h <= 96 * 96:  # logos/avatars repeat per row — cache the small ones
        return QPixmap(_small_placeholder(name, w, h, radius, font_px, device_pixel_ratio()))
    return _render_placeholder(name, w, h, radius, font_px)


@lru_cache(maxsize=1024)
def _small_placeholder(
    name: str, w: int, h: int, radius: int, font_px: int, _dpr: float
) -> QPixmap:
    return _render_placeholder(name, w, h, radius, font_px)


def _render_placeholder(name: str, w: int, h: int, radius: int, font_px: int) -> QPixmap:
    size = QSize(w, h)
    pm = _hidpi(w, h)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    rect = QRectF(0, 0, size.width(), size.height())
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    p.setClipPath(path)
    paint_hue_block(p, rect, rect, hue_for(name), initials(name), font_px)
    p.end()
    return pm


def app_mark(size: int) -> QPixmap:
    """The app's logo mark (violet rounded square + play + live dot) at
    ``size`` logical px — the bundled ``resources/app.png``, or a drawn
    stand-in if it's missing."""
    import os

    dpr = device_pixel_ratio()
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "resources", "app.png")
    src = QPixmap(path)
    if not src.isNull():
        pm = src.scaled(round(size * dpr), round(size * dpr), Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation)
        pm.setDevicePixelRatio(dpr)
        return pm
    pm = _hidpi(size, size)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    grad = QLinearGradient(0, 0, size, size)
    grad.setColorAt(0.0, QColor(theme.ACCENT_HI))
    grad.setColorAt(1.0, QColor(theme.ACCENT_DEEP))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(grad))
    p.drawRoundedRect(QRectF(0, 0, size, size), size * 0.24, size * 0.24)
    p.setBrush(QColor(theme.WHITE))
    s = size
    p.drawPolygon(QPolygonF([QPointF(s * 0.40, s * 0.28), QPointF(s * 0.40, s * 0.72), QPointF(s * 0.74, s * 0.50)]))
    p.end()
    return pm
