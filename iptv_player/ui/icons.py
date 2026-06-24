"""Tiny programmatic line icons (no asset files) for list items.

Drawn with QPainter so they're crisp, theme-tinted, and dependency-free.
"""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap, QPolygonF

_DEFAULT = "#8a99b3"


def _canvas(size: int) -> tuple[QPixmap, QPainter]:
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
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


def favorite_icon(color: str = "#ffcf4d", size: int = 32) -> QIcon:
    """A filled five-point star for the Favorites category."""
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
