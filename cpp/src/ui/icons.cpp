#include "ui/icons.h"

#include "ui/svg_icons.h"
#include "ui/textfmt.h"
#include "ui/theme.h"

#include <QCache>
#include <QCoreApplication>
#include <QGuiApplication>
#include <QHash>
#include <QImage>
#include <QLinearGradient>
#include <QMutex>
#include <QPainter>
#include <QPainterPath>
#include <QPen>
#include <QPolygonF>
#include <QScreen>

#include <cmath>
#include <numbers>

namespace icons {

namespace {

int pyRound(double x)
{
    return static_cast<int>(std::lrint(x));  // to even, like Python's round
}

QPixmap hidpi(double width, double height)
{
    const qreal dpr = devicePixelRatio();
    QPixmap pm(qMax(1, pyRound(width * dpr)), qMax(1, pyRound(height * dpr)));
    pm.setDevicePixelRatio(dpr);
    pm.fill(Qt::transparent);
    return pm;
}

QPixmap disabledVariant(const QPixmap &pm)
{
    QPixmap out(pm.size());
    out.setDevicePixelRatio(pm.devicePixelRatio());
    out.fill(Qt::transparent);
    QPainter p(&out);
    p.drawPixmap(0, 0, pm);
    p.setCompositionMode(QPainter::CompositionMode_SourceIn);
    p.fillRect(out.rect(), QColor(theme::TEXT_DISABLED));
    return out;
}

QIcon iconOf(const QPixmap &pm)
{
    QIcon icon(pm);
    icon.addPixmap(disabledVariant(pm), QIcon::Disabled, QIcon::Off);
    return icon;
}

QIcon cachedSvgIcon(QCache<QString, QIcon> &cache, const QString &kind, const QString &color, int size)
{
    const qreal dpr = devicePixelRatio();
    const QString key = kind + QLatin1Char('|') + color + QLatin1Char('|') + QString::number(size) + QLatin1Char('|') + QString::number(dpr);
    if (const QIcon *hit = cache.object(key))
        return *hit;
    const QPixmap svg = svg_icons::render(kind, color, size, dpr);
    // An unknown kind is an empty glyph, as the Python's painted fallback gave for one.
    auto *icon = new QIcon(svg.isNull() ? iconOf(hidpi(size, size)) : iconOf(svg));
    const QIcon out = *icon;
    cache.insert(key, icon);
    return out;
}

}  // namespace

qreal devicePixelRatio()
{
    if (!QCoreApplication::instance())
        return 1.0;
    qreal best = 1.0;
    const QList<QScreen *> screens = QGuiApplication::screens();
    for (const QScreen *screen : screens)
        best = qMax(best, screen->devicePixelRatio());
    return best;
}

QString categoryKind(const QString &name)
{
    // Keyword to glyph for a provider category name, first match wins. Names are free text from the panel.
    static const struct {
        QStringList keys;
        const char *kind;
    } kinds[] = {
        {{QStringLiteral("4k"), QStringLiteral("uhd"), QStringLiteral("2160")}, "cat_uhd"},
        {{QStringLiteral("sport"), QStringLiteral("football"), QStringLiteral("soccer"), QStringLiteral("nba"), QStringLiteral("nfl"), QStringLiteral("ufc"),
          QStringLiteral("f1"), QStringLiteral("bein"), QStringLiteral("dazn"), QStringLiteral("golf"), QStringLiteral("tennis"), QStringLiteral("cricket")},
         "cat_sports"},
        {{QStringLiteral("news"), QStringLiteral("info")}, "cat_news"},
        {{QStringLiteral("kid"), QStringLiteral("child"), QStringLiteral("cartoon"), QStringLiteral("junior"), QStringLiteral("family"), QStringLiteral("anime")}, "cat_kids"},
        {{QStringLiteral("music"), QStringLiteral("radio"), QStringLiteral("mtv"), QStringLiteral("hits")}, "cat_music"},
        {{QStringLiteral("movie"), QStringLiteral("cinema"), QStringLiteral("film"), QStringLiteral("vod"), QStringLiteral("box office")}, "movie"},
        {{QStringLiteral("series"), QStringLiteral("show"), QStringLiteral("drama"), QStringLiteral("tv serie")}, "series"},
        {{QStringLiteral("docu"), QStringLiteral("nature"), QStringLiteral("science"), QStringLiteral("history"), QStringLiteral("discovery"), QStringLiteral("geo")}, "globe"},
        {{QStringLiteral("entertain"), QStringLiteral("general"), QStringLiteral("variety"), QStringLiteral("comedy"), QStringLiteral("reality"), QStringLiteral("life")}, "cat_entertainment"},
        {{QStringLiteral("quran"), QStringLiteral("islam"), QStringLiteral("relig"), QStringLiteral("church"), QStringLiteral("christian")}, "cat_religion"},
        {{QStringLiteral("adult"), QStringLiteral("xxx"), QStringLiteral("18+")}, "cat_adult"},
        {{QStringLiteral("arab"), QStringLiteral("international"), QStringLiteral("world"), QStringLiteral("english"), QStringLiteral("french"), QStringLiteral("german"),
          QStringLiteral("turk"), QStringLiteral("india"), QStringLiteral("latino"), QStringLiteral("spanish"), QStringLiteral("africa"), QStringLiteral("asia"),
          QStringLiteral("euro"), QStringLiteral("uk"), QStringLiteral("usa"), QStringLiteral("|")},
         "cat_international"},
    };
    const QString low = textfmt::casefold(name);
    for (const auto &row : kinds)
        for (const QString &key : row.keys)
            if (low.contains(key))
                return QString::fromLatin1(row.kind);
    return QStringLiteral("live");
}

QIcon categoryIcon(const QString &color, int size)
{
    QPixmap pm = hidpi(size, size);
    QPainter p(&pm);
    p.setRenderHint(QPainter::Antialiasing, true);
    QPen pen{QColor(color)};
    pen.setWidthF(2.2);
    p.setPen(pen);
    p.setBrush(Qt::NoBrush);
    const double s = size;
    p.drawRoundedRect(QRectF(s * 0.22, s * 0.20, s * 0.56, s * 0.30), 4, 4);
    p.drawLine(static_cast<int>(s * 0.30), static_cast<int>(s * 0.62), static_cast<int>(s * 0.70), static_cast<int>(s * 0.62));
    p.drawLine(static_cast<int>(s * 0.35), static_cast<int>(s * 0.74), static_cast<int>(s * 0.65), static_cast<int>(s * 0.74));
    p.end();
    return iconOf(pm);
}

QIcon channelIcon(const QString &color, int size)
{
    QPixmap pm = hidpi(size, size);
    QPainter p(&pm);
    p.setRenderHint(QPainter::Antialiasing, true);
    const QColor c(color);
    QPen pen(c);
    pen.setWidthF(2.2);
    p.setPen(pen);
    p.setBrush(Qt::NoBrush);
    const double s = size;
    p.drawRoundedRect(QRectF(s * 0.20, s * 0.26, s * 0.60, s * 0.42), 5, 5);
    const QPolygonF tri({QPointF(s * 0.43, s * 0.38), QPointF(s * 0.43, s * 0.56), QPointF(s * 0.60, s * 0.47)});
    p.setBrush(c);
    p.setPen(Qt::NoPen);
    p.drawPolygon(tri);
    p.setPen(pen);
    p.drawLine(static_cast<int>(s * 0.40), static_cast<int>(s * 0.74), static_cast<int>(s * 0.60), static_cast<int>(s * 0.74));
    p.end();
    return iconOf(pm);
}

QIcon favoriteIcon(const std::optional<QString> &color, int size)
{
    QPixmap pm = hidpi(size, size);
    QPainter p(&pm);
    p.setRenderHint(QPainter::Antialiasing, true);
    const double cx = size / 2.0;
    const double outer = size * 0.34;
    const double inner = outer * 0.42;
    QPolygonF points;
    for (int i = 0; i < 10; ++i) {
        const double angle = (-90 + i * 36) * std::numbers::pi / 180.0;
        const double radius = i % 2 == 0 ? outer : inner;
        points << QPointF(cx + radius * std::cos(angle), cx + radius * std::sin(angle));
    }
    p.setBrush(QColor(color.value_or(theme::RATING)));
    p.setPen(Qt::NoPen);
    p.drawPolygon(points);
    p.end();
    return iconOf(pm);
}

QIcon navIcon(const QString &kind, const QString &color, int size)
{
    static QCache<QString, QIcon> cache(512);
    return cachedSvgIcon(cache, kind, color, size);
}

QIcon osdIcon(const QString &kind, const std::optional<QString> &color, int size)
{
    static QCache<QString, QIcon> cache(256);
    return cachedSvgIcon(cache, kind, color.value_or(theme::OSD_TEXT), size);
}

QIcon winIcon(const QString &kind, const QString &color, int size)
{
    static QCache<QString, QIcon> cache(64);
    const qreal dpr = devicePixelRatio();
    const QString key = kind + QLatin1Char('|') + color + QLatin1Char('|') + QString::number(size) + QLatin1Char('|') + QString::number(dpr);
    if (const QIcon *hit = cache.object(key))
        return *hit;
    // Drawn in device pixels, with the DPR attached afterwards. The axis-aligned glyphs are filled pixel rects with
    // no antialiasing: crisp, fully opaque lines instead of grey smears at fractional coordinates. Only the diagonal
    // close X keeps antialiasing.
    const int n = qMax(1, pyRound(size * dpr));
    QPixmap pm(n, n);
    pm.fill(Qt::transparent);
    {
        QPainter p(&pm);
        const QColor c(color);
        const int lw = qMax(1, pyRound(dpr));
        const auto frame = [&](int x, int y, int side) {
            p.fillRect(QRect(x, y, side, lw), c);
            p.fillRect(QRect(x, y + side - lw, side, lw), c);
            p.fillRect(QRect(x, y, lw, side), c);
            p.fillRect(QRect(x + side - lw, y, lw, side), c);
        };
        if (kind == QLatin1String("min")) {
            const int w = pyRound(0.6 * n);
            p.fillRect(QRect((n - w) / 2, (n - lw) / 2, w, lw), c);
        } else if (kind == QLatin1String("max")) {
            const int side = pyRound(0.56 * n);
            frame((n - side) / 2, (n - side) / 2, side);
        } else if (kind == QLatin1String("restore")) {
            const int side = pyRound(0.48 * n);
            const int off = qMax(2, pyRound(0.16 * n));
            const int x0 = (n - side - off) / 2;
            frame(x0 + off, x0, side);  // the back window, top right...
            p.setCompositionMode(QPainter::CompositionMode_Clear);
            p.fillRect(QRect(x0, x0 + off, side, side), Qt::transparent);
            p.setCompositionMode(QPainter::CompositionMode_SourceOver);
            frame(x0, x0 + off, side);  // ...occluded by the front one
        } else if (kind == QLatin1String("close")) {
            p.setRenderHint(QPainter::Antialiasing, true);
            QPen pen(c);
            pen.setWidthF(1.3 * dpr);
            pen.setCapStyle(Qt::RoundCap);
            p.setPen(pen);
            const double a = 0.24 * n;
            const double b = 0.76 * n;
            p.drawLine(QPointF(a, a), QPointF(b, b));
            p.drawLine(QPointF(b, a), QPointF(a, b));
        }
    }
    pm.setDevicePixelRatio(dpr);
    auto *icon = new QIcon(iconOf(pm));
    const QIcon out = *icon;
    cache.insert(key, icon);
    return out;
}

// ---------------------------------------------------------------------------- logo tone --- //

namespace {

constexpr int kToneSide = 16;
constexpr int kToneMinAlpha = 77;  // 0.3 * 255: ignore soft edges and transparent padding

std::pair<QColor, double> measureTone(const QImage &img)
{
    if (img.isNull())
        return {QColor(theme::RAISED), 0.5};
    const QImage small = img.convertToFormat(QImage::Format_ARGB32_Premultiplied)
                             .scaled(kToneSide, kToneSide, Qt::IgnoreAspectRatio, Qt::SmoothTransformation)
                             .convertToFormat(QImage::Format_ARGB32);
    double sw = 0, sr = 0, sg = 0, sb = 0;  // saturation-weighted sums
    double aw = 0, ar = 0, ag = 0, ab = 0;  // alpha-weighted sums
    double luma = 0;
    for (int y = 0; y < small.height(); ++y) {
        const auto *row = reinterpret_cast<const QRgb *>(small.constScanLine(y));
        for (int x = 0; x < small.width(); ++x) {
            const int a = qAlpha(row[x]);
            if (a < kToneMinAlpha)
                continue;
            const int r = qRed(row[x]);
            const int g = qGreen(row[x]);
            const int b = qBlue(row[x]);
            const double wa = a / 255.0;
            const double ws = wa * (qMax(r, qMax(g, b)) - qMin(r, qMin(g, b))) / 255.0;
            sw += ws;
            sr += r * ws;
            sg += g * ws;
            sb += b * ws;
            aw += wa;
            ar += r * wa;
            ag += g * wa;
            ab += b * wa;
            luma += wa * (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255.0;
        }
    }
    if (aw <= 0.0)
        return {QColor(theme::RAISED), 0.5};
    const QColor color = sw >= 0.05 * aw ? QColor(pyRound(sr / sw), pyRound(sg / sw), pyRound(sb / sw))
                                         : QColor(pyRound(ar / aw), pyRound(ag / aw), pyRound(ab / aw));
    return {color, qBound(0.0, luma / aw, 1.0)};
}

struct Tone {
    QColor color;
    double luma;
};

QMutex g_toneLock;
QCache<qint64, Tone> g_tones(1024);

template <class Image, class ToImage>
std::pair<QColor, double> toneOf(const Image &image, ToImage toImage)
{
    const qint64 key = image.cacheKey();
    {
        QMutexLocker guard(&g_toneLock);
        if (const Tone *hit = g_tones.object(key))
            return {hit->color, hit->luma};
    }
    const std::pair<QColor, double> tone = measureTone(toImage(image));
    QMutexLocker guard(&g_toneLock);
    g_tones.insert(key, new Tone{tone.first, tone.second});
    return tone;
}

}  // namespace

std::pair<QColor, double> imageTone(const QImage &image)
{
    return toneOf(image, [](const QImage &i) { return i; });
}

std::pair<QColor, double> imageTone(const QPixmap &pixmap)
{
    return toneOf(pixmap, [](const QPixmap &p) { return p.toImage(); });
}

bool logoPlateNeeded(double luma)
{
    return luma < 0.25;
}

QPixmap logoTile(const QPixmap &logo, int edge, double radius, int inset)
{
    static QCache<QString, QPixmap> tiles(400);
    const qreal dpr = devicePixelRatio();
    const QString key = QStringLiteral("%1 %2 %3 %4 %5").arg(QString::number(logo.cacheKey()), QString::number(edge), QString::number(radius), QString::number(inset), QString::number(dpr));
    if (const QPixmap *hit = tiles.object(key))
        return *hit;
    QPixmap tile(pyRound(edge * dpr), pyRound(edge * dpr));
    tile.setDevicePixelRatio(dpr);
    tile.fill(Qt::transparent);
    {
        QPainter p(&tile);
        p.setRenderHint(QPainter::Antialiasing, true);
        p.setRenderHint(QPainter::SmoothPixmapTransform, true);
        const QRectF box(0, 0, edge, edge);
        QColor back(theme::RAISED);
        if (logoPlateNeeded(imageTone(logo).second)) {
            back = QColor(theme::TEXT_HI);
            back.setAlpha(235);
        }
        QPainterPath path;
        path.addRoundedRect(box, radius, radius);
        p.fillPath(path, back);
        const QRectF inner = box.adjusted(inset, inset, -inset, -inset);
        const QSize size = logo.size().scaled(inner.size().toSize(), Qt::KeepAspectRatio);
        if (!size.isEmpty()) {
            const QPixmap scaled = logo.scaled(pyRound(size.width() * dpr), pyRound(size.height() * dpr), Qt::IgnoreAspectRatio, Qt::SmoothTransformation);
            const QRectF target(inner.center().x() - size.width() / 2.0, inner.center().y() - size.height() / 2.0, size.width(), size.height());
            p.setClipPath(path);
            p.drawPixmap(target, scaled, QRectF(scaled.rect()));
        }
    }
    tiles.insert(key, new QPixmap(tile));
    return tile;
}

// ------------------------------------------------------------------------- placeholders --- //

void paintHueBlock(QPainter *painter, const QRectF &fill, const QRectF &textRect, int hue, const QString &text, int fontPx)
{
    QLinearGradient grad(fill.topLeft(), fill.bottomRight());
    grad.setColorAt(0.0, QColor::fromHsl(hue, 150, 92));
    grad.setColorAt(1.0, QColor::fromHsl(hue, 140, 46));
    painter->fillRect(fill, QBrush(grad));
    QColor ink(theme::WHITE);
    ink.setAlpha(235);
    painter->setPen(ink);
    QFont font(theme::UI_FONT);
    font.setPixelSize(qMax(1, fontPx));  // pixels, like the QSS
    font.setWeight(QFont::Bold);
    painter->setFont(font);
    painter->drawText(textRect, Qt::AlignCenter, text);
}

namespace {

QPixmap renderPlaceholder(const QString &name, int w, int h, int radius, int fontPx)
{
    QPixmap pm = hidpi(w, h);
    QPainter p(&pm);
    p.setRenderHint(QPainter::Antialiasing, true);
    const QRectF rect(0, 0, w, h);
    QPainterPath path;
    path.addRoundedRect(rect, radius, radius);
    p.setClipPath(path);
    paintHueBlock(&p, rect, rect, textfmt::hueFor(name), textfmt::initials(name), fontPx);
    return pm;
}

}  // namespace

QPixmap placeholderPixmap(const QString &name, QSize size, int radius, int fontPx)
{
    const int w = size.width();
    const int h = size.height();
    if (w * h > 96 * 96)
        return renderPlaceholder(name, w, h, radius, fontPx);
    // Logos and avatars repeat per row: cache the small ones.
    static QCache<QString, QPixmap> cache(1024);
    const QString key = QStringLiteral("%1 %2 %3 %4 %5 ").arg(QString::number(w), QString::number(h), QString::number(radius), QString::number(fontPx),
                                                              QString::number(devicePixelRatio()))
        + name;
    if (const QPixmap *hit = cache.object(key))
        return *hit;
    const QPixmap pm = renderPlaceholder(name, w, h, radius, fontPx);
    cache.insert(key, new QPixmap(pm));
    return pm;
}

QPixmap appMark(int size)
{
    const qreal dpr = devicePixelRatio();
    const QPixmap src(theme::assetsDir() + QStringLiteral("/app.png"));
    if (!src.isNull()) {
        QPixmap pm = src.scaled(pyRound(size * dpr), pyRound(size * dpr), Qt::KeepAspectRatio, Qt::SmoothTransformation);
        pm.setDevicePixelRatio(dpr);
        return pm;
    }
    QPixmap pm = hidpi(size, size);
    QPainter p(&pm);
    p.setRenderHint(QPainter::Antialiasing, true);
    QLinearGradient grad(0, 0, size, size);
    grad.setColorAt(0.0, QColor(theme::ACCENT_HI));
    grad.setColorAt(1.0, QColor(theme::ACCENT_DEEP));
    p.setPen(Qt::NoPen);
    p.setBrush(QBrush(grad));
    p.drawRoundedRect(QRectF(0, 0, size, size), size * 0.24, size * 0.24);
    p.setBrush(QColor(theme::WHITE));
    const double s = size;
    p.drawPolygon(QPolygonF({QPointF(s * 0.40, s * 0.28), QPointF(s * 0.40, s * 0.72), QPointF(s * 0.74, s * 0.50)}));
    return pm;
}

}  // namespace icons
