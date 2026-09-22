"""Tiny programmatic line icons (no asset files) for list items.

Drawn with QPainter so they're crisp, theme-tinted, and dependency-free.
Every pixmap is rendered at the screen's devicePixelRatio (see ``_hidpi``), so
glyphs and placeholder art stay sharp at 125/150/200% Windows scaling instead
of being upscaled from a 1x bitmap.
"""

from __future__ import annotations

import math
from functools import lru_cache

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QGuiApplication,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
)

from . import theme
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
    return QIcon(pm)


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
    return QIcon(pm)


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
    return QIcon(pm)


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
    """Return a small outline glyph for a sidebar item by ``kind``."""
    return QIcon(_nav_icon(kind, color, size, device_pixel_ratio()))


@lru_cache(maxsize=512)
def _nav_icon(kind: str, color: str, size: int, _dpr: float) -> QIcon:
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
    return QIcon(pm)


# --------------------------------------------------------------------------- #
# Video OSD control glyphs (filled / stroked, no emoji)
# --------------------------------------------------------------------------- #
def osd_icon(kind: str, color: str | None = None, size: int = 18) -> QIcon:
    """Filled/stroked control glyphs for the video OSD bar (default tint
    ``theme.OSD_TEXT``)."""
    return QIcon(_osd_icon(kind, color or theme.OSD_TEXT, size, device_pixel_ratio()))


@lru_cache(maxsize=256)
def _osd_icon(kind: str, color: str, size: int, _dpr: float) -> QIcon:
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
    return QIcon(pm)


# --------------------------------------------------------------------------- #
# Custom title-bar window-control glyphs (minimize / maximize / restore / close)
# --------------------------------------------------------------------------- #
def win_icon(kind: str, color: str, size: int = 12) -> QIcon:
    """Small glyphs for the frameless window's min/max/close buttons."""
    return QIcon(_win_icon(kind, color, size, device_pixel_ratio()))


@lru_cache(maxsize=64)
def _win_icon(kind: str, color: str, size: int, _dpr: float) -> QIcon:
    pm, p = _canvas(size)
    _stroke(p, color, 1.3)
    s = size
    if kind == "min":
        p.drawLine(QPointF(s * 0.2, s * 0.5), QPointF(s * 0.8, s * 0.5))
    elif kind == "max":
        p.drawRect(QRectF(s * 0.24, s * 0.24, s * 0.52, s * 0.52))
    elif kind == "restore":
        p.drawRect(QRectF(s * 0.2, s * 0.32, s * 0.48, s * 0.48))
        p.drawLine(QPointF(s * 0.32, s * 0.32), QPointF(s * 0.32, s * 0.2))
        p.drawLine(QPointF(s * 0.32, s * 0.2), QPointF(s * 0.8, s * 0.2))
        p.drawLine(QPointF(s * 0.8, s * 0.2), QPointF(s * 0.8, s * 0.68))
        p.drawLine(QPointF(s * 0.8, s * 0.68), QPointF(s * 0.68, s * 0.68))
    elif kind == "close":
        p.drawLine(QPointF(s * 0.24, s * 0.24), QPointF(s * 0.76, s * 0.76))
        p.drawLine(QPointF(s * 0.76, s * 0.24), QPointF(s * 0.24, s * 0.76))
    p.end()
    return QIcon(pm)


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
