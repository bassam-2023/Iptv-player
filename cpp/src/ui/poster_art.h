#pragma once
// Generative fallback art for a channel with no logo.
//
// Seven abstract motifs, each with its own palette. A title hashes to a stable (motif, hue shift, composition)
// triple, so the same channel always gets the same art and neighbours differ. Purely abstract: it never imitates a
// real logo. Paints into rect at any aspect ratio. The caller clips to its rounded shape, and the art only ever
// intersects that clip.

#include <QRectF>
#include <QString>

class QPainter;

namespace poster_art {

// A pure function of name, rect size, device pixel ratio and showTitle. Painted straight onto a widget it goes through
// a small pixmap cache.
void paintPosterArt(QPainter *painter, const QRectF &rect, const QString &name, bool showTitle = true);
int motifIndex(const QString &name);

}  // namespace poster_art
