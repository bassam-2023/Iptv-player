#include "ui/svg_icons.h"

#include <QHash>
#include <QPainter>
#include <QSvgRenderer>

#include <cmath>

namespace svg_icons {

namespace {

#include "ui/svg_icons_table.inc"

struct Glyph {
    const char *body;
    bool tight;
};

const QHash<QString, Glyph> &glyphs()
{
    static const QHash<QString, Glyph> table = [] {
        QHash<QString, Glyph> out;
        for (const auto &row : kGlyphs)
            out.insert(QString::fromLatin1(row.kind), {row.body, row.tight});
        return out;
    }();
    return table;
}

QString strokeText(double stroke)
{
    return QString::number(stroke);  // 2 as "2": QtSvg reads it either way
}

}  // namespace

bool has(const QString &kind)
{
    return glyphs().contains(kind);
}

QString svgMarkup(const QString &kind, const QString &color, double stroke)
{
    const auto it = glyphs().constFind(kind);
    if (it == glyphs().constEnd())
        return {};
    QString body = QString::fromLatin1(it->body);
    body.replace(QLatin1String("\"C\""), QLatin1Char('"') + color + QLatin1Char('"'));
    // A little breathing room, so the family sits at the optical weight of the old painted glyphs.
    const QString box = it->tight ? QStringLiteral("0 0 24 24") : QStringLiteral("-1 -1 26 26");
    return QStringLiteral("<svg xmlns=\"http://www.w3.org/2000/svg\" viewBox=\"%1\" fill=\"none\" stroke=\"%2\" stroke-width=\"%3\" "
                          "stroke-linecap=\"round\" stroke-linejoin=\"round\">%4</svg>")
        .arg(box, color, strokeText(stroke), body);
}

QPixmap render(const QString &kind, const QString &color, int size, qreal dpr, double stroke)
{
    if (!has(kind))
        return {};
    QSvgRenderer renderer(svgMarkup(kind, color, stroke).toUtf8());
    if (!renderer.isValid())
        return {};
    const int px = qMax(1, static_cast<int>(std::lrint(size * dpr)));
    QPixmap pm(px, px);
    pm.setDevicePixelRatio(dpr);
    pm.fill(Qt::transparent);
    QPainter p(&pm);
    p.setRenderHint(QPainter::Antialiasing, true);
    p.setRenderHint(QPainter::SmoothPixmapTransform, true);
    renderer.render(&p, QRectF(0, 0, size, size));
    return pm;
}

}  // namespace svg_icons
