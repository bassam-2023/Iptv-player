#include "ui/live_browser.h"

#include "ui/ambient.h"
#include "player/controller.h"

#include "appclock.h"

#include "jsonutil.h"
#include "ui/icons.h"
#include "ui/motion.h"
#include "ui/textfmt.h"
#include "ui/theme.h"
#include "ui/widgets.h"
#include "xtream/client.h"

#include <QAbstractItemView>
#include <QApplication>
#include <QCursor>
#include <QDateTime>
#include <QElapsedTimer>
#include <QFontMetrics>
#include <QHBoxLayout>
#include <QHelpEvent>
#include <QHoverEvent>
#include <QJsonArray>
#include <QJsonObject>
#include <QKeyEvent>
#include <QLabel>
#include <QLinearGradient>
#include <QLineEdit>
#include <QListView>
#include <QLocale>
#include <QMouseEvent>
#include <QWheelEvent>
#include <QSignalBlocker>
#include <QPainter>
#include <QPainterPath>
#include <QPaintEvent>
#include <QPen>
#include <QPushButton>
#include <QScrollBar>
#include <QStyle>
#include <QStyledItemDelegate>
#include <QToolTip>
#include <QVBoxLayout>

#include <algorithm>
#include <cmath>
#include <list>
#include <tuple>
#include <utility>
#include <vector>

namespace {

constexpr qint64 kSettleMs = 100;

qint64 monotonicMs()
{
    static QElapsedTimer clock = [] {
        QElapsedTimer t;
        t.start();
        return t;
    }();
    return clock.elapsed();
}

}  // namespace

FastList::FastList(const QString &background, int rowPitch, QWidget *parent) : QListWidget(parent), m_background(background), m_rowPitch(rowPitch)
{
    viewport()->setAttribute(Qt::WA_OpaquePaintEvent, true);
    if (&m_background == &theme::APP_BG || &m_background == &theme::SURFACE_DEEP)
        connect(&ambient::room(), &ambient::Room::glowChanged, viewport(), qOverload<>(&QWidget::update));
    auto *bar = new SolidScrollBar(background, this);
    setVerticalScrollBar(bar);
    m_settleTimer.setSingleShot(true);
    connect(&m_settleTimer, &QTimer::timeout, this, &FastList::checkSettled);
    connect(bar, &QScrollBar::valueChanged, this, &FastList::onScrolled);
}

void FastList::onScrolled()
{
    // Not a timer restart per scroll step: that's two system calls a frame.
    m_scrolledAt = monotonicMs();
    if (!m_settleTimer.isActive())
        m_settleTimer.start(static_cast<int>(kSettleMs));
}

void FastList::checkSettled()
{
    const qint64 left = m_scrolledAt + kSettleMs - monotonicMs();
    if (left > 0) {
        m_settleTimer.start(static_cast<int>(left) + 1);
        return;
    }
    QWidget *vp = viewport();
    if (vp->underMouse()) {
        const QPoint global = QCursor::pos();
        const QPointF pos(vp->mapFromGlobal(global));
        QHoverEvent hover(QEvent::HoverMove, pos, QPointF(global), pos);
        QApplication::sendEvent(vp, &hover);
    }
    emit settled();
}

void FastList::paintEvent(QPaintEvent *event)
{
    const QRegion &region = event->region();
    {
        QPainter p(viewport());
        if (&m_background == &theme::APP_BG || &m_background == &theme::SURFACE_DEEP) {
            // The room, fixed to the rows: the glow scrolls with the list, so Qt can keep moving pixels.
            for (const QRect &rect : region)
                ambient::paintRoom(&p, viewport(), rect, QPoint(horizontalOffset(), verticalOffset()));
        } else {
            const QColor color = theme::qcolor(m_background);
            for (const QRect &rect : region)
                p.fillRect(rect, color);
        }
    }
    if (region.rectCount() == 1) {
        QListWidget::paintEvent(event);
        return;
    }
    // One pass per run of dirty rows. Runs never share a row: painting one twice would draw its translucent parts twice.
    const int top = verticalOffset();
    const int pitch = m_rowPitch;
    std::vector<std::pair<int, int>> rows;
    rows.reserve(static_cast<size_t>(region.rectCount()));
    for (const QRect &r : region)
        rows.emplace_back((r.top() + top) / pitch, (r.bottom() + top) / pitch);
    std::sort(rows.begin(), rows.end());
    std::vector<std::pair<int, int>> runs;
    for (const auto &[first, last] : rows) {
        if (!runs.empty() && first <= runs.back().second + 1)
            runs.back().second = qMax(runs.back().second, last);
        else
            runs.emplace_back(first, last);
    }
    const int width = viewport()->width();
    for (const auto &[first, last] : runs) {
        QPaintEvent part(QRect(0, first * pitch - top, width, (last - first + 1) * pitch));
        QListWidget::paintEvent(&part);
    }
}

// ---------------------------------------------------------------------- shared painting --- //
namespace {

constexpr double MARQUEE_SPEED = 36.0;  // px/s a name too long for its tile scrolls right to left
constexpr double MARQUEE_PAUSE = 1.6;   // s it rests at the start of each pass
constexpr int MARQUEE_GAP = 56;         // px between the name and its repeat
constexpr int kRoleCat = Qt::UserRole + 1;
const auto kAction = QStringLiteral("__search_channels__");  // the "Search channels for ..." tile
constexpr int kTextFlags = Qt::AlignLeft | Qt::AlignAbsolute | Qt::AlignVCenter;
constexpr int kCachedTiles = 96;  // about 28 MB at 1080p: five screens of tiles, hovered ones included

QColor alpha(const QString &token, int a)
{
    QColor c = theme::qcolor(token);
    c.setAlpha(a);
    return c;
}

QFont uiFont(double px, QFont::Weight weight = QFont::Normal, double spacing = 0.0)
{
    QFont f(theme::UI_FONT);
    f.setPixelSize(qMax(1, static_cast<int>(std::lrint(px))));
    f.setWeight(weight);
    if (spacing != 0.0)
        f.setLetterSpacing(QFont::AbsoluteSpacing, spacing);
    return f;
}

// Three small equalizer bars: "the playing channel is in here".
void paintEq(QPainter *p, const QRectF &rect)
{
    p->setPen(Qt::NoPen);
    p->setBrush(theme::qcolor(theme::ACCENT_HI));
    constexpr double bw = 2.5;
    constexpr double gap = 1.75;
    const double fractions[] = {0.55, 1.0, 0.75};
    for (int i = 0; i < 3; ++i) {
        const double h = rect.height() * fractions[i];
        p->drawRoundedRect(QRectF(rect.left() + i * (bw + gap), rect.bottom() - h, bw, h), 1.2, 1.2);
    }
}

int drawText(QPainter *p, const QRectF &rect, const QString &text, const QFont &font, const QColor &color, bool elide = true)
{
    p->setFont(font);
    p->setPen(color);
    const QFontMetrics fm(font);
    const QString shown = elide ? fm.elidedText(text, Qt::ElideRight, qMax(0, static_cast<int>(rect.width()))) : text;
    p->drawText(rect, kTextFlags, shown);
    return fm.horizontalAdvance(shown);
}

QString stripBarsAndSpaces(const QString &name)
{
    qsizetype start = 0;
    qsizetype end = name.size();
    const auto strip = [](QChar c) { return c == QLatin1Char('|') || c == QLatin1Char(' '); };
    while (start < end && strip(name.at(start)))
        ++start;
    while (end > start && strip(name.at(end - 1)))
        --end;
    return name.mid(start, end - start);
}

// An icon tint for a category tile: a stable hue per country or code prefix, so a provider's "UK | ..." tiles share a colour.
QColor tint(const QString &name)
{
    const QString prefix = stripBarsAndSpaces(name).contains(QLatin1Char('|')) ? name.section(QLatin1Char('|'), 0, 0).trimmed() : name;
    return QColor::fromHsl(textfmt::hueFor(prefix.isEmpty() ? name : prefix), 120, 160);
}

// The icon's colour on its white key: the tile's hue, deep enough to read on white.
QColor keyTint(const QString &name)
{
    const QString prefix = stripBarsAndSpaces(name).contains(QLatin1Char('|')) ? name.section(QLatin1Char('|'), 0, 0).trimmed() : name;
    return QColor::fromHsl(textfmt::hueFor(prefix.isEmpty() ? name : prefix), 170, 110);
}

QString channelsText(std::optional<int> n)
{
    if (!n)
        return {};
    return QStringLiteral("%1 channel%2").arg(QLocale(QLocale::English).toString(*n), *n == 1 ? QString() : QStringLiteral("s"));
}

}  // namespace

QString providerName(const QString &name)
{
    const QString shown = name.simplified();
    if (!shown.isEmpty())
        return shown;
    const QString cleaned = textfmt::cleanName(name);
    return cleaned.isEmpty() ? QStringLiteral("Untitled") : cleaned;
}

// ---------------------------------------------------------------------- the category tiles --- //
// Paints one category tile: tinted icon, provider name, channel count.
//
// A tile is drawn once, onto a pixmap in the list's background colour (opaque, so its text looks the same as painted on the window),
// and blitted from then on: scrolling repaints a tile's new pixels every frame. A name too long for the tile is the exception: it
// moves, so it goes over the blit.
class TileDelegate : public QStyledItemDelegate {
public:
    explicit TileDelegate(CategoryGrid *grid) : QStyledItemDelegate(grid), m_grid(grid) {}

    QSize sizeHint(const QStyleOptionViewItem &, const QModelIndex &) const override { return m_grid->cellSize(); }

    void paint(QPainter *p, const QStyleOptionViewItem &option, const QModelIndex &index) const override
    {
        auto *self = const_cast<TileDelegate *>(this);
        const QString catId = index.data(kRoleCat).toString();
        const QString name = index.data(Qt::DisplayRole).toString();
        const QRect rect = option.rect;
        const bool hov = option.state & QStyle::State_MouseOver;
        const bool focus = (option.state & QStyle::State_HasFocus) && m_grid->listHasFocus();
        const bool action = catId == kAction;
        const bool playing = !action && CategoryId(catId) == m_grid->playingCategory();
        const std::optional<int> count = action ? std::nullopt : m_grid->countFor(catId);
        const double dpr = p->device()->devicePixelRatioF();
        const QString key = QStringLiteral("%1|%2|%3|%4|%5|%6|%7|%8|%9").arg(name, QString::number(action), count ? QString::number(*count) : QStringLiteral("-")) + QLatin1Char('|')
            + QString::number(hov) + QString::number(focus) + QString::number(playing) + QLatin1Char('|') + QString::number(rect.width()) + QLatin1Char('x') + QString::number(rect.height())
            + QLatin1Char('@') + QString::number(dpr) + QLatin1Char('c') + QString::number(column(rect)) + (playing ? ambient::room().a().name() : QString());
        QPixmap tile;
        const auto found = self->m_index.constFind(key);
        if (found == self->m_index.constEnd()) {
            tile = QPixmap(static_cast<int>(std::lrint(rect.width() * dpr)), static_cast<int>(std::lrint(rect.height() * dpr)));
            tile.setDevicePixelRatio(dpr);
            tile.fill(Qt::transparent);  // over the room's glow, which the list paints
            QPainter painter(&tile);
            self->paintTile(&painter, rect, QRect(0, 0, rect.width(), rect.height()), name, action, count, hov, focus, playing);
            painter.end();
            self->m_tiles.emplace_back(key, tile);
            self->m_index.insert(key, std::prev(self->m_tiles.end()));
            // Evicting changes the hash, so no iterator into it may be used after this.
            if (static_cast<int>(self->m_tiles.size()) > kCachedTiles) {
                self->m_index.remove(self->m_tiles.front().first);
                self->m_tiles.pop_front();
            }
        } else {
            self->m_tiles.splice(self->m_tiles.end(), self->m_tiles, found.value());  // the most recently used
            tile = found.value()->second;
        }
        p->drawPixmap(rect.topLeft(), tile);
        const QRectF nameArea = nameRect(rect);
        if (self->nameWidth(name) > nameArea.width()) {
            m_grid->noteMarquee(index.row());
            self->paintMovingName(p, nameArea, name, theme::TEXT_HI);
        }
    }

    bool helpEvent(QHelpEvent *event, QAbstractItemView *view, const QStyleOptionViewItem &option, const QModelIndex &index) override
    {
        if (event->type() == QEvent::ToolTip) {
            QToolTip::showText(event->globalPos(), index.data(Qt::DisplayRole).toString(), view);
            return true;
        }
        return QStyledItemDelegate::helpEvent(event, view, option, index);
    }

private:
    // The row's column, and its body: the columns are TILE_GAP apart and flush with the list's edges, inside equal cells.
    int column(const QRect &rect) const { return m_grid->cellSize().width() > 0 ? qBound(0, rect.left() / m_grid->cellSize().width(), m_grid->columns() - 1) : 0; }

    QRectF body(const QRect &rect) const
    {
        const int cols = m_grid->columns();
        const double total = static_cast<double>(m_grid->cellSize().width()) * cols;
        const double colW = (total - (cols - 1) * TILE_GAP) / cols;
        const int c = column(rect);
        return QRectF(c * (colW + TILE_GAP), rect.top(), colW, rect.height());
    }

    // Relative to the cell's own top-left, for the cached tile.
    QRectF localBody(const QRect &rect) const { return body(rect).translated(-rect.left(), -rect.top()); }

    QRectF nameRect(const QRect &rect) const
    {
        const QRectF r = body(rect);
        const double tx = r.left() + 12 + 44 + 16;
        return QRectF(tx, r.center().y() - 14, r.right() - 16 - 16 - 16 - 48 - tx, 28);
    }

    int nameWidth(const QString &name)
    {
        auto it = m_nameWidths.find(name);
        if (it == m_nameWidths.end())
            it = m_nameWidths.insert(name, QFontMetrics(theme::font(18, 600)).horizontalAdvance(name));
        return it.value();
    }

    void paintTile(QPainter *p, const QRect &cell, const QRect &rect, const QString &name, bool action, std::optional<int> count, bool hov, bool focus, bool playing)
    {
        // rect: the cell at the origin; cell: where it sits in the list, which decides its column.
        const QRectF r = localBody(cell);
        p->save();
        p->setRenderHint(QPainter::Antialiasing, true);
        p->setRenderHint(QPainter::SmoothPixmapTransform, true);
        const double dpr = p->device()->devicePixelRatioF();
        p->setPen(Qt::NoPen);
        if (playing) {
            const QColor lit = ambient::room().a();
            QLinearGradient wash(r.left(), 0, r.right(), 0);
            QColor from = lit;
            from.setAlphaF(0.26f);
            QColor to = lit;
            to.setAlphaF(0.03f);
            wash.setColorAt(0, from);
            wash.setColorAt(1, to);
            p->fillRect(r, wash);
        } else if (hov) {
            p->fillRect(r, QColor(255, 255, 255, 10));
        }
        p->fillRect(QRectF(r.left(), r.top(), r.width(), 1), QColor(255, 255, 255, 18));  // the hairline above
        // The white key with the category's icon in its hue.
        const QRectF key(r.left() + 12, r.center().y() - 22, 44, 44);
        p->setBrush(QColor(theme::FACE));
        p->drawEllipse(key);
        const QPixmap glyph = action ? ambient::icon(QStringLiteral("search"), 22, dpr) : ambient::icon(ambient::categoryIcon(name), 22, dpr, keyTint(name));
        p->drawPixmap(QPointF(key.center().x() - 11, key.center().y() - 11), glyph);
        // The right end: the chevron, the count, and "playing" with the equalizer.
        double right = r.right() - 16;
        p->drawPixmap(QPointF(right - 16, r.center().y() - 8), icons::navIcon(QStringLiteral("chevron"), theme::TEXT_SOFT, 16).pixmap(16, 16));
        right -= 16 + 16;
        if (!action && count) {
            const QString n = QLocale(QLocale::English).toString(*count);
            const QFont f = theme::font(15, 400, 100, true);
            const int w = QFontMetrics(f).horizontalAdvance(n);
            p->setFont(f);
            p->setPen(QColor(theme::TEXT_SOFT));
            p->drawText(QRectF(right - w, r.top(), w + 1, r.height()), Qt::AlignVCenter | Qt::AlignRight, n);
            right -= w + 16;
        }
        if (playing) {
            const QFont f = theme::font(14, 500);
            const QString word = QStringLiteral("playing");
            const int w = QFontMetrics(f).horizontalAdvance(word);
            p->setFont(f);
            p->setPen(QColor(theme::TEXT_HI));
            p->drawText(QRectF(right - w, r.top(), w + 1, r.height()), Qt::AlignVCenter | Qt::AlignRight, word);
            right -= w + 10;
            ambient::paintEqualizer(p, QRectF(right - 21, r.center().y() - 9, 21, 18), 0.35, ambient::room().a());
        }
        if (focus) {
            p->setPen(QPen(QColor(theme::FACE), 2));
            p->setBrush(Qt::NoBrush);
            p->drawRoundedRect(r.adjusted(1, 2, -1, -1), 10, 10);
        }
        const QRectF nameArea = nameRect(cell).translated(-cell.left(), -cell.top());
        if (nameWidth(name) <= nameArea.width())
            drawText(p, nameArea, name, theme::font(18, 600), QColor(theme::TEXT_HI), false);
        p->restore();
        Q_UNUSED(rect);
    }

    // A category name too long for its tile scrolls right to left, a seamless loop with a short rest. It never elides.
    void paintMovingName(QPainter *p, const QRectF &rect, const QString &name, const QString &color) const
    {
        const int width = const_cast<TileDelegate *>(this)->nameWidth(name);
        const double x = rect.left() - m_grid->marqueeOffset(width);
        p->save();
        p->setClipRect(rect.adjusted(0, -4, 0, 4));
        p->setFont(theme::font(18, 600));
        p->setPen(theme::qcolor(color));
        for (const int dx : {0, width + MARQUEE_GAP})
            p->drawText(QRectF(x + dx, rect.top(), width + 4, rect.height()), kTextFlags, name);
        p->restore();
    }

    CategoryGrid *m_grid;
    QHash<QString, QPixmap> m_icons;
    using Tile = std::pair<QString, QPixmap>;
    std::list<Tile> m_tiles;
    QHash<QString, std::list<Tile>::iterator> m_index;
    QHash<QString, int> m_nameWidths;
};

// The grid itself: an icon-mode list whose cell width tracks the width: TILE_COLS columns, fewer when a tile would be under TILE_MIN_W.
class TileList : public FastList {
public:
    explicit TileList(CategoryGrid *grid) : FastList(theme::APP_BG, TILE_H, grid), m_grid(grid)
    {
        setObjectName(QStringLiteral("CategoryTiles"));
        setViewMode(QListView::IconMode);
        setFlow(QListView::LeftToRight);
        setWrapping(true);
        setResizeMode(QListView::Adjust);
        setMovement(QListView::Static);
        setUniformItemSizes(true);
        setSpacing(0);
        setSelectionMode(QAbstractItemView::SingleSelection);
        setHorizontalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
        setVerticalScrollMode(QAbstractItemView::ScrollPerPixel);
        verticalScrollBar()->setSingleStep(TILE_H / 2);
        setMouseTracking(true);
        viewport()->setAttribute(Qt::WA_Hover, true);
        viewport()->setCursor(Qt::PointingHandCursor);
        motion::installSmoothScroll(this);
    }

protected:
    void resizeEvent(QResizeEvent *event) override
    {
        // Qt wraps icon-mode rows inside the viewport minus the style's scroll bar extent, wider than the themed 9 px bar, so the cells
        // are sized to that, not to the viewport's width.
        const int bar = style()->pixelMetric(QStyle::PM_ScrollBarExtent, nullptr, verticalScrollBar());
        m_grid->relayout(maximumViewportSize().width() - bar);
        FastList::resizeEvent(event);
    }

private:
    CategoryGrid *m_grid;
};

// One of the pinned shortcuts above the grid: Favorites and so on.
class PinTile : public QAbstractButton {
public:
    // wash: which of the room's colours tints it, 0 (A), 1 (B), or -1 for none.
    PinTile(const QString &icon, const QString &title, int wash, QWidget *parent = nullptr) : QAbstractButton(parent), m_icon(icon), m_title(title), m_wash(wash)
    {
        setCursor(Qt::PointingHandCursor);
        setFixedHeight(96);
        setSizePolicy(QSizePolicy::Expanding, QSizePolicy::Fixed);
        setAttribute(Qt::WA_Hover, true);
        setFocusPolicy(Qt::StrongFocus);
        connect(&ambient::room(), &ambient::Room::changed, this, qOverload<>(&QWidget::update));
    }

    void setMeta(const QString &text)
    {
        if (text != m_meta) {
            m_meta = text;
            update();
        }
    }

    QSize sizeHint() const override { return QSize(240, 96); }

protected:
    void paintEvent(QPaintEvent *) override
    {
        QPainter p(this);
        p.setRenderHint(QPainter::Antialiasing, true);
        const QRectF r = QRectF(rect()).adjusted(0.5, 0.5, -0.5, -0.5);
        const bool hov = underMouse();
        QPainterPath path;
        path.addRoundedRect(r, 22, 22);
        if (m_wash >= 0) {
            const QColor c = m_wash == 0 ? ambient::room().a() : ambient::room().b();
            QLinearGradient g(r.left(), 0, r.right(), 0);
            QColor from = c;
            from.setAlphaF(hov ? 0.32f : 0.24f);
            QColor to = c;
            to.setAlphaF(0.02f);
            g.setColorAt(0, from);
            g.setColorAt(1, to);
            p.fillPath(path, g);
        } else if (hov) {
            p.fillPath(path, QColor(255, 255, 255, 10));
        }
        const QVariant visible = property("focusVisible");
        const bool focus = hasFocus() && !(visible.isValid() && !visible.toBool());
        p.setPen(QPen(focus ? QColor(theme::FACE) : QColor(255, 255, 255, hov ? 36 : 20), focus ? 2 : 1));
        p.setBrush(Qt::NoBrush);
        p.drawPath(path);
        const QRectF key(r.left() + 12, r.center().y() - 22, 44, 44);
        p.setPen(Qt::NoPen);
        p.setBrush(QColor(theme::FACE));
        p.drawEllipse(key);
        p.drawPixmap(QPointF(key.center().x() - 11, key.center().y() - 11), ambient::icon(m_icon, 22, devicePixelRatioF()));
        const double tx = key.right() + 16;
        double right = r.right() - 15;
        p.drawPixmap(QPointF(right - 16, r.center().y() - 8), icons::navIcon(QStringLiteral("chevron"), theme::TEXT_SOFT, 16).pixmap(16, 16));
        right -= 16 + 16;
        if (!m_meta.isEmpty()) {
            const QFont f = theme::font(15, 400, 100, true);
            const int w = QFontMetrics(f).horizontalAdvance(m_meta);
            drawText(&p, QRectF(right - w, r.top(), w + 1, r.height()), m_meta, f, QColor(theme::TEXT_SOFT), false);
            right -= w + 16;
        }
        // The design's 26 px title, smaller in a narrow tile (down to 17) before it elides.
        double px = 26;
        QFont title = theme::display(px, 700, 85, 0);
        while (px > 17 && QFontMetrics(title).horizontalAdvance(m_title) > right - tx) {
            px -= 1;
            title = theme::display(px, 700, 85, 0);
        }
        drawText(&p, QRectF(tx, r.top(), right - tx, r.height()), m_title, title, QColor(theme::TEXT_HI));
    }

private:
    QString m_icon;
    QString m_title;
    int m_wash;
    QString m_meta;
};

// Down moves into the grid, Enter opens the first tile, Esc clears.
class SearchKeys : public QObject {
public:
    explicit SearchKeys(CategoryGrid *grid) : QObject(grid), m_grid(grid) {}

protected:
    bool eventFilter(QObject *watched, QEvent *event) override
    {
        if (event->type() != QEvent::KeyPress)
            return false;
        const int key = static_cast<QKeyEvent *>(event)->key();
        if (key == Qt::Key_Down) {
            m_grid->focusTiles();
            return true;
        }
        if (key == Qt::Key_Return || key == Qt::Key_Enter) {
            m_grid->activateFirst();
            return true;
        }
        auto *edit = qobject_cast<QLineEdit *>(watched);
        if (key == Qt::Key_Escape && edit && !edit->text().isEmpty()) {
            edit->clear();
            return true;
        }
        return false;
    }

private:
    CategoryGrid *m_grid;
};

CategoryGrid::CategoryGrid(QWidget *parent) : QWidget(parent), m_cell(TILE_MIN_W + TILE_GAP, TILE_H)
{
    setObjectName(QStringLiteral("LiveCategories"));
    setAttribute(Qt::WA_StyledBackground, true);
    m_marqueeClock.start();
    m_marquee.setTimerType(Qt::PreciseTimer);
    m_marquee.setInterval(16);
    connect(&m_marquee, &QTimer::timeout, this, &CategoryGrid::marqueeTick);

    auto *col = new QVBoxLayout(this);
    // 6 at the bottom: the window's resize grip lies over that strip, and Qt won't scroll an overlapped list by moving pixels.
    col->setContentsMargins(56, 28, 56, 6);
    col->setSpacing(0);

    // The head: "Live TV" in display type over the counts, the search pill in the third column.
    auto *head = new QHBoxLayout;
    head->setContentsMargins(0, 0, 0, 0);
    head->setSpacing(TILE_GAP);
    auto *titles = new QVBoxLayout;
    titles->setSpacing(10);
    auto *title = new QLabel(QStringLiteral("Live TV"));
    title->setObjectName(QStringLiteral("LiveCatTitle"));
    title->setFont(theme::display(72, 700, 78, -0.025));
    title->setFixedHeight(70);
    m_meta = new QLabel;
    m_meta->setObjectName(QStringLiteral("LiveCatMeta"));
    titles->addWidget(title);
    titles->addWidget(m_meta);
    head->addLayout(titles, 2);
    m_search = new QLineEdit;
    m_search->setObjectName(QStringLiteral("LiveCatSearch"));
    m_search->setPlaceholderText(QStringLiteral("Search categories or channels"));
    m_search->setClearButtonEnabled(true);
    m_search->addAction(ambient::qicon(QStringLiteral("search"), 18), QLineEdit::LeadingPosition);
    m_search->setFixedHeight(48);
    m_search->setMinimumWidth(220);
    QPalette searchPalette = m_search->palette();
    searchPalette.setColor(QPalette::PlaceholderText, QColor(theme::INK_SOFT));
    searchPalette.setColor(QPalette::Text, QColor(theme::INK));
    m_search->setPalette(searchPalette);
    connect(m_search, &QLineEdit::textChanged, this, &CategoryGrid::onQuery);
    m_keys = new SearchKeys(this);
    m_search->installEventFilter(m_keys);
    auto *searchCol = new QVBoxLayout;
    searchCol->setContentsMargins(0, 9, 0, 0);
    searchCol->addWidget(m_search);
    searchCol->addStretch(1);
    head->addLayout(searchCol, 1);
    col->addLayout(head);
    col->addSpacing(28);

    auto *pins = new QHBoxLayout;
    pins->setContentsMargins(0, 0, 0, 0);
    pins->setSpacing(TILE_GAP);
    m_pinFav = new PinTile(QStringLiteral("favorite"), QStringLiteral("Favorites"), 0);
    m_pinRecent = new PinTile(QStringLiteral("recent"), QStringLiteral("Recently watched"), 1);
    m_pinAll = new PinTile(QStringLiteral("all_channels"), QStringLiteral("All channels"), -1);
    const std::pair<PinTile *, CategoryId> shortcuts[] = {{m_pinFav, FAV_ID}, {m_pinRecent, RECENT_ID}, {m_pinAll, std::nullopt}};
    for (const auto &[pin, id] : shortcuts) {
        connect(pin, &QAbstractButton::clicked, this, [this, id] { emit categoryChosen(id); });
        pins->addWidget(pin, 1);
    }
    col->addLayout(pins);
    col->addSpacing(36);

    auto *sec = new QHBoxLayout;
    sec->setContentsMargins(0, 0, 0, 0);
    m_section = new QLabel(QStringLiteral("All categories"));
    m_section->setObjectName(QStringLiteral("LiveCatSection"));
    m_section->setTextFormat(Qt::RichText);
    auto *hint = new QLabel(QStringLiteral("In your provider's order"));
    hint->setObjectName(QStringLiteral("LiveCatHint"));
    sec->addWidget(m_section);
    sec->addStretch(1);
    sec->addWidget(hint);
    col->addLayout(sec);
    col->addSpacing(12);

    m_list = new TileList(this);
    m_list->setItemDelegate(new TileDelegate(this));
    connect(m_list, &QListWidget::itemClicked, this, &CategoryGrid::onItem);
    connect(m_list, &QListWidget::itemActivated, this, &CategoryGrid::onItem);
    col->addWidget(m_list, 1);

    m_empty = new QLabel;
    m_empty->setObjectName(QStringLiteral("LiveCatEmpty"));
    m_empty->setAlignment(Qt::AlignHCenter | Qt::AlignTop);
    m_empty->hide();
    col->addWidget(m_empty, 1);
    updateMeta();
}

void CategoryGrid::setCategories(const QList<Category> &categories)
{
    m_cats.clear();
    m_names.clear();
    for (const Category &category : categories) {
        const QString name = providerName(category.name);
        m_cats.append(std::make_pair(category.id, name));
        m_names.insert(category.id, name);
    }
    rebuild();
}

void CategoryGrid::setCounts(const QHash<QString, int> &counts, std::optional<int> total)
{
    m_counts = counts;
    m_total = total;
    m_pinAll->setMeta(total ? QLocale(QLocale::English).toString(*total) : QString());
    updateMeta();
    m_list->viewport()->update();
}

void CategoryGrid::setPinCounts(int favorites, int recent)
{
    m_pinFav->setMeta(QLocale(QLocale::English).toString(favorites));
    m_pinRecent->setMeta(QLocale(QLocale::English).toString(recent));
}

void CategoryGrid::setPlayingCategory(const CategoryId &id)
{
    if (id != m_playing) {
        m_playing = id;
        m_list->viewport()->update();
    }
}

QString CategoryGrid::displayName(const CategoryId &id) const
{
    return id ? m_names.value(*id) : QString();
}

std::optional<int> CategoryGrid::countFor(const QString &id) const
{
    const auto it = m_counts.constFind(id);
    if (it == m_counts.constEnd())
        return std::nullopt;
    return it.value();
}

void CategoryGrid::focusSearch()
{
    m_search->setFocus(Qt::ShortcutFocusReason);
    m_search->selectAll();
}

void CategoryGrid::scrollToCategory(const CategoryId &id)
{
    if (!id)
        return;
    for (int row = 0; row < m_list->count(); ++row) {
        QListWidgetItem *item = m_list->item(row);
        if (item->data(kRoleCat).toString() == *id && !item->isHidden()) {
            m_list->setCurrentItem(item);
            m_list->scrollToItem(item, QAbstractItemView::EnsureVisible);
            return;
        }
    }
}

void CategoryGrid::updateMeta()
{
    const QLocale commas(QLocale::English);
    QString text = QStringLiteral("%1 categor%2").arg(commas.toString(m_cats.size()), m_cats.size() == 1 ? QStringLiteral("y") : QStringLiteral("ies"));
    if (m_total && *m_total != 0)
        text += QStringLiteral("  ·  ") + channelsText(m_total);
    m_meta->setText(text);
}

void CategoryGrid::rebuild()
{
    m_list->setUpdatesEnabled(false);
    m_list->clear();
    for (const auto &[id, name] : std::as_const(m_cats)) {
        auto *item = new QListWidgetItem(name);
        item->setData(kRoleCat, id);
        item->setSizeHint(m_cell);
        m_list->addItem(item);
    }
    auto *action = new QListWidgetItem(QString());
    action->setData(kRoleCat, kAction);
    action->setSizeHint(m_cell);
    m_list->addItem(action);
    m_list->setUpdatesEnabled(true);
    updateMeta();
    applyQuery();
}

void CategoryGrid::onQuery(const QString &text)
{
    m_query = text.trimmed();
    applyQuery();
}

void CategoryGrid::applyQuery()
{
    const QString q = textfmt::casefold(m_query);
    int shown = 0;
    m_list->setUpdatesEnabled(false);
    for (int row = 0; row < m_list->count(); ++row) {
        QListWidgetItem *item = m_list->item(row);
        if (item->data(kRoleCat).toString() == kAction) {
            item->setText(QStringLiteral("Search channels for “%1”").arg(m_query));
            item->setHidden(q.isEmpty());
            continue;
        }
        const bool hide = !q.isEmpty() && !textfmt::casefold(item->text()).contains(q);
        item->setHidden(hide);
        shown += hide ? 0 : 1;
    }
    m_list->setUpdatesEnabled(true);
    const qsizetype n = m_cats.size();
    m_section->setText(QStringLiteral("%1 <span style=\"color:%2; font-weight:400;\">%3</span>").arg(q.isEmpty() ? QStringLiteral("All categories") : QStringLiteral("Matching categories"), theme::TEXT_DIM).arg(q.isEmpty() ? n : shown));
    m_empty->setVisible(q.isEmpty() && n == 0);
    m_empty->setText(QStringLiteral("Loading categories…"));
}

void CategoryGrid::activateFirst()
{
    QListWidgetItem *current = m_list->currentItem();
    if (!current || current->isHidden()) {
        current = nullptr;
        for (int row = 0; row < m_list->count() && !current; ++row)
            if (!m_list->item(row)->isHidden())
                current = m_list->item(row);
    }
    if (current)
        onItem(current);
}

void CategoryGrid::focusTiles()
{
    if (!m_list->currentItem() || m_list->currentItem()->isHidden()) {
        for (int row = 0; row < m_list->count(); ++row) {
            if (!m_list->item(row)->isHidden()) {
                m_list->setCurrentRow(row);
                break;
            }
        }
    }
    m_list->setFocus(Qt::TabFocusReason);
}

QListWidget *CategoryGrid::list() const
{
    return m_list;
}

bool CategoryGrid::listHasFocus() const
{
    return m_list->hasFocus();
}

void CategoryGrid::onItem(QListWidgetItem *item)
{
    const QString id = item->data(kRoleCat).toString();
    if (id == kAction) {
        if (!m_query.isEmpty())
            emit channelSearchRequested(m_query);
        return;
    }
    emit categoryChosen(id);
}

void CategoryGrid::relayout(int width)
{
    // As many TILE_MIN_W tiles as fit; the cells share the rest.
    width = qMax(1, width - 1);
    const int cols = qMax(1, qMin(TILE_COLS, (width + TILE_GAP) / (TILE_MIN_W + TILE_GAP)));
    const QSize cell(width / cols, TILE_H);
    if (cell != m_cell || cols != m_cols) {
        m_cell = cell;
        m_cols = cols;
        m_marqueeRows.clear();  // which names overflow changes with the width
        m_list->setGridSize(cell);
        for (int row = 0; row < m_list->count(); ++row)
            m_list->item(row)->setSizeHint(cell);
    }
}

void CategoryGrid::noteMarquee(int row)
{
    m_marqueeRows.insert(row);
    if (!m_marquee.isActive())
        m_marquee.start();
}

double CategoryGrid::marqueeOffset(double textWidth) const
{
    if (m_marqueeFrozen)
        return 0.0;
    const double loop = textWidth + MARQUEE_GAP;
    const double t = std::fmod(static_cast<double>(m_marqueeClock.elapsed()) / 1000.0, MARQUEE_PAUSE + loop / MARQUEE_SPEED);
    return t < MARQUEE_PAUSE ? 0.0 : (t - MARQUEE_PAUSE) * MARQUEE_SPEED;
}

void CategoryGrid::marqueeTick()
{
    // Repaints just the overflowing tiles on screen. Idle, with the timer stopped, when none are, or while the page is hidden.
    if (!m_list->isVisible()) {
        m_marquee.stop();
        return;
    }
    const QRect view = m_list->viewport()->rect();
    QSet<int> live;
    for (const int row : std::as_const(m_marqueeRows)) {
        QListWidgetItem *item = m_list->item(row);
        if (!item || item->isHidden())
            continue;
        const QRect rect = m_list->visualItemRect(item);
        if (rect.intersects(view)) {
            live.insert(row);
            m_list->viewport()->update(rect);
        }
    }
    m_marqueeRows = live;
    if (live.isEmpty())
        m_marquee.stop();
}

// ---------------------------------------------------------------------- the watch column --- //
QList<ListingRow> decodeListings(const QJsonValue &listings)
{
    QList<ListingRow> rows;
    if (!listings.isArray())
        return rows;
    const QJsonArray items = listings.toArray();
    for (const QJsonValue &value : items) {
        if (!value.isObject())
            continue;
        const QJsonObject item = value.toObject();
        const std::optional<qint64> start = jsonutil::toInt(item[QLatin1String("start_timestamp")]);
        const std::optional<qint64> stop = jsonutil::toInt(item[QLatin1String("stop_timestamp")]);
        if (!start || !stop)
            continue;
        rows.append(ListingRow{*start, *stop, textfmt::cleanName(xtream::decodeEpgText(item[QLatin1String("title")])), xtream::decodeEpgText(item[QLatin1String("description")]).simplified()});
    }
    std::sort(rows.begin(), rows.end(), [](const ListingRow &a, const ListingRow &b) { return std::tie(a.start, a.stop, a.title, a.description) < std::tie(b.start, b.stop, b.title, b.description); });
    return rows;
}

namespace {

QString hhmm(qint64 timestamp)
{
    return QDateTime::fromSecsSinceEpoch(timestamp).toString(QStringLiteral("HH:mm"));
}

}  // namespace

ProgressLine::ProgressLine(QWidget *parent, bool knob) : QWidget(parent), m_knob(knob)
{
    setFixedHeight(knob ? 13 : 3);
}

void ProgressLine::setFraction(double fraction)
{
    fraction = qBound(0.0, fraction, 1.0);
    if (std::abs(fraction - m_fraction) > 1e-4) {
        m_fraction = fraction;
        update();
    }
}

void ProgressLine::paintEvent(QPaintEvent *)
{
    QPainter p(this);
    p.setRenderHint(QPainter::Antialiasing, true);
    p.setPen(Qt::NoPen);
    const double y = (height() - 3) / 2.0;
    const QRectF track(0, y, width(), 3);
    p.setBrush(alpha(theme::WHITE, 36));
    p.drawRoundedRect(track, 1.5, 1.5);
    const QColor lit = ambient::room().a();
    if (m_fraction > 0) {
        p.setBrush(lit);
        p.drawRoundedRect(QRectF(0, y, qMax(3.0, track.width() * m_fraction), 3), 1.5, 1.5);
    }
    if (m_knob) {
        // A 13 px knob in the room's colour, ringed with the face white.
        const double cx = qBound(6.5, track.width() * m_fraction, width() - 6.5);
        p.setBrush(QColor(theme::FACE));
        p.drawEllipse(QPointF(cx, height() / 2.0), 6.5, 6.5);
        p.setBrush(lit);
        p.drawEllipse(QPointF(cx, height() / 2.0), 4.0, 4.0);
    }
}

// ---------------------------------------------------------------------------- the channel keys --- //
ChannelKey::ChannelKey(const QString &arrow, QWidget *parent) : QAbstractButton(parent), m_arrow(arrow)
{
    setCursor(Qt::PointingHandCursor);
    setFocusPolicy(Qt::TabFocus);
    setAttribute(Qt::WA_Hover, true);
    setFixedHeight(29);
    connect(&ambient::room(), &ambient::Room::changed, this, qOverload<>(&QWidget::update));
}

void ChannelKey::setChannel(const QString &number, const QString &name)
{
    m_number = number;
    m_name = name;
    setToolTip(name.isEmpty() ? QString() : (m_arrow == QLatin1String("ch_prev") ? QStringLiteral("Previous channel: ") : QStringLiteral("Next channel: ")) + name);
    update();
}

QSize ChannelKey::sizeHint() const
{
    return {196, 29};
}

void ChannelKey::enterEvent(QEnterEvent *event)
{
    QAbstractButton::enterEvent(event);
    update();
}

void ChannelKey::leaveEvent(QEvent *event)
{
    QAbstractButton::leaveEvent(event);
    update();
}

void ChannelKey::paintEvent(QPaintEvent *)
{
    QPainter p(this);
    p.setRenderHint(QPainter::Antialiasing, true);
    p.setPen(Qt::NoPen);
    if (!isEnabled())
        p.setOpacity(0.4);
    QRectF face(rect());
    if (isDown()) {
        p.translate(face.center());
        p.scale(0.96, 0.94);
        p.translate(-face.center());
    }
    // No room around the stacked pair for an outside halo: hover deepens the face a shade instead.
    p.setBrush(QColor(underMouse() && isEnabled() ? QStringLiteral("#E3E5E9") : theme::FACE));
    p.drawRoundedRect(face, 14.5, 14.5);
    if (theme::focusVisible(this)) {
        p.setPen(QPen(ambient::room().a(), 2));
        p.setBrush(Qt::NoBrush);
        p.drawRoundedRect(face.adjusted(1, 1, -1, -1), 13.5, 13.5);
        p.setPen(Qt::NoPen);
    }
    const QRectF disc(3.5, 3.5, 22, 22);
    p.setBrush(QColor(0, 0, 0, 15));
    p.drawEllipse(disc);
    p.drawPixmap(QPointF(disc.center().x() - 6, disc.center().y() - 6), ambient::icon(m_arrow, 12, devicePixelRatioF()));
    double x = disc.right() + 8;
    const QFont numFont = theme::font(12, 700, 100, true);
    p.setFont(numFont);
    p.setPen(QColor(theme::INK_SOFT));
    const int numW = QFontMetrics(numFont).horizontalAdvance(m_number);
    p.drawText(QRectF(x, 0, numW + 1, height()), Qt::AlignVCenter | Qt::AlignLeft, m_number);
    x += numW + (m_number.isEmpty() ? 0 : 8);
    const QFont nameFont = theme::font(13, 600);
    p.setFont(nameFont);
    p.setPen(QColor(theme::INK));
    const QRectF nameBox(x, 0, width() - 12 - x, height());
    p.drawText(nameBox, Qt::AlignVCenter | Qt::AlignLeft, QFontMetrics(nameFont).elidedText(m_name, Qt::ElideRight, static_cast<int>(nameBox.width())));
}

// --------------------------------------------------------------------------- the volume pill --- //
namespace {
constexpr int kSpeakerW = 42;  // the speaker's part of the pill: a tap there mutes, a drag from there picks the level like anywhere else
}

VolumePill::VolumePill(QWidget *parent) : QWidget(parent)
{
    setFixedSize(168, 44);
    setCursor(Qt::PointingHandCursor);
    setToolTip(QStringLiteral("Volume (+ / -), mute (M)"));
    connect(&ambient::room(), &ambient::Room::changed, this, qOverload<>(&QWidget::update));
}

void VolumePill::setLevel(int volume, bool muted)
{
    volume = qBound(0, volume, 100);
    if (volume == m_volume && muted == m_muted)
        return;
    m_volume = volume;
    m_muted = muted;
    update();
}

int VolumePill::levelAt(int x) const
{
    // The whole pill is the scale: 0 at its left end, under the speaker, 100 at its right end.
    const double k = static_cast<double>(x) / qMax(1, width());
    return qBound(0, static_cast<int>(std::lrint(qBound(0.0, k, 1.0) * 100.0)), 100);
}

double VolumePill::fillEdge(int level) const
{
    // The same scale levelAt reads: the fill ends under the cursor that picked the level.
    return width() * qBound(0, level, 100) / 100.0;
}

void VolumePill::mousePressEvent(QMouseEvent *event)
{
    if (event->button() != Qt::LeftButton)
        return;
    const int x = static_cast<int>(event->position().x());
    m_pressX = x;
    if (x < kSpeakerW) {
        // On the speaker: a tap mutes on release, a drag picks the level once it moves.
        m_speakerPress = true;
        m_dragging = false;
        return;
    }
    m_speakerPress = false;
    m_dragging = true;
    emit volumePicked(levelAt(x));
}

void VolumePill::mouseMoveEvent(QMouseEvent *event)
{
    if (!(event->buttons() & Qt::LeftButton)) {
        m_dragging = false;
        m_speakerPress = false;
        return;
    }
    const int x = static_cast<int>(event->position().x());
    if (m_speakerPress && !m_dragging && qAbs(x - m_pressX) >= QApplication::startDragDistance())
        m_dragging = true;
    if (m_dragging)
        emit volumePicked(levelAt(x));
}

void VolumePill::mouseReleaseEvent(QMouseEvent *event)
{
    if (event->button() != Qt::LeftButton)
        return;
    if (m_speakerPress && !m_dragging)
        emit muteClicked();
    m_speakerPress = false;
    m_dragging = false;
}

void VolumePill::wheelEvent(QWheelEvent *event)
{
    // A mouse notch is 120 eighths of a degree: 5 levels, one per 24. A touchpad sends smaller deltas, which add up.
    m_wheel += event->angleDelta().y();
    const int step = m_wheel / 24;
    m_wheel -= step * 24;
    if (step)
        emit volumeNudged(step);
    event->accept();
}

void VolumePill::paintEvent(QPaintEvent *)
{
    QPainter p(this);
    p.setRenderHint(QPainter::Antialiasing, true);
    p.setPen(Qt::NoPen);
    QPainterPath pill;
    pill.addRoundedRect(QRectF(rect()), height() / 2.0, height() / 2.0);
    p.fillPath(pill, QColor(theme::FACE));
    const int level = m_muted ? 0 : m_volume;
    if (level > 0) {
        QLinearGradient fill(0, 0, width(), 0);
        fill.setColorAt(0, ambient::room().a());
        fill.setColorAt(1, ambient::room().b());
        p.save();
        p.setClipPath(pill);
        p.fillRect(QRectF(0, 0, fillEdge(level), height()), fill);
        p.restore();
    }
    // The speaker: white where the fill reaches under it, the room's gradient on the bare face. A low level covers only part of it.
    const QString speaker = m_muted ? QStringLiteral("muted") : QStringLiteral("volume");
    const QPointF speakerAt(11, height() / 2.0 - 10);
    const double edge = fillEdge(level);
    if (edge < speakerAt.x() + 20) {
        p.save();
        p.setClipRect(QRectF(edge, 0, width() - edge, height()));
        p.drawPixmap(speakerAt, ambient::icon(speaker, 20, devicePixelRatioF()));
        p.restore();
    }
    if (edge > speakerAt.x()) {
        p.save();
        p.setClipRect(QRectF(0, 0, edge, height()));
        p.drawPixmap(speakerAt, ambient::icon(speaker, 20, devicePixelRatioF(), QColor(theme::WHITE)));
        p.restore();
    }
    p.setFont(theme::font(14, 700, 100, true));
    p.setPen(QColor(level >= 90 ? theme::WHITE : theme::INK));
    p.drawText(QRectF(0, 0, width() - 16, height()), Qt::AlignVCenter | Qt::AlignRight, m_muted ? QStringLiteral("Muted") : QString::number(m_volume));
}

// ------------------------------------------------------------------------------ the watch info --- //
namespace {
QLabel *metaLabel(const QString &name, int px, int weight = 400, bool tnum = false)
{
    auto *label = new QLabel;
    label->setObjectName(name);
    label->setFont(theme::font(px, weight, 100, tnum));
    return label;
}
}  // namespace

WatchInfo::WatchInfo(PlayerController *controller, QWidget *parent) : QWidget(parent), m_controller(controller)
{
    setObjectName(QStringLiteral("WatchInfo"));
    connect(&ambient::room(), &ambient::Room::changed, this, [this] {
        m_bar->update();
        if (!m_logoSrc.isNull() || !m_name.isEmpty())
            setLogo(m_logoSrc);
    });

    auto *col = new QVBoxLayout(this);
    col->setContentsMargins(0, 16, 0, 12);
    col->setSpacing(0);

    // The controls: the neighbouring channels, play, volume, how far behind live, low latency, the picture's format and the clock, then
    // Picture-in-Picture, fullscreen and the player's menu. Each group sits in a box carrying its gap, so fitControls can drop it whole.
    m_controls = new QWidget;
    m_controls->setFixedHeight(64);
    auto *row = new QHBoxLayout(m_controls);
    row->setContentsMargins(0, 0, 0, 0);
    row->setSpacing(0);
    const auto box = [row](int left, int right) {
        auto *w = new QWidget;
        auto *l = new QHBoxLayout(w);
        l->setContentsMargins(left, 0, right, 0);
        l->setSpacing(0);
        row->addWidget(w);
        return std::make_pair(w, l);
    };
    m_keysBox = new QWidget;
    auto *keys = new QVBoxLayout(m_keysBox);
    keys->setContentsMargins(0, 0, 16 - ambient::FaceButton::RING, 0);
    keys->setSpacing(6);
    m_prev = new ChannelKey(QStringLiteral("ch_prev"));
    m_next = new ChannelKey(QStringLiteral("ch_next"));
    m_prev->setFixedWidth(KEY_W);
    m_next->setFixedWidth(KEY_W);
    connect(m_prev, &QAbstractButton::clicked, this, [this] { emit zapRequested(-1); });
    connect(m_next, &QAbstractButton::clicked, this, [this] { emit zapRequested(1); });
    keys->addStretch(1);
    keys->addWidget(m_prev);
    keys->addWidget(m_next);
    keys->addStretch(1);
    row->addWidget(m_keysBox);
    auto *play = new ambient::FaceButton(QStringLiteral("pause"), 60);
    play->setGlyph(28);
    play->setToolTip(QStringLiteral("Play / pause (Space)"));
    m_play = play;
    connect(play, &QAbstractButton::clicked, this, [this] {
        m_controller->togglePause();
        syncPlayer();
    });
    row->addWidget(play);
    const auto toggleMute = [this] {
        m_controller->toggleMute();
        syncPlayer();
        emit playerChanged();
    };
    QHBoxLayout *l = nullptr;
    std::tie(m_volBox, l) = box(16 - ambient::FaceButton::RING, 0);
    m_volume = new VolumePill;
    connect(m_volume, &VolumePill::muteClicked, this, toggleMute);
    connect(m_volume, &VolumePill::volumePicked, this, [this](int volume) {
        m_controller->setVolume(volume);
        if (volume > 0 && m_controller->muted())
            m_controller->toggleMute();
        syncPlayer();
        emit playerChanged();
    });
    connect(m_volume, &VolumePill::volumeNudged, this, [this](int delta) {
        if (delta > 0 && m_controller->muted())
            m_controller->toggleMute();
        m_controller->glideVolume(delta);
        syncPlayer();
        emit playerChanged();
    });
    // The keys and the wheel glide through every level: show each as it lands.
    connect(m_controller, &PlayerController::volumeGlided, this, &WatchInfo::syncPlayer);
    l->addWidget(m_volume);
    std::tie(m_muteBox, l) = box(16 - 2 * ambient::FaceButton::RING, 0);
    auto *mute = new ambient::FaceButton(QStringLiteral("volume"), 44);
    mute->setGlyph(20);
    mute->setToolTip(QStringLiteral("Mute (M)"));
    m_mute = mute;
    connect(mute, &QAbstractButton::clicked, this, toggleMute);
    l->addWidget(mute);
    m_muteBox->hide();
    std::tie(m_delayBox, l) = box(26, 0);
    m_delay = metaLabel(QStringLiteral("WatchDelay"), 13, 400, true);
    l->addWidget(m_delay);
    std::tie(m_lowLatBox, l) = box(14 - ambient::FaceButton::RING, 0);
    auto *lowLat = new ambient::FaceButton(QString(), QStringLiteral("Low latency"), 36);
    lowLat->setToggleDot(true);
    lowLat->setCheckable(true);
    lowLat->setTextPx(13);
    lowLat->setToolTip(QStringLiteral("Closer to live; may stutter"));
    m_lowLat = lowLat;
    connect(lowLat, &QAbstractButton::toggled, this, [this](bool on) {
        if (on != m_controller->lowLatency()) {
            m_controller->setLowLatency(on);
            emit playerChanged();
        }
    });
    l->addWidget(lowLat);
    row->addStretch(1);
    std::tie(m_formatBox, l) = box(0, 16);
    m_tier = metaLabel(QStringLiteral("WatchTier"), 13, 700);
    m_hdr = metaLabel(QStringLiteral("WatchHdr"), 13, 700);
    m_hdr->setText(QStringLiteral("HDR"));
    m_fps = metaLabel(QStringLiteral("WatchFps"), 13, 400, true);
    l->addWidget(m_tier);
    l->addSpacing(10);
    l->addWidget(m_hdr);
    l->addSpacing(10);
    l->addWidget(m_fps);
    std::tie(m_clockBox, l) = box(0, 16 - ambient::FaceButton::RING);
    m_clock = metaLabel(QStringLiteral("WatchClock"), 15, 600, true);
    l->addWidget(m_clock);
    const auto face = [this, row](const QString &kind, const QString &tip) {
        auto *button = new ambient::FaceButton(kind, 44);
        button->setGlyph(22);
        button->setToolTip(tip);
        row->addWidget(button);
        return button;
    };
    m_multiBtn = face(QStringLiteral("multiscreen"), QStringLiteral("Multi-screen: watch two channels side by side (S)"));
    m_pipBtn = face(QStringLiteral("pip"), QStringLiteral("Picture-in-Picture (P)"));
    m_fsBtn = face(QStringLiteral("fullscreen"), QStringLiteral("Fullscreen (F)"));
    m_menuBtn = face(QStringLiteral("player_menu"), QStringLiteral("Player menu"));
    row->addSpacing(-ambient::FaceButton::RING);
    connect(m_multiBtn, &QAbstractButton::clicked, this, &WatchInfo::multiScreenClicked);
    connect(m_pipBtn, &QAbstractButton::clicked, this, &WatchInfo::pipClicked);
    connect(m_fsBtn, &QAbstractButton::clicked, this, &WatchInfo::fullscreenClicked);
    connect(m_menuBtn, &QAbstractButton::clicked, this, &WatchInfo::menuClicked);
    col->addWidget(m_controls);

    // What's on, in display type: the programme, or the channel when there's no guide.
    m_titleLabel = new QLabel;
    m_titleLabel->setObjectName(QStringLiteral("WatchTitle"));
    m_titleLabel->setMinimumWidth(1);
    m_titleLabel->setTextFormat(Qt::PlainText);
    col->addSpacing(22);
    col->addWidget(m_titleLabel);

    // The channel line: logo, name, number, Live, and the programme's times around its progress.
    m_meta = new QWidget;
    auto *meta = new QHBoxLayout(m_meta);
    meta->setContentsMargins(0, 4, 0, 4);
    meta->setSpacing(14);
    m_logo = new QLabel;
    m_logo->setFixedSize(LOGO, LOGO);
    m_chName = metaLabel(QStringLiteral("WatchName"), 15, 700);
    m_chNum = metaLabel(QStringLiteral("WatchNum"), 15, 400, true);
    m_liveBox = new QWidget;
    auto *live = new QHBoxLayout(m_liveBox);
    live->setContentsMargins(0, 0, 0, 0);
    live->setSpacing(7);
    live->addWidget(new theme::LiveDot(theme::LIVE, 7), 0, Qt::AlignVCenter);
    auto *liveText = metaLabel(QStringLiteral("WatchLive"), 15, 700);
    liveText->setText(QStringLiteral("Live"));
    live->addWidget(liveText);
    m_start = metaLabel(QStringLiteral("WatchTime"), 15, 400, true);
    m_bar = new ProgressLine(nullptr, true);
    m_bar->setFixedWidth(BAR_W);
    m_end = metaLabel(QStringLiteral("WatchTime"), 15, 400, true);
    m_left = metaLabel(QStringLiteral("WatchLeft"), 15);
    meta->addWidget(m_logo);
    meta->addWidget(m_chName);
    meta->addWidget(m_chNum);
    meta->addWidget(m_liveBox);
    meta->addSpacing(10);
    meta->addWidget(m_start);
    meta->addWidget(m_bar, 0, Qt::AlignVCenter);
    meta->addWidget(m_end);
    meta->addWidget(m_left);
    meta->addStretch(1);
    col->addSpacing(14);
    col->addWidget(m_meta);

    // The programme's description beside what's on next.
    m_lower = new QWidget;
    auto *lower = new QHBoxLayout(m_lower);
    lower->setContentsMargins(0, 0, 0, 0);
    lower->setSpacing(48);
    m_desc = metaLabel(QStringLiteral("WatchDesc"), 15);
    m_desc->setWordWrap(true);
    m_desc->setAlignment(Qt::AlignLeft | Qt::AlignTop);
    m_desc->setMinimumWidth(1);
    m_desc->setMaximumWidth(560);
    lower->addWidget(m_desc, 115, Qt::AlignTop);
    auto *ups = new QVBoxLayout;
    ups->setContentsMargins(0, 0, 0, 0);
    ups->setSpacing(9);
    for (int i = 0; i < 3; ++i) {
        auto *line = new QHBoxLayout;
        line->setSpacing(16);
        QLabel *t = metaLabel(QStringLiteral("WatchUpTime"), 15, 400, true);
        t->setFixedWidth(44);
        QLabel *s = metaLabel(QStringLiteral("WatchUpTitle"), 15);
        s->setMinimumWidth(1);
        line->addWidget(t);
        line->addWidget(s, 1);
        ups->addLayout(line);
        m_nextRows.append(std::make_pair(t, s));
    }
    ups->addStretch(1);
    lower->addLayout(ups, 100);
    col->addSpacing(22);
    col->addWidget(m_lower);
    col->addStretch(1);

    m_idle = new QLabel(QStringLiteral("Pick a channel from the list to start watching."));
    m_idle->setObjectName(QStringLiteral("WatchIdle"));
    m_idle->setFont(theme::font(16, 500));
    m_idle->setWordWrap(true);
    col->insertWidget(1, m_idle);

    m_tick.setInterval(30000);
    connect(&m_tick, &QTimer::timeout, this, &WatchInfo::refresh);
    m_stats.setInterval(1000);
    connect(&m_stats, &QTimer::timeout, this, &WatchInfo::refreshStats);
    setChannel({});
    syncPlayer();
}

QWidget *WatchInfo::menuAnchor() const
{
    return m_menuBtn;
}

void WatchInfo::syncPlayer()
{
    static_cast<ambient::FaceButton *>(m_play)->setIconKind(m_controller->paused() ? QStringLiteral("play") : QStringLiteral("pause"));
    static_cast<ambient::FaceButton *>(m_mute)->setIconKind(m_controller->muted() ? QStringLiteral("muted") : QStringLiteral("volume"));
    m_volume->setLevel(m_controller->volume(), m_controller->muted());
    const QSignalBlocker block(m_lowLat);
    m_lowLat->setChecked(m_controller->lowLatency());
    m_lowLat->update();
}

void WatchInfo::refreshStats()
{
    m_clock->setText(appclock::nowLocal().toString(QStringLiteral("HH:mm")));  // the bench's frozen clock in a photograph
    if (!m_controller->currentStream()) {
        for (QLabel *l : {m_delay, m_tier, m_hdr, m_fps})
            l->clear();
        m_hdr->hide();
        return;
    }
    const std::optional<double> behind = m_controller->secondsBehindLive();
    m_delay->setText(behind && *behind >= 1 ? QStringLiteral("~%1s behind").arg(QString::number(*behind, 'f', 0)) : QString());
    const auto size = m_controller->videoSize();
    QString tier;
    if (size) {
        const qint64 h = size->second;
        const qint64 w = size->first;
        tier = (h >= 2000 || w >= 3600) ? QStringLiteral("4K") : (h >= 1000 || w >= 1900) ? QStringLiteral("FHD") : h >= 700 ? QStringLiteral("HD") : QStringLiteral("SD");
    }
    m_tier->setText(tier);
    m_tier->setProperty("tone", QString::fromLatin1(tier == QLatin1String("4K") ? "uhd" : (tier == QLatin1String("FHD") || tier == QLatin1String("HD")) ? "hd" : "sd"));
    m_tier->style()->unpolish(m_tier);
    m_tier->style()->polish(m_tier);
    const auto [fps, hdr] = m_controller->videoFormat();
    m_hdr->setVisible(hdr);
    m_fps->setText(fps && *fps > 0 ? QStringLiteral("%1 fps").arg(QString::number(*fps, 'f', 0)) : QString());
    fitControls();
}

void WatchInfo::setChannel(const QString &name, const QString &sub, const QPixmap &logo, bool favorite, std::optional<int> number)
{
    Q_UNUSED(sub);
    Q_UNUSED(favorite);
    const bool on = !name.isEmpty();
    m_idle->setVisible(!on);
    for (QWidget *w : std::initializer_list<QWidget *>{m_titleLabel, m_meta, m_lower})
        w->setVisible(on);
    m_name = name;
    m_number = number;
    m_rows.clear();
    m_chName->setText(m_name);
    m_chNum->setText(number && *number != 0 ? QStringLiteral("Channel %1").arg(*number) : QString());
    m_chNum->setVisible(number && *number != 0);
    setLogo(logo);
    refresh();
    refreshStats();
    if (on)
        m_tick.start();
    else
        m_tick.stop();
}

void WatchInfo::setLogo(const QPixmap &logo)
{
    m_logoSrc = logo;
    if (m_name.isEmpty()) {
        m_logo->clear();
        return;
    }
    // A 30 px disc: the logo contained on a dark plate, or the channel's initials.
    const qreal dpr = devicePixelRatioF() > 0 ? devicePixelRatioF() : 1.0;
    QPixmap pm(static_cast<int>(LOGO * dpr), static_cast<int>(LOGO * dpr));
    pm.setDevicePixelRatio(dpr);
    pm.fill(Qt::transparent);
    QPainter p(&pm);
    p.setRenderHint(QPainter::Antialiasing, true);
    p.setRenderHint(QPainter::SmoothPixmapTransform, true);
    QPainterPath disc;
    disc.addEllipse(QRectF(0, 0, LOGO, LOGO));
    p.fillPath(disc, QColor(QStringLiteral("#1C1E23")));
    p.setClipPath(disc);
    if (!logo.isNull()) {
        const QSize fit = logo.size().scaled(QSize(LOGO - 10, LOGO - 10), Qt::KeepAspectRatio);
        p.drawPixmap(QRectF((LOGO - fit.width()) / 2.0, (LOGO - fit.height()) / 2.0, fit.width(), fit.height()), logo, QRectF(logo.rect()));
    } else {
        p.setPen(ambient::room().a());
        p.setFont(theme::font(10, 800));
        p.drawText(QRectF(0, 0, LOGO, LOGO), Qt::AlignCenter, textfmt::initials(m_name).left(3));
    }
    p.end();
    m_logo->setPixmap(pm);
}

void WatchInfo::setFavorite(bool) {}

void WatchInfo::setNeighbours(const QString &prevNumber, const QString &prevName, const QString &nextNumber, const QString &nextName)
{
    m_prev->setChannel(prevNumber, prevName);
    m_next->setChannel(nextNumber, nextName);
    m_prev->setEnabled(!prevName.isEmpty());
    m_next->setEnabled(!nextName.isEmpty());
}

void WatchInfo::setListings(const QJsonValue &listings)
{
    m_rows = decodeListings(listings);
    refresh();
}

void WatchInfo::fitTitle()
{
    // 78 px on a 1200 px column, the design's programme size, smaller with the column.
    const double px = qBound(40.0, width() * 0.065, 78.0);
    QFont f = theme::display(px, 700, 80, -0.025);
    if (m_titleLabel->font() != f) {
        m_titleLabel->setFont(f);
        m_titleLabel->setFixedHeight(static_cast<int>(std::lrint(px * 0.95)) + 6);
    }
    m_titleLabel->setText(QFontMetrics(f).elidedText(m_title, Qt::ElideRight, qMax(1, width())));
    m_titleLabel->setToolTip(m_title);
}

void WatchInfo::resizeEvent(QResizeEvent *event)
{
    QWidget::resizeEvent(event);
    fitTitle();
    fitControls();
    fitMeta();
    // In a short window the description goes first, then the channel line: the controls always stay.
    const int h = height();
    m_lower->setVisible(!m_name.isEmpty() && h >= 300);
    m_meta->setVisible(!m_name.isEmpty() && h >= 200);
}

void WatchInfo::showEvent(QShowEvent *event)
{
    QWidget::showEvent(event);
    refreshStats();
    m_stats.start();
}

void WatchInfo::hideEvent(QHideEvent *event)
{
    QWidget::hideEvent(event);
    m_stats.stop();
}

void WatchInfo::refresh()
{
    const double now = appclock::now();
    std::optional<ListingRow> current;
    QList<ListingRow> upcoming;
    for (const ListingRow &row : std::as_const(m_rows)) {
        if (row.start <= now && now < row.stop)
            current = row;
        else if (row.start >= now)
            upcoming.append(row);
    }
    const bool guide = current.has_value();
    m_guide = guide;
    m_title = guide ? (current->title.isEmpty() ? QStringLiteral("Untitled programme") : current->title) : m_name;
    if (guide) {
        m_start->setText(hhmm(current->start));
        m_end->setText(hhmm(current->stop));
        const qint64 span = qMax<qint64>(1, current->stop - current->start);
        m_bar->setFraction((now - static_cast<double>(current->start)) / static_cast<double>(span));
        const qint64 left = qMax<qint64>(0, static_cast<qint64>(std::floor((static_cast<double>(current->stop) - now) / 60.0)));
        m_left->setText(left < 60 ? QStringLiteral("%1 min left").arg(left) : QStringLiteral("%1 h %2 min left").arg(left / 60).arg(left % 60));
        m_desc->setText(current->description);
    } else {
        m_desc->setText(QString());
    }
    for (qsizetype i = 0; i < m_nextRows.size(); ++i) {
        const auto &[t, s] = m_nextRows.at(i);
        if (i < upcoming.size()) {
            t->setText(hhmm(upcoming.at(i).start));
            s->setText(upcoming.at(i).title.isEmpty() ? QStringLiteral("Untitled programme") : upcoming.at(i).title);
            s->setToolTip(upcoming.at(i).title);
        }
        t->setVisible(i < upcoming.size());
        s->setVisible(i < upcoming.size());
    }
    m_lower->setVisible(!m_name.isEmpty() && height() >= 300 && (guide || !upcoming.isEmpty()));
    fitTitle();
    fitMeta();
}

void WatchInfo::fitControls()
{
    // What the row needs with every group, then groups go, least useful first: the picture's format, behind-live, the channel keys
    // narrow, the clock, low latency, the volume pill (a mute key stands in) and the channel keys. Play, PiP, fullscreen and the menu stay.
    const int avail = width();
    const int keysFull = m_keysBox->sizeHint().width() - m_prev->minimumWidth() + KEY_W;
    const int keysNarrow = keysFull - KEY_W + KEY_W_NARROW;
    const int fixed = m_play->sizeHint().width() + m_multiBtn->sizeHint().width() + m_pipBtn->sizeHint().width() + m_fsBtn->sizeHint().width() + m_menuBtn->sizeHint().width() -
                      ambient::FaceButton::RING;
    bool format = true, delay = true, narrow = false, clock = true, lowLat = true, volume = true, keys = true;
    const auto need = [&] {
        int n = fixed + (volume ? m_volBox->sizeHint().width() : m_muteBox->sizeHint().width());
        if (keys)
            n += narrow ? keysNarrow : keysFull;
        if (format)
            n += m_formatBox->sizeHint().width();
        if (delay)
            n += m_delayBox->sizeHint().width();
        if (clock)
            n += m_clockBox->sizeHint().width();
        if (lowLat)
            n += m_lowLatBox->sizeHint().width();
        return n;
    };
    bool *const steps[] = {&format, &delay, &narrow, &clock, &lowLat, &volume, &keys};
    for (bool *step : steps) {
        if (avail <= 0 || need() <= avail)
            break;
        if (step == &narrow)
            narrow = true;
        else
            *step = false;
    }
    const int keyW = narrow ? KEY_W_NARROW : KEY_W;
    if (m_prev->minimumWidth() != keyW) {
        m_prev->setFixedWidth(keyW);
        m_next->setFixedWidth(keyW);
    }
    m_formatBox->setVisible(format);
    m_delayBox->setVisible(delay);
    m_clockBox->setVisible(clock);
    m_lowLatBox->setVisible(lowLat);
    m_volBox->setVisible(volume);
    m_muteBox->setVisible(!volume);
    m_keysBox->setVisible(keys);
}

void WatchInfo::fitMeta()
{
    // The channel line: the minutes left go first, then the progress shortens to 120, then the channel number and the programme's times
    // go; the name elides last.
    constexpr int sp = 14;  // the line's spacing
    const int avail = width();
    const QFontMetrics fm(m_chName->font());
    const int nameW = fm.horizontalAdvance(m_name);
    const bool number = m_number && *m_number != 0;
    bool left = m_guide, num = number, times = m_guide;
    int bar = BAR_W;
    const auto need = [&] {
        int n = LOGO + sp + nameW + sp + m_liveBox->sizeHint().width();
        if (num)
            n += m_chNum->sizeHint().width() + sp;
        if (times)
            n += sp + 10 + sp + m_start->sizeHint().width() + sp + bar + sp + m_end->sizeHint().width();
        if (times && left)
            n += sp + m_left->sizeHint().width();
        return n;
    };
    if (need() > avail)
        left = false;
    if (need() > avail)
        bar = qMax(120, bar - (need() - avail));
    if (need() > avail)
        num = false;
    if (need() > avail)
        times = false;
    if (m_bar->width() != bar)
        m_bar->setFixedWidth(bar);
    for (QWidget *w : std::initializer_list<QWidget *>{m_start, m_bar, m_end})
        w->setVisible(times);
    m_left->setVisible(times && left);
    m_chNum->setVisible(num);
    const int over = qMax(0, need() - avail);
    m_chName->setText(over > 0 ? fm.elidedText(m_name, Qt::ElideRight, qMax(40, nameW - over)) : m_name);
    m_chName->setToolTip(over > 0 ? m_name : QString());
}

WatchColumn::WatchColumn(QWidget *video, WatchInfo *info, QWidget *parent) : QWidget(parent), m_video(video), m_info(info)
{
    setObjectName(QStringLiteral("WatchColumn"));
    setAttribute(Qt::WA_StyledBackground, true);
    auto *col = new QVBoxLayout(this);
    col->setContentsMargins(0, 0, 0, 0);
    col->setSpacing(0);
    col->addWidget(video);
    col->addWidget(info, 1);
}

void WatchColumn::setImmersive(bool on)
{
    if (on == m_immersive)
        return;
    m_immersive = on;
    m_info->setVisible(!on);
    fit();
}

void WatchColumn::resizeEvent(QResizeEvent *event)
{
    QWidget::resizeEvent(event);
    fit();
}

void WatchColumn::fit()
{
    if (m_immersive) {
        m_video->setMinimumHeight(0);
        m_video->setMaximumHeight(QWIDGETSIZE_MAX);
        return;
    }
    const int h = qMin(static_cast<int>(std::lrint(width() * 9.0 / 16.0)), qMax(120, height() - INFO_MIN));
    if (m_video->minimumHeight() != h || m_video->maximumHeight() != h)
        m_video->setFixedHeight(h);
}
