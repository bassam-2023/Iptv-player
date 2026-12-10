#pragma once
// The app's line-icon set, as inline SVG (24x24 grid, round caps and
// joins). The glyphs are in svg_icons_table.inc, first generated from the Python app's set and now kept by hand.

#include <QPixmap>
#include <QString>

namespace svg_icons {

bool has(const QString &kind);
QString svgMarkup(const QString &kind, const QString &color, double stroke = 2.0);  // the standalone document, tinted
// kind as a transparent size x size (logical) pixmap at dpr. Null if the kind is unknown.
QPixmap render(const QString &kind, const QString &color, int size, qreal dpr, double stroke = 2.0);

}  // namespace svg_icons
