#include "ui/ambient.h"

#include "ui/icons.h"
#include "ui/textfmt.h"
#include "ui/theme.h"

#include <QCache>
#include <QEnterEvent>
#include <QHash>
#include <QIcon>
#include <QImage>
#include <QPaintEvent>
#include <QPainter>
#include <QPainterPath>
#include <QRadialGradient>
#include <QSvgRenderer>

#include <algorithm>
#include <array>
#include <cmath>

namespace ambient {

namespace {

#include "ui/ambient_icons.inc"

constexpr int kGlowScale = 4;    // the glow is drawn at a quarter size and smoothed up: it has no detail to lose

QString hex(const QColor &c)
{
    return c.name(QColor::HexRgb);
}

QPixmap renderGlow(const QSize &box, const Glow &glow, const QColor &a, const QColor &b, qreal dpr)
{
    const int sw = std::max(8, box.width() / kGlowScale);
    const int sh = std::max(8, box.height() / kGlowScale);
    QImage small(sw, sh, QImage::Format_ARGB32_Premultiplied);
    small.fill(Qt::black);
    {
        QPainter p(&small);
        p.setRenderHint(QPainter::Antialiasing, true);
        p.setPen(Qt::NoPen);
        // CSS lists the topmost layer first: paint in reverse.
        for (qsizetype i = glow.blobs.size() - 1; i >= 0; --i) {
            const Blob &blob = glow.blobs[i];
            const double rx = blob.rx * sw;
            const double ry = blob.ry * sh;
            if (rx <= 0 || ry <= 0)
                continue;
            QColor c = blob.colour == 0 ? a : b;
            QColor c0 = c;
            c0.setAlphaF(static_cast<float>(blob.alpha));
            QColor c1 = c;
            c1.setAlphaF(0.0f);
            p.save();
            p.translate(blob.x * sw, blob.y * sh);
            p.scale(1.0, ry / rx);
            QRadialGradient g(QPointF(0, 0), rx);
            // Eased stops: a plain linear ramp to zero leaves a visible rim on black.
            for (int s = 0; s <= 8; ++s) {
                const double t = s / 8.0;
                QColor cs = c;
                const double k = 1.0 - t;
                cs.setAlphaF(static_cast<float>(blob.alpha * (k * k * (3 - 2 * k))));
                g.setColorAt(t * blob.stop, cs);
            }
            g.setColorAt(1.0, c1);
            p.fillRect(QRectF(-rx, -rx, 2 * rx, 2 * rx), g);
            p.restore();
        }
    }
    // Opaque, so painting the room is a plain copy rather than a blend.
    const QImage big = small.scaled(static_cast<int>(std::lrint(box.width() * dpr)), static_cast<int>(std::lrint(box.height() * dpr)),
                                    Qt::IgnoreAspectRatio, Qt::SmoothTransformation)
                           .convertToFormat(QImage::Format_RGB32);
    QPixmap pm = QPixmap::fromImage(big);
    pm.setDevicePixelRatio(dpr);
    return pm;
}

const QPixmap &glowPixmap(const QSize &box, const Glow &glow, const QColor &a, const QColor &b, qreal dpr)
{
    static QCache<QString, QPixmap> cache(6);
    const QString key = QStringLiteral("%1x%2@%3 %4 %5 %6").arg(box.width()).arg(box.height()).arg(dpr).arg(glow.key(), hex(a), hex(b));
    if (QPixmap *hit = cache.object(key))
        return *hit;
    auto *pm = new QPixmap(renderGlow(box, glow, a, b, dpr));
    cache.insert(key, pm);
    return *cache.object(key);
}

const QHash<QString, const char *> &iconTable()
{
    static const QHash<QString, const char *> table = [] {
        QHash<QString, const char *> out;
        for (const auto &row : kAmbientIcons)
            out.insert(QString::fromLatin1(row.kind), row.svg);
        return out;
    }();
    return table;
}

}  // namespace

// ------------------------------------------------------------------------------------- glow --- //

Glow Glow::at(double x, double y, double k, double height)
{
    Glow g;
    g.height = height;
    g.blobs = {{x / 100.0, y / 100.0, 0.40 * k, 0.55 * k, 0, 0.30, 0.74}, {(x + 12) / 100.0, (y - 10) / 100.0, 0.30 * k, 0.42 * k, 1, 0.18, 0.72}};
    return g;
}

Glow Glow::live()
{
    Glow g;
    g.blobs = {{0.31, 0.40, 0.42, 0.58, 0, 0.30, 0.74},
               {0.44, 0.28, 0.34, 0.46, 1, 0.20, 0.72},
               {0.30, 0.96, 0.60, 0.34, 0, 0.14, 0.72},
               {0.78, 0.30, 0.30, 0.60, 1, 0.06, 0.80}};
    return g;
}

Glow Glow::dialog()
{
    Glow g;
    g.blobs = {{0.30, 0.40, 0.40, 0.55, 0, 0.26, 0.74}, {0.72, 0.60, 0.34, 0.46, 1, 0.16, 0.72}};
    return g;
}

QString Glow::key() const
{
    QString out = QString::number(height);
    for (const Blob &b : blobs)
        out += QStringLiteral("|%1,%2,%3,%4,%5,%6,%7").arg(b.x).arg(b.y).arg(b.rx).arg(b.ry).arg(b.colour).arg(b.alpha).arg(b.stop);
    return out;
}

// ------------------------------------------------------------------------------------- room --- //

Room::Room()
{
    // The design's pair, from its "Night race" picture: every frame of the design is lit by it.
    m_a = QColor(QStringLiteral("#FF6A2B"));
    m_b = QColor(QStringLiteral("#2C5BFF"));
    m_glow = Glow::at(50, 8, 1.4);
}

Room &room()
{
    static Room *instance = new Room;  // lives as long as the app; never destroyed after QApplication
    return *instance;
}

void Room::setGlow(const Glow &glow)
{
    if (glow.key() == m_glow.key())
        return;
    m_glow = glow;
    emit glowChanged();
}

void Room::setScrollY(int y)
{
    if (y == m_scrollY)
        return;
    m_scrollY = y;
    emit scrolled();
}

void paintRoom(QPainter *p, const QWidget *w, const QRect &rect, const QPoint &shift)
{
    const QWidget *top = w->window();
    const QPoint at = w->mapTo(top, QPoint(0, 0));
    room().paint(p, rect, -at - shift, top->size());
}

RoomBackdrop::RoomBackdrop(QWidget *parent) : QWidget(parent)
{
    setAttribute(Qt::WA_OpaquePaintEvent, true);
    connect(&room(), &Room::glowChanged, this, qOverload<>(&QWidget::update));
}

void RoomBackdrop::paintEvent(QPaintEvent *event)
{
    QPainter p(this);
    paintRoom(&p, this, event->rect());
}

void Room::paint(QPainter *p, const QRect &rect, const QPoint &origin, const QSize &window, const Glow *glow) const
{
    const Glow &g = glow ? *glow : m_glow;
    const QSize box(window.width(), static_cast<int>(std::lrint(window.height() * g.height)));
    const QRect target = box.isEmpty() ? QRect() : rect.intersected(QRect(origin, box));
    if (target != rect)
        p->fillRect(rect, Qt::black);  // what the glow's box doesn't cover
    if (target.isEmpty())
        return;
    qreal dpr = p->device() ? p->device()->devicePixelRatioF() : 1.0;
    if (dpr <= 0)
        dpr = 1.0;
    const QRectF source(QPointF(target.topLeft() - origin) * dpr, QSizeF(target.size()) * dpr);
    p->drawPixmap(QRectF(target), glowPixmap(box, g, m_a, m_b, dpr), source);
}

QLinearGradient Room::gradient(const QRectF &box) const
{
    // The icons' x1 5, y1 4 to x2 19, y2 20 on their 24 px grid.
    QLinearGradient g(box.left() + box.width() * 5 / 24, box.top() + box.height() * 4 / 24, box.left() + box.width() * 19 / 24,
                      box.top() + box.height() * 20 / 24);
    g.setColorAt(0, m_a);
    g.setColorAt(1, m_b);
    return g;
}

// ------------------------------------------------------------------------- the picture's pair --- //

std::optional<std::pair<QColor, QColor>> pickPair(const QImage &sample)
{
    if (sample.isNull())
        return std::nullopt;
    const QImage img = sample.convertToFormat(QImage::Format_RGB32);
    // A 24-bin hue histogram weighted by how colourful and how bright each pixel is.
    constexpr int kBins = 24;
    std::array<double, kBins> weight{};
    std::array<double, kBins> r{}, g{}, b{};
    double total = 0.0;
    int pixels = 0;
    for (int y = 0; y < img.height(); ++y) {
        const auto *line = reinterpret_cast<const QRgb *>(img.constScanLine(y));
        for (int x = 0; x < img.width(); ++x) {
            const QColor c = QColor::fromRgb(line[x]);
            ++pixels;
            float h, s, v;
            c.getHsvF(&h, &s, &v);
            if (h < 0 || s < 0.18f || v < 0.12f)
                continue;
            const double w = s * s * v;
            const int bin = std::min(kBins - 1, static_cast<int>(h * kBins));
            weight[bin] += w;
            r[bin] += c.redF() * w;
            g[bin] += c.greenF() * w;
            b[bin] += c.blueF() * w;
            total += w;
        }
    }
    if (pixels == 0 || total / pixels < 0.02)
        return std::nullopt;  // a grey or dark picture: keep what the room has
    // Neighbouring bins count together, so one hue split across two bins still wins.
    const auto score = [&](int i) { return weight[i] + 0.5 * (weight[(i + 1) % kBins] + weight[(i + kBins - 1) % kBins]); };
    int first = 0;
    for (int i = 1; i < kBins; ++i)
        if (score(i) > score(first))
            first = i;
    int second = -1;
    for (int i = 0; i < kBins; ++i) {
        const int gap = std::min(std::abs(i - first), kBins - std::abs(i - first));
        if (gap < 3)
            continue;  // at least 45 degrees apart
        if (weight[i] > 0 && (second < 0 || score(i) > score(second)))
            second = i;
    }
    const auto lifted = [](double rr, double gg, double bb) {
        QColor c = QColor::fromRgbF(static_cast<float>(rr), static_cast<float>(gg), static_cast<float>(bb));
        float h, s, v;
        c.getHsvF(&h, &s, &v);
        return QColor::fromHsvF(h, std::clamp(s * 1.15f, 0.55f, 0.92f), std::clamp(v * 1.3f, 0.78f, 1.0f));
    };
    const QColor a = lifted(r[first] / weight[first], g[first] / weight[first], b[first] / weight[first]);
    QColor bcol;
    if (second >= 0 && score(second) > 0.12 * score(first)) {
        bcol = lifted(r[second] / weight[second], g[second] / weight[second], b[second] / weight[second]);
    } else {
        float h, s, v;
        a.getHsvF(&h, &s, &v);
        bcol = QColor::fromHsvF(std::fmod(h + 0.58f, 1.0f), s, v);  // a single-hue picture: its complement, a little off
    }
    return std::make_pair(a, bcol);
}

// ---------------------------------------------------------------------- a channel's picture --- //

std::pair<QColor, QColor> channelPair(const QString &name, const QPixmap &logo)
{
    if (!logo.isNull()) {
        static QHash<qint64, std::optional<std::pair<QColor, QColor>>> cache;
        auto it = cache.constFind(logo.cacheKey());
        if (it == cache.constEnd()) {
            if (cache.size() > 2000)
                cache.clear();
            const QImage sample = logo.toImage().convertToFormat(QImage::Format_ARGB32).scaled(24, 24, Qt::IgnoreAspectRatio, Qt::SmoothTransformation);
            // Only the logo's own pixels: transparent ones would read as black.
            QImage opaque(sample.size(), QImage::Format_RGB32);
            opaque.fill(Qt::black);
            int seen = 0;
            for (int y = 0; y < sample.height(); ++y)
                for (int x = 0; x < sample.width(); ++x) {
                    const QRgb px = sample.pixel(x, y);
                    if (qAlpha(px) > 160) {
                        opaque.setPixel(seen % 24, seen / 24, px | 0xff000000);
                        ++seen;
                    }
                }
            std::optional<std::pair<QColor, QColor>> pair;
            if (seen > 24)
                pair = pickPair(opaque.copy(0, 0, 24, std::max(1, seen / 24)));
            it = cache.insert(logo.cacheKey(), pair);
        }
        if (it.value())
            return *it.value();
    }
    const int hue = textfmt::hueFor(name.isEmpty() ? QStringLiteral("?") : name);
    const float h = hue / 360.0f;
    return {QColor::fromHsvF(h, 0.82f, 0.98f), QColor::fromHsvF(std::fmod(h + 0.42f, 1.0f), 0.78f, 0.92f)};
}

void paintPicture(QPainter *p, const QRectF &rect, const QColor &a, const QColor &b, double radius)
{
    p->save();
    p->setRenderHint(QPainter::Antialiasing, true);
    QPainterPath shape;
    shape.addRoundedRect(rect, radius, radius);
    p->setClipPath(shape, Qt::IntersectClip);
    const double w = rect.width();
    const double h = rect.height();
    // The sky: linear-gradient(180deg, #05070C 0%, #0B1222 55%, #06070A 100%).
    QLinearGradient sky(rect.topLeft(), rect.bottomLeft());
    sky.setColorAt(0.0, QColor(0x05, 0x07, 0x0C));
    sky.setColorAt(0.55, QColor(0x0B, 0x12, 0x22));
    sky.setColorAt(1.0, QColor(0x06, 0x07, 0x0A));
    p->fillRect(rect, sky);
    // Two lights: radial-gradient(rx ry at x y, colour alpha, transparent 72%), B under A.
    const auto light = [&](double x, double y, double rx, double ry, const QColor &c, double alpha) {
        p->save();
        p->translate(rect.left() + x * w, rect.top() + y * h);
        const double r = rx * w;
        p->scale(1.0, (ry * h) / r);
        QRadialGradient g(QPointF(0, 0), r);
        for (int s = 0; s <= 8; ++s) {
            const double t = s / 8.0;
            const double k = 1.0 - t;
            QColor cs = c;
            cs.setAlphaF(static_cast<float>(alpha * k * k * (3 - 2 * k)));
            g.setColorAt(t * 0.72, cs);
        }
        QColor c1 = c;
        c1.setAlphaF(0.0f);
        g.setColorAt(1.0, c1);
        p->fillRect(QRectF(-r, -r, 2 * r, 2 * r), g);
        p->restore();
    };
    light(0.72, 0.30, 0.34, 0.46, b, 0.75);
    light(0.30, 0.42, 0.38, 0.52, a, 0.95);
    // The horizon: linear-gradient(176deg, transparent 58%, rgba(255,255,255,.2) 58.4%, transparent 60.5%).
    const double angle = 176.0 * 3.14159265358979 / 180.0;
    const QPointF dir(std::sin(angle), -std::cos(angle));
    const double len = std::abs(w * std::sin(angle)) + std::abs(h * std::cos(angle));
    const QPointF c = rect.center();
    QLinearGradient line(c - dir * (len / 2), c + dir * (len / 2));
    line.setColorAt(0.58, QColor(255, 255, 255, 0));
    line.setColorAt(0.584, QColor(255, 255, 255, 51));
    line.setColorAt(0.605, QColor(255, 255, 255, 0));
    p->fillRect(rect, line);
    p->restore();
}

QPixmap logoDisc(const QPixmap &logo, const QString &name, int px, qreal dpr)
{
    if (dpr <= 0)
        dpr = 1.0;
    const QString key = QStringLiteral("%1|%2|%3|%4").arg(logo.isNull() ? QStringLiteral("n:") + name : QString::number(logo.cacheKey())).arg(px).arg(dpr).arg(logo.isNull() ? 0 : 1);
    static QCache<QString, QPixmap> cache(600);
    if (QPixmap *hit = cache.object(key))
        return *hit;
    const int side = std::max(1, static_cast<int>(std::lrint(px * dpr)));
    auto *pm = new QPixmap(side, side);
    pm->setDevicePixelRatio(dpr);
    pm->fill(Qt::transparent);
    QPainter p(pm);
    p.setRenderHint(QPainter::Antialiasing, true);
    p.setRenderHint(QPainter::SmoothPixmapTransform, true);
    p.setRenderHint(QPainter::TextAntialiasing, true);
    const QRectF rect(0, 0, px, px);
    p.setPen(Qt::NoPen);
    if (!logo.isNull()) {
        // A dark logo goes on a light plate, everything else on the dark one.
        const QImage sample = logo.toImage().convertToFormat(QImage::Format_ARGB32).scaled(16, 16, Qt::IgnoreAspectRatio, Qt::SmoothTransformation);
        double lum = 0.0;
        double weight = 0.0;
        for (int y = 0; y < sample.height(); ++y)
            for (int x = 0; x < sample.width(); ++x) {
                const QRgb c = sample.pixel(x, y);
                const double a = qAlpha(c) / 255.0;
                lum += a * (0.2126 * qRed(c) + 0.7152 * qGreen(c) + 0.0722 * qBlue(c)) / 255.0;
                weight += a;
            }
        const bool dark = weight > 0 && lum / weight < 0.28;
        p.setBrush(dark ? QColor(0xE9, 0xEB, 0xEF) : QColor(0x1C, 0x1E, 0x23));
        p.drawEllipse(rect);
        QPainterPath disc;
        disc.addEllipse(rect);
        p.setClipPath(disc);
        const int box = static_cast<int>(std::lrint(px * 0.64));
        const QSize fit = logo.size().scaled(QSize(box, box), Qt::KeepAspectRatio);
        p.drawPixmap(QRectF((px - fit.width()) / 2.0, (px - fit.height()) / 2.0, fit.width(), fit.height()), logo, QRectF(logo.rect()));
    } else {
        // The design's signs: a deep disc in the channel's hue, its initials bright in the same hue.
        const float h = textfmt::hueFor(name.isEmpty() ? QStringLiteral("?") : name) / 360.0f;
        p.setBrush(QColor::fromHsvF(h, 0.62f, 0.24f));
        p.drawEllipse(rect);
        p.setPen(QColor::fromHsvF(h, 0.52f, 1.0f));
        p.setFont(theme::font(std::max(8.0, px * 0.33), 800));
        p.drawText(rect, Qt::AlignCenter, textfmt::initials(name.isEmpty() ? QStringLiteral("?") : name));
    }
    p.end();
    cache.insert(key, pm);
    return *cache.object(key);
}

QString categoryIcon(const QString &name)
{
    const QString kind = icons::categoryKind(name);
    static const QHash<QString, QString> map = [] {
        QHash<QString, QString> m;
        for (const char *k : {"sport", "football", "soccer", "bein", "dazn", "nba", "nfl", "ufc", "tennis", "golf", "cricket"})
            m.insert(QString::fromLatin1(k), QStringLiteral("sports"));
        for (const char *k : {"news", "info"})
            m.insert(QString::fromLatin1(k), QStringLiteral("news"));
        for (const char *k : {"kid", "child", "cartoon", "anime", "junior", "family"})
            m.insert(QString::fromLatin1(k), QStringLiteral("kids"));
        for (const char *k : {"music", "mtv", "hits", "radio"})
            m.insert(QString::fromLatin1(k), QStringLiteral("music"));
        for (const char *k : {"entertain", "show", "comedy", "drama", "reality", "variety", "life", "general", "series"})
            m.insert(QString::fromLatin1(k), QStringLiteral("entertainment"));
        for (const char *k : {"film", "movie", "cinema", "vod", "docu", "discovery", "history", "nature", "science", "geo"})
            m.insert(QString::fromLatin1(k), QStringLiteral("film"));
        for (const char *k : {"relig", "islam", "quran", "christian", "church"})
            m.insert(QString::fromLatin1(k), QStringLiteral("religion"));
        for (const char *k : {"adult", "xxx"})
            m.insert(QString::fromLatin1(k), QStringLiteral("adult"));
        m.insert(QStringLiteral("uhd"), QStringLiteral("uhd"));
        return m;
    }();
    return map.value(kind, QStringLiteral("international"));
}

QPixmap avatar(const QString &name, int px, qreal dpr, bool lit)
{
    if (dpr <= 0)
        dpr = 1.0;
    const QString trimmed = name.trimmed();
    QString letter;
    for (const QChar ch : trimmed)
        if (ch.isLetterOrNumber()) {
            letter = ch.toUpper();
            break;
        }
    if (letter.isEmpty())
        letter = QStringLiteral("?");
    const Room &r = room();
    const QString key = QStringLiteral("%1|%2|%3|%4").arg(letter).arg(px).arg(dpr).arg(lit ? hex(r.a()) + hex(r.b()) : QStringLiteral("-"));
    static QCache<QString, QPixmap> cache(64);
    if (QPixmap *hit = cache.object(key))
        return *hit;
    const int side = std::max(1, static_cast<int>(std::lrint(px * dpr)));
    auto *pm = new QPixmap(side, side);
    pm->setDevicePixelRatio(dpr);
    pm->fill(Qt::transparent);
    QPainter p(pm);
    p.setRenderHint(QPainter::Antialiasing, true);
    p.setRenderHint(QPainter::TextAntialiasing, true);
    const QRectF rect(0, 0, px, px);
    p.setPen(Qt::NoPen);
    if (lit) {
        QLinearGradient g(rect.topLeft(), rect.bottomRight());
        g.setColorAt(0, r.a());
        g.setColorAt(1, r.b());
        p.setBrush(g);
    } else {
        p.setBrush(QColor(0x1C, 0x1E, 0x23));
    }
    p.drawEllipse(rect);
    p.setPen(lit ? QColor(Qt::white) : QColor(theme::TEXT));
    p.setFont(theme::font(px * 0.4, 800));
    p.drawText(rect, Qt::AlignCenter, letter);
    p.end();
    cache.insert(key, pm);
    return *cache.object(key);
}

// ------------------------------------------------------------------------------------ icons --- //

bool hasIcon(const QString &kind)
{
    return iconTable().contains(kind);
}

QPixmap icon(const QString &kind, int px, qreal dpr, const std::optional<QColor> &solid)
{
    const auto it = iconTable().constFind(kind);
    if (it == iconTable().constEnd() || px <= 0)
        return {};
    if (dpr <= 0)
        dpr = 1.0;
    const Room &r = room();
    const QString key = QStringLiteral("%1 %2 %3 %4").arg(kind).arg(px).arg(dpr).arg(solid ? hex(*solid) : hex(r.a()) + hex(r.b()));
    static QCache<QString, QPixmap> cache(400);
    if (QPixmap *hit = cache.object(key))
        return *hit;
    QString svg = QString::fromUtf8(it.value());
    if (solid) {
        svg.replace(QLatin1String("url(#amg)"), hex(*solid));
    } else {
        svg.replace(QLatin1String("url(#amg)"), QLatin1String("url(#g)"));
        const QString defs = QStringLiteral("<defs><linearGradient id=\"g\" gradientUnits=\"userSpaceOnUse\" x1=\"5\" y1=\"4\" x2=\"19\" y2=\"20\">"
                                            "<stop offset=\"0\" stop-color=\"%1\"/><stop offset=\"1\" stop-color=\"%2\"/></linearGradient></defs>")
                                 .arg(hex(r.a()), hex(r.b()));
        svg.insert(svg.indexOf(QLatin1Char('>')) + 1, defs);
    }
    QSvgRenderer renderer(svg.toUtf8());
    const int side = std::max(1, static_cast<int>(std::lrint(px * dpr)));
    auto *pm = new QPixmap(side, side);
    pm->setDevicePixelRatio(dpr);
    pm->fill(Qt::transparent);
    if (renderer.isValid()) {
        QPainter p(pm);
        p.setRenderHint(QPainter::Antialiasing, true);
        renderer.render(&p, QRectF(0, 0, px, px));
    }
    cache.insert(key, pm);
    return *cache.object(key);
}

QIcon qicon(const QString &kind, int px, const std::optional<QColor> &solid)
{
    QIcon out;
    out.addPixmap(icon(kind, px, 1.0, solid));
    out.addPixmap(icon(kind, px, 2.0, solid));
    return out;
}

// ------------------------------------------------------------------------------- face button --- //

FaceButton::FaceButton(const QString &iconKind, int face, QWidget *parent)
    : QAbstractButton(parent), m_kind(iconKind), m_face(face), m_glyph(std::max(12, static_cast<int>(std::lrint(face * 0.5))))
{
    setCursor(Qt::PointingHandCursor);
    setFocusPolicy(Qt::TabFocus);
    setAttribute(Qt::WA_Hover, true);
    connect(&room(), &Room::changed, this, qOverload<>(&QWidget::update));
}

FaceButton::FaceButton(const QString &iconKind, const QString &text, int face, QWidget *parent) : FaceButton(iconKind, face, parent)
{
    setText(text);
    m_glyph = std::max(12, static_cast<int>(std::lrint(face * 0.42)));
    m_textPx = face >= 48 ? 16 : face >= 40 ? 14 : 13;
}

void FaceButton::setIconKind(const QString &kind)
{
    if (kind == m_kind)
        return;
    m_kind = kind;
    update();
}

void FaceButton::setGlyph(int px)
{
    m_glyph = px;
    updateGeometry();
    update();
}

void FaceButton::setTextPx(int px)
{
    m_textPx = px;
    updateGeometry();
    update();
}

void FaceButton::setDanger(bool on)
{
    m_danger = on;
    update();
}

void FaceButton::setToggleDot(bool on)
{
    m_dot = on;
    updateGeometry();
    update();
}

void FaceButton::setIconTrailing(bool on)
{
    m_trailing = on;
    updateGeometry();
    update();
}

void FaceButton::setAfterIcon(const QString &kind, int px)
{
    m_after = kind;
    m_afterPx = px;
    updateGeometry();
    update();
}

void FaceButton::setLiveDot(bool on)
{
    m_liveDot = on;
    updateGeometry();
    update();
}

void FaceButton::setFace(int px, int glyph)
{
    m_face = px;
    m_glyph = glyph;
    updateGeometry();
    update();
}

void FaceButton::setFaceWidth(int px)
{
    m_faceWidth = px;
    updateGeometry();
    update();
}

QSize FaceButton::sizeHint() const
{
    int w = m_faceWidth > 0 ? m_faceWidth : m_face;
    if (!text().isEmpty()) {
        const QFont f = theme::font(m_textPx, 700);
        const int textW = QFontMetrics(f).horizontalAdvance(text());
        const bool lead = m_dot || m_liveDot || !m_kind.isEmpty();
        const int padL = m_trailing ? m_face * 0.44 : m_liveDot ? m_face * 0.41 : !m_after.isEmpty() ? m_face * 0.34 : lead ? m_face * 0.30 : m_face * 0.42;
        const int padR = m_trailing ? m_face * 0.33 : m_liveDot ? m_face * 0.41 : !m_after.isEmpty() ? m_face * 0.45 : m_face * 0.42;
        const int gap = m_trailing ? 6 : m_liveDot ? 8 : lead ? 9 : 0;
        const int leadW = m_dot ? 12 : m_liveDot ? 8 : (!m_kind.isEmpty() ? m_glyph : 0);
        const int afterW = m_after.isEmpty() ? 0 : 9 + m_afterPx;
        w = std::max(w, padL + leadW + gap + textW + afterW + padR);
    }
    return {w + 2 * RING, m_face + 2 * RING};
}

QSize FaceButton::minimumSizeHint() const
{
    return sizeHint();
}

QRectF FaceButton::faceRect() const
{
    return QRectF(rect()).adjusted(RING, RING, -RING, -RING);
}

void FaceButton::enterEvent(QEnterEvent *event)
{
    QAbstractButton::enterEvent(event);
    update();
}

void FaceButton::leaveEvent(QEvent *event)
{
    QAbstractButton::leaveEvent(event);
    update();
}

void FaceButton::paintEvent(QPaintEvent *)
{
    QPainter p(this);
    p.setRenderHint(QPainter::Antialiasing, true);
    p.setRenderHint(QPainter::SmoothPixmapTransform, true);
    const QRectF face = faceRect();
    const double radius = face.height() / 2.0;
    if (!isEnabled())
        p.setOpacity(0.4);
    p.setPen(Qt::NoPen);
    if (underMouse() && isEnabled() && !isDown()) {
        p.setBrush(QColor(255, 255, 255, 41));
        const QRectF halo = face.adjusted(-4, -4, 4, 4);
        p.drawRoundedRect(halo, halo.height() / 2.0, halo.height() / 2.0);
    }
    if (theme::focusVisible(this)) {
        p.setPen(QPen(QColor(theme::FACE), 2));
        p.setBrush(Qt::NoBrush);
        const QRectF ring = face.adjusted(-4, -4, 4, 4);
        p.drawRoundedRect(ring, ring.height() / 2.0, ring.height() / 2.0);
        p.setPen(Qt::NoPen);
    }
    if (isDown()) {
        p.translate(face.center());
        p.scale(0.94, 0.94);
        p.translate(-face.center());
    }
    p.setBrush(QColor(theme::FACE));
    p.drawRoundedRect(face, radius, radius);

    const qreal dpr = devicePixelRatioF();
    const std::optional<QColor> solid = m_danger ? std::optional<QColor>(QColor(theme::DANGER)) : std::nullopt;
    if (text().isEmpty()) {
        const QPixmap pm = ambient::icon(m_kind, m_glyph, dpr, solid);
        if (!pm.isNull()) {
            const QPointF at(face.center().x() - m_glyph / 2.0, face.center().y() - m_glyph / 2.0);
            p.drawPixmap(at, pm);
        }
        return;
    }
    const bool lead = m_dot || m_liveDot || !m_kind.isEmpty();
    if (m_trailing && !m_kind.isEmpty()) {
        // "See all": the label, then the icon flush to the right padding.
        const double right = face.right() - m_face * 0.33;
        const QPixmap pm = ambient::icon(m_kind, m_glyph, dpr, solid);
        p.drawPixmap(QPointF(right - m_glyph, face.center().y() - m_glyph / 2.0), pm);
        p.setFont(theme::font(m_textPx, 700));
        p.setPen(QColor(m_danger ? theme::DANGER : theme::INK));
        const double left = face.left() + m_face * 0.44;
        p.drawText(QRectF(left, face.top(), right - m_glyph - 6 - left, face.height()), Qt::AlignVCenter | Qt::AlignLeft, text());
        return;
    }
    double x = face.left() + (m_liveDot ? m_face * 0.41 : !m_after.isEmpty() ? m_face * 0.34 : lead ? m_face * 0.30 : m_face * 0.42);
    if (m_liveDot) {
        p.setBrush(QColor(theme::LIVE));
        p.drawEllipse(QRectF(x, face.center().y() - 4, 8, 8));
        x += 8 + 8;
    } else if (m_dot) {
        const QRectF dot(x, face.center().y() - 6, 12, 12);
        p.setBrush(room().gradient(dot));
        p.drawEllipse(dot);
        if (!isChecked()) {
            p.setBrush(QColor(theme::FACE));
            p.drawEllipse(dot.adjusted(2.5, 2.5, -2.5, -2.5));
        }
        x += 12 + 9;
    } else if (!m_kind.isEmpty()) {
        const QPixmap pm = ambient::icon(m_kind, m_glyph, dpr, solid);
        p.drawPixmap(QPointF(x, face.center().y() - m_glyph / 2.0), pm);
        x += m_glyph + 9;
    }
    const QFont font = theme::font(m_textPx, 700);
    p.setFont(font);
    p.setPen(QColor(m_danger ? theme::DANGER : theme::INK));
    p.drawText(QRectF(x, face.top(), face.right() - x, face.height()), Qt::AlignVCenter | Qt::AlignLeft, text());
    if (!m_after.isEmpty()) {
        const QPixmap pm = ambient::icon(m_after, m_afterPx, dpr, solid);
        p.drawPixmap(QPointF(x + QFontMetricsF(font).horizontalAdvance(text()) + 9, face.center().y() - m_afterPx / 2.0), pm);
    }
}

// ---------------------------------------------------------------------------------- the mark --- //

QPixmap appMark(int px, qreal dpr)
{
    if (dpr <= 0)
        dpr = 1.0;
    const Room &r = room();
    const QString key = QStringLiteral("mark %1 %2 %3%4").arg(px).arg(dpr).arg(hex(r.a()), hex(r.b()));
    static QCache<QString, QPixmap> cache(8);
    if (QPixmap *hit = cache.object(key))
        return *hit;
    const int side = std::max(1, static_cast<int>(std::lrint(px * dpr)));
    auto *pm = new QPixmap(side, side);
    pm->setDevicePixelRatio(dpr);
    pm->fill(Qt::transparent);
    QPainter p(pm);
    p.setRenderHint(QPainter::Antialiasing, true);
    p.setPen(Qt::NoPen);
    p.setBrush(QColor(theme::FACE));
    const double k = px / 56.0;
    p.drawRoundedRect(QRectF(0, 0, px, px), 16 * k, 16 * k);
    const QRectF screen((px - 32 * k) / 2.0, (px - 21 * k) / 2.0, 32 * k, 21 * k);
    p.setBrush(r.gradient(screen));
    p.drawRoundedRect(screen, 4 * k, 4 * k);
    p.end();
    cache.insert(key, pm);
    return *cache.object(key);
}

// -------------------------------------------------------------------------- face push button --- //

FacePushButton::FacePushButton(const QString &text, QWidget *parent) : QPushButton(text, parent)
{
    // The theme's face rule zeroes QPushButton's padding and minimum width: an explicit minimum from QSS would override this size.
    setProperty("variant", QStringLiteral("face"));
    setCursor(Qt::PointingHandCursor);
    setAttribute(Qt::WA_Hover, true);
    connect(&room(), &Room::changed, this, qOverload<>(&QWidget::update));
}

void FacePushButton::setIconKind(const QString &kind)
{
    m_kind = kind;
    updateGeometry();
    update();
}

void FacePushButton::setDanger(bool on)
{
    m_danger = on;
    update();
}

void FacePushButton::setFace(int px)
{
    m_face = px;
    updateGeometry();
    update();
}

void FacePushButton::setLabelSize(int textPx, int glyph)
{
    m_textPx = textPx;
    m_glyph = glyph;
    updateGeometry();
    update();
}

namespace {
// What a QPushButton's text shows: "&&" is a literal ampersand, a lone "&" marks a mnemonic, and the padding spaces some labels carry
// for an old icon slot go.
QString shownText(const QString &text)
{
    QString out = text;
    out.replace(QLatin1String("&&"), QString(QChar(0x1)));
    out.remove(QLatin1Char('&'));
    out.replace(QChar(0x1), QLatin1Char('&'));
    return out.trimmed();
}
}  // namespace

QSize FacePushButton::sizeHint() const
{
    const int glyph = m_glyph;
    const QFont f = theme::font(m_textPx, m_danger ? 800 : 700);
    const QString label = shownText(text());
    if (label.isEmpty())
        return {m_face + 2 * RING, m_face + 2 * RING};  // a round key
    const int textW = QFontMetrics(f).horizontalAdvance(label);
    const bool lead = !m_kind.isEmpty() || !icon().isNull();
    const int w = !lead ? 20 + textW + 20 : 15 + glyph + 9 + textW + 20;
    return {std::max(w, m_face) + 2 * RING, m_face + 2 * RING};
}

QSize FacePushButton::minimumSizeHint() const
{
    return sizeHint();
}

void FacePushButton::enterEvent(QEnterEvent *event)
{
    QPushButton::enterEvent(event);
    update();
}

void FacePushButton::leaveEvent(QEvent *event)
{
    QPushButton::leaveEvent(event);
    update();
}

void FacePushButton::paintEvent(QPaintEvent *)
{
    QPainter p(this);
    p.setRenderHint(QPainter::Antialiasing, true);
    p.setRenderHint(QPainter::SmoothPixmapTransform, true);
    const QRectF face = QRectF(rect()).adjusted(RING, RING, -RING, -RING);
    const double radius = face.height() / 2.0;
    if (!isEnabled())
        p.setOpacity(0.4);
    p.setPen(Qt::NoPen);
    const QRectF outer = face.adjusted(-4, -4, 4, 4);
    if (underMouse() && isEnabled() && !isDown()) {
        p.setBrush(QColor(255, 255, 255, 41));
        p.drawRoundedRect(outer, outer.height() / 2.0, outer.height() / 2.0);
    }
    // The design rings the key that holds focus in a dialog (it gives it to its default key): Enter or Space presses it. Elsewhere only
    // keyboard focus rings it: focus that lands on a key because the list it was on hid is no reason to.
    if ((isEnabled() && autoDefault() && window()->focusWidget() == this) || theme::focusVisible(this)) {
        p.setPen(QPen(QColor(theme::FACE), 2));
        p.setBrush(Qt::NoBrush);
        p.drawRoundedRect(outer, outer.height() / 2.0, outer.height() / 2.0);
        p.setPen(Qt::NoPen);
    }
    if (isDown()) {
        p.translate(face.center());
        p.scale(0.94, 0.94);
        p.translate(-face.center());
    }
    p.setBrush(QColor(theme::FACE));
    p.drawRoundedRect(face, radius, radius);
    const QFont f = theme::font(m_textPx, m_danger ? 800 : 700);
    const QColor ink(m_danger ? theme::DANGER : theme::INK);
    const QString label = shownText(text());
    const int textW = QFontMetrics(f).horizontalAdvance(label);
    const bool round = label.isEmpty();
    const int glyph = round ? static_cast<int>(std::lrint(m_face * 0.46)) : m_glyph;
    const bool own = !icon().isNull();
    const double contentW = round ? glyph : m_kind.isEmpty() && !own ? textW : glyph + 9 + textW;
    double x = face.center().x() - contentW / 2.0;
    if (own) {
        p.drawPixmap(QPointF(x, face.center().y() - glyph / 2.0), icon().pixmap(QSize(glyph, glyph), devicePixelRatioF()));
        x += glyph + 9;
    } else if (!m_kind.isEmpty()) {
        const std::optional<QColor> solid = m_danger ? std::optional<QColor>(ink) : std::nullopt;
        p.drawPixmap(QPointF(x, face.center().y() - glyph / 2.0), ambient::icon(m_kind, glyph, devicePixelRatioF(), solid));
        x += glyph + 9;
    }
    p.setFont(f);
    p.setPen(ink);
    p.drawText(QRectF(x, face.top(), face.right() - x, face.height()), Qt::AlignVCenter | Qt::AlignLeft, label);
}

// ------------------------------------------------------------------------- states' marks --- //

QString kindOf(const QString &name)
{
    if (hasIcon(name))
        return name;
    static const QHash<QString, QString> older = {
        {QStringLiteral("star"), QStringLiteral("favorite")},     {QStringLiteral("clock"), QStringLiteral("recent")},
        {QStringLiteral("refresh"), QStringLiteral("reload")},    {QStringLiteral("globe"), QStringLiteral("unreachable")},
        {QStringLiteral("info"), QStringLiteral("warning")},      {QStringLiteral("x"), QStringLiteral("close")},
        {QStringLiteral("trash"), QStringLiteral("delete")},      {QStringLiteral("funnel"), QStringLiteral("filter")},
        {QStringLiteral("menu"), QStringLiteral("all_channels")}, {QStringLiteral("live"), QStringLiteral("live_tv")},
    };
    return older.value(name, name);
}

QPixmap iconDisc(const QString &kind, int px, int glyph, qreal dpr)
{
    QPixmap out(QSize(px, px) * dpr);
    out.setDevicePixelRatio(dpr);
    out.fill(Qt::transparent);
    QPainter p(&out);
    p.setRenderHint(QPainter::Antialiasing, true);
    p.setRenderHint(QPainter::SmoothPixmapTransform, true);
    p.setPen(Qt::NoPen);
    p.setBrush(QColor(theme::FACE));
    p.drawEllipse(QRectF(0, 0, px, px));
    const QString k = kindOf(kind);
    const QPixmap mark = hasIcon(k) ? icon(k, glyph, dpr) : icons::navIcon(k, room().a().name(), glyph).pixmap(QSize(glyph, glyph), dpr);
    p.drawPixmap(QPointF((px - glyph) / 2.0, (px - glyph) / 2.0), mark);
    return out;
}

void paintSpinner(QPainter *p, const QRectF &box, double stroke, int angle)
{
    p->save();
    p->setRenderHint(QPainter::Antialiasing, true);
    p->setBrush(Qt::NoBrush);
    const QRectF r = box.adjusted(stroke / 2, stroke / 2, -stroke / 2, -stroke / 2);
    p->setPen(QPen(QColor(255, 255, 255, 41), stroke));
    p->drawEllipse(r);
    QPen arc(room().a(), stroke);
    arc.setCapStyle(Qt::FlatCap);
    p->setPen(arc);
    // CSS's border-top on a circle: the quarter centred on twelve o'clock, 135 to 45 degrees, then turned.
    p->drawArc(r, (135 - angle) * 16, -90 * 16);
    p->restore();
}

// ------------------------------------------------------------------------------- the switch --- //

void paintSwitch(QPainter *p, const QRectF &track, bool on, double knob)
{
    p->save();
    p->setRenderHint(QPainter::Antialiasing, true);
    p->setPen(Qt::NoPen);
    const double r = track.height() / 2.0;
    if (on) {
        QLinearGradient g(track.topLeft(), track.topRight());
        g.setColorAt(0, room().a());
        g.setColorAt(1, room().b());
        p->setBrush(g);
    } else {
        p->setBrush(QColor(255, 255, 255, 46));
    }
    p->drawRoundedRect(track, r, r);
    const double d = track.height() - 6;
    const double k = knob < 0 ? (on ? 1.0 : 0.0) : knob;
    const double x = track.left() + 3 + k * (track.width() - 6 - d);
    p->setBrush(QColor(theme::FACE));
    p->drawEllipse(QRectF(x, track.top() + 3, d, d));
    p->restore();
}

void paintEqualizer(QPainter *p, const QRectF &box, double phase, const QColor &a)
{
    // amEq: scaleY .25 -> 1 -> .25 over .9 s, the bars offset by -.45, -.2 and -.65 s.
    static constexpr double kOffsets[4] = {0.0, -0.45, -0.2, -0.65};
    const double barW = 4.0;
    const double gap = (box.width() - 4 * barW) / 3.0;
    p->save();
    p->setRenderHint(QPainter::Antialiasing, true);
    p->setPen(Qt::NoPen);
    for (int i = 0; i < 4; ++i) {
        const double t = std::fmod(phase - kOffsets[i] + 90.0, 0.9) / 0.9;
        const double k = 0.25 + 0.75 * (0.5 - 0.5 * std::cos(2 * 3.14159265358979 * t));
        const double h = box.height() * k;
        p->setBrush(i == 1 ? QColor(theme::FACE) : a);
        p->drawRoundedRect(QRectF(box.left() + i * (barW + gap), box.bottom() - h, barW, h), 2, 2);
    }
    p->restore();
}

}  // namespace ambient
