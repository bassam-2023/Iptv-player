"""Generative fallback poster art (when a title ships no cover).

Seven abstract motifs — synthwave sun, ringed planet, sunset ridge, neon
spike, twin moons, neon grid, aurora — each with its own palette. A title
hashes to a stable (motif, hue shift, composition) triple: 7 motifs x 13 hue
shifts (-54..+54 deg in 9 deg steps) = 91 palettes, plus one per-motif
composition parameter (sun / planet / spike position, horizon height...), so
the same film always gets the same art and neighbours — even same-motif
siblings like "X 1 4K" / "X 2 4K" — differ. The art is purely abstract
(shapes, gradients, the title set in type) — it never imitates a real cover.

``paint_poster_art(p, rect, name)`` paints into ``rect`` (any aspect ratio;
geometry scales from a 170 px-wide reference poster). The caller clips to its
rounded shape; the art only ever INTERSECTS that clip. Painting straight onto
a widget (a tile's paintEvent) goes through a small QPixmapCache keyed by
(name, size, dpr, title), since the art is a pure function of those inputs.
"""

from __future__ import annotations

import random
from functools import lru_cache

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPixmapCache,
    QPolygonF,
    QRadialGradient,
    QTransform,
)
from PySide6.QtWidgets import QWidget

from . import theme
from .textfmt import clean_name


def _seed(name: str) -> int:
    base = (clean_name(name) or name).casefold()
    acc = 2166136261
    for ch in base:
        acc = ((acc ^ ord(ch)) * 16777619) & 0xFFFFFFFF
    return acc


def _shift(hex_color: str, deg: int, alpha: int = 255) -> QColor:
    c = QColor(hex_color)
    if deg:
        h, s, l, _ = c.getHsl()
        if h >= 0:
            c = QColor.fromHsl((h + deg) % 360, s, l)
    c.setAlpha(alpha)
    return c


def _vgrad(p: QPainter, rect: QRectF, stops, deg: int) -> None:
    g = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    for pos, col in stops:
        g.setColorAt(pos, _shift(col, deg))
    p.fillRect(rect, QBrush(g))


def _glow(p: QPainter, c: QPointF, r: float, color: QColor) -> None:
    g = QRadialGradient(c, r)
    c0 = QColor(color)
    c1 = QColor(color)
    c1.setAlpha(0)
    g.setColorAt(0.0, c0)
    g.setColorAt(1.0, c1)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(g))
    p.drawEllipse(c, r, r)


def _grid(p: QPainter, rect: QRectF, horizon: float, color: QColor, k: float) -> None:
    """A perspective floor grid from ``horizon`` down to the rect bottom."""
    p.save()
    # IntersectClip: keep the caller's rounded clip (a plain setClipRect
    # REPLACES it and the grid bled square into the card's corners).
    p.setClipRect(QRectF(rect.left(), horizon, rect.width(), rect.bottom() - horizon),
                  Qt.ClipOperation.IntersectClip)
    pen = QPen(color, max(1.0, 1.1 * k))
    p.setPen(pen)
    vx = rect.center().x()
    depth = rect.bottom() - horizon
    # Horizontal rungs, bunching toward the horizon. The 8th rung would sit
    # exactly on rect.bottom() and read as a hard line along the card's
    # bottom border, so stop one short.
    for i in range(1, 8):
        y = horizon + depth * (i / 8) ** 1.9
        p.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
    span = rect.width() * 1.6
    for i in range(-7, 8):
        x = vx + span * i / 7
        p.drawLine(QPointF(vx + (x - vx) * 0.08, horizon), QPointF(x, rect.bottom()))
    p.restore()


def _ridge(rect: QRectF, top: float, amp: float, rnd: random.Random, steps: int = 7) -> QPolygonF:
    pts = [QPointF(rect.left() - 2, rect.bottom() + 2)]
    for i in range(steps + 1):
        x = rect.left() + rect.width() * i / steps
        y = top + amp * rnd.random()
        pts.append(QPointF(x, y))
    pts.append(QPointF(rect.right() + 2, rect.bottom() + 2))
    return QPolygonF(pts)


# --------------------------------------------------------------------------- #
# Motifs — each paints the full background + its shapes.
# --------------------------------------------------------------------------- #
# Each motif takes ``v`` in [0, 1): its one seed-derived composition knob.
def _synth_sun(p, r, k, deg, rnd, v):
    _vgrad(p, r, [(0, "#2A0B4D"), (0.58, "#B1307A"), (1, "#FF9A62")], deg)
    c = QPointF(r.center().x() + r.width() * 0.24 * (v - 0.5), r.top() + r.height() * 0.34)
    rad = min(r.width() * 0.3, r.height() * 0.22)
    _glow(p, c, rad * 2.1, _shift("#FF6FA8", deg, 90))
    sun = QPainterPath()
    sun.addEllipse(c, rad, rad)
    cut = QPainterPath()
    y, gap = c.y() + rad * 0.05, 2.0 * k
    while y < c.y() + rad:
        cut.addRect(QRectF(c.x() - rad, y, rad * 2, gap))
        y += gap + 7 * k
        gap += 0.6 * k
    g = QLinearGradient(c.x(), c.y() - rad, c.x(), c.y() + rad)
    g.setColorAt(0, _shift("#FFE29A", deg))
    g.setColorAt(1, _shift("#FF5C8A", deg))
    p.fillPath(sun.subtracted(cut), QBrush(g))
    _grid(p, r, r.top() + r.height() * 0.6, _shift("#FF78DC", deg, 120), k)


def _planet(p, r, k, deg, rnd, v):
    g = QRadialGradient(QPointF(r.center().x(), r.top() + r.height() * 0.3), max(r.width(), r.height()) * 0.8)
    g.setColorAt(0, _shift("#1D2C6B", deg))
    g.setColorAt(1, _shift("#060918", deg))
    p.fillRect(r, QBrush(g))
    p.setPen(Qt.PenStyle.NoPen)
    for _ in range(int(26 * max(1.0, r.width() * r.height() / (170 * 240)))):
        a = 60 + int(160 * rnd.random())
        p.setBrush(QColor(255, 255, 255, a))
        s = (0.8 + rnd.random() * 1.3) * k
        p.drawEllipse(QPointF(r.left() + rnd.random() * r.width(), r.top() + rnd.random() * r.height() * 0.8), s, s)
    c = QPointF(r.center().x() + r.width() * 0.28 * (v - 0.5), r.top() + r.height() * 0.32)
    rad = min(r.width() * 0.22, r.height() * 0.16)
    _glow(p, c, rad * 2.4, _shift("#4A6BFF", deg, 70))
    pg = QRadialGradient(QPointF(c.x() - rad * 0.35, c.y() - rad * 0.4), rad * 1.4)
    pg.setColorAt(0, _shift("#A7C4FF", deg))
    pg.setColorAt(0.6, _shift("#3A55C9", deg))
    pg.setColorAt(1, _shift("#101A4A", deg))
    p.setBrush(QBrush(pg))
    p.drawEllipse(c, rad, rad)
    p.save()
    p.translate(c)
    p.rotate(-14)
    p.setPen(QPen(_shift("#BED2FF", deg, 200), max(1.2, 2 * k)))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(QPointF(0, 0), rad * 1.85, rad * 0.32)
    p.restore()


def _sunset(p, r, k, deg, rnd, v):
    _vgrad(p, r, [(0, "#FF7A3D"), (0.6, "#D6344A"), (1, "#5A1033")], deg)
    c = QPointF(r.center().x() + r.width() * 0.36 * (v - 0.5), r.top() + r.height() * 0.3)
    rad = min(r.width() * 0.27, r.height() * 0.2)
    _glow(p, c, rad * 2.2, QColor(255, 240, 210, 150))
    p.setBrush(QColor("#FFF3E0"))
    p.drawEllipse(c, rad, rad)
    p.setBrush(_shift("#3A0A24", deg))
    p.drawPolygon(_ridge(r, r.top() + r.height() * 0.5, r.height() * 0.12, rnd))


def _spike(p, r, k, deg, rnd, v):
    g = QLinearGradient(r.topLeft(), r.bottomRight())
    g.setColorAt(0, _shift("#0E4F5C", deg))
    g.setColorAt(0.6, _shift("#0A2233", deg))
    g.setColorAt(1, _shift("#05101A", deg))
    p.fillRect(r, QBrush(g))
    p.save()
    p.setClipRect(r, Qt.ClipOperation.IntersectClip)  # never widen the caller's clip
    p.setPen(QPen(_shift("#50E6FF", deg, 70), max(1.0, 1.6 * k)))
    p.translate(r.center())
    p.rotate(35)
    span = r.width() + r.height()
    x = -span
    while x < span:
        p.drawLine(QPointF(x, -span), QPointF(x, span))
        x += 20 * k
    p.restore()
    cx = r.center().x() + r.width() * 0.24 * (v - 0.5)
    top, bot = r.top() + r.height() * 0.14, r.top() + r.height() * 0.78
    half = min(r.width() * 0.18, r.height() * 0.13)
    sg = QLinearGradient(cx, top, cx, bot)
    sg.setColorAt(0, _shift("#BFF6FF", deg))
    sg.setColorAt(1, _shift("#2BB3D1", deg))
    _glow(p, QPointF(cx, (top + bot) / 2), half * 3.2, _shift("#2BD1FF", deg, 60))
    p.setBrush(QBrush(sg))
    p.drawPolygon(QPolygonF([QPointF(cx, top), QPointF(cx + half, bot), QPointF(cx, bot - (bot - top) * 0.2),
                             QPointF(cx - half, bot)]))


def _moons(p, r, k, deg, rnd, v):
    _vgrad(p, r, [(0, "#FFB3C7"), (0.55, "#C86DD7"), (1, "#4B2A8A")], deg)
    rad = min(r.width() * 0.23, r.height() * 0.16)
    c1 = QPointF(r.center().x() - rad * 0.45 + r.width() * 0.24 * (v - 0.5), r.top() + r.height() * 0.3)
    c2 = QPointF(c1.x() + rad * 1.05, c1.y() + rad * 0.85)
    _glow(p, c1, rad * 2.2, QColor(255, 255, 255, 90))
    p.setBrush(QColor(255, 246, 251, 242))
    p.drawEllipse(c1, rad, rad)
    p.setBrush(QColor(255, 255, 255, 140))
    p.drawEllipse(c2, rad * 0.8, rad * 0.8)


def _neon_grid(p, r, k, deg, rnd, v):
    _vgrad(p, r, [(0, "#03150F"), (1, "#062A1D")], deg)
    _grid(p, r, r.top() + r.height() * (0.39 + 0.12 * v), _shift("#36FFAA", deg, 95), k)
    c = QPointF(r.center().x(), r.top() + r.height() * 0.28)
    rad = min(r.width() * 0.24, r.height() * 0.17)
    _glow(p, c, rad * 2.0, _shift("#1FFFA0", deg, 80))
    p.setPen(QPen(_shift("#5DFFC0", deg), max(1.6, 3 * k)))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(c, rad, rad)
    p.setPen(Qt.PenStyle.NoPen)


def _aurora(p, r, k, deg, rnd, v):
    _vgrad(p, r, [(0, "#050A1C"), (1, "#0B1E3A")], deg)
    for i, col in enumerate(("#3CFFB4", "#7C8CFF", "#9A6EFF")):
        c = QPointF(r.left() + r.width() * (0.25 + 0.28 * i), r.top() + r.height() * (0.3 - 0.05 * i + 0.04 * rnd.random()))
        g = QRadialGradient(c, r.width() * 0.55)
        a = _shift(col, deg, 150)
        z = _shift(col, deg, 0)
        g.setColorAt(0, a)
        g.setColorAt(1, z)
        p.save()
        p.translate(c)
        p.scale(1.0, 0.42)
        p.translate(-c)
        p.setBrush(QBrush(g))
        p.drawEllipse(c, r.width() * 0.55, r.width() * 0.55)
        p.restore()
    p.setPen(Qt.PenStyle.NoPen)
    for _ in range(18):
        p.setBrush(QColor(255, 255, 255, 50 + int(120 * rnd.random())))
        s = (0.7 + rnd.random()) * k
        p.drawEllipse(QPointF(r.left() + rnd.random() * r.width(), r.top() + rnd.random() * r.height() * 0.55), s, s)
    p.setBrush(QColor("#02050D"))
    p.drawPolygon(_ridge(r, r.top() + r.height() * (0.61 + 0.10 * v), r.height() * 0.12, rnd, 6))


_MOTIFS = (_synth_sun, _planet, _sunset, _spike, _moons, _neon_grid, _aurora)


def _look(seed: int) -> tuple[int, int, float]:
    """(motif index, hue shift in degrees, composition knob 0..1) — three
    independent slices of the name's hash: 7 x 13 palettes, then a
    continuous layout nudge so same-motif neighbours still differ."""
    motif = seed % len(_MOTIFS)
    deg = ((seed >> 11) % 13 - 6) * 9  # -54..+54 in 9 deg steps
    v = ((seed >> 19) & 0xFF) / 256.0
    return motif, deg, v


# Directly painted art (tiles repainting on hover/focus) is cached here.
_CACHE_PREFIX = "poster_art:"
_CACHE_MIN_KB = 32 * 1024
_cache_ready = False


def _widget_cache_pixmap(p: QPainter, rect: QRectF, name: str, show_title: bool) -> QPixmap | None:
    """The art as a cached device-pixel pixmap when ``p`` paints straight onto
    a widget at an integer size with a translate-only transform; None when
    caching would be wrong or pointless (an offscreen pixmap the caller
    already caches, a scaled/rotated painter, a fractional rect)."""
    global _cache_ready
    if not isinstance(p.device(), QWidget):
        return None
    if p.transform().type().value > QTransform.TransformationType.TxTranslate.value:
        return None
    w, h = rect.width(), rect.height()
    if w < 1 or h < 1 or abs(w - round(w)) > 0.01 or abs(h - round(h)) > 0.01:
        return None
    if not _cache_ready:
        if QPixmapCache.cacheLimit() < _CACHE_MIN_KB:
            QPixmapCache.setCacheLimit(_CACHE_MIN_KB)
        _cache_ready = True
    dpr = p.device().devicePixelRatioF() or 1.0
    w, h = round(w), round(h)
    key = f"{_CACHE_PREFIX}{int(show_title)}:{w}x{h}@{dpr:g}:{name}"
    pm = QPixmapCache.find(key)
    if pm is None or pm.isNull():
        pm = QPixmap(max(1, round(w * dpr)), max(1, round(h * dpr)))
        pm.setDevicePixelRatio(dpr)
        pm.fill(Qt.GlobalColor.transparent)
        q = QPainter(pm)
        _paint_art(q, QRectF(0, 0, w, h), name, show_title)
        q.end()
        QPixmapCache.insert(key, pm)
    return pm


def paint_poster_art(p: QPainter, rect: QRectF, name: str, show_title: bool = True) -> None:
    """Abstract poster art for ``name`` filling ``rect`` (+ the title set in
    type at the bottom-left when ``show_title``). Respects (intersects) the
    painter's current clip — clip to your rounded shape first. A pure
    function of (name, rect size, dpr, show_title)."""
    pm = _widget_cache_pixmap(p, rect, name, show_title)
    if pm is not None:
        p.drawPixmap(QRectF(rect.topLeft(), rect.size()), pm, QRectF(0, 0, pm.width(), pm.height()))
        return
    _paint_art(p, rect, name, show_title)


def _paint_art(p: QPainter, rect: QRectF, name: str, show_title: bool) -> None:
    seed = _seed(name)
    rnd = random.Random(seed)
    mi, deg, v = _look(seed)
    motif = _MOTIFS[mi]
    k = max(0.5, rect.width() / 170.0)
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setClipRect(rect, Qt.ClipOperation.IntersectClip)
    p.setPen(Qt.PenStyle.NoPen)
    motif(p, rect, k, deg, rnd, v)
    p.setPen(Qt.PenStyle.NoPen)
    # Bottom shade the title (and the card's rating row) sit on.
    sh = QLinearGradient(0, rect.bottom() - rect.height() * 0.55, 0, rect.bottom())
    sh.setColorAt(0, QColor(6, 7, 13, 0))
    sh.setColorAt(1, QColor(6, 7, 13, 222))
    p.fillRect(QRectF(rect.left(), rect.bottom() - rect.height() * 0.55, rect.width(), rect.height() * 0.55), QBrush(sh))
    if show_title and rect.width() >= 60:
        title = clean_name(name) or name
        font = QFont(theme.UI_FONT)
        font.setWeight(QFont.Weight.ExtraBold)
        px = max(11, round(21 * k))
        font.setPixelSize(px)
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, -0.4 * k)
        p.setFont(font)
        pad = 13 * k
        box = QRectF(rect.left() + pad, rect.top(), rect.width() - pad * 2, rect.bottom() - 32 * k - rect.top())
        # Shadow pass then ink, bottom-aligned, wrapped to at most ~3 lines.
        flags = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom | Qt.TextFlag.TextWordWrap)
        fm = p.fontMetrics()
        lines_h = fm.lineSpacing() * 3
        box.setTop(max(box.top(), box.bottom() - lines_h))
        p.setPen(QColor(0, 0, 0, 110))
        p.drawText(box.translated(0, 1.5 * k), flags, title)
        p.setPen(QColor(theme.WHITE))
        p.drawText(box, flags, title)
    p.restore()


@lru_cache(maxsize=64)
def poster_pixmap(name: str, width: int = 340, height: int = 480) -> QPixmap:
    """The art for ``name`` as a portrait pixmap — stands in for a missing
    cover wherever code expects poster art (e.g. the featured banner's
    ambient wash + inset poster)."""
    pm = QPixmap(width, height)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    paint_poster_art(p, QRectF(0, 0, width, height), name)
    p.end()
    return pm


def motif_index(name: str) -> int:
    """Which motif ``name`` gets (tests / previews)."""
    return _seed(name) % len(_MOTIFS)


__all__ = ["paint_poster_art", "poster_pixmap", "motif_index"]
