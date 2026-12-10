#pragma once
// Theme-tinted glyphs, logo helpers and placeholder art. Every pixmap is
// rendered at the screen's devicePixelRatio, so it stays sharp at any Windows scaling. Every QIcon also carries
// an explicit Disabled pixmap in TEXT_DISABLED, because Qt's default grey wash brightens glyphs on a dark palette.
//
// The Python file's hand-painted fallback glyphs aren't here: every kind they draw is in the SVG set, so that
// code never ran.

#include <QColor>
#include <QIcon>
#include <QPixmap>
#include <QRectF>
#include <QSize>
#include <QString>

#include <optional>
#include <utility>

class QImage;
class QPainter;

namespace icons {

qreal devicePixelRatio();  // the highest of any connected screen, so art stays sharp on every monitor

QString categoryKind(const QString &name);  // the icon kind for a category name
QIcon categoryIcon(const QString &color, int size = 32);
QIcon channelIcon(const QString &color, int size = 32);
QIcon favoriteIcon(const std::optional<QString> &color = std::nullopt, int size = 32);

QIcon navIcon(const QString &kind, const QString &color, int size = 22);
QIcon osdIcon(const QString &kind, const std::optional<QString> &color = std::nullopt, int size = 18);
QIcon winIcon(const QString &kind, const QString &color, int size = 12);

// (dominant colour, luma 0..1) of a logo: sampled on a 16x16 smooth downscale, ignoring pixels under 30% alpha.
// The colour is the saturation-weighted mean, so a white wordmark on a red badge reads red. Memoised, so calling
// it from a paint event is fine. A QImage may be passed from a worker thread, a QPixmap only on the GUI thread.
std::pair<QColor, double> imageTone(const QImage &image);
std::pair<QColor, double> imageTone(const QPixmap &pixmap);
bool logoPlateNeeded(double luma);  // too dark to read on the dark tiles: paint it on a light plate

// A real channel logo as a small rounded tile, the one look for every logo slot. Cached per logo and size, so
// painting it is a single blit. GUI thread only.
QPixmap logoTile(const QPixmap &logo, int edge, double radius, int inset = 4);

// A vivid per-name gradient with text centred, never a fake logo.
void paintHueBlock(QPainter *painter, const QRectF &fill, const QRectF &textRect, int hue, const QString &text, int fontPx);
QPixmap placeholderPixmap(const QString &name, QSize size, int radius = 12, int fontPx = 22);

QPixmap appMark(int size);  // the app's logo mark at size logical px

}  // namespace icons
