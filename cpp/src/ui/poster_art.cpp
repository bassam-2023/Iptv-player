#include "ui/poster_art.h"

#include "ui/pyrandom.h"
#include "ui/textfmt.h"
#include "ui/theme.h"

#include <QBrush>
#include <QColor>
#include <QFont>
#include <QFontMetricsF>
#include <QLinearGradient>
#include <QPainter>
#include <QPainterPath>
#include <QPen>
#include <QPixmap>
#include <QPixmapCache>
#include <QPolygonF>
#include <QRadialGradient>
#include <QTransform>
#include <QWidget>

#include <cmath>
#include <utility>
#include <vector>

namespace poster_art {

namespace {

constexpr int kMotifs = 7;

uint32_t seedOf(const QString &name)
{
    const QString cleaned = textfmt::cleanName(name);
    const QList<uint> points = textfmt::casefold(cleaned.isEmpty() ? name : cleaned).toUcs4();
    uint32_t acc = 2166136261u;
    for (uint c : points)
        acc = (acc ^ c) * 16777619u;
    return acc;
}

QColor shift(const char *hex, int deg, int alpha = 255)
{
    QColor c{QString::fromLatin1(hex)};
    if (deg) {
        int h = 0;
        int s = 0;
        int l = 0;
        c.getHsl(&h, &s, &l);
        if (h >= 0)
            c = QColor::fromHsl(((h + deg) % 360 + 360) % 360, s, l);
    }
    c.setAlpha(alpha);
    return c;
}

using Stops = std::vector<std::pair<double, const char *>>;

void vgrad(QPainter *p, const QRectF &rect, const Stops &stops, int deg)
{
    QLinearGradient g(rect.topLeft(), rect.bottomLeft());
    for (const auto &[pos, col] : stops)
        g.setColorAt(pos, shift(col, deg));
    p->fillRect(rect, QBrush(g));
}

void glow(QPainter *p, const QPointF &c, double r, const QColor &color)
{
    QRadialGradient g(c, r);
    QColor c1(color);
    c1.setAlpha(0);
    g.setColorAt(0.0, color);
    g.setColorAt(1.0, c1);
    p->setPen(Qt::NoPen);
    p->setBrush(QBrush(g));
    p->drawEllipse(c, r, r);
}

// A perspective floor grid from horizon down to the rect's bottom.
void grid(QPainter *p, const QRectF &rect, double horizon, const QColor &color, double k)
{
    p->save();
    // IntersectClip: keep the caller's rounded clip. A plain setClipRect replaces it and the grid bleeds square into the
    // card's corners.
    p->setClipRect(QRectF(rect.left(), horizon, rect.width(), rect.bottom() - horizon), Qt::IntersectClip);
    p->setPen(QPen(color, qMax(1.0, 1.1 * k)));
    const double vx = rect.center().x();
    const double depth = rect.bottom() - horizon;
    // Horizontal rungs, bunching toward the horizon. The 8th would sit on the bottom edge and read as a hard line along
    // the card's border, so stop one short.
    for (int i = 1; i < 8; ++i) {
        const double y = horizon + depth * std::pow(i / 8.0, 1.9);
        p->drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y));
    }
    const double span = rect.width() * 1.6;
    for (int i = -7; i < 8; ++i) {
        const double x = vx + span * i / 7;
        p->drawLine(QPointF(vx + (x - vx) * 0.08, horizon), QPointF(x, rect.bottom()));
    }
    p->restore();
}

QPolygonF ridge(const QRectF &rect, double top, double amp, PyRandom &rnd, int steps = 7)
{
    QPolygonF pts;
    pts << QPointF(rect.left() - 2, rect.bottom() + 2);
    for (int i = 0; i <= steps; ++i)
        pts << QPointF(rect.left() + rect.width() * i / steps, top + amp * rnd.random());
    pts << QPointF(rect.right() + 2, rect.bottom() + 2);
    return pts;
}

// Each motif paints the full background and its shapes. v in [0, 1) is its one seed-derived composition knob.
void synthSun(QPainter *p, const QRectF &r, double k, int deg, PyRandom &, double v)
{
    vgrad(p, r, {{0, "#2A0B4D"}, {0.58, "#B1307A"}, {1, "#FF9A62"}}, deg);
    const QPointF c(r.center().x() + r.width() * 0.24 * (v - 0.5), r.top() + r.height() * 0.34);
    const double rad = qMin(r.width() * 0.3, r.height() * 0.22);
    glow(p, c, rad * 2.1, shift("#FF6FA8", deg, 90));
    QPainterPath sun;
    sun.addEllipse(c, rad, rad);
    QPainterPath cut;
    double y = c.y() + rad * 0.05;
    double gap = 2.0 * k;
    while (y < c.y() + rad) {
        cut.addRect(QRectF(c.x() - rad, y, rad * 2, gap));
        y += gap + 7 * k;
        gap += 0.6 * k;
    }
    QLinearGradient g(c.x(), c.y() - rad, c.x(), c.y() + rad);
    g.setColorAt(0, shift("#FFE29A", deg));
    g.setColorAt(1, shift("#FF5C8A", deg));
    p->fillPath(sun.subtracted(cut), QBrush(g));
    grid(p, r, r.top() + r.height() * 0.6, shift("#FF78DC", deg, 120), k);
}

void planet(QPainter *p, const QRectF &r, double k, int deg, PyRandom &rnd, double v)
{
    QRadialGradient g(QPointF(r.center().x(), r.top() + r.height() * 0.3), qMax(r.width(), r.height()) * 0.8);
    g.setColorAt(0, shift("#1D2C6B", deg));
    g.setColorAt(1, shift("#060918", deg));
    p->fillRect(r, QBrush(g));
    p->setPen(Qt::NoPen);
    const int stars = static_cast<int>(26 * qMax(1.0, r.width() * r.height() / (170.0 * 240.0)));
    for (int i = 0; i < stars; ++i) {
        const int a = 60 + static_cast<int>(160 * rnd.random());
        p->setBrush(QColor(255, 255, 255, a));
        const double s = (0.8 + rnd.random() * 1.3) * k;
        const double x = r.left() + rnd.random() * r.width();
        const double y = r.top() + rnd.random() * r.height() * 0.8;
        p->drawEllipse(QPointF(x, y), s, s);
    }
    const QPointF c(r.center().x() + r.width() * 0.28 * (v - 0.5), r.top() + r.height() * 0.32);
    const double rad = qMin(r.width() * 0.22, r.height() * 0.16);
    glow(p, c, rad * 2.4, shift("#4A6BFF", deg, 70));
    QRadialGradient pg(QPointF(c.x() - rad * 0.35, c.y() - rad * 0.4), rad * 1.4);
    pg.setColorAt(0, shift("#A7C4FF", deg));
    pg.setColorAt(0.6, shift("#3A55C9", deg));
    pg.setColorAt(1, shift("#101A4A", deg));
    p->setBrush(QBrush(pg));
    p->drawEllipse(c, rad, rad);
    p->save();
    p->translate(c);
    p->rotate(-14);
    p->setPen(QPen(shift("#BED2FF", deg, 200), qMax(1.2, 2 * k)));
    p->setBrush(Qt::NoBrush);
    p->drawEllipse(QPointF(0, 0), rad * 1.85, rad * 0.32);
    p->restore();
}

void sunset(QPainter *p, const QRectF &r, double, int deg, PyRandom &rnd, double v)
{
    vgrad(p, r, {{0, "#FF7A3D"}, {0.6, "#D6344A"}, {1, "#5A1033"}}, deg);
    const QPointF c(r.center().x() + r.width() * 0.36 * (v - 0.5), r.top() + r.height() * 0.3);
    const double rad = qMin(r.width() * 0.27, r.height() * 0.2);
    glow(p, c, rad * 2.2, QColor(255, 240, 210, 150));
    p->setBrush(QColor(QStringLiteral("#FFF3E0")));
    p->drawEllipse(c, rad, rad);
    p->setBrush(shift("#3A0A24", deg));
    p->drawPolygon(ridge(r, r.top() + r.height() * 0.5, r.height() * 0.12, rnd));
}

void spike(QPainter *p, const QRectF &r, double k, int deg, PyRandom &, double v)
{
    QLinearGradient g(r.topLeft(), r.bottomRight());
    g.setColorAt(0, shift("#0E4F5C", deg));
    g.setColorAt(0.6, shift("#0A2233", deg));
    g.setColorAt(1, shift("#05101A", deg));
    p->fillRect(r, QBrush(g));
    p->save();
    p->setClipRect(r, Qt::IntersectClip);  // never widen the caller's clip
    p->setPen(QPen(shift("#50E6FF", deg, 70), qMax(1.0, 1.6 * k)));
    p->translate(r.center());
    p->rotate(35);
    const double span = r.width() + r.height();
    for (double x = -span; x < span; x += 20 * k)
        p->drawLine(QPointF(x, -span), QPointF(x, span));
    p->restore();
    const double cx = r.center().x() + r.width() * 0.24 * (v - 0.5);
    const double top = r.top() + r.height() * 0.14;
    const double bot = r.top() + r.height() * 0.78;
    const double half = qMin(r.width() * 0.18, r.height() * 0.13);
    QLinearGradient sg(cx, top, cx, bot);
    sg.setColorAt(0, shift("#BFF6FF", deg));
    sg.setColorAt(1, shift("#2BB3D1", deg));
    glow(p, QPointF(cx, (top + bot) / 2), half * 3.2, shift("#2BD1FF", deg, 60));
    p->setBrush(QBrush(sg));
    p->drawPolygon(QPolygonF({QPointF(cx, top), QPointF(cx + half, bot), QPointF(cx, bot - (bot - top) * 0.2), QPointF(cx - half, bot)}));
}

void moons(QPainter *p, const QRectF &r, double, int deg, PyRandom &, double v)
{
    vgrad(p, r, {{0, "#FFB3C7"}, {0.55, "#C86DD7"}, {1, "#4B2A8A"}}, deg);
    const double rad = qMin(r.width() * 0.23, r.height() * 0.16);
    const QPointF c1(r.center().x() - rad * 0.45 + r.width() * 0.24 * (v - 0.5), r.top() + r.height() * 0.3);
    const QPointF c2(c1.x() + rad * 1.05, c1.y() + rad * 0.85);
    glow(p, c1, rad * 2.2, QColor(255, 255, 255, 90));
    p->setBrush(QColor(255, 246, 251, 242));
    p->drawEllipse(c1, rad, rad);
    p->setBrush(QColor(255, 255, 255, 140));
    p->drawEllipse(c2, rad * 0.8, rad * 0.8);
}

void neonGrid(QPainter *p, const QRectF &r, double k, int deg, PyRandom &, double v)
{
    vgrad(p, r, {{0, "#03150F"}, {1, "#062A1D"}}, deg);
    grid(p, r, r.top() + r.height() * (0.39 + 0.12 * v), shift("#36FFAA", deg, 95), k);
    const QPointF c(r.center().x(), r.top() + r.height() * 0.28);
    const double rad = qMin(r.width() * 0.24, r.height() * 0.17);
    glow(p, c, rad * 2.0, shift("#1FFFA0", deg, 80));
    p->setPen(QPen(shift("#5DFFC0", deg), qMax(1.6, 3 * k)));
    p->setBrush(Qt::NoBrush);
    p->drawEllipse(c, rad, rad);
    p->setPen(Qt::NoPen);
}

void aurora(QPainter *p, const QRectF &r, double k, int deg, PyRandom &rnd, double v)
{
    vgrad(p, r, {{0, "#050A1C"}, {1, "#0B1E3A"}}, deg);
    const char *const colors[] = {"#3CFFB4", "#7C8CFF", "#9A6EFF"};
    for (int i = 0; i < 3; ++i) {
        const QPointF c(r.left() + r.width() * (0.25 + 0.28 * i), r.top() + r.height() * (0.3 - 0.05 * i + 0.04 * rnd.random()));
        QRadialGradient g(c, r.width() * 0.55);
        g.setColorAt(0, shift(colors[i], deg, 150));
        g.setColorAt(1, shift(colors[i], deg, 0));
        p->save();
        p->translate(c);
        p->scale(1.0, 0.42);
        p->translate(-c);
        p->setBrush(QBrush(g));
        p->drawEllipse(c, r.width() * 0.55, r.width() * 0.55);
        p->restore();
    }
    p->setPen(Qt::NoPen);
    for (int i = 0; i < 18; ++i) {
        p->setBrush(QColor(255, 255, 255, 50 + static_cast<int>(120 * rnd.random())));
        const double s = (0.7 + rnd.random()) * k;
        const double x = r.left() + rnd.random() * r.width();
        const double y = r.top() + rnd.random() * r.height() * 0.55;
        p->drawEllipse(QPointF(x, y), s, s);
    }
    p->setBrush(QColor(QStringLiteral("#02050D")));
    p->drawPolygon(ridge(r, r.top() + r.height() * (0.61 + 0.10 * v), r.height() * 0.12, rnd, 6));
}

using Motif = void (*)(QPainter *, const QRectF &, double, int, PyRandom &, double);
const Motif kMotifTable[kMotifs] = {synthSun, planet, sunset, spike, moons, neonGrid, aurora};

void paintArt(QPainter *p, const QRectF &rect, const QString &name, bool showTitle)
{
    const uint32_t seed = seedOf(name);
    PyRandom rnd(seed);
    // Three independent slices of the name's hash: 7 x 13 palettes, then a continuous layout nudge, so same-motif
    // neighbours still differ.
    const int motif = static_cast<int>(seed % kMotifs);
    const int deg = (static_cast<int>((seed >> 11) % 13) - 6) * 9;  // -54..+54 in 9 degree steps
    const double v = ((seed >> 19) & 0xFF) / 256.0;
    const double k = qMax(0.5, rect.width() / 170.0);
    p->save();
    p->setRenderHint(QPainter::Antialiasing, true);
    p->setClipRect(rect, Qt::IntersectClip);
    p->setPen(Qt::NoPen);
    kMotifTable[motif](p, rect, k, deg, rnd, v);
    p->setPen(Qt::NoPen);
    // The bottom shade the title and the card's rating row sit on.
    QLinearGradient sh(0, rect.bottom() - rect.height() * 0.55, 0, rect.bottom());
    sh.setColorAt(0, QColor(6, 7, 13, 0));
    sh.setColorAt(1, QColor(6, 7, 13, 222));
    p->fillRect(QRectF(rect.left(), rect.bottom() - rect.height() * 0.55, rect.width(), rect.height() * 0.55), QBrush(sh));
    if (showTitle && rect.width() >= 60) {
        const QString cleaned = textfmt::cleanName(name);
        const QString title = cleaned.isEmpty() ? name : cleaned;
        QFont font(theme::UI_FONT);
        font.setWeight(QFont::ExtraBold);
        font.setPixelSize(qMax(11, static_cast<int>(std::lrint(21 * k))));
        font.setLetterSpacing(QFont::AbsoluteSpacing, -0.4 * k);
        p->setFont(font);
        const double pad = 13 * k;
        QRectF box(rect.left() + pad, rect.top(), rect.width() - pad * 2, rect.bottom() - 32 * k - rect.top());
        // A shadow pass then ink, bottom-aligned, wrapped to at most about 3 lines.
        const int flags = Qt::AlignLeft | Qt::AlignBottom | Qt::TextWordWrap;
        const double linesHeight = p->fontMetrics().lineSpacing() * 3;
        box.setTop(qMax(box.top(), box.bottom() - linesHeight));
        p->setPen(QColor(0, 0, 0, 110));
        p->drawText(box.translated(0, 1.5 * k), flags, title);
        p->setPen(QColor(theme::WHITE));
        p->drawText(box, flags, title);
    }
    p->restore();
}

// The art as a cached device-pixel pixmap, when p paints straight onto a widget at an integer size with a translate-only
// transform. Null when caching would be wrong or pointless.
QPixmap widgetCachePixmap(QPainter *p, const QRectF &rect, const QString &name, bool showTitle)
{
    auto *widget = dynamic_cast<QWidget *>(p->device());
    if (!widget || p->transform().type() > QTransform::TxTranslate)
        return {};
    const double w = rect.width();
    const double h = rect.height();
    if (w < 1 || h < 1 || std::abs(w - std::round(w)) > 0.01 || std::abs(h - std::round(h)) > 0.01)
        return {};
    static bool ready = false;
    if (!ready) {
        if (QPixmapCache::cacheLimit() < 32 * 1024)
            QPixmapCache::setCacheLimit(32 * 1024);
        ready = true;
    }
    qreal dpr = widget->devicePixelRatioF();
    if (dpr <= 0)
        dpr = 1.0;
    const int iw = static_cast<int>(std::lrint(w));
    const int ih = static_cast<int>(std::lrint(h));
    const QString key = QStringLiteral("poster_art:%1:%2x%3@%4:").arg(QString::number(showTitle ? 1 : 0), QString::number(iw), QString::number(ih), QString::number(dpr)) + name;
    QPixmap pm;
    if (!QPixmapCache::find(key, &pm) || pm.isNull()) {
        pm = QPixmap(qMax(1, static_cast<int>(std::lrint(iw * dpr))), qMax(1, static_cast<int>(std::lrint(ih * dpr))));
        pm.setDevicePixelRatio(dpr);
        pm.fill(Qt::transparent);
        QPainter q(&pm);
        paintArt(&q, QRectF(0, 0, iw, ih), name, showTitle);
        q.end();
        QPixmapCache::insert(key, pm);
    }
    return pm;
}

}  // namespace

void paintPosterArt(QPainter *painter, const QRectF &rect, const QString &name, bool showTitle)
{
    const QPixmap pm = widgetCachePixmap(painter, rect, name, showTitle);
    if (!pm.isNull()) {
        painter->drawPixmap(rect, pm, QRectF(0, 0, pm.width(), pm.height()));
        return;
    }
    paintArt(painter, rect, name, showTitle);
}

int motifIndex(const QString &name)
{
    return static_cast<int>(seedOf(name) % kMotifs);
}

}  // namespace poster_art
